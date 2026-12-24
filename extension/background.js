chrome.action.onClicked.addListener((tab) => {
  const query = /^https?:/.test(tab.url || "") ? `?url=${encodeURIComponent(tab.url)}` : "";
  chrome.tabs.create({ url: `http://127.0.0.1:8765/${query}`, index: tab.index + 1, openerTabId: tab.id });
});
