"""Variables identified in the output of ERSEM, BFM and NEMO-PISCES, by their long_names.

The contents (variable, long_name, units, levels) in tests/identify_contents are what each
model writes, taken from the models themselves, as no raw output of BFM or PISCES is kept here:

- ERSEM: real AMM7 output (its headers, read with xarray), with what OceanVal identified in it
  before BFM and PISCES were added (ersem_expected.json). It must not change.
- BFM: the memory layouts of three configurations (github.com/inogs/BiogeochemicalFluxModelMER,
  build/configurations/*/layout), as BFM's generator names each variable: every part of a group
  has its member's name ("Diatoms" for P1c, P1n, P1p and P1l), told apart by its units.
- NEMO-PISCES: field_def_nemo-pisces.xml of NEMO 4.2.0, 4.2.2 and 5 (forge.nemo-ocean.eu), its
  ptrc_T and diad_T, for PISCES and PISCES-QUOTA.
- raw ogstm (OGS's BFM): one file per variable, the long_name its own name, no units
  (github.com/inogs/ogstm, src/IO/IOnc.f90), which only the names in
  variable_identify.MODEL_NAMES can identify.

Each model's files are mapped one by one and voted on, as extract_recipe_variable_mapping does.
"""

import json
import os

import pandas as pd
import pytest

from oceanval import model_expr, variable_identify
from oceanval.create_recipes import contents_mapping, voted_mapping

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "identify_contents")


def contents_of(name):
    """{file: contents} of one table."""
    path = os.path.join(HERE, name + ".csv")
    with open(path) as fh:
        skip = 1 if fh.readline().startswith("#") else 0
    frame = pd.read_csv(path, skiprows=skip, keep_default_na=False)
    return {
        file: part.drop(columns="file").reset_index(drop=True)
        for file, part in frame.groupby("file", sort=True)
    }


def mapped(files):
    """Each file's mapping, and the simulation's (voted)."""
    found = {file: contents_mapping(contents) for file, contents in files.items()}
    return {file: m for file, (m, _) in found.items()}, voted_mapping(list(found.values()))


@pytest.fixture(autouse=True)
def fresh_found_by(monkeypatch):
    # how each variable was found is kept for the window, for the whole session
    monkeypatch.setattr(variable_identify, "_found_by", {})


def same(found, expected):
    """Whether a model variable is the one expected (a sum in any order)."""
    if found is None or expected is None:
        return found is expected
    return sorted(model_expr.names(found)) == sorted(model_expr.names(expected))


def check(voted, expected, by_long_names=True):
    wrong = {v: (voted.get(v), want) for v, want in expected.items() if not same(voted.get(v), want)}
    assert not wrong, f"(found, expected): {wrong}"
    if by_long_names:
        tabled = {
            v: variable_identify.found_by(v, voted[v])
            for v in expected
            if voted.get(v) and variable_identify.found_by(v, voted[v])
        }
        assert not tabled, f"found by the name table, not long_names: {tabled}"


# ---------------------------------------------------------------- ERSEM


ERSEM = json.load(open(os.path.join(HERE, "ersem_expected.json")))


@pytest.mark.parametrize("table", sorted(ERSEM))
def test_ersem_unchanged(table):
    """What OceanVal identified in real ERSEM output, file by file and voted, is as it was."""
    per_file, voted = mapped(contents_of(table))
    expected = ERSEM[table]
    for file, mapping in per_file.items():
        assert {k: v for k, v in mapping.items() if v is not None} == expected[file], file
    assert {k: v for k, v in voted.items() if v is not None} == expected["voted"]


def test_ersem_daily_found_by_long_names():
    _, voted = mapped(contents_of("ersem_amm7_daily"))
    check(voted, {k: v for k, v in ERSEM["ersem_amm7_daily"]["voted"].items() if k != "stratification"})


# ---------------------------------------------------------------- BFM

BFM_COMMON = {
    "nitrate": "N3n",
    "phosphate": "N1p",
    "ammonium": "N4n",
    "silicate": "N5s",
    "oxygen": "O2o",
    # DIC (umol/kg) and O3c (mg C/m3) are both "Dissolved Inorganic Carbon"; O3h, in
    # equivalents, is the alkalinity
    "dic": "DIC",
    "alkalinity": "ALK",
    "ph": "pH",
    # "Oceanic pCO2" over "CO2 fugacity"
    "pco2": "pCO2",
    "co2flux": "CO2airflux",
    "omegacalcite": "OCalc",
    "omegaaragonite": "OArag",
    "o2sat": "eO2mO2",
    "doc": "R1c+R2c+R3c",
    "poc": "R6c",
}


@pytest.mark.parametrize(
    "table, own",
    [
        # the types' chlorophyll, not their sum Chla beside them; both mesozooplankton groups
        ("bfm_ogs_pelagic", {"chlorophyll": "P1l+P2l+P3l+P4l", "mesozooplankton": "Z3c+Z4c", "iron": None}),
        ("bfm_standalone", {"chlorophyll": "P1l+P2l+P3l+P4l", "mesozooplankton": "Z3c+Z4c", "iron": None}),
        # NEMO-BFM with iron (INCLUDE_PELFE), two phytoplankton and one mesozooplankton
        ("bfm_nemo_gyre", {"chlorophyll": "P1l+P2l", "mesozooplankton": "Z4c", "iron": "N7f"}),
    ],
)
def test_bfm_found_by_long_names(table, own):
    _, voted = mapped(contents_of(table))
    check(voted, {**BFM_COMMON, **own})


def test_bfm_without_its_total_chlorophyll():
    """Without Chla, the types' chlorophyll; with only Chla, Chla."""
    files = contents_of("bfm_ogs_pelagic")
    contents = files["bfm"]
    _, voted = mapped({"bfm": contents.loc[contents.variable != "Chla"]})
    check(voted, {"chlorophyll": "P1l+P2l+P3l+P4l"})
    types = contents.variable.str.fullmatch(r"P\dl")
    _, voted = mapped({"bfm": contents.loc[~types]})
    check(voted, {"chlorophyll": "Chla"})


def test_bfm_alkalinity_from_its_units():
    """Without ALK, BFM's O3h, written as "Dissolved Inorganic Carbon" but in equivalents."""
    contents = contents_of("bfm_ogs_pelagic")["bfm"]
    _, voted = mapped({"bfm": contents.loc[~contents.variable.isin(["ALK", "DIC"])]})
    check(voted, {"alkalinity": "O3h", "dic": "O3c"})


def test_fabm_bfm():
    """BFM through FABM (github.com/inogs/bfmforfabm): the instance's long_name and then the
    variable's, as ERSEM's are written."""
    rows = [
        ("N1_p", "phosphate phosphorus", "mmol P/m^3"),
        ("N3_n", "nitrate nitrogen", "mmol N/m^3"),
        ("N4_n", "ammonium nitrogen", "mmol N/m^3"),
        ("N5_s", "silicate silicate", "mmol Si/m^3"),
        ("O2_o", "Dissolved Oxygen oxygen", "mmol O_2/m^3"),
        ("O3_c", "dissolved inorganic carbon total dissolved inorganic carbon", "mgC/m^3"),
        ("O3_ALK", "dissolved inorganic carbon alkalinity [umol/kg]", "umol/kg"),
        ("O3_DIC", "dissolved inorganic carbon DIC [umol/kg]", "umol/kg"),
        ("O3_pH", "dissolved inorganic carbon pH on total scale", "-"),
        ("O3_pCO2", "dissolved inorganic carbon partial pressure of CO2", "ppm"),
        ("O3_OCalc", "dissolved inorganic carbon calcite saturation", "-"),
        ("O3_OArag", "dissolved inorganic carbon aragonite saturation", "-"),
        ("O3h_h", "alkalinity mmol Eq alkalinity", "mmol eq/m^3"),
        ("O5_c", "calcite carbon", "mg C/m^3"),
        ("B1_c", "Bacteria carbon", "mg C/m^3"),
        ("R1_c", "Dissolved Organic carbon Labile carbon", "mg C/m^3"),
        ("R2_c", "Dissolved Organic carbon semi-Labile carbon", "mg C/m^3"),
        ("R3_c", "Dissolved Organic carbon semi-refractory carbon", "mg C/m^3"),
        ("R6_c", "Particulate Organic carbon carbon", "mg C/m^3"),
        ("R6_s", "Particulate Organic carbon silicate", "mmol Si/m^3"),
        ("Z3_c", "Carnivorous Mesozooplankton carbon", "mg C/m^3"),
        ("Z4_c", "Omnivorous Mesozooplankton carbon", "mg C/m^3"),
        ("Z5_c", "Microzooplankton carbon", "mg C/m^3"),
    ]
    for group, name in (("P1", "diatoms"), ("P2", "nanoflagellates"), ("P3", "Picoplankton"), ("P4", "dinoflagellates")):
        rows += [(f"{group}_c", f"{name} carbon", "mg C/m^3"), (f"{group}_Chl", f"{name} chlorophyll a", "mg/m^3")]
    contents = pd.DataFrame(rows, columns=["variable", "long_name", "unit"]).assign(nlevels=30)
    _, voted = mapped({"fabm": contents})
    check(
        voted,
        {
            "nitrate": "N3_n",
            "phosphate": "N1_p",
            "ammonium": "N4_n",
            "silicate": "N5_s",
            "oxygen": "O2_o",
            # the carbon given twice: the one called total
            "dic": "O3_c",
            "ph": "O3_pH",
            "pco2": "O3_pCO2",
            "omegacalcite": "O3_OCalc",
            "omegaaragonite": "O3_OArag",
            "chlorophyll": "P1_Chl+P2_Chl+P3_Chl+P4_Chl",
            "doc": "R1_c+R2_c+R3_c",
            # not R6_s, in silicate's units
            "poc": "R6_c",
            "mesozooplankton": "Z3_c+Z4_c",
        },
    )


# ---------------------------------------------------------------- NEMO-PISCES

PISCES = {
    "nitrate": "NO3",
    "phosphate": "PO4",
    "ammonium": "NH4",
    # not "Diatoms Silicate Concentration", nor diad_T's "Export of Silicate" (mol/m2/s)
    "silicate": "Si",
    "oxygen": "O2",
    "dic": "DIC",
    "alkalinity": "Alkalini",
    # not diad_T's "Bioavailable iron", nor "Nano iron Concentration"
    "iron": "Fer",
    "doc": "DOC",
    "poc": "POC+GOC",
    "mesozooplankton": "ZOO2",
    "ph": "PH",
    "pco2": "pCO2sea",
    "co2flux": "Cflx",
}


@pytest.mark.parametrize("version", ["nemo420", "nemo422", "nemo5"])
def test_pisces_found_by_long_names(version):
    _, voted = mapped(contents_of(f"pisces_{version}"))
    check(voted, {**PISCES, "chlorophyll": "NCHL+DCHL"})


@pytest.mark.parametrize("version", ["nemo420", "nemo422", "nemo5"])
def test_pisces_quota_found_by_long_names(version):
    _, voted = mapped(contents_of(f"pisces_quota_{version}"))
    # picophytoplankton's chlorophyll as well ("Picophytoplankton Chl biomass"), and NEMO 5's diazotrophs'
    chlorophyll = "NCHL+DCHL+PCHL+DZCHL" if version == "nemo5" else "NCHL+DCHL+PCHL"
    check(voted, {**PISCES, "chlorophyll": chlorophyll})


# ---------------------------------------------------------------- raw ogstm (OGS's BFM)


def test_ogstm_by_the_name_table():
    """Raw ogstm says nothing of its variables but their names, one to a file: the names
    BFM gives them identify each, and a sum, whose parts are in different files, is not
    offered (doc, mesozooplankton)."""
    _, voted = mapped(contents_of("ogstm_raw"))
    expected = {
        "nitrate": "N3n",
        "phosphate": "N1p",
        "ammonium": "N4n",
        "silicate": "N5s",
        "oxygen": "O2o",
        "alkalinity": "ALK",
        "poc": "R6c",
        "omegacalcite": "OCalc",
        "omegaaragonite": "OArag",
        "doc": None,
        "mesozooplankton": None,
    }
    check(voted, expected, by_long_names=False)
    for variable in ("nitrate", "phosphate", "alkalinity", "poc"):
        # by the name table (whichever family it names first: ALK is MEDUSA's name too)
        assert variable_identify.found_by(variable, voted[variable]) is not None
    # BFM's total chlorophyll, its diagnostic Chla or OGS's aggregate P_l, whichever is written
    assert voted["chlorophyll"] in ("Chla", "P_l")
    assert voted["dic"] == "DIC"


def test_ogstm_chlorophyll_from_the_aggregate():
    """Without BFM's Chla, OGS's post-processed P_l."""
    files = {f: c for f, c in contents_of("ogstm_raw").items() if not f.endswith(".Chla.nc")}
    _, voted = mapped(files)
    assert voted["chlorophyll"] == "P_l"


# ---------------------------------------------------------------- the pieces


@pytest.mark.parametrize(
    "units, measured",
    [
        ("mg C/m3", "carbon"),
        ("mgC/m^3", "carbon"),
        ("mol-C/L", "carbon"),
        ("mmol N/m^3", "nitrogen"),
        ("mmol P/m3", "phosphorus"),
        ("mmol Si/m3", "silicate"),
        ("mg Chl/m3", "chlorophyll"),
        ("mgChl/m3", "chlorophyll"),
        ("mmol O_2/m^3", "oxygen"),
        ("mmol O2/m3", "oxygen"),
        ("mmol eq/m3", "equivalents"),
        ("umol Fe/m3", "iron"),
        ("mmol/m3", None),
        ("umol/kg", None),
        ("mg/m^3", None),
        ("degC", None),
        ("", None),
        (None, None),
    ],
)
def test_constituent(units, measured):
    assert variable_identify.constituent(units) == measured


def test_units_of_another_constituent_are_not_the_variable():
    assert not variable_identify.units_fit("dic", "mmol eq/m3")
    assert not variable_identify.units_fit("poc", "mmol Si/m3")
    assert not variable_identify.units_fit("nitrate", "mmol P/m3")
    assert variable_identify.units_fit("dic", "mg C/m3")
    assert variable_identify.units_fit("dic", "umol/kg")


def test_an_amount_is_not_a_concentration():
    assert variable_identify.is_amount("g Si")
    assert not variable_identify.is_amount("g/kg")
    assert not variable_identify.is_amount("mmol m-3")
    assert not variable_identify.units_fit("silicate", "g Si")


def test_shared_long_names_told_apart_by_their_units():
    contents = pd.DataFrame(
        {
            "variable": ["P1c", "P1l", "N3n", "Z4c"],
            "long_name": ["Diatoms", "Diatoms", "Nitrate", "Omnivorous Mesozooplankton"],
            "unit": ["mg C/m3", "mg Chl/m3", "mmol N/m3", "mg C/m3"],
        }
    )
    assert variable_identify.qualified_long_names(contents) == [
        "Diatoms carbon",
        "Diatoms chlorophyll",
        "Nitrate",
        "Omnivorous Mesozooplankton",
    ]


def test_iron_concentration_is_not_a_ratio():
    """"concentration" holds "ratio", which once ruled out every iron "Concentration"."""
    contents = pd.DataFrame(
        {"variable": ["Fer"], "long_name": ["Dissolved Iron Concentration"], "unit": ["mmol/m3"], "nlevels": [75]}
    )
    assert contents_mapping(contents)[0]["iron"] == "Fer"
    assert variable_identify.found_by("iron", "Fer") is None
