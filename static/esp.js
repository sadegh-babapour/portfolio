// /engineering/esp (app/pages/engineering.py). The page works without this file; with it:
//   1. the sizing panel updates as you type (POST /engineering/esp/results returns the panel HTML);
//   2. the numbered steps run the start-up: run in hole, power on, test 1, swap two phases, test 2,
//      an optional test 3, then the speed slider (the drive's frequency, worked out on the server);
//   3. the Rive animation (static/rive/esp.riv, contract bizqlab-rive/contracts/esp.md) replaces
//      the SVG drawing once it has loaded. It mirrors `state`; it never decides anything.
// The drive's phase order is known (A-B-C or A-C-B); which order turns the pump the right way is
// random, as on a real well. The picture shows the direction (for learning); the gauges prove it.
(() => {
  const page = document.querySelector(".esp-page");
  const form = document.getElementById("esp-form");
  const panel = document.getElementById("esp-panel");
  if (!page || !form || !panel) return;
  const controls = page.querySelector(".esp-controls");
  const nextLine = page.querySelector(".esp-next");
  const meterBroken = document.getElementById("esp-meter-broken");
  const TEST_PHASE_MS = 1400; // each half of a test: valve closed, then valve open

  let state;
  let timer = null;
  let requestNumber = 0;

  function fresh() {
    state = {
      runIn: false,
      powered: false,
      phases: "A-B-C",
      flip: Math.random() < 0.5, // whether A-B-C turns the pump backwards on this well
      swaps: 0,
      runs: [], // { reversed, shut_in, flow, amps, open }
      testing: null, // "closed" or "open" while a test runs
      speedOn: false,
      hz: 60,
      note: "",
    };
  }
  fresh();
  page.classList.add("has-js");
  form.classList.add("is-live");
  controls.hidden = false;

  const reversed = () => (state.phases === "A-C-B") !== state.flip;
  const data = () => {
    const holder = panel.querySelector("[data-esp]");
    return holder ? JSON.parse(holder.dataset.esp) : null;
  };
  const number = (value) => Math.round(value).toLocaleString("en-CA");
  const point = () => {
    const d = data();
    return d ? d.points.find((p) => p.hz === state.hz) : null;
  };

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
    // New numbers mean new gauge readings: earlier tests no longer apply.
    if (state.runs.length) {
      state.runs = [];
      state.swaps = 0;
      state.speedOn = false;
      state.note = "The well changed, so the tests were cleared: test again.";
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

  // --- the steps ---------------------------------------------------------------------------------
  const complete = (r) => r.open; // a test with both readings
  const tests = () => state.runs.filter(complete);

  // The two tests that settle it: the first test, and the first one after a swap.
  function verdictRuns() {
    const done = tests();
    if (done.length < 2 || done[0].reversed === done[1].reversed) return null;
    return done[0].reversed ? { right: 2, good: done[1], bad: done[0] } : { right: 1, good: done[0], bad: done[1] };
  }

  function stepState() {
    const n = tests().length;
    const busy = state.testing !== null;
    const v = verdictRuns();
    const s = {
      "run-in": { done: state.runIn, on: !state.runIn },
      power: { done: state.powered, on: state.runIn && !state.powered },
      test1: { done: n >= 1, on: state.powered && n === 0 && !busy },
      swap: { done: state.swaps > 0, on: n >= 1 && !busy && !state.speedOn },
      test2: { done: n >= 2, on: n === 1 && state.swaps > 0 && !busy },
      test3: { done: n >= 3, on: n === 2 && !busy && !state.speedOn },
      speed: { done: state.speedOn, on: Boolean(v) && !reversed() && !busy && !state.speedOn },
    };
    return s;
  }

  // The step to highlight: the same order as the hint below.
  function nextKey(s) {
    if (state.testing) return null;
    const n = tests().length;
    for (const key of ["run-in", "power", "test1"]) if (s[key].on) return key;
    if (n === 1 && state.swaps === 0) return "swap";
    if (s.test2.on) return "test2";
    if (n >= 2 && (!verdictRuns() || reversed())) return reversed() || !verdictRuns() ? (lastWasSwap() ? "test3" : "swap") : null;
    if (s.speed.on) return "speed";
    return null;
  }

  // Whether the last thing done was a swap (so the next test checks the new wiring).
  function lastWasSwap() {
    return state.swapsAtLastTest !== undefined && state.swaps > state.swapsAtLastTest;
  }

  function nextHint(s) {
    if (state.testing === "closed") return "Valve closed: the pump builds pressure against it…";
    if (state.testing === "open") return "Valve open: reading flow and amps…";
    if (s["run-in"].on) return "Next, 1: run the pump in on the tubing to its setting depth.";
    if (s.power.on) return "Next, 2: power on. Which way the motor turns depends on how its three phases are wired.";
    if (s.test1.on) return "Next, 3: test 1. Close the valve and read the shut-in pressure, then open it and read flow and amps.";
    const n = tests().length;
    if (n === 1 && state.swaps === 0) return "Next, 4: swap two of the three phases at the drive. That reverses the motor.";
    if (s.test2.on) return "Next, 5: test 2, the same readings turning the other way.";
    if (n >= 2 && !verdictRuns()) return "Tests 1 and 2 had the same wiring: swap two phases (4), then test again.";
    if (n >= 2 && reversed()) return "The pump turns backwards now: swap two phases back (4), then confirm with test 3 (6).";
    if (s.speed.on) return n === 2 ? "Next, 7: set the speed. Test 3 (6) is optional, to confirm the wiring." : "Next, 7: set the speed.";
    if (state.speedOn) return "Move the frequency: rate, fluid level, intake pressure and amps follow.";
    return "";
  }

  function verdict() {
    const v = verdictRuns();
    if (!v) return "";
    const byFlow = !meterBroken.checked;
    let text = `Test ${v.right} was the right way: shut-in ${number(v.good.shut_in)} psi against ${number(v.bad.shut_in)} psi`;
    text += byFlow ? `, and ${number(v.good.flow)} against ${number(v.bad.flow)} bbl/d.` : " (no flow meter, so pressure decides).";
    const done = tests();
    if (done.length >= 3) {
      text += done[2].reversed === v.good.reversed ? " Test 3 matches it: confirmed." : " Test 3 is backwards: swap two phases.";
    } else if (v.good.shut_in - v.bad.shut_in < 0.15 * Math.max(v.good.shut_in, 1) || !byFlow) {
      text += " The readings are close: a third test is worth it.";
    }
    return text;
  }

  // --- painting ----------------------------------------------------------------------------------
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
    const v = verdictRuns();
    tbody.innerHTML = state.runs.length
      ? state.runs.map((r, i) => {
          const mark = v && complete(r) ? (r.reversed === v.good.reversed ? ' class="is-right"' : ' class="is-wrong"') : "";
          const flow = !r.open ? "…" : broken ? "—" : number(r.flow) + " bbl/d";
          return `<tr${mark}><th>Test ${i + 1}</th><td>${number(r.shut_in)} psi</td><td>${flow}</td>` +
            `<td>${r.open ? r.amps.toFixed(1) + " A" : "…"}</td></tr>`;
        }).join("")
      : '<tr><th colspan="4">No tests yet: follow the numbered steps.</th></tr>';
    let note = panel.querySelector(".esp-verdict");
    if (!note) {
      note = document.createElement("p");
      note.className = "esp-verdict";
      table.after(note);
    }
    note.textContent = verdict();
  }

  function paintSpeed() {
    const slider = panel.querySelector(".esp-slider");
    if (!slider) return;
    slider.hidden = !state.speedOn;
    const input = slider.querySelector("input");
    input.value = String(state.hz);
    slider.querySelector(".esp-hz").textContent = state.hz + " Hz";
    panel.querySelectorAll(".esp-speeds tr[data-hz]").forEach((row) => {
      row.classList.toggle("is-current", state.speedOn && Number(row.dataset.hz) === state.hz);
    });
    const pt = point();
    const warn = panel.querySelector(".esp-point-warn");
    if (warn) warn.textContent = state.speedOn && pt ? pt.warnings.join(" ") : "";
    // The top tiles follow the chosen speed once it is set.
    const tiles = {
      rate: pt && `${number(pt.rate)} bbl/d`,
      tdh: pt && `${number(pt.tdh)} ft`,
      intake: pt && `${number(pt.intake)} psi`,
      amps: pt && `${pt.amps.toFixed(1)} A`,
    };
    for (const [key, text] of Object.entries(tiles)) {
      const tile = panel.querySelector(`[data-tile="${key}"] b`);
      if (tile && text) tile.textContent = text;
    }
    const tilesNote = panel.querySelector(".esp-tiles-note");
    if (tilesNote) tilesNote.textContent = state.hz === 60 ? "At 60 Hz, the design speed." : `At ${state.hz} Hz.`;
  }

  function paint() {
    const flowing = state.runIn && state.powered && state.testing !== "closed";
    page.dataset.state = [state.runIn && "run-in", state.powered && "powered", flowing && "producing"]
      .filter(Boolean).join(" ");
    const d = data();
    if (d) {
      const flow = state.speedOn && point() ? point().rate : reversed() ? d.reverse.flow : d.forward.flow;
      page.style.setProperty("--esp-speed", Math.min(6, Math.max(0.4, 1500 / Math.max(flow, 1))).toFixed(2) + "s");
      page.classList.toggle("esp-no-flow", flow <= 0);
    }
    const s = stepState();
    const next = nextKey(s);
    controls.querySelectorAll(".esp-step").forEach((button) => {
      const st = s[button.dataset.step];
      button.disabled = !st.on;
      button.classList.toggle("is-done", st.done && !st.on);
      button.classList.toggle("is-next", button.dataset.step === next);
    });
    // Start over is for after the last step (the speed is set), not halfway through.
    controls.querySelector(".esp-reset").disabled = !state.speedOn || Boolean(state.testing);
    const phase = controls.querySelector(".esp-phase");
    phase.textContent = state.phases === "A-B-C" ? "A-B-C ↻" : "A-C-B ↺";
    phase.setAttribute("aria-label", `phase order now ${state.phases}`);
    nextLine.textContent = [state.note, nextHint(s)].filter(Boolean).join(" ");
    paintRuns();
    paintSpeed();
    placeCanvas();
    driveRive();
    paintTags();
  }

  // --- actions -----------------------------------------------------------------------------------
  function runTest() {
    const d = data();
    if (!d) return;
    const reading = d[reversed() ? "reverse" : "forward"];
    const run = { reversed: reversed(), ...reading, open: false };
    state.swapsAtLastTest = state.swaps;
    state.runs.push(run);
    state.testing = "closed";
    paint();
    setTimeout(() => {
      state.testing = "open";
      paint();
      setTimeout(() => {
        run.open = true;
        state.testing = null;
        paint();
      }, TEST_PHASE_MS);
    }, TEST_PHASE_MS);
  }

  const actions = {
    "run-in"() { state.runIn = true; },
    power() { state.powered = true; },
    test1: runTest,
    test2: runTest,
    test3: runTest,
    swap() {
      state.phases = state.phases === "A-B-C" ? "A-C-B" : "A-B-C";
      state.swaps += 1;
    },
    speed() {
      state.speedOn = true;
      panel.querySelector(".esp-speed")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    },
    reset() { fresh(); },
  };

  controls.addEventListener("click", (event) => {
    const button = event.target.closest("[data-step]");
    if (!button || button.disabled) return;
    state.note = "";
    actions[button.dataset.step]();
    paint();
  });
  meterBroken.addEventListener("change", paint);
  // The slider sits in the panel, which is replaced on every change: listen on the panel.
  panel.addEventListener("input", (event) => {
    if (event.target.name !== "hz") return;
    state.hz = Number(event.target.value);
    paint();
  });

  // --- the Rive animation -------------------------------------------------------------------------
  // Loaded after the page is usable. Until it has drawn, or if it can't (no WebAssembly, a missing
  // file, reduced motion), the SVG drawing stays. The canvas outlives panel swaps: each new panel's
  // figure gets the same canvas back, so the animation keeps its state.
  let rivePlayer = null; // { instance, vm } once loaded
  const canvas = document.createElement("canvas");
  canvas.className = "esp-rive";
  canvas.setAttribute("role", "img");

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

  // Depth labels beside the animation: each points at its depth with a leader line from the casing.
  // The Rive artboard is 400 x 800; depth d (as % of the drawn depth) sits at y = 60 + 7.2 d, and the
  // casing's outer wall at x = 258 (contracts/esp.md).
  const SVG_NS = "http://www.w3.org/2000/svg";
  const tags = document.createElementNS(SVG_NS, "svg");
  tags.setAttribute("class", "esp-tags");
  tags.setAttribute("aria-hidden", "true"); // the canvas's label already says the depths

  function paintTags() {
    const d = data();
    if (!rivePlayer || !d || !canvas.isConnected) {
      tags.remove();
      return;
    }
    if (tags.parentNode !== canvas.parentNode) canvas.after(tags);
    const width = canvas.parentNode.clientWidth;
    const cw = canvas.clientWidth;
    const ch = canvas.clientHeight;
    if (!cw || !ch) return;
    const scale = cw / 400;
    const deepest = Math.max(d.depths.perf, d.depths.pump) * 1.08;
    const y = (feet) => (60 + 7.2 * Math.min(100, (100 * feet) / deepest)) * scale;
    const pt = point();
    const producing = state.speedOn && pt ? pt.level : d.depths.producing;
    const items = [
      { key: "static", text: `static ${number(d.depths.static)} ft`, y: y(d.depths.static) },
      { key: "producing", text: `producing ${number(producing)} ft`, y: y(producing) },
      { key: "pump", text: `pump ${number(d.depths.pump)} ft`, y: y(d.depths.pump) },
      { key: "perfs", text: `perfs ${number(d.depths.perf)} ft`, y: y(d.depths.perf) },
    ].sort((a, b) => a.y - b.y);
    // Keep the labels at least 15 px apart, pushing down, then back up if the last one runs off.
    items.forEach((item, i) => { item.ly = i ? Math.max(item.y, items[i - 1].ly + 15) : item.y; });
    for (let i = items.length - 1; i >= 0; i--) {
      const limit = i === items.length - 1 ? ch - 4 : items[i + 1].ly - 15;
      items[i].ly = Math.min(items[i].ly, limit);
    }
    const x0 = 258 * scale;
    tags.setAttribute("width", String(width));
    tags.setAttribute("height", String(ch));
    tags.setAttribute("viewBox", `0 0 ${width} ${ch}`);
    tags.innerHTML = items.map((t) =>
      `<g class="esp-tag esp-tag-${t.key}"><circle cx="${x0}" cy="${t.y}" r="2"/>` +
      `<polyline points="${x0},${t.y} ${cw + 2},${t.y} ${cw + 8},${t.ly}"/>` +
      `<text x="${cw + 11}" y="${t.ly + 4}">${t.text}</text></g>`).join("");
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
    const pt = point();
    set("number", "waterCut", d.water_cut);
    set("number", "pumpDepth", pct(d.depths.pump));
    set("number", "perfDepth", pct(d.depths.perf));
    set("number", "staticLevel", pct(d.depths.static));
    set("number", "producingLevel", pct(state.speedOn && pt ? pt.level : d.depths.producing));
    set("boolean", "runIn", state.runIn);
    set("boolean", "motorOn", state.powered);
    set("boolean", "reversed", reversed());
    // Flow as % of the design rate. The animation itself scales it by 0.35 when reversed, so it gets
    // the forward figure. A closed valve during a test means no flow.
    let flow = Math.min(150, (100 * d.forward.flow) / Math.max(d.rate, 1));
    if (state.speedOn && pt) flow = Math.min(150, (100 * pt.rate) / Math.max(d.rate, 1));
    if (state.testing === "closed") flow = 0;
    set("number", "flow", flow);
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
    paintTags();
  });

  paint();
  loadRive();
  // Slide the string only on clicks, not from its depth to surface when the page loads.
  requestAnimationFrame(() => requestAnimationFrame(() => page.classList.add("esp-ready")));
})();
