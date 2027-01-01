OceanVal Q&A
=====================

OceanVal says ``cdo sinfo`` segfaulted on my files. What can I do?
-------------------------------------------------------------------

Once your simulation's files are found, OceanVal runs ``cdo sinfo`` on every one of them in the
background. It should never crash. If it does, OceanVal will not work with that data, as every step
reads the model files with CDO: in the app a pop-out blocks the window until you start again, and in
Python ``matchup``, ``analyze`` and ``compare_simulations`` stop with an error naming the files.

A segmentation fault on ``cdo sinfo`` indicates that the data could potentially not be CF-compliant.
Try changing the CDO version: https://anaconda.org/conda-forge/cdo

CDO 2.6.5 is known to crash on files where the first five names of a variable's ``coordinates`` attribute have its longitudes but not its latitudes, or the other way round. ROMS output saved again with xarray can be like this. The message then also gives a command (from NCO, installed with OceanVal) that puts a file right, e.g. ``ncatted -a coordinates,temp,o,c,"lon_rho lat_rho" in.nc out.nc``. Do this for every file, and give OceanVal the folder of the new ones.

OceanVal says CDO cannot read a variable. What can I do?
--------------------------------------------------------

OceanVal reads model output with CDO, which leaves out variables laid out in ways it does not support, though the simulation viewer can still draw them. ``matchup``, ``analyze`` and ``compare_simulations``, the file check of Analyze simulations and the compatibility check say which variable and why. OceanVal never changes your files, but the message gives a command (from NCO, installed with OceanVal) where one puts it right:

* **An extra dimension of size 1**, such as a ``record`` or an experiment: ``ncwa -a record in.nc out.nc`` removes it.
* **Time is not the first dimension**: ``ncpdq -a time,nodes in.nc out.nc`` puts it first.
* **A coordinate of text**, such as the names of the runs: ``ncks -C -x -v run in.nc out.nc`` leaves it out. An extra dimension that has one needs this first.

Do this for every file, and give OceanVal the folder of the new ones. A grid in several pieces (MITgcm's LLC or a cubed sphere) or an unstructured mesh other than FVCOM's has to be regridded to a longitude-latitude grid first.

OceanVal says no matchup was made. Why?
---------------------------------------

OceanVal gives the reason for each matchup it could not make, at the end of the run in the terminal and under the list of matchups in the app. The usual ones are:

* **No observations at the times the model has output for.** The message gives the dates of both. Check ``start`` and ``end``, and ``point_time_res``: with daily matching, monthly output finds only the observations made on its own dates.
* **No model values where the observations are.** They are on the model's land or outside its area.
* **OceanVal cannot tell where the model's cells are.** The output has no longitudes and latitudes, or only nominal ones. Put the model's grid file (such as ``ocean_static.nc`` or ``mesh_mask.nc``) in the simulation's folder.
* **The model's grid cannot be read.** For example, an unstructured mesh other than FVCOM's. Regrid it to a regular grid first.

The other matchups are still made. ``matchup`` stops with an error only if something went wrong and nothing at all was made.

How do I validate multiple simulations?
---------------------------------------

If you want to validate multiple simulations with a single script, 
you should make use of the `out_dir` option in the 
`oceanval.matchup`, and the `data_dir` and `output_dir` options in the `oceanval.validate` function.
These will enable OceanVal to store output in separate folders.

When your code has finished validating one simulation, you should reset things as follows:

.. code:: ipython3

    oceanval.reset()

This will clear any of the observational matchups you have previously added using
`oceanval.add_point_comparison` and `oceanval.add_gridded_comparison` functions and will give
you a clean slate to validate the next simulation.



How do I speed up validations? 
------------------------------------

By default, OceanVal will use 6 CPU cores to carry out matchups. 
If you want to speed things up, change this number in the `oceanval.matchup` function using the `cores` argument.

For example, to use 12 cores:

.. code:: ipython3

    oceanval.matchup(..., cores=12, .... )


How do I view the data matchups?
------------------------------------

Data matchups are stored in the oceanval_matchups directory inside the output directory you specified.
Gridded data will be in the "gridded" directory and point data in the "point" directory.
The folder structure should be self-explanatory, with the gridded data stored as .nc files
and the point data stored as .csv files.

Can I validate using gridded observational data from OPeNDAP?
-------------------------------------------------------------

Yes. OceanVal can access gridded observational data from OPeNDAP servers.
The file path will just need to end with ".nc".

You can use the `oceanval.add_gridded_comparison` function to add the observational data as usual,
but you just need to set `thredds=True`.

For example, to validate model temperature against the COBE SST data hosted by NOAA PSL:

.. code:: ipython3

    oceanval.add_gridded_comparison(
        name="temperature",
        obs_path = "https://psl.noaa.gov/thredds/dodsC/Datasets/COBE2/sst.mon.mean.nc"
        obs_variable="sst",
        model_variable="temperature",
        thredds=True
    )

Something in my simulation should really be a missing value. What can I do?
---------------------------------------------------------------------------

If something in your simulation output should be a missing value, you can just use the `as_missing` argument in `oceanval.matchup`.

For example, if any 0 values should really be missing values, you can do:

.. code:: ipython3

    oceanval.matchup(..., as_missing = 0, .... )

The `oceanval` command's window looks for such a value itself, as many models store land as 0. While you check the matchups, it looks for a value that many cells share at every time, and puts it, in amber, in the boxes of **What should be treated as missing values?**. Please check it: you can change it, or clear the boxes to treat nothing as missing. It cannot tell from output with a single time step, so fill the boxes in yourself then. ``oceanval.matchup`` called from Python does not look: give it `as_missing`.

How do I spatially subset data before validation?
-------------------------------------------------

You can use the `lon_lim` and `lat_lim` arguments in the `oceanval.matchup` or `oceanval.validate` functions to spatially subset data before validation.
For example, to only validate data in the North Atlantic (lon: -80 to 0, lat: 0 to 60):

.. code:: ipython3

    oceanval.matchup(..., lon_lim = [-80, 0], lat_lim = [0, 60], .... )


How do I use only a specific year range?
----------------------------------------

You can use the `start` and `end` arguments in the `oceanval.matchup` function to only validate data in a specific year range.
For example, to only validate data from 2000 to 2010:
.. code:: ipython3

    oceanval.matchup(..., start = 2000, end = 2010, .... ) 

If you want fine-grained control, you can also specify these in the `oceanval.add_point_comparison` and `oceanval.add_gridded_comparison` functions using the `start` and `end` arguments there.
For example, to only validate data from 2010 to 2015:

.. code:: ipython3

    oceanval.add_point_comparison(..., start = 2010, end = 2015, .... )

How do I carry out vertical validation?
---------------------------------------

If you want to carry out vertical validation, you first need to specify the `vertical` argument
in the `oceanval.add_gridded_comparison` or `oceanval.add_point_comparison` function for each variable you want to validate vertically.

For example:

.. code:: ipython3

    oceanval.add_point_comparison(
        ...,
        vertical=True,
        ...
    )

The model variable has to be one through the water column: a 2D field such as a sea surface temperature cannot be matched at depth, and `matchup` stops with an error saying so.

Once you have done this, you will need to specify the `thickness` argument in the `oceanval.matchup` function.
If you have z-level data, i.e. the depth levels are at fixed depths in all cells, just set `thickness="z_level"`.
If the cell thicknesses vary spatially, e.g. in a sigma or hybrid coordinate system, you will need to provide a file containing the thicknesses.

.. code:: ipython3

    oceanval.matchup(
        ...,
        thickness="z_level",
        ...
    )

For a simulation with varying cell thicknesses, you would do something like:

.. code:: ipython3

    oceanval.matchup(
        ...,
        thickness="/path/to/thickness_file.nc",
        ...
    )

if it is a file containing the thicknesses. If the thickness variable is stored in one of the simulation files, just do:

.. code:: ipython3

    oceanval.matchup(
        ...,
        thickness="thickness_variable_name",
        ...
    )   

OceanVal will then search for the variable and extract the thicknesses for you.

For NEMO output you can leave `thickness` out: OceanVal finds it (`e3t`) and says which it uses, and the app shows a map of the total depth it gives.
For ROMS and CROCO output you can too: OceanVal works it out from the s levels, and the app shows the same map.



I would like a new feature in OceanVal. How can I request this?
---------------------------------------------------------------

Please open an issue on the OceanVal GitHub page:
https://github.com/PlymouthMarineLaboratory/oceanVal/issues.



Can I use OceanVal to compare simulations against each other?
-------------------------------------------------------------

OceanVal is not explicitly designed to compare simulations against each other, but you can do this by treating one simulation as "observations".
This will only work for the gridded comparison, not the point comparison.
If you do this, you should see how simulations compare climatologically and across time.



How do I remove files hanging over from previous runs?
------------------------------------------------------

OceanVal generates some temporary files during the validation process, which should be automatically removed by the end of the session.
However, files can sometimes be left behind due to system crashes etc.
OceanVal will tell you this when you import it.

The ``oceanval`` window also checks when it opens. If it finds files that you own and that no running session is using, it lists them in a pop-up and asks whether to remove them.
Files belonging to an OceanVal session that is still running are not listed.
Only remove them if nobody else is sharing the disk space or using OceanVal on the same machine, as they may still be in use.
If you are not sure, keep them.

Outside the window, you can remove them as follows:

.. code:: ipython3

    import oceanval
    oceanval.deep_clean()

Alternatively, you can just go to your temporary directory and just find files with "_oceanval_output" in them and delete them.
Files left by older versions of OceanVal have "_ecoval_output" in their names instead.

How do I ensure the model and observational data have the same units?
---------------------------------------------------------------------

Internally, OceanVal will assume that the model and observational data are in the same units.
However, you can modify the observational data units using the `obs_multiplier` or `obs_adder` arguments in the `oceanval.add_point_comparison` and `oceanval.add_gridded_comparison` functions.
In the `oceanval` window, the Units step does this for you: it lists the units of each matchup, and fills in `obs_multiplier` and `obs_adder` where it can tell how to convert the observations. You always have to confirm the units there before the matchup starts.
It reads units however models write them, e.g. `mmol N/m**3`, `mmolN/m3` or `meq/m**3`, and converts between a mass and moles where the units name what the mass is of, e.g. `mg N/m3`, or for oxygen, e.g. `mg/l`, taken as O2.
Fluxes can be per second, day, month or year, e.g. `mmol C/m^2/d` against `mol m-2 yr-1`, with a year taken as 365.25 days (the note under the row says so), and an air-sea CO2 flux in mass of carbon, e.g. `kg m-2 s-1` as in CMIP6's `fgco2`, is converted too. If the simulation's flux is positive out of the ocean, as its `long_name`, `standard_name` or `positive` attribute says, it warns you, as the observations are positive into the ocean: a negative `obs_multiplier` turns one into the other.
Where OceanVal cannot check the units, the Multiply by and Add boxes of that row are outlined in red until you have typed a number in them (1 and 0 if the units are the same).
Where the simulation gives Absolute Salinity or Conservative Temperature (TEOS-10), as its `long_name` or `standard_name` says, it warns you: observations are usually Practical Salinity and in-situ or potential temperature, which no `obs_multiplier` and `obs_adder` turn into these.

For example, if you wanted to convert observational data from mol/m3 to mmol/m3, you could do: 

.. code:: ipython3

    oceanval.add_point_comparison(
        ...,
        obs_multiplier = 1000,
        ...
    )

**Note**: there is special handling when you name a variable "temperature", where OceanVal will automatically convert the observation to the model units.

Why do I need to say if gridded data is climatological?
-------------------------------------------------------

If you do not provide this, it can be unclear how to handle gridded observational data.
For example, a file could have a climatological, but will have time information that says the year is 2000.
If you do not specify if this is a climatology, there is no way of knowing if it represents the year 2000, 
and therefore should only be matched up for the year 2000, or if it is a climatology and should therefore be compared with a
multi-year average from the simulation.


Can I change OceanVal's analysis?
------------------------------------
Yes. If you want to fine-tune things, such as changing a plot-colour scale or tweaking language, you can.
You will need to open the jupyter notebooks located in the "oceanval_report/notebooks" directory.

Once you have modified them you can then rebuild the report using:

.. code:: ipython3

    oceanval.rebuild(data_dir = "/foo/bar")

This will overwrite your original report with the results of the modified analysis.

How do I make sure OceanVal uses the correct simulation files?
--------------------------------------------------------------

OceanVal will automatically identify the file path pattern in a directory that identifies the simulation
files that contain a specific variable. 

It will tell you the file pattern it has identified, along with an example of a file it will use.
Furthermore, by default OceanVal is strict about the naming convention, so a file will have to have as many characters as the example given.

For example, consider a case where the general file pattern was something like this::

    eORCA1_1m_**_**_grid_T_**-**.nc

and an example file was::

    eORCA1_1m_20100101_grid_T_20101231.nc

oceanval would then only consider files with basename lengths of 36 characters (the length of the example file).

In almost all cases this will pull out the correct files. 

However, in some cases the files may not have a totally strict naming convention, which can trip up OceanVal.
In this case you will want to use the `exclude` parameters in the `oceanval.matchup` function. This will ignore certain files that contain
particular character strings.

.. code:: ipython3

    oceanval.matchup(
        ...,
        exclude = ["badpattern1", "badpattern2"],
        ...
    )

This would then ignore any files with "test_grid" in the name.


**Note**: If you have not followed a totally strict naming convention, you may want to 
set the `strict_names` argument in the `oceanval.matchup` function to `False`.
This is possibly useful if you have done written files like "simulation_output_1.nc",..., "simulation_output_10.nc", where the lengths of the basenames differ.

Just set strict_names to False as follows:

.. code:: ipython3

    oceanval.matchup(
        ...,
        strict_names = False,
        ...
    )

In this case, the pattern stays the same, but OceanVal will not filter files based on the length of the basenames.

Can I validate a simulation that is still running?
--------------------------------------------------

Yes. A running model is always writing one file of each of its output streams (or its run script is copying the
period just finished into its archive), and that file cannot be read safely. `matchup`, `analyze` and
`compare_simulations` leave it out, and say which files they left out. Only the last file of each stream (the files
whose names differ only in their dates) is looked at, so the check is quick. It is left out if it changed in the last
hour, or if it is a netCDF-4 file that has not been closed yet: when a netCDF-4 file is closed, its header gives its
length, and a file still open, or half copied, is another length. The files used are those there when the run starts,
so a file the model writes in the meantime is not read either. The `oceanval` command names the files left out
under the file count on its first page. **View simulation output** makes this check only when it finds more than 10
files: with 10 or fewer, it shows them all.

A simulation copied in with `cp` in the last hour looks new, so the last file of each stream is left out until it
is an hour old. To read every file, give `skip_unfinished=False`:

.. code:: ipython3

    oceanval.matchup(
        ...,
        skip_unfinished = False,
        ...
    )

My model dates each mean at the end of the period it covers. What can I do?
---------------------------------------------------------------------------

Some models, GETM among them, date a time mean at the end of the period it covers: a daily mean at 00:00 the next day, and January's mean at 00:00 on 1 February.
Matched up as they are, each mean is taken for the next day or month, and the year's last mean falls in the next year and is left out.

Without time bounds a file cannot say whether its times are the start or the end of their periods, so OceanVal never decides this itself.
Instead, `oceanval.matchup` checks the model variables that are time means (by their `cell_methods`): if their times are all at 00:00 and run one past the end of a month or a year (or their time bounds put each time at the end of its period), it shows why, and asks whether to shift every model time back a day.
It asks before it shows the matchups, so that the files and dates shown with them are those matched up.
Shifted back a day, a day's mean is on its own day and a month's on the month's last day.

To decide this in your matchup script, so that you are not asked, use the `time_shift` argument:

.. code:: ipython3

    oceanval.matchup(
        ...,
        time_shift = -1,
        ...
    )

`time_shift = 0` leaves the times as they are, without checking. With `ask = False`, OceanVal only says what it found, and leaves the times as they are.
The report says when the model's times were shifted, and matchups made with a different shift are made again, even with `overwrite = False`.

Can I add information about my simulation in the report?
--------------------------------------------------------

Yes. This can be done using the `sim_info` argument in the `oceanval.validate` function.

This should be a dictionary, which supplies the desired information.

For example:

.. code:: ipython3

    sim_info = {
        "Model": "NEMO",
        "Configuration": "eORCA1",
        "Atmospheric forcing": "DFS5.2",
        "Horizontal resolution": "1/12°",
        "Vertical levels": "75 z-levels",
        "Simulation period": "2010-2015",
    }

    oceanval.validate(
        ...,
        sim_info = sim_info,
        ...
    )

This would then be displayed in the report summaries tab as follows

.. image:: sim_info_example.png
   :alt: sim_info_example
