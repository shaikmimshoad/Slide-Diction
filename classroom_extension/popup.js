async function check() {
  const el = document.getElementById("st");
  try {
    const r = await chrome.runtime.sendMessage({ type: "status" });
    if (r && r.app) {
      el.textContent = "Slide Diction is open âœ“ â€” Download sends one file straight into your course.";
      el.className = "ok";
    } else {
      el.textContent = "Slide Diction not opened â€” open the Slide Diction app first, then click Download.";
    }
  } catch (_) {
    el.textContent = "Slide Diction not opened â€” open the Slide Diction app first, then click Download.";
  }
}
document.getElementById("open").addEventListener("click", () => {
  chrome.tabs.create({ url: "https://classroom.google.com/" });
  window.close();
});
check();