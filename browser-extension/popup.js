const $ = (id) => document.getElementById(id);
const send = (msg) => chrome.runtime.sendMessage(msg).catch(() => null);

function showStatus(connected, text) {
  $("st").textContent = text;
  $("st").className = connected ? "ok" : "";
}

function showPairInfo(pairing, browserDir) {
  if (pairing && (pairing.installPath || pairing.inboxPath || pairing.exePath)) {
    const lines = [
      "App folder: " + (pairing.installPath || pairing.exePath || "detected"),
      "Inbox folder: " + (pairing.inboxPath || "detected"),
    ];
    if (browserDir) lines.push("Browser downloads: " + browserDir);
    $("pairInfo").textContent = lines.join("\n");
    $("pairInfo").style.display = "block";
  } else {
    $("pairInfo").textContent = "";
    $("pairInfo").style.display = "none";
  }
}

let refreshInFlight = false;
async function refresh() {
  if (refreshInFlight) return;
  refreshInFlight = true;
  try {
    const { sdConsent, sdPairing, sdBrowserDir } = await chrome.storage.local.get([
      "sdConsent",
      "sdPairing",
      "sdBrowserDir",
    ]);
    const paired = !!(sdPairing && (sdPairing.installPath || sdPairing.inboxPath));
    $("consent").hidden = !!sdConsent;
    $("st").hidden = !sdConsent;
    $("pair").hidden = !sdConsent || paired;
    if ($("restart")) $("restart").hidden = !sdConsent && !paired;
    if (!sdConsent) {
      showPairInfo(null, "");
      return;
    }
    showPairInfo(sdPairing, sdBrowserDir);
    const s = await send({ type: "status" });
    const appOpen = !!(s && s.app);
    if (s && s.pairing) showPairInfo(s.pairing, s.browserDir || sdBrowserDir);
    if (paired) {
      showStatus(appOpen, appOpen ? "Connected ✓ · Slide Diction is open" : "Connected ✓ · Slide Diction is closed");
    } else {
      showStatus(appOpen, appOpen ? "Slide Diction is open ✓ — click Connect" : "Slide Diction is not open");
    }
  } finally {
    refreshInFlight = false;
  }
}

$("agree").addEventListener("click", async () => {
  await chrome.storage.local.set({ sdConsent: Date.now() });
  refresh();
});

$("pair").addEventListener("click", async () => {
  $("pair").disabled = true;
  showStatus(false, "Connecting & detecting Slide Diction folder…");
  const r = await send({ type: "pair", grantConsent: true, fresh: true });
  showStatus(
    r && r.ok,
    r && r.ok
      ? "Connected ✓"
      : (r && r.hostMissing
        ? "Bridge not registered yet. Update app.py & slidediction.py from Download All (.zip), open Slide Diction, and try again."
        : "Could not connect. Open Slide Diction and try again.")
  );
  if (r && r.ok && r.pairing) {
    showPairInfo(r.pairing, r.browserDir || "");
    $("pair").hidden = true;
    if ($("restart")) $("restart").hidden = false;
  }
  $("pair").disabled = false;
});

if ($("restart")) {
  $("restart").addEventListener("click", async () => {
    $("restart").disabled = true;
    showStatus(false, "Restarting extension & clearing old location…");
    await send({ type: "restartExtension" });
    showPairInfo(null, "");
    $("pair").hidden = false;
    showStatus(false, "Extension restarted ✓ Open Slide Diction in its new folder, then click Connect Slide Diction.");
    $("restart").disabled = false;
  });
}

$("open").addEventListener("click", () => chrome.tabs.create({ url: "https://classroom.google.com/" }));
refresh();
setInterval(() => { if (!document.hidden && !$("pair").disabled) refresh(); }, 2500);
