"""What sea-ice concentration observations need before they are matched.

Two of the built-in datasets of the ``siconc`` recipes are not quite a field of
concentrations as they are published:

* **OISST v2.1** (recipe ``oisst``) leaves open water empty: only cells with
  ice have a value. Matched as it is, only cells with ice in them would ever be
  compared, and a model's ice where there is none would never be seen. Every
  empty cell OISST's own land-sea mask says is sea is made 0 (obs_open_water,
  the address of the mask).
* **COBE2** (recipe ``cobe2``) has a few values above 1 (up to 1.05). They are
  taken as 1 (obs_max).

prepare() does both, as a recipe asks, on the observations as matchup() has
opened them (from thredds, the data store or a download), before they are cut
to the model's area.
"""

from oceanval.quiet_nc import nc

# OISST's land-sea mask (1 sea, 0 land), on its 0.25 degree grid: the plain
# file, as PSL's thredds server turns away addresses that ask too often (HTTP 429)
OISST_LAND_MASK = "https://downloads.psl.noaa.gov/Datasets/noaa.oisst.v2.highres/lsmask.oisst.nc"


def land_mask(url):
    """The land-sea mask at url as a DataSet of a local file, by way of the data
    store if there is one (so it is downloaded once), else downloaded."""
    from oceanval import data_store

    ds = data_store.gridded(
        {"builtin": "oisst", "obs_variable": "lsmask"},
        url,
        False,
        data_store.GLOBAL,
        "all",
        label="OISST land mask",
    )
    if ds is None:
        ds = nc.open_url(url)
    return ds


def fill_open_water(ds_obs, mask):
    """ds_obs (changed in place) with its empty cells 0 where mask, a DataSet
    of a 1 (sea) and 0 (land) field of one time step, says there is sea, and
    empty on land. The mask is put on ds_obs's grid (nearest neighbour), as
    ds_obs may have been cut to an area."""
    mask = mask.copy()
    mask.regrid(ds_obs, "nn")
    # land empty, sea 0: added, not multiplied, as CDO takes 0 times an empty
    # value as 0, and a value plus an empty one as empty
    mask.as_missing([-0.5, 0.5])
    mask.subtract(1)
    mask.run()
    ds_obs.missing_as(0)
    ds_obs.add(mask)
    ds_obs.run()
    return ds_obs


def cap(ds_obs, highest):
    """ds_obs (changed in place) with every value above highest made highest."""
    ds_obs.cdo_command(f"setrtoc,{highest},1e30,{highest}")
    ds_obs.run()
    return ds_obs


def prepare(ds_obs, comparison):
    """ds_obs (changed in place) as its comparison's recipe asks: open water
    filled (obs_open_water) and values capped (obs_max). Nothing is done for a
    comparison that asks for neither."""
    open_water = comparison.get("obs_open_water")
    if open_water:
        fill_open_water(ds_obs, land_mask(open_water))
    highest = comparison.get("obs_max")
    if highest is not None:
        cap(ds_obs, highest)
    return ds_obs
