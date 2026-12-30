// Page behaviour only. Models, validation, tokens and error wording live in Python.

const $ = (id) => document.getElementById(id);
const { models, freeQuota, maxSeed } = JSON.parse($("page-data").textContent);
const modelById = (id) => models.find((m) => m.id === id);

/* ---- Access: the visitor's own token, or a code for the site's ---- */

const KEY = "hf-access";
let access = null;
try {
  access = JSON.parse(sessionStorage.getItem(KEY) ?? localStorage.getItem(KEY));
} catch {
  // storage is blocked or damaged: ask again
}

function setAccess(value, remember = false) {
  access = value;
  try {
    sessionStorage.removeItem(KEY);
    localStorage.removeItem(KEY);
    if (value) (remember ? localStorage : sessionStorage).setItem(KEY, JSON.stringify(value));
  } catch {
    // it still works until the tab closes
  }
  showAccess();
}

function showAccess() {
  $("connect").textContent = !access
    ? "Connect Hugging Face"
    : access.mode === "own"
      ? "Using your token"
      : "Using access code";
}

const authHeader = ({ mode, secret }) =>
  mode === "own" ? { "X-HF-Token": secret } : { "X-Access-Code": encodeURIComponent(secret) };

const accessForm = $("access").querySelector("form");

function showMode() {
  const own = accessForm.mode.value === "own";
  $("own-help").hidden = !own;
  $("secret-label").textContent = own ? "Token" : "Access code";
  $("secret").placeholder = own ? "hf_..." : "";
  $("secret").value = "";
  $("secret-problem").textContent = "";
}

function openAccess() {
  const canShare = !accessForm.querySelector("fieldset").hidden;
  accessForm.mode.value = canShare ? (access?.mode ?? "own") : "own";
  $("remember").checked = false;
  $("disconnect").hidden = !access;
  showMode();
  $("access").showModal();
}

accessForm.addEventListener("change", (e) => e.target.name === "mode" && showMode());
$("secret").addEventListener("input", () => ($("secret-problem").textContent = ""));
$("connect").addEventListener("click", openAccess);
$("error-access").addEventListener("click", openAccess);
$("close-access").addEventListener("click", () => $("access").close());
$("disconnect").addEventListener("click", () => {
  setAccess(null);
  $("access").close();
});

accessForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const next = { mode: accessForm.mode.value, secret: $("secret").value.trim() };
  if (next.mode === "own") {
    // A header can only carry plain characters, and so can a token.
    if (!/^hf_\w+$/.test(next.secret)) {
      $("secret-problem").textContent = "Paste a Hugging Face token. They start with hf_.";
      return;
    }
    $("save-access").disabled = true;
    try {
      await api("/api/token", null, authHeader(next));
    } catch (err) {
      $("secret-problem").textContent = err.message;
      return;
    } finally {
      $("save-access").disabled = false;
    }
  } else if (!next.secret) {
    $("secret-problem").textContent = "Enter the access code first.";
    return;
  }
  setAccess(next, $("remember").checked);
  $("access").close();
});

/* ---- Talking to the server ---- */

class ApiError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

async function api(path, body, headers = {}) {
  let res;
  try {
    res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...headers },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(60_000),
    });
  } catch {
    throw new ApiError("network", "Couldn't reach the site. Check your connection and try again.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(data?.code ?? "failed", data?.message ?? "Something went wrong. Try again.");
  return data;
}

/** Follows a queued job on its Space and resolves with the event that ends it. */
function follow(job, signal, onUpdate) {
  return new Promise((resolve, reject) => {
    const events = new EventSource(job.streamUrl);
    const stop = (settle, value) => {
      events.close();
      settle(value);
    };
    signal.addEventListener("abort", () => stop(reject, signal.reason));
    events.onerror = () =>
      stop(reject, new ApiError("network", "The connection to the model dropped before the video was ready. Try again."));
    events.onmessage = ({ data }) => {
      const e = JSON.parse(data);
      if (e.event_id && e.event_id !== job.eventId) return;
      if (e.msg === "estimation") {
        onUpdate(e.rank > 0 ? `${e.rank} ahead of you in line` : "Next in line");
      } else if (e.msg === "process_starts") {
        onUpdate("Generating");
      } else if (e.msg === "progress") {
        const unit = e.progress_data?.at(-1);
        onUpdate("Generating", unit?.progress ?? (unit?.length ? (unit.index ?? 0) / unit.length : null));
      } else if (e.msg === "process_completed" || e.msg === "unexpected_error") {
        stop(resolve, e);
      }
    };
  });
}

/* ---- Settings ---- */

const composer = $("composer");
const minutes = (s) => `${Math.floor(s / 60)}m${s % 60 ? ` ${s % 60}s` : ""}`;
let online = {};

function setRange(id, range, value) {
  $(id).min = range.min;
  $(id).max = range.max;
  $(id).value = value;
}

function showModel(duration, steps) {
  const m = modelById($("model").value);
  setRange("duration", m.duration, duration ?? m.duration.default);
  $("steps-field").hidden = !m.steps;
  if (m.steps) setRange("steps", m.steps, steps ?? m.steps.default);
  $("negative-field").hidden = !m.negativePrompt;
  showSettings();
}

function showSettings() {
  const m = modelById($("model").value);
  const duration = Number($("duration").value);
  const steps = Number($("steps").value);
  const aspect = composer.aspect.value;
  $("duration-value").textContent = `${duration} seconds`;
  $("duration").setAttribute("aria-valuetext", `${duration} seconds`);
  $("steps-value").textContent = steps;
  $("idle").dataset.aspect = aspect;
  $("model-note").textContent =
    online[m.id] === false ? "This model is offline right now. Try another." : m.summary;

  const cost = m.costs[aspect][duration - m.duration.min][m.steps ? steps - m.steps.min : 0];
  const tooMuch = cost > freeQuota;
  $("cost").classList.toggle("bad", tooMuch);
  $("cost").textContent = tooMuch
    ? `Needs at least ${minutes(cost)} of GPU quota, more than a free account's ${minutes(freeQuota)} a day. Shorten it or use fewer steps.`
    : `Needs at least ${minutes(cost)} of GPU quota. Free accounts get ${minutes(freeQuota)} a day.`;
}

$("model").addEventListener("change", () => showModel());
composer.addEventListener("input", (e) => e.target.id !== "model" && showSettings());
$("prompt").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) composer.requestSubmit();
});
composer.addEventListener("click", (e) => {
  if (e.target.dataset.example) $("prompt").value = e.target.dataset.example;
});

/* ---- Player ---- */

let current = null;
let running = null;

function show(id) {
  for (const part of ["idle", "working", "error", "player"]) $(part).hidden = part !== id;
  $("details").hidden = id !== "player";
  if (id !== "player") $("player").pause();
}

const showRest = () => show(current ? "player" : "idle");

function notify(text) {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

function showError(err) {
  $("error-text").textContent = err.message;
  $("error-access").hidden = !["access", "token", "quota"].includes(err.code);
  show("error");
}

function showProgress(label, fraction = null) {
  if ($("working-label").textContent !== label) $("working-label").textContent = label;
  const bar = $("bar");
  if (fraction === null) {
    bar.removeAttribute("aria-valuenow");
    bar.firstElementChild.style.width = "";
  } else {
    const percent = Math.round(Math.min(1, Math.max(0, fraction)) * 100);
    bar.setAttribute("aria-valuenow", percent);
    bar.firstElementChild.style.width = `${percent}%`;
  }
}

function selectClip(clip) {
  current = clip;
  URL.revokeObjectURL($("player").src);
  if (clip) {
    $("player").src = URL.createObjectURL(clip.blob);
    $("player").setAttribute("aria-label", clip.prompt);
    $("clip-prompt").textContent = clip.prompt;
    const name = modelById(clip.modelId)?.name ?? "Unknown model";
    $("clip-meta").textContent = `${name}, ${clip.duration} seconds, seed ${clip.seed}`;
  } else {
    $("player").removeAttribute("src");
  }
  if (!running) showRest();
  drawGallery();
}

$("download").addEventListener("click", () => {
  const name = current.prompt.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50);
  const link = document.createElement("a");
  link.href = URL.createObjectURL(current.blob);
  link.download = `${name || "video"}.mp4`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
});

$("reuse").addEventListener("click", () => {
  $("model").value = modelById(current.modelId) ? current.modelId : models[0].id;
  $("prompt").value = current.prompt;
  $("negative").value = current.negativePrompt ?? "";
  $("seed").value = current.seed;
  composer.aspect.value = current.aspect;
  showModel(current.duration, current.steps || undefined);
  $("prompt").focus();
});

/* ---- Making a video ---- */

const cancelOnSpace = (job) =>
  fetch(job.cancelUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(job.cancelBody),
  }).catch(() => {});

const warnBeforeLeaving = (e) => e.preventDefault();

function finish(run) {
  if (running !== run) return; // cancelled, and maybe replaced by a newer run
  running = null;
  clearInterval(run.timer);
  removeEventListener("beforeunload", warnBeforeLeaving);
  $("generate").disabled = false;
  $("generate").textContent = "Generate video";
}

composer.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (running) return;
  notify("");
  $("stage").scrollIntoView({ block: "nearest" }); // on phones the player is above the form
  const m = modelById($("model").value);
  const params = {
    modelId: m.id,
    prompt: $("prompt").value.trim(),
    negativePrompt: m.negativePrompt ? $("negative").value.trim() : "",
    aspect: composer.aspect.value,
    duration: Number($("duration").value),
    steps: m.steps ? Number($("steps").value) : 0,
    seed: $("seed").value === "" ? Math.floor(Math.random() * maxSeed) : Number($("seed").value),
  };
  if (!params.prompt) return showError(new ApiError("invalid", "Describe the video you want first."));
  if (!access) return openAccess();

  const controller = new AbortController();
  const { signal } = controller;
  const startedAt = Date.now();
  const tick = () => {
    const s = Math.floor((Date.now() - startedAt) / 1000);
    $("elapsed").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const run = { controller, timer: setInterval(tick, 1000) };
  running = run;
  addEventListener("beforeunload", warnBeforeLeaving);
  $("generate").disabled = true;
  $("generate").textContent = "Generating";
  tick();
  showProgress("Sending your scene");
  show("working");

  let job = null;
  try {
    // Not aborted midway: a job that was already queued needs its ID to be cancelled.
    job = await api("/api/generate", params, authHeader(access));
    signal.throwIfAborted();
    const event = await follow(job, signal, showProgress);
    const { url } = await api("/api/result", { modelId: m.id, event });
    signal.throwIfAborted();
    showProgress("Saving your video");
    const res = await fetch(url, { signal }).catch(() => null);
    signal.throwIfAborted();
    if (!res?.ok) throw new ApiError("failed", "The video was made but couldn't be downloaded. Try again.");
    const blob = new Blob([await res.arrayBuffer()], { type: "video/mp4" });
    signal.throwIfAborted();
    const clip = { ...params, id: crypto.randomUUID(), createdAt: Date.now(), blob };
    finish(run);
    clips.unshift(clip);
    selectClip(clip);
    await store("readwrite", (s) => s.put(clip)).catch(() =>
      notify("This browser couldn't save the video. Download it before you close the tab."),
    );
  } catch (err) {
    if (signal.aborted) {
      if (job) cancelOnSpace(job);
    } else {
      finish(run);
      showError(err);
    }
  }
});

$("cancel").addEventListener("click", () => {
  const run = running;
  finish(run);
  run.controller.abort();
  notify("Cancelled.");
  showRest();
});

/* ---- Gallery, kept in IndexedDB ---- */

let clips = [];

function store(mode, work) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open("text-to-video", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("clips", { keyPath: "id" });
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const tx = db.transaction("clips", mode);
      const req = work(tx.objectStore("clips"));
      tx.oncomplete = () => (db.close(), resolve(req.result));
      tx.onerror = tx.onabort = () => (db.close(), reject(tx.error));
    };
  });
}

const tiles = new Map();

function makeTile(clip) {
  const li = $("clip-template").content.cloneNode(true).firstElementChild;
  const [thumb, remove] = li.querySelectorAll("button");
  // Browsers leave an unplayed video blank unless told to seek.
  thumb.firstElementChild.src = `${URL.createObjectURL(clip.blob)}#t=0.1`;
  thumb.setAttribute("aria-label", `Play: ${clip.prompt}`);
  thumb.addEventListener("click", () => {
    selectClip(clip);
    scrollTo({ top: 0, behavior: "smooth" });
  });
  li.querySelector("p").textContent = clip.prompt;
  remove.setAttribute("aria-label", `Delete: ${clip.prompt}`);
  remove.addEventListener("click", async () => {
    if (!confirm("Delete this video from this browser?")) return;
    try {
      await store("readwrite", (s) => s.delete(clip.id));
    } catch {
      return notify("Couldn't delete that video. Try again.");
    }
    clips = clips.filter((c) => c !== clip);
    tiles.delete(clip.id);
    URL.revokeObjectURL(thumb.firstElementChild.src.split("#")[0]);
    if (current === clip) selectClip(null);
    else drawGallery();
  });
  return li;
}

function drawGallery() {
  for (const clip of clips) if (!tiles.has(clip.id)) tiles.set(clip.id, makeTile(clip));
  const items = clips.map((clip) => tiles.get(clip.id));
  clips.forEach((clip, i) => items[i].firstElementChild.toggleAttribute("aria-current", clip === current));
  $("gallery").querySelector("ul").replaceChildren(...items);
  $("gallery").hidden = !clips.length;
}

/* ---- Start ---- */

showAccess();
showModel();

store("readonly", (s) => s.getAll())
  .then((saved) => {
    clips = [...clips, ...saved.sort((a, b) => b.createdAt - a.createdAt)];
    drawGallery();
  })
  .catch(() => {});

fetch("/api/status")
  .then((r) => r.json())
  .then((status) => {
    online = status;
    for (const option of $("model").options) if (online[option.value] === false) option.text += " (offline)";
    showSettings();
  })
  .catch(() => {});
