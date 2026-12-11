"""Credible bounds of what a model should produce, from the literature, for
the simulation monitor (see oceanval.sim_monitor and oceanval.monitor_checks).

Each variable OceanVal recognises has a lowest and a highest value that
observations of the open ocean and the shelf seas (coastal waters included,
estuaries left out) reach. A minimum or maximum of the simulation well beyond
them is flagged. The bounds come from three kinds of source:

- the global range tests of the Argo quality control manuals, the values
  observing systems treat as the extremes the ocean has;
- the observations of the data products OceanVal validates against (GLODAPv3,
  the ICES Oceanographic database, SOCAT, ...), from their 0.1st to their
  99.9th percentile, so that one bad value in a thousand does not set a bound.
  ICES samples are those of salinity 18 or more (polyhaline and saltier water,
  the Venice system's): coastal water, but not estuaries;
- papers giving the extremes measured (the highest tides, the fastest tidal
  streams, the thickest sea ice).

They were worked out on 2026-12-11 (see docs/dev/monitor.md for how, and the
data store files they came from). Concentrations are bounded below by zero
(what observations reach), and a part of a total (the chlorophyll of one
phytoplankton type, a fraction of the dissolved organic carbon) takes the
total's bounds.

A variable is recognised by the name OceanVal knows it by (a preset:
"Temperature", "Nitrate", ...), or by its model variable: ERSEM's (FABM)
names, MEDUSA's and the physics names of NEMO, FVCOM and others (NAMES and
PARTS), alone or summed. The bounds are given in the units of their source and
converted into the model's (bounds_for) with oceanval.unit_conversion, the
validate units step's conversions.
"""

import re

# ---- the sources ----

REFERENCES = {
    "argo_ctd": "Argo Data Management Team: Argo Quality Control Manual for CTD and Trajectory Data, version 3.10, 2026, global range test. https://doi.org/10.13155/33951",
    "argo_oxygen": "Argo Data Management Team: Argo quality control manual for dissolved oxygen concentration, version 2.2, 2025, global range test. https://doi.org/10.13155/46542",
    "argo_chlorophyll": "Argo Data Management Team: BGC-Argo quality control manual for chlorophyll-a concentration and chl-fluorescence, version 3.1, 2026, global range test. https://doi.org/10.13155/35385",
    "glodapv3": "GLODAPv3 bottle data, merged and adjusted data product (Lange et al., 2026), as OceanVal downloads it (good values, WOCE flag 2). https://glodap.info",
    "glodapv2_mapped": "GLODAPv2.2016b mapped climatologies (Lauvset et al., 2016, Earth Syst. Sci. Data, 8, 325-340). https://www.glodap.info/index.php/mapped-data-product/",
    "ices": "ICES Oceanographic database, bottle data (ICES, Copenhagen), as OceanVal downloads it for the north-west European shelf (20° W to 13° E, 40° N to 66° N, 1980 on): good values (ODV quality flag 0) of samples with salinity 18 or more. https://ocean.ices.dk",
    "teos10": "Oxygen solubility of Garcia and Gordon (1992, Limnol. Oceanogr., 37, 1307-1312), as TEOS-10's gsw.O2sol_SP_pt gives it, applied to the ICES bottle data.",
    "socat": "SOCATv2026 gridded surface ocean fCO2 (Bakker et al., 2016, Earth Syst. Sci. Data, 8, 383-413, and later versions). https://www.socat.info/",
    "mpisom": "MPI-SOM-FFN air-sea CO2 flux climatology (Landschützer et al., 2016, Global Biogeochem. Cycles, 30, 1396-1417).",
    "occci": "ESA Ocean Colour CCI Kd490, monthly, over the north-west European shelf (Sathyendranath et al., 2019, Sensors, 19, 4285). https://esa-oceancolour-cci.org/",
    "hansell": "Hansell et al. compilation of dissolved organic matter data, 1994-2021, version 2 (NCEI accession 0227166). https://www.ncei.noaa.gov/data/oceans/ncei/ocads/metadata/0227166.html",
    "hansell2009": "Hansell, D. A., Carlson, C. A., Repeta, D. J. and Schlitzer, R.: Dissolved organic matter in the ocean: a controversy stimulates new insights, Oceanography, 22(4), 202-211, 2009.",
    "geotraces": "GEOTRACES IDP2025 and the Tagliabue et al. compilation of dissolved iron, merged, as OceanVal downloads them. https://doi.org/10.5285/42c92148-8d03-8be6-e063-7086abc09f0c",
    "maredat": "Buitenhuis, E. T. et al.: MAREDAT: towards a world atlas of MARine Ecosystem DATa, Earth Syst. Sci. Data, 5, 227-239, 2013, Table 2 (the largest biomass of each plankton type on the 1° grid in the top 200 m). https://doi.org/10.5194/essd-5-227-2013",
    "nsbs": "North Sea Benthos Survey, 1986 (ICES), macrobenthos biomass at 205 stations, as OceanVal downloads it. https://marineinfo.org/doc/dataset/67",
    "noaa_fundy": "NOAA National Ocean Service: Where is the highest tide? (the Minas Basin of the Bay of Fundy, up to 16 m between low and high tide). https://oceanservice.noaa.gov/facts/highesttide.html",
    "pentland": "Abdul Rahman, A. and Venugopal, V.: Parametric analysis of three dimensional flow models applied to tidal energy sites in Scotland, Estuar. Coast. Shelf Sci., 189, 17-32, 2017 (tidal streams of up to 5 m/s in the Pentland Firth). https://doi.org/10.1016/j.ecss.2017.02.027",
    "melling": "Melling, H.: Thickness of multi-year sea ice on the northern Canadian polar shelf: a second look after 40 years, The Cryosphere, 16, 3181-3197, 2022 (survey-line means of up to 5-7 m). https://doi.org/10.5194/tc-16-3181-2022",
    "kelly": "Kelly, K. A. et al.: Western boundary currents and frontal air-sea interaction: Gulf Stream and Kuroshio Extension, J. Climate, 23, 5644-5667, 2010 (turbulent heat losses as large as 1000 W/m² over the Gulf Stream).",
    "kopp": "Kopp, G. and Lean, J. L.: A new, lower value of total solar irradiance: Evidence and climate significance, Geophys. Res. Lett., 38, L01706, 2011 (1361 W/m² at the top of the atmosphere).",
    "cf": "CF standard name sea_ice_area_fraction: the fraction of a grid cell covered by sea ice, 0 to 1.",
}

# a short name of each source, as the window's bounds step lists it
SHORT = {
    "argo_ctd": "Argo QC manual",
    "argo_oxygen": "Argo oxygen QC manual",
    "argo_chlorophyll": "BGC-Argo chlorophyll QC manual",
    "glodapv3": "GLODAPv3",
    "glodapv2_mapped": "GLODAPv2 mapped",
    "ices": "ICES bottle data",
    "teos10": "Garcia and Gordon (1992)",
    "socat": "SOCAT",
    "mpisom": "MPI-SOM-FFN",
    "occci": "OC-CCI",
    "hansell": "Hansell DOM compilation",
    "hansell2009": "Hansell et al. (2009)",
    "geotraces": "GEOTRACES",
    "maredat": "MAREDAT",
    "nsbs": "North Sea Benthos Survey",
    "noaa_fundy": "NOAA",
    "pentland": "Abdul Rahman and Venugopal (2017)",
    "melling": "Melling (2022)",
    "kelly": "Kelly et al. (2010)",
    "kopp": "Kopp and Lean (2011)",
    "cf": "CF conventions",
}

# A quantity's bounds, in the units of its source ("units"), the sources
# (keys of REFERENCES), what they say ("how"), and "as": the variable
# oceanval.unit_conversion converts it as (what decides a molar mass, or
# that salinity and pH are never converted).
QUANTITIES = {
    "temperature": {
        "name": "Temperature", "low": -2.5, "high": 40.0, "units": "degC", "sources": ["argo_ctd"],
        "how": "Argo's global range test.",
    },
    "salinity": {
        "name": "Salinity", "low": 0.0, "high": 41.0, "units": "1", "sources": ["argo_ctd"],
        "how": "Argo's global range test reaches 41. The lower bound is 0, not Argo's 2: rivers bring fresh water into the coastal cells of shelf models.",
    },
    "ssh": {
        "name": "Sea surface height", "low": -8.0, "high": 8.0, "units": "m", "sources": ["noaa_fundy"],
        "how": "The largest tidal range, 16 m in the Bay of Fundy: half of it either side of the mean.",
    },
    "uo": {
        "name": "Zonal current", "low": -5.0, "high": 5.0, "units": "m/s", "sources": ["pentland"],
        "how": "Tidal streams of up to 5 m/s in the Pentland Firth, either way.",
    },
    "vo": {
        "name": "Meridional current", "low": -5.0, "high": 5.0, "units": "m/s", "sources": ["pentland"],
        "how": "Tidal streams of up to 5 m/s in the Pentland Firth, either way.",
    },
    "sithick": {
        "name": "Sea-ice thickness", "low": 0.0, "high": 7.0, "units": "m", "sources": ["melling"],
        "how": "Survey-line means of up to 5 to 7 m on the northern Canadian polar shelf, the thickest pack ice.",
    },
    "siconc": {
        "name": "Sea-ice concentration", "low": 0.0, "high": 1.0, "units": "1", "sources": ["cf"],
        "how": "A fraction of the grid cell.",
    },
    "hfds": {
        "name": "Net surface heat flux", "low": -1000.0, "high": 1361.0, "units": "W/m2", "sources": ["kelly", "kopp"],
        "how": "Heat losses as large as 1000 W/m² measured over the Gulf Stream; no gain beyond the sunlight reaching the top of the atmosphere, 1361 W/m².",
    },
    "oxygen": {
        "name": "Oxygen", "low": 0.0, "high": 600.0, "units": "µmol/kg", "sources": ["argo_oxygen"],
        "how": "BGC-Argo's global range test reaches 600 (and -5, for the error of a sensor; 0 here).",
        "as": "oxygen",
    },
    "o2sat": {
        "name": "Oxygen saturation", "low": 0.0, "high": 176.0, "units": "percent", "sources": ["ices", "teos10"],
        "how": "The 99.9th percentile of the saturation of the ICES bottle samples, from their oxygen, temperature and salinity.",
        "as": "o2sat",
    },
    "aou": {
        "name": "Apparent oxygen utilization", "low": -204.0, "high": 342.0, "units": "µmol/kg", "sources": ["ices", "teos10"],
        "how": "The 0.1st and 99.9th percentiles of the AOU of the ICES bottle samples, from their oxygen, temperature and salinity.",
        "as": "aou",
    },
    "nitrate": {
        "name": "Nitrate", "low": 0.0, "high": 191.0, "units": "µmol/l", "sources": ["ices", "glodapv3"],
        "how": "The 99.9th percentile of the ICES samples (coastal water near rivers); the open ocean's, in GLODAPv3, is 45 µmol/kg.",
        "as": "nitrate",
    },
    "ammonium": {
        "name": "Ammonium", "low": 0.0, "high": 195.0, "units": "µmol/l", "sources": ["ices"],
        "how": "The 99.9th percentile of the ICES samples.",
        "as": "ammonium",
    },
    "phosphate": {
        "name": "Phosphate", "low": 0.0, "high": 14.2, "units": "µmol/l", "sources": ["ices", "glodapv3"],
        "how": "The 99.9th percentile of the ICES samples; the open ocean's, in GLODAPv3, is 3.3 µmol/kg.",
        "as": "phosphate",
    },
    "silicate": {
        "name": "Silicate", "low": 0.0, "high": 177.0, "units": "µmol/kg", "sources": ["glodapv3", "ices"],
        "how": "The 99.9th percentile of GLODAPv3 (the deep North Pacific); the ICES samples' is 135 µmol/l.",
        "as": "silicate",
    },
    "iron": {
        "name": "Dissolved iron", "low": 0.0, "high": 8.39, "units": "nmol/l", "sources": ["geotraces"],
        "how": "The 99.9th percentile of the GEOTRACES and Tagliabue et al. samples.",
        "as": "iron",
    },
    "alkalinity": {
        "name": "Alkalinity", "low": 1551.0, "high": 2732.0, "units": "µmol/kg", "sources": ["ices", "glodapv3"],
        "how": "The 0.1st and 99.9th percentiles of the ICES samples (1.59 to 2.80 mEq/l, taking 1.025 kg/l), which reach further than GLODAPv3's (1849 to 2604 µmol/kg).",
        "as": "alkalinity",
    },
    "dic": {
        "name": "Dissolved inorganic carbon", "low": 1769.0, "high": 2420.0, "units": "µmol/kg", "sources": ["glodapv3", "ices"],
        "how": "The 0.1st percentile of GLODAPv3 and the 99.9th of the ICES samples (GLODAPv3's is 2395).",
        "as": "dic",
    },
    "ph": {
        "name": "pH", "low": 7.0, "high": 8.93, "units": "1", "sources": ["ices", "glodapv3"],
        "how": "The 0.1st and 99.9th percentiles of the ICES samples, mostly on the NBS scale; GLODAPv3's open ocean, on the total scale, is 7.50 to 8.39.",
        "as": "ph",
    },
    "pco2": {
        "name": "Surface ocean pCO2", "low": 139.0, "high": 624.0, "units": "uatm", "sources": ["socat"],
        "how": "The 0.1st and 99.9th percentiles of SOCAT's gridded fCO2.",
        "as": "pco2",
    },
    "co2flux": {
        "name": "Air-sea CO2 flux", "low": -6.1, "high": 6.1, "units": "mol m-2 yr-1", "sources": ["mpisom"],
        "how": "The 0.1st and 99.9th percentiles of MPI-SOM-FFN (-5.5 to 6.1), the larger either way, as models count a flux into the ocean as positive or negative.",
        "as": "co2flux",
    },
    "omegaaragonite": {
        "name": "Aragonite saturation state", "low": 0.40, "high": 4.20, "units": "1", "sources": ["glodapv2_mapped"],
        "how": "The 0.1st and 99.9th percentiles of the mapped climatology.",
        "as": "omegaaragonite",
    },
    "omegacalcite": {
        "name": "Calcite saturation state", "low": 0.60, "high": 6.30, "units": "1", "sources": ["glodapv2_mapped"],
        "how": "The 0.1st and 99.9th percentiles of the mapped climatology.",
        "as": "omegacalcite",
    },
    "chlorophyll": {
        "name": "Chlorophyll", "low": 0.0, "high": 100.0, "units": "mg/m^3", "sources": ["argo_chlorophyll", "ices"],
        "how": "BGC-Argo's global range test reaches 100 (and -0.2, for the error of a sensor; 0 here); the ICES samples' 99.9th percentile is 62 µg/l.",
        "as": "chlorophyll",
    },
    "kd490": {
        "name": "Light attenuation", "low": 0.0, "high": 3.39, "units": "m-1", "sources": ["occci"],
        "how": "The 99.9th percentile of Kd490 over the north-west European shelf.",
        "as": "kd490",
    },
    "doc": {
        "name": "Dissolved organic carbon", "low": 0.0, "high": 554.0, "units": "µmol/kg", "sources": ["hansell", "hansell2009"],
        "how": "The 99.9th percentile of the compilation (Arctic shelves fed by rivers); the open ocean's is 34 to 80 µmol/kg. "
        "The lower bound is 0: models such as ERSEM leave the refractory DOC out.",
        "as": "doc",
    },
    "poc": {
        "name": "Particulate organic carbon", "low": 0.0, "high": 843.0, "units": "µmol/kg", "sources": ["hansell"],
        "how": "The 99.9th percentile of the compilation's POC.",
        "as": "poc",
    },
    "mesozooplankton": {
        "name": "Mesozooplankton carbon biomass", "low": 0.0, "high": 345.0, "units": "mg C/m^3", "sources": ["maredat"],
        "how": "MAREDAT's largest mesozooplankton biomass, the largest of COPEPOD too.",
        "as": "poc",
    },
    "microzooplankton": {
        "name": "Microzooplankton carbon biomass", "low": 0.0, "high": 304.0, "units": "mg C/m^3", "sources": ["maredat"],
        "how": "MAREDAT's largest microzooplankton biomass (5 to 200 µm, the nanoflagellates included).",
        "as": "poc",
    },
    "bacteria": {
        "name": "Bacteria carbon biomass", "low": 0.0, "high": 58.0, "units": "mg C/m^3", "sources": ["maredat"],
        "how": "MAREDAT's largest picoheterotroph biomass.",
        "as": "poc",
    },
    "diatoms": {
        "name": "Diatom carbon biomass", "low": 0.0, "high": 4155.0, "units": "mg C/m^3", "sources": ["maredat"],
        "how": "MAREDAT's largest diatom biomass.",
        "as": "poc",
    },
    "nanophytoplankton": {
        "name": "Nanophytoplankton carbon biomass", "low": 0.0, "high": 1248.0, "units": "mg C/m^3", "sources": ["maredat"],
        "how": "MAREDAT's largest biomass of Phaeocystis, the nanophytoplankton it has.",
        "as": "poc",
    },
    "picophytoplankton": {
        "name": "Picophytoplankton carbon biomass", "low": 0.0, "high": 449.0, "units": "mg C/m^3", "sources": ["maredat"],
        "how": "MAREDAT's largest picophytoplankton biomass.",
        "as": "poc",
    },
    "microphytoplankton": {
        "name": "Microphytoplankton carbon biomass", "low": 0.0, "high": 4155.0, "units": "mg C/m^3", "sources": ["maredat"],
        "how": "MAREDAT has no dinoflagellates: the largest biomass of diatoms, the other microphytoplankton.",
        "as": "poc",
    },
    "macrobenthos": {
        "name": "Macrobenthos", "low": 0.0, "high": 28020.0, "units": "mg C/m^2", "sources": ["nsbs"],
        "how": "The largest biomass of the survey's 205 stations.",
        "as": "macrobenthos",
    },
}

# model variables recognised by name, and the quantity each is
NAMES = {
    # ERSEM (FABM), as NEMO-ERSEM, FVCOM-ERSEM and GOTM-ERSEM write it
    "N1_p": "phosphate", "N3_n": "nitrate", "N4_n": "ammonium", "N5_s": "silicate", "N7_f": "iron",
    "O2_o": "oxygen", "O2_osat": "oxygen", "O2_AOU": "aou", "O2_eO2mO2": "o2sat",
    "O3_c": "dic", "O3_TA": "alkalinity", "O3_pH": "ph", "O3_pCO2": "pco2", "O3_fair": "co2flux",
    "O3_Om_cal": "omegacalcite", "O3_Om_arg": "omegaaragonite",
    "P1_c": "diatoms", "P2_c": "nanophytoplankton", "P3_c": "picophytoplankton", "P4_c": "microphytoplankton",
    "B1_c": "bacteria", "Z4_c": "mesozooplankton", "Z5_c": "microzooplankton", "Z6_c": "microzooplankton",
    "light_xEPS": "kd490",
    # MEDUSA
    "DIN": "nitrate", "SIL": "silicate", "FER": "iron", "OXY": "oxygen", "DiC": "dic", "ALK": "alkalinity",
    # physics: NEMO, FVCOM, GETM and CMIP names
    "votemper": "temperature", "thetao": "temperature", "thetao_con": "temperature", "temp": "temperature",
    "tos": "temperature", "tos_con": "temperature", "sst": "temperature", "toce": "temperature",
    "vosaline": "salinity", "so": "salinity", "so_abs": "salinity", "salinity": "salinity", "salt": "salinity",
    "sos": "salinity", "sos_abs": "salinity", "soce": "salinity",
    "zos": "ssh", "sossheig": "ssh", "sshdyn": "ssh", "zeta": "ssh", "ssh": "ssh", "elev": "ssh",
    "uo": "uo", "vozocrtx": "uo", "u": "uo", "ua": "uo",
    "vo": "vo", "vomecrty": "vo", "v": "vo", "va": "vo",
    "siconc": "siconc", "soicecov": "siconc", "ileadfra": "siconc",
    "sithic": "sithick", "sithick": "sithick", "sivolu": "sithick", "iicethic": "sithick",
    "hfds": "hfds", "qt": "hfds", "qt_oce": "hfds", "sohefldo": "hfds",
}
# model variables that are a part of a quantity: alone, or summed with other
# parts of it, they take its bounds
PARTS = {
    "P1_Chl": "chlorophyll", "P2_Chl": "chlorophyll", "P3_Chl": "chlorophyll", "P4_Chl": "chlorophyll",
    "CHD": "chlorophyll", "CHN": "chlorophyll",
    "R1_c": "doc", "R2_c": "doc", "R3_c": "doc",
    "R4_c": "poc", "R6_c": "poc", "R8_c": "poc",
    "Y2_c": "macrobenthos", "Y3_c": "macrobenthos",
}


def quantity_of(preset, model_variable):
    """The quantity (a key of QUANTITIES) a variable is, from its preset (the
    variable OceanVal knows it as, see oceanval.sim_monitor.preset_of) or its
    model variable: one name of NAMES or PARTS, or a sum of names that are all
    the same quantity, or parts of it. None if none."""
    from oceanval import model_expr

    if preset in QUANTITIES:
        return preset
    if not model_variable:
        return None
    kind = model_expr.kind(model_variable)
    names = model_expr.names(model_variable)
    if kind == model_expr.NAME:
        return NAMES.get(names[0]) or PARTS.get(names[0])
    if kind != model_expr.SUM:
        return None
    # a sum of parts of one quantity is that quantity; a sum of anything else (two
    # whole quantities, or a part and something else) is none OceanVal knows
    found = {PARTS.get(name) for name in names}
    if None in found or len(found) != 1:
        return None
    return found.pop()


# ---- the units ----

_LENGTH = {"m", "meter", "meters", "metre", "metres"}
_SPEED = {"m/s", "m s-1", "m s^-1", "m.s-1", "ms-1", "meters s-1", "meter s-1", "metres s-1", "m/sec", "meters/second", "m s**-1"}
_CENTIMETRES = {"cm"}
_CENTIMETRES_A_SECOND = {"cm/s", "cm s-1"}
_HEAT_FLUX = {"w/m2", "w/m^2", "w/m**2", "w m-2", "w m^-2", "w.m-2", "j/m2/s", "j m-2 s-1", "watt/m2", "watt m-2"}
_FRACTION = {"", "1", "-", "fraction", "fr", "0-1", "none", "dimensionless"}
_PERCENT = {"%", "percent", "percentage", "pct"}
_MICROATMOSPHERES = {"1e-6", "uatm", "µatm", "microatm", "micro-atm", "ppm", "ppmv", "1e-6 atm"}


def _clean(units):
    return re.sub(r"\s+", " ", str(units or "").strip()).lower()


def _same(note="The model's units are the source's."):
    return {"status": "same", "multiplier": 1.0, "adder": 0.0, "note": note}


def _scaled(multiplier, note):
    return {"status": "convert", "multiplier": multiplier, "adder": 0.0, "note": note}


def _unknown(note):
    return {"status": "unknown", "multiplier": None, "adder": None, "note": note}


def conversion(quantity, model_units, description=None):
    """How to turn the bounds of quantity into model_units: {"status"
    ("same", "convert" or "unknown"), "multiplier", "adder", "note"}, the bound
    in the model's units being bound × multiplier + adder. The physical
    quantities' units (lengths, speeds, heat fluxes, fractions, µatm), which
    oceanval.unit_conversion leaves to the user, are read here; the rest are
    oceanval.unit_conversion.suggest's."""
    from oceanval import unit_conversion

    found = QUANTITIES[quantity]
    units = _clean(model_units)
    if quantity in ("ssh", "sithick"):
        if units in _LENGTH:
            return _same()
        if units in _CENTIMETRES:
            return _scaled(100.0, "Converted by OceanVal from m to cm.")
        return _unknown(f"OceanVal does not know the units “{model_units}” of a length: give the bounds in the model's units.")
    if quantity in ("uo", "vo"):
        if units in _SPEED:
            return _same()
        if units in _CENTIMETRES_A_SECOND:
            return _scaled(100.0, "Converted by OceanVal from m/s to cm/s.")
        return _unknown(f"OceanVal does not know the units “{model_units}” of a speed: give the bounds in the model's units.")
    if quantity == "hfds":
        if units.replace(" ", "") in {unit.replace(" ", "") for unit in _HEAT_FLUX}:
            return _same()
        return _unknown(f"OceanVal does not know the units “{model_units}” of a heat flux: give the bounds in the model's units.")
    if quantity in ("siconc", "o2sat"):
        # a fraction (1 is a full cell, or saturated) or a percentage
        source_percent = found["units"] == "percent"
        if units in _PERCENT:
            return _same() if source_percent else _scaled(100.0, "Converted by OceanVal from a fraction to a percentage.")
        if units in _FRACTION:
            note = "" if units else " The files give no units: taken as a fraction."
            if source_percent:
                return _scaled(0.01, "Converted by OceanVal from a percentage to a fraction (1 is saturated)." + note)
            return _same("A fraction, as the source's." + note)
        return _unknown(f"OceanVal does not know the units “{model_units}”: give the bounds in the model's units.")
    if quantity == "pco2" and units in _MICROATMOSPHERES:
        return _same("A millionth of an atmosphere is a µatm: the model's units are the source's.")
    if quantity in ("ph", "omegaaragonite", "omegacalcite") and units in _FRACTION | {"total scale", "ph units", "ph"}:
        return _same("No units, as the source's.")
    if quantity == "salinity" and units in _FRACTION | {"1e-3", "0.001", "psu", "pss-78", "g/kg", "g kg-1"}:
        return _same("Salinity is on the same scale in these units.")
    if quantity == "temperature" and units in {"degc", "deg c", "°c", "celsius", "degrees_c", "degree_c", "degrees c", "degrees_celsius"}:
        return _same()
    if not units:
        return _unknown("The simulation's files do not give the units: give the bounds in the model's units.")
    found_conversion = unit_conversion.suggest(found.get("as", quantity), found["units"], model_units, model_description=description)
    if found_conversion["status"] == "unknown" or found_conversion["multiplier"] is None:
        return _unknown(f"OceanVal cannot convert {found['units']} into {model_units}: give the bounds in the model's units.")
    if found_conversion["status"] == "same":
        return _same()
    return {
        "status": "convert",
        "multiplier": float(found_conversion["multiplier"]),
        "adder": float(found_conversion["adder"] or 0.0),
        "note": "Converted by OceanVal" + (found_conversion["note"].split("Suggested by OceanVal", 1)[-1] if "Suggested by OceanVal" in found_conversion["note"] else "."),
    }


def rounded(value):
    """A bound as it is shown and kept: four significant figures."""
    if value == 0:
        return 0.0
    return float(f"{value:.4g}")


def literature(quantity, model_units, description=None):
    """The literature bounds of quantity in model_units: {"quantity", "low",
    "high", "units" (the model's), "origin": "literature", "sources", "how",
    "source_low", "source_high", "source_units", "conversion" (its note),
    "converted" (whether OceanVal changed the numbers)}, or, where the units
    cannot be converted, the same with low and high None."""
    found = QUANTITIES[quantity]
    change = conversion(quantity, model_units, description)
    made = {
        "quantity": quantity,
        "origin": "literature",
        "units": model_units or "",
        "sources": list(found["sources"]),
        "how": found["how"],
        "source_low": found["low"],
        "source_high": found["high"],
        "source_units": found["units"],
        "conversion": change["note"],
        "converted": change["status"] == "convert",
        "low": None,
        "high": None,
    }
    if change["multiplier"] is not None:
        ends = sorted(value * change["multiplier"] + change["adder"] for value in (found["low"], found["high"]))
        made["low"], made["high"] = rounded(ends[0]), rounded(ends[1])
    return made


def own(low, high, model_units):
    """Bounds the user gave, in the model's units."""
    return {"origin": "own", "low": float(low), "high": float(high), "units": model_units or "", "sources": []}


def off(model_units):
    """No bounds, as the user asked."""
    return {"origin": "off", "low": None, "high": None, "units": model_units or "", "sources": []}


def bounds_for(preset, model_variable, model_units, description=None):
    """The literature bounds of a variable (see literature), or None if OceanVal
    knows none for it."""
    quantity = quantity_of(preset, model_variable)
    if quantity is None:
        return None
    return literature(quantity, model_units, description)


def usable(bounds):
    """(low, high) of bounds to check against, or None."""
    if not bounds or bounds.get("low") is None or bounds.get("high") is None:
        return None
    return float(bounds["low"]), float(bounds["high"])


def check_given(given, names):
    """given, the bounds a user gave (monitor's bounds: {name: (low, high)}, or
    {name: None} for none), checked against names (the variables'): returns
    {name: (low, high) or None}. Raises ValueError saying what is wrong."""
    import math

    if given is None:
        return {}
    if not isinstance(given, dict):
        raise ValueError('bounds must be {name: (lowest, highest)} in the model\'s units, e.g. {"Temperature": (-2, 35)}, or left out.')
    checked = {}
    for name, pair in given.items():
        if name not in names:
            raise ValueError(f"bounds names {name!r}, which is not in variables.")
        if pair is None:
            checked[name] = None
            continue
        if isinstance(pair, (str, bytes)) or not hasattr(pair, "__len__") or len(pair) != 2:
            raise ValueError(f"{name}: give its bounds as (lowest, highest), or None for none.")
        try:
            low, high = (float(value) for value in pair)
        except (TypeError, ValueError):
            raise ValueError(f"{name}: its bounds must be numbers.") from None
        if not (math.isfinite(low) and math.isfinite(high)):
            raise ValueError(f"{name}: its bounds must be finite numbers.")
        if low >= high:
            raise ValueError(f"{name}: its lowest bound must be below its highest.")
        checked[name] = (low, high)
    return checked


def references_of(bounds_list):
    """The references (keys and texts) of the bounds given, in order of first use."""
    keys = []
    for bounds in bounds_list:
        for key in (bounds or {}).get("sources", []):
            if key not in keys:
                keys.append(key)
    return [(key, REFERENCES[key]) for key in keys]
