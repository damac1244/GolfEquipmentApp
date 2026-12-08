/* Show prices in the visitor's own currency.

   Every price we collect is in US dollars, from US sellers, and that is what
   the seller will charge. This file only changes what the page shows: it
   converts the dollar figures at the day's exchange rate (published by the
   European Central Bank, fetched by the daily refresh) and marks each
   converted figure with "≈" so nobody mistakes it for the seller's price.

   Which currency: a choice the visitor made in the picker wins; otherwise the
   country Cloudflare sees the visit coming from (/cdn-cgi/trace, which every
   Cloudflare site answers); otherwise the region in the browser's language
   setting; otherwise US dollars. A currency we have no rate for falls back to
   US dollars rather than guess.

   Pages use it like this:
     TBD_FX.setRates(fx)          fx = {base, date, rates:{CAD:1.38,...}}
     TBD_FX.ready(callback)       callback runs once the currency is known
     TBD_FX.money(usd, base)      text for one price, converted or not
     TBD_FX.picker(element)       fills an element with the currency picker
     TBD_FX.onChange(callback)    runs again whenever the visitor switches
*/
(function () {
  "use strict";

  var CHOICE_KEY = "tbd.cur", GEO_KEY = "tbd.geo";
  var GEO_TTL = 7 * 86400000;

  // Country (ISO 3166) to currency, for the currencies the ECB publishes.
  // Anything not listed here is shown in US dollars.
  var EURO = "AT BE BG HR CY EE FI FR DE GR IE IT LV LT LU MT NL PT SK SI ES " +
             "AD MC SM VA ME XK";
  var BY_COUNTRY = {
    CA: "CAD", GB: "GBP", IM: "GBP", JE: "GBP", GG: "GBP", AU: "AUD",
    NZ: "NZD", JP: "JPY", CH: "CHF", LI: "CHF", SE: "SEK", NO: "NOK",
    DK: "DKK", GL: "DKK", FO: "DKK", IS: "ISK", PL: "PLN", CZ: "CZK",
    HU: "HUF", RO: "RON", TR: "TRY", ZA: "ZAR", MX: "MXN", BR: "BRL",
    IN: "INR", CN: "CNY", HK: "HKD", SG: "SGD", KR: "KRW", MY: "MYR",
    TH: "THB", ID: "IDR", PH: "PHP", IL: "ILS"
  };
  EURO.split(" ").forEach(function (c) { BY_COUNTRY[c] = "EUR"; });

  var fx = null;            // {base, date, rates}
  var code = null;          // the currency on screen, e.g. "CAD"
  var known = false;        // detection has finished
  var waiting = [], listeners = [];

  function load(key) {
    try { return JSON.parse(localStorage.getItem(key)); } catch (e) { return null; }
  }
  function save(key, value) {
    try {
      if (value === null) localStorage.removeItem(key);
      else localStorage.setItem(key, JSON.stringify(value));
    } catch (e) { /* private mode: the choice lasts this page only */ }
  }

  function base() { return (fx && fx.base) || "USD"; }
  function usable(c) {
    return !!c && (c === base() || !!(fx && fx.rates && fx.rates[c] > 0));
  }
  function fromCountry(cc) { return BY_COUNTRY[String(cc || "").toUpperCase()] || "USD"; }

  function languageCountry() {
    var langs = navigator.languages && navigator.languages.length
      ? navigator.languages : [navigator.language || ""];
    for (var i = 0; i < langs.length; i++) {
      var m = /^[a-z]{2,3}[-_]([A-Za-z]{2})\b/.exec(langs[i] || "");
      if (m) return m[1].toUpperCase();
    }
    return "";
  }

  function settle(c) {
    code = usable(c) ? c : base();
    known = true;
    var run = waiting; waiting = [];
    run.forEach(function (f) { f(code); });
  }

  function detect() {
    var chosen = load(CHOICE_KEY);
    if (typeof chosen === "string" && usable(chosen)) return settle(chosen);

    var geo = load(GEO_KEY);
    if (geo && geo.cc && Date.now() - (geo.at || 0) < GEO_TTL) {
      return settle(fromCountry(geo.cc));
    }

    // Ask Cloudflare where the visit comes from. Give it a second and a half;
    // after that the page goes ahead with the browser's language region.
    var done = false;
    var timer = setTimeout(function () {
      if (done) return;
      done = true;
      settle(fromCountry(languageCountry()));
    }, 1500);
    fetch("/cdn-cgi/trace", { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (t) {
        var m = /^loc=([A-Z]{2})$/m.exec(t);
        if (!m || m[1] === "XX" || m[1] === "T1") throw new Error("no country");
        save(GEO_KEY, { cc: m[1], at: Date.now() });
        if (done) {
          // Too late for this page. Use it now only if it changes nothing the
          // visitor already acted on: same currency, or still the fallback.
          var c = fromCountry(m[1]);
          if (c !== code && !load(CHOICE_KEY) && usable(c)) setCode(c, false);
          return;
        }
        done = true; clearTimeout(timer);
        settle(fromCountry(m[1]));
      })
      .catch(function () {
        if (done) return;
        done = true; clearTimeout(timer);
        settle(fromCountry(languageCountry()));
      });
  }

  function setCode(c, remember) {
    if (!usable(c)) c = base();
    if (remember) save(CHOICE_KEY, c);
    code = c;
    listeners.forEach(function (f) { f(code); });
    syncPickers();
  }

  // --- formatting --------------------------------------------------------------

  var cache = {};
  function fmt(c, digits, display) {
    var key = c + digits + display;
    if (!(key in cache)) {
      try {
        cache[key] = new Intl.NumberFormat(undefined, {
          style: "currency", currency: c, currencyDisplay: display,
          minimumFractionDigits: digits, maximumFractionDigits: digits
        });
      } catch (e) { cache[key] = null; }
    }
    return cache[key];
  }

  function converting() { return known && code && code !== base(); }

  // The seller's own figure, named unambiguously ("US$702.99") because the
  // page around it is in another currency.
  function original(n, from) {
    var c = from || base();
    var f = fmt(c, 2, "symbol");
    var s = f ? f.format(n) : c + " " + n.toFixed(2);
    // Locales that write plain "$" for US dollars get the prefix spelled out.
    return c === "USD" && /^\$/.test(s) ? "US" + s : s;
  }

  // Converted figures are rounded to whole units: a rate published once a day
  // does not support cents, and the round number reads as the estimate it is.
  function money(n, from) {
    if (n === null || n === undefined || isNaN(n)) return "—";
    from = from || base();
    if (!converting() || from !== base()) return null;
    var v = n * fx.rates[code];
    var digits = Math.abs(v) < 10 ? 2 : 0;
    var f = fmt(code, digits, "symbol");
    return "≈ " + (f ? f.format(v) : code + " " + v.toFixed(digits));
  }

  function name(c) {
    try {
      var dn = new Intl.DisplayNames(undefined, { type: "currency" });
      return dn.of(c) || c;
    } catch (e) { return c; }
  }

  // --- picker ------------------------------------------------------------------

  var pickers = [];
  function syncPickers() {
    pickers.forEach(function (p) {
      p.sel.value = code || base();
      p.note.textContent = converting()
        ? "Approximate, at " + rateDate() + " rates. Sellers charge in " + base() + "."
        : "What sellers charge.";
    });
  }
  function rateDate() {
    var d = fx && fx.date ? new Date(fx.date + "T12:00:00Z") : null;
    return d && !isNaN(d)
      ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" })
      : "recent";
  }

  function picker(el) {
    if (!el || !fx || !fx.rates) return;
    var codes = [base()].concat(Object.keys(fx.rates).filter(function (c) {
      return c !== base() && fx.rates[c] > 0;
    }).sort());
    var id = "cursel" + pickers.length;
    el.innerHTML = "";
    var label = document.createElement("label");
    label.className = "curlabel";
    label.setAttribute("for", id);
    label.textContent = "Prices in";
    var sel = document.createElement("select");
    sel.id = id;
    sel.className = "cursel";
    codes.forEach(function (c) {
      var o = document.createElement("option");
      o.value = c;
      o.textContent = c + " – " + name(c);
      sel.appendChild(o);
    });
    var note = document.createElement("span");
    note.className = "curnote";
    sel.addEventListener("change", function () { setCode(sel.value, true); });
    el.appendChild(label); el.appendChild(sel); el.appendChild(note);
    el.hidden = false;
    pickers.push({ sel: sel, note: note });
    syncPickers();
  }

  window.TBD_FX = {
    setRates: function (rates) {
      if (fx || !rates || !rates.rates) return;
      fx = { base: rates.base || "USD", date: rates.date, rates: rates.rates };
    },
    ready: function (f) {
      if (known) f(code); else waiting.push(f);
      if (!known && waiting.length === 1) detect();
    },
    onChange: function (f) { listeners.push(f); },
    money: money,
    original: original,
    converting: converting,
    code: function () { return code || base(); },
    picker: picker,
    countryCurrency: fromCountry
  };
})();
