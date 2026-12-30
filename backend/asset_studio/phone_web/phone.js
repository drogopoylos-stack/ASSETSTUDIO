// The Studio on a phone. No library and no build step: three screens and one timer.
// Text from a chat only ever becomes text nodes, never HTML, so nothing in a chat can run here.
"use strict";
const $ = (id) => document.getElementById(id);
const el = (tag, cls, ...kids) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  n.append(...kids.filter((k) => k != null));
  return n;
};
const mark = (a) => {
  const n = el("i", "mark " + a.icon);
  n.style.color = a.color;
  return n;
};
let open = "", limit = 200, all = [], drawn = "", timer = 0, turn = 0, waiting = null, lastSaid = "";
let who = "", face = null;    // the agent named in the address ("" = the PC says which one), and the one on screen
let menu = null, shots = [], sentAt = 0;
let starting = false, newSince = 0, newUntil = 0;      // a new chat that has no message yet; one that has its first
let fromList = false;
const chosen = {};            // the agent chosen in the sheet, by chat
const buzz = () => { if (navigator.vibrate) navigator.vibrate(12); };
const picked = {};            // the model and effort chosen here, by chat and agent
let rows = [], have = "", seen = "", held = null, began = 0, doing = "", last = null;
const drafts = {};
const folds = new Map();      // what the user opened or closed himself, by the step's own time

// --- talking to the PC ------------------------------------------------------------
async function call(path, body, stop = new AbortController()) {
  const t = setTimeout(() => stop.abort(), body ? 60000 : 35000);
  const sound = body instanceof Blob;
  let r;
  try {
    r = await fetch("/api/" + path, body
      ? { method: "POST", body: sound ? body : JSON.stringify(body), signal: stop.signal,
          headers: { "Content-Type": sound ? body.type || "audio/webm" : "application/json", "X-Studio-Phone": "1" } }
      : { signal: stop.signal });
    if (r.status >= 502) throw Error();       // the way in answers, but the Studio does not
  } catch (e) {
    if (stop.signal.reason === "new") throw Error("replaced");
    $("offline").hidden = false;
    online(false);
    throw Error("Cannot reach the PC.");
  } finally { clearTimeout(t); }
  $("offline").hidden = true;
  online(true);
  const d = await r.json().catch(() => ({}));
  if (r.status === 401) { forgetAll(); show("pair"); }
  if (!r.ok) throw Error(d.error || (typeof d.detail === "string" ? d.detail : "The PC answered with an error."));
  return d;
}

function online(yes) {
  $("online").className = yes ? "" : "off";
  $("online").lastChild.textContent = yes ? "Connected" : "Not connected. These are your last chats.";
}
// --- what stays on the phone: the list and the last chats, to read without the PC ------------------
const KEPT = 12;
function keep(name, data) {
  try {
    localStorage.setItem("kept:" + name, JSON.stringify({ t: Date.now(), d: data }));
    const all = Object.keys(localStorage).filter((k) => k.startsWith("kept:c "));
    if (all.length > KEPT) {
      all.sort((a, b) => JSON.parse(localStorage.getItem(a)).t - JSON.parse(localStorage.getItem(b)).t);
      all.slice(0, all.length - KEPT).forEach((k) => localStorage.removeItem(k));
    }
  } catch (e) { localStorage.removeItem("kept:" + name); }       // full: then not this one
}
function kept(name) {
  try { return JSON.parse(localStorage.getItem("kept:" + name)).d; } catch (e) { return null; }
}
function forgetAll() { for (const k of Object.keys(localStorage)) if (k.startsWith("kept:") || k === "read") localStorage.removeItem(k); }

// --- panels over the page. Each is a step in the history, so the phone's own Back closes it. ---------
const overs = () => [...document.querySelectorAll(".over")];
function hideOvers() {
  overs().forEach((o) => { o.hidden = true; });
  $("stage").replaceChildren();
}
function openOver(id) {
  const was = overs().some((o) => !o.hidden);
  hideOvers();
  $(id).hidden = false;
  if (!was) history.pushState({ over: 1 }, "");
}
function closeOver() { if (overs().some((o) => !o.hidden)) history.back(); }
window.addEventListener("popstate", hideOvers);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeOver(); });
for (const b of document.querySelectorAll(".close")) b.onclick = closeOver;
for (const id of ["sheet", "pick", "notes"]) $(id).onclick = (e) => { if (e.target === $(id)) closeOver(); };

function show(name) {
  for (const s of ["pair", "list", "chat"]) $(s).hidden = s !== name;
  if (name === "pair") clearTimeout(timer);
}

// --- connecting --------------------------------------------------------------------
const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const inBrowserOnIos = ios && !navigator.standalone;
$("ioshint").hidden = !inBrowserOnIos;

// Android: Chrome offers the page as an app of its own, without the address bar. Only over https.
let offer = null;
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  offer = e;
  $("install").hidden = !!localStorage.getItem("no-install");
});
window.addEventListener("appinstalled", () => { offer = null; $("install").hidden = true; });
const [installYes, installNo] = $("install").querySelectorAll("button");
installYes.onclick = async () => {
  $("install").hidden = true;                      // Chrome lets one offer open once
  if (offer) await offer.prompt();
  offer = null;
};
installNo.onclick = () => { localStorage.setItem("no-install", "1"); $("install").hidden = true; };

$("code").oninput = () => {
  const v = $("code").value.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 8);
  $("code").value = v.length > 4 ? v.slice(0, 4) + "-" + v.slice(4) : v;
};
async function connect() {
  const btn = $("pairform").querySelector("button");
  btn.disabled = true;
  $("pairerr").textContent = "";
  const kind = ios ? "iPhone" : /Android/.test(navigator.userAgent) ? "Android phone" : "Browser";
  try {
    await call("pair", { code: $("code").value, name: kind });
    $("code").value = "";
    route();
  } catch (e) { $("pairerr").textContent = e.message; }
  btn.disabled = false;
}
$("pairform").onsubmit = (e) => { e.preventDefault(); connect(); };

// --- the list ------------------------------------------------------------------------
let skew = 0;                 // this phone's clock against the PC's, in seconds
function ago(t) {
  const s = Date.now() / 1000 - skew - t;
  if (!t) return "";
  if (s < 90) return "now";
  if (s < 3600) return Math.round(s / 60) + " min";
  if (s < 86400) return Math.round(s / 3600) + " h";
  return Math.round(s / 86400) + " d";
}
const clockOf = (s) => (s < 3600 ? Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0")
  : Math.floor(s / 3600) + "h " + Math.floor((s % 3600) / 60) + "m");
// Green = an answer you have not opened on this phone. All times are the PC's own.
const read = JSON.parse(localStorage.getItem("read") || "{}");
function opened(id, now) { read[id] = now; localStorage.setItem("read", JSON.stringify(read)); }
const fresh = (c) => c.at > Math.max(read[c.id] || 0, read[""] || 0);
let listLook = "";
function drawList() {
  const q = $("find").value.trim().toLowerCase();
  const rows = all.filter((c) => c.name.toLowerCase().includes(q));
  const look = JSON.stringify([q, rows.map((c) => [c.id, c.name, c.state, fresh(c), c.state === "working" ? "" : ago(c.at),
    c.agents.map((a) => [a.id, a.doing, a.helpers, a.asks])])]);
  if (look === listLook) return;
  listLook = look;
  const box = $("chats"), top = box.scrollTop;
  box.replaceChildren(...rows.map((c) => {
    const work = c.state === "working", dot = el("i", "state " + (c.agents.some((a) => a.asks) ? "asks" : work ? "work" : c.state === "asks" ? "asks" : fresh(c) ? "done" : ""));
    if (work) dot.style.animationDelay = -(Date.now() % 1000) + "ms";       // a redraw does not restart the turn
    const n = el("button", "row" + (work ? " work" : ""), el("span", "slot", dot),
      el("span", "grow", el("b", "", c.name), ...c.agents.map((a) => {
        const t = el("time", "", work ? "" : ago(c.at));
        if (work) { t.dataset.from = Date.now() - a.elapsed * 1000; t.textContent = clockOf(a.elapsed); }
        const helpers = a.helpers ? " · " + a.helpers + (a.helpers === 1 ? " agent" : " agents") : "";
        const l = el("span", "line" + (c.state === "asks" || a.asks ? " asks" : ""), mark(a),
          el("span", "", a.asks ? "Asks for your permission" : c.state === "asks" ? "Asks you a question" : (a.doing || a.name) + helpers), t);
        if (c.agents.length > 1) l.dataset.agent = a.id;
        return l;
      })));
    n.onclick = (e) => {
      const line = e.target.closest("[data-agent]");
      delete chosen[c.id];
      fromList = true;
      location.hash = "/c/" + encodeURIComponent(c.id) + (line ? "/" + line.dataset.agent : "");
    };
    return n;
  }));
  if (!rows.length) box.append(el("div", "none", q ? "No workspace with this name." : "No workspaces yet."));
  box.scrollTop = top;
}
setInterval(() => {
  if (!$("list").hidden) for (const t of document.querySelectorAll("time[data-from]")) t.textContent = clockOf((Date.now() - t.dataset.from) / 1000);
}, 1000);
$("find").oninput = drawList;
// Pull the list down: ask the PC now.
let pullFrom = null;
$("chats").addEventListener("touchstart", (e) => { pullFrom = $("chats").scrollTop <= 0 ? e.touches[0].clientY : null; }, { passive: true });
$("chats").addEventListener("touchmove", (e) => {
  if (pullFrom === null || e.touches[0].clientY - pullFrom < 80) return;
  pullFrom = null;
  buzz();
  $("online").lastChild.textContent = "Refreshing…";
  tick();
}, { passive: true });

// --- a new chat --------------------------------------------------------------------------------
function drawPicks() {
  const q = $("pickfind").value.trim().toLowerCase();
  $("picks").replaceChildren(...all.filter((c) => c.name.toLowerCase().includes(q)).map((c) => {
    const b = el("button", "", mark(c.agents[0]), el("span", "", c.name), el("time", "", ago(c.at)));
    b.onclick = () => { fromList = true; delete chosen[c.id]; location.replace("#/n/" + encodeURIComponent(c.id)); };
    return b;
  }));
}
$("plus").onclick = () => { $("pickfind").value = ""; drawPicks(); openOver("pick"); };
$("pickfind").oninput = drawPicks;
$("again").onclick = () => { location.hash = "/n/" + encodeURIComponent(open) + (face ? "/" + encodeURIComponent(face.id) : ""); };

// --- text -------------------------------------------------------------------------------
function inline(into, text) {
  const re = /`([^`\n]+)`|\*\*([^*\n]+)\*\*|\[([^\]\n]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s<>()]+)|\*([^*\s][^*\n]*)\*/g;
  let at = 0, m;
  while ((m = re.exec(text))) {
    into.append(text.slice(at, m.index));
    at = re.lastIndex;
    if (m[1]) into.append(el("code", "", m[1]));
    else if (m[2]) { const b = el("b"); inline(b, m[2]); into.append(b); }
    else if (m[6]) into.append(el("i", "", m[6]));
    else {
      const url = m[4] || m[5];
      if (/^https?:\/\//i.test(url)) {
        const a = el("a", "", m[3] || url);
        a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer";
        into.append(a);
      } else into.append(el("code", "", m[3]));       // a file on the PC: a name, not a link
    }
  }
  into.append(text.slice(at));
  return into;
}
function markdown(text) {
  const out = el("div", "md"), lines = text.split("\n");
  const cells = (l) => l.trim().replace(/\\\|/g, "\u0001").replace(/^\||\|$/g, "").split("|").map((c) => c.trim().replace(/\u0001/g, "|"));
  const special = /^\s*(```|#{1,6}\s|>|[-*+]\s|\d+[.)]\s)/;
  for (let i = 0; i < lines.length;) {
    const l = lines[i];
    let m;
    if (!l.trim()) { i++; continue; }
    if (/^\s*```/.test(l)) {
      const code = [];
      for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) code.push(lines[i]);
      i++;
      out.append(el("pre", "", el("code", "", code.join("\n"))));
    } else if ((m = l.match(/^#{1,6}\s+(.*)/))) {
      out.append(inline(el("h3"), m[1])); i++;
    } else if (l.includes("|") && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1] || "") && lines[i + 1].includes("|")) {
      const t = el("table"), head = el("tr");
      cells(l).forEach((c) => head.append(inline(el("th"), c)));
      t.append(head);
      for (i += 2; i < lines.length && lines[i].includes("|"); i++) {
        const tr = el("tr");
        cells(lines[i]).forEach((c) => tr.append(inline(el("td"), c)));
        t.append(tr);
      }
      out.append(el("div", "wide", t));
    } else if (/^\s*([-*+]|\d+[.)])\s+/.test(l)) {
      const num = /^\s*\d/.test(l), list = el(num ? "ol" : "ul");
      if (num) list.start = parseInt(l, 10);
      for (; i < lines.length && lines[i].trim(); i++) {
        const it = lines[i].match(/^\s*(?:[-*+]|\d+[.)])\s+(.*)/);
        if (it) list.append(inline(el("li"), it[1]));
        else if (/^\s*```/.test(lines[i])) break;
        else inline(list.lastChild, " " + lines[i].trim());
      }
      out.append(list);
    } else if (/^\s*>/.test(l)) {
      const q = [];
      for (; i < lines.length && /^\s*>/.test(lines[i]); i++) q.push(lines[i].replace(/^\s*>\s?/, ""));
      out.append(inline(el("blockquote"), q.join(" ")));
    } else if (/^\s*(-{3,}|\*{3,})\s*$/.test(l)) {
      i++;
    } else {
      const p = [l];
      for (i++; i < lines.length && lines[i].trim() && !special.test(lines[i]); i++) p.push(lines[i]);
      out.append(inline(el("p"), p.join("\n")));
    }
  }
  return out;
}

// --- one chat ------------------------------------------------------------------------------
const said = (rows) => { const r = rows.filter((x) => x.kind === "user").pop(); return r ? (r.at || "") + (r.text || "") : ""; };
const secs = (s) => (s < 60 ? Math.round(s) + "s" : Math.floor(s / 60) + "m " + Math.round(s % 60) + "s");
function clock() {
  const s = began ? (Date.now() - began) / 1000 : 0;
  $("doing").textContent = doing + (s > 2 ? " · " + secs(s) : "");
}
setInterval(() => { if (!$("busy").hidden) clock(); }, 1000);

// The Studio's compact chat: one box for the steps between two answers. The newest box is open, the
// ones before it show their summary. A tap opens a box, or one step with its command and output.
function stepBox(r, newest, live) {
  const n = el("div", "steps"), key = "box" + r.from;
  const open = folds.has(key) ? folds.get(key) : newest;
  const tools = r.steps.filter((s) => !s.say).length;
  const bad = r.steps.filter((s) => s.ok === false).length, good = r.steps.filter((s) => s.ok).length;
  const took = r.to - r.from;
  const flip = (k, now) => () => { folds.set(k, !now); drawn = ""; redraw(); };
  const head = el("button", "", el("b", "", [
    r.thought ? "Thought " + (r.thought > 999 ? (r.thought / 1000).toFixed(1) + "k" : r.thought) : "",
    tools ? tools + (tools === 1 ? " step" : " steps") : "",
    took >= 1 ? secs(took) : ""].filter(Boolean).join(" · ") || "Working"),
    good ? el("span", "good", "✓ " + good) : null, bad ? el("span", "bad", "✗ " + bad) : null,
    el("span", "what"), r.steps.length ? el("span", "", open ? "⌄" : "›") : null);
  head.setAttribute("aria-expanded", open);
  head.onclick = flip(key, open);
  n.append(head);
  if (!open) return n;
  const all = folds.get(key + "all"), from = all || r.steps.length < 9 ? 0 : r.steps.length - 6;
  if (from) {
    const b = el("button", "step", from + " steps before");
    b.onclick = flip(key + "all", false);
    n.append(b);
  }
  r.steps.slice(from).forEach((s, i, a) => {
    if (s.say) return n.append(el("div", "step say", inline(el("span"), s.say)));
    const k = "step" + s.at + s.title + s.what, on = folds.get(k), box = el("div", "step");
    const b = el("button", "", el("b", "", s.title), el("span", "what", s.what || ""),
      s.add ? el("span", "good", "+" + s.add) : null, s.rem ? el("span", "bad", "−" + s.rem) : null,
      s.note && !s.diff ? el("span", "note", s.note) : null,
      s.ok === false ? el("span", "bad", "✗") : s.ok ? el("span", "good", "✓")
        : live && i === a.length - 1 ? el("i", "dot work") : null);
    b.onclick = flip(k, on);
    box.append(b);
    if (s.err) box.append(el("div", "fail", s.err));
    if (on) {
      if (s.cmd) box.append(el("pre", "", "$ " + s.cmd));
      if (s.diff && s.diff.length) {
        box.append(el("pre", "", ...s.diff.map((h) => el("div", h.t === "add" ? "add" : h.t === "del" ? "del" : "",
          h.t === "gap" ? "⋯" : (h.t === "add" ? "+ " : h.t === "del" ? "− " : "  ") + h.s))));
      } else if (s.out) box.append(el("pre", "", s.out));
      if (s.media) { const m = media(s.media, "s" + s.at); if (m) box.append(m); }
      else if (!s.cmd && !s.out && !(s.diff || []).length) box.append(el("pre", "", s.what || "No output yet."));
    }
    n.append(box);
  });
  return n;
}

// Pictures, videos and sounds. The same element is used again at every redraw: a video goes on playing.
const nodes = new Map(), dead = new Set();
function media(list, where, cls = "") {
  if (last && last.old) return null;          // a kept copy: the PC names its files anew when it answers
  const box = el("div", "media" + cls);
  for (const m of list || []) {
    const key = where + m.id;
    if (dead.has(m.id)) continue;
    let n = nodes.get(key);
    if (!n) {
      const src = "/api/media/" + m.id;
      const what = el(m.kind === "image" ? "img" : m.kind);
      if (m.kind === "image") {
        what.loading = "lazy"; what.alt = ""; what.src = src + "?w=900";
        what.onload = () => { const f = $("feed"); if (f.scrollHeight - f.scrollTop - f.clientHeight < what.clientHeight + 120) f.scrollTop = f.scrollHeight; };
        n = el("button", "", what);
        n.setAttribute("aria-label", "Open " + m.name);
        n.onclick = () => view(m);
      } else {
        what.controls = true; what.preload = "metadata"; what.playsInline = true; what.src = src;
        n = el("figure", "", what, el("figcaption", "", m.name));
      }
      what.onerror = () => { if ($("offline").hidden) dead.add(m.id); nodes.delete(key); n.remove(); };
      nodes.set(key, n);
    }
    box.append(n);
  }
  return box.childNodes.length ? box : null;
}
let shown = null;
function view(m) {
  shown = m;
  openOver("view");
  $("viewname").textContent = m.name;
  $("stage").className = "";
  const i = el("img");
  i.alt = m.name; i.src = "/api/media/" + m.id + "?w=2048";
  $("stage").replaceChildren(i);
}
// Two taps make it large where you tapped, two more make it fit. Two fingers work as on every page.
let tapped = 0;
$("stage").onclick = (e) => {
  const s = $("stage"), i = s.firstChild, now = performance.now();
  if (!i || now - tapped > 320) { tapped = now; return; }
  tapped = 0;
  const r = i.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
  s.className = s.className ? "" : "big";
  s.scrollLeft = x * i.clientWidth - s.clientWidth / 2;
  s.scrollTop = y * i.clientHeight - s.clientHeight / 2;
};
$("save").onclick = async () => {
  const m = shown, url = "/api/media/" + m.id;
  try {
    if (navigator.canShare) {
      const b = await (await fetch(url)).blob(), f = new File([b], m.name, { type: b.type });
      if (navigator.canShare({ files: [f] })) return await navigator.share({ files: [f] });
    }
  } catch (e) { if (e.name === "AbortError") return; }
  const a = el("a");
  a.href = url; a.download = m.name;
  document.body.append(a); a.click(); a.remove();
};

// --- the changed files ----------------------------------------------------------------------------
async function review(everything) {
  if ($("files").hidden) openOver("files");
  const chip = (name, on) => {
    const b = el("button", "chip", name);
    b.setAttribute("aria-pressed", on);
    b.onclick = () => review(!everything);
    b.disabled = on;
    return b;
  };
  $("span").replaceChildren(chip("Last task", !everything), chip("Whole chat", everything));
  $("filelist").replaceChildren(el("div", "none", "Loading…"));
  let files;
  try { files = (await call(chatPath("changes?agent=" + encodeURIComponent(face.id) + (everything ? "&everything=true" : "")))).files; }
  catch (e) { return $("filelist").replaceChildren(el("div", "none", e.message)); }
  if ($("files").hidden) return;
  $("filelist").replaceChildren(...files.map((f) => {
    const cut = f.path.lastIndexOf("/") + 1, body = el("pre");
    const head = el("button", "", el("span", "grow", el("b", "", f.path.slice(cut)), cut ? el("small", "", f.path.slice(0, cut - 1)) : null),
      f.new ? el("small", "", "new") : null, el("span", "good", "+" + f.add), el("span", "bad", "−" + f.rem));
    body.hidden = files.length > 1;
    const fill = () => {
      if (body.childNodes.length) return;
      f.edits.forEach((d, i) => {
        if (i) body.append(el("div", "", "⋯"));
        for (const h of d) body.append(el("div", h.t === "add" ? "add" : h.t === "del" ? "del" : "", h.t === "gap" ? "⋯" : h.s || " "));
      });
      if (f.cut) body.append(el("div", "", "The rest is on the PC."));
    };
    if (!body.hidden) fill();
    head.setAttribute("aria-expanded", !body.hidden);
    head.onclick = () => { fill(); body.hidden = !body.hidden; head.setAttribute("aria-expanded", !body.hidden); };
    return el("div", "file", head, body);
  }));
  if (!files.length) $("filelist").append(el("div", "none", "No files changed."));
}

const mine = (r, cls) => el("div", "me" + cls, r.text || "",
  r.pics ? el("span", "pics", r.pics === 1 ? "1 picture" : r.pics + " pictures") : null);
function redraw() { if (last) drawFeed(last); }
function drawFeed(d) {
  last = d;
  if (d.rows) rows = d.rows;
  // The PC still shows the chat before this one until the first message of the new one is on its disk.
  if (newSince && ((rows.length && (rows[0].at || 0) >= newSince - 5) || Date.now() > newUntil)) newSince = 0;
  d = { ...d, rows: newSince ? [] : rows, more: d.more && !newSince, changed: newSince ? null : d.changed };
  $("name").textContent = d.name;
  if (!face || face.id !== d.face.id) {
    face = d.face;
    $("agent").replaceChildren(mark(face), face.name);
    drawModel(); loadMenu();
  }
  $("busy").hidden = !d.working;
  doing = d.doing || "Working";
  // The message just sent stays on screen until the PC's own record of it arrives.
  lastSaid = said(d.rows);
  drawGo();
  if (waiting && (lastSaid !== waiting.had || Date.now() > waiting.until)) waiting = null;
  const look = JSON.stringify([have, d.working, d.typing, waiting, limit, newSince, !!d.old]);
  if (look === drawn) return;
  const box = $("feed"), first = !drawn;
  const fromEnd = box.scrollHeight - box.scrollTop;
  const atEnd = first || fromEnd - box.clientHeight < 90;
  drawn = look;
  const nodes = [];
  const put = (...n) => nodes.push(...n.filter(Boolean));
  if (d.more) {
    const b = el("button", "", "Show older");
    b.id = "older";
    b.onclick = () => { limit = Math.min(1000, limit + 400); b.disabled = true; seen = ""; tick(); };
    nodes.push(b);
  }
  // Questions count as open until something was said after them.
  let lastUser = -1;
  d.rows.forEach((r, i) => { if (r.kind === "user") lastUser = i; });
  const permits = d.rows.filter((r) => r.tool === "CodexApproval");
  const openAsks = d.rows.filter((r, i) => r.kind === "question" && i > lastUser).length - permits.length;
  const lastBox = d.rows.map((r) => r.kind).lastIndexOf("steps");
  for (let i = 0; i < d.rows.length; i++) {
    const r = d.rows[i];
    if (r.kind === "user") put(r.text || !r.media ? mine(r, "") : null, media(r.media, "u" + r.at, " mine"));
    else if (r.kind === "text") put(r.text ? markdown(r.text) : null, media(r.media, "t" + r.at));
    else if (r.tool === "CodexApproval") nodes.push(permit(r, r === permits[0] && !d.old));
    else if (r.kind === "question") nodes.push(ask(r, i > lastUser && !waiting && !d.old, openAsks));
    else if (r.kind === "steps") nodes.push(stepBox(r, i === lastBox, d.working && i === d.rows.length - 1));
  }
  if (d.typing) nodes.push(markdown(d.typing));
  if (d.changed && !d.working && !waiting) {
    const [n, add, rem] = d.changed;
    const b = el("button", "changed", el("span", "", n + (n === 1 ? " file changed" : " files changed")),
      el("span", "good", "+" + add), el("span", "bad", "−" + rem), "›");
    b.onclick = () => review(false);
    nodes.push(b);
  }
  if (waiting) nodes.push(mine(waiting, " wait"));
  if (!nodes.length) nodes.push(el("div", "none", "No messages yet."));
  box.replaceChildren(...nodes);
  box.scrollTop = atEnd ? box.scrollHeight : box.scrollHeight - fromEnd;
}
// A permission. The PC checks that this very request still waits, so an old button cannot allow a new one.
function permit(r, live) {
  const button = (label, cls) => {
    const b = el("button", cls, label);
    b.disabled = !live;
    b.onclick = () => post(label, [], r.text);
    return b;
  };
  const [allow, session, deny] = (r.options || []).map((o) => o.label);
  return el("div", "ask", el("p", "what", r.text || ""), el("div", "yesno", button(deny, "no"), button(allow, "yes")), button(session, ""));
}
function ask(r, live, howMany) {
  const plan = r.tool === "ExitPlanMode";
  const n = el("div", "ask", plan ? markdown(r.text || "") : el("p", "", r.text || ""));
  if (plan) {
    n.append(el("div", "yesno", ...(r.options || []).slice().reverse().map((o) => {
      const b = el("button", o.label === "Approve" ? "yes" : "no", o.label);
      b.disabled = !live;
      b.onclick = () => post(o.label);
      return b;
    })));
    return n;
  }
  for (const o of r.options || []) {
    const b = el("button", "", o.label, o.description ? el("small", "", o.description) : null);
    b.disabled = !live;
    // One question: the tap is the answer. Several: collect them, and the user sends once.
    b.onclick = () => {
      if (howMany === 1) return post(o.label);
      $("text").value = ($("text").value.trim() + "\n" + (r.text || "").slice(0, 80) + ": " + o.label).trim();
      grow(); b.disabled = true;
    };
    n.append(b);
  }
  return n;
}

// --- the message box ---------------------------------------------------------------------------
const chatPath = (what) => "chats/" + encodeURIComponent(open) + "/" + what;
// One round button: it sends what is in the box, and with an empty box it stops the agent at work.
const canStop = () => !!(last && last.working) && !$("text").value.trim() && !shots.length;
function drawGo() {
  $("go").className = "round" + (canStop() ? " stop" : "");
  $("go").setAttribute("aria-label", canStop() ? "Stop" : "Send");
}
let sending = false;
async function post(text, pics = [], about = "") {
  if (sending || (!text.trim() && !pics.length)) return;
  sending = true;
  const to = open, agent = face ? face.id : who, first = starting;
  buzz();
  $("senderr").textContent = "";
  $("go").disabled = true;
  try {
    await Promise.all(pics.map((p) => p.done));
    if (pics.some((p) => !p.name)) throw Error("A picture did not reach the PC. Remove it and add it again.");
    const r = await call("chats/" + encodeURIComponent(to) + "/send",
      { text, agent, about, new: first, pictures: pics.map((p) => p.name), ...picked[to + "|" + agent] });
    if (to === open) {
      sentAt = Date.now();
      if (first) {
        starting = false; newSince = r.at; newUntil = Date.now() + 45000; lastSaid = "";
        chosen[to] = who = agent;
        location.replace("#/c/" + encodeURIComponent(to));
        $("feed").replaceChildren();
      }
      if (!about) waiting = { text, pics: pics.length, had: lastSaid, until: Date.now() + 60000 };
      if ($("text").value.trim() === text.trim()) { $("text").value = ""; grow(); }
      shots = shots.filter((s) => !pics.includes(s)); drawShots();
      if (waiting) $("feed").append(mine(waiting, " wait"));
      $("feed").scrollTop = $("feed").scrollHeight;
    }
    if (!about) delete drafts[to];
  } catch (e) { if (to === open) $("senderr").textContent = e.message; }
  sending = false;
  $("go").disabled = false;
  drawGo();
  tick();
}
$("sendform").onsubmit = async (e) => {
  e.preventDefault();
  if (!canStop()) return post($("text").value, shots.slice());
  if (Date.now() - sentAt < 1500) return;          // the second half of a double tap on Send
  $("go").disabled = true;
  try { await call(chatPath("stop?agent=" + encodeURIComponent(face ? face.id : who)), {}); } catch (e) { $("senderr").textContent = e.message; }
  $("go").disabled = false;
  tick();
};

// Pictures leave the phone small: a photo of 12 megapixels tells the agent nothing more.
$("add").onclick = () => $("file").click();
$("file").onchange = async () => {
  const files = [...$("file").files].slice(0, 8 - shots.length), to = open;
  $("file").value = "";
  $("senderr").textContent = "";
  for (const f of files) {
    let img;
    try { img = await createImageBitmap(f); } catch (e) { $("senderr").textContent = "This phone cannot open " + f.name + "."; continue; }
    if (to !== open) return;
    const k = Math.min(1, 2000 / Math.max(img.width, img.height)), c = el("canvas");
    c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
    const pen = c.getContext("2d");
    pen.fillStyle = "#fff"; pen.fillRect(0, 0, c.width, c.height);
    pen.drawImage(img, 0, 0, c.width, c.height);
    const s = { canvas: c, name: "", wait: true };
    shots.push(s);
    s.done = new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.85))
      .then((b) => call("chats/" + encodeURIComponent(to) + "/picture", b)).then((d) => { s.name = d.name; })
      .catch((e) => { if (to === open) $("senderr").textContent = e.message; }).then(() => { s.wait = false; drawShots(); });
    drawShots();
    await s.done;
  }
};
function drawShots() {
  $("shots").hidden = !shots.length;
  $("shots").replaceChildren(...shots.map((s) => {
    const x = el("button", "", el("span", "", "✕"));
    x.type = "button"; x.setAttribute("aria-label", "Remove the picture");
    x.onclick = () => { shots = shots.filter((o) => o !== s); drawShots(); };
    return el("div", "shot" + (s.wait ? " wait" : ""), s.canvas, x);
  }));
  drawGo();
}

// --- agent, model and effort ------------------------------------------------------------------------
const mineNow = () => picked[open + "|" + (face ? face.id : "")] || {};
const effortName = (e) => (menu && menu.names[e]) || e;
async function loadMenu() {
  const to = open, agent = face ? face.id : who;
  if (!to || (!face && !starting)) return;
  try {
    const d = await call(chatPath("choices?agent=" + encodeURIComponent(agent)));
    if (to !== open || agent !== (face ? face.id : who)) return;
    menu = d;
    if (!face) {
      face = d.agents.find((a) => a.id === d.agent);
      $("agent").replaceChildren(mark(face), face.name);
    }
    drawModel();
  } catch (e) { if (!$("sheet").hidden) $("senderr").textContent = e.message; }
}
function drawModel() {
  $("model").hidden = !face;
  if (!face) return;
  const my = mineNow(), ready = menu && menu.agent === face.id;
  const id = my.model || (ready && menu.model) || "default", effort = my.effort || (ready && menu.effort) || "default";
  const row = ready && menu.models.find((m) => m.id === id);
  let name = row ? row.name.replace(/^Default \((.+)\)$/, "$1") : face.name;
  if (name === "Default") name = (!my.model && menu.ran) || face.name;
  $("model").replaceChildren(mark(face), el("span", "", name + (effort === "default" ? "" : " · " + effortName(effort))));
  $("model").setAttribute("aria-label", "Agent and model: " + $("model").textContent);
  if ($("sheet").hidden) return;
  const chip = (on, tap, ...kids) => {
    const b = el("button", "chip", ...kids);
    b.setAttribute("aria-pressed", on); b.onclick = tap;
    return b;
  };
  const keep = $("who").scrollLeft, top = $("models").scrollTop;
  $("who").replaceChildren(...(menu ? menu.agents : [face]).map((a) => chip(a.id === face.id, () => {
    if (a.id !== face.id) { chosen[open] = a.id; route(); }
  }, mark(a), a.name)));
  $("who").scrollLeft = keep;
  if (!ready) {
    $("models").replaceChildren(el("div", "none", "Loading…")); $("efforts").replaceChildren();
    return;
  }
  const choose = (what) => { picked[open + "|" + face.id] = { model: id, effort, ...what }; drawModel(); };
  $("models").replaceChildren(...menu.models.map((m) => {
    const b = el("button", "", el("span", "", m.name), m.id === id ? "✓" : null);
    b.setAttribute("aria-pressed", m.id === id);
    b.onclick = () => choose({ model: m.id, effort: m.efforts.includes(effort) ? effort : "default" });
    return b;
  }));
  $("models").scrollTop = top;
  $("efforts").replaceChildren(...["default", ...(row ? row.efforts : [])].map((e) => chip(e === effort, () => choose({ effort: e }), effortName(e))));
}
$("model").onclick = () => { $("text").blur(); openOver("sheet"); drawModel(); loadMenu(); };

// --- notifications -----------------------------------------------------------------------------------
const canPush = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
  navigator.serviceWorker.onmessage = (e) => { if (e.data && e.data.go) location.hash = e.data.go; };
}
const bytes = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
async function subscribe(st, quiet, test) {
  const sw = await navigator.serviceWorker.ready;
  let sub = await sw.pushManager.getSubscription();
  const same = sub && sub.options.applicationServerKey &&
    String(new Uint8Array(sub.options.applicationServerKey)) === String(bytes(st.key));
  if (sub && !same) { await sub.unsubscribe(); sub = null; }                 // paired with another PC before
  if (!sub) sub = await sw.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(st.key) });
  const j = sub.toJSON();
  return call("push", { endpoint: j.endpoint, p256dh: j.keys.p256dh, auth: j.keys.auth, quiet, test });
}
function drawNotes(st) {
  $("bell").className = "round" + (st && st.on ? " on" : localStorage.getItem("bell") ? "" : " new");
  if ($("notes").hidden) return;
  const why = !window.isSecureContext ? "Notifications need the secure address. On your PC: Settings, Phone, Use it anywhere."
    : inBrowserOnIos ? "On an iPhone, first tap Share, then Add to Home Screen, and open Studio Light from there."
    : !canPush ? "This browser cannot show notifications. Use Chrome, or Safari on iOS 16.4 or newer."
    : Notification.permission === "denied" ? "The phone blocks notifications for this app. Allow them in the settings of the phone."
    : st && !st.ok ? "The Studio on your PC needs its update to finish. Close it and start it again." : "";
  if (why) return $("notebox").replaceChildren(el("div", "none", why));
  if (!st) return $("notebox").replaceChildren(el("div", "none", "Loading…"));
  const toggle = (name, more, on, tap) => {
    const b = el("button", "switch", el("span", "", name, more ? el("small", "", more) : null), el("i"));
    b.setAttribute("role", "switch"); b.setAttribute("aria-checked", on);
    b.onclick = async () => {
      b.disabled = true; $("noteerr").textContent = "";
      try { st = await tap(); } catch (e) { $("noteerr").textContent = e.message; }
      drawNotes(st);
    };
    return b;
  };
  $("notebox").replaceChildren(toggle("Tell me on this phone", "", st.on, async () => {
    if (st.on) {
      const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription();
      if (sub) await sub.unsubscribe();
      return call("push", {});
    }
    if ((await Notification.requestPermission()) !== "granted") return st;
    return subscribe(st, false, true);
  }));
  if (st.on) $("notebox").append(toggle("Quiet while I use the PC", "No message when the PC's mouse or keyboard was used in the last minute.",
    st.quiet, () => subscribe(st, !st.quiet, false)));
}
let asked = false;
async function loadNotes() {
  asked = true;
  drawNotes(null);
  try {
    let st = await call("push");
    // The phone may give out a new address by itself; the PC must know the one of today.
    if (st.on && canPush && Notification.permission === "granted") {
      const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription();
      if (!sub || sub.endpoint !== st.endpoint) st = await subscribe(st, st.quiet, false);
    }
    drawNotes(st);
  } catch (e) { $("noteerr").textContent = e.message; }
}
$("bell").onclick = () => { localStorage.setItem("bell", "1"); $("noteerr").textContent = ""; openOver("notes"); loadNotes(); };

function grow() { const t = $("text"); t.style.height = "auto"; t.style.height = t.scrollHeight + "px"; drawGo(); }
$("text").oninput = () => { drafts[open] = $("text").value; grow(); };
$("back").onclick = () => { if (fromList) history.back(); else location.replace("#/"); };

// --- one timer, and none while the phone sleeps ------------------------------------------------
async function tick() {
  clearTimeout(timer);
  if (held) held.abort("new");
  if (document.hidden) return;
  if (starting) return show("chat");          // nothing to read yet
  const my = ++turn, chat = open, stop = held = new AbortController();
  // An open chat asks again at once: the PC holds the question until there is something new.
  let next = chat ? 60 : 2500;
  try {
    const d = await call(chat ? "chats/" + encodeURIComponent(chat) + "?limit=" + limit + "&have=" + have + "&seen=" + seen + "&agent=" + encodeURIComponent(who)
      : "chats", null, stop);
    if (my !== turn) return;
    if (chat) {
      opened(chat, d.now);
      have = d.v; seen = d.seen;
      began = d.working && d.elapsed ? Date.now() - d.elapsed * 1000 : 0;
      drawFeed(d); clock(); show("chat");
      if (d.rows && !newSince) keep("c " + chat + "|" + who, { name: d.name, face: d.face, rows: d.rows.slice(-60) });
    }
    else { skew = Date.now() / 1000 - d.now; if (!read[""]) opened("", d.now); all = d.chats; $("pc").textContent = d.pc; drawList(); show("list"); keep("list", { pc: d.pc, chats: d.chats }); if (!asked) loadNotes(); }
  } catch (e) {
    if (my !== turn || !$("pair").hidden) return;
    if (chat && $("offline").hidden) $("senderr").textContent = e.message;
    next = 2500;
  }
  clearTimeout(timer);
  timer = setTimeout(tick, next);
}
function route() {
  const m = location.hash.match(/^#\/([cn])\/([^/]+)(?:\/(.+))?$/);
  const to = m ? decodeURIComponent(m[2]) : "", agent = to ? chosen[to] || (m[3] ? decodeURIComponent(m[3]) : "") : "";
  const begin = !!m && m[1] === "n";
  if (!to) fromList = false;
  if (to !== open) { shots = []; newSince = 0; hideOvers(); }
  if (to !== open || agent !== who || begin !== starting) {
    if (begin !== starting) menu = null;
    starting = begin;
    nodes.clear();
    const next = agent && to === open && menu && menu.agents.find((a) => a.id === agent);
    who = agent; face = next || null;
    open = to; limit = 200; drawn = ""; waiting = null; folds.clear();
    rows = []; have = ""; seen = ""; last = null; began = 0;
    $("feed").replaceChildren(); $("senderr").textContent = ""; $("busy").hidden = true;
    $("name").textContent = (all.find((c) => c.id === to) || {}).name || "";
    $("agent").replaceChildren(...(face ? [mark(face), face.name] : []));
    drawModel(); loadMenu(); drawShots();
    $("text").value = drafts[to] || "";
    if (starting) {
      $("feed").replaceChildren(el("div", "none", "A new chat. Write the first message."));
    } else if (to) {
      const old = kept("c " + to + "|" + who);            // at once; the PC's answer replaces it
      if (old && old.face) drawFeed({ ...old, working: false, old: true });
    }
    if (to) { show("chat"); grow(); } else if (all.length) show("list");
  }
  $("again").hidden = starting;
  tick();
}
window.onhashchange = route;
const before = kept("list");
if (before) { all = before.chats; $("pc").textContent = before.pc; }
document.onvisibilitychange = () => { if ($("pair").hidden) tick(); };

// --- the microphone: Greek and English, written down by the PC -------------------------------------
let rec = null, lang = localStorage.getItem("lang") || (/^el/i.test(navigator.language) ? "el" : "en");
const drawLang = () => { $("lang").textContent = lang === "el" ? "ΕΛ" : "EN"; };
drawLang();
$("lang").onclick = () => { lang = lang === "el" ? "en" : "el"; localStorage.setItem("lang", lang); drawLang(); };
$("mic").onclick = async () => {
  if (rec) return rec.stop();
  $("senderr").textContent = "";
  if (!window.isSecureContext || !navigator.mediaDevices || !window.MediaRecorder) {
    $("senderr").textContent = "The microphone needs the secure address. On your PC: Settings, Phone, Use it anywhere.";
    return;
  }
  let mic;
  try { mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
  catch (e) { $("senderr").textContent = "The phone does not allow the microphone for this page."; return; }
  call("voice?lang=" + lang, new Blob([])).catch(() => {});          // wake the model while the user speaks
  const parts = [], to = open, spoken = lang;
  const type = ["audio/webm;codecs=opus", "audio/mp4"].find((t) => MediaRecorder.isTypeSupported(t));
  rec = new MediaRecorder(mic, { ...(type ? { mimeType: type } : {}), audioBitsPerSecond: 32000 });
  rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
  const limitTimer = setTimeout(() => rec && rec.stop(), 180000);
  rec.onstop = async () => {
    const kind = rec.mimeType;
    clearTimeout(limitTimer);
    rec = null;
    mic.getTracks().forEach((t) => t.stop());
    $("micbox").className = "busy";
    try {
      const said = (await call("voice?lang=" + spoken, new Blob(parts, { type: kind }))).text;
      if (!said) throw Error("I heard no speech.");
      // The words wait in the box, so a wrong one can be corrected before it is sent.
      const old = to === open ? $("text").value : drafts[to] || "";
      const text = (old.trim() ? old.trimEnd() + " " : "") + said;
      drafts[to] = text;
      if (to === open) { $("text").value = text; grow(); }
    } catch (e) { $("senderr").textContent = e.message; }
    $("micbox").className = "";
  };
  rec.start();
  $("micbox").className = "rec";
};
if (window.visualViewport) {
  const fit = () => document.documentElement.style.setProperty("--h", window.visualViewport.height + "px");      // the keyboard
  window.visualViewport.onresize = () => { if (window.visualViewport.scale < 1.02) fit(); };      // not two fingers
  fit();
}

const scanned = location.hash.match(/^#([A-Z0-9]{4}-?[A-Z0-9]{4})$/i);
if (scanned) {
  history.replaceState(null, "", "/");
  $("code").value = scanned[1]; $("code").oninput();
  show("pair");
  if (!inBrowserOnIos) connect();
} else route();
