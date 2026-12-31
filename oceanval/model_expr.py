"""A model variable: one variable of the simulation, a sum of several
(``P1_Chl+P2_Chl``), or a formula of them in the language of CDO's ``expr``
operator (``P1_Chl+2*P2_Chl``, ``(N3_n+N4_n)/2``, ``max(thetao,0)``).

This is the one place a model variable is read. ``parse`` checks a formula
against CDO's grammar, as CDO 2.4 and 2.6 read it, and says what is wrong and
where; ``names`` gives the simulation variables it needs, ``kind`` whether it
is one name, a sum or a formula, and ``cdo_operator`` the CDO operator that
works it out, which nctoolkit's ``cdo_command`` takes.

What CDO's expr takes, and OceanVal with it (tightest last):

- ``c ? x : y`` (a ternary inside another needs brackets);
- ``&&`` and ``||``, at one level, from the left;
- the comparisons ``==``, ``!=``, ``<``, ``>``, ``<=``, ``>=`` and ``<=>``
  (-1, 0 or 1), all at one level, from the left (``a<b==c`` is
  ``(a<b)==c``);
- ``+`` and ``-``;
- ``*`` and ``/``;
- ``-x`` and ``!x``;
- ``x ^ y``, from the right, and tighter than ``-x`` (``-2^2`` is -4);
- brackets, numbers (``5``, ``5.``, ``.5``, ``1e-3``), ``M_PI`` and ``M_E``,
  and the functions of FUNCTIONS, which work on each value on its own (a
  ternary given to a function needs brackets).

Functions that work out a statistic over the grid or the levels, choose
levels, or depend on the grid or the time step are refused (REFUSED): OceanVal
chooses the surface, bottom or water column itself, after the formula. A
missing value in any variable is missing in the result, as CDO takes it.

A text with no operator, bracket, comma or space in it is one variable,
whatever its name, as before formulas could be given. This module imports
nothing of OceanVal.

**Names with "-" in them** (NEMO/SI3's ``siconc-t``), or another character CDO's
expr reads as something else. ``siconc-t`` alone could be a variable or a
subtraction, and only the simulation's output says which, so what reads a text
is given ``available``, the names of the variables the output holds. Every
reading of the text whose variables are all there is looked at:

- one reading: that is what it means. So a name the output has is taken whole,
  in a longer formula too (``siconc-t*100``), and ``a-b`` stays a subtraction
  where there is no variable of that name;
- two (the output has ``a-b``, and ``a`` and ``b`` too): ExpressionError, saying how
  to write each. Neither is ever chosen without saying so;
- none: the longest names are taken whole, for the message of what is missing.

In quotes, ``"a-b"`` is always the variable, and ``(a)-b`` is always the
calculation. ``Expression.text`` has the quotes such a name needs, so it means the
same wherever it is read again, with ``available`` or without: it is what is
passed on once the output has been looked at. ``shown`` is it for people, with the
names as the files have them. CDO's expr cannot be given such a name at all, so
``cdo_operator`` has the variable renamed as CDO reads it, with "_" for what CDO
cannot take (``siconc_t__ov``: the end keeps it apart from a ``siconc_t`` the files
hold too), keeping which name is which: no file is changed.
"""

import contextlib
import difflib
import math
import re

# the functions OceanVal takes in a formula, and how many values each takes. All
# work on each value on its own, as CDO's expr documents them
FUNCTIONS = {
    **{
        name: 1
        for name in (
            "abs", "floor", "ceil", "float", "int", "nint", "sqr", "sqrt", "exp", "ln", "log10",
            "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "asinh", "acosh",
            "atanh", "rad", "deg", "isMissval",
        )
    },
    **{name: 2 for name in ("mod", "min", "max", "pow", "hypot", "atan2")},
}

# CDO's named constants
CONSTANTS = {"M_PI": math.pi, "M_E": math.e}

_STATISTIC = "works out a statistic over the grid, which OceanVal does itself after the formula"
_ZONAL = "works out a statistic over each line of latitude, which a formula cannot be used for"
_VERTICAL = (
    "works out a statistic over the levels: OceanVal takes the surface, the bottom or the water column "
    "itself, after the formula"
)
_LEVELS = "chooses levels: OceanVal takes the surface, the bottom or the water column itself, after the formula"
_GRID = "gives the grid's coordinates or cells, not the variables' values, so it cannot be used in a formula"
_SIZE = "gives a property of a variable, not its values, so it cannot be used in a formula"
_TIME = "depends on the time step, which OceanVal chooses itself, so it cannot be used in a formula"

# CDO's other functions, which a formula cannot use, and why
REFUSED = {
    **{
        f"fld{stat}": _STATISTIC
        for stat in ("min", "max", "range", "sum", "mean", "avg", "std", "std1", "var", "var1", "skew", "kurt", "median")
    },
    **{
        f"zon{stat}": _ZONAL
        for stat in ("min", "max", "range", "sum", "mean", "avg", "std", "std1", "var", "var1", "skew", "kurt", "median")
    },
    **{
        f"vert{stat}": _VERTICAL
        for stat in ("min", "max", "range", "sum", "mean", "avg", "std", "std1", "var", "var1")
    },
    **{name: _LEVELS for name in ("sellevel", "sellevidx", "sellevelrange", "sellevidxrange")},
    **{name: _GRID for name in ("clon", "clat", "clev", "clevidx", "cthickness", "gridarea", "gridindex")},
    **{name: _SIZE for name in ("ngp", "nlev", "size", "missval")},
    **{
        name: _TIME
        for name in (
            "ctimestep", "cdate", "ctime", "cdeltat", "cday", "cmonth", "cyear", "csecond", "cminute", "chour",
        )
    },
    "remove": "removes a variable from CDO's output, so it cannot be used in a formula",
    "rand": "gives random numbers, so it cannot be used in a formula",
    "trimrel": "only trims how precisely the values are stored, so it cannot be used in a formula",
    "trimabs": "only trims how precisely the values are stored, so it cannot be used in a formula",
}

# the kinds of model variable
NAME = "name"
SUM = "sum"
FORMULA = "formula"

# the operators, longest first, as the tokenizer looks for them
_OPERATORS = ("<=>", "==", "!=", "<=", ">=", "&&", "||", "<", ">", "+", "-", "*", "/", "^", "!", "?", ":", "(", ")", ",")
# the levels of the binary operators, loosest first: each is from the left
_LEVELS_OF = (("&&", "||"), ("==", "!=", "<=>", "<", ">", "<=", ">="), ("+", "-"), ("*", "/"))
# a text with none of these in it is one variable, whatever its name
_FORMULA_CHARACTERS = re.compile(r"[\s+\-*/^()<>=!?:&|,;\"]")
_NUMBER = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_WORD = re.compile(r"[A-Za-z0-9_.]+")
# the names that can be given in quotes: those with only characters that CDO's select and chname, the shell
# nctoolkit runs CDO in and nctoolkit's rename take as they are (not +, a space, a comma, a bracket, * or ?,
# nor a letter with an accent)
_QUOTABLE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-@%:=]*")
# what is put after the name a variable is given for CDO's expr (see _aliases)
_ALIAS = "__ov"
# a name in quotes, as Expression.text has it
QUOTED = re.compile(r'"([^"]*)"')
# with more places than this that could be such a name, only all of them and none of them are looked at
_MOST_PLACES = 10


class ExpressionError(ValueError):
    """What is wrong with a formula, and where: text[start:end] is the part
    that is wrong (start == end for something missing, at that place)."""

    def __init__(self, message, text="", start=0, end=None):
        super().__init__(message)
        self.message = message
        self.text = text
        self.start = start
        self.end = start if end is None else end

    def pointer(self):
        """The formula, and a line marking the place that is wrong under it."""
        width = max(1, self.end - self.start)
        return f"{self.text}\n{' ' * self.start}{'^' * width}"


class AmbiguousError(ExpressionError):
    """A model variable that could be a variable of that name, or a calculation from others, as the output holds both."""


class Expression:
    """A model variable, parsed: text is it as CDO is given it (no spaces),
    names the simulation variables it needs (each once, in the order they come),
    kind NAME, SUM or FORMULA, and tree it as nested lists (see evaluate)."""

    def __init__(self, text, names, kind, tree):
        self.text = text
        self.names = names
        self.kind = kind
        self.tree = tree

    def __repr__(self):
        return f"Expression({self.text!r}, kind={self.kind!r}, names={self.names!r})"


class _Token:
    """whole: a variable's name taken as it is (in quotes, or found in the output), never a function or a constant."""

    __slots__ = ("kind", "text", "start", "end", "whole")

    def __init__(self, kind, text, start, end, whole=False):
        self.kind = kind
        self.text = text
        self.start = start
        self.end = end
        self.whole = whole

    def written(self):
        return _in_formula(self.text) if self.whole else self.text


def is_one_name(text):
    """Whether text is one variable, as it is, whatever its name: it has no
    operator, bracket, comma or space in it."""
    text = str(text).strip()
    return (
        bool(text)
        and not _FORMULA_CHARACTERS.search(text)
        and not _NUMBER.fullmatch(text)
        and text not in CONSTANTS
    )


def _in_formula(name):
    """The variable name as a formula has it: in quotes if CDO's expr would read it as anything else."""
    return name if _NAME.fullmatch(name) and name not in CONSTANTS else f'"{name}"'


def _alone(name):
    """The variable name as a text of its own has it."""
    return name if is_one_name(name) else f'"{name}"'


def _quoted(text, i):
    """The token of the name in quotes that starts at text[i]."""
    end = text.find('"', i + 1)
    if end < 0:
        raise ExpressionError("There is a \" with no \" after it.", text, i, i + 1)
    name = text[i + 1:end].strip()
    if not _QUOTABLE.fullmatch(name):
        raise ExpressionError(
            f"A variable named “{name}” cannot be used: CDO and nctoolkit do not take its name. Rename it in the files."
            if name else "There is no name between the quotes.",
            text, i, end + 1,
        )
    return _Token("name", name, i, end + 1, whole=True)


def _tokens(text, whole=()):
    """The tokens of text. whole has the places, (start, end, name), that are a
    variable's name though they could be read otherwise (see _places)."""
    found = []
    named = {start: (end, name) for start, end, name in whole}
    i = 0
    while i < len(text):
        char = text[i]
        if i in named:
            end, name = named[i]
            found.append(_Token("name", name, i, end, whole=True))
            i = end
            continue
        if char == '"':
            found.append(_quoted(text, i))
            i = found[-1].end
            continue
        if char.isspace():
            i += 1
            continue
        if char.isdigit() or (char == "." and i + 1 < len(text) and text[i + 1].isdigit()):
            number = _NUMBER.match(text, i)
            # a number ends where something that is not a letter, a digit, _ or . comes (1e-3 is one)
            following = _WORD.match(text, number.end())
            if following is None:
                found.append(_Token("number", number.group(), i, number.end()))
                i = number.end()
                continue
            word = _WORD.match(text, i)
            word = word if word.end() >= following.end() else following
            whole = text[i:max(word.end(), following.end())]
            word_end = i + len(whole)
            digits = re.match(r"\d+(?:\.\d*)?", whole)
            rest = whole[digits.end():] if digits else ""
            if digits and _NAME.fullmatch(rest) and not re.fullmatch(r"[eE]\d*", rest):
                raise ExpressionError(
                    f"Write {digits.group()}*{rest}, not {whole}: CDO needs a * between a number and a variable.",
                    text, i, word_end,
                )
            raise ExpressionError(f"“{whole}” is not a number.", text, i, word_end)
        name = _NAME.match(text, i)
        if name is not None:
            found.append(_Token("name", name.group(), i, name.end()))
            i = name.end()
            continue
        if text.startswith("**", i):
            raise ExpressionError("Use ^ for powers, not **.", text, i, i + 2)
        operator = next((op for op in _OPERATORS if text.startswith(op, i)), None)
        if operator is not None:
            found.append(_Token("op", operator, i, i + len(operator)))
            i += len(operator)
            continue
        if char == "=":
            raise ExpressionError(
                "Give only the formula, without “=”: OceanVal names the result itself (use == to compare).",
                text, i, i + 1,
            )
        if char == ";":
            raise ExpressionError("Give one formula, without “;”.", text, i, i + 1)
        if char in "&|":
            raise ExpressionError(f"Use {char * 2}, not {char}.", text, i, i + 1)
        raise ExpressionError(f"“{char}” cannot be used in a formula.", text, i, i + 1)
    found.append(_Token("end", "", len(text), len(text)))
    return found


class _Parser:
    def __init__(self, text, whole=()):
        self.text = text
        self.tokens = _tokens(text, whole)
        self.at = 0
        self.names = []

    def peek(self):
        return self.tokens[self.at]

    def take(self):
        token = self.tokens[self.at]
        self.at += 1
        return token

    def fail(self, message, token=None, start=None, end=None):
        token = token or self.peek()
        raise ExpressionError(
            message, self.text, token.start if start is None else start, token.end if end is None else end
        )

    def is_op(self, *ops):
        token = self.peek()
        return token.kind == "op" and token.text in ops

    def whole(self):
        if self.peek().kind == "end":
            self.fail("Give a formula.")
        tree = self.ternary()
        token = self.peek()
        if token.kind != "end":
            self.unexpected(token)
        return tree

    def unexpected(self, token):
        """token where an operator or the end was wanted."""
        before = self.tokens[self.at - 1] if self.at else None
        if token.kind == "op" and token.text == ")":
            self.fail("There is a ) with no ( before it.", token)
        if token.kind == "op" and token.text == "?":
            self.fail("Put brackets around the ?: inside another: CDO cannot tell which is which.", token)
        if token.kind == "op" and token.text == ":":
            self.fail("There is a : with no ? before it.", token)
        if token.kind == "op" and token.text == ",":
            self.fail("A comma can only part the values a function is given.", token)
        if token.kind == "op" and token.text == "(" and before is not None and before.kind == "name":
            self.fail(f"“{before.text}” is not a CDO function.", before, end=token.end)
        if token.kind == "name" and not token.whole and token.text in ("and", "or"):
            self.fail(f"Use {'&&' if token.text == 'and' else '||'}, not “{token.text}”.", token)
        if token.kind == "name" and not token.whole and token.text == "exp":
            self.fail("Use ^ for powers: exp(x) is e to the power of x.", token)
        shown = token.text or "the end"
        prior = before.text if before is not None else ""
        self.fail(f"Put an operator (such as + or *) between “{prior}” and “{shown}”.", token)

    def ternary(self):
        start = self.peek()
        condition = self.binary(0)
        if not self.is_op("?"):
            return condition
        self.take()
        yes = self.binary(0)
        if self.is_op("?"):
            self.fail("Put brackets around the ?: inside another: CDO cannot tell which is which.")
        if not self.is_op(":"):
            self.fail(f"The ? needs a : after “{self.text[start.start:self.peek().start].strip()}”.")
        self.take()
        no = self.binary(0)
        if self.is_op("?"):
            self.fail("Put brackets around the ?: inside another: CDO cannot tell which is which.")
        found = ["if", condition, yes, no]
        if not _has_variable(found):
            # CDO: "expr?expr:expr: no data variable found!"
            self.fail(
                "A ?: needs a variable of the simulation in it: CDO cannot work one out of numbers alone.",
                start=start.start, end=self.tokens[self.at - 1].end,
            )
        return found

    def binary(self, level):
        if level == len(_LEVELS_OF):
            return self.unary()
        left = self.binary(level + 1)
        while self.is_op(*_LEVELS_OF[level]):
            operator = self.take()
            self.operand_after(operator)
            right = self.binary(level + 1)
            left = ["op", operator.text, left, right]
        return left

    def operand_after(self, operator):
        """An operator needs something after it."""
        token = self.peek()
        if token.kind == "end" or (token.kind == "op" and token.text in (")", ",", ":", "?") + _BINARY_ONLY):
            self.fail(f"A {operator.text} needs something on each side.", operator)

    def unary(self):
        token = self.peek()
        if token.kind == "op" and token.text in ("-", "!"):
            self.take()
            self.operand_after(token)
            return ["neg" if token.text == "-" else "not", self.unary()]
        if token.kind == "op" and token.text == "+":
            self.fail("A + needs something on each side.", token)
        if token.kind == "op" and token.text in _BINARY_ONLY:
            self.fail(f"A {token.text} needs something on each side.", token)
        return self.power()

    def power(self):
        base = self.primary()
        if self.is_op("^"):
            operator = self.take()
            self.operand_after(operator)
            return ["op", "^", base, self.unary()]
        return base

    def primary(self):
        token = self.take()
        if token.kind == "number":
            return ["num", float(token.text)]
        if token.kind == "op" and token.text == "(":
            if self.is_op(")"):
                self.fail("There is nothing between ( and ).", start=token.start, end=self.peek().end)
            inner = self.ternary()
            if not self.is_op(")"):
                if self.peek().kind == "end":
                    self.fail("There is a ( with no ) after it.", token)
                self.unexpected(self.peek())
            self.take()
            return inner
        if token.kind == "name":
            if self.is_op("(") and not token.whole:
                return self.call(token)
            if token.text in CONSTANTS and not token.whole:
                return ["const", token.text]
            if token.text == "_ALL_":
                self.fail("_ALL_ cannot be used in a formula: name the variables.", token)
            if token.text not in self.names:
                self.names.append(token.text)
            return ["var", token.text]
        if token.kind == "end":
            self.fail("The formula ends too soon.", token)
        self.at -= 1
        self.unexpected(token)

    def call(self, name):
        function = name.text
        if function in REFUSED:
            self.fail(f"“{function}” {REFUSED[function]}.", name)
        if function not in FUNCTIONS:
            close = difflib.get_close_matches(function.lower(), [f.lower() for f in FUNCTIONS], n=1, cutoff=0.6)
            hint = ""
            if close:
                hint = " Did you mean " + next(f for f in FUNCTIONS if f.lower() == close[0]) + "?"
            if function in CONSTANTS:
                self.fail(f"{function} is a number, not a function.", name)
            self.fail(f"“{function}” is not a function OceanVal can use in a formula.{hint}", name)
        opening = self.take()
        args = []
        if not self.is_op(")"):
            while True:
                if self.peek().kind == "end":
                    self.fail(f"There is a ( with no ) after it, in {function}(.", opening)
                args.append(self.binary(0))
                if self.is_op("?"):
                    self.fail(f"Put brackets around a ?: given to {function}: CDO cannot read it without them.")
                if self.is_op(","):
                    comma = self.take()
                    if self.is_op(")"):
                        self.fail("Give a value after the comma.", comma)
                    continue
                break
        if not self.is_op(")"):
            if self.peek().kind == "end":
                self.fail(f"There is a ( with no ) after it, in {function}(.", opening)
            self.unexpected(self.peek())
        closing = self.take()
        wanted = FUNCTIONS[function]
        if len(args) != wanted:
            self.fail(
                f"{function} takes {wanted} value{'s' if wanted > 1 else ''}, not {len(args)}.",
                name, end=closing.end,
            )
        return ["call", function, args]


# operators that can only be between two values
_BINARY_ONLY = ("*", "/", "^", "==", "!=", "<=>", "<", ">", "<=", ">=", "&&", "||")


def _has_variable(tree):
    if tree[0] == "var":
        return True
    children = tree[2] if tree[0] == "call" else [part for part in tree[1:] if isinstance(part, list)]
    return any(_has_variable(child) for child in children)


def _is_sum(tree):
    if tree[0] == "var":
        return True
    return tree[0] == "op" and tree[1] == "+" and _is_sum(tree[2]) and _is_sum(tree[3])


def _divides_by_zero(tree):
    if tree[0] == "op" and tree[1] == "/" and tree[3] == ["num", 0.0]:
        return True
    if tree[0] == "call" and tree[1] == "mod" and tree[2][1] == ["num", 0.0]:
        return True
    children = tree[2] if tree[0] == "call" else [part for part in tree[1:] if isinstance(part, list)]
    return any(_divides_by_zero(child) for child in children)


def _places(text, available):
    """Where text could have the name of a variable of available that CDO's
    expr would read as something else, as (start, end, name), in order, the
    longest first at each place. Spaces are not looked at ("a - b" is "a-b"),
    nor is what is in quotes."""
    found = []
    quotes = [match.span() for match in re.finditer(r'"[^"]*"?', text)]
    for name in sorted({str(x) for x in available if x is not None}, key=lambda x: (-len(x), x)):
        if _NAME.fullmatch(name) or not _QUOTABLE.fullmatch(name):
            continue
        parts = [re.escape(part) for part in re.split(r"([^A-Za-z0-9_.])", name) if part]
        for match in re.finditer(r"(?<![\w.])(?=" + r"\s*".join(parts) + r"(?![\w.]))", text):
            end = re.compile(r"\s*".join(parts)).match(text, match.start()).end()
            if not any(start < end and match.start() < stop for start, stop in quotes):
                found.append((match.start(), end, name))
    return sorted(found, key=lambda place: (place[0], -place[1]))


def _choices(places):
    """Every way of taking some of places as names, no two of them overlapping, the longest from
    the left first and none of them last; with too many places, only those two."""
    if len(places) > _MOST_PLACES:
        longest, at = [], 0
        for place in places:
            if place[0] >= at:
                longest.append(place)
                at = place[1]
        return [longest, []]
    if not places:
        return [[]]
    first, rest = places[0], places[1:]
    after = [place for place in rest if place[0] >= first[1]]
    return [[first] + others for others in _choices(after)] + _choices(rest)


def _calculation(name):
    """How to write what name would be if it were a calculation, so that it is never read as the name."""
    return re.sub(r"^[\w.]+", lambda match: f"({match.group()})", name)


def parse(text, available=None):
    """The model variable text as an Expression. available, the names of the
    variables of the simulation's output (or of one of its files), says whether
    "a-b" is a variable of that name or a subtraction (see the module's
    description); without it, it is a subtraction. Raises ExpressionError if
    CDO's expr could not work it out, if OceanVal could not use it, or if it
    could mean two things."""
    if not isinstance(text, str):
        raise ExpressionError("Give the model variable as text.", "")
    stripped = text.strip()
    places = _places(stripped, available) if available else []
    if not places:
        return _parse(stripped)
    available = {str(x) for x in available}
    choices = _choices(places)
    possible = {}
    for whole in choices:
        try:
            found = _parse(stripped, whole)
        except ExpressionError:
            continue
        if all(name in available for name in found.names):
            possible.setdefault(found.text, (found, whole))
    if len(possible) == 1:
        return next(iter(possible.values()))[0]
    if not possible:
        # something it needs is not there: the names that are, whole, so that what is not is told
        return _parse(stripped, choices[0])
    # a place that is a name in one reading and not in another
    readings = [set(whole) for _, whole in possible.values()]
    start, end, name = next(
        place for place in places if any(place in one for one in readings) and any(place not in one for one in readings)
    )
    raise AmbiguousError(
        f"“{name}” could be the variable of that name or a calculation, as the simulation has the variables for both. "
        f'Write "{name}", with the quotes, for the variable, or {_calculation(name)} for the calculation.',
        stripped, start, end,
    )


def parse_among(text, outputs):
    """parse for a simulation whose output is in several kinds of files, outputs
    the names of the variables of each: a variable or a formula is read from one
    of them, so it means what it means in those holding all of it. Raises
    AmbiguousError if that is not the same in all."""
    outputs = [list(names) for names in outputs]
    readings, held = {}, []
    for names in outputs:
        try:
            found = parse(text, names)
        except AmbiguousError:
            raise
        except ExpressionError:
            continue
        if set(found.names) <= set(names):
            readings.setdefault(found.text, found)
            held += names
    if len(readings) == 1:
        return next(iter(readings.values()))
    # two readings, which parse says of them together; or in none of the kinds of files, for what is missing
    return parse(text, held or [name for names in outputs for name in names])


def _parse(stripped, whole=()):
    if not whole and is_one_name(stripped):
        return Expression(stripped, [stripped], NAME, ["var", stripped])
    parser = _Parser(stripped, whole)
    tree = parser.whole()
    if not parser.names:
        raise ExpressionError(
            "The formula has no variable of the simulation in it.", stripped, 0, len(stripped)
        )
    if _divides_by_zero(tree):
        raise ExpressionError("The formula divides by 0, which would make every value missing.", stripped, 0, len(stripped))
    names = parser.names
    if tree[0] == "var":
        # a name in brackets, in quotes, or with spaces round it
        return Expression(_alone(names[0]), names, NAME, tree)
    if _is_sum(tree) and len(_sum_names(tree)) == len(names):
        # each name once: a+a is a formula (2a)
        return Expression(sum_of(_sum_names(tree)), names, SUM, tree)
    return Expression("".join(token.written() for token in parser.tokens), names, FORMULA, tree)


def sum_of(names):
    """The model variable that is the sum of the variables names (or the one there is)."""
    names = list(names)
    return _alone(names[0]) if len(names) == 1 else "+".join(_in_formula(name) for name in names)


def written(name, available=None):
    """The variable name as a model variable that parse(..., available) reads as
    it: as it is wherever that is clear, else in quotes."""
    name = str(name)
    try:
        if parse(name, available or [name]).names == [name] and problem(name) is None:
            return name
    except ExpressionError:
        pass
    return _alone(name)


def kept(text, found):
    """The model variable text, which parse read as found with the names of the
    output, as a script or a saved choice has it: without spaces, with a name such
    as siconc-t as it was given, or in quotes if it can only be read by looking at
    the output (chl-2m, which is no formula)."""
    return found.text if problem(text) is not None else parse(text).text


def quotes_hint(text):
    """What to add to the message of a text that cannot be parsed, if it could
    be the name of a variable: how to give it, or ""."""
    text = str(text).strip()
    return f' If it is the name of a variable, write it in quotes: "{text}".' if _QUOTABLE.fullmatch(text) else ""


def shown(text):
    """The model variable text for people to read: its variables named as the
    simulation's files name them, without the quotes parse gives them."""
    return str(text).replace('"', "")


def _sum_names(tree):
    if tree[0] == "var":
        return [tree[1]]
    return _sum_names(tree[2]) + _sum_names(tree[3])


def problem(text, available=None):
    """What is wrong with the model variable text, as ExpressionError, or None. This and the
    functions below take available as parse does."""
    try:
        parse(text, available)
    except ExpressionError as error:
        return error
    return None


def _legacy(text):
    # how a model variable was read before formulas: names joined by +
    return [name.strip() for name in str(text).split("+") if name.strip()]


def names(text, available=None):
    """The simulation variables the model variable text needs, each once, in
    the order they come. Never raises: a text that cannot be parsed is read as
    names joined by "+", as it was before formulas."""
    try:
        return parse(text, available).names
    except ExpressionError:
        return _legacy(text)


def kind(text, available=None):
    """NAME, SUM or FORMULA (a text that cannot be parsed is a SUM if it has a
    + in it, else a NAME, as it was read before formulas)."""
    try:
        return parse(text, available).kind
    except ExpressionError:
        return SUM if len(_legacy(text)) > 1 else NAME


def normalise(text, available=None):
    """The model variable text as CDO is given it, without spaces ("a + b" is
    "a+b"). A text that cannot be parsed has its names joined by "+"."""
    try:
        return parse(text, available).text
    except ExpressionError:
        return "+".join(_legacy(text))


def tidied(text, available=None):
    """The model variable text as a form keeps it: without spaces if it can be
    parsed, else as it was typed (without the spaces at its ends), so a
    formula half typed is not changed under the user."""
    try:
        return parse(text, available).text
    except ExpressionError:
        return str(text).strip()


def tree(text, available=None):
    """The model variable text as nested lists (see evaluate); a text that
    cannot be parsed is the sum of its names."""
    try:
        return parse(text, available).tree
    except ExpressionError:
        found = [["var", name] for name in _legacy(text)]
        total = found[0] if found else ["num", 0.0]
        for part in found[1:]:
            total = ["op", "+", total, part]
        return total


def _aliases(expressions, targets):
    """{variable: the name CDO's expr is given for it} for each variable of
    expressions whose own name it could not read: "_" for each character it
    cannot take, and _ALIAS after it, so that siconc-t is never taken for a
    siconc_t the files hold beside it; with a number if that is in the
    expressions too, or one of targets, the variables worked out."""
    names = list(dict.fromkeys(name for found in expressions for name in found.names))
    taken = set(names) | set(targets)
    aliases = {}
    for name in names:
        if _in_formula(name) == name:
            continue
        plain = re.sub(r"[^A-Za-z0-9_.]", "_", name if re.match(r"[A-Za-z_]", name) else f"v_{name}")
        alias = plain = f"{plain}{_ALIAS}"
        number = 2
        while alias in taken:
            alias = f"{plain}_{number}"
            number += 1
        taken.add(alias)
        aliases[name] = alias
    return aliases


def cdo_operator(target, text, append=False):
    """The CDO operator that works out the model variable text as a variable
    named target: -expr (-aexpr, keeping the variables, if append), quoted for
    the shell nctoolkit runs CDO in. The formula has no spaces (nctoolkit splits
    commands at them) and cannot have a quote in it. A variable CDO's expr cannot
    name (siconc-t) is renamed for it first, by a -chname chained before it, and
    given its own name back if it is kept. text is as parse gives it (its text),
    if it was read with the names of the output."""
    return cdo_operator_many([(target, text)], append)


def cdo_operator_many(pairs, append=False):
    """The CDO operator that works out several model variables at once, each
    as the variable it is paired with: pairs of (target, text), in one -expr
    (-aexpr if append), quoted as cdo_operator's is."""
    pairs = [(target, normalise(text)) for target, text in pairs]
    expressions = []
    for _, text in pairs:
        with contextlib.suppress(ExpressionError):
            expressions.append(parse(text))
    aliases = _aliases(expressions, [target for target, _ in pairs])
    formulas = "".join(
        f"{target}={re.sub(QUOTED, lambda match: aliases.get(match.group(1), match.group(1)), text)};" for target, text in pairs
    )
    command = f"-{'aexpr' if append else 'expr'},'{formulas}'"
    if aliases:
        command = f"{command} -chname," + ",".join(f"{name},{alias}" for name, alias in aliases.items())
        if append:
            command = "-chname," + ",".join(f"{alias},{name}" for name, alias in aliases.items()) + f" {command}"
    return command


def describe(text):
    """A line saying what the model variable text is made of: "" for one
    variable, "Sum of a, b" or "Expression based on a, b"."""
    try:
        found = parse(text)
    except ExpressionError:
        return ""
    if found.kind == NAME:
        return ""
    return f"{'Sum of' if found.kind == SUM else 'Expression based on'} {', '.join(found.names)}"


def tables():
    """What the window's own reading of a formula (OceanValGUI.expression)
    needs to know, so the lists are written once: the functions, the
    constants and the functions refused, with why."""
    return {"functions": FUNCTIONS, "constants": sorted(CONSTANTS), "refused": REFUSED}


# ---- working a formula out on values, as CDO would ----


def evaluate(tree, values):
    """The formula tree (see parse) worked out with numpy on values ({name:
    array}), as CDO's expr works it out: a value missing (NaN) in any variable a
    value depends on is missing, comparisons and logic give 1 or 0, and
    anything not finite (x/0, ln(0)) is missing; but 0 times anything is 0, a
    missing value too, as CDO multiplies. A ?: is missing where its condition
    is, and otherwise the value it chooses. The arrays broadcast."""
    import numpy as np

    def finite(array):
        array = np.asarray(array, dtype="float64")
        return np.where(np.isfinite(array), array, np.nan)

    def truth(array):
        return np.where(np.isnan(array), np.nan, (array != 0).astype("float64"))

    def both(a, b, result):
        return np.where(np.isnan(a) | np.isnan(b), np.nan, np.asarray(result, dtype="float64"))

    def walk(node):
        what = node[0]
        if what == "num":
            return np.float64(node[1])
        if what == "const":
            return np.float64(CONSTANTS[node[1]])
        if what == "var":
            return finite(values[node[1]])
        if what == "neg":
            return -walk(node[1])
        if what == "not":
            inner = walk(node[1])
            return np.where(np.isnan(inner), np.nan, (inner == 0).astype("float64"))
        if what == "if":
            condition, yes, no = walk(node[1]), walk(node[2]), walk(node[3])
            return np.where(np.isnan(condition), np.nan, np.where(condition != 0, yes, no))
        if what == "op":
            operator, a, b = node[1], walk(node[2]), walk(node[3])
            with np.errstate(all="ignore"):
                if operator == "+":
                    return finite(a + b)
                if operator == "-":
                    return finite(a - b)
                if operator == "*":
                    return np.where((a == 0) | (b == 0), 0.0, finite(a * b))
                if operator == "/":
                    return finite(np.where(b == 0, np.nan, a / np.where(b == 0, 1.0, b)))
                if operator == "^":
                    return finite(both(a, b, np.power(a, b)))
                if operator == "<=>":
                    return both(a, b, np.sign(a - b))
                compare = {
                    "==": np.equal, "!=": np.not_equal, "<": np.less, ">": np.greater,
                    "<=": np.less_equal, ">=": np.greater_equal,
                }
                if operator in compare:
                    return both(a, b, compare[operator](a, b))
                if operator == "&&":
                    return both(a, b, (a != 0) & (b != 0))
                if operator == "||":
                    return both(a, b, (a != 0) | (b != 0))
            raise ValueError(f"Unknown operator {operator}")
        if what == "call":
            name, args = node[1], [walk(arg) for arg in node[2]]
            with np.errstate(all="ignore"):
                if name == "isMissval":
                    return np.isnan(args[0]).astype("float64")
                one = {
                    "abs": np.abs, "floor": np.floor, "ceil": np.ceil, "sqr": np.square, "sqrt": np.sqrt,
                    "exp": np.exp, "ln": np.log, "log10": np.log10, "sin": np.sin, "cos": np.cos,
                    "tan": np.tan, "asin": np.arcsin, "acos": np.arccos, "atan": np.arctan, "sinh": np.sinh,
                    "cosh": np.cosh, "tanh": np.tanh, "asinh": np.arcsinh, "acosh": np.arccosh,
                    "atanh": np.arctanh, "rad": np.radians, "deg": np.degrees,
                    "float": lambda x: x.astype("float32").astype("float64") if hasattr(x, "astype") else np.float64(np.float32(x)),
                    "int": np.trunc,
                    # C's lround: halves away from 0
                    "nint": lambda x: np.sign(x) * np.floor(np.abs(x) + 0.5),
                }
                if name in one:
                    return finite(one[name](args[0]))
                two = {
                    "mod": np.fmod, "pow": np.power, "hypot": np.hypot, "atan2": np.arctan2,
                    "min": np.minimum, "max": np.maximum,
                }
                if name in two:
                    return finite(both(args[0], args[1], two[name](args[0], args[1])))
            raise ValueError(f"Unknown function {name}")
        raise ValueError(f"Unknown part of a formula: {what}")

    try:
        return walk(tree)
    finally:
        # walk refers to itself, so it is freed only when the garbage collector runs, and what it
        # holds with it: let go of the arrays now (a loop over time steps kept gigabytes of them)
        values = None
