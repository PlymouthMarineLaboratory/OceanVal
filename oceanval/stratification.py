"""The stratification of casts: how stratified the water column is, in the
observations and in the model, cast by cast.

A cast is the observations at one place on one date (lon, lat and the times
the observations are matched by: oceanval matches each depth of a cast with
the model at that depth). Each measure is worked out the same way from the
observed cast and from the model at the cast's depths, so the two can be
compared:

    dt     surface minus bottom temperature (degrees C)
    pea_t  the potential energy anomaly from temperature alone, with the
           salinity held at 35 (J m-3)
    pea    the potential energy anomaly from temperature and salinity (J m-3)
    mld    the mixed layer depth: the first depth below 10 m where the
           density is more than 0.01 kg m-3 above that at the surface, as
           Copernicus Marine's GLORYS12 works it out (m)

The surface and the bottom are the model's (the user's definition,
2026-11-17): the surface is the centre of the model's top cell, half its
thickness down, and the bottom is the centre of its bottom cell, the sum of
the thicknesses less half the bottom cell's. The sum of the thicknesses is
the water depth. The model's values there are those of its top and bottom
cells; the observed cast is interpolated to the same depths.

The potential energy anomaly (Simpson, 1981; Holt et al., 2017) is the energy
needed to mix the water column, per unit volume:

    phi = g / H * integral from 0 to H of (rho(d) - rho_mean) * d dd

with d the depth, positive down, and H the water depth (to 200 m at most). The
density is TEOS-10 potential density (gsw), from the temperature as potential
temperature and the salinity as practical salinity. Between samples the
density is linear in depth; above the top sample and below the bottom one it
is taken to be that sample's, so the integral of a cast is exact for its
samples. A cast is stratified when dt > 0.5 degrees C, or the potential
energy anomaly is over 10 J m-3 (Holt et al., 2010; Tinker et al., 2024).

The mixed layer depth has three definitions to choose from (MLD_DEFINITIONS,
add_point_comparison's mld; the user's wish, 2026-12-03), each the first depth
below 10 m where:

    glorys12      the potential density is more than 0.01 kg m-3 above that
                  at the surface (never less than 10 m): the default
    temperature   the temperature differs from that at 10 m by more than
                  0.2 degrees C
    density_0.03  the potential density is more than 0.03 kg m-3 above that
                  at 10 m

glorys12 is how Copernicus Marine's global reanalysis GLORYS12
(GLOBAL_MULTIYEAR_PHY_001_030, mlotst) works it out: NEMO's mldr0_1. Its
Product User Manual (issue 1.7) describes another rule, the potential density
exceeding that at 10 m by as much as a 0.2 degrees C cooling would raise it
there (NEMO's pycndep), but its files do not follow it: on GLORYS12's own
daily temperature and salinity (five days of 2015, the Celtic Sea and the
Atlantic west of it), glorys12 gives mlotst exactly in 98% of the 11169
columns whose mlotst stayed on one model level through the day, the manual's
rule in 66% in January and 2% in July (checked 2026-12-03). The manual's rule
was offered for a while and taken out (the user's choice, 2026-12-03).
temperature is OceanVal's first definition (de Boyer Montegut et al., 2004;
NEMO's mld_dt02) and density_0.03 de Boyer Montegut et al.'s density
criterion (NEMO's mldr10_3).

NEMO gives the depth of the boundary between the model levels either side; a
cast's depths are not the model's levels, so here the values are linear in
depth between samples and the crossing is interpolated (the user's choice,
2026-12-03). The reference (the surface, or 10 m) is interpolated from the
cast too. A cast that never crosses is mixed to the bed if it reaches it (NaN
if not). The density definitions need the salinity: a cast with none has no
mixed layer depth by them (the user's choice, 2026-12-03). The observed and
the modelled mixed layer depths are worked out at the same depths, the cast's
depths where both have what the definition needs.

Only pandas and numpy are used here: the casts are the matched table, not
netCDF.
"""

import numpy as np
import pandas as pd

G = 9.81
# a cast is stratified when its dt is over this (degrees C) or its potential
# energy anomaly over that (J m-3)
STRATIFIED_DT = 0.5
STRATIFIED_PEA = 10.0
# the potential energy anomaly is of the top 200 m at most (Holt et al., 2017)
PEA_MAX_DEPTH = 200.0
# the mixed layer depth (see MLD_DEFINITIONS): the depth it is looked for
# below, and the reference depth of all but glorys12 (m); glorys12's rise in
# potential density from the surface (kg m-3, NEMO's mldr0_1, as GLORYS12's
# mlotst is worked out); the temperature change of temperature (degrees C);
# and density_0.03's rise from 10 m (kg m-3)
MLD_MIN_DEPTH = 10.0
MLD_DENSITY_STEP = 0.01
MLD_TEMPERATURE_CHANGE = 0.2
MLD_DENSITY_STEP_10M = 0.03
# the source of both the temperature (0.2 °C) and the density (0.03 kg m⁻³) criteria
DE_BOYER_MONTEGUT_2004 = {
    "text": "de Boyer Montégut et al. (2004)",
    "url": "https://doi.org/10.1029/2004JC002378",
}
# the definitions of the mixed layer depth a stratification matchup can use
# (add_point_comparison's mld), by key: its label in the window, what the
# report says it is, whether it needs the salinity, a line for the window's
# i pop-out and the reference it comes from
MLD_DEFINITIONS = {
    "glorys12": {
        "label": "Density: 0.01 kg m⁻³ above the surface",
        "text": "the first depth below 10 m at which the potential density is more than 0.01 kg m⁻³ above that "
        "at the surface, and never less than 10 m, as Copernicus Marine's GLORYS12 reanalysis works out its "
        "mixed layer depth (NEMO's mldr0_1)",
        "salinity": True,
        "about": "What Copernicus Marine's GLORYS12 reanalysis gives as its mixed layer depth.",
        "reference": {
            "text": "Lellouche et al. (2021)",
            "url": "https://doi.org/10.3389/feart.2021.698876",
        },
    },
    "temperature": {
        "label": "Temperature: 0.2 °C from 10 m",
        "text": "the first depth below 10 m at which the temperature differs from that at 10 m by more than "
        "0.2 °C (de Boyer Montégut et al., 2004; NEMO's mld_dt02)",
        "salinity": False,
        "about": "Needs no salinity.",
        "reference": DE_BOYER_MONTEGUT_2004,
    },
    "density_0.03": {
        "label": "Density: 0.03 kg m⁻³ above 10 m",
        "text": "the first depth below 10 m at which the potential density is more than 0.03 kg m⁻³ above that "
        "at 10 m (de Boyer Montégut et al., 2004; NEMO's mldr10_3)",
        "salinity": True,
        "about": "",
        "reference": DE_BOYER_MONTEGUT_2004,
    },
}
DEFAULT_MLD = "glorys12"
# the definition of a matchup that does not say: made before there was a choice
EARLIER_MLD = "temperature"
# the salinity of the thermal potential energy anomaly
FIXED_SALINITY = 35.0
# the fewest observed depths a cast is used with
MIN_SAMPLES = 3
# how far an observed cast's shallowest sample may be below the surface, and
# its deepest above the bottom (or the depth the energy anomaly goes to), for
# its value there to be taken as the sample's (m)
SURFACE_TOLERANCE = 5.0
BOTTOM_TOLERANCE = 5.0
# or this fraction of the water depth, if more
BOTTOM_TOLERANCE_FRACTION = 0.1

MEASURES = ("dt", "pea_t", "pea", "mld")
LABELS = {
    "dt": "Surface minus bottom temperature",
    "pea_t": "Thermal potential energy anomaly",
    "pea": "Potential energy anomaly",
    "mld": "Mixed layer depth",
}
UNITS = {"dt": "°C", "pea_t": "J m-3", "pea": "J m-3", "mld": "m"}
# the measures with a threshold for being stratified
THRESHOLDS = {"dt": STRATIFIED_DT, "pea_t": STRATIFIED_PEA, "pea": STRATIFIED_PEA}

TIME_COLUMNS = ("year", "month", "day")
# the columns of the casts' model surface and bottom (see casts_table)
CAST_COLUMNS = (
    "surface_depth", "bottom_depth", "water_depth",
    "model_surface", "model_bottom", "model_surface_salinity", "model_bottom_salinity",
)


def cast_keys(df):
    """The columns that tell the casts of df apart: lon, lat and the times
    it has."""
    return ["lon", "lat"] + [x for x in TIME_COLUMNS if x in df.columns]


def bottom_tolerance(water_depth):
    """How far above the bottom a cast's deepest sample may be (m)."""
    return max(BOTTOM_TOLERANCE, BOTTOM_TOLERANCE_FRACTION * water_depth)


def value_at(depths, values, target, above=SURFACE_TOLERANCE, below=None):
    """The value of a profile at the depth target: linearly interpolated
    between the samples either side, or the shallowest sample's if target is
    above it by no more than above, or the deepest's if target is below it by
    no more than below (0 if None). NaN otherwise. depths must be sorted,
    shallowest first."""
    depths = np.asarray(depths, dtype=float)
    values = np.asarray(values, dtype=float)
    if len(depths) == 0 or not np.isfinite(target):
        return np.nan
    below = 0.0 if below is None else below
    if target < depths[0]:
        return values[0] if depths[0] - target <= above else np.nan
    if target > depths[-1]:
        return values[-1] if target - depths[-1] <= below else np.nan
    return float(np.interp(target, depths, values))


def density(temperature, salinity, depth, lon, lat):
    """TEOS-10 potential density (kg m-3), referenced to the surface, from the
    potential temperature (degrees C) and the practical salinity at lon/lat.
    The absolute salinity is that at the surface too, so a cast of one
    temperature and salinity has one density whatever its depth (depth is
    for the shape of the result only)."""
    import gsw

    temperature = np.asarray(temperature, dtype=float)
    salinity = np.broadcast_to(np.asarray(salinity, dtype=float), temperature.shape)
    pressure = np.zeros(np.broadcast_shapes(temperature.shape, np.shape(depth)))
    absolute = gsw.SA_from_SP(salinity, pressure, lon, lat)
    conservative = gsw.CT_from_pt(absolute, temperature)
    return gsw.sigma0(absolute, conservative) + 1000.0


def pea_from_density(depths, rho, water_depth):
    """The potential energy anomaly (J m-3) of the water column 0 to
    water_depth, whose density is rho at depths (sorted, within it): linear
    between them and that of the first and last above and below them."""
    depths = np.asarray(depths, dtype=float)
    rho = np.asarray(rho, dtype=float)
    if len(depths) == 0 or not water_depth > 0:
        return np.nan
    nodes = np.concatenate([[0.0], depths, [water_depth]])
    values = np.concatenate([[rho[0]], rho, [rho[-1]]])
    a, b = nodes[:-1], nodes[1:]
    ra, rb = values[:-1], values[1:]
    width = b - a
    # the exact integrals of rho and of rho * d over each segment, rho being linear in it
    mass = np.sum(width * (ra + rb) / 2)
    moment = np.sum(width * (ra * (2 * a + b) + rb * (a + 2 * b)) / 6)
    mean = mass / water_depth
    return float(G / water_depth * (moment - mean * water_depth**2 / 2))


def _pea(depths, temperature, salinity, surface, end, water_depth, lon, lat):
    """The potential energy anomaly of a cast, from its samples at depths
    between the surface and end (the bottom, or 200 m), and its values there
    (interpolated, within the tolerances). NaN if the cast does not reach."""
    keep = np.isfinite(temperature) & np.isfinite(salinity)
    depths, temperature, salinity = depths[keep], temperature[keep], salinity[keep]
    if len(depths) == 0:
        return np.nan
    below = bottom_tolerance(water_depth)
    top_t = value_at(depths, temperature, surface)
    top_s = value_at(depths, salinity, surface)
    end_t = value_at(depths, temperature, end, below=below)
    end_s = value_at(depths, salinity, end, below=below)
    if not all(np.isfinite([top_t, top_s, end_t, end_s])):
        return np.nan
    inside = (depths > surface) & (depths < end)
    nodes = np.concatenate([[surface], depths[inside], [end]])
    t = np.concatenate([[top_t], temperature[inside], [end_t]])
    s = np.concatenate([[top_s], salinity[inside], [end_s]])
    rho = density(t, s, nodes, lon, lat)
    return pea_from_density(nodes, rho, min(water_depth, PEA_MAX_DEPTH))


def mld_definition(mld):
    """The key of the mixed layer depth definition mld (MLD_DEFINITIONS),
    DEFAULT_MLD if None. ValueError if it is not one."""
    if mld is None:
        return DEFAULT_MLD
    if mld not in MLD_DEFINITIONS:
        raise ValueError(f"mld must be one of {', '.join(repr(x) for x in MLD_DEFINITIONS)}, not {mld!r}")
    return mld


def mixed_layer_depth(depths, temperature, salinity, surface, bottom, water_depth, lon, lat, mld=DEFAULT_MLD):
    """The mixed layer depth of a cast (sorted, shallowest first) by the
    definition mld (MLD_DEFINITIONS): the first depth below 10 m at which it
    crosses the definition's threshold, the values linear in depth between
    samples. Only the depths with what the definition needs (the temperature,
    and the salinity for a density) are used. The water depth if it never
    crosses and the cast reaches the bottom; NaN if it never does and does
    not, or the cast does not reach its reference (the surface, within
    SURFACE_TOLERANCE, or 10 m) or below 10 m."""
    mld = mld_definition(mld)
    depths = np.asarray(depths, dtype=float)
    temperature = np.asarray(temperature, dtype=float)
    salinity = np.full(len(depths), np.nan) if salinity is None else np.asarray(salinity, dtype=float)
    keep = np.isfinite(depths) & np.isfinite(temperature)
    if MLD_DEFINITIONS[mld]["salinity"]:
        keep &= np.isfinite(salinity)
    depths, temperature, salinity = depths[keep], temperature[keep], salinity[keep]
    if len(depths) == 0 or depths[-1] <= MLD_MIN_DEPTH:
        return np.nan
    reaches = bottom - depths[-1] <= bottom_tolerance(water_depth)
    if mld == "glorys12":
        return _mld_from_surface(depths, temperature, salinity, surface, reaches, water_depth, lon, lat)
    return _mld_from_10_m(depths, temperature, salinity, mld, reaches, water_depth, lon, lat)


def _mld_from_surface(depths, temperature, salinity, surface, reaches, water_depth, lon, lat):
    """glorys12's mixed layer depth (see mixed_layer_depth). The surface is
    the reference wherever it is, as NEMO's top level is, even in a model whose
    top cell's centre is 10 m down or more."""
    top_t = value_at(depths, temperature, surface)
    top_s = value_at(depths, salinity, surface)
    if not (np.isfinite(top_t) and np.isfinite(top_s)):
        return np.nan
    below = depths > surface
    nodes = np.concatenate([[surface], depths[below]])
    rho = density(
        np.concatenate([[top_t], temperature[below]]), np.concatenate([[top_s], salinity[below]]), nodes, lon, lat
    )
    rise = rho - rho[0]
    # the first sample below 10 m past the threshold (the levels NEMO looks at
    # start below 10 m)
    crossed = np.flatnonzero((nodes > MLD_MIN_DEPTH) & (rise > MLD_DENSITY_STEP))
    if len(crossed) == 0:
        return float(water_depth) if reaches else np.nan
    i = crossed[0]
    if rise[i - 1] > MLD_DENSITY_STEP:
        # past it above 10 m already
        return MLD_MIN_DEPTH
    return max(MLD_MIN_DEPTH, _between(nodes, rise, MLD_DENSITY_STEP, i))


def _mld_from_10_m(depths, temperature, salinity, mld, reaches, water_depth, lon, lat):
    """The mixed layer depth by the definitions measured from 10 m (see
    mixed_layer_depth)."""
    if depths[0] > MLD_MIN_DEPTH:
        return np.nan
    deeper = depths > MLD_MIN_DEPTH
    nodes = np.concatenate([[MLD_MIN_DEPTH], depths[deeper]])
    t10 = value_at(depths, temperature, MLD_MIN_DEPTH)
    t = np.concatenate([[t10], temperature[deeper]])
    if mld == "temperature":
        change, threshold = np.abs(t - t10), MLD_TEMPERATURE_CHANGE
    else:
        s10 = value_at(depths, salinity, MLD_MIN_DEPTH)
        rho = density(t, np.concatenate([[s10], salinity[deeper]]), nodes, lon, lat)
        change, threshold = rho - rho[0], MLD_DENSITY_STEP_10M
    crossed = np.flatnonzero(change > threshold)
    if len(crossed) == 0:
        return float(water_depth) if reaches else np.nan
    return _between(nodes, change, threshold, crossed[0])


def _between(nodes, change, threshold, i):
    """Where change, linear between nodes, reaches threshold between node i
    and the one before, which is short of it."""
    fraction = (threshold - change[i - 1]) / (change[i] - change[i - 1])
    return float(nodes[i - 1] + fraction * (nodes[i] - nodes[i - 1]))


def profile_measures(depths, temperature, salinity, surface, bottom, water_depth, lon, lat, mld=DEFAULT_MLD):
    """The measures (MEASURES, as a dict) of one profile, sampled at depths
    (any order), with its temperature and salinity there (NaN where not
    known; salinity None if not known at all), the model's surface and bottom
    depths and its water depth, the mixed layer depth by the definition mld
    (MLD_DEFINITIONS). A measure that cannot be worked out is NaN."""
    depths = np.asarray(depths, dtype=float)
    order = np.argsort(depths, kind="stable")
    depths = depths[order]
    temperature = np.asarray(temperature, dtype=float)[order]
    if salinity is None:
        salinity = np.full(len(depths), np.nan)
    else:
        salinity = np.asarray(salinity, dtype=float)[order]
    known = np.isfinite(temperature)
    t_depths, t_values = depths[known], temperature[known]
    out = dict.fromkeys(MEASURES, np.nan)
    if len(t_depths) == 0:
        return out
    below = bottom_tolerance(water_depth)
    top = value_at(t_depths, t_values, surface)
    base = value_at(t_depths, t_values, bottom, below=below)
    out["dt"] = top - base
    end = min(bottom, PEA_MAX_DEPTH)
    fixed = np.full(len(depths), FIXED_SALINITY)
    out["pea_t"] = _pea(depths, temperature, fixed, surface, end, water_depth, lon, lat)
    if np.isfinite(salinity).any():
        out["pea"] = _pea(depths, temperature, salinity, surface, end, water_depth, lon, lat)
    if np.isfinite(salinity).any() or not MLD_DEFINITIONS[mld_definition(mld)]["salinity"]:
        out["mld"] = mixed_layer_depth(depths, temperature, salinity, surface, bottom, water_depth, lon, lat, mld)
    return out


def measures(profiles, casts, mld=DEFAULT_MLD):
    """The measures of each cast, observed and modelled, as one row for each
    cast and measure that both have: the cast's keys (cast_keys), measure,
    observation, model, water_depth and n_samples.

    profiles is the matched table: the cast keys, depth, observation (the
    temperature), model (the model's there) and, when the salinity is matched
    too, salinity and model_salinity. casts has a row for each cast: its keys
    and CAST_COLUMNS, the model's surface and bottom depths, water depth and
    its temperature and salinity there (the salinity NaN if not matched).
    Casts with fewer than MIN_SAMPLES observed depths, or none within
    SURFACE_TOLERANCE of the surface, are left out. The mixed layer depths
    are by the definition mld (MLD_DEFINITIONS), observed and modelled both
    of the cast's depths where both have what it needs (a temperature, and a
    salinity for a density); there are none by a density without the
    salinity."""
    mld = mld_definition(mld)
    needs_salinity = MLD_DEFINITIONS[mld]["salinity"]
    keys = cast_keys(profiles)
    columns = keys + ["measure", "observation", "model", "water_depth", "n_samples"]
    if len(profiles) == 0 or len(casts) == 0:
        return pd.DataFrame(columns=columns)
    has_salinity = "salinity" in profiles.columns and "model_salinity" in profiles.columns
    rows = []
    found = casts.set_index(keys)
    for key, cast in profiles.groupby(keys, sort=True):
        if key not in found.index:
            continue
        info = found.loc[key]
        if isinstance(info, pd.DataFrame):
            info = info.iloc[0]
        cast = cast.sort_values("depth")
        depths = cast.depth.to_numpy(dtype=float)
        observed = cast.observation.to_numpy(dtype=float)
        if np.isfinite(observed).sum() < MIN_SAMPLES:
            continue
        surface, bottom, water = (float(info[x]) for x in ("surface_depth", "bottom_depth", "water_depth"))
        if not all(np.isfinite([surface, bottom, water])) or depths[np.isfinite(observed)][0] - surface > SURFACE_TOLERANCE:
            continue
        lon, lat = float(cast.lon.iloc[0]), float(cast.lat.iloc[0])
        obs = profile_measures(
            depths, observed, cast.salinity.to_numpy(dtype=float) if has_salinity else None,
            surface, bottom, water, lon, lat, mld,
        )
        # the model at the cast's depths, and at its top and bottom cells' centres
        model_depths = np.concatenate([depths, [surface, bottom]])
        model_t = np.concatenate([cast.model.to_numpy(dtype=float), [info["model_surface"], info["model_bottom"]]])
        model_s = None
        if has_salinity:
            model_s = np.concatenate(
                [cast.model_salinity.to_numpy(dtype=float), [info["model_surface_salinity"], info["model_bottom_salinity"]]]
            )
        mod = profile_measures(model_depths, model_t, model_s, surface, bottom, water, lon, lat, mld)
        # the mixed layer depths at the same depths: the cast's, where both
        # have what the definition needs (not the model's top and bottom cells)
        obs["mld"] = mod["mld"] = np.nan
        if has_salinity or not needs_salinity:
            obs_t, mod_t = cast.observation.to_numpy(dtype=float), cast.model.to_numpy(dtype=float)
            same = np.isfinite(obs_t) & np.isfinite(mod_t)
            obs_s = mod_s = None
            if has_salinity:
                obs_s, mod_s = cast.salinity.to_numpy(dtype=float), cast.model_salinity.to_numpy(dtype=float)
                if needs_salinity:
                    same &= np.isfinite(obs_s) & np.isfinite(mod_s)
            at = depths[same]
            if has_salinity:
                obs_s, mod_s = obs_s[same], mod_s[same]
            obs["mld"] = mixed_layer_depth(at, obs_t[same], obs_s, surface, bottom, water, lon, lat, mld)
            mod["mld"] = mixed_layer_depth(at, mod_t[same], mod_s, surface, bottom, water, lon, lat, mld)
        key = key if isinstance(key, tuple) else (key,)
        for measure in MEASURES:
            if np.isfinite(obs[measure]) and np.isfinite(mod[measure]):
                rows.append((*key, measure, obs[measure], mod[measure], water, int(np.isfinite(observed).sum())))
    return pd.DataFrame(rows, columns=columns)


def casts_without_salinity(profiles):
    """How many casts of profiles (the matched table, as measures reads it)
    have no observed salinity, or no model salinity was matched: those have
    no mixed layer depth."""
    if len(profiles) == 0:
        return 0
    keys = cast_keys(profiles)
    if "salinity" not in profiles.columns or "model_salinity" not in profiles.columns:
        return int(profiles.groupby(keys).ngroups)
    known = profiles.salinity.notna().groupby([profiles[x] for x in keys]).any()
    return int((~known).sum())


def stratified(frame):
    """Whether each row of a measures table is stratified, observed and
    modelled, as two boolean series (NaN for measures with no threshold)."""
    threshold = frame.measure.map(THRESHOLDS)
    return frame.observation > threshold, frame.model > threshold


def agreement(frame):
    """How often the model and the observations agree on whether the casts
    are stratified, for each measure with a threshold: a table of measure,
    both stratified (hits), observed only (misses), modelled only (false
    alarms), both mixed, and the share they agree on."""
    rows = []
    for measure in [x for x in MEASURES if x in THRESHOLDS]:
        part = frame.loc[frame.measure == measure]
        if len(part) == 0:
            continue
        obs = part.observation > THRESHOLDS[measure]
        mod = part.model > THRESHOLDS[measure]
        hits = int((obs & mod).sum())
        misses = int((obs & ~mod).sum())
        false_alarms = int((~obs & mod).sum())
        mixed = int((~obs & ~mod).sum())
        rows.append((measure, hits, misses, false_alarms, mixed, (hits + mixed) / len(part)))
    return pd.DataFrame(
        rows, columns=["measure", "both stratified", "observed only", "modelled only", "both mixed", "agreement"]
    )
