"use strict";

(() => {
  const api = window.desktop;
  const platform = api && typeof api.platform === "string" ? api.platform : "linux";
  const mac = platform === "darwin";
  const windows = platform === "win32";

  const PROVIDERS = {
    openai: { name: "OpenAI", url: "https://platform.openai.com/api-keys" },
    google: { name: "Google Gemini", short: "Google", url: "https://aistudio.google.com/apikey" },
    anthropic: { name: "Anthropic", url: "https://console.anthropic.com/settings/keys" },
    openrouter: { name: "OpenRouter", url: "https://openrouter.ai/settings/keys" },
  };

  const DOCKER_DESKTOP = "https://www.docker.com/products/docker-desktop/";
  const DOCKER_ENGINE = "https://docs.docker.com/engine/install/";
  const COMPOSE = "https://docs.docker.com/compose/install/";

  // What to do next for each failure reason the main process reports. Text and links are fixed here;
  // the main process only names the reason.
  const RECOVERY = {
    "docker-missing": () => ({
      text: mac || windows
        ? "Install Docker Desktop, open it once, then check again."
        : "Install Docker Engine and the Compose plugin, then check again.",
      link: mac || windows ? ["Get Docker Desktop", DOCKER_DESKTOP] : ["Install Docker Engine", DOCKER_ENGINE],
      after: "If SupoClip still can't find it, restart SupoClip.",
    }),
    "docker-stopped": () => ({
      text: mac || windows
        ? "Open Docker Desktop and wait until it shows Engine running."
        : "Start the Docker service:",
      command: mac || windows ? null : "sudo systemctl start docker",
      after: "SupoClip checks again when you come back to this window.",
      checkOnly: true,
    }),
    "docker-permission": () => (mac || windows
      ? { text: windows
          ? "Make sure your Windows account is in the docker-users group, then sign out and back in."
          : "Open Docker Desktop and finish its setup, then check again." }
      : { text: "Add your account to the docker group, then sign out and back in:", command: "sudo usermod -aG docker $USER" }),
    "docker-context": () => ({
      text: "SupoClip only runs on this computer's Docker. Switch to a local context, for example:",
      command: mac || windows ? "docker context use desktop-linux" : "docker context use default",
    }),
    "docker-windows": () => ({ text: "In the Docker Desktop menu, choose Switch to Linux containers, then check again." }),
    compose: () => ({
      text: mac || windows ? "Update Docker Desktop, then check again." : "Install or update the Docker Compose plugin, then check again.",
      link: ["Install Compose", COMPOSE],
    }),
    keychain: () => ({
      text: mac || windows
        ? "Unlock your system keychain, then restart SupoClip."
        : "Start and unlock a keyring such as GNOME Keyring or KWallet, then restart SupoClip.",
    }),
    ports: () => ({ text: "Quit the app using the port, then check again. Another SupoClip install can also hold these ports." }),
    disk: () => ({ text: "Free some space, then try again. Docker Desktop may keep images on a separate disk image." }),
    build: () => ({ text: "Check your internet connection and give Docker more memory and disk space in its settings, then try again." }),
    unhealthy: () => ({ text: "A service needed longer than five minutes to become healthy. Try again. If it keeps failing, open the supoclip-desktop project in Docker to see which service is stuck." }),
    keys: () => ({ text: "Enter both keys again." }),
    storage: () => ({ text: "Check that your account can write to SupoClip's app data folder, then try again." }),
  };

  const STATUS_ICONS = {
    ok: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 8.3l2.3 2.3 4.7-5"/></svg>',
    bad: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5.5 5.5l5 5M10.5 5.5l-5 5"/></svg>',
    warn: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 4.5v4.2M8 11.3h.01"/></svg>',
    skip: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M5 8h6"/></svg>',
  };
  const STATUS_LABEL = { pending: "Not checked", active: "In progress", ok: "Done", bad: "Problem", warn: "Warning", skip: "Skipped" };

  const STEPS = [
    { id: "system", label: "Check" },
    { id: "keys", label: "Keys" },
    { id: "run", label: "Start" },
  ];
  const PHASES = ["check", "build", "start", "open"];

  const app = {
    view: "loading",
    configured: false,
    saved: null,
    busy: false,
    checked: false,
    systemOk: false,
    lastRun: undefined, // undefined: nothing to retry, null: saved keys, object: keys typed this session
    phase: null,
    started: 0,
    lastCheck: 0,
  };

  const $ = (id) => document.getElementById(id);
  const views = Array.from(document.querySelectorAll("[data-view]"));

  document.documentElement.dataset.platform = mac ? "mac" : windows ? "windows" : "linux";

  /* ---------- helpers ---------- */

  async function call(method, ...args) {
    try {
      if (!api || typeof api[method] !== "function") {
        return { ok: false, message: "The desktop app is not available. Restart SupoClip and try again." };
      }
      const result = await api[method](...args);
      return result && typeof result === "object" ? result : { ok: Boolean(result) };
    } catch (err) {
      const raw = err && err.message ? err.message : String(err || "");
      return { ok: false, message: raw.replace(/^Error invoking remote method '[^']+':\s*(Error:\s*)?/, "").trim() || "Something went wrong." };
    }
  }

  let toastTimer;
  function toast(message, bad) {
    const el = $("toast");
    el.textContent = message;
    el.classList.toggle("is-bad", Boolean(bad));
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, bad ? 7000 : 4000);
  }

  function banner(message) {
    $("banner-text").textContent = message || "";
    $("banner").hidden = !message;
  }

  function setStatus(el, state) {
    el.dataset.state = state;
    el.innerHTML = STATUS_ICONS[state] || "";
    el.setAttribute("role", "img");
    el.setAttribute("aria-label", STATUS_LABEL[state] || "");
  }

  function renderRecovery(box, reason, checking) {
    const make = RECOVERY[reason];
    box.replaceChildren();
    box.hidden = !make;
    if (!make) return;
    const tip = make();
    const text = document.createElement("p");
    text.textContent = tip.text;
    box.append(text);
    if (tip.command) {
      const code = document.createElement("code");
      code.className = "command";
      code.textContent = tip.command;
      code.title = "Click to select";
      box.append(code);
    }
    if (tip.link) {
      const link = document.createElement("a");
      link.href = tip.link[1];
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = tip.link[0];
      box.append(link);
    }
    if (tip.after && (checking || !tip.checkOnly)) {
      const after = document.createElement("p");
      after.className = "after";
      after.textContent = tip.after;
      box.append(after);
    }
  }

  function setBusy(busy, button) {
    app.busy = busy;
    document.querySelectorAll("[data-action], [data-goto], [data-back], #keys-form button[type=submit], .segmented input").forEach((el) => {
      el.disabled = busy;
    });
    if (button) button.classList.toggle("is-busy", busy);
    document.body.toggleAttribute("aria-busy", busy);
    if (!busy) updateSystemNext();
  }

  /* ---------- navigation ---------- */

  function renderSteppers(view) {
    const current = STEPS.findIndex((step) => step.id === view);
    document.querySelectorAll(".stepper").forEach((list) => {
      list.replaceChildren(...STEPS.map((step, i) => {
        const item = document.createElement("li");
        const done = i < current && (step.id !== "system" || app.systemOk);
        const state = done ? "done" : i === current ? "current" : "todo";
        item.className = "is-" + state;
        if (state === "current") item.setAttribute("aria-current", "step");
        const dot = document.createElement("span");
        dot.className = "step-dot";
        dot.setAttribute("aria-hidden", "true");
        if (state === "done") dot.innerHTML = STATUS_ICONS.ok;
        else dot.textContent = String(i + 1);
        const label = document.createElement("span");
        label.textContent = step.label;
        const hidden = document.createElement("span");
        hidden.className = "sr-only";
        hidden.textContent = state === "done" ? ", done" : state === "current" ? ", current step" : "";
        item.append(dot, label, hidden);
        return item;
      }));
    });
  }

  function show(view) {
    app.view = view;
    views.forEach((el) => { el.hidden = el.dataset.view !== view; });
    renderSteppers(view);
    $("main").scrollTop = 0;
    $("system-back").hidden = !app.configured;
    const configured = app.configured;
    $("keys-title").textContent = configured ? "Replace your API keys" : "Add your API keys";
    $("replace-note").hidden = !configured;

    const heading = document.querySelector(`[data-view="${view}"] h1`);
    if (heading) heading.focus({ preventScroll: true });

    if (view === "system" && !app.checked) runCheck();
    if (view === "keys") setTimeout(() => $("assembly-key").focus(), 0);
  }

  function home() {
    show(app.configured ? "saved" : "system");
  }

  function back() {
    if (app.view === "keys") show(app.configured ? "saved" : "system");
    else if (app.view === "system" && app.configured) show("saved");
  }

  /* ---------- saved setup ---------- */

  function renderSaved() {
    const saved = app.saved;
    const provider = saved && PROVIDERS[saved.provider];
    let text = "Saved and encrypted with your system keychain.";
    if (provider) {
      const date = new Date(saved.savedAt);
      const when = isNaN(date) ? "" : " Saved " + date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) + ".";
      text = "AssemblyAI and " + provider.name + ", encrypted with your system keychain." + when;
    }
    $("saved-keys").textContent = text;
  }

  /* ---------- actions ---------- */

  async function openHosted(button) {
    if (app.busy) return;
    setBusy(true, button);
    const result = await call("hosted");
    setBusy(false, button);
    if (!result.ok) toast(result.message || "Could not open hosted SupoClip.", true);
  }

  async function runCheck(button) {
    if (app.busy) return;
    const btn = button || $("check-btn");
    app.lastCheck = Date.now();
    setBusy(true, btn);
    document.querySelectorAll("[data-check]").forEach((row) => {
      setStatus(row.querySelector(".status"), "active");
      row.classList.remove("is-bad", "is-warn");
      row.querySelector(".recovery").hidden = true;
      const detail = row.querySelector(".check-detail");
      detail.dataset.base ??= detail.textContent;
      detail.textContent = detail.dataset.base;
    });
    $("check-summary").textContent = "Checking Docker, keychain, ports and disk space.";

    const result = await call("check");
    app.checked = true;
    const items = result.items || {};
    let problems = 0;
    document.querySelectorAll("[data-check]").forEach((row) => {
      const item = items[row.dataset.check] || { state: "bad", detail: result.message || "Could not check this." };
      setStatus(row.querySelector(".status"), item.state);
      row.querySelector(".check-detail").textContent = item.state === "warn"
        ? item.detail + " Images, uploads and clips can fill that quickly."
        : item.detail;
      row.classList.toggle("is-bad", item.state === "bad");
      row.classList.toggle("is-warn", item.state === "warn");
      renderRecovery(row.querySelector(".recovery"), item.state === "bad" ? item.reason : null, true);
      if (item.state === "bad") problems += 1;
    });
    app.systemOk = Boolean(result.ok);
    $("check-summary").textContent = result.ok
      ? "This computer is ready."
      : problems === 1 ? "1 problem needs attention." : problems + " problems need attention.";
    setBusy(false, btn);
    if (result.ok && document.activeElement === btn) $("system-next").focus();
  }

  function updateSystemNext() {
    $("system-next").disabled = app.busy || !app.systemOk;
  }

  function setPhase(phase, state, text) {
    const row = document.querySelector(`[data-phase="${phase}"]`);
    if (!row) return;
    setStatus(row.querySelector(".status"), state);
    row.classList.toggle("is-current", state === "active");
    row.classList.toggle("is-bad", state === "bad");
    if (text) row.querySelector(".phase-detail").textContent = text;
    if (state === "active") app.phase = phase;
  }

  const PHASE_TEXT = {};
  document.querySelectorAll("[data-phase]").forEach((row) => {
    PHASE_TEXT[row.dataset.phase] = row.querySelector(".phase-detail").textContent;
  });

  let elapsedTimer;
  function tick() {
    const seconds = Math.floor((Date.now() - app.started) / 1000);
    const m = Math.floor(seconds / 60);
    const s = String(seconds % 60).padStart(2, "0");
    $("run-elapsed").textContent = m + ":" + s + " elapsed";
  }

  async function runLocal(payload) {
    if (app.busy) return;
    app.lastRun = payload;
    app.phase = null;
    PHASES.forEach((phase) => {
      setPhase(phase, "pending", PHASE_TEXT[phase]);
    });
    $("run-title").textContent = "Starting SupoClip";
    $("run-lead").textContent = "Keep this window open. SupoClip opens on its own when everything is healthy.";
    $("run-failure").hidden = true;
    $("run-actions").hidden = true;
    $("run-busy").hidden = false;
    $("run-status").textContent = "Starting SupoClip.";
    app.started = Date.now();
    tick();
    clearInterval(elapsedTimer);
    elapsedTimer = setInterval(tick, 1000);
    show("run");
    setBusy(true);

    const result = payload ? await call("local", payload) : await call("local");

    clearInterval(elapsedTimer);
    setBusy(false);

    if (result.ok) {
      app.configured = true;
      app.lastRun = undefined;
      $("assembly-key").value = "";
      $("provider-key").value = "";
      banner("");
      setPhase("open", "active", "Opening your local workspace…");
      $("run-status").textContent = "SupoClip is running. Opening your local workspace.";
      return;
    }

    const failed = app.phase || "check";
    const message = result.message || "The local services could not be started.";
    setPhase(failed, "bad", message);
    $("run-title").textContent = "SupoClip didn't start";
    $("run-lead").textContent = failed === "build"
      ? "Nothing was changed. Your keys are saved, so trying again starts here."
      : "Your keys are saved. Fix the problem below, then try again.";
    renderRecovery($("run-recovery"), result.reason);
    $("run-failure").hidden = $("run-recovery").hidden;
    $("run-status").textContent = "SupoClip didn't start. " + message;
    $("run-busy").hidden = true;
    $("run-actions").hidden = false;
    $("run-stop").hidden = failed !== "start";
    $("run-title").focus({ preventScroll: true });
  }

  async function runStop(button) {
    if (app.busy) return;
    setBusy(true, button);
    const result = await call("stop");
    setBusy(false, button);
    toast(result.ok ? "SupoClip's local services are stopped. Your projects and clips are kept." : result.message || "Could not stop the services.", !result.ok);
  }

  function retry() {
    if (app.lastRun !== undefined) runLocal(app.lastRun);
    else init();
  }

  function showError(title, message) {
    $("error-title").textContent = title;
    $("error-text").textContent = message;
    show("error");
  }

  /* ---------- progress ---------- */

  function onProgress(message) {
    if (!message || typeof message !== "object" || !PHASES.includes(message.phase)) return;
    const state = { active: "active", done: "ok", skipped: "skip" }[message.state];
    if (!state) return;
    const text = typeof message.text === "string" ? message.text.slice(0, 200) : "";
    setPhase(message.phase, state, text);
    if (state === "active") $("run-status").textContent = text;
  }

  /* ---------- keys form ---------- */

  function selectedProvider() {
    const checked = document.querySelector('input[name="provider"]:checked');
    return checked ? checked.value : "openai";
  }

  function updateProvider() {
    const id = selectedProvider();
    const p = PROVIDERS[id];
    $("provider-label").textContent = p.name + " API key";
    $("provider-link").href = p.url;
    $("provider-key").placeholder = "Paste your " + p.name + " key";
    $("provider-note").textContent = id === "anthropic"
      ? "Picks the clips and powers AI edit in the clip studio."
      : "Picks the clips. AI edit in the clip studio needs an Anthropic key.";
    $("charges-note").textContent = "AssemblyAI and " + (p.short || p.name) + " bill your own accounts for what you use. Audio goes to AssemblyAI, transcripts to " + (p.short || p.name) + ".";
  }

  function fieldValid(inputId, errorId) {
    const input = $(inputId);
    const value = input.value.trim();
    const ok = value.length > 0 && !/\s/.test(value);
    input.setAttribute("aria-invalid", ok ? "false" : "true");
    $(errorId).hidden = ok;
    if (!ok && value) $(errorId).textContent = "Keys can't contain spaces or line breaks.";
    return ok;
  }

  function submitKeys(event) {
    event.preventDefault();
    if (app.busy) return;
    $("assembly-error").textContent = "Paste your AssemblyAI key.";
    $("provider-error").textContent = "Paste your " + PROVIDERS[selectedProvider()].name + " key.";
    const okAssembly = fieldValid("assembly-key", "assembly-error");
    const okProvider = fieldValid("provider-key", "provider-error");
    if (!okAssembly) { $("assembly-key").focus(); return; }
    if (!okProvider) { $("provider-key").focus(); return; }
    runLocal({
      assemblyKey: $("assembly-key").value.trim(),
      provider: selectedProvider(),
      apiKey: $("provider-key").value.trim(),
    });
  }

  function toggleReveal(button) {
    const input = $(button.dataset.reveal);
    const reveal = input.type === "password";
    input.type = reveal ? "text" : "password";
    button.setAttribute("aria-pressed", String(reveal));
    button.setAttribute("aria-label", button.getAttribute("aria-label").replace(reveal ? "Show" : "Hide", reveal ? "Hide" : "Show"));
  }

  /* ---------- wiring ---------- */

  document.addEventListener("click", (event) => {
    const command = event.target.closest(".command");
    if (command) {
      getSelection().selectAllChildren(command);
      return;
    }
    const target = event.target.closest("[data-action], [data-goto], [data-back], [data-reveal]");
    if (!target || target.disabled) return;

    if (target.dataset.reveal) { toggleReveal(target); return; }
    if (target.hasAttribute("data-back")) { back(); return; }
    if (target.dataset.goto) { show(target.dataset.goto); return; }

    switch (target.dataset.action) {
      case "hosted": openHosted(target); break;
      case "check": runCheck(target); break;
      case "start-saved": runLocal(null); break;
      case "stop": runStop(target); break;
      case "retry": retry(); break;
      default: break;
    }
  });

  $("keys-form").addEventListener("submit", submitKeys);
  document.querySelectorAll('input[name="provider"]').forEach((el) => el.addEventListener("change", updateProvider));
  ["assembly-key", "provider-key"].forEach((id) => {
    $(id).addEventListener("input", () => {
      $(id).removeAttribute("aria-invalid");
      $(id === "assembly-key" ? "assembly-error" : "provider-error").hidden = true;
    });
  });
  $("banner-close").addEventListener("click", () => banner(""));

  document.addEventListener("keydown", (event) => {
    // Escape stays inside setup; it never opens hosted SupoClip.
    if (event.key === "Escape" && !app.busy) back();
  });

  // Coming back from Docker Desktop or a terminal: check again without a click.
  window.addEventListener("focus", () => {
    if (app.view === "system" && app.checked && !app.systemOk && !app.busy && Date.now() - app.lastCheck > 3000) runCheck();
  });

  /* ---------- start ---------- */

  async function init() {
    show("loading");
    if (!api) {
      showError("Open SupoClip from the desktop app", "This setup screen needs the SupoClip desktop app to manage Docker and your keys.");
      return;
    }

    if (typeof api.onProgress === "function" && !init.subscribed) {
      try { api.onProgress(onProgress); init.subscribed = true; } catch (_) { /* progress is optional */ }
    }

    const state = await call("state");
    app.configured = Boolean(state.configured);
    app.saved = state.saved || null;
    if (app.saved && PROVIDERS[app.saved.provider]) {
      const radio = document.querySelector(`input[name="provider"][value="${app.saved.provider}"]`);
      if (radio) radio.checked = true;
    }
    updateProvider();
    renderSaved();
    banner(state.error || "");

    if (state.resume) {
      runLocal(null);
      return;
    }
    home();
  }

  updateProvider();
  init();
})();
