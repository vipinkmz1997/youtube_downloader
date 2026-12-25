// Shows a small "Clipcub" button on the video under the mouse.
(() => {
  let video = null, host = null, button = null, hideTimer = 0, enabled = true;
  chrome.storage.local.get({ showButton: true }, (s) => (enabled = s.showButton));
  chrome.storage.onChanged.addListener((c) => {
    if (c.showButton) enabled = c.showButton.newValue;
    if (!enabled) hide();
  });

  function build() {
    host = document.createElement("div");
    host.style.cssText = "position:fixed;z-index:2147483647;display:none";
    const root = host.attachShadow({ mode: "closed" });
    button = document.createElement("button");
    button.style.cssText = "font:600 13px 'Segoe UI',sans-serif;color:#1a0f3d;background:#a78bfa;border:0;" +
      "border-radius:16px;padding:7px 14px;cursor:pointer;box-shadow:0 2px 10px rgba(0,0,0,.45)";
    button.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (!e.isTrusted) return; // a page's script cannot press it
      button.textContent = "Sending…";
      // inside an embedded player the frame's own address is what identifies the video
      const frameUrl = window.top === window ? "" : location.href;
      chrome.runtime.sendMessage({ kind: "video-button", frameUrl }, (ok) => {
        button.textContent = ok ? "Added to Clipcub ✓" : "Open Clipcub first";
      });
    });
    root.appendChild(button);
  }

  function hide() {
    if (host) host.style.display = "none";
  }

  function show(v) {
    if (!host) build();
    const r = v.getBoundingClientRect();
    if (video !== v || host.style.display === "none") button.textContent = "⬇ Clipcub";
    video = v;
    // full screen shows only the full-screen element and its children
    (document.fullscreenElement || document.documentElement).appendChild(host);
    host.style.display = "block";
    host.style.top = Math.max(r.top + 10, 10) + "px";
    host.style.left = Math.max(r.left + 10, 10) + "px";
    clearTimeout(hideTimer);
    hideTimer = setTimeout(hide, 3000);
  }

  let last = 0;
  document.addEventListener("mousemove", (e) => {
    if (!enabled || Date.now() - last < 150) return;
    last = Date.now();
    if (host && e.target === host) return clearTimeout(hideTimer);
    // players put controls over the video, so look by position rather than by element
    for (const v of document.querySelectorAll("video")) {
      const r = v.getBoundingClientRect();
      if (r.width >= 200 && r.height >= 120 && e.clientX >= r.left && e.clientX <= r.right &&
          e.clientY >= r.top && e.clientY <= r.bottom) return show(v);
    }
  }, { passive: true, capture: true });
  addEventListener("scroll", hide, { passive: true, capture: true });
})();
