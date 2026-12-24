// Runs without the page: it shows a notification, and it opens the app when the PC cannot answer.
"use strict";
const SHELL = "shell-1";
const FILES = ["/", "/phone.js", "/phone.css", "/icon.png", "/manifest.webmanifest", "/claude.svg", "/codex.svg", "/deepseek.svg", "/bot.svg"];
self.oninstall = (e) => { self.skipWaiting(); e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES))); };
self.onactivate = (e) => e.waitUntil(self.clients.claim());
// The PC's own copy always wins, so an update of the Studio is on the phone at the next start.
self.onfetch = (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || !FILES.includes(u.pathname)) return;
  e.respondWith((async () => {
    const box = await caches.open(SHELL);
    try {
      const stop = new AbortController(), t = setTimeout(() => stop.abort(), 6000);
      const r = await fetch(u.pathname, { signal: stop.signal });
      clearTimeout(t);
      if (r.ok) { box.put(u.pathname, r.clone()); return r; }
      if (r.status < 500) return r;
    } catch (x) { /* no answer: the kept copy */ }
    return (await box.match(u.pathname)) || Response.error();
  })());
};
self.onpush = (e) => {
  let d = {};
  try { d = e.data.json(); } catch (x) { /* shown below: a phone wants to see something for every message */ }
  e.waitUntil(self.registration.showNotification(d.title || "Asset Studio",
    { body: d.body || "", icon: "/icon.png", badge: "/icon.png", tag: d.go || "studio", renotify: true, data: { go: d.go || "/" } }));
};
self.onnotificationclick = (e) => {
  e.notification.close();
  const go = e.notification.data.go;
  e.waitUntil((async () => {
    const [w] = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    if (!w) return self.clients.openWindow("/#" + go);
    w.postMessage({ go });
    return w.focus();
  })());
};
