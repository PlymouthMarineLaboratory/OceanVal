NSIDC sea-ice concentration recipe
==================================

Dataset: `NOAA/NSIDC Climate Data Record of Passive Microwave Sea Ice Concentration, version 6 <https://nsidc.org/data/g02202/versions/6>`_ (G02202, https://doi.org/10.7265/b18j-z797).

Monthly sea-ice area fraction (0 to 1) of the Arctic and the Antarctic from November
1978, on NSIDC's 25 km polar stereographic grids. Each region's whole monthly record
is downloaded (about 120 MB each) from NSIDC. The cells it flags (land, coast, lake,
and the pole hole around the North Pole) are left out, and both regions are put on
one 0.25 degree grid, each cell the area-weighted mean of the 25 km cells over it
with a value, so that ice along the coast is kept. It has no data away from the polar
regions, so those cells are not compared. The file made is kept whole in the data
store, if there is one.

.. code-block:: python

   import oceanval

   oceanval.add_gridded_comparison(
       name="siconc",
       model_variable="siconc",
       recipe={"siconc": "nsidc"},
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
