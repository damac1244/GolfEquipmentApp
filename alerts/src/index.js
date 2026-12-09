/* The Bag Drop price-drop alerts.
 *
 * One small Cloudflare Worker that does three things:
 *   1. Takes sign-ups from the "Email me when the price drops" box on club
 *      pages, and emails a confirmation link (nothing is sent until the
 *      visitor clicks it, so nobody can sign someone else up).
 *   2. Serves the confirm and unsubscribe pages.
 *   3. Every few hours, reads the day's prices from the live site and emails
 *      anyone whose club is now cheaper than the price they were last told.
 *
 * Storage is Workers KV (binding ALERTS). Email goes out through Resend's
 * HTTP API (secret RESEND_API_KEY). See alerts/README.md for setup.
 *
 * KV keys:
 *   sub:<id>      one confirmed alert. Everything the price check needs is in
 *                 the key's metadata, so the daily check only lists keys and
 *                 never reads them one by one.
 *   pend:<token>  a sign-up waiting for its confirmation click (2-day expiry).
 *   cap:<hash>    confirmation emails sent to one address today (1-day expiry).
 *   state         the last price file the check finished with.
 */

const API = "/api/alerts";
const YEAR = 365 * 24 * 3600;
const PENDING_TTL = 2 * 24 * 3600;
const CONFIRMS_PER_ADDRESS_PER_DAY = 5;
// Ignore a "drop" to under 40% of the old price. On this data that is almost
// always a mismatched listing (one iron instead of a set, a used head only),
// and an email about it would send people to the wrong product.
const SANE_FLOOR = 0.4;

// --- small helpers ----------------------------------------------------------

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function hex(bytes) {
  return [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function token() {
  return hex(crypto.getRandomValues(new Uint8Array(16)));
}

async function hash(text) {
  return hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text))).slice(0, 32);
}

export function normEmail(raw) {
  const e = String(raw || "").trim().toLowerCase();
  if (e.length > 254 || !/^[^\s@<>"',;]+@[^\s@<>"',;]+\.[a-z]{2,}$/.test(e)) return null;
  return e;
}

function siteUrl(env) {
  return (env.SITE_URL || "https://thebagdropgolf.com").replace(/\/+$/, "");
}

function apiUrl(env) {
  return (env.API_URL || siteUrl(env) + API).replace(/\/+$/, "");
}

function fmt(n, c, digits) {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency", currency: c, currencyDisplay: "symbol",
      minimumFractionDigits: digits, maximumFractionDigits: digits,
    }).format(n);
  } catch (e) {
    return c + " " + n.toFixed(digits);
  }
}

/** "$674.99", or "≈ CA$962 (US$674.99)" for a visitor outside the US. */
export function money(usd, cur, rates) {
  const rate = cur && cur !== "USD" && rates ? rates[cur] : null;
  if (!rate) return fmt(usd, "USD", 2);
  return "≈ " + fmt(Math.round(usd * rate), cur, 0) + " (US" + fmt(usd, "USD", 2) + ")";
}

/** The drop in the visitor's currency, worked out from the two rounded
 *  figures shown, so "was CA$590, now CA$541" says "down CA$49". */
export function saving(was, now, cur, rates) {
  const rate = cur && cur !== "USD" && rates ? rates[cur] : null;
  if (!rate) return fmt(was - now, "USD", 2);
  return "≈ " + fmt(Math.round(was * rate) - Math.round(now * rate), cur, 0);
}

// --- the price feed ----------------------------------------------------------

/** The small price file build_pages.py writes next to the club pages:
 *  { generated_at, rates: {CAD: 1.42, ...}, clubs: { slug: [slug, name, best] } }
 *  Clubs are keyed by their page address (slug), not the database id: the
 *  price database lives in a best-effort cache, and if it is ever rebuilt the
 *  ids are handed out again, which would point old alerts at other clubs. */
async function loadFeed(env, fresh) {
  const url = siteUrl(env) + "/clubs/alerts-feed.json" + (fresh ? "?t=" + Date.now() : "");
  const r = await fetch(url, { cf: { cacheTtl: fresh ? 0 : 600 } });
  if (!r.ok) throw new Error("price feed " + r.status);
  const feed = await r.json();
  if (!feed || !feed.clubs) throw new Error("price feed has no clubs");
  return feed;
}

// --- email --------------------------------------------------------------------

async function sendEmails(env, messages) {
  if (!messages.length) return;
  if (!env.RESEND_API_KEY) throw new Error("RESEND_API_KEY is not set");
  const one = messages.length === 1;
  const base = (env.RESEND_API_URL || "https://api.resend.com").replace(/\/+$/, "");
  const r = await fetch(base + "/emails" + (one ? "" : "/batch"), {
    method: "POST",
    headers: {
      Authorization: "Bearer " + env.RESEND_API_KEY,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(one ? messages[0] : messages),
  });
  if (!r.ok) throw new Error("Resend " + r.status + ": " + (await r.text()).slice(0, 300));
}

function from(env) {
  return env.FROM_EMAIL || "The Bag Drop <alerts@thebagdropgolf.com>";
}

function footer(env, unsubUrl) {
  const addr = (env.MAILING_ADDRESS || "").trim();
  return {
    html:
      '<p style="margin:28px 0 0;font-size:13px;line-height:1.5;color:#5d6f63">'
      + "You get this because you asked The Bag Drop to watch a club's price. "
      + "Prices are collected once a day from public listings and are not guaranteed, "
      + "so check the seller's page before you buy. Alerts end on their own after a year."
      + (unsubUrl ? '<br><a href="' + esc(unsubUrl) + '" style="color:#1d5b3f">Unsubscribe</a>' : "")
      + (addr ? "<br>The Bag Drop · " + esc(addr) : "")
      + "</p>",
    text:
      "\n\n--\nYou get this because you asked The Bag Drop to watch a club's price. "
      + "Prices are collected once a day and are not guaranteed; check the seller's page before you buy."
      + (unsubUrl ? "\nUnsubscribe: " + unsubUrl : "")
      + (addr ? "\nThe Bag Drop · " + addr : ""),
  };
}

function shell(inner) {
  return '<!DOCTYPE html><html><body style="margin:0;background:#f3f7f4">'
    + '<div style="max-width:560px;margin:0 auto;padding:24px 20px;font-family:Arial,Helvetica,sans-serif;color:#0e2418">'
    + '<div style="font:700 20px Georgia,serif;color:#0f3d2a;margin-bottom:18px">The Bag Drop</div>'
    + '<div style="background:#fff;border:1px solid #d6e0d9;border-radius:10px;padding:22px">'
    + inner + "</div></div></body></html>";
}

function button(href, label) {
  return '<p style="margin:22px 0"><a href="' + esc(href) + '" style="display:inline-block;'
    + "background:#0f3d2a;color:#fff;text-decoration:none;font-weight:bold;padding:12px 20px;"
    + 'border-radius:8px">' + esc(label) + "</a></p>";
}

function confirmEmail(env, to, club, price, t) {
  const link = apiUrl(env) + "/confirm?t=" + t;
  const f = footer(env, null);
  return {
    from: from(env),
    to: [to],
    subject: "Confirm your price alert for " + club.name,
    html: shell(
      '<h1 style="font-size:20px;margin:0 0 12px">Confirm your price alert</h1>'
      + "<p>Someone, hopefully you, asked us to email this address when the best price for "
      + "<b>" + esc(club.name) + "</b> drops below today's <b>" + esc(price) + "</b>.</p>"
      + button(link, "Yes, watch this price")
      + '<p style="font-size:14px;color:#4a5b50">If you didn\'t ask, ignore this email. '
      + "Nothing is set up unless the button is clicked, and the link expires in two days.</p>"
      + f.html),
    text: "Confirm your price alert for " + club.name + "\n\n"
      + "Someone, hopefully you, asked us to email this address when the best price drops below "
      + price + ".\n\nConfirm: " + link + "\n\nIf you didn't ask, ignore this email." + f.text,
  };
}

function dropEmail(env, to, drops, rates) {
  const unsub = apiUrl(env) + "/unsubscribe?k=" + drops.map((d) => d.id).join(",")
    + "&t=" + drops.map((d) => d.tok).join(",");
  const f = footer(env, unsub);
  const rows = drops.map((d) => {
    const url = siteUrl(env) + "/clubs/" + encodeURIComponent(d.slug);
    const one = apiUrl(env) + "/unsubscribe?k=" + d.id + "&t=" + d.tok;
    return '<div style="padding:14px 0;border-top:1px solid #d6e0d9">'
      + '<a href="' + esc(url) + '" style="font-size:17px;font-weight:bold;color:#0f3d2a">' + esc(d.name) + "</a>"
      + '<div style="font-size:22px;font-weight:bold;margin-top:6px">' + esc(money(d.now, d.cur, rates)) + "</div>"
      + '<div style="font-size:14px;color:#4a5b50">was ' + esc(money(d.was, d.cur, rates))
      + ", down " + esc(saving(d.was, d.now, d.cur, rates)) + "</div>"
      + '<div style="font-size:13px;margin-top:6px"><a href="' + esc(url) + '" style="color:#1d5b3f">See every seller</a>'
      + ' · <a href="' + esc(one) + '" style="color:#5d6f63">Stop watching this club</a></div></div>';
  }).join("");
  const subject = drops.length === 1
    ? "Price drop: " + drops[0].name + " is now " + money(drops[0].now, drops[0].cur, rates).replace(/ \(.*\)$/, "")
    : drops.length + " clubs you're watching just got cheaper";
  const text = drops.map((d) => d.name + "\n  now " + money(d.now, d.cur, rates)
    + ", was " + money(d.was, d.cur, rates) + "\n  " + siteUrl(env) + "/clubs/" + d.slug).join("\n\n");
  return {
    from: from(env),
    to: [to],
    subject,
    headers: {
      "List-Unsubscribe": "<" + unsub + ">",
      "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    },
    html: shell('<h1 style="font-size:20px;margin:0 0 6px">'
      + (drops.length === 1 ? "A club you're watching dropped in price" : "Clubs you're watching dropped in price")
      + "</h1>" + rows + f.html),
    text: text + f.text,
  };
}

// --- pages (confirm / unsubscribe) -------------------------------------------

function page(env, title, body, status = 200) {
  const html = '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    + '<meta name="viewport" content="width=device-width, initial-scale=1">'
    + '<meta name="robots" content="noindex"><title>' + esc(title) + " — The Bag Drop</title>"
    + '<link rel="icon" href="/favicon.svg" type="image/svg+xml">'
    + '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@700&family=Cinzel:wght@700&family=Source+Sans+3:wght@400;700&display=swap">'
    + '<link rel="stylesheet" href="/page.css">'
    + "<style>.alertpage{padding:48px 0 64px}.alertpage button{min-height:48px;padding:0 22px;border:0;"
    + "border-radius:8px;background:var(--green,#0f3d2a);color:#fff;font:700 18px var(--display,sans-serif);cursor:pointer}"
    + ".alertpage button:hover{background:var(--green-2,#1d5b3f)}</style></head><body>"
    + '<header class="masthead"><div class="wrap"><a class="mark" href="/" aria-label="The Bag Drop, home">'
    + "<span>The</span>Bag Drop</a></div></header>"
    + '<main class="wrap alertpage"><h1>' + esc(title) + "</h1>" + body
    + '<p class="backlink"><a href="' + esc(siteUrl(env)) + '/">Compare every club we track</a></p></main></body></html>';
  return new Response(html, {
    status,
    headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" },
  });
}

function json(data, status = 200, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json", "Cache-Control": "no-store", ...extra },
  });
}

// --- handlers ----------------------------------------------------------------

async function readBody(request) {
  const type = request.headers.get("Content-Type") || "";
  if (type.includes("application/json")) return await request.json().catch(() => ({}));
  const form = await request.formData().catch(() => null);
  return form ? Object.fromEntries(form) : {};
}

async function subscribe(request, env) {
  const wantsJson = (request.headers.get("Content-Type") || "").includes("application/json");
  const reply = (ok, message, status = 200) => wantsJson
    ? json({ ok, message }, status)
    : page(env, ok ? "Check your inbox" : "That didn't work", "<p>" + esc(message) + "</p>", status);

  const body = await readBody(request);
  // A hidden field people never see. Bots fill it in; pretend it worked.
  if (body.website) return reply(true, "Check your inbox for a confirmation link.");

  const email = normEmail(body.email);
  if (!email) return reply(false, "That email address doesn't look right.", 400);
  const clubId = String(body.club || "");
  if (!/^[a-z0-9_-]{1,160}$/i.test(clubId)) return reply(false, "Unknown club.", 400);
  const cur = /^[A-Z]{3}$/.test(body.cur || "") ? body.cur : "USD";

  if (env.SIGNUP_LIMIT) {
    const ip = request.headers.get("CF-Connecting-IP") || "unknown";
    const { success } = await env.SIGNUP_LIMIT.limit({ key: ip });
    if (!success) return reply(false, "Too many sign-ups at once. Try again in a minute.", 429);
  }

  const feed = await loadFeed(env, false);
  const row = feed.clubs[clubId];
  if (!row || !(row[2] > 0)) return reply(false, "We aren't tracking a price for that club right now.", 404);
  const [slug, name, best] = row;

  // At most a few confirmation emails per address per day, so the form can't
  // be used to flood someone's inbox.
  const capKey = "cap:" + (await hash(email));
  const sent = parseInt((await env.ALERTS.get(capKey)) || "0", 10);
  if (sent >= CONFIRMS_PER_ADDRESS_PER_DAY) {
    return reply(false, "We've already sent several confirmation emails to that address today. "
      + "Check your inbox (and spam folder), or try again tomorrow.", 429);
  }

  const t = token();
  await env.ALERTS.put("pend:" + t, JSON.stringify({ e: email, c: clubId, cur }),
    { expirationTtl: PENDING_TTL });
  await sendEmails(env, [confirmEmail(env, email, { name, slug }, money(best, cur, feed.rates), t)]);
  await env.ALERTS.put(capKey, String(sent + 1), { expirationTtl: 24 * 3600 });
  return reply(true, "Almost done. We've emailed " + email + " a link to confirm the alert.");
}

async function confirmPage(url, env) {
  const t = url.searchParams.get("t") || "";
  const pend = /^[a-f0-9]{32}$/.test(t) ? await env.ALERTS.get("pend:" + t, "json") : null;
  if (!pend) {
    return page(env, "This link has expired",
      "<p>Confirmation links last two days, and each works once. If your alert is already on, "
      + "there's nothing more to do. Otherwise, sign up again from the club's page.</p>", 410);
  }
  // A button rather than confirming on the visit itself: some email
  // services open every link in an email to scan it, which would otherwise
  // confirm sign-ups nobody clicked.
  return page(env, "Start your price alert",
    "<p>Click below to start watching this club's price for <b>" + esc(pend.e) + "</b>.</p>"
    + '<form method="post" action="' + esc(API) + '/confirm"><input type="hidden" name="t" value="'
    + esc(t) + '"><button type="submit">Yes, watch this price</button></form>');
}

async function confirm(request, env) {
  const body = await readBody(request);
  const t = String(body.t || "");
  const pend = /^[a-f0-9]{32}$/.test(t) ? await env.ALERTS.get("pend:" + t, "json") : null;
  if (!pend) return confirmPage(new URL(request.url), env);

  const feed = await loadFeed(env, false);
  const row = feed.clubs[pend.c];
  if (!row || !(row[2] > 0)) {
    await env.ALERTS.delete("pend:" + t);
    return page(env, "That club has no price right now",
      "<p>No seller we check is listing it today, so there's no price to watch. Try again from its page later.</p>", 404);
  }
  const [slug, name, best] = row;
  const id = await hash(pend.e + "|" + pend.c);
  // The metadata is what the daily check reads. Keep it under KV's 1 KB cap:
  // email (<=254), club slug (<=160), price, currency, unsubscribe token.
  // Signing up again for the same club resets the price to beat but keeps
  // the old unsubscribe links working.
  const old = await env.ALERTS.getWithMetadata("sub:" + id);
  const u = (old.metadata && old.metadata.u) || token();
  const meta = { e: pend.e, c: pend.c, p: best, cur: pend.cur, u };
  await env.ALERTS.put("sub:" + id, "1", { metadata: meta, expirationTtl: YEAR });
  await env.ALERTS.delete("pend:" + t);
  const clubUrl = siteUrl(env) + "/clubs/" + encodeURIComponent(slug);
  return page(env, "Your alert is on",
    "<p>We'll email <b>" + esc(pend.e) + "</b> when the best price for <a href=\"" + esc(clubUrl) + "\">"
    + esc(name) + "</a> drops below <b>" + esc(money(best, pend.cur, feed.rates)) + "</b>.</p>"
    + "<p>Prices are checked once a day. Every email has a link to stop the alert.</p>");
}

/** Pairs of (alert id, token) from ?k=a,b&t=x,y. */
function unsubPairs(url) {
  const ks = (url.searchParams.get("k") || "").split(",");
  const ts = (url.searchParams.get("t") || "").split(",");
  const out = [];
  ks.forEach((k, i) => {
    if (/^[a-f0-9]{32}$/.test(k) && /^[a-f0-9]{32}$/.test(ts[i] || "")) out.push([k, ts[i]]);
  });
  return out.slice(0, 50);
}

async function unsubscribe(request, env) {
  const url = new URL(request.url);
  const pairs = unsubPairs(url);
  if (request.method === "GET") {
    if (!pairs.length) return page(env, "Link not recognised", "<p>This unsubscribe link is incomplete.</p>", 400);
    return page(env, "Stop price alerts",
      "<p>Stop " + (pairs.length === 1 ? "this price alert" : "these " + pairs.length + " price alerts") + "?</p>"
      + '<form method="post" action="' + esc(API + "/unsubscribe" + url.search) + '">'
      + '<button type="submit">Yes, stop emailing me</button></form>');
  }
  let removed = 0;
  for (const [k, t] of pairs) {
    const got = await env.ALERTS.getWithMetadata("sub:" + k);
    if (got.value !== null && got.metadata && got.metadata.u === t) {
      await env.ALERTS.delete("sub:" + k);
      removed++;
    }
  }
  // Mail apps' one-click unsubscribe only needs a 200.
  return page(env, "You're unsubscribed",
    "<p>" + (removed || pairs.length ? "We won't email you about "
      + (pairs.length === 1 ? "that club" : "those clubs") + " again." : "") + "</p>");
}

// --- the daily check ------------------------------------------------------------

export async function checkPrices(env, { force = false } = {}) {
  const feed = await loadFeed(env, true);
  const state = (await env.ALERTS.get("state", "json")) || {};
  if (!force && state.gen && state.gen === feed.generated_at) {
    return { skipped: "prices unchanged since last check" };
  }

  // Every confirmed alert, from key metadata alone.
  const subs = [];
  let cursor;
  do {
    const page = await env.ALERTS.list({ prefix: "sub:", cursor });
    for (const k of page.keys) if (k.metadata) subs.push({ key: k.name, meta: k.metadata });
    cursor = page.list_complete ? null : page.cursor;
  } while (cursor);

  const byEmail = new Map();
  for (const { key, meta } of subs) {
    const row = feed.clubs[meta.c];
    if (!row) continue;
    const now = row[2], was = meta.p;
    if (!(now > 0) || !(was > 0)) continue;
    // A real drop: at least 2% and at least a dollar under what they were
    // last told, and not so far under that it's probably the wrong product.
    if (now > was - Math.max(1, was * 0.02) || now < was * SANE_FLOOR) continue;
    if (!byEmail.has(meta.e)) byEmail.set(meta.e, []);
    byEmail.get(meta.e).push({
      key, meta, id: key.slice(4), tok: meta.u, slug: row[0], name: row[1], now, was, cur: meta.cur,
    });
  }

  // Resend's free plan sends 100 a day (sign-up confirmations count too), and
  // one batch call takes up to 100. Anything past the cap waits for the next run.
  const max = Math.min(100, parseInt(env.MAX_EMAILS_PER_RUN || "80", 10) || 80);
  const emails = [...byEmail.entries()];
  const now = emails.slice(0, max);
  const messages = now.map(([to, drops]) => dropEmail(env, to, drops, feed.rates));
  await sendEmails(env, messages);

  // Sent: the new lower price becomes the price to beat, so the same drop is
  // never emailed twice. Putting the key again also restarts its one-year life.
  for (const [, drops] of now) {
    for (const d of drops) {
      await env.ALERTS.put(d.key, "1", {
        metadata: { ...d.meta, p: d.now }, expirationTtl: YEAR,
      });
    }
  }
  const done = emails.length <= max;
  if (done) await env.ALERTS.put("state", JSON.stringify({ gen: feed.generated_at, at: new Date().toISOString() }));
  return { alerts: subs.length, emailed: now.length, waiting: emails.length - now.length };
}

// --- entry points -------------------------------------------------------------

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "");
    try {
      if (path === API + "/health") {
        const ok = Boolean(env.ALERTS && env.RESEND_API_KEY);
        return json({ ok }, 200, { "Cache-Control": "public, max-age=300" });
      }
      if (path === API + "/subscribe" && request.method === "POST") return await subscribe(request, env);
      if (path === API + "/confirm" && request.method === "GET") return await confirmPage(url, env);
      if (path === API + "/confirm" && request.method === "POST") return await confirm(request, env);
      if (path === API + "/unsubscribe" && (request.method === "GET" || request.method === "POST")) {
        return await unsubscribe(request, env);
      }
      return json({ ok: false, message: "Not found" }, 404);
    } catch (err) {
      console.error(err && err.stack ? err.stack : String(err));
      const msg = "Something went wrong on our side. Please try again in a few minutes.";
      return (request.headers.get("Content-Type") || "").includes("application/json")
        ? json({ ok: false, message: msg }, 500)
        : page(env, "Something went wrong", "<p>" + esc(msg) + "</p>", 500);
    }
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(checkPrices(env).then(
      (r) => console.log("price check", JSON.stringify(r)),
      (e) => { console.error("price check failed", e && e.stack ? e.stack : String(e)); throw e; },
    ));
  },
};
