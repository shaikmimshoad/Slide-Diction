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
//   * App CLOSED -> the file is STILL downloaded, as a tagged browser download
//     into the user's Downloads folder (the one place both the extension and
//     the app independently know — no install-location guessing on either
//     side). The course name/faculty ride along URL-encoded in filename tags
//     ([course-..] [fac-..]), so when the user next opens Slide Diction it
//     creates the course card itself and routes the waiting file in.
//     (Older .zip Smart Packages can still be imported via "Upload PDF here";
//     the writer below is kept only for that.)
const NATIVE_HOST = "slidediction";
const safeKey = (k) => String(k || "").replace(/[^A-Za-z0-9_-]/g, "_").slice(0, 100); // must match cls_safe_key() in slidediction.py
const cleanStem = (s) => String(s || "").replace(/[<>:"/\\|?*\u0000-\u001f]/g, " ").replace(/^Slide Diction[\s_:\-\u2013\u2014]*/i, "").replace(/\s*\[cls-[^\]]*\]/gi, "").replace(/\s*\[clsk-[^\]]*\]/gi, "").replace(/\s*\[sec-[^\]]*\]/gi, "").replace(/\s*\[topic-[^\]]*\]/gi, "").replace(/\s*\[course-[^\]]*\]/gi, "").replace(/\s*\[fac-[^\]]*\]/gi, "").trim();
// Sanitize a course name/faculty for a filename tag: keep it as readable
// Unicode (Bengali names stay intact — percent-encoding would triple their
// length and truncate them), just remove tag-breaking characters. The app
// reads it back with unquote(), which leaves plain Unicode unchanged.
const encTag = (s) => String(s || "").trim().replace(/[\[\]\r\n<>:"/\\|?*]/g, " ").replace(/\s+/g, " ").slice(0, 80).replace(/[\uD800-\uDBFF]$/, "");
const cleanTopic = (s) => String(s || "").replace(/[<>:"/\\|?*\[\]]/g, " ").replace(/\s+/g, " ").trim().slice(0, 60); // teacher's Classwork topic heading, kept through tags
const cleanFacultyName = (s) => { const v = String(s || "").replace(/\s+/g, " ").trim(); return (!v || /^(?:loading(?:\.{3}|…)?|fetching(?:\.{3}|…)?|google(?:\s+classroom)?|classroom|\.{2,}|—|-)$/i.test(v)) ? "" : v; };

// ---------------------------------------------------------------- Native Messaging bridge (Named Pipe / AF_UNIX IPC)
let nativePort = null;
let nativeConnectPromise = null;
const pendingNativeRequests = new Map();
let nativeRequestId = 0;

function disconnectNative() {
  if (nativePort) {
    try { nativePort.disconnect(); } catch (_) {}
    nativePort = null;
  }
  nativeConnectPromise = null;
  for (const [, entry] of pendingNativeRequests) {
    const dErr = new Error("Native messaging reset");
    dErr.sdRefused = true;
    entry.reject(dErr);
  }
  pendingNativeRequests.clear();
}

function connectNative() {
  if (nativePort) return Promise.resolve();
  if (nativeConnectPromise) return nativeConnectPromise;
  nativeConnectPromise = new Promise((resolve, reject) => {
    let settled = false;
    try {
      const port = chrome.runtime.connectNative(NATIVE_HOST);
      nativePort = port;
      port.onMessage.addListener((msg) => {
        if (msg && msg.id && pendingNativeRequests.has(msg.id)) {
          const entry = pendingNativeRequests.get(msg.id);
          pendingNativeRequests.delete(msg.id);
          if (msg.response && msg.response.ok === false) {
            const err = new Error(msg.response.error || "Request failed");
            err.sdRefused = !!msg.response.closed;
            if (msg.response.status) err.status = msg.response.status;
            err.response = msg.response;
            entry.reject(err);
          } else {
            entry.resolve(msg.response);
          }
        }
      });
      port.onDisconnect.addListener(() => {
        if (nativePort === port) nativePort = null;
        nativeConnectPromise = null;
        const lastMsg = (chrome.runtime.lastError && chrome.runtime.lastError.message) || "";
        const hostMissing = /not found|forbidden|exited/i.test(lastMsg);
        for (const [, entry] of pendingNativeRequests) {
          const dErr = new Error(lastMsg || "Native messaging disconnected");
          dErr.sdRefused = true;
          dErr.sdHostMissing = hostMissing;
          entry.reject(dErr);
        }
        pendingNativeRequests.clear();
        if (!settled) {
          settled = true;
          const dErr = new Error(lastMsg || "Native messaging disconnected");
          dErr.sdRefused = true;
          dErr.sdHostMissing = hostMissing;
          reject(dErr);
        }
      });
      settled = true;
      resolve();
    } catch (e) {
      nativeConnectPromise = null;
      if (e) e.sdRefused = true;
      reject(e);
    }
  });
  nativeConnectPromise.catch(() => { nativeConnectPromise = null; });
  return nativeConnectPromise;
}

async function nativeApp(endpoint, body, method = "GET", timeoutMs = 15000) {
  await connectNative();
  const id = ++nativeRequestId;
  return await new Promise((resolve, reject) => {
    if (!nativePort) {
      const err = new Error("Native messaging unavailable");
      err.sdRefused = true;
      reject(err);
      return;
    }
    const timeout = setTimeout(() => {
      if (pendingNativeRequests.has(id)) {
        pendingNativeRequests.delete(id);
        reject(new Error("Native messaging timeout"));
      }
    }, timeoutMs);
    pendingNativeRequests.set(id, {
      resolve: (r) => { clearTimeout(timeout); resolve(r); },
      reject: (e) => { clearTimeout(timeout); reject(e); },
    });
    try {
      nativePort.postMessage({
        id,
        endpoint,
        payload: body || null,
        method,
      });
    } catch (e) {
      pendingNativeRequests.delete(id);
      clearTimeout(timeout);
      if (e) e.sdRefused = true;
      reject(e);
    }
  });
}
// Tell the app the browser's REAL default download folder (learned from a
// completed download's absolute path), so it scans the right place even if
// the user moved that folder away from ~/Downloads. The app's /hello (POST)
// accepts and remembers it.
async function reportBrowserDir() {
  try {
    if (!(await hasConsent())) return;
    const r = await chrome.storage.local.get("sdBrowserDir");
    const dir = r && r.sdBrowserDir;
    if (dir) await nativeApp("hello", { browserDownloadsDir: dir }, "POST", 3000);
    else await nativeApp("hello", null, "GET", 3000);
  } catch (_) {}
}
function hello() { reportBrowserDir().catch(() => {}); }
chrome.runtime.onInstalled.addListener(hello);
chrome.runtime.onStartup.addListener(hello);
hello();

// ---------------------------------------------------------------- pairing (first-run connect)
// When Slide Diction answers, learn WHERE it is installed and WHERE its inbox
// is, and remember both locally (chrome.storage.local "sdPairing"). Every
// later successful status check refreshes the stored location, so if the app
// is moved/reinstalled the extension relearns it the next time it opens.
// Connecting is mandatory: nothing (downloads, course queueing) happens
// until Slide Diction has answered once and been paired. The explicit
// "Check now"/Connect action retries for up to ~25s because the desktop app
// takes several seconds to start listening after being opened — a single
// attempt used to fail twice and only succeed on the third click.
const CONNECT_MSG = "Connect Slide Diction first: open the Slide Diction app, then click “Check now” in the box on this Classroom page (that button is in your browser, not in the app) — or “Connect Slide Diction” in the extension popup — then try again.";
async function pairNow(maxWaitMs = 25000, fresh = false) {
  if (fresh) disconnectNative();
  const deadline = Date.now() + Math.max(0, maxWaitMs || 0);
  let lastErr = null;
  for (;;) {
    try {
      const s = await nativeApp("state", null, "GET", 4000);
      if (s && s.ok) {
        const pairing = {
          installPath: s.installPath || "", exePath: s.exePath || "", inboxPath: s.inbox || "",
          version: s.version || 0, pairedAt: Date.now(),
        };
        sdPairedMem = true;
        await chrome.storage.local.set({ sdPairing: pairing });
        const bRes = await chrome.storage.local.get("sdBrowserDir").catch(() => ({}));
        reportBrowserDir().catch(() => {}); // teach the app our real download folder too
        flushPendingCourses(); // app is up: register courses queued while it was closed (fire-and-forget)
        return { ok: true, pairing, browserDir: (bRes && bRes.sdBrowserDir) || "" };
      }
    } catch (e) { lastErr = e; }
    if (Date.now() >= deadline) break;
    await new Promise((r) => setTimeout(r, 1000));
  }
  return {
    ok: false,
    closed: !!(lastErr && lastErr.sdRefused),
    hostMissing: !!(lastErr && lastErr.sdHostMissing),
    error: (lastErr && lastErr.message) || "",
  };
}

async function restartExtensionState() {
  sdPairedMem = false;
  regCourseCache.clear();
  photoCache.clear();
  disconnectNative();
  try {
    await nativeApp("hello", { resetLocation: true }, "POST", 1800);
  } catch (_) {}
  disconnectNative();
  try {
    await chrome.storage.local.remove([
      "sdPairing",
      "sdBrowserDir",
      "sdPendingCourses",
      "sdDownloadedIds",
      "courseCache",
    ]);
    await chrome.storage.local.set({ sdRestartNonce: Date.now() });
  } catch (_) {}
  return { ok: true };
}
// True if this extension has ever paired. If not, ONE quick attempt: when
// the app is open that pairing succeeds and the action proceeds; when the
// app is closed it fails fast (connection refused) and the caller blocks
// the action with CONNECT_MSG. Already-paired users are never delayed.
let sdPairedMem = false;
async function ensurePairedForDownload() {
  if (sdPairedMem) return true;
  try {
    const r = await chrome.storage.local.get("sdPairing");
    const p = r && r.sdPairing;
    if (p && (p.installPath || p.inboxPath)) { sdPairedMem = true; return true; }
  } catch (_) {}
  const paired = await pairNow(0);
  if (paired && paired.ok) { sdPairedMem = true; return true; }
  return false;
}
async function rememberPairing(s, prev) {
  try {
    if (!s || !s.ok || (!s.installPath && !s.inbox)) return;
    const cur = prev || {};
    if (cur.installPath === (s.installPath || "") && cur.inboxPath === (s.inbox || "") && cur.exePath === (s.exePath || "")) return;
    await chrome.storage.local.set({
      sdPairing: {
        installPath: s.installPath || "", exePath: s.exePath || "", inboxPath: s.inbox || "",
        version: s.version || 0, pairedAt: cur.pairedAt || Date.now(),
      },
    });
  } catch (_) {}
}
// Learn the browser's default download dir from a finished download and
// hand it to Slide Diction (/hello), so queued files are found wherever
// the user configured downloads to go.
async function learnBrowserDir(id) {
  try {
    const items = await chrome.downloads.search({ id });
    const fn = items && items[0] && items[0].filename;
    if (!fn) return;
    const dir = fn.replace(/[\\/][^\\/]*$/, "");
    if (!dir || dir === fn) return;
    const prev = (await chrome.storage.local.get("sdBrowserDir")).sdBrowserDir;
    if (prev === dir) return;
    await chrome.storage.local.set({ sdBrowserDir: dir });
    reportBrowserDir().catch(() => {});
  } catch (_) {}
}

// Relative subfolder (inside the browser's download dir) that lands queued
// files in the folder Slide Diction paired with. chrome.downloads can only
// use a filename relative to the browser's default download dir, so:
//   inbox == browser dir          -> "" (downloads root IS the paired folder)
//   inbox under browser dir       -> that relative subpath + "/"
//   inbox elsewhere / unknown dir -> "Slide Diction Inbox/" under the browser
//                                    dir (the app scans that subfolder too)
// Unknown browser dir -> "" (browser root); the app learns the real dir from
// the finished download and scans it, so the file is still found.
async function queueFolderPrefix() {
  try {
    const r = await chrome.storage.local.get(["sdPairing", "sdBrowserDir"]);
    const norm = (p) => String(p || "").replace(/\\/g, "/").replace(/\/+$/, "");
    const inbox = norm(r.sdPairing && r.sdPairing.inboxPath);
    const browser = norm(r.sdBrowserDir);
    if (!inbox || !browser) return "";
    const il = inbox.toLowerCase(), bl = browser.toLowerCase();
    if (il === bl) return "";
    if (il.startsWith(bl + "/")) {
      const rel = inbox.slice(browser.length + 1);
      if (!rel || rel.split("/").some((s) => !s || s === "." || s === "..")) return "Slide Diction Inbox/";
      return rel + "/";
    }
    return "Slide Diction Inbox/";
  } catch (_) { return ""; }
}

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
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 1200);
  try {
    const r = await fetch(url, { credentials: "include", signal: ctl.signal });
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
  } catch (_) { out = ""; } finally { clearTimeout(t); }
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

function waitDone(id, timeoutMs = 1800000) {
  return new Promise((resolve) => {
    let finished = false;
    let errReason = "";
    const finish = (s, err) => {
      if (finished) return;
      finished = true;
      chrome.downloads.onChanged.removeListener(onChanged);
      clearTimeout(timer);
      resolve({ state: s, error: err || errReason || "" });
    };
    const onChanged = (d) => {
      if (d.id !== id) return;
      if (d.error && d.error.current) errReason = d.error.current;
      if (d.state && d.state.current !== "in_progress") finish(d.state.current, d.error && d.error.current);
    };
    chrome.downloads.onChanged.addListener(onChanged);
    const timer = setTimeout(() => finish("timeout", "timeout"), timeoutMs);
    chrome.downloads.search({ id }).then((r) => { if (r[0] && r[0].state !== "in_progress") finish(r[0].state, r[0].error || ""); }).catch(() => {});
  });
}

// Remember (extension-locally) that this Drive file was downloaded through
// the extension, so Classroom can keep showing a tick for it even while the
// file is only queued in Downloads / not yet imported — the app-side known
// list only covers imported lessons, and loses the tick on every refresh
// until import finishes (or forever while the app is closed).
async function markDownloadedLocally(fileId) {
  const id = String(fileId || "");
  if (!id) return;
  try {
    const r = await chrome.storage.local.get("sdDownloadedIds");
    const list = Array.isArray(r.sdDownloadedIds) ? r.sdDownloadedIds : [];
    if (list.includes(id)) return;
    list.push(id);
    await chrome.storage.local.set({ sdDownloadedIds: list.slice(-1000) });
  } catch (_) {}
}

const pendingMetaQueue = [];
const pendingMetaById = new Map();
const safePathSeg = (s, max) => String(s || "").replace(/[.\s]+$/g, "").slice(0, max).trim();
let browserDownloadChain = Promise.resolve();
function browserDownload(item, courseKey, section, course) {
  const run = browserDownloadChain.then(() => _browserDownloadSerial(item, courseKey, section, course));
  browserDownloadChain = run.catch(() => {});
  return run;
}
async function _browserDownloadSerial(item, courseKey, section, course) {
  const url = urlFor(item);
  const queuePrefix = await queueFolderPrefix();
  const meta = {
    key: safeKey(courseKey), id: item.id, kind: item.kind, section,
    topic: safePathSeg(cleanTopic(item.topic), 20),
    courseName: safePathSeg(encTag(course && course.name), 22),
    faculty: safePathSeg(encTag(cleanFacultyName(course && course.faculty)), 18),
    queuePrefix,
  };
  pendingMetaById.set(item.id, meta);
  pendingMetaQueue.push(meta);
  if (pendingMetaQueue.length > 20) pendingMetaQueue.shift();
  await chrome.storage.session.set({ ["m:" + url]: meta, ["mi:" + item.id]: meta });
  let id;
  try { id = await chrome.downloads.download({ url, conflictAction: "uniquify", saveAs: false }); }
  catch (e) {
    console.warn("Slide Diction: download failed", item, e);
    pendingMetaById.delete(item.id);
    const qi = pendingMetaQueue.lastIndexOf(meta);
    if (qi >= 0) pendingMetaQueue.splice(qi, 1);
    chrome.storage.session.remove(["m:" + url, "mi:" + item.id]).catch(() => {});
    return "failed";
  }
  const doneInfo = await waitDone(id);
  const state = typeof doneInfo === "string" ? doneInfo : doneInfo.state;
  const errReason = typeof doneInfo === "object" && doneInfo ? String(doneInfo.error || "") : "";
  if (state === "complete") { await learnBrowserDir(id).catch(() => {}); await markDownloadedLocally(item.id); }
  else if (errReason) { chrome.downloads.erase({ id }).catch(() => {}); }
  pendingMetaById.delete(item.id);
  const qi = pendingMetaQueue.lastIndexOf(meta);
  if (qi >= 0) pendingMetaQueue.splice(qi, 1);
  chrome.storage.session.remove(["m:" + url, "mi:" + item.id]).catch(() => {});
  if (rejected.has(id)) { rejected.delete(id); chrome.downloads.erase({ id }).catch(() => {}); return "blocked"; }
  if (state !== "complete" && /VIRUS/i.test(errReason)) return "virus_scan_failed";
  return state === "complete" ? "complete" : "failed";
}

chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
  if (item.byExtensionId !== chrome.runtime.id) return;
  (async () => {
    const stored = await chrome.storage.session.get("m:" + item.url);
    let meta = stored["m:" + item.url];
    if (meta) chrome.storage.session.remove("m:" + item.url);
    if (!meta) {
      const idMatch = String(item.url || "").match(/[?&]id=([\w-]+)/) || String(item.url || "").match(/\/d\/([\w-]+)/);
      if (idMatch) {
        meta = pendingMetaById.get(idMatch[1]);
        if (!meta) {
          const si = await chrome.storage.session.get("mi:" + idMatch[1]);
          meta = si["mi:" + idMatch[1]];
        }
      }
    }
    if (!meta && pendingMetaQueue.length) meta = pendingMetaQueue[pendingMetaQueue.length - 1];
    let base = (item.filename || "").split(/[\\/]/).pop() || "lesson.pdf";
    let ext = ((base.match(/\.([A-Za-z0-9]+)$/) || [])[1] || "").toLowerCase();
    const mime = (item.mime || "").toLowerCase();
    if (meta && meta.key) {
      if (mime.includes("text/html")) {
        rejected.add(item.id);
        chrome.downloads.cancel(item.id).catch(() => {});
        suggest({ filename: "_Slide Diction_skipped.tmp", conflictAction: "uniquify" });
        return;
      }
      if (!ext) {
        ext = MIME_EXT[mime.split(";")[0].trim()] || ((meta.kind === "slides" || meta.kind === "doc" || meta.kind === "sheet") ? "pdf" : "bin");
        base = base.replace(/\.[A-Za-z0-9]*$/, "") + "." + ext;
      }
      const rawStem = cleanStem(base.replace(/\.[A-Za-z0-9]+$/, "")) || "Lesson";
      const section = meta.section === "stream" ? "stream" : "classwork";
      const qp = meta.queuePrefix || "";
      const fixedLen = qp.length + 16 + ` [cls-${meta.id}] [clsk-${meta.key}] [sec-${section}]`.length + 1 + ext.length;
      const budget = Math.max(24, 145 - fixedLen);
      const sMax = Math.min(34, Math.max(12, Math.floor(budget * 0.48)));
      let rem = Math.max(0, budget - sMax);
      const cName = rem >= 14 && meta.courseName ? safePathSeg(meta.courseName, Math.min(18, rem - 10)) : "";
      if (cName) rem -= (cName.length + 10);
      const fName = rem >= 12 && meta.faculty ? safePathSeg(meta.faculty, Math.min(14, rem - 7)) : "";
      if (fName) rem -= (fName.length + 7);
      const tName = rem >= 14 && meta.topic ? safePathSeg(meta.topic, Math.min(16, rem - 9)) : "";
      const stem = safePathSeg(rawStem, sMax) || "Lesson";
      const topicTag = tName ? ` [topic-${tName}]` : "";
      const courseTag = cName ? ` [course-${cName}]` : "";
      const facTag = fName ? ` [fac-${fName}]` : "";
      suggest({ filename: `${qp}Slide Diction - ${stem}${courseTag}${facTag} [cls-${meta.id}] [clsk-${meta.key}] [sec-${section}]${topicTag}.${ext}`, conflictAction: "uniquify" });
      return;
    }
    const cleanBase = safePathSeg(base.replace(/\.[^.]+$/, ""), 48) + (ext ? "." + ext : "");
    const name = /^Slide Diction/i.test(cleanBase) ? cleanBase : `Slide Diction - ${cleanBase}`;
    suggest({ filename: name, conflictAction: "uniquify" });
  })().catch(() => suggest({ filename: `Slide Diction - ${safePathSeg(item.filename || "lesson", 36)}.pdf`, conflictAction: "uniquify" }));
  return true;
});

// ---------------------------------------------------------------- silent upload (app-open path)
function decodeHtmlEnt(s) {
  return String(s || "").replace(/&amp;/g, "&").replace(/&#39;/g, "'").replace(/&quot;/g, '"');
}
async function followDriveHtml(res, item) {
  const html = await res.text();
  const formM = html.match(/<form([^>]*)>([\s\S]*?)<\/form>/i);
  if (formM) {
    const fAttrs = formM[1] || "";
    const actM = fAttrs.match(/action=["']([^"']+)["']/i);
    const methM = fAttrs.match(/method=["']([^"']+)["']/i);
    const method = (methM ? methM[1] : "GET").toUpperCase();
    const action = decodeHtmlEnt(actM ? actM[1] : "https://drive.usercontent.google.com/download");
    const u = new URL(action, "https://drive.usercontent.google.com/download");
    const params = new URLSearchParams(u.search);
    const tagRe = /<input\b([^>]+)>/gi;
    let m;
    while ((m = tagRe.exec(formM[2])) !== null) {
      const attrs = m[1];
      const nM = attrs.match(/\bname=["']([^"']+)["']/i);
      const vM = attrs.match(/\bvalue=["']([^"']*)["']/i);
      if (nM) params.set(nM[1], decodeHtmlEnt(vM ? vM[1] : ""));
    }
    if (!params.has("confirm")) params.set("confirm", "t");
    if (method === "POST") {
      u.search = "";
      const res2 = await fetch(u.toString(), { method: "POST", credentials: "include", body: params });
      if (res2.ok && !(res2.headers.get("content-type") || "").toLowerCase().includes("text/html")) return res2;
    } else {
      u.search = params.toString();
      const res2 = await fetch(u.toString(), { credentials: "include" });
      if (res2.ok && !(res2.headers.get("content-type") || "").toLowerCase().includes("text/html")) return res2;
    }
  }
  const linkM = html.match(/href=["'](https:\/\/drive\.usercontent\.google\.com\/download[^"']+)["']/i)
    || html.match(/href=["']([^"']*confirm=[^"']+)["']/i);
  if (linkM) {
    const nextUrl = new URL(decodeHtmlEnt(linkM[1]), "https://drive.usercontent.google.com");
    const res2 = await fetch(nextUrl.toString(), { credentials: "include" });
    if (res2.ok && !(res2.headers.get("content-type") || "").toLowerCase().includes("text/html")) return res2;
  }
  if (item.kind === "file" && item.id) {
    const auth = item.authuser ? `&authuser=${encodeURIComponent(item.authuser)}` : "";
    const altUrl = `https://drive.google.com/uc?export=download&confirm=t&id=${encodeURIComponent(item.id)}${auth}`;
    const res3 = await fetch(altUrl, { credentials: "include" });
    if (res3.ok && !(res3.headers.get("content-type") || "").toLowerCase().includes("text/html")) return res3;
  }
  return null;
}
async function fetchDriveResponse(item) {
  const backoff = [350, 900];
  let lastRes = null;
  for (let attempt = 0; attempt <= backoff.length; attempt++) {
    try {
      const res = await fetch(urlFor(item), { credentials: "include" });
      lastRes = res;
      if (!res.ok) {
        if ((res.status === 429 || res.status >= 500) && attempt < backoff.length) {
          await new Promise((r) => setTimeout(r, backoff[attempt]));
          continue;
        }
        return res;
      }
      const ct = (res.headers.get("content-type") || "").toLowerCase();
      if (!ct.includes("text/html")) return res;
      try {
        const resolved = await followDriveHtml(res.clone(), item);
        if (resolved) return resolved;
      } catch (_) {}
      if (attempt < backoff.length) {
        await new Promise((r) => setTimeout(r, backoff[attempt]));
        continue;
      }
      return res;
    } catch (_) {
      if (attempt < backoff.length) {
        await new Promise((r) => setTimeout(r, backoff[attempt]));
        continue;
      }
    }
  }
  return lastRes;
}
async function fetchAndUpload(item, courseKey, section, emitProgress, prefetchedPromise) {
  const res = prefetchedPromise ? await prefetchedPromise : await fetchDriveResponse(item);
  if (!res || !res.ok) return "failed";
  const cls = classifyFile(res, item);
  if (cls === "html") return "fallback";
  if (cls === "blocked") return "blocked";
  const total = Number(res.headers.get("content-length") || 0);
  let blob;
  if (res.body && res.body.getReader) {
    const reader = res.body.getReader();
    const chunks = [];
    let loaded = 0;
    let lastEmit = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value) {
        chunks.push(value);
        loaded += value.byteLength;
        const now = Date.now();
        if (emitProgress && (now - lastEmit > 140 || (total && loaded >= total))) {
          lastEmit = now;
          const pct = total > 0 ? Math.min(99, Math.round((loaded / total) * 100)) : Math.min(92, Math.round(loaded / 35000));
          emitProgress({ downloadPct: pct, addPct: 0, stage: `Downloading ${pct}%` });
        }
      }
    }
    blob = new Blob(chunks, { type: res.headers.get("content-type") || "application/octet-stream" });
  } else {
    blob = await res.blob();
  }
  if (!blob.size) return "failed";
  if (emitProgress) emitProgress({ downloadPct: 100, stage: "Saving to Slide Diction…" });
  const topic = cleanTopic(item.topic);
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const bytesToBase64 = (u8) => {
    let bin = "";
    for (let i = 0; i < u8.length; i += 0x8000) {
      bin += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
    }
    return btoa(bin);
  };
  let uploadId = "";
  try {
    const start = await nativeApp("file_start", {
      key: safeKey(courseKey),
      id: item.id,
      section,
      name: cls.name,
      topic,
      size: bytes.length,
    }, "POST", 15000);
    if (start && start.duplicate) {
      if (emitProgress) emitProgress({ downloadPct: 100, stage: "Already in Slide Diction ✓", done: true });
      return "complete";
    }
    if (!start || !start.ok || !start.uploadId) return "failed";
    uploadId = start.uploadId;
    const CHUNK_SIZE = 512 * 1024;
    for (let off = 0; off < bytes.length; off += CHUNK_SIZE) {
      const slice = bytes.subarray(off, Math.min(bytes.length, off + CHUNK_SIZE));
      await nativeApp("file_chunk", {
        uploadId,
        offset: off,
        b64: bytesToBase64(slice),
      }, "POST", 30000);
    }
    const fin = await nativeApp("file_finish", { uploadId }, "POST", 30000);
    uploadId = "";
    if (!fin || !fin.ok) return "failed";
    if (emitProgress) {
      emitProgress({
        downloadPct: 100,
        stage: fin.duplicate ? "Already in Slide Diction ✓" : "Downloaded ✓",
        done: true,
      });
    }
    return "complete";
  } catch (err) {
    if (uploadId) nativeApp("file_abort", { uploadId }, "POST", 5000).catch(() => {});
    if (err && (err.status === 404 || (err.response && err.response.status === 404))) return "retry_course";
    return "failed";
  }
}


// ---------------------------------------------------------------- one-file / one-topic downloads (hybrid decision)
async function registerCourseBg(course, key) {
  const photoDataUrl = await photoToDataUrl(course.photo || "");
  return nativeApp("course", {
    key, name: course.name || "Classroom course", section: course.sectionName || course.section || "",
    faculty: cleanFacultyName(course.faculty), url: course.url || "", photoDataUrl,
  }, "POST", 50000);
}

// Courses opened while Slide Diction was closed/unready wait here
// (chrome.storage.local "sdPendingCourses", deduped by key). The next time
// the app answers a status check they are registered automatically — the
// user never has to click Open again.
let flushInFlight = false;
let flushNextAt = 0;
async function queueCourse(course) {
  if (!course || !course.key) return { ok: 0 };
  try {
    const r = await chrome.storage.local.get("sdPendingCourses");
    const list = (Array.isArray(r.sdPendingCourses) ? r.sdPendingCourses : [])
      .filter((c) => c && c.key && c.key !== String(course.key));
    list.push({
      key: String(course.key),
      name: course.name || "Classroom course",
      sectionName: course.sectionName || course.section || "",
      faculty: cleanFacultyName(course.faculty),
      photo: course.photo || "",
      url: course.url || "",
      prefix: course.prefix || "",
      queuedAt: Date.now(),
    });
    await chrome.storage.local.set({ sdPendingCourses: list.slice(-50) });
    return { ok: 1, queued: true };
  } catch (_) { return { ok: 0 }; }
}
async function flushPendingCourses() {
  if (flushInFlight) return;
  if (Date.now() < flushNextAt) return;
  flushInFlight = true;
  try {
    const r = await chrome.storage.local.get("sdPendingCourses");
    const list = Array.isArray(r.sdPendingCourses) ? r.sdPendingCourses : [];
    if (!list.length) return;
    const remaining = [];
    let anyFailed = false;
    for (const course of list) {
      try {
        const reg = await registerCourseBg(course, course.key);
        if (!reg || !reg.ok) { remaining.push(course); anyFailed = true; }
      } catch (_) { remaining.push(course); anyFailed = true; }
    }
    await chrome.storage.local.set({ sdPendingCourses: remaining.slice(-50) });
    if (anyFailed) flushNextAt = Date.now() + 60000; // retry on a later status check
  } catch (_) {
    flushNextAt = Date.now() + 60000;
  } finally { flushInFlight = false; }
}
const BLOCKED_MSG = "Drive returned a web page instead of the file (the teacher may have disabled downloading).";

const NOT_READY_MSG = "Slide Diction is not ready yet. Finish opening Slide Diction (welcome screens), then try again.";
const regCourseCache = new Map();
async function registerCourseBgFast(course, key) {
  const hit = regCourseCache.get(key);
  if (hit && Date.now() - hit.at < 600000) return hit.reg;
  try {
    const reg = await registerCourseBg(course, key);
    if (reg && reg.ok) regCourseCache.set(key, { reg, at: Date.now() });
    return reg;
  } catch (e) {
    if (e && e.sdRefused) return { ok: 0, closed: true };
    return null;
  }
}
async function isKnownInApp(key, fileId) {
  try {
    const r = await nativeApp("known?key=" + encodeURIComponent(safeKey(key)), null, "GET", 1500);
    return !!(r && Array.isArray(r.known) && r.known.includes(fileId));
  } catch (_) { return false; }
}
async function downloadOnlineRegistered(item, course, key, section, emitProgress, prefetchedPromise) {
  let silent = "failed";
  try { silent = await fetchAndUpload(item, key, section, emitProgress, prefetchedPromise); } catch (_) { silent = "failed"; }
  if (silent === "retry_course") {
    regCourseCache.delete(key);
    const reg2 = await registerCourseBgFast(course, key);
    if (reg2 && reg2.ok) {
      try { silent = await fetchAndUpload(item, key, section, emitProgress); } catch (_) { silent = "failed"; }
    }
  }
  if (silent === "complete") { await markDownloadedLocally(item.id); return { ok: 1 }; }
  if (silent === "blocked") return { ok: 0, blocked: true };
  const browsed = await browserDownload(item, key, section, course);
  if (browsed === "complete") {
    if (emitProgress) emitProgress({ downloadPct: 100, stage: "Downloaded ✓", done: true });
    return { ok: 1 };
  }
  if (await isKnownInApp(key, item.id)) {
    await markDownloadedLocally(item.id);
    if (emitProgress) emitProgress({ downloadPct: 100, stage: "Already in Slide Diction ✓", done: true });
    return { ok: 1 };
  }
  if (browsed === "blocked") return { ok: 0, blocked: true };
  if (browsed === "virus_scan_failed") return { ok: 0, virusScanFailed: true };
  return { ok: 0 };
}
function makeTabProgressEmitter(tabId, fileId, title, topic) {
  return (patch) => {
    if (tabId == null) return;
    chrome.tabs.sendMessage(tabId, {
      type: "sdFileProgress",
      fileId,
      title: title || "File",
      topic: topic || "",
      downloadPct: patch.downloadPct ?? 0,
      addPct: patch.addPct ?? 0,
      stage: patch.stage || "",
      done: !!patch.done,
    }).catch(() => {});
  };
}
async function downloadSingle(msg, tabId) {
  const item = msg.item || {};
  const course = msg.course || {};
  const section = msg.section === "stream" ? "stream" : "classwork";
  const key = course.key || msg.courseKey || "";
  if (!item.id || !key) return { ok: 0, error: "Missing file or course. Reload the Classroom page and try again." };
  if (!(await ensurePairedForDownload())) return { ok: 0, error: CONNECT_MSG };

  const emitProgress = makeTabProgressEmitter(tabId, item.id, item.title, item.topic);
  // Start Drive file fetch concurrently with course registration (no separate /state stall)
  const prefetchP = fetchDriveResponse(item).catch(() => null);
  const reg = await registerCourseBgFast(course, key);
  if (!reg || !reg.ok) {
    const browsed = await browserDownload(item, key, section, course);
    if (browsed === "complete") { emitProgress({ downloadPct: 100, stage: "Saved to Downloads ✓", done: true }); return { ok: 1, queued: true }; }
    if (browsed === "blocked") return { ok: 0, error: BLOCKED_MSG };
    if (browsed === "virus_scan_failed") return { ok: 0, error: "Browser failed Windows virus scan on this download. Open Slide Diction and retry so it transfers directly." };
    return { ok: 0, error: (reg && reg.closed) ? "Download failed. Check your connection, then try this one file again." : NOT_READY_MSG };
  }
  if ((reg.known || []).includes(item.id)) return { ok: 0, duplicate: true };
  const res = await downloadOnlineRegistered(item, course, key, section, emitProgress, prefetchP);
  if (res.ok) return res;
  if (res.blocked) return { ok: 0, error: BLOCKED_MSG };
  if (res.virusScanFailed) return { ok: 0, error: "Browser failed Windows virus scan on this download. Open Slide Diction and retry so it transfers directly." };
  return { ok: 0, error: "Download failed. Check your connection, then try this one file again." };
}

// Queue every file as a tagged browser download into Downloads (course tags
// ride in the filenames); Slide Diction creates the course and imports them
// all when next opened/ready. Used whenever the app is closed or not ready.
async function queueAllDownloads(items, key, section, course, notify) {
  let done = 0, failed = 0, cursor = 0, completed = 0;
  const runWorker = async () => {
    while (cursor < items.length) {
      const idx = cursor++;
      const browsed = await browserDownload(items[idx], key, section, course);
      if (browsed === "complete") done++; else failed++;
      completed++;
      if (notify) notify(completed, items.length, items[idx].title || "");
    }
  };
  await Promise.all(Array.from({ length: Math.min(3, items.length) }, runWorker));
  return { done, failed };
}

// "Download all in this topic": the user explicitly picks ONE topic heading; its files are
// then downloaded strictly one after another through the same queue as single downloads.
async function downloadTopic(msg, tabId) {
  const items = (msg.items || []).filter((i) => i && i.id);
  const course = msg.course || {};
  const key = course.key || msg.courseKey || "";
  const section = msg.section === "stream" ? "stream" : "classwork";
  const progressKey = msg.progressKey || msg.topic || "";
  if (!items.length || !key) return { ok: 0, error: "No files found under this topic. Reload the page and try again." };
  if (!(await ensurePairedForDownload())) return { ok: 0, error: CONNECT_MSG };
  const notify = (done, total, name) => {
    if (tabId != null) chrome.tabs.sendMessage(tabId, { type: "topicProgress", topic: progressKey, done, total, name: name || "" }).catch(() => {});
  };
  // Prefetch the first batch from Google Drive in parallel with /course registration
  const prefetchMap = new Map();
  items.slice(0, 5).forEach((it) => {
    prefetchMap.set(it.id, fetchDriveResponse(it).catch(() => null));
  });
  regCourseCache.delete(key);
  const reg = await registerCourseBgFast(course, key);
  if (!reg || !reg.ok) {
    const q = await queueAllDownloads(items, key, section, course, notify);
    if (!q.done && q.failed) return { ok: 0, error: (reg && reg.closed) ? "Download failed. Check your connection, then try again." : NOT_READY_MSG };
    return { ok: 1, queued: true, total: items.length, done: q.done, skipped: 0, failed: q.failed };
  }
  const known = new Set(reg.known || []);
  let ok = 0, skipped = 0, failed = 0, cursor = 0, completed = 0;
  // Keep transfers sequential: avoids competing uploads and matches the UI promise.
  const CONCURRENCY = 1;
  const runWorker = async () => {
    while (cursor < items.length) {
      const idx = cursor++;
      const item = items[idx];
      if (known.has(item.id)) { skipped++; completed++; notify(completed, items.length, item.title || ""); continue; }
      const emitProgress = makeTabProgressEmitter(tabId, item.id, item.title, msg.topic || item.topic);
      const res = await downloadOnlineRegistered(item, course, key, section, emitProgress, prefetchMap.get(item.id));
      prefetchMap.delete(item.id);
      if (res.ok) { ok++; known.add(item.id); }
      else { failed++; }
      completed++;
      notify(completed, items.length, item.title || "");
    }
  };
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, items.length) }, runWorker));
  return { ok: 1, total: items.length, done: ok, skipped, failed };
}

// Strictly one download at a time, including individual-file requests.
const activeSingleIds = new Map();
let singleWorkers = 0;
const singleQueue = [];
function pumpSingleQueue() {
  while (singleWorkers < 1 && singleQueue.length) {
    const job = singleQueue.shift();
    singleWorkers++;
    downloadSingle(job.msg, job.tabId)
      .then((res) => job.resolve(res))
      .catch((e) => job.resolve({ ok: 0, error: String((e && e.message) || e) }))
      .finally(() => {
        singleWorkers--;
        activeSingleIds.delete(job.id);
        pumpSingleQueue();
      });
  }
}
function enqueueSingle(msg, sender, sendResponse) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  const fid = String((msg && msg.item && msg.item.id) || Math.random());
  if (activeSingleIds.has(fid)) {
    activeSingleIds.get(fid).then(sendResponse);
    return;
  }
  const p = new Promise((resolve) => {
    singleQueue.push({ msg, tabId, id: fid, resolve });
    pumpSingleQueue();
  });
  activeSingleIds.set(fid, p);
  p.then(sendResponse);
}
function enqueueTopic(msg, sender, sendResponse) {
  const tabId = sender && sender.tab ? sender.tab.id : null;
  downloadTopic(msg, tabId).then((res) => sendResponse(res)).catch((e) => sendResponse({ ok: 0, error: String((e && e.message) || e) }));
}

// ---------------------------------------------------------------- messages from content.js / popup
function handleMessage(msg, sender, sendResponse) {
  if (msg.type === "hello") { hello(); return; }
  if (msg.type === "restartExtension") {
    restartExtensionState().then(sendResponse).catch(() => sendResponse({ ok: false }));
    return true;
  }
  if (msg.type === "pair") {
    (async () => {
      if (msg.grantConsent) {
        try {
          const prev = (await chrome.storage.local.get("sdConsent")).sdConsent;
          if (!prev) await chrome.storage.local.set({ sdConsent: Date.now() });
        } catch (_) {}
      }
      return await pairNow(25000, msg.fresh !== false);
    })().then(sendResponse);
    return true;
  }
  if (msg.type === "pairingInfo") {
    chrome.storage.local.get(["sdPairing", "sdBrowserDir"])
      .then((r) => sendResponse({ pairing: r.sdPairing || null, browserDir: r.sdBrowserDir || "" }))
      .catch(() => sendResponse({ pairing: null, browserDir: "" }));
    return true;
  }
  if (msg.type === "status") {
    (async () => {
      const stored = await chrome.storage.local.get(["sdPairing", "sdBrowserDir"]).catch(() => ({}));
      const cur = (stored && stored.sdPairing) || null;
      const paired = !!(cur && (cur.installPath || cur.inboxPath));
      try {
        const s = await nativeApp("state", null, "GET", 8000);
        if (s && s.ok && paired) {
          await rememberPairing(s, cur);
          flushPendingCourses();
        }
        return {
          app: !!(s && s.ok),
          version: (s && s.version) || 0,
          installPath: (s && s.installPath) || "",
          exePath: (s && s.exePath) || "",
          inbox: (s && s.inbox) || "",
          paired,
          pairing: cur,
          browserDir: (stored && stored.sdBrowserDir) || "",
        };
      } catch (e) {
        return {
          app: false,
          version: 0,
          closed: !!(e && e.sdRefused),
          paired,
          pairing: cur,
          browserDir: (stored && stored.sdBrowserDir) || "",
        };
      }
    })().then(sendResponse);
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
    // app flag matters: content must only show ticks when Slide Diction actually answered and
    // verified the files still exist (app closed / reinstalled => no ticks).
    nativeApp("known?key=" + encodeURIComponent(msg.key || ""), null, "GET", 8000)
      .then((r) => sendResponse({ known: (r && r.known) || [], app: !!(r && r.ok) }))
      .catch(() => sendResponse({ known: [], app: false }));
    return true;
  }
  if (msg.type === "queueCourse" && msg.course && msg.course.key) {
    // No pairing, no queueing: the course is only stored once the user has
    // connected Slide Diction at least once (one quick attempt covers the
    // app-is-open case; the pill calls this mainly when it is closed).
    ensurePairedForDownload()
      .then((paired) => (paired ? queueCourse(msg.course) : { ok: 0, error: CONNECT_MSG }))
      .then(sendResponse);
    return true;
  }
  if (msg.type === "registerCourse" && msg.course && msg.course.key) {
    (async () => {
      if (!(await ensurePairedForDownload())) { sendResponse({ ok: 0, error: CONNECT_MSG }); return; }
      const c = msg.course;
      const photoDataUrl = await photoToDataUrl(c.photo || "");
      let reg = null;
      try {
        reg = await nativeApp("course", {
          key: c.key, name: c.name || "Classroom course", section: c.sectionName || c.section || "",
          faculty: cleanFacultyName(c.faculty), url: c.url || "", photoDataUrl,
        }, "POST", 50000);
      } catch (e) { reg = { ok: 0, error: e && e.message }; }
      sendResponse(reg && reg.ok
        ? { ok: 1, courseId: reg.courseId, created: !!reg.created, known: reg.known || [] }
        : { ok: 0, error: (reg && reg.error) || "Slide Diction is not running. Open Slide Diction first, then click this button again." });
    })();
    return true;
  }
  if (msg.type === "downloadSingle") {
    enqueueSingle(msg, sender, sendResponse);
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
}
// Nothing is read, sent or downloaded until the user agrees in the popup.
async function hasConsent() {
  try { return !!(await chrome.storage.local.get("sdConsent")).sdConsent; } catch (_) { return false; }
}
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return;
  if (
    msg.type === "status" ||
    msg.type === "pairingInfo" ||
    msg.type === "restartExtension" ||
    (msg.type === "pair" && msg.grantConsent)
  ) {
    if (handleMessage(msg, sender, sendResponse) !== true) sendResponse();
    return true;
  }
  hasConsent().then((ok) => {
    if (!ok) sendResponse({ ok: 0, app: false, known: [], error: "Open the Slide Diction extension icon and click “I agree” first." });
    else if (handleMessage(msg, sender, sendResponse) !== true) sendResponse();
  });
  return true;
});
