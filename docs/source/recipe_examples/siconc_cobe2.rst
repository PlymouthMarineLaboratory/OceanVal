COBE2 sea-ice concentration recipe
==================================

Dataset: `COBE-SST 2 <https://psl.noaa.gov/data/gridded/data.cobe2.html>`_ sea ice.

Monthly sea-ice area fraction (0 to 1) on a 1 degree grid from 1850 to December 2019,
the sea-ice part of COBE-SST 2. It is read over NOAA PSL's THREDDS server, like COBE2's
temperature; when that server turns requests away (HTTP 429), OceanVal downloads the
whole file instead. Its few values above 1 (up to 1.05) are taken as 1. It is the
sea-ice dataset that reaches back before 1979.

.. code-block:: python

   import oceanval

   oceanval.add_gridded_comparison(
       name="siconc",
       model_variable="siconc",
       recipe={"siconc": "cobe2"},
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
