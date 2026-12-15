// Slide Diction for Google Classroom - content script (v3, SINGLE-FILE hybrid)
//
//  * Home page: each course card carries a small pill showing whether that
//    course is already in Slide Diction and how many files are saved there (or that
//    Slide Diction is not opened). Clicking the
//    pill re-checks that status - and, when Slide Diction is open, adds the course
//    card right away. A banner at the top of the home page explains the flow.
//  * Course page: one Download button beside each attachment (ANY file type), plus -
//    on Classwork - a "Download all in this topic" button under each topic heading
//    shown ONLY while that topic is expanded/opened (removed again on collapse).
//    One click = one file, or one topic downloaded strictly one file after another.
//    Already-added files show a tick only while Slide Diction can verify the file exists.
//  * A small pulsing status chip (every page) says whether Slide Diction is open - the
//    extension asks the app at Native Messaging (slidediction). If the app is CLOSED, the
//    Download buttons do not download anything: they say "Slide Diction not opened".
const slideDictionMain = () => {
  if (window.__slidedictionV3) return;
  window.__slidedictionV3 = true;

  // Orphaned script: the extension was reloaded/updated after this tab was
  // opened, so this copy can no longer talk to the new background. Tell the
  // user to refresh instead of failing silently (no buttons, no popup).
  if (!chrome.runtime || !chrome.runtime.id) {
    const showOrphanNote = () => {
      if (!document.body || document.querySelector(".slidediction-orphan-note")) return;
      const d = document.createElement("div");
      d.className = "slidediction-pairbox slidediction-orphan-note";
      d.innerHTML = '<div class="sd-pair-title">Slide Diction extension was reloaded</div>'
        + '<div class="sd-pair-text">This page is still running the previous version of the extension, which can no longer connect. Press <b>F5</b> to refresh this Classroom page — the Slide Diction buttons and connect popup will then appear.</div>';
      document.body.appendChild(d);
    };
    if (document.body) showOrphanNote(); else document.addEventListener("DOMContentLoaded", showOrphanNote);
    return;
  }

  const ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7 11l5 5 5-5"/><path d="M4 20h16"/></svg>';
  const CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.2 4.2L19 7"/></svg>';
  const authuser = (location.pathname.match(/\/u\/(\d+)\//) || [])[1] || "";

  // Format milliseconds into human-readable "X ago"
  function timeAgo(ms) {
    if (!ms) return "";
    const s = Math.floor((Date.now() - ms) / 1000);
    if (s < 60) return "just now";
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m ago`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h}h ago`;
    const d = Math.floor(h / 24);
    if (d < 7) return `${d}d ago`;
    const w = Math.floor(d / 7);
    if (w < 4) return `${w}w ago`;
    const M = Math.floor(d / 30);
    if (M < 12) return `${M} month${M > 1 ? "s" : ""} ago`;
    const y = Math.floor(d / 365);
    return `${y} year${y > 1 ? "s" : ""} ago`;
  }

  function send(msg, timeoutMs = 6000) {
    return new Promise((resolve) => {
      let finished = false;
      const finish = (v) => { if (!finished) { finished = true; resolve(v); } };
      // Never hang the UI on a sleeping/dead service worker. Pairing gets a
      // long timeout: the background retries /state for ~25s while the
      // desktop app finishes starting up.
      const timer = setTimeout(() => finish(null), timeoutMs);
      try {
        chrome.runtime.sendMessage(msg, (res) => { void chrome.runtime.lastError; clearTimeout(timer); finish(res || null); });
      } catch (_) { clearTimeout(timer); finish(null); } // extension was reloaded: this old script is orphaned
    });
  }

  // Visible in-page message (e.g. "Slide Diction not opened") - a tooltip alone is too easy to miss.
  // type: "error" (red), "success" (green), "info" (blue), default (dark grey)
  // ---- Live Download % Progress Dock ----
  let sdProgressDock = null;
  const sdActiveFiles = new Map();
  function renderSdProgressDock() {
    if (!sdActiveFiles.size) {
      if (sdProgressDock) { sdProgressDock.remove(); sdProgressDock = null; }
      return;
    }
    if (!sdProgressDock) {
      sdProgressDock = document.createElement("div");
      sdProgressDock.className = "slidediction-dual-dock";
      document.body.appendChild(sdProgressDock);
    }
    sdProgressDock.innerHTML = '<div class="sd-dock-head">Slide Diction · Downloading</div>'
      + [...sdActiveFiles.values()].map((f) => {
        const dl = Math.max(0, Math.min(100, Math.round(f.downloadPct || 0)));
        return '<div class="sd-dock-item">'
          + '<div class="sd-dock-title"></div>'
          + '<div class="sd-dock-row"><span>Downloading</span><b>' + dl + '%</b></div>'
          + '<div class="sd-dock-bar"><div class="sd-dock-fill dl" style="width:' + dl + '%"></div></div>'
          + '<div class="sd-dock-stage"></div>'
          + '</div>';
      }).join("");
    const rows = sdProgressDock.querySelectorAll(".sd-dock-item");
    [...sdActiveFiles.values()].forEach((f, idx) => {
      if (!rows[idx]) return;
      rows[idx].querySelector(".sd-dock-title").textContent = f.title || "Classroom file";
      rows[idx].querySelector(".sd-dock-stage").textContent = f.stage || "";
    });
  }
  chrome.runtime.onMessage.addListener((msg) => {
    if (!msg || msg.type !== "sdFileProgress" || !msg.fileId) return;
    sdActiveFiles.set(msg.fileId, msg);
    renderSdProgressDock();
    document.querySelectorAll(".slidediction-dl[data-file-id]").forEach((b) => {
      if (b.dataset.fileId === msg.fileId && b.dataset.state === "busy") {
        const pct = Math.round(msg.downloadPct || 0);
        b.innerHTML = '<span class="sd-pct-badge">' + pct + '%</span>';
      }
    });
    if (msg.done || msg.downloadPct >= 100) {
      setTimeout(() => {
        sdActiveFiles.delete(msg.fileId);
        renderSdProgressDock();
        refreshKnown(courseKeyFromUrl(), true);
      }, 1500);
      setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 4500);
    }
  });

  let toastTimer = null;
  function notifyUser(msg, type) {
    if (!msg) return;
    let t = document.querySelector(".slidediction-toast");
    if (!t) {
      t = document.createElement("div");
      t.className = "slidediction-toast";
      document.body.appendChild(t);
    }
    t.textContent = msg;
    t.className = "slidediction-toast" + (type ? " " + type : "");
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove("show"), 4500);
  }

  // (The old "force download?" modal is gone: when Slide Diction is closed,
  // downloads now simply queue into Downloads automatically.)

  // ------------------------------------------------------------------ attachments
  function parse(a) {
    let href = a.href || "";
    try {
      const u = new URL(href);
      if (/(^|\.)google\.com$/.test(u.hostname) && u.pathname === "/url") href = u.searchParams.get("q") || u.searchParams.get("url") || href;
    } catch (_) {}
    let m = href.match(/drive\.google\.com\/file\/d\/([\w-]+)/) || href.match(/drive\.google\.com\/(?:open|uc)\?(?:[^#]*&)?id=([\w-]+)/) || href.match(/docs\.google\.com\/file\/d\/([\w-]+)/);
    if (m) return { kind: "file", id: m[1], authuser };
    m = href.match(/docs\.google\.com\/presentation\/d\/([\w-]+)/);
    if (m) return { kind: "slides", id: m[1], authuser };
    m = href.match(/docs\.google\.com\/document\/d\/([\w-]+)/);
    if (m) return { kind: "doc", id: m[1], authuser };
    m = href.match(/docs\.google\.com\/spreadsheets\/d\/([\w-]+)/);
    if (m) return { kind: "sheet", id: m[1], authuser };
    return null;
  }
  function titleOf(a) {
    const line = (a.innerText || "").split("\n").map((s) => s.trim()).filter(Boolean)[0] || "";
    return line || (a.getAttribute("aria-label") || "").trim();
  }
  function allowedTitle(t) { return true; } // ANY file type is downloadable now, whatever its extension (or none)
  const idsIn = (el) => {
    const seen = new Map();
    el.querySelectorAll("a[href]").forEach((a) => { const p = parse(a); if (p && !seen.has(p.id)) seen.set(p.id, p); });
    return [...seen.values()];
  };
  function cardFor(a, id) {
    let card = a;
    for (let i = 0; i < 6 && card.parentElement; i++) {
      const parent = card.parentElement;
      const r = parent.getBoundingClientRect();
      const only = idsIn(parent);
      if ((!r.width && !r.height) || only.length !== 1 || only[0].id !== id || r.height > 220 || r.width > 560) break;
      card = parent;
    }
    return card;
  }

  // ------------------------------------------------------------------ course info (cache + live scrape)
  function isPlaceholderFaculty(s) {
    const v = String(s || "").replace(/\s+/g, " ").trim();
    if (!v || v.length < 2) return true;
    return /^(?:loading(?:\.{3}|…)?|fetching(?:\.{3}|…)?|google(?:\s+classroom)?|classroom|home|stream|classwork|people|grades|to-do|open|opened\b.*|\.{2,}|—|-)$/i.test(v)
      || /^google account\b/i.test(v);
  }
  function cleanFacultyText(s) {
    const v = String(s || "").replace(/\s+/g, " ").trim().replace(/^(?:profile picture of|photo of)\s+/i, "");
    return isPlaceholderFaculty(v) ? "" : v;
  }
  let courseCache = {};
  async function loadCache() {
    try {
      const r = await chrome.storage.local.get(["courseCache", "sdDownloadedIds"]);
      courseCache = (r && r.courseCache) || {};
      let scrubbed = false;
      Object.values(courseCache).forEach((entry) => {
        if (entry && entry.faculty && isPlaceholderFaculty(entry.faculty)) {
          delete entry.faculty;
          scrubbed = true;
        }
      });
      if (scrubbed) chrome.storage.local.set({ courseCache }).catch(() => {});
      downloadedSet = new Set(r && Array.isArray(r.sdDownloadedIds) ? r.sdDownloadedIds : []);
    } catch (_) {}
  }
  function cacheCourse(info) {
    if (!info || !info.key) return;
    const prev = courseCache[info.key] || {};
    const merged = { ...prev };
    if (merged.faculty && isPlaceholderFaculty(merged.faculty)) delete merged.faculty;
    let changed = false;
    for (const k of ["key", "name", "sectionName", "faculty", "photo", "url", "prefix", "lastDownloadAt"]) {
      if (k === "faculty") {
        const cleanF = cleanFacultyText(info.faculty);
        if (cleanF && merged.faculty !== cleanF) { merged.faculty = cleanF; changed = true; }
      } else if (info[k]) {
        if (k === "name" && isPlaceholderFaculty(info[k])) continue;
        if (merged[k] !== info[k]) { merged[k] = info[k]; changed = true; }
      }
    }
    courseCache[info.key] = merged;
    if (changed) {
      try { chrome.storage.local.set({ courseCache }); } catch (_) {}
    }
  }
  const courseKeyFromUrl = () => (location.pathname.match(/\/(?:c|w)\/([^/?#]+)/) || [])[1] || "";
  const sectionFromUrl = () => {
    const key = courseKeyFromUrl();
    if (!key) return "classwork";
    return /^(\/u\/\d+)?\/c\/[^/]+(?:\/p\/[^/]+)?\/?$/.test(location.pathname) ? "stream" : "classwork";
  };
  function photoFromHeader() {
    let best = null;
    document.querySelectorAll("img").forEach((im) => {
      const r = im.getBoundingClientRect();
      if (r.width < 36 || r.width > 160 || Math.abs(r.width - r.height) > 10 || r.top > 240) return;
      if (!/^https?:/.test(im.src)) return;
      if (!best || r.width > best.w) best = { src: im.src, w: r.width };
    });
    return best ? best.src.replace(/=s\d+(-[a-z0-9-]+)?$/i, "=s400-c") : "";
  }
  function courseInfoOnPage() {
    const key = courseKeyFromUrl();
    if (!key) return null;
    const cached = courseCache[key] || {};
    const heads = [...document.querySelectorAll('h1,[role="heading"]')]
      .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.top < 340; })
      .map((el) => (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim())
      .filter((t) => t && !isPlaceholderFaculty(t));
    let name = (!cached.name || cached.name === "Classroom course") && heads.length ? heads[0] : (cached.name || (heads[0] || ""));
    let sectionName = cached.sectionName || (heads.length > 1 ? heads[1] : "");
    let faculty = cleanFacultyText(cached.faculty);
    if (!faculty) {
      const scope = document.querySelector('main,[role="main"]') || document.body;
      const imgs = scope ? [...scope.querySelectorAll('img[alt]')] : [];
      for (const img of imgs) {
        const r = img.getBoundingClientRect();
        if (r.top > 320 || r.width < 28 || r.width > 140) continue;
        const cand = cleanFacultyText(img.getAttribute("alt") || "");
        if (cand && cand !== name && cand !== sectionName && cand.length < 80) { faculty = cand; break; }
      }
    }
    const info = {
      key, name: name || "Classroom course", sectionName: sectionName || "",
      faculty, photo: cached.photo || photoFromHeader(),
      url: location.pathname, prefix: (location.pathname.match(/^(\/u\/\d+)?\//) || [])[1] || "",
    };
    cacheCourse(info);
    return info;
  }

  // ------------------------------------------------------------------ known files (already in Slide Diction)
  let knownKey = "", knownSet = new Set(), knownAt = 0, knownBusy = false;
  // Files downloaded through this extension (recorded by the background),
  // kept even before Slide Diction imports them — without this the tick
  // vanished on the next refresh/page reload and users could not tell
  // downloaded files apart from not-yet-downloaded ones.
  let downloadedSet = new Set();
  function markKnown(btn) {
    if (!btn || !btn.dataset.fileId || btn.dataset.state === "busy") return;
    const imported = knownSet.has(btn.dataset.fileId);
    const downloaded = !imported && downloadedSet.has(btn.dataset.fileId);
    const added = imported || downloaded;
    btn.classList.toggle("is-added", added);
    btn.title = imported ? "Already in Slide Diction"
      : downloaded ? "Downloaded — waiting to be added to Slide Diction"
      : "Download this ONE file to Slide Diction";
    const kind = added ? "check" : "icon";
    if (btn.dataset.iconKind !== kind) { btn.dataset.iconKind = kind; btn.innerHTML = added ? CHECK : ICON; }
  }
  async function refreshKnown(key, force = false) {
    if (!key || knownBusy) return;
    if (!force && key === knownKey && Date.now() - knownAt < 8000) return;
    knownBusy = true;
    const r = await send({ type: "known", key });
    knownBusy = false;
    if (r && r.app && Array.isArray(r.known)) {
      knownKey = key; knownSet = new Set(r.known); knownAt = Date.now();
      document.querySelectorAll(".slidediction-dl[data-file-id]").forEach(markKnown);
    } else if (key === knownKey || !knownKey) {
      // Slide Diction did not answer (closed): imported ticks cannot be
      // verified, so they clear — but locally-downloaded ticks stay, so
      // queued files remain marked while the app is closed.
      knownKey = key; knownSet = new Set(); knownAt = Date.now();
      document.querySelectorAll(".slidediction-dl[data-file-id]").forEach(markKnown);
    }
  }

  // Which topic heading owns this element? Structural first: walk up the DOM and
  // take the heading inside the LOWEST ancestor that contains both the element and
  // exactly one topic heading (the topic's own container). Distance can be huge in
  // a long opened topic (files 1600px+ below the heading), so pure vertical
  // proximity lost the topic for exactly those files. Fallback: nearest heading
  // above the element (topics partition the page top-to-bottom), no distance cap.
  function headingForElement(el, heads) {
    if (!el || !heads || !heads.length) return null;
    let node = el;
    for (let i = 0; i < 14 && node.parentElement; i++) {
      node = node.parentElement;
      const inside = heads.filter((h) => node.contains(h.el));
      if (inside.length === 1) return inside[0];
      if (inside.length > 1) break; // common page container: use vertical fallback below
    }
    const r = el.getBoundingClientRect();
    let best = null;
    heads.forEach((h) => { if (h.rect.bottom <= r.top + 4) best = h; });
    return best;
  }
  function topicOf(card, courseName) {
    const heads = topicHeadings();
    const h = headingForElement(card, heads);
    return h ? h.text : "";
  }

  // ------------------------------------------------------------------ per-file Download buttons (one file at a time)
  function decorateFiles() {
    const key = courseKeyFromUrl();
    if (key) refreshKnown(key);
    document.querySelectorAll("a[href]").forEach((a) => {
      const info = parse(a);
      if (!info || !allowedTitle(titleOf(a))) return;
      const card = cardFor(a, info.id);
      // Classroom re-renders its lists and wipes unknown DOM (our button) while keeping the
      // card element itself. A dataset marker therefore must NEVER be the skip condition:
      // only skip when a button for THIS file is actually present right now.
      const existing = [...card.querySelectorAll(".slidediction-dl")];
      const mine = existing.find((b) => b.dataset.fileId === info.id);
      if (mine) { markKnown(mine); return; }
      existing.forEach((b) => b.remove()); // stale button left by a recycled DOM node (different file)
      if (card.dataset.slidedictionDl !== "1") card.dataset.slidedictionDl = "1";
      if (getComputedStyle(card).position === "static" && card.style.position !== "relative") card.style.position = "relative";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "slidediction-dl";
      btn.dataset.fileId = info.id;
      btn.title = "Download this ONE file to Slide Diction";
      btn.setAttribute("aria-label", "Download this file to Slide Diction");
      btn.innerHTML = ICON;
      markKnown(btn);
      btn.addEventListener("click", async (e) => {
        e.preventDefault(); e.stopPropagation();
        if (btn.dataset.state === "busy") return;
        const course = courseInfoOnPage() || courseCache[courseKeyFromUrl()] || { key: courseKeyFromUrl() };
        // No app-open gate any more: if Slide Diction is closed the background
        // worker queues the file into Downloads (tagged with the course), and
        // Slide Diction adds it to the course when next opened.
        btn.dataset.state = "busy";
        btn.classList.remove("is-added");
        btn.title = "Downloading this one file…";
        btn.dataset.iconKind = "spin"; btn.innerHTML = '<span class="spin"></span>';
        // Long wait: a real download (app register + upload, or a big browser
        // download) routinely takes far longer than the default 6s. Timing
        // out here used to show a false "try again" toast while the
        // background download went on to succeed.
        const res = await send({ type: "downloadSingle", item: { ...info, title: titleOf(a), topic: topicOf(card, course.name) }, course, section: sectionFromUrl() }, 1800000);
        if (res && res.ok) {
          knownSet.add(info.id); knownAt = Date.now();
          downloadedSet.add(info.id);
          try { chrome.storage.local.set({ sdDownloadedIds: [...downloadedSet] }); } catch (_) {}
          btn.dataset.state = "done"; btn.dataset.iconKind = "check"; btn.innerHTML = CHECK;
          btn.title = res.queued
            ? "Saved to Downloads — open Slide Diction and it will be added to your course"
            : "Added to Slide Diction";
          if (res.queued) notifyUser("Slide Diction is not open — saved to Downloads. Open Slide Diction and it will be added to your course automatically.", "info");
          // Import finishes a few seconds after the download; refresh the
          // known list then (bypassing the 8s cache) so the tick title flips
          // from "waiting to be added" to "Already in Slide Diction" promptly.
          setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 7000);
          setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 15000);
          setTimeout(() => { btn.dataset.state = ""; markKnown(btn); }, 5000);
        } else if (res && res.duplicate) {
          knownSet.add(info.id);
          downloadedSet.add(info.id);
          btn.dataset.state = "done"; btn.dataset.iconKind = "check"; btn.innerHTML = CHECK; btn.title = "Already in Slide Diction";
          setTimeout(() => { btn.dataset.state = ""; markKnown(btn); }, 3500);
        } else {
          btn.dataset.state = "fail";
          btn.title = (res && res.error) || "Download failed — try this one file again.";
          btn.dataset.iconKind = "icon"; btn.innerHTML = ICON;
          notifyUser(btn.title, "error");
          setTimeout(() => { btn.dataset.state = ""; markKnown(btn); }, 6000);
        }
        refreshChip();
      }, true);
      card.appendChild(btn);
    });
  }

  // ------------------------------------------------------------------ course cards on the home page
  const COURSE_RE = /^(\/u\/\d+)?\/c\/([^/?#]+)/;
  const isHome = () => /^\/(u\/\d+\/)?h(\/|$)/.test(location.pathname);
  function coursePath(a) { try { return new URL(a.href, location.href); } catch (_) { return null; } }
  function keysIn(el) {
    const s = new Set();
    el.querySelectorAll('a[href*="/c/"]').forEach((a) => { const u = coursePath(a); const m = u && u.pathname.match(COURSE_RE); if (m) s.add(m[2]); });
    return s;
  }
  function findCard(a, key) {
    let el = a;
    for (let i = 0; i < 9 && el && el !== document.body; i++, el = el.parentElement) {
      if (el.closest('nav,[role="navigation"],aside')) return null;
      const r = el.getBoundingClientRect();
      if (r.width > 480) return null;
      if (r.width >= 230 && r.height >= 250 && r.height <= 540) {
        const ks = keysIn(el);
        return ks.size === 1 && ks.has(key) ? el : null;
      }
    }
    return null;
  }
  function headerTexts(card) {
    const top = card.getBoundingClientRect().top;
    const out = [];
    const w = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) {
      const t = n.nodeValue.replace(/\s+/g, " ").trim();
      const el = n.parentElement;
      if (!t || !el || el.closest(".slidediction-course") || el.closest(".slidediction-opened-top") || el.closest('[role="menu"],[aria-busy="true"]')) continue;
      if (isPlaceholderFaculty(t)) continue;
      const r = el.getBoundingClientRect();
      if (!r.height || r.top - top > 175) continue;
      if (out[out.length - 1] !== t) out.push(t);
    }
    return out;
  }
  function photoOf(card) {
    const top = card.getBoundingClientRect().top;
    let best = null;
    card.querySelectorAll("img").forEach((im) => {
      const r = im.getBoundingClientRect();
      if (r.width < 40 || r.width > 140 || Math.abs(r.width - r.height) > 8 || r.top - top > 170) return;
      if (!/^https?:/.test(im.src)) return;
      if (!best || r.width > best.w) best = { src: im.src, w: r.width };
    });
    return best ? best.src.replace(/=s\d+(-[a-z0-9-]+)?$/i, "=s400-c") : "";
  }
  function homeCourseInfo(card, a) {
    const u = coursePath(a);
    const m = u.pathname.match(COURSE_RE);
    const key = m[2];
    const cached = courseCache[key] || {};
    const t = headerTexts(card);
    const name = t[0] || (!isPlaceholderFaculty(cached.name) ? cached.name : "") || "Classroom course";
    const sectionName = t.length >= 3 ? t[1] : (cached.sectionName || "");
    let faculty = "";
    if (t.length >= 2) {
      for (let i = t.length - 1; i >= 1; i--) {
        const cand = cleanFacultyText(t[i]);
        if (cand && cand !== name && cand !== sectionName) { faculty = cand; break; }
      }
    }
    if (!faculty) {
      for (const im of card.querySelectorAll("img[alt]")) {
        const cand = cleanFacultyText(im.getAttribute("alt") || "");
        if (cand && cand !== name && cand !== sectionName && cand.length < 80) { faculty = cand; break; }
      }
    }
    if (!faculty) faculty = cleanFacultyText(cached.faculty);
    return {
      key, prefix: m[1] || "", url: u.pathname,
      name, sectionName, faculty,
      photo: photoOf(card) || cached.photo || "",
    };
  }
  // ------------------------------------------------------------------ Slide Diction detecting status box (eye-catching, top of page)
  let detectingBox = null;
  function ensureDetectingBox() {
    if (detectingBox) return;
    detectingBox = document.createElement("div");
    detectingBox.className = "slidediction-detecting";
    detectingBox.innerHTML = '<div class="detecting-inner">'
      + '<div class="detecting-spinner"></div>'
      + '<div class="detecting-text">Slide Diction detecting…</div>'
      + '<div class="detecting-sub">Checking if Slide Diction is running</div>'
      + '</div>';
    document.body.appendChild(detectingBox);
  }
  function updateDetectingBox(status) {
    if (!detectingBox) return;
    if (status === "connected") {
      detectingBox.className = "slidediction-detecting connected";
      detectingBox.querySelector(".detecting-text").textContent = "Slide Diction connected ✓";
      detectingBox.querySelector(".detecting-sub").textContent = "Ready to download files";
      detectingBox.querySelector(".detecting-spinner").style.display = "none";
    } else if (status === "checking") {
      // Still waiting for the first answer: keep the honest "detecting" label
      // (with spinner) instead of flashing a false "not running" first.
      detectingBox.className = "slidediction-detecting not-running";
      detectingBox.querySelector(".detecting-text").textContent = "Slide Diction detecting…";
      detectingBox.querySelector(".detecting-sub").textContent = "Checking if Slide Diction is running";
      detectingBox.querySelector(".detecting-spinner").style.display = "block";
    } else {
      // "not-running" state: static red "not running"
      detectingBox.className = "slidediction-detecting not-running";
      detectingBox.querySelector(".detecting-text").textContent = "Slide Diction not running";
      detectingBox.querySelector(".detecting-sub").textContent = "Downloads save to Downloads and are added when you open it";
      detectingBox.querySelector(".detecting-spinner").style.display = "none";
    }
  }
  // Build stream/classwork URLs for a course key (class ID)
  // Stream: https://classroom.google.com/c/{classId}
  // Classwork: https://classroom.google.com/w/{classId}/t/all
  function courseUrls(key) {
    return { stream: `https://classroom.google.com/c/${key}`, classwork: `https://classroom.google.com/w/${key}/t/all` };
  }
  // Auto-detect: if user is on a Stream or Classwork page for a course,
  // record that they "opened" it (updates home pill to "Opened X ago")
  function autoDetectCourseVisit() {
    const here = location.pathname;
    // Match /c/{classId} (stream) or /w/{classId}/... (classwork)
    const mStream = here.match(/^\/c\/([^/?#]+)/);
    const mClasswork = here.match(/^\/w\/([^/?#]+)/);
    const classId = mStream ? mStream[1] : (mClasswork ? mClasswork[1] : null);
    if (!classId) return;
    const cached = courseCache[classId] || {};
    if (!cached.openedAt) {
      cached.openedAt = Date.now();
      courseCache[classId] = cached;
      try { chrome.storage.local.set({ courseCache }); } catch (_) {}
    }
    // Also refresh any pill on the page (if home page is open in another tab)
    const st = pillState.get(classId) || {};
    if (!st.openedAt) {
      st.openedAt = cached.openedAt;
      pillState.set(classId, st);
      document.querySelectorAll(".slidediction-course").forEach((p) => {
        if (p.dataset.key === classId) paintPill(p, st);
      });
    }
  }
  // Home-card pill: first time shows "Open" (click opens Stream + Classwork in 2 tabs).
  // After first click (or manual visit to stream/classwork), shows "Opened X ago" at TOP of card.
  // Click always opens both tabs. Auto-detects manual visits to stream/classwork.
  // Requires Slide Diction to be open; otherwise shows "Please open Slide Diction first" toast.
  const pillState = new Map(); // course key -> {openedAt, at, busy}
  function pillText(st) {
    if (!st) return { icon: "", text: "Open" };
    if (st.doneFlash) return { icon: "✓", text: "Tabs opened" };
    if (st.busy) return { icon: '<span class="spin"></span>', text: st.stageText || "Opening…" };
    return { icon: "", text: "Open" };
  }
  function paintPill(pill, st) {
    if (!pill) return;
    const { icon, text } = pillText(st);
    pill.dataset.state = st && st.busy ? "busy" : (st && st.doneFlash ? "done" : "");
    pill.classList.toggle("is-opening", !!(st && st.busy));
    pill.classList.toggle("is-opened", !!(st && st.doneFlash));
    pill.title = "Open this course's Stream and Classwork pages in new tabs (requires Slide Diction open).";
    const tEl = pill.querySelector(".t"), iEl = pill.querySelector(".i");
    if (tEl && tEl.textContent !== text) tEl.textContent = text;
    if (iEl && iEl.dataset.icon !== icon) { iEl.innerHTML = icon; iEl.dataset.icon = icon; }
  }
  function setPillStage(pill, st, stageText) {
    st.stageText = stageText;
    pillState.set(pill.dataset.key, st);
    paintPill(pill, st);
  }
  // Eye-catching feedback that two browser tabs are opening: mini tab cards
  // (Stream first, Classwork a beat later) fly out of the pill, arc upward to
  // the OPPOSITE (right) side, and vanish the moment they cross the top edge
  // of the viewport — i.e. disappear into the browser tab strip, exactly
  // where the real new tabs appear — then the pill flashes green.
  function flyTabsToTabBar(pill) {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const rect = pill.getBoundingClientRect();
    if (!rect.width) return;
    const vw = window.innerWidth;
    const startCX = rect.left + rect.width / 2;
    const labels = [["Stream", ""], ["Classwork", "sd-classwork"]];
    labels.forEach(([label, cls], i) => {
      const el = document.createElement("div");
      el.className = "sd-fly-tab " + cls;
      el.innerHTML = '<span class="sd-mini-dot"></span>' + label;
      // Start centered on the pill, in fixed viewport coordinates (appended to
      // body so a Classroom card's overflow cannot clip the flight).
      el.style.left = (startCX - 42) + "px";
      el.style.top = rect.top + "px";
      document.body.appendChild(el);
      const w = el.offsetWidth || 90;
      // Land on the RIGHT side of the tab strip (Stream rightmost, Classwork
      // just left of it), and keep flying PAST the top edge: the viewport
      // clips the card at the topbar line, so it disappears the instant it
      // touches/crosses the top — no fading inside the page.
      const targetCX = vw - 105 - i * 165;
      const dx = (targetCX - w / 2) - (startCX - 42);
      const dy = (-42) - rect.top; // end fully above the top edge -> clipped away there
      const midX = dx * 0.38;
      const midY = dy * 0.52 - 26; // upward bow so the flight arcs like a real flying card
      const anim = el.animate([
        { transform: "translate(0px, 0px) scale(1) rotate(0deg)", opacity: 1, offset: 0 },
        { transform: `translate(${midX}px, ${midY}px) scale(.8) rotate(${i ? 2 : -2}deg)`, opacity: 1, offset: 0.55 },
        { transform: `translate(${dx}px, ${dy}px) scale(.55) rotate(${i ? -3 : 3}deg)`, opacity: 1, offset: 1 },
      ], { duration: 1050, delay: i * 170, easing: "cubic-bezier(.25,.7,.3,1)", fill: "forwards" });
      anim.onfinish = () => el.remove();
      setTimeout(() => el.remove(), 1700 + i * 170); // safety cleanup
    });
  }
  // Update the "Opened X ago" text at the top of the course card
  function updateCardOpenedText(key) {
    const st = pillState.get(key) || {};
    const cached = courseCache[key] || {};
    const openedAt = st.openedAt || cached.openedAt;
    const pills = document.querySelectorAll(".slidediction-course");
    pills.forEach((pill) => {
      if (pill.dataset.key !== key) return;
      const card = pill.closest('[data-slidediction-card]') || pill.parentElement;
      if (!card) return;
      let openedEl = card.querySelector(".slidediction-opened-top");
      if (openedAt) {
        if (!openedEl) {
          openedEl = document.createElement("div");
          openedEl.className = "slidediction-opened-top";
          if (card.firstChild) card.insertBefore(openedEl, card.firstChild);
          else card.appendChild(openedEl);
        }
        openedEl.textContent = `Opened ${timeAgo(openedAt)}`;
      } else if (openedEl) {
        openedEl.remove();
      }
    });
  }
  async function refreshPill(key, force) {
    const st = pillState.get(key) || {};
    if (st.busy) return;
    if (!force && st.at && Date.now() - st.at < 60000) return;
    st.at = Date.now();
    const cached = courseCache[key] || {};
    if (cached.openedAt) st.openedAt = cached.openedAt;
    pillState.set(key, st);
    document.querySelectorAll(".slidediction-course").forEach((p) => { if (p.dataset.key === key) paintPill(p, st); });
    updateCardOpenedText(key);
  }
  function ensurePill(card, info) {
    if (getComputedStyle(card).position === "static") card.style.position = "relative";
    let pill = card.querySelector(".slidediction-course");
    if (pill && pill.dataset.key !== info.key) { pill.remove(); pill = null; }
    if (!pill) {
      pill = document.createElement("button");
      pill.type = "button";
      pill.className = "slidediction-course";
      pill.dataset.key = info.key;
      pill.innerHTML = '<span class="i"></span><span class="t">Open</span>';
      pill.addEventListener("click", async (e) => {
        e.preventDefault(); e.stopPropagation();
        const st = pillState.get(info.key) || {};
        if (st.busy) return;
        st.busy = true;
        pillState.set(info.key, st);
        setPillStage(pill, st, "Opening…");
        const now = Date.now();
        st.openedAt = now;
        courseCache[info.key] = { ...(courseCache[info.key] || {}), key: info.key, openedAt: now };
        try { chrome.storage.local.set({ courseCache }); } catch (_) {}
        updateCardOpenedText(info.key);
        flyTabsToTabBar(pill);
        const urls = courseUrls(info.key);
        const opened = await send({ type: "openTabs", urls: [urls.stream, urls.classwork] });
        st.busy = false; st.stageText = ""; st.doneFlash = !!(opened && opened.ok);
        pillState.set(info.key, st); paintPill(pill, st);
        if (opened && opened.ok) {
          notifyUser(`✓ Opened "${info.name || "course"}" — Stream and Classwork tabs ↑`, "success");
        } else if (opened && opened.error) {
          notifyUser(opened.error, "error");
        }
        clearTimeout(st._flashTimer);
        st._flashTimer = setTimeout(() => {
          st.doneFlash = false;
          pillState.set(info.key, st); paintPill(pill, st);
        }, 2400);
      }, true);
      card.appendChild(pill);
    }
    // Auto-detect: if we're on this course's stream/classwork page, update openedAt
    const here = location.pathname;
    const urls = courseUrls(info.key);
    if (here === urls.stream || here === urls.classwork || here.startsWith(urls.classwork + "/")) {
      const cached = courseCache[info.key] || {};
      if (!cached.openedAt) {
        cached.openedAt = Date.now();
        courseCache[info.key] = cached;
        try { chrome.storage.local.set({ courseCache }); } catch (_) {}
      }
    }
    // Mark card for easy finding
    card.dataset.slidedictionCard = info.key;
    paintPill(pill, pillState.get(info.key));
    updateCardOpenedText(info.key);
    return pill;
  }
  function decorateHome() {
    if (!isHome()) return;
    document.querySelectorAll('a[href*="/c/"]').forEach((a) => {
      // Per-card isolation: one bad/hour card must never stop pills on later cards.
      try {
        const u = coursePath(a);
        const m = u && u.pathname.match(COURSE_RE);
        if (!m) return;
        const card = findCard(a, m[2]);
        if (!card) return;
        const info = homeCourseInfo(card, a);
        cacheCourse(info);
        const pill = ensurePill(card, info);
        if (pill) refreshPill(info.key, false);
      } catch (e) {
        console.warn("Slide Diction: decorateHome card failed (skipping it)", e);
      }
    });
  }

  // ------------------------------------------------------------------ "Download all in this topic" (Classwork only)
  function topicHeadings() {
    const key = courseKeyFromUrl();
    if (!key || sectionFromUrl() !== "classwork") return [];
    const course = courseCache[key] || {};
    const skip = new Set(["classwork", "stream", "people", "grades", "to-do", "home"]);
    if (course.name) skip.add(course.name.toLowerCase());
    return [...document.querySelectorAll('h2,h3,[role="heading"]')]
      .map((el) => ({ el, text: (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim(), rect: el.getBoundingClientRect() }))
      .filter((h) => h.rect.width > 0 && h.rect.height > 0 && h.text && h.text.length <= 80 && !skip.has(h.text.toLowerCase()));
  }
  function itemsUnderTopic(heads, idx) {
    const h = heads[idx];
    const seen = new Map();
    document.querySelectorAll("a[href]").forEach((a) => {
      const info = parse(a);
      if (!info || seen.has(info.id)) return;
      if (!isTrulyVisible(a)) return; // collapsed/hidden or not rendered
      // Owns-by-structure (same container as its heading), vertical partition as
      // fallback - stable while scrolling, unlike raw heading-rect ranges which
      // drift when Classroom re-renders rows (the count used to flicker 9/10).
      if (headingForElement(a, heads) !== h) return;
      seen.set(info.id, { ...info, title: titleOf(a), topic: h.text, a });
    });
    return [...seen.values()];
  }
  // Is this topic heading currently expanded/opened? Classroom marks its collapsible
  // topic rows with aria-expanded on the heading or a nearby toggle/button. When no
  // such marker exists, fall back to "expanded" = file links are visibly rendered
  // under it (a collapsed topic hides them). Returns true/false, or null if unknown.
  function isTrulyVisible(el) {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    if (!el.getClientRects().length) return false;
    let cur = el;
    for (let i = 0; i < 12 && cur && cur !== document.body; i++, cur = cur.parentElement) {
      if (cur.getAttribute && cur.getAttribute("aria-hidden") === "true") return false;
      const cs = getComputedStyle(cur);
      if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) === 0) return false;
      const cr = cur.getBoundingClientRect();
      if ((cs.overflowY === "hidden" || cs.overflow === "hidden") && cr.height < 4) return false;
      if ((cs.overflowX === "hidden" || cs.overflow === "hidden") && cr.width < 4) return false;
    }
    return true;
  }
  function topicExpanded(h) {
    if (h.el && h.el.hasAttribute && h.el.hasAttribute("aria-expanded") && !h.el.hasAttribute("aria-haspopup")) {
      return h.el.getAttribute("aria-expanded") === "true";
    }
    if (h.el && h.el.querySelector) {
      const inner = h.el.querySelector('[aria-expanded]:not([aria-haspopup])');
      if (inner) return inner.getAttribute("aria-expanded") === "true";
    }
    let el = h.el ? h.el.parentElement : null;
    for (let i = 0; i < 4 && el; i++, el = el.parentElement) {
      if (el.hasAttribute && el.hasAttribute("aria-expanded") && !el.hasAttribute("aria-haspopup")) {
        return el.getAttribute("aria-expanded") === "true";
      }
      const toggle = [...el.children].find((ch) => ch.hasAttribute && ch.hasAttribute("aria-expanded") && !ch.hasAttribute("aria-haspopup"));
      if (toggle) return toggle.getAttribute("aria-expanded") === "true";
    }
    return null;
  }
  function cleanDropdownTitle(raw) {
    const t = String(raw || "").replace(/\s+/g, " ").trim();
    if (!t || t.length < 2) return "";
    if (/^(?:more_vert|assignment|assignment_turned_in|quiz|question_answer|book|description|article|folder|expand_more|expand_less|more options|view material|view assignment|view instructions|attachments?|download all.*)$/i.test(t)) return "";
    if (/^(?:edited|posted|due|created|no due date|assigned|turned in|graded|missing|unsubmitted|returned|done|done late)\b/i.test(t)) return "";
    if (/^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\s+\d+/i.test(t)) return "";
    if (/^\d{1,2}:\d{2}\s*(?:am|pm)?$/i.test(t)) return "";
    return t;
  }
  function isIconNode(el) {
    return !!(el && el.closest && el.closest('svg,.material-icons,.material-icons-outlined,.material-symbols-outlined,.google-material-icons'));
  }
  function extractDropdownHeader(box, firstAnchorTop) {
    const scope = (box && box.closest && box.closest('li,[data-stream-item-id]')) || box;
    if (!scope) return "this section";
    const headingEls = scope.querySelectorAll('h3,h4,[role="heading"],[aria-expanded="true"]:not([aria-haspopup])');
    for (const h of headingEls) {
      if (h.closest("a[href]") || h.closest(".slidediction-topic-all") || h.closest(".slidediction-dl")) continue;
      const hr = h.getBoundingClientRect();
      if (!hr.height || hr.top > firstAnchorTop + 6) continue;
      const w = document.createTreeWalker(h, NodeFilter.SHOW_TEXT);
      let n;
      while ((n = w.nextNode())) {
        const el = n.parentElement;
        if (!el || isIconNode(el) || el.closest("a[href]")) continue;
        const t = cleanDropdownTitle(n.nodeValue);
        if (t) return t.slice(0, 56);
      }
      const al = String(h.getAttribute("aria-label") || "").replace(/^(?:expand|collapse|open|close)\s+/i, "").replace(/,\s*(?:due|posted|edited)\b.*$/i, "");
      const alt = cleanDropdownTitle(al);
      if (alt) return alt.slice(0, 56);
    }
    const lines = [];
    const w = document.createTreeWalker(scope, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) {
      const el = n.parentElement;
      if (!el || isIconNode(el) || el.closest("a[href]") || el.closest(".slidediction-topic-all") || el.closest(".slidediction-dl")) continue;
      const r = el.getBoundingClientRect();
      if (!r.height || r.bottom > firstAnchorTop + 6) continue;
      if (el.closest('[aria-hidden="true"]') && r.width <= 28 && r.height <= 28) continue;
      const t = cleanDropdownTitle(n.nodeValue);
      if (t && lines[lines.length - 1] !== t) lines.push(t);
    }
    return (lines[0] || "this section").slice(0, 56);
  }
  function findDropdownBox(a) {
    let el = a.parentElement;
    for (let i = 0; i < 18 && el && el !== document.body; i++, el = el.parentElement) {
      if (el.matches('main,[role="main"],ul,ol')) break;
      if (el.querySelector("h2")) break;
      if (el.matches('li,[data-stream-item-id]')) return el;
      const toggles = [...el.querySelectorAll('[aria-expanded="true"]:not([aria-haspopup])')]
        .filter((t) => !t.closest("a[href]"));
      if (el.matches('[role="listitem"]') && toggles.length === 1) return el;
      if (toggles.length === 1 && el.getBoundingClientRect().top < a.getBoundingClientRect().top - 22 && !el.closest('li,[data-stream-item-id]')) {
        return el;
      }
    }
    return null;
  }
  function findMountTarget(box, firstAnchor) {
    let container = box;
    let drawer = firstAnchor;
    while (drawer && drawer.parentElement && drawer.parentElement !== container) {
      drawer = drawer.parentElement;
    }
    while (container.children.length === 1 && drawer === container.firstElementChild && drawer.children.length >= 2) {
      container = drawer;
      drawer = firstAnchor;
      while (drawer && drawer.parentElement && drawer.parentElement !== container) {
        drawer = drawer.parentElement;
      }
    }
    let scrollEl = null;
    let cur = firstAnchor.parentElement;
    while (cur && cur !== container) {
      const cs = getComputedStyle(cur);
      if (cs.overflowY === "auto" || cs.overflowY === "scroll") { scrollEl = cur; break; }
      cur = cur.parentElement;
    }
    if (scrollEl && scrollEl !== drawer && scrollEl.parentElement) {
      return { mode: "before", ref: scrollEl };
    }
    if (drawer && drawer.parentElement === container) {
      const dcs = getComputedStyle(drawer);
      if (dcs.overflowY === "auto" || dcs.overflowY === "scroll") {
        return { mode: "before", ref: drawer };
      }
      return { mode: "prepend", ref: drawer };
    }
    return { mode: "prepend", ref: box };
  }
  function findExpandedDropdowns() {
    if (sectionFromUrl() !== "classwork") return [];
    const groups = new Map();
    document.querySelectorAll("a[href]").forEach((a) => {
      const info = parse(a);
      if (!info || !isTrulyVisible(a)) return;
      const box = findDropdownBox(a);
      if (!box) return;
      let g = groups.get(box);
      if (!g) { g = { box, map: new Map() }; groups.set(box, g); }
      if (!g.map.has(info.id)) g.map.set(info.id, { ...info, title: titleOf(a), a });
    });
    const out = [];
    groups.forEach(({ box, map }) => {
      const items = [...map.values()].sort((x, y) => x.a.getBoundingClientRect().top - y.a.getBoundingClientRect().top);
      if (!items.length) return;
      const firstAnchor = items[0].a;
      const dropTitle = extractDropdownHeader(box, firstAnchor.getBoundingClientRect().top);
      const outerTopic = topicOf(box, "");
      const boxId = box.dataset.sdBoxId || (box.dataset.sdBoxId = box.dataset.streamItemId || ("sd" + (window.__sdBoxSeq = (window.__sdBoxSeq || 0) + 1)));
      items.forEach((it) => { it.topic = outerTopic || (dropTitle !== "this section" ? dropTitle : ""); });
      out.push({ box, items, dropTitle, outerTopic, firstAnchor, key: boxId });
    });
    return out;
  }
  function decorateDropdowns() {
    const groups = findExpandedDropdowns();
    const activeKeys = new Set(groups.map((g) => g.key));
    const coveredIds = new Set();
    document.querySelectorAll(".slidediction-dropdown-all").forEach((b) => {
      if (b.dataset.state === "busy") return;
      if (!activeKeys.has(b.dataset.dropKey)) b.remove();
    });
    groups.forEach((g) => {
      g.items.forEach((it) => coveredIds.add(it.id));
      const mount = findMountTarget(g.box, g.firstAnchor);
      let b = [...document.querySelectorAll(".slidediction-dropdown-all")]
        .find((x) => x.dataset.dropKey === g.key && g.box.contains(x)) || null;
      const label = `Download all in “${g.dropTitle}” (${g.items.length})`;
      if (b) {
        if (b.dataset.state !== "busy" && b.dataset.state !== "done") {
          b.querySelector(".t").textContent = label;
        }
        return;
      }
      b = document.createElement("button");
      b.type = "button";
      b.className = "slidediction-topic-all slidediction-dropdown-all";
      b.dataset.topic = `drop:${g.key}`;
      b.dataset.dropKey = g.key;
      b.title = "Download all files in this dropdown into Slide Diction";
      b.innerHTML = '<span class="i">' + ICON + '</span><span class="t"></span>';
      b.querySelector(".t").textContent = label;
      b.addEventListener("click", async (e) => {
        e.preventDefault(); e.stopPropagation();
        if (b.dataset.state === "busy") return;
        const freshGroup = findExpandedDropdowns().find((x) => x.key === g.key);
        const chosen = freshGroup ? freshGroup.items : g.items;
        const list = chosen.map(({ a: _a, ...rest }) => rest);
        if (!list.length) return;
        const course = courseInfoOnPage() || courseCache[courseKeyFromUrl()] || { key: courseKeyFromUrl() };
        b.dataset.state = "busy";
        b.querySelector(".i").innerHTML = '<span class="spin"></span>';
        b.querySelector(".t").textContent = `Downloading 0% (0/${list.length})…`;
        const res = await send({
          type: "downloadTopic",
          topic: g.outerTopic || g.dropTitle,
          progressKey: `drop:${g.key}`,
          items: list,
          course,
          section: "classwork",
        }, 3600000);
        b.dataset.state = res && res.ok ? "done" : "fail";
        b.querySelector(".t").textContent = res && res.ok
          ? (res.queued
            ? `✓ ${res.done}/${res.total} saved to Downloads — open Slide Diction to add them${res.failed ? ` · ${res.failed} failed` : ""}`
            : `✓ ${res.done}/${res.total} downloaded${res.skipped ? ` · ${res.skipped} already had` : ""}${res.failed ? ` · ${res.failed} failed` : ""}`)
          : (res && res.error) || "Download failed — try again";
        if (!res || !res.ok) notifyUser((res && res.error) || "Download failed — try again.", "error");
        else if (res.queued) notifyUser("Slide Diction is not open — files saved to Downloads. Open Slide Diction and they will be added to your course automatically.", "info");
        if (res && res.ok) {
          try {
            const rr = await chrome.storage.local.get("sdDownloadedIds");
            downloadedSet = new Set(rr && Array.isArray(rr.sdDownloadedIds) ? rr.sdDownloadedIds : []);
          } catch (_) {}
          document.querySelectorAll(".slidediction-dl[data-file-id]").forEach(markKnown);
          setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 4500);
          setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 12000);
        }
        clearTimeout(b._reset);
        b._reset = setTimeout(() => {
          b.dataset.state = "";
          b.querySelector(".i").innerHTML = ICON;
          const fg = findExpandedDropdowns().find((x) => x.key === g.key);
          b.querySelector(".t").textContent = `Download all in “${g.dropTitle}” (${fg ? fg.items.length : list.length})`;
        }, 10000);
        refreshChip();
      }, true);
      if (mount.mode === "before" && mount.ref && mount.ref.parentElement) {
        mount.ref.parentElement.insertBefore(b, mount.ref);
      } else if (mount.ref) {
        mount.ref.prepend(b);
      }
    });
    return coveredIds;
  }
  function visibleClassworkItems(coveredIds) {
    const seen = new Map();
    document.querySelectorAll("a[href]").forEach((a) => {
      const info = parse(a);
      if (!info || seen.has(info.id) || (coveredIds && coveredIds.has(info.id))) return;
      if (!isTrulyVisible(a)) return;
      seen.set(info.id, { ...info, title: titleOf(a), topic: topicOf(a, ""), a });
    });
    return [...seen.values()];
  }
  function decoratePageDownloadAll(hasTopicBtns, coveredIds) {
    const key = courseKeyFromUrl();
    const sec = sectionFromUrl();
    let existing = document.querySelector(".slidediction-page-all");
    if (!key || sec !== "classwork") {
      if (existing && existing.dataset.state !== "busy") existing.remove();
      return;
    }
    const host = [...document.querySelectorAll('main,[role="main"]')]
      .find((el) => { const r = el.getBoundingClientRect(); return r.width > 100 && r.height > 80; })
      || document.querySelector('main,[role="main"]') || document.body;
    if (existing && (!existing.isConnected || !host.contains(existing))) {
      if (existing.dataset.state !== "busy") { existing.remove(); existing = null; }
    }
    const items = visibleClassworkItems(coveredIds);
    const needBar = !hasTopicBtns && items.length > 0;
    if (!needBar) {
      if (existing && existing.dataset.state !== "busy") existing.remove();
      return;
    }
    const label = `Download all in Classwork (${items.length})`;
    if (existing) {
      if (existing.dataset.state !== "busy" && existing.dataset.state !== "done") {
        existing.querySelector(".t").textContent = label;
      }
      return;
    }
    const b = document.createElement("button");
    b.type = "button";
    b.className = "slidediction-topic-all slidediction-page-all";
    b.dataset.topic = "__sd_page_all__";
    b.style.margin = "12px 16px";
    b.innerHTML = '<span class="i">' + ICON + '</span><span class="t"></span>';
    b.querySelector(".t").textContent = label;
    b.addEventListener("click", async (e) => {
      e.preventDefault(); e.stopPropagation();
      if (b.dataset.state === "busy") return;
      const fresh = visibleClassworkItems(coveredIds);
      const chosen = fresh.length ? fresh : items;
      const list = chosen.map(({ a: _a, ...rest }) => rest);
      if (!list.length) return;
      const course = courseInfoOnPage() || courseCache[key] || { key };
      b.dataset.state = "busy";
      b.querySelector(".i").innerHTML = '<span class="spin"></span>';
      b.querySelector(".t").textContent = `Downloading 0% (0/${list.length})…`;
      const res = await send({ type: "downloadTopic", topic: "__sd_page_all__", items: list, course, section: "classwork" }, 3600000);
      b.dataset.state = res && res.ok ? "done" : "fail";
      b.querySelector(".t").textContent = res && res.ok
        ? (res.queued
          ? `✓ ${res.done}/${res.total} saved to Downloads — open Slide Diction to add them${res.failed ? ` · ${res.failed} failed` : ""}`
          : `✓ ${res.done}/${res.total} downloaded${res.skipped ? ` · ${res.skipped} already had` : ""}${res.failed ? ` · ${res.failed} failed` : ""}`)
        : (res && res.error) || "Download failed — try again";
      if (!res || !res.ok) notifyUser((res && res.error) || "Download failed — try again.", "error");
      if (res && res.ok) {
        try {
          const rr = await chrome.storage.local.get("sdDownloadedIds");
          downloadedSet = new Set(rr && Array.isArray(rr.sdDownloadedIds) ? rr.sdDownloadedIds : []);
        } catch (_) {}
        document.querySelectorAll(".slidediction-dl[data-file-id]").forEach(markKnown);
        setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 2500);
        setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 6000);
      }
      clearTimeout(b._reset);
      b._reset = setTimeout(() => {
        b.dataset.state = "";
        b.querySelector(".i").innerHTML = ICON;
        const cur = visibleClassworkItems(coveredIds).length || list.length;
        b.querySelector(".t").textContent = `Download all in Classwork (${cur})`;
      }, 10000);
      refreshChip();
    }, true);
    host.prepend(b);
  }
  // Highest file count seen per topic this session. Classroom virtualises long
  // topic lists (rows render/unrender while scrolling), so a live recount flickers
  // 9 -> 10 -> 9 even though the topic holds 11 files. The shown count only grows
  // while the topic stays open; it resets when the topic is collapsed.
  const topicCountMax = new Map();
  function decorateTopics() {
    const coveredIds = decorateDropdowns();
    const heads = topicHeadings();
    // Remove Download-all buttons whose topic collapsed (or vanished): the button is
    // shown ONLY while its topic dropdown is open. A download already running is
    // left alone so its progress/result stays visible until it finishes.
    document.querySelectorAll(".slidediction-topic-all").forEach((b) => {
      if (b.dataset.state === "busy") return;
      const hi = heads.findIndex((x) => x.text === b.dataset.topic);
      if (b.classList.contains("slidediction-dropdown-all") || b.classList.contains("slidediction-page-all")) return;
      const curItems = hi >= 0 ? itemsUnderTopic(heads, hi).filter((it) => !coveredIds.has(it.id)) : [];
      if (hi < 0 || !curItems.length) { b.remove(); topicCountMax.delete(b.dataset.topic); return; }
    });
    heads.forEach((h, idx) => {
      const items = itemsUnderTopic(heads, idx).filter((it) => !coveredIds.has(it.id));
      const expanded = topicExpanded(h);
      if (expanded === false && !items.length) { topicCountMax.delete(h.text); return; }
      if (!items.length) return;
      const shown = Math.max(topicCountMax.get(h.text) || 0, items.length);
      topicCountMax.set(h.text, shown);
      // Own line UNDER the topic heading (after the heading element, before files).
      // We wrap the heading in a flex column so the button sits below it without
      // touching Classroom's file list. Only done once per heading.
      let row = h.el.parentElement;
      if (row && !row.dataset.slidedictionWrapped) {
        row.style.display = "flex";
        row.style.flexDirection = "column";
        row.style.alignItems = "flex-start";
        row.style.height = "auto";
        row.style.overflow = "visible";
        row.style.gap = "8px";
        row.dataset.slidedictionWrapped = "1";
      }
      let b = [...document.querySelectorAll(".slidediction-topic-all:not(.slidediction-dropdown-all):not(.slidediction-page-all)")].find((x) => x.dataset.topic === h.text && x.isConnected) || null;
      if (b && b.parentElement !== row) {
        if (row) row.appendChild(b);
        else h.el.after(b);
      }
      if (b) {
        if (b.dataset.state !== "busy" && b.dataset.state !== "done") {
          b.querySelector(".t").textContent = `Download all in “${h.text}” (${shown})`;
        }
        return;
      }
      b = document.createElement("button");
      b.type = "button";
      b.className = "slidediction-topic-all";
      b.dataset.topic = h.text;
      b.title = "Download every file in this opened topic, one after another, into Slide Diction (the course is added automatically)";
      b.innerHTML = '<span class="i">' + ICON + '</span><span class="t"></span>';
      b.querySelector(".t").textContent = `Download all in “${h.text}” (${shown})`;
      b.addEventListener("click", async (e) => {
        e.preventDefault(); e.stopPropagation();
        if (b.dataset.state === "busy") return;
        const hs = topicHeadings();
        const hi = hs.findIndex((x) => x.text === h.text);
        const fresh = hi >= 0 ? itemsUnderTopic(hs, hi) : [];
        const chosen = fresh.length ? fresh : items;
        const list = chosen.map(({ a: _a, ...rest }) => rest); // strip DOM refs: only plain data can be sent to the background worker
        const course = courseInfoOnPage() || courseCache[courseKeyFromUrl()] || { key: courseKeyFromUrl() };
        b.dataset.state = "busy";
        b.querySelector(".i").innerHTML = '<span class="spin"></span>';
        b.querySelector(".t").textContent = `Downloading 0/${list.length}…`;
        const res = await send({ type: "downloadTopic", topic: h.text, items: list, course, section: "classwork" }, 3600000);
        b.dataset.state = res && res.ok ? "done" : "fail";
        b.querySelector(".t").textContent = res && res.ok
          ? (res.queued
            ? `✓ ${res.done}/${res.total} saved to Downloads — open Slide Diction to add them${res.failed ? ` · ${res.failed} failed` : ""}`
            : `✓ ${res.done}/${res.total} downloaded${res.skipped ? ` · ${res.skipped} already had` : ""}${res.failed ? ` · ${res.failed} failed` : ""}`)
          : (res && res.error) || "Download failed — try again";
        if (!res || !res.ok) notifyUser((res && res.error) || "Download failed — try again.", "error");
        else if (res.queued) notifyUser("Slide Diction is not open — files saved to Downloads. Open Slide Diction and they will be added to your course automatically.", "info");
        if (res && res.ok) {
          // Pick up the background's per-file downloaded marks so the ticks
          // appear on this page right away (and survive reloads via loadCache).
          try {
            const rr = await chrome.storage.local.get("sdDownloadedIds");
            downloadedSet = new Set(rr && Array.isArray(rr.sdDownloadedIds) ? rr.sdDownloadedIds : []);
          } catch (_) {}
          document.querySelectorAll(".slidediction-dl[data-file-id]").forEach(markKnown);
          // Same waiting→imported flip as single downloads, a bit later
          // because a whole topic imports file by file.
          setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 8000);
          setTimeout(() => refreshKnown(courseKeyFromUrl(), true), 20000);
        }
        clearTimeout(b._reset);
        b._reset = setTimeout(() => {
          b.dataset.state = "";
          b.querySelector(".i").innerHTML = ICON;
          b.querySelector(".t").textContent = `Download all in “${h.text}” (${Math.max(list.length, topicCountMax.get(h.text) || 0)})`;
        }, 12000);
        refreshChip();
      }, true);
      if (row) row.appendChild(b);
      else h.el.after(b);
    });
    decoratePageDownloadAll(document.querySelectorAll(".slidediction-topic-all:not(.slidediction-page-all)").length > 0, coveredIds);
  }
  chrome.runtime.onMessage.addListener((msg) => {
    if (!msg || msg.type !== "topicProgress") return;
    document.querySelectorAll(".slidediction-topic-all").forEach((b) => {
      if (b.dataset.topic !== msg.topic || b.dataset.state !== "busy") return;
      const pct = msg.total ? Math.round((msg.done / msg.total) * 100) : 0; b.querySelector(".t").textContent = msg.name ? `${pct}% (${msg.done}/${msg.total}): ${msg.name}` : `Downloading ${pct}% (${msg.done}/${msg.total})…`;
    });
  });

  // ------------------------------------------------------------------ home banner (eye-catching Slide Diction presence)
  let bannerDismissed = false;
  function ensureBanner() {
    const existing = document.querySelector(".slidediction-banner");
    if (!isHome() || bannerDismissed) { if (existing) existing.remove(); return; }
    if (existing) return;
    const b = document.createElement("div");
    b.className = "slidediction-banner";
    b.innerHTML = '<span class="logo">Slide Diction</span>'
      + '<span class="msg">Files go into the <b>Slide Diction</b> app — even before you open it (they wait in Downloads and are added when you open Slide Diction): open a course, then click the green &darr; beside <b>one file</b> — or <b>Download all</b> under an opened Classwork dropdown. Already-added files show a green tick.</span>'
      + '<button type="button" class="x" aria-label="Hide Slide Diction banner">&times;</button>';
    b.querySelector(".x").addEventListener("click", (e) => {
      e.preventDefault(); e.stopPropagation();
      bannerDismissed = true; b.remove();
    });
    const host = document.querySelector('main,[role="main"]') || document.body;
    host.prepend(b);
  }

  // ------------------------------------------------------------------ first-run connect wizard (pairing)
  // Shown once (until paired): asks the user to open Slide Diction; on the
  // first successful answer the extension learns — and remembers — where the
  // software is installed and where its inbox folder is.
  let pairBox = null, pairChecked = false;
  function showPairConnected(pairing) {
    if (!pairBox || !pairing) return;
    pairBox.dataset.connected = "1";
    const st = pairBox.querySelector(".sd-pair-status");
    if (st) st.textContent = `Connected ✓\nSlide Diction location: ${pairing.installPath || pairing.exePath || "found"}\nFiles wait in: ${pairing.inboxPath || "its inbox folder"}\nFrom now on downloads are added automatically — even while Slide Diction is closed.`;
    const checkBtn = pairBox.querySelector(".sd-pair-check");
    if (checkBtn) checkBtn.style.display = "none";
    // No buttons at all once connected: the box disappears on its own.
    setTimeout(() => { if (pairBox) { pairBox.remove(); pairBox = null; } }, 1800);
  }
  async function ensurePairWizard() {
    if (pairBox || pairChecked) return;
    pairChecked = true;
    let stored = {};
    try { stored = await chrome.storage.local.get(["sdPairing"]); } catch (_) {}
    if (stored.sdPairing && (stored.sdPairing.installPath || stored.sdPairing.inboxPath)) return; // already connected
    // Mandatory first-time setup: there is deliberately NO dismiss button.
    // The box stays until Slide Diction actually answers a Check now, and
    // downloads/course queueing are blocked until pairing has happened.
    pairBox = document.createElement("div");
    pairBox.className = "slidediction-pairbox";
    pairBox.innerHTML = '<div class="sd-pair-title">Connect Slide Diction <span>(one-time setup)</span></div>'
      + '<div class="sd-pair-text">This extension only works together with the <b>Slide Diction</b> app on this computer, so connecting is required before you can download.</div>'
      + '<div class="sd-pair-steps"><b>1.</b> Open the Slide Diction app on this computer.<br><b>2.</b> Come back to this browser page and click the green “Check now” button in THIS box (it is in your web browser, not inside the Slide Diction app) — the extension will find where Slide Diction is installed and where its files go, and remember it.</div>'
      + '<div class="sd-pair-status">Waiting… open the Slide Diction app, then click “Check now” in this box.</div>'
      + '<div class="sd-pair-actions"><button type="button" class="sd-pair-check">Check now</button></div>';
    document.body.appendChild(pairBox);
    pairBox.querySelector(".sd-pair-check").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      const st = pairBox.querySelector(".sd-pair-status");
      btn.disabled = true;
      if (st) st.textContent = "Looking for Slide Diction… keep the app open — this can take a few seconds while it starts.";
      const r = await send({ type: "pair" }, 40000);
      btn.disabled = false;
      if (r && r.ok) showPairConnected(r.pairing);
      else if (st) st.textContent = (r && r.hostMissing)
        ? "Desktop app bridge not detected yet. Download All (.zip) to update app.py and slidediction.py, open Slide Diction, then click “Check now” again."
        : "Slide Diction not found yet. Open the Slide Diction app, wait for it to finish opening, then click “Check now” in this box again.";
    });
  }

  // ------------------------------------------------------------------ status chip (is Slide Diction open?)
  let chip = null;
  function ensureChip() {
    if (chip) return;
    chip = document.createElement("div");
    chip.className = "slidediction-chip";
    chip.dataset.on = "0";
    chip.title = "Slide Diction checks itself: if the app is open, Download sends the file straight into Slide Diction. If it is closed, the buttons say \"Slide Diction not opened\" and nothing is downloaded.";
    chip.innerHTML = '<span class="logo">Slide Diction</span><span class="d"></span><span class="s">checking…</span>';
    document.body.appendChild(chip);
    refreshChip();
    // No own interval here: checkSlidedictionStatus() (every 2.5s) also updates the chip.
  }
  async function refreshChip() {
    if (!chip || statusInFlight) return;
    statusInFlight = true;
    try {
      const s = await send({ type: "status" });
      applyAppStatus(!!(s && s.app), !!(s && s.closed));
    } finally { statusInFlight = false; }
  }

  // ------------------------------------------------------------------ start
  let timer = null;
  function decorateAll() {
    try {
      autoDetectCourseVisit(); // runs on every page (home, stream, classwork)
      // No detection box/chip any more: files and courses are added
      // automatically whether the app is open or not, so they are just noise.
      ensureBanner();
      decorateFiles();
      decorateTopics();
      decorateHome();
      if (courseKeyFromUrl()) courseInfoOnPage();
    } catch (e) {
      console.warn("Slide Diction: decorate failed (will retry)", e);
    }
  }
  // ---- app-status hysteresis -------------------------------------------
  // A single timed-out poll (app momentarily busy translating) must NOT flip
  // the UI to "not running" — that read as random auto-disconnections. Only
  // a definitive "closed" answer (connection refused, from the background)
  // flips immediately; soft failures need 3 in a row; one success resets.
  let statusInFlight = false;
  let statusSoftFails = 0;
  function applyAppStatus(on, hardClosed) {
    if (on) {
      statusSoftFails = 0;
    } else if (hardClosed) {
      statusSoftFails = 0;
    } else {
      statusSoftFails++;
      if (statusSoftFails < 3) return; // keep showing the last confirmed state
    }
    updateDetectingBox(on ? "connected" : "not-running");
    if (chip) {
      chip.dataset.on = on ? "1" : "0";
      chip.querySelector(".s").textContent = on
        ? "Slide Diction open ✓ — click ⬇ on one file, or Download all under a topic"
        : "Slide Diction not opened — downloads are saved and added later";
    }
  }
  async function checkSlidedictionStatus() {
    if (statusInFlight) return; // one check at a time; never pile up hanging polls
    statusInFlight = true;
    try {
      const s = await send({ type: "status" });
      applyAppStatus(!!(s && s.app), !!(s && s.closed));
      // If the pairing wizard is open and the app just appeared, connect automatically.
      if (s && s.app && pairBox && !pairBox.dataset.connected) {
        const r = await send({ type: "pair" }, 40000);
        if (r && r.ok) showPairConnected(r.pairing);
      }
    } finally { statusInFlight = false; }
  }
  let isDecorating = false;
  let sdObserver = null;
  function runDecorateNow() {
    if (isDecorating) return;
    isDecorating = true;
    try {
      decorateAll();
    } finally {
      if (sdObserver) sdObserver.takeRecords();
      isDecorating = false;
    }
  }
  const schedule = () => { clearTimeout(timer); timer = setTimeout(runDecorateNow, 65); };
  (async () => {
    await loadCache();
    sdObserver = new MutationObserver((muts) => {
      if (isDecorating) return;
      let removedOurs = false;
      let hasRelevant = false;
      for (const m of muts) {
        const t = m.target;
        if (t && t.closest && (t.closest(".slidediction-dual-dock") || t.closest(".slidediction-chip") || t.closest(".slidediction-toast") || t.closest(".slidediction-banner") || t.closest(".slidediction-pairbox"))) continue;
        if (m.type === "childList" && m.removedNodes && m.removedNodes.length) {
          for (const rn of m.removedNodes) {
            if (rn && rn.nodeType === 1 && (
              (rn.classList && (rn.classList.contains("slidediction-dl") || rn.classList.contains("slidediction-dropdown-all")))
              || (rn.querySelector && (rn.querySelector(".slidediction-dl") || rn.querySelector(".slidediction-dropdown-all")))
            )) {
              removedOurs = true;
              break;
            }
          }
          if (removedOurs) break;
        }
        if (m.type === "childList") {
          for (const an of m.addedNodes || []) {
            if (an && an.nodeType === 1 && an.classList && (an.classList.contains("slidediction-dl") || an.classList.contains("slidediction-dropdown-all"))) {
              continue;
            }
            hasRelevant = true;
            break;
          }
          if (!hasRelevant && (m.removedNodes && m.removedNodes.length)) hasRelevant = true;
        } else if (m.type === "attributes") {
          if (t && t.classList && (t.classList.contains("slidediction-dl") || t.classList.contains("slidediction-topic-all") || t.classList.contains("slidediction-course"))) continue;
          hasRelevant = true;
        }
        if (hasRelevant) break;
      }
      if (removedOurs) {
        clearTimeout(timer);
        runDecorateNow();
      } else if (hasRelevant) {
        schedule();
      }
    });
    sdObserver.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["aria-expanded", "hidden", "class", "style"] });
    document.addEventListener("click", (ev) => {
      if (ev.target && ev.target.closest && ev.target.closest('[aria-expanded],li,[data-stream-item-id]')) {
        setTimeout(runDecorateNow, 80);
        setTimeout(runDecorateNow, 260);
      }
    }, true);
    runDecorateNow();
    send({ type: "hello" });
    ensurePairWizard(); // first-run connect popup (once, until paired)
    // Initial status check: show "detecting…" (spinning) until the first answer,
    // never a false "not running" flash.
    updateDetectingBox("checking");
    await checkSlidedictionStatus();
    // Periodic status check (fast local HTTP now, so 2.5s polling is cheap and
    // opening the app is noticed within ~2.5s at worst).
    setInterval(checkSlidedictionStatus, 2500);
    // Instant recheck when the user comes back to this tab/window (e.g. after
    // launching Slide Diction) instead of waiting for the next poll.
    document.addEventListener("visibilitychange", () => { if (!document.hidden) checkSlidedictionStatus(); });
    window.addEventListener("focus", () => checkSlidedictionStatus());
    // Belt and braces: Classroom sometimes swaps list rows without a childList mutation we
    // can rely on (virtualised rows recycled while scrolling past ~20 files). A light
    // periodic sweep guarantees a wiped icon comes back within a few seconds.
    setInterval(() => { if (!document.hidden) runDecorateNow(); }, 3000);
  })();
};

// Start only after the user has agreed to the data notice in the popup, and clear ticks on Restart Extension.
(() => {
  let started = false;
  const start = () => { if (!started) { started = true; slideDictionMain(); } };
  chrome.storage.local.get("sdConsent").then((r) => { if (r.sdConsent) start(); });
  chrome.storage.onChanged.addListener((ch, area) => {
    if (area !== "local") return;
    if (ch.sdConsent && ch.sdConsent.newValue) start();
    if (ch.sdRestartNonce) {
      document.querySelectorAll(".slidediction-dl.is-added, .slidediction-dl[data-state='done']").forEach((btn) => {
        btn.classList.remove("is-added");
        btn.dataset.state = "";
        btn.dataset.iconKind = "";
      });
    }
  });
})();
