/* The Bag Drop club finder: the chat box.

   A "Find my club" button opens a chat that asks the golfer about their game
   and budget, then shows the cheapest matching clubs from today's prices.

   The thinking is done by Claude through our own server function
   (/api/club-finder, see functions/api/club-finder.js). This file:
     - draws the button and the chat panel;
     - sends the conversation to that function;
     - runs the two tools Claude asks for, against /prices.json:
         search_clubs  filter + sort the price list, cheapest first
         show_picks    draw the chosen clubs as cards with real prices + links
   so every price and link on screen comes from our data, not the model.

   If the function isn't set up (no API key yet), the button never appears
   and the page is exactly as before. */
(function () {
  "use strict";

  var API = "/api/club-finder";
  var STORE = "tbd.finder.v1";
  var MAX_ROUNDS = 6;          // tool calls Claude may make per message
  var TYPES = {
    driver: "Driver", fairway_wood: "Fairway wood", hybrid: "Hybrid",
    iron_set: "Iron set", single_iron: "Single iron", wedge: "Wedge", putter: "Putter"
  };
  var STARTERS = [
    "I need a new driver",
    "Irons for a high handicapper",
    "A putter under $150",
    "Help me fill my bag on a budget"
  ];

  var state = { messages: [], view: [] };   // API history, and what's on screen
  var clubs = null, byId = {}, loading = null, busy = false;
  var el = {};

  // --- small helpers ---------------------------------------------------------

  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function norm(s) { return String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); }
  function fx() { return window.TBD_FX && TBD_FX.converting() ? TBD_FX : null; }
  function currency() { return fx() ? TBD_FX.code() : "USD"; }
  function rate() {
    var f = fx();
    return f && window.__tbdFinderRates ? (window.__tbdFinderRates[f.code()] || 1) : 1;
  }
  function local(usd) { return usd == null ? null : Math.round(usd * rate()); }
  function moneyText(usd) {
    if (usd == null) return null;
    var conv = window.TBD_FX && TBD_FX.money(usd, "USD");
    if (conv) return conv;
    try {
      return new Intl.NumberFormat(undefined, { style: "currency", currency: "USD",
        maximumFractionDigits: usd < 100 ? 2 : 0 }).format(usd);
    } catch (e) { return "$" + Math.round(usd); }
  }

  function save() {
    try { sessionStorage.setItem(STORE, JSON.stringify(state)); } catch (e) {}
  }
  function restore() {
    try {
      var s = JSON.parse(sessionStorage.getItem(STORE) || "null");
      if (s && Array.isArray(s.messages) && Array.isArray(s.view)) state = s;
    } catch (e) {}
  }

  // --- data ------------------------------------------------------------------

  function loadClubs() {
    if (loading) return loading;
    loading = fetch("/prices.json").then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then(function (d) {
      window.__tbdFinderRates = (d.fx && d.fx.rates) || {};
      if (window.TBD_FX && d.fx) { try { TBD_FX.setRates(d.fx); } catch (e) {} }
      clubs = d.clubs.filter(function (c) { return TYPES[c.type]; });
      clubs.forEach(function (c) {
        byId[c.id] = c;
        c._name = norm(c.name + " " + (c.model || ""));
        var dex = (c.variants || []).map(function (v) { return v.dex; });
        c._lh = dex.indexOf("LH") >= 0;
        c._rhOk = dex.some(function (x) { return x !== "LH"; });
        c._audience = (c.variants || []).map(function (v) { return v.audience; })
          .filter(Boolean)[0] || c.audience || null;
      });
      return clubs;
    });
    loading.catch(function () { loading = null; });
    return loading;
  }

  function priceFor(c, condition) {
    if (condition === "new") return c.new_from;
    if (condition === "used") return c.used_from;
    var a = [c.new_from, c.used_from, c.best].filter(function (x) { return x != null; });
    return a.length ? Math.min.apply(null, a) : null;
  }

  function searchClubs(q) {
    var cond = q.condition === "new" || q.condition === "used" ? q.condition : "any";
    var maxUsd = q.max_price != null && q.max_price > 0 ? q.max_price / rate() : null;
    var brand = norm(q.brand);
    var words = norm(q.keywords).split(" ").filter(Boolean);
    var hits = clubs.filter(function (c) {
      if (c.type !== q.club_type) return false;
      var p = priceFor(c, cond);
      if (p == null) return false;
      if (maxUsd != null && p > maxUsd * 1.0001) return false;
      if (brand && norm(c.brand) !== brand && c._name.indexOf(brand) !== 0) return false;
      for (var i = 0; i < words.length; i++) {
        if ((" " + c._name + " ").indexOf(" " + words[i]) < 0) return false;
      }
      if (q.left_handed ? !c._lh : !c._rhOk) return false;
      return true;
    });
    hits.sort(function (a, b) { return priceFor(a, cond) - priceFor(b, cond); });
    return {
      currency: currency(),
      total_matches: hits.length,
      clubs: hits.slice(0, 12).map(function (c) {
        var r = { id: c.id, name: c.name, brand: c.brand, lowest_new: local(c.new_from),
                  lowest_used: local(c.used_from), sellers: c.sellers };
        if (c.year) r.year = c.year;
        if (c._audience) r.made_for = c._audience;
        return r;
      })
    };
  }

  function runTool(block) {
    var input = block.input || {};
    if (block.name === "search_clubs") {
      if (!TYPES[input.club_type]) return { error: "Unknown club_type." };
      return searchClubs(input);
    }
    if (block.name === "show_picks") {
      var picks = (input.picks || []).slice(0, 4).filter(function (p) { return byId[p.id]; });
      var missing = (input.picks || []).filter(function (p) { return !byId[p.id]; })
        .map(function (p) { return p.id; });
      if (picks.length) addView({ kind: "picks", picks: picks });
      var out = { shown: picks.length };
      if (missing.length) out.unknown_ids = missing;
      return out;
    }
    return { error: "Unknown tool." };
  }

  // --- talking to the server ---------------------------------------------------

  function ask() {
    return fetch(API, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ messages: state.messages, currency: currency() })
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok || !d.content) throw new Error(d.error || "The club finder hit a problem. Try again in a moment.");
        return d;
      });
    });
  }

  function turn(rounds) {
    return ask().then(function (d) {
      state.messages.push({ role: "assistant", content: d.content });
      var uses = [];
      d.content.forEach(function (b) {
        if (b.type === "text" && b.text.trim()) addView({ kind: "bot", text: b.text.trim() });
        if (b.type === "tool_use") uses.push(b);
      });
      save();
      if (!uses.length || d.stop_reason !== "tool_use") return;
      if (rounds >= MAX_ROUNDS) {
        addView({ kind: "bot", text: "I'm going round in circles. Could you tell me a bit more about what you're after?" });
        state.messages.pop();   // drop the unanswered tool call so the chat can go on
        save();
        return;
      }
      setStatus(uses.some(function (u) { return u.name === "search_clubs"; })
        ? "Checking today's prices…" : "Laying out your picks…");
      state.messages.push({
        role: "user",
        content: uses.map(function (u) {
          return { type: "tool_result", tool_use_id: u.id, content: JSON.stringify(runTool(u)) };
        })
      });
      save();
      return turn(rounds + 1);
    });
  }

  function send(text) {
    text = String(text || "").trim().slice(0, 800);
    if (!text || busy) return;
    busy = true;
    addView({ kind: "me", text: text });
    state.messages.push({ role: "user", content: [{ type: "text", text: text }] });
    save();
    el.input.value = "";
    setStatus("Thinking…");
    loadClubs().then(function () { return turn(0); }).catch(function (err) {
      // Take the failed message back out so a retry starts clean.
      while (state.messages.length && state.messages[state.messages.length - 1].role === "user") state.messages.pop();
      addView({ kind: "error", text: err && err.message ? err.message : "Something went wrong. Try again." });
      save();
    }).then(function () {
      busy = false;
      setStatus("");
      el.input.focus();
    });
  }

  // --- drawing -------------------------------------------------------------------

  function addView(item) {
    state.view.push(item);
    draw(item);
  }

  function rich(text, into) {
    text.split(/\n{2,}/).forEach(function (para) {
      var p = h("p");
      para.split(/(\*\*[^*]+\*\*)/).forEach(function (bit) {
        if (/^\*\*[^*]+\*\*$/.test(bit)) p.appendChild(h("strong", null, bit.slice(2, -2)));
        else if (bit) p.appendChild(document.createTextNode(bit));
      });
      into.appendChild(p);
    });
  }

  function card(p) {
    var c = byId[p.id];
    var a = h("a", "tf-card");
    a.href = c.slug ? "/clubs/" + c.slug : "/?q=" + encodeURIComponent(c.name);
    var top = h("div", "tf-card-top");
    top.appendChild(h("span", "tf-type", TYPES[c.type] + (c.year ? " · " + c.year : "")));
    top.appendChild(h("span", "tf-sellers", c.sellers + (c.sellers === 1 ? " seller" : " sellers")));
    a.appendChild(top);
    a.appendChild(h("span", "tf-name", c.name));
    a.appendChild(h("span", "tf-why", p.reason));
    var row = h("span", "tf-prices");
    if (c.new_from != null) {
      var n = h("span", "tf-price tf-new");
      n.appendChild(h("small", null, "New from"));
      n.appendChild(document.createTextNode(" " + moneyText(c.new_from)));
      row.appendChild(n);
    }
    if (c.used_from != null) {
      var u = h("span", "tf-price tf-used");
      u.appendChild(h("small", null, "Used from"));
      u.appendChild(document.createTextNode(" " + moneyText(c.used_from)));
      row.appendChild(u);
    }
    a.appendChild(row);
    a.appendChild(h("span", "tf-go", "Compare sellers →"));
    return a;
  }

  function draw(item) {
    if (!el.log) return;
    var wrap;
    if (item.kind === "picks") {
      if (!clubs) { loadClubs().then(function () { draw(item); }); return; }
      wrap = h("div", "tf-picks");
      item.picks.forEach(function (p) { if (byId[p.id]) wrap.appendChild(card(p)); });
    } else {
      wrap = h("div", "tf-msg tf-" + item.kind);
      if (item.kind === "bot") rich(item.text, wrap);
      else wrap.textContent = item.text;
    }
    el.log.appendChild(wrap);
    el.starters.hidden = state.view.length > 0;
    el.log.scrollTop = el.log.scrollHeight;
  }

  function setStatus(t) {
    el.status.textContent = t;
    el.status.hidden = !t;
    el.send.disabled = !!t;
    if (t) el.log.scrollTop = el.log.scrollHeight;
  }

  function reset() {
    if (busy) return;
    state = { messages: [], view: [] };
    save();
    el.log.textContent = "";
    greet();
  }

  function greet() {
    var g = h("div", "tf-msg tf-bot");
    rich("Hi! Tell me what you're shopping for and a little about your game, and I'll find the clubs that suit you at the lowest price we've seen today.", g);
    el.log.appendChild(g);
    el.starters.hidden = state.view.length > 0;
  }

  function open() {
    el.panel.hidden = false;
    el.fab.setAttribute("aria-expanded", "true");
    document.documentElement.classList.add("tf-open");
    loadClubs();
    setTimeout(function () { el.input.focus(); }, 30);
  }
  function close() {
    el.panel.hidden = true;
    el.fab.setAttribute("aria-expanded", "false");
    document.documentElement.classList.remove("tf-open");
    el.fab.focus();
  }

  function build() {
    el.fab = h("button", "tf-fab");
    el.fab.type = "button";
    el.fab.setAttribute("aria-controls", "tf-panel");
    el.fab.setAttribute("aria-expanded", "false");
    el.fab.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" width="20" height="20"><path d="M6 21V3.5l11 4.5-9 3.7" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/></svg><span>Find my club</span>';
    el.fab.addEventListener("click", function () { el.panel.hidden ? open() : close(); });

    el.panel = h("section", "tf-panel");
    el.panel.id = "tf-panel";
    el.panel.hidden = true;
    el.panel.setAttribute("role", "dialog");
    el.panel.setAttribute("aria-label", "Club finder");

    var head = h("header", "tf-head");
    var title = h("div", "tf-title");
    title.appendChild(h("strong", null, "Club finder"));
    title.appendChild(h("span", null, "Tell us your game. We'll find the cheapest fit."));
    head.appendChild(title);
    var again = h("button", "tf-icon", "New chat");
    again.type = "button";
    again.addEventListener("click", reset);
    var x = h("button", "tf-icon tf-x", "×");
    x.type = "button";
    x.setAttribute("aria-label", "Close club finder");
    x.addEventListener("click", close);
    head.appendChild(again);
    head.appendChild(x);

    el.log = h("div", "tf-log");
    el.log.setAttribute("aria-live", "polite");
    el.starters = h("div", "tf-starters");
    STARTERS.forEach(function (s) {
      var b = h("button", "tf-chip", s);
      b.type = "button";
      b.addEventListener("click", function () { send(s); });
      el.starters.appendChild(b);
    });
    el.status = h("div", "tf-status");
    el.status.hidden = true;

    var form = h("form", "tf-form");
    el.input = h("input", "tf-input");
    el.input.type = "text";
    el.input.maxLength = 800;
    el.input.placeholder = "e.g. I slice my driver and have $300";
    el.input.setAttribute("aria-label", "Your message");
    el.send = h("button", "tf-send", "Send");
    el.send.type = "submit";
    form.appendChild(el.input);
    form.appendChild(el.send);
    form.addEventListener("submit", function (e) { e.preventDefault(); send(el.input.value); });

    var foot = h("p", "tf-foot", "Suggestions by AI (Claude). Prices and links come from today's price list; check the seller before you buy.");

    el.panel.appendChild(head);
    el.panel.appendChild(el.log);
    el.panel.appendChild(el.starters);
    el.panel.appendChild(el.status);
    el.panel.appendChild(form);
    el.panel.appendChild(foot);

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !el.panel.hidden) close();
    });
    document.querySelectorAll("[data-finder-open]").forEach(function (b) {
      b.hidden = false;
      b.addEventListener("click", function (e) { e.preventDefault(); open(); });
    });

    document.body.appendChild(el.panel);
    document.body.appendChild(el.fab);

    greet();
    state.view.forEach(draw);
  }

  function start() {
    restore();
    // Only show the finder once the server says it's switched on.
    fetch(API, { headers: { accept: "application/json" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.ok) build(); })
      .catch(function () {});
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
