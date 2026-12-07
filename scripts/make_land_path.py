"""Write oceanval/data/land_path.txt: the land as one SVG path, for the small maps the
oceanval window draws itself (the named transect sections on the transects page).

The land is the bundled world borders (oceanval.pyplots.world_map), joined into one
shape, simplified to TOLERANCE degrees, with islands smaller than MIN_AREA square
degrees left out, so that the page holds about 35 kB of it. Each point is written
as "lon -lat" to one decimal place: x is the longitude and y the latitude turned
upside down, as a map has north at the top. Holes (lakes and inland seas) are not
kept. The window fills it without an outline, so there are no coastlines.

Run it again only if the borders change: python scripts/make_land_path.py
"""

import importlib.resources

from shapely.ops import unary_union

from oceanval.pyplots import world_map

TOLERANCE = 0.5
MIN_AREA = 2.0


def land_path():
    """The land as the "d" of an SVG path, in degrees."""
    land = unary_union([shape.buffer(0) for shape in world_map().geometry])
    simple = land.simplify(TOLERANCE, preserve_topology=True)
    shapes = simple.geoms if hasattr(simple, "geoms") else [simple]
    parts = []
    for shape in shapes:
        if shape.area < MIN_AREA:
            continue
        points = list(shape.exterior.coords)[:-1]
        parts.append("M" + "L".join(f"{lon:.1f} {-lat:.1f}" for lon, lat in points) + "Z")
    return "".join(parts)


if __name__ == "__main__":
    path = importlib.resources.files("oceanval").joinpath("data/land_path.txt")
    with open(str(path), "w") as file:
        file.write(land_path() + "\n")
    print(f"Wrote {path}")
