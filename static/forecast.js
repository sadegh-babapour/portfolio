// /forecast: re-run the fit whenever a setting changes, without reloading the page.
//
// The page already works without this script: the form submits with GET and the server
// renders the result (app/pages/forecast.py). This script only
//   1. sends the settings to POST /forecast/results and swaps in the HTML it returns,
//   2. reads an uploaded CSV file (a GET form cannot send one),
//   3. keeps the address bar in step, so a link reproduces the same forecast,
//   4. leaves the chart tools (fit-start line, zoom, data cleaning) to static/forecast-chart.js.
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
    const refuse = (message) => {
      panel.innerHTML = '<div class="fc-results"><p class="fc-error" role="alert">' + message + "</p></div>";
      fileInput.value = "";
    };
    // The server checks the format line by line (app/forecast/data.py parse_upload); this only
    // stops what can never pass, before it is read.
    if (!/\.(csv|txt)$/i.test(file.name)) {
      refuse("Only .csv or .txt files. From Excel, use Save As → CSV.");
      return;
    }
    if (file.size > 200000) {
      refuse("That file is over 200 KB. Send monthly rows, or fewer years.");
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

  // Data cleaning, zoom and the fit-start line live in static/forecast-chart.js; it edits the
  // form's "Months left out" box (exclude), whose tidy form the server sends back.
  const excludeInput = document.getElementById("fc-exclude");
  function forgetCleaning() {
    excludeInput.value = ""; // each well has its own bad months
  }
})();
