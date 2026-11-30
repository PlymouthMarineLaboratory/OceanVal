OISST sea-ice concentration recipe
==================================

Dataset: `NOAA OISST v2.1 <https://psl.noaa.gov/data/gridded/data.noaa.oisst.v2.highres.html>`_ sea ice.

Monthly sea-ice area fraction (0 to 1) on a 0.25 degree grid from September 1981, the
passive-microwave sea ice NOAA OISST v2.1 uses. It is read over NOAA PSL's THREDDS
server, like OISST's temperature, or downloaded whole when that server turns requests
away (HTTP 429). The file leaves open water empty: only cells with ice have a value.
OceanVal makes every empty cell that OISST's land-sea mask calls sea 0, so that a
simulation's ice where there is none is seen too. The mask (4 MB) is downloaded once,
and kept in the data store if there is one.

.. code-block:: python

   import oceanval

   oceanval.add_gridded_comparison(
       name="siconc",
       model_variable="siconc",
       recipe={"siconc": "oisst"},
       climatology=False,
   )

``model_variable`` is the variable name in the model NetCDF output: the sea-ice
area fraction, e.g. NEMO-SI3's ``siconc`` in its icemod files, or CMIP6's
``siconc``. The observations are a fraction of 1; a simulation that gives a
percentage is converted in the units step. ``name`` is the short name OceanVal
uses in reports.

In the report, each map of sea ice is drawn as an Arctic map (north of 40°N)
and an Antarctic map (south of 55°S), each on its polar stereographic
projection, instead of one map of the globe.
