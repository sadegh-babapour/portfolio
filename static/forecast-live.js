// /forecast/field and /forecast/water: re-run the forecast whenever a setting changes,
// without reloading the page.
//
// Each page works without this script: its form submits with GET and the server renders the
// result (app/pages/forecast_field.py, forecast_water.py). This script only
//   1. fetches the form's data-results address (GET) with the same settings, the form's own
//      and the chart toolbars', and swaps in the HTML,
//   2. keeps the address bar in step, so a link reproduces the same view,
//   3. on the field page, adds the "All" / "None" buttons and the count for the well boxes.
// The server escapes everything in the returned HTML, so it can go straight into the page.
(function () {
  "use strict";

  const form = document.querySelector("form.fc-form[data-results]");
  const panel = document.getElementById("results");
  if (!form || !panel) return;
  const resultsUrl = form.dataset.results; // e.g. /forecast/field/results
  const pageUrl = form.getAttribute("action").split("#")[0]; // e.g. /forecast/field

  const boxes = [...form.querySelectorAll('input[name="well"]')];
  const count = document.getElementById("fc-well-count");
  let requestNumber = 0; // only the newest answer is shown
  let timer = null;

  // CSS hides the submit and Apply buttons: changes apply on their own.
  form.classList.add("is-live");
  panel.closest(".fc-page").classList.add("is-live");

  // The settings as query parameters. When every well is ticked the list is left out (the
  // server's default is "all wells"), which keeps shared links short.
  function query() {
    const params = new URLSearchParams(new FormData(form));
    const ticked = boxes.filter((box) => box.checked).length;
    if (ticked === boxes.length) params.delete("well");
    for (const [key, value] of [...params]) if (value === "") params.delete(key);
    return params.toString();
  }

  async function update() {
    const mine = ++requestNumber;
    const ticked = boxes.filter((box) => box.checked).length;
    if (count) count.textContent = ticked + " of " + boxes.length;
    let html;
    if (boxes.length > 0 && ticked === 0) {
      html = '<div class="fc-results"><p class="fc-error" role="alert">Tick at least one well.</p></div>';
    } else {
      panel.classList.add("is-loading");
      try {
        const response = await fetch(resultsUrl + "?" + query());
        html = await response.text();
      } catch (error) {
        html = '<div class="fc-results"><p class="fc-error" role="alert">' +
          "The forecast service could not be reached. Try again in a moment.</p></div>";
      }
    }
    if (mine !== requestNumber) return; // a newer request has started
    panel.innerHTML = html;
    panel.classList.remove("is-loading");
    if (boxes.length === 0 || ticked > 0) history.replaceState(null, "", pageUrl + "?" + query());
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(update, 250); // ticking several wells quickly sends one request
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
  form.querySelectorAll("button[data-wells]").forEach((button) => {
    button.addEventListener("click", () => {
      const on = button.dataset.wells === "all";
      boxes.forEach((box) => { box.checked = on; });
      schedule();
    });
  });
})();
