# OceanVal 0.7.3 release notes

New capabilities since 0.7.2 (16 November 2026).

## New variables and datasets

- **Sea-ice concentration** (`siconc`) is a new gridded variable. It can be validated against three datasets: OISST (the default), NSIDC CDR v6 and COBE2. The report maps sea ice in two panels, one for the Arctic and one for the Antarctic. The units step converts between a fraction and a percentage.
- **OSTIA** sea surface temperature from Copernicus Marine (recipe `ostia`). This is the Met Office's reprocessed analysis at 0.05°, from 1982 onwards, kept as monthly means. Only the model's area is downloaded. It is offered for northwest European shelf models. It needs the optional `copernicusmarine` toolbox and a Copernicus Marine login.
- **EN4** is a new point dataset for temperature and salinity. It is downloaded one year at a time.
- **Macrobenthos** from the North Sea Benthos Survey (recipe `nsbs`). This is the carbon biomass of seabed animals at 205 stations, sampled in April and May 1986.

## Physics-only and coupled models

- At the start of Analyze and of the matchups, a new step asks which type of model you are working with: **physics-only** or **coupled biogeochemistry**. A physics-only model is offered only physics variables and analyses.
- Analyze and Compare simulations have new physics presets. These are sea surface height, mixed layer depth, sea-ice concentration, sea-ice thickness, zonal and meridional current, and net surface heat flux. OceanVal finds them by their CMIP6 and NEMO names and by their standard names. CMIP6 `tos` and `sos` are recognised as temperature and salinity.

## Analyze and Compare simulations

- **Phytoplankton community composition** (`community=`) gives each phytoplankton type's share of total surface chlorophyll. The report has maps of each type's share, annual and month by month, and a map of the dominant type. It also has stacked plots of the shares through the mean seasonal cycle, for the domain, regions and stations. ERSEM's P1–P4 chlorophyll is filled in automatically when OceanVal finds it. FVCOM output is drawn on its mesh.
- Two simulations whose output covers different months now get difference maps for the months they share.

## Validation reports

- **Gallery view** shows every figure and table of a report page as a tile, grouped by section. Click a tile to open it with its caption in a pop-out window. The arrows and the left/right keys move to the previous or next figure. Gallery view is the default, and Report view is still available. It is offered in the validate, Analyze and Compare simulations reports.
- **No R needed.** Every report figure is now drawn in Python with plotnine, and maps use Natural Earth land.
- **Figure code** (`figure_code=`) in `validate()` and `compare()` saves each figure's data and a script that redraws it, so you can change and redraw figures yourself.
- **Maps at depth for each variable.** `validate(map_depths=)` now accepts a dict, for example `{"oxygen": [200, 1000], "temperature": []}`. In the app, Maps at depth has a page of its own where you set the depths for each variable.
- **Transects** also have a page of their own. For global models you can tick the Equator, 155°W and 25°W, and you can add as many lines of your own as you want. Each transect is shown on a map in the page.
- **Density scatter** plots show all months next to the annual means. With 12 months of output, they also show one panel per month.
- All gridded and summary figures are now out of development and are included in the detailed report.
- Oxygen's timing figures show the month of its annual low, not its peak.
- The depth-level table shows up to ten levels, from the surface to the deepest level.
- Colour bars and axes use one consistent name for each variable. Units are typeset with proper subscripts and superscripts.

## The app

- Each report tile on the Customize pages has a button that shows an example of its figure or table.
- **Map it** shows the regions of the regional summary you choose.
- Depth bins for point data matched through the water column have a page of their own.

## Vertical calculations and GETM-style output

- Model output whose first level is the bottom (as GETM writes it) is now handled in every vertical calculation, in both validation and Analyze/Compare. This covers depth means, interpolation to observation depths, point and cast depths, and transects.
- Every vertical calculation now uses either `thickness="z_level"` or a cell thickness that you give. If neither is given, OceanVal stops with an error instead of guessing.
