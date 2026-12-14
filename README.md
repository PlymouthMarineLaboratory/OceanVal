<a href="https://PlymouthMarineLaboratory.github.io/OceanVal/"><img src="docs-site/assets/img/oceanval_wordmark.svg" width="240" alt="OceanVal" align="left" /></a>
<p align="right">
  <a href="https://anaconda.org/channels/conda-forge/packages/oceanval/overview"><img src="https://anaconda.org/conda-forge/oceanval/badges/version.svg" alt="Conda Badge" /></a>
  <img src="https://github.com/PlymouthMarineLaboratory/oceanVal/actions/workflows/python-app.yml/badge.svg" alt="GitHub Testing" />
  <img src="https://github.com/PlymouthMarineLaboratory/oceanVal/actions/workflows/macos-app.yml/badge.svg" alt="GitHub Testing on macOS" />
</p>
<br clear="left" />

Ocean model analysis and  validation made easy in Python.

To learn more about the package, visit the [OceanVal website](https://PlymouthMarineLaboratory.github.io/OceanVal/). The

OceanVal is designed for the automated analyis and validation of ocean models. You provide the model and validation data, or use its built-in observational datasets (among them sea surface temperature from COBE-SST 2, NOAA OISST v2.1 and, for regional models, the 5 km NOAA CoralTemp v3.1 and Met Office OSTIA (from Copernicus Marine, with its `copernicusmarine` toolbox and a free login), sea-ice concentration from COBE-SST 2, NOAA OISST v2.1 and the NOAA/NSIDC climate data record, mapped in the report as the Arctic and the Antarctic, the temperature and salinity profiles of ICES and EN4 (EN4's thinned as they are read, to so many profiles in each 1° cell each month that reach most of the water column, as you choose), the nutrients, oxygen, chlorophyll and carbonate system of the World Ocean Database's bottle data, read for your model's area alone, a year at a time: a year its server will not send can be tried again or left out, and, for global models, dissolved iron from GEOTRACES IDP2025 and the Tagliabue et al. compilation, matched by month through the water column). On shelf seas it validates stratification cast by cast from ICES or EN4 profiles: the surface minus bottom temperature, the potential energy anomaly and the mixed layer depth (by one of three definitions, by default as Copernicus Marine's GLORYS12 reanalysis works it out), which also gives the temperature and salinity matchups of those casts. OceanVal does the rest. It can also analyse a simulation on its own, with no observations: the climatology and the phenology of its variables, and the phytoplankton community composition (each type's share of their total, mapped and through the mean seasonal cycle, in colours colour-blind readers can tell apart, with ERSEM's four types found for you), in an HTML report whose pages, like a validation report's, open in Gallery view, the figures grouped by the analyses picked (Map climatologies, Seasonal cycles and so on), and can also be read in Report view. Raw FVCOM output is found from its files and opened with nctoolkit's `open_fvcom` (nctoolkit 1.4.0 or later), so matchups and analyses need nothing of their own for it; it is analysed on the FVCOM mesh itself: the climatology, the phenology, the long-term and seasonal series, map temporal changes and transects, with spatial means weighted by the areas of the mesh's cells. Its sea surface height (`zeta`, on the mesh's nodes) and zonal and meridional currents (`u` and `v`, on its elements) are found by the names FVCOM gives them, so the app offers them filled in to Analyze, compare and monitor. The simulation's variables are found from their long names, and from their units where several share one, as the parts of a BFM plankton group do, so ERSEM, BFM (through NEMO, FABM or on its own) and NEMO-PISCES output (PISCES and PISCES-QUOTA) need no variable names typed. A simulation can be validated or analysed while it is still running: the file each output stream is still being written to (changed in the last hour, or a netCDF-4 file not yet closed) is left out, and named (`skip_unfinished=False` reads every file).

The validation report's statistics follow the global ocean biogeochemistry literature and the Copernicus Marine (CMEMS) quality documents: they are weighted by the area of the grid cells, chlorophyll and kd490 are also given on log10 values, the summary draws a Taylor diagram of the sea surface and gives the normalised standard deviation and the centred RMSD beside the correlation and RMSD (a Taylor diagram's position as numbers), each region's table gives the observed and modelled mean and standard deviation, and a gridded matchup through the water column is summarised at each depth. Regional summaries can use ocean basins, latitude bands, the CMEMS sub-regions, the ocean biomes of Fay and McKinley (2014), the Northwest European Shelf's regions, or regions of your own. Each gridded matchup's page also has the figures global studies use: a density scatter of every matched cell and month, zonal means against latitude and by month (and by time, for more than 12 months), the month of the seasonal peak in the model and the observations, and, through the water column, area-weighted mean profiles and maps at fixed depths, the same for every variable or chosen for each (`validate(map_depths=[200, 1000])`, `validate(map_depths={"oxygen": [200, 1000]})`). A global model matched up through the water column also gets sections along the Equator and 155°W, as in the Copernicus Marine quality documents, and 25°W in the Atlantic or as many lines of your own as you want can be added (`validate(transect=["equator", "atlantic_25w"])`); in the OceanVal app, the depth bins, the maps at fixed depths and the transects each have a page of their own. Comparing simulations (`oceanval.compare`) gives a Taylor diagram and a skill heat map of every simulation and variable, and their zonal means side by side. Fluxes such as the air-sea CO2 flux, and inventories through the water column, are summed over the area matched up, for the model and the observations. Every colour bar and axis names a variable the same way, one name for each built-in variable whatever the dataset (e.g. "Nitrate concentration"), and a colour bar to the right of a figure is 80% as tall as its maps, its title on its right reading from top to bottom. Each page of the HTML report opens as a gallery of its figures and tables (Gallery view), each opened in a pop-out whose arrows (or the left and right keys) step to the previous or next one, and can also be read as it is (Report view). With `validate(figure_code=True)` (or `compare(figure_code=True)`), each figure has a **Copy code to reproduce figure** button, which copies Python code that draws it again from its data, saved with the report in `oceanval_results/figure_data`.

# Installation 

OceanVal should be used with Python versions 3.10-3.13.

You can install the latest release OceanVal from conda-forge as follows:

```sh
conda install conda-forge::oceanval
```

You can install the development version of OceanVal from GitHub using the following steps.

First, clone this directory:

```sh
git clone https://github.com/PlymouthMarineLaboratory/oceanval.git
```

Then move to this directory.

```sh
cd oceanval
```


Second, set up a conda environment. If you want the envionment to called something other than `oceanval`, you can change the name in the oceanval.yml file. 

```sh
conda env create -f oceanval.yml
```



Activate this environment.

```sh
conda activate oceanval
```

Now, install the package.

```sh
pip install .
```

Alternatively, install the conda environment and package using the following commands:

```sh
    conda env create --name oceanval -f https://raw.githubusercontent.com/PlymouthMarineLaboratory/oceanval/main/oceanval.yml
    conda activate oceanval
    pip install git+https://github.com/PlymouthMarineLaboratory/oceanval.git
```

## Updating the development version

To update an installed development version to the latest code on GitHub, activate the same conda environment and run:

```sh
pip install --force-reinstall --no-deps git+https://github.com/PlymouthMarineLaboratory/oceanval.git
```

`--force-reinstall` installs the latest code even when pip thinks the installed version is up to date, and `--no-deps` leaves the dependencies alone, so the update takes seconds and your conda environment is not disturbed. If a release adds a dependency, recreate the environment from `oceanval.yml`, or run the command once without `--no-deps`.



# Running OceanVal

To run OceanVal, just do the following on the command line:

```sh
oceanval

```

This opens the OceanVal app in your web browser. Its first page offers five boxes: **Tools & info** (the **Simulation bank** of simulations you have kept by name and directory), **View simulation output** (search a simulation's netCDF files and map any variable in them, at the time, depth and years you choose, or play it as an animation, with up to four simulations side by side, or one opened in another browser tab that mirrors the first; regular, curvilinear, tripolar and unstructured grids, such as the native grids of the CMIP6 ocean models, and FVCOM meshes are all drawn on longitudes and latitudes with their coastlines), **Analyze simulations** (which offers *Analyze one simulation* and *Analyze and compare up to 5 simulations*), **Validate simulations** and **Simulation monitor** (which follows a simulation while it runs, to see whether it is running away: see [Monitoring a simulation while it runs](#monitoring-a-simulation-while-it-runs)). Analyze, and a matchup, start by asking whether the model is a **Physics-only model** or a **Coupled biogeochemistry model**: a physics-only model is offered only what it has (temperature, salinity, stratification and sea-ice concentration to validate, and no phenology or community composition to analyze). Use *Add to bank* when you set up Analyze or Compare simulations (or *Add to the bank*, under the list on the bank page), then pick one from the arrow in the Name box; the bank page lists them, removes any you no longer want, and can show each one's number of files, variables, years and size (*Add simulation info*, then *Extract simulation info*; *Regenerate* does it again).

Wherever a simulation variable is asked for (validating, analyzing or comparing), you can give one variable, several summed as `P1_Chl+P2_Chl`, or a formula of them as CDO's `expr` operator takes it, such as `P1_Chl+2*P2_Chl` or `(N3_n+N4_n)/2`. OceanVal checks the formula as you type it, says under the box what it is based on, and marks anything CDO could not work out.

## Monitoring a simulation while it runs

The **Simulation monitor** box, or `oceanval.monitor()` in Python, follows a simulation that is still running to see whether it is running away. For each variable you choose, it reads every output file once the model has finished writing it and keeps three numbers of each time step: the mean of the surface (every grid cell counting the same: cell areas are not used, so it is quick), and the minimum and maximum over every level and grid cell (raw FVCOM output is read on its mesh, each node or element a cell, its first sigma layer the surface, and a mean with FVCOM's fill value averaged into it at a node dry for part of the time left out). It checks them (values that are not finite, values no sea has, minima and maxima well beyond credible bounds taken from the literature, new extremes far beyond the first year's range, and a steady drift of the surface mean), builds an HTML report whose summary names the variables that look to be running away, and keeps going, reading each new file and bringing the report up to date, until you stop it.

```python
import oceanval

if __name__ == "__main__":
    oceanval.monitor(
        sim_dir="/path/to/simulation",
        variables={"Temperature": "votemper", "Salinity": "vosaline", "Chlorophyll": "P1_Chl+P2_Chl"},
        n_dirs_down=2,
        cores=4,
    )
```

Each variable is read from the coarsest output holding it (monthly means, where there are any) unless `files` says otherwise, the files are read side by side on the `cores` you give, and what is read is kept in `oceanval_monitor/` in `out_dir`, so a monitor started again carries on from where it was. `watch=False` reads what is finished now, builds the report and returns. The credible bounds cover the open ocean and shelf seas (from the Argo quality control manuals, the observations OceanVal validates against, and published extremes), for the variables OceanVal knows by name and the state variables of ERSEM and MEDUSA, converted into the model's units; `bounds={"Mixed layer depth": (0, 700)}` gives your own, and the report lists them all, with references, on its Credible bounds page. In NEMO-ERSEM output, 0 is treated as missing unless `as_missing` says otherwise; in raw FVCOM output, whose every cell is water, it is a value. In the app, the monitor's variables start as every variable OceanVal knows that the simulation holds, and a page of credible bounds follows to check, change and confirm; **Start monitoring** runs it in the window until you press **Stop**, and **Save Python script to run later** writes the script to leave running from a terminal.
