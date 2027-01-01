"""The oceanval window's linked maps of View simulation output: the maps of
several panels at one time, on one colour scale, in one map's longitudes and
units, and the difference between two of them (see oceanval.viewer_compare).

The page (LinkedMaps in oceanval_app.html) matches the simulations: which
variable, file type, time step and level of each goes with the first's, and
sends them as "maps", JSON of [{"viewer", "stream", "vars", "step", "level"},
...], the first of which leads: the others are put in its units and
longitudes. "difference" is JSON of the two panels' numbers, [one, two], for
one minus two. LinkedSteps is a part of oceanval.viewer_app.ViewerSteps, whose
panels and drawing it shares.
"""

import functools
import json
import threading
import traceback

import numpy as np

from oceanval import unit_display, viewer_compare, viewer_point
from oceanval.transects import format_lat, format_lon
from oceanval.viewer_plots import ends as _ends


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if np.isfinite(value) else None


def _said(reply):
    """What an endpoint answers the page with, or what went wrong, in words."""
    @functools.wraps(reply)
    def answered(self, query):
        try:
            return reply(self, query)
        except (ValueError, KeyError) as error:
            return {"ok": False, "error": str(error.args[0]) if error.args else str(error)}
        except Exception as error:  # noqa: BLE001 - told to the page
            traceback.print_exc()
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
    return answered


def _title(slot):
    """What a panel is called, as the page's panelTitle: its name in the bank, else its folder or file, or the dataset of the
    store that it shows."""
    if slot.title:
        return slot.title
    name = str(slot.form.get("name") or "").strip()
    parts = [part for part in str(slot.form.get("simdir") or "").replace("\\", "/").split("/") if part]
    return name or (parts[-1] if parts else f"Simulation {slot.number}")


def limits_reply(ends, log, box):
    """{"ok", "vmin", "vmax", "symmetric"}: the scale of ends (viewer_plots.ends). vmin and vmax are None where the area shown
    (box) has no value: the page keeps the colours it has."""
    from oceanval import viewer_plots

    if not ends:
        if box is not None:
            return {"ok": True, "vmin": None, "vmax": None, "symmetric": False}
        return {"ok": False, "error": "Every cell is missing, so there is nothing to show. Check the missing values."}
    (low, high), symmetric = viewer_plots.colour_limits(ends, log=log and max(ends) > 0)
    return {"ok": True, "vmin": low, "vmax": high, "symmetric": symmetric}


class LinkedSteps:
    """The linked maps of the viewer's panels."""

    def _init_linked(self):
        self._differences = viewer_compare.Differences()
        # the difference maps drawn last, as each panel keeps its own (viewer_point.Points)
        self._difference_points = viewer_point.Points()

    def _linked_drop(self):
        """Let go of the differences worked out. Whatever is working one out is let finish, not waited for: called with
        the lock held."""
        old, self._differences = self._differences, viewer_compare.Differences()
        self._difference_points.close()
        threading.Thread(target=old.close, daemon=True).start()

    def _linked_sides(self, query):
        """The maps a request is of, in order, the one that leads first: [(slot, viewer_compare.Side)]. They are all in the
        units of "units_of" (a map, as those of "maps"; blank: the one that leads), or, if their variables are not the same
        ("same" is 0), each in those its own panel shows it in."""
        sides, apart, units = [], query.get("same") == "0", None
        leading = json.loads(query.get("units_of") or "null")
        if leading is not None and not apart:
            slot = self._viewer_slot_of(leading["viewer"])
            if slot is None or slot.catalogue is None:
                raise ValueError("One of the maps is no longer there.")
            about = slot.catalogue.combined(int(leading["stream"]), tuple(leading["vars"]))
            units = (slot, slot.units.alone(about, str(leading.get("label") or _title(slot))).shown(about))
        for asked in json.loads(query.get("maps") or "[]"):
            slot = self._viewer_slot_of(asked["viewer"])
            catalogue = slot.catalogue if slot is not None else None
            if catalogue is None:
                raise ValueError("One of the maps is no longer there.")
            side = viewer_compare.Side(
                catalogue, int(asked["stream"]), tuple(asked["vars"]), int(asked.get("step") or 0),
                int(asked.get("level") or 0), tuple(slot.missing), str(asked.get("label") or _title(slot)),
            )
            about = side.about
            # the one whose units they are in, in those its panel shows it in, and the others in those
            own = apart or units is None or slot is units[0]
            side = side._replace(convert=slot.units.alone(about, side.label) if own else slot.units.to(units[1], about, side.label))
            if units is None:
                units = (slot, side.shown)
            sides.append((slot, side))
        if not sides:
            raise ValueError("There is nothing to map.")
        return sides

    @staticmethod
    def _linked_pair(sides, query):
        """The two Sides a difference is of, or None if none is asked for."""
        wanted = json.loads(query.get("difference") or "[]")
        if len(wanted) != 2:
            return None
        by_number = {slot.number: side for slot, side in sides}
        return tuple(by_number[int(number)] for number in wanted)

    @_said
    def viewer_linked(self, query):
        """The maps of the panels asked for, on one colour scale: {"ok", "maps" ({panel number: what viewer_plot gives, or
        {"ok": False, "error"}}), "clim", "units" (the first's, and "units_text" as they are written), "notes" (what was converted), and, if two are to be
        subtracted, "difference" (as a map, with "note", how it was worked out)}. Maps whose variables are not the same ("same"
        is 0) have units and a colour scale each: each of "maps" then says its own "cmap", "vmin", "vmax" and "log", and has its own
        "palettes"."""
        sides = self._linked_sides(query)
        from oceanval import viewer_plots

        if query.get("same") == "0":
            return self._linked_apart(sides, query)
        reply, centre = self._linked_maps(sides, query)
        if not query.get("cmap"):
            reply["palettes"] = viewer_plots.palettes()
        try:
            pair = self._linked_pair(sides, query)
            if pair is not None:
                reply["difference"] = self._linked_difference(pair, centre, query)
        except (ValueError, KeyError) as error:
            reply["difference"] = {"ok": False, "error": str(error.args[0])}
        return reply

    def _linked_maps(self, sides, query, limits_of=None, centre=None):
        """The maps of sides ([(slot, viewer_compare.Side)], the one that leads first), as viewer_linked gives them, and the
        longitude they are about (centre, if it is known already). limits_of(ends, log), if given, makes the limits of a scale that has none asked for (None:
        there is nothing to make them from); else they are viewer_plots.colour_limits'."""
        from oceanval import viewer_plots

        lead = sides[0][1]
        units = lead.shown["units"]
        read, notes, maps = {}, [], {}
        for slot, side in sides:
            try:
                data, when = side.catalogue.field(side.stream, side.names, side.step, side.level, side.missing)
                if side.convert is not None:
                    if side.convert.note:
                        notes.append(side.convert.note)
                    data = side.convert.apply(data)
                notes += [f"{side.label}: {note}" for note in side.catalogue.notes(side.step, side.level)]
                read[slot.number] = (slot, side, data, when)
            except ValueError as error:
                maps[slot.number] = {"ok": False, "error": str(error)}
        log = query.get("log") == "1"
        ends = [value for _, _, data, _ in read.values() for value in _ends(data.values)]
        given = _number(query.get("vmin")), _number(query.get("vmax"))
        made = limits_of(ends, log) if limits_of is not None else None
        if made is not None:
            given = tuple(one if one is not None else other for one, other in zip(given, made))
        limits, symmetric = viewer_plots.colour_limits(ends, *given, log)
        style = {
            "cmap": query.get("cmap") or ("RdBu_r" if symmetric else "viridis"), "vmin": limits[0], "vmax": limits[1],
            "log": query.get("log"), "coast": query.get("coast"),
        }
        known = centre is not None
        for number, (slot, side, data, when) in read.items():
            about = side.about
            maps[number] = self._viewer_map(
                slot, side.catalogue, side.stream, side.step, about, data, when, style,
                centre=None if side is lead and not known else centre, keep=True,
            )
            if side is lead and not known:
                centre = viewer_plots.middle_longitude(
                    data, about, about["name"], side.catalogue.mesh_under(side.stream, about),
                )
            # sent back with a click on the map
            maps[number]["centre"] = None if side is lead and not known else centre
            if side.convert is not None:
                maps[number]["units_said"] = side.convert.reply(about)
        reply = {"ok": True, "maps": maps, "clim": list(limits), "units": units, "units_text": unit_display.plain(units), "notes": notes}
        return reply, centre

    def _linked_apart(self, sides, query):
        """viewer_linked, of maps whose variables are not the same."""
        from oceanval import viewer_plots

        maps, notes, limits, centre = {}, [], None, None
        for (slot, side), asked in zip(sides, json.loads(query["maps"])):
            own = {key: asked.get(key) or "" for key in ("cmap", "vmin", "vmax", "log")}
            found, about = self._linked_maps([(slot, side)], dict(query, **own), centre=centre)
            if centre is None:
                centre = about
            maps.update(found["maps"])
            notes += found["notes"]
            limits = limits or found["clim"]
            if not own["cmap"] and maps[slot.number]["ok"]:
                maps[slot.number]["palettes"] = viewer_plots.palettes()
        return {"ok": True, "maps": maps, "clim": limits, "units": None, "units_text": "", "notes": notes}

    def _linked_difference(self, pair, centre, query, differences=None, points=None):
        """The map of a difference, symmetric about 0 unless its limits are given. differences and points: what keeps the
        differences worked out and the maps drawn of them, if not the viewer's."""
        from oceanval import viewer_plots

        found = (differences or self._differences).get(*pair)
        if not np.isfinite(found.data.values).any():
            raise ValueError("There is no place where both have a value.")
        vmin, vmax = _number(query.get("dmin")), _number(query.get("dmax"))
        if vmin is None and vmax is None:
            top = float(np.nanmax(np.abs(found.data.values))) or 1.0
            vmin, vmax = -top, top
        with self._viewer_drawing:
            item, _, clim, cells = viewer_plots.draw_map(
                found.data, found.about, viewer_compare.NAME, cmap=query.get("dcmap") or "RdBu_r", vmin=vmin, vmax=vmax,
                coast=query.get("coast") == "1", mesh=found.mesh, mark=True, centre=centre,
            )
        return {
            "ok": True, "item": item, "clim": clim, "note": found.note,
            "drawn": (points or self._difference_points).drew(cells, found.data), "units": viewer_compare.in_one_unit(*pair)[1],
        }

    @_said
    def viewer_linked_limits(self, query):
        """The range of every map asked for over its steps "first" to "last" (each map's own), in the first's units:
        what viewer_app's limits_reply gives, for an animation to keep. "box": the area shown, and the "centre" of each map
        the longitude it is about. Of maps with a scale each ("same" is 0) "each" has that of every one, by panel number."""
        box = json.loads(query.get("box") or "null")
        sides = self._linked_sides(query)
        ends, each, apart = [], {}, query.get("same") == "0"
        for (slot, side), asked in zip(sides, json.loads(query["maps"])):
            own = side.catalogue.ends(
                side.stream, side.names, side.level, side.missing, first=asked.get("first") or 0, last=asked.get("last"),
                box=box, centre=asked.get("centre"), convert=side.convert.apply,
            )
            ends += own
            each[slot.number] = limits_reply(own, asked.get("log") == "1", box)
        if apart:
            return {"ok": True, "each": each}
        return limits_reply(ends, query.get("log") == "1", box)

    @_said
    def viewer_linked_values(self, query):
        """What the maps have at x and y of them: {"ok", "place" (in words), "values" ({panel number, or "difference":
        value or None})}. "drawn" is JSON of {panel number, or "difference": the number of its map}."""
        def points_of(name):
            slot = None if name == "difference" else self._viewer_slot_of(name)
            return self._difference_points if name == "difference" else slot.points if slot is not None else None

        return self._linked_values(query, points_of)

    @staticmethod
    def _linked_values(query, points_of):
        """viewer_linked_values, of the maps whose viewer_point.Points are points_of(their names in "drawn")."""
        x, y = float(query["x"]), float(query["y"])
        values = {}
        for name, number in json.loads(query.get("drawn") or "{}").items():
            points = points_of(name)
            values[name] = None if points is None or number is None else points.value_at(int(number), x, y)
        return {"ok": True, "place": f"{format_lon(x, 1)}, {format_lat(y, 1)}", "values": values}
