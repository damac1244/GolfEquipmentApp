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

  function money(n) {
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
  function showFitting(v, label) {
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
    var total = money(parseFloat(first.getAttribute("data-total")));
    var seller = first.getAttribute("data-seller");
    var url = first.getAttribute("data-url");
    setText("besttotal", total);
    setText("bestship", first.getAttribute("data-ship"));
    setText("bestseller", seller);
    setText("bestgoname", "Go to " + seller);
    setText("sbtotal", total);
    setText("sbseller", seller);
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
