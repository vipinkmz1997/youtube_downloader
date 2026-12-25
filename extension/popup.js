const $ = (id) => document.getElementById(id);

async function add(button, item) {
  button.disabled = true;
  const ok = await chrome.runtime.sendMessage({ kind: "send", item });
  button.textContent = ok ? "Added ✓" : "Open Clipcub first";
}

(async () => {
  const open = await chrome.runtime.sendMessage({ kind: "ping" });
  $("state").textContent = open ? "Connected to the app." : "Open Clipcub, and turn on the browser link in its Settings.";

  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  $("page").onclick = () => add($("page"), { type: "video", url: tab.url, title: tab.title });

  const found = (await chrome.storage.session.get("tab" + tab.id))["tab" + tab.id] || [];
  for (const url of found) {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = new URL(url).pathname.split("/").pop() || url;
    name.title = url;
    const b = document.createElement("button");
    b.textContent = "Get";
    b.onclick = () => add(b, { type: "video", url, title: tab.title, referrer: tab.url });
    li.append(name, b);
    $("list").append(li);
  }

  const settings = await chrome.storage.local.get({ catchDownloads: true, showButton: true });
  for (const k of Object.keys(settings)) {
    $(k).checked = settings[k];
    $(k).onchange = () => chrome.storage.local.set({ [k]: $(k).checked });
  }
})();
