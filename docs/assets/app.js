/* Local Gap: picks a hardware class, updates the headline, and draws the two history charts.
   All numbers come from the JSON embedded in the page (also served at data/gap.json).
   Model names are data from a CSV, so they only ever reach the DOM through textContent. */
(function () {
  "use strict";

  var dataEl = document.getElementById("gap-data");
  if (!dataEl) return;
  var data;
  try {
    data = JSON.parse(dataEl.textContent);
  } catch (err) {
    return;
  }

  var DAY = 86400000;
  var DAYS_PER_MONTH = 30.4375;
  var SVG = "http://www.w3.org/2000/svg";
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  var tiers = data.tiers;
  var frontier = data.frontier_history || [];
  var asOf = parseDate(data.as_of);
  var plot = document.getElementById("plot");
  var legend = document.getElementById("legend");
  var levels = document.getElementById("levels");
  var levelsLegend = document.getElementById("levels-legend");
  var tip = document.getElementById("tip");
  var heroValue = document.getElementById("hero-value");
  var heroSummary = document.getElementById("hero-summary");
  var heroRange = document.getElementById("hero-range");
  var rows = Array.prototype.slice.call(document.querySelectorAll(".row[data-tier]"));
  var blocks = Array.prototype.slice.call(document.querySelectorAll(".per-tier[data-tier]"));
  var radios = Array.prototype.slice.call(document.querySelectorAll('input[name="tier"]'));

  var selected = initialTier();
  /* One record per chart: its drawn geometry and the date under its crosshair. */
  var gapChart = { el: plot, geo: null, cursor: asOf, timer: null };
  var levelChart = { el: levels, geo: null, cursor: asOf, timer: null };

  // ---------------------------------------------------------------- helpers

  function parseDate(iso) {
    var p = iso.split("-");
    return Date.UTC(+p[0], +p[1] - 1, +p[2]);
  }

  function fmtDate(ms) {
    var d = new Date(ms);
    return d.getUTCDate() + " " + MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }

  function fmtMonths(days) {
    return (days / DAYS_PER_MONTH).toFixed(1);
  }

  /* "32 GB" + "128 GB" -> "32, 128 GB": one short label for lines that end together. */
  function joinLabels(names) {
    if (names.length < 2) return names[0];
    var allGb = names.every(function (n) {
      return / GB$/.test(n);
    });
    if (!allGb) return names.join(", ");
    return (
      names
        .map(function (n) {
          return n.replace(/ GB$/, "");
        })
        .join(", ") + " GB"
    );
  }

  function tierById(id) {
    for (var i = 0; i < tiers.length; i++) if (tiers[i].id === id) return tiers[i];
    return null;
  }

  function initialTier() {
    var fromHash = tierById(location.hash.replace("#", ""));
    if (fromHash) return fromHash;
    for (var i = 0; i < radios.length; i++) if (radios[i].checked) return tierById(radios[i].value) || tiers[0];
    return tiers[0];
  }

  function segmentAt(tier, t) {
    var current = null;
    for (var i = 0; i < tier.segments.length; i++) {
      if (parseDate(tier.segments[i].start) <= t) current = tier.segments[i];
      else break;
    }
    return current;
  }

  function frontierAt(t) {
    var current = null;
    for (var i = 0; i < frontier.length; i++) {
      if (parseDate(frontier[i].date) <= t) current = frontier[i];
      else break;
    }
    return current;
  }

  /* Days behind on day t, or null before the class has any scored model. */
  function lagDays(tier, t) {
    var seg = segmentAt(tier, t);
    if (!seg) return null;
    if (!seg.matched_released) return 0;
    return Math.max(0, Math.round((t - parseDate(seg.matched_released)) / DAY));
  }

  /* The line for one class: straight climbs, with a vertical drop at each new model. */
  function seriesPoints(tier, t0, t1) {
    var pts = [];
    var segs = tier.segments;
    for (var i = 0; i < segs.length; i++) {
      var start = Math.max(parseDate(segs[i].start), t0);
      var end = Math.min(i + 1 < segs.length ? parseDate(segs[i + 1].start) : t1, t1);
      if (end < t0 || start > t1 || end < start) continue;
      var matched = segs[i].matched_released ? parseDate(segs[i].matched_released) : null;
      var lag = function (t) {
        return matched === null ? 0 : Math.max(0, (t - matched) / DAY) / DAYS_PER_MONTH;
      };
      pts.push([start, lag(start)]);
      if (matched !== null && matched > start && matched < end) pts.push([matched, 0]);
      pts.push([end, lag(end)]);
    }
    return pts;
  }

  /* The steps of a staircase inside the chart's dates: the level in force at the
     left edge, then one step per release. */
  function stepsIn(list, t0, t1) {
    var out = [];
    var before = null;
    list.forEach(function (p) {
      if (p.t <= t0) before = p;
      else if (p.t <= t1) out.push({ t: p.t, v: p.v, name: p.name, release: true });
    });
    if (before) out.unshift({ t: t0, v: before.v, name: before.name, release: before.t === t0 });
    return out;
  }

  function stepPath(pts, x, y, tEnd) {
    if (!pts.length) return "";
    var d = "M" + x(pts[0].t).toFixed(1) + " " + y(pts[0].v).toFixed(1);
    for (var i = 1; i < pts.length; i++) d += "H" + x(pts[i].t).toFixed(1) + "V" + y(pts[i].v).toFixed(1);
    return d + "H" + x(tEnd).toFixed(1);
  }

  function el(name, attrs, text) {
    var node = document.createElementNS(SVG, name);
    for (var key in attrs) node.setAttribute(key, attrs[key]);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function html(name, className, text) {
    var node = document.createElement(name);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function chartDates() {
    var t0 = parseDate(plot.getAttribute("data-start") || data.as_of);
    var t1 = asOf;
    if (t0 >= t1) t0 = t1 - 365 * DAY;
    return [t0, t1];
  }

  /* Quarter ticks along the bottom. Januaries are always labelled; other labels
     are added only where they do not run into a label that is already there. */
  function drawTimeAxis(svg, x, t0, t1, x0, x1, y0, narrow) {
    var ticks = [];
    var d = new Date(t0);
    var cur = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + (d.getUTCDate() > 1 ? 1 : 0), 1);
    while (cur <= t1) {
      var cd = new Date(cur);
      var month = cd.getUTCMonth();
      if (month % 3 === 0) {
        var year = cd.getUTCFullYear();
        var first = ticks.length === 0;
        var tick = { t: cur, label: null, rank: 0 };
        if (month === 0) {
          tick.label = narrow ? String(year) : "Jan " + year;
          tick.rank = 3;
        } else if (first) {
          tick.label = MONTHS[month] + " " + year;
          tick.rank = 2;
        } else if (!narrow) {
          tick.label = MONTHS[month];
          tick.rank = 1;
        }
        ticks.push(tick);
      }
      cur = Date.UTC(cd.getUTCFullYear(), month + 1, 1);
    }
    var taken = [];
    ticks
      .slice()
      .sort(function (a, b) {
        return b.rank - a.rank || a.t - b.t;
      })
      .forEach(function (tick) {
        if (tick.label === null) return;
        var tx = x(tick.t);
        var w = tick.label.length * 6.6;
        var anchor = tx + w / 2 > x1 ? "end" : tx - w / 2 < x0 ? "start" : "middle";
        var left = anchor === "middle" ? tx - w / 2 : anchor === "end" ? tx - w : tx;
        var clash = taken.some(function (span) {
          return left < span[1] + 8 && left + w > span[0] - 8;
        });
        if (clash) return;
        taken.push([left, left + w]);
        svg.appendChild(el("text", { x: tx, y: y0 + 19, "text-anchor": anchor }, tick.label));
      });
    ticks.forEach(function (tick) {
      var tx = x(tick.t);
      svg.appendChild(el("line", { x1: tx, x2: tx, y1: y0, y2: y0 + 4, class: "base" }));
    });
  }

  // ---------------------------------------------------------------- headline and bars

  function sameAsSelected() {
    /* Other classes that currently run the very same model as the selected one. */
    if (!selected.now) return [];
    return tiers.filter(function (t) {
      return t !== selected && t.now && t.now.model.name === selected.now.model.name && t.now.lag_days === selected.now.lag_days;
    });
  }

  function renderHeadline() {
    heroValue.textContent = selected.now ? selected.now.lag_months.toFixed(1) : "n/a";
    heroSummary.textContent = selected.summary;
    if (heroRange) heroRange.textContent = selected.range ? selected.range.text : "";
    rows.forEach(function (row) {
      row.classList.toggle("is-selected", row.getAttribute("data-tier") === selected.id);
    });
    blocks.forEach(function (block) {
      block.hidden = block.getAttribute("data-tier") !== selected.id;
    });
    radios.forEach(function (radio) {
      radio.checked = radio.value === selected.id;
    });
  }

  function legendItem(className, text) {
    var item = html("span", className);
    item.appendChild(html("i"));
    item.appendChild(document.createTextNode(text));
    return item;
  }

  function renderLegend() {
    legend.textContent = "";
    var twins = sameAsSelected().map(function (t) {
      return t.label;
    });
    var name = selected.label + (twins.length ? " (" + twins.join(", ") + " runs the same model)" : "");
    legend.appendChild(legendItem("is-selected", name));
    legend.appendChild(legendItem("", "Other hardware classes"));
    legend.appendChild(html("span", "unit", "Months behind"));
  }

  function renderLevelsLegend() {
    if (!levelsLegend) return;
    levelsLegend.textContent = "";
    var local = selected.memory_gb ? "Best open-weight model that fits " + selected.label : "Best open-weight model of any size";
    levelsLegend.appendChild(legendItem("is-selected", local));
    levelsLegend.appendChild(legendItem("is-ref", "Best closed model"));
    if (selected.now && selected.now.matched) {
      levelsLegend.appendChild(legendItem("is-gap", "The gap today, " + selected.now.lag_months.toFixed(1) + " months"));
    }
    levelsLegend.appendChild(html("span", "unit", "Index score"));
  }

  // ---------------------------------------------------------------- chart 1: the gap in months

  function renderChart() {
    var width = Math.max(280, Math.round(plot.clientWidth));
    var height = width < 520 ? 270 : 350;
    var m = { top: 10, right: 70, bottom: 28, left: 26 };
    var dates = chartDates();
    var t0 = dates[0];
    var t1 = dates[1];

    var series = tiers.map(function (tier) {
      return { tier: tier, pts: seriesPoints(tier, t0, t1) };
    });
    var top = 0;
    series.forEach(function (s) {
      s.pts.forEach(function (p) {
        if (p[1] > top) top = p[1];
      });
    });
    var step = top > 24 ? 6 : 3;
    var yMax = Math.max(step * 2, Math.ceil((top * 1.06) / step) * step);
    var x0 = m.left;
    var x1 = width - m.right;
    var y0 = height - m.bottom;
    var y1 = m.top;
    var x = function (t) {
      return x0 + ((t - t0) / (t1 - t0)) * (x1 - x0);
    };
    var y = function (v) {
      return y0 - (v / yMax) * (y0 - y1);
    };

    var svg = el("svg", { viewBox: "0 0 " + width + " " + height, width: width, height: height, "aria-hidden": "true" });

    // Horizontal gridlines and their labels
    for (var v = 0; v <= yMax + 0.001; v += step) {
      svg.appendChild(el("line", { x1: x0, x2: x1, y1: y(v), y2: y(v), class: v === 0 ? "base" : "grid" }));
      svg.appendChild(el("text", { x: x0 - 8, y: y(v) + 4, "text-anchor": "end" }, String(v)));
    }
    drawTimeAxis(svg, x, t0, t1, x0, x1, y0, width < 520);

    // Lines: the selected class is drawn last so it sits on top
    var ordered = series.slice().sort(function (a, b) {
      return (a.tier === selected) - (b.tier === selected);
    });
    ordered.forEach(function (s) {
      if (!s.pts.length) return;
      var path = s.pts
        .map(function (p, i) {
          return (i ? "L" : "M") + x(p[0]).toFixed(1) + " " + y(p[1]).toFixed(1);
        })
        .join("");
      svg.appendChild(el("path", { d: path, class: "line" + (s.tier === selected ? " is-selected" : "") }));
    });

    // End markers and labels. The selected class always gets its value. Classes that
    // end on the same value share one name label, and a name is skipped where it
    // would run into a label that is already there.
    var placed = [];
    var groups = [];
    series.forEach(function (s) {
      if (!s.pts.length) return;
      var last = s.pts[s.pts.length - 1];
      var end = { ex: x(last[0]), ey: y(last[1]), value: last[1] };
      if (s.tier === selected) {
        placed.push(end.ey);
        end.selected = true;
        groups.unshift(end);
        return;
      }
      var twin = groups.filter(function (g) {
        return !g.selected && Math.abs(g.ey - end.ey) < 0.5;
      })[0];
      if (twin) twin.names.push(s.tier.label);
      else groups.push({ ex: end.ex, ey: end.ey, names: [s.tier.label] });
    });
    groups.forEach(function (g) {
      if (g.selected) return;
      var clash = placed.some(function (py) {
        return Math.abs(py - g.ey) < 15;
      });
      if (Math.abs(placed[0] - g.ey) >= 0.5) svg.appendChild(el("circle", { cx: g.ex, cy: g.ey, r: 3.5, class: "dot" }));
      if (clash) return;
      placed.push(g.ey);
      svg.appendChild(el("text", { x: g.ex + 10, y: g.ey + 4, class: "end-label" }, joinLabels(g.names)));
    });
    if (groups.length && groups[0].selected) {
      var sel = groups[0];
      svg.appendChild(el("circle", { cx: sel.ex, cy: sel.ey, r: 4.5, class: "dot is-selected" }));
      svg.appendChild(el("text", { x: sel.ex + 10, y: sel.ey + 4, class: "end-label is-selected" }, sel.value.toFixed(1) + " mo"));
    }

    // Crosshair layer (filled in on hover, touch or keyboard)
    var cross = el("g", { class: "crosshair", visibility: "hidden" });
    cross.appendChild(el("line", { class: "cross", y1: y1, y2: y0 }));
    series.forEach(function (s) {
      cross.appendChild(el("circle", { r: s.tier === selected ? 4.5 : 3.5, class: "dot" + (s.tier === selected ? " is-selected" : "") }));
    });
    svg.appendChild(cross);

    plot.textContent = "";
    plot.appendChild(svg);
    gapChart.geo = { t0: t0, t1: t1, x0: x0, x1: x1, x: x, y: y, cross: cross, series: series };
  }

  function tipRow(className, value, name) {
    var pair = html("div", "row-pair" + (className ? " " + className : ""));
    var key = html("dt");
    key.appendChild(html("i"));
    pair.appendChild(key);
    pair.appendChild(html("dd", "v", value));
    pair.appendChild(html("dd", "n", name));
    return pair;
  }

  function showGap(t) {
    var geo = gapChart.geo;
    if (!geo) return;
    t = Math.min(geo.t1, Math.max(geo.t0, Math.round(t / DAY) * DAY));
    gapChart.cursor = t;
    var cx = geo.x(t);
    var line = geo.cross.firstChild;
    line.setAttribute("x1", cx);
    line.setAttribute("x2", cx);
    var dots = geo.cross.querySelectorAll("circle");
    geo.series.forEach(function (s, i) {
      var lag = lagDays(s.tier, t);
      if (lag === null) {
        dots[i].setAttribute("visibility", "hidden");
      } else {
        dots[i].setAttribute("visibility", "inherit");
        dots[i].setAttribute("cx", cx);
        dots[i].setAttribute("cy", geo.y(lag / DAYS_PER_MONTH));
      }
    });
    geo.cross.setAttribute("visibility", "visible");

    tip.textContent = "";
    tip.appendChild(html("p", "tip-date", fmtDate(t)));
    var list = html("dl");
    tiers.forEach(function (tier) {
      var lag = lagDays(tier, t);
      list.appendChild(tipRow(tier === selected ? "is-selected" : "", lag === null ? "n/a" : fmtMonths(lag), tier.label));
    });
    tip.appendChild(list);
    var seg = segmentAt(selected, t);
    if (seg) {
      var lead = selected.memory_gb ? "Strongest that fits " + selected.label + ": " : "Strongest of any size: ";
      tip.appendChild(html("p", "tip-note", lead + seg.model));
    }

    var box = plot.getBoundingClientRect();
    placeTip(box.left + window.scrollX + cx, box.top + window.scrollY + 8, true);
  }

  // ---------------------------------------------------------------- chart 2: two staircases

  function renderLevels() {
    if (!levels) return;
    var width = Math.max(280, Math.round(levels.clientWidth));
    var height = width < 520 ? 270 : 350;
    var m = { top: 12, right: 70, bottom: 28, left: 34 };
    var dates = chartDates();
    var t0 = dates[0];
    var t1 = dates[1];

    var closed = stepsIn(
      frontier.map(function (r) {
        return { t: parseDate(r.date), v: r.score, name: r.model };
      }),
      t0,
      t1
    );
    var local = stepsIn(
      selected.segments.map(function (s) {
        return { t: parseDate(s.start), v: s.score, name: s.model };
      }),
      t0,
      t1
    );
    var values = closed.concat(local).map(function (p) {
      return p.v;
    });
    if (!values.length) {
      levels.textContent = "";
      levelChart.geo = null;
      return;
    }
    var low = Math.min.apply(null, values);
    var high = Math.max.apply(null, values);
    var step = high - low > 60 ? 20 : 10;
    var yMin = Math.floor(low / step) * step;
    var yMax = Math.ceil((high + 0.5) / step) * step;
    var x0 = m.left;
    var x1 = width - m.right;
    var y0 = height - m.bottom;
    var y1 = m.top;
    var x = function (t) {
      return x0 + ((t - t0) / (t1 - t0)) * (x1 - x0);
    };
    var y = function (v) {
      return y0 - ((v - yMin) / (yMax - yMin)) * (y0 - y1);
    };

    var svg = el("svg", { viewBox: "0 0 " + width + " " + height, width: width, height: height, "aria-hidden": "true" });
    for (var v = yMin; v <= yMax + 0.001; v += step) {
      svg.appendChild(el("line", { x1: x0, x2: x1, y1: y(v), y2: y(v), class: v === yMin ? "base" : "grid" }));
      svg.appendChild(el("text", { x: x0 - 8, y: y(v) + 4, "text-anchor": "end" }, String(v)));
    }
    drawTimeAxis(svg, x, t0, t1, x0, x1, y0, width < 520);

    // The gap, drawn sideways: from the day closed models reached today's local
    // level to today. Past the local model's release the local line itself is
    // that distance, so only the stretch before it needs drawing.
    var last = selected.segments.length ? selected.segments[selected.segments.length - 1] : null;
    if (last && last.matched_released && local.length) {
      var reached = parseDate(last.matched_released);
      var from = Math.max(t0, reached);
      var until = Math.max(t0, parseDate(last.start));
      var gy = y(last.score);
      if (from < until) svg.appendChild(el("line", { x1: x(from), x2: x(until), y1: gy, y2: gy, class: "gap-line" }));
      if (reached >= t0) svg.appendChild(el("line", { x1: x(reached), x2: x(reached), y1: gy - 6, y2: gy + 6, class: "gap-cap" }));
      svg.appendChild(el("line", { x1: x(t1), x2: x(t1), y1: gy - 6, y2: gy + 6, class: "gap-cap" }));
    }

    svg.appendChild(el("path", { d: stepPath(closed, x, y, t1), class: "step-ref" }));
    if (local.length) svg.appendChild(el("path", { d: stepPath(local, x, y, t1), class: "step-local" }));
    closed.forEach(function (p) {
      if (p.release) svg.appendChild(el("circle", { cx: x(p.t), cy: y(p.v), r: 3, class: "pt-ref" }));
    });
    local.forEach(function (p) {
      if (p.release) svg.appendChild(el("circle", { cx: x(p.t), cy: y(p.v), r: 3.5, class: "pt-local" }));
    });

    // Direct labels at the right end, kept apart when the two lines end close together
    var refY = closed.length ? y(closed[closed.length - 1].v) : null;
    var localY = local.length ? y(local[local.length - 1].v) : null;
    if (refY !== null) {
      var labelY = refY + 4;
      if (localY !== null && Math.abs(refY - localY) < 15) labelY = Math.min(refY, localY) - 6;
      svg.appendChild(el("text", { x: x1 + 10, y: labelY, class: "end-label" }, "Closed"));
    }
    if (localY !== null) {
      var localLabelY = localY + 4;
      if (refY !== null && Math.abs(refY - localY) < 15) localLabelY = Math.max(refY, localY) + 14;
      svg.appendChild(el("text", { x: x1 + 10, y: localLabelY, class: "end-label is-selected" }, selected.label));
    }

    var cross = el("g", { class: "crosshair", visibility: "hidden" });
    cross.appendChild(el("line", { class: "cross", y1: y1, y2: y0 }));
    cross.appendChild(el("circle", { r: 3.5, class: "pt-ref" }));
    cross.appendChild(el("circle", { r: 4.5, class: "pt-local" }));
    svg.appendChild(cross);

    levels.textContent = "";
    levels.appendChild(svg);
    levelChart.geo = { t0: t0, t1: t1, x0: x0, x1: x1, x: x, y: y, cross: cross };
  }

  function showLevels(t) {
    var geo = levelChart.geo;
    if (!geo) return;
    t = Math.min(geo.t1, Math.max(geo.t0, Math.round(t / DAY) * DAY));
    levelChart.cursor = t;
    var cx = geo.x(t);
    var line = geo.cross.firstChild;
    line.setAttribute("x1", cx);
    line.setAttribute("x2", cx);
    var best = frontierAt(t);
    var seg = segmentAt(selected, t);
    var dots = geo.cross.querySelectorAll("circle");
    [best ? best.score : null, seg ? seg.score : null].forEach(function (value, i) {
      if (value === null) {
        dots[i].setAttribute("visibility", "hidden");
      } else {
        dots[i].setAttribute("visibility", "inherit");
        dots[i].setAttribute("cx", cx);
        dots[i].setAttribute("cy", geo.y(value));
      }
    });
    geo.cross.setAttribute("visibility", "visible");

    tip.textContent = "";
    tip.appendChild(html("p", "tip-date", fmtDate(t)));
    var list = html("dl");
    if (best) list.appendChild(tipRow("is-ref", best.score.toFixed(1), best.model));
    if (seg) list.appendChild(tipRow("is-selected", seg.score.toFixed(1), seg.model));
    tip.appendChild(list);
    var lag = lagDays(selected, t);
    if (lag !== null) tip.appendChild(html("p", "tip-note", "The gap that day: " + fmtMonths(lag) + " months"));

    var box = levels.getBoundingClientRect();
    placeTip(box.left + window.scrollX + cx, box.top + window.scrollY + 8, true);
  }

  // ---------------------------------------------------------------- crosshair plumbing

  function hideCross(state) {
    if (state.geo) state.geo.cross.setAttribute("visibility", "hidden");
    tip.hidden = true;
  }

  /* Put the tooltip beside a page point, flipping to the left near the right edge. */
  function placeTip(px, py, below) {
    tip.hidden = false;
    var w = tip.offsetWidth;
    var h = tip.offsetHeight;
    var minX = window.scrollX + 8;
    var maxX = window.scrollX + document.documentElement.clientWidth - w - 8;
    var left = px + 14;
    if (left > maxX) left = px - w - 14;
    left = Math.max(minX, Math.min(left, maxX));
    var topPos = below ? py : py - h - 12;
    if (topPos < window.scrollY + 8) topPos = py + 16;
    tip.style.left = left + "px";
    tip.style.top = topPos + "px";
  }

  /* Hover, touch and keyboard for one chart. `show` draws its crosshair at a date. */
  function bindPlot(state, show) {
    var node = state.el;
    if (!node) return;
    var timeAt = function (event) {
      var geo = state.geo;
      var box = node.getBoundingClientRect();
      var share = (event.clientX - box.left - geo.x0) / (geo.x1 - geo.x0);
      return geo.t0 + Math.min(1, Math.max(0, share)) * (geo.t1 - geo.t0);
    };
    var hideSoon = function () {
      state.timer = setTimeout(function () {
        hideCross(state);
      }, 2500);
    };
    node.addEventListener("pointermove", function (event) {
      if (!state.geo) return;
      clearTimeout(state.timer);
      show(timeAt(event));
    });
    node.addEventListener("pointerdown", function (event) {
      if (!state.geo) return;
      clearTimeout(state.timer);
      show(timeAt(event));
    });
    node.addEventListener("pointerleave", function (event) {
      if (event.pointerType === "touch") hideSoon();
      else hideCross(state);
    });
    node.addEventListener("pointerup", function (event) {
      if (event.pointerType === "touch") hideSoon();
    });
    node.addEventListener("focus", function () {
      if (node.matches(":focus-visible")) show(state.cursor);
    });
    node.addEventListener("blur", function () {
      hideCross(state);
    });
    node.addEventListener("keydown", function (event) {
      if (!state.geo) return;
      var jump = (event.shiftKey ? 30 : 7) * DAY;
      if (event.key === "ArrowLeft") show(state.cursor - jump);
      else if (event.key === "ArrowRight") show(state.cursor + jump);
      else if (event.key === "Home") show(state.geo.t0);
      else if (event.key === "End") show(state.geo.t1);
      else if (event.key === "Escape") hideCross(state);
      else return;
      event.preventDefault();
    });
  }

  function bindRows() {
    rows.forEach(function (row) {
      var tier = tierById(row.getAttribute("data-tier"));
      if (!tier || !tier.now) return;
      var show = function (event) {
        tip.textContent = "";
        tip.appendChild(html("p", "tip-date", tier.label));
        var list = html("dl");
        list.appendChild(tipRow(tier === selected ? "is-selected" : "", tier.now.lag_days.toLocaleString("en-US") + " days", "behind"));
        tip.appendChild(list);
        tip.appendChild(html("p", "tip-note", tier.now.model.name));
        placeTip(event.pageX, event.pageY, false);
      };
      var plotEl = row.querySelector(".row-plot");
      if (!plotEl) return;
      plotEl.addEventListener("pointermove", show);
      plotEl.addEventListener("pointerleave", function () {
        tip.hidden = true;
      });
    });
  }

  // ---------------------------------------------------------------- selection

  function select(tier, fromHash) {
    if (!tier) return;
    selected = tier;
    renderHeadline();
    renderLegend();
    renderLevelsLegend();
    renderChart();
    renderLevels();
    if (!fromHash) {
      try {
        history.replaceState(null, "", "#" + tier.id);
      } catch (err) {
        /* the address bar is a convenience; the page works without it */
      }
    }
  }

  radios.forEach(function (radio) {
    radio.addEventListener("change", function () {
      if (radio.checked) select(tierById(radio.value));
    });
  });

  window.addEventListener("hashchange", function () {
    var tier = tierById(location.hash.replace("#", ""));
    if (tier && tier !== selected) select(tier, true);
  });

  var lastWidth = 0;
  var redraw = function () {
    var w = Math.round(plot.clientWidth);
    if (w && w !== lastWidth) {
      lastWidth = w;
      renderChart();
      renderLevels();
    }
  };
  if ("ResizeObserver" in window) new ResizeObserver(redraw).observe(plot);
  else window.addEventListener("resize", redraw);

  bindPlot(gapChart, showGap);
  bindPlot(levelChart, showLevels);
  bindRows();
  select(selected, true);
  lastWidth = Math.round(plot.clientWidth);
})();
