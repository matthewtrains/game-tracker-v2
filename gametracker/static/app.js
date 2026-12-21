/* Game Tracker front end. Plain JavaScript, no build step. */
(() => {
  "use strict";

  const LISTS = [
    { id: "playing", label: "Now Playing" },
    { id: "backlog", label: "Backlog" },
    { id: "preorder", label: "Pre-orders" },
    { id: "wishlist", label: "Wishlist" },
    { id: "completed", label: "Completed" },
  ];
  const LIST_LABEL = Object.fromEntries(LISTS.map((l) => [l.id, l.label]));
  // Labels for the phone tab bar, where seven buttons share one row.
  const SHORT_LABEL = { playing: "Playing", backlog: "Backlog", preorder: "Preorder", wishlist: "Wishlist", completed: "Done", stats: "Stats" };
  const STORES = ["Steam", "PlayStation Store", "Nintendo eShop", "Xbox", "GOG", "Epic", "Amazon", "GameStop", "Best Buy", "Target", "Walmart"];
  const FORMATS = [["", "Not set"], ["digital", "Digital"], ["physical", "Physical"]];
  const HEALTH_LABEL = { ok: "Working", degraded: "Recent errors", down: "Not working", unknown: "Not used yet", off: "Off" };
  const mobileMq = window.matchMedia("(max-width: 700px)");
  const isMobile = () => mobileMq.matches;
  // One-click moves shown on each card: [button text, target list, primary?]
  const MOVES = {
    playing: [["Done", "completed", true], ["Backlog", "backlog"]],
    backlog: [["Play", "playing", true], ["Done", "completed"]],
    preorder: [["Released", "backlog", true], ["Play", "playing"]],
    wishlist: [["Pre-order", "preorder", true], ["Bought", "backlog"]],
    completed: [["Replay", "playing", true]],
  };

  // BASE and STATIC are empty/default on a normal install; they only change when the page is hosted elsewhere.
  const BASE = window.GT_BASE || "";
  const STATIC = window.GT_STATIC || "/static";
  const PLACEHOLDER = `${STATIC}/placeholder.svg`;
  const asset = (u) => (!u ? PLACEHOLDER : u.startsWith("/static/") ? STATIC + u.slice(7) : u.startsWith("/") ? BASE + u : u);
  const store = {   // remembers small view choices in this browser; quietly does nothing if storage is blocked
    get(k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* ignore */ } },
  };
  const SORTS = [["default", "Default order"], ["title", "Title A to Z"], ["user", "User score, highest"], ["mine", "My rating, highest"],
    ["ttb", "Time to beat, shortest"], ["release_new", "Release date, newest"], ["release_old", "Release date, oldest"],
    ["price", "Price paid, highest"], ["added", "Recently added"], ["played", "Most played"]];
  const GROUPS = [["none", "No grouping"], ["platform", "Platform"], ["genre", "Genre"], ["year", "Release year"], ["completion", "Completion"]];
  const COMPLETION = { main: "Main story", extras: "Main + extras", complete: "100%", abandoned: "Abandoned" };

  const state = {
    tab: store.get("gt.tab") || "playing",
    sort: store.get("gt.sort") || "default",
    group: store.get("gt.group") || "none",
    platform: "",
    genre: "",
    filter: "",
    games: [],
    events: [],
    offline: false,
    config: { rawg_enabled: false, demo_mode: false, currency_symbol: "$", auth_required: false, feed_token: null, steam_import: false },
  };

  // ------------------------------------------------------------ helpers --
  const $ = (id) => document.getElementById(id);

  /** Tiny DOM builder. Text is always set as text, never as HTML. */
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k === "value") el.value = v;
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, v);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  /** Replace an element's children, skipping null/false entries. */
  function fill(el, ...kids) {
    el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
  }
  function trashIcon() {
    const span = h("span", { "aria-hidden": "true", style: "display:inline-flex" });
    span.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 11v5M14 11v5"/></svg>';
    return span;
  }

  async function api(path, opts = {}) {
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.form) init.body = opts.form;
    else if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    if (BASE) init.credentials = "include";
    let res;
    try {
      res = await fetch(BASE + path, init);
    } catch (e) {
      const err = new Error("Can't reach the Game Tracker server.");
      err.offline = true;
      throw err;
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* not JSON */ }
    if (res.status === 401 && data && data.code === "auth" && !opts.quiet) showLogin();
    if (!res.ok) {
      const err = new Error((data && data.error) || `Request failed (${res.status}).`);
      err.code = data && data.code;
      throw err;
    }
    return data;
  }

  /** A short message. `action` ({label, run, ms}) adds a button, such as Undo, and keeps the message up longer. */
  function toast(message, isError, action) {
    const el = h("div", { class: "toast" + (isError ? " err" : "") + (action ? " has-action" : "") },
      h("span", { text: message }),
      action ? h("button", { class: "btn btn-primary toast-action", type: "button", onclick: (ev) => { const b = ev.currentTarget; b.disabled = true; Promise.resolve(action.run(b)).finally(() => el.remove()); } }, action.label) : null);
    // An open dialog sits in the browser's top layer, so show the message inside it or it would be hidden behind.
    const host = [...document.querySelectorAll("dialog[open]")].pop() || document.body;
    if ($("toasts").parentElement !== host) host.append($("toasts"));
    $("toasts").append(el);
    setTimeout(() => el.remove(), action ? action.ms || 10000 : isError ? 7000 : 4000);
  }
  const fail = (e) => toast(e.message || String(e), true);

  /** Disable a button while its async action runs. */
  async function busy(btn, fn) {
    if (btn.disabled) return;
    btn.disabled = true;
    try { return await fn(); } catch (e) { fail(e); } finally { btn.disabled = false; }
  }

  const money = (n) => (n === null || n === undefined ? "—" : `${n < 0 ? "-" : ""}${state.config.currency_symbol}${Math.abs(n).toFixed(2)}`);
  function dur(minutes) {
    minutes = Math.round(minutes || 0);
    const hrs = Math.floor(minutes / 60), m = minutes % 60;
    if (!hrs) return `${m}m`;
    return m ? `${hrs}h ${m}m` : `${hrs}h`;
  }
  const hours = (n) => (n ? `${Number(n).toFixed(1).replace(/\.0$/, "")}h` : "—");
  function localISO(d = new Date()) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }
  function parseDay(s) {
    if (!s || !/^\d{4}-\d{2}-\d{2}/.test(s)) return null;
    const [y, m, d] = s.slice(0, 10).split("-").map(Number);
    return new Date(y, m - 1, d);
  }
  function niceDate(s) {
    const d = parseDay(s);
    return d ? d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "";
  }
  function daysUntil(s) {
    const d = parseDay(s);
    if (!d) return null;
    const t = new Date(); t.setHours(0, 0, 0, 0);
    return Math.round((d - t) / 86400000);
  }
  function countdown(s) {
    const n = daysUntil(s);
    if (n === null) return "No release date";
    if (n === 0) return "Out today";
    if (n === 1) return "Out tomorrow";
    if (n > 1) return `Out in ${n} days`;
    return n === -1 ? "Released yesterday" : `Released ${-n} days ago`;
  }
  const when = (s) => (s ? `${niceDate(s)}${s.length > 10 ? " " + s.slice(11, 16) : ""}` : "");
  const scoreClass = (n) => (n >= 75 ? "hi" : n >= 50 ? "mid" : "lo");

  /**
   * The progress bar under "My playtime" and on cards.
   * A completed game (in the Completed list, or its completion type is main, extras or 100%) is always full and green,
   * whatever was logged. An abandoned game keeps its real percentage in a muted colour.
   * `animate` plays the one-time shimmer; cards leave it off so a re-render never replays it.
   */
  function progressBar(g, animate) {
    const t = g.time_to_beat || {};
    // Aim at the time that matches how far I took the game, when HowLongToBeat has it.
    const goal = g.completion === "extras" && t.extra ? ["main + extras", t.extra] : g.completion === "complete" && t.complete ? ["100%", t.complete] : ["main story", t.main];
    const main = goal[1];
    const abandoned = g.completion === "abandoned";
    const completed = !abandoned && (g.list === "completed" || g.completion === "main" || g.completion === "extras" || g.completion === "complete");
    // A finished run shows the time of the newest run; anything else shows time not yet part of a finished run.
    const mins = (completed || abandoned ? g.latest_minutes : g.current_minutes) ?? g.played_minutes ?? 0;
    if (!completed && !main && !mins) return null;
    const played = mins / 60;
    const pct = completed ? 100 : main ? Math.min(100, (played / main) * 100) : 0;
    let label;
    if (completed) {
      label = [h("span", { class: "tick", "aria-hidden": "true", text: "✓" }),
        (mins ? `Completed in ${dur(mins)}` : "Completed") + (main ? ` (typical ${hours(main)})` : "")];
    } else if (abandoned) {
      label = `Abandoned at ${dur(mins)}`;
    } else {
      label = main ? `${dur(mins)} of ${hours(main)} ${goal[0]}` : `${dur(mins)} played`;
    }
    const cls = "progress" + (completed ? " complete" + (animate ? " fresh" : "") : abandoned ? " abandoned" : pct >= 100 ? " done" : "");
    const showBar = completed || main;
    return h("div", { class: "progress-block" },
      h("div", { class: "progress-label" }, h("span", {}, label), showBar ? h("span", { text: `${Math.round(pct)}%` }) : null),
      showBar ? h("div", { class: cls, role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(Math.round(pct)) },
        h("span", { style: `width:${pct}%` })) : null);
  }

  // ------------------------------------------------------------- loading --
  async function loadAll() {
    let g, e;
    try {
      [g, e] = await Promise.all([api("/api/games"), api("/api/events")]);
    } catch (err) {
      // Offline (for example an installed app away from home): show the last screen this browser saw, read-only.
      const snap = err.offline && readSnapshot();
      if (!snap) throw err;
      state.games = snap.games; state.events = snap.events;
      setOffline(true);
      render();
      return;
    }
    setOffline(false);
    state.games = g.games;
    state.events = e.events;
    saveSnapshot();
    render();
    backfillTtb();
  }
  function saveSnapshot() {
    // Long text is left out so the copy stays small.
    const games = state.games.map(({ description, my_review, ...rest }) => rest);
    const at = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString();   // local time
    store.set("gt.snapshot", JSON.stringify({ at, games, events: state.events, config: state.config }));
  }
  function readSnapshot() {
    try { const s = JSON.parse(store.get("gt.snapshot") || "null"); return s && Array.isArray(s.games) ? s : null; } catch (e) { return null; }
  }
  function setOffline(on) {
    state.offline = on;
    const el = $("offline-note");
    if (!el) return;
    el.hidden = !on;
    if (on) {
      const snap = readSnapshot();
      el.textContent = "Offline: showing last saved screen" + (snap && snap.at ? ` (from ${when(snap.at.slice(0, 19))})` : "") + ". Changes need a connection.";
    }
  }
  const refresh = () => loadAll().catch(fail);

  function matches(g) {
    if (state.platform && g.platform !== state.platform && !(g.platforms || []).includes(state.platform)) return false;
    if (state.genre && !(g.genres || []).includes(state.genre)) return false;
    const q = state.filter.trim().toLowerCase();
    if (!q) return true;
    const hay = [g.title, g.platform, g.edition, g.notes, ...(g.genres || []), ...(g.platforms || [])].join(" ").toLowerCase();
    return q.split(/\s+/).every((w) => hay.includes(w));
  }

  function sortGames(list, games) {
    const byTitle = (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: "base" });
    // Games missing the value being sorted on always go last.
    const by = (get, dir) => (a, b) => {
      const x = get(a), y = get(b);
      const xn = x === null || x === undefined || x === "", yn = y === null || y === undefined || y === "";
      if (xn || yn) return (xn ? 1 : 0) - (yn ? 1 : 0) || byTitle(a, b);
      return (x < y ? -1 : x > y ? 1 : 0) * dir || byTitle(a, b);
    };
    const chosen = {
      title: byTitle, user: by((g) => g.user_score, -1), mine: by((g) => g.my_rating, -1),
      ttb: by((g) => g.time_to_beat.main, 1), release_new: by((g) => g.release_date, -1), release_old: by((g) => g.release_date, 1),
      price: by((g) => g.price_paid, -1), added: by((g) => g.created_at, -1), played: by((g) => g.played_minutes || null, -1),
    }[state.sort];
    if (chosen) return games.sort(chosen);
    if (list === "preorder") {
      // Soonest release first; games without a date go last.
      return games.sort((a, b) => (a.release_date || "9999").localeCompare(b.release_date || "9999") || byTitle(a, b));
    }
    return games.sort((a, b) => (b.priority - a.priority) || byTitle(a, b));
  }

  // -------------------------------------------------------------- render --
  function renderTabs() {
    const nav = $("tabs");
    nav.replaceChildren();
    const mk = (id, label, count) => h("button", {
      class: "tab", type: "button", role: "tab", "data-tab": id, "aria-selected": String(state.tab === id), "aria-label": label,
      onclick: () => { state.tab = id; state.platform = ""; state.genre = ""; store.set("gt.tab", id); render(); if (isMobile()) window.scrollTo(0, 0); },
    }, h("span", { class: "tab-long", text: label }), h("span", { class: "tab-short", "aria-hidden": "true", text: SHORT_LABEL[id] }),
      count === undefined ? null : h("span", { class: "count", text: String(count) }));
    for (const l of LISTS) nav.append(mk(l.id, l.label, state.games.filter((g) => g.list === l.id).length));
    nav.append(mk("stats", "Stats"));
    // Phones: Tools lives in the bottom tab bar instead of the header.
    nav.append(h("button", { class: "tab tab-tools" + (state.healthWarn ? " warn-dot" : ""), type: "button", "data-tools": "", "aria-label": "Tools", onclick: openTools },
      h("span", { class: "tab-short", text: "Tools" })));
  }

  function render() {
    if (state.tab !== "stats" && !LIST_LABEL[state.tab]) state.tab = "playing";
    renderTabs();
    const main = $("main");
    renderSoon();
    if (state.tab === "stats") { renderToolbar(0); renderStats(main); return; }
    const games = sortGames(state.tab, state.games.filter((g) => g.list === state.tab && matches(g)));
    renderToolbar(games.length);
    main.replaceChildren();
    const group = state.group === "completion" && state.tab !== "completed" ? "none" : state.group;
    if (state.tab === "wishlist" && group === "none") { renderWishlist(main, games); return; }
    if (!games.length) { main.append(emptyBox()); return; }
    if (group === "none") { main.append(h("div", { class: "grid" }, games.map(card))); return; }
    const key = (g) => (group === "platform" ? g.platform || g.platforms[0] || "No platform"
      : group === "genre" ? g.genres[0] || "No genre"
      : group === "year" ? (g.release_date || "").slice(0, 4) || "No release date"
      : COMPLETION[g.completion] || "Not set");
    const groups = new Map();
    for (const g of games) { const k = key(g); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(g); }
    const names = [...groups.keys()].sort((a, b) => (/^No[t ]/.test(a) - /^No[t ]/.test(b)) || (group === "year" ? b.localeCompare(a) : a.localeCompare(b)));
    for (const name of names) {
      main.append(h("section", { class: "event-block", "data-group": name },
        h("div", { class: "section-head" }, h("h2", { text: name }), h("span", { class: "chip", text: `${groups.get(name).length}` })),
        h("div", { class: "grid" }, groups.get(name).map(card))));
    }
  }

  /** Smallest card width in px. The grid fits as many cards per row as the space allows and stretches them to fill it. */
  function cardSize() {
    const n = parseInt(store.get("gt.cardsize"), 10);
    return n >= 160 && n <= 560 ? n : 360;
  }
  function applyCardSize() { document.documentElement.style.setProperty("--card-min", cardSize() + "px"); }
  applyCardSize();

  /** Sort, group and filter controls for the list being shown. */
  function renderToolbar(shown) {
    const bar = $("toolbar");
    const inList = state.tab === "stats" ? [] : state.games.filter((g) => g.list === state.tab);
    bar.hidden = !inList.length;
    if (bar.hidden) { bar.replaceChildren(); return; }
    const uniq = (lists) => [...new Set(lists.flat().filter(Boolean))].sort((a, b) => a.localeCompare(b));
    const platforms = uniq(inList.map((g) => [g.platform, ...(g.platforms || [])]));
    const genres = uniq(inList.map((g) => g.genres || []));
    const sel = (id, label, options, value, onchange) => h("label", { class: "tool" }, label,
      h("select", { id, onchange: (ev) => onchange(ev.target.value) }, options.map(([v, t]) => h("option", { value: v, selected: v === value, text: t }))));
    const groups = GROUPS.filter(([v]) => v !== "completion" || state.tab === "completed")
      .map(([v, t]) => (v === "none" && state.tab === "wishlist" ? [v, "Event"] : [v, t]));
    const active = state.platform || state.genre || state.filter.trim();
    const controls = () => [
      sel("sort-select", "Sort", SORTS, state.sort, (v) => { state.sort = v; store.set("gt.sort", v); render(); }),
      sel("group-select", "Group by", groups, groups.some(([v]) => v === state.group) ? state.group : "none", (v) => { state.group = v; store.set("gt.group", v); render(); }),
      platforms.length ? sel("platform-select", "Platform", [["", "All platforms"], ...platforms.map((p) => [p, p])], state.platform, (v) => { state.platform = v; render(); }) : null,
      genres.length ? sel("genre-select", "Genre", [["", "All genres"], ...genres.map((p) => [p, p])], state.genre, (v) => { state.genre = v; render(); }) : null,
      h("label", { class: "tool tool-size" }, "Card size",
        h("input", { type: "range", id: "card-size", min: "160", max: "560", step: "20", value: String(cardSize()),
          oninput: (ev) => { store.set("gt.cardsize", ev.target.value); applyCardSize(); } })),
    ];
    const changed = [state.sort !== "default", state.group !== "none", state.platform, state.genre].filter(Boolean).length;
    fill(bar,
      isMobile() ? h("button", { class: "btn", type: "button", id: "filters-btn", onclick: () => openFilters(controls) },
        changed ? `Filters (${changed})` : "Filters") : controls(),
      h("div", { class: "tool-end" },
        h("span", { class: "tool-count", id: "tool-count", text: active ? `${shown} of ${inList.length} shown` : `${inList.length} game${inList.length === 1 ? "" : "s"}` }),
        active ? h("button", { class: "btn", type: "button", id: "clear-filters", onclick: () => { state.platform = ""; state.genre = ""; state.filter = ""; $("filter").value = ""; render(); } }, "Clear filters") : null,
        state.tab === "backlog" ? h("button", { class: "btn btn-primary", type: "button", id: "pick-btn", onclick: () => openPicker() }, "What should I play?") : null));
  }

  /** Phones: sort, group, filter and card size in a bottom sheet. */
  function openFilters(controls) {
    const dlg = $("filters-dialog");
    const box = h("div", { class: "filter-sheet" });
    const draw = () => fill(box, controls());
    draw();
    const close = showDialog(dlg, "Filters", "filters-title", [box], [
      h("button", { class: "btn", type: "button", id: "filters-reset", onclick: () => {
        state.sort = "default"; state.group = "none"; state.platform = ""; state.genre = "";
        store.set("gt.sort", "default"); store.set("gt.group", "none"); render(); close();
      } }, "Reset"),
      h("button", { class: "btn btn-primary", type: "button", onclick: () => close() }, "Done")]);
  }

  /** Pre-orders and wishlist games coming out within 30 days (and pre-orders that came out this week). */
  function renderSoon() {
    const box = $("soon");
    const rows = state.tab === "stats" ? [] : state.games
      .filter((g) => (g.list === "preorder" || g.list === "wishlist") && g.release_date)
      .map((g) => ({ g, n: daysUntil(g.release_date) }))
      .filter((x) => x.n !== null && x.n <= 30 && x.n >= (x.g.list === "preorder" ? -7 : 0))
      .sort((a, b) => a.n - b.n || a.g.title.localeCompare(b.g.title));
    box.hidden = !rows.length;
    if (box.hidden) { box.replaceChildren(); return; }
    const when = (n) => (n < 0 ? "out now" : n === 0 ? "today" : n === 1 ? "tomorrow" : `in ${n} days`);
    fill(box, h("strong", { text: "Releasing soon" }),
      rows.slice(0, 8).map(({ g, n }) => h("button", { class: "soon-item" + (n <= 0 ? " now" : ""), type: "button", "data-id": g.id, onclick: () => openDetail(g.id),
        title: `${niceDate(g.release_date)} · ${LIST_LABEL[g.list]}` }, h("b", { text: g.title }), h("span", { text: `${when(n)}${g.list === "wishlist" ? " · wishlist" : ""}` }))),
      rows.length > 8 ? h("span", { class: "tool-count", text: `+${rows.length - 8} more` }) : null);
  }

  function emptyBox(small) {
    const total = state.games.filter((g) => g.list === state.tab).length;
    const text = total && (state.filter.trim() || state.platform || state.genre)
      ? "No games match your filter."
      : `Nothing in ${LIST_LABEL[state.tab]} yet. Use “+ Add game” to get started.`;
    return h("div", { class: "empty" + (small ? " small" : ""), text });
  }

  function renderWishlist(main, games) {
    main.append(h("div", { class: "section-head" },
      h("h2", { text: "Wishlist by event" }), h("span", { class: "spacer" }),
      h("button", { class: "btn", type: "button", id: "new-event-btn", onclick: () => openEvent(null) }, "+ New event")));
    const known = new Set(state.events.map((e) => e.id));
    for (const ev of state.events) {
      const mine = games.filter((g) => g.event_id === ev.id);
      if (!mine.length && state.filter.trim()) continue;
      const when = ev.date ? `${niceDate(ev.date)}${daysUntil(ev.date) > 0 ? ` · in ${daysUntil(ev.date)} days` : ""}` : "No date set";
      main.append(h("section", { class: "event-block", "data-event": ev.id },
        h("div", { class: "section-head" },
          h("h2", { text: ev.name }), h("span", { class: "chip", text: when }), h("span", { class: "spacer" }),
          h("button", { class: "btn", type: "button", onclick: () => openEvent(ev) }, "Edit event")),
        ev.notes ? h("p", { class: "section-sub", text: ev.notes }) : null,
        mine.length ? h("div", { class: "grid" }, mine.map(card))
          : h("div", { class: "empty small", text: "No games under this event yet. Open a wishlist game and pick this event." })));
    }
    const loose = games.filter((g) => !g.event_id || !known.has(g.event_id));
    if (loose.length || !state.events.length) {
      main.append(h("section", { class: "event-block" },
        h("div", { class: "section-head" }, h("h2", { text: state.events.length ? "No event" : "Wishlist" })),
        loose.length ? h("div", { class: "grid" }, loose.map(card)) : emptyBox(true)));
    }
  }

  // Score chips. The Metacritic user score (0-10) comes first; the critic score is only a fallback on cards.
  const userChip = (g, long) => (g.user_score === null || g.user_score === undefined ? null
    : h("span", { class: `chip score ${scoreClass(g.user_score * 10)}`, title: "Metacritic user score (out of 10)", text: `${long ? "User score" : "User"} ${Number(g.user_score).toFixed(1)}` }));
  const criticChip = (g, long) => (g.metacritic === null || g.metacritic === undefined ? null
    : h("span", { class: `chip score ${scoreClass(g.metacritic)}`, title: "Metacritic critic score (out of 100)", text: `${long ? "Critic score" : "Critics"} ${g.metacritic}` }));

  // Time to beat on the card: all three HowLongToBeat figures, or RAWG's average when that is all there is.
  function ttbRow(g) {
    const t = g.time_to_beat;
    if (!t || !(t.main || t.extra || t.complete)) return null;
    if (t.source === "rawg") {
      return h("div", { class: "card-ttb", title: "RAWG average playtime (HowLongToBeat had nothing)" },
        h("span", {}, "Average playtime ", h("b", { text: hours(t.main) })));
    }
    const item = (label, v) => h("span", {}, label + " ", h("b", { text: hours(v) }));
    return h("div", { class: "card-ttb", title: t.source === "demo" ? "Made-up times for this demo game" : "Time to beat from HowLongToBeat" },
      item("Main", t.main), item("+ Extras", t.extra), item("100%", t.complete));
  }

  // Games that were never looked up get their user score and times fetched quietly, one at a time, so cards fill in by themselves.
  const ttbTried = new Set();
  const scoreTried = new Set();
  let ttbRunning = false;
  async function backfillTtb() {
    if (ttbRunning) return;
    ttbRunning = true;
    try {
      for (;;) {
        const s = state.games.find((x) => !x.mc_checked_at && !scoreTried.has(x.id));
        if (!s) break;
        scoreTried.add(s.id);
        try {
          const r = await api(`/api/games/${s.id}/userscore`, { method: "POST", body: { refresh: false } });
          const i = state.games.findIndex((x) => x.id === s.id);
          if (i >= 0) { state.games[i] = r.game; render(); }
        } catch (e) { /* stays blank; Refresh in the details window still works */ }
      }
      for (;;) {
        const g = state.games.find((x) => !x.time_to_beat.checked_at && !ttbTried.has(x.id));
        if (!g) break;
        ttbTried.add(g.id);
        try {
          const r = await api(`/api/games/${g.id}/timetobeat`, { method: "POST", body: { refresh: false } });
          const cur = state.games.find((x) => x.id === g.id);
          if (cur) { cur.time_to_beat = r.time_to_beat; render(); }
        } catch (e) { /* stays blank; Refresh in the details window still works */ }
      }
    } finally { ttbRunning = false; }
  }

  function card(g) {
    const open = () => openDetail(g.id);
    const stop = (fn) => (ev) => { ev.stopPropagation(); fn(ev); };

    const meta = [];
    if (g.list === "preorder") {
      meta.push(h("span", {}, h("strong", { text: countdown(g.release_date) }), g.release_date ? ` · ${niceDate(g.release_date)}` : ""));
      if (g.price_paid !== null) meta.push(h("span", {}, "Price ", h("strong", { text: money(g.price_paid) })));
      if (g.edition) meta.push(h("span", {}, "Edition ", h("strong", { text: g.edition })));
      if (g.platform) meta.push(h("span", {}, "On ", h("strong", { text: g.platform })));
    } else {
      if (g.release_date) meta.push(h("span", { text: (daysUntil(g.release_date) > 0 ? "Releases " : "Released ") + niceDate(g.release_date) }));
      if (g.platform) meta.push(h("span", { text: g.platform }));
      else if (g.platforms.length) meta.push(h("span", { text: g.platforms.slice(0, 3).join(", ") + (g.platforms.length > 3 ? "…" : "") }));
      if (g.edition && g.edition.toLowerCase() !== "standard") meta.push(h("span", { text: g.edition }));
      if (g.price_paid !== null && g.list !== "wishlist") meta.push(h("span", { text: `Paid ${money(g.price_paid)}` }));
    }

    const chips = [];
    const mineChips = [];
    if (g.my_rating !== null && g.my_rating !== undefined) mineChips.push(h("span", { class: "chip mine", title: "My rating (out of 10)", text: `Me ${Number(g.my_rating).toFixed(1).replace(/\.0$/, "")}` }));
    if (g.completion && COMPLETION[g.completion]) mineChips.push(h("span", { class: "chip" + (g.completion === "abandoned" ? " dropped" : " finished"), text: COMPLETION[g.completion] }));
    if (g.active_playthrough && g.active_playthrough.number > 1) mineChips.push(h("span", { class: "chip run", title: "Replay in progress", text: `Run ${g.active_playthrough.number}` }));
    else if (g.completion_count > 1) mineChips.push(h("span", { class: "chip run", title: "Times completed", text: `Finished ${g.completion_count}×` }));
    const score = userChip(g) || criticChip(g);
    if (score) chips.push(score);
    chips.push(...mineChips);
    for (const name of g.genres.slice(0, 3)) chips.push(h("span", { class: "chip", text: name }));

    const moves = (MOVES[g.list] || []).map(([label, target, primary]) => h("button", {
      class: "btn" + (primary ? " btn-primary" : ""), type: "button", "data-move": target,
      onclick: stop((ev) => busy(ev.currentTarget, async () => {
        if (g.list === "completed" && target === "playing") {
          // Replay starts a new playthrough rather than reopening the finished one.
          const r = await api(`/api/games/${g.id}/replay`, { method: "POST" });
          const run = r.game.active_playthrough;
          toast(`Started playthrough #${run ? run.number : ""} of “${g.title}”.`);
        } else if (target === "completed") {
          const before = g.list;
          await api(`/api/games/${g.id}/finish`, { method: "POST", body: { status: "completed" } });
          toast(`Marked “${g.title}” completed.`, false, { label: "Undo", ms: 10000,
            run: () => api(`/api/games/${g.id}/reopen`, { method: "POST", body: { list: before } }).then(() => loadAll()).catch(fail) });
        } else {
          await api(`/api/games/${g.id}/move`, { method: "POST", body: { list: target } });
          toast(`Moved “${g.title}” to ${LIST_LABEL[target]}.`);
        }
        await loadAll();
      })),
    }, label));

    return h("article", {
      class: "card", tabindex: "0", "data-id": g.id, "aria-label": `${g.title}. Open details.`,
      onclick: open,
      onkeydown: (ev) => { if (ev.target === ev.currentTarget && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); open(); } },
    },
      h("img", { class: "cover", src: asset(g.cover_url), alt: "", loading: "lazy", onerror: (ev) => { if (!ev.target.dataset.fb) { ev.target.dataset.fb = "1"; ev.target.src = PLACEHOLDER; } } }),
      h("div", { class: "card-body" },
        h("div", { class: "card-title" },
          h("h3", { text: g.title }),
          h("button", {
            class: "btn btn-icon star" + (g.priority ? " on" : ""), type: "button", "aria-pressed": String(g.priority),
            title: g.priority ? "Remove priority" : "Mark as priority", "aria-label": g.priority ? "Remove priority" : "Mark as priority",
            onclick: stop((ev) => busy(ev.currentTarget, async () => {
              await api(`/api/games/${g.id}`, { method: "PATCH", body: { priority: !g.priority } });
              await loadAll();
            })),
          }, g.priority ? "★" : "☆")),
        meta.length ? h("div", { class: "meta" }, meta) : null,
        chips.length ? h("div", { class: "chips" }, chips) : null,
        ttbRow(g),
        g.list === "wishlist" || g.list === "preorder" ? null : progressBar(g, false),
        g.notes ? h("div", { class: "note-snip", text: g.notes }) : null,
        h("div", { class: "card-actions" },
          moves,
          h("button", {
            class: "btn btn-icon btn-danger", type: "button", title: "Delete game", "aria-label": `Delete ${g.title}`,
            onclick: stop((ev) => deleteGame(g, ev.currentTarget)),
          }, trashIcon()))));
  }

  async function deleteGame(g, btn) {
    if (!confirm(`Delete “${g.title}” and its logged playtime? You can undo it straight after, or restore it from Tools > Trash for 30 days.`)) return false;
    let ok = false;
    await busy(btn, async () => {
      await api(`/api/games/${g.id}`, { method: "DELETE" });
      ok = true;
      let item = null;
      try { item = (await api("/api/trash")).items.find((t) => t.game_id === g.id) || null; } catch (e) { /* then Undo just isn't offered */ }
      toast(`Deleted ${g.title}.`, false, item ? { label: "Undo", ms: 10000, run: () => restoreTrash(item) } : null);
      await loadAll();
    });
    return ok;
  }
  async function restoreTrash(item) {
    try {
      await api(`/api/trash/${item.id}/restore`, { method: "POST" });
      toast(`Restored ${item.title}.`);
      await loadAll();
      return true;
    } catch (e) { fail(e); return false; }
  }

  // ---------------------------------------------------------- dialogs ----
  function showDialog(dlg, title, titleId, bodyKids, footKids, onClose) {
    const close = () => { if (!onClose || onClose() !== false) dlg.close(); };
    const homeToasts = () => { if (dlg.contains($("toasts"))) document.body.append($("toasts")); };
    homeToasts();
    dlg.onclose = homeToasts;
    fill(dlg, 
      h("div", { class: "modal-head" },
        h("h2", { id: titleId, text: title }),
        h("button", { class: "btn btn-icon btn-ghost", type: "button", "aria-label": "Close", onclick: close }, "✕")),
      h("div", { class: "modal-body" }, bodyKids),
      footKids ? h("div", { class: "modal-foot" }, footKids) : null);
    dlg.oncancel = (ev) => { ev.preventDefault(); close(); };            // Esc key
    dlg.onclick = (ev) => { if (ev.target === dlg) close(); };            // click on the backdrop
    if (!dlg.open) dlg.showModal();
    return close;
  }

  function eventSelect(selected) {
    return h("select", { name: "event_id" },
      h("option", { value: "", text: "No event" }),
      state.events.map((e) => h("option", { value: String(e.id), selected: e.id === selected, text: e.name + (e.date ? ` (${niceDate(e.date)})` : "") })));
  }
  function listSelect(selected) {
    return h("select", { name: "list" }, LISTS.map((l) => h("option", { value: l.id, selected: l.id === selected, text: l.label })));
  }

  // ----- add game -----
  function openAdd() {
    const dlg = $("add-dialog");
    const startList = LIST_LABEL[state.tab] ? state.tab : "backlog";
    const listSel = listSelect(startList);
    const evSel = eventSelect(null);
    const evWrap = h("label", {}, "Wishlist event", evSel);
    const syncEvent = () => { evWrap.hidden = listSel.value !== "wishlist"; };
    listSel.addEventListener("change", syncEvent);
    syncEvent();
    const target = () => ({ list: listSel.value, event_id: listSel.value === "wishlist" && evSel.value ? Number(evSel.value) : null });

    const results = h("div", { class: "results", id: "search-results" });
    const searchInput = h("input", { type: "search", id: "search-input", placeholder: "Search for a game…", autocomplete: "off" });
    let searchSeq = 0;
    // Where search results come from. RAWG covers every platform but needs a key; the Steam store needs none.
    let source = state.config.rawg_enabled && store.get("gt.source") !== "steam" ? "rawg" : "steam";
    const SOURCE_NAME = { rawg: "RAWG", steam: "Steam" };
    const sourceHint = h("p", { class: "hint", id: "source-hint" });
    const sourceBtns = Object.keys(SOURCE_NAME).map((id) => h("button", {
      class: "seg-btn", type: "button", role: "radio", "data-source": id, disabled: id === "rawg" && !state.config.rawg_enabled,
      title: id === "rawg" && !state.config.rawg_enabled ? "Needs a RAWG API key" : null,
      onclick: () => { source = id; store.set("gt.source", id); syncSource(); results.replaceChildren(); if (searchInput.value.trim().length >= 2) runSearch(searchBtn); else searchInput.focus(); },
    }, SOURCE_NAME[id]));
    const syncSource = () => {
      for (const b of sourceBtns) b.setAttribute("aria-checked", String(b.dataset.source === source));
      sourceHint.textContent = source === "steam"
        ? "Steam: PC games sold on the Steam store. Fills in cover, release date, genres, description and base price."
        : "RAWG: games on every platform. Fills in cover, release date, platforms, genres, critic score and description.";
    };
    syncSource();
    const runSearch = async (btn) => {
      const q = searchInput.value.trim();
      if (q.length < 2) { results.replaceChildren(h("p", { class: "hint", text: "Type at least two letters." })); return; }
      const seq = ++searchSeq;
      const from = source;
      results.replaceChildren(h("p", { class: "hint", text: `Searching ${SOURCE_NAME[from]}…` }));
      await busy(btn, async () => {
        try {
          const data = await api(`/api/search?q=${encodeURIComponent(q)}${from === "steam" ? "&source=steam" : ""}`);
          if (seq !== searchSeq) return;
          if (!data.results.length) {
            const other = from === "steam" ? (state.config.rawg_enabled ? "switch to RAWG, " : "") : "switch to Steam, ";
            results.replaceChildren(h("p", { class: "hint", id: "no-results", text: `No results on ${SOURCE_NAME[from]}. Check the spelling, ${other}or add it manually below.` }));
            return;
          }
          results.replaceChildren(...data.results.map((r) => h("div", { class: "result" },
            h("img", { src: r.cover_url || PLACEHOLDER, alt: "", loading: "lazy", referrerpolicy: "no-referrer", onerror: (ev) => { if (!ev.target.dataset.fb) { ev.target.dataset.fb = "1"; ev.target.src = PLACEHOLDER; } } }),
            h("div", { class: "info" },
              h("b", { text: r.title }),
              h("span", { text: [r.steam_appid ? "Steam" : (r.release_date ? r.release_date.slice(0, 4) : "TBA"), r.platforms.slice(0, 4).join(", "), r.metacritic ? `Metacritic ${r.metacritic}` : ""].filter(Boolean).join(" · ") })),
            h("button", { class: "btn btn-primary", type: "button", onclick: (ev) => { const addBtn = ev.currentTarget; busy(addBtn, async () => {
              const out = await api("/api/games", { method: "POST", body: { ...(r.steam_appid ? { steam_lookup: r.steam_appid } : { rawg_id: r.rawg_id }), ...target() } });
              toast(`Added “${out.game.title}” to ${LIST_LABEL[out.game.list]}.`);
              if (out.warning) toast(out.warning, true);
              addBtn.textContent = "Added";
              await loadAll();
            }); } }, "Add"))));
        } catch (e) {
          results.replaceChildren(h("p", { class: "hint err", text: e.message }));
        }
      });
    };
    const searchBtn = h("button", { class: "btn", type: "button", onclick: (ev) => runSearch(ev.currentTarget) }, "Search");
    searchInput.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); runSearch(searchBtn); } });

    const manualTitle = h("input", { type: "text", id: "manual-title", placeholder: "Game title", maxlength: "300", autocomplete: "off" });
    const addManual = (btn) => busy(btn, async () => {
      const title = manualTitle.value.trim();
      if (!title) { manualTitle.focus(); throw new Error("Type a title first."); }
      const out = await api("/api/games", { method: "POST", body: { title, ...target() } });
      toast(`Added “${out.game.title}” to ${LIST_LABEL[out.game.list]}.`);
      manualTitle.value = "";
      await loadAll();
      dlg.close();
      openDetail(out.game.id);
    });
    const manualBtn = h("button", { class: "btn", type: "button", id: "manual-add-btn", onclick: (ev) => addManual(ev.currentTarget) }, "Add manually");
    manualTitle.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); addManual(manualBtn); } });

    const body = [h("div", { class: "form-grid" }, h("label", {}, "Add to list", listSel), evWrap)];
    body.push(
      h("div", {},
        h("div", { class: "search-head" }, h("label", { for: "search-input", text: "Search for a game" }),
          h("div", { class: "seg", id: "source-switch", role: "radiogroup", "aria-label": "Search source" }, sourceBtns)),
        h("div", { class: "inline", style: "margin-top:6px" }, searchInput, searchBtn), sourceHint),
      results);
    if (!state.config.rawg_enabled) {
      body.push(h("div", { class: "notice", id: "no-key-notice" },
        "RAWG search is off because no RAWG API key is set, so only Steam can be searched. Add ",
        h("code", { text: "RAWG_API_KEY" }), " to the container's environment (free key at ",
        h("a", { href: "https://rawg.io/apidocs", target: "_blank", rel: "noopener", text: "rawg.io/apidocs" }),
        ") and restart to search console games too."));
    }
    body.push(h("div", { class: "divider", text: "or add it yourself" }));
    body.push(h("div", {}, h("label", { for: "manual-title", text: "Add manually" }), h("div", { class: "inline", style: "margin-top:6px" }, manualTitle, manualBtn),
      h("p", { class: "hint", text: "Manual games open straight away so you can fill in the details." })));

    showDialog(dlg, "Add a game", "add-title", body, [h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Close")]);
    searchInput.focus();
  }

  // ----- event -----
  function openEvent(ev) {
    const dlg = $("event-dialog");
    const name = h("input", { type: "text", name: "name", value: ev ? ev.name : "", maxlength: "200", placeholder: "e.g. Summer Game Fest" });
    const day = h("input", { type: "date", name: "date", value: ev && ev.date ? ev.date : "" });
    const notes = h("textarea", { name: "notes", placeholder: "Anything worth remembering" });
    notes.value = ev && ev.notes ? ev.notes : "";
    const save = (btn) => busy(btn, async () => {
      const payload = { name: name.value.trim(), date: day.value || null, notes: notes.value };
      if (!payload.name) { name.focus(); throw new Error("Give the event a name."); }
      if (ev) await api(`/api/events/${ev.id}`, { method: "PATCH", body: payload });
      else await api("/api/events", { method: "POST", body: payload });
      toast(ev ? "Event updated." : "Event created.");
      dlg.close();
      await loadAll();
    });
    const foot = [];
    if (ev) {
      foot.push(h("button", { class: "btn btn-danger left", type: "button", onclick: (e) => {
        if (!confirm(`Delete the event “${ev.name}”? Its games stay on your wishlist without an event.`)) return;
        busy(e.currentTarget, async () => {
          await api(`/api/events/${ev.id}`, { method: "DELETE" });
          toast("Event deleted.");
          dlg.close();
          await loadAll();
        });
      } }, "Delete event"));
    }
    foot.push(h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Cancel"),
      h("button", { class: "btn btn-primary", type: "button", id: "event-save", onclick: (e) => save(e.currentTarget) }, "Save event"));
    showDialog(dlg, ev ? "Edit event" : "New event", "event-title",
      [h("label", {}, "Name", name), h("label", {}, "Date", day), h("label", {}, "Notes", notes)], foot);
    name.focus();
  }

  // ----- game details -----
  async function openDetail(id) {
    let data;
    try { data = await api(`/api/games/${id}`); } catch (e) { fail(e); return; }
    const dlg = $("detail-dialog");
    let g = data.game;
    let sessions = data.sessions;
    let runs = data.playthroughs || [];       // newest first
    let dirty = false;
    const markDirty = () => { dirty = true; };

    const f = {
      title: h("input", { type: "text", name: "title", value: g.title, maxlength: "300" }),
      list: listSelect(g.list),
      event_id: eventSelect(g.event_id),
      release_date: h("input", { type: "date", name: "release_date", value: g.release_date || "" }),
      platform: h("input", { type: "text", name: "platform", value: g.platform || "", placeholder: "e.g. PlayStation 5", list: "platform-options" }),
      edition: h("input", { type: "text", name: "edition", value: g.edition || "", placeholder: "e.g. Steelbook" }),
      price_paid: h("input", { type: "number", name: "price_paid", value: g.price_paid ?? "", min: "0", step: "0.01", inputmode: "decimal", placeholder: "0.00" }),
      base_price: h("input", { type: "number", name: "base_price", value: g.base_price ?? "", min: "0", step: "0.01", inputmode: "decimal", placeholder: "0.00" }),
      user_score: h("input", { type: "number", name: "user_score", value: g.user_score ?? "", min: "0", max: "10", step: "0.1", inputmode: "decimal" }),
      metacritic: h("input", { type: "number", name: "metacritic", value: g.metacritic ?? "", min: "0", max: "100", step: "1", inputmode: "numeric" }),
      platforms: h("input", { type: "text", name: "platforms", value: g.platforms.join(", "), placeholder: "Comma separated" }),
      genres: h("input", { type: "text", name: "genres", value: g.genres.join(", "), placeholder: "Comma separated" }),
      description: h("textarea", { name: "description", rows: "5" }),
      notes: h("textarea", { name: "notes", rows: "3", placeholder: "Your own notes" }),
      my_rating: h("input", { type: "number", name: "my_rating", value: g.my_rating ?? "", min: "0", max: "10", step: "0.5", inputmode: "decimal", placeholder: "0 to 10" }),
      completion: h("select", { name: "completion" }, h("option", { value: "", text: "Not set" }),
        Object.entries(COMPLETION).map(([v, t]) => h("option", { value: v, selected: g.completion === v, text: t }))),
      my_review: h("textarea", { name: "my_review", rows: "3", placeholder: "What did you think?" }),
      priority: h("input", { type: "checkbox", name: "priority" }),
      purchase_date: h("input", { type: "date", name: "purchase_date", id: "purchase-date", value: g.purchase_date || "", max: "9999-12-31" }),
      store: h("input", { type: "text", name: "store", id: "purchase-store", value: g.store || "", maxlength: "300", placeholder: "e.g. Steam or Target", list: "store-options", autocomplete: "off" }),
    };
    let format = g.format || "";
    const formatBtns = FORMATS.map(([v, t]) => h("button", { class: "seg-btn", type: "button", role: "radio", "data-format": v, "aria-checked": String(format === v),
      onclick: () => { format = v; for (const b of formatBtns) b.setAttribute("aria-checked", String(b.dataset.format === format)); markDirty(); } }, t));
    const storeOptions = h("datalist", { id: "store-options" },
      [...new Set([...state.games.map((x) => x.store).filter(Boolean), ...STORES])].map((v) => h("option", { value: v })));
    f.description.value = g.description || "";
    f.notes.value = g.notes || "";
    f.my_review.value = g.my_review || "";
    f.priority.checked = g.priority;
    let steamAppId = g.steam_appid;
    for (const el of Object.values(f)) { el.addEventListener("input", markDirty); el.addEventListener("change", markDirty); }

    // --- price lookup (fills the boxes only; nothing is saved until Save) ---
    const priceHint = h("p", { class: "hint", id: "price-hint", text: "“Get base price” looks up the regular list price of the standard edition on the Steam store. It only works for Steam/PC games, and nothing is saved until you press Save." });
    const priceBtn = h("button", { class: "btn", type: "button", id: "base-price-btn", onclick: (ev) => busy(ev.currentTarget, async () => {
      priceHint.className = "hint"; priceHint.textContent = "Asking the Steam store…";
      try {
        const r = await api(`/api/games/${g.id}/base-price?title=${encodeURIComponent(f.title.value.trim() || g.title)}`);
        if (!r.found) { priceHint.className = "hint err"; priceHint.textContent = r.message; return; }
        f.price_paid.value = r.price.toFixed(2);
        f.base_price.value = r.price.toFixed(2);
        steamAppId = r.appid;
        markDirty();
        priceHint.className = "hint ok";
        priceHint.textContent = `Filled in ${r.price.toFixed(2)} ${r.currency} from Steam’s listing for “${r.name}”`
          + (r.free ? " (free to play)" : "") + (r.sale_price !== undefined ? ` (currently on sale for ${r.sale_price.toFixed(2)})` : "")
          + ". Not saved yet: adjust if you paid something different, then press Save.";
      } catch (e) { priceHint.className = "hint err"; priceHint.textContent = e.message; }
    }) }, "Get base price");

    // --- time to beat ---
    const ttbBox = h("div", {});
    const drawTtb = (t, message) => {
      const src = t.source === "demo" ? "Made-up times for this fictional demo game"
        : t.source === "hltb" ? "From HowLongToBeat" + (t.matched_name && t.matched_name !== g.title ? ` (matched “${t.matched_name}”)` : "")
        : t.source === "rawg" ? "HowLongToBeat had nothing, so this is RAWG’s average playtime"
        : t.status === "error" ? "HowLongToBeat could not be reached. Try Refresh later."
        : t.checked_at ? "No time-to-beat data found for this title" : "Not looked up yet";
      fill(ttbBox, 
        h("div", { class: "ttb" },
          h("div", {}, h("b", { text: hours(t.main) }), h("span", { text: "Main" })),
          h("div", {}, h("b", { text: hours(t.extra) }), h("span", { text: "Main + Extras" })),
          h("div", {}, h("b", { text: hours(t.complete) }), h("span", { text: "Completionist" }))),
        h("p", { class: "hint", id: "ttb-source", text: src + (t.checked_at ? ` · checked ${niceDate(t.checked_at)}` : "") + "." }),
        message ? h("p", { class: "hint err", text: message }) : null);
    };
    drawTtb(g.time_to_beat);
    const fetchTtb = async (refresh) => {
      const r = await api(`/api/games/${g.id}/timetobeat`, { method: "POST", body: { refresh } });
      g.time_to_beat = r.time_to_beat;
      drawTtb(r.time_to_beat, r.message);
      drawPlay();
      const cached = state.games.find((x) => x.id === g.id);
      if (cached) cached.time_to_beat = r.time_to_beat;
    };
    const ttbBtn = h("button", { class: "btn", type: "button", id: "ttb-refresh", onclick: (ev) => busy(ev.currentTarget, async () => {
      ttbBtn.textContent = "Checking…";
      try { await fetchTtb(true); } finally { ttbBtn.textContent = "Refresh"; }
    }) }, "Refresh");

    // --- my playtime ---
    const playBox = h("div", {});
    let wasComplete = false;
    /** The chips under the cover: list, scores, my rating, completion, release date, genres, platforms. */
    const chipsBox = h("div", { class: "chips", id: "detail-chips" });
    function drawChips() {
      fill(chipsBox,
        h("span", { class: "chip", text: LIST_LABEL[g.list] }),
        userChip(g, true), criticChip(g, true),
        g.my_rating !== null && g.my_rating !== undefined ? h("span", { class: "chip mine", text: `My rating ${Number(g.my_rating).toFixed(1).replace(/\.0$/, "")}` }) : null,
        g.completion && COMPLETION[g.completion] ? h("span", { class: "chip" + (g.completion === "abandoned" ? " dropped" : " finished"), text: COMPLETION[g.completion] }) : null,
        g.active_playthrough && g.active_playthrough.number > 1 ? h("span", { class: "chip run", text: `Playthrough #${g.active_playthrough.number}` }) : null,
        g.release_date ? h("span", { class: "chip", text: niceDate(g.release_date) }) : null,
        g.genres.map((n) => h("span", { class: "chip", text: n })),
        g.platforms.map((n) => h("span", { class: "chip", text: n })));
    }
    drawChips();
    /** Re-read the game after a playthrough change and redraw, keeping any unsaved edits in the form. */
    async function reloadDetail() {
      const d = await api(`/api/games/${g.id}`);
      g = d.game; sessions = d.sessions; runs = d.playthroughs || [];
      f.list.value = g.list;                 // the Save button sends this field, so keep it in step; other unsaved edits stay
      drawChips(); drawPlay(); drawRuns();
    }
    /** Mark completed / abandon / replay / reopen, keep the open window in step, and offer Undo where it makes sense. */
    async function runAction(kind, offerUndo) {
      const before = g.list;
      if (kind === "finish" || kind === "abandon") {
        await api(`/api/games/${g.id}/finish`, { method: "POST", body: { status: kind === "abandon" ? "abandoned" : "completed" } });
      } else if (kind === "replay") {
        await api(`/api/games/${g.id}/replay`, { method: "POST" });
      } else {
        await api(`/api/games/${g.id}/reopen`, { method: "POST", body: { list: "playing" } });
      }
      await reloadDetail();
      const run = runs[0];
      const msg = kind === "finish" ? `Marked ${g.title} completed.` : kind === "abandon" ? `Marked ${g.title} abandoned.`
        : kind === "replay" ? `Started playthrough #${run ? run.number : 1} of ${g.title}.` : `Reopened ${g.title}.`;
      if (offerUndo && (kind === "finish" || kind === "abandon")) {
        toast(msg, false, { label: "Undo", ms: 10000, run: () => api(`/api/games/${g.id}/reopen`, { method: "POST", body: { list: before } })
          .then(() => reloadDetail()).then(() => loadAll()).catch(fail) });
      } else if (offerUndo) toast(msg);
      await loadAll();
    }
    const sessionList = h("ul", { class: "session-list", id: "session-list" });
    function drawPlay() {
      const total = sessions.reduce((n, s) => n + s.minutes, 0);
      const byRun = Object.fromEntries(runs.map((r) => [r.id, r]));
      const unfinished = sessions.filter((s) => !byRun[s.playthrough_id] || byRun[s.playthrough_id].status === "playing").reduce((n, s) => n + s.minutes, 0);
      const latestRun = runs[0];
      const latest = latestRun ? sessions.filter((s) => s.playthrough_id === latestRun.id).reduce((n, s) => n + s.minutes, 0) : total;
      const bar = progressBar({ played_minutes: total, current_minutes: unfinished, latest_minutes: latest, time_to_beat: g.time_to_beat, completion: g.completion, list: g.list }, !wasComplete);
      wasComplete = !!(bar && bar.querySelector(".progress.complete"));       // the shimmer plays once, when the bar first fills
      const activeRun = runs.find((r) => r.status === "playing");
      const done = g.list === "completed" && !activeRun;
      const buttons = done
        ? [h("button", { class: "btn btn-primary", type: "button", id: "replay", onclick: (ev) => busy(ev.currentTarget, () => runAction("replay", true)) }, "Replay"),
          h("button", { class: "btn", type: "button", id: "mark-completed", "data-move": "playing", title: "Undo the last finish and keep playing that run",
            onclick: (ev) => busy(ev.currentTarget, () => runAction("reopen", true)) }, "Reopen")]
        : [h("button", { class: "btn btn-primary", type: "button", id: "mark-completed", "data-move": "completed",
            onclick: (ev) => busy(ev.currentTarget, () => runAction("finish", true)) }, "Mark completed"),
          h("button", { class: "btn", type: "button", id: "mark-abandoned", onclick: (ev) => busy(ev.currentTarget, () => runAction("abandon", true)) }, "Abandon")];
      fill(playBox,
        h("div", { class: "meta" }, h("span", {}, "Total played ", h("strong", { id: "play-total", text: dur(total) })),
          activeRun && runs.length > 1 ? h("span", {}, `Playthrough #${activeRun.number} `, h("strong", { text: dur(unfinished) })) : null,
          h("span", { text: `${sessions.length} session${sessions.length === 1 ? "" : "s"}` })),
        h("div", { class: "progress-row" },
          bar || h("p", { class: "hint", text: "Log a session to start tracking progress." }),
          h("div", { class: "btn-row" }, buttons)));
      sessionList.replaceChildren(...sessions.map((s) => h("li", {},
        h("span", { class: "when", text: s.date ? niceDate(s.date) : "No date" }),
        runs.length > 1 && byRun[s.playthrough_id] ? h("span", { class: "chip run", title: "Playthrough", text: `#${byRun[s.playthrough_id].number}` }) : null,
        h("span", { class: "dur", text: dur(s.minutes) }),
        h("span", { class: "what", text: s.note || "" }),
        h("button", { class: "btn btn-danger", type: "button", "aria-label": `Remove session from ${s.date ? niceDate(s.date) : "an unknown date"}`, onclick: (ev) => busy(ev.currentTarget, async () => {
          await api(`/api/sessions/${s.id}`, { method: "DELETE" });
          sessions = sessions.filter((x) => x.id !== s.id);
          drawPlay(); drawRuns();
          refresh();
        }) }, "Remove"))));
    }
    // --- playthroughs: each run has its own dates, status, rating and review, saved straight away ---
    const runsBox = h("div", { id: "playthroughs" });
    // Before the first playthrough, the rating fields work as they always did (saved with Save).
    const ratingPanel = h("div", { id: "game-rating" },
      h("div", { class: "form-grid" },
        h("label", {}, "My rating (0 to 10)", f.my_rating),
        h("label", {}, "How far I took it", f.completion),
        h("label", { class: "full" }, "My review", f.my_review)),
      h("p", { class: "hint", text: "Saved when you press Save." }));
    const STATUS_LABEL = { playing: "In progress", completed: "Completed", abandoned: "Abandoned" };
    function runEditor(r) {
      const minutes = sessions.filter((s) => s.playthrough_id === r.id).reduce((n, s) => n + s.minutes, 0);
      const e = {
        label: h("input", { type: "text", value: r.label || "", maxlength: "100", placeholder: `Playthrough #${r.number}` }),
        started_on: h("input", { type: "date", value: r.started_on || "", max: "9999-12-31" }),
        finished_on: h("input", { type: "date", value: r.finished_on || "", max: "9999-12-31" }),
        status: h("select", {}, Object.entries(STATUS_LABEL).map(([v, t]) => h("option", { value: v, selected: r.status === v, text: t }))),
        completion: h("select", {}, h("option", { value: "", text: "Not set" }),
          Object.entries(COMPLETION).filter(([v]) => v !== "abandoned").map(([v, t]) => h("option", { value: v, selected: r.completion === v, text: t }))),
        rating: h("input", { type: "number", value: r.rating ?? "", min: "0", max: "10", step: "0.5", inputmode: "decimal", placeholder: "0 to 10" }),
        review: h("textarea", { rows: "2", placeholder: "What did you think this time?" }),
      };
      e.review.value = r.review || "";
      const hint = h("p", { class: "hint" });
      const saveRun = h("button", { class: "btn btn-primary", type: "button", "data-run-save": r.id, onclick: (ev) => busy(ev.currentTarget, async () => {
        try {
          await api(`/api/playthroughs/${r.id}`, { method: "PATCH", body: {
            label: e.label.value, started_on: e.started_on.value || null, finished_on: e.finished_on.value || null, status: e.status.value,
            completion: e.completion.value || null, rating: e.rating.value === "" ? null : e.rating.value, review: e.review.value } });
          await reloadDetail();
          toast(`Saved playthrough #${r.number}.`);
          refresh();
        } catch (err) { hint.className = "hint err"; hint.textContent = err.message; }
      }) }, "Save playthrough");
      const delRun = h("button", { class: "btn btn-danger", type: "button", "data-run-delete": r.id, onclick: (ev) => busy(ev.currentTarget, async () => {
        if (!confirm(`Delete playthrough #${r.number}? Its play sessions are kept.`)) return;
        await api(`/api/playthroughs/${r.id}`, { method: "DELETE" });
        await reloadDetail();
        refresh();
      }) }, "Delete");
      const title = `#${r.number}${r.label ? " · " + r.label : ""}`;
      const summary = [STATUS_LABEL[r.status], r.completion ? COMPLETION[r.completion] : null, minutes ? dur(minutes) : null,
        r.rating !== null && r.rating !== undefined ? `rated ${Number(r.rating).toFixed(1).replace(/\.0$/, "")}` : null,
        r.started_on ? niceDate(r.started_on) + (r.finished_on ? " to " + niceDate(r.finished_on) : "") : null].filter(Boolean).join(" · ");
      return h("details", { class: "run", "data-run": r.id, open: r === runs[0] },
        h("summary", {}, h("b", { text: title }), h("span", { class: "muted", text: summary })),
        h("div", { class: "form-grid" },
          h("label", {}, "Name", e.label), h("label", {}, "Status", e.status),
          h("label", {}, "Started", e.started_on), h("label", {}, "Finished", e.finished_on),
          h("label", {}, "How far I took it", e.completion), h("label", {}, "My rating (0 to 10)", e.rating),
          h("label", { class: "full" }, "My review", e.review)),
        h("div", { class: "btn-row" }, saveRun, delRun), hint);
    }
    function drawRuns() {
      if (!runs.length) {
        fill(runsBox, h("p", { class: "hint", text: "Your first playthrough starts when you rate the game, mark it completed, or press Replay." }));
        ratingPanel.hidden = false;
        return;
      }
      ratingPanel.hidden = true;      // with playthroughs, the rating and review live on each run
      fill(runsBox, ...runs.map(runEditor),
        h("p", { class: "hint", text: "The game’s rating, review and completion follow its newest playthrough." }));
    }
    drawRuns();
    drawPlay();
    const sDate = h("input", { type: "date", value: localISO(), max: "9999-12-31" });
    const sHours = h("input", { type: "number", min: "0", max: "24", step: "1", inputmode: "numeric", placeholder: "0" });
    const sMins = h("input", { type: "number", min: "0", max: "59", step: "1", inputmode: "numeric", placeholder: "0" });
    const sNote = h("input", { type: "text", maxlength: "500", placeholder: "Optional note" });
    const sBtn = h("button", { class: "btn btn-primary", type: "button", id: "session-add", onclick: (ev) => busy(ev.currentTarget, async () => {
      const r = await api(`/api/games/${g.id}/sessions`, { method: "POST", body: { date: sDate.value || null, hours: sHours.value || 0, minutes: sMins.value || 0, note: sNote.value } });
      sessions = [r.session, ...sessions].sort((a, b) => (b.date || "").localeCompare(a.date || "") || b.id - a.id);
      sHours.value = ""; sMins.value = ""; sNote.value = "";
      drawPlay(); drawRuns();
      refresh();
    }) }, "Log session");

    // --- save / delete ---
    const save = (btn) => busy(btn, async () => {
      const payload = {
        title: f.title.value.trim(), list: f.list.value, event_id: f.event_id.value ? Number(f.event_id.value) : null,
        release_date: f.release_date.value || null, platform: f.platform.value, edition: f.edition.value,
        price_paid: f.price_paid.value === "" ? null : f.price_paid.value,
        base_price: f.base_price.value === "" ? null : f.base_price.value,
        metacritic: f.metacritic.value === "" ? null : f.metacritic.value,
        user_score: f.user_score.value === "" ? null : f.user_score.value,
        platforms: f.platforms.value, genres: f.genres.value,
        description: f.description.value, notes: f.notes.value, priority: f.priority.checked, steam_appid: steamAppId,
      };
      if (!runs.length) Object.assign(payload, { my_rating: f.my_rating.value === "" ? null : f.my_rating.value,
        completion: f.completion.value || null, my_review: f.my_review.value });
      if (!payload.title) { f.title.focus(); throw new Error("Title is required."); }
      await api(`/api/games/${g.id}`, { method: "PATCH", body: payload });
      await api(`/api/games/${g.id}/purchase`, { method: "PATCH", body: { purchase_date: f.purchase_date.value || null, store: f.store.value, format: format || null } });
      dirty = false;
      toast("Saved.");
      dlg.close();
      await loadAll();
    });

    const scoreHint = h("p", { class: "hint", id: "score-hint", text: g.mc_status === "demo" ? "Made-up scores for this fictional demo game."
      : g.mc_status === "ok" ? `Looked up on Metacritic${g.mc_checked_at ? " on " + niceDate(g.mc_checked_at) : ""}.`
      : g.mc_status === "not_found" ? "No matching game was found on Metacritic. You can type a score in."
      : "Scores are looked up on Metacritic by title. You can also type one in." });
    const scoreBtn = h("button", { class: "btn", type: "button", id: "score-refresh", onclick: (ev) => busy(ev.currentTarget, async () => {
      const r = await api(`/api/games/${g.id}/userscore`, { method: "POST", body: { refresh: true } });
      const i = state.games.findIndex((x) => x.id === g.id);
      if (i >= 0) state.games[i] = r.game;
      render();
      if (r.game.mc_status === "ok") {
        if (r.game.user_score !== null) f.user_score.value = r.game.user_score;
        if (f.metacritic.value === "" && r.game.metacritic !== null) f.metacritic.value = r.game.metacritic;
      }
      scoreHint.textContent = r.message || "Updated from Metacritic.";
    }) }, "Refresh");
    // --- cover art: upload a file or point at an image on the web (saved straight away) ---
    const coverHint = h("p", { class: "hint", id: "cover-hint", text: "JPEG, PNG, GIF or WebP, up to 12 MB. Cover changes are saved straight away." });
    const coverChanged = (r, message) => {
      g = r.game;
      $("detail-cover").dataset.fb = "";
      $("detail-cover").src = asset(g.cover_url);
      coverRemove.hidden = !g.cover;
      coverHint.className = "hint ok"; coverHint.textContent = message;
      refresh();
    };
    const coverFail = (e) => { coverHint.className = "hint err"; coverHint.textContent = e.message; };
    const coverFile = h("input", { type: "file", id: "cover-file", accept: "image/jpeg,image/png,image/gif,image/webp", hidden: true, onchange: async (ev) => {
      const file = ev.target.files[0];
      if (!file) return;
      const form = new FormData();
      form.append("file", file);
      ev.target.value = "";
      if (file.size > 12 * 1024 * 1024) { coverFail(new Error("That image is larger than 12 MB.")); return; }
      coverHint.className = "hint"; coverHint.textContent = "Uploading…";
      try { coverChanged(await api(`/api/games/${g.id}/cover`, { method: "POST", form }), "Cover updated."); } catch (e) { coverFail(e); }
    } });
    const coverUrl = h("input", { type: "url", id: "cover-url", placeholder: "https://… image address", autocomplete: "off", "aria-label": "Image address" });
    const coverUrlBtn = h("button", { class: "btn", type: "button", id: "cover-url-btn", onclick: (ev) => busy(ev.currentTarget, async () => {
      const url = coverUrl.value.trim();
      if (!url) { coverUrl.focus(); return; }
      coverHint.className = "hint"; coverHint.textContent = "Fetching the image…";
      try { coverChanged(await api(`/api/games/${g.id}/cover`, { method: "POST", body: { url } }), "Cover updated."); coverUrl.value = ""; } catch (e) { coverFail(e); }
    }) }, "Use address");
    const coverRemove = h("button", { class: "btn btn-danger", type: "button", id: "cover-remove", hidden: !g.cover, onclick: (ev) => busy(ev.currentTarget, async () => {
      try { coverChanged(await api(`/api/games/${g.id}/cover`, { method: "DELETE" }), "Cover removed."); } catch (e) { coverFail(e); }
    }) }, "Remove cover");
    const coverTools = h("div", { class: "cover-tools" },
      h("div", { class: "cover-row" },
        h("button", { class: "btn", type: "button", id: "cover-upload", onclick: () => coverFile.click() }, "Upload cover"), coverFile,
        h("div", { class: "inline grow" }, coverUrl, coverUrlBtn), coverRemove),
      coverHint);

    const fact = (k, v) => (v === null || v === undefined || v === "" ? null : h("div", {}, h("dt", { text: k }), h("dd", {}, v)));
    const stamp = (s) => when(s) || null;
    const platformOptions = h("datalist", { id: "platform-options" },
      [...new Set([...g.platforms, "PC", "PlayStation 5", "Xbox Series S/X", "Nintendo Switch", "Nintendo Switch 2", "Steam Deck"])].map((p) => h("option", { value: p })));

    const body = [
      h("img", { class: "big-cover", id: "detail-cover", src: asset(g.cover_url), alt: `Cover art for ${g.title}`, onerror: (ev) => { if (!ev.target.dataset.fb) { ev.target.dataset.fb = "1"; ev.target.src = PLACEHOLDER; } } }),
      coverTools,
      chipsBox,
      g.description ? h("div", { class: "desc", id: "detail-desc", text: g.description }) : h("p", { class: "hint", text: "No description yet. You can add one below." }),

      h("div", { class: "panel" },
        h("div", { class: "panel-head" }, h("h3", { text: "Time to beat" }), ttbBtn), ttbBox),

      h("div", { class: "panel" },
        h("h3", { text: "My playtime" }), playBox,
        h("div", { class: "session-form" },
          h("label", { class: "wide" }, "Date", sDate), h("label", {}, "Hours", sHours), h("label", {}, "Minutes", sMins),
          h("label", { class: "wide" }, "Note", sNote), h("div", { class: "wide" }, sBtn)),
        sessionList,
        h("p", { class: "hint", text: "Sessions are saved as soon as you log or remove them." })),

      h("div", { class: "panel", id: "playthrough-panel" },
        h("h3", { text: "Playthroughs" }), runsBox, ratingPanel),

      h("div", { class: "panel", id: "purchase-panel" },
        h("h3", { text: "Purchase" }),
        h("div", { class: "form-grid" },
          h("label", {}, "Purchase date", f.purchase_date),
          h("label", {}, "Store", f.store, storeOptions),
          h("div", { class: "full" }, h("span", { class: "label", id: "format-label", text: "Format" }),
            h("div", { class: "seg", id: "format-switch", role: "radiogroup", "aria-labelledby": "format-label" }, formatBtns))),
        h("p", { class: "hint", text: "Used for the Spending section in Stats. Saved when you press Save." })),

      h("div", { class: "panel" },
        h("h3", { text: "Details" }),
        h("div", { class: "form-grid" },
          h("label", { class: "full" }, "Title", f.title),
          h("label", {}, "List", f.list),
          h("label", {}, "Wishlist event", f.event_id),
          h("label", {}, "Release date", f.release_date),
          h("label", {}, "My platform", f.platform, platformOptions),
          h("label", {}, "Edition", f.edition),
          h("label", {}, "Metacritic user score (0 to 10)", h("div", { class: "inline" }, f.user_score, scoreBtn)),
          h("label", {}, "Metacritic critic score (0 to 100)", f.metacritic),
          h("div", { class: "full" }, scoreHint),
          h("div", { class: "full" },
            h("div", { class: "form-grid" },
              h("label", {}, "Price paid", h("div", { class: "inline" }, f.price_paid, priceBtn)),
              h("label", {}, "Base price (for savings stats)", f.base_price)),
            priceHint),
          h("label", {}, "Available on", f.platforms),
          h("label", {}, "Genres", f.genres),
          h("label", { class: "full" }, "Description", f.description),
          h("label", { class: "full" }, "Notes", f.notes),
          h("label", { class: "check full" }, f.priority, "Priority (starred games sort first)")),
        h("dl", { class: "facts" },
          fact("Purchased", g.purchase_date ? niceDate(g.purchase_date) : null), fact("Store", g.store),
          fact("Format", g.format ? g.format[0].toUpperCase() + g.format.slice(1) : null),
          fact("Added", stamp(g.created_at)), fact("Last changed", stamp(g.updated_at)), fact("Completed", stamp(g.completed_at)),
          fact("RAWG", g.rawg_slug ? h("a", { href: `https://rawg.io/games/${encodeURIComponent(g.rawg_slug)}`, target: "_blank", rel: "noopener", text: `#${g.rawg_id}` }) : (g.rawg_id ? `#${g.rawg_id}` : null)),
          fact("Steam app", g.steam_appid ? h("a", { href: `https://store.steampowered.com/app/${g.steam_appid}/`, target: "_blank", rel: "noopener", text: `#${g.steam_appid}` }) : null),
          fact("Metacritic", g.mc_slug ? h("a", { href: `https://www.metacritic.com/game/${encodeURIComponent(g.mc_slug)}/`, target: "_blank", rel: "noopener", text: g.mc_slug }) : null),
          fact("HowLongToBeat", g.time_to_beat.hltb_id ? h("a", { href: `https://howlongtobeat.com/game/${g.time_to_beat.hltb_id}`, target: "_blank", rel: "noopener", text: `#${g.time_to_beat.hltb_id}` }) : null))),
    ];

    const close = showDialog(dlg, g.title, "detail-title", body, [
      h("button", { class: "btn btn-danger left", type: "button", id: "detail-delete", onclick: async (ev) => { if (await deleteGame(g, ev.currentTarget)) dlg.close(); } }, "Delete"),
      h("button", { class: "btn", type: "button", onclick: () => close() }, "Close"),
      h("button", { class: "btn btn-primary", type: "button", id: "detail-save", onclick: (ev) => save(ev.currentTarget) }, "Save"),
    ], () => !dirty || confirm("Close without saving your changes?"));
    dlg.querySelector(".modal-body").scrollTop = 0;

    // First time this game is opened: fetch time-to-beat quietly in the background.
    if (!g.time_to_beat.checked_at) {
      ttbBtn.disabled = true; ttbBtn.textContent = "Checking…";
      fetchTtb(false).catch(() => {}).finally(() => { ttbBtn.disabled = false; ttbBtn.textContent = "Refresh"; });
    }
  }

  // --------------------------------------------------------------- stats --
  async function renderStats(main) {
    main.replaceChildren(h("div", { class: "empty", text: "Crunching the numbers…" }));
    let s, sp;
    try { [s, sp] = await Promise.all([api("/api/stats"), api("/api/stats/spending").catch(() => null)]); } catch (e) { main.replaceChildren(h("div", { class: "empty", text: e.message })); return; }
    if (state.tab !== "stats") return;
    const m = s.money, p = s.playtime, b = s.backlog;
    const tile = (k, v, sub) => h("div", { class: "tile" }, h("div", { class: "k", text: k }), h("div", { class: "v", text: v }), sub ? h("div", { class: "s", text: sub }) : null);
    const bars = (rows, fmt) => {
      const max = Math.max(1, ...rows.map((r) => r.value));
      return rows.length ? rows.map((r) => h("div", { class: "hbar" },
        h("span", { class: "name", title: r.name, text: r.name }),
        h("div", { class: "track" }, h("span", { style: `width:${(r.value / max) * 100}%` })),
        h("span", { class: "num", text: fmt ? fmt(r.value) : String(r.value) })))
        : [h("p", { class: "hint", text: "Nothing to show yet." })];
    };
    const maxMonth = Math.max(1, ...p.monthly.map((x) => x.minutes));
    const monthName = (ym) => new Date(Number(ym.slice(0, 4)), Number(ym.slice(5, 7)) - 1, 1).toLocaleDateString(undefined, { month: "short" });
    const noEst = b.backlog.games_without_estimate;

    main.replaceChildren(
      h("div", { class: "tiles", id: "stat-tiles" },
        tile("Games tracked", String(s.total_games), `${s.counts.completed} completed`),
        tile("Total completions", String(s.total_completions ?? s.counts.completed), `Across ${s.games_completed ?? s.counts.completed} game${(s.games_completed ?? s.counts.completed) === 1 ? "" : "s"}, replays included`),
        tile("Spent on owned games", money(m.spent_owned), `${m.owned_games_with_price} of ${m.owned_games} owned games have a price`),
        tile("Average price paid", money(m.average_paid), "Now Playing, Backlog and Completed"),
        tile("Savings vs base price", money(m.savings_vs_base), m.savings_games_compared ? `Across ${m.savings_games_compared} games with both prices` : "Needs a price paid and a base price"),
        tile("Pre-orders committed", money(m.preorders_committed), `${m.preorders_with_price} of ${s.counts.preorder} pre-orders priced`),
        tile("Total playtime", dur(p.total_minutes), "All logged sessions"),
        tile("Last 30 days", dur(p.last_30_days_minutes), "Playtime logged"),
        tile("Hours left in backlog", `${b.backlog.hours}h`, `${b.backlog.games} game${b.backlog.games === 1 ? "" : "s"}, main story` + (noEst ? ` · ${noEst} without an estimate` : "") + (b.playing.games ? ` · plus ${b.playing.hours}h in Now Playing` : ""))),
      h("div", { class: "stat-grid" },
        h("div", { class: "stat-box" }, h("h3", { text: "Games per list" }), bars(LISTS.map((l) => ({ name: l.label, value: s.counts[l.id] })))),
        h("div", { class: "stat-box" }, h("h3", { text: "Playtime, last 6 months" }),
          h("div", { class: "months" }, p.monthly.map((x) => h("div", { class: "month" },
            h("b", { text: x.minutes ? dur(x.minutes) : "0" }),
            h("div", { class: "bar" + (x.minutes ? "" : " zero"), style: `height:${Math.max(2, (x.minutes / maxMonth) * 75)}%` }),
            h("span", { text: monthName(x.month) }))))),
        h("div", { class: "stat-box" }, h("h3", { text: "Top platforms" }), bars(s.top_platforms.map((x) => ({ name: x.name, value: x.count })))),
        h("div", { class: "stat-box" }, h("h3", { text: "Top genres" }), bars(s.top_genres.map((x) => ({ name: x.name, value: x.count })))),
        h("div", { class: "stat-box full" }, h("h3", { text: "Most played" }),
          s.most_played.length ? h("div", { class: "table-wrap" }, h("table", { id: "most-played" },
            h("thead", {}, h("tr", {}, h("th", { text: "Game" }), h("th", { text: "List" }), h("th", { class: "num", text: "Played" }), h("th", { class: "num", text: "Price paid" }), h("th", { class: "num", text: "Cost per hour" }))),
            h("tbody", {}, s.most_played.map((r) => h("tr", {},
              h("td", { text: r.title }), h("td", { text: LIST_LABEL[r.list] || r.list }), h("td", { class: "num", text: dur(r.minutes) }),
              h("td", { class: "num", text: money(r.price_paid) }), h("td", { class: "num", text: r.cost_per_hour === null ? "—" : money(r.cost_per_hour) }))))))
            : h("p", { class: "hint", text: "Log a play session on any game to fill this in." }))),
      ...spendingSection(sp, tile, bars),
      ...statsExtras(s, tile, bars));
  }

  /** Where the money went: by year, the last 12 months, by store, digital vs physical. */
  function spendingSection(sp, tile, bars) {
    if (!sp) return [];
    const f = sp.by_format;
    const short = (n) => `${state.config.currency_symbol}${Math.round(n)}`;
    const maxM = Math.max(1, ...sp.by_month.map((x) => x.total));
    const monthName = (ym) => new Date(Number(ym.slice(0, 4)), Number(ym.slice(5, 7)) - 1, 1).toLocaleDateString(undefined, { month: "short" });
    const years = sp.by_year.map((y) => ({ name: y.year, value: y.total }));
    if (sp.undated.count) years.push({ name: "No date", value: sp.undated.total });
    const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
    return [
      h("div", { class: "section-head stats-head" }, h("h2", { id: "spending-title", text: "Spending" })),
      h("div", { class: "tiles", id: "spending-tiles" },
        tile("Spent on owned games", money(sp.total), `${plural(sp.count, "game")} with a price paid`),
        tile("Pre-orders", money(sp.preorders.total), `${plural(sp.preorders.count, "pre-order")}, counted separately`),
        tile("Digital", money(f.digital), "Owned games"),
        tile("Physical", money(f.physical), f.unknown ? `${money(f.unknown)} not marked either way` : "Owned games"),
        tile("No purchase date", money(sp.undated.total), sp.undated.count ? `${plural(sp.undated.count, "game")} without a date` : "Every priced game has a date")),
      h("div", { class: "stat-grid", id: "spending-grid" },
        h("div", { class: "stat-box" }, h("h3", { text: "By year" }), bars(years, money)),
        h("div", { class: "stat-box" }, h("h3", { text: "Last 12 months" }),
          h("div", { class: "months months-12", id: "spend-months" }, sp.by_month.map((x) => h("div", { class: "month", title: `${monthName(x.month)} ${x.month.slice(0, 4)}: ${money(x.total)}` },
            h("b", { text: x.total ? short(x.total) : "0" }),
            h("div", { class: "bar" + (x.total ? "" : " zero"), style: `height:${Math.max(2, (x.total / maxM) * 75)}%` }),
            h("span", { text: monthName(x.month) })))),
          sp.undated.count ? h("p", { class: "hint", text: `Games without a purchase date are not in this chart (${money(sp.undated.total)}).` }) : null),
        h("div", { class: "stat-box" }, h("h3", { text: "By store" }), bars(sp.by_store.map((x) => ({ name: x.store === "Unknown" ? "No store" : x.store, value: x.total })), money)),
        h("div", { class: "stat-box" }, h("h3", { text: "Digital vs physical" }),
          bars([{ name: "Digital", value: f.digital }, { name: "Physical", value: f.physical }, { name: "Not set", value: f.unknown }].filter((x) => x.value || x.name !== "Not set"), money))),
    ];
  }

  /** Year in review, how far finished games were taken, and my ratings next to Metacritic users'. */
  function statsExtras(s, tile, bars) {
    const years = s.years || [], rt = s.ratings || { rated: 0, rows: [] };
    let year = years.length ? years[0].year : null;
    const yearBox = h("div", { id: "year-body" });
    const one = (n) => Number(n).toFixed(1).replace(/\.0$/, "");
    const drawYear = () => {
      const y = years.find((x) => x.year === year);
      if (!y) { fill(yearBox, h("p", { class: "hint", text: "Nothing recorded yet. Finish a game or log a session and it shows up here." })); return; }
      fill(yearBox,
        h("div", { class: "tiles" },
          tile("Games finished", String(y.completed), y.abandoned ? `${y.abandoned} abandoned` : "Moved to Completed this year"),
          tile("Time played", dur(y.minutes), `${y.sessions} session${y.sessions === 1 ? "" : "s"} logged`),
          tile("Games added", String(y.added), "To any list"),
          tile("Spent", money(y.spent), "Owned games added this year")),
        h("div", { class: "stat-grid" },
          h("div", { class: "stat-box" }, h("h3", { text: "Finished" }),
            y.finished.length ? h("ul", { class: "plain-list", id: "year-finished" }, y.finished.map((x) => h("li", {},
              h("span", { text: x.title + (x.playthrough > 1 ? ` (playthrough #${x.playthrough})` : "") }), h("span", { class: "muted", text: niceDate(x.date) + (x.my_rating !== null && x.my_rating !== undefined ? ` · my rating ${one(x.my_rating)}` : "") }))))
              : h("p", { class: "hint", text: "No games finished this year." })),
          h("div", { class: "stat-box" }, h("h3", { text: "Most played" }), bars(y.top_games.map((x) => ({ name: x.title, value: x.minutes })), dur))));
    };
    const picker = years.length > 1 ? h("select", { id: "year-select", "aria-label": "Year", onchange: (ev) => { year = Number(ev.target.value); drawYear(); } },
      years.map((y) => h("option", { value: y.year, text: String(y.year) }))) : null;
    drawYear();
    const sign = (d) => (d === null || d === undefined ? "—" : `${d > 0 ? "+" : ""}${one(d)}`);
    return [
      h("div", { class: "section-head stats-head" }, h("h2", { id: "year-title", text: years.length === 1 ? `${year} in review` : "Year in review" }), h("span", { class: "spacer" }), picker),
      yearBox,
      h("div", { class: "stat-grid" },
        h("div", { class: "stat-box" }, h("h3", { text: "How far I took finished games" }),
          h("div", { id: "completion-bars" }, bars((s.completion || []).filter((c) => c.count || c.key).map((c) => ({ name: c.name, value: c.count }))))),
        h("div", { class: "stat-box" }, h("h3", { text: "My ratings" }),
          rt.rated ? h("div", { id: "rating-summary" },
            h("p", { class: "big-line" }, h("b", { text: one(rt.average_mine) }), ` average across ${rt.rated} rated game${rt.rated === 1 ? "" : "s"}`),
            rt.compared ? h("p", { class: "hint", text: `On the ${rt.compared} with a Metacritic user score, I average ${one(rt.average_mine_compared)} and users average ${one(rt.average_users_compared)}.` })
              : h("p", { class: "hint", text: "None of the rated games has a Metacritic user score to compare with yet." }))
            : h("p", { class: "hint", text: "Rate a game in its details window to fill this in." })),
        rt.rows.length ? h("div", { class: "stat-box full" }, h("h3", { text: "My ratings vs Metacritic users" }),
          h("div", { class: "table-wrap" }, h("table", { id: "ratings-table" },
            h("thead", {}, h("tr", {}, h("th", { text: "Game" }), h("th", { class: "num", text: "Me" }), h("th", { class: "num", text: "Users" }), h("th", { class: "num", text: "Difference" }))),
            h("tbody", {}, rt.rows.map((r) => h("tr", {}, h("td", { text: r.title }), h("td", { class: "num", text: one(r.mine) }),
              h("td", { class: "num", text: r.users === null ? "—" : Number(r.users).toFixed(1) }), h("td", { class: "num", text: sign(r.diff) }))))))) : null),
    ];
  }

  // ------------------------------------------------------ backlog picker --
  const TIME_CHOICES = [["any", "Any length", 0, Infinity], ["short", "Under 10 hours", 0, 10], ["mid", "10 to 25 hours", 10, 25], ["long", "25 to 50 hours", 25, 50], ["epic", "Over 50 hours", 50, Infinity]];
  function openPicker() {
    const dlg = $("picker-dialog");
    let choice = "any", last = null, current = null;
    const result = h("div", { id: "pick-result" });
    const pool = () => {
      const [, , lo, hi] = TIME_CHOICES.find((c) => c[0] === choice);
      return state.games.filter((g) => g.list === "backlog" && (choice === "any" || (g.time_to_beat.main && g.time_to_beat.main >= lo && g.time_to_beat.main < hi)));
    };
    // Starred games and well-reviewed games come up more often, but anything can be drawn.
    const weight = (g) => 1 + (g.priority ? 3 : 0) + (g.user_score !== null && g.user_score !== undefined ? g.user_score / 5 : g.metacritic ? g.metacritic / 50 : 1);
    const draw = () => {
      let games = pool();
      if (games.length > 1 && last !== null) games = games.filter((g) => g.id !== last);
      playBtn.disabled = !games.length; againBtn.disabled = games.length < 1;
      if (!games.length) {
        current = null;
        fill(result, h("div", { class: "empty small", text: state.games.some((g) => g.list === "backlog") ? "No backlog game has a main-story time in that range. Games without a time estimate only appear under “Any length”." : "Your backlog is empty." }));
        return;
      }
      let roll = Math.random() * games.reduce((n, g) => n + weight(g), 0);
      current = games.find((g) => (roll -= weight(g)) <= 0) || games[games.length - 1];
      last = current.id;
      const why = [current.priority ? "starred" : null, current.user_score !== null && current.user_score !== undefined ? `user score ${Number(current.user_score).toFixed(1)}` : null,
        current.time_to_beat.main ? `about ${hours(current.time_to_beat.main)} for the main story` : "no time estimate"].filter(Boolean).join(" · ");
      fill(result, h("div", { class: "pick", "data-id": current.id },
        h("img", { src: asset(current.cover_url), alt: "", onerror: (ev) => { if (!ev.target.dataset.fb) { ev.target.dataset.fb = "1"; ev.target.src = PLACEHOLDER; } } }),
        h("div", {}, h("h3", { id: "pick-title", text: current.title }), h("p", { class: "hint", text: why }),
          h("div", { class: "chips" }, current.genres.slice(0, 3).map((n) => h("span", { class: "chip", text: n })), current.platform ? h("span", { class: "chip", text: current.platform }) : null),
          h("p", { class: "hint", text: `Drawn from ${pool().length} game${pool().length === 1 ? "" : "s"}.` }))));
    };
    const againBtn = h("button", { class: "btn", type: "button", id: "pick-again", onclick: draw }, "Pick another");
    const playBtn = h("button", { class: "btn btn-primary", type: "button", id: "pick-play", onclick: (ev) => busy(ev.currentTarget, async () => {
      if (!current) return;
      await api(`/api/games/${current.id}/move`, { method: "POST", body: { list: "playing" } });
      toast(`Moved “${current.title}” to Now Playing.`);
      dlg.close();
      await loadAll();
    }) }, "Play this");
    const time = h("select", { id: "pick-time", onchange: (ev) => { choice = ev.target.value; last = null; draw(); } }, TIME_CHOICES.map(([v, t]) => h("option", { value: v, text: t })));
    const close = showDialog(dlg, "What should I play?", "picker-title", [h("label", {}, "How much time do you have for it?", time), result],
      [h("button", { class: "btn left", type: "button", onclick: () => close() }, "Close"), againBtn, playBtn]);
    draw();
  }

  // ---------------------------------------------------------------- tools --
  const fullUrl = (path) => new URL(BASE + path, window.location.href).href;
  async function copyText(text, input) {
    try { await navigator.clipboard.writeText(text); toast("Copied."); } catch (e) {
      input.select();
      try { document.execCommand("copy"); toast("Copied."); } catch (e2) { toast("Select the address and copy it by hand.", true); }
    }
  }
  function openTools() {
    const dlg = $("tools-dialog");
    const c = state.config;
    const dl = (id, label, path) => h("a", { class: "btn", id, href: BASE + path, download: "" }, label);
    const feed = (id, label, path, hint) => {
      const url = fullUrl(path + (c.feed_token ? `?token=${encodeURIComponent(c.feed_token)}` : ""));
      const input = h("input", { type: "text", id, readonly: true, value: url, onfocus: (ev) => ev.target.select() });
      return h("div", { class: "feed" }, h("label", {}, label, h("div", { class: "inline" }, input,
        h("button", { class: "btn", type: "button", onclick: () => copyText(url, input) }, "Copy"))), h("p", { class: "hint", text: hint }));
    };
    const close = showDialog(dlg, "Tools", "tools-title", [
      h("div", { class: "panel" }, h("h3", { text: "Backup and export" }),
        h("div", { class: "btn-row" }, dl("backup-link", "Download backup (.zip)", "/api/backup"), dl("csv-link", "Export CSV", "/api/export.csv"), dl("json-link", "Export JSON", "/api/export.json")),
        h("p", { class: "hint", text: c.demo_mode ? "In demo mode these contain the demo games only." : "The backup holds the whole database and your cover images. To restore, stop the app, put gametracker.db and the covers folder back in the data folder, and start it again. CSV and JSON are for spreadsheets and other tools." })),
      h("div", { class: "panel" }, h("h3", { text: "Import" }),
        h("div", { class: "btn-row" },
          h("button", { class: "btn", type: "button", id: "import-titles-btn", onclick: () => { dlg.close(); openImport("titles"); } }, "Paste a list of titles"),
          h("button", { class: "btn", type: "button", id: "import-steam-btn", onclick: () => { dlg.close(); openImport("steam"); } }, "Steam library")),
        h("p", { class: "hint", text: c.rawg_enabled ? "Pasted titles are matched against RAWG for cover art and details when there is a clear match." : "Without a RAWG API key, pasted titles are added by name only, with a placeholder cover." })),
      h("div", { class: "panel" }, h("h3", { text: "Release reminders and Home Assistant" }),
        feed("ics-url", "Calendar feed", "/calendar.ics", "Subscribe to this address in Google Calendar, Apple Calendar or Outlook to get release dates of pre-orders and wishlist games, with a reminder the day before."),
        feed("ha-url", "Home Assistant sensor", "/api/ha", "Use this as the resource of a REST sensor. The README has a ready-made configuration."),
        c.feed_token ? h("p", { class: "hint", text: "These addresses include a private token so calendar apps can read them without the password. Treat them like a password." }) : null),
      trashPanel(),
      c.demo_mode ? null : backupsPanel(),
      healthPanel(),
      h("div", { class: "panel" }, h("h3", { text: "About" }),
        h("div", { class: "btn-row" },
          h("button", { class: "btn", type: "button", id: "whatsnew-btn", onclick: () => { dlg.close(); openChangelog(); } }, "What’s new"),
          c.auth_required ? h("button", { class: "btn btn-danger", type: "button", id: "signout-btn", onclick: (ev) => busy(ev.currentTarget, async () => {
            await api("/api/logout", { method: "POST" });
            dlg.close();
            showLogin();
          }) }, "Sign out") : null),
        c.auth_required ? null : h("p", { class: "hint", text: "No password is set. Add APP_PASSWORD to the container’s environment to require one." })),
    ], [h("button", { class: "btn", type: "button", onclick: () => close() }, "Close")]);
  }

  function trashPanel() {
    const list = h("div", { id: "trash-list" }, h("p", { class: "hint", text: "Loading…" }));
    const emptyBtn = h("button", { class: "btn btn-danger", type: "button", id: "trash-empty", hidden: true, onclick: (ev) => busy(ev.currentTarget, async () => {
      if (!confirm("Delete everything in the trash for good? This can't be undone.")) return;
      await api("/api/trash/empty", { method: "POST" });
      toast("Trash emptied.");
      await draw();
    }) }, "Empty trash");
    const draw = async () => {
      let d;
      try { d = await api("/api/trash"); } catch (e) { fill(list, h("p", { class: "hint err", text: e.message })); return; }
      emptyBtn.hidden = !d.items.length;
      if (!d.items.length) { fill(list, h("p", { class: "hint", text: `The trash is empty. Deleted games are kept here for ${d.keep_days} days.` })); return; }
      fill(list,
        h("ul", { class: "plain-list trash-list" }, d.items.map((t) => h("li", { "data-trash": t.id },
          h("div", { class: "grow" }, h("b", { text: t.title }),
            h("div", { class: "muted", text: [LIST_LABEL[t.list] || t.list, `deleted ${when(t.deleted_at)}`, t.played_minutes ? `${dur(t.played_minutes)} played` : null, t.playthroughs > 1 ? `${t.playthroughs} playthroughs` : null].filter(Boolean).join(" · ") })),
          h("div", { class: "btn-row" },
            h("button", { class: "btn", type: "button", "data-restore": t.id, onclick: (ev) => busy(ev.currentTarget, async () => { if (await restoreTrash(t)) await draw(); }) }, "Restore"),
            h("button", { class: "btn btn-danger", type: "button", "data-forever": t.id, onclick: (ev) => busy(ev.currentTarget, async () => {
              if (!confirm(`Delete “${t.title}” for good? This can't be undone.`)) return;
              await api(`/api/trash/${t.id}`, { method: "DELETE" });
              await draw();
            }) }, "Delete forever"))))),
        h("p", { class: "hint", text: `Deleted games are kept for ${d.keep_days} days, then removed for good.` }));
    };
    draw();
    return h("div", { class: "panel", id: "trash-panel" }, h("div", { class: "panel-head" }, h("h3", { text: "Trash" }), emptyBtn), list);
  }

  function backupsPanel() {
    const box = h("div", { id: "backups-body" }, h("p", { class: "hint", text: "Loading…" }));
    const size = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);
    const runBtn = h("button", { class: "btn btn-primary", type: "button", id: "backup-now", onclick: (ev) => busy(ev.currentTarget, async () => {
      runBtn.textContent = "Backing up…";
      try { const r = await api("/api/backups/run", { method: "POST" }); toast(`Saved ${r.name}.`); } finally { runBtn.textContent = "Back up now"; await draw(); }
    }) }, "Back up now");
    const draw = async () => {
      let d;
      try { d = await api("/api/backups"); } catch (e) { fill(box, h("p", { class: "hint err", text: e.message })); return; }
      const [errAt, ...errText] = (d.last_error || "").split("  ");
      fill(box,
        d.backups.length ? h("ul", { class: "plain-list", id: "backup-list" }, d.backups.map((b) => h("li", {},
          h("div", { class: "grow" }, h("b", { text: b.name }), h("div", { class: "muted", text: `${when(b.created)} · ${size(b.size)}` })),
          h("a", { class: "btn", href: BASE + `/api/backups/${encodeURIComponent(b.name)}`, download: b.name }, "Download"))))
          : h("p", { class: "hint", text: d.enabled ? "No automatic backups yet. The first one is made about a minute after the app starts." : "No backups in the backups folder yet." }),
        h("p", { class: "hint", id: "backup-settings", text: d.enabled
          ? `Automatic daily backups are on. The newest ${d.keep} are kept in the backups folder inside your data folder${d.include_covers ? ", with cover images" : ""}.`
          : "Automatic backups are off (AUTO_BACKUP=false). “Back up now” still works." }),
        d.last_ok ? h("p", { class: "hint ok", id: "backup-ok", text: `Last successful backup: ${when(d.last_ok)}.` }) : null,
        d.last_error ? h("p", { class: "hint err", id: "backup-error", text: `Last error${errText.length ? ` (${when(errAt)})` : ""}: ${errText.length ? errText.join("  ") : d.last_error}` }) : null);
    };
    draw();
    return h("div", { class: "panel", id: "backups-panel" }, h("div", { class: "panel-head" }, h("h3", { text: "Backups" }), runBtn), box);
  }

  function markHealth(sources) {
    state.healthWarn = sources.some((x) => x.status === "degraded" || x.status === "down");
    document.querySelectorAll("[data-tools]").forEach((el) => {
      el.classList.toggle("warn-dot", state.healthWarn);
      el.title = state.healthWarn ? "Tools: an outside source is having trouble" : "";
    });
  }
  const checkHealth = () => api("/api/health/sources", { quiet: true }).then((d) => markHealth(d.sources)).catch(() => {});

  function healthPanel() {
    const box = h("div", { id: "health-body" }, h("p", { class: "hint", text: "Loading…" }));
    const draw = (sources, results) => {
      const res = Object.fromEntries((results || []).map((r) => [r.source, r]));
      fill(box,
        h("ul", { class: "plain-list health-list" }, sources.map((x) => {
          const r = res[x.source];
          return h("li", { "data-source": x.source, "data-status": x.status },
            h("div", { class: "health-name" }, h("span", { class: `dot ${x.status}`, "aria-hidden": "true" }),
              h("div", {}, h("b", { text: x.label }), h("div", { class: "muted", text: `${HEALTH_LABEL[x.status] || x.status} · ${x.used_for}` }))),
            h("div", { class: "health-when muted" },
              h("div", { text: x.last_ok_at ? `Last success ${when(x.last_ok_at)}` : x.status === "off" ? "" : "No success recorded yet" }),
              x.last_error_at ? h("div", { text: `Last error ${when(x.last_error_at)}` }) : null),
            x.last_error && x.status !== "ok" && x.status !== "off" ? h("p", { class: "hint err health-error", text: x.last_error }) : null,
            x.hint ? h("p", { class: "hint health-hint", text: x.hint }) : null,
            r ? h("p", { class: "hint" + (r.skipped ? "" : r.ok ? " ok" : " err"), "data-test": x.source,
              text: r.skipped ? r.message : r.ok ? `Test passed${r.ms ? ` in ${r.ms} ms` : ""}.` : `Test failed: ${r.message}` }) : null);
        })),
        h("p", { class: "hint", text: state.config.demo_mode ? "Demo mode shows made-up statuses and never contacts these services."
          : "Updated every time the app looks something up. “Not found” counts as working; only network errors and unreadable answers count as failures." }));
    };
    const testBtn = h("button", { class: "btn", type: "button", id: "health-test", onclick: (ev) => busy(ev.currentTarget, async () => {
      testBtn.textContent = "Testing…";
      try { const r = await api("/api/health/sources/test", { method: "POST" }); draw(r.sources, r.results); markHealth(r.sources); }
      finally { testBtn.textContent = "Test now"; }
    }) }, "Test now");
    api("/api/health/sources").then((d) => { draw(d.sources); markHealth(d.sources); }).catch((e) => fill(box, h("p", { class: "hint err", text: e.message })));
    return h("div", { class: "panel", id: "health-panel" }, h("div", { class: "panel-head" }, h("h3", { text: "Source health" }), testBtn), box);
  }

  // --------------------------------------------------------------- import --
  function openImport(mode) {
    const dlg = $("import-dialog");
    let running = false, stop = false;
    const listSel = listSelect("backlog");
    listSel.id = "import-list";
    const status = h("div", { id: "import-status" });
    const report = (done, total, counts, failed, finished) => fill(status,
      h("div", { class: "progress" + (finished ? " done" : "") }, h("span", { style: `width:${total ? (done / total) * 100 : 0}%` })),
      h("p", { class: "hint" + (finished ? " ok" : ""), id: "import-summary", text: `${finished ? (stop ? "Stopped. " : "Finished. ") : `Working on ${done + 1} of ${total}… `}${counts.added} added, ${counts.dupes} already in your lists, ${failed.length} failed.` }),
      failed.length ? h("ul", { class: "plain-list" }, failed.slice(0, 30).map((x) => h("li", {}, h("span", { text: x.title }), h("span", { class: "muted", text: x.why })))) : null);
    /** Adds the items one at a time so one bad title never stops the rest. */
    const run = async (items, btn) => {
      if (running || !items.length) return;
      running = true; stop = false; btn.disabled = true; stopBtn.hidden = false;
      const counts = { added: 0, dupes: 0 }, failed = [];
      for (let i = 0; i < items.length && !stop; i++) {
        report(i, items.length, counts, failed, false);
        try {
          const r = await api("/api/games", { method: "POST", body: { ...items[i], list: listSel.value, skip_duplicate: true, skip_lookup: true } });
          if (r.duplicate) counts.dupes++; else counts.added++;
        } catch (e) {
          failed.push({ title: items[i].title, why: e.message });
          if (e.code === "auth") break;
        }
      }
      running = false; btn.disabled = false; stopBtn.hidden = true;
      report(items.length, items.length, counts, failed, true);
      refresh();
    };
    const stopBtn = h("button", { class: "btn btn-danger", type: "button", id: "import-stop", hidden: true, onclick: () => { stop = true; } }, "Stop");
    let body, goBtn;
    if (mode === "steam") {
      const profile = h("input", { type: "text", id: "steam-profile", placeholder: "Steam ID, profile link or custom name", autocomplete: "off" });
      const picks = h("div", { id: "steam-list" });
      const hint = h("p", { class: "hint", id: "steam-hint", text: state.config.steam_import
        ? "Your Steam profile’s game details must be set to public. Playtime comes across as one undated entry per game."
        : "Steam import is off. Set STEAM_API_KEY (free from steamcommunity.com/dev/apikey) in the container’s environment and restart." });
      let found = [];
      const boxes = () => [...picks.querySelectorAll("input[type=checkbox]")];
      const count = () => { goBtn.textContent = `Import ${boxes().filter((b) => b.checked).length} selected`; };
      const loadBtn = h("button", { class: "btn", type: "button", id: "steam-load", disabled: !state.config.steam_import, onclick: (ev) => busy(ev.currentTarget, async () => {
        hint.className = "hint"; hint.textContent = "Asking Steam…";
        try {
          found = (await api(`/api/import/steam?profile=${encodeURIComponent(profile.value.trim())}`)).games;
        } catch (e) { hint.className = "hint err"; hint.textContent = e.message; return; }
        const fresh = found.filter((x) => !x.already).length;
        hint.className = "hint ok"; hint.textContent = `Found ${found.length} games, ${fresh} not in your lists yet.`;
        const set = (fn) => { boxes().forEach((b) => { if (!b.disabled) b.checked = fn(found[Number(b.value)]); }); count(); };
        fill(picks,
          h("div", { class: "btn-row" },
            h("button", { class: "btn", type: "button", onclick: () => set(() => true) }, "Select all"),
            h("button", { class: "btn", type: "button", onclick: () => set((x) => x.minutes > 0) }, "Only played"),
            h("button", { class: "btn", type: "button", onclick: () => set(() => false) }, "Select none")),
          h("div", { class: "check-list" }, found.map((x, i) => h("label", { class: "check" + (x.already ? " off" : "") },
            h("input", { type: "checkbox", value: String(i), checked: !x.already, disabled: x.already, onchange: count }),
            h("span", { class: "grow", text: x.title }), h("span", { class: "muted", text: x.already ? "already added" : x.minutes ? dur(x.minutes) : "never played" })))));
        count();
      }) }, "Load library");
      goBtn = h("button", { class: "btn btn-primary", type: "button", id: "import-go", onclick: (ev) => run(boxes().filter((b) => b.checked).map((b) => found[Number(b.value)]).map((x) => ({
        title: x.title, steam_appid: x.appid, steam_cover: true, platform: "PC", played_minutes: x.minutes, played_note: "Imported from Steam" })), ev.currentTarget) }, "Import 0 selected");
      body = [h("label", {}, "Steam profile", h("div", { class: "inline" }, profile, loadBtn)), hint, h("label", {}, "Add to", listSel), picks, status];
    } else {
      const box = h("textarea", { id: "import-text", rows: "10", placeholder: "One game per line, for example:\nHollow Knight\nDisco Elysium\nOuter Wilds" });
      const titles = () => [...new Set(box.value.split(/\r?\n/).map((t) => t.trim()).filter(Boolean))].slice(0, 500);
      const n = h("p", { class: "hint", id: "import-count", text: "Up to 500 titles at a time. Titles already in any list are skipped." });
      box.addEventListener("input", () => { n.textContent = `${titles().length} title${titles().length === 1 ? "" : "s"} ready. Titles already in any list are skipped.`; });
      goBtn = h("button", { class: "btn btn-primary", type: "button", id: "import-go", onclick: (ev) => run(titles().map((title) => ({ title, match: state.config.rawg_enabled })), ev.currentTarget) }, "Import");
      body = [h("label", {}, "Game titles", box), n, h("label", {}, "Add to", listSel), status];
    }
    const close = showDialog(dlg, mode === "steam" ? "Import from Steam" : "Import a list of titles", "import-title", body,
      [stopBtn, h("button", { class: "btn", type: "button", onclick: () => close() }, "Close"), goBtn],
      () => !running || (confirm("Stop the import?") ? ((stop = true), true) : false));
  }

  // ----------------------------------------------------------- what's new --
  async function openChangelog() {
    const dlg = $("changelog-dialog");
    const box = h("div", { id: "changelog-body" }, h("p", { class: "hint", text: "Loading…" }));
    const close = showDialog(dlg, "What’s new", "changelog-title", [box], [h("button", { class: "btn", type: "button", onclick: () => close() }, "Close")]);
    let c;
    try { c = await api("/api/changelog"); } catch (e) { fill(box, h("p", { class: "hint err", text: e.message })); return; }
    const entry = (e) => h("div", { class: "release" }, h("h4", {}, `Version ${e.version}`, e.date ? h("span", { class: "muted", text: ` · ${niceDate(e.date) || e.date}` }) : null),
      h("ul", {}, e.items.map((t) => h("li", { text: t }))));
    fill(box,
      c.update_available ? h("div", { class: "panel", id: "changelog-newer" }, h("h3", { text: "In the update" }),
        c.newer.length ? c.newer.map(entry) : h("p", { class: "hint", text: "A newer image is published. Its notes aren’t available here, so check the commit history on GitHub." }),
        h("p", { class: "hint", text: "To update, pull the latest image and restart the container. Your data stays in the data folder." })) : null,
      h("div", { class: "panel", id: "changelog-current" }, h("h3", { text: c.update_available ? "In this version" : "This version and earlier" }),
        c.current.length ? c.current.map(entry) : h("p", { class: "hint", text: "No release notes are bundled with this build." })));
  }

  // ---------------------------------------------------------------- login --
  let loginOpen = false;
  function showLogin() {
    if (loginOpen) return;
    loginOpen = true;
    document.querySelectorAll("dialog[open]").forEach((d) => d.close());
    const dlg = $("login-dialog");
    const pw = h("input", { type: "password", id: "login-password", autocomplete: "current-password", required: true });
    const hint = h("p", { class: "hint", id: "login-hint", text: "This Game Tracker is password protected." });
    const btn = h("button", { class: "btn btn-primary", type: "submit", id: "login-btn" }, "Sign in");
    fill(dlg, h("form", { onsubmit: async (ev) => {
      ev.preventDefault();
      btn.disabled = true;
      try {
        await api("/api/login", { method: "POST", body: { password: pw.value }, quiet: true });
        loginOpen = false;
        dlg.close();
        await start();
      } catch (e) { hint.className = "hint err"; hint.textContent = e.message; pw.select(); } finally { btn.disabled = false; }
    } },
      h("div", { class: "modal-head" }, h("h2", { id: "login-title", text: "Sign in" })),
      h("div", { class: "modal-body" }, h("label", {}, "Password", pw), hint),
      h("div", { class: "modal-foot" }, btn)));
    dlg.oncancel = (ev) => ev.preventDefault();
    dlg.onclick = null;
    dlg.showModal();
    pw.focus();
  }

  // ------------------------------------------------------------- version --
  async function loadVersion() {
    const box = $("version");
    try {
      const v = await api("/api/version");
      const when = v.build_date ? new Date(v.build_date) : null;
      const kids = [v.version ? h("button", { class: "linkish", type: "button", id: "version-link", title: "What’s new", onclick: openChangelog }, `Version ${v.version}`) : null, h("span", {}, "Build ", v.repo && v.commit !== "dev"
        ? h("a", { href: `https://github.com/${v.repo}/commit/${v.commit}`, target: "_blank", rel: "noopener" }, h("code", { text: v.short }))
        : h("code", { text: v.short }))];
      if (when && !isNaN(when)) kids.push(h("span", { text: `built ${when.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" })}` }));
      if (v.commit === "dev") kids.push(h("span", { text: "(local development build)" }));
      if (v.update_available) {
        kids.push(h("button", { class: "badge badge-update", id: "update-badge", type: "button", onclick: openChangelog,
          title: `Newer image published${v.latest_date ? " on " + new Date(v.latest_date).toLocaleDateString() : ""}. Pull the latest image and redeploy.`,
          text: `Update available (${(v.latest_commit || "").slice(0, 7)})` }));
      } else if (v.check === "ok") kids.push(h("span", { text: "· up to date" }));
      else if (v.check === "failed") kids.push(h("span", { title: v.error || "", text: "· update check unavailable" }));
      fill(box, kids);
    } catch (e) { box.textContent = "Version unavailable"; }
  }

  // ---------------------------------------------------------------- boot --
  async function start() {
    try { state.config = await api("/api/config"); } catch (e) {
      if (e.code === "auth") return;
      const snap = e.offline && readSnapshot();
      if (snap && snap.config) state.config = snap.config; else fail(e);
    }
    $("demo-badge").hidden = !state.config.demo_mode;
    $("demo-note").hidden = !state.config.demo_mode;
    await refresh();
    loadVersion();
    checkHealth();
  }
  async function boot() {
    $("add-btn").addEventListener("click", openAdd);
    $("tools-btn").addEventListener("click", openTools);
    $("filter").addEventListener("input", (ev) => { state.filter = ev.target.value; if (state.tab !== "stats") render(); });
    mobileMq.addEventListener("change", () => render());
    window.addEventListener("online", () => { if (state.offline) refresh(); });
    window.addEventListener("offline", () => { if (state.games.length) setOffline(true); });
    // Installable app: browsers only run service workers on HTTPS or localhost.
    if ("serviceWorker" in navigator && window.isSecureContext && !BASE) navigator.serviceWorker.register("/sw.js").catch(() => {});
    let auth = { required: false, signed_in: true };
    try { auth = await api("/api/auth"); } catch (e) { /* older server or offline: carry on and let the next call report it */ }
    if (auth.required && !auth.signed_in) { showLogin(); return; }
    await start();
  }
  boot();
})();
