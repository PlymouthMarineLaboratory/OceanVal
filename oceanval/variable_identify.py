"""Identify the model variable that holds an observational variable, where
the long_name rules of oceanval.create_recipes find none, or more than one.

Three kinds of evidence are weighed, in turn, and the first that gives one
answer is kept:

1. the variable's CF ``standard_name``, which CMIP output and much else has;
2. the names models give their variables (MODEL_NAMES): ERSEM's (from its
   FABM code, https://github.com/PlymouthMarineLaboratory/ersem), CMIP6's,
   NEMO's and FVCOM's physics (FVCOM's only in raw FVCOM output, see
   ONLY_IN_FVCOM), and those of NEMO-PISCES, NEMO-MEDUSA, BFM, CESM-MARBL,
   GFDL-COBALT, HAMOCC and ROMS-Fennel, some as sums or formulas of several;
3. nothing else: a guess that could be wrong is left for the user to make.

A candidate whose units are of a flux or of an amount per area (per m2, per
second, per day) is never taken for a concentration.

It only fills gaps (create_recipes.contents_mapping calls it for a variable
its rules leave unmatched), so what OceanVal found before is found as before.
How each was found is kept (found_by), for the create_recipes window to say.
"""

import re

from oceanval import model_expr

# the CF standard names (https://cfconventions.org/standard-names.html) of each
# observational variable
STANDARD_NAMES = {
    "alkalinity": ("sea_water_alkalinity_expressed_as_mole_equivalent",),
    "ammonium": ("mole_concentration_of_ammonium_in_sea_water",),
    "chlorophyll": (
        "mass_concentration_of_chlorophyll_a_in_sea_water",
        "mass_concentration_of_chlorophyll_in_sea_water",
    ),
    "dic": ("mole_concentration_of_dissolved_inorganic_carbon_in_sea_water",),
    "iron": ("mole_concentration_of_dissolved_iron_in_sea_water",),
    "doc": ("mole_concentration_of_dissolved_organic_carbon_in_sea_water",),
    "poc": ("mole_concentration_of_particulate_organic_matter_expressed_as_carbon_in_sea_water",),
    "kd490": ("volume_attenuation_coefficient_of_downwelling_radiative_flux_in_sea_water",),
    "mesozooplankton": ("mole_concentration_of_mesozooplankton_expressed_as_carbon_in_sea_water",),
    "microzooplankton": ("mole_concentration_of_microzooplankton_expressed_as_carbon_in_sea_water",),
    "diatoms": ("mole_concentration_of_diatoms_expressed_as_carbon_in_sea_water",),
    "picophytoplankton": ("mole_concentration_of_picophytoplankton_expressed_as_carbon_in_sea_water",),
    "bacteria": ("mole_concentration_of_bacteria_expressed_as_carbon_in_sea_water",),
    "nitrate": ("mole_concentration_of_nitrate_in_sea_water",),
    "oxygen": ("mole_concentration_of_dissolved_molecular_oxygen_in_sea_water",),
    "ph": ("sea_water_ph_reported_on_total_scale",),
    "co2flux": ("surface_downward_mass_flux_of_carbon_dioxide_expressed_as_carbon",
                "surface_downward_mole_flux_of_carbon_dioxide"),
    "pco2": ("surface_partial_pressure_of_carbon_dioxide_in_sea_water",),
    "phosphate": ("mole_concentration_of_phosphate_in_sea_water",),
    "salinity": ("sea_water_practical_salinity", "sea_water_salinity", "sea_water_absolute_salinity"),
    "silicate": ("mole_concentration_of_silicate_in_sea_water",),
    "temperature": (
        "sea_water_potential_temperature",
        "sea_water_conservative_temperature",
        "sea_water_temperature",
    ),
    # the physics Analyze offers by name, with no observations built in (see
    # oceanval.model_types.ANALYSIS_PHYSICS)
    "ssh": (
        "sea_surface_height_above_geoid",
        "sea_surface_height_above_reference_ellipsoid",
        "sea_surface_height",
    ),
    "mld": (
        "ocean_mixed_layer_thickness_defined_by_sigma_t",
        "ocean_mixed_layer_thickness_defined_by_sigma_theta",
        "ocean_mixed_layer_thickness",
    ),
    "siconc": ("sea_ice_area_fraction",),
    "sithick": ("sea_ice_thickness",),
    "uo": ("sea_water_x_velocity", "eastward_sea_water_velocity"),
    "vo": ("sea_water_y_velocity", "northward_sea_water_velocity"),
    "hfds": ("surface_downward_heat_flux_in_sea_water",),
}

# what models call each observational variable in their output: one name, a
# sum of names (several types of phytoplankton for chlorophyll) or a formula
# (a saturation state, as the carbonate ion over its saturation value). Each
# family's are as its code or its documentation names them.
MODEL_NAMES = {
    # FABM writes <instance>_<variable>: N3 nitrate's n, O3 carbonate's c, TA,
    # pH, Om_cal and Om_arg, the four phytoplankton's Chl, and the labile,
    # semi-labile and semi-refractory dissolved organic matter's c (R1-R3)
    "ERSEM": {
        "alkalinity": ("O3_TA",),
        "ammonium": ("N4_n",),
        "aou": ("O2_AOU",),
        "chlorophyll": ("P1_Chl+P2_Chl+P3_Chl+P4_Chl",),
        "co2flux": ("O3_fair",),
        "dic": ("O3_c",),
        "doc": ("R1_c+R2_c+R3_c",),
        # dissolved iron, in a run built with iron (ERSEM_USE_IRON)
        "iron": ("N7_f",),
        "mesozooplankton": ("Z4_c",),
        "microzooplankton": ("Z5_c",),
        "diatoms": ("P1_c",),
        "picophytoplankton": ("P3_c",),
        "bacteria": ("B1_c",),
        "nitrate": ("N3_n",),
        "omegaaragonite": ("O3_Om_arg",),
        "omegacalcite": ("O3_Om_cal",),
        "oxygen": ("O2_o",),
        "pco2": ("O3_pCO2",),
        "ph": ("O3_pH",),
        "phosphate": ("N1_p",),
        "silicate": ("N5_s",),
    },
    # ERSEM in NEMO before FABM, and the names some of its post-processing gives
    "ERSEM (NEMO)": {
        "alkalinity": ("O3TA", "bioalk"),
        "ammonium": ("N4n",),
        "chlorophyll": ("P1Chl+P2Chl+P3Chl+P4Chl", "P1chl+P2chl+P3chl+P4chl"),
        "dic": ("O3c",),
        "doc": ("R1c+R2c+R3c",),
        "nitrate": ("N3n",),
        "omegaaragonite": ("Om_arg", "OmArg"),
        "omegacalcite": ("Om_cal", "OmCal"),
        "oxygen": ("O2o",),
        "ph": ("pH",),
        "phosphate": ("N1p",),
        "silicate": ("N5s",),
    },
    "CMIP6": {
        "alkalinity": ("talk",),
        "ammonium": ("nh4",),
        "chlorophyll": ("chl",),
        "co2flux": ("fgco2",),
        "dic": ("dissic",),
        "doc": ("dissoc",),
        "iron": ("dfe",),
        "mesozooplankton": ("zmeso",),
        "microzooplankton": ("zmicro",),
        "diatoms": ("phydiat",),
        "picophytoplankton": ("phypico",),
        "bacteria": ("bacc",),
        "nitrate": ("no3",),
        "omegaaragonite": ("co3/co3satarag",),
        "omegacalcite": ("co3/co3satcalc",),
        "oxygen": ("o2",),
        "pco2": ("spco2",),
        "ph": ("ph",),
        "phosphate": ("po4",),
        "salinity": ("so", "sos"),
        "silicate": ("si",),
        "temperature": ("thetao", "tos"),
        "ssh": ("zos",),
        "mld": ("mlotst",),
        "siconc": ("siconc",),
        "sithick": ("sithick",),
        "uo": ("uo",),
        "vo": ("vo",),
        "hfds": ("hfds",),
    },
    # NEMO's physics (OPA's grid_T/U/V names, and the newer XIOS ones) and its sea ice (LIM, SI3)
    "NEMO": {
        "ssh": ("sossheig", "ssh"),
        "mld": ("mldr10_1", "somxl010"),
        "siconc": ("ice_conc", "soicecov"),
        "sithick": ("iicethic",),
        "uo": ("vozocrtx", "uoce"),
        "vo": ("vomecrty", "voce"),
        "hfds": ("sohefldo", "qt_oce"),
    },
    # FVCOM's physics, as its output names them (mod_ncdio.F): the surface elevation on the
    # mesh's nodes, the eastward and northward currents on its elements, through the sigma
    # layers (ua and va are their vertical means)
    "FVCOM": {
        "ssh": ("zeta",),
        "uo": ("u",),
        "vo": ("v",),
    },
    "NEMO-PISCES": {
        "alkalinity": ("Alkalini",),
        "ammonium": ("NH4",),
        "chlorophyll": ("NCHL+DCHL",),
        "co2flux": ("Cflx",),
        "dic": ("DIC",),
        "doc": ("DOC",),
        "iron": ("Fe",),
        "poc": ("POC+GOC",),
        "nitrate": ("NO3",),
        "oxygen": ("O2",),
        "pco2": ("pCO2",),
        "ph": ("PH",),
        "phosphate": ("PO4",),
        "silicate": ("Si",),
    },
    "NEMO-MEDUSA": {
        "alkalinity": ("ALK",),
        "chlorophyll": ("CHN+CHD",),
        "co2flux": ("CO2FLUX",),
        "dic": ("DiC",),
        "iron": ("FER",),
        "nitrate": ("DIN",),
        "omegaaragonite": ("OM_ARG3",),
        "omegacalcite": ("OM_CAL3",),
        "oxygen": ("OXY",),
        "pco2": ("PCO2W",),
        "silicate": ("SIL",),
    },
    # BFM as OGS's ogstm writes it (github.com/inogs/ogstm, src/IO/IOnc.f90): one file per
    # variable, whose long_name is its own name and which has no units, so these names are
    # all there is to go by. A sum needs its parts in one file, which ogstm never writes, so
    # its chlorophyll is the total OGS's post-processing writes (P_l, ogstm_postproc's
    # VarDescriptor_1.xml); BFM's own diagnostics (ALK, DIC, Chla) before its state.
    "BFM": {
        "alkalinity": ("ALK", "O3h"),
        "ammonium": ("N4n",),
        "chlorophyll": ("P_l", "Chla", "P1l+P2l+P3l+P4l"),
        "co2flux": ("CO2airflux",),
        "dic": ("DIC", "O3c"),
        "doc": ("R1c+R2c+R3c",),
        "iron": ("N7f",),
        "mesozooplankton": ("Z3c+Z4c",),
        "nitrate": ("N3n",),
        "omegaaragonite": ("OArag",),
        "omegacalcite": ("OCalc",),
        "oxygen": ("O2o",),
        "pco2": ("pCO2",),
        "ph": ("pH",),
        "phosphate": ("N1p",),
        "poc": ("R6c+R8c", "R6c"),
        "silicate": ("N5s",),
    },
    "CESM-MARBL": {
        "alkalinity": ("ALK",),
        "ammonium": ("NH4",),
        "chlorophyll": ("totChl",),
        "co2flux": ("FG_CO2",),
        "dic": ("DIC",),
        "doc": ("DOC",),
        "iron": ("Fe",),
        "nitrate": ("NO3",),
        "omegaaragonite": ("CO3/co3_sat_arag",),
        "omegacalcite": ("CO3/co3_sat_calc",),
        "oxygen": ("O2",),
        "pco2": ("pCO2SURF",),
        "ph": ("PH",),
        "phosphate": ("PO4",),
        "silicate": ("SiO3",),
    },
    "GFDL-COBALT": {
        "alkalinity": ("alk",),
        "ammonium": ("nh4",),
        "chlorophyll": ("chl",),
        "dic": ("dic",),
        "iron": ("fed",),
        "nitrate": ("no3",),
        "oxygen": ("o2",),
        "phosphate": ("po4",),
        "silicate": ("sio4",),
    },
    "HAMOCC": {
        "alkalinity": ("alkali",),
        "dic": ("sco212",),
        "iron": ("iron",),
        "nitrate": ("ano3",),
        "oxygen": ("oxygen",),
        "phosphate": ("phosph",),
        "silicate": ("silica",),
    },
    "ROMS-Fennel": {
        "alkalinity": ("alkalinity",),
        "ammonium": ("NH4",),
        "chlorophyll": ("chlorophyll",),
        "dic": ("TIC",),
        "nitrate": ("NO3",),
        "oxygen": ("oxygen",),
    },
}

# the families of MODEL_NAMES whose names are looked for only in raw FVCOM output (see
# identify): u and v are names too short to go by in other output, where a model may give
# them to its currents' vertical means or to something else
ONLY_IN_FVCOM = frozenset({"FVCOM"})

# units of a flux, or of an amount per area: never those of a concentration
_FLUX_UNITS = re.compile(
    r"(?:m-2|m\^-2|m\*\*-2|m2-1|/m2|/m\^2|/m\*\*2|s-1|s\^-1|/s\b|/sec|d-1|/d\b|day-1|/day|yr-1|/yr|year-1|/year"
    # a concentration times a depth, how some models write a depth-integral
    r"|/m\*\*3\*m\b|/m\^3\*m\b|/m3\*m\b|m-3\*?m\b)"
)

# units of a rate (per time), which the amount of something per area never has
_PER_TIME = re.compile(r"(?:s-1|s\^-1|/s\b|/sec|d-1|/d\b|day-1|/day|yr-1|/yr|year-1|/year)")

# how each variable OceanVal filled in was found, by (variable, model variable)
_found_by = {}


def found_by(variable, model_variable):
    """How identify found model_variable for variable ("its standard_name",
    "the names ERSEM gives its variables", ...), or None if it did not (the
    long_name rules did, or the user typed it)."""
    return _found_by.get((variable, model_expr.normalise(model_variable or "")))


def is_flux(units):
    """Whether units are those of a flux, or of an amount per area."""
    return bool(units) and bool(_FLUX_UNITS.search(str(units).replace(" ", "")))


# what a variable's units must be like, for the variables that have a rule: one
# model variable can be named like another, but is a flux or a fraction. The
# others only must not be a flux. Unknown units (none given) never rule a variable out.
_FRACTIONS = {"%", "percent", "1", "-", "fraction", "ratio", "none", "(0-1)"}
_PRESSURES = ("atm", "pa", "1e-6", "ppm")


def units_fit(variable, units):
    """Whether a model variable with units can hold variable."""
    text = str(units).replace(" ", "").lower() if units is not None else ""
    if text in ("", "nan"):
        return True
    if variable in ("uo", "vo", "hfds"):
        # a velocity is per second, a heat flux per area: what rules out the others
        return True
    measured = constituent(units)
    if measured and variable in MEASURED and measured != MEASURED[variable]:
        # units saying something else is measured: BFM's alkalinity (O3h, mmol eq/m3),
        # written with the long_name of the carbon it goes with, is not the carbon;
        # FABM-BFM's "Particulate Organic carbon silicate" (mmol Si/m3) is not POC
        return False
    if variable == "co2flux":
        return is_flux(units)
    if variable == "o2sat":
        # the saturation as a percentage or fraction, not a concentration or a flux
        return text in _FRACTIONS
    if variable == "macrobenthos":
        # an amount per area of the sea bed, so never a flux's per time
        return not _PER_TIME.search(text)
    if variable == "pco2":
        return not is_flux(units) and (any(x in text for x in _PRESSURES) or text in _FRACTIONS)
    return not is_flux(units) and not is_amount(units)


# an amount, with nothing it is per: "g Si", "mol C" (BFM's "Total Mass in Pelagic")
_PER = re.compile(r"/|-\d|\^-|\*\*-|\bper\b")


def is_amount(units):
    """Whether units are of an amount of something (a mass or a number of
    moles) and not of an amount per volume or mass, so never a concentration."""
    text = str(units or "").strip()
    return bool(text) and bool(re.fullmatch(r"[munpk]?(?:g|mol)\b.*", text)) and not _PER.search(text)


def fitting(variable, contents):
    """The rows of contents whose units suit variable (see units_fit): a rate,
    flux or amount per area ("Export of Silicate", mol/m2/s, which PISCES writes
    beside its silicate) is never a concentration."""
    units = _units_of(contents)
    return contents.loc[[units_fit(variable, units.get(str(x))) for x in contents.variable]]


# what units must say is measured, where they say: the variables OceanVal has a
# constituent for (see constituent)
MEASURED = {
    "dic": "carbon", "doc": "carbon", "poc": "carbon", "mesozooplankton": "carbon", "macrobenthos": "carbon",
    "nitrate": "nitrogen", "ammonium": "nitrogen", "phosphate": "phosphorus", "silicate": "silicate",
    "chlorophyll": "chlorophyll", "oxygen": "oxygen", "iron": "iron", "alkalinity": "equivalents",
}

# what is measured, as units name it before the "per": "mg C/m3" carbon, "mmol N/m3"
# nitrogen, "mg Chl/m3" chlorophyll, "mmol eq/m3" equivalents (alkalinity's), "umol Fe/m3" iron
_CONSTITUENTS = {
    "c": "carbon", "n": "nitrogen", "p": "phosphorus", "si": "silicate", "chl": "chlorophyll",
    "chla": "chlorophyll", "o": "oxygen", "o2": "oxygen", "eq": "equivalents", "fe": "iron",
}
_AMOUNT_OF = re.compile(r"(?:^|[^a-z])(?:[munpk]?g|[munpk]?mol)[\s_-]*([a-z]+)(?:_?\d)?(?![a-z])", re.IGNORECASE)


def constituent(units):
    """What units say is measured ("carbon" for "mg C/m3", "chlorophyll" for
    "mg Chl/m3", "equivalents" for "mmol eq/m3"), or None if they do not say."""
    numerator = str(units or "").split("/")[0]
    found = _AMOUNT_OF.search(numerator)
    return _CONSTITUENTS.get(found.group(1).lower()) if found else None


def qualified_long_names(contents):
    """The long_names of contents (nctoolkit's, or the like: variable, long_name,
    unit), each that more than one variable shares followed by what its units
    say is measured, if that tells them apart.

    BFM gives every part of a group its member's name: P1c (mg C/m3), P1n,
    P1p and P1l (mg Chl/m3) are all "Diatoms", and only the units say which is
    the carbon and which the chlorophyll ("Diatoms carbon", "Diatoms
    chlorophyll"). A long_name no other variable has, as ERSEM's all are, is
    left as it is."""
    names = [str(x) for x in contents.long_name]
    units = _units_of(contents)
    if not units:
        return names
    parts = [constituent(units.get(str(v))) for v in contents.variable]
    shared = {}
    for name, part in zip(names, parts):
        shared.setdefault(name, set()).add(part)
    counts = {name: names.count(name) for name in shared}
    return [
        f"{name} {part}"
        if counts[name] > 1 and len(shared[name]) > 1 and part and part not in name.lower()
        else name
        for name, part in zip(names, parts)
    ]


def _units_of(contents):
    """{variable: units} of a file's contents (nctoolkit calls the column unit)."""
    column = "unit" if "unit" in contents.columns else ("units" if "units" in contents.columns else None)
    if column is None:
        return {}
    return {str(v): ("" if str(u) == "nan" else str(u)) for v, u in zip(contents.variable, contents[column])}


def identify(variable, contents, standard_names=None, fvcom=False):
    """The model variable of contents (nctoolkit's, or the like: variable,
    long_name, unit) that holds variable, as a name, a sum or a formula, and
    how it was found, or (None, None). standard_names is {model variable:
    standard_name}, for what the contents do not have. fvcom: whether the
    contents are raw FVCOM output's (see oceanval.fvcom.has_mesh), the only
    output the names of ONLY_IN_FVCOM are looked for in."""
    names = [str(x) for x in contents.variable]
    present = set(names)
    units = _units_of(contents)
    standard_names = dict(standard_names or {})
    if "standard_name" in contents.columns:
        for name, standard in zip(contents.variable, contents.standard_name):
            if isinstance(standard, str) and standard and str(name) not in standard_names:
                standard_names[str(name)] = standard

    def usable(expression):
        parts = model_expr.names(expression, present)
        return parts and all(x in present for x in parts) and all(units_fit(variable, units.get(x)) for x in parts)

    # 1. the standard_name
    wanted = STANDARD_NAMES.get(variable, ())
    matched = list(dict.fromkeys(x for x in names if standard_names.get(x) in wanted and usable(model_expr.written(x, present))))
    if len(matched) == 1:
        return _keep(variable, model_expr.written(matched[0], present), "its standard_name")
    if len(matched) > 1 and variable == "chlorophyll":
        # the phytoplankton types' chlorophyll, which add up to all of it
        return _keep(variable, "+".join(model_expr.written(x, present) for x in matched), "their standard_name")

    # 2. the names models give their variables
    found = {}
    for family, table in MODEL_NAMES.items():
        if family in ONLY_IN_FVCOM and not fvcom:
            continue
        for expression in table.get(variable, ()):
            if usable(expression):
                found.setdefault(model_expr.normalise(expression), family)
                break
    if len(found) == 1:
        expression, family = next(iter(found.items()))
        return _keep(variable, expression, f"the names {family} gives its variables")
    return None, None


def _keep(variable, model_variable, how):
    _found_by[(variable, model_expr.normalise(model_variable))] = how
    return model_variable, how


def standard_names_of(path):
    """{variable: standard_name} of a netCDF file, read with xarray, or {} if it
    cannot be read. Holds oceanval.netcdf_lock.LOCK, as the window's threads read files."""
    import xarray as xr

    from oceanval.netcdf_lock import LOCK

    try:
        with LOCK, xr.open_dataset(path, decode_times=False, decode_cf=False) as ds:
            return {
                str(name): str(v.attrs["standard_name"])
                for name, v in ds.variables.items()
                if isinstance(v.attrs.get("standard_name"), str)
            }
    except Exception:
        return {}
