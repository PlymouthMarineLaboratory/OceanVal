"""The oceanval window's plots of a place on the linked maps: a click on any of them, or on their difference, shows every
simulation whose map there is (see oceanval.viewer_linked, and oceanval.viewer_point for those of one map).

The page sends the maps as it does for the maps themselves ("maps", the one that leads first), each with the number it was
"drawn" by and the "centre" it is about, the "first" and "last" of its steps in the years chosen (blank: all), and the number
of its "colour" ("aside": the map is not shown, and is only sent as it leads; "absent": it has no output at the time of the maps, so its step
is another; "by_month": in words, that it goes with the others by the month, as it has one year that none of them has, or
months and no years). Each simulation's cell is the one its own map has where the click was. The values are in the units of the
one that leads. Which level of each goes with a depth is worked out here, once their depths at that place are known: those
the page matches the maps by are not, on NEMO's levels and FVCOM's layers.
"""

import json
import time
from typing import NamedTuple

import numpy as np

from oceanval import viewer_compare, viewer_point
from oceanval.viewer_linked import LinkedSteps, _number, _said
from oceanval.viewer_point import depth_text, from_surface

NOTHING = {"ok": True, "found": False, "text": "There is no data there."}
# another simulation's depth is said if it is this much from the one asked for (as a share of it, and in its units)
APART, LEAST = 0.05, 0.5
# output whose steps are farther apart than this (days) is put beside others' by its years, not its months
YEARLY = 300
# how many letters of a simulation's name there is room for over a panel of one depth, beside its depth
PANEL_NAME_MOST = 26


class There(NamedTuple):
    """A simulation at the place clicked: the number of its panel, its viewer_compare.Side, what the page asks of it, its
    viewer_point.Points and CellData, how its values are put in the units of the one that leads, and the plot of it."""

    number: int
    side: viewer_compare.Side
    asked: dict
    points: viewer_point.Points
    data: viewer_point.CellData
    convert: viewer_compare.Conversion
    want: viewer_point.Want = None

    @property
    def name(self):
        return self.side.label

    @property
    def key(self):
        return str(self.number)

    @property
    def by_month(self):
        return bool(self.asked.get("by_month"))

    def span(self):
        """The CellData.span of its values, in the shared units."""
        return self.convert.reach(self.data.span())


# ---- which level goes with which ----

def matched(reference, other, level):
    """The level of another simulation that goes with one of a reference's: (its number, whether its depth is another), or
    (None, in words why there is none). reference and other: (what is known of the variable at its depths there, its levels
    with data). The surface goes with the surface, and a depth with the nearest, unless the sea is not as deep there."""
    from oceanval.viewer_point_plots import _Depths
    from oceanval.viewer_point_together import shared_depths

    (about, levels), (theirs, their_levels) = reference, other
    highest, their_highest = from_surface(about, levels)[0], from_surface(theirs, their_levels)[0]
    if level == highest or about["levels"] < 2 or theirs["levels"] < 2:
        return their_highest, False
    about, theirs = shared_depths([about, theirs])
    if theirs is None:
        return None, "has other levels, with no depths to match them by"
    here, there = _Depths(about, [level]), _Depths(theirs, their_levels)
    down = 1.0 if there.bottom > there.top else -1.0
    apart = np.abs(there.at - here.at[0])
    if down * (here.at[0] - there.bottom) > 1e-6 * abs(there.bottom):
        return None, "is not as deep there"
    nearest = int(apart.argmin())
    return there.levels[nearest], bool(there.own and apart[nearest] > max(APART * abs(here.at[0]), LEAST))


def shared_period(times):
    """The part of the years that several simulations all have: (the first and last step of each, in words), or None if
    there is none. times: the viewer_point.Times of each. By the months they have, or the years if any has only those."""
    yearly = any(len(one) > 1 and np.median(np.diff(one.at)) > YEARLY * 86_400_000 for one in times)
    months = [one.years if yearly else one.years * 12 + one.months - 1 for one in times]
    first, last = max(each.min() for each in months), min(each.max() for each in months)
    steps = [np.flatnonzero((each >= first) & (each <= last)) for each in months]
    if not all(len(each) for each in steps):
        return None
    if yearly or (first % 12 == 0 and last % 12 == 11):
        years = (first, last) if yearly else (first // 12, last // 12)
        words = f"{years[0]}" if years[0] == years[1] else f"{years[0]} to {years[1]}"
    else:
        words = " to ".join(dict.fromkeys(_month(month) for month in (first, last)))
    return [(int(each[0]), int(each[-1])) for each in steps], words


def _month(month):
    from oceanval.viewer_point_plots import MONTHS

    return f"{MONTHS[month % 12]} {month // 12}"


def shared_months(there):
    """The months of the year that several simulations all have output in, if that is some of those that any has (else None)."""
    each = [set(one.data.steps(one.want.first, one.want.last).times.months.tolist()) for one in there]
    shared = set.intersection(*each)
    return sorted(shared) if shared and shared != set.union(*each) else None


def months_text(months):
    """Months of the year (1 to 12, in order), in words: those that follow each other by the first and last of them."""
    from oceanval.cf_times import MONTHS

    # (November to February goes round)
    starts = [month for month in months if (month - 2) % 12 + 1 not in months]
    if len(starts) == 1 and len(months) > 2:
        ends = [month for month in months if month % 12 + 1 not in months]
        return f"{MONTHS[starts[0] - 1]} to {MONTHS[ends[0] - 1]}"
    return _joined(MONTHS[month - 1] for month in months)


def _joined(names):
    names = list(names)
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


class LinkedPointSteps(LinkedSteps):
    """The linked maps of the viewer's panels, and the plots of a place on them."""

    def _linked_asked(self, query):
        """(the viewer_compare.Side that leads, the maps shown, it first if it is one of them: [(slot, Side, what the page asks
        of it, its viewer_compare.Conversion to the units of the lead)])."""
        sides, asked = self._linked_sides(query), json.loads(query["maps"])
        lead = sides[0][1]
        return lead, [
            (slot, side, one, side.convert)
            for (slot, side), one in zip(sides, asked) if not one.get("aside")
        ]

    @_said
    def viewer_linked_point(self, query):
        """What a click at x and y of a linked map finds, as viewer_point: "cell" and "mark" are {the number of a panel: its
        own}, of those that have data there. "of" is the panel clicked (blank: the difference). "level" is the depth it starts
        at, a level of the simulation "ref", whose depths the others go by."""
        lead, found = self._linked_asked(query)
        cells, marks, places, kinds, values, starts, pending, problem = {}, {}, {}, set(), [], [], False, None
        for slot, side, one, convert in found:
            clicked = look = None
            try:
                clicked = self._viewer_cell(slot, side.catalogue, side.stream, side.names, {**one, "x": query.get("x"), "y": query.get("y")})
            except ValueError as error:
                # (a file with no times, say: the others are there all the same)
                problem = error
            if clicked is not None:
                drawn, cell, mark = clicked
                data = slot.points.data(side.catalogue, side.stream, side.names, cell, slot.missing)
                want = self._viewer_want(data, one)
                look = data.look(want)
            if look is None:
                values.append((slot.number, side.label, "no data there"))
                continue
            if data.pending():
                pending = True
                data.read_ends()
            cells[str(slot.number)], marks[str(slot.number)] = cell, mark
            places[str(slot.number)] = viewer_point.place_text(drawn, cell, *mark)
            kinds.update(data.plots(want))
            starts.append((not look.here or bool(one.get("absent")), side.about["levels"] < 2, len(starts), slot.number, want.level))
            said = viewer_point.value_text(convert.apply(look.value), convert.units) or "no value"
            values.append((slot.number, side.label, "no output for this time" if one.get("absent") else said))
        if not cells:
            if problem is not None and len(found) == 1:
                raise problem
            return dict(NOTHING)
        *_, reference, level = min(starts)
        names = list(dict.fromkeys(side.about["long_name"] or side.about["name"] for slot, side, *_ in found if str(slot.number) in cells))
        return {
            "ok": True, "found": True, "cell": cells, "mark": marks, "ref": reference, "level": level,
            "place": places.get(query.get("of")) or next(iter(places.values())),
            # (of variables that are not the same each has its own units)
            **({"title": " and ".join(names), "units": ""} if query.get("same") == "0" else {
                "title": lead.about["long_name"] or lead.about["name"], "units": lead.shown["units"],
            }),
            "plots": viewer_point.offered([kind for kind in viewer_point.PLOTS if kind in kinds]),
            "value": [{"name": name, "text": text} for _, name, text in sorted(values)], "depths_most": viewer_point.DEPTHS_MOST, "pending": pending,
        }

    @_said
    def viewer_linked_point_plot(self, query):
        """A plot of a place on the linked maps, of every simulation there, as viewer_point_plot gives one of a map's: "cell"
        is what viewer_linked_point gave, "ref" the simulation whose level "level" and "depths" are, "difference" the two that a
        heatmap has the difference of, and "panels" whether lines are in a small plot for each ("1"), not all in one. Of variables
        that are not the same ("same" is 0) they always are, and each has its own units and scale."""
        from oceanval import viewer_point_together
        from oceanval.sim_compare import COLOURS
        from oceanval.viewer_app import parse_cell

        kind, page, clicked = query.get("kind"), query.get("page", ""), json.loads(query.get("cell") or "{}")
        if kind not in viewer_point.PLOTS:
            raise ValueError("There is nothing to plot there.")
        plot, notes, there, months, unlike = viewer_point.PLOTS[kind], [], [], None, query.get("same") == "0"
        lead, found = self._linked_asked(query)
        for slot, side, one, convert in sorted(found, key=lambda each: each[0].number):
            if str(slot.number) not in clicked:
                notes.append(f"{side.label} has no data there.")
                continue
            data = slot.points.data(side.catalogue, side.stream, side.names, parse_cell(json.dumps(clicked[str(slot.number)]), side.about), slot.missing)
            there.append(There(
                slot.number, side, one, slot.points, data, convert, self._viewer_want(data, dict(one, kind=kind, depths="")),
            ))
        there = self._linked_alike(there, plot, notes)
        waiting = {
            "ok": True, "complete": False, "seen": "", "error": None, "item": None, "notes": [], "clim": None,
            "done": 0, "total": 0, "unit": "", "share": 0.0,
        }
        if kind in ("seasonal", "meanprofile") and len(there) > 1:
            if any(each.data.pending() for each in there):
                # which years they share is not known until the times of all their files are
                time.sleep(viewer_point.NEWS)
                return waiting
            there = self._linked_period(there, notes)
            if kind == "meanprofile" and any(each.by_month for each in there):
                months = shared_months(there)
                if months:
                    notes.append(f"Averaged over {months_text(months)}, the {'month' if len(months) == 1 else 'months'} {'both' if len(there) == 2 else 'all'} have.")
        reference = next((each for each in there if each.key == query.get("ref")), there[0] if there else None)
        chosen, levels, beside = None, {}, {}
        pair = [str(number) for number in json.loads(query.get("difference") or "[]")]
        if plot.coloured and any(each.key in pair and not each.convert.possible for each in there):
            pair = []
            notes.append("There is no difference to show of values in units that cannot be converted.")
        if there and plot.depths != "all":
            there, chosen, levels, beside = self._linked_depths(there, reference, plot, query, notes)
        if not there:
            return dict(waiting, complete=True, notes=notes)
        states, reached = viewer_point.follow_all({each.key: (each.points, page, each.data, each.want) for each in there})
        for each in there:
            slot = self._viewer_slot_of(each.number)
            if slot is None or slot.catalogue is not each.side.catalogue:
                # the panel let go of the simulation meanwhile, and of its readings before this one started
                each.points.close(page)
                raise ValueError("Nothing has been read yet.")
        reply = {"ok": True, "item": None, "notes": [], "clim": None, **reached}
        if chosen is not None and reference.side.about["levels"] > 1 and reference.data.depths is not None:
            at = states[reference.key].about if reference.key in states else None
            at = at or reference.data.known(reference.want)
            low, high = reference.data.depths
            reply["depths"] = [
                {"level": level, "text": depth_text(at, level)} for level in from_surface(at, range(low, high + 1))
            ]
            if plot.depths == "some":
                reply["chosen"] = from_surface(at, chosen)
            else:
                reply["level"] = chosen[0]
        if query.get("seen") == reply["seen"] and not reply["complete"]:
            return reply
        models = []
        for each in there:
            state = states[each.key]
            if state.levels is None or not len(state.steps.files):
                if reply["complete"]:
                    notes.append(f"{each.name} has no data there.")
                    continue
                return reply
            if state.about is None and each.data.column is not None and plot.depths == "all" and not reply["complete"]:
                # (how deep FVCOM's layers are comes with the first of its values)
                return reply
            about = dict(state.about or each.data.about, **{key: (each.side if unlike else lead).shown[key] for key in ("name", "long_name", "units")})
            # (one whose values could not be put in the units of the axis says what its own are)
            said = [beside.get(each.key), None if each.convert.possible or unlike else each.side.about["units"]]
            models.append(viewer_point_together.Model(
                each.key, each.name, COLOURS[int(each.asked.get("colour") or 0) % len(COLOURS)],
                state._replace(values=each.convert.apply(state.values)), about, each.span() if plot.times == "one" else None,
                each.side.catalogue.streams[each.side.stream]["resolution"], "".join(f" ({one})" for one in said if one), each.by_month,
            ))
        if plot.depths == "all" and models:
            models = self._linked_axes(models, notes)
        if not all(model.by_month for model in models):
            # (one that goes by the month, with one of those it goes with)
            notes[:0] = [each.asked["by_month"] for each in there if each.by_month and any(model.key == each.key for model in models)]
        style = {
            "log": query.get("log") == "1", "cmap": query.get("cmap") or "",
            "vmin": _number(query.get("vmin")), "vmax": _number(query.get("vmax")),
            "difference": pair, "months": months, "apart": unlike or (query.get("panels") == "1" and len(models) > 1),
            "own": {each.key: {"log": each.asked.get("log") == "1", "cmap": each.asked.get("cmap") or ""} for each in there} if unlike else None,
        }
        if plot.depths == "some":
            style["panels"] = self._linked_panels(there, reference, states, reply.get("chosen") or chosen, levels)
        began = time.perf_counter()
        with self._viewer_drawing:
            made = viewer_point_together.draw(models, style) if models else None
        reply.update(made or {}, took=time.perf_counter() - began)
        drawn = {model.key: np.isfinite(model.state.values).any() for model in models}
        shown = [each for each in there if each.key in drawn]
        notes += [each.convert.note for each in shown if each.convert.note]
        if made:
            # (of the depths, where they are of any)
            notes += _said_once([(each.name, each.data.notes() if plot.depths != "one" or each.data.still else []) for each in shown])
        if reply["complete"]:
            words = "at this time" if plot.times == "one" else "at this depth" if plot.depths == "one" else "there"
            notes += [f"{each.name} has no data {words}." for each in shown if made and not drawn[each.key]]
            counts = [(each.name, len(each.data.failed)) for each in there if each.data.failed]
            notes += [f"{count:,} file{'s' if count > 1 else ''} of {name} could not be read." for name, count in counts]
        reply["notes"] = [*notes, *reply["notes"]]
        return reply

    # ---- what of them can be on one plot ----

    @staticmethod
    def _linked_alike(there, plot, notes):
        """The simulations whose times, for a plot over time, can be on one axis with the others': those that have any, of
        dates if the first's are. What is left out is said in notes."""
        if plot.times == "one":
            return there
        kept, first = [], None
        for each in there:
            record = each.side.catalogue.streams[each.side.stream]
            # (months of no year are put in the years of the others)
            dated = record["undated"] is None or each.by_month
            if not each.side.about["timed"]:
                notes.append(f"{each.name} does not change with time, so it is not shown.")
            elif first is not None and dated != first[1]:
                notes.append(f"{each.name} is not shown, as only one of it and {first[0]} has dates.")
            elif not dated and plot.yearly:
                notes.append(f"{each.name} is not shown, as its times have no dates.")
            else:
                first = first or (each.name, dated)
                kept.append(each)
        return kept

    @staticmethod
    def _linked_period(there, notes, some=False):
        """The same simulations, over the years that all of them have (but one that goes by the month, which is its own).
        some: they are not all that are there."""
        several = [each for each in there if not each.by_month]
        if len(several) < len(there):
            if len(several) < 2:
                return there
            of_them = iter(LinkedPointSteps._linked_period(several, notes, some=True))
            return [each if each.by_month else next(of_them) for each in there]
        times = [each.data.steps(each.want.first, each.want.last).times for each in there]
        if not all(len(one) and one.dated for one in times):
            return there
        found = shared_period(times)
        if found is None:
            own = _joined(f"{each.name} over {shared_period([one])[1]}" for each, one in zip(there, times))
            who = f"both {_joined(each.name for each in there)}" if some else "both" if len(there) == 2 else "all"
            notes.append(f"No year is in {who}, so each is averaged over its own: {own}.")
            return there
        steps, words = found
        if any(last - first + 1 < len(one) for (first, last), one in zip(steps, times)):
            who = f"{_joined(each.name for each in there)} are averaged" if some else "Averaged"
            notes.append(f"{who} over {words}, which {'both' if len(there) == 2 else 'all'} have.")
        return [
            each._replace(want=each.want._replace(first=(each.want.first or 0) + first, last=(each.want.first or 0) + last))
            for each, (first, last) in zip(there, steps)
        ]

    def _linked_depths(self, there, reference, plot, query, notes):
        """The simulations with their levels at a depth, or several, of the reference: (those that have any, the reference's
        levels, {key: {one of those: (its own level or None, whether its depth is another)}}, {key: its own depth, in
        words, where that is another})."""
        known = {}
        for each in there:
            if each.side.about["levels"] > 1:
                with viewer_point._Here(each.data) as here:
                    each.data.find_depths(each.want, here)
            low, high = each.data.depths or (0, each.side.about["levels"] - 1)
            known[each.key] = each.data.known(each.want), list(range(low, high + 1))
        about, levels = known[reference.key]
        asked = query.get("depths") if plot.depths == "some" else query.get("level")
        chosen = sorted({int(level) for level in str(asked or "").split(",") if level.strip().lstrip("-").isdigit()})
        # (a level the place does not reach is its lowest)
        chosen = sorted({min(max(level, levels[0]), levels[-1]) for level in chosen})[:viewer_point.DEPTHS_MOST]
        chosen = chosen or [from_surface(about, levels)[0]]
        kept, own, beside = [], {}, {}
        for each in there:
            found = {level: (level, False) if each is reference else matched(known[reference.key], known[each.key], level) for level in chosen}
            own[each.key] = found
            reached = sorted({at for at, _ in found.values() if at is not None})
            missed = {}
            for level, (at, said) in found.items():
                if at is None:
                    missed.setdefault(said, []).append(depth_text(about, level))
                elif said and plot.depths == "one":
                    beside[each.key] = depth_text(known[each.key][0], at)
            for said, which in missed.items():
                notes.append(f"{each.name} {said}, so it is not shown{'' if len(chosen) == 1 else f' at {_joined(which)}'}.")
            if reached:
                want = dict(level=reached[0]) if plot.depths == "one" else dict(depths=tuple(reached))
                kept.append(each._replace(want=each.want._replace(**want)))
        return kept, chosen, own, beside

    @staticmethod
    def _linked_panels(there, reference, states, chosen, levels):
        """The panels of a plot of several depths (viewer_point_together): each called by the reference's depth, with any
        other's that is another."""
        from oceanval.viewer_point_together import fitted

        known = {each.key: states[each.key].about or each.data.known(each.want) for each in there}
        names = dict(zip(known, fitted([each.name for each in there], PANEL_NAME_MOST)))
        panels = []
        for level in chosen:
            beside = [
                f"{names[each.key]} {depth_text(known[each.key], levels[each.key][level][0])}" for each in there
                if levels[each.key][level][0] is not None and levels[each.key][level][1]
            ]
            called = depth_text(known[reference.key], level) + (f" ({', '.join(beside)})" if beside else "")
            panels.append((called, {key: found[level][0] for key, found in levels.items()}))
        return panels

    @staticmethod
    def _linked_axes(models, notes):
        """The Models whose levels can be on one axis of depth, at those depths."""
        from oceanval.viewer_point_together import shared_depths

        kept = []
        for model in models:
            if model.about["levels"] < 2:
                notes.append(f"{model.name} has only one level, so it is not shown.")
            else:
                kept.append(model)
        if not kept:
            return kept
        shared = shared_depths([model.about for model in kept])
        for model, about in zip(kept, shared):
            if about is None:
                notes.append(f"{model.name} is not shown, as its levels cannot be put beside those of {kept[0].name}.")
        return [model._replace(about=about) for model, about in zip(kept, shared) if about is not None]

    def viewer_linked_point_close(self, page):
        """The plot a page shows of the linked maps is no longer wanted: its reading is stopped."""
        for slot in list(self.viewers.values()):
            slot.points.close(str(page or ""))
        return True


def _said_once(notes):
    """Notes of several simulations, [(its name, [what is said of it])]: once if it is said of each, else with its name."""
    every = list(dict.fromkeys(note for _, said in notes for note in said))
    return [
        note if all(note in said for _, said in notes) else f"{_joined(name for name, said in notes if note in said)}: {note[0].lower()}{note[1:]}"
        for note in every
    ]
