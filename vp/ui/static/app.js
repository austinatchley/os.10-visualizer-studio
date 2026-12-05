// @ts-check
"use strict";

/** @type {StudioState} */
const state = {
  boot: /** @type {BootData} */ (/** @type {unknown} */ (null)), // set by init()
  desktop: null,
  tracks: [],
  current: null,
  model: {},
  dropFiles: [],
};

/**
 * querySelector for elements that always exist in index.html. The element type
 * is asserted, not checked, and inferred from the target: give the receiving
 * variable a JSDoc type (e.g. HTMLInputElement) to get a subtype.
 * @template {Element} [T=HTMLElement]
 * @param {string} sel
 * @returns {T}
 */
const $ = (sel) => /** @type {T} */ (document.querySelector(sel));

/**
 * querySelector within `root` for markup this file just created.
 * @template {Element} [T=HTMLElement]
 * @param {ParentNode} root
 * @param {string} sel
 * @returns {T}
 */
const pick = (root, sel) => /** @type {T} */ (root.querySelector(sel));

/**
 * The selected track. Only called from handlers that run while one is open.
 * @returns {TrackDetail}
 */
function currentTrack() {
  if (!state.current) throw new Error("no track selected");
  return state.current;
}

/**
 * The built-in default preset name, from the server's default style.
 * @returns {string}
 */
function defaultPreset() {
  return String(state.boot?.defaults?.preset ?? "datahud");
}

/**
 * Fetch a studio API route and parse its JSON. Callers annotate the result with
 * the matching generated response type (vp/ui/types/studio.d.ts aliases them).
 * @param {string} path
 * @param {Omit<RequestInit, "body"> & { body?: string | FormData }} [opts]
 * @returns {Promise<any>}
 */
async function api(path, opts = {}) {
  /** @type {Record<string, string>} */
  const headers = {};
  let body = opts.body;
  if (opts.body instanceof FormData) {
    body = opts.body; // let the browser set the multipart boundary
  } else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, { ...opts, headers, body });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail || detail;
    } catch (_) { /* not json */ }
    throw new Error(detail);
  }
  return res.json();
}

/**
 * @param {string} msg
 * @param {"ok" | "error"} [kind]
 */
function toast(msg, kind = "ok") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = `toast ${kind}`;
  el.classList.remove("hidden");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add("hidden"), 2200);
}

/**
 * @param {boolean} busy
 * @param {string} [msg]
 */
function setBusy(busy, msg = "") {
  $("#status").textContent = msg;
  $("#status").classList.toggle("busy", busy);
}

// Load a video and start playback once the media is ready. Calling play()
// immediately after load() rejects before metadata arrives, which whisked
// renders that wouldn't autoplay; this retries on canplay/loadeddata.
/**
 * @param {HTMLVideoElement} video
 * @param {string} src
 */
function playVideo(video, src) {
  video.onloadeddata = null;
  video.oncanplay = null;
  const go = () => video.play().catch(() => {});
  video.onloadeddata = go;
  video.oncanplay = go;
  video.src = src;
  video.load();
  go();
}

/**
 * One editor control for a style key, built from its STYLE_FIELDS spec. The
 * spec's help text is the tooltip; the label comes from the studio layout.
 * @param {string} key
 * @param {StyleFieldSpec} spec
 * @param {StyleValue} value
 * @param {string} label
 * @returns {HTMLDivElement}
 */
function makeControl(key, spec, value, label) {
  const el = document.createElement("div");
  el.className = "control";
  el.title = spec.help;
  el.dataset.key = key;
  el.innerHTML = `<header><label>${label}</label><output></output></header>`;
  const out = pick(el, "output");
  /** @param {StyleValue} v */
  const onChange = (v) => {
    state.model[key] = v;
    out.textContent = v === null ? "null" : String(v);
    schedulePreview();
    scheduleStyleSave();
  };

  if (spec.type === "bool") {
    el.innerHTML = `<div class="row"><label>${label}</label><input type="checkbox"></div>`;
    /** @type {HTMLInputElement} */
    const cb = pick(el, "input");
    cb.checked = !!value;
    cb.addEventListener("change", () => onChange(cb.checked));
  } else if (spec.type === "int" || spec.type === "float") {
    const min = spec.min ?? 0;
    const max =
      spec.max ??
      (spec.type === "int"
        ? Math.max(16, Math.ceil((Number(value) || 0) * 2))
        : 1);
    const step = spec.step ?? (spec.type === "int" ? 1 : 0.01);
    el.insertAdjacentHTML(
      "beforeend",
      `<div class="slider-group"><input type="range" min="${min}" max="${max}" step="${step}"></div>`
    );
    /** @type {HTMLInputElement} */
    const slider = pick(el, "input[type=range]");
    slider.value = String(value ?? min);
    out.textContent = String(slider.value);
    const read = () =>
      spec.type === "int" ? parseInt(slider.value, 10) : parseFloat(slider.value);
    slider.addEventListener("input", () => onChange(read()));
  } else if (spec.type === "choice") {
    const choices = spec.choices ?? [];
    const numeric = choices.length && typeof choices[0] === "number";
    el.innerHTML =
      `<header><label>${label}</label><output></output></header>` +
      `<select>${choices.map((c) => `<option value="${c}">${c}</option>`).join("")}</select>`;
    /** @type {HTMLSelectElement} */
    const sel = pick(el, "select");
    sel.value = String(value);
    out.textContent = String(value);
    sel.addEventListener("change", () =>
      onChange(numeric ? Number(sel.value) : sel.value)
    );
  } else if (spec.type === "preset") {
    el.innerHTML =
      `<header><label>${label}</label><output></output></header>` +
      `<select></select>`;
    /** @type {HTMLSelectElement} */
    const sel = pick(el, "select");
    for (const name of state.boot.presets || []) {
      sel.add(new Option(name, name));
    }
    const current = value == null ? defaultPreset() : String(value);
    if (![...sel.options].some((option) => option.value === current)) {
      sel.add(new Option(`Custom: ${current}`, current));
    }
    sel.value = current;
    out.textContent = current;
    sel.addEventListener("change", () => onChange(sel.value || defaultPreset()));
  } else if (spec.type === "texture") {
    el.innerHTML =
      `<header><label>${label}</label><output></output></header>` +
      `<select></select>`;
    /** @type {HTMLSelectElement} */
    const sel = pick(el, "select");
    sel.add(new Option("None", ""));
    for (const texture of state.boot.textures || []) {
      sel.add(new Option(texture.label, texture.path));
    }
    const current = value == null ? "" : String(value);
    if (current && ![...sel.options].some((option) => option.value === current)) {
      sel.add(new Option(`Custom: ${current}`, current));
    }
    sel.value = current;
    out.textContent = current || "null";
    sel.addEventListener("change", () => onChange(sel.value || null));
  } else if (spec.type === "path") {
    el.insertAdjacentHTML(
      "beforeend",
      `<div class="row"><input type="text" placeholder="null = off / system default"></div>`
    );
    /** @type {HTMLInputElement} */
    const input = pick(el, "input");
    input.value = String(value || "");
    pick(el, "label").innerHTML = `${label}`;
    input.addEventListener("input", () => onChange(input.value.trim() || null));
  } else if (spec.type === "text") {
    el.insertAdjacentHTML(
      "beforeend",
      `<div class="row"><input type="text" placeholder="null = off"></div>`
    );
    /** @type {HTMLInputElement} */
    const input = pick(el, "input");
    input.value = String(value || "");
    pick(el, "label").innerHTML = `${label}`;
    input.addEventListener("input", () => onChange(input.value || null));
  } else if (spec.type === "color") {
    el.insertAdjacentHTML("beforeend", `<div class="row"><input type="color"></div>`);
    /** @type {HTMLInputElement} */
    const input = pick(el, "input");
    input.value = String(value || "#ffffff");
    pick(el, "label").innerHTML = `${label}`;
    input.addEventListener("input", () => onChange(input.value));
  }
  return el;
}

/** Whether the Advanced block is open; kept across re-renders (save, reset). */
let advancedOpen = false;

/** @param {BootData["layout"][number]} section */
function makeSection(section) {
  const el = document.createElement("section");
  el.className = "control-group";
  el.innerHTML = `<h4>${section.title}</h4><div class="controls"></div>`;
  const grid = pick(el, ".controls");
  for (const { key, label } of section.fields) {
    grid.appendChild(makeControl(key, state.boot.fields[key], state.model[key], label));
  }
  return el;
}

// Studio layout (#113): the core sections, then the tuning knobs in a collapsed
// Advanced block. Keys the layout leaves out are CLI / track.json only.
function renderControls() {
  const wrap = $("#style-controls");
  wrap.innerHTML = "";
  const advanced = document.createElement("details");
  advanced.className = "advanced";
  advanced.open = advancedOpen;
  advanced.innerHTML = "<summary>Advanced</summary>";
  advanced.addEventListener("toggle", () => {
    advancedOpen = advanced.open;
  });
  for (const section of state.boot.layout) {
    (section.advanced ? advanced : wrap).appendChild(makeSection(section));
  }
  wrap.appendChild(advanced);
}

/**
 * @param {number} n
 * @param {string} word
 */
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function setStatusLine() {
  const meta = state.current;
  if (!meta) return;
  let line = `${meta.audio} · ${plural(meta.image_count, "image")}`;
  if (meta.clip_count) line += ` · ${plural(meta.clip_count, "clip")}`;
  $("#track-meta").textContent = meta.artist ? `${line} · ${meta.artist}` : line;
}

/** @param {string} name */
function imageUrl(name) {
  return `/api/tracks/${encodeURIComponent(currentTrack().id)}/images/${encodeURIComponent(name)}`;
}

/** @param {string} name */
function clipUrl(name) {
  return `/api/tracks/${encodeURIComponent(currentTrack().id)}/clips/${encodeURIComponent(name)}`;
}

/**
 * Dragging reorders the image list while a track has no clips and no custom
 * timeline (track.json keeps `images`, as before #105); otherwise it writes the
 * media `timeline`.
 * @param {TrackDetail} track
 */
const usesTimeline = (track) => track.clip_count > 0 || track.media.timeline_mode === "manual";

/**
 * The media panel (#105): the timeline in render order. Images and clips are
 * cards; a clip that can't be decoded is flagged (renders skip it).
 */
function renderImages() {
  const wrap = $("#image-grid");
  wrap.innerHTML = "";
  $("#media-mode").innerHTML = "";
  if (!state.current) return;
  const track = state.current;
  /** @type {number | null} */
  let dragIndex = null; // by position: a hand-written timeline may repeat a file
  if (!track.media.timeline.length) {
    const empty = document.createElement("span");
    empty.className = "dim image-empty";
    empty.textContent = "No images yet — use + Images.";
    wrap.appendChild(empty);
    return;
  }
  track.media.timeline.forEach((item, index) => {
    const { name } = item;
    const card = document.createElement("div");
    card.className = "image-card" + (item.kind === "video" ? " clip" : "") + (item.error ? " broken" : "");
    card.draggable = true;
    card.dataset.name = name;
    card.title = item.error ? `${name}: can't decode (${item.error}); renders skip it` : name;

    if (item.kind === "video") {
      const video = document.createElement("video");
      video.muted = true;
      video.preload = "metadata";
      video.playsInline = true;
      if (!item.error) video.src = `${clipUrl(name)}#t=0.5`; // a frame in, not black
      card.appendChild(video);
      const badge = document.createElement("span");
      badge.className = "media-badge";
      badge.textContent = item.error ? "broken" : "clip";
      card.appendChild(badge);
    } else {
      const img = document.createElement("img");
      img.src = imageUrl(name);
      img.alt = name;
      card.appendChild(img);
    }

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "btn small image-remove";
    remove.title = "Remove";
    remove.textContent = "×";
    remove.addEventListener("click", () => removeMedia(item));
    card.appendChild(remove);

    const label = document.createElement("span");
    label.className = "image-name";
    label.textContent = usesTimeline(track) ? `${index + 1}. ${name}` : name;
    card.appendChild(label);

    card.addEventListener("dragstart", (e) => {
      dragIndex = index;
      if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
    });
    card.addEventListener("dragover", (e) => e.preventDefault());
    card.addEventListener("drop", (e) => {
      e.preventDefault();
      if (dragIndex === null || dragIndex === index) return;
      const names = track.media.timeline.map((m) => m.name);
      const from = dragIndex;
      const to = index;
      const [moved] = names.splice(from, 1);
      // Insert before the card that was dropped on, compensating for the
      // removal shifting everything after `from` one slot left.
      names.splice(from < to ? to - 1 : to, 0, moved);
      if (usesTimeline(track)) setTimeline(names);
      else reorderImages(names);
    });
    wrap.appendChild(card);
  });

  if (usesTimeline(track)) {
    const mode = $("#media-mode");
    if (track.media.timeline_mode === "manual") {
      mode.innerHTML = `<span>Order: custom (drag to change).</span> `;
      const reset = document.createElement("button");
      reset.type = "button";
      reset.className = "btn small";
      reset.textContent = "Use auto mix";
      reset.addEventListener("click", () => setTimeline(null));
      mode.appendChild(reset);
    } else {
      mode.textContent = "Order: auto mix, clips spread between the images. Drag to set your own.";
    }
  }
}

/**
 * Adopt a media state from the server and redraw everything that shows it.
 * @param {MediaState} media
 */
function applyMedia(media) {
  const track = currentTrack();
  track.media = media;
  track.images = media.images;
  track.image_count = media.images.length;
  track.clip_count = media.clips.length;
  renderImages();
  setStatusLine();
  renderTrackListCounts();
  schedulePreview();
}

// Image routes answer with the image list only; fetch the whole media state
// (the server also re-synced the timeline).
async function refreshMedia() {
  const track = currentTrack();
  applyMedia(await api(`/api/tracks/${encodeURIComponent(track.id)}/media`));
}

function renderTrackListCounts() {
  const track = state.current;
  const entry = track && state.tracks.find((t) => t.id === track.id && !t.error);
  if (!track || !entry) return;
  const ok = /** @type {TrackSummary} */ (entry);
  ok.image_count = track.image_count;
  ok.clip_count = track.clip_count;
  renderTrackList();
}

/**
 * Run a media change with the busy indicator and error toast.
 * @param {string} msg
 * @param {() => Promise<void>} work
 */
async function mediaOp(msg, work) {
  setBusy(true, msg);
  try {
    await work();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBusy(false);
  }
}

/** @param {string[]} names */
function reorderImages(names) {
  return mediaOp("saving order…", async () => {
    await api(`/api/tracks/${encodeURIComponent(currentTrack().id)}/images`, {
      method: "PUT",
      body: JSON.stringify({ order: names }),
    });
    await refreshMedia();
  });
}

/** @param {string[] | null} names the order, or null for the auto mix */
function setTimeline(names) {
  return mediaOp("saving order…", async () => {
    /** @type {MediaState} */
    const media = await api(`/api/tracks/${encodeURIComponent(currentTrack().id)}/timeline`, {
      method: "PUT",
      body: JSON.stringify({ order: names }),
    });
    applyMedia(media);
  });
}

/** @param {MediaItem} item */
function removeMedia(item) {
  if (!confirm(`Remove ${item.name}? The file will be deleted.`)) return;
  const route = item.kind === "video" ? "clips" : "images";
  mediaOp("removing…", async () => {
    /** @type {MediaState | ImagesRemoved} */
    const res = await api(`/api/tracks/${encodeURIComponent(currentTrack().id)}/${route}`, {
      method: "DELETE",
      body: JSON.stringify({ names: [item.name] }),
    });
    if ("timeline" in res) applyMedia(res);
    else await refreshMedia();
  });
}

/** @param {FileList | null} files */
function addImages(files) {
  if (!files || !files.length) return;
  const fd = new FormData();
  for (const f of files) fd.append("images", f);
  return mediaOp("adding images…", async () => {
    await api(`/api/tracks/${encodeURIComponent(currentTrack().id)}/images`, {
      method: "POST",
      body: fd,
    });
    await refreshMedia();
  });
}

/** @param {FileList | null} files */
function addClips(files) {
  if (!files || !files.length) return;
  const fd = new FormData();
  for (const f of files) fd.append("clips", f);
  return mediaOp("uploading clips…", async () => {
    /** @type {MediaState} */
    const media = await api(`/api/tracks/${encodeURIComponent(currentTrack().id)}/clips`, {
      method: "POST",
      body: fd,
    });
    applyMedia(media);
    const broken = media.timeline.filter((m) => m.error).map((m) => m.name);
    if (broken.length) toast(`can't decode ${broken.join(", ")}: renders will skip it`, "error");
  });
}

async function deleteTrack() {
  const track = currentTrack();
  if (!confirm(`Delete track "${track.title}"? This removes the whole folder and cannot be undone.`)) {
    return;
  }
  setBusy(true, "deleting…");
  try {
    await api(`/api/tracks/${encodeURIComponent(track.id)}`, { method: "DELETE" });
    state.current = null;
    toast("track deleted");
    await loadTrackList();
    const first = state.tracks.find((t) => !t.error);
    if (first) {
      await selectTrack(first.id);
    } else {
      renderTrackList();
      $("#image-grid").innerHTML = "";
      $("#track").classList.add("hidden");
      $("#empty").classList.remove("hidden");
    }
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBusy(false);
  }
}

/** @param {string} id */
async function selectTrack(id) {
  await flushPostSave();
  state.post = undefined;
  setBusy(true, "loading…");
  try {
    /** @type {TrackDetail} */
    const detail = await api(`/api/tracks/${encodeURIComponent(id)}`);
    state.current = detail;
    state.model = { ...detail.style };
    renderControls();
    renderTrackList();
    renderImages();
    /** @type {HTMLInputElement} */ ($("#track-title")).value = detail.title || "";
    /** @type {HTMLInputElement} */ ($("#track-artist")).value = detail.artist || "";
    /** @type {HTMLInputElement} */ ($("#track-handle")).value = detail.handle || "";
    $("#track-meta").textContent = "";
    setStatusLine();
    $("#track").classList.remove("hidden");
    $("#empty").classList.add("hidden");
    loadPost();
    await preview();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBusy(false);
  }
}

function renderTrackList() {
  const ul = $("#track-list");
  ul.innerHTML = "";
  if (!state.tracks.length) {
    $("#empty").classList.remove("hidden");
    $("#track").classList.add("hidden");
    return;
  }
  $("#empty").classList.add("hidden");
  for (const t of state.tracks) {
    const li = document.createElement("li");
    if (t.error) {
      li.className = "error";
      li.textContent = `${t.title} — ${t.error}`;
    } else {
      const ok = /** @type {TrackSummary} */ (t);
      li.innerHTML =
        `<span>${ok.title}</span><span class="sub">${ok.preset} · ${ok.image_count} img` +
        (ok.clip_count ? ` · ${plural(ok.clip_count, "clip")}` : "") +
        `</span>`;
      li.classList.toggle("active", state.current?.id === t.id);
      li.addEventListener("click", () => selectTrack(t.id));
    }
    ul.appendChild(li);
  }
}

async function loadTrackList() {
  state.tracks = await api("/api/tracks");
  renderTrackList();
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let debounceId;
function schedulePreview() {
  if (!state.current) return;
  clearTimeout(debounceId);
  debounceId = setTimeout(preview, 400);
}

async function preview() {
  if (!state.current) return;
  setBusy(true, "rendering…");
  try {
    const aspects = Object.keys(state.boot.aspects);
    /** @type {PreviewResult} */
    const res = await api(`/api/tracks/${encodeURIComponent(state.current.id)}/preview`, {
      method: "POST",
      body: JSON.stringify({ aspects, style: state.model }),
    });
    const stamp = Date.now();
    for (const [key, url] of Object.entries(res.urls || {})) {
      /** @type {HTMLVideoElement | null} */
      const video = document.querySelector(`#preview-grid video[data-aspect="${key}"]`);
      if (!video) continue;
      playVideo(video, `${url}?t=${stamp}`);
    }
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBusy(false);
  }
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let styleSaveId;
// Autosave style ~1s after the last change (issue #25). The server validates
// through resolve_style and only then writes, so invalid values never hit disk.
function scheduleStyleSave() {
  if (!state.current) return;
  clearTimeout(styleSaveId);
  styleSaveId = setTimeout(() => saveStyle(true), 1000);
}

/** @param {boolean} [silent] */
async function saveStyle(silent = false) {
  if (!state.current) return;
  if (!silent) setBusy(true, "saving…");
  try {
    /** @type {StyleSaveResult} */
    const res = await api(`/api/tracks/${encodeURIComponent(state.current.id)}/style`, {
      method: "POST",
      body: JSON.stringify({ style: state.model }),
    });
    state.model = res.resolved;
    if (silent) {
      $("#status").textContent = "autosaved";
    } else {
      renderControls();
      toast(`saved ${Object.keys(res.saved).length} diff key(s)`);
    }
  } catch (err) {
    toast(err.message, "error");
  } finally {
    if (!silent) setBusy(false);
  }
}

async function resetStyle() {
  if (!state.current) return;
  const preset = state.model.preset || defaultPreset();
  try {
    state.model = await api(`/api/style?preset=${encodeURIComponent(preset)}`);
    renderControls();
    schedulePreview();
    scheduleStyleSave();
    toast(`reset to ${preset}`);
  } catch (err) {
    toast(err.message, "error");
  }
}

/** @type {ReturnType<typeof setTimeout> | undefined} */
let metaSaveId;
function scheduleMetadataSave() {
  if (!state.current) return;
  clearTimeout(metaSaveId);
  metaSaveId = setTimeout(saveMetadata, 800);
}

async function saveMetadata() {
  if (!state.current) return;
  const field = (/** @type {string} */ sel) => /** @type {HTMLInputElement} */ ($(sel)).value;
  const title = field("#track-title").trim();
  if (!title) {
    toast("title cannot be empty", "error");
    return;
  }
  const body = {
    title,
    artist: field("#track-artist").trim(),
    handle: field("#track-handle").trim(),
  };
  try {
    /** @type {MetadataResult} */
    const res = await api(`/api/tracks/${encodeURIComponent(state.current.id)}/metadata`, {
      method: "PUT",
      body: JSON.stringify(body),
    });
    const renamed = res.title !== state.current.title;
    state.current.title = res.title;
    state.current.artist = res.artist;
    state.current.handle = res.handle;
    await loadTrackList();
    setStatusLine();
    if (renamed) schedulePreview();
    loadPost(false);
    $("#status").textContent = "metadata saved";
  } catch (err) {
    toast(err.message, "error");
  }
}

// --- Post (#53): the text and thumbnails written beside every export ----------

let postSaveId = 0;
/** @type {string | null} the track a pending post save belongs to */
let postSaveTrack = null;

/** @param {string} sel */
const postField = (sel) => /** @type {HTMLInputElement | HTMLTextAreaElement} */ ($(sel));

/** @param {string | null | undefined} text */
function parseTags(text) {
  const tags = (text || "").split(/[\s,]+/).map((t) => t.replace(/^#+/, "")).filter(Boolean);
  return tags.length ? tags : null;
}

/** @param {string[] | null | undefined} tags */
const formatTags = (tags) => (tags || []).map((t) => `#${t}`).join(" ");

/** @param {PostKit} kit */
function caption(kit) {
  return [kit.description, kit.tags.join(" ")].filter(Boolean).join("\n\n");
}

/**
 * @param {PostKit} kit
 * @param {boolean} fillInputs replace the editor fields (not while the user types)
 */
function renderPost(kit, fillInputs) {
  state.post = kit;
  if (fillInputs) {
    postField("#post-title").value = kit.templates.title || "";
    postField("#post-description").value = kit.templates.description || "";
    postField("#post-tags").value = formatTags(kit.templates.tags);
    postField("#post-title").placeholder = kit.defaults.title || "";
    postField("#post-description").placeholder = kit.defaults.description || "";
    postField("#post-tags").placeholder = formatTags(kit.defaults.tags);
  }
  $("#post-out-title").textContent = kit.title;
  $("#post-out-caption").textContent = caption(kit);
  const thumbs = $("#post-thumbs");
  thumbs.innerHTML = "";
  const withThumbs = kit.videos.filter((v) => v.thumbnail_url);
  if (!withThumbs.length) {
    thumbs.innerHTML = `<span class="dim">Export to make the thumbnails.</span>`;
    return;
  }
  for (const v of withThumbs) {
    const a = document.createElement("a");
    a.className = "post-thumb";
    a.href = v.url;
    a.target = "_blank";
    a.title = `${v.file} (opens the video)`;
    const img = document.createElement("img");
    img.src = `${v.thumbnail_url}?t=${Date.now()}`;
    img.alt = `${v.aspect} thumbnail`;
    const label = document.createElement("span");
    const numbered = kit.videos.some((o) => o.aspect === v.aspect && (o.hook ?? 0) > 1);
    label.textContent = !v.hook ? v.aspect : numbered ? `${v.aspect} · hook ${v.hook}` : `${v.aspect} · hook`;
    a.append(img, label);
    thumbs.appendChild(a);
  }
}

/** @param {boolean} [fillInputs] */
async function loadPost(fillInputs = true) {
  const id = state.current?.id;
  if (!id) return;
  try {
    /** @type {PostKit} */
    const kit = await api(`/api/tracks/${encodeURIComponent(id)}/post`);
    if (state.current?.id === id) renderPost(kit, fillInputs);
  } catch (err) {
    toast(err.message, "error");
  }
}

function schedulePostSave() {
  if (!state.current) return;
  clearTimeout(postSaveId);
  postSaveTrack = state.current.id;
  postSaveId = setTimeout(savePost, 600);
}

// Save a pending edit now, before the fields change to another track's.
async function flushPostSave() {
  if (postSaveTrack === null) return;
  clearTimeout(postSaveId);
  await savePost();
}

async function savePost() {
  const id = postSaveTrack;
  postSaveTrack = null;
  if (!id) return;
  const body = {
    title: postField("#post-title").value.trim() || null,
    description: postField("#post-description").value.trim() || null,
    tags: parseTags(postField("#post-tags").value),
  };
  try {
    /** @type {PostKit} */
    const kit = await api(`/api/tracks/${encodeURIComponent(id)}/post`, {
      method: "PUT",
      body: JSON.stringify(body),
    });
    if (state.current?.id === id) renderPost(kit, false);
    $("#status").textContent = "post saved";
  } catch (err) {
    toast(err.message, "error");
  }
}

/** @param {string} text */
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("copied");
  } catch (_) {
    toast("copy failed: select the text instead", "error");
  }
}

/**
 * @param {string} aspect
 * @param {Style} style
 * @param {boolean} [preview]
 * @returns {Promise<string | null>} the job id
 */
async function startJob(aspect, style, preview = false) {
  if (!state.current) return null;
  try {
    /** @type {JobCreated} */
    const res = await api(`/api/tracks/${encodeURIComponent(state.current.id)}/render`, {
      method: "POST",
      body: JSON.stringify({ aspect, style, preview }),
    });
    return res.id;
  } catch (err) {
    toast(err.message, "error");
    return null;
  }
}

// Export every aspect, short hooks first: they finish quickly while the full 16:9
// render is the long pole. The server runs exports one at a time (#113).
const EXPORT_ORDER = ["vertical", "square", "horizontal"];

async function exportAll() {
  for (const aspect of EXPORT_ORDER) {
    if (!(await startJob(aspect, state.model))) return;
  }
}

async function pollJobs() {
  /** @type {JobSummary[]} */
  let jobs;
  try {
    jobs = await api("/api/jobs");
  } catch (_) {
    return;
  }
  const wrap = $("#jobs");
  if (!state.jobRows) state.jobRows = {};
  const seen = new Set();
  for (const j of jobs) {
    seen.add(j.id);
    let row = state.jobRows[j.id];
    if (!row) {
      const el = document.createElement("div");
      el.className = "job";
      el.innerHTML =
        `<div class="job-head"><span class="job-label"></span>` +
        `<div class="job-actions"><span class="job-status"></span>` +
        `<button type="button" class="btn small job-reveal" hidden>Show file</button>` +
        `<button type="button" class="btn small job-cancel">Cancel</button></div></div>` +
        `<div class="bar"><div class="fill"></div></div>` +
        `<div class="error-text hidden"></div>` +
        `<div class="job-video"><video controls loop muted playsinline></video></div>`;
      wrap.appendChild(el);
      /** @type {HTMLVideoElement} */
      const video = pick(el, "video");
      /** @type {HTMLButtonElement} */
      const cancel = pick(el, ".job-cancel");
      /** @type {HTMLButtonElement} */
      const reveal = pick(el, ".job-reveal");
      row = {
        label: pick(el, ".job-label"),
        status: pick(el, ".job-status"),
        fill: pick(el, ".fill"),
        err: pick(el, ".error-text"),
        cancel,
        reveal,
        cancelling: false,
        video,
        url: null,
        lastStatus: null,
      };
      cancel.addEventListener("click", () => cancelJob(j.id, row));
      const current = row;
      reveal.addEventListener("click", () => current.url && revealPath(current.url));
      state.jobRows[j.id] = row;
    }
    row.label.textContent = `${j.track} · ${j.aspect}${j.preview ? " (preview)" : ""}`;
    row.status.textContent = `${j.status} ${j.progress}%`;
    row.status.className = "job-status " + j.status;
    row.fill.style.width = `${j.progress}%`;
    row.fill.className = "fill " + (["skipped", "failed", "cancelled"].includes(j.status) ? j.status : "");
    const active = j.status === "pending" || j.status === "running";
    row.cancel.hidden = !active;
    row.reveal.hidden = !state.desktop || j.preview || !j.url;
    if (!active) {
      row.cancelling = false;
      row.cancel.disabled = false;
      row.cancel.textContent = "Cancel";
    } else if (row.cancelling) {
      row.cancel.disabled = true;
      row.cancel.textContent = "cancelling…";
    } else {
      row.cancel.disabled = false;
      row.cancel.textContent = "Cancel";
    }
    if (j.error) {
      row.err.textContent = j.error;
      row.err.classList.remove("hidden");
    } else {
      row.err.classList.add("hidden");
    }
    const justFinished = j.status === "done" && row.lastStatus !== "done";
    if (j.url && (j.url !== row.url || justFinished)) {
      row.url = j.url;
      playVideo(row.video, `${j.url}?t=${Date.now()}`);
    }
    const settled = j.status === "done" || j.status === "skipped";
    if (!j.preview && settled && row.lastStatus !== j.status && j.track === state.current?.id) {
      loadPost(false); // the export refreshed the kit: show its thumbnails
    }
    row.lastStatus = j.status;
  }
  for (const id of Object.keys(state.jobRows)) {
    if (!seen.has(id)) {
      /** @type {HTMLElement} */ (state.jobRows[id].status.closest(".job")).remove();
      delete state.jobRows[id];
    }
  }
}

/**
 * @param {string} id
 * @param {JobRow} row
 */
async function cancelJob(id, row) {
  if (row.cancelling) return;
  row.cancelling = true;
  row.cancel.disabled = true;
  row.cancel.textContent = "cancelling…";
  try {
    await api(`/api/jobs/${id}/cancel`, { method: "POST" });
    pollJobs();
  } catch (err) {
    row.cancelling = false;
    row.cancel.disabled = false;
    row.cancel.textContent = "Cancel";
    toast(err.message, "error");
  }
}

function startPolling() {
  pollJobs();
  setInterval(pollJobs, 700);
}

const AUDIO_EXTS = [".mp3", ".wav", ".flac", ".m4a", ".aiff", ".aif", ".ogg", ".opus"];
const IMAGE_EXTS = [".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"];

/** @param {string} name */
function ext(name) {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot).toLowerCase() : "";
}

/**
 * Split dropped files into the first audio file and all images.
 * @param {File[]} files
 */
function classifyDrop(files) {
  /** @type {File | null} */
  let audio = null;
  /** @type {File[]} */
  const images = [];
  for (const f of files) {
    const e = ext(f.name);
    if (AUDIO_EXTS.includes(e)) {
      if (!audio) audio = f;
    } else if (IMAGE_EXTS.includes(e)) {
      images.push(f);
    }
  }
  return { audio, images };
}

function renderDropPreview() {
  const wrap = $("#drop-preview");
  const picks = state.dropFiles;
  wrap.innerHTML = "";
  for (const f of picks) {
    const isAudio = AUDIO_EXTS.includes(ext(f.name));
    const chip = document.createElement("span");
    chip.className = "chip " + (isAudio ? "audio" : "");
    chip.textContent = f.name;
    const x = document.createElement("span");
    x.className = "x";
    x.textContent = "×";
    x.addEventListener("click", () => {
      state.dropFiles = state.dropFiles.filter((g) => g !== f);
      renderDropPreview();
    });
    chip.appendChild(x);
    wrap.appendChild(chip);
  }
  /** @type {HTMLButtonElement} */ ($("#create-track")).disabled = !state.dropFiles.some((f) => AUDIO_EXTS.includes(ext(f.name))) ||
    !state.dropFiles.some((f) => IMAGE_EXTS.includes(ext(f.name)));
}

function openModal() {
  state.dropFiles = [];
  renderDropPreview();
  $("#modal").classList.remove("hidden");
  $("#new-title").focus();
}
function closeModal() {
  $("#modal").classList.add("hidden");
}

async function createProject() {
  const { audio, images } = classifyDrop(state.dropFiles);
  if (!audio || images.length === 0) {
    toast("need one audio file and at least one image", "error");
    return;
  }
  const fd = new FormData();
  fd.append("title", /** @type {HTMLInputElement} */ ($("#new-title")).value.trim());
  fd.append("audio", audio);
  images.forEach((img) => fd.append("images", img));
  setBusy(true, "creating…");
  try {
    const res = await fetch("/api/tracks", { method: "POST", body: fd });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || res.statusText);
    }
    /** @type {CreatedTrack} */
    const track = await res.json();
    closeModal();
    await loadTrackList();
    await selectTrack(track.id);
    toast(`created ${track.title}`);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBusy(false);
  }
}

function initDropzone() {
  const dz = $("#dropzone");
  /** @type {HTMLInputElement} */
  const input = $("#drop-input");
  dz.addEventListener("click", (e) => {
    if (e.target !== input) input.click();
  });
  input.addEventListener("change", () => {
    if (input.files) {
      state.dropFiles = state.dropFiles.concat([...input.files]);
      renderDropPreview();
    }
    input.value = "";
  });
  ["dragenter", "dragover"].forEach((ev) =>
    dz.addEventListener(ev, (e) => {
      e.preventDefault();
      dz.classList.add("over");
    })
  );
  ["dragleave", "drop"].forEach((ev) =>
    dz.addEventListener(ev, (e) => {
      e.preventDefault();
      dz.classList.remove("over");
    })
  );
  dz.addEventListener("drop", (e) => {
    if (e.dataTransfer && e.dataTransfer.files.length) {
      state.dropFiles = state.dropFiles.concat([...e.dataTransfer.files]);
      renderDropPreview();
    }
  });
}

// --- Desktop app (#121) ----------------------------------------------------------
// Inside `vp desktop`, pywebview injects window.pywebview.api (vp/desktop.py
// DesktopApi) and fires `pywebviewready`. A browser never does, so these
// controls stay hidden and the studio behaves exactly as under `vp ui`.

/** @param {string} path */
const baseName = (path) => path.split(/[\\/]/).filter(Boolean).pop() || path;

/** @param {DesktopResult} folders */
function renderFolders(folders) {
  for (const kind of /** @type {const} */ (["tracks", "out"])) {
    const btn = $(`#folder-${kind}`);
    const path = folders[kind] || "";
    pick(btn, ".folder-name").textContent = baseName(path);
    btn.title = `${path}\nClick to choose another folder`;
  }
}

/** @param {"tracks" | "out"} kind */
async function chooseFolder(kind) {
  if (!state.desktop) return;
  await flushPostSave();
  const res = await state.desktop.choose_folder(kind);
  if (res.error) toast(res.error, "error");
  if (res.changed) location.reload(); // the server now serves the new folder
}

/** @param {string} target an /api/files URL or a path under the output folder */
async function revealPath(target) {
  if (!state.desktop) return;
  const res = await state.desktop.reveal(target);
  if (!res.ok) toast(res.error || "couldn't show the file", "error");
}

async function initDesktop() {
  const bridge = window.pywebview?.api;
  if (!bridge || state.desktop) return;
  state.desktop = bridge;
  document.querySelectorAll(".desktop-only").forEach((el) => el.classList.remove("hidden"));
  document.querySelectorAll(".browser-only").forEach((el) => el.classList.add("hidden"));
  $("#desktop-folders").classList.remove("hidden");
  $("#folder-tracks").addEventListener("click", () => chooseFolder("tracks"));
  $("#folder-out").addEventListener("click", () => chooseFolder("out"));
  $("#empty-choose").addEventListener("click", () => chooseFolder("tracks"));
  $("#empty-new").addEventListener("click", openModal);
  $("#reveal-track").addEventListener("click", () => state.current && revealPath(state.current.id));
  renderFolders(await bridge.folders());
  pollJobs(); // show "Show file" on finished exports
}

function buildPreviewGrid() {
  const grid = $("#preview-grid");
  grid.innerHTML = "";
  for (const [key, aspect] of Object.entries(state.boot.aspects)) {
    const cell = document.createElement("div");
    cell.className = "preview-cell";
    cell.innerHTML =
      `<div class="preview-cell-head"><span>${aspect.label}</span><span class="dim">${key}</span></div>` +
      `<video muted autoplay loop playsinline data-aspect="${key}"></video>`;
    grid.appendChild(cell);
  }
}

async function init() {
  state.boot = await api("/api/boot");
  buildPreviewGrid();
  $("#reset-style").addEventListener("click", resetStyle);
  ["#track-title", "#track-artist", "#track-handle"].forEach((sel) =>
    $(sel).addEventListener("input", scheduleMetadataSave)
  );
  $("#preview").addEventListener("click", preview);
  $("#export").addEventListener("click", exportAll);
  ["#post-title", "#post-description", "#post-tags"].forEach((sel) =>
    $(sel).addEventListener("input", schedulePostSave)
  );
  $("#copy-title").addEventListener("click", () => copyText(state.post?.title || ""));
  $("#copy-caption").addEventListener("click", () => state.post && copyText(caption(state.post)));
  $("#new-project").addEventListener("click", openModal);
  $("#modal-close").addEventListener("click", closeModal);
  $("#create-track").addEventListener("click", createProject);
  /** @type {HTMLInputElement} */
  const addImagesInput = $("#add-images-input");
  $("#add-images").addEventListener("click", () => addImagesInput.click());
  addImagesInput.addEventListener("change", () => {
    addImages(addImagesInput.files);
    addImagesInput.value = "";
  });
  /** @type {HTMLInputElement} */
  const addClipsInput = $("#add-clips-input");
  $("#add-clips").addEventListener("click", () => addClipsInput.click());
  addClipsInput.addEventListener("change", () => {
    addClips(addClipsInput.files);
    addClipsInput.value = "";
  });
  $("#delete-track").addEventListener("click", deleteTrack);
  state.dropFiles = [];
  initDropzone();
  startPolling();
  await loadTrackList();
  const first = state.tracks.find((t) => !t.error);
  if (first) await selectTrack(first.id);
}

window.addEventListener("pywebviewready", () => {
  initDesktop().catch((err) => toast(err.message, "error"));
});
init()
  .then(initDesktop)
  .catch((err) => toast(err.message, "error"));