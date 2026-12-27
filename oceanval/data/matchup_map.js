/* The script of the report's "Map of point matchups" page (oceanval/matchup_map.py, which writes the data it reads).

The data come as scripts, as a page opened from disk cannot fetch a file: each calls OceanValMap.index (a matchup: its
map, and what there is at each location, over all months and in each, which combine puts together for those ticked) or OceanValMap.rows (the rows of some of its
locations). They are loaded once, when first needed.

The OceanVal window has maps of observations alone too, whose index is "alone": they have no model, and the "bias" of a
location is the mean of its values. */
window.OceanValMap = (function () {
  "use strict";
  var VALUE = 0, SERIES = 1, PROFILE = 2, ALL = "0";
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
    "November", "December"];
  // a click this near a location's point (in pixels, from its middle) is on it
  var NEAR = 12;
  var indexes = {}, files = {}, loading = {};
  // the matchup shown, the ticked months of each matchup looked at (null for all of them), and the map's Bokeh view
  var shown = null, months = {}, map = null, asked = 0;
  // the pop-out: what is in it, its plot, and what had the focus before it
  var open = null, plot = null, before = null;

  function $(id) { return document.getElementById(id); }

  // Where a data file is, what is said if it cannot be read, what the window shows under the map (in pixels), and what is
  // told of the pop-out opening and closing. These are the report's; the OceanVal window, which has the map in a page of
  // its own (oceanval_app.html), gives others with setup
  var settings = {
    // whether the location clicked has a ring round it
    ring: true,
    source: function (name) { return folder() + "/" + name + ".js"; },
    problem: function () { return "The data of this map could not be read. The folder " + folder() + " must be beside this page."; },
    // what is said while a map is read
    reading: "Reading the matchups",
    clear: 110, opened: function () {}, closed: function () {},
  };
  function folder() { return document.querySelector(".ov-map-page").dataset.folder; }
  function setup(given) { Object.assign(settings, given); }

  // ---- reading the data ----

  function unpack(text, Type) {
    var bytes = Uint8Array.from(atob(text), function (letter) { return letter.charCodeAt(0); });
    return new Type(bytes.buffer);
  }

  function load(name) {
    if (!loading[name]) {
      loading[name] = new Promise(function (resolve, reject) {
        var script = document.createElement("script");
        script.src = settings.source(name);
        script.onload = resolve;
        script.onerror = function () { delete loading[name]; script.remove(); reject(new Error(name)); };
        document.head.appendChild(script);
      });
    }
    return loading[name];
  }

  function index(id, data) {
    ["lon", "lat"].forEach(function (key) { data[key] = unpack(data[key], Float64Array); });
    ["file", "start", "count"].forEach(function (key) { data[key] = unpack(data[key], Int32Array); });
    Object.keys(data.views).forEach(function (month) {
      var view = data.views[month];
      ["location", "n", "kind", "depths", "times", "rows", "levels", "first", "last"].forEach(function (key) {
        if (view[key] !== undefined) view[key] = unpack(view[key], Int32Array);
      });
      view.bias = unpack(view.bias, Float32Array);
    });
    data.combined = {};
    indexes[id] = data;
  }

  function rows(id, number, data) {
    data.time = unpack(data.time, Int32Array);
    ["model", "observation", "depth"].forEach(function (key) {
      if (data[key]) data[key] = unpack(data[key], Float32Array);
    });
    files[id + "_" + number] = data;
  }

  // ---- words ----

  function number(value) {
    if (value === null || value === undefined || !isFinite(value)) return "not known";
    var size = Math.abs(value), text;
    if (size !== 0 && (size < 1e-3 || size >= 1e6)) text = value.toExponential(3).replace("e", " × 10^").replace("+", "");
    else text = String(Number(value.toPrecision(size >= 1e4 ? 6 : 4)));
    return text.replace(/-/g, "−");
  }

  function measured(value, units) { return number(value) + (units && isFinite(value) ? " " + units : ""); }

  function degrees(value, letters) {
    var size = Number(Math.abs(value).toFixed(4));
    return size + "°" + (size === 0 ? "" : value > 0 ? letters[0] : letters[1]);
  }

  // a number of the map's axes, which go on past the ends of the world in a wide window: nothing is written there
  function tick(value, letters) { return Math.abs(value) > (letters === "EW" ? 180 : 90) ? "" : degrees(value, letters); }

  function monthOf(time) {
    var date = new Date(time);
    return MONTHS[date.getUTCMonth()].slice(0, 3) + " " + date.getUTCFullYear();
  }

  // the starts of months from one time to another: every one, or every other, or so on, so that there are at most 8
  function monthStarts(from, to) {
    var a = new Date(from), b = new Date(to), first = a.getUTCFullYear() * 12 + a.getUTCMonth();
    var last = b.getUTCFullYear() * 12 + b.getUTCMonth(), out = [];
    var every = [1, 2, 3, 6, 12, 24, 60, 120, 240, 600, 1200].find(function (step) { return (last - first) / step < 8; }) || 2400;
    for (var month = Math.ceil(first / every) * every; month <= last; month += every) out.push(Date.UTC(Math.floor(month / 12), month % 12, 1));
    return out;
  }

  function counted(count, one) { return count.toLocaleString("en-GB") + " " + one + (count === 1 ? "" : "s"); }

  // what a map is of, and the values its rows have
  function one(data) { return data.alone ? "observation" : "matchup"; }
  function values(data) { return data.alone ? ["observation"] : ["model", "observation"]; }

  function place(data, location) { return degrees(data.lat[location], "NS") + ", " + degrees(data.lon[location], "EW"); }

  // the calendar months a matchup has to tick, in order: none if it has only one
  function monthsOf(data) {
    return Object.keys(data.views).filter(function (month) { return month !== ALL; }).map(Number)
      .sort(function (a, b) { return a - b; });
  }

  // What there is at each location over the ticked months, as a month's view is: null is all of them
  function combine(data, ticked) {
    if (!ticked) return data.views[ALL];
    if (ticked.length === 1) return data.views[ticked[0]];
    var key = ticked.join();
    if (data.combined[key]) return data.combined[key];
    var at = new Map(), dated = data.views[ALL].first !== undefined;
    ticked.forEach(function (month) {
      var one = data.views[month], level = 0;
      one.location.forEach(function (location, i) {
        var sum = at.get(location);
        if (!sum) {
          at.set(location, sum = {
            total: 0, n: 0, times: 0, rows: 0, depths: new Set(), profile: false, first: Infinity, last: -Infinity,
          });
        }
        if (dated) { sum.first = Math.min(sum.first, one.first[i]); sum.last = Math.max(sum.last, one.last[i]); }
        // a location with no bias to show in a month has no values of it either
        if (one.n[i]) { sum.total += one.bias[i] * one.n[i]; sum.n += one.n[i]; }
        sum.times += one.times[i];
        sum.rows += one.rows[i];
        if (one.kind[i] === PROFILE) sum.profile = true;
        if (one.levels) for (var k = 0; k < one.depths[i]; k++) sum.depths.add(one.levels[level++]);
      });
    });
    var locations = Array.from(at.keys()).sort(function (a, b) { return a - b; });
    function each(Type, value) { return Type.from(locations, function (location) { return value(at.get(location)); }); }
    return (data.combined[key] = {
      location: Int32Array.from(locations),
      bias: each(Float32Array, function (sum) { return sum.n ? sum.total / sum.n : NaN; }),
      // (with no depths, every location has its one, as in a month's view)
      depths: each(Int32Array, function (sum) { return sum.depths.size || 1; }),
      times: each(Int32Array, function (sum) { return sum.times; }),
      rows: each(Int32Array, function (sum) { return sum.rows; }),
      // a time is of one month, so the times of the months add up, and each is as deep as it was
      kind: each(Int32Array, function (sum) { return sum.profile ? PROFILE : sum.times >= 2 ? SERIES : VALUE; }),
      first: dated ? each(Int32Array, function (sum) { return sum.first; }) : undefined,
      last: dated ? each(Int32Array, function (sum) { return sum.last; }) : undefined,
    });
  }

  function view() { return combine(indexes[shown], months[shown]); }

  // the locations on the map (by their place in the view of the ticked months) that are in the area it shows
  function inView() {
    var figure = map[0].model, source = model(map, "mm-locations").data, x = figure.x_range, y = figure.y_range, inside = [];
    for (var i = 0; i < source.lon.length; i++) {
      if (source.lon[i] >= x.start && source.lon[i] <= x.end && source.lat[i] >= y.start && source.lat[i] <= y.end) inside.push(i);
    }
    return inside;
  }

  // the line above the map: what is in the area it shows, in the ticked months
  function aboutView(data, seen, inside) {
    if (!seen.location.length) return "Tick a month to see its " + one(data) + "s";
    if (!inside.length) return "No " + one(data) + "s in the area shown";
    var rows = 0, first = Infinity, last = -Infinity;
    inside.forEach(function (i) {
      rows += seen.rows[i];
      if (seen.first) { first = Math.min(first, seen.first[i]); last = Math.max(last, seen.last[i]); }
    });
    var text = counted(inside.length, "location") + ", " + counted(rows, one(data)) + data.where;
    if (seen.first) text += ", " + first + (last === first ? "" : " to " + last);
    return text;
  }

  // write that line, at a change of the ticked months or of the area shown
  function recount() {
    var text = aboutView(indexes[shown], view(), inView());
    // (it is read aloud when it changes, so it is not written again the same)
    if ($("ov-map-about").textContent !== text) $("ov-map-about").textContent = text;
  }

  function found(data, seen, i) {
    return (data.hasDepth ? counted(seen.depths[i], "depth") + ", " : "") + counted(seen.times[i], "time");
  }

  // a location's tooltip on the map, a line at a time: i is its place in the month's view
  function about(i, what) {
    var data = indexes[shown], seen = view();
    if (what === "place") return place(data, seen.location[i]);
    if (what === "bias") return measured(seen.bias[i], data.units);
    if (what === "counts") return found(data, seen, i);
    return seen.kind[i] === PROFILE ? "values against depth" : seen.kind[i] === SERIES ? "values against time" : "no plot (one value)";
  }

  // a value's tooltip in the pop-out
  function row(i, what) {
    var drawn = open.drawn, data = open.data;
    if (what === "depth") return measured(drawn.depth[i], "m");
    if (what === "time") return data.times.label[drawn.time[i]];
    return measured(drawn[what][i], data.units);
  }

  // ---- the map ----

  function busy(text) {
    $("ov-map-busy").hidden = !text;
    $("ov-map-busy").classList.remove("is-problem");
    if (text) $("ov-map-busy-text").textContent = text;
  }

  function problem() {
    busy(settings.problem());
    $("ov-map-busy").classList.add("is-problem");
  }

  function model(views, name) { return views[0].model.document.get_model_by_name(name); }

  async function embed(item, box) {
    var made = await Bokeh.embed.embed_item(item, box);
    return Array.from(made.roots || made);
  }

  function release(views) {
    (views || []).forEach(function (one) { try { one.remove(); } catch (error) { /* already gone */ } });
  }

  // A degree of longitude is cos(latitude) of one of latitude: the latitudes shown are made to fit the frame, about
  // their middle, or with a box (what must be in it) whichever way shows all of it. The map can be zoomed out no
  // further than its land goes (land: the ranges' bounds), or than this if that is further.
  function fit(figure, box, land) {
    var width = figure.inner_width, height = figure.inner_height;
    if (!(width > 0 && height > 0)) return;
    var x = figure.x_range, y = figure.y_range;
    var x0 = box ? box[0] : x.start, x1 = box ? box[1] : x.end, y0 = box ? box[2] : y.start, y1 = box ? box[3] : y.end;
    var middle = (y0 + y1) / 2, squash = Math.cos(Math.max(-85, Math.min(85, middle)) * Math.PI / 180);
    var tall = (x1 - x0) * squash * height / width;
    if (box && tall < y1 - y0) {
      var wide = (y1 - y0) * width / height / squash, centre = (x0 + x1) / 2;
      x0 = centre - wide / 2; x1 = centre + wide / 2; tall = y1 - y0;
    }
    y0 = middle - tall / 2; y1 = middle + tall / 2;
    x.setv({ bounds: [Math.min(land[0], x0), Math.max(land[1], x1)], start: x0, end: x1 });
    y.setv({ bounds: [Math.min(land[2], y0), Math.max(land[3], y1)], start: y0, end: y1 });
    if (box) {
      x.reset_start = x.start; x.reset_end = x.end; y.reset_start = y.start; y.reset_end = y.end;
    }
  }

  function drawMonth() {
    var data = indexes[shown], seen = view(), lon = [], lat = [];
    for (var i = 0; i < seen.location.length; i++) {
      lon.push(data.lon[seen.location[i]]);
      lat.push(data.lat[seen.location[i]]);
    }
    model(map, "mm-locations").data = {
      lon: lon, lat: lat, bias: Array.from(seen.bias), depths: Array.from(seen.depths), kind: Array.from(seen.kind),
    };
    recount();
    unpick();
  }

  function unpick() {
    if (map) model(map, "mm-picked").data = { lon: [], lat: [] };
  }

  // the tick boxes: one for all the months, and one for each there is
  function monthList(id) {
    var there = monthsOf(indexes[id]);
    openMonths(false);
    $("ov-map-month").hidden = !there.length;
    $("ov-map-month-list").replaceChildren.apply($("ov-map-month-list"), [0].concat(there).map(function (month) {
      var box = element("input", { type: "checkbox", class: "tick", value: String(month) });
      return element("label", { class: "tick-label" }, box, element("span", {}, month ? MONTHS[month - 1] : "All months"));
    }));
    showTicks(id);
  }

  // the ticks, and the words on the button that opens them
  function showTicks(id) {
    var ticked = months[id];
    $("ov-map-month-list").querySelectorAll("input").forEach(function (box) {
      var month = Number(box.value);
      box.checked = !ticked || ticked.indexOf(month) >= 0;
      box.indeterminate = !month && Boolean(ticked && ticked.length);
    });
    var text = !ticked ? "All months" : !ticked.length ? "No months" : ticked.length === 1 ? MONTHS[ticked[0] - 1]
      : ticked.map(function (month) { return MONTHS[month - 1].slice(0, 3); }).join(", ");
    $("ov-map-months").textContent = $("ov-map-months").title = text;
  }

  // the ticked months as they are kept: null if that is every month there is
  function kept(data, ticked) { return ticked.length === monthsOf(data).length ? null : ticked; }

  function openMonths(yes) {
    $("ov-map-month-list").hidden = !yes;
    $("ov-map-months").setAttribute("aria-expanded", String(yes));
  }

  // a box has been ticked or unticked
  function ticked(box) {
    if (!shown) return;
    var data = indexes[shown], month = Number(box.value), now = months[shown] || monthsOf(data);
    if (!month) now = box.checked ? monthsOf(data) : [];
    else {
      now = now.filter(function (one) { return one !== month; });
      if (box.checked) now.push(month);
      now.sort(function (a, b) { return a - b; });
    }
    months[shown] = kept(data, now);
    showTicks(shown);
    // (the OceanVal window keeps them for the next matchup)
    $("ov-map-month").dispatchEvent(new CustomEvent("ov-months", { detail: months[shown] }));
    if (map) drawMonth();
  }

  function barsOf(views) {
    return ["mm-bar", "mm-bar-log"].map(function (name) { return model(views, name); }).filter(Boolean);
  }

  // colour the points on the logarithmic scale or the regular one, between two values
  function colours(choice) {
    if (!map) return;
    barsOf(map).forEach(function (bar) {
      var mine = (bar.name === "mm-bar-log") === choice.log;
      if (mine) {
        bar.color_mapper.setv({ low: choice.low, high: choice.high });
        var glyph = model(map, "mm-points").glyph;
        glyph.fill_color = { field: "bias", transform: bar.color_mapper };
        // (Bokeh does not colour the points again for new ends of the scale they have)
        glyph.change.emit();
      }
      bar.visible = mine;
    });
  }

  // whether the map has been zoomed or moved from all of it
  function zoomed(x, y) {
    return [x.start, x.end, y.start, y.end].join() !== [x.reset_start, x.reset_end, y.reset_start, y.reset_end].join();
  }

  // the area the map shows, for another map of the same places to start with; null if it is all of it, or there is none
  function area() {
    if (!map) return null;
    var x = map[0].model.x_range, y = map[0].model.y_range;
    return zoomed(x, y) ? [x.start, x.end, y.start, y.end] : null;
  }

  // The map's box is as tall as its distances need, but never more than the window shows with the report's
  // wordmark clear of it under it (settings.clear). BESIDE and BELOW are what the axes, the colour bar and the tools take
  // of it.
  var BESIDE = 140, BELOW = 106;
  function size(data) {
    var box = $("ov-map-figure"), room = window.innerHeight - box.getBoundingClientRect().top - window.scrollY - settings.clear;
    box.style.height = Math.round(Math.max(300, Math.min((box.clientWidth - BESIDE) * data.aspect + BELOW, room))) + "px";
  }

  // show a matchup, in the months last ticked, or in those of the ones given that it has (null, or if it has none of
  // them: all). shows: the area it starts with, as area gives it, if not all of it. choose: gives what colours is
  // to be given, of the map's "scales" (a map of observations alone)
  async function pick(id, given, shows, choose) {
    var turn = ++asked;
    document.querySelectorAll(".ov-map-pick").forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.dataset.id === id));
    });
    busy(settings.reading);
    try {
      await load(id);
    } catch (error) {
      if (turn === asked) problem();
      return;
    }
    if (turn !== asked) return;
    var data = indexes[id];
    release(map);
    map = null;
    shown = id;
    if (given !== undefined) {
      var there = given ? monthsOf(data).filter(function (month) { return given.indexOf(month) >= 0; }) : [];
      months[id] = there.length ? kept(data, there) : null;
    }
    if (months[id] === undefined) months[id] = null;
    monthList(id);
    var box = $("ov-map-figure");
    box.replaceChildren();
    size(data);
    var made = await embed(data.map, box);
    if (turn !== asked) { release(made); return; }
    map = made;
    var figure = made[0].model, bars = barsOf(made), x = figure.x_range, y = figure.y_range;
    var start = [x.start, x.end, y.start, y.end], land = x.bounds.concat(y.bounds), fitted = false;
    function resized() {
      if (map !== made || !(figure.inner_width > 0 && figure.inner_height > 0)) return;
      // all of it, unless it has been zoomed or moved: then what is shown is kept, and Reset goes back to all of it
      var now = fitted ? [x.start, x.end, y.start, y.end] : shows;
      var moved = fitted ? zoomed(x, y) : Boolean(shows);
      fit(figure, start, land);
      fitted = true;
      if (moved) {
        x.setv({ start: now[0], end: now[1] });
        y.setv({ start: now[2], end: now[3] });
        fit(figure, null, land);
      }
      // the colour bar is 80% as tall as the map, which Bokeh lays out again only when it is told to
      var height = Math.round(0.8 * figure.inner_height);
      if (bars.every(function (bar) { return bar.height === height; })) return;
      bars.forEach(function (bar) { bar.height = height; });
      requestAnimationFrame(function () { if (map === made) made[0].invalidate_layout(); });
    }
    // a pan or a zoom changes both ranges, many times a second: what is in the area is counted once a frame
    var counting = false;
    function moved() {
      if (counting) return;
      counting = true;
      requestAnimationFrame(function () { counting = false; if (map === made) recount(); });
    }
    x.change.connect(moved);
    y.change.connect(moved);
    figure.properties.inner_width.change.connect(resized);
    figure.properties.inner_height.change.connect(resized);
    resized();
    if (choose && data.scales) colours(choose(data.scales));
    drawMonth();
    busy(null);
  }

  // ---- a click on a location ----

  function tapped(x, y) {
    if (!map) return;
    var figure = map[0].model, source = model(map, "mm-locations").data, best = -1, least = NEAR * NEAR;
    var across = figure.inner_width / (figure.x_range.end - figure.x_range.start);
    var up = figure.inner_height / (figure.y_range.end - figure.y_range.start);
    for (var i = 0; i < source.lon.length; i++) {
      var dx = (source.lon[i] - x) * across, dy = (source.lat[i] - y) * up, far = dx * dx + dy * dy;
      if (far <= least) { least = far; best = i; }
    }
    if (best >= 0) select(best);
  }

  // the rows of a location, in the ticked months
  function rowsOf(id, location) {
    var data = indexes[id], file = files[id + "_" + data.file[location]], ticked = months[id];
    var out = { time: [], depth: [], model: [], observation: [], measures: (file.measures || {})[location] || {} };
    for (var i = data.start[location]; i < data.start[location] + data.count[location]; i++) {
      if (ticked && ticked.indexOf(data.times.month[file.time[i]]) < 0) continue;
      out.time.push(file.time[i]);
      out.depth.push(file.depth ? file.depth[i] : NaN);
      values(data).forEach(function (key) { out[key].push(file[key][i]); });
    }
    return out;
  }

  async function select(i) {
    var id = shown, month = months[id], data = indexes[id], seen = view(), location = seen.location[i], turn = asked;
    // one depth and one time: there is nothing to plot
    if (seen.kind[i] === VALUE) return;
    if (settings.ring) model(map, "mm-picked").data = { lon: [data.lon[location]], lat: [data.lat[location]] };
    var name = id + "_" + String(data.file[location]).padStart(4, "0");
    if (!files[id + "_" + data.file[location]]) {
      busy("Reading its values");
      try {
        await load(name);
      } catch (error) {
        problem();
        return;
      }
    }
    // another matchup was picked meanwhile, which says itself what it is doing
    if (turn !== asked || id !== shown) return;
    busy(null);
    if (month !== months[id]) return;
    await popOut(id, data, seen, i, rowsOf(id, location));
  }

  function element(tag, attributes) {
    var node = document.createElement(tag);
    Object.keys(attributes || {}).forEach(function (key) { node.setAttribute(key, attributes[key]); });
    for (var i = 2; i < arguments.length; i++) node.append(arguments[i]);
    return node;
  }

  // what is selected on the map, for the OceanVal window to save: the ticked months (null for all of them), the
  // longitudes and latitudes the map shows, and how many locations of those months are in them. Null while the map is
  // being read or drawn
  function selection() {
    if (!map || !$("ov-map-busy").hidden) return null;
    var x = map[0].model.x_range, y = map[0].model.y_range;
    return { months: months[shown], lon: [x.start, x.end], lat: [y.start, y.end], locations: inView().length };
  }

  // ---- the pop-out ----

  function span(values, least) {
    var low = Infinity, high = -Infinity;
    values.forEach(function (list) {
      list.forEach(function (value) { if (value < low) low = value; if (value > high) high = value; });
    });
    var pad = high > low ? 0.06 * (high - low) : least || Math.abs(low) * 0.1 || 1;
    return [low - pad, high + pad];
  }

  function setRange(name, start, end) {
    var range = model(plot.views, name);
    range.setv({ start: start, end: end });
    range.reset_start = start;
    range.reset_end = end;
  }

  // the rows a plot of the pop-out has, of along (its other axis: name)
  function drawnRows(data, name, along, from) {
    var out = { depth: from.depth };
    out[name] = along;
    values(data).forEach(function (key) { out[key] = from[key]; });
    return out;
  }

  async function popOut(id, data, seen, i, found) {
    var profile = seen.kind[i] === PROFILE;
    var times = Array.from(new Set(found.time)), dialog = $("ov-map-dialog");
    var mine = open = { id: id, data: data, values: found, times: times, profile: profile, at: 0, drawn: found };
    $("ov-map-dialog-title").textContent = data.name + ", " + place(data, seen.location[i]);
    var several = profile && times.length > 1;
    dialog.classList.toggle("ov-dialog--single", !several);
    $("ov-map-time").hidden = !several;
    $("ov-map-times").replaceChildren.apply($("ov-map-times"), times.map(function (time, k) {
      return element("option", { value: String(k) }, data.times.label[time]);
    }));
    $("ov-map-measures").replaceChildren();
    if (dialog.hidden) {
      before = document.activeElement;
      dialog.hidden = false;
      // the page behind stays still
      document.body.classList.add("ov-dialog-open");
      settings.opened();
      $("ov-map-close").focus();
    }
    var kind = id + (profile ? " profile" : " series");
    if (!plot || plot.kind !== kind) {
      if (plot) release(plot.views);
      plot = null;
      $("ov-map-plot").replaceChildren();
      var views = await embed(profile ? data.profile : data.series, $("ov-map-plot"));
      // closed, or another location clicked, while it was drawn
      if (open !== mine) { release(views); return; }
      plot = { kind: kind, views: views };
    }
    // the values' axis is one for every time, so that they can be compared
    var reach = span([found.model, found.observation]);
    if (profile) {
      setRange("mm-x", reach[0], reach[1]);
      setRange("mm-y", Math.max.apply(null, found.depth) * 1.04 || 1, 0);
      show(0);
      return;
    }
    setRange("mm-y", reach[0], reach[1]);
    var along = found.time.map(function (time) { return data.times.x[time]; }), some = months[id];
    if (data.axis !== "months") {
      var ends = span([along], 864e5);
      setRange("mm-x", ends[0], ends[1]);
      // times that are months, whose axis has no days
      if (model(plot.views, "mm-ticks")) model(plot.views, "mm-ticks").ticks = monthStarts(ends[0], ends[1]);
    } else if (some) setRange("mm-x", some[0] - 0.1, some[some.length - 1] + 1.1);
    else setRange("mm-x", 0.5, 12.5);
    model(plot.views, "mm-rows").data = drawnRows(data, "x", along, found);
    $("ov-map-dialog-when").textContent = data.times.label[times[0]] + " to " + data.times.label[times[times.length - 1]];
  }

  // the values against depth at one of the location's times
  function show(at) {
    var time = open.times[at], from = open.values, drawn = { time: [], depth: [], model: [], observation: [] };
    from.time.forEach(function (one, i) {
      if (one !== time) return;
      ["time", "depth"].concat(values(open.data)).forEach(function (key) { drawn[key].push(from[key][i]); });
    });
    open.at = at;
    open.drawn = drawn;
    model(plot.views, "mm-rows").data = drawnRows(open.data, "depth", drawn.depth, drawn);
    $("ov-map-dialog-when").textContent = open.data.times.label[time];
    $("ov-map-times").value = String(at);
    $("ov-map-count").textContent = (at + 1) + " of " + open.times.length;
    var focused = document.activeElement;
    $("ov-map-prev").disabled = at === 0;
    $("ov-map-next").disabled = at === open.times.length - 1;
    // the arrow pressed is greyed at the first or the last: the focus stays in the pop-out
    if (focused && focused.disabled) ($("ov-map-prev").disabled ? $("ov-map-next") : $("ov-map-prev")).focus();
    measures(from.measures[time]);
  }

  // stratification: the measures of the cast, under its temperature
  function measures(list) {
    if (!list) { $("ov-map-measures").replaceChildren(); return; }
    var body = element("tbody");
    list.forEach(function (line) {
      body.append(element("tr", {}, element("th", { scope: "row" }, line[0] + (line[1] ? " (" + line[1] + ")" : "")),
        element("td", {}, number(line[2])), element("td", {}, number(line[3]))));
    });
    $("ov-map-measures").replaceChildren(element("table", { class: "ov-map-table" },
      element("thead", {}, element("tr", {}, element("th", { scope: "col" }, "Measure"),
        element("th", { scope: "col" }, "Observations"), element("th", { scope: "col" }, "Model"))), body));
  }

  function step(by) {
    if (!open || !open.profile || !plot) return;
    var to = open.at + by;
    if (to >= 0 && to < open.times.length) show(to);
  }

  function shut() {
    if ($("ov-map-dialog").hidden) return;
    $("ov-map-dialog").hidden = true;
    document.body.classList.remove("ov-dialog-open");
    settings.closed();
    open = null;
    (before && before !== document.body && document.contains(before) ? before : $("ov-map-box")).focus({ preventScroll: true });
  }

  // let go of the map and of everything read, as its page is left
  function leave() {
    asked += 1;
    shut();
    openMonths(false);
    release(map);
    if (plot) release(plot.views);
    map = plot = shown = null;
    indexes = {}; files = {}; loading = {}; months = {};
    $("ov-map-figure").replaceChildren();
    $("ov-map-plot").replaceChildren();
    $("ov-map-about").textContent = "";
  }

  function start() {
    document.querySelectorAll(".ov-map-pick").forEach(function (button) {
      button.addEventListener("click", function () { if (button.dataset.id !== shown || !map) pick(button.dataset.id); });
    });
    window.addEventListener("resize", function () { if (map) size(indexes[shown]); });
    $("ov-map-months").addEventListener("click", function () { openMonths($("ov-map-month-list").hidden); });
    $("ov-map-month-list").addEventListener("change", function (event) { ticked(event.target); });
    // the list closes at a click or a move of the keys anywhere else, and at Escape, which then does nothing more
    ["pointerdown", "focusin"].forEach(function (type) {
      document.addEventListener(type, function (event) { if (!$("ov-map-month").contains(event.target)) openMonths(false); }, true);
    });
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || $("ov-map-month-list").hidden) return;
      event.preventDefault();
      event.stopPropagation();
      openMonths(false);
      $("ov-map-months").focus();
    }, true);
    $("ov-map-times").addEventListener("change", function () { if (open && plot) show(Number(this.value)); });
    $("ov-map-close").addEventListener("click", shut);
    $("ov-map-prev").addEventListener("click", function () { step(-1); });
    $("ov-map-next").addEventListener("click", function () { step(1); });
    // (not the second click of a double one, whose first opened it)
    $("ov-map-dialog").addEventListener("click", function (event) { if (event.target === this && event.detail < 2) shut(); });
    document.addEventListener("keydown", function (event) {
      if ($("ov-map-dialog").hidden) return;
      if (event.key === "Escape") { shut(); return; }
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      // the list of times has the keys to itself
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.target === $("ov-map-times")) return;
      event.preventDefault();
      step(event.key === "ArrowLeft" ? -1 : 1);
    });
    var first = document.querySelector(".ov-map-pick");
    if (first) pick(first.dataset.id);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();

  return {
    index: index, rows: rows, about: about, row: row, tick: tick, monthOf: monthOf, tapped: tapped, number: number,
    setup: setup, pick: pick, leave: leave, selection: selection, area: area, colours: colours,
    // for the tests: where a location of the months looked at is on the screen, and what is drawn in the pop-out
    where: function (i) {
      var figure = map[0].model, source = model(map, "mm-locations").data, box = $("ov-map-figure").getBoundingClientRect();
      var frame = map[0].frame.bbox;
      return [box.left + frame.left + (source.lon[i] - figure.x_range.start) / (figure.x_range.end - figure.x_range.start) * frame.width,
        box.top + frame.top + (figure.y_range.end - source.lat[i]) / (figure.y_range.end - figure.y_range.start) * frame.height];
    },
    state: function () {
      return {
        shown: shown, months: shown && (months[shown] || monthsOf(indexes[shown])),
        ready: Boolean(map) && $("ov-map-busy").hidden,
        locations: map ? model(map, "mm-locations").data.lon.length : 0,
        colours: map ? barsOf(map).filter(function (bar) { return bar.visible; }).map(function (bar) {
          var used = model(map, "mm-points").glyph.fill_color.transform;
          return { log: bar.name === "mm-bar-log", low: used.low, high: used.high, same: used === bar.color_mapper };
        }) : [],
        kinds: map ? Array.from(view().kind) : [],
        drawn: open && plot ? Object.fromEntries(["depth", "model", "observation", "time"].map(function (key) {
          return [key, open.drawn[key].slice()];
        })) : null,
      };
    },
  };
})();
