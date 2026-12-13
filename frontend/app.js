/* Audio Noise Cleaner -- frontend logic.
 *
 * Uploads use File.slice(): the browser reads each 8 MiB chunk lazily from
 * disk, so memory stays flat no matter how large the file is.
 * Progress arrives over Server-Sent Events with a polling fallback.
 */
"use strict";

const CHUNK_SIZE = 8 * 1024 * 1024;
const MAX_CHUNK_RETRIES = 5;

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let selectedFile = null;
let presets = [];
let busy = false;

function fmtBytes(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "\u2013";
  let v = Number(n);
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

function fmtDb(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return null;
  return `${Number(n).toFixed(1)} dB`;
}

function noiseChange(drop) {
  if (!Number.isFinite(drop)) return "\u2013";
  if (drop === 0) return "no change";
  return `${drop > 0 ? "\u2193" : "\u2191"} ${fmtDb(Math.abs(drop))}`;
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body && body.detail) detail = JSON.stringify(body.detail);
    } catch { /* non-JSON error body */ }
    throw new Error(detail);
  }
  return res.json();
}

/* ----------------------------------------------------------- presets -- */

async function loadPresets() {
  const data = await api("/api/presets");
  presets = data.presets;

  const presetSelect = $("preset");
  presetSelect.innerHTML = "";
  for (const p of presets) {
    const opt = document.createElement("option");
    opt.value = p.name;
    opt.textContent = p.label;
    presetSelect.appendChild(opt);
  }
  presetSelect.value = "standard";
  updatePresetDesc();

  const formatSelect = $("format");
  formatSelect.innerHTML = "";
  for (const f of data.formats) {
    const opt = document.createElement("option");
    opt.value = f.name;
    opt.textContent = f.label;
    formatSelect.appendChild(opt);
  }
  formatSelect.value = "flac";
}

function updatePresetDesc() {
  const p = presets.find((x) => x.name === $("preset").value);
  $("preset-desc").textContent = p ? p.description : "";
}

/* ------------------------------------------------------------ upload -- */

async function uploadFile(file, onPct) {
  const created = await api("/api/uploads", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filename: file.name, size: file.size }),
  });
  const uploadId = created.upload_id;

  let offset = 0;
  while (offset < file.size) {
    const chunk = file.slice(offset, offset + CHUNK_SIZE); // lazy disk read
    let advanced = false;
    for (let attempt = 1; attempt <= MAX_CHUNK_RETRIES; attempt += 1) {
      try {
        const res = await fetch(`/api/uploads/${uploadId}?offset=${offset}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/octet-stream" },
          body: chunk,
        });
        if (res.status === 409) {
          // Server disagrees about the offset -- re-sync and resume from there.
          const status = await api(`/api/uploads/${uploadId}`);
          offset = status.offset;
          advanced = true;
          break;
        }
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        offset = (await res.json()).offset;
        advanced = true;
        break;
      } catch (err) {
        if (attempt === MAX_CHUNK_RETRIES) throw err;
        await sleep(1000 * attempt); // retry just this chunk, not the file
      }
    }
    if (!advanced) throw new Error("Upload stalled");
    onPct((offset / file.size) * 100);
  }
  return uploadId;
}

/* ------------------------------------------------------- job status -- */

const STAGE_LABELS = {
  queued: "\u23F3 Waiting for the worker\u2026 (is the worker process running?)",
  starting: "\u{1F527} Starting\u2026",
  probing: "\u{1F50E} Probing input (streams, duration)\u2026",
  analyzing: "\u{1F4CA} Measuring input noise floor\u2026",
  cleaning: "\u{1F3A7} Cleaning audio\u2026 (video is stream-copied)",
  verifying: "\u{1F9EA} Verifying the video is untouched\u2026",
  measuring: "\u{1F4CA} Measuring result\u2026",
};

function doneSummary(job) {
  const parts = [`Done! ${fmtBytes(job.input_size)} \u2192 ${fmtBytes(job.output_size)}`];
  const before = fmtDb(job.noise_before);
  const after = fmtDb(job.noise_after);
  if (before && after && job.noise_reduction_db !== null && job.noise_reduction_db !== undefined) {
    parts.push(
      `estimated noise floor ${before} \u2192 ${after} (${noiseChange(job.noise_reduction_db)})`
    );
  }
  if (job.verified === 1) {
    parts.push("\u2705 video verified untouched");
  } else if (job.verified === 0) {
    parts.push("\u26A0\uFE0F video hash mismatch (video was still stream-copied, not re-encoded)");
  }
  return parts.join(" \u2014 ");
}

function renderJob(job) {
  const pct = Math.max(0, Math.min(100, Number(job.progress) || 0));
  const box = $("status-box");
  const text = $("status-text");

  if (job.status === "done") {
    $("bar-fill").style.width = "100%";
    box.className = "status done";
    text.textContent = doneSummary(job);
    const dl = $("download");
    dl.href = `/api/jobs/${job.id}/download`;
    dl.hidden = false;
  } else if (job.status === "error") {
    box.className = "status error";
    text.textContent = `Job failed: ${job.error}`;
  } else {
    $("bar-fill").style.width = `${pct}%`;
    box.className = "status";
    const label = STAGE_LABELS[job.stage] || job.stage;
    text.textContent =
      job.stage === "cleaning" ? `${label} ${pct.toFixed(0)}%` : label;
  }
  return job.status === "done" || job.status === "error";
}

function watchJob(jobId) {
  return new Promise((resolve) => {
    const es = new EventSource(`/api/jobs/${jobId}/events`);
    es.onmessage = (e) => {
      if (renderJob(JSON.parse(e.data))) {
        es.close();
        resolve();
      }
    };
    es.onerror = async () => {
      // SSE dropped (proxy timeout, server restart) -- fall back to polling.
      es.close();
      for (;;) {
        try {
          if (renderJob(await api(`/api/jobs/${jobId}`))) return resolve();
        } catch { /* backend momentarily unreachable; keep polling */ }
        await sleep(2000);
      }
    };
  });
}

/* ----------------------------------------------------------- history -- */

async function refreshJobs() {
  let jobs;
  try {
    jobs = await api("/api/jobs");
  } catch {
    return; // backend not reachable right now
  }
  const table = $("jobs");
  const tbody = $("jobs-body");
  const empty = $("jobs-empty");
  table.hidden = jobs.length === 0;
  empty.hidden = jobs.length !== 0;
  tbody.innerHTML = "";
  for (const j of jobs) {
    const tr = document.createElement("tr");
    const video =
      j.verified === 1 ? "\u2705 untouched" : j.verified === 0 ? "\u26A0\uFE0F" : "\u2013";
    const noiseDrop = noiseChange(j.noise_reduction_db);
    const cells = [
      j.original_filename,
      j.profile,
      j.status,
      `${Math.round(Number(j.progress) || 0)}%`,
      fmtBytes(j.input_size),
      fmtBytes(j.output_size),
      noiseDrop,
      video,
    ];
    for (const value of cells) {
      const td = document.createElement("td");
      td.textContent = String(value);
      td.title = String(value);
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
}

/* -------------------------------------------------------------- flow -- */

async function start() {
  if (!selectedFile || busy) return;
  busy = true;
  $("start").disabled = true;
  $("status-section").hidden = false;
  $("download").hidden = true;
  $("status-box").className = "status";
  $("bar-fill").style.width = "0%";

  try {
    $("status-text").textContent = "Uploading\u2026 0%";
    const uploadId = await uploadFile(selectedFile, (pct) => {
      $("bar-fill").style.width = `${pct}%`;
      $("status-text").textContent = `Uploading\u2026 ${pct.toFixed(0)}%`;
    });

    const job = await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        upload_id: uploadId,
        preset: $("preset").value,
        audio_format: $("format").value,
        verify: $("verify").checked,
      }),
    });
    $("bar-fill").style.width = "0%";
    await watchJob(job.id);
  } catch (err) {
    $("status-box").className = "status error";
    $("status-text").textContent = `Failed: ${err.message}`;
  } finally {
    busy = false;
    $("start").disabled = !selectedFile;
    refreshJobs();
  }
}

function setFile(file) {
  if (!file) return;
  selectedFile = file;
  $("file-info").textContent = `${file.name} \u2014 ${fmtBytes(file.size)}`;
  $("start").disabled = busy;
}

function init() {
  $("browse").addEventListener("click", () => $("file-input").click());
  $("file-input").addEventListener("change", (e) => setFile(e.target.files[0]));
  $("preset").addEventListener("change", updatePresetDesc);
  $("start").addEventListener("click", start);

  const dz = $("dropzone");
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragging");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragging"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragging");
    setFile(e.dataTransfer.files[0]);
  });

  loadPresets().catch((err) => {
    $("preset-desc").textContent = `Could not load presets: ${err.message}`;
  });
  refreshJobs();
  setInterval(refreshJobs, 10_000);
}

init();
