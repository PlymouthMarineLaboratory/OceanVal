"""What a variable is called on the validation report's colour bars and axes.

Every figure of a matchup's page names its variable the same way: the figure
name of OceanVal's built-in variables (user_recipes.FIGURE_NAMES, e.g.
"Nitrate concentration"), or the long_name of a variable of the user's own,
in sentence case. The captions and text of a page keep the recipe's
short_name and long_name; a figure never takes the name the model or
observation file gives its variable (an ERSEM nitrate is "pelagic nitrogen
nutrient"), so an nctoolkit map of model or observation values is always
drawn with legend=label(...).

name gives the name, inside the same name within a label ("Observed nitrate
concentration"), typeset its matplotlib mathtext (chlorophyll's a in italics,
CO2's 2 as a subscript), and label a colour bar or axis title with its units
written as the rest of the report writes them (oceanval.unit_display).
"""

import re

from oceanval import unit_display, user_recipes


def _keeps_case(word):
    """Whether word is an acronym or a formula, whose case is never changed:
    pH, pCO2, DIC, KD490 (a letter after the first is a capital or a digit),
    or a word already in mathtext."""
    return word.startswith("$") or any(x.isupper() or x.isdigit() for x in word[1:])


def sentence(text):
    """text with its first letter a capital, unless its first word is an
    acronym or a formula: "nitrate" is "Nitrate", "pH" stays "pH"."""
    text = str(text)
    words = text.split()
    if len(words) == 0 or _keeps_case(words[0]):
        return text
    return text[0].upper() + text[1:]


def inside(text):
    """text as it is written within a label, after another word ("Observed
    nitrate concentration", "Spatial average pH"): its first letter lower
    case, unless its first word is an acronym or a formula."""
    text = str(text)
    words = text.split()
    if len(words) == 0 or _keeps_case(words[0]):
        return text
    return text[0].lower() + text[1:]


def name(variable, long_name=None):
    """What variable is called on the figures of a matchup with this long_name
    (its definitions' long_name): FIGURE_NAMES' name for a built-in variable
    whose long_name is OceanVal's own, the variable itself (OceanVal's default)
    or not given, so every dataset of it has the same one; otherwise the long_name given to add_gridded_comparison
    or add_point_comparison, or of a recipe of the user's own, in sentence
    case; otherwise the variable itself."""
    key = str(variable).lower()
    if key in user_recipes.FIGURE_NAMES:
        # OceanVal's own names of it: its labels, the window's name, and the variable itself, which
        # add_gridded_comparison and add_point_comparison take as the long_name when none is given
        own = {key, user_recipes.FIGURE_NAMES[key], user_recipes.DISPLAY_NAMES.get(key, key)}
        own.update(user_recipes.VARIABLE_LABELS.get(key, ()))
        if not long_name or str(long_name).strip().lower() in {x.lower() for x in own}:
            return user_recipes.FIGURE_NAMES[key]
    if long_name:
        return sentence(str(long_name))
    return sentence(str(variable))


def typeset(text):
    """text in matplotlib mathtext, for figures only (never a caption, which
    would read the $ as maths): chlorophyll's a in italics and CO2's 2 as a
    subscript. Text already in mathtext is returned as it is."""
    text = str(text)
    if "$" in text:
        return text
    text = re.sub(r"\b([Cc]hlorophyll) a\b", r"\1 $a$", text)
    text = re.sub(r"\bpCO2\b", "$p$CO$_2$", text)
    return re.sub(r"\bCO2\b", "CO$_2$", text)


def units(unit):
    """unit as a figure writes it, by unit_display.mathtext (so one already
    written is kept), or "" for no unit, 1 (salinity, a fraction) or the point
    pages' "unknown unit", none of which is shown."""
    unit_text = unit_display.mathtext(unit).strip() if unit is not None else ""
    return "" if unit_text in ("1", "unknown unit") else unit_text


def label(text, unit=None):
    """A colour bar or axis title: text typeset, then the unit in brackets
    (units), if there is one."""
    unit_text = units(unit)
    return f"{typeset(text)} ({unit_text})" if unit_text else typeset(text)
