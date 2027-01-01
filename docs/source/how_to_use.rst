How to use OceanVal
=====================

Validating simulations using OceanVal involves three steps:

    **1**. Register the observational datasets you want to use for validation

    **2**. Matchup the model simulation output with the observational datasets

    **3**. Calculate validation statistics, generate plots and create an HTML summary of the performance of the simulation

**You should always create a new directory prior to running OceanVal for a new simulation, and then run all OceanVal commands from within that directory.**

Step 1: Register observational datasets
---------------------------------------

You first need to register the observational datasets you want to use for validation.
This involves specifying the location of the data files and any necessary metadata.
You can register both gridded and in-situ observational datasets using the `oceanval.add_point_comparison` and `oceanval.add_gridded_comparison` functions.

**Setting up point (in-situ) observational data**

To register an in-situ observational dataset, you will need to specify the following:

- `name`: A name for the dataset, e.g. "temperature". This is so that OceanVal can keep track of things. You can call this what you want, but it can only contain numbers and letters.
- `source`: The source of the observational data (e.g. "NOAA").
- `model_variable`: A string specifying the name of the model variable to compare against the observations.
- `obs_path`: The path to a csv file, or to a directory of csv files.

Note: when specifying a directory as `obs_path` ensure that the directory only contains csv files relevant to the observational variable being registered, as OceanVal will use all the csv files directly in the directory (but not those in directories below it). A csv file given by its path is used whatever it is called.

The following optional parameters can also be specified:

- `source_info`: Additional information about the source of the data (e.g. publication details)
- `short_name`: A short name for the observational variable (e.g. "temp" for temperature)
- `short_title`: A short title for plots (e.g. "Nitrate Concentration")
- `long_name`: A long name for the observational variable (e.g. "sea surface temperature")
- `vertical`: A boolean indicating whether vertical validation should be carried out. This defaults to False, so only surface validation will occur.
- `start`: The first year of observations to use. If not specified, all years in the data will be used.
- `end`: The last year of observations to use. If not specified, all years in the data will be used.
- `obs_multiplier`: A multiplier to apply to the observational data (e.g. to convert units). This defaults to 1.0 (no change).
- `obs_adder`: An adder to apply to the observational data (e.g. to convert units). This defaults to 0.0 (no change). For example, set to 273.15 to convert from Kelvin to Celsius.
- `binning`: Specify if you want data to be spatially binned to a specific lon/lat resolution. This is of the format [lon_bin_size, lat_bin_size] in degrees. If not specified, no binning will be applied.

An example is shown below:

.. code:: ipython3

    oceanval.add_point_comparison(
        name="nitrate",
        source = "ICES",
        source_info = "In-situ observations from the International Council for the Exploration of the Sea",
        short_name = "nitrate concentration",
        model_variable="temp",
        obs_path="/path/to/obs_data/",
    )

Instead of `obs_path`, you can use a built-in point recipe, which downloads the observations for you when `oceanval.matchup` runs. Ten European variables from the ICES Oceanographic database are available this way, and eight global ones from the World Ocean Database's bottle data (`{"nitrate": "wod"}`, for one). The observations are downloaded for the years being matched and the `lon_lim`/`lat_lim` area given to `matchup` (or the model's own extent, if these are not given). The name, source and labels all come from the recipe:

.. code:: ipython3

    oceanval.add_point_comparison(
        model_variable="votemper",
        recipe={"temperature": "ices"},
        vertical=True,
    )

See :doc:`recipes` for details.

.. admonition:: How does OceanVal handle variable names?

    You can use whatever you want for the `name` parameter when registering observational datasets. This is only used internally by OceanVal to keep track of things, to name files etc.
    Reports and plots will use the `short_name`, `long_name` and `short_title` parameters for labelling. If you want a better looking report, you should set these parameters.

    Every colour bar and axis of a report names a variable the same way: OceanVal's built-in variables have one name each, in every figure and for every dataset (e.g. "Nitrate concentration (mmol m\ :sup:`-3`)"), never the name the model's file gives the variable; a variable of your own, or one you give a `long_name`, is named by its `long_name`. A colour bar to the right of a figure is 80% as tall as the maps or panels beside it, with its title on its right, reading from top to bottom. Land has the same grey on every map.

    You can validate a variable against more than one gridded or point (in-situ) dataset by calling `add_gridded_comparison` or `add_point_comparison` once per dataset, with the same `name` and a different `source`.



**Setting up gridded observational data**

To register a gridded observational dataset, you will need to specify the following:

- `name`: A name for the dataset, e.g. "temperature". This is so that OceanVal can keep track of things.
- `source`: The source of the observational data (e.g. "CMEMS").
- `model_variable`: A string specifying the name of the model variable to compare against the observations.
- `obs_path`: The path to the directory containing the observational data files (subdirectories are searched too), a pattern such as `obs/*.nc`, or a single file.
- `obs_variable`: A string specifying the name of the variable in the observational data files.
- `climatology`: A boolean indicating whether the observational data is a climatology.

Note: if you do not provide `obs_variable`, OceanVal will assume there is only one variable in the observational data files, and will use that variable for validation.

The following optional parameters can also be specified:

- `source_info`: Additional information about the source of the data (e.g. publication details)
- `short_name`: A short name for the observational variable (e.g. "oxygen concentration")
- `long_name`: A long name for the observational variable (e.g. "dissolved oxygen concentration")
- `short_title`: A short title for plots (e.g. "Oxygen Concentration")
- `vertical`: A boolean indicating whether vertical validation should be carried out. This defaults to False, so only surface validation will occur.
- `start`: The first year of observations to use for validation.
- `end`: The last year of observations to use for validation.
- `obs_multiplier`: A multiplier to apply to the observational data (e.g. to convert units). This defaults to 1.0 (no change).
- `obs_adder`: An adder to apply to the observational data (e.g. to convert units). This defaults to 0.0 (no change). For example, set to 273.15 to convert from Kelvin to Celsius.

An example is shown below:

.. code:: ipython3

    oceanval.add_gridded_comparison(
        name="oxygen",
        source = "CMEMS",
        source_info = "Gridded observations from the Copernicus Marine Environment Monitoring Service",
        short_name = "oxygen concentration",
        model_variable="oxygen",
        obs_variable="O2_concentration",
        obs_path="/path/to/obs_data/",
        climatology=False,
    )


**Be consistent**

If you are registering the same variable separate for point and gridded data, make sure you are giving the same `short_name`, `long_name` and `short_title` for both datasets. This will ensure that plots and statistics are labelled consistently.
You will get an error if you are inconsistent.


.. admonition:: How does OceanVal handle gridded data?

    OceanVal works on the basis that gridded data can be converted to one of the following:

    1. A time series of multi-year monthly averages for each grid cell
    2. A climatological monthly average for each grid cell
    3. A climatological annual average for each grid cell

    If you provide multi-year observational data, OceanVal will calculate a multi-year observational average, which is compared with the model in a like-for-like manner.
    Only the years and months that both the model and the observations have are matched up, so observations that start or end part way through a year, or have months missing, are fine. The months left out are listed when the matchups finish. Annual averages are the mean of the monthly climatology, so a year with months missing does not skew them.

    If you provide single-year observational data with monthly resolution, OceanVal will generate a comparable climatological monthly average from the model simulation output for comparison.
    This will be based on the year range you have specified.

    If you have provided a single-year observational dataset with only one time step, OceanVal will assume this is a climatological annual average.
    A model climatological annual average will be generated from the simulation output for comparison.

    **The simulation output will always be regridded to the observational grid.**



Step 2: Matchup model output with observations
----------------------------------------------
Once you have registered your observational datasets, you can matchup the model simulation output with the observations using the `oceanval.matchup` function.

You will need to specify the following:

- `sim_dir`: The path to the directory containing the model simulation output files.
- `start`: The first year of the simulation to use for validation.
- `end`: The last year of the simulation to use for validation.
- `cores`: The number of CPU cores to use for parallel processing.
- `lon_lim`: The longitude limits for the validation region (e.g. [-180, 180]).
- `lat_lim`: The latitude limits for the validation region (e.g. [-90, 90]).

The following variable is required if you are carrying out vertical validation:

- `thickness`: Either "z_level" or a string specifying the name of the variable in the model output files that contains the cell thickness information. The name must be exactly the variable's name, e.g. "e3t": a variable that only has it in its name, such as O3_c_e3t, is not used. The thickness can have a time dimension or not (a static thickness such as e3t_0), and its vertical coordinate needs a `positive` attribute ("down" or "up"), except for NEMO and ROMS output. A thickness file must hold only the thickness variable, except NEMO's own (its output, or a `mesh_mask.nc` or `domain_cfg.nc`). For NEMO and ROMS output `thickness` can be left out: OceanVal finds NEMO's thickness, or works out ROMS's, and says what it uses. With "z_level", the model's levels must be depths (positive down); output on heights (positive up) needs the cell thickness instead. With "z_level" each level stands for the layer from halfway to the level above (the surface, for the first) to halfway to the level below (the last as thick as the gap above it), unless the file gives its levels' bounds; those layers weight the water-column mean and integral, and a depth mean such as COPEPOD's 0-200 m counts a layer the range cuts for the part inside it. In the ``oceanval`` window, ticking Vertical on a dataset with no thickness yet opens a pop-out asking for it, which fills in the Model data info box at the top of the page; cancelling leaves Vertical ticked, and the box can still be typed in. For NEMO and ROMS output the box is already filled in with what was found, for you to check.

The following optional parameters can also be specified:

- `n_dirs_down`: The number of directory levels to search down for model output files. This defaults to 2, assuming files are stored in for example a YYYY/MM/ structure.
- `overwrite`: Whether to make again any matchup this run makes that is in `out_dir` already. This defaults to True. False keeps and uses those already there, and a list overwrites only the ones it picks, each entry a variable, `"variable/source"` or, for one layer of a point matchup, `"variable/source/layer"` (`surface` or `all`, for all depths), e.g. `["temperature/COBE2"]` or `["nitrate/ICES/surface"]`. Matchups of variables or sources a run does not match up are left in `out_dir` either way: see "Matchups from earlier runs" below.
- `ask`: A boolean indicating whether to ask for confirmation before overwriting existing matchup files. This defaults to True.
- `cache`: A boolean indicating whether to cache intermediate results. This defaults to False.
- `exclude`: A list of strings that should not appear in any simulation files paths. Nothing is left out unless you say so: restart files, for example, are used unless `exclude` has `"restart"` in it. (The `oceanval` command's **Skip file names containing** box starts empty.)
- `skip_unfinished`: Whether to leave out files still being written by a simulation that is running, so a run can be validated while it is going. This defaults to True. Only the last file of each output stream (the files whose names differ only in their dates) is checked, so it is quick: it is left out if it changed in the last hour, or if it is a netCDF-4 file that has not been closed yet (its header says it ends somewhere other than where it does). The files used are those there when `matchup` starts, and any left out are named. Set False to read every file.
- `out_dir`: The path to the directory where matchup files should be saved. If not specified, matchup files will be saved in the execution directory.
- `point_time_res`: The time resolution for the point (in-situ) observation matchup. This defaults ["year", "month", "day"] for totally precise matchups. Set to ["month", "day"], if you want to compare climatological simulation output with observations. Without "year", observations from every year are used, not only those in the simulation's years; the model is still limited to its years.
- `n_check`: The number of files to check when identifying the file naming convention. OceanVal checks all files in a random subdirectory. Set n_check for a random subset in cases where all simulation files are in a single directory.
- `as_missing`: A float or list of floats providing a range , i.e [min, max], specifying values to be treated as missing in the model output.
- `live_validation`: Build an interim HTML validation report as the matchups are made, so that each one's results can be looked at as soon as it is made. See "Looking at the results while the matchups run" below.
- `time_shift`: The number of days to shift every model time by before matching up, e.g. -1 for output that dates each time mean at the end of the period it covers (as GETM does: January's mean at 00:00 on 1 February). By default OceanVal checks whether the model's times look like that and, if so, asks whether to shift them back a day. Set 0 to leave the times as they are without checking. See the Q&A.
- `data_store`: Whether to use your data store, the folder set in the oceanval window's Preferences where the built-in observational data downloaded (WOA23, OC-CCI, NSBC, COBE2, OISST, CoralTemp, OSTIA, NSIDC, GLODAP, Hansell, ICES and the World Ocean Database) is kept for later matchups. EN4's years are used from it, but are only kept when you add them in the window. Your own data is never kept in it. By default it is used if one is set; `False` leaves it out for this run.
- `domain_mask`: Match up only part of the domain: the path of a netCDF file with a single variable at a single time step, 1 in the cells wanted and 0 or missing elsewhere. It is checked before anything is done and copied, as 1 and missing, to `oceanval_matchups/domain_mask.nc`. Gridded matchups put the model's monthly means on the file's grid by nearest neighbour and keep only the cells of 1; point matchups keep only the locations in a cell of 1. Default `None`, the whole domain.

An example is shown below:

.. code:: ipython3

    oceanval.matchup(
        sim_dir="/path/to/simulation/output/",
        start=2000,
        end=2010,
        cores=4,
        lon_lim=[-80, 0],
        lat_lim=[20, 60],
        thickness="cell_thickness",
    )
.. admonition:: Requirements for simulation folder structure

    OceanVal requires that simulation output is either stored in a single directory
    or in subdirectories that follow something like YYYY/MM/ structure.
    If there are subdirectories, **they must** only contain integers.
    This is the typical way of storing simulation output for ocean models.
    If you have a different folder structure, you can just create symbolic links to the relevant files in a single directory.

    Directories should ideally only contain results from a single simulation.
    If you have multiple simulations in the same directory, you can use the `require` parameter
    to specify strings that must appear in the file paths of the simulation files you want to use.

**Note**: If you are validating a simulation with only monthly resolution, then you probably want to set the `point_time_res` parameter to `["year", "month"]` when matching up in-situ observations.
This will result in day of year being ignored when matching up observations with the simulation output. If you use the default for `point_time_res`, then very few matchups will be found, as the day of year in the observations will almost never match that in the simulation output.
`matchup` shows the time resolution of the files it uses for each variable (`monthly`, or `1d`, `5d` and so on), and if a point dataset is matched by day against output coarser than daily, it warns you and offers to change `point_time_res` for all such datasets or for each one before anything is matched up.

**Summing up simulation output, or a formula of it**

Sometimes observational data needs to be compared with the sum of multiple model variables.
You can do this by setting something like "var1+var2+var3" as the `model_variable` when registering the observational dataset.
In the `create_recipes` window you can add the variables with the **+** buttons in the pop-out under the model variable box instead of typing the sum (a **-** takes one out again); the variables selected are listed with their long names at the top of the pop-out. Wherever variables are searched (these pop-outs, Analyze, Compare simulations and the viewer) a ``*`` stands for any characters and a ``?`` for one, so ``P*_Chl`` finds ``P1_Chl`` and ``P2_Chl``.

The model variable can also be a formula of the simulation's variables, written as CDO's ``expr`` operator takes it, e.g. ``"P1_Chl+2*P2_Chl"``, ``"(N3_n+N4_n)/2"`` or ``"max(thetao,0)"``. This works everywhere a model variable is given: `add_point_comparison`, `add_gridded_comparison`, the recipes window, your own data, `analyze` and `compare_simulations`. OceanVal checks the formula before any work, and says what is wrong and where. It can use:

- ``+ - * /`` and ``^`` (powers), ``-x`` and ``!x``;
- the comparisons ``== != < > <= >= <=>`` and ``&& ||``, which give 1 or 0;
- ``c ? x : y`` (put brackets round a ``?:`` inside another, or given to a function);
- numbers, ``M_PI`` and ``M_E``;
- the functions ``abs floor ceil float int nint sqr sqrt exp ln log10 sin cos tan asin acos atan sinh cosh tanh asinh acosh atanh rad deg isMissval`` (one value) and ``mod min max pow hypot atan2`` (two).

Functions that work out a statistic over the grid or the levels, choose levels, or depend on the grid or the time step (``fldmean``, ``vertmean``, ``sellevel``, ``clat``, ``cyear``...) cannot be used: OceanVal takes the surface, the bottom or the water column itself. The formula is worked out at each time step, after each variable is taken to the surface or the bottom and its missing values are set, and a value missing in any of its variables is missing in the result. CDO gives a formula's result no units, so OceanVal takes them to be those of its first variable. The window's units step shows such a row in amber, for you to check. In the window, the line under a model variable box says what it is made of ("Sum of P1_Chl, P2_Chl" or "Expression based on P1_Chl, P2_Chl"). In a box that takes a formula, ``*`` and ``?`` are the formula's, not wildcards.

A variable whose name has a minus sign in it, such as ``siconc-t`` in some NEMO output, is given as it is named in your files: ``"siconc-t"``. If the output has a variable of that name, it is that variable, also inside a longer formula (``"siconc-t*100"``). If it does not, the minus sign is a subtraction (``"thetao-273.15"``). If it could be either, because the output has ``a-b``, ``a`` and ``b``, OceanVal stops and says so: write the name in double quotes, ``'"a-b"'``, for the variable, or ``"(a)-b"`` for the subtraction. ``siconc-t`` and ``siconc_t`` are always two different variables, and your files are never changed. A name with ``:``, ``@``, ``%`` or ``=`` in it, or a digit first, is read the same way. One with a space, a comma, a bracket, ``+``, ``*``, ``?`` or an accented letter cannot be used: rename the variable in your files.

.. admonition:: How does OceanVal handle in-situ data?

    OceanVal will handle in-situ observational data depending on which of the following are provided:

    - year
    - month
    - day
    - depth

    If depth is not provided, OceanVal will assume this represents a surface observational dataset.
    If you do provide depth, OceanVal will interpolate to all available depth-resolved data if you have specified `vertical=True` in `add_point_comparison`; otherwise, it will only use the top 5 m of data.
    Through the water column, an observation shallower than the centre of the model's top cell, such as one at 0 m, is compared with the top cell, and one deeper than the centre of the bottom cell is left out.
    By default it only looks at the surface.

    If you provide year, month and day, OceanVal will look for model output at the exact date of the observation.

    If you provide year and month, but not day, OceanVal will look for model output for the whole month of the observation, and use the monthly average from the simulation.

    If you only provide year, OceanVal will look for model output for the whole year of the observation, and use the annual average from the simulation.

    If you provide month (and optionally day), but not year, OceanVal will use the average for that month (or day) over the simulation years from `start` to `end`.

    If no time information is provided, OceanVal will use the average over the simulation years from `start` to `end` for comparison with the observation.

    In some cases, you may want to ignore the year information in the observational data, and compare observations with the simulation's average for their month and day instead.
    In this case, you can set the `point_time_res` parameter in the `oceanval.matchup` function to specify which time information to use when matching up in-situ observations with the simulation output.
    Set this to `["month", "day"]` to ignore year information when matching up observations with the simulation output.
    Only observations from the years between `start` and `end` are used.


.. admonition:: Which model grids can OceanVal read?

    OceanVal finds the longitude and latitude of each cell of the model from its netCDF files, whatever they are called: from the variable's ``coordinates`` attribute, the units (``degrees_east``, ``degrees_north``) or the ``standard_name``. The grid can be regular, curvilinear, rotated or on a map projection. For a rotated or projected grid, the file needs either the true longitude and latitude of each cell or a CF grid mapping, which they are then worked out from.

    If the file does not say where its cells are, or gives only nominal longitudes and latitudes (as MOM6's regional output does), OceanVal looks for them in a grid file beside it: ``ocean_static.nc``, ``mesh_mask.nc``, a bathymetry file or the like, in the same folder or a folder above it, up to the simulation's directory. The grid must be the same size as the output's and of the same point of the cells (a velocity is not put at the middle of its cells). OceanVal says which file it used, in the terminal, the app and the report. In the app, Analyze and Validate name the file on the page that lists the files found, before anything is worked out, and wait for you to tick that you approve it. OceanVal makes a matchup again if that grid changes. Matchups kept from earlier versions of OceanVal are made again, and you are told so, only if it now finds the cells in other places than it did then, as it can for MOM6 output, some rotated grids and grids with positions missing; all others are kept.

    OceanVal recognises ROMS (and CROCO) output, and says which variable its time is read from, usually ``ocean_time``, and the first date in it. In the app, Analyze and Validate show this on the page that lists the files found, and wait for you to tick that you approve it. Point matchups made from ROMS output whose time is called ``ocean_time`` by an earlier version of OceanVal paired each observation with the mean of all the days matched, so make them again. Output whose times have no dates, as CROCO's in plain seconds, cannot be matched with observations, and OceanVal says so: give its time variable units such as ``days since 2000-01-01``.

    If there is no such file, or there are several that do not agree, ``matchup`` makes no matchup of that variable and says why: OceanVal does not guess. ``analyze`` can still make maps and averages from nominal longitudes and latitudes, with a warning that they are only roughly placed.

    Gridded matchups are not available for models on an unstructured mesh, except FVCOM, for grids cut into tiles (such as ECCO's native grid), or with a single row or column of cells.


.. admonition:: Where does OceanVal save matchup files?

    By default, OceanVal will save matchup files in the directory where you run the `oceanval.matchup` function.
    You can find the files in oceanval_matchups/gridded or oceanval_matchups/point subdirectories.

    Gridded matchups will end with ".nc", while point matchups will end with ".csv".
    In each case, the model output will be named "model", while the observations will be named "observation".

Step 3: Calculate validation statistics and generate HTML summary
-----------------------------------------------------------------

Once you have matched up the model simulation output with the observations, you can calculate validation statistics and generate plots using the `oceanval.validate` function.

You can do this as follows:

.. code:: ipython3

    oceanval.validate()

This must be run in the same directory where the matchup files were created.

The following options are available:

- `variables`: The matchups to validate, if not all of them: each entry a variable, for all its sources, `"variable/source"`, for one, or `"variable/source/layer"`, for one layer of a point matchup, e.g. `["temperature", "nitrate/WOA23", "nitrate/ICES/surface"]`. See below. If not specified, every matchup is validated.
- `previous`: Whether to validate the matchups an earlier `matchup` run left in the directory, as well as those the last run made: `True` (the default), `False`, or a list of those to validate, as `variables` takes them. See below.
- `lon_lim`: The longitude limits for the validation region (e.g. [-180, 180]).
- `lat_lim`: The latitude limits for the validation region (e.g. [-90, 90]).
- `subregions`: The sub-regions used for the regional summaries: `"global"` (ocean basins), `"nwes"` (Northwest European Shelf), `"latbands"` (latitude bands), `"cmems"` (the sub-regions of the Copernicus Marine global biogeochemistry quality documents), `"biomes"` (the mean ocean biomes of Fay and McKinley, 2014), or a path to your own regions netCDF (`.nc`) file. `region` is its old name, and is deprecated.
- `concise`: Whether to build the concise report, which leaves out the gridded matchups' monthly maps and the point matchups' map of locations, and shows one scatter plot of model against observations rather than one for each month. This defaults to True. False builds the detailed report, with every figure and analysis. It also leaves out the figures added since OceanVal's first release (the density scatter, zonal means, Hovmöller plots, regional, depth and transect figures and the total over the area matched), which only the detailed report (`concise=False`) has.
- `omit`: Figures and analyses to leave out of the report, by id, on top of what `concise` leaves out. A list leaves them out of every page they are on, e.g. `["monthly_maps", "regression_table", "taylor"]`. A dict leaves them out of some pages: each key is a matchup, as for `variables`, or `"summary"` for the summary page, e.g. `{"temperature/COBE2": ["bias_map"], "summary": ["taylor"]}`. The ids are, on a gridded matchup's page `clim_map`, `bias_map`, `density_scatter`, `seasonal_cor_map`, `monthly_maps`, `peak_month`, `spatial_cor_table`, `zonal_lines`, `hovmoller_clim`, `hovmoller_years`, `global_series`, `regional_map`, `regional_cycle`, `regional_table`, `zonal_sections`, `depth_level_table`, `mean_profiles`, `depth_maps`, `transect_map`, `transect_surface` and `transect_section`; on a point matchup's page `locations_map`, `mean_map`, `point_bias_map`, `scatter`, `stats_table`, `regression_table`, `depth_locations_map`, `depth_table` and `point_profiles`; on a stratification matchup's page `strat_locations_map`, `strat_seasonal`, `strat_maps`, `strat_scatter` and `strat_table`; on a dissolved iron matchup's page `iron_sampling`, `iron_profiles` and `iron_layer_maps`, beside the point page's; and on the summary page `taylor`, `bias_table`, `spatial_table`, `temporal_maps`, `temporal_table`, `global_totals` and `depth_performance`. What other pages read is still calculated, so the summary is not changed by what a matchup's page leaves out. If not specified, nothing else is left out. In the OceanVal window, the figures still in development are shown on amber tiles.
- `transect`: The transects to validate the gridded matchups along: named sections (`"equator"`, `"pacific_155w"`, `"atlantic_25w"`), dicts of a start and end, each `[lon, lat]`, e.g. `{"start": [-30, 0], "end": [-30, 65]}`, or a list of these. By default the Equator and 155°W, on global matchups through the water column; `False` for none. See below.
- `depth_bins`: The depth ranges, in metres, that point matchups made through the water column (`vertical=True`) are summarised in, as a list of `[min, max]` pairs. See below.
- `map_depths`: The depths, in metres, that gridded matchups made through the water column (`vertical=True`) are mapped at, e.g. `[200, 1000]` for every variable, or a dict of them by variable, e.g. `{"oxygen": [200, 1000], "nitrate": []}` (an empty list maps none of that variable, and a variable it does not name has its defaults). Default `None`: oxygen at 200 m and 500 m, and every other variable at 500 m. `False` maps none. See below.
- `figure_code`: `True` to give each figure in the report a **Copy code to reproduce figure** button at its top right. The data each figure is drawn from is saved in `oceanval_results/figure_data`, a folder for each page (tables as `.csv`, maps as `.nc`), and the button copies Python code that reads it from there and draws the figure again, so you can change it and run it in the conda environment OceanVal ran in. Default `False`. The `oceanval` command asks for it on the report options page.

This will then generate and open an html page that can be viewed in a web browser.

**The statistics in the report**

The report's statistics follow the global ocean biogeochemistry literature and the Copernicus Marine (CMEMS) quality documents:

- The statistics of gridded data are weighted by the area of the grid cells, and use only the cells with both model and observational data.
- Chlorophyll and kd490 are roughly log-normal, so each table that gives their statistics also gives them on log10 values, leaving out cells where either value is not positive.
- The summary's spatial performance table gives the normalised standard deviation (the model's spatial standard deviation over the observations') and the centred RMSD (the RMSD once each mean is removed) beside the correlation and RMSD: a variable's place on the Taylor diagram as numbers. The summary also draws the sea surface's Taylor diagram in the same way as the comparison's: each variable has a number, in its marker and in a table beside the diagram, and a hollow marker is beyond the diagram's edge and drawn on it.
- Each region gets the observed and modelled mean and standard deviation, the bias and the RMSD, over every cell and month, as in the CMEMS estimated accuracy numbers.
- A gridded matchup through the water column gets a table of the statistics at up to ten depth levels of the observations, from the surface to the deepest: the levels nearest 0, 10, 25, 50, 100, 200, 500, 1000 and 2000 m, and the deepest (`depth_level_table`). Its levels are also put in the depth ranges of `depth_bins`, each weighted by the thickness of the layer it stands for, so the summary's tables across depths have the point and gridded matchups side by side.

**Report view and Gallery view**

Each page of the HTML report has two buttons at the top of its sidebar. **Report view** shows the page as it is. **Gallery view** shows a tile for each figure and table, with a small picture of it and a short description of what it shows; where a section has several figures and tables, its question (for example “How well does the model reproduce vertical profiles of nitrate concentration?”) comes once before them and their tiles share a colour. Clicking a tile opens the figure or table with its caption, and a tall figure or wide table scrolls within it. The arrows either side of it (or the ← and → keys) go to the previous or next figure or table on the page, in the order of the tiles; at the first and the last, the arrow that would go further is greyed out, and “7 of 15” beside the close button says where you are. A page opens in Gallery view (a page with no figures or tables opens in Report view); the view chosen is kept from page to page.

The reports of ``oceanval.analyze`` and ``oceanval.compare_simulations`` have the same two views. Their gallery is grouped by the analyses you picked: each one (for example Map climatologies, Map phenologies, Long-term time series or Seasonal cycles) is a coloured group named as the OceanVal app names it, even when it has only one figure, and each tile's short description says which layer or transect it shows (for example “Surface: annual mean”).

**Map of point matchups**

An interactive map of the point matchups, where a click plots what was matched up at a location, is in the OceanVal app: choose **View simulation output** and then **Existing validation** (see *Viewing an existing validation* below).

**The figures from global studies**

A gridded matchup's page also has the figures that global ocean biogeochemistry papers use to judge a model. Each can be left out by its id (`omit`), and each uses only the grid cells and months with both model and observational data. Chlorophyll and kd490 are shown as log10 values.

- Density scatter plot of model vs. observations (`density_scatter`): every matched cell and month beside each cell's annual means, modelled against observed, as the number of values in each bin, with the 1:1 line, the least-squares line, and the area-weighted r, bias and RMSD; and, with all 12 months, a second figure with a panel for each month.
- Month of the peak map (`peak_month`): with 12 months, maps of the month of the climatological maximum in the model and the observations, and how many months apart they are. Dissolved oxygen is timed by its annual low (the minimum) instead, as warming drives it out of the surface water. Cells whose observed seasonal cycle is too weak to time (its range less than a quarter of its mean) are left out.
- Zonal means of annual means of model vs. observations (`zonal_lines`): the annual mean averaged over longitude, against latitude, with the observations' interquartile range across longitude.
- Zonal means of monthly model vs. observations heatmaps, and across all timesteps (`hovmoller_clim`, `hovmoller_years`): the zonal mean in each month of the climatology, and, for a matchup of more than 12 months, in every month matched up. In the OceanVal window, its tile is offered only for a matchup whose years cover more than one year.
- Mean vertical profiles (`mean_profiles`, and `point_profiles` on a point page): the area-weighted mean of each depth level, for the domain and each region; on a point page, the mean in each depth range.
- Maps at depth (`depth_maps`): maps of the annual mean and its bias at the depths of `map_depths`, each interpolated linearly to the depth from the observations' depth levels (a depth above the shallowest level or below the deepest is left out)::

    oceanval.validate(map_depths=[200, 1000])
    oceanval.validate(map_depths={"oxygen": [200, 1000], "temperature": []})

**Totals over the area matched up**

A gridded matchup of a flux, such as the air-sea CO2 flux, is summed over the area of the grid cells with both model and observational data in each month, and drawn for the model and the observations (`global_series`). A gridded matchup of a concentration made through the water column is summed over the volume of those cells, as an inventory. The summary page has a table of every total (`global_totals`), the model's and the observations'. A matchup covers only the cells with observations, so its total is the total over that area, not a global one, and the area or volume it covers is given.

A total needs the area of each cell. OceanVal uses the areas or corners in the files and, if there are none, works the areas out from ROMS's own cell sizes (`pm` and `pn`) or the positions of the cells' centres. If neither can be done, as for an unstructured mesh with no cell corners, there is no total, and the report says why. Earlier versions guessed the areas in both cases, so totals of output with no cell areas or corners in its files (most raw NEMO and ROMS output) were wrong, often by many times: make those reports again.

The built-in regions are `"global"` (ocean basins), `"nwes"` (the Northwest European Shelf), `"latbands"` (the North Atlantic and North Pacific north of 20°N, the tropics, the southern subtropics and the Southern Ocean, as in Tjiputra et al., 2020), `"cmems"` (the sub-regions of the map of the CMEMS quality document GLO-QUID-001-028, which gives no coordinates, so they are approximations) and `"biomes"` (the 17 mean biomes of Fay and McKinley, 2014, https://doi.org/10.5194/essd-6-273-2014, CC BY 4.0).

**Validating along a transect**

To see how well the model reproduces the observations along a line, give `validate` a transect. It must run north-south, with the same longitude at both ends, or east-west, with the same latitude at both ends:

.. code:: ipython3

    oceanval.validate(transect={"start": [-30, 0], "end": [-30, 65]})

Each gridded matchup's page then has a section with a map of the transect over the land (in the OceanVal window, the "Transect maps" tile); the monthly climatology of the surface model and observations along it, and their difference, by latitude (or longitude) and month (the "Monthly surface climatologies on transects" tile); and, if the matchup was made through the water column (`vertical=True`), a section of the annual mean, with depth down and latitude (or longitude) across (in the OceanVal window, the "Vertical profile along transects" tile). The matchup's depths can be unevenly spaced, so they are first interpolated onto 30 evenly spaced depths between the shallowest and the deepest. The values are extracted with nctoolkit's `to_transect`, so this needs nctoolkit 1.3.6 or later. The `oceanval` command asks for the transect on its last page, and does not let you carry on until it is a straight north-south or east-west line.

Three named sections can be given instead of a line, or with lines of your own in a list: `"equator"` (the Equator, all the way round, with the Pacific in the middle), `"pacific_155w"` (155°W in the Pacific, from 78°S to 60°N) and `"atlantic_25w"` (25°W in the Atlantic, from 75°S to 65°N). The Equator and 155°W are the sections the Copernicus Marine global biogeochemistry quality documents show for every nutrient and oxygen; they name them but give no ends, so each runs as far as its ocean goes. Oxygen's sections have the 20 and 60 mmol m-3 contours, the edges of hypoxia and of the oxygen minimum zones.

.. code:: ipython3

    oceanval.validate(transect=["equator", "atlantic_25w", {"start": [-30, 0], "end": [-30, 65]}])

By default (`transect=None`) the page of each global dataset matched up through the water column has the Equator and 155°W; a regional model gets none. `transect=False` draws none. The `oceanval` command does not ask for the named sections: it gives `validate()` only a line of your own, so a global dataset through the water column gets the default ones.

**Choosing the depth bins**

Point matchups made through the water column (`vertical=True`) are summarised by depth, on each point dataset's page and in the summary. By default the depth ranges are 0-10, 10-30, 30-60, 60-100, 100-150, 150-300, 300-600, 600-1000 and >1000 m. Give `validate` your own as a list of `[min, max]` pairs, in metres:

.. code:: ipython3

    oceanval.validate(depth_bins=[[0, 20], [20, 200], [200, None]])

A depth is in a bin if it is deeper than its min and no deeper than its max (the shallowest bin also takes its min). The deepest bin can have a max of `None`, for everything below its min. Bins can leave gaps, and observations in a gap are left out, but they cannot overlap. The same bins are used for every point dataset and in the summary. The `oceanval` command asks for them on its last page when a point dataset is matched up with Vertical ticked, starting from the defaults: each bin can be changed or removed, and **Add a bin** adds another.

**Validating some of the matchups**

By default the report validates every matchup in `oceanval_matchups`. To validate only some, give `validate` their variables, each one for all its sources, or `"variable/source"` for one source:

.. code:: ipython3

    oceanval.validate(variables=["temperature", "nitrate/WOA23"])

A point dataset matched up at the surface and again through the water column (by different runs) has a matchup for each layer. `"variable/source"` picks both; add the layer, `surface` or `all`, to pick one:

.. code:: ipython3

    oceanval.validate(variables=["nitrate/ICES/surface"])

The names are those of the matchups (the folders and files in `oceanval_matchups`), and are not case sensitive. Each entry must match at least one matchup, or `validate` says which matchups there are. The summary covers only the matchups validated, and the others stay in `oceanval_matchups` for a later report. The `oceanval` command lists them all, ticked, for you to untick any to leave out.

**Matchups from earlier runs**

`matchup` never removes matchups from `out_dir`: a run that matches up other variables or sources leaves the earlier run's matchups there, and by default `validate` validates them too. `matchup` records which matchups each run made (or kept, with `overwrite=False`), so `previous=False` validates only those of the last run, and a list adds the earlier matchups it picks:

.. code:: ipython3

    oceanval.validate(previous=False)
    oceanval.validate(previous=["chlorophyll/OCCCI"])

`variables` then picks among the matchups validated. In the `oceanval` command, the report's options are followed by **Do you need to customize the validation output?** Between the report's options and that question, pages of their own are shown when they apply, in this order: **Which depth bins do you want for vertical validation?**, for point data matched through the water column; **Do you want to compare the model with gridded datasets at fixed depths?**, for gridded data matched through the water column, a row for each variable with its depths (each typed in and added with Enter, and removed with its **×**; a row left empty maps nothing of that variable, and **Remove all depths** maps none), which is `validate`'s `map_depths`; and **Do you want to compare the model with gridded datasets along transects?**, for gridded data, where a global model is offered the Equator, 155°W in the Pacific and 25°W in the Atlantic, each a tick beside its map (the first two ticked for data through the water column), and **Add your own transect** adds as many lines of your own as you want, each running north–south or east–west, with **Map it** showing them on a map. **None selected** beside **Continue** says that nothing will be drawn. If you answer No, a detailed report with every figure and analysis is built. If you answer Yes, you are asked whether to customize it variable by variable, and then shown each figure and analysis as a box, numbered in the order of the report, with an **×** at its top right: clicking it leaves that figure out of the report and greys the box out (**+** keeps it again). The picture button at a box's bottom right shows an example of the figure or table, drawn there and then from made-up data. Beside **Which regional summaries do you want?**, **Map it** shows each region of the set chosen on a map of its own. Only the figures and options that apply are shown: OceanVal knows what each of its own variables and datasets can show, so, for example, the total over the area matched is offered for the air-sea CO2 flux only (and for your own data only if its units are a flux per area), the seasonal figures are not offered for GLODAP, which is one annual climatology, and the options for the water column are not offered for surface data. Your own data is offered everything its type allows. Without variable by variable, one page of boxes applies to every dataset; with it, there is a page for each variable and dataset you ticked, then one for the summary. The interim report only ever has the matchups of the run building it. The `oceanval` command asks where the output is saved once you have chosen what to match up, checked the units and confirmed the files found, just before the report's options. These start with a page of the two questions that must be answered: **How many cores do you want to use?** (matchup's), and whether the report should contain code to reproduce its figures. **Continue** then leads to the rest: what to treat as missing values and the spatial subset (both matchup's too; for **Match up only**, they and the cores are asked with the output directory), the datasets, the regional summaries, the other options and the domain mask. What to match up is chosen before, on two pages: **Gridded data selection**, where each gridded dataset ticked needs its years, filled in for the climatologies from **What simulation years do you want to use for climatologies?**, and an **i** beside each of OceanVal's sources gives the years it covers and a link to its page; then **Point data selection**, where **What years do you want to validate?** and **Match point observations by** are filled in for each point dataset, which can be changed for one dataset, and a last column lists the gridded datasets chosen. Nothing is written in the output directory before then. When the output directory has matchups already, it lists them, by variable, source and whether they are point or gridded, and asks **What do you want to do with existing matchups?** Each has two options to tick, one of them, depending on what you chose to match up: **Replace**, for one this run matches up, makes it again, and is chosen to start with; **Use** keeps it as it is, without making it again, and validates it (it starts chosen for one this run does not match up); **Ignore**, for one this run does not match up, leaves it out of the report. With no report to build, only those this run matches up are listed. Ticking an option at the top of its column chooses it for every row that has it. Nothing is removed from the directory. Either way, you must tick to confirm what is done with them before carrying on.

**Looking at the results while the matchups run**

Matching up a long simulation can take hours. `oceanval.matchup` can build an interim validation report as it goes, so that you can look at each matchup's results as soon as it is made:

.. code:: ipython3

    oceanval.matchup(
        sim_dir="/path/to/simulation/output/",
        start=2000,
        end=2010,
        live_validation={"lon_lim": [-20, 10], "lat_lim": [40, 65]},
    )
    oceanval.validate(lon_lim=[-20, 10], lat_lim=[40, 65], pdf=True)

Each matchup's page is added to the interim report as soon as the matchup is made, and the summary is run again each time. `live_validation` takes `True`, for `validate`'s defaults, or a dict of `validate`'s report options: `out_dir`, `lon_lim`, `lat_lim`, `subregions`, `fixed_scale`, `concise`, `transect`, `depth_bins`, `map_depths`, `omit` and `variables` (the matchups it leaves out are still made, but have no page). The interim report is HTML only, so PDF, Word and zip versions are left to `validate`. It is built in `oceanval_interim_report`, in `out_dir`: open `oceanval_interim_report/oceanval_report/_build/html/notebooks/summary.html`, and reload it to see the latest. Each page says how many of the matchups it has. `matchup` waits for the interim report to be finished before it returns, and the full report is then built by `validate`, as usual. The `oceanval` command does all of this for you.

Using built-in observation recipes
----------------------------------

To make it easier to register standard observational datasets, OceanVal also supports built-in recipe definitions. These are especially useful when you want to use a standard climatology such as WOA23 or GLODAP without manually specifying all the metadata.

For example, to register a WOA23 temperature climatology recipe:

.. code:: ipython3

    oceanval.add_gridded_comparison(
        name="temperature",
        source="WOA23",
        model_variable="temp",
        recipe={"temperature": "woa23"},
        start=2005,
        end=2014,
        climatology=True,
    )

This uses the built-in metadata and file locations for the WOA23 temperature climatology. The `recipe` parameter can also be used with other supported variables, including salinity, oxygen, nitrate, phosphate, silicate, chlorophyll and pH.

The underlying recipe helper can also be used directly:

.. code:: ipython3

    recipe = oceanval.parsers.find_recipe({"temperature": "woa23"}, start=2005, end=2014)
    print(recipe["source"], recipe["obs_variable"])

Comparing validation outputs from multiple simulations
------------------------------------------------------

Once you have generated validation reports for different simulations, you can compare them using the `oceanval.compare` function. This creates a comparison report that summarises the differences between the simulations.

.. code:: ipython3

    oceanval.compare(
        model_dict={
            "model_a": "/path/to/model_a",
            "model_b": "/path/to/model_b",
        },
        view=True,
        ask=True,
    )

The spatial page compares the simulations' annual means at the sea surface, on the grid cells every simulation has: a Taylor diagram of every simulation (a colour each) and variable (a number each); a skill heat map, simulations against variables, of the absolute bias and the centred RMSD, each divided by the observations' standard deviation, and the correlation, each cell shaded by the simulation's rank for the variable (the numbers are also written to `compare_skill.csv`); and the zonal means of each variable, one line per simulation. Every statistic is weighted by the area of the grid cells, and chlorophyll and kd490 are on log10 values. The best value in each row of the comparison's tables is in bold.

The `model_dict` should map a short name for each model to the directory containing that model's validation output. The HTML comparison report is written to `oceanval_comparison/compare/_build/html/index.html`.

`figure_code=True` gives each figure of the comparison a **Copy code to reproduce figure** button, as in `validate`; the data is saved in `oceanval_comparison/figure_data`.

Viewing a simulation's output
-----------------------------

The **Simulation bank** (the first tile of Tools & info) keeps simulations by name and directory. On Compare simulations' first step, *Add to bank* beside a row's Name and Directory boxes keeps that pair; in Analyze one simulation, give the simulation a name in the box below the directory and use *Add to bank*. You can also use *Add to the bank*, below the simulations on the Simulation bank page at the left, which asks for a name and a directory (with *Browse…*) and will not accept a directory that is not there. A name already in the bank, or a directory already in it under another name, is refused with the reason. The arrow in the Name box then lists the bank, and picking one fills in the name and directory. The Simulation bank page lists everything kept and removes any you no longer want (only the name, directory and info are forgotten, never the files). Its **Number of files**, **Number of variables**, **Years** and **Size of simulation** columns start empty: *Add simulation info* opens a pop-out asking how many directories down the files are, with the usual options to skip file names or only include those containing given words (each is a list: type a word, press Enter, and × beside a word removes it). Once you have given those it shows how many files it found, and lets you look at the files in a random subdirectory; *Extract simulation info* then reads the number of files, the number of variables (those of the first file of each type of file, as Analyze lists them, each counted once), the years from the files' times and their total size, and keeps them with the simulation. If you made a mistake, *Regenerate*, at the right of the row, opens the same pop-out with what you used and extracts the info again. The bank is stored in ``~/.oceanvalcache``.

In the OceanVal app, the **View simulation output** box on the first page (the first of six tiles) asks what to view: **netCDF files** or an **Existing validation** (see *Viewing an existing validation* below). **netCDF files** maps what a simulation's netCDF files hold, with no Python, and plots any location you click on the map. Only what is on show is ever read (for a map, one time step at one depth of one file; for a location, its grid cell alone), so output of many GB stays quick to look at.

You can look at up to four simulations or observational datasets side by side, each in a panel of its own. Every panel opens with two buttons: **netCDF files** for a simulation, and **Observational datastore** for the gridded observations OceanVal has kept in your data store. The **×** at the top right of a panel closes what is in it: the first panel then has its two buttons again, and the others are removed.

**netCDF files** opens a **Provide simulation info** box in the panel, which stays until a simulation is given (**Back** in it returns to the two buttons). It asks for the same things as Analyze and Validate: the directory, how many directories down the files are (filled in, in bold, when OceanVal recognises the folders: `YYYY/MM/**.nc` is 2, `MM/*.nc` is 1, files with no subdirectories 0), the file filters (**Skip file names containing**, which starts with ``restart`` and ``spinup`` in its list, and **Only include file names containing**, which starts with no terms; type a word and press Enter to add it, and × beside a word removes it), and the arrow in the directory box listing the simulations used before, which a simulation viewed is added to. The simulation's missing value is set in the viewer's **Map options** box, not here: OceanVal looks for it in the files and fills it in for you to check, and you can change it there (see below).

**Apply** reads the variables of the first file of each file type (files whose names differ only in their dates) and shows the panel straight away. The times of the files are read in the background, in a process of its own using half of the machine's cores, and kept in `~/.oceanvaltimes` (or the file `$OCEANVALTIMES` names), so a simulation opened again reads only its new or changed files. Until they are in, the first time of any variable can be mapped, but the years and the time cannot be chosen.

**Observational datastore** shows a dataset of your data store in the panel, as *Viewing the observational datastore* below does for one on its own page. The **Variable**, **Dataset** and, for World Ocean Atlas 2023 temperature and salinity, **Decade** lists are at the top of its column, with what is in the data store first; the first dataset held is mapped straight away, and the lists can be changed at any time. Below them is how much of the dataset is held, and **Expand**, which fetches the rest of it, or a part, in the background; the map has the new data once it ends. The rest of the panel is as it is for a simulation. Values are in the dataset's own units, unless you change them (see below). If no data store is set, the panel says where to set one. Point observations (csv files) are not shown here.

Every form of time the CF conventions allow is read, in any calendar. Months and years are those of the calendar, as in CDO: the monthly World Ocean Atlas files, whose times are ``months since 1965-01-01``, are at the middle of each month. Output with no dates can be looked at too, each step being called by what the file says of it (a month, a season, the start of a forecast and how far ahead it is) or else by its number or its file, and there is then no **Select years**.

In the viewer, search the variables by name, description or units (``*`` and ``?`` are wildcards, as above), click one to map it (choosing the file type if it is in more than one), or add several with their **+** buttons to map their **sum** (they must be in the same file type with the same dimensions; your missing values are applied to each first). A variable that cannot be added to the sum has only its **+** greyed out; its name is still clickable, and chooses it alone. Above the light teal box are the units, with a **Change units** button (see below). In the box, **Selection and animation** moves through the times with the slider or arrow keys, and **Play** (beside **Speed**) plays it as an animation; under it are **Select depth** (when there is more than one depth) and **Select years**, which takes the **First year** and **Last year** (typed, or chosen from the years of the output) (Slow, Normal or Fast, on one colour scale for the run, that of the area shown, keeping your zoom), and, in the **Map options** box, the **Colours**, the **Scale** (**Automatic**, the default, which runs from the least to the greatest value in the area on the screen and so changes as you zoom or move the map, or **Fixed**, which shows Minimum and Maximum boxes for the limits; switching to Automatic keeps what you typed, and Fixed brings it back), a logarithmic scale, **Coastlines** (ticked by default), and at the bottom **Set to missing value** (From and To: the numbers in the files that mean there is no data, such as 0 or -999, one number or a range with both ends included; OceanVal fills in the value it finds, to check; changing it draws the map again, and clearing both boxes uses none). Maps are drawn as ncplot draws them: an image for a regular longitude/latitude grid, or one whose rows or columns are unevenly spaced (a Mercator grid), the grid's own indices where the longitudes and latitudes cannot place every cell, and a colour scale symmetric about 0 (`RdBu_r`) when the values span 0 (unless one side reaches less than a hundredth as far from 0 as the other, as a few cells of rounding do). No map has lines between its cells, or any smoothing. A grid with two-dimensional longitudes and latitudes, as NEMO's, is an image too: where the cells are on a regular longitude/latitude grid (as AMM7's), one of the cells themselves. Other curvilinear grids (rotated ones, and tripolar ocean grids, as most CMIP6 ocean models' native grids are) and unstructured ones (cells along one dimension, as ICON's, FESOM's and MPAS-Ocean's), and grids in tiles (as ECCO's), all of whose tiles are on one map, are drawn on a regular longitude/latitude grid instead, each point taking the value of the cell it is in, so they keep their coastlines. A mesh described by the UGRID conventions (Delft3D-FM's, SCHISM's) is drawn as its own cells: values on cells fill them, and values on nodes are shaded across each triangle. Places in metres are turned into longitudes and latitudes by the map projection the file gives; if it gives none, the map is in metres, without a coastline, and cannot be compared with another simulation's. If the output does not say where its cells are, OceanVal looks for a grid of the same shape in the other files, and in those beside it named as a grid's are (``mesh_mask.nc``, ``ocean_static.nc``, ``grid.nc``); it does the same where the output has only the nominal longitudes and latitudes of its rows and columns, as MOM6's has, which can be degrees from the cells (without a grid file there, a message says so). The rows and columns of a rotated or projected grid are turned into longitudes and latitudes by its grid mapping, if the file does not have them. Values of 1e29 or more are taken as missing, as only a model's fill value is so large. A map keeps the area's true proportions (east-west and north-south distances on one scale, as large as fits, filling the width or the height of the space); one drawn by the grid's indices fills the space. The axes are clean: no labels, numbers or ticks, and nothing beside the colour bar (the units are on the page). Raw FVCOM output is drawn in pyfvcom2's way, on its mesh's nodes or elements, with its sigma layers as the depths. **Open in another tab**, beside a simulation's name, opens it alone in a new browser tab (handy on a second screen). The two tabs mirror each other: what you choose in either (variables, years, time, depth, colours) appears in the other, and Play and Pause go to both; each keeps its own zoom, and the new tab says so if the simulation is closed in the first. **Back** returns to the first page with everything you had typed as you left it.

**Change units** opens a pop-out to show a variable in other units. Type them in **Units** (``mg m-3``, say) and OceanVal works out what to multiply by and add, as it does when validating, with its numbers in bold red and a note of anything it assumes, such as the density of sea water. Either number can be changed. If OceanVal cannot tell how to convert, the two boxes are outlined in red for you to fill in, and a line beside the units says so. **Use the file's units** goes back to what the files have. The map, its colour scale, the values under the pointer and the plots of a location are all in the units chosen.

With two or more maps open, of simulations or observations, tick **Move the maps together** above them to compare them. You are then asked **Are the variables the same?**, in a bold red box until you answer.

If they are, one column of controls steers every map: the variable, time, depth, years, colours and place are the same on all of them, on one colour scale: that of the values all the maps show in the area on the screen, unless you fix it. A cross shows the place under the pointer on the other maps, and the value each has there is written above them. There are three views:

* **Side by side**: a map for each simulation or dataset.
* **Difference**: two of the maps, and one minus the other. Its colours go to the largest difference in the area on the screen, or to the one typed in the box above it.
* **Swipe**: one map on top of the other, with a bar to drag (or move with the arrow keys) to uncover it.

A line above the maps says how they were made. Side by side and in a swipe, each map is on its own grid and nothing is regridded. For a difference between two grids, it says which was regridded, to which grid, and by what method.

If the variables are not the same (nitrate beside temperature, say), the maps still move together in place, time and depth, but each keeps its own variable, units and colour scale, which its heading and colour bar give. There is no difference or swipe, as there is nothing to subtract. The shared column has the variables, units and colours of the map chosen in **Variables of**, and a click on any map has a small plot for each of them (see below). You can change your answer at any time.

A dataset of the data store is taken to be of the variable the simulation shows, as you have said the variables are the same, so you are not asked which goes with which; if you then choose another dataset or another variable, you are asked again. The simulation has the shared controls, and the observations are converted to its units. A climatology's months are matched with the months of every year of the simulation.

The heading of each map gives the variable, time and depth it is of. **Variables of**, the drop-down at the top of the shared column, says which simulation the variables under it belong to, and switches to those of another. Switching only changes the list: choosing a variable from it then maps that variable for every simulation.

With three or four simulations, two drop-downs choose which are compared in the last two. Monthly output is matched by month, daily by day and annual by year, whatever the calendar or the day it is stamped with, and a simulation with no output for a time says so. The nearest depth is shown, with nothing interpolated vertically. Levels at no one depth (FVCOM's layers, ROMS's levels) are matched by their number from the surface, between runs with as many; beside output on depths, only the surface is. Other units are converted to those of the simulation whose controls are shared; **Change units** then has a row for each map, to check how each was converted or to have all of them in other units. A variable with another name in one of the simulations is asked for, in a drop-down with a bold red box, and that simulation's map waits until you say which it is (you can also choose it from that simulation's own list). The two are then known to go together, whichever list you choose from. The file type is asked for in the same way, if it cannot be told. Each simulation keeps its own missing value. Where the grids differ the finer is regridded to the coarser for their difference, bilinearly (by the nearest cell if its cells are not in rows and columns), and FVCOM output is put on the other's grid by its nearest node. There is no difference between output of different time resolutions (unless a single year is matched by month, see below), units that cannot be converted, grids with no longitudes and latitudes, or two different FVCOM meshes. Untick the box to give each simulation its own controls again.

A simulation with a single year, or a climatology with months and no years, can be compared with one of many years. If no year is in both, they are matched by month (by day of the year if both are daily): at March 2003 the single year's map is of its own March. The simulation with several years takes over the shared controls, so the times are all of its years, and a line above the maps and under each plot says what is matched. If any year is in both, that year is compared as usual. Months with no year are recognised by a time axis called ``month``, or one counted in months from 1 to 12.

While the maps move together, a click on any of them, the difference included, plots every simulation whose map is shown, each in a colour of its own that a legend names (see below for the plots themselves):

* **Time series**, **Seasonal cycle**, **Depth profile** and **Mean depth profile** have a line for each simulation, at its own times and its own depths.
* **Time series at several depths** has a panel for each depth, with a line for each simulation in it.
* **Month by year** and **Depth and time** have a panel for each simulation on one colour scale and, for two simulations, one of the first minus the second. Zooming one panel zooms the others.

At the top of the pop-out, **One plot** and **Panels** switch the plots with lines between every simulation on one plot and a small plot for each of them, on the same axes so that they can be compared. (Of several depths, each simulation's panel then has a line for each depth.) If the variables are not the same there are only panels, each with its own units and scale.

Each simulation is read at its own grid cell there, with nothing regridded. The seasonal cycle and the mean depth profile are averaged over the years the simulations share, which are given under the plot; if they share none, each is averaged over its own. A simulation matched by month is repeated in every year of the others in the plots over time; its seasonal cycle is beside the average of theirs, and the mean depth profile is over the months that all have. The **Depth** drop-down has the depths of the simulation whose controls are shared, and each other one is shown at its nearest depth, which the legend gives if it is another. The difference in **Depth and time** is taken at the times both have, at the depths of the simulation with fewer, to which the other is interpolated. A simulation that is on land there, not as deep, or without output at the time of a depth profile is left out of the plot, and a note says so.

**Click the map** to plot what is at that location, in a pop-out. The grid cell under the pointer is read from the files as it is, with nothing regridded and nothing taken from the cells beside it, and it is ringed on the map while the pop-out is open. The pop-out offers the plots the output has the data for:

* **Time series**: every value through time at one depth.
* **Seasonal cycle**: the average of each month at that depth, with the range of the years shaded.
* **Month by year**: a heatmap of every month of every year at that depth.
* **Depth profile**: the value at each depth at one time.
* **Mean depth profile**: the average at each depth, with the lowest and highest shaded.
* **Time series at several depths**: the surface to start with, and up to eight depths, which you add and remove with the **+** and **-** buttons beside the plot.
* **Depth and time**: a heatmap of every depth through time.

Where there are several depths **Time series** is called **Time series at selected depth**, and where there are several times **Depth profile** is called **Depth profile at selected time**.

The depths of a location's plots are in metres wherever they can be: depths in centimetres, as CESM's are, are converted.

For raw FVCOM output the depths are in metres below the sea surface: the middle of each sigma layer, worked out from the depth of the water there (``h`` + ``zeta``). A depth profile has the depths at its own time, so they rise and fall with the tide, and a plot of many times has each layer's average depth. The map's own depths stay numbered, as a layer is at a different depth in each place.

For ROMS and CROCO output the depths are also in metres below the sea surface: the middle of each cell, worked out with ROMS's own equations from the s levels, the depth of the sea bed (``h``) and the sea surface height (``zeta``), as it is for matchups. The depths are those of each plot's own times, as for FVCOM, and a velocity, which is between two cells, is at the mean of their depths. OceanVal needs ``Cs_w`` (or ``Cs_r``), ``hc``, which of the two equations was used (``Vtransform``, or the name the file gives its levels) and ``h``, in the output, another file type of the run or, for ``h``, a grid file beside the output. If one is missing the levels are numbered, and a note under the plot says which; with no ``zeta`` the depths are those of the water at rest, and the note says so. ROMS's s, which runs from -1 at the sea bed to 0 at the surface, is never shown as a depth: the map's own levels are numbered from the bottom, and the map starts at the surface.

For NEMO output the depths are the middle of each cell, worked out from the thickness of the cells there (``e3t``), as the depths NEMO gives its levels are nominal and can be far from the real ones, on the shelf above all. OceanVal recognises NEMO output from its files, and finds the thickness by its name and its description (``e3t``, ``vovvle3t``, ``thkcello`` and others) in the variable's own file, in another file type of the run, or in a file beside the output, such as ``mesh_mask.nc``. The depths are those of each plot's own times, as for FVCOM. The variable's details say that it is NEMO output and where the thickness is, and a note under a plot says if only the thickness of the water at rest (``e3t_0``), or none, was found; with none the depths are NEMO's nominal ones.

Other models often only number their levels too. The depths are then in metres where the files say how deep each level is: the depth or the height of each cell (HBM's ``depth``, GOTM's ``z``, SCHISM's ``zcor`` or ``zCoordinates``, which can be in files of their own), the thickness of the cells (GETM's ``hn``), or a sigma or s coordinate with its formula (Delft3D's sigma layers). Delft3D's z layers have depths of their own, and a velocity on the edge of a Delft3D-FM mesh is at the mean depth of the cells on each side. Heights are turned into depths below the model's own zero level, and thicknesses and formulas give depths below the sea surface. The info panel's **Level depths** says what was used. If the files have none of these the levels stay numbered, with the surface on top where the files say which end it is, and the plot says so.

If only one of them is possible it opens straight away, and if the location has a single value the pop-out gives it. The round arrows either side of a plot, or the left and right arrow keys, go to the plots before and after it, and the **×** goes back to the choice of them (press it again to close the pop-out, or press Escape to close it straight away). The first three plots start at the depth shown on the map, and their **Depth** drop-down has every depth with data there. The depth profile starts at the time shown on the map, and the **‹** and **›** buttons beside its date go to the times before and after it, on the same axis so that they can be compared. Neither moves the map. A click where there is no data, such as on land, only says so. The plots are of the years in **Select years**, and follow the map's variables, missing values, colours and logarithmic scale. The two heatmaps have a **Scale** of their own in the pop-out, **Fixed** (between the minimum and maximum you give) or **Automatic**, which starts as the map's and never changes it. Like the maps, the plots can be zoomed, panned, hovered over to read the values and saved as a PNG.

Where the output is in many files they are read in the order of their names, so the first should be the earliest, and the plot is drawn from what has been read so far, with a circle beside it that fills up as the rest comes in. Closing the pop-out stops the reading. How long it takes depends on how the files are stored: the one cell is all that is asked for, but a compressed file has to unpack the whole block the cell is in, which is slowest where each block is a whole map.

The **+** beside the panel splits the window in two, with a second panel that opens with the same two buttons (the **+** waits while a panel is asking for its simulation); below two panels **Add a panel** adds a third and a fourth (two by two). Each panel is independent, with its own variable, time, years and colours, and the × on the second, third and fourth closes them and lets go of their files. One or two panels fill the height of the window. Drag the divider between a panel's variable list and its map to make the list narrower, down to a thin strip, or wider, so the map is as large as you want (double-click it to reset); each panel remembers its width.

Viewing an existing validation
------------------------------

**View simulation output** and then **Existing validation** shows a simulation beside the observations it was matched with, once `matchup` has been run. Give the directory the matchups are in (the one with `oceanval_matchups` in it; it starts as the directory OceanVal was opened in) and choose **Gridded matchups** or **Point matchups**, which name the variables there are of each. The maps are drawn from the matchups as you look at them: no report has to be built, and nothing is added to one.

**Gridded matchups** shows three maps: the model and the observations, on one colour scale, and the model minus the observations. The column on the left has the **Variable**, the **Observations**, the **Time** (a slider, the **‹** and **›** buttons, or the arrow keys), the **Depth** (only for a matchup through the water column) and the colours. A climatology's times are its months. Zooming or dragging one map moves the others, and the values at the pointer are written above them. **Colour scale** is **All times** (one scale for every time, the default), **Each time**, or **Fixed** between limits you give, and starts logarithmic for the variables that are plotted so in the report, such as chlorophyll.

**Click the model or observations map** to plot the model and the observations at that grid cell together: the time series, the seasonal cycle (with the range of the years shaded), the depth profile at a time, and the mean depth profile, whichever the matchup has the data for. A click on the model minus observations map opens a time series of the bias (model minus observations) at that cell instead, by month for a climatology. Nothing is regridded or interpolated: the values are those of the matchup.

**Point matchups** is an interactive map of every location where the model and point observations were matched up, with the choices in a column on the left: the variable, the observations, the months (tick boxes, one or several), and the layer (the surface, near the bottom or the water column) if there are matchups of more than one. For the water column, **Depth from** and **Depth to** take the depths the map is of (an empty box is no limit), and only the matchups between them are counted and saved. Where the matchups have years, **Year from** and **Year to** choose the years mapped and saved. Each location is coloured by its mean model bias (between those depths), on one scale whichever months are ticked, and a click on one plots its values: the model and the observations against depth, with arrows (or the ← and → keys) and a list to go through the times, or against time where there is only ever one depth. A location with only one depth and one time has nothing to plot. A stratification matchup is coloured by the bias in surface minus bottom temperature, and a click shows the temperature of each cast with its measures below. The column on the left counts the locations and matchups in the area the map shows. **Save matchups** saves those selected on the map as a csv file: the rows of the matchups in the ticked months and in the area the map shows, so zoom or move the map to choose it. The window it opens starts in the directory ``oceanval`` was run from; give the file a name (``.csv`` is added).

Viewing the observational datastore
-----------------------------------

**View the observational datastore**, at the bottom left of the app's first page, maps the observations OceanVal has kept in your data store (see :doc:`quickstart`), with no simulation or matchup. Choose **Gridded data** or **Point data**; each says how many datasets are complete, partial and not downloaded, and how large the data downloaded for it is. Looking changes nothing: data is only added to the store when you ask for it (Expand, Add to the datastore), and only removed when you do (Edit the datastore).

The **Variable** and **Dataset** lists have what is in the data store first, then what is not downloaded. Below them is how much of the dataset is held: **Complete**; **Partial**, with what is held and what is not (the years, decades or months, the rest of the area, or the depths below the surface); or **Not downloaded**, with the years it covers and no map. ICES and the World Ocean Database are always partial, as their past years keep gaining observations. **Expand** fetches everything there is of a dataset in the background, with nothing to fill in, and says roughly how large it is first; **Fetch only part** limits the years, the area or the depths. The page says how it went, and the map has the new data once it ends. **Edit the datastore**, below Add to the datastore, removes datasets, or single years of them (see :doc:`quickstart`).

**Gridded data** is one map of the observations, with the time slider, depths and colour scale of an existing validation's. The data store can hold a different area for each year, as each matchup keeps the area it needed: the map stays on all of the area held as you step through the times, and a line above it says which area the time shown is held for. World Ocean Atlas 2023 temperature and salinity have a **Decade** list. Click the map for the time series, the seasonal cycle, the depth profile at a time and the mean depth profile there, whichever the dataset has the data for; a time series has a gap where a year does not cover the place. To see a dataset beside a simulation, or beside another dataset, choose **View simulation output** and **netCDF files**, and then **Observational datastore** in a panel (see *Viewing a simulation's output* above).

**Point data** colours each location by the mean of its observations over all depths; for a range of them, type depths in **Depth from** and **Depth to** (an empty box is no limit). Where the observations have years, **Year from** and **Year to** choose the years mapped. **Minimum** and **Maximum** set the ends of the colour scale (an empty box shows the end OceanVal chose), and **Logarithmic** makes it logarithmic; they stay until you change the variable. Tick the months to look at, and click a location for its profiles or its time series. **Save observations** saves those in the ticked months, the years and depths chosen and the area the map shows as a csv file, outside the data store. EN4 has millions of values a year, so its map opens on the latest year held, and shows its profiles thinned (at most 5 in each 1° cell in each month, at standard depths); a matchup reads the whole files.

Analyzing a simulation on its own
---------------------------------

`oceanval.analyze` works out climatologies, phenology and time series from a simulation's output alone, with no observations, and builds an HTML report of them the way `validate` builds the validation report.

.. code:: ipython3

    oceanval.analyze(
        sim_dir="/path/to/simulation",
        variables={"Chlorophyll": "P1_Chl+P2_Chl+P3_Chl+P4_Chl", "Temperature": "votemper"},
        climatology={
            "Temperature": {"start": 2000, "end": 2009, "surface": True, "bottom": True, "water_column": "mean"},
            "Chlorophyll": {"start": 2000, "end": 2009, "surface": True, "water_column": "integral"},
        },
        phenology={"Chlorophyll": {"start": 2000, "end": 2009}},
        long_term={"Temperature": {"start": 2000, "end": 2009, "surface": True}},
        seasonal={"Temperature": {"start": 2000, "end": 2009, "surface": True}},
        map_changes={
            "Temperature": {
                "historical": {"start": 1990, "end": 1999},
                "future": [{"start": 2040, "end": 2049}, {"start": 2090, "end": 2099}],
                "plot": "absolute_changes", "change": "percentage", "surface": True,
            },
        },
        transects={
            "Temperature": [
                {"start": [-30, 0], "end": [-30, 65],
                 "climatology": {"start": 2000, "end": 2009},
                 "vertical": {"start": 2000, "end": 2009},
                 "trends": {"start": 2000, "end": 2009, "how": "absolute"}},
                {"start": [-20, 50], "end": [0, 50],
                 "trends": {"start": 2000, "end": 2009, "how": "percentage_change"}},
            ],
        },
        community={
            "types": {"Diatoms": "P1_Chl", "Nanophytoplankton": "P2_Chl",
                      "Picophytoplankton": "P3_Chl", "Microphytoplankton": "P4_Chl"},
            "start": 2000, "end": 2009,
        },
        stations={"L4": [-4.217, 50.25]},
        subregions="nwes",
        n_dirs_down=2,
        thickness="e3t",
        cores=4,
    )

- `variables`: the name to give each variable, and the model variable holding it. Several model variables can be summed, as `"a+b"`.
- `climatology`: for each variable, the `start` and `end` years, and `surface=True`, `bottom=True` (the deepest value that is not missing, taken with nctoolkit's `bottom` method with `choice="value"`) and/or `water_column`, `"mean"` (weighted by the cell thickness), `"integral"` (the depth integral) or `["mean", "integral"]` for both (in the window, the **Vertical mean** and **Vertical integration** columns, either or both). The mean of each month of the year is worked out, and the annual mean; both are mapped. The water column needs `thickness`: the thickness variable in the output, a file with it, or `"z_level"`.
- `phenology`: for each variable, the `start` and `end` years. The day of the year of the seasonal peak at the surface is found in each grid cell from the variable's daily climatology, so it needs daily output.
- `long_term`: for each variable, the `start` and `end` years and `surface`, `bottom` and/or `water_column`, as for `climatology`. The mean of each year (the mean of its months' means) is worked out over the model's domain, over each region of `subregions`, and at each of `stations`. Years with output missing are the mean of the months there are, and the report marks them. A variable can also have a `window`, the years of a rolling mean of the annual means (1, the default, is none; each year is the mean of it and the years before it), and a `show`: `"absolute"` (the default), `"absolute_change"` or `"percentage_change"`, each year's change from the first year with a value. `"total": True` also works out the total over the domain in each year: a flux per area summed over the area (e.g. primary production in Pg C yr-1), or the depth integral of a concentration summed over the area (an inventory in Pmol). These three are for `long_term` only.
- `seasonal`: the mean seasonal cycle: the mean of each month of the year from `start` to `end`, over the domain, each region and each station. Each year's months are not drawn, but are saved in the results. It needs monthly output, or output more often.
- `map_changes`: for each variable, maps of how it changes between a historical period and one or two future periods: `historical` and `future` (a list of one or two) are dicts of `start` and `end` years, and `surface`, `bottom` and/or `water_column` are as for `climatology`. Each period is mapped as the mean of its years' annual means. `plot` is `"absolute"` (the historical and future maps), `"absolute_changes"` (those, and the maps of the changes) or `"changes"` (the historical map, and the changes), and `change` is `"absolute"` (future minus historical) or `"percentage"` (that as a percentage of the historical value, missing where it is 0). The periods share one colour scale, and the changes another, symmetric about zero. All the maps of a layer are drawn in one figure, each titled by the years it is of. Each period must be years the output has, but the years between them need not be.
- `transects`: for each variable, on its own, a list of straight lines to work the model's values out along, as many as you like. Each is a dict of `start` and `end` (`[lon, lat]`), which must run north-south (the same longitude at both ends) or east-west (the same latitude at both ends), and at least one of `climatology` (the monthly climatology at the surface), `trends` (at the surface, a heat map of the position along the transect by year, with `how` of `"absolute"`, the annual means, `"absolute_change"`, each annual mean minus the first, or `"percentage_change"`, that as a percentage of the first), `vertical` (the annual mean through the water column, in a section, as validate draws it; it needs `thickness`, which places each cell at its depth, or `"z_level"`) and `vertical_trends` (the same `how`, as heat maps at some of the section's depths). A line with `vertical` or `vertical_trends` can also have `depth_increment` (metres: the section is put on the depths 0, the increment, twice it... instead of 50 evenly spaced depths) and `max_depth` (metres, the deepest to show; without it the section goes down to the deepest depth that has a value, in any simulation of a comparison). Fixed `z_level` depths are kept, and only those deeper than `max_depth` are left out. Places without a value are left out before a transect figure is drawn. In `compare_simulations()` each vertical climatology also comes with a section for each month of the year, and, with exactly two simulations, every transect figure is followed by one of the first simulation minus the second (the second is interpolated onto the first's depths and positions, and is missing below its own sea floor), on a colour scale that is symmetric about zero. Each option is a dict of its own `start` and `end` years; `trends` and `vertical_trends` can also have a `window`, the number of years of a rolling mean of the annual means, worked out with nctoolkit's `rolling_mean` after the annual means (default 1: no rolling mean; with a window of N each year is the last of N years, and the first rolling mean is what the changes are from). Each month of each year is averaged first, a year's mean is the mean of its months' means, and years without all their months are left out of the trends. The changes need output in at least 2 years (plus the window less one); the app does not offer them for a variable with only one year. The report maps each transect and draws each option. It needs nctoolkit 1.3.6 or later.
- `community`: the phytoplankton community composition, after Ciavatta et al. (2019): `types`, the name of each type of phytoplankton and the model variable holding it (at least two, all in the same units; a sum or a formula as for `variables`), and the `start` and `end` years. Each type is worked out as a variable is, at the surface: its climatology and its mean seasonal cycle (no long-term series). Each type's share is of the means: 100 times its mean over the sum of the types' means, so a time or place with little phytoplankton counts for as little as it holds. The report has a page of its own: a map of each type's share of the annual mean (one 0-100% viridis scale, its colour bar below), the dominant type in each cell (the one with the largest share), a figure of each type's share in each month, and the mean seasonal cycle of the shares as stacked areas from 0 to 100%, a panel for the domain, each region of `subregions` and each of `stations`, the panels sharing one y-axis label, with the legend of the types above them. Each type has one colour in the map of the dominant type and in the seasonal cycle, from a palette colour-blind readers can tell apart: published colour-blind-safe hues (Paul Tol's, and Okabe and Ito's orange), chosen by measuring them so that any two of ERSEM's four stay distinct under protanopia and deuteranopia as well as normal vision. It can be given with no `variables` at all. In the app, the types are added on the variables page (**Add community composition**), where ERSEM's four, `P1_Chl` to `P4_Chl` (or `P1Chl`, `P1chl`...), are filled in if the output holds them, and two empty rows start it otherwise; the options page then has a **Community composition** tile asking for the years. Raw FVCOM output works too: the shares are worked out by nctoolkit and mapped on the mesh.
- `stations`: a dict of the name of each station and its `[lon, lat]`. The nearest cell of the model's grid with values is used, which must be within two grid cells.
- `subregions`: `"global"` (ocean basins), `"nwes"` (Northwest European Shelf), `"latbands"` (latitude bands), `"cmems"` (the sub-regions of the Copernicus Marine global biogeochemistry quality documents), `"biomes"` (the mean ocean biomes of Fay and McKinley, 2014) or the path of your own regions `.nc` file, as in `validate`, for the regional summaries of the time series. The model's domain as a whole is always done. `lon_lim` and `lat_lim` cut a box out of the domain first, for the domain and region means; stations are not cut by it. Every domain mean and total says in the report how it was worked out: see "How domain means and totals are worked out", below. The domain as a whole is called "Full Domain": it is the mean over the whole model grid, so a region of that name in your regions file (as in the `nwes` file) is left out rather than shown as a second one. In the time series figures, with more than six regions, the full domain has a panel of its own, rather than a grey line in each region's.
- `cores`: the number of cores OceanVal may use. There is no default: you must say how many.
- `as_missing`: a value, or `[minimum, maximum]`, to treat as missing in the model output, as in `matchup`.
- `figure_code`: `True` to give each figure in the report a **Copy code to reproduce figure** button at its top right, which copies the Python code that draws the figure from the analysis's saved results. Everything it uses (the files, colour scale, labels and colours) is written out in it, so you can change the figure and run the code in the conda environment OceanVal ran in. Default `False`.
- `skip_unfinished`: leave out files still being written by a simulation that is running, as in `matchup`. Default `True`.

Everything is saved in `oceanval_analysis` in `out_dir`: the fields as netCDF, with `analysis.json` saying what is in them, in `results`, the report in `report`, and `report.html`, a link to its first page. Any analysis already there is replaced. (In the app you must tick to replace one, and name the directory rather than leave the box empty.) The report is built a variable at a time: each variable's page is built, and the overview run again, as soon as the variable is worked out, while the next one is, so the report can be read (from `report/_build/html/notebooks/000_overview.html`) long before the analysis ends. Until then each page has a note saying how many of the variables are in it. Once the last is in, the note is taken off and `report.html` is made, with nothing left to build; if the analysis stops with an error, the pages of the variables already worked out are kept. In the app, a link to this interim report appears as soon as the first variable is in, and while the analysis runs a grid has a row for each variable and a column for each analysis chosen (a hollow circle for what is to do, a turning circle for what is being worked out, a tick once it is, and a link to each variable's page once it is in the report). In the OceanVal app, the **Analyze simulations** box on the first page does the same, with no Python. At the last step, **Save Python script to run later**, beside **Run the analysis**, writes the script for the call and does not run it. Nothing is chosen for you there: you tick what to work out, give the years, say how many cores to use, and answer whether the report should contain code to reproduce its figures; the app looks at the first variable's surface at the first time step of up to ten files and fills in, in amber, a value that is the same in a good many cells of every file (the missing value, such as land) for you to check; failing that, for a simulation that looks like NEMO-ERSEM, it assumes zeros are missing values, as it does for validation. The **Your name** box has a drop-down of the names validation knows (all but stratification, which is worked out from casts of temperature and salinity rather than read from the simulation), which fills in the model variable the matchups would use for it, and of physics no observations are built in for: sea surface height, mixed layer depth, sea-ice concentration and thickness, the zonal and meridional currents and the net surface heat flux, found by their CMIP6 or NEMO names or their standard names. Analyze, Compare simulations and a matchup in the app start by asking **Which type of model are you working with?**: a **Physics-only model** (an ocean general circulation model, such as a CMIP6 OGCM run without biogeochemistry) or a **Coupled biogeochemistry model**. A physics-only model is offered only what such a model has: no names of biogeochemistry in the drop-down, no phenology or community composition, and only temperature, salinity, stratification and sea-ice concentration (and any variable your own data is for) to validate. A coupled model is offered everything. The years given must be ones the output has: `analyze()` refuses a start before the output's first year or an end after its last, and the app says so beside the box.

**NEMO output.** OceanVal recognises NEMO output from its files: by NEMO's names (`e3t`, `deptht`, `nav_lev`, `votemper` and others) and what the files say of themselves. The water column needs the thickness of its cells, so if you leave `thickness` out, `matchup()`, `analyze()` and `compare_simulations()` look for it and print what they found, e.g. *OceanVal thinks this is NEMO output: using e3t as the cell thickness*. They look for a variable whose name and description say that it is the thickness of the T cells (`e3t`, `vovvle3t`, `fse3t`, `thkcello`, `e3t_0` and others), first with the variables, then in the simulation's other files, then in a file beside them, such as `mesh_mask.nc` or `domain_cfg.nc`, whose cells below the sea bed are left out. Give `thickness` to use another. The app's windows fill in the thickness box in the same way. Before you choose the datasets or the analyses, a page of its own says so, with a map of the depth of the water this gives (in metres, at the first time of the file), to zoom, move and read under the pointer, so you can check it is right before you go on. A cell is taken as land, or as below the sea bed, where the output's salinity or temperature is missing or exactly 0 (or, with neither, where another variable is missing), or where the mesh file says so. If none is found they say so, and it must be given. For any other model but ROMS it always is.

**ROMS and CROCO output.** It has no cell thickness, so if you leave `thickness` out, `matchup()`, `analyze()` and `compare_simulations()` work it out from the model's s levels, with ROMS's own equations, and print what they used, e.g. *OceanVal thinks this is ROMS output, and works out its cell thickness from the s levels, h and zeta in ocean_avg_0001.nc*. The files need `Cs_w`, `hc`, `Vtransform` (as variables, or in the header as CROCO has them) and the depth of the bed, `h`, which can be in a grid file (such as `roms_grd.nc`) in the same folder. The sea surface, `zeta`, is that of the first time, or at rest if there is none. If something is missing they say what, and `thickness` must be given. Give `thickness` to use another. In the app, the thickness box is filled in with the ROMS file it is worked out from, and the same page says so, with a map of the depth of the water this gives (at the first time of the file, in metres), to zoom, move and read under the pointer, so you can check it is right before you go on. Velocities, which are between the cells, are matched at their own depths.

**Raw FVCOM output.** OceanVal finds raw FVCOM output (an unstructured mesh, with `node`, `nele` and `nv`) from its files, so `matchup()`, `analyze()` and `compare_simulations()` need nothing of their own for it. It is opened with nctoolkit's `open_fvcom` (nctoolkit 1.4.0 or later), with only the variables each step needs, which makes each node or element of the mesh a cell with its true area, its sigma layers levels from the surface down, and adds the thickness of each layer, its share of the sigma levels (`siglev`) of the depth of the water, `h` + `zeta`. In the app, the same page says so, with a map of that depth on the model's own mesh. From there it is worked out as any other output, on the mesh itself. **Matchups**: point observations are matched straight from the mesh (interpolated within the triangle each is in), at depth by the thickness of the layers, and gridded observations are compared on their own grid, the mesh regridded onto it; `thickness` is not needed. **Analyze**: the **climatology**, at the surface (the top sigma layer), at the bottom (the deepest sigma layer with a value) and through the water column (its vertical mean or depth integral, of each month's means, weighted by the thickness of the layers), mapped on the mesh, a value on the nodes shaded linearly across each triangle and one on the elements filling its triangle. A variable on the sigma levels themselves (such as `km`) has a bottom but no water column. The phenology, the long-term series, the seasonal cycles and map temporal changes are worked out on the mesh too. Their spatial means (over the domain, a `lon_lim`/`lat_lim` box and the regions of `subregions`, and the phenology's daily cycle) are weighted by the areas of the mesh's cells: an element's is its triangle, and a node's the control volume FVCOM gives it, a third of each triangle it is a corner of. A region's mean is of the mesh regridded onto the region file's grid, and a station is the nearest node or element with values. **Transects** are interpolated on the mesh by nctoolkit's `to_transect`, and a section through the water column is of the sigma layers, each at its depth from their thickness along the line, so it needs no `thickness` either; it needs every part of the variable on the sigma layers (`siglay`). A mesh in metres, with no longitudes and latitudes, cannot be opened. The app finds FVCOM's sea surface height (`zeta`, on the nodes) and zonal and meridional currents (`u` and `v`, on the elements) by the names FVCOM gives them, in raw FVCOM output only, so Analyze, Compare simulations and the simulation monitor offer them filled in. `compare_simulations()` compares raw FVCOM output too: two to five FVCOM simulations on **the same mesh** (it is checked, and a different mesh is refused), each worked out exactly as `analyze()` works it out alone and compared cell by cell, with the maps drawn on the mesh in a panel for each simulation on one colour scale. Left on the mesh, a mesh cannot be masked by a lon-lat file, so `domain_mask` is refused, and so is `unit_conversions`: give each variable in the same units in every simulation. No `thickness` is needed. In the window the grids step does not ask whether to put them on one grid: they are compared on their mesh. From Python, `unify` can still regrid the FVCOM output (nearest neighbour) onto a longitude-latitude box (`unify={"lon": [west, east], "lat": [south, north], "res": degrees}`; a baseline simulation makes no sense when all of them are meshes), after which it is ordinary output on that grid (its thickness is `"z_level"`, with the levels 0 to 150 m every 5 m if a variable below the surface is asked for), and the cells outside the mesh are missing in every simulation. FVCOM can also be compared with output on a grid (NEMO, say): the FVCOM output is regridded (nearest neighbour) onto the grid of the first simulation that is not FVCOM, cropped to the extent of the mesh, and, below the surface, interpolated from the sigma layers to that simulation's depths, so from then on it is ordinary output on that grid (its thickness is `"z_level"`, and the cells outside the mesh are missing in every simulation). Here `unify` can be `{"baseline": name}` of a simulation that is not FVCOM, or a longitude-latitude box (the FVCOM output is then regridded onto that box, and, below the surface, to the depths of the first simulation that is not FVCOM), or left out, which is the first simulation's grid. In the window the grids step is shown, with no No, since the FVCOM output has to go on some grid. `domain_mask` is refused, and `unit_conversions` work as for any other output.


**How domain means and totals are worked out**

A mean over the domain counts each cell by its area, and a total is the sum of each value multiplied by the area of its cell. Every report says, beside the figures, where the areas came from, how many cells were used, the area they cover in km2, and how many cells with values were left out and why. The method is also in the results: in the columns `method`, `cells` and `area_km2` of each `.csv` file, and in `analysis.json`. OceanVal takes the first of these that it can:

1. **The areas in the model's files**, used as they are, if the variable names them (CF's `cell_measures`).
2. **The corners of the cells in the files**, used as they are. OceanVal does not check them: if they are wrong, so are the areas.
3. **The grid itself**, for a regular grid of longitudes and latitudes, or a rotated or projected one, whose cells follow from its axes.
4. **ROMS's own cell sizes**, for ROMS and CROCO output that has `pm` and `pn` (with `lon_rho` and `lat_rho`) in its files, or in a grid file beside them with `grid` or `grd` in its name. The area of a cell is 1 / (`pm` × `pn`), and a velocity point uses the mean `pm` and `pn` of the two cells it lies between. The statistics of gridded matchups on a ROMS grid in Validate are weighted in the same way. If the sizes are not there, or a cell with a value has none, OceanVal goes on to the next.
5. **The positions of the cells' centres**, for any other grid of rows and columns, as most raw NEMO output and ROMS output without `pm` and `pn` has. Each cell is taken to reach half way to its neighbours. The mean is of the model's own values, with nothing regridded. Cells that a global grid repeats (its halo and its northern fold) are counted once, and cells with no position are left out.
6. **The triangles of the mesh**, for raw FVCOM output. Keep `nv`, `lon` and `lat` (and `lonc` and `latc`) in the files if you cut or combine them.

If none of these can be done, as for an unstructured mesh with no cell corners, there is **no domain mean and no total**, and the report says why. If a longitude-latitude box cannot be cut from a grid, or the areas of a grid cannot be worked out but it can be regridded, the mean is of the output regridded to a regular grid, which the report gives the resolution of and calls approximate. There is never a total of a regridded field.

The report of an analysis or a comparison of simulations with time series or a phenology has a page more, **How spatial means are calculated**, under *Methods* in its list of pages. It says step by step what was done for the means in that report: that the files hold enough for Climate Data Operators (CDO) to work the averages out, that the areas are ROMS's own or those of FVCOM's mesh, or that they had to be estimated, with the equations and a drawing of one of your model's own cells. If they were estimated, it says how far to trust them. The words beside each mean link to it.

**Region means are worked out in another way.** The model's field is first regridded to the regions' own longitude-latitude grid, by bilinear interpolation. Cells beside land can be lost, so the mean of a coastal region can be some way out. The report says this wherever it shows them.

In a comparison, each simulation has a sentence of its own, and the report says so first if they were not all worked out in the same way.

**Averages and totals in reports you have already made can change.** Earlier versions regridded every grid without cell areas, which lost water beside land, and took its cells to be one degree square for a total. Domain means of global output mostly change by under 1%, but those of coastal models can change by tens of per cent, and totals of such grids were wrong by many times. Those of ROMS output with `pm` and `pn`, which earlier versions did not use, can change slightly. Earlier results do not hold the method, so make those reports again. Scripts copied from an old report also give the new means if you run them again.

Comparing simulations side by side
----------------------------------

`oceanval.compare_simulations` does everything `analyze` does for two to five simulations, and builds one HTML report with them side by side: the maps are a panel for each simulation on one colour scale, and the time series have a colour for each simulation. With exactly two simulations, the climatology's maps also show the difference: the annual mean is drawn for both and as the first simulation minus the second (named above its map), and the monthly maps are a row for each simulation and one for the difference, each named to the right of it. The differences share a colour scale symmetric about zero, and if the simulations are on different grids (and were not unified) the second is regridded to the first's for the difference only. If the simulations do not have output for the same months (output of less than a year), the annual maps and their difference are the mean of the months both have, and the monthly maps have a column for every month either has, a blank map where a simulation has no output.

.. code:: ipython3

    oceanval.compare_simulations(
        simulations=[
            {"name": "Control", "sim_dir": "/path/to/control", "n_dirs_down": 2},
            {"name": "New mixing", "sim_dir": "/path/to/new_mixing", "n_dirs_down": 1},
        ],
        # the model variable holding each variable in each simulation
        variables={"Temperature": {"Control": "votemper", "New mixing": "thetao"}},
        climatology={"Temperature": {"start": 2000, "end": 2009, "surface": True}},
        long_term={"Temperature": {"start": 2000, "end": 2009, "surface": True}},
        unify={"baseline": "Control"},
        cores=4,
    )

- `simulations`: two to five dicts, each with a `name`, a `sim_dir` and `n_dirs_down`, and, if they differ between simulations, `exclude`, `require`, `time_shift`, `thickness` and `as_missing`.
- `variables`: the name to give each variable, and the model variable holding it in each simulation (several summed as `"a+b"`, or a formula of them, such as `"a+2*b"`, as described above). A model variable on its own is the same in every simulation. A variable must be in the units of the first simulation, or be converted into them with `unit_conversions`, e.g. `{"Temperature": {"New mixing": {"multiplier": 1, "adder": -273.15}}}` (value × multiplier + adder, applied as the values are read, so every analysis is of the converted values).
- `climatology`, `phenology`, `long_term`, `seasonal`, `map_changes`, `transects`, `community`, `stations`, `subregions`, `lon_lim`, `lat_lim`, `thickness`, `as_missing`, `time_shift`, `figure_code`, `skip_unfinished` and `cores`: as in `analyze`, and the same for every simulation. The years must be years every simulation has. A type of the `community` can also be a dict of the model variable in each simulation, as for `variables`. Its page maps the annual shares with a row for each simulation (named at its right) and a column for each type, and the dominant type a panel for each simulation; then the mean seasonal cycle of the shares over the whole domain, a panel for each simulation, and, if regions or stations were chosen, a figure of the regions and one of the stations, a row for each and a column for each simulation; then each type's monthly maps for each simulation.
- `unify`: what to do if the simulations are on different grids. `None` leaves each on its own. `{"lon": [-20, 10], "lat": [40, 65], "res": 0.1}` puts all of them on a lon-lat grid of that box and resolution, with nctoolkit's `to_latlon`. `{"baseline": "Control"}` regrids the others to the grid of that simulation, with nctoolkit's `regrid`. Either can also have `"regrid"`, how they are regridded: `"bil"` (bilinear, the default), `"nn"` (nearest neighbour), `"dis"` (distance-weighted) or `"con"` (conservative), as in `{"baseline": "Control", "regrid": "nn"}`. Either way, **a cell with no value in any one simulation, judged from its second time step (its first, if it has only one), is made missing in all of them**, so every simulation is compared over exactly the same cells.
- `domain_mask`: compare only part of the domain: the path of a netCDF file with a single variable at a single time step, 1 in the cells wanted and 0 or missing elsewhere. Every simulation is regridded to the file's grid by nearest neighbour (after `unify`, if that is given) and only the cells of 1 are kept, so all the simulations end on the file's grid.

Everything is saved in `oceanval_simulation_comparison` in `out_dir`: `results` has a folder for each simulation, laid out as an analysis is, and `comparison.json`, which says what is in them; `report` is the report's book, and `report.html` a link to its first page. As for `analyze`, the report is built a variable at a time: each variable is worked out in every simulation, then its page is built while the next is. In the OceanVal app, the **Compare simulations** box on the first page does the same, with no Python: a step for the simulations (a name, a directory and how many directories down for each), one for the variable holding each variable in each simulation, one (only if they are needed) for converting the other simulations into the first simulation's units, a page for each, one for their files, and one that asks whether the model grids need unifying and how, before the same choices Analyze has. A comparison already in the output directory is replaced, so, as for an analysis, the app asks you to tick to replace it and to name the directory rather than leave the box empty.

Monitoring a simulation while it runs
-------------------------------------

`oceanval.monitor` follows a simulation that is still running, so you can see how it is going. For each variable you name, it reads every output file once the model has finished writing it and keeps three numbers of each time step: the **mean of the surface**, every grid cell counting the same (cell areas are not used, so it is quick), and the **minimum** and **maximum** over every level and grid cell. Raw FVCOM output is read on its mesh, each node or element counting as a grid cell, with its first sigma layer as the surface; a mean with FVCOM's fill value averaged into it, at a node that was dry for part of the time, is left out as missing. It plots those numbers through time in an HTML report, and keeps going: every `interval` seconds it looks for new files, reads the ones that are finished, and brings the report up to date, until you stop it with Ctrl+C.

.. code:: ipython3

    import oceanval

    if __name__ == "__main__":
        oceanval.monitor(
            sim_dir="/path/to/simulation",
            # the name to give each variable, and the model variable holding it
            variables={
                "Temperature": "votemper",
                "Salinity": "vosaline",
                "Chlorophyll": "P1_Chl+P2_Chl",
            },
            n_dirs_down=2,
            cores=4,
        )

- `variables`: whatever you want followed: a model variable, several summed, or a formula, as in `analyze`.
- Each variable is read from the **coarsest output holding it** (monthly means, where there are any), as that is the least to read. `files` chooses other files for a variable, by time resolution, `{"Temperature": "1d"}`, or by the files' names with their dates left out, `{"Temperature": "amm7_1d_**_**_grid_T.nc"}`.
- `cores` has no default: you must say how many cores OceanVal may use. The files are read side by side, a file to each core, a time step of one variable at a time, so memory stays small however long the run is. Keep the call under `if __name__ == "__main__":`, as the files are read by worker processes.
- `as_missing`: a value, or `[minimum, maximum]`, to treat as missing, as in `matchup` (e.g. `0` for a model that writes 0 on land). Left out, `0` is treated as missing in NEMO-ERSEM output, which writes 0 on land and below the sea bed, but not in raw FVCOM output (FVCOM-ERSEM included), whose every cell is water.
- A file the simulation is still writing is left until it is finished, so nothing is read half written.
- `watch=False` reads what is finished now, builds the report and returns, for a job you run now and then. `interval` is the seconds between two looks for new files (default 300).

The report's **summary** has a table of how far each variable's output has been read, and draws the surface mean, the maximum and the minimum of every variable in small panels. Each variable then has a page of its own: its surface mean (with its 12-month running mean once there are two years of output), and its minimum and maximum. OceanVal does not judge the run: whether a variable is drifting or blowing up is for you to decide from the figures.

Everything is saved in `oceanval_monitor` in `out_dir`: `cache` holds a CSV file for each variable (the three numbers of every time step read, with the number of cells with values and of values that are not finite), `monitor.json` says where each variable has got to, `report` is the report's book, and `report.html` is a link to its first page. Nothing there is wiped by a new run: a monitor started again in the same directory carries on from what it has read, reading only the files that are new or have changed.

In the OceanVal app, **Simulation monitor** on the first page does the same with no Python. Its variables page starts with every variable OceanVal knows that the simulation holds, each with a **Files that will be monitored** list of the sets of files holding it (the coarsest chosen); **Add a new variable** adds a row at the bottom, and a variable entered in the simulation's box fills in an empty environmental variable with its name; the next page asks for the cores, what is treated as missing (0 for NEMO-ERSEM output, not for raw FVCOM), the minutes between checks for new files, and where to save. **Start monitoring** runs it in the window, with a table of how far each variable has been read and the date its output has reached, until you press **Stop**; **Save Python script to run later** writes `monitor.py` to leave running from a terminal instead.

.. admonition:: Can I access and use OceanVal's validation code?

    Yes. OceanVal uses juypyter notebooks to carry out the validation calculations and generate plots.
    These notebooks can be found in the `oceanval_report/notebooks` directory where the validation output was stored.
    You can copy these notebooks and use them to create a more customized validation.
    The notebooks themselves are designed for internal use by OceanVal, and are not designed to be user-friendly, but they should be clear enough.
