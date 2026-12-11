// Slide Diction for Google Classroom - background service worker (v3, SINGLE-FILE hybrid)
//
// The multi-download crawl / "import all" flow is GONE. The user picks ONE file in
// Google Classroom and clicks its Download button; this worker then does exactly one
// of two things, decided by whether the Slide Diction desktop app answers via Native Messaging:
//
//   * App OPEN  -> POST /course (creates/finds the course card with name/faculty/photo
//     and returns the driveIds Slide Diction already has, so a file that is already added
//     is never downloaded again: 50 files already in -> only a new 51st downloads),
//     then silently POST the one file to /file (bytes straight into Slide Diction).
//     If the silent upload cannot be used (Drive returns a web page etc.), the file
//     is downloaded by the browser with a Slide Diction name + [cls-id] [clsk-key]
//     [sec-..] tags into Downloads, where Slide Diction watches for it.
//   * App CLOSED -> NO download happens and NO Smart Package is saved anymore:
//     the button just answers "Slide Diction not opened. Open the Slide Diction app first,
//     then click Download again." (Older .zip packages can still be imported in
//     Slide Diction via "Upload PDF here"; the writer below is kept only for that.)
const NATIVE_HOST = "slidediction";
const ALLOWED_EXT = new Set(["pdf", "ppt", "pptx", "pps", "ppsx", "odp"]);
const safeKey = (k) => String(k || "").replace(/[^A-Za-z0-9_-]/g, "_").slice(0, 100); // must match cls_safe_key() in slidediction.py
const cleanStem = (s) => String(s || "").replace(/[<>:"/\\|?*\u0000-\u001f]/g, " ").replace(/^Slide Diction[\s_:\-\u2013\u2014]*/i, "").replace(/\s*\[cls-[^\]]*\]/gi, "").replace(/\s*\[clsk-[^\]]*\]/gi, "").replace(/\s*\[sec-[^\]]*\]/gi, "").replace(/\s*\[topic-[^\]]*\]/gi, "").trim();
const cleanTopic = (s) => String(s || "").replace(/[<>:"/\\|?*\[\]]/g, " ").replace(/\s+/g, " ").trim().slice(0, 60); // teacher's Classwork topic heading, kept through tags

// ---------------------------------------------------------------- Native Messaging bridge
let nativePort = null;
let nativePortConnecting = false;
const pendingNativeRequests = new Map();
let nativeRequestId = 0;

function connectNative() {
  return new Promise((resolve, reject) => {
    if (nativePort) { resolve(); return; }
    if (nativePortConnecting) {
      // Wait for existing connection attempt
      const checkInterval = setInterval(() => {
        if (nativePort) { clearInterval(checkInterval); resolve(); }
      }, 50);
      return;
    }
    nativePortConnecting = true;
    try {
      nativePort = chrome.runtime.connectNative(NATIVE_HOST);
      nativePort.onMessage.addListener((msg) => {
        if (msg.id && pendingNativeRequests.has(msg.id)) {
          const { resolve, reject } = pendingNativeRequests.get(msg.id);
          pendingNativeRequests.delete(msg.id);
          if (msg.response?.ok === false) reject(new Error(msg.response.error));
          else resolve(msg.response);
        }
      });
      nativePort.onDisconnect.addListener(() => {
        nativePort = null;
        nativePortConnecting = false;
        // Reject all pending requests
        for (const [, { reject }] of pendingNativeRequests) {
          reject(new Error("Native messaging disconnected"));
        }
        pendingNativeRequests.clear();
      });
      // Give it a moment to connect
      setTimeout(() => {
        nativePortConnecting = false;
        resolve();
      }, 100);
    } catch (e) {
      nativePortConnecting = false;
      reject(e);
    }
  });
}

async function nativeApp(endpoint, body, method = "GET", timeoutMs = 15000) {
  await connectNative();
  const id = ++nativeRequestId;
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => {
      if (pendingNativeRequests.has(id)) {
        pendingNativeRequests.delete(id);
        reject(new Error("Native messaging timeout"));
      }
    }, timeoutMs);
    pendingNativeRequests.set(id, { resolve: (r) => { clearTimeout(timeout); resolve(r); }, reject: (e) => { clearTimeout(timeout); reject(e); } });
    nativePort.postMessage({
      id,
      endpoint,
      payload: body,
      method
    });
  });
}

function hello() { nativeApp("hello", null, "GET", 3000).catch(() => {}); }
chrome.runtime.onInstalled.addListener(hello);
chrome.runtime.onStartup.addListener(hello);
hello();

// ---------------------------------------------------------------- helpers
function urlFor(item) {
  const auth = item.authuser ? `&authuser=${encodeURIComponent(item.authuser)}` : "";
  const suffix = auth ? `&${auth.slice(1)}` : "";
  // Native Google Docs/Sheets/Slides have no original file: export them to PDF (best for Slide Diction).
  // Everything else is a Drive file and downloads exactly as-is, whatever its type.
  if (item.kind === "slides") return `https://docs.google.com/presentation/d/${item.id}/export/pdf?${auth.slice(1)}`;
  if (item.kind === "doc") return `https://docs.google.com/document/d/${item.id}/export?format=pdf${suffix}`;
  if (item.kind === "sheet") return `https://docs.google.com/spreadsheets/d/${item.id}/export?format=pdf${suffix}`;
  return `https://drive.usercontent.google.com/download?id=${item.id}&export=download&confirm=t${auth}`;
}
const MIME_EXT = {
  "application/pdf": "pdf", "application/msword": "doc",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
  "application/vnd.ms-excel": "xls",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
  "application/vnd.ms-powerpoint": "ppt",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
  "application/zip": "zip", "text/plain": "txt", "text/csv": "csv",
  "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/svg+xml": "svg",
  "video/mp4": "mp4", "video/quicktime": "mov", "audio/mpeg": "mp3", "audio/wav": "wav",
};

const photoCache = new Map();
async function photoToDataUrl(url) {
  if (!url) return "";
  if (photoCache.has(url)) return photoCache.get(url);
  let out = "";
  try {
    const r = await fetch(url, { credentials: "include" });
    if (r.ok) {
      const type = (r.headers.get("content-type") || "image/jpeg").split(";")[0];
      if (type.startsWith("image/")) {
        const buf = new Uint8Array(await r.arrayBuffer());
        if (buf.length && buf.length <= 3e6) {
          let bin = "";
          for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
          out = `data:${type};base64,${btoa(bin)}`;
        }
      }
    }
  } catch (_) { out = ""; }
  photoCache.set(url, out);
  return out;
}

function filenameFrom(res, fallback) {
  const cd = res.headers.get("content-disposition") || "";
  let m = cd.match(/filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/i);
  if (m) { try { return decodeURIComponent(m[1].trim().replace(/^"|"$/g, "")); } catch (_) {} }
  m = cd.match(/filename\s*=\s*"([^"]+)"/i) || cd.match(/filename\s*=\s*([^;]+)/i);
  return m ? m[1].trim() : fallback;
}

// Classify a fetched Drive response. ANY real file is accepted, whatever its type
// (PDF, Word, Excel, image, zip, video, ...). Only an HTML web page (sign-in /
// "can't download" / virus-scan page) is rejected as "html".
function classifyFile(res, item) {
  const type = (res.headers.get("content-type") || "").toLowerCase();
  if (type.includes("text/html")) return "html";
  let name = filenameFrom(res, item.title || "lesson");
  let ext = ((name.match(/\.([A-Za-z0-9]+)$/) || [])[1] || "").toLowerCase();
  if (!ext) {
    const mapped = MIME_EXT[type.split(";")[0].trim()] || (item.kind === "slides" || item.kind === "doc" || item.kind === "sheet" ? "pdf" : "bin");
    name = name.replace(/\.[A-Za-z0-9]+$/, "") + "." + mapped;
    ext = mapped;
  }
  return { name, ext };
}

// ---------------------------------------------------------------- browser downloads (fallback path)
const rejected = new Set(); // download ids cancelled because they were not a presentation/PDF

function waitDone(id, timeoutMs = 300000) {
  return new Promise((resolve) => {
    let finished = false;
    const finish = (s) => {
      if (finished) return;
      finished = true;
      chrome.downloads.onChanged.removeListener(onChanged);
      clearTimeout(timer);
      resolve(s);
    };
    const onChanged = (d) => { if (d.id === id && d.state && d.state.current !== "in_progress") finish(d.state.current); };
    chrome.downloads.onChanged.addListener(onChanged);
    const timer = setTimeout(() => finish("timeout"), timeoutMs);
    chrome.downloads.search({ id }).then((r) => { if (r[0] && r[0].state !== "in_progress") finish(r[0].state); }).catch(() => {});
  });
}

let pendingMeta = null; // backup for onDeterminingFilename when the download URL was rewritten by redirect
async function browserDownload(item, courseKey, section) {
  const url = urlFor(item);
  pendingMeta = { key: safeKey(courseKey), id: item.id, kind: item.kind, section, topic: cleanTopic(item.topic) };
  await chrome.storage.session.set({ ["m:" + url]: pendingMeta });
  let id;
  try { id = await chrome.downloads.download({ url, conflictAction: "uniquify", saveAs: false }); }
  catch (e) { console.warn("Slide Diction: download failed", item, e); pendingMeta = null; return "failed"; }
  const state = await waitDone(id);
  pendingMeta = null;
  chrome.storage.session.remove("m:" + url).catch(() => {});
  if (rejected.has(id)) { rejected.delete(id); chrome.downloads.erase({ id }).catch(() => {}); return "blocked"; }
  return state === "complete" ? "complete" : "failed";
}

chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
  if (item.byExtensionId !== chrome.runtime.id) return;
  (async () => {
    const stored = await chrome.storage.session.get("m:" + item.url);
    let meta = stored["m:" + item.url];
    if (meta) chrome.storage.session.remove("m:" + item.url);
    else if (pendingMeta) meta = pendingMeta; // URL did not match (redirect); downloads run strictly one at a time
    let base = (item.filename || "").split(/[\\/]/).pop() || "lesson.pdf";
    let ext = ((base.match(/\.([A-Za-z0-9]+)$/) || [])[1] || "").toLowerCase();
    const mime = (item.mime || "").toLowerCase();
    if (meta && meta.key) {
      if (mime.includes("text/html")) { // Drive answered with a web page, not the file
        rejected.add(item.id);
        chrome.downloads.cancel(item.id).catch(() => {});
        suggest({ filename: "_Slide Diction_skipped.tmp", conflictAction: "uniquify" });
        return;
      }
      if (!ext) { // ANY file type is kept as-is; only a missing extension is guessed from the mime type
        ext = MIME_EXT[mime.split(";")[0].trim()] || ((meta.kind === "slides" || meta.kind === "doc" || meta.kind === "sheet") ? "pdf" : "bin");
        base = base.replace(/\.[A-Za-z0-9]*$/, "") + "." + ext;
      }
      const stem = cleanStem(base.replace(/\.[A-Za-z0-9]+$/, "")) || "Lesson";
      const section = meta.section === "stream" ? "stream" : "classwork";
      const topicTag = meta.topic ? ` [topic-${meta.topic}]` : "";
      // Downloads root, no subfolder: Slide Diction name + tags let Slide Diction target this file.
      suggest({ filename: `Slide Diction - ${stem} [cls-${meta.id}] [clsk-${meta.key}] [sec-${section}]${topicTag}.${ext}`, conflictAction: "uniquify" });
      return;
    }
    const name = /^Slide Diction/i.test(base) ? base : `Slide Diction - ${base}`;
    suggest({ filename: name, conflictAction: "uniquify" });
  })().catch(() => suggest({ filename: `Slide Diction - ${item.filename || "lesson.pdf"}`, conflictAction: "uniquify" }));
  return true; // we call suggest() asynchronously
});

// ---------------------------------------------------------------- silent upload (app-open path)
async function fetchAndUpload(item, courseKey, section) {
  const res = await fetch(urlFor(item), { credentials: "include" });
  if (!res.ok) return "failed";
  const cls = classifyFile(res, item);
  if (cls === "html") return "fallback";
  if (cls === "blocked") return "blocked";
  const blob = await res.blob();
  if (!blob.size) return "failed";
  const topic = cleanTopic(item.topic);
  const q = `key=${encodeURIComponent(safeKey(courseKey))}&id=${encodeURIComponent(item.id)}&section=${section}&name=${encodeURIComponent(cls.name)}${topic ? `&topic=${encodeURIComponent(topic)}` : ""}`;
  const up = await fetch(`http://127.0.0.1:47831/file?${q}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: blob });
  const j = await up.json().catch(() => null);
  return j && j.ok ? "complete" : "failed";
}

// ---------------------------------------------------------------- Smart Package zip (no longer created by downloads; kept for import compatibility)
// Minimal store-only ZIP writer (no compression): enough for one lesson file + JSON + photo.
const CRC_TABLE = (() => {
  const t = [];
  for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; }
  return t;
})();
function crc32(bytes) {
  let c = 0xFFFFFFFF;
  for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xFF] ^ (c >>> 8);
  return (c ^ 0xFFFFFFFF) >>> 0;
}
function buildZip(entries) {
  const enc = new TextEncoder();
  const chunks = [], central = [];
  let offset = 0;
  const dosDate = ((2024 - 1980) << 9) | (1 << 5) | 1;
  const push = (arr, u8) => { arr.push(u8); };
  for (const { name, bytes } of entries) {
    const nameBytes = enc.encode(name);
    const crc = crc32(bytes);
    const lh = new DataView(new ArrayBuffer(30));
    lh.setUint32(0, 0x04034b50, true); lh.setUint16(4, 20, true); lh.setUint16(6, 0x0800, true);
    lh.setUint16(8, 0, true); lh.setUint16(10, 0, true); lh.setUint16(12, dosDate, true);
    lh.setUint32(14, crc, true); lh.setUint32(18, bytes.length, true); lh.setUint32(22, bytes.length, true);
    lh.setUint16(26, nameBytes.length, true); lh.setUint16(28, 0, true);
    push(chunks, new Uint8Array(lh.buffer)); push(chunks, nameBytes); push(chunks, bytes);
    const ch = new DataView(new ArrayBuffer(46));
    ch.setUint32(0, 0x02014b50, true); ch.setUint16(4, 20, true); ch.setUint16(6, 20, true);
    ch.setUint16(8, 0x0800, true); ch.setUint16(10, 0, true); ch.setUint16(12, 0, true); ch.setUint16(14, dosDate, true);
    ch.setUint32(16, crc, true); ch.setUint32(20, bytes.length, true); ch.setUint32(24, bytes.length, true);
    ch.setUint16(28, nameBytes.length, true); ch.setUint32(42, offset, true);
    push(central, new Uint8Array(ch.buffer)); push(central, nameBytes);
    offset += 30 + nameBytes.length + bytes.length;
  }
  const cdSize = central.reduce((s, b) => s + b.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, entries.length, true); end.setUint16(10, entries.length, true);
  end.setUint32(12, cdSize, true); end.setUint32(16, offset, true);
  const all = new Uint8Array(offset + cdSize + 22);
  let p = 0;
  for (const b of chunks.concat(central, [new Uint8Array(end.buffer)])) { all.set(b, p); p += b.length; }
  return new Blob([all], { type: "application/zip" });
}

async function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  try {
    const id = await chrome.downloads.download({ url, filename, saveAs: false, conflictAction: "uniquify" });
    return (await waitDone(id)) === "complete";
  } finally {
    setTimeout(() => { try { URL.revokeObjectURL(url); } catch (_) {} }, 5000);
  }
}

async function smartPackageDownload(item, course, section) {
  const res = await fetch(urlFor(item), { credentials: "include" });
  if (!res.ok) throw new Error("HTTP " + res.status);
  const cls = classifyFile(res, item);
  if (cls === "html") throw new Error("Drive returned a web page instead of the file (the teacher may have disabled downloading).");
  if (cls === "blocked") throw new Error("blocked");
  const bytes = new Uint8Array(await res.arrayBuffer());
  if (!bytes.length) throw new Error("empty file");
  if (bytes.length > 400 * 1024 * 1024) throw new Error("file too large for a Smart Package");
  const key = safeKey(course.key);
  const stem = cleanStem(cls.name.replace(/\.[A-Za-z0-9]+$/, "")) || "Lesson";
  const topic = cleanTopic(item.topic);
  const innerName = `${stem} [cls-${item.id}] [clsk-${key}] [sec-${section}]${topic ? ` [topic-${topic}]` : ""}.${cls.ext}`;
  const info = {
    app: "Slide Diction", version: 3, kind: "smart-package",
    courseKey: course.key || key, name: course.name || "Classroom course",
    sectionName: course.sectionName || course.section || "", faculty: course.faculty || "",
    driveId: item.id, fileName: innerName, section, topic, downloadedAt: new Date().toISOString(),
  };
  const entries = [
    { name: "class-info.json", bytes: new TextEncoder().encode(JSON.stringify(info, null, 1)) },
    { name: innerName, bytes },
  ];
  if (course.photo) {
    try {
      const pr = await fetch(course.photo, { credentials: "include" });
      const ptype = (pr.headers.get("content-type") || "").split(";")[0];
      if (pr.ok && ptype.startsWith("image/")) {
        const pbytes = new Uint8Array(await pr.arrayBuffer());
        if (pbytes.length && pbytes.length <= 3e6) {
          const pext = ptype.includes("png") ? "png" : ptype.includes("webp") ? "webp" : "jpg";
          entries.push({ name: `faculty-image.${pext}`, bytes: pbytes });
        }
      }
    } catch (_) {}
  }
  return downloadBlob(buildZip(entries), `${stem} [cls-${item.id}] [clsk-${key}] [sec-${section}].zip`);
}

// ---------------------------------------------------------------- one-file / one-topic downloads (hybrid decision)
async function registerCourseBg(course, key) {
  const photoDataUrl = await photoToDataUrl(course.photo || "");
  return nativeApp("course", {
    key, name: course.name || "Classroom course", section: course.sectionName || course.section || "",
    faculty: course.faculty || "", url: course.url || "", photoDataUrl,
  }, "POST", 50000);
}
const BLOCKED_MSG = "Drive returned a web page instead of the file (the teacher may have disabled downloading).";
const NOT_OPENED_MSG = "Slide Diction not opened. Open the Slide Diction app first, then click Download again.";
const NOT_READY_MSG = "Slide Diction is not ready yet. Finish opening Slide Diction (welcome screens), then try again.";
async function downloadOnlineRegistered(item, course, key, section) {
  // Course already registered by the caller. Silent upload first, then a tagged
  // browser download into Downloads (Slide Diction imports it from there) - for this one file.
  let silent = "failed";
  try { silent = await fetchAndUpload(item, key, section); } catch (_) { silent = "failed"; }
  if (silent === "complete") return { ok: 1 };
  if (silent === "blocked") return { ok: 0, blocked: true };
  const browsed = await browserDownload(item, key, section);
  if (browsed === "complete") return { ok: 1 };
  if (browsed === "blocked") return { ok: 0, blocked: true };
  return { ok: 0 };
}
async function downloadSingle(msg) {
  const item = msg.item || {};
  const course = msg.course || {};
  const section = msg.section === "stream" ? "stream" : "classwork";
  const key = course.key || msg.courseKey || "";
  const force = !!msg.force; // allow download even when Slide Diction is closed
  if (!item.id || !key) return { ok: 0, error: "Missing file or course. Reload the Classroom page and try again." };

  const state = await nativeApp("state", null, "GET", 3000);
  if (!state || !state.ok) {
    if (!force) return { ok: 0, error: NOT_OPENED_MSG };
    // Force download: skip Slide Diction registration, just do tagged browser download
    const browsed = await browserDownload(item, key, section);
    if (browsed === "complete") return { ok: 1, forced: true };
    if (browsed === "blocked") return { ok: 0, error: BLOCKED_MSG };
    return { ok: 0, error: "Download failed. Check your connection, then try this one file again." };
  }
  // AUTO-ADD: registering the course happens here, on the Download click itself
  const reg = await registerCourseBg(course, key);
  if (!reg || !reg.ok) return { ok: 0, error: NOT_READY_MSG };
  if ((reg.known || []).includes(item.id)) return { ok: 0, duplicate: true };
  const res = await downloadOnlineRegistered(item, course, key, section);
  if (res.ok) return res;
  if (res.blocked) return { ok: 0, error: BLOCKED_MSG };
  return { ok: 0, error: "Download failed. Check your connection, then try this one file again." };
}

// "Download all in this topic": the user explicitly picks ONE topic heading; its files are
// then downloaded strictly one after another through the same queue as single downloads.
async function downloadTopic(msg, tabId) {
  const items = (msg.items || []).filter((i) => i && i.id);
  const course = msg.course || {};
  const key = course.key || msg.courseKey || "";
  const section = "classwork";
  if (!items.length || !key) return { ok: 0, error: "No files found under this topic. Reload the page and try again." };
  const notify = (done, total, name) => {
    if (tabId != null) chrome.tabs.sendMessage(tabId, { type: "topicProgress", topic: msg.topic || "", done, total, name: name || "" }).catch(() => {});
  };
  const state = await nativeApp("state", null, "GET", 3000);
  if (!state || !state.ok) return { ok: 0, error: NOT_OPENED_MSG };
  const reg = await registerCourseBg(course, key); // auto-creates this course card, once for the whole topic
  if (!reg || !reg.ok) return { ok: 0, error: NOT_READY_MSG };
  const known = new Set(reg.known || []);
  let ok = 0, skipped = 0, failed = 0;
  for (let i = 0; i < items.length; i++) {
    notify(i, items.length, items[i].title || "");
    const item = items[i];
    if (known.has(item.id)) { skipped++; continue; }
    const res = await downloadOnlineRegistered(item, course, key, section);
    if (res.ok) { ok++; known.add(item.id); }
    else { failed++; }
  }
  notify(items.length, items.length, "");
  return { ok: 1, total: items.length, done: ok, skipped, failed };
}

// Strictly one download at a time, even in a topic batch (user downloads by choice, one click at a time).
let singleChain = Promise.resolve();
function enqueueSingle(msg, sendResponse) {
  const run = singleChain.then(() => downloadSingle(msg));
  singleChain = run.catch(() => {});
  run.then((res) => sendResponse(res)).catch((e) => sendResponse({ ok: 0, error: String((e && e.message) || e) }));
}
function enqueueTopic(msg, sender, sendResponse) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  const run = singleChain.then(() => downloadTopic(msg, tabId));
  singleChain = run.catch(() => {});
  run.then((res) => sendResponse(res)).catch((e) => sendResponse({ ok: 0, error: String((e && e.message) || e) }));
}

// ---------------------------------------------------------------- messages from content.js / popup
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return;
  if (msg.type === "hello") { hello(); return; }
  if (msg.type === "status") {
    nativeApp("state", null, "GET", 3000).then((s) => sendResponse({ app: !!(s && s.ok), version: (s && s.version) || 0 })).catch(() => sendResponse({ app: false, version: 0 }));
    return true;
  }
  if (msg.type === "lookup") {
    // Home-card pill: is this course already a card in Slide Diction, and is the app open?
    nativeApp("lookup?key=" + encodeURIComponent(msg.key || ""), null, "GET", 3000)
      .then((r) => sendResponse({ app: !!(r && r.ok), found: !!(r && r.found), courseId: (r && r.courseId) || "" }))
      .catch(() => sendResponse({ app: false, found: false, courseId: "" }));
    return true;
  }
  if (msg.type === "known") {
    // app flag matters: content must only show ticks when PTTBuddy actually answered and
    // verified the files still exist (app closed / reinstalled => no ticks).
    nativeApp("known?key=" + encodeURIComponent(msg.key || ""), null, "GET", 8000)
      .then((r) => sendResponse({ known: (r && r.known) || [], app: !!(r && r.ok) }))
      .catch(() => sendResponse({ known: [], app: false }));
    return true;
  }
  if (msg.type === "registerCourse" && msg.course && msg.course.key) {
    (async () => {
      const c = msg.course;
      const photoDataUrl = await photoToDataUrl(c.photo || "");
      const reg = await nativeApp("course", {
        key: c.key, name: c.name || "Classroom course", section: c.sectionName || c.section || "",
        faculty: c.faculty || "", url: c.url || "", photoDataUrl,
      }, "POST", 50000);
      sendResponse(reg && reg.ok
        ? { ok: 1, courseId: reg.courseId, created: !!reg.created, known: reg.known || [] }
        : { ok: 0, error: (reg && reg.error) || "Slide Diction is not running. Open Slide Diction first, then click this button again." });
    })();
    return true;
  }
  if (msg.type === "downloadSingle") {
    enqueueSingle(msg, sendResponse);
    return true;
  }
  if (msg.type === "downloadTopic") {
    enqueueTopic(msg, sender, sendResponse);
    return true;
  }
  if (msg.type === "openTabs" && msg.urls && Array.isArray(msg.urls)) {
    msg.urls.forEach((url) => chrome.tabs.create({ url, active: false }));
    sendResponse({ ok: true });
    return true;
  }
});


