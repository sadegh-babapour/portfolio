// /engineering/esp (app/pages/engineering.py). The page works without this file; with it:
//   1. the sizing panel updates as you type (POST /engineering/esp/results returns the panel HTML);
//   2. the well picture is driven: run in hole, power on, the rotation check and producing.
// The picture's state lives on the page element (data-state), so it survives a panel swap.
// The wiring is picked at random and kept hidden, as on a real start-up: the gauges tell you.
//   3. the Rive animation (static/rive/esp.riv, contract bizqlab-rive/contracts/esp.md) replaces
//      the SVG drawing once it has loaded. It mirrors `state`; it never decides anything.
(() => {
  const page = document.querySelector(".esp-page");
  const form = document.getElementById("esp-form");
  const panel = document.getElementById("esp-panel");
  if (!page || !form || !panel) return;
  const controls = page.querySelector(".esp-controls");
  const steps = page.querySelector(".esp-steps");
  const statusLine = page.querySelector(".esp-status");
  const meterBroken = document.getElementById("esp-meter-broken");

  let state;
  let timer = null;
  let requestNumber = 0;

  function fresh() {
    state = { runIn: false, powered: false, producing: false, reversed: Math.random() < 0.5, runs: [] };
  }
  fresh();
  page.classList.add("has-js");
  form.classList.add("is-live");
  controls.hidden = false;
  steps.hidden = false;

  const data = () => {
    const holder = panel.querySelector("[data-esp]");
    return holder ? JSON.parse(holder.dataset.esp) : null;
  };
  const number = (value) => Math.round(value).toLocaleString("en-CA");
  const say = (text) => { statusLine.textContent = text; };

  // --- live sizing -------------------------------------------------------------------------------
  function body() {
    const out = {};
    for (const [key, value] of new FormData(form)) {
      if (value === "") continue;
      out[key] = key === "tubing" ? value : Number(value);
    }
    return out;
  }

  async function update() {
    const mine = ++requestNumber;
    const payload = body();
    panel.classList.add("is-loading");
    let html;
    try {
      const response = await fetch("/engineering/esp/results", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if ((response.headers.get("content-type") || "").includes("text/html")) {
        html = await response.text();
      } else if (response.status === 429) {
        html = '<p class="fc-error" role="alert">Too many updates in a minute; wait a moment.</p>';
      } else {
        html = '<p class="fc-error" role="alert">A number is out of range. Check the well settings.</p>';
      }
    } catch (error) {
      html = '<p class="fc-error" role="alert">The sizing service could not be reached. Try again in a moment.</p>';
    }
    if (mine !== requestNumber) return;
    panel.innerHTML = html;
    panel.classList.remove("is-loading");
    // New numbers mean new gauge readings: earlier test runs no longer apply.
    if (state.runs.length) {
      state.runs = [];
      say("The well changed, so the test runs were cleared.");
    }
    paint();
    const params = new URLSearchParams(Object.entries(payload).map(([k, v]) => [k, String(v)]));
    history.replaceState(null, "", "/engineering/esp?" + params.toString());
  }

  form.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(update, 300);
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    update();
  });

  // --- the rotation check ------------------------------------------------------------------------
  function reading(reversed) {
    const d = data();
    return d ? d[reversed ? "reverse" : "forward"] : null;
  }

  function verdict() {
    const runs = state.runs;
    if (runs.length < 2) return "";
    const [a, b] = runs;
    if (a.reversed === b.reversed) {
      return "Both runs had the same wiring. Swap two phases between runs, then test again.";
    }
    const byFlow = !meterBroken.checked;
    const right = a.reversed ? 2 : 1;
    const good = a.reversed ? b : a;
    const bad = a.reversed ? a : b;
    let text = `Run ${right} was the right way: shut-in ${number(good.shut_in)} psi against ${number(bad.shut_in)} psi`;
    text += byFlow ? `, and ${number(good.flow)} against ${number(bad.flow)} bbl/d.` : " (no flow meter, so pressure decides).";
    const close = good.shut_in - bad.shut_in < 0.15 * Math.max(good.shut_in, 1);
    if (runs.length === 3) {
      const c = runs[2];
      text += c.reversed === good.reversed ? " Run 3 matches it: confirmed." : " Run 3 is backwards again: swap two phases.";
    } else if (state.reversed) {
      text += " The wiring is backwards now: swap two phases back" + (close || !byFlow ? " and run a third test to confirm." : ". A third run confirms it (optional).");
    } else if (close || !byFlow) {
      text += " The readings are close, so a third run after swapping back and forth is worth it.";
    } else {
      text += " The wiring is right now.";
    }
    if (rivePlayer) text += " The picture now shows which way the pump really turns.";
    return text;
  }

  function paintRuns() {
    const table = panel.querySelector(".esp-runs");
    if (!table) return;
    let tbody = table.querySelector(".esp-js-runs");
    if (!tbody) {
      tbody = document.createElement("tbody");
      tbody.className = "esp-js-runs";
      table.appendChild(tbody);
    }
    const broken = meterBroken.checked;
    tbody.innerHTML = state.runs.length
      ? state.runs.map((r, i) => `<tr><th>Run ${i + 1}</th><td>${number(r.shut_in)} psi</td>` +
          `<td>${broken ? "—" : number(r.flow) + " bbl/d"}</td><td>${r.amps.toFixed(1)} A</td></tr>`).join("")
      : '<tr><th colspan="4">No runs yet: run in, power on, then “Test run”.</th></tr>';
    let note = panel.querySelector(".esp-verdict");
    if (!note) {
      note = document.createElement("p");
      note.className = "esp-verdict";
      table.after(note);
    }
    note.textContent = verdict();
  }

  // --- the picture and the buttons ---------------------------------------------------------------
  function paint() {
    const tokens = [];
    if (state.runIn) tokens.push("run-in");
    if (state.powered) tokens.push("powered");
    if (state.producing) tokens.push("producing");
    page.dataset.state = tokens.join(" ");
    const d = data();
    if (d) {
      const flow = state.reversed ? d.reverse.flow : d.forward.flow;
      const speed = Math.min(6, Math.max(0.4, 1500 / Math.max(flow, 1))); // seconds per dash: more flow, faster
      page.style.setProperty("--esp-speed", (flow > 0 ? speed : 0).toFixed(2) + "s");
      page.classList.toggle("esp-no-flow", flow <= 0);
    }
    const enable = (action, on) => {
      const button = controls.querySelector(`[data-action="${action}"]`);
      if (button) button.disabled = !on;
    };
    enable("run-in", !state.powered);
    enable("power", state.runIn);
    enable("test", state.powered && !state.producing && state.runs.length < 3);
    enable("swap", !state.producing);
    enable("produce", state.powered);
    controls.querySelector('[data-action="run-in"]').textContent = state.runIn ? "Pull out of hole" : "Run in hole";
    controls.querySelector('[data-action="power"]').textContent = state.powered ? "Power off" : "Power on";
    controls.querySelector('[data-action="produce"]').textContent = state.producing ? "Close the valve" : "Produce";
    const stage = state.producing ? "produce" : state.powered ? "check" : state.runIn ? "run-in" : null;
    steps.querySelectorAll("[data-step]").forEach((button) => {
      button.toggleAttribute("aria-current", button.dataset.step === stage);
    });
    paintRuns();
    placeCanvas();
    driveRive();
  }

  const actions = {
    "run-in"() {
      state.runIn = !state.runIn;
      const depth = form.elements.pump_depth.value;
      say(state.runIn ? `Pump run in on the tubing to ${number(depth)} ft, cable strapped alongside.` : "String pulled out of the hole.");
    },
    power() {
      state.powered = !state.powered;
      if (!state.powered) state.producing = false;
      say(state.powered ? "Motor on. Before producing, check which way it turns: “Test run”." : "Motor off.");
    },
    test() {
      const r = reading(state.reversed);
      if (!r) return;
      state.runs.push({ reversed: state.reversed, ...r });
      say(`Run ${state.runs.length}: valve closed, shut-in pressure ${number(r.shut_in)} psi; valve open, ` +
          (meterBroken.checked ? "no flow reading" : `${number(r.flow)} bbl/d`) + `; ${r.amps.toFixed(1)} A.`);
    },
    swap() {
      state.reversed = !state.reversed;
      say(state.powered ? "Motor stopped, two phases swapped at the drive, restarted." : "Two phases swapped at the drive.");
    },
    produce() {
      state.producing = !state.producing;
      const d = data();
      if (!state.producing || !d) {
        say("Valve closed.");
        return;
      }
      say(state.reversed
        ? `Producing only about ${number(d.reverse.flow)} bbl/d: the pump is turning backwards. Swap two phases.`
        : `Producing about ${number(d.rate)} bbl/d once the well draws down to its producing level.`);
    },
    reset() {
      fresh();
      say("Back to the start, with new wiring.");
    },
  };

  controls.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button || button.disabled) return;
    actions[button.dataset.action]();
    paint();
  });
  meterBroken.addEventListener("change", paint);

  steps.addEventListener("click", (event) => {
    const button = event.target.closest("[data-step]");
    if (!button) return;
    const step = button.dataset.step;
    if (step === "well") form.querySelector("input")?.focus();
    if (step === "sizing") document.getElementById("sizing")?.scrollIntoView({ behavior: "smooth" });
    if (step === "run-in" && !state.runIn) actions["run-in"]();
    if (step === "check") {
      if (!state.runIn) actions["run-in"]();
      if (!state.powered) actions.power();
      document.getElementById("check")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    if (step === "produce") {
      if (!state.runIn) actions["run-in"]();
      if (!state.powered) actions.power();
      if (!state.producing) actions.produce();
    }
    paint();
  });

  // --- the Rive animation -------------------------------------------------------------------------
  // Loaded after the page is usable. Until it has drawn, or if it can't (no WebAssembly, a missing
  // file, reduced motion), the SVG drawing stays. The canvas outlives panel swaps: each new panel's
  // figure gets the same canvas back, so the animation keeps its state.
  const REVERSE_SHARE = 0.35; // the animation's own scaling when `reversed` is set (contract)
  let rivePlayer = null; // { instance, vm } once loaded
  const canvas = document.createElement("canvas");
  canvas.className = "esp-rive";
  canvas.setAttribute("role", "img");

  // The rotation check is a quiz: the real direction shows only after the two-run verdict.
  function revealed() {
    const r = state.runs;
    return r.length >= 2 && r[0].reversed !== r[1].reversed;
  }

  function placeCanvas() {
    const figure = panel.querySelector(".esp-figure");
    if (!rivePlayer || !figure) {
      page.classList.remove("has-rive");
      return;
    }
    if (canvas.parentNode !== figure) {
      figure.prepend(canvas);
      const svg = figure.querySelector(".esp-well");
      canvas.setAttribute("aria-label", "Animated " + (svg ? svg.getAttribute("aria-label") : "cut-away of the well"));
      page.classList.add("has-rive");
      rivePlayer.instance.resizeDrawingSurfaceToCanvas();
    }
  }

  function driveRive() {
    const d = data();
    if (!rivePlayer || !d) return;
    const vm = rivePlayer.vm;
    const set = (kind, name, value) => {
      const property = vm[kind](name);
      if (property) property.value = value;
    };
    // Depths as a percentage of the drawn depth, the same scale as the SVG (well_svg).
    const deepest = Math.max(d.depths.perf, d.depths.pump) * 1.08;
    const pct = (feet) => Math.max(0, Math.min(100, (100 * feet) / deepest));
    set("number", "waterCut", d.water_cut);
    set("number", "pumpDepth", pct(d.depths.pump));
    set("number", "perfDepth", pct(d.depths.perf));
    set("number", "staticLevel", pct(d.depths.static));
    set("number", "producingLevel", pct(d.depths.producing));
    set("boolean", "runIn", state.runIn);
    set("boolean", "motorOn", state.powered);
    // Flow is the forward reading as % of the design rate (100 once producing); the animation
    // scales it down itself when `reversed` is set. Before the verdict `reversed` stays false and
    // the slower oil is the only clue, just as the gauges are.
    const forward = state.producing ? 100 : Math.min(150, (100 * d.forward.flow) / Math.max(d.rate, 1));
    const show = revealed();
    set("boolean", "reversed", show && state.reversed);
    set("number", "flow", !show && state.reversed ? forward * REVERSE_SHARE : forward);
  }

  function loadRive() {
    const { riveJs, riveWasm, riveFile } = page.dataset;
    if (!riveJs || typeof WebAssembly !== "object") return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const script = document.createElement("script");
    script.src = riveJs;
    script.async = true;
    script.onload = () => {
      try {
        rive.RuntimeLoader.setWasmUrl(riveWasm);
        // No CDN fallback (the runtime defaults to jsdelivr): if our WASM fails, the drawing stays.
        if (rive.RuntimeLoader.setWasmFallbackUrl) rive.RuntimeLoader.setWasmFallbackUrl(null);
        const instance = new rive.Rive({
          src: riveFile,
          canvas,
          artboard: "ESP",
          stateMachines: "Main",
          autoplay: true,
          autoBind: true,
          onLoad: () => {
            const vm = instance.viewModelInstance;
            if (!vm || !vm.boolean("runIn")) {
              instance.cleanup(); // not the file the page expects: keep the drawing
              return;
            }
            rivePlayer = { instance, vm };
            paint();
          },
          onLoadError: () => instance.cleanup(),
        });
      } catch (error) {
        // Keep the SVG drawing.
      }
    };
    document.head.appendChild(script);
  }

  window.addEventListener("resize", () => {
    if (rivePlayer && canvas.isConnected) rivePlayer.instance.resizeDrawingSurfaceToCanvas();
  });

  paint();
  loadRive();
  // Slide the string only on clicks, not from its depth to surface when the page loads.
  requestAnimationFrame(() => requestAnimationFrame(() => page.classList.add("esp-ready")));
})();
