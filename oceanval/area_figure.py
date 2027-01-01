"""The figures on the report's page of how spatial means are calculated (mean_method.PAGE): how the area of a cell is estimated from the
centres of its neighbours (draw, see oceanval.cell_areas), and what the area of a cell of FVCOM's mesh is (draw_mesh).

Each is of a cell of the model's own grid, which cell_areas.example or fvcom.example found as the mean was worked out, or, if there was
none, of a generic grid, which the figure and its caption say."""

import matplotlib.pyplot as plt
import numpy as np

TEAL, ORANGE, GREY, INK, LINE = "#0f7c7c", "#c2570c", "#8a8a8a", "#1d1d1f", "#c8c8c8"
RADIUS_KM = 6371.0


def _generic():
    """The centres of the cells of a grid that is turned and stretched."""
    rows, columns = np.mgrid[-2:3, -2:3].astype(float)
    return np.stack(
        [columns + 0.16 * rows + 0.05 * columns**2, rows * (1 + 0.05 * columns) - 0.14 * columns + 0.05 * rows**2], axis=-1)


def centres(example):
    """The centres of the cells of example (see cell_areas.example), in km east and north of the one in the middle: on the plane that
    touches the globe there."""
    lon, lat = np.radians(np.asarray(example["lon"], dtype=float)), np.radians(np.asarray(example["lat"], dtype=float))
    lon0, lat0 = lon[2, 2], lat[2, 2]
    east = np.cos(lat) * np.sin(lon - lon0)
    north = np.sin(lat) * np.cos(lat0) - np.cos(lat) * np.sin(lat0) * np.cos(lon - lon0)
    return RADIUS_KM * np.stack([east, north], axis=-1)


def sides(places, j=2, i=2):
    """The two sides of a cell: half the step from the neighbour before it to the one after, along its row and along its column."""
    return (places[j, i + 1] - places[j, i - 1]) / 2, (places[j + 1, i] - places[j - 1, i]) / 2


def _corners(places, j, i):
    a, b = sides(places, j, i)
    return places[j, i] + np.array([-a - b, a - b, a + b, b - a]) / 2


def draw(example=None):
    """The figure, for example, or a generic grid if there is none."""
    places = centres(example) if example else _generic()
    a, b = sides(places)
    corners = [_corners(places, j, i) for j in range(1, 4) for i in range(1, 4)]
    low, high = np.min(corners, axis=(0, 1)), np.max(corners, axis=(0, 1))
    middle, reach = (low + high) / 2, 0.56 * (high - low).max()

    def arrow(ax, start, end, colour):
        ax.annotate("", end, start, arrowprops={"arrowstyle": "-|>", "color": colour, "lw": 2, "shrinkA": 0, "shrinkB": 0}, zorder=4)

    def label(ax, text, at, towards, far, colour=INK, size=12):
        # far points from at, in the direction of towards
        ax.annotate(
            text, at, far * towards / np.linalg.norm(towards), textcoords="offset points", fontsize=size, color=colour, ha="center",
            va="center", zorder=6)

    fig, axes = plt.subplots(1, 2, figsize=(9, 4.9), layout="constrained")
    for ax in axes:
        ax.plot(*places[1:4, 1:4].reshape(-1, 2).T, "o", color=GREY, ms=6, zorder=3)
        ax.plot(*places[2, 2], "o", color=INK, ms=8, zorder=5)
        ax.set(aspect="equal", xlim=(middle[0] - reach, middle[0] + reach), ylim=(middle[1] - reach, middle[1] + reach))
        ax.axis("off")

    axes[0].set_title("1. The steps between the neighbours", fontsize=11, color=INK)
    arrow(axes[0], places[2, 1], places[2, 3], TEAL)
    arrow(axes[0], places[1, 2], places[3, 2], ORANGE)
    label(axes[0], r"$\mathbf{p}_{j,i}$", places[2, 2], a / np.linalg.norm(a) + b / np.linalg.norm(b), 24)
    label(axes[0], r"$\mathbf{p}_{j,i-1}$", places[2, 1], -a, 24)
    label(axes[0], r"$\mathbf{p}_{j,i+1}$", places[2, 3], a, 24)
    label(axes[0], r"$\mathbf{p}_{j-1,i}$", places[1, 2], -b, 20)
    label(axes[0], r"$\mathbf{p}_{j+1,i}$", places[3, 2], b, 20)

    axes[1].set_title("2. Half of each step makes the cell", fontsize=11, color=INK)
    for number, each in enumerate(corners):
        if number != 4:
            axes[1].fill(*each.T, facecolor="none", edgecolor=LINE, lw=1, zorder=1)
    cell = corners[4]
    axes[1].fill(*cell.T, facecolor=TEAL, alpha=0.18, zorder=2)
    axes[1].fill(*cell.T, facecolor="none", edgecolor=INK, lw=1, zorder=2)
    arrow(axes[1], cell[0], cell[1], TEAL)
    arrow(axes[1], cell[0], cell[3], ORANGE)
    label(axes[1], r"$\mathbf{a}$", cell[:2].mean(axis=0), -b, 13, TEAL, 14)
    label(axes[1], r"$\mathbf{b}$", cell[[0, 3]].mean(axis=0), -a, 13, ORANGE, 14)
    label(axes[1], r"$A_{j,i}$", places[2, 2], a / np.linalg.norm(a) + b / np.linalg.norm(b), 22, size=13)
    if not example:
        fig.suptitle("Generic example: not this model's grid", fontsize=11, color=INK, fontweight="bold")
    return fig


def _place(lon, lat):
    return f"{abs(lat):.2f}°{'N' if lat >= 0 else 'S'}, {abs(lon):.2f}°{'E' if lon >= 0 else 'W'}"


def caption(example=None, of=""):
    """What the figure shows. of says whose grid example is of, such as "Temperature"."""
    text = (
        " Dots are the centres of cells. Left: the steps from the neighbour before the cell to the one after, along its row (teal) and "
        "along its column (orange). Right: half of each step is a side of the cell, and the shaded parallelogram is its area. The cells "
        "around it, in grey, are made in the same way."
    )
    if not example:
        return "How the area of a cell is estimated. **This is a generic example, not this model's grid.**" + text
    along, up = (np.linalg.norm(side) for side in sides(centres(example)))
    return (
        f"How the area of a cell is estimated, for one cell of the model's own grid ({of}), near the middle of the cells with values: the one "
        f"at {_place(example['lon'][2][2], example['lat'][2][2])}. Its sides are {along:.3g} km and {up:.3g} km long, and its area "
        f"is {example['area_km2']:,.3g} km<sup>2</sup>. North is up." + text
    )


def _generic_mesh(part):
    """A mesh of triangles about a node, as fvcom.example gives one, but its places in no units."""
    turn = np.radians([10, 65, 130, 185, 250, 310])
    inner = np.stack([np.cos(turn), np.sin(turn)], axis=-1) * np.array([1.0, 1.15, 0.9, 1.1, 1.0, 1.2])[:, None]
    outer = np.stack([np.cos(turn + 0.5), np.sin(turn + 0.5)], axis=-1) * 2
    triangles = [[0, i + 1, (i + 1) % 6 + 1] for i in range(6)]
    triangles += [[i + 1, (i + 1) % 6 + 1, i + 7] for i in range(6)] + [[i + 1, i + 7, (i - 1) % 6 + 7] for i in range(6)]
    return np.concatenate([[[0.0, 0.0]], inner, outer]), np.array(triangles), 0


def _mesh_places(example):
    """The nodes of example (see fvcom.example) in km from the first."""
    lon, lat = np.asarray(example["lon"], dtype=float), np.asarray(example["lat"], dtype=float)
    return RADIUS_KM * np.stack([np.radians(lon - lon[0]) * np.cos(np.radians(lat.mean())), np.radians(lat - lat[0])], axis=-1)


def control_volume(places, triangles, node):
    """The parts of the triangles around node that are its: in each, the four corners of the third nearest it, by the middle of the
    triangle and the middles of its two sides at the node."""
    parts = []
    for triangle in triangles[(triangles == node).any(axis=1)]:
        one, other = (places[each] for each in triangle if each != node)
        here = places[node]
        parts.append(np.array([here, (here + one) / 2, (here + one + other) / 3, (here + other) / 2]))
    return parts


def draw_mesh(examples):
    """The areas of FVCOM's mesh: examples is {"nele" or "node": the fvcom.example of that part, or None for a generic one}, with a
    panel for each."""
    fig, axes = plt.subplots(1, len(examples), figsize=(4.5 * len(examples) + (1 if len(examples) == 1 else 0), 4.6), layout="constrained", squeeze=False)
    for ax, (part, example) in zip(axes[0], examples.items()):
        if example:
            places, triangles, cell = _mesh_places(example), np.array(example["triangles"]), example["cell"]
        else:
            places, triangles, cell = _generic_mesh(part)
        for triangle in triangles:
            ax.fill(*places[triangle].T, facecolor="none", edgecolor=GREY, lw=0.9, zorder=2)
        if part == "nele":
            shape = places[triangles[cell]]
            ax.fill(*shape.T, facecolor=TEAL, alpha=0.25, zorder=1)
            ax.fill(*shape.T, facecolor="none", edgecolor=TEAL, lw=2.2, zorder=3)
            middle = shape.mean(axis=0)
            reach = 1.5 * np.abs(shape - middle).max()
            ax.set_title("An element: its triangle", fontsize=11, color=INK)
        else:
            parts = control_volume(places, triangles, cell)
            for each in parts:
                ax.fill(*each.T, facecolor=ORANGE, alpha=0.25, zorder=1, lw=0)
                ax.plot(*each[1:].T, color=ORANGE, lw=2.2, zorder=3)
            middle = places[cell]
            around = triangles[(triangles == cell).any(axis=1)]
            reach = 1.12 * np.abs(places[np.unique(around)] - middle).max()
            ax.set_title("A node: a third of each triangle around it", fontsize=11, color=INK)
        ax.plot(*middle, "o", color=INK, ms=8, zorder=5)
        ax.set(aspect="equal", xlim=(middle[0] - reach, middle[0] + reach), ylim=(middle[1] - reach, middle[1] + reach))
        ax.axis("off")
    if not all(examples.values()):
        fig.suptitle("Generic example: not this model's mesh", fontsize=11, color=INK, fontweight="bold")
    return fig


def mesh_caption(examples):
    """What draw_mesh shows."""
    own = all(examples.values())
    text = "The area each value is weighted by on FVCOM's mesh" + (
        ", near the middle of the model's own mesh. North is up." if own else ". **This is a generic example, not this model's mesh.**"
    ) + " The grey lines are the triangles of the mesh, and the dot is where the value is."
    words = {
        "nele": "For a value on an element, the area is that of its triangle (teal{size}).",
        "node": (
            "For a value on a node, it is a third of each triangle around the node (orange{size}), bounded by the middles of the triangles "
            "and of their sides."
        ),
    }
    for part, example in examples.items():
        size = ""
        if own:
            area = example["area_km2"]
            size = ", " + (f"{area:.3g} km<sup>2</sup>" if area >= 0.1 else f"{float(f'{area * 1e6:.3g}'):,.0f} m<sup>2</sup>") + " here"
        text += " " + words[part].format(size=size)
    return text
