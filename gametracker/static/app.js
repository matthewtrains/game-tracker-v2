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
  // One-click moves shown on each card: [button text, target list, primary?]
  const MOVES = {
    playing: [["Done", "completed", true], ["Backlog", "backlog"]],
    backlog: [["Play", "playing", true], ["Done", "completed"]],
    preorder: [["Released", "backlog", true], ["Play", "playing"]],
    wishlist: [["Pre-order", "preorder", true], ["Bought", "backlog"]],
    completed: [["Replay", "playing", true]],
  };

  const state = {
    tab: localStorage.getItem("gt.tab") || "playing",
    filter: "",
    games: [],
    events: [],
    config: { rawg_enabled: false, demo_mode: false, currency_symbol: "$" },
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
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    let res;
    try {
      res = await fetch(path, init);
    } catch (e) {
      throw new Error("Can't reach the Game Tracker server.");
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* not JSON */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || `Request failed (${res.status}).`);
      err.code = data && data.code;
      throw err;
    }
    return data;
  }

  function toast(message, isError) {
    const el = h("div", { class: "toast" + (isError ? " err" : ""), text: message });
    // An open dialog sits in the browser's top layer, so show the message inside it or it would be hidden behind.
    const host = [...document.querySelectorAll("dialog[open]")].pop() || document.body;
    if ($("toasts").parentElement !== host) host.append($("toasts"));
    $("toasts").append(el);
    setTimeout(() => el.remove(), isError ? 7000 : 4000);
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
  const scoreClass = (n) => (n >= 75 ? "hi" : n >= 50 ? "mid" : "lo");

  function progressBar(g) {
    const main = g.time_to_beat && g.time_to_beat.main;
    if (!main && !g.played_minutes) return null;
    const played = g.played_minutes / 60;
    const pct = main ? Math.min(100, (played / main) * 100) : 0;
    const label = main
      ? `${dur(g.played_minutes)} of ${hours(main)} main story`
      : `${dur(g.played_minutes)} played`;
    return h("div", {},
      h("div", { class: "progress-label" }, h("span", { text: label }), main ? h("span", { text: `${Math.round(pct)}%` }) : null),
      main ? h("div", { class: "progress" + (pct >= 100 ? " done" : ""), role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(Math.round(pct)) },
        h("span", { style: `width:${pct}%` })) : null);
  }

  // ------------------------------------------------------------- loading --
  async function loadAll() {
    const [g, e] = await Promise.all([api("/api/games"), api("/api/events")]);
    state.games = g.games;
    state.events = e.events;
    render();
    backfillTtb();
  }
  const refresh = () => loadAll().catch(fail);

  function matches(g) {
    const q = state.filter.trim().toLowerCase();
    if (!q) return true;
    const hay = [g.title, g.platform, g.edition, g.notes, ...(g.genres || []), ...(g.platforms || [])].join(" ").toLowerCase();
    return q.split(/\s+/).every((w) => hay.includes(w));
  }

  function sortGames(list, games) {
    const byTitle = (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: "base" });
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
      class: "tab", type: "button", role: "tab", "data-tab": id, "aria-selected": String(state.tab === id),
      onclick: () => { state.tab = id; localStorage.setItem("gt.tab", id); render(); },
    }, label, count === undefined ? null : h("span", { class: "count", text: String(count) }));
    for (const l of LISTS) nav.append(mk(l.id, l.label, state.games.filter((g) => g.list === l.id).length));
    nav.append(mk("stats", "Stats"));
  }

  function render() {
    if (state.tab !== "stats" && !LIST_LABEL[state.tab]) state.tab = "playing";
    renderTabs();
    const main = $("main");
    if (state.tab === "stats") { renderStats(main); return; }
    const games = sortGames(state.tab, state.games.filter((g) => g.list === state.tab && matches(g)));
    main.replaceChildren();
    if (state.tab === "wishlist") { renderWishlist(main, games); return; }
    if (!games.length) { main.append(emptyBox()); return; }
    main.append(h("div", { class: "grid" }, games.map(card)));
  }

  function emptyBox(small) {
    const total = state.games.filter((g) => g.list === state.tab).length;
    const text = total && state.filter.trim()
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
    const score = userChip(g) || criticChip(g);
    if (score) chips.push(score);
    for (const name of g.genres.slice(0, 3)) chips.push(h("span", { class: "chip", text: name }));

    const moves = (MOVES[g.list] || []).map(([label, target, primary]) => h("button", {
      class: "btn" + (primary ? " btn-primary" : ""), type: "button", "data-move": target,
      onclick: stop((ev) => busy(ev.currentTarget, async () => {
        await api(`/api/games/${g.id}/move`, { method: "POST", body: { list: target } });
        toast(`Moved “${g.title}” to ${LIST_LABEL[target]}.`);
        await loadAll();
      })),
    }, label));

    return h("article", {
      class: "card", tabindex: "0", "data-id": g.id, "aria-label": `${g.title}. Open details.`,
      onclick: open,
      onkeydown: (ev) => { if (ev.target === ev.currentTarget && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); open(); } },
    },
      h("img", { class: "cover", src: g.cover_url, alt: "", loading: "lazy", onerror: (ev) => { if (!ev.target.dataset.fb) { ev.target.dataset.fb = "1"; ev.target.src = "/static/placeholder.svg"; } } }),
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
        g.list === "wishlist" || g.list === "preorder" ? null : progressBar(g),
        g.notes ? h("div", { class: "note-snip", text: g.notes }) : null,
        h("div", { class: "card-actions" },
          moves,
          h("button", {
            class: "btn btn-icon btn-danger", type: "button", title: "Delete game", "aria-label": `Delete ${g.title}`,
            onclick: stop((ev) => deleteGame(g, ev.currentTarget)),
          }, trashIcon()))));
  }

  async function deleteGame(g, btn) {
    if (!confirm(`Delete “${g.title}” and its logged playtime? This can't be undone.`)) return false;
    let ok = false;
    await busy(btn, async () => {
      await api(`/api/games/${g.id}`, { method: "DELETE" });
      toast(`Deleted “${g.title}”.`);
      ok = true;
      await loadAll();
    });
    return ok;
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
    const runSearch = async (btn) => {
      const q = searchInput.value.trim();
      if (q.length < 2) { results.replaceChildren(h("p", { class: "hint", text: "Type at least two letters." })); return; }
      const seq = ++searchSeq;
      results.replaceChildren(h("p", { class: "hint", text: "Searching RAWG…" }));
      await busy(btn, async () => {
        try {
          const data = await api(`/api/search?q=${encodeURIComponent(q)}`);
          if (seq !== searchSeq) return;
          if (!data.results.length) { results.replaceChildren(h("p", { class: "hint", text: "No results. Try another spelling, or add it manually below." })); return; }
          results.replaceChildren(...data.results.map((r) => h("div", { class: "result" },
            h("img", { src: r.cover_url || "/static/placeholder.svg", alt: "", loading: "lazy", referrerpolicy: "no-referrer" }),
            h("div", { class: "info" },
              h("b", { text: r.title }),
              h("span", { text: [r.release_date ? r.release_date.slice(0, 4) : "TBA", r.platforms.slice(0, 4).join(", "), r.metacritic ? `Metacritic ${r.metacritic}` : ""].filter(Boolean).join(" · ") })),
            h("button", { class: "btn btn-primary", type: "button", onclick: (ev) => { const addBtn = ev.currentTarget; busy(addBtn, async () => {
              const out = await api("/api/games", { method: "POST", body: { rawg_id: r.rawg_id, ...target() } });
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
    const manualBtn = h("button", { class: "btn" + (state.config.rawg_enabled ? "" : " btn-primary"), type: "button", id: "manual-add-btn", onclick: (ev) => addManual(ev.currentTarget) }, "Add manually");
    manualTitle.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); addManual(manualBtn); } });

    const body = [h("div", { class: "form-grid" }, h("label", {}, "Add to list", listSel), evWrap)];
    if (state.config.rawg_enabled) {
      body.push(h("div", {}, h("label", { for: "search-input", text: "Search RAWG" }), h("div", { class: "inline", style: "margin-top:6px" }, searchInput, searchBtn)), results,
        h("div", { class: "divider", text: "or add it yourself" }));
    } else {
      body.push(h("div", { class: "notice", id: "no-key-notice" },
        "Online search is off because no RAWG API key is set. Add ",
        h("code", { text: "RAWG_API_KEY" }), " to the container's environment (free key at ",
        h("a", { href: "https://rawg.io/apidocs", target: "_blank", rel: "noopener", text: "rawg.io/apidocs" }),
        ") and restart to get cover art and details automatically. Until then you can add games manually; they get a placeholder cover."));
    }
    body.push(h("div", {}, h("label", { for: "manual-title", text: "Add manually" }), h("div", { class: "inline", style: "margin-top:6px" }, manualTitle, manualBtn),
      h("p", { class: "hint", text: "Manual games open straight away so you can fill in the details." })));

    showDialog(dlg, "Add a game", "add-title", body, [h("button", { class: "btn", type: "button", onclick: () => dlg.close() }, "Close")]);
    (state.config.rawg_enabled ? searchInput : manualTitle).focus();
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
      priority: h("input", { type: "checkbox", name: "priority" }),
    };
    f.description.value = g.description || "";
    f.notes.value = g.notes || "";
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
    const sessionList = h("ul", { class: "session-list", id: "session-list" });
    function drawPlay() {
      const total = sessions.reduce((n, s) => n + s.minutes, 0);
      const bar = progressBar({ played_minutes: total, time_to_beat: g.time_to_beat });
      fill(playBox, 
        h("div", { class: "meta" }, h("span", {}, "Total played ", h("strong", { id: "play-total", text: dur(total) })),
          h("span", { text: `${sessions.length} session${sessions.length === 1 ? "" : "s"}` })),
        bar || h("p", { class: "hint", text: "Log a session to start tracking progress." }));
      sessionList.replaceChildren(...sessions.map((s) => h("li", {},
        h("span", { class: "when", text: niceDate(s.date) }),
        h("span", { class: "dur", text: dur(s.minutes) }),
        h("span", { class: "what", text: s.note || "" }),
        h("button", { class: "btn btn-danger", type: "button", "aria-label": `Remove session from ${niceDate(s.date)}`, onclick: (ev) => busy(ev.currentTarget, async () => {
          await api(`/api/sessions/${s.id}`, { method: "DELETE" });
          sessions = sessions.filter((x) => x.id !== s.id);
          drawPlay();
          refresh();
        }) }, "Remove"))));
    }
    drawPlay();
    const sDate = h("input", { type: "date", value: localISO(), max: "9999-12-31" });
    const sHours = h("input", { type: "number", min: "0", max: "24", step: "1", inputmode: "numeric", placeholder: "0" });
    const sMins = h("input", { type: "number", min: "0", max: "59", step: "1", inputmode: "numeric", placeholder: "0" });
    const sNote = h("input", { type: "text", maxlength: "500", placeholder: "Optional note" });
    const sBtn = h("button", { class: "btn btn-primary", type: "button", id: "session-add", onclick: (ev) => busy(ev.currentTarget, async () => {
      const r = await api(`/api/games/${g.id}/sessions`, { method: "POST", body: { date: sDate.value || null, hours: sHours.value || 0, minutes: sMins.value || 0, note: sNote.value } });
      sessions = [r.session, ...sessions].sort((a, b) => (b.date || "").localeCompare(a.date || "") || b.id - a.id);
      sHours.value = ""; sMins.value = ""; sNote.value = "";
      drawPlay();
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
      if (!payload.title) { f.title.focus(); throw new Error("Title is required."); }
      await api(`/api/games/${g.id}`, { method: "PATCH", body: payload });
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
    const fact = (k, v) => (v === null || v === undefined || v === "" ? null : h("div", {}, h("dt", { text: k }), h("dd", {}, v)));
    const stamp = (s) => (s ? `${niceDate(s)}${s.length > 10 ? " " + s.slice(11, 16) : ""}` : null);
    const platformOptions = h("datalist", { id: "platform-options" },
      [...new Set([...g.platforms, "PC", "PlayStation 5", "Xbox Series S/X", "Nintendo Switch", "Nintendo Switch 2", "Steam Deck"])].map((p) => h("option", { value: p })));

    const body = [
      h("img", { class: "big-cover", id: "detail-cover", src: g.cover_url, alt: `Cover art for ${g.title}`, onerror: (ev) => { if (!ev.target.dataset.fb) { ev.target.dataset.fb = "1"; ev.target.src = "/static/placeholder.svg"; } } }),
      h("div", { class: "chips" },
        h("span", { class: "chip", text: LIST_LABEL[g.list] }),
        userChip(g, true), criticChip(g, true),
        g.release_date ? h("span", { class: "chip", text: niceDate(g.release_date) }) : null,
        g.genres.map((n) => h("span", { class: "chip", text: n })),
        g.platforms.map((n) => h("span", { class: "chip", text: n }))),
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
    let s;
    try { s = await api("/api/stats"); } catch (e) { main.replaceChildren(h("div", { class: "empty", text: e.message })); return; }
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
            : h("p", { class: "hint", text: "Log a play session on any game to fill this in." }))));
  }

  // ------------------------------------------------------------- version --
  async function loadVersion() {
    const box = $("version");
    try {
      const v = await api("/api/version");
      const when = v.build_date ? new Date(v.build_date) : null;
      const kids = [h("span", {}, "Build ", v.repo && v.commit !== "dev"
        ? h("a", { href: `https://github.com/${v.repo}/commit/${v.commit}`, target: "_blank", rel: "noopener" }, h("code", { text: v.short }))
        : h("code", { text: v.short }))];
      if (when && !isNaN(when)) kids.push(h("span", { text: `built ${when.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" })}` }));
      if (v.commit === "dev") kids.push(h("span", { text: "(local development build)" }));
      if (v.update_available) {
        kids.push(h("a", { class: "badge badge-update", id: "update-badge", href: `https://github.com/${v.repo}/commits/main`, target: "_blank", rel: "noopener",
          title: `Newer image published${v.latest_date ? " on " + new Date(v.latest_date).toLocaleDateString() : ""}. Pull the latest image and redeploy.`,
          text: `Update available (${(v.latest_commit || "").slice(0, 7)})` }));
      } else if (v.check === "ok") kids.push(h("span", { text: "· up to date" }));
      else if (v.check === "failed") kids.push(h("span", { title: v.error || "", text: "· update check unavailable" }));
      box.replaceChildren(...kids);
    } catch (e) { box.textContent = "Version unavailable"; }
  }

  // ---------------------------------------------------------------- boot --
  async function boot() {
    $("add-btn").addEventListener("click", openAdd);
    $("filter").addEventListener("input", (ev) => { state.filter = ev.target.value; if (state.tab !== "stats") render(); });
    try { state.config = await api("/api/config"); } catch (e) { fail(e); }
    $("demo-badge").hidden = !state.config.demo_mode;
    $("demo-note").hidden = !state.config.demo_mode;
    await refresh();
    loadVersion();
  }
  boot();
})();
