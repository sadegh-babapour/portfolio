// Zoom and the draggable fit start on the forecast charts (/forecast, /forecast/field,
// /forecast/water). The charts are drawn on the server (app/forecast/plot.py); this script only
// edits form fields and lets the page's own script refit and redraw:
//   - drag a box across a chart (mouse or pen) to zoom into it; a flat box zooms the bottom
//     axis only. Double-click, or "Reset zoom", zooms out. The range goes in a hidden field
//     (zoom, zoom_rollup, ...) as "x0,x1,y0,y1", so a link keeps it.
//   - drag the dashed "fit from" line (mouse, pen or touch) to a new month; it snaps to the
//     nearest point and refits on release. "Default fit start" clears it.
// A zoom belongs to one view: changing that chart's axes, or the units, well or field, clears it.
// Without JavaScript none of this shows; the form's own fields do the same jobs.
(function () {
  "use strict";

  const panel = document.getElementById("results");
  const form = document.querySelector("form.fc-form");
  if (!panel || !form) return;
  const page = panel.closest(".fc-page");
  const SVG_NS = "http://www.w3.org/2000/svg";
  const MIN_BOX = 10; // in drawing units; a smaller drag is a click, not a zoom
  const CLEARS_EVERY_ZOOM = new Set(["units", "well_id", "field_id", "product", "basis", "normalize", "stat"]);

  const busy = () => page.classList.contains("is-cleaning"); // the lasso owns the chart then

  function input(name) {
    const found = form.elements.namedItem(name);
    return found instanceof HTMLInputElement ? found : null;
  }

  // Set a form field and tell the page's script, which refits on "change".
  function set(name, value) {
    const field = input(name);
    if (!field || field.value === value) return;
    field.value = value;
    field.dispatchEvent(new Event("change", { bubbles: true }));
  }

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

  function track(svg, event, onMove, onEnd) {
    svg.setPointerCapture(event.pointerId);
    const move = (e) => onMove(svgPoint(svg, e));
    const end = (e) => {
      svg.removeEventListener("pointermove", move);
      svg.removeEventListener("pointerup", end);
      svg.removeEventListener("pointercancel", end);
      onEnd(e.type === "pointerup" ? svgPoint(svg, e) : null);
    };
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerup", end);
    svg.addEventListener("pointercancel", end);
  }

  // --- The fit-start line ----------------------------------------------------------------
  function dragHandle(svg, handle, event) {
    const name = handle.dataset.input;
    const lines = handle.querySelectorAll("line");
    const label = handle.querySelector("text");
    const points = [...svg.querySelectorAll("circle[data-key]")]
      .map((c) => ({ x: Number(c.getAttribute("cx")), key: c.dataset.key }));
    if (!points.length) return;
    const f = frame(svg);
    let chosen = null;
    const place = (p) => {
      const x = clamp(p.x, f.left, f.right);
      chosen = points.reduce((best, q) => (Math.abs(q.x - x) < Math.abs(best.x - x) ? q : best));
      lines.forEach((line) => {
        line.setAttribute("x1", chosen.x);
        line.setAttribute("x2", chosen.x);
      });
      const right = chosen.x + 6 + label.getComputedTextLength() <= f.right;
      label.setAttribute("x", right ? chosen.x + 6 : chosen.x - 6);
      label.setAttribute("text-anchor", right ? "start" : "end");
      label.textContent = "fit from " + chosen.key;
    };
    handle.classList.add("is-dragging");
    place(svgPoint(svg, event));
    track(svg, event, place, () => {
      handle.classList.remove("is-dragging");
      if (chosen) set(name, chosen.key);
    });
  }

  // --- Zoom ------------------------------------------------------------------------------
  function dragZoom(svg, event) {
    const f = frame(svg);
    const start = svgPoint(svg, event);
    if (start.x < f.left || start.x > f.right || start.y < f.top || start.y > f.bottom) return;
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

  panel.addEventListener("pointerdown", (event) => {
    if (busy() || event.button > 0) return;
    const svg = event.target.closest("svg.fc-chart[data-frame]");
    if (!svg) return;
    const handle = event.target.closest(".fc-handle");
    if (handle) {
      event.preventDefault();
      dragHandle(svg, handle, event);
    } else if (svg.dataset.zoom && event.pointerType !== "touch") {
      event.preventDefault();
      dragZoom(svg, event);
    }
  });

  panel.addEventListener("dblclick", (event) => {
    const svg = event.target.closest("svg.fc-chart[data-zoom]");
    if (svg && !busy()) set(svg.dataset.zoom, "");
  });

  panel.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-zoom-reset], button[data-fit-reset]");
    if (!button) return;
    if (button.dataset.zoomReset) set(button.dataset.zoomReset, "");
    else set(button.dataset.fitReset, "");
  });

  // A zoom is in the units of one view. Runs before the page's own change handlers (capture),
  // so the refit they send already leaves the stale zoom out.
  document.addEventListener("change", (event) => {
    const target = event.target;
    if (!target.name || target.name.startsWith("zoom")) return;
    if (CLEARS_EVERY_ZOOM.has(target.name)) {
      form.querySelectorAll('input[type="hidden"][name^="zoom"]').forEach((field) => { field.value = ""; });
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
})();
