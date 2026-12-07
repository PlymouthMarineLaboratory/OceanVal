"""What a variable is called on the validation report's colour bars and axes (oceanval.figure_labels)."""

import pytest

from oceanval import figure_labels, user_recipes
from oceanval.create_recipes import POINT_RECIPE_CATALOGUE, RECIPE_CATALOGUE


def test_every_built_in_variable_has_a_figure_name():
    # a new built-in dataset's variable must be named on the figures too
    variables = {entry["variable"] for entry in RECIPE_CATALOGUE + POINT_RECIPE_CATALOGUE}
    variables |= set(user_recipes.VARIABLE_LABELS)
    assert sorted(variables - set(user_recipes.FIGURE_NAMES)) == []


@pytest.mark.parametrize("variable", sorted(user_recipes.FIGURE_NAMES))
def test_the_figure_names_are_in_sentence_case(variable):
    name = user_recipes.FIGURE_NAMES[variable]
    assert figure_labels.sentence(name) == name
    assert name == name.strip() and "  " not in name
    assert "sea water" not in name.lower()


def test_every_dataset_of_a_variable_is_named_alike():
    # the WOA23 nitrate page called its variable three things: the recipe's two names and the model's
    assert figure_labels.name("nitrate", "nitrate concentration") == "Nitrate concentration"
    assert figure_labels.name("nitrate") == "Nitrate concentration"
    assert figure_labels.name("Nitrate", None) == "Nitrate concentration"
    assert figure_labels.name("ph", user_recipes.VARIABLE_LABELS["ph"][1]) == "pH"
    # with no long_name given, add_gridded_comparison takes the variable itself as the long_name
    assert figure_labels.name("chlorophyll", "chlorophyll") == "Chlorophyll a concentration"
    assert figure_labels.name("chlorophyll", "Chlorophyll a concentration in sea water") == "Chlorophyll a concentration"
    assert figure_labels.name("siconc", "sea-ice area fraction") == "Sea-ice concentration"


def test_a_long_name_of_the_users_own_is_kept():
    assert figure_labels.name("nitrate", "nitrate in the North Sea") == "Nitrate in the North Sea"
    assert figure_labels.name("myvariable", "dissolved manganese") == "Dissolved manganese"
    assert figure_labels.name("myvariable") == "Myvariable"
    assert figure_labels.name("myvariable", "pH of the pore water") == "pH of the pore water"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("nitrate concentration", "Nitrate concentration"),
        ("pH", "pH"),
        ("pCO2", "pCO2"),
        ("DIC", "DIC"),
        ("sea-ice concentration", "Sea-ice concentration"),
        ("", ""),
    ],
)
def test_sentence_leaves_acronyms_and_formulas_alone(text, expected):
    assert figure_labels.sentence(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Nitrate concentration", "nitrate concentration"),
        ("Air-sea CO2 flux", "air-sea CO2 flux"),
        ("pH", "pH"),
        ("pCO2", "pCO2"),
        ("DIC", "DIC"),
        ("KD490", "KD490"),
        ("Chlorophyll $a$ concentration", "chlorophyll $a$ concentration"),
        ("$p$CO$_2$", "$p$CO$_2$"),
    ],
)
def test_inside_a_label_only_the_first_letter_of_a_word_is_lowered(text, expected):
    assert figure_labels.inside(text) == expected


def test_the_figures_typeset_chlorophyll_a_and_co2():
    assert figure_labels.typeset("Chlorophyll a concentration") == "Chlorophyll $a$ concentration"
    assert figure_labels.typeset("pCO2") == "$p$CO$_2$"
    assert figure_labels.typeset("Air-sea CO2 flux") == "Air-sea CO$_2$ flux"
    assert figure_labels.typeset("Nitrate concentration") == "Nitrate concentration"
    # once is enough
    assert figure_labels.typeset("$p$CO$_2$") == "$p$CO$_2$"


@pytest.mark.parametrize(
    "unit, expected",
    [
        ("mmol/m^3", "Nitrate concentration (mmol m$^{-3}$)"),
        ("mmol m<sup>-3</sup>", "Nitrate concentration (mmol m$^{-3}$)"),
        ("mmol m$^{-3}$", "Nitrate concentration (mmol m$^{-3}$)"),
        ("1", "Nitrate concentration"),
        ("", "Nitrate concentration"),
        (None, "Nitrate concentration"),
        ("nan", "Nitrate concentration"),
        ("unknown unit", "Nitrate concentration"),
    ],
)
def test_a_label_writes_the_units_as_the_report_does(unit, expected):
    assert figure_labels.label("Nitrate concentration", unit) == expected


def test_a_label_of_degrees_celsius():
    assert figure_labels.label("Temperature", "degC") == "Temperature (°C)"
