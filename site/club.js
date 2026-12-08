/* Club pages: pick a fitting, save to My bag, remember the visit, and keep
   the best price in reach on a phone. Everything here is extra: without it
   the page still lists every price with a working link. */
(function () {
  "use strict";

  var body = document.body;
  var id = body.getAttribute("data-id");
  if (!id) return;

  var BAG_KEY = "tbd.bag", SEEN_KEY = "tbd.seen";
  function load(key, fallback) {
    try {
      var v = JSON.parse(localStorage.getItem(key));
      return v === null || v === undefined ? fallback : v;
    } catch (e) { return fallback; }
  }
  function save(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* private mode */ }
  }

  var name = body.getAttribute("data-name");
  var slug = body.getAttribute("data-slug");
  var cur = body.getAttribute("data-cur") || "USD";
  var price = parseFloat(body.getAttribute("data-price"));
  if (isNaN(price)) price = null;

  var FX = window.TBD_FX || null;

  function money(n) {
    // In the visitor's own currency when they are outside the US: "≈ CA$962".
    var conv = FX && FX.money(n, cur);
    if (conv) return conv;
    try {
      return new Intl.NumberFormat(undefined, { style: "currency", currency: cur,
        currencyDisplay: "narrowSymbol", minimumFractionDigits: 2 }).format(n);
    } catch (e) { return "$" + n.toFixed(2); }
  }

  // --- recently viewed: newest first, eight at most, this device only -------
  var seen = load(SEEN_KEY, []);
  if (!Array.isArray(seen)) seen = [];
  seen = seen.filter(function (s) { return s && s.id !== id; });
  seen.unshift({ id: id, slug: slug, name: name, price: price, at: Date.now() });
  save(SEEN_KEY, seen.slice(0, 8));

  // --- My bag ---------------------------------------------------------------
  var bag = load(BAG_KEY, {});
  if (typeof bag !== "object" || Array.isArray(bag)) bag = {};
  var bagCount = document.getElementById("bagcount");
  var bagBtn = document.getElementById("bagbtn");
  var bagWord = document.getElementById("bagword");

  function paintBag() {
    var n = Object.keys(bag).length;
    if (bagCount) { bagCount.textContent = n; bagCount.hidden = !n; }
    if (bagBtn) {
      var on = !!bag[id];
      bagBtn.setAttribute("aria-pressed", String(on));
      bagWord.textContent = on ? "In my bag" : "Save to my bag";
    }
  }
  if (bagBtn) {
    bagBtn.hidden = false;
    bagBtn.addEventListener("click", function () {
      bag = load(BAG_KEY, {});
      if (bag[id]) delete bag[id];
      else bag[id] = { name: name, slug: slug, price: price, cur: cur, at: Date.now() };
      save(BAG_KEY, bag);
      paintBag();
    });
  }
  paintBag();

  // --- fitting picker ---------------------------------------------------------
  var rows = Array.prototype.slice.call(document.querySelectorAll("#offers tr"));
  var fits = document.querySelector(".fits");
  var countEl = document.getElementById("rowcount");
  var kick = document.getElementById("bestkick");

  function setText(elId, text) {
    var el = document.getElementById(elId);
    if (el) el.textContent = text;
  }

  // Rows are cheapest first, so the first visible row is the best price for
  // the fitting on screen. The best box and the buy bar follow it.
  var lastPick = null;
  function showFitting(v, label) {
    lastPick = [v, label];
    var first = null, n = 0;
    rows.forEach(function (r) {
      var show = v === "" || r.getAttribute("data-v") === v;
      r.hidden = !show;
      r.classList.remove("best");
      if (show) { n++; if (!first) first = r; }
    });
    if (first) first.classList.add("best");
    if (countEl) countEl.textContent = v === "" ? "" : "(" + n + " for " + label + ")";
    if (!first) return;
    var usd = parseFloat(first.getAttribute("data-total"));
    var total = money(usd);
    var seller = first.getAttribute("data-seller");
    var url = first.getAttribute("data-url");
    setText("besttotal", total);
    setText("bestship", convText(first.getAttribute("data-ship")));
    setText("bestseller", seller);
    setText("bestgoname", "Go to " + seller);
    setText("sbtotal", total);
    setText("sbseller", sellerWithPrice(usd, seller));
    setOrig(usd);
    ["bestgo", "sbgo"].forEach(function (k) {
      var a = document.getElementById(k);
      if (a) a.setAttribute("href", url);
    });
    if (kick) {
      var isNew = /^New/.test(first.children[1] ? first.children[1].textContent : "");
      var box = kick.parentNode;
      box.classList.toggle("p-new", isNew);
      box.classList.toggle("p-used", !isNew);
      kick.textContent = "Best " + (isNew ? "new" : "used") + " price" +
        (v === "" ? "" : " for " + label);
    }
  }

  if (fits) {
    fits.addEventListener("click", function (e) {
      var b = e.target.closest(".fit");
      if (!b) return;
      Array.prototype.forEach.call(fits.querySelectorAll(".fit"), function (x) {
        x.setAttribute("aria-pressed", String(x === b));
      });
      var label = b.firstChild ? b.firstChild.textContent.trim() : "";
      showFitting(b.getAttribute("data-v") || "", label);
    });

    // Arriving from a homepage filter (?hand=LH&flex=S) opens on the
    // fitting that matches it, when exactly one does.
    var q = new URLSearchParams(location.search);
    var hand = q.get("hand") || "", flex = (q.get("flex") || "").toUpperCase();
    if (hand || flex) {
      var match = Array.prototype.filter.call(fits.querySelectorAll(".fit[data-v]"), function (b) {
        if (!b.getAttribute("data-v")) return false;
        return (!hand || b.getAttribute("data-dex") === hand) &&
               (!flex || b.getAttribute("data-flex") === flex);
      });
      if (match.length === 1) match[0].click();
    }
  }

  // --- the visitor's own currency ------------------------------------------
  // The page is written in the sellers' currency (US dollars). When the
  // visitor is elsewhere, every figure in the page body is converted for
  // display and marked "≈", and the seller's own figure is kept beside each
  // buy button so nobody is surprised at checkout. Title, description and
  // structured data stay in US dollars: that is what search engines index.
  var PRICE_RE = /\$\d[\d,]*\.\d{2}/g;
  function convText(t) {
    if (!t || !FX || !FX.converting()) return t;
    return t.replace(PRICE_RE, function (m) {
      return FX.money(parseFloat(m.slice(1).replace(/,/g, "")), cur) || m;
    });
  }
  function sellerWithPrice(usd, seller) {
    return FX && FX.converting() && !isNaN(usd)
      ? FX.original(usd, cur) + " at " + seller : seller;
  }
  function setOrig(usd) {
    var el = document.getElementById("bestorig");
    if (!el) return;
    var on = FX && FX.converting() && !isNaN(usd);
    el.hidden = !on;
    el.textContent = on ? FX.original(usd, cur) + " " : "";
  }

  var texts = [];
  function collectTexts(root) {
    if (!root) return;
    var walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var node;
    while ((node = walk.nextNode())) {
      PRICE_RE.lastIndex = 0;
      if (PRICE_RE.test(node.nodeValue)) texts.push([node, node.nodeValue]);
    }
  }

  function applyCurrency() {
    texts.forEach(function (t) { t[0].nodeValue = convText(t[1]); });
    var on = FX && FX.converting();
    rows.forEach(function (r) {
      var cell = r.querySelector(".total");
      if (!cell) return;
      var orig = r.querySelector(".orig");
      if (!orig) {
        orig = document.createElement("span");
        orig.className = "orig";
        cell.parentNode.insertBefore(orig, cell.nextSibling);
      }
      orig.hidden = !on;
      orig.textContent = on ? FX.original(parseFloat(r.getAttribute("data-total")), cur) +
        " at the seller" : "";
    });
    if (lastPick) showFitting(lastPick[0], lastPick[1]);
    else {
      var top = rows[0];
      if (top) {
        var usd = parseFloat(top.getAttribute("data-total"));
        setOrig(usd);
        setText("sbseller", sellerWithPrice(usd, top.getAttribute("data-seller")));
      }
    }
    var note = document.getElementById("fxnote");
    if (note) {
      note.hidden = !on;
      note.textContent = on ? " Figures marked \u2248 are converted to " + FX.code() +
        " at the day's exchange rate, for guidance only; the seller charges in " +
        cur + " and your card sets the final amount." : "";
    }
  }

  var fxData = null;
  try { fxData = JSON.parse(body.getAttribute("data-fx") || "null"); } catch (e) { fxData = null; }
  if (FX && fxData && fxData.base === cur) {
    // The best box's "at <seller>" line gets a slot for the seller's figure.
    var who = document.getElementById("bestseller");
    if (who && who.parentNode) {
      var slot = document.createElement("span");
      slot.id = "bestorig";
      slot.hidden = true;
      who.parentNode.insertBefore(slot, who.parentNode.firstChild);
    }
    collectTexts(document.querySelector("main"));
    collectTexts(document.getElementById("stickybuy"));
    FX.setRates(fxData);
    FX.onChange(applyCurrency);
    FX.ready(function () {
      FX.picker(document.getElementById("curbar"));
      applyCurrency();
    });
  }

  // --- the buy bar on phones ------------------------------------------------
  var bar = document.getElementById("stickybuy");
  var mainGo = document.getElementById("bestgo");
  if (bar && mainGo && "IntersectionObserver" in window) {
    body.classList.add("hasbar");
    new IntersectionObserver(function (entries) {
      var away = !entries[0].isIntersecting && entries[0].boundingClientRect.top < 0;
      bar.classList.toggle("on", away);
      bar.setAttribute("aria-hidden", String(!away));
      var link = document.getElementById("sbgo");
      if (link) link.setAttribute("tabindex", away ? "0" : "-1");
    }).observe(mainGo);
  }
})();
