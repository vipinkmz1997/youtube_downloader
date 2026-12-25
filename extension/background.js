// Talks to the Clipcub app on this PC. Nothing is sent anywhere else.
const APP = "http://127.0.0.1:47823";
const DEFAULTS = { catchDownloads: true, showButton: true };

async function send(item) {
  try {
    const r = await fetch(APP + "/add", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Clipcub": "1" },
      body: JSON.stringify({ ...item, agent: navigator.userAgent }),
    });
    return r.ok;
  } catch {
    return false;
  }
}

async function appIsOpen() {
  try {
    // POST, not GET: browsers only say which extension is asking on a POST
    return (await fetch(APP + "/ping", { method: "POST", headers: { "X-Clipcub": "1" } })).ok;
  } catch {
    return false;
  }
}

function flash(text) {
  chrome.action.setBadgeText({ text });
  setTimeout(() => chrome.action.setBadgeText({ text: "" }), 2500);
}

// ---- videos seen on each tab (kept for the popup)
const key = (tabId) => "tab" + tabId;
const MEDIA_TYPE = /^(video\/|audio\/|application\/(x-mpegurl|vnd\.apple\.mpegurl|dash\+xml))/i;
const MEDIA_PATH = /\.(mp4|webm|mkv|mov|m3u8|mpd|mp3|m4a)(\?|$)/i;
const PIECE_PATH = /\.(ts|m4s)(\?|$)/i;

chrome.webRequest.onHeadersReceived.addListener(
  (d) => {
    if (d.tabId < 0 || d.url.startsWith(APP) || PIECE_PATH.test(d.url)) return;
    const type = d.responseHeaders?.find((h) => h.name.toLowerCase() === "content-type")?.value || "";
    if (!MEDIA_TYPE.test(type) && !MEDIA_PATH.test(d.url)) return;
    remember(d.tabId, d.url);
  },
  { urls: ["http://*/*", "https://*/*"], types: ["media", "xmlhttprequest", "object", "other"] },
  ["responseHeaders"]
);

let saving = Promise.resolve(); // one write at a time, so none is lost
function remember(tabId, url) {
  saving = saving.then(async () => {
    const list = (await chrome.storage.session.get(key(tabId)))[key(tabId)] || [];
    if (list.includes(url)) return;
    list.unshift(url);
    await chrome.storage.session.set({ [key(tabId)]: list.slice(0, 15) });
  });
}

chrome.tabs.onUpdated.addListener((tabId, change) => {
  if (change.url) chrome.storage.session.remove(key(tabId));
});
chrome.tabs.onRemoved.addListener((tabId) => chrome.storage.session.remove(key(tabId)));

// ---- hand browser downloads to Clipcub
chrome.downloads.onCreated.addListener(async (d) => {
  const { catchDownloads } = await chrome.storage.local.get(DEFAULTS);
  const url = d.finalUrl || d.url;
  // private windows, blob: and data: downloads stay in the browser
  if (!catchDownloads || d.incognito || d.byExtensionId || !/^https?:/i.test(url) || d.state !== "in_progress") return;
  if (!(await appIsOpen())) return; // app closed: the browser downloads as usual
  try {
    await chrome.downloads.pause(d.id);
  } catch {
    return; // already finished
  }
  const ok = await send({ type: "file", url, referrer: d.referrer || "", filename: (d.filename || "").split(/[\\/]/).pop() });
  if (ok) {
    await chrome.downloads.cancel(d.id);
    await chrome.downloads.erase({ id: d.id });
    flash("✓");
  } else {
    chrome.downloads.resume(d.id);
  }
});

// ---- right-click menu
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({ id: "link", title: "Download link with Clipcub", contexts: ["link"] });
  chrome.contextMenus.create({ id: "page", title: "Download this video with Clipcub", contexts: ["page", "video", "audio"] });
});
chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  const item = info.menuItemId === "link"
    ? { type: "video", url: info.linkUrl, title: "" }
    : { type: "video", url: info.pageUrl, title: tab?.title || "" };
  flash((await send(item)) ? "✓" : "!");
});

// ---- messages from the page button and the popup
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (sender.id !== chrome.runtime.id) return;
  if (msg.kind === "send") {
    send(msg.item).then((ok) => { flash(ok ? "✓" : "!"); reply(ok); });
  } else if (msg.kind === "video-button") {
    // the address of the tab, so a video in an embedded player is found too
    send({ type: "video", url: msg.frameUrl || sender.tab.url, title: sender.tab.title }).then(reply);
  } else if (msg.kind === "ping") {
    appIsOpen().then(reply);
  }
  return true;
});
