// Territory Command dashboard. Talks only to the local advisor server.
// Every piece of text from the game, the feed or teammates is shown with
// textContent, never as HTML.
"use strict";

(() => {
  // ------------------------------------------------------------ key ---
  let KEY = "";
  let pageVersion = "";   // the version this page was loaded with
  // Phone access (tailnet https) instead of a browser on the PC: the key is kept on the phone, so the
  // home-screen app opens without pairing again.
  const PHONE = location.protocol === "https:";
  // Opened inside the EDRC phone remote: edremote serves this page under .../ta/ and adds the key on the PC,
  // so the page holds no key and never pairs. BASE is that path prefix ("" on the PC).
  const BASE = (/^(.*\/ta)\//.exec(location.pathname) || [null, ""])[1];
  const EDRC = !!BASE;
  if (EDRC) { KEY = "edrc"; history.replaceState(null, "", location.pathname); }
  const m =/[#&]k=([A-Za-z0-9_-]{32,})/.exec(location.hash);
  if (m) {
    KEY = m[1];
    try { sessionStorage.setItem("edt-key", KEY); } catch (e) { /* private window */ }
    history.replaceState(null, "", location.pathname);
  } else if (!EDRC) {
    try { KEY = sessionStorage.getItem("edt-key") || ""; } catch (e) { KEY = ""; }
    if (!KEY && PHONE) try { KEY = localStorage.getItem("edt-key") || ""; } catch (e) { KEY = ""; }
  }
  if (PHONE) document.documentElement.classList.add("phone");
  if (EDRC) document.documentElement.classList.add("edrc");
  // In the Territory iPhone app's own link the page has no web server: modules and reloads go through the app's page.
  const load = (path) => (window.EDT_MODULE ? window.EDT_MODULE(path) : import(BASE + path));
  const again = () => (window.EDT_RELOAD ? window.EDT_RELOAD() : location.reload());

  // ---------------------------------------------------------- helpers ---
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "style") n.style.cssText = v;   // CSSOM, allowed by the strict CSP
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const k of kids.flat()) {
      if (k === null || k === undefined || k === false) continue;
      n.append(k instanceof Node ? k : document.createTextNode(String(k)));
    }
    return n;
  }

  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); return n; }

  // The page asks some things every second or two. While an answer is on its way, asking again waits for that one, so a
  // slow moment on the PC never fills the browser's few connections with the same question.
  const flying = new Map();
  async function api(path, body) {
    if (body !== undefined) {
      try { return await askPc(path, body); } finally { flying.clear(); }     // what was asked before a change is out of date
    }
    if (!flying.has(path)) { const r = inTurn(path); flying.set(path, r); r.catch(() => {}).then(() => { if (flying.get(path) === r) flying.delete(path); }); }
    return structuredClone(await flying.get(path));
  }
  // Questions the PC passes on to outside sites can take ten seconds. A browser has six connections to one place, so these
  // get three at most and the map, the search and the ship's status always have the others.
  const SLOW = /^\/api\/(active|shop|builds|missions|market\/|system\?|live\/)/, line = [];
  let slowNow = 0;
  async function inTurn(path) {
    if (!SLOW.test(path)) return askPc(path);
    if (slowNow >= 3) await new Promise((go) => line.push(go)); else slowNow += 1;
    try { return await askPc(path); } finally { const go = line.shift(); if (go) go(); else slowNow -= 1; }
  }
  async function askPc(path, body) {
    const opts = { headers: { "X-ED-Key": KEY } };
    if (body !== undefined) {
      opts.method = "POST";
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const r = await fetch(BASE + path, opts);
    if (r.status === 401) {
      if (PHONE && !EDRC) { showPair("This phone is not paired, or the PC made a new key."); throw new Error("Not paired."); }
      throw new Error("This window has no access key. Open the dashboard from COVAS:NEXT or the command line again.");
    }
    const j = await r.json();
    if (j && j.error) throw Object.assign(new Error(j.error), { answer: j });   // what else the PC knew
    return j;
  }

  // Pairing a phone: the PC's Phone page shows a 6-digit code for 5 minutes; the phone trades it for the key.
  function showPair(why) {
    if ($("#pair")) return;
    const input = el("input", { inputmode: "numeric", autocomplete: "one-time-code", maxlength: "6", pattern: "[0-9]*",
                                placeholder: "000000", "aria-label": "Pairing code" });
    const msg = el("p", { class: "note", role: "status" }, why || "");
    const form = el("form", { class: "pair-form" }, input, el("button", { class: "btn", type: "submit" }, "Pair"));
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      msg.textContent = "Pairing...";
      try {
        const r = await fetch(BASE + "/api/phone/claim", { method: "POST", headers: { "Content-Type": "application/json" },
                                                    body: JSON.stringify({ code: input.value.trim() }) });
        const j = await r.json();
        if (!j.key) { msg.textContent = j.error || "Pairing failed."; return; }
        try { localStorage.setItem("edt-key", j.key); sessionStorage.setItem("edt-key", j.key); } catch (e) { /* ignore */ }
        location.reload();
      } catch (e) { msg.textContent = "Could not reach the PC: " + e.message; }
    });
    document.body.append(el("div", { class: "pair", id: "pair", role: "dialog", "aria-label": "Pair this phone" },
      el("div", { class: "pair-box" },
        el("h1", {}, "Pair this phone"),
        el("p", {}, "On the PC, open Territory Command, go to Settings, then Phone, and press Pair a phone. Type the 6-digit code here."),
        form, msg)));
    input.focus();
  }

  let toastTimer = 0;
  function toast(text, bad) {
    const t = $("#toast");
    t.textContent = text;
    t.className = "toast" + (bad ? " err" : "");
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 3800);
  }

  function note(id, text, bad) {
    const n = $(id);
    if (!n) return;
    n.textContent = text || "";
    n.classList.toggle("err", !!bad);
  }

  const pct = (v) => (v === null || v === undefined || isNaN(v)) ? "" : `${Number(v).toFixed(1)}%`;
  const fmtNum = (v) => (v === null || v === undefined) ? "" : Number(v).toLocaleString();
  const title = (s) => String(s || "").replace(/_/g, " ");

  function bar(value, max, cls) {
    const w = Math.max(0, Math.min(100, (value / (max || 100)) * 100));
    return el("div", { class: "bar" + (cls ? " " + cls : "") }, el("i", { style: `width:${w}%` }));
  }

  function form(f) {
    const o = {};
    for (const x of f.elements) {
      if (!x.name) continue;
      o[x.name] = x.type === "checkbox" ? x.checked : x.value.trim();
    }
    return o;
  }

  // ------------------------------------------------------------ state ---
  // "$EXT_PANEL_ColonisationShip; Whitford Gateway" (a colony ship in the journal) -> "Colonisation ship: Whitford Gateway".
  const stationName = (n) => (typeof n === "string" && n.startsWith("$EXT_PANEL_ColonisationShip")
    ? "Colonisation ship: " + n.split(";").slice(1).join(";").trim() : n);
  const S = { overview: null, camp: {}, strategies: {}, commsAfter: 0, sim: null, replay: null };

  // -------------------------------------------------------------- tabs ---
  const loaders = {};
  // The side menu holds the groups; the bar at the top of the page holds the group's pages.
  const lastIn = {};
  const ALONE = new Set($$(".grp").map((g) => g.dataset.grp).filter((g) => $$(`.tab[data-grp="${g}"]`).length === 1));
  const PAGE_KEY = "edt-page";   // the page to come back to, whenever this window loads again
  function show(tab) {
    const btn = $(`.tab[data-tab="${tab}"]`);
    const grp = btn ? btn.dataset.grp : "";
    if (grp) lastIn[grp] = tab;
    $$(".grp").forEach((b) => b.classList.toggle("on", b.dataset.grp === grp));
    $$(".fav").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
    $$(".tab[data-tab]").forEach((b) => { b.classList.toggle("on", b.dataset.tab === tab); b.hidden = b.dataset.grp !== grp; });
    const solo = ALONE.has(grp);                  // a section with one page needs no page bar
    $("#pages").hidden = solo; $(".main").classList.toggle("solo", solo && tab !== "market"); $(".main").scrollTop = 0;
    $$(".view").forEach((v) => v.classList.toggle("on", v.id === "v-" + tab));
    try { localStorage.setItem(PAGE_KEY, tab); } catch (e) { /* ignore */ }
    document.body.classList.toggle("map-on", tab === "map");
    document.body.classList.remove("ios-comms");
    iosMark();
    if (!$("#ph-sheet").hidden) closeSheet();
    if (loaders[tab]) loaders[tab]();
  }
  // ------------------------------------------------------- phone layout ---
  // On a narrow screen: a tab bar along the bottom for the sections and Comms, the page's name in the nav bar once
  // its large title scrolls away, and the ship status in a sheet from the state at the right of the nav bar.
  const IOS_ICONS = {
    advisor: '<path d="M6 21V4h11l-2.5 4L17 12H6"/>',
    missions: '<path d="M5 4h14v16H5zM8.5 9h7M8.5 12.5h7M8.5 16h4"/>',
    markets: '<path d="M4 20V10M10 20V4M16 20v-8M21 20H3"/>',
    galaxy: '<circle cx="12" cy="12" r="2"/><ellipse cx="12" cy="12" rx="9.5" ry="4" transform="rotate(-28 12 12)"/>',
    game: '<path d="M12 3l7 17-7-4-7 4z"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>',
    comms: '<path d="M4 5h16v11H10l-5 4v-4H4z"/>',
  };
  function iosIcon(k) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.innerHTML = IOS_ICONS[k] || "";
    return svg;
  }
  for (const g of $$(".tabs .grp")) {
    $("#ios-tabbar").append(el("button", { class: "ios-tab", type: "button", "data-grp": g.dataset.grp, onclick: () => g.click() },
      iosIcon(g.dataset.grp), el("span", {}, g.dataset.short || g.textContent)));
  }
  $("#ios-tabbar").append(el("button", { class: "ios-tab", type: "button", "data-grp": "comms",
    onclick: () => setComms(!document.body.classList.contains("ios-comms")) }, iosIcon("comms"), el("span", {}, "Comms")));
  function setComms(on) {
    document.body.classList.toggle("ios-comms", on);
    iosMark();
    if (on) { const log = $("#comms-log"); log.scrollTop = log.scrollHeight; }
  }
  function iosMark() {
    const comms = document.body.classList.contains("ios-comms");
    const cur = $(".tab[data-tab].on");
    const grp = cur ? cur.dataset.grp : "";
    $$(".ios-tab").forEach((b) => {
      const on = comms ? b.dataset.grp === "comms" : b.dataset.grp === grp;
      b.classList.toggle("on", on);
      if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    const vh = $(".view.on .vh");
    $("#ios-title").textContent = comms ? "Comms" : (vh ? vh.textContent : (cur ? cur.textContent : ""));
    iosScroll();
  }
  // The small title in the nav bar shows once the page's large title has gone under the bars.
  function iosScroll() {
    const vh = $(".view.on .vh"), bar = $(".view.on .subtabs") || ($("#pages").hidden ? $(".top") : $("#pages"));
    const under = vh && bar ? vh.getBoundingClientRect().bottom < bar.getBoundingClientRect().bottom : !vh;
    document.body.classList.toggle("ios-small", under);
  }
  window.addEventListener("scroll", iosScroll, { passive: true });

  // Ship status sheet: what the desktop shows in the strip and the readout, as rows.
  function openSheet() {
    const sh = clear($("#ph-sheet"));
    const row = (k, v, cls) => el("li", { class: "ios-row" }, el("span", { class: "ios-k" }, k), el("span", { class: "ios-v" + (cls ? " " + cls : "") }, v));
    const strip = $("#strip");
    const ship = [];
    const st = $(".s-state", strip);
    const stv = st && !strip.hidden ? st.textContent : "No game data yet";
    ship.push(row("State", stv.charAt(0).toUpperCase() + stv.slice(1)));
    if (!strip.hidden) {
      for (const it of $$(".s-item", strip)) {
        const v = $(".s-v", it);
        ship.push(row($(".s-k", it).textContent, v.textContent, [...v.classList].filter((c) => c !== "s-v").map((c) => "ios-" + c).join(" ")));
      }
      for (const a of $$(".s-alert", strip)) ship.push(el("li", { class: "ios-row ios-alert" }, a.textContent));
    }
    const adv = $$(".readout > div").map((d) => row($("dt", d).textContent, $("dd", d).textContent));
    const panel = el("div", { class: "ios-sheet" },
      el("div", { class: "ios-sheet-head" }, el("h2", {}, "Ship status"),
        el("button", { class: "btn ghost small ios-done", type: "button", onclick: closeSheet }, "Close")),
      el("ul", { class: "ios-list" }, ...ship),
      el("div", { class: "ios-gname" }, "Advisor"),
      el("ul", { class: "ios-list" }, ...adv));
    sh.append(panel);
    sh.onclick = (e) => { if (e.target === sh) closeSheet(); };
    sh.hidden = false;
    document.body.classList.add("ph-sheet-open");
    $("#ios-status").setAttribute("aria-expanded", "true");
    $(".ios-done", sh).focus();
  }
  function closeSheet() {
    $("#ph-sheet").hidden = true;
    document.body.classList.remove("ph-sheet-open");
    $("#ios-status").setAttribute("aria-expanded", "false");
  }
  $("#ios-status").addEventListener("click", () => ($("#ph-sheet").hidden ? openSheet() : closeSheet()));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#ph-sheet").hidden) closeSheet(); });
  $$(".tab[data-tab]").forEach((b) => b.addEventListener("click", () => show(b.dataset.tab)));
  $$(".grp").forEach((g) => g.addEventListener("click", () => {
    const first = $(`.tab[data-grp="${g.dataset.grp}"]`);
    show(lastIn[g.dataset.grp] || (first && first.dataset.tab));
  }));

  // ------------------------------------------------------- menu layout ---
  // The player's own menu, kept in this browser: the side menu's order ("g:<group>" for a group,
  // "p:<page>" for a page starred into it) and each group's page order. Drag to reorder, or Alt+arrows.
  const MENU_KEY = "edt-menu";
  const menuNav = $(".tabs"), menuBar = $("#pages");
  const GROUPS = $$(".grp").map((g) => g.dataset.grp);
  const PAGES = $$(".tab[data-tab]").map((t) => t.dataset.tab);
  const tabOf = (p) => $(`.tab[data-tab="${p}"]`);
  let layout = { side: GROUPS.map((g) => "g:" + g), pages: {} };
  try {
    const m = JSON.parse(localStorage.getItem(MENU_KEY) || "null");
    if (m && Array.isArray(m.side)) {
      const side = m.side.filter((id, i, a) => a.indexOf(id) === i &&
        ((id.startsWith("g:") && GROUPS.includes(id.slice(2))) || (id.startsWith("p:") && PAGES.includes(id.slice(2)))));
      // a section this saved menu has not seen goes after the one it follows by default
      GROUPS.forEach((g, i) => { if (!side.includes("g:" + g)) side.splice(i ? side.indexOf("g:" + GROUPS[i - 1]) + 1 : 0, 0, "g:" + g); });
      layout = { side, pages: (m.pages && typeof m.pages === "object") ? m.pages : {} };
    }
  } catch (e) { /* ignore */ }
  function saveMenu() {
    try { localStorage.setItem(MENU_KEY, JSON.stringify(layout)); } catch (e) { /* ignore */ }
    $("#menu-reset").hidden = false;
  }

  // Each page button in the top bar gets a star beside it, in one draggable wrapper.
  $$(".tab[data-tab]").forEach((t) => {
    const w = el("span", { class: "tw", draggable: "true", "data-id": "p:" + t.dataset.tab });
    t.replaceWith(w);
    w.append(t, el("button", { class: "star", type: "button", "data-tab": t.dataset.tab, onclick: () => toggleFav(t.dataset.tab) }));
  });
  menuNav.insertBefore(el("button", { class: "menu-reset", type: "button", id: "menu-reset", hidden: "", onclick: resetMenu }, "Reset menu"), $("#ver"));

  function renderSide() {
    $$(".fav").forEach((f) => f.remove());
    const reset = $("#menu-reset");
    // Groups in the saved order; each starred page sits right under its own group, in the order it was starred.
    const starred = layout.side.filter((id) => id.startsWith("p:")).map((id) => id.slice(2));
    for (const id of layout.side) {
      if (!id.startsWith("g:")) continue;
      const g = id.slice(2), node = $(`.grp[data-grp="${g}"]`);
      node.draggable = true;
      node.dataset.id = id;
      menuNav.insertBefore(node, reset);
      for (const p of starred) {
        if (tabOf(p).dataset.grp !== g || ALONE.has(g)) continue;   // it is in the menu already
        const f = el("button", { class: "fav", type: "button", "data-tab": p, "data-grp": g, title: "Starred page", onclick: () => show(p) }, tabOf(p).textContent);
        f.draggable = true;
        f.dataset.id = "p:" + p;
        menuNav.insertBefore(f, reset);
      }
    }
    for (const g of GROUPS) {
      for (const p of (layout.pages[g] || [])) { const t = tabOf(p); if (t && t.dataset.grp === g) menuBar.append(t.parentElement); }
      // pages not in the saved order keep their place at the end
    }
    $$(".star").forEach((s) => {
      const on = layout.side.includes("p:" + s.dataset.tab);
      s.textContent = on ? "★" : "☆";
      s.classList.toggle("on", on);
      s.setAttribute("aria-pressed", on ? "true" : "false");
      s.title = (on ? "Remove " : "Add ") + tabOf(s.dataset.tab).textContent + (on ? " from" : " to") + " the side menu";
      s.setAttribute("aria-label", s.title);
    });
    const cur = $(".tab[data-tab].on");
    $$(".fav").forEach((b) => b.classList.toggle("on", !!cur && b.dataset.tab === cur.dataset.tab));
  }
  function toggleFav(p) {
    const id = "p:" + p;
    const i = layout.side.indexOf(id);
    if (i >= 0) layout.side.splice(i, 1); else layout.side.push(id);
    saveMenu(); renderSide();
  }
  function resetMenu() {
    layout = { side: GROUPS.map((g) => "g:" + g), pages: {} };
    try { localStorage.removeItem(MENU_KEY); } catch (e) { /* ignore */ }
    // page order back to the page's own
    PAGES.forEach((p) => menuBar.append(tabOf(p).parentElement));
    renderSide();
    $("#menu-reset").hidden = true;
  }
  function readOrder(box) {
    if (box === menuNav) { layout.side = $$(".tabs [data-id]").map((n) => n.dataset.id); saveMenu(); renderSide(); return; }   // starred pages follow their group
    else {
      const cur = $(".tab[data-tab].on");
      const g = cur && cur.dataset.grp;
      if (g) layout.pages[g] = $$("#pages .tw").map((w) => w.firstChild).filter((t) => t.dataset.grp === g).map((t) => t.dataset.tab);
    }
    saveMenu();
  }

  // Drag and drop, within one box only. In the side menu items stack down (or across on a narrow window).
  function sortable(box, sel) {
    let dragged = null;
    const across = () => getComputedStyle(box).flexDirection.startsWith("row");
    box.addEventListener("dragstart", (e) => {
      const it = e.target.closest && e.target.closest(sel);
      if (!it || !box.contains(it)) return;
      dragged = it;
      it.classList.add("dragging");
      e.dataTransfer.effectAllowed = "move";
      try { e.dataTransfer.setData("text/plain", it.dataset.id || ""); } catch (err) { /* ignore */ }
    });
    box.addEventListener("dragover", (e) => {
      if (!dragged) return;
      e.preventDefault();
      const over = e.target.closest && e.target.closest(sel);
      if (!over || over === dragged || !box.contains(over) || over.hidden) return;
      const r = over.getBoundingClientRect();
      const after = across() ? e.clientX > r.left + r.width / 2 : e.clientY > r.top + r.height / 2;
      box.insertBefore(dragged, after ? over.nextSibling : over);
    });
    box.addEventListener("drop", (e) => { if (dragged) e.preventDefault(); });
    box.addEventListener("dragend", () => {
      if (!dragged) return;
      dragged.classList.remove("dragging");
      dragged = null;
      readOrder(box);
    });
    // Keyboard: Alt with an arrow key moves the focused item one place.
    box.addEventListener("keydown", (e) => {
      if (!e.altKey || !["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
      const it = e.target.closest && e.target.closest(sel);
      if (!it || !box.contains(it)) return;
      e.preventDefault();
      const back = e.key === "ArrowUp" || e.key === "ArrowLeft";
      const sibs = $$(sel).filter((n) => box.contains(n) && !n.hidden && !(n.matches(".tw") && n.firstChild.hidden));
      const j = sibs.indexOf(it) + (back ? -1 : 1);
      if (j < 0 || j >= sibs.length) return;
      box.insertBefore(it, back ? sibs[j] : sibs[j].nextSibling);
      e.target.focus();
      readOrder(box);
    });
  }
  // ---------------------------------------------------------- game keys ---
  // Move around the page with the game's own menu keys, read from the player's binds file:
  // CyclePrevious/NextPanel switch the side menu's groups, CyclePrevious/NextPage the pages in the top bar,
  // the UI arrows move between controls by where they sit, UI_Select presses, UI_Back goes back a page.
  // Keyboard and game pad. Nothing happens while typing in a box.
  const UIK = { keys: {} };
  const held = new Set();
  const CODE_NAMES = {
    ControlLeft: "ctrl", ControlRight: "rctrl", ShiftLeft: "shift", ShiftRight: "rshift", AltLeft: "alt", AltRight: "ralt",
    ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", Equal: "equals",
    BracketLeft: "leftbracket", BracketRight: "rightbracket", Quote: "apostrophe", Backquote: "grave",
    NumpadAdd: "numpad_add", NumpadSubtract: "numpad_subtract", NumpadMultiply: "numpad_multiply",
    NumpadDivide: "numpad_divide", NumpadDecimal: "numpad_decimal", NumpadEnter: "numpad_enter",
  };
  const MODS = new Set(["ctrl", "rctrl", "shift", "rshift", "alt", "ralt"]);
  function codeName(code) {
    if (CODE_NAMES[code]) return CODE_NAMES[code];
    let m;
    if ((m = /^Key([A-Z])$/.exec(code))) return m[1].toLowerCase();
    if ((m = /^Digit(\d)$/.exec(code))) return m[1];
    if ((m = /^Numpad(\d)$/.exec(code))) return "numpad_" + m[1];
    return String(code || "").toLowerCase();   // space, enter, backspace, home, insert, pageup, f1, tab, minus, comma ...
  }
  // Standard game pad buttons, by the names the game writes in its binds file.
  const PAD = { 0: "pad_a", 1: "pad_b", 2: "pad_x", 3: "pad_y", 4: "pad_lbumper", 5: "pad_rbumper", 6: "pad_ltrigger",
    7: "pad_rtrigger", 8: "pad_back", 9: "pad_start", 10: "pad_lthumb", 11: "pad_rthumb",
    12: "pad_dpadup", 13: "pad_dpaddown", 14: "pad_dpadleft", 15: "pad_dpadright" };
  function actionFor(main, pad) {
    for (const [a, list] of Object.entries(UIK.keys)) {
      for (const b of list) {
        const k = b.keys || [];
        if (!k.length || k[k.length - 1] !== main) continue;
        if (pad) { if (b.device !== "Keyboard" && k.length === 1) return a; continue; }
        if (b.device !== "Keyboard") continue;
        const mods = k.slice(0, -1);
        if (mods.every((m) => held.has(m)) && [...held].every((h) => mods.includes(h))) return a;
      }
    }
    return null;
  }
  const typing = (n) => !!n && (n.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(n.tagName));
  const visible = (n) => n.getClientRects().length > 0 && !n.closest("[hidden]");
  function focusables() {
    return $$("button, a[href], input, select, textarea, summary, [tabindex]:not([tabindex='-1'])")
      .filter((n) => !n.disabled && visible(n) && !n.closest(".mk-drawer[hidden]"));
  }
  function moveFocus(dir) {
    const all = focusables();
    const cur = document.activeElement && all.includes(document.activeElement) ? document.activeElement : null;
    if (!cur) { const first = $(".main .view.on") && focusables().find((n) => $(".main").contains(n)); if (first) first.focus(); return; }
    const r = cur.getBoundingClientRect();
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    let best = null, bestScore = Infinity;
    for (const n of all) {
      if (n === cur) continue;
      const c = n.getBoundingClientRect();
      const x = c.left + c.width / 2, y = c.top + c.height / 2;
      let main, side;
      if (dir === "up") { if (c.bottom > r.top + 1) continue; main = cy - y; side = Math.abs(x - cx); }
      else if (dir === "down") { if (c.top < r.bottom - 1) continue; main = y - cy; side = Math.abs(x - cx); }
      else if (dir === "left") { if (c.right > r.left + 1) continue; main = cx - x; side = Math.abs(y - cy); }
      else { if (c.left < r.right - 1) continue; main = x - cx; side = Math.abs(y - cy); }
      const score = main + side * 2;
      if (score < bestScore) { bestScore = score; best = n; }
    }
    if (best) { best.focus(); best.scrollIntoView({ block: "nearest", inline: "nearest" }); }
  }
  function cycle(list, step) {
    if (!list.length) return;
    const i = list.findIndex((n) => n.classList.contains("on"));
    const n = list[(i + step + list.length) % list.length];
    n.click(); n.focus();
  }
  const tabHist = [];
  function uiAction(a) {
    if (a === "CycleNextPanel" || a === "CyclePreviousPanel") cycle($$(".tabs .grp"), a === "CycleNextPanel" ? 1 : -1);
    else if (a === "CycleNextPage" || a === "CyclePreviousPage") cycle($$("#pages .tab").filter((t) => !t.hidden), a === "CycleNextPage" ? 1 : -1);
    else if (a === "UI_Up") moveFocus("up");
    else if (a === "UI_Down") moveFocus("down");
    else if (a === "UI_Left") moveFocus("left");
    else if (a === "UI_Right") moveFocus("right");
    else if (a === "UI_Select") {
      const n = document.activeElement;
      if (n && n !== document.body && !typing(n)) n.click(); else moveFocus("down");
    } else if (a === "UI_Back") {
      const drawer = $("#mk-station");
      if (drawer && !drawer.hidden) { drawer.hidden = true; return; }
      const prev = tabHist.pop();
      if (prev) { show(prev); tabHist.pop(); }
    }
  }
  document.addEventListener("keydown", (e) => {
    const name = codeName(e.code);
    if (MODS.has(name)) { held.add(name); return; }
    if (typing(e.target) || e.metaKey) return;
    const a = actionFor(name, false);
    if (!a) return;
    e.preventDefault();
    uiAction(a);
  });
  document.addEventListener("keyup", (e) => held.delete(codeName(e.code)));
  window.addEventListener("blur", () => held.clear());
  // Pages visited, for UI_Back.
  {
    let last = null;
    const was = show;
    show = function (tab) {
      if (last && last !== tab) { tabHist.push(last); if (tabHist.length > 30) tabHist.shift(); }
      last = tab;
      return was(tab);
    };
  }
  // Game pad: read the buttons while one is connected, acting on each new press.
  let padPrev = {}, padOn = false;
  function padPoll() {
    const pads = navigator.getGamepads ? [...navigator.getGamepads()].filter(Boolean) : [];
    if (!pads.length) { padOn = false; return; }
    for (const p of pads) {
      p.buttons.forEach((b, i) => {
        const id = p.index + ":" + i, down = b.pressed;
        if (down && !padPrev[id] && PAD[i] && !typing(document.activeElement)) { const a = actionFor(PAD[i], true); if (a) uiAction(a); }
        padPrev[id] = down;
      });
    }
    requestAnimationFrame(padPoll);
  }
  window.addEventListener("gamepadconnected", () => { if (!padOn) { padOn = true; requestAnimationFrame(padPoll); } });
  function keyText(a) {
    const b = (UIK.keys[a] || []).find((x) => x.device === "Keyboard") || (UIK.keys[a] || [])[0];
    if (!b) return "";
    return b.keys.map((k) => k.replace(/^pad_/, "pad ").replace(/^numpad_/, "numpad ").replace(/^(r?)(ctrl|shift|alt)$/, (m, r, x) => (r ? "right " : "") + x)).join("+").toUpperCase();
  }
  async function loadUiKeys() {
    try { const j = await api("/api/uikeys"); if (j && j.keys) UIK.keys = j.keys; } catch (e) { return; }
    const p = [keyText("CyclePreviousPanel"), keyText("CycleNextPanel")].filter(Boolean).join(" ");
    const g = [keyText("CyclePreviousPage"), keyText("CycleNextPage")].filter(Boolean).join(" ");
    const hint = $("#game-keys");
    if (hint) hint.textContent = (p || g) ? `Game keys: ${p ? p + " groups" : ""}${p && g ? ", " : ""}${g ? g + " pages" : ""}` : "";
    $$(".tabs .grp").forEach((n) => { if (p) n.title = `${p} to switch groups`; });
  }
  menuNav.insertBefore(el("p", { class: "game-keys", id: "game-keys" }), $("#ver"));

  sortable(menuNav, ".grp, .fav");
  sortable(menuBar, ".tw");
  renderSide();
  try { if (localStorage.getItem(MENU_KEY)) $("#menu-reset").hidden = false; } catch (e) { /* ignore */ }

  // ------------------------------------------------------------- setup ---
  // Stand-alone plan Step 4: one row per part of the app, from /api/setup. Opens by itself once, on the app's first run.
  const SU_WORD = { ok: "Ready", todo: "Needed", warn: "Check", optional: "Optional" };
  let suTimer = 0;
  async function setupAct(body, okText) {
    try {
      const r = await api("/api/setup", body);
      note("#su-note", r.note || okText || "Saved.");
      loadSetup();
    } catch (e) { note("#su-note", e.message, true); }
  }
  function setupControls(r) {
    const box = el("div", { class: "su-ctl" });
    if (r.id === "game") {
      const inp = el("input", { type: "text", value: r.chosen || "", placeholder: r.default, "aria-label": "Journal folder" });
      box.append(inp,
        el("button", { class: "btn small", type: "button", onclick: () => setupAct({ action: "journal_dir", path: inp.value }) }, "Use this folder"));
      if (r.chosen) box.append(el("button", { class: "btn small ghost", type: "button", onclick: () => setupAct({ action: "journal_dir", path: "" }) }, "Back to the default"));
      if (r.pending) box.append(el("span", { class: "note" }, r.pending));
    } else if (r.id === "advisor" && r.models) {
      const on = el("input", { type: "checkbox", checked: r.on, onchange: () => setupAct({ action: "advisor", on: on.checked }) });
      const sel = el("select", { "aria-label": "Advisor model", onchange: () => setupAct({ action: "advisor_model", model: sel.value }, "Model saved; the next question starts a new session.") },
        r.models.map((m) => el("option", { value: m.id, selected: m.id === r.model }, m.label)));
      box.append(el("label", {}, on, " Answer chat and speech"), el("label", {}, "Model ", sel));
    } else if (r.id === "autostart" && S.setupApp) {
      const on = el("input", { type: "checkbox", checked: r.on, onchange: () => setupAct({ action: "autostart", on: on.checked }) });
      box.append(el("label", {}, on, " Start with Windows"));
    } else if (r.id === "updates" && S.setupApp) {
      const on = el("input", { type: "checkbox", checked: r.on, onchange: () => setupAct({ action: "updates", on: on.checked }) });
      box.append(el("label", {}, on, " Update by itself"));
    }
    if (r.tab) box.append(el("button", { class: "btn small ghost", type: "button", onclick: () => show(r.tab) }, "Open " + ($(`.tab[data-tab="${r.tab}"]`) || {}).textContent));
    return box.childNodes.length ? box : null;
  }
  async function loadSetup() {
    clearTimeout(suTimer);
    let d;
    try { d = await api("/api/setup"); } catch (e) { note("#su-line", e.message, true); return; }
    S.setupApp = d.app;
    const list = clear($("#su-rows"));
    for (const r of d.rows) {
      list.append(el("li", { class: "su-row" },
        el("span", { class: "su-label" }, r.label),
        el("span", { class: "su-state " + r.state }, SU_WORD[r.state] || r.state),
        el("span", { class: "su-text" }, r.text),
        setupControls(r)));
    }
    note("#su-line", d.todo ? `${d.todo} ${d.todo === 1 ? "part needs" : "parts need"} something before it works.` : "Everything needed is ready.");
    $("#su-done").hidden = !d.first_run;
    if (d.rows.some((r) => r.checking) && $("#v-setup").classList.contains("on")) suTimer = setTimeout(loadSetup, 2000);
  }
  loaders.setup = loadSetup;
  loaders.phone = () => { loadPhone(true); loadLink(); };
  $("#su-recheck").addEventListener("click", () => setupAct({ action: "recheck" }, "Checked again."));
  $("#su-done").addEventListener("click", () => setupAct({ action: "done" }, "Setup finished. This page stays under Settings."));

  // ------------------------------------------------------------- pilot ---
  // Ship state and its place at four scales: galaxy (plotted route), system (top-down
  // plot from the bodies' orbits), station, and what the autopilot last did.
  const fmtLs = (ls) => ls < 0.01 ? `${Math.round(ls * 299792)} km` : `${Number(ls).toLocaleString(undefined, { maximumFractionDigits: 2 })} ls`;
  function row(k, v) { return el("tr", {}, el("td", { class: "pl-k" }, k), el("td", {}, v === undefined || v === null || v === "" ? "None" : v)); }
  // fitted is not working: a module at 0% or revived by Reboot/Repair does nothing useful
  function assistText(state, okText, badText) {
    if (state === "ok") return okText;
    if (!state || state === "none") return "not fitted";
    return `${state} (${badText})`;
  }

  function renderPilot(p) {
    const sh = p.ship || {};
    $("#pl-state").textContent = sh.state ? `${sh.state}, ${sh.screen} screen` : "";
    const fl = (sh.flags || []).filter((f) => f !== "in_main_ship").map(title).join(", ");
    const pips = Array.isArray(sh.pips) ? `SYS ${sh.pips[0]}, ENG ${sh.pips[1]}, WEP ${sh.pips[2]}` : "";
    const dest = sh.destination ? `${sh.destination.name}${sh.destination.body_id !== undefined ? ` (body ${sh.destination.body_id})` : ""}` : "";
    const near = sh.near_body ? `${sh.near_body}: lat ${Number(sh.lat).toFixed(3)}, lon ${Number(sh.lon).toFixed(3)}, alt ${fmtNum(Math.round(sh.alt_m || 0))} m, heading ${sh.heading}` : "";
    clear($("#pl-ship")).append(
      row("Ship", [sh.ship, sh.ship_name].filter(Boolean).join(" ") + (sh.jump_ly ? `, ${sh.jump_ly} ly jump` : "")),
      row("Flags", fl),
      row("Fuel", sh.fuel_t !== undefined ? `${Number(sh.fuel_t).toFixed(1)} t (reservoir ${Number(sh.reservoir_t || 0).toFixed(2)} t)` : ""),
      row("Cargo", sh.cargo_t !== undefined ? `${sh.cargo_t} t` : ""),
      row("Power", pips),
      row("Destination", dest),
      row("Near planet", near),
      row("Trip frame", (() => { const f = p.frame || {}; if (!f.pos) return "";
        const km = (v) => (Number(v) / 1000).toFixed(1);
        return `ship at ${km(f.pos[0])}, ${km(f.pos[1])}, ${km(f.pos[2])} km from where ${f.trip || "the approach"} started, ${Math.round(f.speed_ms || 0)} m/s` +
          (f.target_m !== null && f.target_m !== undefined ? `; station ${km(f.target_m)} km away (from ${f.bearings} bearings)` : `; fixing the station (${f.bearings} bearings)`); })()),
      row("Assists", `supercruise assist ${assistText(sh.supercruise_assist ? "ok" : sh.sca_state, "working", "does not fly")}, ` +
        `docking computer ${sh.docking_computer && sh.docking_computer !== "none" ? sh.docking_computer : assistText(sh.docking_computer_state, "working", "land by hand")}`),
      row("Legal", sh.legal));

    const r = p.route || {};
    const here = (r.here || {}).name || "Unknown";
    let line = `In ${here}.`;
    if (r.plotted) {
      line += r.index === null || r.index === undefined ? ` Not on the plotted route yet; it starts at ${(r.hops[0] || {}).name}.` : ` Jump ${r.index + 1} of ${r.plotted}.`;
      line += ` ${r.jumps_left} jumps and ${fmtNum(r.left_ly)} ly left to ${r.end}.`;
      if (r.next) line += ` Next: ${r.next}.`;
    } else line += " No route plotted.";
    $("#pl-route-line").textContent = line;
    clear($("#pl-route")).append(...(r.hops || []).map((h, i) =>
      el("span", { class: "pl-hop" + (i === r.index ? " on" : i < (r.index ?? -1) ? " done" : "") }, h.name)));

    const sy = p.system || {};
    const tb = clear($("#pl-bodies"));
    if (!sy.ok) {
      $("#pl-sys-how").textContent = sy.error || "";
    } else {
      const err = sy.ship.error_ls === null ? "error unknown while in supercruise" : `within ${fmtLs(sy.ship.error_ls)}`;
      $("#pl-sys-how").textContent = `${sy.system}: ship placed by ${sy.ship.how}, ${err}`;
      // The nearest 25 bodies, plus any further one with a station on or round it; each body's
      // stations, outposts and settlements listed under it, since routes go to those.
      const shown = sy.bodies.filter((b, i) => i < 25 || (b.stations && b.stations.length));
      const facKind = (f) => [f.type || (f.surface ? "Settlement" : "Station"),
        f.how === "on" ? "on the surface" : f.how === "orbits" ? "in orbit" : f.how === "near" ? "in space, nearest this body" : f.surface ? "on the surface" : "in space",
        f.pad ? `pad ${f.pad}` : ""].filter(Boolean).join(", ");
      // A station's name opens its market page (Marketplace); with no market id known, the system's markets.
      const facName = (f) => el("td", { class: "pl-fac-name" }, el("button", { class: "mk-link", type: "button",
        title: f.market_id ? "Show this station's market" : "Show the markets in this system",
        onclick: () => {
          if (f.market_id) { show("market"); openStation(f.market_id, sy.system, f.name); const d = $("#mk-station"); if (d) d.scrollIntoView({ block: "start" }); }
          else openSystemMarkets(sy.system);
        } }, f.name));
      for (const b of shown) {
        tb.append(el("tr", { class: b.stations ? "pl-has-fac" : "" }, el("td", {}, b.name), el("td", {}, b.kind || ""), el("td", { class: "num" }, fmtLs(b.ls))));
        for (const f of b.stations || []) {
          tb.append(el("tr", { class: "pl-fac" }, facName(f), el("td", {}, facKind(f)), el("td", { class: "num" }, "")));
        }
      }
      const loose = sy.stations_elsewhere || [];
      if (loose.length) {
        tb.append(el("tr", {}, el("td", { colspan: "3", class: "pl-k" }, `Not matched to a body (${loose.length})`)));
        for (const f of loose) tb.append(el("tr", { class: "pl-fac" }, facName(f), el("td", {}, facKind(f)),
          el("td", { class: "num" }, f.ls_from_star ? `${fmtNum(Math.round(f.ls_from_star))} ls from star` : "")));
      }
    }

    const st = p.station || {};
    const dk = st.docking || {};
    let sl = st.docked ? `Docked at ${st.last_place}.` : `Last at ${st.last_place || "unknown"} (${st.last_event || "no event"}).`;
    if (dk.event && dk.event !== "Docked") sl += ` Last docking answer: ${title(dk.event)}${dk.pad ? `, pad ${dk.pad}` : ""}${dk.reason ? ` (${dk.reason})` : ""} from ${dk.station}.`;
    $("#pl-station").textContent = sl;

    const lg = (p.autopilot || {}).lines || [];
    clear($("#pl-log")).append(...(lg.length ? lg.slice().reverse().map((l) => el("tr", {}, el("td", { class: "num" }, l.time), el("td", {}, l.tag), el("td", {}, l.text)))
      : [el("tr", {}, el("td", {}, "Nothing from the autopilot today."))]));
  }
  // Live: the always-running sensor (ed_territory_sense), one commander at a time, polled once a second.
  const live = { cmdr: "", seq: 0, feed: [], busy: false };
  const fmtT = (t) => new Date(t * 1000).toLocaleTimeString([], { hour12: false });
  function renderLive(d) {
    const sel = $("#lv-cmdr");
    const names = (d.commanders || []).map((c) => c.name);
    if (sel.options.length !== names.length || names.some((n, i) => sel.options[i].value !== n)) {
      clear(sel).append(...names.map((n) => el("option", { value: n }, n)));
    }
    if (d.selected && sel.value !== d.selected) sel.value = d.selected;
    $("#lv-cmdrs").textContent = (d.commanders || []).map((c) =>
      `${c.name}: ${c.state}${c.system ? " in " + c.system : ""}${c.alerts ? `, ${c.alerts} alert${c.alerts > 1 ? "s" : ""}` : ""}`).join("; ");
    const sf = d.status_from || {};
    $("#lv-how").textContent = `sensor running ${Math.round((d.running_s || 0) / 60)} min; Status.json last given to ${sf.commander || "nobody"} (${sf.how || "none yet"})`;
    const s = d.state;
    if (!s) { $("#lv-line").textContent = "No commander found in the journals of the last few hours."; return; }
    const st = s.status || {}, sh = s.ship || {}, w = s.where || {};
    const fuel = st.fuel_t !== undefined && st.fuel_t !== null ? `${Number(st.fuel_t).toFixed(2)} of ${sh.tank_t ?? "?"} t` : "unknown";
    const rate = s.fuel_rate_t_min !== null && s.fuel_rate_t_min !== undefined ? `, ${s.fuel_rate_t_min > 0 ? "+" : ""}${s.fuel_rate_t_min} t/min` : "";
    $("#lv-line").textContent = `${s.state}${w.station ? " at " + w.station : ""}${w.system ? " in " + w.system : ""}. Fuel ${fuel}${rate}. Hull ${s.hull !== null && s.hull !== undefined ? Math.round(s.hull * 100) + "%" : "unknown"}.`;
    const al = Object.entries(s.alerts || {});
    clear($("#lv-alerts")).append(...al.map(([k, v]) => el("li", { class: "lv-alert" }, v)));
    const next = (s.target || {}).route_next;
    clear($("#lv-state")).append(
      row("Ship", [sh.type, sh.name && sh.name.trim(), sh.ident].filter(Boolean).join(" ") + (sh.jump_ly ? `, ${sh.jump_ly} ly jump` : "") +
        (sh.overcharge_fsd ? ", overcharge drive" : "") + (sh.fuel_scoop ? ", fuel scoop" : "")),
      row("Flags", (s.flags || []).filter((f) => f !== "in_main_ship").map(title).join(", ")),
      row("Screen", st.screen),
      row("Last jump", s.last_jump && s.last_jump.system ? `${s.last_jump.system}: ${Number(s.last_jump.ly || 0).toFixed(1)} ly, ${Number(s.last_jump.fuel_used_t || 0).toFixed(2)} t` : ""),
      row("Next jump", next ? `${next.system} (${next.class})${next.jumps_left !== undefined ? `, ${next.jumps_left} left` : ""}` : ""),
      row("Scans", s.scans && s.scans.honked ? `${s.scans.bodies} bodies${s.scans.all_found ? ", all found" : ""}${s.scans.scanned ? `, ${s.scans.scanned} scanned` : ""}` : ""),
      row("Damaged modules", Object.entries(sh.module_health_low || {}).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join(", ")),
      row("Readings", `status ${s.status_age_s ?? "?"} s ago, journal ${s.journal_age_s ?? "?"} s ago`));
    renderVideo(d.video || {}, s.hud, s);
    renderPilot(d.pilot);
    if (d.selected !== live.cmdr) { live.feed = []; live.cmdr = d.selected; }
    live.feed = (d.events || []).concat(live.feed).slice(0, 200);
    live.seq = d.seq;
    clear($("#lv-feed")).append(...(live.feed.length ? live.feed.map((e) =>
      el("tr", { class: e.kind === "alert" ? "lv-alert" : "" }, el("td", { class: "num" }, fmtT(e.t)), el("td", {}, e.kind), el("td", {}, e.text)))
      : [el("tr", {}, el("td", {}, "Nothing new since the sensor started."))]));
  }
  // Why there is no compass reading: only "not found" while flying, where it should be there.
  function compassWhy(h, s) {
    const f = new Set(s.flags || []);
    if (s.state === "game closed") return "not looked for: the game has shut down (its window is still open)";
    if (!h.brightness && !h.change) return "not looked for: the game window is black (closing, loading or minimised)";
    if (!f.size || ["docked", "landed", "fsd_jump"].some((k) => f.has(k)) || f.has("in_srv") || f.has("in_fighter"))
      return `not looked for while ${s.state || "in menus"}`;
    return `not found${h.compass_missing_s ? ` for ${h.compass_missing_s} s` : ""}`;
  }
  const fmtGB = (b) => `${(Number(b || 0) / 2 ** 30).toFixed(2)} GB`;
  function renderVideo(v, h, s) {
    const wins = v.windows || [];
    $("#lv-vision-start").disabled = visionBusy || !!v.wanted;
    $("#lv-vision-stop").disabled = visionBusy || !v.wanted;
    $("#lv-video-how").textContent = v.running
      ? `watching ${wins.length} game window${wins.length === 1 ? "" : "s"}: ${wins.map((w) => `${w.commander || "pid " + w.pid} ${w.fps} fps`).join(", ")}`
      : v.wanted && !v.error ? "starting" : `${v.wanted ? "not running" : "stopped"}${v.error ? ": " + v.error : ""}`;
    const c = h && h.compass, dis = h && h.disengage;
    clear($("#lv-hud")).append(...(h ? [
      row("Capture", h.error ? h.error : `${h.fps} fps, ${h.client ? h.client.join("x") : "?"}, last frame ${h.age_s} s ago, ${h.buffer_s} s held in memory`),
      row("Compass", c ? `target ${c.front ? "ahead" : "behind"}, ${c.dx < 0 ? "left" : "right"} ${Math.abs(c.dx).toFixed(2)}, ${c.dy < 0 ? "up" : "down"} ${Math.abs(c.dy).toFixed(2)} (of the ring's radius), confidence ${c.conf}${c.white ? ", read through glare" : ""}${c.stale ? ", last seen" : ""}`
        : compassWhy(h, s || {})),
      row("DISENGAGE", dis ? (dis.on ? "showing" : "not showing") : ""),
      row("Glare", h.glare !== undefined ? `${Math.round(h.glare * 100)}% of the view near white` : ""),
    ] : [row("Window", v.running ? "No game window matched to this commander." : v.wanted ? "Vision has no picture yet." : "Vision is stopped.")]));
    const t = v.training || {};
    const box = $("#lv-train");
    if (document.activeElement !== box) box.checked = !!t.on;
    $("#lv-train-note").textContent = t.on && !v.running
      ? "Training frames are recorded only while vision runs."
      : t.on ? `Recording ${t.fps} frames a second per window. ${fmtGB(t.used)} of ${fmtGB(t.cap)} used; the oldest are deleted past that.`
      : `While vision runs, the video is held in memory only. Frames are saved to disk when an alert starts, when the compass cannot be found in flight, and while this box is ticked.${t.used ? ` Training frames on disk: ${fmtGB(t.used)}.` : ""}`;
  }
  let visionBusy = false;
  async function setVision(on) {
    visionBusy = true;
    $("#lv-vision-start").disabled = $("#lv-vision-stop").disabled = true;
    try {
      const r = await api("/api/pilot/vision", { on });
      if (r && r.error) throw new Error(r.error);
      note("#lv-vision-note", "");
    } catch (e) { note("#lv-vision-note", e.message, true); }
    finally { visionBusy = false; loadLive(); }
  }
  $("#lv-vision-start").addEventListener("click", () => setVision(true));
  $("#lv-vision-stop").addEventListener("click", () => setVision(false));
  $("#lv-train").addEventListener("change", async (ev) => {
    try { await api("/api/pilot/live/settings", { training: ev.target.checked }); }
    catch (e) { ev.target.checked = !ev.target.checked; note("#lv-train-note", e.message, true); }
  });

  // Autopilot: mode, may bring to front, orders and reflex rules for the selected commander (ed_territory_act).
  function renderPilot(p) {
    const on = !!p;
    $("#lv-ap-how").textContent = !on ? "not running"
      : `${p.mode}${p.running ? `, flying ${p.running.name} for ${p.running.for_s} s` : ""}; window ${p.window ? (p.in_front ? "in front" : "behind other windows") : "not found"}`;
    for (const r of document.querySelectorAll('input[name="lv-mode"]')) { r.disabled = !on; if (on && document.activeElement !== r) r.checked = r.value === p.mode; }
    const fb = $("#lv-focus");
    fb.disabled = !on;
    if (on && document.activeElement !== fb) fb.checked = !!p.may_focus;
    for (const b of document.querySelectorAll("#lv-orders button")) b.disabled = !on || (p.mode !== "fly" && b.dataset.order !== "stop");
    if (!on) return;
    const g = p.goal;
    $("#lv-goal-how").textContent = !g ? "none yet"
      : g.running ? `running ${Math.round(g.for_s / 60)} min (${g.agent})` : `ended${g.cost_usd ? `, about $${Number(g.cost_usd).toFixed(2)} of usage` : ""}`;
    $("#lv-goal-start").disabled = !!(g && g.running);
    $("#lv-goal-stop").disabled = !(g && g.running);
    if (g && document.activeElement !== $("#lv-goal") && !$("#lv-goal").value) $("#lv-goal").value = g.goal;
    $("#lv-goal-result").textContent = g ? (g.running ? `Goal: ${g.goal}` : `Goal: ${g.goal} Result: ${(g.result || "none").replace(/\*\*/g, "")}`) : "";
    const ds = p.decisions || [];
    clear($("#lv-decisions")).append(...(ds.length ? ds.map((d) => el("tr", {},
      el("td", { class: "num" }, fmtT(d.t)), el("td", {}, d.choice), el("td", {}, d.why || "")))
      : [el("tr", {}, el("td", {}, "No decisions yet."))]));
    clear($("#lv-rules")).append(...(p.rules || []).map((r) => {
      const box = el("input", { type: "checkbox" });
      box.checked = r.on;
      box.addEventListener("change", async () => {
        try { await api("/api/pilot/rule", { rule: r.name, on: box.checked }); }
        catch (e) { box.checked = !box.checked; note("#lv-order-note", e.message, true); }
      });
      return el("tr", {}, el("td", {}, el("label", { class: "check" }, box, " " + title(r.name))), el("td", {}, r.text));
    }));
  }
  async function pilotPost(path, body) {
    const cmdr = $("#lv-cmdr").value;
    if (!cmdr) return;
    try {
      const r = await api(path, Object.assign({ cmdr }, body));
      if (r && r.error) throw new Error(r.error);
      note("#lv-order-note", "");
      loadLive();
    } catch (e) { note("#lv-order-note", e.message, true); loadLive(); }
  }
  for (const r of document.querySelectorAll('input[name="lv-mode"]')) r.addEventListener("change", () => pilotPost("/api/pilot/mode", { mode: r.value }));
  $("#lv-focus").addEventListener("change", (ev) => {
    const mode = (document.querySelector('input[name="lv-mode"]:checked') || {}).value || "watch";
    pilotPost("/api/pilot/mode", { mode, may_focus: ev.target.checked });
  });
  $("#lv-goal-start").addEventListener("click", () => pilotPost("/api/pilot/goal", { goal: $("#lv-goal").value }));
  $("#lv-goal-stop").addEventListener("click", () => pilotPost("/api/pilot/goal/stop", {}));
  for (const b of document.querySelectorAll("#lv-orders button")) b.addEventListener("click", () => {
    const args = b.dataset.order === "throttle" ? { pct: Number($("#lv-thr").value) || 0 } : {};
    pilotPost("/api/pilot/order", { order: b.dataset.order, args });
  });

  async function loadLive() {
    if (live.busy) return;
    live.busy = true;
    try {
      const q = new URLSearchParams({ since: String(live.cmdr && live.cmdr === $("#lv-cmdr").value ? live.seq : 0) });
      if ($("#lv-cmdr").value) q.set("cmdr", $("#lv-cmdr").value);
      const d = await api("/api/pilot/live?" + q);
      d.events = (d.events || []).slice().reverse();   // newest first
      renderLive(d);
    } catch (e) { $("#lv-line").textContent = e.message; }
    finally { live.busy = false; }
  }
  $("#lv-cmdr").addEventListener("change", () => { live.seq = 0; live.feed = []; loadLive(); });
  setInterval(() => { if ($("#v-pilot").classList.contains("on")) loadLive(); }, 1000);

  async function loadPilot() {
    try { renderPilot(await api("/api/pilot")); } catch (e) { $("#pl-route-line").textContent = e.message; }
  }
  function padNote(r) {
    const box = $("#pl-pad");
    box.checked = !!r.pad_turning;
    box.disabled = !r.installed && !r.pad_turning;
    const parts = [];
    if (!r.installed) parts.push(r.driver && !r.server_script
      ? "The ed-pilot skill is older than this plugin and has no pad server: update the skill. Turning uses the keyboard."
      : !r.driver ? "The virtual pad is not installed: the ViGEmBus driver is missing. Turning uses the keyboard."
      : `The virtual pad is not installed: Python 3.14 could not load vgamepad${r.python_error ? " (" + r.python_error + ")" : ""}. Turning uses the keyboard.`);
    else if (r.pad_turning) {
      parts.push(r.running ? "Pad plugged in." : "Pad not running.");
      parts.push(r.binds.length === 3 ? "Stick binds are in the binds file." : "Stick binds are missing from the binds file.");
      parts.push("Start COVAS:NEXT (or this dashboard) before Elite, so the pad is there when Elite reads its binds.");
    } else parts.push("Off: the autopilot turns with held keys.");
    if (r.note) parts.push(r.note);
    if (r.backup) parts.push(`Binds backed up as ${r.backup}.`);
    if (r.pad_turning && r.missing_pad_logged) parts.push("Elite last started without the pad and ignored the custom binds: restart Elite with the pad running.");
    note("#pl-pad-note", (r.error ? r.error + " " : "") + parts.join(" "), !!r.error);
  }
  async function loadPadSettings() {
    try { padNote(await api("/api/pilot/settings")); } catch (e) { note("#pl-pad-note", e.message, true); }
  }
  $("#pl-pad").addEventListener("change", async (ev) => {
    const on = ev.target.checked;
    ev.target.disabled = true;
    note("#pl-pad-note", on ? "Adding the stick binds and starting the pad..." : "Taking the stick binds out...");
    try { padNote(await api("/api/pilot/settings", { pad_turning: on })); }
    catch (e) { note("#pl-pad-note", e.message, true); ev.target.checked = !on; }
    ev.target.disabled = false;
  });
  let sysMap = null;
  loaders.pilot = () => {
    loadLive();
    loadPilot();
    if (sysMap) return;
    sysMap = load("/map/sysmap.js").then((m) => m.mount($("#pl-map"), { key: KEY }))
      .catch((err) => { sysMap = null; $("#pl-map").textContent = "The system map could not load: " + err.message; });
  };
  setInterval(() => { if ($("#v-pilot").classList.contains("on")) loadPilot(); }, 2000);
  $("#pl-plot").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const name = ev.target.elements.system.value.trim();
    if (!name) return;
    try {
      note("#pl-plot-note", `Plotting ${name} in the galaxy map...`);
      const r = await api("/api/map/plot", { system: name });
      if (r.mode === "game") { note("#pl-plot-note", r.text, !r.ok); return; }
      note("#pl-plot-note", await copied(r));
    } catch (e) { note("#pl-plot-note", e.message, true); }
  });

  // ---------------------------------------------------------- overview ---
  async function loadOverview() {
    let o;
    try { o = await api("/api/overview"); } catch (e) { setLink(false, e.message); return; }
    S.overview = o;
    S.camp = o.campaign || {};
    const ctx = o.context || {};
    $("#ro-system").textContent = ctx.system || S.camp.home_system || "Unknown";
    $("#ro-station").textContent = stationName(ctx.station) || "In space";
    $("#ro-tick").textContent = o.tick ? o.tick + " UTC" : "Unknown";
    const lv = o.live || {};
    const feed = $("#ro-feed");
    if (lv.systems) {
      feed.textContent = `${fmtNum(lv.systems_24h || 0)} systems today`;
      feed.className = "ok";
    } else { feed.textContent = "Off"; feed.className = ""; }
    setLink(o.covas);
    // A window left open across a COVAS:NEXT restart keeps the old page while the
    // new version answers on the same port. Reload once so the page matches it.
    if (o.version && pageVersion && o.version !== pageVersion) { again(); return; }
    if (o.version && !pageVersion) pageVersion = o.version;
    $("#ver").textContent = "v" + o.version;
    renderCampaign(o);
    renderUpdate(o.update);
  }

  // -------------------------------------------------------- update bar ---
  let updFast = 0;
  function renderUpdate(u) {
    const bar = $("#upd");
    let later = "";
    try { later = localStorage.getItem("edt-upd-later") || ""; } catch (e) { /* ignore */ }
    const job = (u && u.job) || {};
    const busy = job.state === "downloading" || job.state === "unpacking" || job.state === "installing";
    const self = !!(u && u.app);   // the app installs its own updates
    const show = !!(u && u.available && (later !== u.latest || busy || job.state === "ready"));
    bar.hidden = !show;
    document.body.classList.toggle("has-update", show);
    if (!show) return;
    const t = clear($("#upd-text"));
    bar.classList.toggle("err", job.state === "failed");
    if (job.state === "ready" && self) {
      t.append("Version ", el("b", {}, job.version), " is downloaded and matches GitHub's release. Install now closes the app and starts it again in about 10 s; the game keeps running.");
    } else if (job.state === "ready") {
      t.append("Version ", el("b", {}, job.version), " is downloaded and matches GitHub's release. Install with Claude, which closes and restarts COVAS:NEXT only after you say yes.");
    } else if (busy || job.state === "failed") {
      t.append(job.note || "Downloading.");
    } else {
      t.append("Update available: ", el("b", {}, `v${u.latest}`), u.title ? `, ${u.title}` : "", `. You have v${u.installed}.`);
    }
    $("#upd-download").disabled = busy;
    $("#upd-download").textContent = busy ? "Downloading" : job.state === "failed" ? "Try again" : "Download";
    $("#upd-download").hidden = job.state === "ready" || job.state === "installing";
    $("#upd-install").hidden = !(job.state === "ready" && self);
    $("#upd-claude").hidden = !(job.state === "ready" && u.claude_cli && !self);
    $("#upd-copy").hidden = job.state !== "ready" || self;
    $("#upd-folder").hidden = job.state !== "ready" || self;
    $("#upd-later").hidden = busy || job.state === "ready";
    clearTimeout(updFast);
    if (busy) updFast = setTimeout(loadOverview, 1500);
  }

  async function updAct(action) {
    try {
      const r = await api("/api/update", { action });
      if (r.prompt) {
        try { await navigator.clipboard.writeText(r.prompt); toast("Prompt copied. Paste it into Claude Code on this PC."); }
        catch (e) { window.prompt("Copy this into Claude Code:", r.prompt); }
      } else if (r.note) toast(r.note);
    } catch (e) { toast(e.message, true); }
    loadOverview();
  }
  $("#upd-download").addEventListener("click", () => updAct("download"));
  $("#upd-install").addEventListener("click", () => updAct("install"));
  $("#upd-claude").addEventListener("click", () => updAct("claude"));
  $("#upd-copy").addEventListener("click", () => updAct("prompt"));
  $("#upd-folder").addEventListener("click", () => updAct("folder"));
  $("#upd-later").addEventListener("click", () => {
    const u = S.overview && S.overview.update;
    try { if (u) localStorage.setItem("edt-upd-later", u.latest); } catch (e) { /* ignore */ }
    renderUpdate(u);
  });

  function setLink(on, err) {
    const l = $("#ro-link");
    l.textContent = err ? "No access" : on ? "COVAS:NEXT" : "Local only";
    l.className = err ? "bad" : on ? "ok" : "";
    const mode = $("#comms-mode");
    mode.textContent = on ? "Linked to ship" : "Local";
    mode.classList.toggle("on", !!on);
    $("#cmd-hint").textContent = on
      ? "Plain text goes to the COVAS:NEXT assistant, which can also fly the ship. Start with / to run an advisor command here. /help lists them."
      : "COVAS:NEXT is not running, so commands run here. /help lists them.";
    if (err) toast(err, true);
  }

  // ---------------------------------------------------------- campaign ---
  function renderCampaign(o) {
    const f = $("#camp-form");
    const editable = o.squadron ? o.squadron.can_edit : true;
    $("#camp-lock").hidden = editable;
    for (const x of f.elements) {
      if (!x.name) continue;
      if (document.activeElement !== x && !f.dataset.dirty) x.value = S.camp[x.name] || "";
      x.disabled = !editable;
    }
    renderTargets(o.targets || [], editable);
    const g = o.goal_run;
    const own = clear($("#goal-own"));
    if (g) {
      own.append(el("span", {}, "Your goal"),
        el("div", { class: "bar-cell" }, bar(g.done, g.count),
          el("b", {}, `${g.done} / ${g.count}`),
          el("em", {}, ` ${g.activity}${g.faction ? " for " + g.faction : ""}${g.system ? " in " + g.system : ""}`)));
    }
    const sg = o.squad_goal;
    const sq = clear($("#goal-squad"));
    if (sg) sq.append(el("span", {}, "Squadron goal"), el("div", {}, `${sg.count} ${sg.activity}${sg.faction ? " for " + sg.faction : ""}. Progress shows on the Squadron tab.`));
    if (!g && !sg) own.append(el("span", {}, "Goals"), el("div", { class: "empty" }, "No goal is being tracked."));
    $("#merits").textContent = o.merits_line || "";
  }

  $("#camp-form").addEventListener("input", (e) => { e.currentTarget.dataset.dirty = "1"; });
  $("#camp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.currentTarget;
    try {
      const r = await api("/api/campaign", form(f));
      delete f.dataset.dirty;
      note("#camp-note", r.note);
      loadOverview();
    } catch (err) { note("#camp-note", err.message, true); }
  });

  function renderTargets(list, editable) {
    const ol = clear($("#targets"));
    if (!list.length) { ol.append(el("li", { class: "empty" }, el("span"), "No targets yet.")); return; }
    const here = ((S.overview && S.overview.context) || {}).system || "";
    let nextDone = false;
    list.forEach((t, i) => {
      const isNext = !nextDone && t.toLowerCase() !== here.toLowerCase();
      if (isNext) nextDone = true;
      const move = (d) => () => {
        const l = list.slice();
        const j = i + d;
        if (j < 0 || j >= l.length) return;
        [l[i], l[j]] = [l[j], l[i]];
        saveTargets(l);
      };
      ol.append(el("li", { class: isNext ? "next" : "" },
        el("span", { class: "ord" }, String(i + 1).padStart(2, " ")),
        el("span", { class: "name" }, t),
        el("span", { class: "ops" },
          el("button", { class: "btn ghost small", type: "button", title: "Scan", onclick: () => { $("#sys-form").elements.name.value = t; show("system"); scanSystem(t); } }, "Scan"),
          editable && el("button", { class: "btn ghost small", type: "button", title: "Move up", onclick: move(-1) }, "Up"),
          editable && el("button", { class: "btn ghost small", type: "button", title: "Move down", onclick: move(1) }, "Down"),
          editable && el("button", { class: "btn danger small", type: "button", onclick: () => saveTargets(list.filter((_, k) => k !== i)) }, "Remove"))));
    });
    $("#target-add").hidden = !editable;
  }

  async function saveTargets(list) {
    try {
      const r = await api("/api/targets", { targets: list });
      note("#targets-note", r.note);
      loadOverview();
    } catch (e) { note("#targets-note", e.message, true); }
  }

  $("#target-add").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = e.currentTarget.elements.system.value.trim();
    if (!v) return;
    e.currentTarget.reset();
    saveTargets([...(S.overview.targets || []), v]);
  });

  // ------------------------------------------------------------- plans ---
  let plansPoll = 0;
  async function loadPlans() {
    let v;
    try { v = await api("/api/plans"); } catch (e) { note("#plans-note", e.message, true); return; }
    const editable = S.overview && S.overview.squadron ? S.overview.squadron.can_edit : true;
    const auto = v.auto || {};
    const cb = $("#plans-auto");
    if (document.activeElement !== cb) cb.checked = !!auto.auto;
    $("#plans-review").disabled = !!v.running || !v.plans.some((p) => p.status === "active");
    $("#plans-review").textContent = v.running ? "Reviewing" : "Review now";
    $("#plans-status").textContent = (auto.auto ? `Reviews about ${v.delay_min} minutes after each tick while this dashboard, COVAS:NEXT or EDMC runs. ` : "")
      + (auto.last_run ? `Last review ${auto.last_run}${auto.last_kind ? " (" + auto.last_kind + ")" : ""}.` : "No review yet.");
    const ol = clear($("#plans"));
    if (!v.plans.length) {
      ol.append(el("li", { class: "empty" }, "No plans yet. Run a frontier sweep, then save its picks with the skill's plans apply."));
    }
    for (const p of v.plans) {
      const act = (action, label, cls) => el("button", { class: "btn small " + (cls || "ghost"), type: "button",
        onclick: () => plansAct(action, p.system, action === "remove" ? `Remove the plan for ${p.system}?` : "") }, label);
      const ops = el("span", { class: "p-ops" },
        p.status === "active" && act("review", "Review"),
        p.can_switch && editable && act("switch", "Switch to better plan", "btn"),
        p.status !== "active" && p.status !== "won" && editable && act("start", "Start"),
        p.status === "active" && editable && act("pause", "Pause"),
        editable && act("remove", "Remove", "danger"));
      const goal = p.unseat ? `Unseat ${p.unseat}, backing ${p.backing}` : "Powerplay only";
      const odds = p.success_chance != null ? `, ${Math.round(p.success_chance * 100)}% when planned` : "";
      const li = el("li", {},
        el("div", { class: "p-head" },
          el("span", { class: "p-name" }, p.system),
          el("span", { class: "p-meta" }, `${p.rival_power}, ${p.pp_state}`),
          el("span", { class: "p-state " + p.status }, p.status === "active" ? `active, day ${p.day}` : p.status === "queued" ? `queued, ${p.order}` : p.status),
          ops),
        el("p", { class: "p-line" }, goal + odds + "."));
      if (p.today.length) {
        li.append(el("p", { class: "p-line" }, "Today, for the whole squadron:"),
          el("ul", { class: "p-today" }, p.today.map((t) => el("li", {}, t))),
          el("p", { class: "p-line" }, `Never work for ${p.unseat}. Elections only; sit out any war.`));
      }
      if (p.status === "active" && p.undermine && p.undermine.needed) {
        li.append(el("p", { class: "p-line" }, `Powerplay: undermine ${p.rival_power}, about ${fmtNum(p.undermine.needed)} merits still needed this week (${p.undermine.hours_each} h each).`));
      }
      if (p.last) {
        const adv = p.last.advice || "";
        li.append(el("p", { class: "p-verdict" }, el("b", { class: adv.split(" ")[0] }, adv),
          `${p.last.date}. ${(p.last.summary || "").replace(/^[^.]*\.\s*/, "")}`));
      }
      ol.append(li);
    }
    $("#plans-report").textContent = v.report || "";
    $("#plans-report-wrap").hidden = !v.report;
    clearTimeout(plansPoll);
    if (v.running) plansPoll = setTimeout(loadPlans, 3000);
  }

  async function plansAct(action, system, ask) {
    if (ask && !confirm(ask)) return;
    try {
      const r = await api("/api/plans", { action, system });
      note("#plans-note", r.note);
      if (action !== "review") loadOverview();
    } catch (e) { note("#plans-note", e.message, true); }
    loadPlans();
  }

  loaders.campaign = loadPlans;
  $("#plans-review").addEventListener("click", () => plansAct("review", ""));
  $("#plans-auto").addEventListener("change", async (e) => {
    try {
      const r = await api("/api/plans", { action: "auto", enabled: e.currentTarget.checked });
      note("#plans-note", r.note);
    } catch (err) { note("#plans-note", err.message, true); }
    loadPlans();
  });

  $("#goal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = form(e.currentTarget);
    try {
      const r = await api("/api/goal", { action: "start", ...b });
      note("#goal-note", r.note);
      loadOverview();
    } catch (err) { note("#goal-note", err.message, true); }
  });
  $("#goal-stop").addEventListener("click", async () => {
    const squadron = $("#goal-form").elements.squadron.checked;
    try {
      const r = await api("/api/goal", { action: "stop", squadron });
      note("#goal-note", r.note);
      loadOverview();
    } catch (err) { note("#goal-note", err.message, true); }
  });

  // ------------------------------------------------------------ system ---
  async function scanSystem(name) {
    const out = clear($("#sys-out"));
    out.append(el("p", { class: "empty" }, "Scanning."));
    let r;
    try { r = await api("/api/system?name=" + encodeURIComponent(name || "")); }
    catch (e) { clear(out).append(el("p", { class: "note err" }, e.message)); return; }
    clear(out);
    const camp = S.camp || {};
    const live = /live feed/.test(r.source || "");
    out.append(el("div", { class: "sys-head" },
      el("span", { class: "sys-name" }, r.system),
      el("span", { class: "sys-src" + (live ? " live" : "") },
        `Source: ${r.source || "?"}${r.timestamp ? ", " + r.timestamp : ""}`),
      el("button", { class: "btn sys-mk", type: "button", title: `Open Markets with every market in ${r.system}`,
        onclick: () => openSystemMarkets(r.system) }, "Markets in this system")));

    const kv = el("dl", { class: "kv" });
    const add = (k, v) => { if (v !== null && v !== undefined && v !== "") kv.append(el("dt", {}, k), el("dd", {}, v)); };
    add("Controlling faction", r.controlling_faction);
    add("Population", fmtNum(r.population));
    const pp = r.powerplay || {};
    add("Powerplay", [pp.state, (pp.controlling_power || pp.power)].filter(Boolean).join(", "));
    out.append(kv);

    const facs = r.factions || [];
    const maxInf = Math.max(60, ...facs.map((f) => f.influence || 0));
    const tb = el("tbody");
    facs.forEach((f) => {
      const role = [];
      if (f.name === r.controlling_faction) role.push(el("span", { class: "tag ctl" }, "controls"));
      if (camp.our_faction && f.name.toLowerCase() === camp.our_faction.toLowerCase()) role.push(el("span", { class: "tag us" }, "campaign faction"));
      if (camp.target_faction && f.name.toLowerCase() === camp.target_faction.toLowerCase()) role.push(el("span", { class: "tag them" }, "campaign target"));
      const pend = (f.pending || []).length ? ` (pending ${f.pending.join(", ")})` : "";
      tb.append(el("tr", {},
        el("td", {}, f.name, " ", ...role),
        el("td", {}, `${f.government || ""} / ${f.allegiance || ""}`),
        el("td", {}, (f.state || "None") + pend),
        el("td", {}, el("div", { class: "bar-cell" }, bar(f.influence, maxInf,
          role.some((x) => x.classList.contains("them")) ? "red" : ""), el("b", {}, pct(f.influence))))));
    });
    out.append(el("div", { class: "block" }, el("h2", {}, "Factions"),
      el("table", { class: "grid" }, el("thead", {}, el("tr", {}, ["Faction", "Government / allegiance", "State", "Influence"].map((h) => el("th", {}, h)))), tb)));

    const list = (head, items) => items && items.length &&
      out.append(el("div", { class: "block" }, el("h2", {}, head), el("ul", { class: "plain" }, items.map((t) => el("li", {}, t)))));
    list("Recommended quiet moves", r.moves);
    list("Notes", r.notes);
    list("Close pairs (conflict risk)", (r.close_pairs || []).map((p) => `${p[0]} and ${p[1]}, ${p[2]} points apart`));
    list("Powerplay", r.powerplay_lines);

    if (r.history && r.history.length > 1) {
      const block = el("div", { class: "block" }, el("h2", {}, "Influence history ", el("small", {}, "live feed, unverified")));
      const c = el("canvas", { class: "chart", "data-h": "240" });
      block.append(c, el("div", { class: "legend", id: "hist-legend" }));
      out.append(block);
      const hist = r.history.slice().reverse();
      const names = [...new Set(hist.flatMap((h) => h.factions.map((f) => f.name)))];
      const series = names.map((n) => ({ name: n, color: colorFor(n, names), points: hist.map((h) => { const f = h.factions.find((x) => x.name === n); return f ? f.influence : null; }) }));
      requestAnimationFrame(() => {
        drawLines(c, series, { days: hist.length - 1, labels: hist.map((h) => (h.updated || "").slice(5, 16).replace("T", " ")) });
        legend($("#hist-legend"), series);
      });
    }
  }

  // The Market tab, opened on every market in a system (space and surface).
  function openSystemMarkets(name) {
    if (!name) return;
    show("market");
    openPlace({ kind: "system", name, system: name });
    const box = $("#mk-system");
    if (box) box.scrollIntoView({ block: "start" });
  }

  $("#sys-form").addEventListener("submit", (e) => { e.preventDefault(); scanSystem(e.currentTarget.elements.name.value.trim()); });
  $("#sys-sim").addEventListener("click", () => {
    $("#sim-form").elements.system.value = $("#sys-form").elements.name.value.trim();
    show("sim");
    runSim();
  });

  // -------------------------------------------------------------- feed ---
  loaders.feed = async () => {
    let r;
    try { r = await api("/api/live/alerts?hours=72"); } catch (e) { toast(e.message, true); return; }
    const st = r.stats || {};
    const kv = clear($("#feed-stats"));
    const add = (k, v) => kv.append(el("dt", {}, k), el("dd", {}, v));
    if (!st.systems) add("Feed", "Nothing heard yet. It fills while COVAS:NEXT or the listener runs.");
    else {
      add("Systems known", fmtNum(st.systems));
      add("Heard in the last day", fmtNum(st.systems_24h));
      if (st.last_message) add("Last message", st.last_message);
      if (st.messages) add("Messages kept", fmtNum(st.messages));
    }
    const tb = clear($("#feed-alerts"));
    $("#feed-dist-h").title = r.here ? `Light years from where you are, ${r.here}` : "Where you are is not known yet";
    if (!r.alerts.length) tb.append(el("tr", {}, el("td", { colspan: "5", class: "empty" }, "No alerts.")));
    r.alerts.forEach((a) => {
      const pw = a.powers || [];
      tb.append(el("tr", {},
        el("td", { class: "num" }, (a.utc || "").replace("T", " ").replace("Z", "")),
        el("td", { class: a.level === "major" ? "lvl-major" : "lvl-info" }, a.level === "major" ? "Major" : "Info"),
        el("td", {}, a.system ? el("button", { class: "mk-link", type: "button",
          title: `Show ${a.system} on the map` + (pw.length ? `, with only ${pw.join(" and ")} shown` : ""),
          onclick: () => alertOnMap(a.system, pw) }, a.system) : ""),
        el("td", { class: "num" }, a.ly !== null && a.ly !== undefined ? `${fmtNum(a.ly)} ly` : el("span", { class: "mk-sub" }, "not known")),
        el("td", {}, a.system && (a.text || "").startsWith(a.system + ": ") ? a.text.slice(a.system.length + 2) : a.text)));
    });
  };

  // An alert's system on the map, with only the powers the alert is about shown
  // (the map's power list turns the others back on).
  function alertOnMap(system, powers) {
    withMap((m) => {
      if (!m.ready || !m.ready()) return false;
      if (powers && powers.length) m.onlyPowers(powers);
      m.showSystem(system);
      return true;
    });
  }

  $("#feed-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = form(e.currentTarget);
    const out = clear($("#feed-out"));
    if (!b.name) return;
    let r;
    try {
      r = await api(`/api/live/${b.kind}?name=${encodeURIComponent(b.name)}&radius=${encodeURIComponent(b.radius || 20)}`);
    } catch (err) { out.append(el("p", { class: "note err" }, err.message)); return; }
    if (!r.rows.length) { out.append(el("p", { class: "empty" }, "The feed has not heard anything for that yet.")); return; }
    let head, rows;
    if (b.kind === "faction") {
      head = ["System", "Influence", "State", "Controls", "Heard"];
      rows = r.rows.map((x) => [x.system, el("div", { class: "bar-cell" }, bar(x.influence, 100), el("b", {}, pct(x.influence))), x.state || "None", x.controls ? "Yes" : "", (x.updated || "").replace("T", " ").replace("Z", "")]);
    } else if (b.kind === "power") {
      const mx = Math.max(1, ...r.rows.map((x) => Math.max(x.undermining || 0, x.reinforcement || 0)));
      head = ["System", "State", "Undermining", "Reinforcement", "Heard"];
      rows = r.rows.map((x) => [x.system, x.state || "",
        el("div", { class: "bar-cell" }, bar(x.undermining || 0, mx, "red"), el("b", {}, fmtNum(x.undermining || 0))),
        el("div", { class: "bar-cell" }, bar(x.reinforcement || 0, mx, "blue"), el("b", {}, fmtNum(x.reinforcement || 0))),
        (x.updated || "").replace("T", " ").replace("Z", "")]);
    } else {
      head = ["System", "Distance ly", "Controller", "Power", "Heard"];
      rows = r.rows.map((x) => [x.system, x.distance, x.controller || "", x.power || "", (x.updated || "").replace("T", " ").replace("Z", "")]);
    }
    out.append(el("table", { class: "grid" },
      el("thead", {}, el("tr", {}, head.map((h) => el("th", {}, h)))),
      el("tbody", {}, rows.map((cells) => el("tr", {}, cells.map((c) => el("td", {}, c)))))));
  });

  // --------------------------------------------------------- simulator ---
  const PALETTE = ["#6fd2ff", "#b9a7ff", "#8ee06a", "#ffd34d", "#ff8fd0", "#9fb3c8", "#4fe0c8", "#e0a36f"];
  function colorFor(name, names) {
    const c = S.camp || {};
    const lc = (name || "").toLowerCase();
    if (c.our_faction && lc === c.our_faction.toLowerCase()) return "#ff7a12";
    if (c.target_faction && lc === c.target_faction.toLowerCase()) return "#ff4130";
    const rest = names.filter((n) => ![c.our_faction, c.target_faction].map((x) => (x || "").toLowerCase()).includes(n.toLowerCase()));
    return PALETTE[Math.max(0, rest.indexOf(name)) % PALETTE.length];
  }

  function legend(node, series) {
    clear(node).append(...series.map((s) => el("span", {}, el("i", { style: `background:${s.color}` }), s.name)));
  }

  function drawLines(canvas, series, opt) {
    const dpr = window.devicePixelRatio || 1;
    const H = Number(canvas.dataset.h || 300);
    canvas.style.height = H + "px";
    const W = canvas.clientWidth;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    const g = canvas.getContext("2d");
    g.scale(dpr, dpr);
    g.clearRect(0, 0, W, H);
    const L = 44, R = 16, T = 14, B = 26;
    const days = Math.max(1, opt.days);
    const all = series.flatMap((s) => s.points.filter((v) => v !== null));
    const ymax = Math.min(100, Math.max(40, Math.ceil((Math.max(0, ...all) + 5) / 10) * 10));
    const x = (d) => L + (W - L - R) * (d / days);
    const y = (v) => T + (H - T - B) * (1 - v / ymax);

    // conflict bands
    (opt.bands || []).forEach((b) => {
      g.fillStyle = b.color;
      g.fillRect(x(b.from - 0.5 < 0 ? 0 : b.from - 0.5), T, Math.max(2, x(b.to + 0.5) - x(b.from - 0.5)), H - T - B);
    });
    // grid
    g.font = "11px Bahnschrift, sans-serif";
    g.strokeStyle = "rgba(255,122,18,0.14)";
    g.fillStyle = "#a4581a";
    g.lineWidth = 1;
    for (let v = 0; v <= ymax; v += 10) {
      g.beginPath(); g.moveTo(L, y(v) + 0.5); g.lineTo(W - R, y(v) + 0.5); g.stroke();
      g.fillText(v + "%", 6, y(v) + 4);
    }
    const step = Math.max(1, Math.ceil(days / (opt.labels ? 6 : 10)));
    for (let d = 0; d <= days; d += step) {
      if (d !== days && days - d < step * 0.6) continue;
      const lab = opt.labels ? (opt.labels[d] || "") : "Day " + d;
      g.fillText(lab, Math.max(L - 10, Math.min(x(d) - 12, W - R - g.measureText(lab).width)), H - 8);
    }
    if (days % step) {
      const lab = opt.labels ? (opt.labels[days] || "") : "Day " + days;
      g.fillText(lab, W - R - g.measureText(lab).width, H - 8);
    }
    // markers
    (opt.marks || []).forEach((mk) => {
      g.strokeStyle = mk.color; g.setLineDash([4, 4]);
      g.beginPath(); g.moveTo(x(mk.day) + 0.5, T); g.lineTo(x(mk.day) + 0.5, H - B); g.stroke();
      g.setLineDash([]);
      g.fillStyle = mk.color;
      g.fillText(mk.text, Math.min(x(mk.day) + 4, W - R - 120), T + 12);
    });
    // lines
    const upto = opt.upto === undefined ? days : opt.upto;
    series.forEach((s) => {
      g.strokeStyle = s.color; g.lineWidth = s.bold ? 2.6 : 1.6;
      g.beginPath();
      let started = false;
      s.points.forEach((v, d) => {
        if (d > upto || v === null) { started = false; return; }
        if (!started) { g.moveTo(x(d), y(v)); started = true; } else g.lineTo(x(d), y(v));
      });
      g.stroke();
      const last = s.points[Math.min(upto, s.points.length - 1)];
      if (last !== null && last !== undefined) {
        g.fillStyle = s.color;
        g.beginPath(); g.arc(x(Math.min(upto, s.points.length - 1)), y(last), s.bold ? 4 : 3, 0, Math.PI * 2); g.fill();
      }
    });
    // cursor
    if (opt.upto !== undefined && opt.upto < days) {
      g.strokeStyle = "rgba(255,217,176,0.5)";
      g.beginPath(); g.moveTo(x(upto) + 0.5, T); g.lineTo(x(upto) + 0.5, H - B); g.stroke();
    }
  }

  function simBody() {
    const b = form($("#sim-form"));
    const infl = {};
    $$("#sim-factions input[data-faction]").forEach((i) => { if (i.dataset.edited) infl[i.dataset.faction] = Number(i.value); });
    if (Object.keys(infl).length) b.influence = infl;
    if (S.simRoles) { b.our_faction = S.simRoles.ours; b.target_faction = S.simRoles.target; }
    return b;
  }

  async function runSim(refresh) {
    const btn = $("#sim-run");
    btn.disabled = true;
    note("#sim-note", refresh ? "Fetching fresh data and running." : "Running.");
    const body = simBody();
    if (refresh) body.refresh = true;
    if ((S.lastSimSystem || "") !== (body.system || "")) { delete body.influence; delete body.our_faction; delete body.target_faction; S.simRoles = null; }
    try {
      const r = await api("/api/simulate", body);
      S.sim = r;
      S.lastSimSystem = body.system || "";
      S.strategies = r.strategies;
      renderSim(r);
      note("#sim-note", "");
    } catch (e) { note("#sim-note", e.message, true); }
    btn.disabled = false;
  }

  function renderSim(r) {
    $("#sim-body").hidden = false;
    const scn = r.scenario, res = r.result;
    const ours = (scn.campaign || {}).our_faction, target = (scn.campaign || {}).target_faction;
    // factions table with editable influence and role pickers
    const tb = clear($("#sim-factions"));
    scn.factions.forEach((f) => {
      const inp = el("input", { type: "number", min: "0", max: "100", step: "0.1", value: String(f.influence), "data-faction": f.name });
      inp.addEventListener("input", () => { inp.dataset.edited = "1"; });
      const role = el("select", {},
        el("option", { value: "" }, "Other"),
        el("option", { value: "ours", selected: f.name === ours }, "Campaign faction"),
        el("option", { value: "target", selected: f.name === target }, "Target"));
      role.addEventListener("change", () => {
        S.simRoles = S.simRoles || { ours, target };
        if (role.value === "ours") S.simRoles.ours = f.name;
        if (role.value === "target") S.simRoles.target = f.name;
      });
      const sv = f.services || null;
      const have = sv ? [sv.market ? "market" : "", sv.cartographics ? "cartographics" : "", sv.genomics ? "genomics" : ""].filter(Boolean) : [];
      const stations = (f.assets || 0) + (have.length ? ` (${have.join(", ")})` : "");
      const states = (f.states || []).join(", ") + ((f.pending || []).length ? ` (pending ${f.pending.join(", ")})` : "");
      tb.append(el("tr", {}, el("td", {}, f.name), el("td", {}, role), el("td", {}, inp),
        el("td", {}, stations), el("td", {}, states.trim() || "None")));
    });
    const sq = scn.squadron || {};
    $("#sim-meta").textContent = `${res.system}, ${res.runs} runs of ${res.days} days, ${res.budget_units_per_day} work units a day`
      + (res.measured ? " (measured from logged play)" : "") + `, stations from ${scn.stations_source || "EDSM"}, model trained on ${res.model_observations} observations`;
    const units = $("#sim-form").elements.units_per_hour;
    if (!units.value && sq.units_per_hour) units.placeholder = String(sq.units_per_hour);
    const nl = clear($("#sim-notes"));
    (res.notes || []).forEach((t) => nl.append(el("li", {}, t)));
    const rt = clear($("#sim-results"));
    res.results.forEach((x, i) => {
      const tr = el("tr", { "data-s": x.strategy, title: x.description },
        el("td", {}, title(x.strategy), i === 0 ? el("span", { class: "tag us" }, "best") : null),
        el("td", {}, el("div", { class: "bar-cell" }, bar(x.success_chance * 100, 100), el("b", {}, Math.round(x.success_chance * 100) + "%"))),
        el("td", { class: "num" }, x.median_days ? x.median_days : "Not within " + res.days),
        el("td", { class: "num" }, x.footprint_per_day),
        el("td", { class: "num" }, x.avg_conflicts),
        el("td", { class: "num" }, x.real_trials ? `${x.real_successes} of ${x.real_trials}` : ""));
      tr.addEventListener("click", () => startReplay(x.strategy));
      rt.append(tr);
    });
    startReplay(res.results[0] && res.results[0].strategy);
    api("/api/learnings").then((l) => { $("#sim-learn").textContent = l.text; }).catch(() => {});
  }

  // replay: one sampled run of a strategy, day by day
  function startReplay(strategy) {
    if (!strategy || !S.sim) return;
    stopReplay();
    $$("#sim-results tr").forEach((t) => t.classList.toggle("on", t.dataset.s === strategy));
    const run = S.sim.samples.runs[strategy];
    const scn = S.sim.scenario;
    const camp = scn.campaign || {};
    const names = scn.factions.map((f) => f.name);
    const days = [{ day: 0, inf: Object.fromEntries(scn.factions.map((f) => [f.name, f.influence])), controller: scn.controlling_faction, conflict: null, pending: null }, ...run.days];
    const saved = S.camp;
    S.camp = { ...S.camp, our_faction: run.result.proxy || camp.our_faction, target_faction: camp.target_faction };
    const series = names.map((n) => ({
      name: n, color: colorFor(n, names),
      bold: n === S.camp.our_faction || n === S.camp.target_faction,
      points: days.map((d) => (d.inf[n] === undefined ? null : d.inf[n])),
    }));
    S.camp = saved;
    const events = replayEvents(days, run, camp);
    S.replay = { strategy, days, series, events, at: 0, timer: 0, horizon: S.sim.result.days, proxy: run.result.proxy };
    $("#replay-name").textContent = `${title(strategy)}: ${S.strategies[strategy] || ""}`;
    legend($("#rp-legend"), series);
    const scrub = $("#rp-scrub");
    scrub.max = String(days.length - 1);
    scrub.value = "0";
    drawReplay();
    playReplay();
  }

  function replayEvents(days, run, camp) {
    const ev = [];
    const list = (d) => d.conflicts || (d.conflict ? [d.conflict] : []);
    const key = (c) => c.pair.join("|");
    for (let i = 1; i < days.length; i++) {
      const a = days[i - 1], b = days[i];
      if (b.pending && !(a.pending && a.pending.pair.join() === b.pending.pair.join()))
        ev.push({ day: b.day, cls: "", text: `${title(b.pending.type)} pending between ${b.pending.pair.join(" and ")}` });
      const was = new Map(list(a).map((c) => [key(c), c])), now = new Map(list(b).map((c) => [key(c), c]));
      now.forEach((c, k) => { if (!was.has(k)) ev.push({ day: b.day, cls: "big", text: `${title(c.type)} starts: ${c.pair.join(" vs ")}` }); });
      was.forEach((c, k) => { if (!now.has(k)) ev.push({ day: b.day, cls: "big", text: `${title(c.type)} ends: ${c.pair.join(" vs ")}` }); });
      (b.notes || []).forEach((t) => ev.push({ day: b.day, cls: "", text: t }));
      if (b.controller !== a.controller)
        ev.push({ day: b.day, cls: "win", text: `Control passes to ${b.controller}` });
      Object.keys(a.inf).forEach((n) => { if (b.inf[n] === undefined) ev.push({ day: b.day, cls: "", text: `${n} retreats from the system` }); });
    }
    const last = days[days.length - 1];
    if (run.result.success) ev.push({ day: last.day, cls: "win", text: `Goal reached on day ${run.result.days}` });
    else ev.push({ day: last.day, cls: "", text: `Goal not reached in ${last.day} days` });
    return ev;
  }

  function drawReplay() {
    const R = S.replay;
    if (!R) return;
    const at = R.at;
    const d = R.days[at];
    const bands = [];
    let cur = null;
    R.days.forEach((x, i) => {
      if (i > at) return;
      const on = (x.conflicts && x.conflicts.length) || x.conflict;
      if (on && !cur) cur = { from: i, to: i, color: "rgba(255,65,48,0.10)" };
      else if (on && cur) cur.to = i;
      else if (!on && cur) { bands.push(cur); cur = null; }
    });
    if (cur) bands.push(cur);
    const marks = [];
    for (let i = 1; i <= at; i++) if (R.days[i].controller !== R.days[i - 1].controller) marks.push({ day: i, color: "#8ee06a", text: "Control: " + R.days[i].controller });
    drawLines($("#rp-chart"), R.series, { days: Math.max(R.horizon || 1, R.days.length - 1), upto: at, bands, marks });
    $("#rp-day").textContent = "Day " + d.day;
    $("#rp-scrub").value = String(at);
    const st = clear($("#rp-state"));
    st.append(el("b", {}, "Controller "), d.controller || "?");
    if (R.proxy) st.append("   ", el("b", {}, "Backing "), R.proxy);
    const running = d.conflicts || (d.conflict ? [d.conflict] : []);
    running.forEach((c) => st.append("   ", el("b", {}, title(c.type) + " "), `${c.pair[0]} ${c.won[0]} : ${c.won[1]} ${c.pair[1]}`));
    if (d.work_factor !== undefined && d.work_factor !== 1) st.append("   ", el("b", {}, "Work counts "), `x${d.work_factor}`);
    if (!running.length && d.pending) st.append("   ", el("b", {}, "Pending "), `${title(d.pending.type)}, ${d.pending.pair.join(" vs ")}`);
    const ol = clear($("#rp-events"));
    R.events.filter((e) => e.day <= d.day).forEach((e) => ol.append(el("li", { class: e.cls }, el("em", {}, "Day " + e.day), e.text)));
    ol.scrollTop = ol.scrollHeight;
  }

  function playReplay() {
    const R = S.replay;
    if (!R) return;
    stopReplay();
    if (R.at >= R.days.length - 1) R.at = 0;
    $("#rp-play").textContent = "Pause";
    const tick = () => {
      if (R.at >= R.days.length - 1) { stopReplay(); return; }
      R.at += 1;
      drawReplay();
      R.timer = setTimeout(tick, Number($("#rp-speed").value));
    };
    R.timer = setTimeout(tick, Number($("#rp-speed").value));
  }

  function stopReplay() {
    if (S.replay && S.replay.timer) clearTimeout(S.replay.timer);
    if (S.replay) S.replay.timer = 0;
    $("#rp-play").textContent = "Play";
  }

  $("#rp-play").addEventListener("click", () => { if (S.replay && S.replay.timer) stopReplay(); else playReplay(); });
  $("#rp-scrub").addEventListener("input", (e) => { if (!S.replay) return; stopReplay(); S.replay.at = Number(e.target.value); drawReplay(); });
  $("#rp-reroll").addEventListener("click", () => runSim());
  $("#sim-form").addEventListener("submit", (e) => { e.preventDefault(); runSim(); });
  $("#sim-refresh").addEventListener("click", () => runSim(true));
  window.addEventListener("resize", () => { if (S.replay) drawReplay(); });

  // --------------------------------------------------------- powerplay ---
  const PP_LABEL = { hold: "Hold it", fortify: "Fortify", stronghold: "Stronghold", acquire: "Acquire", undermine: "Undermine" };

  async function runPP() {
    const btn = $("#pp-run");
    btn.disabled = true;
    note("#pp-note", "Running.");
    try {
      const r = await api("/api/powerplay", form($("#pp-form")));
      if (r.error) throw new Error(r.error);
      renderPP(r);
      note("#pp-note", "");
    } catch (e) { note("#pp-note", e.message, true); }
    btn.disabled = false;
  }

  function kvRows(node, rows) {
    clear(node);
    rows.filter((x) => x[1] !== null && x[1] !== undefined && x[1] !== "")
      .forEach(([k, v]) => node.append(el("dt", {}, k), el("dd", {}, String(v))));
  }

  function renderPP(r) {
    $("#pp-body").hidden = false;
    const scn = r.scenario, res = r.result;
    $("#pp-src").textContent = `${scn.source}, ${(scn.data_time || "").replace("T", " ").replace("Z", " UTC")}`;
    const prog = typeof scn.control_progress === "number" ? Math.round(scn.control_progress * 100) + "%" : null;
    kvRows($("#pp-start"), [
      ["System", scn.system], ["State", scn.state || (scn.controlling_power ? "" : "Unclaimed")],
      ["Controlling power", scn.controlling_power || "None"], ["Control progress", prog],
      ["This week", `${fmtNum(Math.round(scn.reinforcement))} reinforcement, ${fmtNum(Math.round(scn.undermining))} undermining`],
      ["Acquisition", (scn.conflict || []).map((c) => `${c.power} ${Math.round(c.progress * 100)}%`).join(", ")],
      ["Week elapsed", Math.round((scn.week_elapsed || 0) * 100) + "%"],
      ["Earlier weeks seen", (scn.weekly_history || []).length || "None"],
    ]);
    kvRows($("#pp-out"), [
      ["Goal", PP_LABEL[res.goal] || res.goal],
      ["Chance", `${Math.round(res.success_chance * 100)}% within ${res.weeks} weeks`],
      ["Median", res.median_weeks ? `${res.median_weeks} weeks` : "Not within the horizon"],
      ["Squadron a week", `${fmtNum(res.squad_merits_per_week)} merits (${scn.squadron.commanders} commanders, ${scn.squadron.hours_per_day} h a day, ${fmtNum(scn.squadron.merits_per_hour)} an hour)`],
      ["Others a week", `${fmtNum(res.others_per_week.reinforcement)} reinforcement, ${fmtNum(res.others_per_week.undermining)} undermining`],
      ["Still needed this week", res.merits_needed_this_week === null ? null : fmtNum(res.merits_needed_this_week) + " merits"],
    ]);
    const nl = clear($("#pp-notes"));
    (res.notes || []).forEach((t) => nl.append(el("li", {}, t)));
    const tr = res.trace || [];
    const acq = tr.some((w) => w.acquisition);
    const pctOf = (v) => (v === undefined || v === null ? null : Math.max(0, Math.min(100, v * 100)));
    let series;
    if (acq) {
      const powers = [...new Set(tr.flatMap((w) => Object.keys(w.acquisition || {})))];
      series = powers.map((p, i) => ({
        name: p + " acquisition", color: PALETTE[(i + 1) % PALETTE.length], bold: false,
        points: [scn.controlling_power ? null : pctOf(((scn.conflict || []).find((c) => c.power === p) || { progress: 0 }).progress),
          ...tr.map((w) => pctOf((w.acquisition || {})[p]))],
      }));
      // Weeks the system was still held: keep the control progress line too.
      if (scn.controlling_power || tr.some((w) => w.controller)) {
        series.unshift({ name: "Control progress", color: "#ff7a12", bold: true,
          points: [scn.controlling_power ? pctOf(scn.control_progress || 0) : null,
            ...tr.map((w) => (w.controller ? pctOf(w.progress) : null))] });
      }
    } else {
      series = [{ name: "Control progress", color: "#ff7a12", bold: true,
        points: [pctOf(scn.control_progress || 0), ...tr.map((w) => pctOf(w.progress))] }];
    }
    const marks = tr.filter((w) => w.event).map((w) => ({ day: w.week, color: "#8ee06a", text: w.event }));
    const labels = ["Now", ...tr.map((w) => "Week " + w.week)];
    drawLines($("#pp-chart"), series, { days: Math.max(1, tr.length), labels, marks });
    legend($("#pp-legend"), series);
    const head = clear($("#pp-head")), body = clear($("#pp-weeks"));
    head.append(el("tr", {}, ["Week", "State", "Controller", acq ? "Acquisition" : "Progress", "Reinforcement",
      "Undermining", "Squadron", "What happened"].map((h) => el("th", {}, h))));
    tr.forEach((w) => body.append(el("tr", {},
      el("td", { class: "num" }, w.week), el("td", {}, w.state || ""), el("td", {}, w.controller || "None"),
      el("td", {}, acq ? Object.entries(w.acquisition || {}).map(([p, v]) => `${p} ${Math.round(v * 100)}%`).join(", ")
        : Math.round((w.progress || 0) * 100) + "%"),
      el("td", { class: "num" }, w.reinforcement === undefined ? "" : fmtNum(w.reinforcement)),
      el("td", { class: "num" }, w.undermining === undefined ? "" : fmtNum(w.undermining)),
      el("td", { class: "num" }, fmtNum(w.squad || 0)), el("td", {}, w.event || ""))));
  }

  $("#pp-form").addEventListener("submit", (e) => { e.preventDefault(); runPP(); });

  function ppLearnText(r) {
    const src = r.learned_from || {};
    const names = { own: "your jumps", team: "teammates' jumps", live: "the live feed" };
    const parts = Object.entries(src).filter(([, n]) => n).map(([k, n]) => `${n} from ${names[k] || k}`);
    return (r.feed ? "Learning from your jumps, teammates' jumps and the live feed." : "Learning from your own and teammates' jumps only.")
      + (parts.length ? ` Pairs used: ${parts.join(", ")}.` : " No same-week pairs learned from yet.");
  }

  loaders.pp = async () => {
    try {
      const r = await api("/api/pp_learning");
      $("#pp-feed").checked = !!r.feed;
      note("#pp-feed-note", ppLearnText(r));
    } catch (e) { note("#pp-feed-note", e.message, true); }
  };

  $("#pp-feed").addEventListener("change", async (e) => {
    const box = e.target;
    box.disabled = true;
    note("#pp-feed-note", "Relearning.");
    try {
      const r = await api("/api/pp_learning", { feed: box.checked });
      box.checked = !!r.feed;
      note("#pp-feed-note", ppLearnText(r));
      toast(r.feed ? "Powerplay learns from the live feed too" : "Powerplay learns from your squadron only");
    } catch (err) {
      box.checked = !box.checked;
      note("#pp-feed-note", err.message, true);
    }
    box.disabled = false;
  });

  // ---------------------------------------------------------- missions ---
  // The mission board. Route buttons plot directly, or open the map with a safe route when
  // the Safe routes toggle is on (the same setting as the map's, kept in this browser).
  const SAFE_KEY = "edmap-safe";
  function safeCfg() { try { return JSON.parse(localStorage.getItem(SAFE_KEY) || "{}") || {}; } catch (e) { return {}; } }
  function setSafe(on) {
    const c = safeCfg(); c.on = on;
    try { localStorage.setItem(SAFE_KEY, JSON.stringify(c)); } catch (e) { /* ignore */ }
    $("#ms-safe").checked = on;
    $("#ms-warn").hidden = !on;
  }
  $("#ms-safe").addEventListener("change", (e) => { setSafe(e.target.checked); loadMissions(); });

  async function withMap(fn) {
    show("map");
    loaders.map();
    const inst = await mapInst;
    for (let k = 0; k < 40; k++) {      // the map needs its data loaded before it can find a system
      if (fn(inst)) return;
      await new Promise((r) => setTimeout(r, 500));
    }
  }
  // No game window to plot in: the name goes to the clipboard for the galaxy map search, with the reason.
  async function copied(d) {
    const why = d.note ? d.note + " " : "";
    try { await navigator.clipboard.writeText(d.system); return `${why}${d.waiting ? "It is also copied, if you would rather paste it yourself." : d.system + " was copied: paste it into the galaxy map search."}`; }
    catch (e) { return `${why}Type ${d.system} into the galaxy map search.`; }
  }
  async function msRoute(system, why) {
    if (safeCfg().on) { withMap((m) => { m.routeTo(system); return true; }); return; }
    try {
      note("#ms-note", `Plotting ${system} in the galaxy map...`);
      const d = await api("/api/map/plot", { system, why });
      if (d.mode === "game") { note("#ms-note", d.text, !d.ok); return; }
      note("#ms-note", await copied(d));
    } catch (e) { note("#ms-note", e.message, true); }
  }

  async function loadMissions() {
    setSafe(!!safeCfg().on);
    loadShop();
    loadBuilds();
    loadActive();             // on top of the tab, and its market lookup is the slow part
    let b;
    try { b = await api("/api/missions"); } catch (e) { note("#ms-note", e.message, true); return; }
    note("#ms-note", "");
    $("#ms-basis").textContent = (b.here ? `From ${b.here}. ` : "Your position is not known yet, so distances are missing. ")
      + (b.basis && b.basis.length ? `Based on: ${b.basis.join("; ")}.` : "") + (b.note ? " " + b.note : "");
    const nv = clear($("#ms-never"));
    if (!b.never.length) nv.append(el("li", { class: "empty" }, "No enemy faction set."));
    b.never.forEach((t) => nv.append(el("li", {}, t)));
    msData = b;
    renderBest();
  }
  let msData = null, msCat = "all";
  function renderBest() {
    const b = msData || { rows: [] };
    const inCat = (r, k) => (r.categories || []).includes(k);
    catButtons($("#ms-cats"), b.rows, msCat, inCat, (k) => { msCat = k; renderBest(); });
    const ol = clear($("#ms-rows"));
    if (!b.rows.length) ol.append(el("li", { class: "empty" }, b.hint || "Nothing to recommend right now."));
    const list = msCat === "all" ? b.rows : b.rows.filter((r) => inCat(r, msCat));
    if (b.rows.length && !list.length) ol.append(el("li", { class: "empty" }, `No ${catName(msCat)} work suggested near you right now.`));
    for (const r of list) {
      const take = msCat === "all" ? (r.take || []) : (r.take || []).filter((t, i) => ((r.take_cats || [])[i] || []).includes(msCat));
      const dist = r.dist === null || r.dist === undefined ? "" : r.dist < 0.05 ? "you are here" : `${r.dist.toLocaleString()} ly`;
      const li = el("li", {},
        el("div", { class: "p-head" },
          el("span", { class: "p-name" }, r.system),
          r.verb && el("span", { class: "p-state active" }, r.verb),
          el("span", { class: "p-meta" }, dist),
          r.threat && el("span", { class: `ms-threat lv-${r.threat.level}`, title: (r.threat.why || []).join("; ") || "Nothing known against you here" }, `${r.threat.level} threat`),
          el("span", { class: "p-ops" },
            el("button", { class: "btn small", type: "button", onclick: () => msRoute(r.system, { purpose: "campaign", what: r.work_for ? `Work for ${r.work_for}` : r.verb }) }, safeCfg().on ? "Safe route" : "Plot route"),
            el("button", { class: "btn small ghost", type: "button", onclick: () => withMap((m) => m.showSystem(r.system)) }, "Show on Galaxy Map"),
            el("button", { class: "btn small ghost", type: "button", onclick: () => { $("#sys-form").elements.name.value = r.system; show("system"); scanSystem(r.system); } }, "Brief"))),
        (r.why || []).map((w) => el("p", { class: "p-line" }, w)),
        r.threat && r.threat.why && r.threat.why.length && r.threat.threat >= 10 ? el("p", { class: `p-line ms-threat-why lv-${r.threat.level}` }, `Threat here: ${r.threat.why.join("; ")}.`) : null,
        el("p", { class: "p-line ms-who" }, r.work_for
          ? `Work for ${r.work_for}${r.work_for_inf != null ? ` (${pct(r.work_for_inf)})` : ""}.`
          : r.verb === "ACQUIRE" || r.verb === "UNDERMINE" ? "Powerplay work: any faction." : "No faction to back is known here yet."),
        take.length ? el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Take "), take.join(", ")) : null,
        r.skip && r.skip.length ? el("p", { class: "p-line ms-skip" }, el("b", { class: "ms-k" }, "Skip "), r.skip.join(", ")) : null,
        r.stations && r.stations.length ? el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Stations "),
          r.stations.flatMap((s, i) => [i ? ", " : null, stationLink({ station: s, system: r.system })]), " (where you docked before)") : null,
        (r.states || []).map((t) => el("p", { class: "p-line ms-state" }, t)),
        r.quota && r.quota.length ? [el("p", { class: "p-line" }, "Today, for the whole squadron:"), el("ul", { class: "p-today" }, r.quota.map((t) => el("li", {}, t)))] : null);
      ol.append(li);
    }
  }

  // What to buy, by market. The searches run on the PC in the background, so this asks again until none is left and
  // draws only when something changed. What you opened stays open.
  const shOpen = new Set();
  let shTimer = 0, shShown = "", shAsked = 0;
  for (const id of ["what", "near"]) {
    const s = $("#sh-" + id);
    try { const v = localStorage.getItem("ed-shop-" + id); if ([...s.options].some((o) => o.value === v)) s.value = v; } catch (e) { /* ignore */ }
    s.addEventListener("change", () => { try { localStorage.setItem("ed-shop-" + id, s.value); } catch (e) { /* ignore */ } shShown = ""; loadShop(); });
  }
  async function loadShop() {
    clearTimeout(shTimer);
    const mine = ++shAsked;
    if (!shShown) note("#sh-note", "Reading what you need.");
    let b;
    try { b = await api(`/api/shop?what=${$("#sh-what").value}&near=${$("#sh-near").value}`); }
    catch (e) { if (mine === shAsked) note("#sh-note", e.message, true); return; }
    if (mine !== shAsked) return;
    const left = b.pending.length, now = JSON.stringify([b.groups, b.missing, left > 0]);
    note("#sh-note", left ? `Looking up ${left} more ${left === 1 ? "good" : "goods"}: ${b.pending.slice(0, 3).join(", ")}${left > 3 ? " and others" : ""}.`
      : b.groups.length ? `${fmt(b.tonnes)} t to buy at ${b.groups.length} ${b.groups.length === 1 ? "market" : "markets"}.` + (b.here && b.near === "me" ? ` From ${b.here}.` : "") : "");
    if (now !== shShown) { shShown = now; renderShop(b); }
    if (left && !$("#v-missions").hidden && $("#v-missions").offsetParent !== null) shTimer = setTimeout(loadShop, 2000);
  }
  const shWhere = (r, from) => [r.system, r.ly < 0.05 ? "same system" : `${r.ly} ly${from}`, `${fmt(r.ls)} ls from the star`, padText(r)].filter(Boolean).join(", ");
  const shAge = (r) => el("td", { class: r.age_days === null || r.age_days > 14 ? "ac-old" : "" }, r.age_days === null ? "age unknown" : ageText(r.age_days));
  const shEnemy = (r) => r.enemy ? el("span", { class: "ac-enemy-tag", title: r.enemy }, "Enemy") : null;
  function shFor(list) {
    return list.map((f) => el("div", { class: "sh-for" }, `${f.title}${list.length > 1 ? `: ${fmt(f.need)} t` : ""}`,
      f.left_s !== null && f.left_s < 3 * 3600 ? el("span", { class: "ac-urgent" }, `, ${leftText(f.left_s)}`) : null));
  }
  function renderShop(b) {
    const op = clear($("#sh-rows"));
    if (!b.groups.length && !b.missing.length)
      op.append(el("li", { class: "empty" }, b.pending.length ? "Looking up who sells what you need. The first time can take a minute." : "Nothing to buy: no open build or mission needs goods you don't already have."));
    for (const g of b.groups) {
      const m = g.market, from = b.near === "site" ? ` from ${g.ref}` : "", id = `${m.market_id}|${g.ref}`;
      const what = g.goods.some((r) => r.for.some((f) => f.kind === "mission")) ? "mission" : "build";
      const body = el("tbody", {}, g.goods.map((r) => el("tr", {},
        el("td", {}, r.name), el("td", { class: "num" }, `${fmt(r.need)} t`),
        el("td", { class: "num" + (r.short ? " ac-low" : ""), title: r.short ? "Less than you need" : null }, fmt(r.stock)),
        el("td", { class: "num" }, `${fmt(r.price)} cr`), el("td", {}, shFor(r.for)))));
      // One fold for the market and, with several goods, one inside it for each: a build can need a dozen.
      const fold = (key, cls, head, ...inside) => {
        const d = el("details", { class: cls, open: shOpen.has(key) }, el("summary", {}, head), ...inside);
        d.addEventListener("toggle", () => { if (d.open) shOpen.add(key); else shOpen.delete(key); });
        return d;
      };
      const lists = g.goods.map((r) => [r, r.others.length
          ? el("table", { class: "ac-mk" }, el("thead", {}, el("tr", {}, ["Market", "Stock", "Price", "Data", ""].map((h) => el("th", {}, h)))),
            el("tbody", {}, r.others.map((o) => el("tr", { class: o.enemy ? "ac-enemy" : "" },
              el("td", {}, shEnemy(o), stationLink(o), el("div", { class: "ac-body" }, shWhere(o, from))),
              el("td", { class: "num" + (o.stock < r.need ? " ac-low" : "") }, fmt(o.stock)), el("td", { class: "num" }, `${fmt(o.price)} cr`), shAge(o),
              el("td", {}, el("button", { class: "btn small ghost", type: "button", onclick: () => activePlot(o.system, { purpose: what, what: `Buy ${r.name}` }) }, "Plot"))))))
          : el("p", { class: "p-line" }, "No other market found in range.")]);
      const others = fold(id, "sh-more", lists.length === 1 ? `Other markets for ${g.goods[0].name}` : "Other markets for these goods",
        lists.length === 1 ? lists[0][1] : lists.map(([r, list]) => fold(`${id}|${r.key}`, "sh-good",
          `${r.name}: ${r.others.length ? `${r.others.length} more, nearest ${r.others[0].station}, ${r.others[0].ly} ly` : "no other market in range"}`, list)));
      op.append(el("li", {},
        el("div", { class: "p-head" }, shEnemy(m), el("span", { class: "p-name" }, stationLink(m)), el("span", { class: "p-meta" }, shWhere(m, from)),
          el("span", { class: "p-ops" }, el("button", { class: "btn small", type: "button",
            onclick: () => activePlot(m.system, { purpose: what, what: `Buy ${g.goods.map((r) => r.name).slice(0, 3).join(", ")}` }) }, safeCfg().on ? "Safe route" : "Plot route"))),
        el("p", { class: "p-line" }, `${fmt(g.tonnes)} t here${g.runs > 1 ? `, ${g.runs} full holds` : ""}, about ${fmt(g.cost)} cr. Prices `,
          m.age_days === null ? "of unknown age." : m.age_days < 1 ? "from today." : el("span", { class: m.age_days > 14 ? "ac-urgent" : "" }, `${Math.round(m.age_days)} days old.`)),
        m.enemy ? el("p", { class: "p-line ms-skip" }, `Enemy ground, but nobody else in range sells this: ${m.enemy}.`) : null,
        el("table", { class: "ac-mk sh-mk" }, el("thead", {}, el("tr", {}, ["Commodity", "To buy", "In stock", "Price", "For"].map((h) => el("th", {}, h)))), body), others));
    }
    if (b.missing.length) op.append(el("li", {}, el("div", { class: "p-head" }, el("span", { class: "p-name" }, "Not found at a market")),
      b.missing.map((r) => el("p", { class: "p-line" }, `${r.name}, ${fmt(r.need)} t. ${r.why}`))));
  }
  $("#sh-refresh").addEventListener("click", loadShop);

  // Active missions: what each needs, progress, time left, and for goods to find the nearest
  // markets ranked by the whole trip. Legs plot one at a time (the game takes one destination).
  async function activePlot(system, why) {
    if (safeCfg().on) { withMap((m) => { m.routeTo(system); return true; }); return; }
    const say = (t, bad) => { note("#ac-note", t, bad); toast(t, bad); };
    try {
      say(`Plotting ${system} in the galaxy map...`);
      const d = await api("/api/active/plot", { system, why });
      if (d.mode === "game") { say(d.text, !d.ok); return; }
      say(await copied(d));
    } catch (e) { say(e.message, true); }
  }
  function leftText(s) {
    if (s === null || s === undefined) return "";
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
    return h ? `${h} h ${m} min left` : `${m} min left`;
  }
  const fmt = (n) => Number(n || 0).toLocaleString();
  // Builds: every construction site in the journal, with each commodity's needed, delivered, left and percentage.
  const pctText = (p) => (p >= 100 ? "100" : p >= 10 ? p.toFixed(0) : p.toFixed(1)) + "%";
  const pctBar = (p, done) => el("div", { class: "bar-cell" },
    el("div", { class: "bar" + (done ? " blue" : "") }, el("i", { style: `width:${Math.min(100, Math.max(0, p))}%` })),
    el("b", {}, pctText(p)));
  async function loadBuilds() {
    const op = clear($("#bd-rows"));
    let b;
    try { b = await api("/api/builds"); } catch (e) { note("#bd-note", e.message, true); return; }
    note("#bd-note", b.note || "");
    setMkBuilds(b.builds);
    const setHidden = async (id, hide) => {
      try { await api("/api/builds", { id, hide }); await loadBuilds(); } catch (e) { note("#bd-note", e.message, true); }
    };
    if (!b.builds.length) op.append(el("li", { class: "empty" }, "No open builds. Dock at a colony ship or construction site to read what it needs."));
    for (const s of b.builds) {
      const state = s.complete ? (s.became ? `complete, now ${s.became}` : "complete") : s.failed ? "failed" : `${pctText(s.pct)} built`;
      const age = s.age_h === null ? "" : s.age_h < 1 ? "read just now" : s.age_h < 48 ? `read ${Math.round(s.age_h)} h ago` : `read ${Math.round(s.age_h / 24)} days ago`;
      const li = el("li", {},
        el("div", { class: "p-head" },
          el("span", { class: "p-name" }, s.station),
          el("span", { class: "p-state " + (s.complete ? "won" : s.failed ? "hurt" : "") }, state),
          el("span", { class: "p-meta" }, [s.owner ? `${s.owner}'s build` : "", s.system, s.by_hand ? "from the system map, dock there to update it" : age,
            !s.by_hand && s.read_by ? `by ${s.read_by}` : ""].filter(Boolean).join(", ")),
          el("button", { class: "btn ghost small", type: "button", title: "Take this build off the list; you can bring it back below",
            onclick: () => setHidden(s.market_id, true) }, "Hide")),
        el("div", { class: "bd-total" }, pctBar(s.pct, s.complete)),
        el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Total "),
          `${fmt(s.done)} of ${fmt(s.need)} t delivered, ${fmt(s.left)} t left. ${s.goods_done} of ${s.commodities.length} commodities done.`
          + (Math.abs(s.game_pct - s.pct) > 0.5 ? ` The game shows ${pctText(s.game_pct)}.` : "")));
      const tb = el("table", { class: "ac-mk bd-mk" }, el("thead", {}, el("tr", {},
        ["Commodity", "Needed", "Delivered", "Left", "Complete", "In your hold", "You gave"].map((h) => el("th", {}, h)))));
      const body = el("tbody");
      for (const r of s.commodities) {
        const tr = el("tr", { class: r.left === 0 ? "bd-done" : "" },
          el("td", {}, el("button", { class: "bd-good", type: "button",
            title: `Markets near ${s.system} that sell ${r.name}`, onclick: () => buildSellers(r, s) }, r.name)), el("td", { class: "num" }, fmt(r.need)), el("td", { class: "num" }, fmt(r.done)),
          el("td", { class: "num" }, r.left ? fmt(r.left) : "done"),
          el("td", { class: "bd-pct" }, pctBar(r.pct, r.left === 0)),
          el("td", { class: "num" + (r.in_hold && r.left ? " bd-hold" : "") }, r.in_hold ? fmt(r.in_hold) : ""),
          el("td", { class: "num" }, r.yours ? fmt(r.yours) : ""));
        body.append(tr);
      }
      tb.append(body);
      li.append(tb);
      op.append(li);
    }
    for (const h of b.hidden || []) {
      op.append(el("li", {}, el("div", { class: "p-head" }, el("span", { class: "p-meta" }, `Hidden: ${h.station}, ${h.system}`),
        el("button", { class: "btn ghost small", type: "button", onclick: () => setHidden(h.market_id, false) }, "Show"))));
    }
  }
  // Click a commodity: the market side panel opens with that good's markets around the build, as in the Market tab.
  async function buildSellers(r, s) {
    const d = $("#mk-station");
    d.hidden = false;
    const closeBtn = el("button", { class: "btn ghost small", type: "button", onclick: () => { d.hidden = true; } }, "Close");
    const body = el("div", {}, el("p", { class: "note" }, `Looking up ${r.name} near ${s.system}. The first lookup of a good can take half a minute.`));
    clear(d).append(el("div", { class: "mk-dhead" }, el("div", {}, el("h2", {}, r.name),
      el("p", { class: "mk-sub" }, `For ${s.station}, ${s.system}: ${fmt(r.done)} of ${fmt(r.need)} delivered, ${r.left ? fmt(r.left) + " still needed" : "done"}`
        + (r.in_hold ? `, ${fmt(r.in_hold)} in your hold` : "") + ".")), closeBtn), body);
    let j;
    try { j = await api(`/api/market/commodity?key=${encodeURIComponent(r.key)}&near=${encodeURIComponent(s.system || "")}`); }
    catch (e) { clear(body).append(el("p", { class: "note err" }, e.message)); return; }
    if (d.hidden) return;
    clear(body);
    if (j.error) { body.append(el("p", { class: "note err" }, j.error)); return; }
    commodityView(body, j, MK.names && MK.names.find((c) => c.key === r.key));
  }
  $("#bd-refresh").addEventListener("click", loadBuilds);

  async function loadActive() {
    const op = clear($("#ms-open"));
    op.append(el("li", { class: "empty" }, "Reading your missions and looking up markets."));
    let b;
    try { b = await api("/api/active"); } catch (e) { clear(op); note("#ac-note", e.message, true); return; }
    clear(op);
    const sh = b.ship || {};
    note("#ac-note", sh.known ? `Ship: ${sh.model}, Pad: ${sh.pad_text}, ${sh.cargo || 0} t cargo, ${sh.jump || "?"} ly jump.` : "Ship not known yet: markets assume a large pad.");
    $("#ac-basis").textContent = b.note || "";
    acData = b;
    renderCats();
    renderActive();
  }
  // The game's mission board tabs. Each shows how many of your missions are of that type.
  const AC_CATS = [["all", "All"], ["combat", "Combat"], ["transportation", "Transportation"], ["freelance", "Freelance"],
    ["infiltration", "Infiltration"], ["support", "Support"], ["thargoid", "Thargoid"]];
  let acData = null, acCat = "all";
  // One row of type buttons: `has(item, k)` says whether an item belongs to type k.
  function catButtons(box, items, cur, has, pick) {
    clear(box);
    for (const [k, label] of AC_CATS) {
      const n = k === "all" ? items.length : items.filter((x) => has(x, k)).length;
      box.append(el("button", { class: "btn small ghost ac-cat" + (n ? "" : " zero"), type: "button", role: "tab",
        "aria-selected": String(cur === k), onclick: () => pick(k) }, label, el("span", { class: "ac-n" }, String(n))));
    }
  }
  const catName = (k) => AC_CATS.find((c) => c[0] === k)[1].toLowerCase();
  function renderCats() {
    catButtons($("#ac-cats"), (acData && acData.missions) || [], acCat, (m, k) => m.category === k,
      (k) => { acCat = k; renderCats(); renderActive(); });
  }
  // Where a mission was taken, its station a link to the station's panel.
  function fromPlace(m) {
    const st = m.from_station, at = m.from_place || "";
    return st && m.from_system && at.startsWith(st) ? [stationLink({ station: st, system: m.from_system }), at.slice(st.length)] : at;
  }
  function renderActive() {
    const op = clear($("#ms-open"));
    const all = (acData && acData.missions) || [];
    if (!all.length) { op.append(el("li", { class: "empty" }, "No active missions in the journal.")); return; }
    const list = acCat === "all" ? all : all.filter((m) => m.category === acCat);
    if (!list.length) { op.append(el("li", { class: "empty" }, `No ${catName(acCat)} missions right now.`)); return; }
    for (const m of list) {
      const urgent = m.left_s !== null && m.left_s < 3 * 3600;
      const meta = [m.cmdr ? `${m.cmdr}'s` : "", leftText(m.left_s), m.reward ? `${fmt(m.reward)} cr` : "", m.wing ? "wing" : ""].filter(Boolean).join(", ");
      const li = el("li", { class: "ms-" + m.verdict },
        el("div", { class: "p-head" },
          el("span", { class: "p-name" }, m.title),
          el("span", { class: "p-state " + (m.verdict === "helps" ? "won" : m.verdict === "hurts" ? "hurt" : "") }, m.verdict),
          el("span", { class: "p-meta" + (urgent ? " ac-urgent" : "") }, meta)),
        el("p", { class: "p-line" }, `${m.what}. ${m.why}${m.target_faction && m.target_faction !== m.faction ? ` Its effects also land on ${m.target_faction}.` : ""}`),
        m.commodity && m.count ? el("p", { class: "p-line ms-who" },
          el("b", { class: "ms-k" }, "Needs "),
          `${fmt(m.count)} ${m.commodity}: ${fmt(m.delivered)} delivered, ${fmt(m.in_hold)} in your hold, ${fmt(m.need)} still to get.`) : null,
        m.kills ? el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Kills "), String(m.kills)) : null,
        m.passengers ? el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Passengers "), String(m.passengers)) : null,
        m.dest_system ? el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Hand in "),
          m.dest_station ? [stationLink({ station: m.dest_station, system: m.dest_system }), ", "] : null, m.dest_system
          + (m.dest_dist === null || m.dest_dist === undefined ? "" : m.dest_dist < 0.05 ? " (you are here)" : ` (${m.dest_dist} ly)`))
          : m.from_place ? el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Hand in "),
            fromPlace(m), " (where you took it)") : null,
        m.dest_system && m.from_place && !(m.from_station && m.from_station === m.dest_station)
          ? el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Taken at "), fromPlace(m)) : null);
      if (m.legs && m.legs.length) {
        li.append(el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Route "),
          m.legs.map((lg, i) => el("span", { class: "ac-leg" },
            `${i ? " then " : ""}${lg.why} at `, lg.station ? [stationLink({ market_id: lg.market_id, station: lg.station, system: lg.to }), ", "] : null, `${lg.to} `,
            lg.enemy ? el("span", { class: "ac-enemy-tag", title: lg.enemy }, "Enemy") : null,
            lg.here ? el("span", { class: "p-meta" }, "(here)") :
              lg.plottable ? el("button", { class: "btn small", type: "button", onclick: () => activePlot(lg.to, { purpose: "mission", what: m.title }) }, safeCfg().on ? "Safe route" : "Plot") : null))));
      }
      const src = m.sources;
      if (src) {
        if (!src.rows.length) li.append(el("p", { class: "p-line ms-skip" }, src.note || "No market found."));
        else {
          li.append(el("p", { class: "p-line" }, el("b", { class: "ms-k" }, "Where to buy "), `${src.searched}, fitting your pad, best trip first.`,
            src.rows.some((r) => r.enemy) ? " Markets marked Enemy are in hostile space or held by the target: avoid them." : ""));
          const heads = ["Station", "System", "From you", "To hand-in", "From star", "Stock", "Price", "Runs", "Data", "Threat", ""];
          const tb = el("table", { class: "ac-mk" }, el("thead", {}, el("tr", {}, heads.map((h) => el("th", {}, h)))));
          const body = el("tbody");
          for (const r of src.rows) {
            body.append(el("tr", { class: r.enemy ? "ac-enemy" : "" },
              el("td", {}, r.enemy ? el("span", { class: "ac-enemy-tag", title: r.enemy }, "Enemy") : null, stationLink(r), ` (Pad: ${r.pad})`, r.body ? el("div", { class: "ac-body" }, `on ${r.body}`) : null), el("td", {}, r.system),
              el("td", {}, r.dist_here !== null ? `${r.dist_here} ly` : "?"),
              el("td", {}, r.dist_dest !== null ? `${r.dist_dest} ly` : "?"),
              el("td", {}, `${fmt(r.ls)} ls`),
              el("td", { class: r.stock < (m.need || 0) ? "ac-low" : "" }, fmt(r.stock)),
              el("td", {}, `${fmt(r.price)} cr`), el("td", {}, String(r.runs)),
              el("td", { class: r.age_days > 14 ? "ac-old" : "" }, r.updated),
              el("td", {}, r.threat ? el("span", { class: `ms-threat lv-${r.threat.level}`, title: (r.threat.why || []).join("; ") || "Nothing known against you here" }, r.threat.level) : ""),
              el("td", {}, el("button", { class: "btn small ghost", type: "button", onclick: () => activePlot(r.system, { purpose: "mission", what: `Goods for ${m.title}` }) }, "Plot"))));
            if (r.enemy) body.append(el("tr", { class: "ac-notes ac-enemy-why" }, el("td", { colspan: "11" }, `Enemy ground, avoid: ${r.enemy}.`)));
            const rest = (r.notes || []).filter((t) => !/campaign target/.test(t) || !r.enemy);
            if (rest.length) body.append(el("tr", { class: "ac-notes" }, el("td", { colspan: "11" }, rest.join(" "))));
          }
          tb.append(body);
          li.append(tb);
        }
      }
      op.append(li);
    }
  }

  loaders.missions = loadMissions;
  $("#ms-refresh").addEventListener("click", loadMissions);
  $("#ac-refresh").addEventListener("click", loadActive);

  // ------------------------------------------------------------ market ---
  // Three views: Location (one station's market: goods to bring there with the
  // nearest seller, and goods it sells), Compare two markets, and Find a
  // commodity. Any station name opens its full rates in a side panel.
  const MK = { best: null, loc: null, poll: 0, names: [], open: {}, docked: [], cmp: null, a: null, b: null,
    list: "bring", target: null, ship: null, place: null, sys: null };
  const cr = (v) => (v === null || v === undefined) ? "" : fmtNum(v);
  const ageText = (d, day) => d === null || d === undefined ? "" : d < 1 ? "today" : `${Math.round(d)} d old` + (day ? ` (${day})` : "");
  const signed = (v) => v === null || v === undefined ? "" : (v > 0 ? "+" : "") + cr(v);

  // A label only for the factions you set in your campaign; facts known
  // against you elsewhere show as a caution line, never as a label.
  function stanceTag(a) {
    a = a || {};
    if (a.stance === "yours") return el("span", { class: "mk-stance mk-ours", title: a.stance_text || "" }, "Campaign faction");
    if (a.stance === "target") return el("span", { class: "mk-stance mk-enemy", title: a.stance_text || "" }, "Campaign target");
    return null;
  }

  function alignCell(a) {
    a = a || {};
    return el("div", { class: "mk-align" },
      stanceTag(a),
      el("span", { class: "mk-fac" }, a.faction || "Unknown faction"),
      el("span", { class: "mk-sub" }, [a.allegiance, a.government].filter(Boolean).join(", ")),
      a.risk && a.risk.length ? el("span", { class: "mk-risk" }, "Caution: " + a.risk.join("; ")) : null);
  }

  function missionTag(m) {
    if (!m || !m.length) return null;
    const tip = m.map((x) => `${x.title}: ${cr(x.need)} still needed` + (x.to ? `, to ${x.to}` : "")).join("\n");
    return el("span", { class: "mk-mission", title: tip }, m.length > 1 ? `Mission x${m.length}` : "Mission");
  }

  // A good one of your unfinished builds (colony ship or construction site) still needs.
  function buildTag(b) {
    if (!b || !b.length) return null;
    const tip = b.map((x) => `${x.site}${x.system ? ", " + x.system : ""}: ${cr(x.left)} still needed`).join("\n");
    return el("span", { class: "mk-build", title: tip }, b.length > 1 ? `Build x${b.length}` : "Build");
  }

  function goodCell(r) {
    return [el("div", { class: "mk-good" }, r.name, missionTag(r.mission), buildTag(r.build)), el("span", { class: "mk-sub" }, r.category)];
  }

  // Plot a route to a market's system from any market list or panel (the safe route when safe routes are on).
  function plotBtn(system) {
    if (!system) return null;
    return el("button", { class: "btn small mk-plot", type: "button", title: `Plot a route to ${system}`,
      onclick: (e) => { e.stopPropagation(); activePlot(system); } }, safeCfg().on ? "Safe route" : "Plot route");
  }
  function stationLink(r) {
    return el("button", { class: "mk-link", type: "button", title: "Show this station's market and what is known about it",
      onclick: () => openStation(r.market_id, r.system, r.station) }, r.station);
  }

  // Pad sizes are written out (Pad: Large), with a warning when the pad is
  // too small for the ship you fly now (from the game's Loadout).
  const PADS = ["Small", "Medium", "Large"];
  const padWord = (n) => PADS[n - 1] || "";
  function padWarn(n) {
    const s = MK.ship;
    if (!s || !s.known || !n || n >= s.pad) return null;
    return el("span", { class: "mk-padwarn", title: `Your ${s.model} needs a ${padWord(s.pad)} landing pad; this station's largest is ${padWord(n)}.` },
      `Pad too small for your ${s.model} (needs ${padWord(s.pad)})`);
  }
  function padText(r) {
    const w = r.pad_n ? padWord(r.pad_n) : (r.pad && r.pad !== "?" ? r.pad : "");
    return w ? `Pad: ${w}` : "";
  }

  function placeCell(r) {
    return el("div", { class: "mk-place" }, stationLink(r),
      el("span", { class: "mk-sub" }, [r.system, `${r.ly} ly`, `${fmtNum(r.ls)} ls`, padText(r)].filter(Boolean).join(", ")),
      padWarn(r.pad_n), plotBtn(r.system));
  }

  function fillCats(sel, cats) {
    const keep = sel.value;
    clear(sel).append(el("option", { value: "" }, "All types"));
    for (const c of cats || []) sel.append(el("option", { value: c }, c));
    sel.value = (cats || []).includes(keep) ? keep : "";
  }

  function setTabs(box, attr, value) {
    for (const b of $$(`[${attr}]`, box)) b.setAttribute("aria-selected", String(b.getAttribute(attr) === value));
  }

  // A station picker: type 3+ letters to search every station with a market,
  // or focus it empty to pick one you docked at. The chosen station is shown
  // once, under it, with its price source and alignment when known.
  function makePicker(box, placeholder, onPick, hideId, onPlace) {
    const input = el("input", { class: "mk-pick-in", placeholder, maxlength: "60", autocomplete: "off" });
    const list = el("ul", { class: "mk-pick-list", hidden: true });
    const chosen = el("div", { class: "mk-pick-chosen" });
    let timer = 0, seq = 0;
    const pick = (r) => {
      list.hidden = true;
      input.value = "";
      input.blur();
      ctl.setChosen(r);
      onPick(r);
    };
    const placeLine = (p) => p.kind === "sector" ? `Sector, ${p.count} populated systems: markets in the nearest ${Math.min(30, p.count)}`
      : p.kind === "body" ? [`${p.star ? "Star" : "Planet"} in ${p.system}`, p.subtype, p.landable ? "landable" : null].filter(Boolean).join(", ") + ": markets in its system"
      : ["System", p.ly !== null && p.ly !== undefined ? `${p.ly} ly` : null].filter(Boolean).join(", ") + ": every market in it";
    const show = (rows, msg, places) => {
      clear(list);
      if (msg) list.append(el("li", { class: "mk-sub" }, msg));
      for (const p of places || []) {
        list.append(el("li", {}, el("button", { type: "button", class: "mk-pick-place",
          onmousedown: (e) => { e.preventDefault(); list.hidden = true; input.value = ""; input.blur(); onPlace(p); } },
          el("span", { class: "mk-fac" }, el("span", { class: "mk-kind" }, p.kind === "body" ? (p.star ? "Star" : "Planet") : p.kind === "sector" ? "Sector" : "System"), p.name),
          el("span", { class: "mk-sub" }, placeLine(p)))));
      }
      // The other side of a comparison is never offered: a station cannot be compared with itself.
      const hide = hideId ? String(hideId() || "") : "";
      for (const r of rows.filter((x) => !hide || String(x.market_id) !== hide)) {
        list.append(el("li", {}, el("button", { type: "button", onmousedown: (e) => { e.preventDefault(); pick(r); } },
          el("span", { class: "mk-fac" }, onPlace ? el("span", { class: "mk-kind" }, "Station") : null, r.station),
          el("span", { class: "mk-sub" }, [r.system, r.ly !== null && r.ly !== undefined ? `${r.ly} ly` : null,
            r.body ? `on ${r.body}` : r.surface ? "surface" : null, padText(r), r.faction].filter(Boolean).join(", ")),
          padWarn(r.pad_n))));
      }
      list.hidden = !rows.length && !msg && !(places || []).length;
    };
    const search = async () => {
      const q = input.value.trim();
      if (q.length < 3) {
        show(MK.docked.slice(0, 15), MK.docked.length ? "Stations you docked at, or type a name to search all"
          : onPlace ? "Type 3 letters of a station, system, planet or sector" : "Type 3 letters of a station's name");
        return;
      }
      const my = ++seq;
      show([], "Searching...");
      let j;
      try { j = await api("/api/market/stations?q=" + encodeURIComponent(q) + (onPlace ? "&places=1" : "")); } catch (e) { if (my === seq) show([], e.message); return; }
      if (my !== seq) return;
      const none = !(j.rows || []).length && !(j.places || []).length;
      show(j.rows || [], j.error || j.note || (none ? (onPlace ? "Nothing by that name has a market." : "No station by that name has a market.")
        : j.more ? "Nearest 25 stations shown; type more of the name." : ""), onPlace ? j.places : null);
    };
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(search, 300); });
    input.addEventListener("focus", search);
    input.addEventListener("blur", () => setTimeout(() => { list.hidden = true; }, 150));
    input.addEventListener("keydown", (e) => { if (e.key === "Escape") list.hidden = true; });
    clear(box).append(input, list, chosen);
    const ctl = {
      setChosen(r, detail) {
        clear(chosen);
        if (!r) return;
        const pn = (detail && detail.pad_n) || r.pad_n;
        const where = detail ? [detail.system, detail.body ? `on ${detail.body}` : null, detail.type, padText({ pad_n: pn })].filter(Boolean).join(", ")
          : [r.system, padText(r)].filter(Boolean).join(", ");
        const left = el("div", {}, el("div", { class: "mk-chosen-name" }, stationLink(r)), el("span", { class: "mk-sub" },
          detail ? `${where}. Prices from ${detail.source}, ${ageText(detail.age_days, detail.updated)}.` : where), padWarn(pn));
        chosen.append(left);
        if (detail) chosen.append(alignCell(detail.align));
        const sy = (detail && detail.system) || r.system;
        if (sy) chosen.append(el("div", { class: "mk-chosen-plot" }, plotBtn(sy)));
      },
    };
    return ctl;
  }

  // -------------------------------------------------------------- location ---
  async function loadMarket(refresh) {
    clearTimeout(MK.poll);
    let j;
    try { j = await api("/api/market/best" + (refresh ? "?refresh=1" : "")); }
    catch (e) { note("#mk-note", e.message, true); return; }
    MK.docked = (j.stations || []).map((s) => ({ ...s, ly: null }));
    if (j.ship) MK.ship = j.ship;
    const ly = $("#mk-ly");
    if (!ly.options.length) for (const r of j.radii || []) ly.append(el("option", { value: r }, `${r} ly`));
    ly.value = String(j.ly || 60);
    if (!MK.cmpReady) setupCompare(j);
    if (!MK.names.length) loadNames();
    if (j.state === "none" || !j.target) {
      $("#mk-lists").hidden = true;
      $("#mk-none").textContent = "No location chosen yet. Type a station's name above, or pick one you docked at.";
      return;
    }
    $("#mk-none").textContent = "";
    $("#mk-lists").hidden = false;
    if (!MK.target || MK.target.market_id !== j.target.market_id) {
      MK.target = j.target;
      MK.find.setChosen(j.target);
      loadLocation(j.target);
    }
    if (j.state === "working") {
      note("#mk-note", `Finding the nearest seller within ${j.ly} ly for each good: ${j.done || 0} of ${j.total || "?"}`);
      MK.poll = setTimeout(() => loadMarket(false), 2000);
      if (!MK.best) { renderLists(); return; }
    } else if (j.state === "error") {
      note("#mk-note", j.error || "Market lookup failed.", true);
      return;
    } else {
      note("#mk-note", "");
      MK.best = j.result;
    }
    renderLists();
  }

  // The chosen station's own market: what it sells, its alignment and where its prices come from.
  async function loadLocation(t) {
    MK.loc = null;
    let j;
    try {
      j = await api(`/api/market/station?id=${encodeURIComponent(t.market_id)}&system=${encodeURIComponent(t.system || "")}&station=${encodeURIComponent(t.station || "")}`);
    } catch (e) { note("#mk-note", e.message, true); return; }
    if (j.error) { note("#mk-note", j.error, true); return; }
    MK.loc = j;
    MK.find.setChosen(t, j);
    renderLists();
  }

  function renderLists() {
    const bring = MK.list === "bring";
    setTabs($("#mk-lists"), "data-list", MK.list);
    $("#mk-best").hidden = !bring;
    $("#mk-sells").hidden = bring;
    $("#mk-ly-wrap").hidden = !bring;
    $("#mk-n-bring").textContent = MK.best ? String(MK.best.rows.length) : "";
    $("#mk-n-buy").textContent = MK.loc ? String(MK.loc.sells.length) : "";
    const cats = new Set();
    for (const r of (MK.best ? MK.best.rows : [])) cats.add(r.category);
    for (const r of (MK.loc ? MK.loc.sells : [])) cats.add(r.category);
    fillCats($("#mk-cat"), [...cats].sort());
    const st = MK.target ? MK.target.station : "this station";
    if (bring) {
      $("#mk-explain").textContent = MK.best
        ? `Goods ${st} buys, with the nearest market within ${MK.best.searched_ly} ly that sells each one and fits your ${MK.best.ship.model || "ship"} (pad ${MK.best.ship.pad_text}; fleet carriers left out). Profit is per ton; a hold is your full cargo space. Sellers' prices come from players' uploads, so check the age on each.`
          + (MK.best.skipped ? ` ${MK.best.skipped} goods it buys have no seller in range: try a wider range.` : "")
        : "";
      renderBest();
    } else {
      $("#mk-explain").textContent = MK.loc ? `Goods ${st} sells, with its price and stock. Click a station name anywhere to see its full rates.` : "";
      renderSells();
    }
  }

  // Builds chosen in the market filters: only goods those builds still need show. Saved between visits.
  const BSEL = new Set((() => { try { return JSON.parse(localStorage.getItem("mk-builds") || "[]"); } catch (e) { return []; } })().map(String));
  let MK_BUILDS = [];
  const forBuilds = (r) => !BSEL.size || (r.build || []).some((x) => BSEL.has(String(x.mid)));
  function setMkBuilds(list) {
    MK_BUILDS = (list || []).filter((b) => !b.complete && !b.failed && b.left > 0);
    const live = new Set(MK_BUILDS.map((b) => String(b.market_id)));
    for (const id of [...BSEL]) if (!live.has(id)) BSEL.delete(id);
    localStorage.setItem("mk-builds", JSON.stringify([...BSEL]));
    for (const box of document.querySelectorAll(".mk-builds")) {
      clear(box);
      box.hidden = !MK_BUILDS.length;
      if (!MK_BUILDS.length) continue;
      box.append(el("span", { class: "mk-builds-k" }, "Build needs"));
      for (const b of MK_BUILDS) {
        const id = String(b.market_id);
        const name = String(b.station || "").replace(/^(Colonisation ship|Orbital Construction Site|Planetary Construction Site):\s*/, "");
        box.append(el("button", { class: "btn small ghost mk-bchip", type: "button", "aria-pressed": String(BSEL.has(id)),
          title: `${b.owner ? b.owner + "'s " : ""}${b.station}, ${b.system || ""}${b.read_by ? ", last read by " + b.read_by : ""}: ${fmt(b.left)} t still needed. Show only goods it needs.`,
          onclick: () => { BSEL.has(id) ? BSEL.delete(id) : BSEL.add(id); setMkBuilds(MK_BUILDS); renderLists(); if (MK.cmp) renderCompare(); } },
          name, (b.owner || b.read_by) ? el("span", { class: "mk-bchip-by" }, (b.owner || b.read_by).split(" ")[0]) : null));
      }
    }
  }
  async function loadMkBuilds() { try { setMkBuilds((await api("/api/builds")).builds); } catch (e) { /* the filter just stays hidden */ } }

  function keep(r, f, cat, mis) {
    return (!cat || r.category === cat) && (!mis || r.mission) && forBuilds(r)
      && (!f || r.name.toLowerCase().includes(f) || r.category.toLowerCase().includes(f)
        || (r.sources || []).some((s) => s.station.toLowerCase().includes(f) || s.system.toLowerCase().includes(f)));
  }

  function renderBest() {
    const tb = clear($("#mk-best tbody"));
    const res = MK.best;
    if (!res) { tb.append(el("tr", {}, el("td", { colspan: "8", class: "empty" }, "Working out the best goods to bring..."))); return; }
    const f = ($("#mk-filter").value || "").toLowerCase();
    const cat = $("#mk-cat").value, mis = $("#mk-mis").checked, asc = $("#mk-sort").value === "asc";
    const rows = res.rows.filter((r) => keep(r, f, cat, mis)).sort((x, y) => asc ? x.profit - y.profit : y.profit - x.profit);
    if (!rows.length) tb.append(el("tr", {}, el("td", { colspan: "8", class: "empty" }, "No goods match.")));
    for (const r of rows) {
      const n = r.nearest;
      const open = !!MK.open[r.key];
      tb.append(el("tr", { class: (r.profit > 0 ? "" : "mk-loss") + (r.mission ? " mk-has-mission" : "") },
        el("td", {}, goodCell(r)),
        el("td", { class: "num" }, cr(r.sell), el("span", { class: "mk-sub" }, `wants ${cr(r.demand)}`)),
        el("td", { class: "num mk-profit" + (r.profit > 0 ? "" : " neg") }, signed(r.profit),
          r.hold_profit ? el("span", { class: "mk-sub" }, `${cr(r.hold_profit)} a hold`) : null),
        el("td", {}, placeCell(n)),
        el("td", { class: "num" }, cr(n.price), el("span", { class: "mk-sub" }, ageText(n.age_days, n.updated))),
        el("td", { class: "num" }, cr(n.stock)),
        el("td", {}, alignCell(n.align)),
        el("td", {}, r.sources.length > 1 ? el("button", { class: "btn ghost small mk-more", type: "button",
          title: open ? "Hide the other sellers" : `${r.sources.length - 1} more sellers in range`, "aria-expanded": String(open),
          onclick: () => { MK.open[r.key] = !open; renderBest(); } }, open ? "Less" : `+${r.sources.length - 1}`) : null)));
      if (open) {
        for (const s of r.sources.slice(1)) {
          const p = r.sell - s.price;
          tb.append(el("tr", { class: "mk-alt" },
            el("td", {}, ""), el("td", {}, ""),
            el("td", { class: "num mk-profit" + (p > 0 ? "" : " neg") }, signed(p)),
            el("td", {}, placeCell(s)),
            el("td", { class: "num" }, cr(s.price), el("span", { class: "mk-sub" }, ageText(s.age_days, s.updated))),
            el("td", { class: "num" }, cr(s.stock)),
            el("td", {}, alignCell(s.align)), el("td", {}, "")));
        }
      }
    }
  }

  function renderSells() {
    const tb = clear($("#mk-sells tbody"));
    if (!MK.loc) { tb.append(el("tr", {}, el("td", { colspan: "4", class: "empty" }, "Loading..."))); return; }
    const f = ($("#mk-filter").value || "").toLowerCase();
    const cat = $("#mk-cat").value, mis = $("#mk-mis").checked, asc = $("#mk-sort").value === "asc";
    const rows = MK.loc.sells.filter((r) => keep(r, f, cat, mis)).sort((x, y) => asc ? x.buy - y.buy : y.buy - x.buy);
    if (!rows.length) tb.append(el("tr", {}, el("td", { colspan: "4", class: "empty" }, "No goods match.")));
    for (const r of rows) {
      tb.append(el("tr", { class: r.mission ? "mk-has-mission" : "" },
        el("td", {}, el("div", { class: "mk-good" }, r.name, missionTag(r.mission), buildTag(r.build))),
        el("td", {}, el("span", { class: "mk-sub" }, r.category)),
        el("td", { class: "num" }, cr(r.buy)), el("td", { class: "num" }, cr(r.stock))));
    }
  }

  async function setLocation(r) {
    showMk("location");
    try { await api("/api/market/sell_at", { market_id: Number(r.market_id), station: r.station, system: r.system, pad_n: r.pad_n || null }); }
    catch (err) { note("#mk-note", err.message, true); return; }
    MK.best = null; MK.loc = null; MK.open = {}; MK.target = null;
    loadMarket(false);
  }

  // -------------------------------------------------------- find a commodity ---
  async function loadNames() {
    try { const r = await api("/api/market/commodities"); MK.names = r.rows || []; $("#mk-carriers").checked = !!r.carriers; } catch (e) { return; }
    const dl = clear($("#mk-names"));
    for (const c of MK.names) dl.append(el("option", { value: c.name }));
    renderBrowse();
  }

  // Under the search box: every commodity by type, each type folding open, and a star on each
  // commodity. Starred ones gather in Favorites at the top. Kept in this browser.
  const GOODS_KEY = "edt-fav-goods";
  let favGoods = [];
  try { favGoods = JSON.parse(localStorage.getItem(GOODS_KEY) || "[]").filter((k) => typeof k === "string"); } catch (e) { /* ignore */ }
  let browseCur = "★";   // the open type ("" for none); Favorites open at first
  function goodStar(c) {
    const on = favGoods.includes(c.key);
    return el("button", { class: "star" + (on ? " on" : ""), type: "button", "aria-pressed": on ? "true" : "false",
      title: (on ? "Remove " : "Add ") + c.name + (on ? " from" : " to") + " favorites", "aria-label": (on ? "Remove " : "Add ") + c.name + (on ? " from" : " to") + " favorites",
      onclick: (e) => { e.stopPropagation(); toggleGood(c.key); } }, on ? "★" : "☆");
  }
  function toggleGood(key) {
    const i = favGoods.indexOf(key);
    if (i >= 0) favGoods.splice(i, 1); else favGoods.push(key);
    try { localStorage.setItem(GOODS_KEY, JSON.stringify(favGoods)); } catch (e) { /* ignore */ }
    renderBrowse();
    const h = $("#mk-found .mk-found-h .star");
    if (h && h.dataset.key) h.replaceWith(foundStar(h.dataset.key));
  }
  function foundStar(key) {
    const c = MK.names.find((x) => x.key === key);
    if (!c) return null;
    const s = goodStar(c);
    s.dataset.key = key;
    return s;
  }
  function renderBrowse() {
    const box = $("#mk-browse");
    if (!box || !MK.names.length) return;
    const pick = (c) => { $("#mk-q").value = c.name; searchCommodity(c.name, c); };
    const item = (c) => el("li", {}, goodStar(c), el("button", { class: "mk-good", type: "button", onclick: () => pick(c) }, c.name));
    const favs = MK.names.filter((c) => favGoods.includes(c.key));
    const types = {};
    const rares = MK.names.filter((c) => c.rare);
    const mats = {};
    for (const c of MK.names) {
      if (c.material) (mats[c.category] = mats[c.category] || []).push(c);
      else if (!c.rare) (types[c.category || "Other"] = types[c.category || "Other"] || []).push(c);
    }
    const groups = [];
    if (favs.length) groups.push({ id: "\u2605", title: "Favorites", rows: favs });
    if (rares.length) groups.push({ id: "\u2726rare", title: "Rare goods", rows: rares });
    for (const t of Object.keys(types).sort()) groups.push({ id: t, title: t, rows: types[t] });
    // Engineering materials last: not sold at markets, the search shows material traders for them.
    for (const t of ["Raw materials", "Manufactured materials", "Encoded materials"]) {
      if (mats[t]) groups.push({ id: "\u2699" + t, title: t, rows: mats[t] });
    }
    if (browseCur && !groups.some((g) => g.id === browseCur)) browseCur = "";
    // Types in a row, left to right; the open one's commodities below, also left to right.
    const row = el("div", { class: "mk-types" }, groups.map((g) => el("button", {
      class: "mk-type-btn" + (g.id === browseCur ? " on" : ""), type: "button",
      "aria-expanded": g.id === browseCur ? "true" : "false", "aria-controls": "mk-type-list",
      onclick: () => { browseCur = browseCur === g.id ? "" : g.id; renderBrowse(); },
    }, g.title, el("span", { class: "mk-sub" }, String(g.rows.length)))));
    clear(box).append(row);
    const open = groups.find((g) => g.id === browseCur);
    if (open) box.append(el("ul", { class: "mk-type-list", id: "mk-type-list", "aria-label": open.title }, open.rows.map(item)));
    if (!favs.length) box.append(el("p", { class: "note" }, "Star a commodity to keep it in Favorites, first in the row."));
  }

  $("#mk-carriers").addEventListener("change", async (ev) => {
    try { await api("/api/market/carriers", { on: ev.target.checked }); }
    catch (e) { ev.target.checked = !ev.target.checked; note("#mk-note", e.message, true); return; }
    if (MK.lastSearch) searchCommodity(MK.lastSearch, MK.lastPick);
  });
  async function searchCommodity(text, picked) {
    const t = (text || "").trim().toLowerCase();
    if (!t) return;
    const hit = picked || MK.names.find((c) => c.name.toLowerCase() === t)
      || MK.names.find((c) => c.name.toLowerCase().startsWith(t))
      || MK.names.find((c) => c.name.toLowerCase().includes(t));
    if (hit && hit.material) { MK.lastSearch = text; MK.lastPick = hit; return searchMaterial(hit); }
    MK.lastPick = null;
    const key = hit ? hit.key : t.replace(/[^a-z0-9]/g, "");
    const box = clear($("#mk-found"));
    box.append(el("p", { class: "note" }, `Looking up ${hit ? hit.name : text}...`));
    let j;
    try { j = await api("/api/market/commodity?key=" + encodeURIComponent(key)); }
    catch (e) { clear(box).append(el("p", { class: "note err" }, e.message)); return; }
    if (j.error) { clear(box).append(el("p", { class: "note err" }, j.error)); return; }
    clear(box);
    MK.lastSearch = text;
    commodityView(box, j, hit);
  }
  // One commodity's markets, as the Market tab shows them: where to buy, nearest first, and where to sell.
  function commodityView(box, j, hit) {
    const jk = (MK.names.find((c) => c.name.toLowerCase() === String(j.name || "").toLowerCase()) || hit || {}).key;
    box.append(el("h3", { class: "mk-found-h" }, jk ? foundStar(jk) : null, j.name, missionTag(j.mission), buildTag(j.build),
      el("span", { class: "mk-sub" }, `${j.rare ? "Rare good, " + j.category.toLowerCase() : j.category}. Within ${j.ly} ly of ${j.origin} (change the range in Location)${j.carriers ? ", fleet carriers included" : ""}.`)));
    if (j.at_target) {
      box.append(el("p", { class: "plans-status" },
        `${j.at_target.station}: ` + (j.at_target.sell ? `buys at ${cr(j.at_target.sell)} (wants ${cr(j.at_target.demand)})` : "does not buy it")
        + (j.at_target.stock ? `, sells at ${cr(j.at_target.buy)} (${cr(j.at_target.stock)} in stock)` : "") + "."));
    }
    // Nothing in the chosen range: the server searched further out, and says how far.
    const wider = (far, verb) => (far && far > j.ly
      ? el("p", { class: "note" }, `No station within ${j.ly} ly ${verb} it, so this searched out to ${far} ly.`) : null);
    const table = (rows, qtyKey, qtyHead) => {
      if (!rows.length) return el("p", { class: "empty" }, "None in range that fits your ship.");
      return el("table", { class: "grid mk-grid" },
        el("thead", {}, el("tr", {}, el("th", {}, "Station"), el("th", { class: "num" }, "Price"), el("th", { class: "num" }, qtyHead),
          el("th", {}, "Alignment"))),
        el("tbody", {}, rows.map((r) => el("tr", {},
          el("td", {}, placeCell(r), r.carrier ? el("span", { class: "mk-sub" }, "Fleet carrier: it can jump away") : null),
          el("td", { class: "num" }, cr(r.price), el("span", { class: "mk-sub" }, ageText(r.age_days, r.updated))),
          el("td", { class: "num" }, cr(r[qtyKey])),
          el("td", {}, alignCell(r.align))))));
    };
    box.append(...[   // a range note only when the search had to go further out (null otherwise, which append would print)
      el("h3", {}, "Where to buy it, nearest first"), wider(j.buy_ly, "sells"), table(j.buy_from, "stock", "Stock"),
      el("h3", {}, "Where to sell it, best price first"), wider(j.sell_ly, "buys"), table(j.sell_to, "demand", "Demand")].filter(Boolean));
  }

  // An engineering material: no market sells it, so show what it is, how many you hold, how to get it,
  // and the nearest material traders that take its type.
  async function searchMaterial(m) {
    const box = clear($("#mk-found"));
    box.append(el("p", { class: "note" }, `Looking up ${m.name}...`));
    let j;
    try { j = await api("/api/market/material?key=" + encodeURIComponent(m.key)); }
    catch (e) { clear(box).append(el("p", { class: "note err" }, e.message)); return; }
    clear(box);
    if (!j.name) { box.append(el("p", { class: "note err" }, j.error || "Not found.")); return; }
    const what = `${j.kind} material, grade ${j.grade}` + (j.group ? `, ${j.group}` : "") + ".";
    box.append(el("h3", { class: "mk-found-h" }, foundStar(j.key), j.name, el("span", { class: "mk-sub" }, what)));
    if (j.have !== null && j.have !== undefined) {
      box.append(el("p", { class: "plans-status" }, `You hold ${j.have}` + (j.cap ? ` of ${j.cap}.` : ".")));
    }
    box.append(el("p", {}, j.how));
    if (!j.tradeable) return;
    box.append(el("p", { class: "mk-sub" },
      `Engineering materials are not sold at markets. A ${j.kind.toLowerCase()} material trader (at ${j.trader_economy} stations) swaps `
      + `${j.kind.toLowerCase()} materials you hold for this one: 6 of a grade buy 1 of the next grade up, 1 buys 3 of the `
      + "grade below, and swapping from another group costs 6 times as much."));
    box.append(el("h3", {}, `${j.kind} material traders, nearest first` + (j.origin ? ` from ${j.origin}` : "")));
    if (j.error) { box.append(el("p", { class: "note err" }, j.error)); return; }
    if (!j.traders.length) { box.append(el("p", { class: "empty" }, `No ${j.kind.toLowerCase()} material trader that fits your ship among the 20 nearest traders.`)); return; }
    box.append(el("table", { class: "grid mk-grid" },
      el("thead", {}, el("tr", {}, el("th", {}, "Station"), el("th", {}, "Economy"))),
      el("tbody", {}, j.traders.map((r) => el("tr", {}, el("td", {}, placeCell(r)), el("td", {}, r.economy))))));
  }

  // ---------------------------------------------------------- station panel ---
  // Opens over any page. Without a market id (missions name only the station) the advisor looks it up by name.
  let stationSeq = 0;
  async function openStation(id, system, station) {
    const d = $("#mk-station"), my = ++stationSeq;
    d.hidden = false;
    clear(d).append(el("p", { class: "note" }, `Loading ${station}...`));
    let j;
    try {
      j = await api(`/api/market/station?id=${encodeURIComponent(id || "")}&system=${encodeURIComponent(system || "")}&station=${encodeURIComponent(station || "")}`);
    } catch (e) { j = { ...(e.answer || {}), error: e.message }; }     // no prices: the rest of what is known still shows
    if (my !== stationSeq) return;                // another station was chosen meanwhile
    clear(d).scrollTop = 0;
    const facts = [
      [j.type, j.body ? `on ${j.body}` : null, padText(j), j.ls !== null && j.ls !== undefined ? `${fmtNum(Math.round(j.ls))} ls from the star` : null].filter(Boolean).join(", "),
      j.economy ? `Economy: ${[j.economy, j.economy2 && j.economy2 !== j.economy ? j.economy2 : null].filter(Boolean).join(" and ")}` : "",
      j.services && j.services.length ? `Services: ${j.services.join(", ")}` : ""].filter(Boolean).map((t) => el("p", { class: "mk-sub" }, t));
    const closeBtn = el("button", { class: "btn ghost small", type: "button", onclick: () => { d.hidden = true; } }, "Close");
    if (j.error) {
      d.append(el("div", { class: "mk-dhead" }, el("div", {}, el("h2", {}, station || "Station"), el("p", { class: "mk-sub" }, system || "")), closeBtn),
        ...(j.align && j.align.faction ? [alignCell(j.align)] : []), ...facts, ...(padWarn(j.pad_n) ? [padWarn(j.pad_n)] : []),
        el("p", { class: "note err" }, j.error));
      return;
    }
    const a = j.align || {};
    const filter = el("input", { class: "mk-filter", placeholder: "Filter goods", maxlength: "40" });
    const body = el("div", { class: "mk-rates" });
    const draw = () => {
      const f = (filter.value || "").toLowerCase();
      const ok = (i) => !f || i.name.toLowerCase().includes(f) || i.category.toLowerCase().includes(f);
      const tbl = (rows, sells) => el("table", { class: "grid mk-grid" },
        el("thead", {}, el("tr", {}, el("th", {}, "Commodity"), el("th", {}, "Type"),
          el("th", { class: "num" }, sells ? "Price" : "It pays"), el("th", { class: "num" }, sells ? "Stock" : "Demand"))),
        el("tbody", {}, rows.filter(ok).map((i) => el("tr", {},
          el("td", {}, i.name, missionTag(i.mission), buildTag(i.build)), el("td", {}, el("span", { class: "mk-sub" }, i.category)),
          el("td", { class: "num" }, cr(sells ? i.buy : i.sell)), el("td", { class: "num" }, cr(sells ? i.stock : i.demand))))));
      clear(body).append(
        el("h3", {}, `It sells (${j.sells.length})`), tbl(j.sells, true),
        el("h3", {}, `It buys (${j.buys.length})`), tbl(j.buys, false));
    };
    filter.addEventListener("input", draw);
    const side = { market_id: j.market_id, station: j.station, system: j.system, pad_n: j.pad_n };
    const toMarkets = () => { if (!$("#v-market").classList.contains("on")) show("market"); };
    const compareAs = async (s) => { d.hidden = true; if (!MK.cmpReady) await loadMarket(false); if (MK.cmpReady) setSide(s, side); toMarkets(); };
    // DOM append() prints null as the word "null", so leave the line out instead.
    d.append(
      el("div", { class: "mk-dhead" }, el("div", {}, el("h2", {}, j.station), el("p", { class: "mk-sub" }, j.system)), plotBtn(j.system), closeBtn),
      alignCell(a),
      ...facts,
      ...(padWarn(j.pad_n) ? [padWarn(j.pad_n)] : []),
      ...(a.stance_text ? [el("p", { class: "mk-sub" }, a.stance_text)] : []),
      el("p", { class: "plans-status" }, `Prices from ${j.source}, ${j.updated} UTC` + (j.age_days !== null ? ` (${ageText(j.age_days)})` : "") + "."),
      el("div", { class: "inline" },
        el("button", { class: "btn small", type: "button", onclick: async () => { d.hidden = true; await setLocation(side); toMarkets(); } }, "View as location"),
        el("button", { class: "btn ghost small", type: "button", onclick: () => compareAs("a") }, "Compare as A"),
        el("button", { class: "btn ghost small", type: "button", onclick: () => compareAs("b") }, "Compare as B")),
      filter, body);
    draw();
  }

  // --------------------------------------------------------------- compare ---
  function setupCompare(j) {
    MK.cmpReady = true;
    MK.pa = makePicker($("#cmp-a"), "Station A: type a name, or pick one you docked at", (r) => setSide("a", r), () => MK.b && MK.b.market_id);
    MK.pb = makePicker($("#cmp-b"), "Station B: type a name, or pick one you docked at", (r) => setSide("b", r), () => MK.a && MK.a.market_id);
    const saved = j.compare || {};
    if (saved.a && saved.a.market_id) { MK.a = saved.a; MK.pa.setChosen(saved.a); }
    if (saved.b && saved.b.market_id) { MK.b = saved.b; MK.pb.setChosen(saved.b); }
    else if (j.target) { MK.b = { market_id: j.target.market_id, station: j.target.station, system: j.target.system }; MK.pb.setChosen(MK.b); }
    if (MK.a && MK.b) loadCompare();
    else note("#cmp-note", "Pick station A to compare it with " + (MK.b ? MK.b.station : "another station") + ".");
  }

  function setSide(side, r) {
    const other = MK[side === "a" ? "b" : "a"];
    if (other && String(other.market_id) === String(r.market_id)) {
      showMk("compare");
      (side === "a" ? MK.pa : MK.pb).setChosen(MK[side]);
      note("#cmp-note", `${r.station} is already station ${side === "a" ? "B" : "A"}. Pick a different station to compare it with.`, true);
      return;
    }
    MK[side] = { market_id: r.market_id, station: r.station, system: r.system };
    (side === "a" ? MK.pa : MK.pb).setChosen(MK[side]);
    showMk("compare");
    if (MK.a && MK.b) loadCompare();
  }

  async function loadCompare() {
    if (MK.a.market_id === MK.b.market_id) { note("#cmp-note", "A and B are the same station.", true); return; }
    note("#cmp-note", `Loading ${MK.a.station} and ${MK.b.station}...`);
    let j;
    try { j = await api("/api/market/compare", { a: MK.a, b: MK.b }); }
    catch (e) { note("#cmp-note", e.message, true); return; }
    if (j.error) { note("#cmp-note", j.error, true); MK.cmp = null; clear($("#cmp-out")); return; }
    note("#cmp-note", "");
    MK.cmp = j;
    MK.pa.setChosen(MK.a, j.a);
    MK.pb.setChosen(MK.b, j.b);
    fillCats($("#cmp-cat"), j.categories);
    renderCompare();
  }

  function renderCompare() {
    const j = MK.cmp;
    const out = clear($("#cmp-out"));
    if (!j) return;
    const dir = $("#cmp-dir").value;
    const [from, to] = dir === "ab" ? [j.a, j.b] : [j.b, j.a];
    const [fb, fs, tb_, ts] = dir === "ab" ? ["a_buy", "a_stock", "b_sell", "b_demand"] : ["b_buy", "b_stock", "a_sell", "a_demand"];
    const cat = $("#cmp-cat").value, mis = $("#cmp-mis").checked, all = $("#cmp-all").checked;
    const f = ($("#cmp-filter").value || "").toLowerCase();
    const asc = $("#cmp-sort").value === "asc";
    const val = (r) => r[dir] === null || r[dir] === undefined ? (asc ? Infinity : -Infinity) : r[dir];
    const rows = j.rows.filter((r) => (all || r[dir] !== null) && (!cat || r.category === cat) && (!mis || r.mission) && forBuilds(r)
      && (!f || r.name.toLowerCase().includes(f) || r.category.toLowerCase().includes(f)))
      .sort((x, y) => asc ? val(x) - val(y) : val(y) - val(x));
    out.append(el("p", { class: "mk-explain" }, (j.ly !== null ? `${j.ly} ly apart. ` : "") +
      `Buying at ${from.station} and selling at ${to.station}: ${j.rows.filter((r) => r[dir] > 0).length} goods make a profit.`));
    const tb = el("tbody", {});
    if (!rows.length) tb.append(el("tr", {}, el("td", { colspan: "4", class: "empty" }, "No goods match.")));
    for (const r of rows) {
      const p = r[dir];
      tb.append(el("tr", { class: (p !== null && p <= 0 ? "mk-loss" : "") + (r.mission ? " mk-has-mission" : "") },
        el("td", {}, goodCell(r)),
        el("td", { class: "num" }, r[fb] ? cr(r[fb]) : el("span", { class: "mk-sub" }, "not sold"), r[fb] ? el("span", { class: "mk-sub" }, `${cr(r[fs])} in stock`) : null),
        el("td", { class: "num" }, r[tb_] ? cr(r[tb_]) : el("span", { class: "mk-sub" }, "not bought"), r[tb_] ? el("span", { class: "mk-sub" }, `wants ${cr(r[ts])}`) : null),
        el("td", { class: "num mk-profit" + (p !== null && p <= 0 ? " neg" : "") }, p === null ? "" : signed(p))));
    }
    out.append(el("table", { class: "grid mk-grid" },
      el("thead", {}, el("tr", {}, el("th", {}, "Commodity"),
        el("th", { class: "num" }, `Buy at ${from.station}`), el("th", { class: "num" }, `Sell at ${to.station}`),
        el("th", { class: "num" }, "Profit / t"))),
      tb));
  }

  // ---------------------------------------------- system, planet, sector ---
  // Every market in a system (a planet search opens its system with that
  // planet's markets first; a sector opens every populated system in it),
  // split into stations in space and on the surface.
  async function openPlace(p) {
    showMk("location");
    MK.place = p;
    const box = $("#mk-system");
    box.hidden = false;
    clear(box).append(el("p", { class: "note" }, `Looking up the markets in ${p.name}...`));
    const q = p.kind === "sector" ? `sector=${encodeURIComponent(p.name)}`
      : `system=${encodeURIComponent(p.system)}` + (p.kind === "body" ? `&body=${encodeURIComponent(p.name)}` : "");
    let j;
    try { j = await api("/api/market/system?" + q); } catch (e) { clear(box).append(el("p", { class: "note err" }, e.message)); return; }
    if (MK.place !== p) return;
    if (j.ship) MK.ship = j.ship;
    MK.sys = j;
    renderPlace();
  }

  function renderPlace() {
    const j = MK.sys, p = MK.place, box = clear($("#mk-system"));
    if (!j || !p) { box.hidden = true; return; }
    const closeBtn = el("button", { class: "btn ghost small", type: "button", onclick: () => { MK.place = null; MK.sys = null; box.hidden = true; } }, "Close");
    const kind = p.kind === "sector" ? "Sector" : p.kind === "body" ? `${p.star ? "Star" : "Planet"} in ${p.system}` : "System";
    box.append(el("div", { class: "mk-dhead" }, el("div", {}, el("h3", { class: "mk-sys-h" }, p.name), el("span", { class: "mk-sub" }, kind)),
      p.kind === "sector" ? null : plotBtn(p.kind === "body" ? p.system : p.name), closeBtn));
    if (j.error) { box.append(el("p", { class: "note err" }, j.error)); return; }
    const all = j.rows || [];
    const fit = (r) => !r.pad_n || !MK.ship || !MK.ship.known || r.pad_n >= MK.ship.pad;
    const fits = MK.ship && MK.ship.known ? all.filter(fit).length : null;
    const rows = MK.sysFit ? all.filter(fit) : all;
    const rowsN = all.length;
    box.append(el("p", { class: "mk-explain" },
      (j.kind === "sector" ? (j.more ? `The nearest ${j.systems} of its ${j.total} populated systems read. ` : `All ${j.systems} populated systems read. `) : "")
      + `${rowsN} markets: ${j.space} in space, ${j.surface} on the surface.`
      + (fits !== null && fits < rowsN ? ` ${rowsN - fits} ${rowsN - fits === 1 ? "has a pad" : "have pads"} too small for your ${MK.ship.model}.` : "")
      + (j.kind === "body" && j.on_body ? ` ${j.on_body} ${j.on_body === 1 ? "is" : "are"} on ${p.name}, marked green on the left.` : "")
      + " Fleet carriers are left out. Pick one to view its market as your location."));
    if (fits !== null && fits < rowsN) {
      const cb = el("input", { type: "checkbox" });
      cb.checked = !!MK.sysFit;
      cb.addEventListener("change", () => { MK.sysFit = cb.checked; renderPlace(); });
      box.append(el("label", { class: "mk-check mk-fitonly" }, cb, ` Only pads that fit my ${MK.ship.model}`));
    }
    if (j.note) box.append(el("p", { class: "note" }, j.note));
    const sector = j.kind === "sector";
    const table = (list) => el("table", { class: "grid mk-grid" },
      el("thead", {}, el("tr", {}, el("th", {}, "Station"), sector ? el("th", {}, "System") : null, el("th", {}, "Type"),
        el("th", {}, "Where"), el("th", {}, "Pad"), el("th", { class: "num" }, "From star"), el("th", {}, "Faction"), el("th", {}, ""))),
      el("tbody", {}, list.map((r) => el("tr", { class: (r.on_body ? "mk-on-body" : "") + (padWarn(r.pad_n) ? " mk-nofit" : "") },
        el("td", {}, stationLink(r)),
        sector ? el("td", {}, r.system, r.ly !== null && r.ly !== undefined ? el("span", { class: "mk-sub" }, `${r.ly} ly from you`) : null) : null,
        el("td", {}, r.type),
        el("td", {}, r.body ? `on ${r.body}` : r.surface ? "surface" : "in space"),
        el("td", {}, padText(r) || "Pad: not known", padWarn(r.pad_n)),
        el("td", { class: "num" }, `${fmtNum(r.ls)} ls`),
        el("td", {}, r.faction || el("span", { class: "mk-sub" }, "not known")),
        el("td", { class: "mk-acts" }, el("button", { class: "btn small", type: "button", onclick: () => setLocation(r) }, "View market"), plotBtn(r.system))))));
    const space = rows.filter((r) => !r.surface), surf = rows.filter((r) => r.surface);
    if (space.length) box.append(el("h3", {}, `In space (${space.length})`), table(space));
    if (surf.length) box.append(el("h3", {}, `On the surface (${surf.length})`), table(surf));
  }

  // ------------------------------------------------------------- sub tabs ---
  function showMk(which) {
    setTabs($(".mk-subtabs"), "data-mk", which);
    $("#mk-pane-location").hidden = which !== "location";
    $("#mk-compare").hidden = which !== "compare";
    $("#mk-pane-commodity").hidden = which !== "commodity";
    try { sessionStorage.setItem("mk-view", which); } catch (e) { /* storage off */ }
  }
  for (const b of $$(".mk-subtabs [data-mk]")) b.addEventListener("click", () => showMk(b.dataset.mk));
  try { const v = sessionStorage.getItem("mk-view"); if (v === "compare" || v === "commodity") showMk(v); } catch (e) { /* storage off */ }
  for (const b of $$("#mk-lists [data-list]")) b.addEventListener("click", () => { MK.list = b.dataset.list; renderLists(); });

  loaders.market = () => loadMarket(false);
  MK.find = makePicker($("#mk-find"), "Type a station, system, planet or sector, or pick one you docked at",
    (r) => setLocation(r), null, openPlace);
  $("#mk-refresh").addEventListener("click", () => { MK.best = null; MK.target = null; loadMarket(true); loadMkBuilds(); });
  loadMkBuilds();
  for (const id of ["#mk-filter", "#mk-cat", "#mk-sort", "#mk-mis"]) $(id).addEventListener(id === "#mk-filter" ? "input" : "change", renderLists);
  for (const id of ["#cmp-filter", "#cmp-cat", "#cmp-sort", "#cmp-mis", "#cmp-all", "#cmp-dir"]) $(id).addEventListener(id === "#cmp-filter" ? "input" : "change", renderCompare);
  $("#cmp-swap").addEventListener("click", () => {
    [MK.a, MK.b] = [MK.b, MK.a];
    MK.pa.setChosen(MK.a); MK.pb.setChosen(MK.b);
    if (MK.a && MK.b) loadCompare();
  });
  $("#mk-search").addEventListener("submit", (e) => { e.preventDefault(); searchCommodity($("#mk-q").value); });
  $("#mk-ly").addEventListener("change", async (e) => {
    try { await api("/api/market/radius", { ly: Number(e.target.value) }); } catch (err) { note("#mk-note", err.message, true); return; }
    MK.best = null; MK.open = {}; loadMarket(false);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#mk-station").hidden = true; });

  // ------------------------------------------------------------- trips ---
  // Stand-alone plan Step 3: Spansh routes and safe routes, followed stop by stop (ed_territory_trip).
  const TP_WORD = { low: "low", moderate: "moderate", high: "high", extreme: "extreme" };
  let tpTimer = 0, tpDefaults = false, tpNow = null;
  function tpFields() {
    const f = $("#tp-form"), kind = f.elements.kind.value;
    f.querySelectorAll("label[data-k]").forEach((l) => { l.hidden = !l.dataset.k.split(" ").includes(kind); });
    f.elements.to.placeholder = kind === "riches" || kind === "exobiology" ? "optional" : "";
  }
  async function tripAct(body, quiet) {
    try {
      const r = await api("/api/trip", body);
      if (!quiet) toast(r.text || (r.job && r.job.note) || "Done.", r.ok === false);
      loadTrip();
      return r;
    } catch (e) { toast(e.message, true); return null; }
  }
  async function loadTrip() {
    let r;
    try { r = await api("/api/trip"); } catch (e) { note("#tp-job", e.message, true); return; }
    const f = $("#tp-form");
    if (!tpDefaults && r.defaults && !r.loading) {
      tpDefaults = true;
      if (!f.elements.from.value) f.elements.from.value = r.defaults.from || "";
      if (!f.elements.range.value && r.defaults.range) f.elements.range.value = r.defaults.range;
    }
    const j = r.job;
    note("#tp-job", j ? j.note : "", j && j.state === "error");
    f.querySelector("button[type=submit]").disabled = !!(j && j.state === "running");
    clearTimeout(tpTimer);
    if (r.loading || (j && j.state === "running")) tpTimer = setTimeout(loadTrip, 2000);
    const t = tpNow = r.trip;
    $("#tp-trip").hidden = !t;
    const now = clear($("#tr-now")), going = t && t.stops[t.next];
    now.hidden = !going;
    if (going) now.append(`${t.label}: next stop ${going.name}, ${t.next + 1} of ${t.stops.length}. `, el("button", { class: "btn small ghost", type: "button", onclick: () => trView("plan") }, "Open the trip"));
    if (!t) return;
    $("#tp-title").textContent = t.label;
    $("#tp-summary").textContent = t.summary;
    $("#tp-follow").checked = !!t.follow;
    const nx = t.stops[t.next];
    $("#tp-next").disabled = !nx || !nx.plot;
    $("#tp-next").textContent = nx ? `Plot next: ${nx.name}` : "Finished";
    const rows = clear($("#tp-rows"));
    t.stops.forEach((s, k) => {
      const what = el("td", {}, s.note || "");
      if (s.bodies && s.bodies.length) {
        what.append(el("span", { class: "tp-sub" }, s.bodies.slice(0, 6).map((b) => `${b.name} (${b.what}, ${b.ls.toLocaleString()} ls)`).join("; ")));
      }
      if (s.why && s.why.length && (s.threat || 0) >= 10) what.append(el("span", { class: "tp-sub" }, s.why.join("; ")));
      rows.append(el("tr", { class: k < t.next ? "done" : k === t.next ? "next" : "" },
        el("td", { class: "num" }, k + 1), el("td", {}, s.name),
        el("td", { class: "num" }, s.jumps === null || s.jumps === undefined ? "" : s.jumps),
        el("td", { class: "tp-lvl-" + (s.level || "low") }, s.level ? `${TP_WORD[s.level] || s.level} ${s.threat || 0}` : ""),
        what));
    });
    const log = clear($("#tp-log"));
    (t.log || []).slice().reverse().forEach((x) => log.append(el("li", {}, `${x.t} ${x.text}`)));
  }
  $("#tp-form").elements.kind.addEventListener("change", tpFields);
  $("#tp-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.target, kind = f.elements.kind.value, p = {};
    f.querySelectorAll("label[data-k]").forEach((l) => {
      if (l.hidden) return;
      l.querySelectorAll("input,select,textarea").forEach((i) => {
        if (i.type === "checkbox") p[i.name] = i.checked;
        else if (i.name === "destinations") p[i.name] = i.value.split(/\n/).map((x) => x.trim()).filter(Boolean);
        else if (i.value !== "") p[i.name] = i.value;
      });
    });
    tripAct({ action: "plan", kind, params: p });
  });
  $("#tp-follow").addEventListener("change", (e) => tripAct({ action: "follow", on: e.target.checked }));
  $("#tp-next").addEventListener("click", () => tripAct({ action: "plot_next" }));
  $("#tp-skip").addEventListener("click", () => tripAct({ action: "skip" }));
  $("#tp-back").addEventListener("click", () => tripAct({ action: "back" }));
  $("#tp-clear").addEventListener("click", () => tripAct({ action: "clear" }));
  $("#tp-map").addEventListener("click", () => {
    show("map");
    if (mapInst) mapInst.then((m) => m && m.showTrip && setTimeout(() => m.showTrip(), 400));
  });
  $("#tp-fav").addEventListener("click", async () => {
    await loadRoutes();
    const r = tpNow && TR.data && TR.data.routes.find((x) => x.trip === tpNow.created);
    if (r) routeAct({ action: "fav", id: r.id }); else toast("This trip was made before the history was kept. Plan it again to star it.", true);
  });
  tpFields();
  loaders.trip = () => { loadTrip(); loadRoutes(); };
  setInterval(() => { if ($("#v-trip").classList.contains("on")) loaders.trip(); }, 5000);

  // Trip history and favourites (ed_territory_routes): every route plotted, what it was for, and one press to go again.
  const TR = { data: null, view: "history", cat: "all", cmdr: "", shown: 40, sig: "" };
  const TR_STATUS = { plotted: "plotted, not started", flying: "on the way", arrived: "arrived", stopped: "stopped on the way", unflown: "not flown" };
  function trView(v) {
    TR.view = v;
    $$(".tr-views [data-tr]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tr === v)));
    for (const k of ["history", "favs", "plan"]) $("#tr-" + k).hidden = k !== v;
  }
  $$(".tr-views [data-tr]").forEach((b) => b.addEventListener("click", () => trView(b.dataset.tr)));
  async function loadRoutes(force) {
    let d;
    try { d = await api("/api/routes" + (TR.cmdr ? "?cmdr=" + encodeURIComponent(TR.cmdr) : "")); } catch (e) { note("#tr-note", e.message, true); return; }
    TR.data = d;
    const sig = JSON.stringify(d);
    // Redrawn only when something changed, and never under a box being used.
    const busy = document.activeElement && document.activeElement.closest("#tr-rows select, #tr-favrows input");
    if (!force && (sig === TR.sig || busy)) return;
    TR.sig = sig;
    renderRoutes();
  }
  async function routeAct(body) {
    try {
      const r = await api("/api/routes", { cmdr: TR.data ? TR.data.commander : "", ...body });
      note("#tr-note", ""); toast(r.text || "Done.", r.ok === false);
      await loadRoutes(true);
      return r;
    } catch (e) { toast(e.message, true); return null; }
  }
  async function routePlot(r, system) {
    if (safeCfg().on && !r.n_stops) { withMap((m) => { m.routeTo(system); return true; }); return; }
    const say = (t, bad) => { note("#tr-note", t, bad); toast(t, bad); };
    try {
      say(r.n_stops ? "Getting the trip ready..." : `Plotting ${system} in the galaxy map...`);
      const d = await api("/api/routes", { action: "plot", id: r.id, cmdr: TR.data.commander });
      if (d.trip) { say(d.text); trView("plan"); loadTrip(); return; }
      if (d.mode === "game") { say(d.text, !d.ok); return; }
      say(await copied(d));
    } catch (e) { say(e.message, true); }
  }
  const lyText = (v) => (v === null || v === undefined ? "" : v < 0.05 ? "you are here" : `${v.toLocaleString()} ly away`);
  function routeButtons(r, system, star) {
    return el("span", { class: "p-ops" },
      el("button", { class: "btn small", type: "button", onclick: () => routePlot(r, system) }, r.n_stops ? "Start trip" : safeCfg().on ? "Safe route" : "Plot route"),
      el("button", { class: "btn small ghost", type: "button", onclick: () => withMap((m) => m && m.ready() && (m.openSystem(system), true)) }, "System view"),
      star);
  }
  function renderRoutes() {
    const d = TR.data;
    $("#tr-nfav").textContent = d.favs.length || "";
    const sel = clear($("#tr-cmdr"));
    d.commanders.forEach((n) => sel.append(el("option", { value: n, selected: n === d.commander }, n)));
    const q = $("#tr-find").value.trim().toLowerCase();
    const found = d.routes.filter((r) => !q || [r.to, r.from, r.station, r.what, r.label].some((x) => x && x.toLowerCase().includes(q)));
    const cats = clear($("#tr-cats"));
    for (const [k, label] of [["all", "All"], ...Object.entries(d.purposes)]) {
      const n = k === "all" ? found.length : found.filter((r) => r.purpose === k).length;
      if (n || k === "all" || k === TR.cat) cats.append(el("button", { class: "btn small ghost ac-cat", type: "button", "aria-pressed": String(TR.cat === k), "aria-selected": String(TR.cat === k),
        onclick: () => { TR.cat = k; TR.shown = 40; renderRoutes(); } }, label, el("span", { class: "ac-n" }, String(n))));
    }
    const list = TR.cat === "all" ? found : found.filter((r) => r.purpose === TR.cat);
    const ol = clear($("#tr-rows"));
    if (!list.length) ol.append(el("li", { class: "empty" }, !d.ready ? "Reading your journals." : d.routes.length ? "No trips match." : "No plotted routes in your journals yet."));
    let day = "";
    for (const r of list.slice(0, TR.shown)) {
      const t = new Date(r.t * 1000), today = t.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
      if (today !== day) { day = today; ol.append(el("li", { class: "tr-day" }, el("h2", {}, today))); }
      const pick = el("select", { class: "tr-for", "aria-label": `What the trip to ${r.to} was for`, onchange: (e) => { e.target.blur(); routeAct({ action: "purpose", id: r.id, purpose: e.target.value }); } },
        Object.entries(d.purposes).map(([k, label]) => el("option", { value: k, selected: k === r.purpose }, label)));
      const facts = [t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) + (r.from ? `, from ${r.from}` : ""),
        r.n_stops || r.trip ? `${r.done} of ${r.n_stops || "?"} stops` : r.jumps ? (r.done < r.jumps && r.status !== "arrived" ? `${r.done} of ${r.jumps} jumps` : r.jumps === 1 ? "1 jump" : `${r.done || r.jumps} jumps`) : "",
        r.flown ? `${r.flown.toLocaleString()} ly flown` : r.ly ? `${r.ly.toLocaleString()} ly` : "", TR_STATUS[r.status]].filter(Boolean).join(", ");
      const star = el("button", { class: "star tr-star" + (r.fav ? " on" : ""), type: "button", "aria-pressed": String(!!r.fav), title: r.fav ? "Take off the favourites" : "Add to favourites",
        "aria-label": `${r.fav ? "Remove" : "Add"} ${r.to} ${r.fav ? "from" : "to"} favourites`, onclick: () => routeAct({ action: r.fav ? "unfav" : "fav", id: r.id }) }, r.fav ? "★" : "☆");
      ol.append(el("li", {},
        el("div", { class: "p-head" }, el("span", { class: "p-name" }, r.trip ? `${r.label} to ${r.to}` : r.station ? stationName(r.station) : r.to),
          el("span", { class: "p-meta" }, [r.station && !r.trip ? r.to : "", lyText(r.dist)].filter(Boolean).join(", ")), routeButtons(r, r.to, star)),
        el("p", { class: "p-line" }, pick, r.what && r.what !== r.label ? el("span", { class: "tr-what" }, r.what) : null),
        el("p", { class: "p-line tr-facts" }, facts)));
    }
    $("#tr-more").hidden = list.length <= TR.shown;
    const fv = clear($("#tr-favrows"));
    if (!d.favs.length) fv.append(el("li", { class: "empty" }, "No favourites yet. Press the star on a trip, or add a system here."));
    for (const f of d.favs) {
      const name = el("span", { class: "p-name" }, f.name);
      const rename = () => {
        const inp = el("input", { value: f.name, maxlength: "80", "aria-label": "Name", onkeydown: (e) => { if (e.key === "Enter") inp.blur(); else if (e.key === "Escape") { inp.value = f.name; inp.blur(); } },
          onblur: () => { const v = inp.value.trim(); if (v && v !== f.name) routeAct({ action: "rename", id: f.id, name: v }); else loadRoutes(true); } });
        name.replaceWith(inp); inp.focus(); inp.select();
      };
      fv.append(el("li", {},
        el("div", { class: "p-head" }, name,
          el("span", { class: "p-meta" }, [f.name !== f.system ? f.system : "", d.purposes[f.purpose], f.n_stops ? `${f.n_stops} stops` : "", lyText(f.dist)].filter(Boolean).join(", ")),
          routeButtons(f, f.system, [el("button", { class: "btn small ghost", type: "button", onclick: rename }, "Rename"),
            el("button", { class: "btn small ghost", type: "button", onclick: () => routeAct({ action: "unfav", id: f.id }) }, "Remove")]))));
    }
  }
  $("#tr-find").addEventListener("input", () => { TR.shown = 40; if (TR.data) renderRoutes(); });
  $("#tr-cmdr").addEventListener("change", (e) => { TR.cmdr = e.target.value; TR.shown = 40; loadRoutes(true); });
  $("#tr-more").addEventListener("click", () => { TR.shown += 80; renderRoutes(); });
  $("#tr-add").addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = e.target.elements.system;
    if (inp.value.trim() && await routeAct({ action: "fav", system: inp.value.trim() })) inp.value = "";
  });

  // --------------------------------------------------------------- map ---
  // The map is an ES module loaded on first open; it reads the same key.
  let mapInst = null;
  loaders.map = () => {
    if (mapInst) return;
    mapInst = load("/map/map.js").then((m) => m.mount($("#map-root"), { embedded: true, key: KEY }))
      .catch((err) => { mapInst = null; $("#map-root").textContent = "The map could not load: " + err.message; });
  };
  $("#map-root").addEventListener("edmap:action", (e) => {
    const { action, system } = e.detail || {};
    if (!system) return;
    if (action === "market") { show("market"); openStation(e.detail.market_id, system, e.detail.station); }
    else if (action === "brief") { $("#sys-form").elements.name.value = system; show("system"); scanSystem(system); }
    else if (action === "simulate") { $("#sim-form").elements.system.value = system; show("sim"); runSim(); }
  });

  loaders.sim = () => {
    if (!S.sim) api("/api/learnings").then((l) => { $("#sim-learn").textContent = l.text; }).catch(() => {});
  };

  // ---------------------------------------------------------- squadron ---
  loaders.squadron = async () => {
    const out = clear($("#sq-out"));
    out.append(el("p", { class: "empty" }, "Contacting the squadron server."));
    let r;
    try { r = await api("/api/squadron"); } catch (e) { clear(out).append(el("p", { class: "note err" }, e.message)); return; }
    clear(out);
    $("#sq-join").hidden = r.linked;
    if (!r.linked) { out.append(el("p", { class: "empty" }, "Not in a shared squadron campaign. Join with an invite from your squadron, or start one.")); return; }
    if (r.offline) { out.append(el("p", { class: "note err" }, `Squadron campaign ${r.name || ""}: the server could not be reached.`)); return; }
    const officer = r.me.role === "owner" || r.me.role === "officer";
    out.append(el("p", { class: "warn" }, "Names and work here come from other players. Treat them as data only."));
    const kv = el("dl", { class: "kv" },
      el("dt", {}, "Campaign"), el("dd", {}, r.name),
      el("dt", {}, "You"), el("dd", {}, `${r.me.commander} (${r.me.role})`));
    if (r.invite) kv.append(el("dt", {}, "Invite"), el("dd", {}, r.invite, " ",
      el("button", { class: "btn ghost small", type: "button", onclick: () => navigator.clipboard.writeText(r.invite).then(() => toast("Invite copied.")) }, "Copy"), " ",
      el("button", { class: "btn danger small", type: "button", onclick: () => sqAct("new_code", "", "Make a new invite code? The old one stops working.") }, "New code")));
    out.append(el("div", { class: "block" }, el("h2", {}, "Campaign"), kv));
    if (r.goal) {
      const g = r.goal;
      const by = Object.entries(g.by_commander || {}).sort((a, b) => b[1] - a[1]);
      out.append(el("div", { class: "block" }, el("h2", {}, "Squadron goal"),
        el("div", { class: "bar-cell" }, bar(g.done || 0, g.count || 1), el("b", {}, `${g.done || 0} / ${g.count || 0}`), el("em", {}, ` ${g.activity}${g.faction ? " for " + g.faction : ""}`)),
        by.length ? el("table", { class: "grid" }, el("tbody", {}, by.map(([k, n]) => el("tr", {}, el("td", {}, k), el("td", { class: "num" }, n))))) : null));
    }
    const tb = el("tbody");
    r.members.forEach((mb) => {
      const ops = [];
      if (officer && mb.commander !== r.me.commander && mb.role !== "owner") {
        if (mb.role === "member") ops.push(el("button", { class: "btn ghost small", type: "button", onclick: () => sqAct("promote", mb.commander, `Make ${mb.commander} an officer?`) }, "Promote"));
        if (mb.role === "officer" && r.me.role === "owner") ops.push(el("button", { class: "btn ghost small", type: "button", onclick: () => sqAct("demote", mb.commander, `Make ${mb.commander} a member again?`) }, "Demote"));
        ops.push(el("button", { class: "btn danger small", type: "button", onclick: () => sqAct("remove", mb.commander, `Remove ${mb.commander} from the squadron campaign?`) }, "Remove"));
      }
      tb.append(el("tr", {}, el("td", {}, mb.commander), el("td", {}, mb.role), el("td", {}, el("span", { class: "ops" }, ops))));
    });
    out.append(el("div", { class: "block" }, el("h2", {}, "Members"),
      el("table", { class: "grid" }, el("thead", {}, el("tr", {}, ["Commander", "Role", ""].map((h) => el("th", {}, h)))), tb)));
    out.append(el("div", { class: "inline" },
      el("button", { class: "btn ghost", type: "button", onclick: () => sqAct("sync", "") }, "Sync now"),
      el("button", { class: "btn danger", type: "button", onclick: () => sqAct("leave", "", "Leave the squadron campaign? Your own campaign file stays on this PC.") }, "Leave")));
  };

  async function sqAct(action, arg, ask) {
    if (ask && !window.confirm(ask)) return;
    try {
      const r = await api("/api/squadron", { action, arg });
      note("#sq-note", r.note);
      loaders.squadron();
      loadOverview();
    } catch (e) { note("#sq-note", e.message, true); }
  }
  $("#sq-join-form").addEventListener("submit", (e) => { e.preventDefault(); sqAct("join", e.currentTarget.elements.arg.value.trim()); });
  $("#sq-create-form").addEventListener("submit", (e) => { e.preventDefault(); sqAct("create", e.currentTarget.elements.arg.value.trim()); });

  // --------------------------------------------------------------- log ---
  let logRows = [];
  loaders.log = async () => {
    try { logRows = (await api("/api/log?limit=400")).rows; } catch (e) { toast(e.message, true); return; }
    renderLog();
  };
  function renderLog() {
    const q = $("#log-filter").value.trim().toLowerCase();
    const tb = clear($("#log-rows"));
    const rows = logRows.filter((r) => !q || [r.system, r.faction, r.commander, r.kind, r.activity].some((v) => (v || "").toLowerCase().includes(q)));
    if (!rows.length) tb.append(el("tr", {}, el("td", { colspan: "6", class: "empty" }, "No work logged yet.")));
    rows.slice(0, 300).forEach((r) => tb.append(el("tr", {},
      el("td", { class: "num" }, r.time || r.utc || ""),
      el("td", { class: "num" }, r.tick || ""),
      el("td", {}, r.teammate ? r.commander || "teammate" : "You"),
      el("td", {}, r.system || ""),
      el("td", {}, r.faction || ""),
      el("td", {}, r.activity || title(r.kind) || "", r.carrier ? " (carrier)" : ""))));
  }
  $("#log-filter").addEventListener("input", renderLog);
  $("#log-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const r = await api("/api/log", form(e.currentTarget));
      note("#log-note", r.note);
      e.currentTarget.reset();
      loaders.log();
    } catch (err) { note("#log-note", err.message, true); }
  });
  $("#changes-run").addEventListener("click", async () => {
    $("#changes-out").textContent = "Checking EDSM for every target. This can take a minute.";
    try { $("#changes-out").textContent = (await api("/api/changes", {})).text; }
    catch (e) { $("#changes-out").textContent = e.message; }
  });

  // ------------------------------------------------------------- comms ---
  const WHO = { cmdr: ["cmdr", "Commander"], ship: ["ship", "Ship"], advisor: ["advisor", "Advisor"], alert: ["alert", "Alert"], system: ["system", "System"] };
  let polling = false, pollAgain = false;
  async function pollComms() {
    if (polling) { pollAgain = true; return; }
    polling = true;
    try {
      const r = await api("/api/comms?after=" + S.commsAfter);
      const log = $("#comms-log");
      const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
      r.lines.forEach((l) => {
        if (l.id <= S.commsAfter) return;
        S.commsAfter = l.id;
        if (S.commsPrimed && PHONE) phoneSpeak(l);
        const [cls, label] = WHO[l.who] || ["system", l.who];
        log.append(el("div", { class: "msg " + cls },
          el("div", { class: "who" }, label, el("time", {}, l.utc)),
          el("div", { class: "body" }, l.text)));
      });
      S.commsPrimed = true;   // lines from before the page opened are not read aloud
      while (log.childElementCount > 300) log.firstElementChild.remove();
      if (r.lines.length && atBottom) log.scrollTop = log.scrollHeight;
    } catch (e) { /* shown by the overview poll */ }
    polling = false;
    if (pollAgain) { pollAgain = false; pollComms(); }
  }

  const history_ = [];
  let histAt = 0;
  async function send(text) {
    text = (text || "").trim();
    if (!text) return;
    history_.push(text); histAt = history_.length;
    try {
      await api("/api/command", { text, instant: true });
      pollComms();
      setTimeout(pollComms, 600);
    } catch (e) { toast(e.message, true); }
  }
  // Typing / lists every command, grouped by the plugin it is used in. What follows the /
  // filters the list; arrows move, Enter or Tab puts the command in the box, Escape closes.
  let cmdGroups = null, cmdPick = -1, cmdItems = [];
  const menu = $("#cmd-menu");
  async function loadCommands() {
    try { cmdGroups = (await api("/api/commands")).groups; } catch (e) { cmdGroups = null; }
  }
  function closeMenu() { menu.hidden = true; cmdPick = -1; cmdItems = []; $("#cmd").setAttribute("aria-expanded", "false"); }
  function renderMenu() {
    const v = $("#cmd").value;
    if (!v.startsWith("/") || !cmdGroups) { closeMenu(); return; }
    const f = v.slice(1).trim().toLowerCase();
    menu.textContent = "";
    cmdItems = [];
    for (const g of cmdGroups) {
      // Commands that start with what was typed first, then ones that only mention it.
      const rank = (it) => {
        const u = it.usage.toLowerCase().replace(/^\//, "");
        return u.startsWith(f) ? 0 : u.includes(f) ? 1 : it.desc.toLowerCase().includes(f) ? 2 : 3;
      };
      const items = f ? g.items.map((it, i) => [rank(it), i, it]).filter((r) => r[0] < 3)
        .sort((a, b) => a[0] - b[0] || a[1] - b[1]).map((r) => r[2]) : g.items;
      if (!items.length) continue;
      const head = document.createElement("div"); head.className = "cmd-group"; head.setAttribute("role", "presentation");
      const t = document.createElement("span"); t.className = "cmd-gtitle"; t.textContent = g.title;
      const n = document.createElement("span"); n.className = "cmd-gnote"; n.textContent = g.note;
      head.append(t, n);
      menu.append(head);
      for (const it of items) {
        const usable = g.runnable && !!it.insert;
        const row = document.createElement("div");
        row.className = "cmd-item" + (usable ? "" : " info");
        row.setAttribute("role", "option");
        row.id = `cmd-opt-${cmdItems.length}`;
        const u = document.createElement("span"); u.className = "cmd-usage"; u.textContent = it.usage;
        const d = document.createElement("span"); d.className = "cmd-desc"; d.textContent = it.desc;
        row.append(u, d);
        if (usable) {
          const k = cmdItems.length;
          cmdItems.push({ row, insert: it.insert });
          row.addEventListener("mousedown", (e) => { e.preventDefault(); pickCommand(k); });
        } else row.setAttribute("aria-disabled", "true");
        menu.append(row);
      }
    }
    if (!menu.childElementCount) {
      const none = document.createElement("div"); none.className = "cmd-none"; none.textContent = "No command matches. Enter sends it as typed.";
      menu.append(none);
    }
    cmdPick = cmdItems.length ? Math.min(Math.max(cmdPick, 0), cmdItems.length - 1) : -1;
    markPick();
    // Sit right above the command box, inside the comms column.
    menu.style.bottom = `${Math.round(menu.parentElement.getBoundingClientRect().bottom - $("#cmd-form").getBoundingClientRect().top)}px`;
    menu.hidden = false;
    $("#cmd").setAttribute("aria-expanded", "true");
  }
  function markPick() {
    cmdItems.forEach((c, k) => c.row.classList.toggle("on", k === cmdPick));
    const on = cmdItems[cmdPick];
    if (on) { on.row.scrollIntoView({ block: "nearest" }); $("#cmd").setAttribute("aria-activedescendant", on.row.id); }
    else $("#cmd").removeAttribute("aria-activedescendant");
  }
  function pickCommand(k) {
    const c = cmdItems[k];
    if (!c) return;
    const i = $("#cmd");
    i.value = c.insert;
    i.focus();
    i.setSelectionRange(i.value.length, i.value.length);
    if (c.insert.startsWith("/")) renderMenu(); else closeMenu();
    if (!c.insert.endsWith(" ")) closeMenu();   // complete: Enter runs it
  }
  $("#cmd").addEventListener("input", () => { if (!cmdGroups && $("#cmd").value.startsWith("/")) loadCommands().then(renderMenu); else renderMenu(); });
  $("#cmd").addEventListener("blur", () => setTimeout(closeMenu, 120));
  $("#cmd-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const i = $("#cmd");
    const t = i.value;
    i.value = "";
    closeMenu();
    send(t);
  });
  $("#cmd").addEventListener("keydown", (e) => {
    if (!menu.hidden) {
      if (e.key === "Escape") { closeMenu(); e.preventDefault(); return; }
      if (e.key === "ArrowDown" && cmdItems.length) { cmdPick = (cmdPick + 1) % cmdItems.length; markPick(); e.preventDefault(); return; }
      if (e.key === "ArrowUp" && cmdItems.length) { cmdPick = (cmdPick - 1 + cmdItems.length) % cmdItems.length; markPick(); e.preventDefault(); return; }
      const c = cmdItems[cmdPick];
      // Enter takes the highlighted command unless the box already holds it in full (then it runs).
      if ((e.key === "Tab" || e.key === "Enter") && c && e.target.value.trim() !== c.insert.trim()) { pickCommand(cmdPick); e.preventDefault(); return; }
    }
    if (e.key === "ArrowUp" && histAt > 0) { histAt -= 1; e.target.value = history_[histAt]; e.preventDefault(); }
    if (e.key === "ArrowDown") { histAt = Math.min(history_.length, histAt + 1); e.target.value = history_[histAt] || ""; e.preventDefault(); }
  });

  // voice: the browser's own speech recognition (Edge and Chrome)
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = $("#mic");
  if (PHONE) phoneTalk(mic);
  else if (!SR) { mic.disabled = true; mic.title = "Speech input needs Edge or Chrome"; }
  else {
    let rec = null;
    mic.addEventListener("click", () => {
      if (rec) { rec.stop(); return; }
      rec = new SR();
      rec.lang = navigator.language || "en-US";
      rec.interimResults = true;
      rec.maxAlternatives = 1;
      const input = $("#cmd");
      let finalText = "";
      rec.onresult = (ev) => {
        let interim = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          if (ev.results[i].isFinal) finalText += ev.results[i][0].transcript;
          else interim += ev.results[i][0].transcript;
        }
        input.value = (finalText + interim).trim();
      };
      rec.onerror = (ev) => { if (ev.error !== "no-speech" && ev.error !== "aborted") toast("Voice input: " + ev.error, true); };
      rec.onend = () => {
        mic.classList.remove("on");
        rec = null;
        if (finalText.trim()) { input.value = ""; send(finalText); }
      };
      mic.classList.add("on");
      rec.start();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.code === "Space" && !mic.disabled) { e.preventDefault(); mic.click(); }
  });

  // -------------------------------------------------------------- phone ---
  // Hold the mic button to talk: the phone records one line, the PC turns it into text with its own speech model
  // and acts on it like a line said into the PC's microphone.
  function phoneTalk(btn) {
    btn.title = "Hold to talk";
    btn.setAttribute("aria-label", "Hold to talk");
    if (!navigator.mediaDevices || !window.MediaRecorder) { btn.disabled = true; btn.title = "This browser cannot record"; return; }
    let rec = null, chunks = [], started = 0, stream = null, holding = false;
    const type = ["audio/mp4", "audio/webm;codecs=opus", "audio/webm"].find((t) => MediaRecorder.isTypeSupported(t)) || "";
    async function start(ev) {
      ev.preventDefault();
      if (rec) return;
      holding = true;
      try {
        stream = stream || await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      } catch (e) { toast("Microphone: " + e.message, true); return; }
      if (window.speechSynthesis) speechSynthesis.cancel();
      chunks = [];
      rec = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
      rec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
      rec.onstop = async () => {
        const held = Date.now() - started;
        const blob = new Blob(chunks, { type: (rec && rec.mimeType) || type || "audio/mp4" });
        rec = null;
        btn.classList.remove("on");
        if (held < 400) { toast("Hold the button while you speak."); return; }
        try {
          const r = await fetch(BASE + "/api/phone/talk", { method: "POST", body: blob,
            headers: { "X-ED-Key": KEY, "Content-Type": blob.type.split(";")[0] || "audio/mp4" } });
          const j = await r.json();
          if (j.error) toast(j.error, true); else { toast("Sent. Working out what you said."); setTimeout(pollComms, 1500); }
        } catch (e) { toast("Could not send: " + e.message, true); }
      };
      started = Date.now();
      rec.start();
      btn.classList.add("on");
      if (navigator.vibrate) navigator.vibrate(15);
      if (!holding) rec.stop();   // let go while the microphone was still opening
    }
    function stop(ev) { if (ev) ev.preventDefault(); holding = false; if (rec && rec.state !== "inactive") rec.stop(); }
    btn.addEventListener("pointerdown", start);
    btn.addEventListener("pointerup", stop);
    btn.addEventListener("pointercancel", stop);
    btn.addEventListener("pointerleave", stop);
    btn.addEventListener("contextmenu", (e) => e.preventDefault());
  }

  // Replies read aloud on the phone (the phone's own voice), when "Speak here" is ticked.
  const SPEAK_WHO = new Set(["ship", "advisor", "alert"]);
  function phoneSpeakOn() { try { return localStorage.getItem("edt-speak") === "1"; } catch (e) { return false; } }
  function phoneSpeak(l) {
    if (!phoneSpeakOn() || !window.speechSynthesis || !SPEAK_WHO.has(l.who)) return;
    const u = new SpeechSynthesisUtterance(String(l.text).slice(0, 600));
    u.lang = "en-US";
    speechSynthesis.speak(u);
  }
  if (PHONE) {
    const box = el("input", { type: "checkbox", id: "speak-here" });
    box.checked = phoneSpeakOn();
    box.addEventListener("change", () => {
      try { localStorage.setItem("edt-speak", box.checked ? "1" : "0"); } catch (e) { /* ignore */ }
      // iPhone only lets a page speak after a tap has started speech once
      if (box.checked && window.speechSynthesis) speechSynthesis.speak(new SpeechSynthesisUtterance("Speaking here."));
      if (!box.checked && window.speechSynthesis) speechSynthesis.cancel();
    });
    const head = $(".comms-head");
    head.append(el("label", { class: "check speak-here" }, box, " Speak here"));
    const toggleComms = (focus) => {
      const c = $(".comms");
      c.classList.toggle("open");
      const open = c.classList.contains("open");
      fab.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) { const log = $("#comms-log"); log.scrollTop = log.scrollHeight; if (focus) $("#cmd").focus(); }
    };
    head.addEventListener("click", (ev) => {
      if (ev.target.closest(".speak-here")) return;
      toggleComms(false);
    });
    // Phone held sideways: comms is a panel that slides in from the right, opened by this button, so the
    // page gets the whole height.
    const fab = el("button", { type: "button", class: "btn comms-fab", "aria-label": "Comms", "aria-expanded": "false" }, "Comms");
    fab.addEventListener("click", () => toggleComms(true));
    document.body.append(fab);
    $("#cmd-hint").textContent = "Hold the mic to talk. The PC hears it with its own speech model and acts on it as your own words.";
  }

  // Desktop: Comms slides closed to the right edge (a button in its header) and back open from a slim tab there.
  // The choice is kept on this PC. Phones keep their own Comms panel above.
  if (!PHONE) {
    const COMMS_KEY = "edt-comms-closed";
    const hide = el("button", { type: "button", class: "comms-hide", title: "Hide Comms", "aria-label": "Hide Comms" }, "\u203A");
    const tab = el("button", { type: "button", class: "comms-tab", title: "Show Comms", "aria-label": "Show Comms" }, el("span", {}, "Comms"));
    const panel = $(".comms");
    const SLIDE_MS = 300;
    let timer = 0;
    const setClosed = (closed, save, instant) => {
      clearTimeout(timer);
      const body = document.body;
      panel.inert = closed;
      panel.setAttribute("aria-hidden", closed ? "true" : "false");
      tab.setAttribute("aria-expanded", closed ? "false" : "true");
      if (save) try { localStorage.setItem(COMMS_KEY, closed ? "1" : "0"); } catch (e) { /* ignore */ }
      const relayout = () => window.dispatchEvent(new Event("resize"));   // the map fills the new width
      if (instant) {
        body.classList.add("comms-instant");
        requestAnimationFrame(() => requestAnimationFrame(() => body.classList.remove("comms-instant")));
        body.classList.toggle("comms-out", closed);
        body.classList.toggle("comms-closed", closed);
        relayout();
        return;
      }
      if (closed) {
        // slide out first, then give the page the room
        body.classList.add("comms-out");
        timer = setTimeout(() => { body.classList.add("comms-closed"); relayout(); }, SLIDE_MS);
      } else {
        // make room while the panel is still out of sight, then slide it in
        body.classList.remove("comms-closed");
        relayout();
        const log = $("#comms-log"); log.scrollTop = log.scrollHeight;
        void panel.offsetWidth;                                         // start the slide from the new place
        requestAnimationFrame(() => body.classList.remove("comms-out"));
      }
    };
    hide.addEventListener("click", () => setClosed(true, true));
    tab.addEventListener("click", () => { setClosed(false, true); setTimeout(() => $("#cmd").focus({ preventScroll: true }), SLIDE_MS); });
    $(".comms-head").append(hide);
    $(".frame").append(tab);
    let closed = false;
    try { closed = localStorage.getItem(COMMS_KEY) === "1"; } catch (e) { /* ignore */ }
    setClosed(closed, false, true);                                      // no slide on page load
  }

  // Settings, Phone: the Territory iPhone app over the advisor's own encrypted link (ed_territory_link).
  let lkEnd = 0, lkTimer = 0;
  async function linkAct(body, okText) {
    try { const r = await api("/api/link", body); note("#lk-note", r.note || okText || ""); await loadLink(); return r; }
    catch (e) { note("#lk-note", e.message, true); return null; }
  }
  function drawCode(rows) {
    const n = rows.length, ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), p = document.createElementNS(ns, "path");
    svg.setAttribute("viewBox", `-4 -4 ${n + 8} ${n + 8}`); svg.setAttribute("role", "img"); svg.setAttribute("aria-label", "Pairing code");
    svg.setAttribute("shape-rendering", "crispEdges");
    p.setAttribute("d", rows.map((r, y) => [...r].map((v, x) => (v === "1" ? `M${x} ${y}h1v1h-1z` : "")).join("")).join(""));
    svg.append(p); clear($("#lk-qr")).append(svg);
  }
  function hideCode() { lkEnd = 0; document.body.classList.remove("showing-code"); clear($("#lk-qr")); $("#lk-code").hidden = true; }
  async function loadLink() {
    clearTimeout(lkTimer);
    let d;
    try { d = await api("/api/link"); } catch (e) { note("#lk-line", e.message); $("#lk-show").hidden = true; return; }
    const ok = d.phones.filter((p) => p.approved), wait = d.phones.filter((p) => !p.approved);
    note("#lk-line", wait.length ? "A phone is waiting for you. Approve it only if this number is on your own phone." : !ok.length ? "No phone is paired."
      : `${ok.length === 1 ? "1 phone is" : `${ok.length} phones are`} paired.${d.online ? "" : " Connecting to the pairing service."}`);
    if (d.note) note("#lk-note", d.note);
    const ul = clear($("#lk-phones"));
    for (const p of [...wait, ...ok]) {
      ul.append(el("li", {}, el("span", { class: "lk-num" }, p.code), el("span", { class: "p-meta" }, p.approved ? (p.online ? "connected now" : "paired") : "wants to pair",
        p.made ? `, since ${new Date(p.made).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : ""),
        el("span", { class: "p-ops" }, p.approved ? null : el("button", { class: "btn small", type: "button", onclick: () => { hideCode(); linkAct({ action: "approve", id: p.id }, "Approved. The phone opens the advisor by itself."); } }, "Approve"),
          el("button", { class: "btn small ghost", type: "button", onclick: () => linkAct({ action: "remove", id: p.id }, "Removed.") }, p.approved ? "Remove" : "Refuse"))));
    }
    $("#lk-all").hidden = !d.phones.length;
    if (wait.length || (lkEnd && Date.now() > lkEnd)) hideCode();
    if (lkEnd) $("#lk-left").textContent = `It works once, for ${Math.max(1, Math.round((lkEnd - Date.now()) / 60000))} more minutes.`;
    if ($("#v-phone").classList.contains("on")) lkTimer = setTimeout(loadLink, 2000);
  }
  $("#lk-show").addEventListener("click", async () => {
    $("#lk-show").disabled = true; note("#lk-note", "Making a code.");
    const r = await linkAct({ action: "code" });
    if (r && r.qr) { drawCode(r.qr); lkEnd = Date.now() + r.seconds * 1000; $("#lk-code").hidden = false; document.body.classList.add("showing-code"); loadLink(); }
    $("#lk-show").disabled = false;
  });
  let lkSure = 0;
  $("#lk-all").addEventListener("click", () => {
    if (Date.now() - lkSure > 5000) { lkSure = Date.now(); note("#lk-note", "Press again to remove every phone."); return; }
    lkSure = 0; hideCode(); linkAct({ action: "removeall" }, "Every phone is removed.");
  });

  // Settings, Phone: phone access (switched on and off on the PC; a code pairs each phone).
  async function loadPhone(check) {
    let d;
    try { d = await api("/api/phone" + (check ? "?check=1" : "")); } catch (e) { note("#ph-line", e.message, true); return; }
    const on = d.enabled;
    $("#ph-toggle").textContent = on ? "Turn phone access off" : "Turn phone access on";
    $("#ph-toggle").hidden = !d.here;
    $("#ph-pair").hidden = !on;
    $("#ph-url").textContent = on ? d.url : "";
    $("#ph-steps").hidden = !on;
    let line;
    if (!d.tailscale) line = "Tailscale is not installed on this PC. Phone access goes through your own Tailscale network.";
    else if (!on) line = "Off. Turn it on to use this dashboard on your phone over your Tailscale network (never the open internet).";
    else if (d.funnel) line = "Funnel is on for this port, which would put the dashboard on the internet. Turn it off.";
    else if (d.serving === false) line = "On, but Tailscale is not serving it right now. Turn it off and on again.";
    else line = "On. Any phone signed in to your Tailscale network can open the link; it still needs a pairing code once.";
    if (d.note) line += " " + d.note;
    note("#ph-line", line, !!(d.note || d.funnel || d.serving === false));
    $("#ph-code").textContent = d.code ? `Code ${d.code}, good for ${Math.max(1, Math.round(d.code_seconds / 60))} min` : "";
  }
  $("#ph-toggle").addEventListener("click", async () => {
    const on = $("#ph-toggle").textContent.includes(" on");
    $("#ph-toggle").disabled = true;
    try { const r = await api("/api/phone", { action: on ? "on" : "off" }); if (r.error) note("#ph-line", r.error, true); else loadPhone(true); }
    catch (e) { note("#ph-line", e.message, true); }
    $("#ph-toggle").disabled = false;
  });
  $("#ph-pair").addEventListener("click", async () => {
    try { const r = await api("/api/phone", { action: "code" }); if (r.error) toast(r.error, true); loadPhone(false); }
    catch (e) { toast(e.message, true); }
  });

  // ------------------------------------------------------------ controls ---
  // Control boards: the player's own presses. Rebuilt only when something changed, so a click is never lost.
  let ctLast = "";
  let ctCmdr = null;
  const WHERE = { ship: "in the ship", srv: "in the SRV", foot: "on foot" };
  async function loadControls() {
    let d;
    try { d = await api("/api/controls"); } catch (e) { $("#ct-line").textContent = e.message; return; }
    const sig = JSON.stringify(d);
    if (sig === ctLast) return;
    ctLast = sig;
    ctCmdr = d.commander;
    $("#ct-line").textContent = !d.commander ? "No commander yet: start the game." :
      `${d.commander}, ${WHERE[d.where] || "unknown"}. ` +
      (!d.window ? "No game window found." : d.in_front ? "The game is in front." : "A press brings the game to the front.") +
      (d.busy ? ` The autopilot is flying ${d.busy}: buttons wait until it stops.` : "");
    const box = clear($("#ct-boards"));
    const ctxOf = { flight: "ship", combat: "ship", travel: "ship", srv: "srv", foot: "foot" };
    for (const g of d.groups) {
      const row = el("div", { class: "ct-row" });
      for (const a of g.actions) {
        const why = !a.bound ? (a.why_unbound || "not bound") : (d.busy ? "the autopilot is flying" : a.blocked);
        const b = el("button", {
          class: "ct-btn" + (a.lit ? " on" : ""), type: "button", disabled: !!why,
          title: why ? `${a.label}: ${why}` : `${a.label}${a.key ? " (" + a.key + ")" : ""}`,
          "aria-pressed": a.toggle ? String(!!a.lit) : null,
          onclick: () => pressControl(a, b),
        }, el("span", {}, a.label), el("span", { class: "ct-k" }, a.key || "not bound"));
        row.append(b);
      }
      box.append(el("div", { class: "ct-board" + (d.where && ctxOf[g.id] !== d.where ? " away" : "") },
        el("h2", {}, g.label), row));
    }
  }
  async function pressControl(a, btn) {
    btn.classList.add("sending");
    btn.disabled = true;
    const out = $("#ct-result");
    try {
      const r = await api("/api/controls/press", { cmdr: ctCmdr, action: a.id });
      out.textContent = r.text;
      out.classList.toggle("err", !r.ok || r.confirmed === false);
    } catch (e) {
      out.textContent = e.message;
      out.classList.add("err");
    }
    ctLast = "";
    loadControls();
  }
  async function loadBindsCheck() {
    let d;
    try { d = await api("/api/controls/binds"); } catch (e) { $("#ct-presets").textContent = e.message; return; }
    if (d.error) { $("#ct-presets").textContent = d.error; return; }
    const names = { general: "General", ship: "Ship", srv: "SRV", foot: "On foot" };
    $("#ct-presets").textContent = "Binds read from: " + d.presets.map((p) =>
      `${names[p.context]} ${p.preset || "?"}${p.file ? (p.file.includes("ControlSchemes") ? " (built into the game)" : "") : " (file not found)"}`).join(", ") + ".";
    const tb = clear($("#ct-missing"));
    const boards = { flight: "Flight", combat: "Combat", travel: "Maps and travel", srv: "SRV", foot: "On foot" };
    if (!d.missing.length) tb.append(el("tr", {}, el("td", { colspan: "3" }, "Every control has a keyboard or mouse bind.")));
    for (const m of d.missing) tb.append(el("tr", {}, el("td", {}, boards[m.group] || m.group), el("td", {}, m.label), el("td", {}, m.why)));
    $("#ct-clashes").textContent = d.clashes.length
      ? "Same key on two controls: " + d.clashes.map((c) => `${c.key} (${c.actions.join(" and ")})`).join("; ") + "."
      : "No two controls share a key in the same place.";
  }
  $("#ct-plot").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const name = ev.target.elements.system.value.trim();
    if (!name) return;
    const btn = ev.target.querySelector("button");
    btn.disabled = true;
    note("#ct-plot-note", `Plotting ${name} in the galaxy map...`);
    try {
      const r = await api("/api/plot", { cmdr: ctCmdr, system: name });
      note("#ct-plot-note", r.text || r.error, !r.ok);
    } catch (e) { note("#ct-plot-note", e.message, true); }
    btn.disabled = false;
  });
  $("#ct-target").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const name = ev.target.elements.target.value.trim();
    if (!name) return;
    const btn = ev.target.querySelector("button");
    btn.disabled = true;
    note("#ct-target-note", `Looking for ${name} in the Navigation panel...`);
    try {
      const r = await api("/api/target", { cmdr: ctCmdr, target: name });
      note("#ct-target-note", r.text || r.error, !r.ok);
    } catch (e) { note("#ct-target-note", e.message, true); }
    btn.disabled = false;
  });
  loaders.controls = () => { ctLast = ""; loadControls(); };
  loaders.hotkeys = () => { loadBindsCheck(); loadPadSettings(); };
  setInterval(() => { if ($("#v-controls").classList.contains("on")) loadControls(); }, 1000);

  // --------------------------------------------------------------- voice ---
  // Voice settings (stand-alone app only). Rebuilt when the server's answer changes; edits post at once.
  let voLast = "";
  const MODES = [["speak", "Speak"], ["quiet", "Keep quiet"], ["off", "Ignore"]];
  async function saveVoice(changes) {
    try { showVoice(await api("/api/voice", changes)); } catch (e) { $("#vo-line").textContent = e.message; }
  }
  function showVoice(d) {
    if (d.available === false) {
      $("#vo-line").textContent = d.text;
      $("#vo-controls").hidden = true;
      return;
    }
    $("#vo-controls").hidden = false;
    const s = d.settings;
    const names = { windows: "Windows voices", edge: "Microsoft Edge voices" };
    $("#vo-line").textContent = (s.enabled ? "Speaking with " + names[d.engine] + "." : "Not speaking: tick Speak to turn it on.") +
      (d.speaking ? ` Saying: "${d.speaking}"` : "") +
      (!d.engines.edge && s.engine !== "windows" ? " Edge voices need the edge-tts package, so Windows voices are used." : "") +
      (d.error ? ` Last problem: ${d.error}` : "");
    const sig = JSON.stringify([s, d.engine, d.voices, d.reactions]);
    if (sig !== voLast) {
      voLast = sig;
      $("#vo-on").checked = !!s.enabled;
      $("#vo-engine").value = s.engine;
      const sel = clear($("#vo-voice"));
      sel.append(el("option", { value: "" }, "Default"));
      for (const v of d.voices[d.engine] || []) sel.append(el("option", { value: v }, v));
      sel.value = (d.voices[d.engine] || []).includes(s.voice) ? s.voice : "";
      $("#vo-rate").value = s.rate;
      $("#vo-vol").value = s.volume;
      const tb = clear($("#vo-events"));
      for (const r of d.reactions) {
        const pick = el("select", { "aria-label": r.label, onchange: () => saveVoice({ events: { [r.key]: pick.value } }) },
          ...MODES.map(([v, t]) => el("option", { value: v }, t + (v === r.default ? " (default)" : ""))));
        pick.value = r.mode;
        tb.append(el("tr", {}, el("td", {}, r.label), el("td", {}, pick)));
      }
    }
    const log = clear($("#vo-log"));
    if (!d.log.length) log.append(el("li", {}, "Nothing yet. Lines appear here as things happen in the game."));
    for (const l of d.log) {
      const when = new Date(l.t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      const tag = l.mode === "speak" ? (l.spoken ? "said" : "voice off") : l.mode === "quiet" ? "kept quiet" : "ignored";
      log.append(el("li", {}, el("span", { class: "vo-mode" }, tag),
        `${when} ${l.cmdr ? l.cmdr + ": " : ""}${l.text}`));
    }
  }
  async function loadVoice() {
    try { showVoice(await api("/api/voice")); } catch (e) { $("#vo-line").textContent = e.message; }
  }
  $("#vo-on").addEventListener("change", (e) => saveVoice({ enabled: e.target.checked }));
  $("#vo-engine").addEventListener("change", (e) => saveVoice({ engine: e.target.value, voice: "" }));
  $("#vo-voice").addEventListener("change", (e) => saveVoice({ voice: e.target.value }));
  $("#vo-rate").addEventListener("change", (e) => saveVoice({ rate: Number(e.target.value) }));
  $("#vo-vol").addEventListener("change", (e) => saveVoice({ volume: Number(e.target.value) }));
  $("#vo-test").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api("/api/voice/say", { text: $("#vo-text").value }); } catch (e) { $("#vo-line").textContent = e.message; }
    setTimeout(loadVoice, 300);
  });
  $("#vo-stop").addEventListener("click", async () => { try { await api("/api/voice/stop", {}); } catch (e) { /* shown on next load */ } loadVoice(); });
  loaders.voice = () => { voLast = ""; liLast = ""; loadVoice(); loadListen(); };
  setInterval(() => { if ($("#v-voice").classList.contains("on")) loadVoice(); }, 2000);

  // Listening: microphone, push-to-talk and speech to text (stand-alone app only).
  let liLast = "";
  async function saveListen(changes) {
    try { showListen(await api("/api/listen", changes)); } catch (e) { $("#li-line").textContent = e.message; }
  }
  async function loadListen() {
    try { showListen(await api("/api/listen")); } catch (e) { $("#li-line").textContent = e.message; }
  }
  function showListen(d) {
    if (d.available === false) {
      $("#li-line").textContent = d.text;
      $("#li-controls").hidden = true;
      return;
    }
    $("#li-controls").hidden = false;
    const s = d.settings;
    const missing = [];
    if (!d.packages.sounddevice) missing.push("sounddevice");
    if (!d.packages.faster_whisper) missing.push("faster-whisper");
    const model = d.model.state === "loading" ? " Loading the speech model..." :
      d.model.state === "failed" ? ` The speech model did not load: ${d.model.error}` : "";
    $("#li-line").textContent = (missing.length ? `Listening needs the ${missing.join(" and ")} package. ` : "") +
      (s.enabled ? `Listening: ${d.state}.` : "Not listening: tick Listen to turn it on.") +
      (d.learning ? " Press the key, mouse button or joystick button you want for push-to-talk..." : "") +
      model + (d.error ? ` ${d.error}` : "");
    $("#li-ptt-name").textContent = s.mode === "ptt" ? (s.ptt ? `Button: ${s.ptt.name}` : "No button set") : "";
    $("#li-learn").hidden = s.mode !== "ptt";
    $("#li-sens-row").hidden = s.mode !== "auto";
    const sig = JSON.stringify([s, d.devices, d.models]);
    if (sig !== liLast) {
      liLast = sig;
      $("#li-on").checked = !!s.enabled;
      $("#li-mode").value = s.mode;
      const dev = clear($("#li-device"));
      dev.append(el("option", { value: "" }, "Windows default"));
      for (const x of d.devices) dev.append(el("option", { value: String(x.id) }, x.name + (x.default ? " (default)" : "")));
      dev.value = s.device === null ? "" : String(s.device);
      const md = clear($("#li-model"));
      for (const m of d.models) md.append(el("option", { value: m.id }, m.label));
      md.value = s.model;
      $("#li-sens").value = s.sensitivity;
    }
    const lv = s.enabled ? d.level_db : -70;
    $("#li-level").value = Math.max(-70, Math.min(-10, lv));
    $("#li-level-db").textContent = s.enabled ? `${Math.round(lv)} dB` : "";
    const ul = clear($("#li-heard"));
    if (!d.heard.length) ul.append(el("li", {}, "Nothing heard yet."));
    for (const h of d.heard) {
      const when = new Date(h.t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      ul.append(el("li", {}, el("span", { class: "vo-mode" }, h.text ? "heard" : "note"),
        `${when} ${h.text ? '"' + h.text + '" ' : ""}(${h.note})`));
    }
  }
  $("#li-on").addEventListener("change", (e) => saveListen({ enabled: e.target.checked }));
  $("#li-mode").addEventListener("change", (e) => saveListen({ mode: e.target.value }));
  $("#li-device").addEventListener("change", (e) => saveListen({ device: e.target.value === "" ? null : Number(e.target.value) }));
  $("#li-model").addEventListener("change", (e) => saveListen({ model: e.target.value }));
  $("#li-sens").addEventListener("change", (e) => saveListen({ sensitivity: Number(e.target.value) }));
  $("#li-learn").addEventListener("click", async () => {
    try { showListen(await api("/api/listen/learn", {})); } catch (e) { $("#li-line").textContent = e.message; }
  });
  setInterval(() => { if ($("#v-voice").classList.contains("on")) loadListen(); }, 500);

  // ------------------------------------------------- live status strip ---
  // One line under the header from the game state core: what the ship is doing, where, fuel, cargo, route.
  function stripT(v) { return v === null || v === undefined ? "?" : (Math.round(v * 10) / 10).toString(); }
  async function loadStrip() {
    const box = $("#strip");
    let s;
    try { s = await api("/api/game/strip"); } catch (e) { s = null; }
    const stale = !s || !s.commander ||
      (s.status_age_s === null || s.status_age_s > 900) && (s.journal_age_s === null || s.journal_age_s > 900);
    if (!s || !s.commander) {
      box.hidden = true;
      document.body.classList.remove("has-strip");
      return;
    }
    const item = (k, v, cls) => (v === null || v === undefined || v === "") ? null
      : el("span", { class: "s-item" }, el("span", { class: "s-k" }, k), el("span", { class: "s-v" + (cls ? " " + cls : "") }, v));
    const kids = [el("span", { class: "s-state" + (stale ? " s-stale" : "") }, stale ? "Game not running" : (s.state || "Unknown"))];
    const place = [stationName(s.station) || s.settlement || s.body, s.system].filter(Boolean).join(", ");
    kids.push(item("At", place));
    kids.push(item("Ship", s.ship));
    if (s.fuel_t !== null && s.fuel_t !== undefined) {
      const low = s.tank_t && s.fuel_t / s.tank_t < 0.25;
      kids.push(item("Fuel", stripT(s.fuel_t) + (s.tank_t ? " of " + stripT(s.tank_t) : "") + " t", low ? "warn" : ""));
    }
    if (s.cargo_t !== null && s.cargo_t !== undefined) kids.push(item("Cargo", s.cargo_t + (s.cargo_cap_t ? " of " + s.cargo_cap_t : "") + " t"));
    if (s.jump_ly) kids.push(item("Jump", stripT(s.jump_ly) + " ly"));
    if (s.hull !== null && s.hull !== undefined && s.hull < 0.999) kids.push(item("Hull", Math.round(s.hull * 100) + "%", s.hull < 0.6 ? "bad" : "warn"));
    if (s.next_system) kids.push(item("Next", s.next_system + (s.next_class ? " (" + s.next_class + ")" : "") +
      (s.route_left ? ", " + s.route_left + (s.route_left === 1 ? " jump" : " jumps") + " left" : "")));
    else if (s.destination) kids.push(item("Target", stationName(s.destination)));
    if (s.target) kids.push(item("Locked", s.target + (s.target_legal ? " (" + s.target_legal + ")" : ""), s.target_legal === "Wanted" ? "warn" : ""));
    if (!stale && s.screen && s.screen !== "cockpit") kids.push(item("Screen", s.screen));
    if (s.legal && s.legal !== "Clean") kids.push(item("Legal", s.legal, "warn"));
    if (!stale) for (const a of Object.values(s.alerts || {})) kids.push(el("span", { class: "s-alert" }, a));
    clear(box).append(...kids.filter(Boolean));
    box.hidden = false;
    document.body.classList.add("has-strip");
    // the phone's nav bar shows the state; the rest is in its sheet
    const pill = $("#ios-status");
    const stt = stale ? "Offline" : (s.state || "Status");
    $("#ios-status-t").textContent = stt.charAt(0).toUpperCase() + stt.slice(1);
    pill.classList.toggle("stale", stale);
    pill.classList.toggle("alert", !stale && (Object.keys(s.alerts || {}).length > 0 || (s.hull !== null && s.hull !== undefined && s.hull < 0.6)));
  }

  // Back to the EDRC remote: the remote shows this page in a frame over itself and closes it on this message.
  if (EDRC && !window.EDT_LINK) {
    const back = $("#edrc-back");
    back.hidden = false;
    back.addEventListener("click", () => {
      if (window.parent !== window) window.parent.postMessage({ edrc: "close-territory" }, location.origin);
      else history.back();
    });
  }

  // -------------------------------------------------------------- start ---
  (async () => {
    if (!KEY && PHONE) { showPair(""); return; }
    if (!KEY) { setLink(false, "This window has no access key. Open the dashboard from COVAS:NEXT (say 'open the dashboard') or run ed_territory.py dashboard."); return; }
    try {
      const sel = $("#camp-form").elements.strategy;
      ["direct", "dilution", "dilution_then_direct", "election_only", "combat_only", "starve_negative", "quiet_minimum"]
        .forEach((s) => sel.append(el("option", { value: s }, title(s))));
    } catch (e) { /* ignore */ }
    let tab = "", before = "";
    try { tab = localStorage.getItem(PAGE_KEY) || ""; before = localStorage.getItem("edt-tab") || ""; } catch (e) { /* ignore */ }
    const used = !!(tab || before);                  // this window has been open before
    tab = tab || (before === "setup" ? "" : before);   // older versions kept forcing Setup, so that one was not chosen
    show($(`.tab[data-tab="${tab}"]`) ? tab : "campaign");
    if (!used && !PHONE && !EDRC) {
      try {
        const su = await api("/api/setup");
        if (su.app && su.first_run) { show("setup"); api("/api/setup", { action: "seen" }).catch(() => {}); }
      } catch (e) { /* older host: no setup */ }
    }
    await loadOverview();
    pollComms();
    setInterval(loadOverview, 6000);
    setInterval(pollComms, 1500);
    loadStrip();
    setInterval(loadStrip, 1000);
    setInterval(() => { if ($("#v-campaign").classList.contains("on")) loadPlans(); }, 30000);
    loadUiKeys();
    window.addEventListener("focus", loadUiKeys);
  })();
})();
