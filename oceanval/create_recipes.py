"""Write a ready-to-run matchup script for one simulation.

``create_recipes`` scans a simulation directory, works out which model
variable holds each observational variable OceanVal has a recipe for, and
writes out the script in ``docs-site/recipe-examples.py`` with those names
filled in. Recipes it could not find a model variable for are still written
out, but commented, so nothing is silently dropped. When run interactively,
it first asks you for the model variable of each one it could not identify.
Output that looks like raw FVCOM is read from its header, as CDO skips FVCOM's
mesh variables; matchup finds it the same way and opens it with nctoolkit's
open_fvcom, so the script needs nothing of its own for it. By default (gui=True), what was identified is
shown in a page in your web browser instead (see oceanval.recipes_gui), where
the model variables, the datasets to validate against, and each dataset's
years and whether to validate it through the water column can be changed
before the script is written.

The identification follows the approach ecoval takes in its ``matchup``:
model output rarely names its variables the way an observational dataset
does, so the match is made on the variables' ``long_name`` attributes
rather than on their names. Where several variables share one long_name, as
the parts of a BFM plankton group do ("Diatoms" for its carbon, nitrogen,
phosphorus and chlorophyll), their units tell them apart
(oceanval.variable_identify.qualified_long_names). ERSEM, BFM (through NEMO,
FABM or on its own) and NEMO-PISCES (PISCES and PISCES-QUOTA) output are
identified this way; tests/test_identify_models.py holds what each writes.
"""

import functools
import glob
import inspect
import json
import os
import re
import textwrap
import warnings

from oceanval.quiet_nc import nc
import xarray as xr

from oceanval import model_expr
from oceanval import netcdf_lock
from oceanval import prompts
from oceanval import release_figures
from oceanval import unfinished
from oceanval import user_recipes
from oceanval import variable_identify
from oceanval import live as interim_report
from oceanval.fvcom import fvcom_contents, is_fvcom
from oceanval.own_data import FIELDS as OWN_DATA_FIELDS


# The region argument on create_recipes, keyed by the catalogue's own
# "region" label (used for the section heading each recipe is printed
# under).
DOMAIN_REGIONS = {
    "global": "Global",
    "nwes": "Northwest European Shelf",
}

# The same for the point recipes, whose "nwes" region is the European one
# (ICES's datasets cover the European and neighbouring seas, not only the shelf).
POINT_DOMAIN_REGIONS = {
    "global": "Global",
    "nwes": "European",
}

# Every recipe on https://PlymouthMarineLaboratory.github.io/OceanVal/recipe-examples.py,
# in the order that page lists them. "arguments" are the source lines of the
# add_gridded_comparison call that follow the recipe, and "example_variable"
# is the placeholder name the page uses, kept for the commented-out blocks.
RECIPE_CATALOGUE = (
    {
        "variable": "alkalinity",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "talk",
        "notes": (
            "Alkalinity - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology covering 1972–2013, vertically resolved to 5500 m.",
            "Reported in micromoles per kilogram. See the GLODAPv2 reference",
            "(https://doi.org/10.5194/essd-8-325-2016).",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "chlorophyll",
        "recipe": "occci",
        "region": "Global",
        "example_variable": "chl",
        "notes": (
            "Chlorophyll - Ocean Colour CCI (https://esa-oceancolour-cci.org/)",
            "recipe: 'occci'",
            "Surface chlorophyll, reported in milligrams per cubic metre. The occci",
            "recipe also provides KD490.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "dic",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "dissic",
        "notes": (
            "Dissolved inorganic carbon - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology, 1972–2013, vertically resolved to 5500 m.",
            "Reported in micromoles per kilogram.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "kd490",
        "recipe": "occci",
        "region": "Global",
        "example_variable": "kd490",
        "notes": (
            "KD490 - Ocean Colour CCI (https://esa-oceancolour-cci.org/)",
            "recipe: 'occci'",
            "Diffuse attenuation coefficient at 490 nm, reported in inverse metres.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "nitrate",
        "recipe": "woa23",
        "region": "Global",
        "example_variable": "no3",
        "notes": (
            "Nitrate - World Ocean Atlas 2023 "
            "(https://www.ncei.noaa.gov/products/world-ocean-atlas)",
            "recipe: 'woa23'",
            "Vertically resolved to ~800 m. WOA23 nutrients use a single long-term",
            "climatology — see the WOA23 note below for temperature/salinity decadal",
            "periods.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "nitrate",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "no3",
        "notes": (
            "Nitrate - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology, 1972–2013, vertically resolved to 5500 m.",
            "Reported in micromoles per kilogram.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "omegaaragonite",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "omega_arg",
        "notes": (
            "Aragonite saturation state - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology, 1972–2013, vertically resolved to 5500 m.",
            "Calculated at in situ temperature and pressure; no units.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "omegacalcite",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "omega_cal",
        "notes": (
            "Calcite saturation state - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology, 1972–2013, vertically resolved to 5500 m.",
            "Calculated at in situ temperature and pressure; no units.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "oxygen",
        "recipe": "woa23",
        "region": "Global",
        "example_variable": "o2",
        "notes": (
            "Oxygen - World Ocean Atlas 2023 "
            "(https://www.ncei.noaa.gov/products/world-ocean-atlas)",
            "recipe: 'woa23'",
            "Vertically resolved to ~800 m.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "oxygen",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "o2",
        "notes": (
            "Oxygen - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology, 1972–2013, vertically resolved to 5500 m.",
            "Reported in micromoles per kilogram.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "ph",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "ph",
        "notes": (
            "pH - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology, 1972–2013, vertically resolved to 5500 m. Reported on",
            "the total scale at in situ temperature and pressure.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "phosphate",
        "recipe": "woa23",
        "region": "Global",
        "example_variable": "po4",
        "notes": (
            "Phosphate - World Ocean Atlas 2023 "
            "(https://www.ncei.noaa.gov/products/world-ocean-atlas)",
            "recipe: 'woa23'",
            "Vertically resolved to ~800 m.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "phosphate",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "po4",
        "notes": (
            "Phosphate - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology, 1972–2013, vertically resolved to 5500 m.",
            "Reported in micromoles per kilogram.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "salinity",
        "recipe": "woa23",
        "region": "Global",
        "example_variable": "so",
        "decadal": True,
        "notes": (
            "Salinity - World Ocean Atlas 2023 "
            "(https://www.ncei.noaa.gov/products/world-ocean-atlas)",
            "recipe: 'woa23'",
            "Uses a decadal climatology — start/end must fall within one supported",
            "period (see below).",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "silicate",
        "recipe": "woa23",
        "region": "Global",
        "example_variable": "si",
        "notes": (
            "Silicate - World Ocean Atlas 2023 "
            "(https://www.ncei.noaa.gov/products/world-ocean-atlas)",
            "recipe: 'woa23'",
            "Vertically resolved to ~800 m.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "silicate",
        "recipe": "glodap",
        "region": "Global",
        "example_variable": "si",
        "notes": (
            "Silicate - GLODAPv2.2016b (https://www.glodap.info/)",
            "recipe: 'glodap'",
            "Annual climatology, 1972–2013, vertically resolved to 5500 m.",
            "Reported in micromoles per kilogram.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "aou",
        "recipe": "woa23",
        "region": "Global",
        "example_variable": "aou",
        "notes": (
            "Apparent oxygen utilization - World Ocean Atlas 2023 "
            "(https://www.ncei.noaa.gov/products/world-ocean-atlas)",
            "recipe: 'woa23'",
            "The oxygen a water has lost since it left the surface, a measure of how",
            "much organic matter has been respired. Reported in micromoles per kilogram.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "o2sat",
        "recipe": "woa23",
        "region": "Global",
        "example_variable": "o2sat",
        "notes": (
            "Oxygen saturation - World Ocean Atlas 2023 "
            "(https://www.ncei.noaa.gov/products/world-ocean-atlas)",
            "recipe: 'woa23'",
            "Dissolved oxygen as a percentage of its saturation value at the water's",
            "temperature and salinity.",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "pco2",
        "recipe": "mpisom",
        "region": "Global",
        "example_variable": "spco2",
        "notes": (
            "Surface ocean pCO2 - MPI-SOM-FFN v2025 "
            "(https://www.ncei.noaa.gov/access/ocean-carbon-acidification-data-system/oceans/SPCO2_1982_present_ETH_SOM_FFN.html)",
            "recipe: 'mpisom'",
            "Monthly climatology of a gap-free reconstruction (a neural network trained on",
            "SOCAT's fCO2), 1 degree, surface only. Reported in micro-atmospheres.",
        ),
        "arguments": ("climatology=True,",),
    },
    {
        "variable": "co2flux",
        "recipe": "mpisom",
        "region": "Global",
        "example_variable": "fgco2",
        "notes": (
            "Air-sea CO2 flux - MPI-SOM-FFN v2025 "
            "(https://www.ncei.noaa.gov/access/ocean-carbon-acidification-data-system/oceans/SPCO2_1982_present_ETH_SOM_FFN.html)",
            "recipe: 'mpisom'",
            "Monthly climatology of the flux worked out from the reconstructed pCO2, in",
            "moles of carbon per square metre per year. The product is negative where the",
            "ocean takes CO2 up: OceanVal reverses it, so that, as in CMIP6's fgco2 and",
            "ERSEM's fair, positive is into the ocean.",
        ),
        "arguments": ("climatology=True,",),
    },
    {
        "variable": "pco2",
        "recipe": "socat",
        "region": "Global",
        "example_variable": "spco2",
        "notes": (
            "Surface ocean fCO2 - SOCATv2026 (https://www.socat.info/)",
            "recipe: 'socat'",
            "Monthly 1 degree means of ship and mooring measurements (the cruise-weighted",
            "mean fCO2, flags A to D, WOCE 2), 1970 to 2025, with nothing where nothing",
            "was measured. It is fCO2, which is within about 0.5% of pCO2.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "mesozooplankton",
        "recipe": "copepod",
        "region": "Global",
        "example_variable": "zmeso",
        # the depths, in metres, the observations are a mean over (parsers.BUILT_RECIPES)
        "depth_mean": (0, 200),
        "notes": (
            "Mesozooplankton carbon biomass - NOAA COPEPOD "
            "(https://www.st.nmfs.noaa.gov/copepod/biomass/biomass-fields.html)",
            "recipe: 'copepod'",
            "Monthly climatology of net-sampled zooplankton (330 um mesh) as carbon, on a",
            "0.25 degree grid where there are samples, in milligrams of carbon per cubic",
            "metre, a mean over the top 200 m: the simulation is averaged over 0-200 m too",
            "(or the sea floor, where that is shallower), which needs the cell thickness.",
        ),
        "arguments": ("climatology=True,",),
    },
) + (
    {
        "variable": "temperature",
        "recipe": "cobe2",
        "region": "Global",
        "example_variable": "thetao",
        "notes": (
            "Temperature - COBE-SST 2 (https://psl.noaa.gov/data/gridded/data.cobe2.html)",
            "recipe: 'cobe2'",
            "Monthly sea surface temperature, useful for validating against a full time",
            "series rather than a climatology.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "temperature",
        "recipe": "oisst",
        "region": "Global",
        "example_variable": "thetao",
        "notes": (
            "Temperature - NOAA OISST v2.1 (https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html)",
            "recipe: 'oisst'",
            "Monthly sea surface temperature from satellites and in situ data, without gaps,",
            "on a 0.25 degree grid from September 1981.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "temperature",
        "recipe": "coraltemp",
        "region": "Global",
        "example_variable": "thetao",
        "notes": (
            "Temperature - NOAA Coral Reef Watch CoralTemp v3.1 (https://coralreefwatch.noaa.gov/product/5km/index_5km_sst.php)",
            "recipe: 'coraltemp'",
            "Monthly satellite sea surface temperature, without gaps, on a 0.05 degree grid",
            "from 1985. Only the model's area is downloaded, at the full resolution, so it",
            "suits regional models: use 'oisst' or 'cobe2' for a global one.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "temperature",
        "recipe": "ostia",
        "region": "Global",
        # offered in the window only for a model identified as the northwest European shelf (see recipes_gui)
        "only_domain": "nwes",
        "example_variable": "thetao",
        "notes": (
            "Temperature - Met Office OSTIA reprocessed, Copernicus Marine (https://doi.org/10.48670/moi-00168)",
            "recipe: 'ostia'",
            "Monthly means of daily satellite and in situ foundation sea surface temperature,",
            "without gaps, on a 0.05 degree grid from 1982. It needs the copernicusmarine",
            "toolbox and a free Copernicus Marine login (run `copernicusmarine login` once).",
            "Only the model's area is downloaded, at the full resolution, so it suits",
            "regional models: use 'oisst' or 'cobe2' for a global one.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "temperature",
        "recipe": "woa23",
        "region": "Global",
        "example_variable": "thetao",
        "decadal": True,
        "notes": (
            "Temperature - World Ocean Atlas 2023 "
            "(https://www.ncei.noaa.gov/products/world-ocean-atlas)",
            "recipe: 'woa23'",
            "Uses a decadal climatology, vertically resolved to ~800 m. start/end must",
            "fall within one supported period (see below).",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    },
    {
        "variable": "siconc",
        "recipe": "oisst",
        "region": "Global",
        "example_variable": "siconc",
        "notes": (
            "Sea-ice concentration - NOAA OISST v2.1 sea ice (https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html)",
            "recipe: 'oisst'",
            "Monthly sea-ice area fraction (0 to 1) on a 0.25 degree grid from September 1981.",
            "The file leaves open water empty: OceanVal makes it 0, using OISST's land mask.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "siconc",
        "recipe": "nsidc",
        "region": "Global",
        "example_variable": "siconc",
        "notes": (
            "Sea-ice concentration - NOAA/NSIDC CDR of Passive Microwave Sea Ice Concentration v6 "
            "(https://nsidc.org/data/g02202/versions/6)",
            "recipe: 'nsidc'",
            "Monthly sea-ice area fraction (0 to 1) of both polar regions from November 1978,",
            "on NSIDC's 25 km polar grids. Each region's whole record is downloaded (about",
            "120 MB each), its land, coast and pole hole left out, and put on a 0.25 degree grid.",
        ),
        "arguments": ("climatology=False,",),
    },
    {
        "variable": "siconc",
        "recipe": "cobe2",
        "region": "Global",
        "example_variable": "siconc",
        "notes": (
            "Sea-ice concentration - COBE-SST 2 sea ice (https://psl.noaa.gov/data/gridded/data.cobe2.html)",
            "recipe: 'cobe2'",
            "Monthly sea-ice area fraction (0 to 1) on a 1 degree grid, from 1850 to 2019.",
            "Its few values above 1 are taken as 1.",
        ),
        "arguments": ("climatology=False,",),
    },
)

_SHELF_RECIPES = (
    ("ammonium", "Ammonium"),
    ("chlorophyll", "Chlorophyll"),
    ("nitrate", "Nitrate"),
    ("oxygen", "Oxygen"),
    ("phosphate", "Phosphate"),
    ("salinity", "Salinity"),
    ("silicate", "Silicate"),
)

RECIPE_CATALOGUE = RECIPE_CATALOGUE + tuple(
    {
        "variable": variable,
        "recipe": "nsbc",
        "region": "Northwest European Shelf",
        "example_variable": variable,
        "notes": (
            f"{title} - North Sea Biogeochemical Climatology",
            "recipe: 'nsbc'",
        ),
        "arguments": (
            "climatology=True,",
            "vertical=False,  # set True to validate the full water column",
        ),
    }
    for variable, title in _SHELF_RECIPES
)

# The units each gridded recipe's observations are in, as the observation files
# state them (those for temperature in the WOA23 recipe, and for KD490,
# are the documented ones, as their files are not held locally). They are shown
# in the units step of the oceanval window and in the Units column of
# https://PlymouthMarineLaboratory.github.io/OceanVal/recipes.html, which a test keeps the same.
_GRIDDED_UNITS = {
    ("alkalinity", "glodap"): "micro-mol kg-1",
    ("dic", "glodap"): "micro-mol kg-1",
    ("nitrate", "glodap"): "micro-mol kg-1",
    ("omegaaragonite", "glodap"): "1",
    ("omegacalcite", "glodap"): "1",
    ("oxygen", "glodap"): "micro-mol kg-1",
    ("phosphate", "glodap"): "micro-mol kg-1",
    ("silicate", "glodap"): "micro-mol kg-1",
    ("chlorophyll", "occci"): "milligram m-3",
    ("kd490", "occci"): "m-1",
    ("nitrate", "woa23"): "micromoles_per_kilogram",
    ("oxygen", "woa23"): "micromoles_per_kilogram",
    ("aou", "woa23"): "micromoles_per_kilogram",
    ("pco2", "mpisom"): "uatm",
    ("co2flux", "mpisom"): "mol m-2 yr-1",
    ("pco2", "socat"): "uatm",
    ("mesozooplankton", "copepod"): "mg C m-3",
    ("o2sat", "woa23"): "percent",
    ("ph", "glodap"): "total scale",
    ("phosphate", "woa23"): "micromoles_per_kilogram",
    ("salinity", "woa23"): "1",
    ("silicate", "woa23"): "micromoles_per_kilogram",
    ("temperature", "cobe2"): "degC",
    ("temperature", "oisst"): "degC",
    ("temperature", "coraltemp"): "degC",
    ("temperature", "ostia"): "degC",
    ("temperature", "woa23"): "degC",
    # an area fraction, 0 to 1 (OISST's file says "percent", but its values are fractions)
    ("siconc", "cobe2"): "1",
    ("siconc", "oisst"): "1",
    ("siconc", "nsidc"): "1",
    ("ammonium", "nsbc"): "mmol/m^3",
    ("chlorophyll", "nsbc"): "mg/m^3",
    ("nitrate", "nsbc"): "mmol/m^3",
    ("oxygen", "nsbc"): "mmol/m^3",
    ("phosphate", "nsbc"): "mmol/m^3",
    ("salinity", "nsbc"): "1",
    ("silicate", "nsbc"): "mmol/m^3",
}

# The years each gridded recipe's observations cover, and the web page about
# them, which the create_recipes window shows in the i beside each source. The
# climatologies are averages over these years: NSBC's from its files' names and
# ICDC's page, WOA23's and GLODAPv2.2016b's from their documentation (WOA23's
# nutrients are from bottles alone, its oxygen from bottles, CTDs and floats).
_WOA23_PAGE = "https://www.ncei.noaa.gov/products/world-ocean-atlas"
_GLODAP_PAGE = "https://www.glodap.info/index.php/mapped-data-product/"
_COVERAGE = {
    "glodap": {
        "spatial": "1° × 1°, 33 depth levels",
        "temporal": "Annual (one climatology, not monthly)",
        "years": "1972–2013",
        "note": "A climatology of the data from these years, normalised to 2002.",
        "url": _GLODAP_PAGE,
    },
    "occci": {
        "spatial": "4 km",
        "temporal": "Monthly",
        "years": "1997 to the present",
        "range": (1997, None),
        "note": "Monthly observations, not a climatology.",
        "url": "https://www.oceancolour.org/",
    },
    "cobe2": {
        "spatial": "1° × 1°",
        "temporal": "Monthly",
        "years": "1850 to the present",
        "range": (1850, None),
        "note": "Monthly observations, not a climatology.",
        "url": "https://psl.noaa.gov/data/gridded/data.cobe2.html",
    },
    "oisst": {
        "spatial": "0.25° × 0.25°",
        "temporal": "Monthly (means of daily fields)",
        "years": "1981 to the present",
        "range": (1981, None),
        "note": "Monthly observations, not a climatology, from September 1981.",
        "url": "https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html",
    },
    "coraltemp": {
        "spatial": "0.05° × 0.05° (about 5 km)",
        "temporal": "Monthly",
        "years": "1985 to the present",
        "range": (1985, None),
        "note": "Monthly observations, not a climatology. Only the model's area is downloaded, at 0.05 degrees: for regional models.",
        "url": "https://coralreefwatch.noaa.gov/product/5km/index_5km_sst.php",
    },
    "ostia": {
        "spatial": "0.05° × 0.05° (about 5 km)",
        "temporal": "Monthly (means of daily fields)",
        "years": "1982 to the present",
        "range": (1982, None),
        "note": "Monthly means of daily observations, not a climatology. You must be logged in to the Copernicus Marine store: run `copernicusmarine login` once (it needs the copernicusmarine toolbox and a free account). Only the model's area is downloaded, at 0.05 degrees: for regional models.",
        "url": "https://doi.org/10.48670/moi-00168",
    },
    "woa23": {
        "spatial": "1° × 1°, standard depth levels",
        "temporal": "Monthly climatology",
        "years": "1965–2022",
        "note": "A climatology of all the data from these years.",
        "url": _WOA23_PAGE,
    },
    "mpisom": {
        "spatial": "1° × 1°, surface only",
        "temporal": "Monthly climatology",
        "years": "1985–2024",
        "note": "A climatology of the monthly fields of a reconstruction from SOCAT (v2024) observations, not direct observations.",
        "url": "https://www.ncei.noaa.gov/access/ocean-carbon-acidification-data-system/oceans/SPCO2_1982_present_ETH_SOM_FFN.html",
    },
    "socat": {
        "spatial": "1° × 1°, surface only",
        "temporal": "Monthly",
        "years": "1970–2025",
        "range": (1970, 2025),
        "note": "Monthly observations, not a climatology: only the months and cells that were sampled.",
        "url": "https://www.socat.info/",
    },
    "copepod": {
        "spatial": "0.25° × 0.25°, mean over the top 200 m",
        "temporal": "Monthly climatology",
        "years": "All the years in the COPEPOD database, which are not given",
        "note": "A climatology of net samples of all years, a mean over the top 200 m, 330 um mesh.",
        "url": "https://www.st.nmfs.noaa.gov/copepod/biomass/biomass-fields.html",
    },
    "nsbc": {
        "spatial": "0.25° × 0.25°, standard depth levels",
        "temporal": "Monthly climatology",
        "years": "1960–2014",
        "note": "A climatology of the data from these years.",
        "url": "https://www.geo.uni-hamburg.de/en/service/icdc/data/ocean/nsbc.html",
    },
    "nsidc": {
        "spatial": "25 km polar grids, put on a 0.25° × 0.25° grid",
        "temporal": "Monthly",
        "years": "1978 to the present",
        "range": (1978, None),
        "note": "Monthly observations, not a climatology, from November 1978, of the Arctic and the Antarctic only.",
        "url": "https://nsidc.org/data/g02202/versions/6",
    },
}
# a recipe whose coverage differs for one of its variables, by (variable,
# recipe): COBE2's sea ice ends in 2019, its sea surface temperature does not
_VARIABLE_COVERAGE = {
    ("siconc", "cobe2"): dict(_COVERAGE["cobe2"], years="1850 to 2019", range=(1850, 2019)),
}
# the decadal periods WOA23 publishes temperature and salinity for, as
# find_recipe() understands them
_WOA23_PERIODS = (
    (1955, 1964),
    (1965, 1974),
    (1975, 1984),
    (1985, 1994),
    (1995, 2004),
    (2005, 2014),
    (2015, 2022),
)

# WOA23's temperature and salinity are published for each decade
_DECADAL_COVERAGE = {
    "years": "1955–2022, as a climatology of each decade: "
    + ", ".join(f"{first}–{last}" for first, last in _WOA23_PERIODS),
    "spatial": "1° × 1°, standard depth levels",
    "temporal": "Monthly climatology of each decade",
    "note": "The decade used is the one the years given for it sit inside.",
    "url": _WOA23_PAGE,
}

RECIPE_CATALOGUE = tuple(
    dict(
        entry,
        units=_GRIDDED_UNITS[entry["variable"], entry["recipe"]],
        coverage=(
            _DECADAL_COVERAGE
            if entry.get("decadal")
            else _VARIABLE_COVERAGE.get((entry["variable"], entry["recipe"]), _COVERAGE[entry["recipe"]])
        ),
    )
    for entry in RECIPE_CATALOGUE
)

# The point (in-situ) recipes. Unlike the gridded catalogue above, each
# source's are only written into the generated script for the domain of its
# region (GLODAPv3's for "global", ICES's for "nwes"), or when one is selected
# by hand (see build_recipe_script), rather than for every domain
# commented-out.
#
# The GLODAPv3 bottle data: (variable, title, what its values are), its units
# as the file gives them (see oceanval.glodap)
_GLODAPV3_RECIPES = (
    ("alkalinity", "Total Alkalinity", "reported in micromoles per kilogram"),
    ("chlorophyll", "Chlorophyll", "reported in micrograms per kilogram"),
    ("dic", "Dissolved inorganic carbon", "reported in micromoles per kilogram"),
    ("doc", "Dissolved organic carbon", "reported in micromoles per litre"),
    ("nitrate", "Nitrate", "reported in micromoles per kilogram"),
    ("oxygen", "Oxygen", "reported in micromoles per kilogram"),
    ("ph", "pH", "on the total scale at in situ conditions"),
    ("phosphate", "Phosphate", "reported in micromoles per kilogram"),
    ("silicate", "Silicate", "reported in micromoles per kilogram"),
)

# the Hansell et al. DOM compilation: (variable, title, what its values are, the
# years they are in), its units as the workbook gives them (see oceanval.hansell)
_HANSELL_RECIPES = (
    ("doc", "Dissolved organic carbon", "reported in micromoles per kilogram", "1994–2021"),
    ("poc", "Particulate organic carbon", "reported in micromoles per kilogram", "1995–2018"),
)

# the World Ocean Database bottle data: (variable, title, what its values are), its
# units as the files give them (see oceanval.wod)
_WOD_RECIPES = (
    ("alkalinity", "Total Alkalinity", "reported in micromoles per litre"),
    ("chlorophyll", "Chlorophyll", "reported in micrograms per litre"),
    ("dic", "Dissolved inorganic carbon", "reported in millimoles per litre"),
    ("nitrate", "Nitrate", "reported in micromoles per kilogram"),
    ("oxygen", "Oxygen", "reported in micromoles per kilogram"),
    ("ph", "pH", "on the scale each was measured on"),
    ("phosphate", "Phosphate", "reported in micromoles per kilogram"),
    ("silicate", "Silicate", "reported in micromoles per kilogram"),
)

# ICES's (variable, title, dataset, units)
_ICES_RECIPES = (
    ("temperature", "Temperature", "CTD profiles and bottle data", "degrees Celsius"),
    ("salinity", "Salinity", "CTD profiles and bottle data", "practical salinity units"),
    ("alkalinity", "Total Alkalinity", "Bottle and low resolution CTD data", "milliequivalents per litre"),
    ("ammonium", "Ammonium", "Bottle and low resolution CTD data", "micromoles per litre"),
    ("chlorophyll", "Chlorophyll", "Bottle and low resolution CTD data", "micrograms per litre"),
    ("nitrate", "Nitrate", "Bottle and low resolution CTD data", "micromoles per litre"),
    ("oxygen", "Oxygen", "Bottle and low resolution CTD data", "millilitres per litre"),
    ("ph", "pH", "Bottle and low resolution CTD data", "pH units"),
    ("phosphate", "Phosphate", "Bottle and low resolution CTD data", "micromoles per litre"),
    ("silicate", "Silicate", "Bottle and low resolution CTD data", "micromoles per litre"),
)

# the units of the point observations, as the Units column of the point recipes
# table at https://PlymouthMarineLaboratory.github.io/OceanVal/recipes.html gives them,
# which a test keeps the same
_POINT_UNITS = {
    ("temperature", "ices"): "\u00b0C",
    ("salinity", "ices"): "dimensionless",
    ("alkalinity", "ices"): "mEq/l",
    ("ammonium", "ices"): "\u00b5mol/l",
    ("chlorophyll", "ices"): "\u00b5g/l",
    ("nitrate", "ices"): "\u00b5mol/l",
    ("oxygen", "ices"): "ml/l",
    ("ph", "ices"): "pH units",
    ("phosphate", "ices"): "\u00b5mol/l",
    ("silicate", "ices"): "\u00b5mol/l",
    ("alkalinity", "glodapv3"): "\u00b5mol/kg",
    ("chlorophyll", "glodapv3"): "\u00b5g/kg",
    ("dic", "glodapv3"): "\u00b5mol/kg",
    ("doc", "glodapv3"): "\u00b5mol/l",
    ("doc", "hansell"): "\u00b5mol/kg",
    ("poc", "hansell"): "\u00b5mol/kg",
    ("nitrate", "glodapv3"): "\u00b5mol/kg",
    ("oxygen", "glodapv3"): "\u00b5mol/kg",
    ("ph", "glodapv3"): "total scale",
    ("phosphate", "glodapv3"): "\u00b5mol/kg",
    ("silicate", "glodapv3"): "\u00b5mol/kg",
    ("stratification", "ices"): "\u00b0C, J/m\u00b3, m",
    ("stratification", "en4"): "\u00b0C, J/m\u00b3, m",
    ("temperature", "en4"): "\u00b0C",
    ("salinity", "en4"): "dimensionless",
    ("alkalinity", "wod"): "\u00b5mol/l",
    ("chlorophyll", "wod"): "\u00b5g/l",
    ("dic", "wod"): "mmol/l",
    ("nitrate", "wod"): "\u00b5mol/kg",
    ("oxygen", "wod"): "\u00b5mol/kg",
    ("ph", "wod"): "pH units",
    ("phosphate", "wod"): "\u00b5mol/kg",
    ("silicate", "wod"): "\u00b5mol/kg",
    ("macrobenthos", "nsbs"): "mg C/m2",
    ("iron", "geotraces"): "nmol/l",
}

# the years a point source covers, and its web page, for the i beside it
_POINT_COVERAGE = {
    "nsbs": {
        "years": "1986",
        "range": (1986, 1986),
        "spatial": "Point observations at stations across the North Sea, on the sea bed",
        "temporal": "One survey, in April and May 1986, matched by month",
        "note": (
            "Macrobenthos biomass of 205 samples of the ICES North Sea Benthos Survey, "
            "as ash-free dry weight taken as carbon at 0.5 g C per g."
        ),
        "url": "https://marineinfo.org/doc/dataset/67",
    },
    "glodapv3": {
        "years": "1972–2023",
        "range": (1972, 2023),
        "spatial": "Point observations at cruise stations, at the depths sampled",
        "temporal": "Individual samples, by date",
        "note": "Bottle samples from 1181 cruises, adjusted for differences between cruises.",
        "url": "https://glodap.info/index.php/merged-and-adjusted-data-product-v3/",
    },
    "ices": {
        "spatial": "Point observations at stations, at the depths sampled",
        "temporal": "Individual samples, by date",
        "note": "Observations from the ICES Oceanographic database, downloaded for the model's area and years.",
        "url": "https://ocean.ices.dk",
    },
    "hansell": {
        "spatial": "Point observations at cruise stations, at the depths sampled",
        "temporal": "Individual samples, by date",
        "note": "Bottle samples from 223 cruises, with good (WOCE flag 2) values kept.",
        "url": "https://www.ncei.noaa.gov/data/oceans/ncei/ocads/metadata/0227166.html",
    },
    "geotraces": {
        "years": "1978–2021",
        "range": (1978, 2021),
        "spatial": "Point observations at cruise stations, at the depths sampled",
        "temporal": "Individual samples, matched by month",
        "note": (
            "Dissolved iron from GEOTRACES IDP2025 (2005–2021, flags 1, 2 and 6) and the Tagliabue et al. "
            "compilation (1978–2014), with casts in both kept once and values above 10 nM left out."
        ),
        "url": "https://doi.org/10.5285/42c92148-8d03-8be6-e063-7086abc09f0c",
    },
    "wod": {
        "years": "1900 to the present",
        "range": (1900, None),
        "spatial": "Point observations at stations, at the depths sampled",
        "temporal": "Individual samples, by date",
        "note": (
            "Bottle data from the World Ocean Database, read a year at a time for the model's area alone. "
            "Few bottle samples reach it for the years since 2018."
        ),
        "url": "https://www.ncei.noaa.gov/products/world-ocean-database",
    },
    "en4": {
        "years": "1900 to the present",
        "range": (1900, None),
        "spatial": "Profiles at the places sampled, at the depths sampled",
        "temporal": "Individual profiles, by date",
        "note": (
            "Quality controlled profiles of the whole ocean, downloaded a year at a time: "
            "0.5 to 0.9 GB a year since 2012, less before."
        ),
        "url": "https://www.metoffice.gov.uk/hadobs/en4/",
    },
}

# the variable worked out from casts of temperature and salinity (oceanval.stratification):
# its model variable is the temperature's, and its salinity the salinity's, so it is never
# looked for in the model output itself
STRATIFICATION = "stratification"
DERIVED_VARIABLES = {STRATIFICATION: "temperature"}
# why a chosen stratification recipe is written commented out
STRATIFICATION_THICKNESS_NOTE = (
    "Stratification is worked out through the water column, which needs the model's cell",
    'thickness: give matchup thickness= (e.g. "e3t"), then uncomment this block.',
)
# why a chosen dissolved iron recipe is written commented out
IRON_THICKNESS_NOTE = (
    "Dissolved iron is matched through the water column, which needs the model's cell",
    'thickness: give matchup thickness= (e.g. "e3t"), then uncomment this block.',
)
STRATIFICATION_NOTE = (
    "Stratification of each cast: surface minus bottom temperature, the potential energy anomaly",
    "(of temperature alone, and of temperature and salinity) and the mixed layer depth, of the",
    "observations and of the model at the cast's depths. The model's temperature and salinity",
    "are those of the temperature and salinity recipes, and the temperature and salinity",
    "matchups through the water column are made from the same casts.",
)

# the section of the script each point source is written in
POINT_SECTIONS = {
    "glodapv3": "Global - GLODAPv3 bottle data",
    "hansell": "Global - Hansell et al. DOM compilation",
    "wod": "Global - World Ocean Database bottle data",
    "ices": "European - ICES point observations",
    "en4": "Global - EN4 profiles",
    "nsbs": "North Sea - North Sea Benthos Survey",
    "geotraces": "Global - GEOTRACES and Tagliabue et al. dissolved iron",
}

_STRATIFICATION_RECIPES = (
    {
        "variable": STRATIFICATION,
        "recipe": "ices",
        "region": "European",
        "units": _POINT_UNITS[STRATIFICATION, "ices"],
        "example_variable": "temperature",
        "notes": (
            "Stratification - ICES Oceanographic database (https://ocean.ices.dk)",
            "recipe: 'ices'",
            *STRATIFICATION_NOTE,
            "CTD profiles and bottle data with good (quality flag 0) flags.",
        ),
        "arguments": (),
        # always matched by the day of each cast (see oceanval.parsers.STRATIFICATION_POINT_TIME_RES)
        "fixed_point_time_res": ("year", "month", "day"),
        "coverage": {
            **_POINT_COVERAGE["ices"],
            "note": "Casts of temperature and salinity from the ICES Oceanographic database, downloaded for the model's area and years.",
        },
    },
    {
        "variable": STRATIFICATION,
        "recipe": "en4",
        "region": "Global",
        "units": _POINT_UNITS[STRATIFICATION, "en4"],
        "example_variable": "temperature",
        "notes": (
            "Stratification - EN4 profiles (https://www.metoffice.gov.uk/hadobs/en4/)",
            "recipe: 'en4'",
            *STRATIFICATION_NOTE,
            "EN.4.2.2 profiles, quality controlled. Each year is downloaded whole, for the",
            "whole ocean: 0.5 to 0.9 GB a year since 2012.",
        ),
        "arguments": (),
        "fixed_point_time_res": ("year", "month", "day"),
        "coverage": _POINT_COVERAGE["en4"],
    },
)

_EN4_RECIPES = tuple(
    {
        "variable": variable,
        "recipe": "en4",
        "region": "Global",
        "units": _POINT_UNITS[variable, "en4"],
        "example_variable": variable,
        "notes": (
            f"{title} - EN4 profiles (https://www.metoffice.gov.uk/hadobs/en4/)",
            "recipe: 'en4'",
            f"EN.4.2.2 profiles, 1900 to the present, {reported}, quality controlled.",
            "Each year is downloaded whole, for the whole ocean: 0.5 to 0.9 GB a year since 2012.",
        ),
        "arguments": ("vertical=False,  # set True to validate the full water column",),
        "coverage": _POINT_COVERAGE["en4"],
    }
    for variable, title, reported in (
        ("temperature", "Temperature", "potential temperature in degrees C"),
        ("salinity", "Salinity", "practical salinity"),
    )
)

POINT_RECIPE_CATALOGUE = _STRATIFICATION_RECIPES + tuple(
    {
        "variable": variable,
        "recipe": "glodapv3",
        "region": "Global",
        "units": _POINT_UNITS[variable, "glodapv3"],
        "coverage": _POINT_COVERAGE["glodapv3"],
        "example_variable": variable,
        "notes": (
            f"{title} - GLODAPv3 bottle data (https://glodap.info)",
            "recipe: 'glodapv3'",
            f"Bottle samples, 1972–2023, {reported}.",
            "Only samples with good (WOCE flag 2) flags are kept.",
        ),
        "arguments": ("vertical=False,  # set True to validate the full water column",),
    }
    for variable, title, reported in _GLODAPV3_RECIPES
) + tuple(
    {
        "variable": variable,
        "recipe": "hansell",
        "region": "Global",
        "units": _POINT_UNITS[variable, "hansell"],
        "coverage": {**_POINT_COVERAGE["hansell"], "years": years, "range": tuple(int(x) for x in years.split("–"))},
        "example_variable": variable,
        "notes": (
            f"{title} - Hansell et al. DOM compilation (https://www.ncei.noaa.gov/data/oceans/ncei/ocads/metadata/0227166.html)",
            "recipe: 'hansell'",
            f"Bottle samples, {years}, {reported}.",
            "Only samples with good (WOCE flag 2) flags, and values above zero, are kept.",
        ),
        "arguments": ("vertical=False,  # set True to validate the full water column",),
    }
    for variable, title, reported, years in _HANSELL_RECIPES
) + tuple(
    {
        "variable": variable,
        "recipe": "wod",
        "region": "Global",
        "units": _POINT_UNITS[variable, "wod"],
        "coverage": _POINT_COVERAGE["wod"],
        "example_variable": variable,
        "notes": (
            f"{title} - World Ocean Database bottle data (https://www.ncei.noaa.gov/products/world-ocean-database)",
            "recipe: 'wod'",
            f"Bottle samples, 1900 to the present (few since 2018), {reported}.",
            "Only values whose WOD flags (the value's, its depth's and its cast's) are 0 are kept.",
            "Each year is read for the model's area alone, from the file of the whole ocean.",
        ),
        "arguments": ("vertical=False,  # set True to validate the full water column",),
    }
    for variable, title, reported in _WOD_RECIPES
) + tuple(
    {
        "variable": variable,
        "recipe": "ices",
        "region": "European",
        "units": _POINT_UNITS[variable, "ices"],
        "example_variable": variable,
        "notes": (
            f"{title} - ICES Oceanographic database (https://ocean.ices.dk)",
            "recipe: 'ices'",
            f"{dataset}, reported in {units}.",
            "Only observations with good (quality flag 0) flags are kept.",
        ),
        "arguments": ("vertical=False,  # set True to validate the full water column",),
        "coverage": _POINT_COVERAGE["ices"],
    }
    for variable, title, dataset, units in _ICES_RECIPES
) + _EN4_RECIPES + (
    {
        "variable": "macrobenthos",
        "recipe": "nsbs",
        "region": "European",
        "units": _POINT_UNITS["macrobenthos", "nsbs"],
        "coverage": _POINT_COVERAGE["nsbs"],
        "example_variable": "macrobenthos",
        "notes": (
            "Macrobenthos - North Sea Benthos Survey (https://marineinfo.org/doc/dataset/67)",
            "recipe: 'nsbs'",
            "The carbon biomass of the animals of the sea bed caught on a 1 mm sieve, at",
            "205 stations of the ICES survey of April and May 1986. Its ash-free dry weight",
            "is taken as carbon at 0.5 g C per g. The model's should be its macrofauna",
            "(ERSEM's deposit and suspension feeders), not its meiofauna. One spring is",
            "matched by month, with every year of the model: no model's benthos is of 1986.",
        ),
        "arguments": (),
        # how it is always matched, which cannot be chosen (see oceanval.parsers.NSBS_POINT_TIME_RES)
        "fixed_point_time_res": ("month",),
    },
    {
        "variable": "iron",
        "recipe": "geotraces",
        "region": "Global",
        "units": _POINT_UNITS["iron", "geotraces"],
        "coverage": _POINT_COVERAGE["geotraces"],
        "example_variable": "iron",
        "notes": (
            "Dissolved iron - GEOTRACES IDP2025 (https://doi.org/10.5285/42c92148-8d03-8be6-e063-7086abc09f0c)",
            "and the Tagliabue et al. compilation (https://www.bodc.ac.uk/geotraces/data/historical/)",
            "recipe: 'geotraces'",
            "Water samples, 1978–2021, in nmol/l (GEOTRACES's nmol/kg converted with each sample's",
            "density). GEOTRACES values flagged good, probably good or below detection (half the",
            "detection limit) are kept; a cast in both is kept once, and values above 10 nM are left out.",
            "There are too few for years to be told apart, so each is matched with the model's same",
            "month of every year, through the water column. Offered for global models only.",
        ),
        "arguments": (),
        # through the water column, with nothing to tick (see oceanval.parsers.add_point_comparison)
        "always_vertical": True,
        # how it is always matched, which cannot be chosen (see oceanval.parsers.GEOTRACES_POINT_TIME_RES)
        "fixed_point_time_res": ("month",),
        # offered only for a global model: its observations are too sparse for any other
        "global_only": True,
    },
)

# the observational variables the catalogues can match a model variable to
RECIPE_VARIABLES = tuple(
    dict.fromkeys(
        entry["variable"] for entry in RECIPE_CATALOGUE + POINT_RECIPE_CATALOGUE
    )
)

# where the recipes the user registered are listed, in place of a region
USER_REGION = "Your recipes"


def _user_entry(recipe, cwd=None):
    """The catalogue entry for one recipe in a .oceanvalrc file: as the
    built-in ones, with "user" set, the key for "recipe" and the source for
    its "label"."""
    variable, key = recipe["variable"], recipe["key"]
    short_name, long_name, title = (
        user_recipes.labels(variable, cwd) or (variable, variable, variable.title())
    )
    point = recipe["kind"] == "point"
    units = recipe.get("units")
    notes = [
        f"{title} - {recipe['source']} (your recipe, in {recipe['path']})",
        f"recipe: '{key}'",
        *user_recipes.wrap(recipe.get("source_info") or ""),
    ]
    if units:
        notes.append(f"Reported in {units}.")
    arguments = ()
    if recipe.get("depth_resolved"):
        arguments = ("vertical=False,  # set True to validate the full water column",)
    return {
        "variable": variable,
        "recipe": key,
        "region": USER_REGION,
        "label": recipe["source"],
        "title": title,
        "long_name": long_name,
        "example_variable": variable,
        "notes": tuple(notes),
        "arguments": arguments,
        "units": units,
        "user": True,
        "climatology": bool(recipe.get("climatology")) and not point,
        "where": recipe["where"],
        "path": recipe["path"],
        "point": point,
    }


def _user_entries(cwd=None):
    return [_user_entry(recipe, cwd) for recipe in user_recipes.load(cwd)]


def released(variable):
    """Whether variable is in this release: not hidden by a variable row of
    release_figures.csv set to N. A hidden one is offered nowhere (the windows,
    create_recipes()'s script, the Info panel), but a script naming its recipes
    still runs: RECIPE_CATALOGUE, POINT_RECIPE_CATALOGUE and RECIPE_VARIABLES
    keep it."""
    return variable not in release_figures.hidden_variables()


def gridded_catalogue(cwd=None):
    """RECIPE_CATALOGUE, and then the user's own gridded recipes (see
    oceanval.user_recipes) for the directory cwd, the one worked in by
    default. Those of a variable not released are left out."""
    return tuple(
        e for e in RECIPE_CATALOGUE + tuple(e for e in _user_entries(cwd) if not e["point"])
        if released(e["variable"])
    )


def point_catalogue(cwd=None):
    """POINT_RECIPE_CATALOGUE, and then the user's own point recipes, but those of a
    variable not released."""
    return tuple(
        e for e in POINT_RECIPE_CATALOGUE + tuple(e for e in _user_entries(cwd) if e["point"])
        if released(e["variable"])
    )


def recipe_variables(cwd=None):
    """RECIPE_VARIABLES, and then the variables only the user's own recipes
    are for, but those not released."""
    return tuple(
        variable
        for variable in RECIPE_VARIABLES + tuple(
            variable
            for variable in dict.fromkeys(e["variable"] for e in _user_entries(cwd))
            if variable not in RECIPE_VARIABLES
        )
        if released(variable)
    )


# The matchup() and validate() arguments the create_recipes window can set, in
# the order they are written into the script. Only ones changed from the
# function's own default are written. time_shift has no box: the oceanval
# window writes the answer to matchup's question about the model's times
MATCHUP_SETTINGS = (
    "lon_lim",
    "lat_lim",
    "cores",
    "thickness",
    "point_time_res",
    "time_shift",
    "overwrite",
    "ask",
    "out_dir",
    "exclude",
    "require",
    "as_missing",
    "domain_mask",
)
VALIDATE_SETTINGS = ("subregions", "pdf", "word", "concise", "omit")


def _defaults(function, names):
    parameters = inspect.signature(function).parameters
    return {name: parameters[name].default for name in names}


def matchup_defaults():
    """matchup()'s own default for each argument the window can set."""
    from oceanval.matchall import matchup

    return _defaults(matchup, MATCHUP_SETTINGS)


def validate_defaults():
    """validate()'s own default for each argument the window can set."""
    # validate is defined in oceanval/__init__.py, after this module is imported
    import oceanval

    return _defaults(oceanval.validate, VALIDATE_SETTINGS)


def _changed_settings(settings):
    """The settings that differ from matchup's and validate's defaults.

    Returned as ([(name, value)], [(name, value)]), matchup's then validate's.
    """
    if not settings:
        return [], []
    return tuple(
        [
            (name, settings[name])
            for name, default in defaults.items()
            if name in settings and settings[name] != default
        ]
        for defaults in (matchup_defaults(), validate_defaults())
    )


def _literal(value):
    """A setting's value as Python source: 5 rather than 5.0, and strings in
    double quotes like the rest of the script."""
    if value is None or isinstance(value, bool):
        return repr(value)
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, dict):
        return (
            "{"
            + ", ".join(f"{_literal(key)}: {_literal(item)}" for key, item in value.items())
            + "}"
        )
    return "[" + ", ".join(_literal(item) for item in value) + "]"


def _long_names(contents):
    return [str(name) for name in contents.long_name]


def _matching_variables(contents, long_names):
    """The model variables whose long_name is one of long_names."""
    matched = contents.loc[[name in long_names for name in _long_names(contents)]]
    return list(dict.fromkeys(matched.variable))


# a quota or ratio of one constituent to another: "quotum", "ratio", "PIC/POC", "Chl/C"
_RATIO = re.compile(
    r"\bquot|\bratio\b|\b(?:pic|poc|chl|c|n|p|si|fe)\s*/\s*(?:pic|poc|chl|c|n|p|si|fe)\b"
)

# the carbonate system's other quantities, which FABM-BFM's long_names put after the
# carbon's own ("dissolved inorganic carbon alkalinity [umol/kg]") and are not the carbon
_OTHER_CARBONATE = (
    "alkalinity", "partial pressure", "fugacity", "calcite", "aragonite", "bicarbonate", "co2(aq)",
)

# the word a plankton group's long_names have in them, by the variable
_PLANKTON_TERMS = {
    "mesozooplankton": "mesozooplankton",
    "microzooplankton": "microzooplankton",
    "diatoms": "diatom",
    "picophytoplankton": "picophytoplankton",
    "bacteria": "bacteria",
}


def _bare_chlorophyll(name):
    """Whether a long_name is the pigment alone, with nothing to say whose:
    "Chlorophyll-a", "chlorophyll a concentration"."""
    words = re.findall(r"[a-z]+", name.lower())
    rest = [w for w in words if w not in ("chlorophyll", "chlorophyl", "chl", "a", "concentration", "mass", "of", "in", "sea", "water")]
    return not rest


def _candidate_long_names(variable, contents):
    """The long_names in a file that describe one observational variable.

    This is ecoval's generate_mapping, narrowed to the variables OceanVal
    has recipes for. Each rule leans on how the long_name is worded, and
    rules out the benthic and riverine variables that are named after the
    same quantity.
    """
    # a quota or ratio ("Quotum PIC/POC in Phytoplankton", "Quotum Chl/C in
    # Phytoplankton", BFM's) is never the quantity it names
    names = [name for name in _long_names(contents) if not _RATIO.search(name.lower())]

    def plain(term, *excluded):
        # sea ice's own salinity and temperature are output beside the
        # ocean's, on a category axis that makes them look like water column
        return [
            name
            for name in names
            if term in name.lower()
            and not any(word in name.lower() for word in ("benthic", "river"))
            and not re.search(r"\b(?:ice|snow)\b", name.lower())
            and not any(word in name.lower() for word in excluded)
        ]

    if variable == "temperature":
        # air temperature is stored alongside sea temperature in coupled runs
        return plain("temperature", "air")

    if variable == "macrobenthos":
        # the biomass of the animals of the sea bed that a 1 mm sieve keeps: ERSEM's
        # deposit and suspension feeders ("benthic deposit feeder carbon"), which are
        # summed, or a model's macrofauna or macrobenthos. Not its meiofauna, which
        # the sieve lets through, nor the rates named after the animals ("benthic
        # deposit feeders predation of meiofauna carbon"), which name something "of",
        # "to", "from" or "by" them, nor their nitrogen or phosphorus.
        animals = re.compile(
            r"(?:deposit|suspension|filter)[ _-]?feeder|macro[ _-]?(?:benth|fauna|zoobenth)"
        )
        process_words = (
            "production", "release", "uptake", "loss", "respiration", "mortality", "grazing",
            "predation", "scaveng", "excretion", "egestion", "ingestion", "flux", "rate",
            "result", "integrated", "meio", "nitrogen", "phosph", "silic",
        )
        matches = []
        for name in names:
            lowered = name.lower()
            if not animals.search(lowered) or any(word in lowered for word in process_words):
                continue
            stripped = re.sub(r"\b(?:mass |mole )?(?:concentration|content|amount|biomass)s? of ", "", lowered)
            if not re.search(r"\b(?:of|to|from|by)\b", stripped):
                matches.append(name)
        carbon = [name for name in matches if "carbon" in name.lower()]
        return carbon or matches

    if variable == "oxygen":
        return plain("oxygen", "saturation", "util", "flux")

    if variable == "aou":
        return [x for x in plain("oxygen", "flux") if "utili" in x.lower() or "aou" in x.lower().split()]

    if variable == "o2sat":
        # the saturation, as a percentage or a fraction, not the concentration
        # of oxygen the water would hold at saturation
        return [
            x
            for x in plain("oxygen", "flux", "util")
            if "saturation" in x.lower() and not re.search(r"concentration|solubility|\bsat\b.*\bvalue", x.lower())
        ]

    if variable == "silicate":
        # some models name it after the silicic acid rather than the salt. The silica
        # in plankton or particles is not the nutrient ("Diatoms Silicate Concentration",
        # "Sinking biogenic Silicate Concentration", PISCES's; ERSEM's "diatoms
        # silicate" and "medium-size pom silicate"; BFM's "Particulate Organic Matter silicate")
        held = (
            "diatom", "biogenic", "sinking", "particulate", "pom", "phyto", "plankton", "detrit",
            "biomass", "sediment",
        )
        matches = plain("silicate", *held)
        return matches + [name for name in plain("silicic", *held) if name not in matches]

    if variable == "ph":
        # ecoval's own rule reads ("pH" in x) or (" ph " in x) and ..., which
        # binds so that a benthic pH slips through; the exclusions belong to
        # every spelling. pH as a word, in any case (PISCES writes "PH")
        return [
            name
            for name in names
            if re.search(r"(?<![a-z])ph(?![a-z])", name.lower())
            and not any(word in name.lower() for word in ("benthic", "river", "sediment"))
        ]

    if variable == "alkalinity":
        matches = plain("alkalinity")
        if matches:
            return matches
        # BFM's alkalinity (O3h) is written with its carbon's long_name; its units,
        # in equivalents, are what says it is alkalinity
        units = variable_identify._units_of(contents)
        return [
            name
            for name, model_variable in zip(_long_names(contents), contents.variable)
            if name in names and variable_identify.constituent(units.get(str(model_variable))) == "equivalents"
        ]

    if variable == "kd490":
        return [
            name
            for name in names
            if "atten" in name.lower() and "coeff" in name.lower()
        ]

    if variable == "chlorophyll":
        # PISCES spells it "chlorophyl" ("Nano chlorophyl Concentration") or writes
        # "Chl" ("Picophytoplankton Chl biomass"); its rates are not the pigment
        process_words = ("production", "synthesis", "uptake", "loss", "limitation", "grazing", "mortality")
        matches = [
            name
            for name in plain("", *process_words)
            if "chlorophyl" in name.lower() or re.search(r"\bchl\b", name.lower())
        ]
        if len(matches) > 1:
            # a model reporting a total as well as its phytoplankton types
            # would otherwise double count: a total is named so, or is the
            # pigment alone ("Chlorophyll-a", BFM's beside its types' P1l...)
            matches = [name for name in matches if "total" not in name.lower() and not _bare_chlorophyll(name)]
        return matches

    # the carbonate system's other parts, and dissolved organic carbon, which
    # OceanVal has GLODAP's data for: an air-sea flux, a natural or abiotic
    # tracer (as CMIP6 has beside dissic) or a preformed one is not the same
    carbon_excluded = ("flux", "natural", "abiotic", "preformed", "anthropogenic", "saturation", "rate")
    if variable == "dic":
        # PISCES writes "Dissolved inorganic Concentration". FABM-BFM puts the
        # carbonate system's other quantities after the carbon's own name, and
        # where it gives the carbon twice, the one called total is it
        matches = [
            name
            for name in dict.fromkeys(
                plain("dissolved inorganic carbon", *carbon_excluded)
                + plain("dissolved inorganic concentration", *carbon_excluded)
                + plain("total co2", *carbon_excluded)
                + [x for x in names if re.search(r"\bDIC\b", x)]
            )
            if name in plain("", *carbon_excluded, *_OTHER_CARBONATE)
            and not re.search(r"(?<![a-z])ph(?![a-z])", name.lower())
        ]
        totals = [name for name in matches if "total" in name.lower()]
        return totals if len(matches) > 1 and len(totals) == 1 else matches

    if variable == "doc":
        # ERSEM's is the carbon of its labile, semi-labile and semi-refractory
        # dissolved organic matter (R1 to R3), which are summed. A rate (of
        # loss, remineralisation...) or a depth integral is named after the
        # same carbon and is not the concentration.
        process_words = (
            "production", "release", "uptake", "loss", "remineral", "degradation", "decay",
            "respiration", "exudation", "excretion", "mortality", "sinking", "export",
            "integrated", "depth",
        )
        # PISCES writes "Dissolved organic Concentration" (its DON and DOP say N and P);
        # BFM's labile DOM is "Labile Dissolved Organic Matter", its carbon told by
        # its units (see variable_identify.qualified_long_names)
        matches = [
            name
            for name in plain("", *carbon_excluded, *process_words)
            if "dissolved organic carbon" in name.lower()
            or "dissolved organic concentration" in name.lower()
            or ("dissolved organic matter" in name.lower() and name.lower().endswith("carbon"))
        ]
        # a model's total is the sum of its parts, so it stands alone
        totals = [name for name in matches if "total" in name.lower()]
        return totals if len(totals) == 1 else matches

    if variable == "pco2":
        # the partial pressure or fugacity of the sea water's CO2, not the atmosphere's, an anomaly or a flux
        matches = [
            name
            for name in plain("", "flux", "atmospher", "air", "delta", "anomal", "gradient", "difference")
            if re.search(r"p\s?co2|f\s?co2|partial pressure of (?:carbon dioxide|co2)|fugacity", name.lower())
        ]
        # a model giving both (BFM's "Oceanic pCO2" and "CO2 fugacity"): the partial pressure
        pressures = [name for name in matches if re.search(r"p\s?co2|partial pressure", name.lower())]
        return pressures if len(matches) > 1 and pressures else matches

    if variable == "co2flux":
        # the air-sea flux of CO2; PISCES's is "DIC flux", a surface field, not
        # the sediment's ("DIC sediment flux")
        surface = set(_long_names(contents.query("nlevels == 1"))) if "nlevels" in contents.columns else set()
        return [
            name
            for name in plain("", "river", "alkalinity", "sediment")
            if "flux" in name.lower()
            and (
                re.search(r"co2|carbon dioxide", name.lower())
                and re.search(r"air|atmosph|surface|exchange", name.lower())
                or (re.search(r"\bdic\b", name.lower()) and name in surface)
            )
        ]

    if variable in _PLANKTON_TERMS:
        # a plankton group's carbon biomass ("diatoms carbon", ERSEM's P1_c), not
        # its chlorophyll or the rates named after it ("bacteria uptake of DOC",
        # "mesozooplankton predation of bacteria carbon", "total microzooplankton
        # loss to POC"): a rate names something "of", "to" or "from" the group
        process_words = (
            "production", "release", "uptake", "loss", "loass", "respiration", "mortality", "grazing",
            "predation", "scaveng", "excretion", "integrated", "flux", "chlorophyll", "specific",
        )
        matches = []
        for name in plain(_PLANKTON_TERMS[variable], *process_words):
            lowered = re.sub(r"\b(?:mass |mole )?(?:concentration|content|amount|biomass)s? of ", "", name.lower())
            if not re.search(r"\b(?:of|to|from|by)\b", lowered):
                matches.append(name)
        # a model giving its carbon, nitrogen and phosphorus: the carbon is the biomass
        carbon = [name for name in matches if "carbon" in name.lower()]
        return carbon or matches

    if variable in ("omegacalcite", "omegaaragonite"):
        mineral = "calcite" if variable == "omegacalcite" else "aragonite"
        return [
            name
            for name in plain(mineral, "flux", "rate", "production", "dissolution")
            if "saturation" in name.lower() or "omega" in name.lower()
        ]

    if variable == "poc":
        # ERSEM's is the carbon of its small, medium and large particulate organic
        # matter ("pom": R4, R6, R8), summed, and nothing in it says "POC". What does
        # say "POC" is the rates around it: "loss to POC", "uptake of POC", "flux of
        # particulate organic carbon". So the carbon must be named, as a thing and
        # not as the object of a process, and the processes' words are left out.
        process_words = (
            "production", "release", "uptake", "loss", "loass", "remineral", "degradation", "decay",
            "respiration", "exudation", "excretion", "mortality", "sinking", "export", "integrated",
            "depth", "penetration", "scaveng", "grazing", "predation", "ingestion", "egestion",
            "sedimentation", "burial", "buried",
        )
        # PISCES's are "Small organic carbon Concentration" and "Big organic carbon
        # Concentration": organic carbon that is not dissolved, nor a total of both
        carbon_of_particles = re.compile(
            r"\bpoc\b|particulate organic carbon|"
            r"(?:\bpom\b|particulate organic matter|particulate matter|detri\w+).*\bcarbon\b|"
            r"\b(?:small|big|large|medium|slow|fast)[\s-]+(?:sinking\s+)?organic carbon\b"
        )
        # "loss to POC", "uptake of buried POC", "flux of particulate organic carbon from ..."
        object_of_process = re.compile(
            r"\b(?:to|of|from|into)\s+(?:(?:buried|detrital|benthic|pelagic)\s+)?"
            r"(?:poc|particulate organic (?:carbon|matter))"
        )
        matches = []
        for name in plain("", *carbon_excluded, *process_words):
            lowered = re.sub(r"\b(?:concentration|content|amount|biomass|stock)s? of ", "", name.lower())
            if carbon_of_particles.search(lowered) and not object_of_process.search(lowered):
                matches.append(name)
        # a model's total is the sum of its parts, so it stands alone
        totals = [name for name in matches if "total" in name.lower()]
        return totals if len(totals) == 1 else matches

    if variable == "iron":
        # dissolved iron (ERSEM's "dissolved iron", MEDUSA's "pelagic iron nutrient", PISCES's
        # "Dissolved iron Concentration"), not the iron of plankton, particles or the sediment,
        # nor what goes in and out of it or how it limits growth
        # (quotas and ratios are left out with every variable's; "ratio" here once
        # also left out every "concentration", PISCES's "Dissolved Iron Concentration".)
        # Nor the iron of one oxidation state (PISCES's "Iron III concentration"), held
        # by ligands ("Complexed Iron concentration with L1") or by plankton ("Nano
        # iron Concentration", diazotrophs' biomass), or what is exported or precipitated.
        excluded = (
            "sediment", "scaveng", "integrated", "flux", "deposition", "input", "output", "limit",
            "rate", "uptake", "phyto", "diatom", "flagellate", "plankton", "particulate", "particle",
            "organic", "colloid", "ligand", "dust", "quota", "zoo", "bacteria", "detrit",
            "release", "remineral", "production", "loss", "excretion", "grazing", "mortality",
            "source", "sink", "hydrotherm", "result", "pool", "biomass", "diazotroph", "export",
            "precipitat", "nano", "pico", "complex",
        )
        return [
            name for name in plain("", *excluded)
            if re.search(r"\biron\b|\bfe\b", name.lower())
            and not re.search(r"\biron i{1,3}\b|\bfe ?(?:i{1,3}|[23]\+?)(?![a-z0-9])|\bfe\(", name.lower())
        ]

    if variable == "siconc":
        # the share of a cell covered by sea ice ("Sea-ice area fraction", "Ice
        # fraction", "ice concentration", CMIP's "Sea-Ice Area Percentage"), not
        # a sea-ice model's per-category fields (on an axis that looks like
        # levels), its masks ("Ice mask (0 if ice conc. lower than 15%...)",
        # "Fraction of time steps with sea ice") or its melt ponds
        excluded = (
            "categor", "pond", "mask", "time step", "snow", "albedo", "thickness", "volume",
            "salinity", "temperature", "flux", "shelf", "iceberg", "melt", "tendency", "velocity",
        )
        return [
            name
            for name in names
            if re.search(r"\bice\b", name.lower().replace("-", " "))
            and re.search(r"\b(?:fraction|concentration|percentage|cover)\b", name.lower())
            and not any(word in name.lower() for word in excluded)
        ]

    return plain(variable)


def _nitrate_fallback(contents, mapping):
    """Use a single nitrogen nutrient variable when nitrate is not named."""
    if mapping.get("nitrate") is not None or mapping.get("ammonium") is not None:
        return None
    nitrogen = contents.loc[
        [
            "nitrogen" in name.lower() and "nutrient" in name.lower()
            for name in _long_names(contents)
        ]
    ]
    if len(nitrogen) != 1:
        return None
    warnings.warn("No nitrate variable found, using the nitrogen nutrient variable")
    return list(nitrogen.variable)[0]


def _user_variable_match(variable, long_name, contents):
    """The one model variable that is, or describes, a variable only the
    user's own recipes are for, or None.

    There are no rules for such a variable to go by, so it is the model
    variable named for it, or else the one whose long_name holds its long
    name, and only if there is just one: a guess that could be wrong is
    left for the user to make.
    """
    names = list(dict.fromkeys(contents.variable))
    named = [name for name in names if str(name).lower() == variable.lower()]
    if len(named) == 1:
        return named[0]
    phrase = long_name.lower()
    matches = [
        name
        for name, described in zip(contents.variable, _long_names(contents))
        if phrase
        and phrase in described.lower()
        and not any(word in described.lower() for word in ("benthic", "river"))
    ]
    matches = list(dict.fromkeys(matches))
    return matches[0] if len(matches) == 1 else None


def generate_recipe_mapping(path, fvcom=False, cwd=None):
    """Map each recipe variable to the model variable holding it in one file.

    Returns a dict keyed by the observational variable name. Variables the
    file does not hold, and ones it describes ambiguously, map to None.
    fvcom=True reads a raw FVCOM file. cwd is the directory the user's own
    recipes are read for (see oceanval.user_recipes).
    """
    return _recipe_mapping(path, fvcom, cwd)[0]


def _recipe_mapping(path, fvcom=False, cwd=None):
    """generate_recipe_mapping's mapping, and the names of the file's
    variables with more than one vertical level."""
    # the window's threads read files too (see oceanval.netcdf_lock). standard_names_of
    # takes the lock itself, so it is called outside this block
    with netcdf_lock.LOCK:
        if fvcom:
            # CDO skips the variables on FVCOM's mesh, temperature and salinity
            # among them
            contents = fvcom_contents(path)
        else:
            contents = nc.open_data(path, checks=False).contents
    return contents_mapping(contents, cwd, variable_identify.standard_names_of(path))


def _one_or_all(variable, contents, model_variables):
    """Several model variables found for one variable, as far as they can be
    told apart, and whether they are to be summed.

    - Variables written with one long_name, whose units say the same thing is
      measured, are that quantity in different units (BFM's DIC in umol/kg and
      its O3c in mg C/m3, both "Dissolved Inorganic Carbon"): the first by name
      is kept, as voted_mapping breaks its ties.
    - The carbon of several mesozooplankton groups (BFM's "Carnivorous
      Mesozooplankton" and "Omnivorous Mesozooplankton", Z3c and Z4c) adds up
      to the mesozooplankton, so all are kept and summed.
    - A sum of the parts of chlorophyll, DOC, POC and macrobenthos, as before.
    """
    if len(model_variables) < 2:
        return model_variables, False
    rows = contents.loc[contents.variable.isin(model_variables)]
    written = set(rows["written_long_name"]) if "written_long_name" in rows.columns else set(rows.long_name)
    units = variable_identify._units_of(rows)
    measured = {variable_identify.constituent(units.get(str(name))) for name in rows.variable}
    if len(written) == 1 and len(measured - {None}) <= 1:
        return sorted(model_variables)[:1], False
    if variable == "mesozooplankton":
        return model_variables, all("carbon" in str(name).lower() for name in rows.long_name)
    return model_variables, variable in ("chlorophyll", "doc", "poc", "macrobenthos")


def contents_mapping(contents, cwd=None, standard_names=None):
    """_recipe_mapping's mapping and water-column variables, from a file's
    contents as nctoolkit gives them (variable, long_name and nlevels, and
    unit if it is there). standard_names is {model variable: standard_name},
    which nctoolkit does not give, for oceanval.variable_identify, which
    fills in what the long_names leave unmatched."""
    contents = contents.assign(long_name=[str(x) for x in contents.long_name])
    # the long_names as written, and as searched: a long_name several variables share
    # (BFM's "Diatoms" for P1c, P1n, P1p and P1l) followed by what the units say each is
    contents = contents.assign(
        written_long_name=contents.long_name,
        long_name=variable_identify.qualified_long_names(contents),
    )

    surface_contents = contents.query("nlevels == 1").reset_index(drop=True)
    depth_contents = contents.query("nlevels > 1").reset_index(drop=True)
    # the water column is searched first: a model reporting both a 3D field
    # and a surface diagnostic of the same quantity means the 3D one, and
    # searching the two together would only make the pair look ambiguous
    searches = [depth_contents, surface_contents]

    # a variable's name as model_expr reads it: siconc-t as it is, in quotes only where it could be a subtraction too
    present = [str(x) for x in contents.variable]

    def written(name):
        return model_expr.written(name, present)

    mapping = {}
    for variable in RECIPE_VARIABLES:
        mapping[variable] = None
        if variable in DERIVED_VARIABLES:
            continue
        for search in searches:
            # a variable whose long_names are easily taken for another (oxygen saturation
            # for an air-sea flux of it) is only looked for among those with units that suit
            search = variable_identify.fitting(variable, search)
            if len(search) == 0:
                continue
            model_variables = _matching_variables(
                search, _candidate_long_names(variable, search)
            )
            model_variables, summed = _one_or_all(variable, search, model_variables)
            if len(model_variables) > 1 and not summed:
                # no way to tell which of them the recipe wants
                break
            if model_variables:
                mapping[variable] = "+".join(written(name) for name in model_variables)
                break
        if mapping[variable] is None:
            # what the long_names leave unmatched, by the standard_names and
            # the names models give their variables (water column first)
            for search in searches:
                if len(search) == 0:
                    continue
                found, _ = variable_identify.identify(variable, search, standard_names)
                if found is not None:
                    mapping[variable] = found
                    break

    nitrogen_source = depth_contents if len(depth_contents) > 0 else surface_contents
    fallback = _nitrate_fallback(nitrogen_source, mapping)
    if fallback is not None:
        mapping["nitrate"] = written(fallback)

    # variables only the user's own recipes are for
    for variable in recipe_variables(cwd):
        if variable in mapping:
            continue
        mapping[variable] = None
        long_name = (user_recipes.labels(variable, cwd) or (None, variable))[1]
        for search in searches:
            if len(search) == 0:
                continue
            found = _user_variable_match(variable, long_name, search)
            if found is not None:
                mapping[variable] = written(found)
                break

    # these carry no long_name worth matching on, so they go by name
    variables = list(contents.variable)
    for variable, model_variable in (
        ("temperature", "votemper"),
        ("salinity", "vosaline"),
        ("ph", "ph"),
    ):
        if mapping.get(variable) is None and model_variable in variables:
            mapping[variable] = model_variable

    with_derived(mapping)
    return mapping, set(depth_contents.variable)


def with_derived(mapping):
    """mapping (recipe variable to model variable, changed in place) with each
    variable worked out from another (DERIVED_VARIABLES) given that one's:
    stratification is matched with the model's temperature."""
    for variable, source in DERIVED_VARIABLES.items():
        # only when that one is found: a mapping of nothing found stays empty
        if mapping.get(source) is not None:
            mapping[variable] = mapping[source]
    return mapping


def _file_pattern(path):
    """A file name with its dates blanked out, so one stream groups together."""
    name = os.path.basename(path)
    name = re.sub(r"\d{4,}", "**", name)
    return re.sub(r"\d{2,}", "**", name)


def _passes_filters(path, exclude=None, require=None):
    """Whether matchup() would use a file, given its exclude and require.

    As there, only the file's name is checked: it is left out if it contains
    any word in exclude, or if it lacks any word in require.
    """
    name = os.path.basename(path)
    return not any(word in name for word in exclude or ()) and all(
        word in name for word in require or ()
    )


def filter_paths(paths, exclude=None, require=None):
    """Those of paths that matchup() would use, given its exclude and require
    (see _passes_filters), in the order they are given. The one place the
    filters are applied, so a caller that has the files already (the window's
    live check, which keeps the unfiltered listing) need not list them again."""
    return [path for path in paths if _passes_filters(path, exclude, require)]


def simulation_listing(simdir, ndown):
    """Every output file ndown directories below simdir, sorted, before any is
    left out."""
    pattern = os.path.join(simdir, *(["*"] * ndown), "*.nc")
    return sorted(glob.glob(pattern))


def simulation_paths(simdir, ndown, exclude=None, require=None, skip_unfinished=True, few=0):
    """Every output file ndown directories below simdir, leaving out those
    matchup() would, given its exclude and require, and, with skip_unfinished,
    those still being written by a simulation that is running (see
    oceanval.unfinished), unless there are few or fewer files."""
    paths = simulation_listing(simdir, ndown)
    if skip_unfinished:
        paths = unfinished.split(paths, few=few)[0]
    return filter_paths(paths, exclude, require)


_YEAR_DIR = re.compile(r"\d{4}")
_MONTH_DIRS = [f"{month:02d}" for month in range(1, 13)]


def _has_nc(directory):
    """Whether directory holds an output file."""
    with os.scandir(directory) as entries:
        return any(entry.name.endswith(".nc") for entry in entries if entry.is_file())


def folder_layout(simdir):
    """The layout of the output in simdir that tells how many directories
    down its files are, or None if it is not one OceanVal knows.

    {"pattern": "YYYY/MM/**.nc", "ndown": 2}: a year directory (four digits) with all
    twelve month directories, 01 to 12, one of which has output files.
    {"pattern": "MM/*.nc", "ndown": 1}: the twelve month directories, 01 to 12, in
    simdir itself, one of which has output files.
    {"pattern": "*.nc", "ndown": 0}: no subdirectories (those starting with a dot
    are not counted) and output files in the directory itself.

    Only a few directories are listed, as simdir may be on a network drive.
    Never raises.
    """
    try:
        with os.scandir(simdir) as entries:
            entries = sorted(entries, key=lambda entry: entry.name)
        directories = [
            entry for entry in entries if entry.is_dir() and not entry.name.startswith(".")
        ]
        if not directories:
            return {"pattern": "*.nc", "ndown": 0} if _has_nc(simdir) else None
        if set(_MONTH_DIRS) <= {entry.name for entry in directories}:
            if any(_has_nc(os.path.join(simdir, month)) for month in _MONTH_DIRS):
                return {"pattern": "MM/*.nc", "ndown": 1}
        for year in directories:
            if not _YEAR_DIR.fullmatch(year.name):
                continue
            with os.scandir(year.path) as inside:
                months = {entry.name for entry in inside if entry.is_dir()}
            if not set(_MONTH_DIRS) <= months:
                continue
            if any(_has_nc(os.path.join(year.path, month)) for month in _MONTH_DIRS):
                return {"pattern": "YYYY/MM/**.nc", "ndown": 2}
    except OSError:
        pass
    return None


def simulation_files(simdir, ndown, exclude=None, require=None, paths=None):
    """One example file per output stream, ndown directories below simdir.

    A simulation holds one file per stream per time step, and every step
    writes the same variables, so only one file per stream has to be read.

    paths, if given, are the simulation's files, found already (the window's
    live check keeps them, see app.App._simulation_files), so its directories
    are not walked again.
    """
    examples = {}
    if paths is None:
        paths = simulation_paths(simdir, ndown, exclude, require)
    for path in paths:
        examples.setdefault(_file_pattern(path), path)
    return list(examples.values())


def _look_for_nemo(simdir, ndown, paths=None, **filters):
    """What there is of NEMO in a simulation (nemo.Found: its cell thickness, as matchup() takes it) or of ROMS (roms.Found), or None
    if it is neither's. paths: as simulation_files takes them."""
    from oceanval import nemo, roms

    examples = simulation_files(simdir, ndown, paths=paths, **filters)
    folders = [*dict.fromkeys(os.path.dirname(path) for path in examples), simdir]
    with netcdf_lock.LOCK:
        return nemo.look(examples, folders, anywhere=True) or roms.look(examples)


def extract_recipe_variable_mapping(
    simdir, ndown, fvcom=False, exclude=None, require=None, cwd=None, files=None
):
    """Work out which model variable holds each recipe variable.

    Scans one file per output stream and keeps the model variable that the
    most streams agree on, so a diagnostic file holding a stray copy of a
    variable cannot outvote the stream that is actually reporting it.
    fvcom=True reads the files as raw FVCOM output, and exclude and require
    leave out the files matchup() would. cwd is the directory the user's own
    recipes are read for. files, if given, are the simulation's files, found
    already (see simulation_files).
    """
    paths = simulation_files(simdir, ndown, exclude, require, files)
    if not paths:
        filtered = " that pass the exclude and require filters" if exclude or require else ""
        raise ValueError(
            f"No netCDF files were found {ndown} directories below {simdir}{filtered}. "
            "Check the ndown argument and the simulation directory structure."
        )

    found = []
    for path in paths:
        try:
            found.append(_recipe_mapping(path, fvcom, cwd))
        except Exception:
            # a stream OceanVal cannot read is not a reason to give up on
            # the rest of the simulation
            continue
    return voted_mapping(found, cwd)


def voted_mapping(found, cwd=None):
    """The model variable most of the streams agree on for each recipe
    variable, from each stream's (mapping, water-column variables), as
    _recipe_mapping gives them. A variable not released (release_figures.csv)
    is left out, though each stream's mapping has it: it is offered nowhere."""
    votes = {variable: {} for variable in recipe_variables(cwd)}
    # the model variables seen with more than one vertical level
    water_column = set()
    # how many recipe variables the richest stream giving each (variable, model variable) holds
    richness = {}
    for mapping, depth_variables in found:
        held = sum(1 for model_variable in mapping.values() if model_variable is not None)
        for variable, model_variable in mapping.items():
            if model_variable is None or variable not in votes:
                continue
            counts = votes[variable]
            counts[model_variable] = counts.get(model_variable, 0) + 1
            richness[(variable, model_variable)] = max(richness.get((variable, model_variable), 0), held)
            if model_expr.names(model_variable, depth_variables)[0] in depth_variables:
                water_column.add(model_variable)

    mapping = {}
    for variable, counts in votes.items():
        if not counts:
            continue
        # most streams first, then on a tie the water column over a surface
        # field (a 3D temperature over a sea surface temperature, which
        # cannot be matched at depth), then the stream holding more of the
        # recipe variables (a model's tracers, PISCES's ptrc_T, over a stream of
        # diagnostics, its diad_T, which can hold a likeness of one: "Bioavailable
        # iron" beside the tracer's "Dissolved Iron Concentration"), then
        # alphabetically, so the result is the same every time the generator is
        # run over the same simulation
        mapping[variable] = sorted(
            counts,
            key=lambda name: (-counts[name], name not in water_column, -richness[(variable, name)], name),
        )[0]
    # with_derived would give a hidden stratification back from the temperature
    return {variable: name for variable, name in with_derived(mapping).items() if variable in votes}


def _variable_long_names(simdir, ndown, exclude=None, require=None, paths=None):
    """Every variable in the simulation's example files, with its long_name.

    The long_name is "" for a variable without one. paths, if given, are the
    simulation's files, found already (see simulation_files).
    """
    names = {}
    for path in simulation_files(simdir, ndown, exclude, require, paths):
        with netcdf_lock.LOCK:
            found = _long_names_in(path)
        if found is None:
            continue
        for name, long_name in found.items():
            if long_name or name not in names:
                names[name] = long_name
    return names


def _long_names_in(path):
    """{variable: long_name} of one file, as every page lists its variables
    (see oceanval.viewer_catalogue.file_variables: no coordinates, bounds or
    crs; xarray first, as CDO skips variables on grids it does not support,
    e.g. raw FVCOM salinity), or None if it cannot be read. The caller holds
    oceanval.netcdf_lock.LOCK."""
    # imported here: viewer_catalogue imports this module
    from oceanval import viewer_catalogue

    found = viewer_catalogue.file_variables(path)
    return None if found is None else {name: about["long_name"] for name, about in found.items()}


def _available_variables(simdir, ndown, exclude=None, require=None):
    """The names of every variable in the simulation's example files."""
    return set(_variable_long_names(simdir, ndown, exclude, require))


def _model_variable_names(answer, available=None):
    """The model variables named in one answer: one, several joined with "+",
    or a formula of them (see oceanval.model_expr). available, the names of the
    model output's variables, tells one with a "-" in it from a subtraction."""
    return model_expr.names(answer, available)


def _unknown_variables(answer, available):
    """The names in one answer that are not in the model output."""
    return [name for name in _model_variable_names(answer, available) if name not in available]


def model_variable_problem(answer, available=None):
    """What is wrong with one answer for a model variable, as a sentence, or
    None: a formula CDO's expr could not work out (see oceanval.model_expr),
    or names that are not in available (the model output's variables), if
    given."""
    error = model_expr.problem(answer, available)
    if error is not None:
        return error.message
    if available is None:
        return None
    unknown = _unknown_variables(answer, available)
    if not unknown:
        return None
    return f"{', '.join(unknown)} {'is' if len(unknown) == 1 else 'are'} not in the simulation output."


def _ask_for_missing_variables(mapping, missing, available):
    """Offer the user the chance to name the model variable for each gap.

    Blank input skips a variable, leaving its recipes commented out. Several
    model variables can be given joined with "+", as the automatic
    identification does, or a formula of them (see oceanval.model_expr).
    """
    mapping = dict(mapping)
    for variable in missing:
        print(f"{variable} could not be identified in the model output.")
        while True:
            try:
                answer = prompts.ask(
                    f"What is the model variable for {variable}? (press Enter to skip): "
                ).strip()
            except EOFError:
                return mapping
            if not answer:
                break
            error = model_expr.problem(answer, available)
            if error is not None:
                print(error.message)
                continue
            unknown = _unknown_variables(answer, available)
            if unknown:
                print(f"{', '.join(unknown)} not found in the model output")
                continue
            mapping[variable] = model_expr.kept(answer, model_expr.parse(answer, available))
            break
    return mapping


def _looks_like_fvcom(path):
    """Whether one file looks like raw FVCOM output: oceanval.fvcom.is_fvcom,
    which goes by the unstructured mesh rather than the "source" attribute,
    which FVCOM output that has already been regridded still carries."""
    return is_fvcom(path)


def _years_in(text):
    """The years named in one path, whether on their own or inside a date."""
    for match in re.findall(r"(?<!\d)(\d{4})(?!\d)", text):
        yield int(match)
    # NEMO and friends name files by yyyymmdd rather than filing them by year
    for match in re.findall(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)", text):
        year, month, day = (int(part) for part in match)
        if 1 <= month <= 12 and 1 <= day <= 31:
            yield year


def simulation_years(simdir, paths):
    """The first and last year named in a simulation's paths, if any.

    Model output is almost always filed under a year, or names one, and the
    matchup needs a start and an end year to run at all. Only the part of
    each path below simdir is read, so a year in the directory the user
    happens to keep their simulations in cannot be mistaken for one.
    """
    years = {
        year
        for path in paths
        for year in _years_in(os.path.relpath(path, simdir))
        if 1900 <= year <= 2100
    }
    if not years:
        return None
    return min(years), max(years)


def _woa23_period(years):
    """The WOA23 decadal period covering a simulation, if one does."""
    if years is None:
        return None
    start, end = years
    for period_start, period_end in _WOA23_PERIODS:
        if start >= period_start and end <= period_end:
            return period_start, period_end
    return None


def _comment(lines):
    return [f"# {line}".rstrip() for line in lines]


def climatology_years(decadal, years, clim_years=None, woa_years=None):
    """The start and end to give a climatology recipe that has none of its
    own: the years chosen for climatologies, or None to leave the recipe's
    own default, which for one WOA23 publishes per decade is the decade
    covering years, the ones being validated.

    A decadal recipe whose years (clim_years, else years) sit inside no
    decade is given woa_years, the ones asked for in the window.
    """
    target = clim_years or years
    if decadal and target is not None and _woa23_period(target) is None:
        return tuple(woa_years) if woa_years else None
    return tuple(clim_years) if clim_years else None


def _climate_options(entry, options, years, settings):
    """options for a gridded recipe, with the years for climatologies it has
    none of its own for."""
    options = dict(options or {})
    if (
        settings
        and _is_climatology(entry)
        and options.get("start") is None
        and options.get("end") is None
    ):
        chosen = climatology_years(
            bool(entry.get("decadal")),
            years,
            settings.get("clim_years"),
            settings.get("woa_years"),
        )
        if chosen:
            options["start"], options["end"] = chosen
    return options


def _is_climatology(entry):
    """Whether a gridded recipe is a climatology, which the simulation is
    averaged over the years of."""
    return bool(entry.get("climatology")) or any(
        argument.replace(" ", "").startswith("climatology=True")
        for argument in entry["arguments"]
    )


def _has_vertical_option(entry):
    """Whether a recipe can be validated through the full water column.

    Only the recipes whose observations are resolved in depth are written
    with a vertical argument, so that is what says so.
    """
    return any(argument.startswith("vertical=") for argument in entry["arguments"])


def _option_arguments(options):
    """The source lines for the options chosen for one recipe in the window,
    leaving out those not set, which keep add_*_comparison's defaults."""
    return [
        f"{name}={_literal(value)}," for name, value in options.items() if value is not None
    ]


def _entry_arguments(entry, vertical, fvcom=False):
    """The recipe's own arguments, with its vertical=False line made the full
    water column if that was chosen."""
    if not vertical:
        return list(entry["arguments"])
    note = "the full water column"
    if not fvcom:
        # the depths of FVCOM's sigma layers are worked out from its files
        note += ", so matchup also needs thickness"
    return [
        f"vertical=True,  # {note}" if argument.startswith("vertical=") else argument
        for argument in entry["arguments"]
    ]


def _unselected_note(variable, live_entries):
    """Why a recipe that has a model variable is commented out.

    live_entries are the recipes left live for the same variable, which,
    depending on the requested domain, can print either before or after
    the block, so the message names their region rather than a position.
    """
    if not live_entries:
        return [
            "Not selected when this script was generated. To validate against",
            "this source, uncomment this block.",
        ]
    regions = " and ".join(dict.fromkeys(entry["region"] for entry in live_entries))
    if len(live_entries) == 1:
        registered = f"The {regions} recipe for {variable} is registered instead."
    else:
        registered = f"The {regions} recipes for {variable} are registered instead."
    return textwrap.wrap(registered, 76) + [
        "To validate against this source as well, uncomment this block."
    ]


def _as_text(model_variable):
    """A model variable as a script gives it, in single quotes if it has quotes in it ('"a-b"')."""
    return repr(model_variable) if '"' in model_variable else f'"{model_variable}"'


def _recipe_block(
    entry,
    model_variable,
    period,
    years=None,
    selected=True,
    live_entries=(),
    options=None,
    fvcom=False,
):
    """The source lines for one recipe.

    A recipe is commented out when no model variable was found for it, and
    when it was not selected - see _unselected_note. options holds any start,
    end and vertical chosen for it in the window. A WOA23 recipe published
    per decade given no years of its own gets those of the decade covering
    the simulation.
    """
    lines = list(_comment(entry["notes"]))

    options = dict(options or {})
    vertical = options.pop("vertical", None)
    arguments = _option_arguments(options)
    if entry.get("decadal") and not arguments:
        if period is None:
            if years is None:
                note = [
                    "WOA23 publishes this per decade, and start and end must sit",
                    "inside one period - set them to your simulation's years.",
                ]
            else:
                note = [
                    f"No decadal WOA23 period covers {years[0]}-{years[1]} - set start",
                    "and end below to a range inside one of the periods WOA23",
                    "publishes.",
                ]
            lines.extend(_comment(note))
            decadal = "start=2005, end=2014,"
        else:
            decadal = f"start={period[0]}, end={period[1]},"
        arguments.append(decadal)
    arguments += _entry_arguments(entry, vertical, fvcom)

    call = [
        "oceanval.add_gridded_comparison(",
        f'    name="{entry["variable"]}",',
        f"    model_variable={_as_text(model_variable or entry['example_variable'])},",
        f'    recipe={{"{entry["variable"]}": "{entry["recipe"]}"}},',
        *[f"    {argument}" for argument in arguments],
        ")",
    ]

    if model_variable is None:
        lines.extend(
            _comment(
                [
                    f"No {entry['variable']} variable was found in the model output.",
                    "Set model_variable to the name your model uses, then uncomment",
                    "this block.",
                ]
            )
        )
        lines.extend(_comment(call))
    elif not selected:
        lines.extend(_comment(_unselected_note(entry["variable"], live_entries)))
        lines.extend(_comment(call))
    else:
        lines.extend(call)
    return lines


def _point_recipe_block(
    entry, model_variable, selected=True, options=None, fvcom=False, salinity_variable=None, needs_thickness=False
):
    """The source lines for one point recipe.

    Simpler than _recipe_block: a point recipe that was not selected has no
    alternative named (each source's are in a section of their own), and it
    never competes with a gridded one (add_point_comparison and
    add_gridded_comparison keep separate registrations per name). options
    holds any start, end, point_time_res and vertical chosen for it in the
    window.
    """
    lines = list(_comment(entry["notes"]))

    options = dict(options or {})
    vertical = options.pop("vertical", None)
    arguments = _option_arguments(options) + _entry_arguments(entry, vertical, fvcom)
    call = [
        "oceanval.add_point_comparison(",
        f'    name="{entry["variable"]}",',
        f"    model_variable={_as_text(model_variable or entry['example_variable'])},",
        f'    recipe={{"{entry["variable"]}": "{entry["recipe"]}"}},',
        *[f"    {argument}" for argument in arguments],
        ")",
    ]
    if entry["variable"] == STRATIFICATION and salinity_variable:
        call.insert(3, f"    salinity_variable={_as_text(salinity_variable)},")

    if model_variable is None:
        lines.extend(
            _comment(
                [
                    f"No {entry['variable']} variable was found in the model output.",
                    "Set model_variable to the name your model uses, then uncomment",
                    "this block.",
                ]
            )
        )
        lines.extend(_comment(call))
    elif needs_thickness:
        # chosen, but matchup could not work it out without the cell thickness
        lines.extend(
            _comment(STRATIFICATION_THICKNESS_NOTE if entry["variable"] == STRATIFICATION else IRON_THICKNESS_NOTE)
        )
        lines.extend(_comment(call))
    elif not selected:
        lines.extend(_comment(_unselected_note(entry["variable"], ())))
        lines.extend(_comment(call))
    else:
        lines.extend(call)
    return lines


def _header(simdir, ndown, mapping, years, domain, fvcom=False, user=False):
    found = ", ".join(sorted(mapping)) if mapping else "none"
    lines = [
        '"""OceanVal matchup script, generated by oceanval.create_recipes.',
        "",
        f"Simulation directory: {simdir}",
        f"Output files found {ndown} director{'y' if ndown == 1 else 'ies'} down.",
        f"Model variables identified: {found}.",
        f"Domain: {domain}.",
    ]
    if fvcom:
        lines.append("Model output: raw FVCOM, which matchup opens on its own mesh.")
    if user:
        lines += [
            "",
            "It also registers recipes of your own, from a .oceanvalrc file in the",
            "directory this is run from or in your home directory, in their own",
            "section below.",
        ]
    lines += [
        "",
        "Every recipe OceanVal ships with is below. The live ones are the",
        "comparisons matchup will make; the rest are commented out, and where",
        "no model variable was found, the model variable is left as a",
        "placeholder for you to fill in.",
        "",
        "A variable can be validated against more than one source. Where a",
        f"variable has a recipe in more than one region, only the {domain} one is",
        "live by default and the others are commented out as alternatives -",
        "uncomment any you want as well.",
        "",
        "See https://PlymouthMarineLaboratory.github.io/OceanVal/recipes.html",
        '"""',
        "",
        "import oceanval",
        "",
    ]
    if years is None:
        lines.extend(
            [
                "",
                "# The years this simulation covers could not be read from the file",
                "# names - set start and end on the matchup call at the bottom.",
            ]
        )
    return lines


def _section(title):
    rule = "=" * 74
    return ["", f"# {rule}", f"# {title}", f"# {rule}", ""]


def _own_data_block(own_data):
    """The calls registering the user's own observations, as lines of the
    script. own_data holds the arguments of each call, under "point" and
    "gridded"."""
    lines = []
    for kind in ("point", "gridded"):
        order = [field["name"] for field in OWN_DATA_FIELDS[kind]]
        for arguments in own_data.get(kind) or []:
            lines.append(f"oceanval.add_{kind}_comparison(")
            for name in sorted(arguments, key=order.index):
                lines.append(f"    {name}={_literal(arguments[name])},")
            lines.extend([")", ""])
    return lines


def _footer(
    simdir, ndown, years, fvcom=False, settings=None, validate=True, report=None
):
    start, end = years if years is not None else (1995, 2004)
    suffix = "" if years is not None else "  # set to your simulation's years"
    if fvcom:
        note = [
            "# The output is raw FVCOM, which matchup finds and matches up on its own",
            "# mesh, so no thickness is needed: the depths of its sigma layers are",
            "# worked out from its files.",
        ]
    else:
        note = [
            "# If you set vertical=True on any recipe above, matchup also needs",
            '# thickness - either "z_level" or the name of a cell thickness variable.',
        ]
    matchup_changed, validate_changed = _changed_settings(settings)
    # the full path of where the matchups go, so the script does the same from
    # any directory and the report is built from the matchups it made
    full_out_dir = os.path.abspath(dict(matchup_changed).get("out_dir") or ".")
    matchup_changed = [item for item in matchup_changed if item[0] != "out_dir"]
    matchup_changed.insert(0, ("out_dir", full_out_dir))
    interim = None
    if report is not None:
        # the report options chosen in the oceanval window, after the recipes
        validate_changed = list(report.items())
        # which the interim report matchup builds as it goes has too, other
        # than the full report's other forms and whether it has earlier matchups
        interim = {
            name: value
            for name, value in report.items()
            if name not in interim_report.NOT_INTERIM
        }
        note = [
            *note,
            "#",
            "# live_validation builds an interim HTML report as the matchups are made,",
            "# in oceanval_interim_report, with the report's options other than pdf,",
            "# word, zip and figure_code.",
        ]
    validate_arguments = [
        f"{name}={_literal(value)}," for name, value in validate_changed
    ]
    # the report is built from the matchups, wherever they were written
    validate_arguments[:0] = [
        f"data_dir={_literal(full_out_dir)},",
        f"out_dir={_literal(full_out_dir)},",
    ]
    if validate_arguments:
        validate_call = [
            "oceanval.validate(",
            *[f"    {argument}" for argument in validate_arguments],
            ")",
        ]
    else:
        validate_call = ["oceanval.validate()"]
    return [
        "# Pair the registered observations with your model output, then build the",
        "# report. start and end must match the years your simulation covers - and",
        "# for the World Ocean Atlas temperature and salinity recipes they must sit",
        "# inside a single decadal period.",
        "#",
        *note,
        "oceanval.matchup(",
        f'    sim_dir="{simdir}",',
        f"    start={start},{suffix}",
        f"    end={end},{suffix}",
        f"    n_dirs_down={ndown},",
        *[f"    {name}={_literal(value)}," for name, value in matchup_changed],
        *(
            [f"    live_validation={_literal(interim or True)},"]
            if interim is not None
            else []
        ),
        ")",
        "",
        *(
            [
                "# word=True and pdf=True also write Word and PDF versions of the report,",
                "# concise=False builds the full report rather than the concise one, and",
                "# omit leaves figures out of it (see help(oceanval.validate)).",
                *validate_call,
            ]
            if validate
            else [
                "# Build the report once the matchups are made, by running this. word=True",
                "# and pdf=True also write Word and PDF versions of the report, concise=False",
                "# builds the full report rather than the concise one, and omit leaves",
                "# figures out of it (see help(oceanval.validate)).",
                *_comment(validate_call),
            ]
        ),
        "",
    ]


def _preferred_entries(mapping, domain):
    """The one catalogue entry to leave live for each matched variable.

    A variable with a matched model variable in more than one region (e.g.
    temperature, which both the Global and NWES recipes cover) has one
    entry preferred: the one for the requested domain if it has a match,
    the first matched entry otherwise - so asking for "nwes" falls back to
    the Global recipe for a variable NWES has none for.
    """
    wanted_region = DOMAIN_REGIONS[domain]
    preferred = {}
    for entry in RECIPE_CATALOGUE:
        variable = entry["variable"]
        if mapping.get(variable) is None:
            continue
        current = preferred.get(variable)
        if current is None or (
            entry["region"] == wanted_region and current["region"] != wanted_region
        ):
            preferred[variable] = entry
    return preferred


# the point recipes never ticked by default: EN4's years are 0.5 to 0.9 GB each, and
# the World Ocean Database's bottle data overlap GLODAPv3's and ICES's, and take
# 20 to 35 seconds a year to read
OPT_IN_POINT_RECIPES = ("en4", "wod")


def always_vertical(entry):
    """Whether a point recipe is always matched through the water column, with nothing
    to choose: stratification, worked out from whole casts, and dissolved iron."""
    return entry["variable"] == STRATIFICATION or bool(entry.get("always_vertical"))


def point_offered(entry, domain, global_model=None):
    """Whether a point recipe is offered for a simulation of domain. One only for a
    global model ("global_only": dissolved iron, whose observations are too sparse for
    a regional one) is not offered for any other, nor shown, nor written in its script.
    global_model is whether the simulation covers the globe (domain_detect.is_global);
    None takes the domain's word for it. One of a variable not released is never offered."""
    if not released(entry["variable"]):
        return False
    if not entry.get("global_only"):
        return True
    return domain == "global" if global_model is None else bool(global_model)


def hidden_variables(domain, global_model=None, cwd=None):
    """The variables a simulation of domain is not offered at all, as none of their
    recipes is (see point_offered), unless the user has a recipe of their own for one;
    and every variable not released, whatever recipes it has."""
    offered = {entry["variable"] for entry in list(RECIPE_CATALOGUE) + list(_user_entries(cwd))}
    offered.update(
        entry["variable"] for entry in POINT_RECIPE_CATALOGUE if point_offered(entry, domain, global_model)
    )
    unreleased = {variable for variable in offered | set(RECIPE_VARIABLES) if not released(variable)}
    return ({entry["variable"] for entry in POINT_RECIPE_CATALOGUE} - offered) | unreleased


def default_selection(mapping, domain, cwd=None, global_model=None):
    """The recipes left live when none are chosen by hand.

    For each variable a model variable was found for, the one gridded recipe
    _preferred_entries picks for the domain, and the point recipes of the
    domain's region as well (GLODAPv3's for "global", ICES's for "nwes"),
    along with every recipe of the user's own (see
    oceanval.user_recipes) for it. The create_recipes window starts with
    these ticked. Returned as a set of (variable, recipe) pairs. A point
    recipe only for a global model is left out for any other (see
    point_offered, and global_model there).
    """
    selection = {
        (variable, entry["recipe"])
        for variable, entry in _preferred_entries(mapping, domain).items()
    }
    selection.update(
        (entry["variable"], entry["recipe"])
        for entry in POINT_RECIPE_CATALOGUE
        if entry["region"] == POINT_DOMAIN_REGIONS[domain]
        # EN4 is downloaded a whole year at a time, for the whole ocean, and WOD overlaps
        # GLODAPv3 and ICES, so they are only by choice
        and entry["recipe"] not in OPT_IN_POINT_RECIPES
        and point_offered(entry, domain, global_model)
        and mapping.get(DERIVED_VARIABLES.get(entry["variable"], entry["variable"])) is not None
    )
    selection.update(
        (entry["variable"], entry["recipe"])
        for entry in _user_entries(cwd)
        if mapping.get(entry["variable"]) is not None
    )
    # nothing of a variable not released (a point one's recipes are not offered: point_offered)
    return {(variable, recipe) for variable, recipe in selection if released(variable)}


def replaced_recipes(own_data, cwd=None):
    """The recipes of the user's (see oceanval.user_recipes) that their own
    data in a matchup takes the place of, as (variable, recipe) pairs: those
    for the same variable and source as one of its entries, as when an entry
    has been saved as a recipe too. Registering both would be the same data
    twice, or a clash. own_data is as _create_recipes takes it."""
    own = {
        (str(arguments.get("name", "")).lower(), user_recipes.key_of(arguments.get("source", "")))
        for kind in ("point", "gridded")
        for arguments in (own_data or {}).get(kind) or []
    }
    return {
        (entry["variable"], entry["recipe"])
        for entry in _user_entries(cwd)
        if (entry["variable"], entry["recipe"]) in own
    }


def build_recipe_script(
    simdir,
    ndown,
    mapping,
    years=None,
    domain="global",
    fvcom=False,
    selection=None,
    settings=None,
    point_options=None,
    gridded_options=None,
    validate=True,
    own_data=None,
    report=None,
    cwd=None,
    global_model=None,
):
    """The text of the matchup script for one simulation's variable mapping.

    selection is the set of (variable, recipe) pairs to leave live, which
    defaults to default_selection's one recipe per variable - though a
    variable can be validated against as many sources as are selected. The
    rest are still written out, commented. settings holds matchup() and
    validate() arguments, of which those changed from the defaults are
    written, point_options the start, end, point_time_res and vertical for
    each (variable, recipe) point recipe that has them, and gridded_options
    the start, end and vertical for each gridded one. own_data holds the
    arguments of the user's own add_point_comparison and
    add_gridded_comparison calls, under "point" and "gridded", which are
    written after the recipes. With validate=False, the validate() call is
    written commented out. report, if given, holds the validate() arguments
    to write, other than data_dir and out_dir, in place of those in settings.
    cwd is the directory the user's own recipes (see oceanval.user_recipes)
    are read for, the one worked in by default. A point recipe only for a
    global model is not written for any other (see point_offered, and
    global_model there).
    """
    point_options = point_options or {}
    gridded_options = gridded_options or {}
    if selection is None:
        selection = default_selection(mapping, domain, cwd, global_model)
    user_entries = _user_entries(cwd)

    # stratification and iron are always through the water column, so matchup needs the cell thickness for them
    # (FVCOM's sigma layers are worked out from its files)
    thickness_given = fvcom or bool(str((settings or {}).get("thickness") or "").strip())

    def chosen(entry):
        return (
            mapping.get(entry["variable"]) is not None
            and (entry["variable"], entry["recipe"]) in selection
        )

    def lacks_thickness(entry):
        return always_vertical(entry) and chosen(entry) and not thickness_given

    def live(entry):
        return chosen(entry) and not lacks_thickness(entry)

    lines = _header(simdir, ndown, mapping, years, domain, fvcom, bool(user_entries))
    period = _woa23_period(years)

    region = None
    # a variable not released (release_figures.csv) is not written, not even commented out
    for entry in (e for e in RECIPE_CATALOGUE if released(e["variable"])):
        if entry["region"] != region:
            region = entry["region"]
            lines.extend(_section(region))
        variable = entry["variable"]
        live_entries = [
            other
            for other in RECIPE_CATALOGUE
            if other["variable"] == variable and live(other)
        ]
        lines.extend(
            _recipe_block(
                entry,
                mapping.get(variable),
                period,
                years,
                live(entry),
                live_entries,
                _climate_options(
                    entry, gridded_options.get((variable, entry["recipe"])), years, settings
                ),
                fvcom,
            )
        )
        lines.append("")

    # each point source in a section of its own, written for the domain of its
    # region or when one of its recipes is to be live
    for recipe, title in POINT_SECTIONS.items():
        entries = [
            entry
            for entry in POINT_RECIPE_CATALOGUE
            if entry["recipe"] == recipe and point_offered(entry, domain, global_model)
        ]
        if not entries or not (
            any(entry["region"] == POINT_DOMAIN_REGIONS[domain] for entry in entries)
            or any(live(entry) for entry in entries)
        ):
            continue
        lines.extend(_section(title))
        for entry in entries:
            variable = entry["variable"]
            model_variable = mapping.get(DERIVED_VARIABLES.get(variable, variable))
            options = point_options.get((variable, entry["recipe"]))
            salinity = mapping.get("salinity") if variable == STRATIFICATION else None
            lines.extend(
                _point_recipe_block(
                    entry, model_variable, live(entry), options, fvcom, salinity, lacks_thickness(entry)
                )
            )
            lines.append("")

    if user_entries:
        lines.extend(_section("Your recipes, from .oceanvalrc"))
        for entry in user_entries:
            variable = entry["variable"]
            if entry["point"]:
                options = point_options.get((variable, entry["recipe"]))
                lines.extend(
                    _point_recipe_block(
                        entry, mapping.get(variable), live(entry), options, fvcom
                    )
                )
            else:
                options = _climate_options(
                    entry, gridded_options.get((variable, entry["recipe"])), years, settings
                )
                lines.extend(
                    _recipe_block(
                        entry, mapping.get(variable), None, years, live(entry), (), options, fvcom
                    )
                )
            lines.append("")

    own_lines = _own_data_block(own_data or {})
    if own_lines:
        lines.extend(_section("Your own observations"))
        lines.extend(own_lines)

    lines.extend(_section("Matchup and report"))
    lines.extend(_footer(simdir, ndown, years, fvcom, settings, validate, report))
    return "\n".join(lines).rstrip("\n") + "\n"


def _write_script(out, script):
    directory = os.path.dirname(os.path.abspath(out))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(out, "w") as generated:
        generated.write(script)


def _report(out, mapping, selection, settings=None, cwd=None, hidden=()):
    """Say what was written, and which variables were left commented out (not those
    hidden, which the simulation is not offered at all)."""
    print(f"Wrote {out}")
    for variable in sorted(mapping):
        print(f"  {variable}: {mapping[variable]}")
    missing = [
        variable for variable in recipe_variables(cwd) if mapping.get(variable) is None and variable not in hidden
    ]
    if missing:
        print(f"  commented out (no model variable found): {', '.join(missing)}")
    # only possible from the window, where every dataset can be unticked
    live = {variable for variable, _ in selection}
    unselected = [variable for variable in sorted(mapping) if variable not in live]
    if unselected:
        print(f"  commented out (no dataset selected): {', '.join(unselected)}")
    changed = [item for items in _changed_settings(settings) for item in items]
    if changed:
        listed = ", ".join(f"{name}={_literal(value)}" for name, value in changed)
        print(f"  settings: {listed}")


def _words(value, name):
    """exclude or require, as matchup() takes them: a string or a list of
    strings. None if there are none."""
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(word, str) for word in value):
        raise TypeError(f"{name} must be a string or a list of strings")
    return value or None


def _create_recipes(
    simdir=None,
    ndown=None,
    out=None,
    domain=None,
    start=None,
    end=None,
    ask=True,
    fvcom=None,
    gui=True,
    validate=True,
    exclude=None,
    require=None,
    own_data=None,
    cwd=None,
    model_type=None,
):
    """Write a matchup script for a simulation, with its variables filled in.

    Deprecated: use the ``oceanval`` command, which opens the same window
    in your web browser and goes on to run the matchup and the report. This
    function will be removed in a future release.

    Scans the netCDF files in simdir, identifies which model variable holds
    each observational variable OceanVal has a recipe for, and writes out a
    script registering those recipes. The model variables are identified from
    their ``long_name`` attributes (and, where several variables share one, as
    the parts of a BFM plankton group do, from their units), so ERSEM, BFM
    (through NEMO, FABM or on its own) and NEMO-PISCES output (PISCES and
    PISCES-QUOTA) need not be named after the observational dataset. By default, what was identified is
    shown in a page in your web browser, where it can be changed before the
    script is written. With gui=False, the script is written straight away,
    and for each variable that could not be identified you are told so and
    asked for the model variable to use (press Enter to skip). Recipes still
    without a model variable are written out commented, so you can see what
    was missed and fill the variable in by hand. Raw FVCOM output is found
    from its files, and its variables are read from their header.

    Parameters
    -------------
    simdir : str
        The directory holding the model output. Required.
    ndown : int
        How many directories below simdir the output files sit. Required.
    out : str
        Path of the Python file to write. Required.
    domain : str
        Either "global" or "nwes". If None, it is worked out from the
        model: "nwes" when more than 80% of its cells lie inside the
        "Full Domain" of the northwest European Shelf's sub-domains file
        (oceanval.domain_detect), else "global". Where a variable has a recipe in both
        regions (e.g. temperature), the recipe for this domain is left
        live and the other is commented out as an alternative; a variable
        with a recipe only outside this domain still gets that one.
        "nwes" also adds the European ICES in-situ point recipes (temperature,
        salinity and eight other variables), which have no global
        equivalent and so are not included at all when domain="global".
        Defaults to None.
    start : int
        First year of the simulation to validate. Passed straight through
        to the generated script's matchup() call, and used to pick the
        WOA23 decadal period for temperature and salinity. Required.
    end : int
        Last year of the simulation to validate, passed through the same
        way as start. Required.
    ask : bool
        Whether to ask whether output that looks like FVCOM is, and for the
        model variable of anything that could not be identified. Only asks
        when run from an interactive terminal. With gui=True the model
        variables are filled in in the window instead. Defaults to True.
    fvcom : bool or None
        Whether simdir holds raw FVCOM output. If True, the variables are
        read from the files' header, as CDO cannot read FVCOM's. Defaults to
        None, which checks the files for FVCOM's unstructured mesh. matchup
        finds FVCOM output itself, so the script is the same either way.
    gui : bool
        Whether to choose the recipes in a page in your web browser before
        the script is written. It lists every observational variable with
        the model variable identified for it (blank if none was), which you
        can change, and the gridded and point datasets available for it as
        tick-boxes, ticked where the script would otherwise use them. Each
        ticked dataset is written out live, so a variable can be validated
        against several, and the rest commented out. A ticked dataset can
        be given years of its own and, if its observations are resolved in
        depth, be validated through the full water column (Vertical). The
        page is served from this machine only, and its link is printed in
        case the browser cannot be opened for you (on a remote machine,
        forward its port). Cancelling, in the page or with Ctrl+C, writes
        nothing. create_recipes waits for the page, so pass gui=False
        where no one can answer it, e.g. in a batch job. Defaults to True.
    validate : bool
        Whether the script builds the validation report, with validate(),
        once matchup() has run. With validate=False the call is still
        written, commented out, to run once the matchups are made. Defaults
        to True.
    exclude : str or list of str
        Leave out output files whose names contain any of these, as
        matchup() does. Passed straight through to the script's matchup()
        call. Defaults to None.
    require : str or list of str
        Only use output files whose names contain each of these, as
        matchup() does. Passed straight through to the script's matchup()
        call. Defaults to None.
    own_data : dict
        Your own observations to register in the script, as the arguments
        of add_point_comparison calls under "point" and of
        add_gridded_comparison calls under "gridded", each a list of
        dictionaries. They are written after the recipes, and a recipe of
        your own for the same variable and source is left out in its place.
        The oceanval window fills this in. Defaults to None.
    cwd : str
        The directory your own recipes (a .oceanvalrc file in it, and one in
        your home directory) are read for. Defaults to the directory
        worked in.
    model_type : str
        "physics" for a physics-only model, whose window offers no variables
        of biogeochemistry, or "biogeochemistry" (or None) for every variable.
        The oceanval window fills this in. Defaults to None.

    Returns
    -------------
    out : str or None
        The path written to, or None if the window was cancelled.
    """
    if simdir is None:
        raise ValueError("Please provide simdir, the model output directory")
    if ndown is None:
        raise ValueError(
            "Please provide ndown, the number of directories below simdir "
            "that the output files sit in"
        )
    if out is None:
        raise ValueError("Please provide out, the Python file to write")
    if start is None:
        raise ValueError("Please provide start, the first year to validate")
    if end is None:
        raise ValueError("Please provide end, the last year to validate")

    if not isinstance(simdir, str):
        raise TypeError("simdir must be a string")
    if not isinstance(out, str):
        raise TypeError("out must be a string")
    if isinstance(ndown, bool) or not isinstance(ndown, int):
        raise TypeError("ndown must be an integer")
    if ndown < 0:
        raise ValueError("ndown must be a positive integer")
    if domain is not None:
        if not isinstance(domain, str):
            raise TypeError("domain must be a string")
        if domain.lower() not in DOMAIN_REGIONS:
            raise ValueError('domain must be either "global" or "nwes"')
        domain = domain.lower()
    if isinstance(start, bool) or not isinstance(start, int):
        raise TypeError("start must be an integer")
    if isinstance(end, bool) or not isinstance(end, int):
        raise TypeError("end must be an integer")
    if end < start:
        raise ValueError("end must not be before start")
    if fvcom is not None and not isinstance(fvcom, bool):
        raise TypeError("fvcom must be True, False or None")
    if not isinstance(gui, bool):
        raise TypeError("gui must be True or False")
    if not isinstance(validate, bool):
        raise TypeError("validate must be True or False")
    exclude = _words(exclude, "exclude")
    require = _words(require, "require")
    filters = {"exclude": exclude, "require": require}
    if not os.path.isdir(simdir):
        raise ValueError(f"{simdir} is not a directory")

    cwd = os.path.abspath(cwd or os.getcwd())
    interactive = ask and prompts.interactive()
    # the files, once the FVCOM sniff below has listed them; else the mapping lists them
    found_files = None
    if fvcom is None:
        # listed once and used for the mapping below too, rather than walked twice
        found_files = simulation_paths(simdir, ndown, **filters)
        with netcdf_lock.LOCK:
            fvcom = any(
                _looks_like_fvcom(path)
                for path in simulation_files(simdir, ndown, paths=found_files, **filters)
            )
        if fvcom:
            print(
                f"The output in {simdir} looks like raw FVCOM output, so its variables "
                "are read from its files' header. Pass fvcom=False if it is not."
            )

    mapping = extract_recipe_variable_mapping(
        simdir, ndown, fvcom, cwd=cwd, files=found_files, **filters
    )
    from oceanval import domain_detect, grid_beside

    # a grid file in simdir is found for the files below it (see oceanval.grid_beside)
    grid_beside.simulation(simdir)
    first_variable = next((value for value in mapping.values() if value), None)
    if domain is None:
        # northwest European Shelf if most of the model's cells are in it
        domain = domain_detect.detect(
            simulation_files(simdir, ndown, paths=found_files, **filters), first_variable, fvcom
        )
    # whether the model covers the globe, which a global-only dataset (dissolved iron) needs:
    # for any other, its variable is not offered at all
    global_model = domain == "global" and domain_detect.is_global(
        simulation_files(simdir, ndown, paths=found_files, **filters), first_variable, fvcom
    )
    hidden = hidden_variables(domain, global_model, cwd)
    mapping = {variable: value for variable, value in mapping.items() if variable not in hidden}
    # the user's own data registers these itself
    replaced = replaced_recipes(own_data, cwd)

    def write(
        mapping,
        selection,
        settings=None,
        point_options=None,
        gridded_options=None,
        report=None,
        out=out,
    ):
        # out: the oceanval window's output step names the script after the recipes window
        selection = set(selection) - replaced
        # the window can change the years along with everything else
        years = (start, end)
        if settings:
            years = (
                None if settings["start"] is None
                else (settings["start"], settings["end"])
            )
        if not mapping:
            warnings.warn(
                "No model variables could be identified, so every recipe in "
                f"{out} is commented out."
            )
        script = build_recipe_script(
            os.path.abspath(simdir),
            ndown,
            mapping,
            years,
            domain,
            fvcom,
            selection,
            settings,
            point_options,
            gridded_options,
            validate,
            own_data,
            report,
            cwd,
            global_model,
        )
        _write_script(out, script)
        return os.path.abspath(out)

    if gui:
        # only needed when asked for, and it imports this module
        from oceanval import depth_map
        from oceanval.recipes_gui import choose_recipes

        long_names = _variable_long_names(simdir, ndown, **filters)
        available = set(long_names)
        nemo_found = None if fvcom else _look_for_nemo(simdir, ndown, found_files, **filters)
        # what the map of its total depth is made from, if OceanVal finds or works out its cell thickness
        examples = simulation_files(simdir, ndown, paths=found_files, **filters) if fvcom or nemo_found is not None else []
        depths = depth_map.source(nemo_found, examples, examples if fvcom else ())
        # what was identified is in the output, even where xarray and CDO
        # disagree about a variable's name
        for model_variable in mapping.values():
            available.update(_model_variable_names(model_variable, available))
        context = {
            "simdir": os.path.abspath(simdir),
            "ndown": ndown,
            "domain": domain,
            "region": DOMAIN_REGIONS[domain],
            # the regions whose chips are marked as the domain's: the gridded one and the point one
            "regions": [DOMAIN_REGIONS[domain], POINT_DOMAIN_REGIONS[domain]],
            "start": start,
            "end": end,
            "fvcom": fvcom,
            "out": os.path.abspath(out),
            "cwd": cwd,
            # the Global settings start with them
            "exclude": exclude,
            "require": require,
            # for the table of the model's variables
            "long_names": long_names,
            # shown in their variables' rows, ticked, as the script registers them
            "own_data": own_data or {},
            # left out, as the user's own data registers them
            "replaced": sorted(replaced),
            # the oceanval command's model type step: a physics-only model is offered
            # no variables of biogeochemistry (see oceanval.model_types)
            "model_type": model_type,
            # whether the model covers the globe: a dataset only for a global model is offered if so
            "global_model": global_model,
            # NEMO, ROMS or FVCOM output: what the user is told of it, and its cell thickness, which its box starts with
            "nemo_note": depth_map.FVCOM_NOTE if fvcom else "" if nemo_found is None else nemo_found.sentence(),
            "nemo_thickness": "" if nemo_found is None else nemo_found.thickness,
            "depth_map": depths,
        }
        chosen = choose_recipes(mapping, domain, available, context, write)
        if chosen is None:
            print("create_recipes was cancelled, so nothing was written.")
            return None
        mapping, selection, settings, _, _ = chosen
    else:
        missing = [
            variable for variable in recipe_variables(cwd)
            if mapping.get(variable) is None and variable not in hidden
        ]
        if missing and interactive:
            mapping = _ask_for_missing_variables(
                mapping, missing, _available_variables(simdir, ndown, **filters)
            )
        selection = default_selection(mapping, domain, cwd, global_model) - replaced
        settings = None
        if exclude or require:
            # so the script's matchup() call is given them
            settings = dict(matchup_defaults(), **validate_defaults(), start=start, end=end)
            settings.update(exclude=exclude or [], require=require)
        write(mapping, selection, settings)

    _report(out, mapping, selection, settings, cwd, hidden)
    return out


@functools.wraps(_create_recipes)
def create_recipes(*args, **kwargs):
    warnings.warn(
        "create_recipes is deprecated and will be removed in a future "
        "release. Run the oceanval command instead, which opens the same "
        "window in your web browser.",
        FutureWarning,
        stacklevel=2,
    )
    return _create_recipes(*args, **kwargs)
