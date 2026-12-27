Data Recipes
============

OceanVal provides built-in recipes for many popular observational datasets.
Downloading and storing data can be annoying and tedious, and recipes take
care of it for you.

Recipes are available for gridded data. Use the ``recipe`` argument with
:func:`oceanval.add_gridded_comparison` and provide the model variable that
should be compared with the observation. There is also a point data recipe,
see `Point data recipes`_.

We can illustrate how they work with an example.  
The following call asks OceanVal to compare the model's ``thetao`` variable with the COBE2 temperature dataset. The recipe dictionary
``{"temperature": "cobe2"}`` tells OceanVal to use the COBE2 recipe for the temperature variable.

.. code-block:: text

   oceanval.add_gridded_comparison(
       name="temperature",                 # <--- report name
       model_variable="thetao",           # <--- model NetCDF variable
       recipe={"temperature": "cobe2"},    # <--- observation recipe
       climatology=True,                # <--- climatological comparison
   )

The parts of the call mean:

- ``name`` is the short name OceanVal uses in reports.
- ``model_variable`` is the variable name in the model NetCDF output.
- ``recipe`` is a dictionary that must contain one variable and source
  identifier. For example, ``{"temperature": "woa23"}`` selects temperature
  from WOA23.
- ``climatology`` is a boolean that sets whether to compare climatological
  means or all available years. Set ``climatology=True`` for a climatological
  comparison, or ``climatology=False`` to compare all available years.

How are recipes processed?
--------------------------

OceanVal will automatically download the observational data when the
:func:`oceanval.matchup` function is called. In most cases this happens via
THREDDS servers, which makes things efficient: OceanVal only downloads what
is needed. The server for COBE-SST 2 limits how many requests it answers
(HTTP 429), and when it turns them away OceanVal downloads the whole file
instead. Once the data is downloaded, the model and observations are
regridded to a common spatial grid, and model and observational data are
averaged per month and year, where appropriate.

What recipes are available?
---------------------------


Global datasets
~~~~~~~~~~~~~~~
.. csv-table:: Global built-in recipes
   :header: "Region", "Variable", "Recipe", "Dataset", "Water-column", "Units", "Example"
   :widths: 10, 14, 12, 28, 10, 14, 12

   "Global", "Alkalinity", "``glodap``", "`GLODAPv2.2016b <https://www.glodap.info/>`_", "No", "``micro-mol kg-1``", ":doc:`Full details <recipe_examples/alkalinity_glodap>`"
   "Global", "Chlorophyll", "``occci``", "`Ocean Colour CCI <https://esa-oceancolour-cci.org/>`_", "No", "``milligram m-3``", ":doc:`Full details <recipe_examples/chlorophyll_occci>`"
   "Global", "KD490", "``occci``", "`Ocean Colour CCI <https://esa-oceancolour-cci.org/>`_", "No", "``m-1``", ":doc:`Full details <recipe_examples/kd490_occci>`"
   "Global", "Nitrate", "``woa23``", "`World Ocean Atlas 2023 <https://www.ncei.noaa.gov/products/world-ocean-atlas>`_", "Yes", "``micromoles_per_kilogram``", ":doc:`Full details <recipe_examples/nitrate_woa23>`"
   "Global", "Oxygen", "``woa23``", "`World Ocean Atlas 2023 <https://www.ncei.noaa.gov/products/world-ocean-atlas>`_", "Yes", "``micromoles_per_kilogram``", ":doc:`Full details <recipe_examples/oxygen_woa23>`"
   "Global", "pH", "``glodap``", "`GLODAPv2.2016b <https://www.glodap.info/>`_", "No", "``total scale``", ":doc:`Full details <recipe_examples/ph_glodap>`"
   "Global", "Phosphate", "``woa23``", "`World Ocean Atlas 2023 <https://www.ncei.noaa.gov/products/world-ocean-atlas>`_", "Yes", "``micromoles_per_kilogram``", ":doc:`Full details <recipe_examples/phosphate_woa23>`"
   "Global", "Sea-ice concentration", "``oisst``", "`NOAA OISST v2.1 sea ice <https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html>`_", "No", "``1``", ":doc:`Full details <recipe_examples/siconc_oisst>`"
   "Global", "Sea-ice concentration", "``nsidc``", "`NOAA/NSIDC CDR v6 <https://nsidc.org/data/g02202/versions/6>`_", "No", "``1``", ":doc:`Full details <recipe_examples/siconc_nsidc>`"
   "Global", "Sea-ice concentration", "``cobe2``", "`COBE-SST 2 sea ice <https://psl.noaa.gov/data/gridded/data.cobe2.html>`_", "No", "``1``", ":doc:`Full details <recipe_examples/siconc_cobe2>`"
   "Global", "Salinity", "``woa23``", "`World Ocean Atlas 2023 <https://www.ncei.noaa.gov/products/world-ocean-atlas>`_", "Yes", "``1``", ":doc:`Full details <recipe_examples/salinity_woa23>`"
   "Global", "Silicate", "``woa23``", "`World Ocean Atlas 2023 <https://www.ncei.noaa.gov/products/world-ocean-atlas>`_", "Yes", "``micromoles_per_kilogram``", ":doc:`Full details <recipe_examples/silicate_woa23>`"
   "Global", "Temperature", "``cobe2``", "`COBE-SST 2 <https://psl.noaa.gov/data/gridded/data.cobe2.html>`_", "No", "``degC``", ":doc:`Full details <recipe_examples/temperature_cobe2>`"
   "Global", "Temperature", "``oisst``", "`NOAA OISST v2.1 <https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html>`_", "No", "``degC``", ":doc:`Full details <recipe_examples/temperature_oisst>`"
   "Global", "Temperature", "``coraltemp``", "`NOAA CoralTemp v3.1 <https://coralreefwatch.noaa.gov/product/5km/index_5km_sst.php>`_", "No", "``degC``", ":doc:`Full details <recipe_examples/temperature_coraltemp>`"
   "Global", "Temperature", "``ostia``", "`Met Office OSTIA <https://doi.org/10.48670/moi-00168>`_", "No", "``degC``", ":doc:`Full details <recipe_examples/temperature_ostia>`"
   "Global", "Temperature", "``woa23``", "`World Ocean Atlas 2023 <https://www.ncei.noaa.gov/products/world-ocean-atlas>`_", "Yes", "``degC``", ":doc:`Full details <recipe_examples/temperature_woa23>`"


.. toctree::
   :hidden:

   recipe_examples/temperature_cobe2
   recipe_examples/temperature_oisst
   recipe_examples/temperature_coraltemp
   recipe_examples/temperature_ostia
   recipe_examples/siconc_oisst
   recipe_examples/siconc_nsidc
   recipe_examples/siconc_cobe2
   recipe_examples/nitrate_woa23
   recipe_examples/phosphate_woa23
   recipe_examples/oxygen_woa23
   recipe_examples/silicate_woa23
   recipe_examples/temperature_woa23
   recipe_examples/salinity_woa23
   recipe_examples/chlorophyll_occci
   recipe_examples/kd490_occci
   recipe_examples/ph_glodap
   recipe_examples/alkalinity_glodap
   recipe_examples/oxygen_nsbc
   recipe_examples/ammonium_nsbc
   recipe_examples/chlorophyll_nsbc
   recipe_examples/nitrate_nsbc
   recipe_examples/phosphate_nsbc
   recipe_examples/salinity_nsbc
   recipe_examples/silicate_nsbc

The recipe dictionary must contain one variable and source identifier. For
example, ``{"temperature": "woa23"}`` selects temperature from WOA23.



Northwest European Shelf datasets
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The ``nsbc`` recipe provides North Sea Biogeochemical Climatology data for
chlorophyll, nitrate, phosphate, silicate, oxygen, temperature, and salinity.

.. csv-table:: Northwest European Shelf built-in recipes
   :header: "Region", "Variable", "Recipe", "Dataset", "Water-column", "Units", "Example"
   :widths: 20, 14, 12, 28, 10, 14, 12

   "Northwest European Shelf", "Ammonium", "``nsbc``", "North Sea Biogeochemical Climatology", "Yes", "``mmol/m^3``", ":doc:`Full details <recipe_examples/ammonium_nsbc>`"
   "Northwest European Shelf", "Chlorophyll", "``nsbc``", "North Sea Biogeochemical Climatology", "Yes", "``mg/m^3``", ":doc:`Full details <recipe_examples/chlorophyll_nsbc>`"
   "Northwest European Shelf", "Nitrate", "``nsbc``", "North Sea Biogeochemical Climatology", "Yes", "``mmol/m^3``", ":doc:`Full details <recipe_examples/nitrate_nsbc>`"
   "Northwest European Shelf", "Oxygen", "``nsbc``", "North Sea Biogeochemical Climatology", "Yes", "``mmol/m^3``", ":doc:`Full details <recipe_examples/oxygen_nsbc>`"
   "Northwest European Shelf", "Phosphate", "``nsbc``", "North Sea Biogeochemical Climatology", "Yes", "``mmol/m^3``", ":doc:`Full details <recipe_examples/phosphate_nsbc>`"
   "Northwest European Shelf", "Salinity", "``nsbc``", "North Sea Biogeochemical Climatology", "Yes", "``1``", ":doc:`Full details <recipe_examples/salinity_nsbc>`"
   "Northwest European Shelf", "Silicate", "``nsbc``", "North Sea Biogeochemical Climatology", "Yes", "``mmol/m^3``", ":doc:`Full details <recipe_examples/silicate_nsbc>`"

Each Example link opens a separate page containing the corresponding call.

Point data recipes
~~~~~~~~~~~~~~~~~~

.. warning::

   Point recipes are on the ``main`` branch but not yet in a tagged
   release (see the `version history <https://plymouthmarinelaboratory.github.io/OceanVal/version-history.html>`_).
   Install from GitHub to use them: ``pip install git+https://github.com/PlymouthMarineLaboratory/oceanval.git``.

Point recipes are used with :func:`oceanval.add_point_comparison` in place of
``obs_path``. Instead of reading csv files from disk, OceanVal downloads the
observations when :func:`oceanval.matchup` runs, for the years being matched
and the ``lon_lim``/``lat_lim`` area given to ``matchup``. If no ``lon_lim`` and
``lat_lim`` are given, the model's own longitude/latitude extent is used.
The ICES recipes are the European datasets, covering European and neighbouring
seas.

.. code-block:: text

   oceanval.add_point_comparison(
       model_variable="votemper",         # <--- model NetCDF variable
       recipe={"temperature": "ices"},    # <--- observation recipe
       vertical=True,                     # <--- also validate below the surface
   )

.. csv-table:: Point data built-in recipes
   :header: "Region", "Variable", "Recipe", "Dataset", "Units", "Water-column"
   :widths: 18, 14, 12, 28, 10, 12

   "Global", "Total Alkalinity", "``wod``", "`World Ocean Database bottle data <https://www.ncei.noaa.gov/products/world-ocean-database>`_, bottle samples from 1900, read for your area a year at a time", "µmol/l", "Yes"
   "Global", "Chlorophyll", "``wod``", "`World Ocean Database bottle data <https://www.ncei.noaa.gov/products/world-ocean-database>`_, bottle samples from 1900, read for your area a year at a time", "µg/l", "Yes"
   "Global", "Dissolved Inorganic Carbon", "``wod``", "`World Ocean Database bottle data <https://www.ncei.noaa.gov/products/world-ocean-database>`_, bottle samples from 1900, read for your area a year at a time", "mmol/l", "Yes"
   "Global", "Nitrate", "``wod``", "`World Ocean Database bottle data <https://www.ncei.noaa.gov/products/world-ocean-database>`_, bottle samples from 1900, read for your area a year at a time", "µmol/kg", "Yes"
   "Global", "Oxygen", "``wod``", "`World Ocean Database bottle data <https://www.ncei.noaa.gov/products/world-ocean-database>`_, bottle samples from 1900, read for your area a year at a time", "µmol/kg", "Yes"
   "Global", "pH", "``wod``", "`World Ocean Database bottle data <https://www.ncei.noaa.gov/products/world-ocean-database>`_, bottle samples from 1900, read for your area a year at a time", "pH units", "Yes"
   "Global", "Phosphate", "``wod``", "`World Ocean Database bottle data <https://www.ncei.noaa.gov/products/world-ocean-database>`_, bottle samples from 1900, read for your area a year at a time", "µmol/kg", "Yes"
   "Global", "Silicate", "``wod``", "`World Ocean Database bottle data <https://www.ncei.noaa.gov/products/world-ocean-database>`_, bottle samples from 1900, read for your area a year at a time", "µmol/kg", "Yes"
   "Global", "Stratification", "``en4``", "`EN4.2.2 quality controlled profiles <https://www.metoffice.gov.uk/hadobs/en4/>`_, the whole ocean from 1900, a year at a time", "°C, J/m³, m", "Always"
   "Global", "Temperature", "``en4``", "`EN4.2.2 quality controlled profiles <https://www.metoffice.gov.uk/hadobs/en4/>`_, the whole ocean from 1900, a year at a time", "°C", "Yes"
   "Global", "Salinity", "``en4``", "`EN4.2.2 quality controlled profiles <https://www.metoffice.gov.uk/hadobs/en4/>`_, the whole ocean from 1900, a year at a time", "dimensionless", "Yes"
   "Global", "Iron", "``geotraces``", "`GEOTRACES IDP2025 <https://doi.org/10.5285/42c92148-8d03-8be6-e063-7086abc09f0c>`_ and the `Tagliabue et al. compilation <https://www.bodc.ac.uk/geotraces/data/historical/>`_, water samples from 1978 to 2021, for global models", "nmol/l", "Always"
   "European", "Stratification", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, CTD profiles and bottle data", "°C, J/m³, m", "Always"
   "European", "Temperature", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, CTD profiles and bottle data", "°C", "Yes"
   "European", "Salinity", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, CTD profiles and bottle data", "dimensionless", "Yes"
   "European", "Total Alkalinity", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, bottle and low resolution CTD data", "mEq/l", "Yes"
   "European", "Ammonium", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, bottle and low resolution CTD data", "µmol/l", "Yes"
   "European", "Chlorophyll", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, bottle and low resolution CTD data", "µg/l", "Yes"
   "European", "Nitrate", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, bottle and low resolution CTD data", "µmol/l", "Yes"
   "European", "Oxygen", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, bottle and low resolution CTD data", "ml/l", "Yes"
   "European", "pH", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, bottle and low resolution CTD data", "pH units", "Yes"
   "European", "Phosphate", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, bottle and low resolution CTD data", "µmol/l", "Yes"
   "European", "Silicate", "``ices``", "`ICES Oceanographic database <https://ocean.ices.dk>`_, bottle and low resolution CTD data", "µmol/l", "Yes"

**Iron** (``geotraces``) is dissolved iron from the water samples of GEOTRACES
IDP2025 (2005-2021) and the Tagliabue et al. compilation (1978-2014), merged into one
table: a cast in both is kept once, and values above 10 nM are left out. GEOTRACES is
downloaded from BODC as a package of about 260 MB, of which only the seawater file is
read, and the compilation as a workbook of 1.8 MB; a data store keeps only the merged
table, about 3 MB. GEOTRACES values flagged good, probably good or below detection
(half the detection limit) are kept, in nmol/l (its nmol/kg converted with each
sample's density). The samples are too few for years to be told apart, so each is
matched with the same month of every year of the model, always through the water
column, which needs the model's cell thickness; it takes no ``vertical`` or
``point_time_res``, and is offered for global models only.

**Stratification** is worked out cast by cast from the temperature and salinity
of ICES or EN4 casts: the surface minus bottom temperature, the potential energy
anomaly (from temperature and salinity, and from temperature alone) and the mixed
layer depth, each from the observed cast and from the model's water column nearest
it, whose surface and bottom are the centres of its top and bottom cells. Its model
variable is the temperature and ``salinity_variable`` the salinity, and ``mld`` picks
how the mixed layer depth is defined. It is always
matched through the water column by year, month and day, needs the model's cell
thickness, and also gives the temperature and salinity matchups through the water
column of its dataset, which are not matched again. The mixed layer depth
is the first depth below 10 m where the water column crosses a threshold, or the
water depth if it never does, by one of three definitions (``mld``):

- ``"glorys12"`` (the default): the potential density is more than 0.01 kg/m³ above
  that at the surface, and never less than 10 m, as Copernicus Marine's GLORYS12
  reanalysis works it out (``mlotst`` of GLOBAL_MULTIYEAR_PHY_001_030; NEMO's
  ``mldr0_1``). GLORYS12's manual describes another rule (the potential density
  exceeding that at 10 m by as much as a 0.2 °C cooling would raise it there, NEMO's
  ``pycndep``), but its files follow this one. Reference: `Lellouche et al. (2021)
  <https://doi.org/10.3389/feart.2021.698876>`__, the GLORYS12 reanalysis.
- ``"temperature"``: the temperature differs from that at 10 m by more than 0.2 °C,
  OceanVal's first definition; it needs no salinity. Reference: `de Boyer Montégut
  et al. (2004) <https://doi.org/10.1029/2004JC002378>`__.
- ``"density_0.03"``: the potential density is more than 0.03 kg/m³ above that at 10 m.
  Reference: `de Boyer Montégut et al. (2004) <https://doi.org/10.1029/2004JC002378>`__.

The crossing is interpolated between samples. It is worked out for the observed
cast and the model at the same depths, those with what the definition needs, so
by a density a cast without salinity has none. A matchup already made with
another definition has its mixed layer depths worked out again from the casts
it saved, without matching again.

.. code-block:: text

   oceanval.add_point_comparison(
       model_variable="votemper",               # <--- the model's temperature
       salinity_variable="vosaline",            # <--- the model's salinity
       mld="glorys12",                          # <--- how the mixed layer depth is defined
       recipe={"stratification": "en4"},        # <--- or "ices"
       start=2012, end=2014,                    # <--- EN4: a few years
   )

**EN4** (EN.4.2.2, g10) is downloaded a year at a time for the whole ocean, about
0.5 to 0.9 GB a year since 2012, so give a few years; one download a year serves
stratification, temperature and salinity. Years added to a data store in the window
(see :doc:`quickstart`) are read from it instead; a matchup does not add them itself.
Only profiles and levels that passed
EN4's quality control, and are not duplicates, are used.

EN4 holds far more than a validation needs (about 358,000 such profiles of 30 million
levels in 2010), so its profiles are thinned as they are read. The ocean is cut into 1°
cells, and at most 5 profiles are kept in each cell in each month of each year. For a
matchup through the water column a profile must have at least three samples, the
shallowest within 10 m of the surface and the deepest at least 80% of the way down your
model's water depth there, or of 2000 m where the sea is deeper; a surface matchup asks
only for a sample in the top 5 m. Where a cell has more than are kept, the profiles with
temperature and salinity both come first, then one from each day before a second from
any day, then those reaching deepest: nothing is chosen at random. The levels of a kept
profile are thinned to the World Ocean Atlas's standard depths, the sample nearest each
kept as it was measured. Each of the four can be changed, in the app with **Change**
under EN4's years, and in a script with ``thinning``:

.. code-block:: python

    oceanval.add_point_comparison(
        name="temperature",
        model_variable="thetao",
        recipe={"temperature": "en4"},
        vertical=True,
        start=2010,
        end=2012,
        thinning={"cell": 2, "max_profiles": 1, "coverage": 0.5, "levels": False},
    )

``thinning=False`` matches every profile and level. Each page of the report made from
thinned profiles says, under its title, how they were thinned.

**The World Ocean Database** (`Mishonov et al., 2024 <https://doi.org/10.25923/z885-h264>`_)
is kept by NOAA's NCEI as one file a year for the whole ocean, of up to 680 MB. OceanVal
reads its bottle data, and only the part of each year's file for your area: first every
cast's position, date and number of samples (1 to 6 MB), then the samples of the casts in
your area, about 5 to 35 seconds a year. A value is kept only if the database's flags for
it, its depth and its cast's profile are all 0 (accepted). Bottle data reach the database
years after they are taken, so there are few after 2017. Nutrients and oxygen are per
kilogram, converted by the database from per litre with a density of 1.025 kg/l. In
European seas much of it is ICES's too.

When NOAA's server turns a request away (for example "503 Service Unavailable"), OceanVal
asks it again a few times. If a year still cannot be read, the matchup is not stopped:
OceanVal says which years were read and asks whether to try the others again, as often as
you like, or to continue without them. With no one to ask (``ask=False``, or no terminal),
it continues without them. Once you continue without a year, later World Ocean Database
matchups in the same run still try it, but do not ask about it again. The report page of a
matchup made without some years names them, and the next matchup run makes that matchup
again. With a data store, the years that were read are kept, so only the missing years are
downloaded again.

.. _ices-data:

How ICES data is treated
^^^^^^^^^^^^^^^^^^^^^^^^

**What is downloaded.** For each comparison, OceanVal asks ICES for an
export of every profile in the ``lon_lim``/``lat_lim`` area (or the model's own
extent) in the years where the simulation and the comparison's ``start`` and
``end`` overlap. Everything but temperature and salinity comes from the bottle
and low resolution CTD data. Temperature and salinity take two exports, one of
the high resolution CTD profiles and one of the bottle and low resolution CTD
data, which are joined (see *Profiles in both datasets* below). An export holds
every variable measured at its profiles, so large areas or long periods make for
a large download.

**Which values are used.** Each variable is read from one ICES parameter code.
ICES splits some analytes over several codes, by method, and only the code
below is used: nitrate is nitrate alone, for example, not nitrate+nitrite.

.. csv-table:: ICES parameter codes
   :header: "Variable", "ICES parameter code", "ICES dataset"
   :widths: 30, 35, 35

   "Temperature", "``TEMPPR01``", "CTD and bottle"
   "Salinity", "``PSALPR01``", "CTD and bottle"
   "Total Alkalinity", "``ALKYZZXX``", "Bottle"
   "Ammonium", "``AMONZZXX``", "Bottle"
   "Chlorophyll", "``CPHLZZXX``", "Bottle"
   "Nitrate", "``NTRAZZXX``", "Bottle"
   "Oxygen", "``DOXYZZXX``", "Bottle"
   "pH", "``PHXXZZXX``", "Bottle"
   "Phosphate", "``PHOSZZXX``", "Bottle"
   "Silicate", "``SLCAZZXX``", "Bottle"

**Profiles in both datasets.** Bottles are fired on CTD casts, so a cast can be
in both the CTD and the bottle data, with the same values. For temperature and
salinity, bottle values at a station the CTD data already has (the same date,
and the same position to 0.01°) are left out, so each cast is counted once, and
``matchup`` says how many were. The bottle data adds the stations without a CTD
profile, which are many in older years.

**Quality flags.** A value is kept only if its own quality flag and the flag of
its depth are both 0 (good). Values flagged 1 (unknown quality), 4
(questionable) or 8 (bad) are left out. Recent years have many values flagged
1, so they can have few observations, or none.

**Depth.** The depth is ICES's adopted depth (``ADEPZZ01``), in metres.
Observations at 5 m or less make up the surface layer. Through the water
column, an observation above the centre of the model's top cell, as many
bottle values at 0 m are, is compared with the top cell.

**Time.** Only the date of an observation is used, not the time of day. Times
without a time zone are taken as UTC. A time written as hour 24
(``1981-04-27T24``) is 00:00 of the next day, as ISO 8601 has it. An
observation dated only to the month or the year, or whose time cannot be read,
is left out rather than given a day, and ``matchup`` says how many were.

**Values.** Values are used as ICES gives them, in the units in the table
above. OceanVal does not screen them for range or remove duplicates, beyond the
quality flags and the repeated stations above. ICES revises its data, so a later download can differ.

Dataset notes
-------------


The Units column of the gridded and point recipes tables gives the units of the
observations as the dataset's files state them. If your model's units differ,
pass ``obs_multiplier`` and ``obs_adder`` to ``add_gridded_comparison`` or
``add_point_comparison`` (the observations become *observations × obs_multiplier + obs_adder*); the
``oceanval`` window's Units step lists both sets of units, fills these in where
it can tell how to convert one into the other, and writes them for you.

Always check the dataset units and climatology period before comparing the
result with model output. See :doc:`how_to_use` for matching and time-resolution
guidance.


Your own recipes
----------------

.. warning::

   Recipes of your own are on the ``main`` branch but not yet in a tagged
   release (see the `version history <https://plymouthmarinelaboratory.github.io/OceanVal/version-history.html>`_).

A recipe describes a set of observations once, so that you can use it by name
in any matchup, like OceanVal's own. Your recipes are kept in ``.oceanvalrc``
files, which are JSON:

- ``.oceanvalrc`` in the directory you run OceanVal from holds the recipes for
  that directory only;
- ``.oceanvalrc`` in your home directory holds the recipes for everywhere. The
  ``OCEANVALRC`` environment variable names another file to use in its place.

Where the same recipe is in both, the one in the directory is used. A recipe
is used by the name of its source, in lower case: a source called ``MySat``,
for chlorophyll, is ``recipe={"chlorophyll": "mysat"}``, with
:func:`oceanval.add_gridded_comparison` or :func:`oceanval.add_point_comparison`
as for any other recipe. The variable can be one of OceanVal's, or a new one.

Register them in the ``oceanval`` window: **Add your own validation
data for future use** on its first page. Choose point or gridded data and describe it:

- **Gridded data** is netCDF data, on this machine (a file, a directory of
  files, or a pattern ending in ``.nc`` such as ``obs/chl_*.nc``), on a THREDDS
  server (OPeNDAP addresses, with ``dodsC`` in them) or at a web address, which
  is downloaded when it is matched up.
- **Point data** is a csv file, or a directory of csv files, on this machine, with ``lon``,
  ``lat`` and ``observation`` columns and any of ``year``, ``month``, ``day``,
  ``depth`` and ``source``.

OceanVal opens the data as you describe it, as a matchup will, and checks it:
that the variable is in the netCDF files, that the years fit what you say about
a climatology, that the csv columns can be used, and that a server answers.
What it works out, such as units, is filled in **in red and bold**. A recipe
is saved only once its data has been checked, so one on a server that cannot
be reached is not saved. You choose whether to save it for this directory only
or for everywhere, and OceanVal refuses a source name that is one of its own
recipes, or is already in the file, and warns if the other file has a recipe of
the same name.

In the **Own data** step the **Simulation variable** is chosen as in the recipes
window: clicking in the box opens the list of the variables in the
simulation's output, with their ``long_name``, and what you type in the box
searches it. Clicking a variable (or its **+** button) adds it to the box, and
adding several sums them (``a+b``); a chosen variable shows a **-** button, which
takes it out, and a name typed in the box is chosen too. Any name can
still be typed, but one that is not in the simulation's output is refused. For
gridded data on this machine (a netCDF file, a directory of them or a pattern
such as ``obs/*.nc``), the **Observation variable** box lists the variables in
the first file in the same way (one only), once its path has been typed. Data on
a server is not looked at.

Data you add in the **Own data** step of a matchup can be saved as a recipe
there too: **Add this data for use now and in future** adds it to the matchup,
as **Add this data for use now only** does, and saves it as a recipe. A page
first asks for what a recipe needs that the form did not: the units, where to
save it and, if you left them out, the source information and the variable's
names in the report. What OceanVal will use unless you change it is filled in
**in amber**: the units in the netCDF file, ``Source for`` and the source's
name, the variable's name, and everywhere (your home directory). The units of
csv files, which do not say, and of a netCDF variable without them, are marked
in red, and have to be given. Data on a server is checked first, as above. In
the matchup it is saved from, it is registered as your own data, so that
matchup's recipes window shows it in its variable's row, ticked and tagged
**Your data**, in place of its recipe.

Once saved, a recipe is offered in the recipes window beside OceanVal's own,
with a **Yours** tag, ticked wherever a model variable is found for it. For a
variable that OceanVal has no recipes for, it can only identify the model
variable if exactly one is named for it, or has its description in its
``long_name``. Otherwise the model variable is left blank for you to fill in.
The matchup script registers it with a ``recipe=`` argument, and the units step
lists its units like those of any other recipe.

A recipe in a file looks like this:

.. code-block:: json

   {
     "version": 1,
     "recipes": {
       "chlorophyll": {
         "mysat": {
           "kind": "gridded",
           "source": "MySat",
           "source_info": "My satellite chlorophyll, v2",
           "location": "thredds",
           "obs_path": ["https://example.org/thredds/dodsC/chl/2010.nc"],
           "obs_variable": "chl",
           "climatology": false,
           "depth_resolved": false,
           "units": "mg m-3"
         }
       }
     }
   }

A point recipe has ``"kind": "point"``, with ``obs_path`` a csv file or the directory of csv
files and no ``location``, ``obs_variable`` or ``climatology``. A recipe for a
variable of your own also has ``long_name``, ``short_name`` and ``short_title``,
which name it in the report. You can edit the files by hand: OceanVal ignores,
and says so, any file or recipe in them that it cannot use. The file in your
home directory also keeps the ``oceanval`` window's settings (the data store),
under ``"settings"`` beside ``"recipes"``; saving either keeps the other.
