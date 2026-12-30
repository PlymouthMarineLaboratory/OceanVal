"""The viewer's map, drawn with hvplot and sent to the page as Bokeh
json_items.

How a map is drawn follows ncplot (ncplot/plot.py): an image for a regular
longitude/latitude grid, or one with uneven 1-D axes (spread), the
grid's own indices when its longitudes/latitudes cannot place the cells
(ncplot's change_coords: model grids whose land cells all have 0 or a fill
value), a colour scale symmetric about 0 in RdBu_r when the values span 0 by
more than a little (colour_limits, ncplot's _get_color_limits), and coastlines at a resolution set by the
extent (get_coastline), from Natural Earth (cartopy), drawn over the map in
its own axes (coastline_overlay). A grid with 2-D longitudes and latitudes
(NEMO's) is an image too, not ncplot's quadmesh, whose cells a browser draws
one by one with a pale line round each: its own cells where they are on a
regular grid (_on_axes), else, as an unstructured grid is, on a regular
longitude-latitude grid (oceanval.viewer_grid).

holoviews, hvplot and bokeh take seconds to import, so they are imported
when the first map is drawn, not with this module, which the window imports.
"""

import warnings
from typing import NamedTuple

import numpy as np
import pandas as pd
import xarray as xr

from oceanval import viewer_cells, viewer_grid

# a quadmesh of more cells than this is thinned out to it, as a browser draws each cell
MAX_QUADS = 250_000
# an image of more than this is thinned out too
MAX_PIXELS = 4_000_000
# and one of a grid whose axes are only nearly even (_evened: HYCOM's, 19 million cells) than this: enough to be finer
# than the quadmesh it would be, and as quick
MAX_EVENED = 1_500_000
# 2-D longitudes and latitudes within this much of a cell of a regular grid's are of one
AXIS_TOLERANCE = 0.01
# values are either side of 0, for the colours, if those of the lesser side go this share as far from it as the other's
SLIGHT = 0.01

# Said of a map whose files have only nominal longitudes and latitudes (viewer_places.nominal).
NOMINAL = (
    "The files give only nominal longitudes and latitudes, so cells can be degrees from where they are shown. "
    "With the model's grid file (ocean_static.nc) beside them, they would be in their places."
)
COLOUR_MAPS = ["viridis", "cividis", "plasma", "inferno", "magma", "RdBu_r", "coolwarm", "Blues", "YlGnBu", "gray"]


def has_geoviews():
    try:
        import cartopy  # noqa: F401
        import geoviews  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def has_cartopy():
    try:
        import cartopy  # noqa: F401
        import shapely  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


# a note of map_plot's that starts so says the Natural Earth coastline could not be read, which the page tells the user
COAST_FAILED = "The Natural Earth coastline could not be read"
# (scale, extent) -> its coastline's (x, y), as reading the shapefile takes a while
_coastlines = {}


def natural_earth_coastline(x_range, y_range, scale):
    """The Natural Earth coastline (at scale: "10m", "50m" or "110m") in the
    longitudes x_range and latitudes y_range, as (x, y) arrays with NaN
    between its lines. cartopy downloads the coastline the first time a
    scale is used, so this can fail without the internet."""
    key = (scale, *(round(float(value), 4) for value in (*x_range, *y_range)))
    if key not in _coastlines:
        import cartopy.feature
        from shapely.geometry import box

        (x0, x1), (y0, y1) = x_range, y_range
        frame = box(x0, y0, x1, y1)
        feature = cartopy.feature.NaturalEarthFeature("physical", "coastline", scale)
        xs, ys = [], []
        for geometry in feature.intersecting_geometries((x0, x1, y0, y1)):
            clipped = geometry.intersection(frame)
            for line in getattr(clipped, "geoms", [clipped]):
                points = np.asarray(line.coords) if not line.is_empty and hasattr(line, "coords") else np.zeros((0, 2))
                if len(points) >= 2:
                    xs += [points[:, 0], [np.nan]]
                    ys += [points[:, 1], [np.nan]]
        _coastlines[key] = (np.concatenate(xs)[:-1], np.concatenate(ys)[:-1]) if xs else (np.zeros(0), np.zeros(0))
    return _coastlines[key]


def coastline_overlay(lon, lat, x, y, scale=None, pad=True):
    """The Natural Earth coastline over a map whose axes x and y are
    longitude and latitude, about the longitudes lon and latitudes lat (of
    any shape) it shows: drawn in the map's own axes, not by geoviews, which
    would have to reproject the map's image. Longitudes past 180 (a map
    across the dateline) have the coastline there too. Returns (overlay or
    None, notes)."""
    if not has_cartopy():
        return None, ["Coastlines need cartopy installed."]
    lon, lat = np.asarray(lon, dtype="float64"), np.asarray(lat, dtype="float64")
    # a margin (unless pad is False: the map's own edges), so the coastline goes on a little past the map as it is panned
    x0, x1 = float(np.nanmin(lon)), float(np.nanmax(lon))
    y0, y1 = float(np.nanmin(lat)), float(np.nanmax(lat))
    pad_x, pad_y = (max((x1 - x0) * 0.25, 0.05), max((y1 - y0) * 0.25, 0.05)) if pad else (0.0, 0.0)
    x0, x1, y0, y1 = x0 - pad_x, x1 + pad_x, max(y0 - pad_y, -90), min(y1 + pad_y, 90)
    scale = scale or coastline_scale(lon, lat)
    # the longitudes of Natural Earth's (-180 to 180) that the map shows, and how far each part is moved
    parts = [(max(x0, -180), min(x1, 180), 0)]
    if x1 > 180:
        parts.append((max(x0 - 360, -180), min(x1 - 360, 180), 360))
    if x0 < -180:
        parts.append((max(x0 + 360, -180), min(x1 + 360, 180), -360))
    xs, ys = [], []
    try:
        for low, high, shift in parts:
            if high <= low:
                continue
            coast_x, coast_y = natural_earth_coastline((low, high), (y0, y1), scale)
            if len(coast_x):
                xs += [coast_x + shift, [np.nan]]
                ys += [coast_y, [np.nan]]
    except Exception as error:  # noqa: BLE001 - told to the user
        return None, [f"{COAST_FAILED} (cartopy downloads it the first time): {error}"]
    if not xs:
        return None, []
    import holoviews as hv

    line = (np.concatenate(xs)[:-1], np.concatenate(ys)[:-1])
    return hv.Path(line, kdims=[x, y]).opts(color="#111827", line_width=1.2), []


def mesh_coastline(mesh, x, y):
    """The Natural Earth coastline over a map of an FVCOM mesh, whose axes
    are x and y (longitude and latitude) (coastline_overlay). Returns
    (overlay or None, notes)."""
    if mesh.cartesian:
        return None, ["The mesh is in metres, not longitude and latitude, so there is no coastline."]
    return coastline_overlay(mesh.x, mesh.y, x, y, coastline_scale(mesh.x, mesh.y))


def frame_aspect(x_range, y_range, axes):
    """The height / width the map's frame needs for its x and y distances to
    be on one scale: axes "lonlat" (a degree of longitude is cos(latitude) of
    a degree of latitude, at the map's middle latitude), "metres", or
    anything else (the grid's indices), which have no distances: None."""
    if axes not in ("lonlat", "metres"):
        return None
    (x0, x1), (y0, y1) = x_range, y_range
    xspan, yspan = abs(float(x1) - float(x0)), abs(float(y1) - float(y0))
    if not (np.isfinite(xspan) and np.isfinite(yspan)) or xspan == 0 or yspan == 0:
        return None
    if axes == "lonlat":
        middle = np.clip((float(y0) + float(y1)) / 2, -89, 89)
        xspan *= np.cos(np.radians(middle))
    return yspan / xspan


# the name of the layer of a map that the page marks a cell in (see _marked), and of its source; and of the one it has a
# cross in, where the pointer is on a map linked to it
MARK = "vw-mark"
CROSS = "vw-cross"


def _marked(figure):
    """An empty layer on top of a map, in which the page rings the cell that
    was clicked: a white ring under a dark one, seen on any colour."""
    from bokeh.models import ColumnDataSource, HoverTool

    # the tooltips are of the map alone
    for tool in figure.select(type=HoverTool):
        if tool.renderers == "auto":
            tool.renderers = [renderer for renderer in figure.renderers if hasattr(renderer, "data_source")]
    source = ColumnDataSource({"x": [], "y": []}, name=MARK)
    for colour, width in (("#ffffff", 5), ("#0b2530", 2)):
        figure.scatter(
            "x", "y", source=source, size=15, fill_color=None, line_color=colour, line_width=width, level="overlay",
        )
    cross = ColumnDataSource({"x": [], "y": []}, name=CROSS)
    for colour, width in (("#ffffff", 4), ("#0b2530", 1.5)):
        figure.scatter("x", "y", source=cross, size=17, marker="cross", line_color=colour, line_width=width, level="overlay")


def _render(plot, axes=None, mark=False):
    """The figure as a json_item, with "aspect": its frame's height / width
    (frame_aspect), which the page sizes the frame by, or None to fill the
    space, "axes", what they are (viewer_cells), and "extent", from where to where they go (x, then y). With mark, it has the layer the page marks a cell in (_marked)."""
    import holoviews as hv
    from bokeh.embed import json_item
    from bokeh.models import BoxZoomTool

    figure = hv.render(plot, backend="bokeh")
    if mark:
        _marked(figure)
    figure.sizing_mode = "stretch_both"
    figure.toolbar.logo = None
    aspect = None
    try:
        aspect = frame_aspect((figure.x_range.start, figure.x_range.end), (figure.y_range.start, figure.y_range.end), axes)
    except (AttributeError, TypeError, ValueError):
        pass
    if aspect is not None:
        # a zoomed box keeps the frame's proportions
        for tool in figure.select(type=BoxZoomTool):
            tool.match_aspect = True
    item = json_item(figure)
    item["aspect"] = aspect
    item["axes"] = axes
    item["extent"] = None
    try:
        item["extent"] = [float(end) for end in (figure.x_range.start, figure.x_range.end, figure.y_range.start, figure.y_range.end)]
    except (AttributeError, TypeError, ValueError):
        pass
    return item


def colour_limits(values, vmin=None, vmax=None, log=False):
    """The colour scale's limits, and whether it is symmetric about 0: the
    limits given, or the values' range, made symmetric about 0 when it spans
    it (as ncplot's _get_color_limits), unless it hardly does: one side less
    than SLIGHT of the other (a few cells of a sea floor above the sea, or a
    nutrient's rounding below 0) would leave half the colours unused."""
    finite = np.asarray(values, dtype="float64")
    finite = finite[np.isfinite(finite)]
    if log:
        finite = finite[finite > 0]
    low = float(finite.min()) if finite.size else 0.0
    high = float(finite.max()) if finite.size else 1.0
    if vmin is not None and vmax is not None:
        return (float(vmin), float(vmax)), False
    if vmin is not None:
        return (float(vmin), max(high, float(vmin))), False
    if vmax is not None:
        return (min(low, float(vmax)), float(vmax)), False
    if low < 0 < high and not log and min(-low, high) >= SLIGHT * max(-low, high):
        top = max(-low, high)
        return (-top, top), True
    if low == high:
        return (low - 0.5, high + 0.5) if low == 0 else (low * 0.99, high * 1.01) if low > 0 else (low * 1.01, high * 0.99), False
    return (low, high), False


def ends(values):
    """The least, the greatest and the least positive value of an array (none, if it has none): all that a colour scale
    is made from (colour_limits)."""
    finite = np.asarray(values, dtype="float64")
    finite = finite[np.isfinite(finite)]
    positive = finite[finite > 0]
    return [float(value) for value in (*((finite.min(), finite.max()) if finite.size else ()), *((positive.min(),) if positive.size else ()))]


def palettes():
    """The colours of the two maps a scale has where none is picked, for the page to change between as the area shown does."""
    from holoviews.plotting.util import process_cmap

    return {"sequential": process_cmap("viridis", 256), "diverging": process_cmap("RdBu_r", 256)}


def _repeated_coordinates(lons, lats):
    """Whether cells share a longitude and latitude: the 0s (or fill values)
    a model writes at land cells, which put those cells on top of one
    another (ncplot's change_coords, which looks for a value far more common
    than any other; here any pair of cells in one place is enough, as a
    quadmesh is pulled out of shape by one)."""
    pairs = pd.DataFrame({"lon": np.asarray(lons).ravel(), "lat": np.asarray(lats).ravel()})
    return bool(pairs.duplicated().any())


def _uneven(values):
    values = np.asarray(values, dtype="float64")
    if values.size < 3:
        return False
    steps = np.abs(np.diff(values))
    if steps.min() == 0:
        return True
    return steps.max() / steps.min() > 1.001


def _evened(values):
    """The evenly spaced positions that values are of, each within AXIS_TOLERANCE of a cell (they can be a little off:
    float32, or packed, in the file), or None if they are not."""
    values = np.asarray(values, dtype="float64")
    if values.size < 2 or not np.all(np.isfinite(values)):
        return None
    even = np.linspace(values[0], values[-1], values.size)
    step = abs(even[1] - even[0])
    return even if step > 0 and np.abs(values - even).max() <= AXIS_TOLERANCE * step else None


def _rising_or_falling(values):
    steps = np.diff(np.asarray(values, dtype="float64"))
    return bool(np.all(steps > 0) or np.all(steps < 0))


def _thin(data, limit):
    cells = int(np.prod(data.shape))
    if cells <= limit:
        return data, 1
    stride = int(np.ceil(np.sqrt(cells / limit)))
    return data.isel({dim: slice(None, None, stride) for dim in data.dims}), stride


def coastline_scale(lon, lat, values=None):
    """ncplot's get_coastline: the resolution of the coastline for an extent:
    that of the cells with values, if values (of the same shape) are given."""
    lon, lat = np.asarray(lon, dtype="float64"), np.asarray(lat, dtype="float64")
    if values is not None:
        valid = np.isfinite(np.asarray(values, dtype="float64"))
        if valid.shape == lon.shape == lat.shape and valid.any():
            lon, lat = lon[valid], lat[valid]
    area = (np.nanmax(lon) - np.nanmin(lon)) * (np.nanmax(lat) - np.nanmin(lat)) / 360**2
    if area < 0.0016:
        return "10m"
    if area < 0.25:
        return "50m"
    return "110m"


def _without_grid_mapping(data):
    """data without what rioxarray reads a crs from: a grid_mapping attribute
    or encoding, and the coordinates of a crs (spatial_ref, crs)."""
    data = data.drop_vars([key for key in data.coords if key in ("spatial_ref", "crs")])
    data = data.copy()
    data.attrs = {key: value for key, value in data.attrs.items() if key != "grid_mapping"}
    data.encoding = {key: value for key, value in data.encoding.items() if key != "grid_mapping"}
    # rioxarray (newer versions look in more places) must find no crs: a coordinate's attributes
    # (crs_wkt, spatial_ref, grid_mapping) and encoding go too
    for name in data.coords:
        data[name].attrs = {key: value for key, value in data[name].attrs.items()
                            if key not in ("grid_mapping", "crs_wkt", "spatial_ref", "crs")}
        data[name].encoding = {key: value for key, value in data[name].encoding.items() if key != "grid_mapping"}
    return data


def mesh_image(data, about, mesh):
    """A slice of a variable on an FVCOM mesh (one value for each node or
    element) as a 2-D DataArray on the mesh's Raster (see oceanval.viewer_mesh),
    with the about that draws it: its axes as longitude and latitude, or x
    and y in metres. Also the note saying so."""
    raster = mesh.raster()
    image = raster.image(np.asarray(data.values).ravel(), about["mesh"])
    y, x = ("y", "x") if mesh.cartesian else ("lat", "lon")
    drawn = xr.DataArray(image, dims=(y, x), coords={y: raster.y_axis, x: raster.x_axis}, name=data.name)
    about = dict(about, horizontal=[y, x], lon=x, lat=y)
    where = "nodes, shaded across each triangle" if about["mesh"] == "node" else "elements, each filling its triangle"
    note = (
        f"FVCOM's mesh of {mesh.nodes:,} nodes and {mesh.elements:,} triangles, the values on its {where}, "
        f"drawn on a grid of {raster.shape[1]} by {raster.shape[0]}."
    )
    return drawn, about, note


def faces_image(data, about, mesh, on):
    """mesh_image for a slice of a variable on a mesh the UGRID conventions describe (a viewer_places.FaceMesh): on, "node"
    or "face", is what of it the values are on."""
    raster = mesh.raster()
    values = np.asarray(data.values).ravel()
    image = raster.image(values, "node") if on == "node" else raster.image(values[mesh.faces], "nele")
    y, x = ("y", "x") if mesh.cartesian else ("lat", "lon")
    drawn = xr.DataArray(image, dims=(y, x), coords={y: raster.y_axis, x: raster.x_axis}, name=data.name)
    where = "nodes, shaded across each triangle" if on == "node" else "cells, each filled with its value"
    note = (
        f"The mesh of {mesh.nodes:,} nodes and {mesh.count:,} cells, the values on its {where}, drawn on a grid of "
        f"{raster.shape[1]} by {raster.shape[0]}."
    )
    if mesh.cartesian:
        note += " It is in metres, and its files do not say on what map projection, so there is no coastline."
    return drawn, dict(about, horizontal=[y, x], lon=x, lat=y), note


def needs_raster(lons, lats, values):
    """Whether a grid at lons, lats is drawn on a regular grid (see
    oceanval.viewer_grid): an unstructured grid (1-D, cells along one
    dimension), one in tiles (3-D), or one with 2-D longitudes and latitudes, unless it is one
    cell wide (or _on_axes has put it on 1-D ones)."""
    if lons.ndim == lats.ndim == values.ndim and lons.ndim in (1, 3):
        return lons.shape == lats.shape == values.shape
    return lons.ndim == 2 and lons.shape == lats.shape and min(lons.shape) > 1


def _on_axes(data, lon, lat):
    """data with 1-D longitudes and latitudes in place of its 2-D ones, where
    those are of a regular grid (NEMO's AMM7): the longitude changes, evenly,
    along one dimension only and the latitude along the other, each cell
    within AXIS_TOLERANCE of a cell of its place (what float32 rounds). As it was if not."""
    if data.ndim != 2 or data[lon].ndim != 2 or data[lat].ndim != 2 or min(data.shape) < 2:
        return data
    for x_dim, y_dim in (data.dims, data.dims[::-1]):
        places = {}
        for key, along, across in ((lon, x_dim, y_dim), (lat, y_dim, x_dim)):
            found = np.asarray(data[key].transpose(across, along).values, dtype="float64")
            even = np.linspace(found[0, 0], found[0, -1], found.shape[1])
            step = abs(even[1] - even[0])
            # (not finite, or all in one place: False)
            if not (step > 0 and np.abs(found - even).max() <= AXIS_TOLERANCE * step):
                break
            places[key] = (along, even, data[key].attrs)
        else:
            return data.drop_vars([lon, lat]).assign_coords(places)
    return data


def cells_image(data, lon, lat):
    """data (a slice with coordinates lon and lat) drawn on a regular
    longitude-latitude grid, as (DataArray on lat, lon, note, its
    viewer_cells), when it needs it (needs_raster) and its cells can be
    placed; else None."""
    lons, lats = np.asarray(data[lon].values), np.asarray(data[lat].values)
    if lons.ndim > 1 and data[lat].dims != data.dims:
        data = data.transpose(*data[lat].dims)
    values = np.asarray(data.values)
    if not needs_raster(lons, lats, values) or (lons.shape != values.shape):
        return None
    try:
        raster = viewer_grid.raster_for(lons, lats)
    except ValueError:
        return None
    # a grid whose coordinates leave out many of its cells with values is drawn by its indices
    if raster.placed_share(values) < 0.9:
        return None
    image = xr.DataArray(
        raster.image(values), dims=("lat", "lon"),
        coords={"lat": raster.y_axis, "lon": raster.x_axis}, name=data.name,
    )
    shape = " by ".join(f"{size:,}" for size in lons.shape)
    kind = "unstructured grid" if lons.ndim == 1 else "grid"
    if lons.ndim == 3:
        shape = f"{lons.shape[0]} tiles of {' by '.join(f'{size:,}' for size in lons.shape[1:])}"
    note = (
        f"The {kind}'s {shape} cells are drawn on a regular {raster.step:.3g}° longitude-latitude grid, "
        "each point taking the value of the cell it is in."
    )
    return image, note, viewer_cells.RasterCells(data.dims, raster, values)


def _grid_coastline(data, x, y, kind, frame=None):
    """The coastline over a map of data on longitudes x and latitudes y (an
    image's 1-D axes, or a quadmesh's 1-D or 2-D coordinates), to the map's own
    edges, at the scale of the extent of the cells with values (coastline_overlay).
    frame: what the map shows instead of its own edges (see draw_map)."""
    if not has_cartopy():
        return None, ["Coastlines need cartopy installed."]
    if frame is not None:
        return coastline_overlay(frame[:2], frame[2:], x, y, pad=False)
    lons = data[x].broadcast_like(data).transpose(*data.dims).values
    lats = data[y].broadcast_like(data).transpose(*data.dims).values
    valued = np.isfinite(data.values)
    scale = coastline_scale(lons, lats, np.where(valued, 1.0, np.nan)) if valued.any() else "110m"
    if kind == "image" and data[x].ndim == 1 and data[x].size > 1 and data[y].size > 1:
        # an image's cells reach half a cell past its outer points
        half_x = abs(float(data[x][1] - data[x][0])) / 2
        half_y = abs(float(data[y][1] - data[y][0])) / 2
        edges_x = [float(data[x].min()) - half_x, float(data[x].max()) + half_x]
        edges_y = [float(data[y].min()) - half_y, float(data[y].max()) + half_y]
    else:
        edges_x, edges_y = [np.nanmin(lons), np.nanmax(lons)], [np.nanmin(lats), np.nanmax(lats)]
    return coastline_overlay(edges_x, edges_y, x, y, scale, pad=False)


def _ordinal(number):
    """1st, 2nd, 3rd, 4th, ..., 11th, 12th, 13th, ..., 21st."""
    if 10 <= number % 100 <= 20:
        return f"{number}th"
    return f"{number}" + {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


def _one_wide(data, lon, lat):
    """A slice one cell wide (a section, or a single cell) with 2-D longitudes
    and latitudes, as HoloViews can draw it: its one row first, and, where
    either coordinate is the same all along it, on 1-D ones."""
    data = data.transpose(*sorted(data.dims, key=data.sizes.get))
    short, long = data.dims
    lons, lats = (data[key].transpose(short, long).values[0] for key in (lon, lat))
    if np.ptp(lons) == 0:
        places = {lon: (short, lons[:1]), lat: (long, lats)}
    elif np.ptp(lats) == 0:
        places = {lon: (long, lons), lat: (short, lats[:1])}
    else:
        return data
    return data.drop_vars([lon, lat]).assign_coords(places)


class _Layout(NamedTuple):
    """How a 2-D slice is drawn: the values drawn, with the coordinates they are drawn at, the names of its x and y,
    "image" or "quadmesh", its viewer_cells, and notes."""

    data: xr.DataArray
    x: str
    y: str
    kind: str
    cells: object
    notes: list


def _lay_out(data, about, name, mesh=None):
    """The _Layout of a 2-D slice (see draw_map)."""
    notes = []
    cells = None
    if about.get("mesh"):
        cells = viewer_cells.MeshCells(about["mesh"], mesh.raster())
        data, about, note = mesh_image(data, about, mesh)
        notes.append(note)
    elif about.get("faces") and mesh is not None:
        dim, on = about["cells"], about["faces"]["on"]
        cells = viewer_cells.FaceCells(dim, mesh.raster(), on)
        data, about, note = faces_image(data.transpose(dim, ...), about, mesh, on)
        notes.append(note)
    # a grid can be one cell wide (a zonal mean, a section, a model of one water column)
    extra = [dim for dim in data.dims if data.sizes[dim] == 1 and dim not in about["horizontal"]]
    data = data.squeeze(extra, drop=True).astype("float64")
    data.name = name
    lon, lat = about.get("lon"), about.get("lat")
    if lon not in data.coords or lat not in data.coords:
        lon = lat = None
    if about.get("nominal"):
        notes.append(NOMINAL)
    if lon is not None:
        data = _on_axes(data, lon, lat)
    drawn = cells_image(data, lon, lat) if lon is not None else None
    if drawn is not None:
        data, note, cells = drawn
        notes.append(note)
        lon, lat = "lon", "lat"
    elif about.get("cells") and cells is None:
        raise ValueError("The grid's longitudes and latitudes cannot place its cells, so it cannot be drawn.")
    y_dim, x_dim = about["horizontal"][-2:] if drawn is None else ("lat", "lon")
    kind, axes, limit = "image", "lonlat", MAX_PIXELS
    one_wide = 1 in data.shape
    if one_wide and lon is not None and data[lon].ndim == data[lat].ndim == 2:
        data = _one_wide(data, lon, lat)
    if lon is not None:
        lons, lats = np.asarray(data[lon].values), np.asarray(data[lat].values)
        if lons.ndim == 1 and lats.ndim == 1:
            # a regular lon-lat grid is an image; an uneven one a quadmesh (which spread makes an image of)
            x, y = lon, lat
            for key, values in ((lon, lons), (lat, lats)):
                if _uneven(values):
                    even = _evened(values)
                    if even is None:
                        kind = "quadmesh"
                    else:
                        limit = MAX_EVENED
                        data = data.assign_coords({key: (data[key].dims, even, data[key].attrs)})
            if data[lat].dims[0] != data.dims[0]:
                data = data.transpose(data[lat].dims[0], data[lon].dims[0])
        elif not np.all(np.isfinite(lons)) or not np.all(np.isfinite(lats)) or _repeated_coordinates(lons, lats):
            # cells the coordinates cannot place: the grid's own indices (ncplot's change_coords)
            lon = lat = None
            notes.append("The longitudes and latitudes cannot place every cell, so the grid's own indices are shown.")
        else:
            x, y = lon, lat
            kind = "quadmesh"
    if lon is None:
        data = data.drop_vars([key for key in data.coords if key not in data.dims])
        data = data.assign_coords({dim: np.arange(data.sizes[dim]) for dim in data.dims})
        data = data.transpose(y_dim, x_dim)
        x, y = x_dim, y_dim
        kind, axes = "image", None
    if one_wide:
        # HoloViews cannot tell how wide the one cell of an image is, and makes that of a mesh 1 wide
        kind = "quadmesh"
    data, stride = (data, 1) if _spreads(data, x, y, kind) else _thin(data, MAX_QUADS if kind == "quadmesh" else limit)
    if stride > 1:
        notes.append(f"Every {_ordinal(stride)} cell is shown, as the grid is large.")
    if cells is None and data[x].ndim == 1:
        cells = viewer_cells.AxisCells(data.dims, data[y].values, data[x].values, kind == "image", stride, axes)
    elif cells is None:
        across, up = (data[axis].transpose(*data.dims).values for axis in (x, y))
        cells = viewer_cells.QuadCells(data.dims, across, up, stride)
    if data[x].ndim == data[y].ndim == 1:
        # HoloViews takes 1-D coordinates only from dimensions of their own names
        data = data.swap_dims({data[axis].dims[0]: axis for axis in (x, y) if data[axis].dims[0] != axis})
    return _Layout(data, x, y, kind, cells, notes)


def _spreads(data, x, y, kind):
    """Whether a map is a rectilinear mesh that spread makes an image of."""
    return (
        kind == "quadmesh" and min(data.shape) > 1 and data[x].ndim == data[y].ndim == 1
        and _rising_or_falling(data[x].values) and _rising_or_falling(data[y].values)
    )


def spread(layout):
    """layout, or, if it is a mesh of unevenly spaced rows or columns (a Mercator grid's latitudes), an image of it: a
    browser draws a mesh's cells one by one, with a pale line round each. Each pixel has the value of the cell it is in."""
    data, x, y = layout.data, layout.x, layout.y
    if not _spreads(data, x, y, layout.kind):
        return layout
    pixels, taken = {}, {}
    for axis in (x, y):
        centres = data[axis].values
        pixels[axis], taken[axis] = viewer_cells.even_pixels(centres, _evened(centres) is not None)
    cells = viewer_cells.PixelCells(
        layout.cells, pixels[x], pixels[y], data[x].values[taken[x]], data[y].values[taken[y]],
    )
    image = xr.DataArray(
        data.transpose(y, x).values[np.ix_(taken[y], taken[x])], dims=(y, x),
        coords={y: (y, pixels[y], data[y].attrs), x: (x, pixels[x], data[x].attrs)}, name=data.name, attrs=data.attrs,
    )
    return layout._replace(data=image, kind="image", cells=cells)


def moved_to(layout, centre):
    """layout with its longitudes about the longitude centre, moved by whole turns: those of an image or a rectilinear
    mesh each on its own, so that a map of 0 to 360 is one of -180 to 180; those of a curvilinear mesh, whose cells must
    stay beside each other, all together. As it was if it is on them already, or is not on longitudes."""
    data, x = layout.data, layout.x
    if centre is None or layout.cells.axes != "lonlat" or x not in data.coords:
        return layout
    lons = np.asarray(data[x].values, dtype="float64")
    if lons.ndim == 1:
        turns = 360 * np.floor((centre + 180 - lons) / 360)
        gaps = np.diff(np.sort(lons + turns))
        if gaps.size and gaps.max() > 3 * np.median(gaps):
            # part of the globe, which would come apart
            turns = np.full(lons.shape, 360 * np.round((centre - (lons.min() + lons.max()) / 2) / 360))
    else:
        turns = 360 * np.round((centre - (np.nanmin(lons) + np.nanmax(lons)) / 2) / 360)
    if not np.any(turns):
        return layout
    data = data.assign_coords({x: (data[x].dims, lons + turns, data[x].attrs)})
    kind = layout.kind
    if lons.ndim == 1:
        data = data.sortby(x)
        # what were its two ends meet in the middle, not always a cell apart
        if kind == "image" and _uneven(data[x].values):
            kind = "quadmesh"
    return layout._replace(data=data, kind=kind, cells=viewer_cells.MovedCells(layout.cells, centre))


def middle_longitude(data, about, name, mesh=None):
    """The longitude half way across a map (see draw_map), for moved_to, or None if it is not on longitudes."""
    layout = _lay_out(data, about, name, mesh)
    if layout.cells.axes != "lonlat" or layout.x not in layout.data.coords:
        return None
    lons = layout.data[layout.x].values
    return float((np.nanmin(lons) + np.nanmax(lons)) / 2)


def cells_of(data, about, name, mesh=None, centre=None):
    """The viewer_cells of a map (see draw_map), which is not drawn."""
    return spread(moved_to(_lay_out(data, about, name, mesh), centre)).cells


def values_in(data, about, name, box, mesh=None, centre=None):
    """The values a map (see draw_map) has in box (west, east, south, north, in its own coordinates): those of the pixels
    any of which is in it, as valuesShown has them in oceanval_app.html."""
    data, x, y, *_ = spread(moved_to(_lay_out(data, about, name, mesh), centre))
    if data[x].ndim != 1 or data[y].ndim != 1 or 1 in data.shape:
        # not an image: the page does not change its colours
        return data.values
    inside = {}
    for axis, low, high in ((x, *box[:2]), (y, *box[2:])):
        centres = data[axis].values
        half = abs(centres[-1] - centres[0]) / (len(centres) - 1) / 2 * (1 - 2e-6)
        inside[axis] = (centres + half > low) & (centres - half < high)
    return data.transpose(y, x).values[np.ix_(inside[y], inside[x])]


def map_plot(data, about, name, **options):
    """The map of a 2-D slice (see draw_map, whose options they are), as (json_item, notes, the colour scale's limits)."""
    return draw_map(data, about, name, **options)[:3]


def draw_map(data, about, name, cmap=None, vmin=None, vmax=None, log=False, coast=False, mesh=None, mark=False, centre=None,
             frame=None):
    """The map of a 2-D slice (see viewer_catalogue.Catalogue.field), as (json_item, with
    its frame's "aspect" (see _render), notes, the colour scale's limits, which cell of the grid is where on it (see
    viewer_cells)). A slice of a variable on an FVCOM mesh is drawn as an image of the mesh (mesh_image), and needs its
    mesh. mark: with the layers the page marks a cell in (_marked). centre: the longitude its own are moved to be about
    (moved_to). frame: the longitudes and latitudes (west, east, south, north) it shows if not its own, as one of
    several maps of different areas that are to stay in one place."""
    import hvplot.xarray  # noqa: F401 - registers .hvplot

    data, x, y, kind, cells, notes = spread(moved_to(_lay_out(data, about, name, mesh), centre))
    (low, high), symmetric = colour_limits(data.values, vmin, vmax, log)
    if log and high <= 0:
        log = False
        notes.append("There are no positive values, so the scale is not logarithmic.")
    if log and low <= 0:
        # (one above 0 is kept: maps on one scale have the same, whatever each has)
        low = np.nanmin(np.where(data.values > 0, data.values, np.nan))
    colour = cmap or ("RdBu_r" if symmetric else "viridis")
    # no title (an empty one: holoviews would make one from the slice's time or level): what it said is on
    # the page (the variable, the time, the units), and nothing beside the colour bar (clabel "" : hvplot would
    # otherwise name it after the variable)
    options = dict(
        x=x, y=y, cmap=colour, clim=(low, high), logz=log, title="",
        tools=["hover"], responsive=True, colorbar=True, clabel="",
        # the axes are clean: no labels, numbers or ticks (hover still gives the position)
        xaxis=None, yaxis=None,
    )
    # no grid mapping for hvplot to find (through rioxarray) a crs in and project the map by: its axes are as they are
    data = _without_grid_mapping(data)
    if data.name in data.coords:
        # (a mesh file's own lat, say: hvplot needs another name for it than its axis')
        data = data.rename(f"{data.name}_value")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        draw = data.hvplot.quadmesh if kind == "quadmesh" else data.hvplot.image
        plot = draw(**options)
        # every coastline is drawn over the map in its own axes (coastline_overlay), never by geoviews, whose
        # shared coastline, once one map has been drawn, refuses many of the maps after it
        if coast and about.get("mesh") and not isinstance(cells, viewer_cells.MovedCells):
            line, coast_notes = mesh_coastline(mesh, x, y)
        elif coast and cells.axes == "lonlat":
            line, coast_notes = _grid_coastline(data, x, y, kind, frame)
        else:
            line, coast_notes = None, []
        if line is not None:
            plot = (plot * line).opts(responsive=True)
        notes += coast_notes
    # a strip one cell wide fills the space there is: in proportion, it would be a line
    item = _render(plot, None if 1 in data.shape else cells.axes, mark)
    if frame is not None:
        item.update(extent=[float(end) for end in frame], aspect=frame_aspect(frame[:2], frame[2:], "lonlat"))
    return item, notes, [float(low), float(high)], cells
