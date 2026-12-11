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
//    extension asks the app at 127.0.0.1:47831 (/state). If the app is CLOSED, the
//    Download buttons do not download anything: they say "Slide Diction not opened".
(() => {
  if (window.__slidedictionV3) return;
  window.__slidedictionV3 = true;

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

  function send(msg) {
    return new Promise((resolve) => {
      try { chrome.runtime.sendMessage(msg, (res) => { void chrome.runtime.lastError; resolve(res || null); }); }
      catch (_) { resolve(null); } // extension was reloaded: this old script is orphaned
    });
  }

  // Visible in-page message (e.g. "Slide Diction not opened") - a tooltip alone is too easy to miss.
  // type: "error" (red), "success" (green), "info" (blue), default (dark grey)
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

  // Custom modal for force download confirmation
  function showForceDownloadModal() {
    return new Promise((resolve) => {
      const overlay = document.createElement("div");
      overlay.className = "slidediction-force-modal-overlay";
      const modal = document.createElement("div");
      modal.className = "slidediction-force-modal";
      modal.innerHTML = `
        <div class="force-icon">â¬‡</div>
        <div class="force-title">Slide Diction application is not open</div>
        <div class="force-text">for auto adding. Would you still like to <span class="force-link">force download</span>?</div>
      `;
      overlay.appendChild(modal);
      document.body.appendChild(overlay);
      // Animate in
      requestAnimationFrame(() => {
        overlay.classList.add("show");
        modal.classList.add("show");
      });
      // Click on "force download" text = confirm
      modal.querySelector(".force-link").addEventListener("click", () => {
        closeModal(true);
      });
      // Click overlay background = cancel
      overlay.addEventListener("click", (e) => {
        if (e.target === overlay) closeModal(false);
      });
      // ESC key = cancel
      const escHandler = (e) => { if (e.key === "Escape") closeModal(false); };
      document.addEventListener("keydown", escHandler);
      function closeModal(result) {
        document.removeEventListener("keydown", escHandler);
        overlay.classList.remove("show");
        modal.classList.remove("show");
        setTimeout(() => { overlay.remove(); resolve(result); }, 200);
      }
    });
  }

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
      if (only.length !== 1 || only[0].id !== id || r.height > 220 || r.width > 560) break;
      card = parent;
    }
    return card;
  }

  // ------------------------------------------------------------------ course info (cache + live scrape)
  let courseCache = {};
  async function loadCache() {
    try { const r = await chrome.storage.local.get("courseCache"); courseCache = (r && r.courseCache) || {}; } catch (_) {}
  }
  function cacheCourse(info) {
    if (!info || !info.key) return;
    const merged = { ...(courseCache[info.key] || {}) };
    for (const k of ["key", "name", "sectionName", "faculty", "photo", "url", "prefix", "lastDownloadAt"]) {
      if (info[k]) merged[k] = info[k];
    }
    courseCache[info.key] = merged;
    try { chrome.storage.local.set({ courseCache }); } catch (_) {}
  }
  const courseKeyFromUrl = () => (location.pathname.match(/\/(?:c|w)\/([^/?#]+)/) || [])[1] || "";
  const sectionFromUrl = () => {
    const key = courseKeyFromUrl();
    if (!key) return "classwork";
    return /^(\/u\/\d+)?\/c\/[^/]+\/?$/.test(location.pathname) ? "stream" : "classwork";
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
      .filter(Boolean);
    let name = (!cached.name || cached.name === "Classroom course") && heads.length ? heads[0] : (cached.name || (heads[0] || ""));
    let sectionName = cached.sectionName || (heads.length > 1 ? heads[1] : "");
    let faculty = cached.faculty || "";
    if (!faculty) {
      const img = document.querySelector('[role="banner"] img[alt], header img[alt]');
      const alt = img ? (img.getAttribute("alt") || "").trim() : "";
      if (alt.length >= 2 && alt.length < 80) faculty = alt;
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
  function markKnown(btn) {
    if (!btn || !btn.dataset.fileId || btn.dataset.state === "busy") return;
    const added = knownSet.has(btn.dataset.fileId);
    btn.classList.toggle("is-added", added);
    btn.title = added ? "Already in Slide Diction" : "Download this ONE file to Slide Diction";
    btn.innerHTML = added ? CHECK : ICON; // tick only, or download icon only - never a stale tick
  }
  async function refreshKnown(key) {
    if (!key || knownBusy) return;
    if (key === knownKey && Date.now() - knownAt < 8000) return;
    knownBusy = true;
    const r = await send({ type: "known", key });
    knownBusy = false;
    if (r && r.app && Array.isArray(r.known)) {
      knownKey = key; knownSet = new Set(r.known); knownAt = Date.now();
      document.querySelectorAll(".slidediction-dl[data-file-id]").forEach(markKnown);
    } else if (key === knownKey || !knownKey) {
      // Slide Diction did not answer (closed, or reinstalled data is unverifiable): a tick we
      // cannot verify must not be shown, so clear all ticks back to download icons.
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
      card.dataset.slidedictionDl = "1"; // hint only, not a skip condition
      if (getComputedStyle(card).position === "static") card.style.position = "relative";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "Slide Diction-dl";
      btn.dataset.fileId = info.id;
      btn.title = "Download this ONE file to Slide Diction";
      btn.setAttribute("aria-label", "Download this file to Slide Diction");
      btn.innerHTML = ICON;
      markKnown(btn);
      btn.addEventListener("click", async (e) => {
        e.preventDefault(); e.stopPropagation();
        if (btn.dataset.state === "busy") return;
        const course = courseInfoOnPage() || courseCache[courseKeyFromUrl()] || { key: courseKeyFromUrl() };
        // Check if Slide Diction is open
        const status = await send({ type: "status" });
        let force = false;
        if (!status || !status.app) {
          // Slide Diction not open - show custom modal for force download
          force = await showForceDownloadModal();
          if (!force) return;
        }
        btn.dataset.state = "busy";
        btn.classList.remove("is-added");
        btn.title = "Downloading this one fileâ€¦";
        btn.innerHTML = '<span class="spin"></span>';
        const res = await send({ type: "downloadSingle", item: { ...info, title: titleOf(a), topic: topicOf(card, course.name) }, course, section: sectionFromUrl(), force });
        if (res && res.ok) {
          knownSet.add(info.id); knownAt = Date.now();
          btn.dataset.state = "done"; btn.innerHTML = CHECK;
          btn.title = res.forced ? "Downloaded (force) â€” open Slide Diction to import" : "Added to Slide Diction";
          setTimeout(() => { btn.dataset.state = ""; markKnown(btn); }, 5000);
        } else if (res && res.duplicate) {
          knownSet.add(info.id);
          btn.dataset.state = "done"; btn.innerHTML = CHECK; btn.title = "Already in Slide Diction";
          setTimeout(() => { btn.dataset.state = ""; markKnown(btn); }, 3500);
        } else {
          btn.dataset.state = "fail";
          btn.title = (res && res.error) || "Download failed â€” try this one file again.";
          btn.innerHTML = ICON;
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
      if (!t || !el || el.closest(".slidediction-course")) continue;
      const r = el.getBoundingClientRect();
      if (!r.height || r.top - top > 140) continue;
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
    const t = headerTexts(card);
    return {
      key: m[2], prefix: m[1] || "", url: u.pathname,
      name: t[0] || "Classroom course",
      sectionName: t.length >= 3 ? t[1] : "",
      faculty: t.length >= 2 ? t[t.length - 1] : "",
      photo: photoOf(card),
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
      + '<div class="detecting-text">Slide Diction detectingâ€¦</div>'
      + '<div class="detecting-sub">Checking if Slide Diction is running</div>'
      + '</div>';
    document.body.appendChild(detectingBox);
  }
  function updateDetectingBox(status) {
    if (!detectingBox) return;
    if (status === "connected") {
      detectingBox.className = "slidediction-detecting connected";
      detectingBox.querySelector(".detecting-text").textContent = "Slide Diction connected âœ“";
      detectingBox.querySelector(".detecting-sub").textContent = "Ready to download files";
      detectingBox.querySelector(".detecting-spinner").style.display = "none";
    } else {
      // "not-running" state: shows spinner while checking, then static "not running"
      detectingBox.className = "slidediction-detecting not-running";
      detectingBox.querySelector(".detecting-text").textContent = "Slide Diction not running";
      detectingBox.querySelector(".detecting-sub").textContent = "Open Slide Diction to enable downloads";
      const spinner = detectingBox.querySelector(".detecting-spinner");
      spinner.style.display = status === "checking" ? "block" : "none";
    }
  }
  // Build stream/classwork URLs for a course key (class ID)
  // Stream: https://classroom.google.com/c/{classId}
  // Classwork: https://classroom.google.com/w/{classId}/t/all
  function courseUrls(key) {
    return { stream: `https://classroom.google.com/c/${key}`, classwork: `https://classroom.google.com/w/${key}/t/all` };
  }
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
    if (st.busy) return { icon: '<span class="spin"></span>', text: "Openingâ€¦" };
    return { icon: "", text: "Open" };
  }
  function paintPill(pill, st) {
    if (!pill) return;
    const { icon, text } = pillText(st);
    pill.dataset.state = st && st.busy ? "busy" : "";
    pill.title = "Open this course's Stream and Classwork pages in new tabs (requires Slide Diction open).";
    const tEl = pill.querySelector(".t"), iEl = pill.querySelector(".i");
    if (tEl && tEl.textContent !== text) tEl.textContent = text;
    if (iEl && iEl.dataset.icon !== icon) { iEl.innerHTML = icon; iEl.dataset.icon = icon; }
  }
  // Update the "Opened X ago" text at the top of the course card
  function updateCardOpenedText(key) {
    const st = pillState.get(key) || {};
    const cached = courseCache[key] || {};
    const openedAt = st.openedAt || cached.openedAt;
    const pills = document.querySelectorAll(".slidediction-course");
    pills.forEach((pill) => {
      if (pill.dataset.key !== key) return;
      const card = pill.closest('[data-Slide Diction-card]') || pill.parentElement;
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
        // Check if PTTBuddy is open
        const status = await send({ type: "status" });
        if (!status || !status.app) {
          notifyUser("Please open Slide Diction first, then click Open.", "error");
          paintPill(pill, st);
          return;
        }
        // Mark as opened IMMEDIATELY so pill shows "Opened just now"
        const now = Date.now();
        st.openedAt = now; st.busy = true;
        if (courseCache[info.key]) {
          courseCache[info.key].openedAt = now;
          try { chrome.storage.local.set({ courseCache }); } catch (_) {}
        }
        pillState.set(info.key, st); paintPill(pill, st);
        // Register this course in Slide Diction (creates card if new)
        const reg = await send({ type: "registerCourse", course: info });
        if (!reg || !reg.ok) {
          notifyUser((reg && reg.error) || "Failed to add course to Slide Diction.", "error");
        }
        // Ask background to open Stream and Classwork in 2 new tabs
        const urls = courseUrls(info.key);
        await send({ type: "openTabs", urls: [urls.stream, urls.classwork] });
        // Done
        st.busy = false;
        pillState.set(info.key, st); paintPill(pill, st);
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
      const u = coursePath(a);
      const m = u && u.pathname.match(COURSE_RE);
      if (!m) return;
      const card = findCard(a, m[2]);
      if (!card) return;
      const info = homeCourseInfo(card, a);
      cacheCourse(info);
      const pill = ensurePill(card, info);
      if (pill) refreshPill(info.key, false);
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
      if (!a.getClientRects().length) return; // collapsed/hidden or not rendered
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
  function topicExpanded(h) {
    const scopes = [];
    let el = h.el;
    for (let i = 0; i < 5 && el; i++) { scopes.push(el); el = el.parentElement; }
    if (h.el.parentElement) scopes.push(h.el.parentElement);
    for (const s of scopes) {
      const marked = s.hasAttribute && s.hasAttribute("aria-expanded") ? s
        : s.querySelector && s.querySelector('[aria-expanded]');
      if (marked) return marked.getAttribute("aria-expanded") === "true";
    }
    return null;
  }
  // Highest file count seen per topic this session. Classroom virtualises long
  // topic lists (rows render/unrender while scrolling), so a live recount flickers
  // 9 -> 10 -> 9 even though the topic holds 11 files. The shown count only grows
  // while the topic stays open; it resets when the topic is collapsed.
  const topicCountMax = new Map();
  function decorateTopics() {
    const heads = topicHeadings();
    // Remove Download-all buttons whose topic collapsed (or vanished): the button is
    // shown ONLY while its topic dropdown is open. A download already running is
    // left alone so its progress/result stays visible until it finishes.
    document.querySelectorAll(".slidediction-topic-all").forEach((b) => {
      if (b.dataset.state === "busy") return;
      const hi = heads.findIndex((x) => x.text === b.dataset.topic);
      if (hi < 0 || topicExpanded(heads[hi]) === false) { b.remove(); topicCountMax.delete(b.dataset.topic); return; }
      if (!itemsUnderTopic(heads, hi).length) b.remove(); // collapsed/hidden: no files rendered under it
    });
    heads.forEach((h, idx) => {
      const expanded = topicExpanded(h);
      if (expanded === false) { topicCountMax.delete(h.text); return; } // dropdown closed: no button under this topic
      const items = itemsUnderTopic(heads, idx);
      if (!items.length) return; // nothing visibly rendered under the heading yet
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
        row.style.gap = "8px";
        row.dataset.slidedictionWrapped = "1";
      }
      let b = [...document.querySelectorAll(".slidediction-topic-all")].find((x) => x.dataset.topic === h.text && x.isConnected) || null;
      if (b && b.parentElement !== row) {
        if (row) row.appendChild(b);
        else h.el.after(b);
      }
      if (b) {
        if (b.dataset.state !== "busy" && b.dataset.state !== "done") {
          b.querySelector(".t").textContent = `Download all in â€œ${h.text}â€ (${shown})`;
        }
        return;
      }
      b = document.createElement("button");
      b.type = "button";
      b.className = "slidediction-topic-all";
      b.dataset.topic = h.text;
      b.title = "Download every file in this opened topic, one after another, into Slide Diction (the course is added automatically)";
      b.innerHTML = '<span class="i">' + ICON + '</span><span class="t"></span>';
      b.querySelector(".t").textContent = `Download all in â€œ${h.text}â€ (${shown})`;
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
        b.querySelector(".t").textContent = `Downloading 0/${list.length}â€¦`;
        const res = await send({ type: "downloadTopic", topic: h.text, items: list, course, section: "classwork" });
        b.dataset.state = res && res.ok ? "done" : "fail";
        b.querySelector(".t").textContent = res && res.ok
          ? `âœ“ ${res.done}/${res.total} downloaded${res.skipped ? ` Â· ${res.skipped} already had` : ""}${res.failed ? ` Â· ${res.failed} failed` : ""}`
          : (res && res.error) || "Download failed â€” try again";
        if (!res || !res.ok) notifyUser((res && res.error) || "Download failed â€” try again.", "error");
        clearTimeout(b._reset);
        b._reset = setTimeout(() => {
          b.dataset.state = "";
          b.querySelector(".i").innerHTML = ICON;
          b.querySelector(".t").textContent = `Download all in â€œ${h.text}â€ (${Math.max(list.length, topicCountMax.get(h.text) || 0)})`;
        }, 12000);
        refreshChip();
      }, true);
      if (row) row.appendChild(b);
      else h.el.after(b);
    });
  }
  chrome.runtime.onMessage.addListener((msg) => {
    if (!msg || msg.type !== "topicProgress") return;
    document.querySelectorAll(".slidediction-topic-all").forEach((b) => {
      if (b.dataset.topic !== msg.topic || b.dataset.state !== "busy") return;
      b.querySelector(".t").textContent = msg.name ? `Downloading ${msg.done}/${msg.total}: ${msg.name}` : `Downloading ${msg.done}/${msg.total}â€¦`;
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
      + '<span class="msg">Files go straight into the <b>Slide Diction</b> app: open a course, then click the blue &darr; beside <b>one file</b> â€” or <b>Download all</b> under an opened Classwork topic. Already-added files show a blue tick.</span>'
      + '<button type="button" class="x" aria-label="Hide Slide Diction banner">&times;</button>';
    b.querySelector(".x").addEventListener("click", (e) => {
      e.preventDefault(); e.stopPropagation();
      bannerDismissed = true; b.remove();
    });
    const host = document.querySelector('main,[role="main"]') || document.body;
    host.prepend(b);
  }

  // ------------------------------------------------------------------ status chip (is Slide Diction open?)
  let chip = null;
  function ensureChip() {
    if (chip) return;
    chip = document.createElement("div");
    chip.className = "slidediction-chip";
    chip.dataset.on = "0";
    chip.title = "Slide Diction checks itself: if the app is open, Download sends the file straight into Slide Diction. If it is closed, the buttons say \"Slide Diction not opened\" and nothing is downloaded.";
    chip.innerHTML = '<span class="logo">Slide Diction</span><span class="d"></span><span class="s">checkingâ€¦</span>';
    document.body.appendChild(chip);
    refreshChip();
    setInterval(refreshChip, 8000);
  }
  async function refreshChip() {
    if (!chip) return;
    const s = await send({ type: "status" });
    const on = !!(s && s.app);
    chip.dataset.on = on ? "1" : "0";
    chip.querySelector(".s").textContent = on
      ? "Slide Diction open âœ“ â€” click â¬‡ on one file, or Download all under a topic"
      : "Slide Diction not opened â€” open Slide Diction first, then click â¬‡";
  }

  // ------------------------------------------------------------------ start
  let timer = null;
  function decorateAll() {
    try {
      autoDetectCourseVisit(); // runs on every page (home, stream, classwork)
      ensureDetectingBox();
      ensureChip();
      ensureBanner();
      decorateFiles();
      decorateTopics();
      decorateHome();
      if (courseKeyFromUrl()) courseInfoOnPage();
    } catch (e) {
      console.warn("Slide Diction: decorate failed (will retry)", e);
    }
  }
  async function checkSlidedictionStatus() {
    const s = await send({ type: "status" });
    const on = !!(s && s.app);
    updateDetectingBox(on ? "connected" : "not-running");
    if (chip) {
      chip.dataset.on = on ? "1" : "0";
      chip.querySelector(".s").textContent = on
        ? "Slide Diction open âœ“ â€” click â¬‡ on one file, or Download all under a topic"
        : "Slide Diction not opened â€” open Slide Diction first, then click â¬‡";
    }
  }
  const schedule = () => { clearTimeout(timer); timer = setTimeout(decorateAll, 400); };
  (async () => {
    await loadCache();
    new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
    decorateAll();
    send({ type: "hello" });
    // Initial status check
    updateDetectingBox("not-running");
    await checkSlidedictionStatus();
    // Periodic status check
    setInterval(checkSlidedictionStatus, 8000);
    // Belt and braces: Classroom sometimes swaps list rows without a childList mutation we
    // can rely on (virtualised rows recycled while scrolling past ~20 files). A light
    // periodic sweep guarantees a wiped icon comes back within a few seconds.
    setInterval(() => { if (!document.hidden) decorateAll(); }, 3000);
  })();
})();





