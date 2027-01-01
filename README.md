<a href="https://PlymouthMarineLaboratory.github.io/OceanVal/"><img src="docs-site/assets/img/oceanval_wordmark.svg" width="240" alt="OceanVal" align="left" /></a>
<p align="right">
  <a href="https://anaconda.org/channels/conda-forge/packages/oceanval/overview"><img src="https://anaconda.org/conda-forge/oceanval/badges/version.svg" alt="Conda Badge" /></a>
  <img src="https://github.com/PlymouthMarineLaboratory/oceanVal/actions/workflows/python-app.yml/badge.svg" alt="GitHub Testing" />
  <img src="https://github.com/PlymouthMarineLaboratory/oceanVal/actions/workflows/macos-app.yml/badge.svg" alt="GitHub Testing on macOS" />
</p>
<br clear="left" />

Ocean model validation, analysis and visualization in Python.

To learn more about the package, visit the [OceanVal website](https://plymouthmarinelaboratory.github.io/OceanVal/).

# Installation 

OceanVal should be used with Python versions 3.10-3.13.

You can install the latest release of OceanVal from conda-forge as follows:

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


Second, set up a conda environment. If you want the environment to be called something other than `oceanval`, you can change the name in the oceanval.yml file. 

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

The `oceanval` command needs CDO, which the conda environment provides: run it with the `oceanval` environment activated. If `cdo` is not on the path it stops at once and says so.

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

**View simulation output**, on the first page, maps a simulation's netCDF files, or an existing validation: the model beside the observations it was matched with. Maps are images, each point with the value of the grid cell it is in, whatever the model's grid (regular, curvilinear, in tiles, or an unstructured mesh such as those of FVCOM, SCHISM, Delft3D-FM, FESOM, ICON and MPAS-Ocean). The colour scale follows the area you zoom to, unless you fix it. Each of up to four panels shows a simulation or a gridded dataset of your observational data store, which can be downloaded or expanded there, and **Change units** shows any variable in other units, converted for you. The maps can move together, steered by one column of controls: you are asked whether their variables are the same. If they are, the maps share one colour scale and units, and two can be subtracted or swiped between; if not, each keeps its own. A line above them says whether anything was regridded. Click a place to plot its depth profile and time series, with every simulation and dataset in one plot, or in a small plot each, when the maps move together (a single year, or a climatology, is matched by month with a run of other years); NEMO, FVCOM, ROMS and CROCO output is at its real depths there, from the thickness of its cells or, for ROMS and CROCO, its s levels. On its map of point matchups, tick the months and zoom to an area, then save the matchups there as a csv file.

The model's grid can be regular, curvilinear, rotated or on a map projection: OceanVal finds the longitude and latitude of each cell from its files, or works them out from a CF grid mapping, and says what is missing if it cannot. If they are in a file of their own (MOM6's `ocean_static.nc`, NEMO's `mesh_mask.nc`, a bathymetry file), keep it in the simulation's folder: OceanVal finds it, says which file it used, and in the app asks you to approve it before Analyze or Validate goes on. ROMS output is recognised, and you are told, and asked to approve, which variable its time is read from. If a matchup cannot be made, you are told why.

Comparing through the water column needs the thickness of the model's cells. For NEMO output OceanVal finds it, for ROMS and CROCO output it works it out from the s levels, and for FVCOM from the sigma layers, and the app shows a map of the total depth this gives; for any other model you name the variable or file that has it.

When you match up and validate a simulation, OceanVal looks for the value the model has in place of missing data (many store land as 0) and suggests it, in amber, for you to check, change or clear, so that land is not compared with observations.

**View the observational datastore** maps the observations OceanVal has kept in your data store, says which datasets are complete, partial or not downloaded and how large the downloaded data is, adds to them, and removes datasets or single years you no longer need.

The window opens light; the button at its top right switches it to dark (and back). OceanVal remembers the choice, so the next session opens the same way.

