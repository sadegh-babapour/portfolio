// /forecast: re-run the fit whenever a setting changes, without reloading the page.
//
// The page already works without this script: the form submits with GET and the server
// renders the result (app/pages/forecast.py). This script only
//   1. sends the settings to POST /forecast/results and swaps in the HTML it returns,
//   2. reads an uploaded CSV file (a GET form cannot send one),
//   3. keeps the address bar in step, so a link reproduces the same forecast,
//   4. adds data cleaning: a lasso on the chart to leave months out of the fit (below).
// The server escapes everything in the returned HTML, so it can go straight into the page.
(function () {
  "use strict";

  const form = document.getElementById("fc-form");
  const panel = document.getElementById("results");
  if (!form || !panel) return;

  const fileInput = document.getElementById("fc-file");
  const clearUpload = document.getElementById("fc-clear-upload");
  const limitInput = document.getElementById("fc-limit");
  const limitUnit = document.getElementById("fc-limit-unit");
  let uploadText = null; // the CSV text while an upload is in use
  let requestNumber = 0; // only the newest answer is shown
  let timer = null;

  // CSS hides the submit and Apply buttons: changes apply on their own.
  form.classList.add("is-live");
  panel.closest(".fc-page").classList.add("is-live");

  // Collect the form into the JSON body the server expects (app/forecast/api.py FitRequest).
  function settings() {
    const data = new FormData(form);
    const number = (name) => (data.get(name) === "" ? null : Number(data.get(name)));
    const body = {
      model: data.get("model"),
      allow_high_b: data.get("allow_high_b") === "on",
      terminal_decline_pct: number("terminal_decline_pct") ?? 0,
      economic_limit: number("economic_limit"),
      units: data.get("units"),
      basis: data.get("basis"),
      fit_start: data.get("fit_start") || null,
      exclude: data.get("exclude") || null,
      zoom: data.get("zoom") || null, // static/forecast-chart.js keeps this one up to date
      years_ahead: data.get("years_ahead") === "all" ? null : 10,
      // Chart view: what goes along the bottom, and linear or log scales.
      // The chart toolbar sits in the result panel but belongs to this form (form="fc-form").
      // "Bottom scale" is not shown for a date axis, so it can be missing.
      x_axis: data.get("x_axis") || "date",
      x_scale: data.get("x_scale") || "linear",
      y_scale: data.get("y_scale") || "log",
    };
    if (uploadText !== null) {
      body.csv = uploadText;
      body.product = data.get("product");
    } else {
      body.well_id = data.get("well_id");
    }
    return body;
  }

  async function update() {
    const mine = ++requestNumber;
    const body = settings();
    panel.classList.add("is-loading");
    let html;
    try {
      const response = await fetch("/forecast/results", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const type = response.headers.get("content-type") || "";
      if (type.includes("text/html")) {
        html = await response.text();
      } else {
        // FastAPI's own validation errors come back as JSON.
        html = '<div class="fc-results"><p class="fc-error" role="alert">' +
          "Some settings are out of range. Check the numbers and try again.</p></div>";
      }
    } catch (error) {
      html = '<div class="fc-results"><p class="fc-error" role="alert">' +
        "The forecast service could not be reached. Try again in a moment.</p></div>";
    }
    if (mine !== requestNumber) return; // a newer request has started
    panel.innerHTML = html;
    panel.classList.remove("is-loading");
    afterRender(body);
  }

  // Show the unit and default limit of the new result next to the limit field, and put the
  // settings in the address bar (example wells only; uploads stay in the browser).
  function afterRender(body) {
    const result = panel.querySelector(".fc-results");
    if (result && result.dataset.rateUnit) {
      limitUnit.textContent = result.dataset.rateUnit;
      limitInput.placeholder = result.dataset.limit;
      excludeInput.value = result.dataset.exclude || ""; // the server's tidy form of the list
    }
    showCleaning();
    if (body.well_id) {
      const params = new URLSearchParams(new FormData(form));
      params.delete("product");
      for (const [key, value] of [...params]) if (value === "") params.delete(key);
      history.replaceState(null, "", "/forecast?" + params.toString());
    }
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(update, 200); // typing in a number box sends one request, not five
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    update();
  });

  form.addEventListener("change", (event) => {
    const name = event.target.name;
    // A limit typed in one unit means nothing in another: fall back to the default.
    if (name === "units" || name === "well_id" || name === "product") limitInput.value = "";
    // Each well peaks in its own month, and has its own bad months.
    if (name === "well_id") {
      form.elements.fit_start.value = "";
      forgetCleaning();
    }
    if (event.target === fileInput) return; // handled below
    if (name === "well_id" && uploadText !== null) stopUpload();
    schedule();
  });
  // The chart toolbar is re-drawn with every result, so listen on the panel around it.
  panel.addEventListener("change", (event) => {
    if (event.target.form === form) schedule();
  });
  form.addEventListener("input", (event) => {
    if (event.target.type === "number") schedule();
  });

  fileInput.addEventListener("change", async () => {
    const file = fileInput.files[0];
    if (!file) return;
    if (file.size > 200000) {
      panel.innerHTML = '<div class="fc-results"><p class="fc-error" role="alert">' +
        "That file is over 200 KB. Send monthly rows, or fewer years.</p></div>";
      return;
    }
    uploadText = await file.text();
    form.elements.fit_start.value = "";
    forgetCleaning();
    limitInput.value = "";
    clearUpload.hidden = false;
    update();
  });

  function stopUpload() {
    uploadText = null;
    fileInput.value = "";
    clearUpload.hidden = true;
  }

  clearUpload.addEventListener("click", () => {
    stopUpload();
    limitInput.value = "";
    forgetCleaning();
    update();
  });

  // --- Data cleaning --------------------------------------------------------------------
  // "Clean data" starts a cleaning session: the settings are set aside (inert) so nothing
  // refits mid-selection; dragging a loop on the chart leaves the points inside out of the
  // fit (or brings them back, if all of them were already out); a tap switches one point.
  // "Done (n left out)" ends the session and refits. Undo steps back one selection; "Original
  // data" brings every month back. The list lives in the form's "Months left out" box, so
  // the server, the address bar and the no-JavaScript form all see the same thing.
  const page = panel.closest(".fc-page");
  const excludeInput = document.getElementById("fc-exclude");
  const SVG_NS = "http://www.w3.org/2000/svg";
  const TAP_PX = 8; // a drag smaller than this is a tap
  const TAP_REACH_PX = 14; // a tap picks the nearest point within this distance
  let cleaning = false;
  let pending = null; // the months left out, while a session is open
  let undoStack = []; // earlier lists, newest last
  let sessionStart = 0; // undo depth when the session began (Escape drops the session's steps)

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
  function formatMonths(set) {
    const sorted = [...set].map(monthIndex).sort((x, y) => x - y);
    const parts = [];
    for (let i = 0; i < sorted.length; i++) {
      let j = i;
      while (j + 1 < sorted.length && sorted[j + 1] === sorted[j] + 1) j++;
      parts.push(j === i ? monthText(sorted[i]) : monthText(sorted[i]) + ".." + monthText(sorted[j]));
      i = j;
    }
    return parts.join(",");
  }

  function current() {
    return cleaning ? pending : parseMonths(excludeInput.value);
  }

  // Bring the buttons, the hint and the point styles in line with the state.
  function showCleaning() {
    const main = document.getElementById("fc-clean");
    if (!main) return; // an error panel has no chart
    const set = current();
    main.textContent = cleaning ? "Done (" + set.size + " left out)" : "Clean data";
    main.setAttribute("aria-pressed", String(cleaning));
    document.getElementById("fc-clean-undo").hidden = undoStack.length === 0;
    document.getElementById("fc-clean-reset").hidden = set.size === 0;
    document.getElementById("fc-clean-hint").hidden = !cleaning;
    page.classList.toggle("is-cleaning", cleaning);
    form.inert = cleaning;
    panel.querySelectorAll(".fc-toolbar .fc-seg").forEach((group) => { group.inert = cleaning; });
    panel.querySelectorAll("circle[data-key]").forEach((point) => {
      point.classList.toggle("is-picked", cleaning && set.has(point.dataset.key));
    });
  }

  function remember() {
    undoStack.push(formatMonths(current()));
    if (undoStack.length > 50) undoStack.shift();
  }

  function apply(text) {
    // Outside a session a change refits at once; inside, it waits for Done.
    if (cleaning) {
      pending = parseMonths(text);
      showCleaning();
    } else {
      excludeInput.value = text;
      update();
    }
  }

  function forgetCleaning() {
    cleaning = false;
    pending = null;
    undoStack = [];
    excludeInput.value = "";
  }

  panel.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.id === "fc-clean") {
      if (!cleaning) {
        cleaning = true;
        sessionStart = undoStack.length;
        pending = parseMonths(excludeInput.value);
        showCleaning();
      } else {
        const text = formatMonths(pending);
        cleaning = false;
        pending = null;
        if (text !== formatMonths(parseMonths(excludeInput.value))) {
          excludeInput.value = text;
          update();
        }
        showCleaning();
      }
    } else if (button.id === "fc-clean-undo" && undoStack.length) {
      apply(undoStack.pop());
    } else if (button.id === "fc-clean-reset") {
      remember();
      apply("");
    }
  });

  // Escape abandons the session without changing anything.
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && cleaning) {
      cleaning = false;
      pending = null;
      undoStack.length = sessionStart;
      showCleaning();
    }
  });

  // The lasso: follow the pointer on the chart, then pick the points inside the loop.
  panel.addEventListener("pointerdown", (event) => {
    if (!cleaning || event.button > 0) return;
    const svg = event.target.closest("svg.fc-chart");
    if (!svg) return;
    event.preventDefault();
    svg.setPointerCapture(event.pointerId);
    const path = [[event.clientX, event.clientY]];
    const loop = document.createElementNS(SVG_NS, "polygon");
    loop.setAttribute("class", "fc-lasso");
    svg.appendChild(loop);
    const toSvg = svg.getScreenCTM().inverse();
    const draw = () => {
      loop.setAttribute("points", path.map(([x, y]) => {
        const p = new DOMPoint(x, y).matrixTransform(toSvg);
        return p.x.toFixed(1) + "," + p.y.toFixed(1);
      }).join(" "));
    };
    const move = (e) => {
      path.push([e.clientX, e.clientY]);
      draw();
    };
    const end = (e) => {
      svg.removeEventListener("pointermove", move);
      svg.removeEventListener("pointerup", end);
      svg.removeEventListener("pointercancel", end);
      loop.remove();
      if (e.type === "pointerup") pick(svg, path);
    };
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerup", end);
    svg.addEventListener("pointercancel", end);
  });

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

  function pick(svg, path) {
    const points = [...svg.querySelectorAll("circle[data-key]")];
    const xs = path.map((p) => p[0]);
    const ys = path.map((p) => p[1]);
    const tap = Math.max(...xs) - Math.min(...xs) < TAP_PX && Math.max(...ys) - Math.min(...ys) < TAP_PX;
    let keys;
    if (tap) {
      let best = null;
      let bestDistance = TAP_REACH_PX;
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
    remember();
    // All already out: bring them back. Otherwise: leave them all out.
    const allOut = keys.every((key) => pending.has(key));
    keys.forEach((key) => (allOut ? pending.delete(key) : pending.add(key)));
    showCleaning();
  }

  showCleaning();
})();
