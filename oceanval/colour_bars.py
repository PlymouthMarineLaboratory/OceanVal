"""The colour bars on the right of the validation report's figures, all alike.

A colour bar on the right of a figure is 80% as tall as the panels it belongs
to, centred on them, and its title is on its right, rotated to read from top
to bottom (the user's rule, 2026-12-07). nctoolkit's pub_plot makes its bar as
tall as the map's axes and panel_plot 80% of the grid's cells (cartopy keeps a
map's shape, so it is often shorter than its cell), both with the title reading
from bottom to top: bars_right puts them right. It is called on every figure
of the validation and comparison pages as it is shown (figure_code.Figures.show),
and a map's script runs it after the maps are drawn (BARS_CODE), so the script
draws the figure the page shows. The plotnine figures' bars are made so by
plotnine_figures (_bar_theme, and _drawn, which sized and draw use), their
titles wrapped by wrap_title as these are.

The script writes the functions out, so they must import everything they use.
"""

import inspect


def wrap_title(text, width):
    """A colour bar's title on lines of at most width characters as shown
    (mathtext's markup, e.g. m$^{-3}$, is not), never breaking the units in
    brackets at its end."""
    import re

    text = " ".join(str(text).split())
    name, units = text, ""
    if text.endswith(")") and " (" in text:
        name, units = text.rsplit(" (", 1)
        units = "(" + units
    lines = []
    for word in name.split() + ([units] if units else []):
        if lines and len(re.sub(r"[$^{}_\\]", "", lines[-1] + " " + word)) <= width:
            lines[-1] = lines[-1] + " " + word
        else:
            lines.append(word)
    return "\n".join(lines)


def bars_right(fig=None):
    """Make each colour bar on the right of fig (the current figure) 80% as tall
    as the axes it belongs to, centred on them, with its title rotated to read
    from top to bottom, wrapped to the length of the axes. A bar done already,
    or one along the bottom, is left as it is. Never raises."""
    import matplotlib.pyplot as plt

    fig = plt.gcf() if fig is None else fig
    try:
        bars = [
            ax for ax in fig.axes
            if getattr(ax, "_colorbar", None) is not None
            and ax._colorbar.orientation == "vertical"
            and ax.yaxis.label.get_rotation() != 270
        ]
        if len(bars) == 0:
            return
        # the layout the figure will be drawn with, kept from now on, so the bars are placed
        # against the maps as they are drawn: their aspect makes them shorter than their cells
        engine = fig.get_layout_engine()
        if engine is not None:
            engine.execute(fig)
            fig.set_layout_engine("none")
        for cax in bars:
            parents = [ax for ax in getattr(cax, "_colorbar_info", {}).get("parents", []) if ax in fig.axes]
            if len(parents) == 0:
                continue
            for ax in parents:
                ax.apply_aspect()
            boxes = [ax.get_position(original=False) for ax in parents]
            low = min(box.y0 for box in boxes)
            high = max(box.y1 for box in boxes)
            box = cax.get_position()
            cax.set_position([box.x0, low + 0.1 * (high - low), box.width, 0.8 * (high - low)])
            label = cax.yaxis.label
            if label.get_text().strip():
                # as many characters a line as fit along the maps
                length = (high - low) * fig.get_size_inches()[1] * 72
                label.set_text(wrap_title(label.get_text(), max(12, int(length / (0.55 * label.get_fontsize())))))
            label.set_rotation(270)
            label.set_verticalalignment("bottom")
    except Exception:
        return


# the functions as a script writes them out
BARS_CODE = inspect.getsource(wrap_title) + "\n\n" + inspect.getsource(bars_right)
