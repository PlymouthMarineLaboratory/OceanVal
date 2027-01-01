"""oceanval.model_expr: a model variable as one name, a sum or a formula in
the language of CDO's expr, checked as CDO reads it, and the window's own
reading of it (OceanValGUI.expression in gui.js), which must say the same."""

import itertools
import json
import os
import random
import shutil
import subprocess
import sys

import numpy as np
import pytest
import xarray as xr

from oceanval import model_expr as me

GUI_JS = os.path.join(os.path.dirname(me.__file__), "data", "gui.js")


class TestWhatIsParsed:
    @pytest.mark.parametrize(
        "text, kind, names, normalised",
        [
            ("P1_Chl", me.NAME, ["P1_Chl"], "P1_Chl"),
            (" P1_Chl ", me.NAME, ["P1_Chl"], "P1_Chl"),
            ("(P1_Chl)", me.NAME, ["P1_Chl"], "P1_Chl"),
            # a text with no operator in it is one variable, whatever its name, as before formulas
            ("2d_sst", me.NAME, ["2d_sst"], "2d_sst"),
            ("odd.name", me.NAME, ["odd.name"], "odd.name"),
            ("P1_Chl+P2_Chl", me.SUM, ["P1_Chl", "P2_Chl"], "P1_Chl+P2_Chl"),
            (" P1_Chl + P2_Chl ", me.SUM, ["P1_Chl", "P2_Chl"], "P1_Chl+P2_Chl"),
            ("(a + b) + c", me.SUM, ["a", "b", "c"], "a+b+c"),
            ("a.b+c", me.SUM, ["a.b", "c"], "a.b+c"),
            ("P1_Chl+2*P2_Chl", me.FORMULA, ["P1_Chl", "P2_Chl"], "P1_Chl+2*P2_Chl"),
            ("P1_Chl + 2 * P2_Chl", me.FORMULA, ["P1_Chl", "P2_Chl"], "P1_Chl+2*P2_Chl"),
            ("(N3_n+N4_n)/2", me.FORMULA, ["N3_n", "N4_n"], "(N3_n+N4_n)/2"),
            # a name twice is not a sum of the names
            ("a+a", me.FORMULA, ["a"], "a+a"),
            ("a-b", me.FORMULA, ["a", "b"], "a-b"),
            ("max(thetao, 0)", me.FORMULA, ["thetao"], "max(thetao,0)"),
            ("a > 0.5 ? a : 0", me.FORMULA, ["a"], "a>0.5?a:0"),
            ("isMissval(a) ? 0 : a", me.FORMULA, ["a"], "isMissval(a)?0:a"),
            ("-a^2", me.FORMULA, ["a"], "-a^2"),
            ("a*-b", me.FORMULA, ["a", "b"], "a*-b"),
            ("a--b", me.FORMULA, ["a", "b"], "a--b"),
            (".5*a+1e-3*b+1.5E+3*c+5.*d", me.FORMULA, ["a", "b", "c", "d"], ".5*a+1e-3*b+1.5E+3*c+5.*d"),
            ("a*M_PI/M_E", me.FORMULA, ["a"], "a*M_PI/M_E"),
            # a variable named as a function is a variable, unless it is called
            ("min(min, ln)", me.FORMULA, ["min", "ln"], "min(min,ln)"),
            ("x ? (y ? 1 : 2) : z", me.FORMULA, ["x", "y", "z"], "x?(y?1:2):z"),
            ("(x ? y : z) ? 1 : 2", me.FORMULA, ["x", "y", "z"], "(x?y:z)?1:2"),
            ("1 ? x : 2", me.FORMULA, ["x"], "1?x:2"),
        ],
    )
    def test_it_is_read_as_cdo_reads_it(self, text, kind, names, normalised):
        found = me.parse(text)
        assert (found.kind, found.names, found.text) == (kind, names, normalised)
        assert me.kind(text) == kind and me.names(text) == names and me.normalise(text) == normalised

    @pytest.mark.parametrize(
        "text, words, where",
        [
            ("", "Give a formula", (0, 0)),
            ("P1_Chl+", "A + needs something on each side", (6, 7)),
            ("+P1_Chl", "A + needs something on each side", (0, 1)),
            ("a*", "A * needs something on each side", (1, 2)),
            ("a+*b", "A + needs something on each side", (1, 2)),
            ("2.5x*a", "Write 2.5*x, not 2.5x", (0, 4)),
            ("1e-3x", "“1e-3x” is not a number", (0, 5)),
            ("P1_Chl**2", "Use ^ for powers, not **", (6, 8)),
            ("a and b", "Use &&, not “and”", (2, 5)),
            ("a or b", "Use ||, not “or”", (2, 4)),
            ("a & b", "Use &&, not &", (2, 3)),
            ("a | b", "Use ||, not |", (2, 3)),
            ("a exp 2", "Use ^ for powers", (2, 5)),
            ("2P1_Chl*a", "Write 2*P1_Chl, not 2P1_Chl", (0, 7)),
            ("5e*x", "“5e” is not a number", (0, 2)),
            ("1.2.3*x", "“1.2.3” is not a number", (0, 5)),
            ("(a+b", "There is a ( with no ) after it", (0, 1)),
            ("a+b)", "There is a ) with no ( before it", (3, 4)),
            ("()", "There is nothing between ( and )", (0, 2)),
            ("a b", "Put an operator (such as + or *) between “a” and “b”", (2, 3)),
            ("a,b", "A comma can only part the values a function is given", (1, 2)),
            ("a:b", "There is a : with no ? before it", (1, 2)),
            ("a?b", "The ? needs a :", (3, 3)),
            ("x?y?1:2:z", "Put brackets around the ?: inside another", (3, 4)),
            ("x?y:z?1:2", "Put brackets around the ?: inside another", (5, 6)),
            ("max(x?1:2,y)", "Put brackets around a ?: given to max", (5, 6)),
            ("1?2:x*0+3", None, None),
            ("1?2:3", "A ?: needs a variable of the simulation in it", (0, 5)),
            ("max(a)", "max takes 2 values, not 1", (0, 6)),
            ("max(a,b,c)", "max takes 2 values, not 3", (0, 10)),
            ("abs()", "abs takes 1 value, not 0", (0, 5)),
            ("max(a,)", "Give a value after the comma", (5, 6)),
            ("fldmean(a)", "“fldmean” works out a statistic over the grid", (0, 7)),
            ("vertmean(a)", "“vertmean” works out a statistic over the levels", (0, 8)),
            ("zonmean(a)", "“zonmean” works out a statistic over each line of latitude", (0, 7)),
            ("sellevel(a,1)", "“sellevel” chooses levels", (0, 8)),
            ("clat(a)", "“clat” gives the grid's coordinates", (0, 4)),
            ("missval(a)", "“missval” gives a property of a variable", (0, 7)),
            ("a*cyear()", "“cyear” depends on the time step", (2, 7)),
            ("remove(a)", "“remove” removes a variable", (0, 6)),
            ("a+rand(a)", "“rand” gives random numbers", (2, 6)),
            ("foo(a)", "“foo” is not a function OceanVal can use in a formula. Did you mean floor?", (0, 3)),
            ("ABS(a)", "Did you mean abs?", (0, 3)),
            ("x(y)", "“x” is not a function OceanVal can use", (0, 1)),
            ("M_PI(a)", "M_PI is a number, not a function", (0, 4)),
            ("a=b", "Give only the formula, without “=”", (1, 2)),
            ("v=a;", "Give only the formula, without “=”", (1, 2)),
            ("a;b", "Give one formula, without “;”", (1, 2)),
            ("a%b*2", "“%” cannot be used in a formula", (1, 2)),
            ("_ALL_*2", "_ALL_ cannot be used in a formula", (0, 5)),
            ("1+2", "The formula has no variable of the simulation in it", (0, 3)),
            ("M_PI", "The formula has no variable of the simulation in it", (0, 4)),
            ("2", "The formula has no variable of the simulation in it", (0, 1)),
            ("a/0", "The formula divides by 0", (0, 3)),
            ("mod(a,0)", "The formula divides by 0", (0, 8)),
        ],
    )
    def test_what_cdo_could_not_work_out_is_refused_saying_why_and_where(self, text, words, where):
        if words is None:
            me.parse(text)
            return
        with pytest.raises(me.ExpressionError) as caught:
            me.parse(text)
        assert words in caught.value.message
        assert (caught.value.start, caught.value.end) == where
        assert me.problem(text).message == caught.value.message

    def test_the_place_that_is_wrong_is_marked(self):
        error = me.problem("P1_Chl+2*")
        assert error.pointer() == "P1_Chl+2*\n        ^"

    def test_a_text_that_cannot_be_parsed_is_read_as_before(self):
        # the helpers never raise: what cannot be parsed is names joined by +, as before formulas
        assert me.names("a+(b") == ["a", "(b"]
        assert me.kind("a+(b") == me.SUM
        assert me.normalise(" a + (b ") == "a+(b"
        assert me.tidied(" max(a, ") == "max(a,"
        assert me.tidied(" a + b ") == "a+b"
        assert me.tree("a+b") == ["op", "+", ["var", "a"], ["var", "b"]]

    def test_the_operator_for_cdo_is_quoted_and_has_no_spaces(self):
        # nctoolkit runs CDO in a shell and splits commands at spaces
        assert me.cdo_operator("total", "P1_Chl + 2 * P2_Chl") == "-expr,'total=P1_Chl+2*P2_Chl;'"
        assert me.cdo_operator("chl", "a+b", append=True) == "-aexpr,'chl=a+b;'"
        assert me.cdo_operator("v", "a > 0 ? a : 0") == "-expr,'v=a>0?a:0;'"

    def test_what_it_is_made_of_is_said(self):
        assert me.describe("P1_Chl") == ""
        assert me.describe("P1_Chl+P2_Chl") == "Sum of P1_Chl, P2_Chl"
        assert me.describe("P1_Chl+2*P2_Chl") == "Expression based on P1_Chl, P2_Chl"
        assert me.describe("P1_Chl+") == ""

    def test_the_tables_the_window_reads_are_json(self):
        tables = json.loads(json.dumps(me.tables()))
        assert tables["functions"]["max"] == 2 and tables["functions"]["sqrt"] == 1
        assert "fldmean" in tables["refused"] and tables["constants"] == ["M_E", "M_PI"]
        assert not set(tables["functions"]) & set(tables["refused"])


class TestWorkingItOut:
    """evaluate works a formula out on values as CDO's expr does."""

    def values(self):
        return {"a": np.array([np.nan, 0.0, 2.0, 3.0]), "b": np.array([1.0, np.nan, 0.0, 2.0])}

    def work_out(self, text):
        return me.evaluate(me.parse(text).tree, self.values())

    def test_a_missing_value_in_a_variable_is_missing(self):
        np.testing.assert_array_equal(self.work_out("a+b"), [np.nan, np.nan, 2.0, 5.0])
        np.testing.assert_array_equal(self.work_out("a>b"), [np.nan, np.nan, 1.0, 1.0])
        np.testing.assert_array_equal(self.work_out("max(a,b)"), [np.nan, np.nan, 2.0, 3.0])
        np.testing.assert_array_equal(self.work_out("a^0"), [np.nan, 1.0, 1.0, 1.0])

    def test_nought_times_anything_is_nought(self):
        # as CDO multiplies: 0 times a missing value is 0
        np.testing.assert_array_equal(self.work_out("a*b"), [np.nan, 0.0, 0.0, 6.0])

    def test_a_division_by_nought_is_missing(self):
        np.testing.assert_array_equal(self.work_out("a/b"), [np.nan, np.nan, np.nan, 1.5])

    def test_a_ternary_is_missing_only_where_its_condition_or_its_choice_is(self):
        np.testing.assert_array_equal(self.work_out("b?a:7"), [np.nan, np.nan, 7.0, 3.0])
        np.testing.assert_array_equal(self.work_out("isMissval(a)?0:a"), [0.0, 0.0, 2.0, 3.0])

    def test_logic_gives_one_or_nought(self):
        np.testing.assert_array_equal(self.work_out("!a"), [np.nan, 1.0, 0.0, 0.0])
        np.testing.assert_array_equal(self.work_out("a&&b"), [np.nan, np.nan, 0.0, 1.0])
        np.testing.assert_array_equal(self.work_out("a<=>b"), [np.nan, np.nan, 1.0, 1.0])

    def test_precedence_is_cdos(self):
        values = {"a": np.array([2.0]), "b": np.array([1.0]), "c": np.array([0.0])}
        work_out = lambda text: float(me.evaluate(me.parse(text).tree, values)[0])  # noqa: E731
        assert work_out("-a^2") == -4.0
        assert work_out("a^b^a") == 2.0
        # the comparisons are one level, from the left
        assert work_out("a<b==c") == 1.0
        assert work_out("b==a<b") == 1.0
        # && and || are one level, from the left
        assert work_out("b||b&&c") == 0.0
        assert work_out("!c*a") == 2.0


def _cdo():
    return shutil.which("cdo")


def _render(tree):
    """tree written with as few brackets as CDO's precedence needs, so that a
    precedence OceanVal had wrong would read otherwise in CDO."""
    level = {op: index for index, ops in enumerate(me._LEVELS_OF) for op in ops}

    def tightness(node):
        if node[0] == "if":
            return -1
        if node[0] == "op":
            return 10 if node[1] == "^" else level[node[1]]
        if node[0] in ("neg", "not"):
            return 9
        return 11

    def write(node):
        kind = node[0]
        if kind == "num":
            return repr(node[1])
        if kind in ("var", "const"):
            return node[1]
        if kind == "call":
            return f"{node[1]}({','.join(('(' + write(a) + ')') if tightness(a) < 0 else write(a) for a in node[2])})"
        if kind in ("neg", "not"):
            inner = write(node[1])
            return ("-" if kind == "neg" else "!") + (f"({inner})" if tightness(node[1]) < 9 else inner)
        if kind == "if":
            parts = [f"({write(part)})" if tightness(part) < 0 else write(part) for part in node[1:]]
            return f"{parts[0]}?{parts[1]}:{parts[2]}"
        operator, left, right = node[1], node[2], node[3]
        own = tightness(node)
        a, b = write(left), write(right)
        if operator == "^":
            a = f"({a})" if tightness(left) <= 10 else a
            b = f"({b})" if tightness(right) < 9 else b
        else:
            a = f"({a})" if tightness(left) < own else a
            b = f"({b})" if tightness(right) <= own else b
        return f"{a}{operator}{b}"

    return write(tree)


def _random_tree(depth, rng):
    # no function or power that can fail on a value (sqrt(-1), ln(0), 0^-1): those give a NaN
    # CDO itself treats unevenly, which is not what is checked here
    operators = [op for ops in me._LEVELS_OF for op in ops]
    one = ["abs", "floor", "ceil", "int", "nint", "sqr", "sin", "cos", "atan", "tanh", "rad", "deg", "isMissval", "float"]
    two = ["mod", "min", "max", "hypot", "atan2"]
    pick = rng.random()
    if depth == 0 or pick < 0.2:
        leaf = rng.random()
        if leaf < 0.6:
            return ["var", rng.choice("xyz")]
        if leaf < 0.7:
            return ["const", rng.choice(["M_PI", "M_E"])]
        return ["num", rng.choice([0.0, 0.5, 1.0, 2.0, 3.0])]
    if pick < 0.55:
        return ["op", rng.choice(operators), _random_tree(depth - 1, rng), _random_tree(depth - 1, rng)]
    if pick < 0.6:
        return ["op", "^", _random_tree(depth - 1, rng), ["num", rng.choice([2.0, 3.0])]]
    if pick < 0.7:
        return [rng.choice(["neg", "not"]), _random_tree(depth - 1, rng)]
    if pick < 0.8:
        return ["if", _random_tree(depth - 1, rng), _random_tree(depth - 1, rng), _random_tree(depth - 1, rng)]
    if pick < 0.9:
        return ["call", rng.choice(one), [_random_tree(depth - 1, rng)]]
    return ["call", rng.choice(two), [_random_tree(depth - 1, rng), _random_tree(depth - 1, rng)]]


@pytest.mark.skipif(_cdo() is None, reason="CDO is not installed")
class TestItKeepsNothing:
    def test_the_arrays_are_let_go_of_without_the_garbage_collector(self):
        """evaluate()'s inner function refers to itself, so it waits for the
        garbage collector: it must not hold the arrays until then (a loop over
        time steps kept gigabytes of them)"""
        import gc
        import weakref

        values = {"a": np.arange(6.0), "b": np.ones(6)}
        kept = [weakref.ref(array) for array in values.values()]
        gc.collect()
        gc.disable()
        try:
            found = me.evaluate(me.tree("a+b"), values)
            del values
            still = [ref() is not None for ref in kept]
        finally:
            gc.enable()

        assert found.tolist() == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        assert still == [False, False]


class TestTheSameAsCDO:
    """Random formulas, written with as few brackets as OceanVal's precedence
    needs, are worked out by CDO itself and by evaluate on every combination
    of values (missing ones too): they must agree, so the grammar's precedence
    and evaluate are CDO's."""

    COUNT = 120

    def test_cdo_works_them_out_as_oceanval_does(self, tmp_path):
        values = [np.nan, -2.0, 0.0, 0.5, 1.0, 2.5]
        combos = np.array(list(itertools.product(values, repeat=3)))
        ds = xr.Dataset(
            {name: (("lat", "lon"), combos[:, i][None, :]) for i, name in enumerate("xyz")},
            coords={"lat": [0.0], "lon": np.arange(len(combos), dtype=float)},
        )
        for name in "xyz":
            ds[name].encoding["_FillValue"] = 1e20
        source = tmp_path / "values.nc"
        ds.to_netcdf(source)
        given = {name: ds[name].values.ravel() for name in "xyz"}
        rng = random.Random(20261109)
        checked = 0
        while checked < self.COUNT:
            text = _render(_random_tree(3, rng))
            try:
                found = me.parse(text)
            except me.ExpressionError as error:
                # numbers alone, which CDO refuses too
                assert "variable" in error.message or "divides by 0" in error.message, (text, error.message)
                continue
            out = tmp_path / "out.nc"
            done = subprocess.run(
                ["cdo", "-s", "-O", "-b", "F64", f"-expr,v={found.text};", str(source), str(out)],
                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
            )
            assert done.returncode == 0, (text, done.stderr)
            with xr.open_dataset(out) as result:
                cdo_values = result.v.values.ravel().astype("float64")
            ours = me.evaluate(found.tree, given)
            same = np.isclose(cdo_values, ours, rtol=1e-4, atol=1e-5, equal_nan=True)
            assert same.all(), (text, combos[~same][:3], cdo_values[~same][:3], ours[~same][:3])
            checked += 1


def _node():
    return shutil.which("node")


# (text, the names of the output's variables, the text it is read as, its names, its kind)
READINGS = [
    # no output given, or none with such a name: a subtraction, as it always was
    ("a-b", None, "a-b", ["a", "b"], me.FORMULA),
    ("a - b", ["a", "b", "a_b"], "a-b", ["a", "b"], me.FORMULA),
    ("thetao-273.15", ["thetao", "siconc-t"], "thetao-273.15", ["thetao"], me.FORMULA),
    # a name the output has is taken whole, in a longer formula too
    ("siconc-t", ["siconc-t", "x"], '"siconc-t"', ["siconc-t"], me.NAME),
    ("siconc-t", ["siconc-t", "siconc"], '"siconc-t"', ["siconc-t"], me.NAME),
    ("siconc-t*100", ["siconc-t"], '"siconc-t"*100', ["siconc-t"], me.FORMULA),
    ("siconc-t + x", ["siconc-t", "x"], '"siconc-t"+x', ["siconc-t", "x"], me.SUM),
    ("x-siconc-t", ["siconc-t", "x"], 'x-"siconc-t"', ["x", "siconc-t"], me.FORMULA),
    ("max(a-b,0)", ["a-b"], 'max("a-b",0)', ["a-b"], me.FORMULA),
    ("a-b-c", ["a-b", "a-b-c"], '"a-b-c"', ["a-b-c"], me.NAME),
    ("a-b-c", ["a-b", "b-c", "c"], '"a-b"-c', ["a-b", "c"], me.FORMULA),
    # only a whole name: not part of a longer one, or of a number
    ("xa-b", ["a-b", "xa", "b"], "xa-b", ["xa", "b"], me.FORMULA),
    ("1e-3*x", ["e-3", "x"], "1e-3*x", ["x"], me.FORMULA),
    # "-" and "_" are two variables, never mixed up
    ("siconc-t-siconc_t", ["siconc-t", "siconc_t"], '"siconc-t"-siconc_t', ["siconc-t", "siconc_t"], me.FORMULA),
    ("siconc_t", ["siconc-t", "siconc_t"], "siconc_t", ["siconc_t"], me.NAME),
    # what is missing is told with the names that are there
    ("siconc-t+y", ["siconc-t"], '"siconc-t"+y', ["siconc-t", "y"], me.SUM),
    # either can always be written, whatever the output has
    ('"a-b"', ["a", "b", "a-b"], '"a-b"', ["a-b"], me.NAME),
    ('"a-b"*2', None, '"a-b"*2', ["a-b"], me.FORMULA),
    ("(a)-b", ["a", "b", "a-b"], "(a)-b", ["a", "b"], me.FORMULA),
    ('"thetao"', None, "thetao", ["thetao"], me.NAME),
    # the other names CDO's expr cannot take
    ("chl-2m", ["chl-2m"], '"chl-2m"', ["chl-2m"], me.NAME),
    ("2x*3", ["2x"], '"2x"*3', ["2x"], me.FORMULA),
    ("a:b+x", ["a:b", "x"], '"a:b"+x', ["a:b", "x"], me.SUM),
    ('"M_E"*2', None, '"M_E"*2', ["M_E"], me.FORMULA),
]
# both readings are possible: refused, with the place of the name
AMBIGUOUS = [
    ("a-b", ["a", "b", "a-b"], (0, 3)),
    ("a - b", ["a", "b", "a-b"], (0, 5)),
    ("2*(a-b)", ["a", "b", "a-b"], (3, 6)),
    ("chl-1", ["chl", "chl-1"], (0, 5)),
    ("a-b-c", ["a", "b-c", "a-b", "c"], (0, 3)),
]


class TestNamesWithAHyphen:
    """a-b is a variable of that name if the output has one, else a subtraction."""

    @pytest.mark.parametrize("text, available, read, names, kind", READINGS)
    def test_the_output_says_which_it_is(self, text, available, read, names, kind):
        found = me.parse(text, available)
        assert (found.text, found.names, found.kind) == (read, names, kind)
        # read again, with the output's names or without, it is the same
        for again in (me.parse(read), me.parse(read, available)):
            assert (again.text, again.names, again.kind, again.tree) == (found.text, found.names, found.kind, found.tree)

    @pytest.mark.parametrize("text, available, where", AMBIGUOUS)
    def test_what_could_be_either_is_refused_saying_how_to_write_each(self, text, available, where):
        with pytest.raises(me.AmbiguousError) as error:
            me.parse(text, available)
        assert (error.value.start, error.value.end) == where
        assert "with the quotes, for the variable" in error.value.message

    def test_the_message_gives_two_texts_that_are_each_read_one_way(self):
        message = me.problem("a-b", ["a", "b", "a-b"]).message
        assert '"a-b"' in message and "(a)-b" in message
        assert me.names('"a-b"', ["a", "b", "a-b"]) == ["a-b"]
        assert me.names("(a)-b", ["a", "b", "a-b"]) == ["a", "b"]

    def test_the_kinds_of_files_are_looked_at_one_by_one(self):
        # a and b are not in one file, so cannot be subtracted: a-b is the variable
        assert me.parse_among("a-b", [["a"], ["b"], ["a-b"]]).names == ["a-b"]
        assert me.parse_among("a-b", [["a", "b"], ["x"]]).names == ["a", "b"]
        with pytest.raises(me.AmbiguousError):
            me.parse_among("a-b", [["a", "b"], ["a-b"]])
        # in none: what is missing can be told
        assert me.parse_among("siconc-t+y", [["siconc-t"], ["x"]]).names == ["siconc-t", "y"]

    def test_how_a_name_is_written_and_shown(self):
        assert me.written("siconc-t", ["siconc-t"]) == "siconc-t"
        assert me.written("a-b", ["a", "b", "a-b"]) == '"a-b"'
        assert me.written("chl-2m", ["chl-2m"]) == '"chl-2m"'
        assert me.shown('"siconc-t"*100') == "siconc-t*100"
        assert me.kept("siconc - t", me.parse("siconc - t", ["siconc-t"])) == "siconc-t"
        assert me.kept("chl-2m", me.parse("chl-2m", ["chl-2m"])) == '"chl-2m"'

    def test_a_name_nothing_can_read_is_said(self):
        assert "Rename it in the files" in me.problem('"a b"').message
        assert "no \" after it" in me.problem('"a-b').message
        assert me.quotes_hint("chl-2m") and not me.quotes_hint("2*(")

    def test_many_places_do_not_take_for_ever(self):
        text = "+".join(["a-b"] * 40)
        assert me.parse(text, ["a-b"]).names == ["a-b"]

    def test_the_variable_is_renamed_for_cdo_and_back(self):
        assert me.cdo_operator("total", '"siconc-t"*100') == "-expr,'total=siconc_t__ov*100;' -chname,siconc-t,siconc_t__ov"
        assert me.cdo_operator("total", '"siconc-t"', append=True) == (
            "-chname,siconc_t__ov,siconc-t -aexpr,'total=siconc_t__ov;' -chname,siconc-t,siconc_t__ov"
        )
        # never as another variable, or as the one worked out
        assert me.cdo_operator("t", '"siconc-t"-siconc_t') == "-expr,'t=siconc_t__ov-siconc_t;' -chname,siconc-t,siconc_t__ov"
        assert me.cdo_operator("t", '"a-b"+"a:b"') == "-expr,'t=a_b__ov+a_b__ov_2;' -chname,a-b,a_b__ov,a:b,a_b__ov_2"
        assert me.cdo_operator("t", "a-b") == "-expr,'t=a-b;'"

    @pytest.mark.skipif(shutil.which("cdo") is None, reason="CDO is not installed")
    def test_cdo_reads_the_right_variable(self, tmp_path):
        import netCDF4
        import numpy as np

        values = {"siconc-t": 2.0, "siconc_t": 30.0, "siconc": 400.0, "t": 5000.0, "2x": 7.0}
        path = str(tmp_path / "in.nc")
        with netCDF4.Dataset(path, "w") as ds:
            for name, size, units in (("lat", 3, "degrees_north"), ("lon", 4, "degrees_east")):
                ds.createDimension(name, size)
                ds.createVariable(name, "f8", (name,))[:] = np.arange(size)
                ds[name].units = units
            for name, value in values.items():
                ds.createVariable(name, "f8", ("lat", "lon"))[:] = value
        some = ["siconc-t", "siconc_t", "2x"]
        for text, available, expected in (
            ("siconc-t*10", some, 20.0),
            ("siconc-t-siconc_t", some, -28.0),
            ("siconc-t+2x", some, 9.0),
            ("siconc-t", ["siconc", "t"], -4600.0),
            ("(siconc)-t", list(values), -4600.0),
            ('"siconc-t"+siconc', list(values), 402.0),
        ):
            for append in (False, True):
                out = str(tmp_path / "out.nc")
                command = me.cdo_operator("total", me.parse(text, available).text, append=append)
                subprocess.run(f"cdo -O -s {command} {path} {out}", shell=True, check=True, capture_output=True)
                with netCDF4.Dataset(out) as ds:
                    assert np.allclose(ds["total"][:], expected), (text, append)
                    if append:
                        # each of the file's variables is there still, by its own name
                        assert {name: float(ds[name][0, 0]) for name in values} == values


@pytest.mark.skipif(_node() is None, reason="node is not installed")
class TestTheWindowReadsItTheSame:
    """OceanValGUI.expression (gui.js) is a port of parse: on the same texts it
    says the same, its kind, names and normalised text, or the same mistake at
    the same place (its "Did you mean" is only for a function of another case)."""

    def test_gui_js_and_model_expr_agree(self):
        source = open(GUI_JS, encoding="utf-8").read()
        start = source.index("  // ---- a model variable: one variable")
        end = source.index("  // how long typing pauses")
        block = source[start:end].replace(
            "/*__OCEANVAL_EXPR_TABLES__*/ { functions: {}, constants: [], refused: {} }", json.dumps(me.tables())
        )
        rng = random.Random(7)
        pieces = ["a", "b", "P1_Chl", "2", ".5", "1e3", "+", "-", "*", "/", "^", "(", ")", ",", "?", ":", "<", "==",
                  "&&", "!", "max", "abs", " ", "M_PI", "fldmean", "1.", "**", "=", ";", "and"]
        texts = [text for text, *_ in TestWhatIsParsed.test_it_is_read_as_cdo_reads_it.pytestmark[0].args[1]]
        texts += [text for text, *_ in TestWhatIsParsed.test_what_cdo_could_not_work_out_is_refused_saying_why_and_where.pytestmark[0].args[1]]
        texts += ["".join(rng.choice(pieces) for _ in range(rng.randint(1, 9))) for _ in range(1500)]
        script = block + f"\nprocess.stdout.write(JSON.stringify({json.dumps(texts)}.map((text) => expression(text))));"
        replies = json.loads(subprocess.run(["node", "-"], input=script, encoding="utf-8", capture_output=True, check=True).stdout)
        for text, js in zip(texts, replies):
            if not text.strip():
                assert js["empty"]
                continue
            try:
                found = me.parse(text)
            except me.ExpressionError as error:
                assert not js["ok"], text
                assert js["error"]["message"].split(" Did you mean")[0] == error.message.split(" Did you mean")[0], text
                assert (js["error"]["start"], js["error"]["end"]) == (error.start, error.end), text
                continue
            assert js["ok"], (text, js)
            assert (js["kind"], js["names"], js["text"]) == (found.kind, found.names, found.text), text
            assert js["description"] == me.describe(text), text

    def test_they_agree_on_names_with_a_hyphen(self):
        source = open(GUI_JS, encoding="utf-8").read()
        start = source.index("  // ---- a model variable: one variable")
        end = source.index("  // how long typing pauses")
        block = source[start:end].replace(
            "/*__OCEANVAL_EXPR_TABLES__*/ { functions: {}, constants: [], refused: {} }", json.dumps(me.tables())
        )
        rng = random.Random(11)
        pieces = ["a", "b", "c", "-", "-", "-", "+", "*", "2", "1", " ", "(", ")", '"', "_", "2m", ":", "max", "M_E"]
        names = ["a", "b", "c", "a-b", "b-c", "a-b-c", "a_b", "a-1", "a-2m", "2m", "a:b", "a+b", "a b", "é", "a.b-c", "M_E"]
        asked = [(text, available or []) for text, available, *_ in READINGS + AMBIGUOUS]
        for _ in range(3000):
            text = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 9)))
            asked.append((text, rng.sample(names, rng.randint(1, 7))))
        asked.append(("+".join(["a-b"] * 40), ["a-b"]))
        script = block + (
            f"\nprocess.stdout.write(JSON.stringify({json.dumps(asked)}.map(([text, available]) => "
            "[expression(text, available), available.map((name) => writtenName(name, available))])));"
        )
        replies = json.loads(subprocess.run(["node", "-"], input=script, encoding="utf-8", capture_output=True, check=True).stdout)
        for (text, available), (js, written) in zip(asked, replies):
            assert written == [me.written(name, available) for name in available], available
            if not text.strip():
                assert js["empty"]
                continue
            try:
                found = me.parse(text, available)
            except me.ExpressionError as error:
                assert not js["ok"], (text, available)
                assert js["error"]["message"].split(" Did you mean")[0] == error.message.split(" Did you mean")[0], (text, available)
                assert (js["error"]["start"], js["error"]["end"]) == (error.start, error.end), (text, available)
                continue
            assert js["ok"], (text, available, js)
            assert (js["kind"], js["names"], js["text"]) == (found.kind, found.names, found.text), (text, available)
