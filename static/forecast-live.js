// /forecast/field and /forecast/water: re-run the forecast whenever a setting changes,
// without reloading the page.
//
// Each page works without this script: its form submits with GET and the server renders the
// result (app/pages/forecast_field.py, forecast_water.py). This script only
//   1. fetches the form's data-results address (GET) with the same settings, the form's own
//      and the chart toolbars', and swaps in the HTML,
//   2. keeps the address bar in step, so a link reproduces the same view,
//   3. clears the settings that belong to one field or one unit when those change.
// The server escapes everything in the returned HTML, so it can go straight into the page.
(function () {
  "use strict";

  const form = document.querySelector("form.fc-form[data-results]");
  const panel = document.getElementById("results");
  if (!form || !panel) return;
  const resultsUrl = form.dataset.results; // e.g. /forecast/field/results
  const pageUrl = form.getAttribute("action").split("#")[0]; // e.g. /forecast/field

  let requestNumber = 0; // only the newest answer is shown
  let timer = null;

  // CSS hides the submit and Apply buttons: changes apply on their own.
  form.classList.add("is-live");
  panel.closest(".fc-page").classList.add("is-live");

  // The settings as query parameters; blanks are left out to keep shared links short.
  function query() {
    const params = new URLSearchParams(new FormData(form));
    for (const [key, value] of [...params]) if (value === "") params.delete(key);
    return params.toString();
  }

  async function update() {
    const mine = ++requestNumber;
    let html;
    panel.classList.add("is-loading");
    try {
      const response = await fetch(resultsUrl + "?" + query());
      html = await response.text();
    } catch (error) {
      html = '<div class="fc-results"><p class="fc-error" role="alert">' +
        "The forecast service could not be reached. Try again in a moment.</p></div>";
    }
    if (mine !== requestNumber) return; // a newer request has started
    panel.innerHTML = html;
    panel.classList.remove("is-loading");
    history.replaceState(null, "", pageUrl + "?" + query());
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(update, 250); // several quick changes send one request
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    update();
  });
  form.addEventListener("change", (event) => {
    // A limit typed in one unit means nothing in another: fall back to the default.
    if (event.target.name === "units") {
      form.querySelectorAll('input[type="number"][data-unit-bound]').forEach((input) => { input.value = ""; });
    }
    // A fit start or a rate set for one field belongs to that field: use the new one's defaults.
    if (event.target.name === "field_id") {
      form.querySelectorAll("input[data-field-bound]").forEach((input) => { input.value = ""; });
    }
    schedule();
  });
  // Each chart's toolbar sits in the result panel but belongs to this form (form="...");
  // it is re-drawn with every result, so listen on the panel around it.
  panel.addEventListener("change", (event) => {
    if (event.target.form === form) schedule();
  });
  form.addEventListener("input", (event) => {
    if (event.target.type === "number") schedule();
  });
})();
