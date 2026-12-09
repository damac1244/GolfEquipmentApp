/* Club pages: "Watch this price". The box is hidden in the HTML and only
   appears once the alerts service says it is switched on, so visitors never
   see a form that can't send. Sign-ups are confirmed by email before any
   alert starts. */
(function () {
  "use strict";

  var API = "/api/alerts";
  var HEALTH_KEY = "tbd.alerts";       // "on"/"off" + time, so we ask rarely
  var HEALTH_MAX_AGE = 6 * 3600 * 1000;

  var box = document.getElementById("alertbox");
  var form = document.getElementById("alertform");
  var club = document.body.getAttribute("data-slug");
  if (!box || !form || !club || !window.fetch) return;

  var msg = document.getElementById("alertmsg");
  var input = document.getElementById("alertemail");
  var btn = form.querySelector("button");

  function cached() {
    try {
      var v = JSON.parse(localStorage.getItem(HEALTH_KEY));
      if (v && Date.now() - v.at < HEALTH_MAX_AGE) return v.on;
    } catch (e) { /* private mode */ }
    return null;
  }
  function remember(on) {
    try { localStorage.setItem(HEALTH_KEY, JSON.stringify({ on: on, at: Date.now() })); } catch (e) { /* ignore */ }
  }
  function show() { box.hidden = false; }

  var known = cached();
  if (known === true) show();
  else if (known === null) {
    fetch(API + "/health", { headers: { Accept: "application/json" } })
      .then(function (r) { return r.ok ? r.json() : { ok: false }; })
      .then(function (d) { remember(!!d.ok); if (d.ok) show(); })
      .catch(function () { /* service not set up yet: leave the box hidden */ });
  }

  function say(text, kind) {
    msg.textContent = text;
    msg.className = "alertmsg" + (kind ? " " + kind : "");
  }

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var email = (input.value || "").trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
      say("That email address doesn't look right.", "bad");
      input.focus();
      return;
    }
    var cur = window.TBD_FX && window.TBD_FX.code ? window.TBD_FX.code() : "USD";
    btn.disabled = true;
    say("Sending…");
    fetch(API + "/subscribe", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ email: email, club: club, cur: cur, website: form.website.value }),
    })
      .then(function (r) { return r.json().catch(function () { return { ok: false }; }); })
      .then(function (d) {
        if (d.ok) {
          say(d.message || "Check your inbox for a confirmation link.", "good");
          form.hidden = true;
        } else {
          say(d.message || "That didn't work. Please try again.", "bad");
        }
      })
      .catch(function () { say("Couldn't reach the server. Please try again.", "bad"); })
      .then(function () { btn.disabled = false; });
  });
})();
