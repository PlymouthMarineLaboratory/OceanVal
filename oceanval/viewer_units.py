"""The units the viewer's maps are shown in (see oceanval.viewer_app).

A panel alone shows its variable in the units its files give, or in those the
user types in its Change units pop-out. Maps that move together are all in the
units of the one that leads. Either way OceanVal works out the conversion
itself, as validate's units step does (oceanval.unit_conversion.suggest), and
the numbers can be changed by the user: value x multiplier + adder.

conversion(wanted, about, label, typed) is one variable's Conversion, about
being what is known of it (viewer_catalogue.Catalogue.combined) and wanted the
same of what it is put in the units of. Besides "units", an about can have
"units_read", the same as unit_conversion is to read them, where the units
shown are only written for reading ("" for a salinity of "1"), and "quantity",
which of OceanVal's variables it is: a dataset of the data store has both (see
oceanval.viewer_store).

PanelUnits is what the user said of the units of one panel's variables. Only
what is shown is converted: a missing value is a number of the files'.
"""

from typing import NamedTuple

from oceanval import unit_conversion, unit_display, units

# the longest units that can be typed
UNITS_MOST = 60


class Conversion(NamedTuple):
    """How a variable's values are put in other units: x multiplier + adder, and a note for the user ("" where
    there is nothing to say). possible is whether they can be: note then says why not, and the values stay as they are.
    units and read: what they are in then, as written and as unit_conversion reads them. status is unit_conversion's, or
    "typed" where the numbers are the user's, and said what it says of them."""

    multiplier: float = 1
    adder: float = 0
    note: str = ""
    possible: bool = True
    units: str = ""
    read: str = ""
    status: str = "same"
    said: str = ""

    @property
    def changes(self):
        return (self.multiplier, self.adder) != (1, 0)

    def apply(self, values):
        """Values in the units (an array, or a DataArray, which keeps its attributes)."""
        if not self.changes:
            return values
        made = values * self.multiplier + self.adder
        if hasattr(values, "attrs"):
            made.attrs = values.attrs
        return made

    def reach(self, span):
        """A viewer_point.CellData.span in the units: the least, the greatest and the least positive (None: there is none)."""
        if span is None or not self.changes:
            return span
        low, high = sorted(float(self.apply(value)) for value in span[:2])
        if low > 0:
            return low, high, low
        return low, high, span[2] * self.multiplier if span[2] and not self.adder and self.multiplier > 0 else None

    def shown(self, about):
        """What is known of the variable, in the units its values are in now."""
        return dict(about, units=self.units, units_read=self.read)

    def reply(self, about):
        """What the page says beside a variable: its units as shown and as the files give them, and, where OceanVal could not
        tell what to do with them, why."""
        doubt = self.status in ("unknown", "warn")
        return {
            "units": unit_display.plain(self.units), "own": unit_display.plain(about["units"]),
            "changed": self.changes or self.units != about["units"], "typed": self.status == "typed",
            "doubt": (self.note or self.said) if doubt else "",
        }


def _read(about):
    return str(about.get("units_read", about["units"]) or "").strip()


def _quantity(wanted, about):
    """Which variable it is, as unit_conversion knows them: a dataset of the data store says so."""
    known = about.get("quantity") or wanted.get("quantity")
    if known:
        return known
    # (a unit of salinity can be a bare 1, 0.001 or psu)
    return "salinity" if "salinity" in f"{about['name']} {about['long_name']}".lower() else about["name"]


def suggest(wanted, about, label):
    """What OceanVal makes of putting a variable (about), of the map called label, in the units of another (wanted): a dict
    as unit_conversion.suggest's."""
    own, units_wanted = _read(about), _read(wanted)
    if own == units_wanted and own:
        return unit_conversion.same()
    if not own or not units_wanted:
        return unit_conversion.unknown(
            f"the files of {label} do not give its units" if not own else "the units to put it in are not known"
        )
    # (the words of a simulation and observations tell Absolute Salinity from Practical, and which way a flux goes)
    other = wanted["long_name"] if bool(wanted.get("quantity")) != bool(about.get("quantity")) else about["long_name"]
    return unit_conversion.suggest(
        _quantity(wanted, about), own, units_wanted, model_description=other, obs_description=about["long_name"],
    )


def conversion(wanted, about, label, typed=None):
    """The Conversion of a variable (about), of the map called label, to the units of another (wanted). typed: the
    (multiplier, adder) the user gave for it, if they did."""
    own, to, read = str(about["units"] or "").strip(), str(wanted["units"] or "").strip(), _read(wanted)
    if typed is not None:
        multiplier, adder = typed
        note = ""
        if (multiplier, adder) != (1, 0):
            note = f"{label} is shown as its value {_by_hand(multiplier, adder)}, as you set."
        return Conversion(multiplier, adder, note, True, to, read, "typed")
    if own == to and _read(about) == read:
        return Conversion(units=to, read=read)
    found = suggest(wanted, about, label)
    status, said = found["status"], found["note"]
    if not _read(about) or not read:
        note = (
            f"{label} is shown as it is, as its files do not give its units." if not _read(about)
            else f"{label} is shown as it is, as the units of the map it goes with are not known."
        )
        return Conversion(note=note, units=to, read=read, status=status, said=said)
    if found["multiplier"] is None:
        note = f"{label} is in {own or _read(about)}, which cannot be converted to {to or read}."
        return Conversion(note=note, possible=False, units=own, read=_read(about), status=status, said=said)
    if (found["multiplier"], found["adder"]) == (1, 0):
        return Conversion(units=to, read=read, status=status, said=said)
    note = f"{label} is converted from {own or _read(about)} to {to or read}."
    return Conversion(found["multiplier"], found["adder"], note, True, to, read, status, said)


def _by_hand(multiplier, adder):
    """A conversion in words."""
    steps = [f"\N{MULTIPLICATION SIGN} {multiplier:g}"] if multiplier != 1 else []
    if adder:
        sign = "+" if adder > 0 else "\N{MINUS SIGN}"
        steps.append(f"{sign} {abs(adder):g}")
    return " ".join(steps)


class PanelUnits:
    """What the user said of the units of a panel's variables (or sums of them), by name: the units to show one in, and the
    numbers to convert it with, which go with what it is converted from and to. number counts the changes, by which the
    page knows that its map is of other units."""

    def __init__(self):
        self.chosen = {}
        self.typed = {}
        self.number = 0

    def wanted(self, about):
        """A variable as it is to be shown with the panel alone."""
        text = self.chosen.get(about["name"])
        return about if text is None else dict(about, units=text, units_read=text)

    def _key(self, wanted, about):
        return about["name"], str(about["units"]), str(wanted["units"])

    def to(self, wanted, about, label):
        """The Conversion of a variable to the units of another."""
        return conversion(wanted, about, label, self.typed.get(self._key(wanted, about)))

    def alone(self, about, label):
        """The Conversion of a variable with the panel alone."""
        return self.to(self.wanted(about), about, label)

    def choose(self, about, text):
        """Show a variable in other units (blank, or the files' own: in those)."""
        text = str(text or "").strip()
        if len(text) > UNITS_MOST:
            raise ValueError("Those units are too long.")
        if not text or text in (str(about["units"]), unit_display.plain(about["units"])):
            self.chosen.pop(about["name"], None)
        else:
            self.chosen[about["name"]] = text

    def type(self, wanted, about, label, boxes):
        """Convert with the numbers of the pop-out's boxes ({"multiplier", "adder"}, as text). Boxes that hold what OceanVal
        would do itself are not the user's, nor blank ones where it could not tell, nor none at all (None). Raises ValueError, in words for
        the user, for numbers that cannot be used."""
        key = self._key(wanted, about)
        if boxes is None:
            self.typed.pop(key, None)
            return
        numbers, errors = units.check_conversions({"": boxes})
        if errors:
            raise ValueError(errors[""])
        blank = not any(str((boxes or {}).get(name) or "").strip() for name in ("multiplier", "adder"))
        found = suggest(wanted, about, label)
        same = (found["multiplier"], found["adder"]) == numbers[""]
        if same or (blank and found["multiplier"] is None):
            self.typed.pop(key, None)
        else:
            self.typed[key] = numbers[""]

    def forget(self, about):
        """Show a variable as its files have it, and convert it as OceanVal would."""
        self.chosen.pop(about["name"], None)
        for key in [key for key in self.typed if key[0] == about["name"]]:
            del self.typed[key]

    def row(self, wanted, about, label):
        """A row of the pop-out: what is converted, what OceanVal makes of it, and the numbers the user gave."""
        typed = self.typed.get(self._key(wanted, about))
        return {
            "label": label, "name": about["long_name"] or about["name"], "own": str(about["units"] or ""),
            "units": str(wanted["units"] or ""), "check": suggest(wanted, about, label),
            "multiplier": typed[0] if typed else None, "adder": typed[1] if typed else None,
        }
