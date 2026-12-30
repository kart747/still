"use strict";
// Everything from the server is put in as text or as attributes of new elements, never as HTML.

const main = document.getElementById("main"), left = document.getElementById("left");
const right = document.getElementById("right"), problem = document.getElementById("problem");
const SVG = "http://www.w3.org/2000/svg";
const HOUR = 3600e3;

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...kids.filter((k) => k !== null && k !== undefined && k !== false));
  return e;
}
const minutes = (m) => (m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m` : `${m}m`);
const time = (s) => (s > 0 && s < 60 ? "<1m" : minutes(Math.floor(s / 60)));
const clock = (ms) => new Date(ms).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});
const dayOf = (iso) => new Date(`${iso}T12:00`);
const dayName = (iso, long) =>
  dayOf(iso).toLocaleDateString("en-GB", long ? {weekday: "short", day: "numeric", month: "short"} : {weekday: "short"}).replace(",", "").toLowerCase();

async function ask(path, body, raw) {
  let r;
  try {
    r = await fetch(path, body === undefined ? {} : {method: "POST", body: raw ? body : JSON.stringify(body)});
  } catch {
    throw new Error("not connected");
  }
  const answer = await r.json();
  if (!r.ok) throw new Error(answer.error);
  return answer;
}
const say = (text) => { if (problem.textContent !== text) problem.textContent = text; };
/** Run a click's work; a failure is shown at the bottom. True when it worked. */
async function doing(work) {
  try { await work(); say(""); return true; } catch (e) { say(e.message); return false; }
}

// ---- today
function line(d, said) {
  const span = d.axis_end - d.axis_start, x = (t) => ((t - d.axis_start) / span) * 1000;
  const svg = document.createElementNS(SVG, "svg");
  const rect = (a, w, y, h, fill) => {
    const r = document.createElementNS(SVG, "rect");
    for (const [k, v] of Object.entries({x: a, width: w, y, height: h, fill})) r.setAttribute(k, v);
    svg.append(r);
  };
  svg.setAttribute("viewBox", "0 0 1000 40");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("tabindex", "0");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Your day as a line. Use the left and right arrow keys to read it.");
  rect(0, 1000, 19, 2, "var(--line)");
  // red last, so that a short slip is not covered by its neighbours
  for (const bad of [false, true]) {
    for (const s of d.segments) {
      if (s.distracting === bad) rect(x(s.start), Math.max(1, x(s.end) - x(s.start)), 16, 8, bad ? "var(--red)" : "var(--white)");
    }
  }
  let at = -1;
  const rest = () => { at = -1; said.className = "said red"; said.textContent = d.total_s ? `${time(d.distracting_s)} distracting` : ""; };
  const show = (i) => {
    at = i;
    const s = d.segments[i];
    said.className = s.distracting ? "said red" : "said";
    said.textContent = `${s.label} · ${clock(s.start)} · ${time((s.end - s.start) / 1000)}${s.distracting ? " · distracting" : ""}`;
  };
  svg.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect(), t = d.axis_start + ((e.clientX - box.left) / box.width) * span;
    let best = -1, far = (span / box.width) * 6;              // within 6 pixels
    d.segments.forEach((s, i) => {
      const gap = Math.max(s.start - t, t - s.end, 0);
      if (gap < far) { best = i; far = gap; }
    });
    if (best < 0) rest(); else show(best);
  });
  svg.addEventListener("pointerleave", rest);
  svg.addEventListener("blur", rest);
  svg.addEventListener("keydown", (e) => {
    const step = {ArrowLeft: -1, ArrowRight: 1}[e.key];
    if (!step || !d.segments.length) return;
    e.preventDefault();
    show(at < 0 ? (step > 0 ? 0 : d.segments.length - 1) : Math.min(d.segments.length - 1, Math.max(0, at + step)));
  });
  rest();
  const hours = el("div", {class: "hours", "aria-hidden": "true"});
  const every = [1, 2, 3, 4, 6].find((n) => span / HOUR / n <= 7) || 6;
  for (let t = d.axis_start; t <= d.axis_end; t += every * HOUR) {
    const mark = el("span", {}, clock(t).slice(0, 2));
    mark.style.left = `${x(t) / 10}%`;
    hours.append(mark);
  }
  return el("div", {class: "day"}, svg, hours);
}

function drawToday(d) {
  const said = el("p", {class: "said"});
  const day = line(d, said);
  if (!d.total_s) { said.className = "said quiet"; said.textContent = "nothing recorded yet"; }
  left.textContent = d.now ? `● now  ${d.now}` : "○ resting";
  right.replaceChildren(d.total_s ? el("button", {onclick: () => { location.hash = "apps"; }}, "apps ›") : "");
  main.replaceChildren(el("div", {class: "middle"},
    el("button", {class: "big", title: "See your apps", onclick: () => { if (d.total_s) location.hash = "apps"; }}, time(d.total_s)), day, said));
}

// ---- receipt
function drawReceipt(d, first, back) {
  const row = (a, b, cls = "") => el("div", {class: `row ${cls}`}, el("span", {title: a}, a), el("span", {}, b));
  const cut = () => el("div", {class: "cut"});
  const paper = el("div", {class: first ? "receipt print" : "receipt"},
    el("div", {class: "head"}, dayName(d.date, true)), cut(),
    ...d.receipt.map((r) => row(r.label, r.minutes ? minutes(r.minutes) : "<1m", r.distracting ? "red" : "")),
    d.receipt.length ? cut() : null,
    row("total", time(d.total_s), "total"), row("distracting", time(d.distracting_s), "red"), cut(),
    el("div", {class: "end"}, d.total_s ? "no refunds on time" : "nothing recorded"));
  [...paper.children].forEach((c, i) => c.style.setProperty("--i", i));
  left.replaceChildren(el("button", {onclick: () => { location.hash = back; }}, "‹ back"));
  right.replaceChildren();
  main.replaceChildren(paper);
}

// ---- week
function drawWeek(w) {
  const said = el("p", {class: "said"});
  const change = w.change === null ? "" : Math.abs(w.change) < 0.005 ? ", same as the week before"
    : `, ${Math.abs(Math.round(w.change * 100))}% ${w.change < 0 ? "less" : "more"} than the week before`;
  const rest = () => { said.className = "said red"; said.textContent = `${time(w.distracting_s)} distracting${change}`; };
  const max = Math.max(1, ...w.days.map((d) => d.total_s));
  const bars = w.days.map((d, i) => {
    const good = el("b"), bad = el("b");
    good.style.height = `${((d.total_s - d.distracting_s) / max) * 100}%`;
    bad.style.height = `${(d.distracting_s / max) * 100}%`;
    const text = `${dayName(d.date, true)} · ${time(d.total_s)} · ${time(d.distracting_s)} distracting`;
    const show = () => { said.className = "said"; said.textContent = text; };
    return el("button", {class: i === w.days.length - 1 ? "now" : "", "aria-label": text, onclick: () => { location.hash = `day/${d.date}`; },
      onpointerenter: show, onfocus: show, onpointerleave: rest, onblur: rest}, el("i", {}, good, bad), dayName(d.date));
  });
  rest();
  left.textContent = "last 7 days";
  right.replaceChildren(el("button", {onclick: () => { location.hash = "details"; }}, "details ›"));
  main.replaceChildren(el("div", {class: "middle week"}, el("div", {class: "big"}, time(w.total_s)), said, el("div", {class: "bars"}, ...bars)));
}

// ---- focus
const remaining = (ms) => { const t = Math.max(0, Math.ceil(ms / 1000)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
let tick = 0;
function drawFocus({session: s, deep}) {
  clearInterval(tick);
  const slips = s && `${time(s.productive_s)} on task · ${time(s.distracted_s)} distracted · ${s.slips} ${s.slips === 1 ? "slip" : "slips"}`;
  if (s && s.active && s.until > Date.now()) {
    const big = el("div", {class: "big", role: "timer"}), done = el("b");
    const count = () => {
      const now = Date.now();
      big.textContent = remaining(s.until - now);
      done.style.width = `${Math.min(100, ((now - s.started) / (s.until - s.started)) * 100)}%`;
      if (now >= s.until) { clearInterval(tick); drawn = ""; refresh(); }
    };
    tick = setInterval(count, 1000);
    count();
    left.textContent = `● focusing until ${clock(s.until)}`;
    right.replaceChildren(el("button", {onclick: () => doing(async () => { await ask("/api/focus/stop", {}); await load(); })}, "stop"));
    main.replaceChildren(el("div", {class: "middle"}, big, el("div", {class: "through"}, done), el("p", {class: s.distracted_s ? "said red" : "said quiet"}, slips)));
    return;
  }
  const said = el("p", {class: "said"});
  const rest = () => { said.className = "said"; said.textContent = `${time(deep[deep.length - 1].seconds)} deep work today`; };
  const max = Math.max(1, ...deep.map((d) => d.seconds));
  const bars = deep.map((d, i) => {
    const bar = el("b"), text = `${dayName(d.date, true)} · ${time(d.seconds)} deep work`;
    bar.style.height = `${Math.max(d.seconds ? 1 : 0, (d.seconds / max) * 100)}%`;
    const show = () => { said.textContent = text; };
    return el("button", {class: i === deep.length - 1 ? "now" : "", "aria-label": text, onclick: show, onpointerenter: show, onfocus: show,
      onpointerleave: rest, onblur: rest}, el("i", {}, bar), dayName(d.date));
  });
  rest();
  left.textContent = s ? `last session: ${slips}` : "deep work: long stretches on task, without a break";
  right.replaceChildren();
  const start = (m) => el("button", {class: "big", "aria-label": `Focus for ${m} minutes`,
    onclick: () => doing(async () => { await ask("/api/focus/start", {minutes: m}); await load(); })}, String(m));
  main.replaceChildren(el("div", {class: "middle focus"}, el("div", {class: "starts"}, start(25), start(50), start(90)),
    el("p", {class: "said quiet"}, "pick your minutes to start"), el("div", {class: "bars low"}, ...bars), said));
}

// ---- details
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const hour = (h) => `${String(h % 24).padStart(2, "0")}:00`;
function drawDetails(d) {
  left.replaceChildren(el("button", {onclick: () => { location.hash = "week"; }}, "‹ back"));
  right.replaceChildren();
  const parts = [];
  if (d.goals.length) {
    parts.push(el("h2", {}, "goals"), ...d.goals.map((g) => {
      const n = g.met.filter(Boolean).length;
      return el("div", {class: "goal"}, el("span", {}, g.name),
        el("span", {class: "marks", "aria-hidden": "true"}, ...g.met.map((m, i) => el("i", {class: m ? "met" : "", title: `${dayName(g.days[i], true)}: ${m ? "met" : "missed"}`}))),
        el("span", {class: "quiet"}, `${n} of ${g.met.length}`));
    }));
  }
  const max = Math.max(...d.heat.flat());
  if (max > 0) {
    const w = d.worst, plain = w ? `mostly ${hour(w.hour)} to ${hour(w.hour + 2)}${w.weekdays.length ? `, ${w.weekdays.join(", ").toLowerCase()}` : ""}` : "";
    const said = el("p", {class: "quiet"}, plain);
    const grid = el("div", {class: "heat", role: "img", "aria-label": `When you get distracted: ${plain || "no clear pattern"}`, onpointerleave: () => { said.textContent = plain; }});
    d.heat.forEach((row, day) => {
      grid.append(el("span", {}, DAYS[day]));
      row.forEach((v, h) => {
        const cell = el("i", {onpointerenter: () => { said.textContent = `${DAYS[day]} ${hour(h)} · ${Math.round(v)}m distracting`; }}), fill = el("b");
        fill.style.opacity = v ? 0.15 + 0.85 * (v / max) : 0;
        cell.append(fill);
        grid.append(cell);
      });
    });
    grid.append(el("span"), ...[0, 6, 12, 18].map((h) => el("em", {}, String(h).padStart(2, "0"))));
    parts.push(el("h2", {}, "when you slip"), grid, said);
  }
  if (d.unsorted.length) {
    parts.push(el("h2", {}, "not sorted yet"), ...d.unsorted.map((u) => {
      const pick = el("select", {"aria-label": `Category for ${u.label}`, disabled: !d.can_sort}, el("option", {value: ""}, "sort…"), ...d.categories.map((c) => el("option", {}, c)));
      pick.addEventListener("change", async () => {
        if (!pick.value) return;
        pick.disabled = true;
        say("sorting…");
        const ok = await doing(async () => { await ask("/api/sort", {field: u.field, key: u.key, device: u.device, category: pick.value}); pick.blur(); await load(); });
        if (!ok) { pick.disabled = false; pick.value = ""; }
      });
      return el("div", {class: "goal"}, el("span", {title: u.label}, u.label), el("span", {class: "quiet"}, time(u.seconds)), pick);
    }));
  }
  main.replaceChildren(parts.length ? el("div", {class: "details"}, ...parts) : el("p", {class: "middle quiet"}, "nothing to show yet"));
}

// ---- later
const link = (url) => el("a", {class: "act", href: url, target: "_blank", rel: "noopener noreferrer"}, "open");
let later = null;                                 // the open Later page: what is typed survives a refresh
function openLater() {
  const box = el("textarea", {rows: 1, maxlength: 10000, "aria-label": "Save for later", placeholder: "save a link or a note for later"});
  let busy = false;
  const save = async () => {
    const text = box.value;
    if (busy || !text.trim()) return;
    busy = true;
    await doing(async () => { await ask("/api/later/add", {text}); if (box.value === text) box.value = ""; await load(); });
    busy = false;
  };
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); save(); }
  });
  later = {list: el("ul", {class: "list"})};
  main.replaceChildren(later.list, el("div", {class: "write"}, box, el("button", {class: "act", onclick: save}, "save")));
  box.focus();
}
function drawLater(items) {
  if (!later) openLater();
  left.textContent = `${items.length} waiting`;
  right.replaceChildren();
  later.list.replaceChildren(...(items.length ? items.map((i) => el("li", {},
    el("div", {class: "meta"}, el("span", {}, i.added), i.link && link(i.link),
      el("button", {class: "act", onclick: () => doing(async () => { await ask("/api/later/done", {id: i.id}); await load(); })}, "done")),
    el("p", {class: "body"}, i.text.length > 2000 ? `${i.text.slice(0, 2000)}…` : i.text)))
    : [el("li", {class: "quiet"}, "Nothing saved. Write below, or in the phone app's chat tap save for later.")]));
}

// ---- chat
let chat = null;                                  // the open chat page: its list and box survive a refresh
function openChat(demo) {
  const list = el("ul", {class: "list chat"});
  const box = el("textarea", {rows: 1, maxlength: 10000, "aria-label": "Message for the phone", placeholder: demo ? "sending is off in the demo" : "message for the phone", disabled: demo});
  const pick = el("input", {type: "file", multiple: true, hidden: true});
  const status = el("span", {class: "quiet"});
  let busy = false;
  const send = async (work) => {
    if (busy || demo) return;
    busy = true;
    status.textContent = "sending…";
    await doing(async () => { await work(); chat.stick = true; await load(); });
    busy = false;
    status.textContent = "";
  };
  const sendText = () => {
    const text = box.value;
    if (text.trim()) send(async () => { await ask("/api/chat/text", {text}); if (box.value === text) box.value = ""; });
  };
  const sendFiles = (files) => files.length && send(async () => {
    for (const f of files) {
      if (f.size > 100 * 1024 * 1024) throw new Error(`${f.name} is over the 100 MB limit`);
      await ask(`/api/chat/file?name=${encodeURIComponent(f.name)}`, f, true);
    }
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendText(); }
  });
  pick.addEventListener("change", () => { sendFiles([...pick.files]); pick.value = ""; });
  const write = el("div", {class: "write"}, box, status,
    el("button", {class: "act", disabled: demo, onclick: () => pick.click()}, "file"),
    el("button", {class: "act", disabled: demo, onclick: sendText}, "send"), pick);
  chat = {list, stick: true, write, sendFiles, was: ""};
  main.replaceChildren(list, write);
  if (!demo) box.focus();
}
function drawChat({demo, items}) {
  if (!chat) openChat(demo);
  left.textContent = "";
  right.replaceChildren();
  const now = JSON.stringify(items);
  if (now === chat.was) return;                   // redrawing would drop a text selection
  const low = main.scrollHeight - main.scrollTop - main.clientHeight < 40;
  chat.was = now;
  const act = (path, i) => () => doing(async () => { await ask(path, {id: i.id}); await load(); });
  chat.list.replaceChildren(...(items.length ? items.map((i) => {
    const copy = el("button", {class: "act", onclick: () => doing(async () => {
      await navigator.clipboard.writeText(i.body);
      copy.textContent = "copied";
      setTimeout(() => { copy.textContent = "copy"; }, 1200);
    })}, "copy");
    return el("li", {class: i.mine ? "mine" : ""},
      el("div", {class: "meta"}, el("span", {}, i.mine ? `${i.received ? "received" : "waiting for the phone"} · ${i.when}` : `phone · ${i.when}`),
        i.link && link(i.link), i.can_open && el("button", {class: "act", onclick: act("/api/chat/open", i)}, "open"),
        i.kind === "text" ? copy : null, el("button", {class: "act", onclick: act("/api/chat/remove", i)}, "remove")),
      el("p", {class: "body"}, i.kind === "file" ? `${i.body}  ${i.size}` : i.body));
  }) : [el("li", {class: "quiet"}, "Nothing yet. Write below, or on the phone: Share → Send to laptop.")]));
  if (low || chat.stick) main.scrollTop = main.scrollHeight;
  chat.stick = false;
}
document.addEventListener("dragover", (e) => { e.preventDefault(); chat?.write.classList.add("over"); });
document.addEventListener("dragleave", () => chat?.write.classList.remove("over"));
document.addEventListener("drop", (e) => {
  e.preventDefault();                             // else the browser opens the file over the page
  chat?.write.classList.remove("over");
  chat?.sendFiles([...e.dataTransfer.files]);
});

// ---- pages
let shown = "", drawn = "", turn = 0;
const page = () => location.hash.slice(1) || "today";

async function load() {
  const p = page(), first = p !== shown, mine = ++turn;
  const day = /^day\/(\d{4}-\d\d-\d\d)$/.exec(p);
  const path = day ? `/api/day?date=${day[1]}` : {week: "/api/week", focus: "/api/focus", details: "/api/details", later: "/api/later", chat: first ? "/api/chat" : "/api/chat?check=1"}[p] || "/api/day";
  const d = await ask(path);
  if (mine !== turn || p !== page()) return;      // a newer answer is on its way
  if (d.demo !== undefined) document.getElementById("demo").hidden = !d.demo;
  const now = JSON.stringify(d);
  if (!first && now === drawn && p !== "chat") return;
  if (!first && p !== "chat" && main.querySelector(":hover:is(svg, .bars button), svg:focus, .bars button:focus, select:focus, .heat:hover")) return;   // being read
  if (first) { chat = later = null; clearInterval(tick); main.scrollTop = 0; }
  shown = p;
  drawn = now;
  if (day) drawReceipt(d, first, "week");
  else if (p === "apps") drawReceipt(d, first, "today");
  else if (p === "week") drawWeek(d);
  else if (p === "focus") drawFocus(d);
  else if (p === "details") drawDetails(d);
  else if (p === "later") drawLater(d);
  else if (p === "chat") drawChat(d);
  else drawToday(d);
}

let timer = 0;
async function refresh() {
  clearTimeout(timer);
  if (!document.hidden) {
    try {
      await load();
      if (problem.textContent === "not connected") say("");
    } catch (e) { say(e.message); }
  }
  clearTimeout(timer);
  timer = setTimeout(refresh, problem.textContent === "not connected" || page() === "chat" ? 4000 : 30000);
}
function turnTo() {
  const p = page(), tab = p === "apps" ? "today" : p === "details" || p.startsWith("day/") ? "week" : p;
  for (const a of document.querySelectorAll("nav a")) {
    if (a.hash === `#${tab}`) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  say("");
  refresh();
}
addEventListener("hashchange", turnTo);
document.addEventListener("visibilitychange", refresh);
addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (page() === "apps") location.hash = "today";
  else if (page() === "details" || page().startsWith("day/")) location.hash = "week";
});
turnTo();
