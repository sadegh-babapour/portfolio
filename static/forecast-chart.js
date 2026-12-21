// Chart tools on the forecast pages (/forecast, /forecast/field, /forecast/water).
//
// The charts are drawn on the server (app/forecast/plot.py). Above each interactive chart is a
// small toolbar (app/pages/forecast.py chart_tools): the reader picks what a drag on the chart
// does, and only that tool reacts, so the gestures never compete:
//   Fit start  drag anywhere across the chart: the dashed line follows, snapped to a month and
//              never past the latest start that still leaves enough months to fit; it refits
//              when you let go. "Default start" clears it.
//   Zoom       drag a box (a flat box zooms the bottom axis only); double-click or "Zoom out"
//              goes back. The range goes in a hidden field (zoom, zoom_wor, ...) as
//              "x0,x1,y0,y1", so a link keeps it.
//   Clean      (single well) a loop leaves the points inside out of the fit, or brings them back
//              if all were out; a tap switches one point. Nothing refits until "Done";
//              "Cancel" or Escape leaves the data as it was. Undo steps back; "Original data"
//              brings every month back.
// Escape also cancels a drag in progress. Everything here only edits form fields and fires
// "change"; the page's own script (forecast.js, forecast-live.js) refits and redraws.
// Without JavaScript none of this shows; the form's own fields do the same jobs.
(function () {
  "use strict";

  const panel = document.getElementById("results");
  const form = document.querySelector("form.fc-form");
  if (!panel || !form) return;
  const page = panel.closest(".fc-page");
  const SVG_NS = "http://www.w3.org/2000/svg";
  const MIN_BOX = 10; // drawing units; a smaller drag is a click, not a zoom
  const TAP = 8; // screen px; a lasso (or a fit-start drag) smaller than this is a tap
  const TAP_REACH = 14; // screen px; a tap takes the nearest point within this
  const CLEARS_EVERY_ZOOM = new Set(["units", "well_id", "field_id", "product", "basis", "normalize", "stat", "csv"]);

  const chosen = {}; // chart name -> tool, kept across redraws (never "clean": that is a session)
  let drag = null; // the drag in progress: { cancel() }

  // --- Form fields ----------------------------------------------------------------------
  function input(name) {
    const found = form.elements.namedItem(name);
    return found instanceof HTMLInputElement ? found : null;
  }
  function value(name) {
    const field = input(name);
    return field ? field.value : "";
  }
  // Set a field and tell the page's script, which refits on "change".
  function set(name, text) {
    const field = input(name);
    if (!field || field.value === text) return;
    field.value = text;
    field.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // --- Geometry -------------------------------------------------------------------------
  function frame(svg) {
    const [left, top, width, height] = svg.dataset.frame.split(" ").map(Number);
    return { left, top, width, height, right: left + width, bottom: top + height };
  }
  function axis(svg, which) {
    const [, log, lo, hi] = svg.dataset[which].split(" ");
    return { log: log === "1", lo: Number(lo), hi: Number(hi) };
  }
  // Share of the way along an axis -> the data value there (log axes are stored in decades).
  function valueAt(ax, share) {
    const v = ax.lo + share * (ax.hi - ax.lo);
    return ax.log ? Math.pow(10, v) : v;
  }
  const tidy = (v) => String(Number(v.toPrecision(6)));
  const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
  function svgPoint(svg, event) {
    return new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
  }
  function within(f, x, y) {
    return x >= f.left - 0.5 && x <= f.right + 0.5 && y >= f.top - 0.5 && y <= f.bottom + 0.5;
  }

  // Follow one pointer until it lifts; Escape (or a lost pointer) cancels.
  function track(svg, event, onMove, onEnd) {
    if (drag) drag.cancel();
    svg.setPointerCapture(event.pointerId);
    const move = (e) => onMove(svgPoint(svg, e), e);
    const finish = (done, e) => {
      svg.removeEventListener("pointermove", move);
      svg.removeEventListener("pointerup", up);
      svg.removeEventListener("pointercancel", cancel);
      if (svg.hasPointerCapture(event.pointerId)) svg.releasePointerCapture(event.pointerId);
      drag = null;
      onEnd(done ? svgPoint(svg, e) : null, e);
    };
    const up = (e) => finish(true, e);
    const cancel = (e) => finish(false, e);
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerup", up);
    svg.addEventListener("pointercancel", cancel);
    drag = { cancel: () => finish(false, null) };
  }

  // --- Which tool -----------------------------------------------------------------------
  const toolsOf = (name) => panel.querySelector('.fc-tools[data-chart="' + name + '"]');
  const chartsOf = (name) => [...panel.querySelectorAll('svg.fc-chart[data-zoom="' + name + '"]')];
  function toolOf(svg) {
    const bar = toolsOf(svg.dataset.zoom);
    return bar ? bar.dataset.tool : "zoom";
  }

  function setTool(bar, tool) {
    const name = bar.dataset.chart;
    if (!bar.dataset.tools.split(" ").includes(tool)) tool = bar.dataset.tools.split(" ")[0];
    if (cleaning && tool !== "clean") finishCleaning(true);
    if (tool === "clean" && !cleaning) startCleaning();
    bar.dataset.tool = tool;
    if (tool !== "clean") chosen[name] = tool;
    bar.querySelectorAll(".fc-tool").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tool === tool)));
    chartsOf(name).forEach((svg) => { svg.dataset.tool = tool; });
    showCleaning();
  }

  // After every redraw: bring back each chart's tool.
  function restore() {
    panel.querySelectorAll(".fc-tools").forEach((bar) => {
      const name = bar.dataset.chart;
      setTool(bar, cleaning && bar.querySelector('[data-tool="clean"]') ? "clean" : chosen[name] || bar.dataset.tool);
    });
    showCleaning();
  }

  // --- Fit start ------------------------------------------------------------------------
  function handleOf(svg) {
    let handle = svg.querySelector(".fc-handle");
    if (!handle) { // hidden by a zoom: draw a fresh one
      const f = frame(svg);
      handle = document.createElementNS(SVG_NS, "g");
      handle.setAttribute("class", "fc-handle");
      const line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("class", "fc-handle-line");
      line.setAttribute("y1", f.top);
      line.setAttribute("y2", f.bottom);
      const label = document.createElementNS(SVG_NS, "text");
      label.setAttribute("class", "fc-tick fc-handle-label");
      label.setAttribute("y", f.bottom - 8);
      handle.append(line, label);
      svg.appendChild(handle);
    }
    return handle;
  }

  function dragFit(svg, event) {
    const f = frame(svg);
    const latest = svg.dataset.latest || "9999-12";
    // Months shown in the frame (a zoom can leave some outside), one x each.
    const months = new Map();
    svg.querySelectorAll("circle[data-key]").forEach((c) => {
      const x = Number(c.getAttribute("cx"));
      if (x >= f.left - 0.5 && x <= f.right + 0.5 && !months.has(c.dataset.key)) months.set(c.dataset.key, x);
    });
    const points = [...months].map(([key, x]) => ({ key, x }));
    const allowed = points.filter((p) => p.key <= latest);
    if (!allowed.length) return;
    const handle = handleOf(svg);
    const line = handle.querySelector(".fc-handle-line");
    const label = handle.querySelector(".fc-handle-label");
    const before = { x: line.getAttribute("x1"), text: label.textContent, lx: label.getAttribute("x"), anchor: label.getAttribute("text-anchor") };
    const startKey = value(svg.dataset.handle) || (before.text.match(/\d{4}-\d{2}/) || [""])[0];
    // The months too late to start a fit from, shaded while dragging.
    const lateX = Math.min(...points.filter((p) => p.key > latest).map((p) => p.x), Infinity);
    let nogo = null;
    if (Number.isFinite(lateX)) {
      nogo = document.createElementNS(SVG_NS, "rect");
      nogo.setAttribute("class", "fc-nogo");
      const from = Math.max(f.left, lateX - 3);
      nogo.setAttribute("x", from);
      nogo.setAttribute("y", f.top);
      nogo.setAttribute("width", Math.max(0, f.right - from));
      nogo.setAttribute("height", f.height);
      svg.insertBefore(nogo, handle);
    }
    let pick = null;
    let moved = false; // a click without a drag changes nothing
    const startX = event.clientX;
    const place = (p, e) => {
      if (e && Math.abs(e.clientX - startX) >= TAP) moved = true;
      const x = clamp(p.x, f.left, f.right);
      pick = allowed.reduce((best, q) => (Math.abs(q.x - x) < Math.abs(best.x - x) ? q : best));
      const atLatest = pick.key === latest && x > pick.x + 4;
      line.setAttribute("x1", pick.x);
      line.setAttribute("x2", pick.x);
      label.textContent = "fit from " + pick.key + (atLatest ? " (latest)" : "");
      const right = pick.x + 6 + label.getComputedTextLength() <= f.right;
      label.setAttribute("x", right ? pick.x + 6 : pick.x - 6);
      label.setAttribute("text-anchor", right ? "start" : "end");
    };
    handle.classList.add("is-dragging");
    place(svgPoint(svg, event));
    track(svg, event, place, (end) => {
      handle.classList.remove("is-dragging");
      if (nogo) nogo.remove();
      if (end && moved && pick && pick.key !== startKey) {
        set(svg.dataset.handle, pick.key);
        return;
      }
      // Cancelled, or let go where it started: put the line back as it was.
      if (before.x === null) {
        handle.remove();
        return;
      }
      line.setAttribute("x1", before.x);
      line.setAttribute("x2", before.x);
      label.textContent = before.text;
      if (before.lx !== null) label.setAttribute("x", before.lx);
      if (before.anchor !== null) label.setAttribute("text-anchor", before.anchor);
    });
  }

  // --- Zoom -----------------------------------------------------------------------------
  function dragZoom(svg, event) {
    const f = frame(svg);
    const start = svgPoint(svg, event);
    const box = document.createElementNS(SVG_NS, "rect");
    box.setAttribute("class", "fc-zoom-box");
    svg.appendChild(box);
    let x0 = start.x, x1 = start.x, y0 = start.y, y1 = start.y;
    const draw = (p) => {
      x0 = Math.min(start.x, clamp(p.x, f.left, f.right));
      x1 = Math.max(start.x, clamp(p.x, f.left, f.right));
      y0 = Math.min(start.y, clamp(p.y, f.top, f.bottom));
      y1 = Math.max(start.y, clamp(p.y, f.top, f.bottom));
      const flat = y1 - y0 < MIN_BOX; // a flat box zooms the bottom axis only
      box.setAttribute("x", x0);
      box.setAttribute("width", x1 - x0);
      box.setAttribute("y", flat ? f.top : y0);
      box.setAttribute("height", flat ? f.height : y1 - y0);
    };
    track(svg, event, draw, (end) => {
      box.remove();
      if (!end || x1 - x0 < MIN_BOX) return;
      const ax = axis(svg, "x");
      const ay = axis(svg, "y");
      const flat = y1 - y0 < MIN_BOX;
      const xs = [valueAt(ax, (x0 - f.left) / f.width), valueAt(ax, (x1 - f.left) / f.width)];
      const ys = flat ? [valueAt(ay, 0), valueAt(ay, 1)]
        : [valueAt(ay, (f.bottom - y1) / f.height), valueAt(ay, (f.bottom - y0) / f.height)];
      set(svg.dataset.zoom, [...xs, ...ys].map(tidy).join(","));
    });
  }

  // --- Clean ----------------------------------------------------------------------------
  let cleaning = false;
  let pending = null; // the months left out, while a session is open
  let undoStack = []; // earlier lists, newest last
  let sessionStart = 0; // undo depth when the session began (Cancel drops the session's steps)

  function monthIndex(text) {
    const [year, month] = text.split("-").map(Number);
    return year * 12 + month - 1;
  }
  function monthText(index) {
    return Math.floor(index / 12) + "-" + String((index % 12) + 1).padStart(2, "0");
  }
  // "2015-03, 2016-01..2016-06" <-> a Set of "YYYY-MM" (app/forecast/api.py parse_months).
  function parseMonths(text) {
    const out = new Set();
    for (const item of (text || "").split(/[,;\s]+/)) {
      if (!item) continue;
      const [a, b] = item.split("..");
      if (!/^\d{4}-\d{2}$/.test(a) || (b !== undefined && !/^\d{4}-\d{2}$/.test(b))) continue;
      let lo = monthIndex(a);
      let hi = monthIndex(b || a);
      if (hi < lo) [lo, hi] = [hi, lo];
      for (let i = lo; i <= hi && out.size < 1200; i++) out.add(monthText(i));
    }
    return out;
  }
  function formatMonths(months) {
    const sorted = [...months].map(monthIndex).sort((x, y) => x - y);
    const parts = [];
    for (let i = 0; i < sorted.length; i++) {
      let j = i;
      while (j + 1 < sorted.length && sorted[j + 1] === sorted[j] + 1) j++;
      parts.push(j === i ? monthText(sorted[i]) : monthText(sorted[i]) + ".." + monthText(sorted[j]));
      i = j;
    }
    return parts.join(",");
  }
  const saved = () => parseMonths(value("exclude"));
  const current = () => (cleaning ? pending : saved());

  function startCleaning() {
    cleaning = true;
    sessionStart = undoStack.length;
    pending = saved();
  }
  function finishCleaning(keep) {
    if (!cleaning) return;
    const text = formatMonths(pending);
    cleaning = false;
    pending = null;
    if (!keep) undoStack.length = sessionStart;
    showCleaning(); // the form must be usable again before it refits
    if (keep && text !== formatMonths(saved())) set("exclude", text);
  }
  // Leave Clean for the tool used before it.
  function leaveClean(keep) {
    finishCleaning(keep);
    const bar = panel.querySelector('.fc-tools[data-tool="clean"]');
    if (bar) setTool(bar, chosen[bar.dataset.chart] || "fit");
  }

  // Buttons, point styles and the rest of the page in line with the session.
  function showCleaning() {
    page.classList.toggle("is-cleaning", cleaning);
    form.inert = cleaning; // nothing refits mid-selection
    panel.querySelectorAll(".fc-toolbar .fc-seg").forEach((group) => { group.inert = cleaning; });
    const done = document.getElementById("fc-clean-done");
    if (!done) return;
    const months = current();
    done.querySelector("span").textContent = cleaning ? "Done (" + months.size + " left out)" : "Done";
    done.disabled = !cleaning || formatMonths(pending) === formatMonths(saved());
    document.getElementById("fc-clean-undo").disabled = !cleaning || undoStack.length <= sessionStart;
    document.getElementById("fc-clean-reset").disabled = months.size === 0;
    panel.querySelectorAll("circle[data-key]").forEach((point) => {
      point.classList.toggle("is-picked", cleaning && months.has(point.dataset.key));
    });
  }

  function lasso(svg, event) {
    const f = frame(svg);
    const path = [[event.clientX, event.clientY]];
    const loop = document.createElementNS(SVG_NS, "polygon");
    loop.setAttribute("class", "fc-lasso");
    svg.appendChild(loop);
    const toSvg = svg.getScreenCTM().inverse();
    track(svg, event, (p, e) => {
      path.push([e.clientX, e.clientY]);
      loop.setAttribute("points", path.map(([x, y]) => {
        const q = new DOMPoint(x, y).matrixTransform(toSvg);
        return q.x.toFixed(1) + "," + q.y.toFixed(1);
      }).join(" "));
    }, (end) => {
      loop.remove();
      if (end) pick(svg, f, path);
    });
  }

  function centre(point) {
    const box = point.getBoundingClientRect();
    return [box.left + box.width / 2, box.top + box.height / 2];
  }
  function inside([x, y], polygon) {
    let hit = false;
    for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
      const [xi, yi] = polygon[i];
      const [xj, yj] = polygon[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
    }
    return hit;
  }

  function pick(svg, f, path) {
    // Only points shown inside the frame (a zoom clips the rest).
    const points = [...svg.querySelectorAll("circle[data-key]")]
      .filter((c) => within(f, Number(c.getAttribute("cx")), Number(c.getAttribute("cy"))));
    const xs = path.map((p) => p[0]);
    const ys = path.map((p) => p[1]);
    const tap = Math.max(...xs) - Math.min(...xs) < TAP && Math.max(...ys) - Math.min(...ys) < TAP;
    let keys;
    if (tap) {
      let best = null;
      let bestDistance = TAP_REACH;
      for (const point of points) {
        const [cx, cy] = centre(point);
        const distance = Math.hypot(cx - path[0][0], cy - path[0][1]);
        if (distance <= bestDistance) {
          best = point;
          bestDistance = distance;
        }
      }
      keys = best ? [best.dataset.key] : [];
    } else {
      keys = points.filter((point) => inside(centre(point), path)).map((point) => point.dataset.key);
    }
    if (!keys.length) return;
    undoStack.push(formatMonths(pending));
    if (undoStack.length > 50) { undoStack.shift(); sessionStart = Math.max(0, sessionStart - 1); }
    // All already out: bring them back. Otherwise: leave them all out.
    const allOut = keys.every((key) => pending.has(key));
    keys.forEach((key) => (allOut ? pending.delete(key) : pending.add(key)));
    showCleaning();
  }

  // --- Events ---------------------------------------------------------------------------
  panel.addEventListener("pointerdown", (event) => {
    if (event.button > 0) return;
    const svg = event.target.closest("svg.fc-chart[data-frame]");
    if (!svg || !svg.dataset.zoom) return;
    const f = frame(svg);
    const p = svgPoint(svg, event);
    if (!within(f, p.x, p.y)) return; // the axes and legend stay free for scrolling
    const tool = toolOf(svg);
    if (tool === "clean") {
      if (!cleaning) return;
      event.preventDefault();
      lasso(svg, event);
    } else if (tool === "fit" && svg.dataset.handle) {
      event.preventDefault();
      dragFit(svg, event);
    } else if (tool === "zoom") {
      event.preventDefault();
      dragZoom(svg, event);
    }
  });

  panel.addEventListener("dblclick", (event) => {
    const svg = event.target.closest("svg.fc-chart[data-zoom]");
    if (svg && toolOf(svg) !== "clean") set(svg.dataset.zoom, "");
  });

  panel.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button || button.disabled) return;
    if (button.matches(".fc-tool")) {
      setTool(button.closest(".fc-tools"), button.dataset.tool);
    } else if (button.dataset.clear) {
      set(button.dataset.clear, ""); // Zoom out, Default start, the error panel's way back
    } else if (button.id === "fc-clean-done") {
      leaveClean(true);
    } else if (button.id === "fc-clean-cancel") {
      leaveClean(false);
    } else if (button.id === "fc-clean-undo" && cleaning && undoStack.length > sessionStart) {
      pending = parseMonths(undoStack.pop());
      showCleaning();
    } else if (button.id === "fc-clean-reset" && cleaning) {
      undoStack.push(formatMonths(pending));
      pending = new Set();
      showCleaning();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (drag) drag.cancel();
    else if (cleaning) leaveClean(false);
  });

  // A zoom is in the units of one view: changing that chart's axes clears it, and a new well,
  // field or unit clears them all. Runs before the page's own handlers (capture), so the refit
  // they send already leaves the stale zoom out. A new well also starts the cleaning afresh.
  document.addEventListener("change", (event) => {
    const target = event.target;
    if (!target.name || target.name.startsWith("zoom")) return;
    if (CLEARS_EVERY_ZOOM.has(target.name)) {
      form.querySelectorAll('input[type="hidden"][name^="zoom"]').forEach((field) => { field.value = ""; });
      if (target.name === "well_id" || target.name === "csv") undoStack = [];
      return;
    }
    const toolbar = target.closest(".fc-toolbar");
    if (!toolbar) return;
    let next = toolbar.nextElementSibling;
    while (next && !next.matches(".fc-figure")) next = next.nextElementSibling;
    const svg = next && next.querySelector("svg[data-zoom]");
    const field = svg && input(svg.dataset.zoom);
    if (field) field.value = "";
  }, true);
  const clearUpload = document.getElementById("fc-clear-upload");
  if (clearUpload) clearUpload.addEventListener("click", () => { undoStack = []; });

  // The page's script swaps the results panel on every refit: set the tools up again.
  new MutationObserver(() => {
    drag = null; // its chart is gone
    restore();
  }).observe(panel, { childList: true });
  restore();
})();
