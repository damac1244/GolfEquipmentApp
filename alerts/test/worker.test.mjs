// Run with: node --test alerts/test/
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import worker, { checkPrices, money, normEmail, saving } from "../src/index.js";

// --- fakes: Workers KV in memory, and fetch for the price feed + Resend --------

class FakeKV {
  constructor() { this.m = new Map(); this.writes = 0; }
  async get(k, type) {
    const v = this.m.get(k);
    if (!v) return null;
    return type === "json" ? JSON.parse(v.value) : v.value;
  }
  async getWithMetadata(k) {
    const v = this.m.get(k);
    return v ? { value: v.value, metadata: v.metadata ?? null } : { value: null, metadata: null };
  }
  async put(k, value, opts = {}) { this.writes++; this.m.set(k, { value, metadata: opts.metadata, ttl: opts.expirationTtl }); }
  async delete(k) { this.m.delete(k); }
  async list({ prefix = "", cursor } = {}) {
    const all = [...this.m.keys()].filter((k) => k.startsWith(prefix)).sort();
    const start = cursor ? parseInt(cursor, 10) : 0;
    const page = all.slice(start, start + 2); // tiny pages to exercise the cursor loop
    const next = start + 2;
    return {
      keys: page.map((name) => ({ name, metadata: this.m.get(name).metadata })),
      list_complete: next >= all.length,
      cursor: String(next),
    };
  }
}

let kv, env, sent, feed, resendFails;

function setFeed(prices, gen = "2026-12-09T11:40:00Z") {
  feed = {
    generated_at: gen,
    rates: { CAD: 1.4, GBP: 0.77 },
    clubs: Object.fromEntries(Object.entries(prices).map(([id, p]) => [id, [id + "-slug", "Club " + id, p]])),
  };
}

beforeEach(() => {
  kv = new FakeKV();
  sent = [];
  resendFails = false;
  env = { ALERTS: kv, RESEND_API_KEY: "re_test", SITE_URL: "https://thebagdropgolf.com", MAILING_ADDRESS: "PO Box 1, Toronto ON" };
  setFeed({ c1: 500, c2: 300 });
  globalThis.fetch = async (url, init = {}) => {
    url = String(url);
    if (url.startsWith("https://thebagdropgolf.com/clubs/alerts-feed.json")) {
      return new Response(JSON.stringify(feed), { status: 200 });
    }
    if (url.startsWith("https://api.resend.com/emails")) {
      if (resendFails) return new Response("nope", { status: 500 });
      const body = JSON.parse(init.body);
      const list = Array.isArray(body) ? body : [body];
      sent.push(...list);
      return new Response(JSON.stringify({ data: list.map((_, i) => ({ id: "e" + i })) }), { status: 200 });
    }
    throw new Error("unexpected fetch " + url);
  };
});

const call = (path, init) => worker.fetch(new Request("https://thebagdropgolf.com" + path, init), env);
const post = (path, data) => call(path, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
});
const postForm = (path, data) => call(path, { method: "POST", body: new URLSearchParams(data) });

async function signUp(email, club, cur = "USD") {
  const r = await post("/api/alerts/subscribe", { email, club, cur });
  const d = await r.json();
  assert.equal(d.ok, true, d.message);
  const link = sent.at(-1).text.match(/confirm\?t=([a-f0-9]{32})/)[1];
  const c = await postForm("/api/alerts/confirm", { t: link });
  assert.equal(c.status, 200);
  return link;
}

// --- tests ----------------------------------------------------------------------

test("helpers", () => {
  assert.equal(normEmail("  Dan@Example.COM "), "dan@example.com");
  assert.equal(normEmail("nope"), null);
  assert.equal(normEmail("a@b"), null);
  assert.equal(money(674.99, "USD", {}), "$674.99");
  assert.equal(money(674.99, "CAD", { CAD: 1.4262 }), "≈ CA$963 (US$674.99)");
  assert.equal(money(10, "XYZ", { CAD: 1.4 }), "$10.00");
  assert.equal(saving(413.99, 379, "CAD", { CAD: 1.4262 }), "≈ CA$49");
  assert.equal(saving(413.99, 379, "USD", {}), "$34.99");
});

test("health says off without a Resend key", async () => {
  assert.deepEqual(await (await call("/api/alerts/health")).json(), { ok: true });
  delete env.RESEND_API_KEY;
  assert.deepEqual(await (await call("/api/alerts/health")).json(), { ok: false });
});

test("sign-up sends a confirmation and creates nothing until confirmed", async () => {
  const r = await post("/api/alerts/subscribe", { email: "a@x.com", club: "c1", cur: "CAD" });
  assert.equal((await r.json()).ok, true);
  assert.equal(sent.length, 1);
  assert.match(sent[0].subject, /Confirm your price alert for Club c1/);
  assert.match(sent[0].html, /CA\$700/);
  assert.equal([...kv.m.keys()].filter((k) => k.startsWith("sub:")).length, 0);

  // Visiting the link only shows a button (mail scanners open links).
  const t = sent[0].text.match(/confirm\?t=([a-f0-9]{32})/)[1];
  const g = await call("/api/alerts/confirm?t=" + t);
  assert.match(await g.text(), /Yes, watch this price/);
  assert.equal([...kv.m.keys()].filter((k) => k.startsWith("sub:")).length, 0);

  const c = await postForm("/api/alerts/confirm", { t });
  assert.match(await c.text(), /Your alert is on/);
  const subs = [...kv.m.entries()].filter(([k]) => k.startsWith("sub:"));
  assert.equal(subs.length, 1);
  assert.equal(subs[0][1].metadata.p, 500);
  assert.equal(subs[0][1].metadata.cur, "CAD");
  assert.ok(JSON.stringify(subs[0][1].metadata).length < 1024);

  // The link works once.
  const again = await call("/api/alerts/confirm?t=" + t);
  assert.equal(again.status, 410);
});

test("bad input is refused", async () => {
  assert.equal((await post("/api/alerts/subscribe", { email: "bad", club: "c1" })).status, 400);
  assert.equal((await post("/api/alerts/subscribe", { email: "a@x.com", club: "nope!" })).status, 400);
  assert.equal((await post("/api/alerts/subscribe", { email: "a@x.com", club: "c999" })).status, 404);
  assert.equal(sent.length, 0);
});

test("honeypot pretends to work and sends nothing", async () => {
  const r = await post("/api/alerts/subscribe", { email: "a@x.com", club: "c1", website: "spam" });
  assert.equal((await r.json()).ok, true);
  assert.equal(sent.length, 0);
});

test("at most 5 confirmation emails per address per day", async () => {
  for (let i = 0; i < 5; i++) {
    assert.equal((await post("/api/alerts/subscribe", { email: "v@x.com", club: "c1" })).status, 200);
  }
  const r = await post("/api/alerts/subscribe", { email: "V@x.com", club: "c2" });
  assert.equal(r.status, 429);
  assert.equal(sent.length, 5);
});

test("rate limiter, when bound, blocks", async () => {
  env.SIGNUP_LIMIT = { limit: async () => ({ success: false }) };
  assert.equal((await post("/api/alerts/subscribe", { email: "a@x.com", club: "c1" })).status, 429);
});

test("price check emails real drops once, grouped per person", async () => {
  await signUp("a@x.com", "c1", "CAD");
  await signUp("a@x.com", "c2");
  await signUp("b@x.com", "c1");
  sent = [];

  // Same price file: nothing to do.
  await env.ALERTS.put("state", JSON.stringify({ gen: feed.generated_at }));
  assert.deepEqual(await checkPrices(env), { skipped: "prices unchanged since last check" });

  // c1 drops 500 -> 450, c2 moves 300 -> 299.50 (too small to count).
  setFeed({ c1: 450, c2: 299.5 }, "2026-12-10T11:40:00Z");
  const r = await checkPrices(env);
  assert.deepEqual(r, { alerts: 3, emailed: 2, waiting: 0 });
  assert.equal(sent.length, 2);
  const a = sent.find((m) => m.to[0] === "a@x.com");
  assert.match(a.subject, /Price drop: Club c1 is now ≈ CA\$630/);
  assert.match(a.html, /was ≈ CA\$700/);
  assert.match(a.html, /PO Box 1, Toronto ON/);
  assert.match(a.headers["List-Unsubscribe"], /unsubscribe\?k=[a-f0-9]{32}&t=[a-f0-9]{32}>/);
  assert.equal(a.headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click");

  // Run again on the same file: skipped. New file with same price: no repeat.
  sent = [];
  assert.ok((await checkPrices(env)).skipped);
  setFeed({ c1: 450, c2: 299.5 }, "2026-12-11T11:40:00Z");
  assert.equal((await checkPrices(env)).emailed, 0);

  // Both drop: one email for a@ listing two clubs.
  setFeed({ c1: 400, c2: 250 }, "2026-12-12T11:40:00Z");
  await checkPrices(env);
  const a2 = sent.find((m) => m.to[0] === "a@x.com");
  assert.match(a2.subject, /2 clubs you're watching just got cheaper/);
});

test("suspicious crash in price is ignored", async () => {
  await signUp("a@x.com", "c1");
  sent = [];
  setFeed({ c1: 150, c2: 300 }, "2026-12-10T00:00:00Z"); // 70% off: likely the wrong listing
  assert.equal((await checkPrices(env)).emailed, 0);
  assert.equal(sent.length, 0);
});

test("over the per-run cap, the rest wait for the next run", async () => {
  env.MAX_EMAILS_PER_RUN = "2";
  for (const e of ["a", "b", "c"]) await signUp(e + "@x.com", "c1");
  sent = [];
  setFeed({ c1: 400, c2: 300 }, "2026-12-10T00:00:00Z");
  assert.deepEqual(await checkPrices(env), { alerts: 3, emailed: 2, waiting: 1 });
  assert.deepEqual(await checkPrices(env), { alerts: 3, emailed: 1, waiting: 0 });
  assert.ok((await checkPrices(env)).skipped);
  assert.equal(sent.length, 3);
});

test("if sending fails nothing is marked sent", async () => {
  await signUp("a@x.com", "c1");
  sent = [];
  resendFails = true;
  setFeed({ c1: 400, c2: 300 }, "2026-12-10T00:00:00Z");
  await assert.rejects(checkPrices(env));
  resendFails = false;
  assert.equal((await checkPrices(env)).emailed, 1);
});

test("unsubscribe: GET asks, POST removes, wrong token does nothing", async () => {
  await signUp("a@x.com", "c1");
  sent = [];
  setFeed({ c1: 400, c2: 300 }, "2026-12-10T00:00:00Z");
  await checkPrices(env);
  const url = sent[0].headers["List-Unsubscribe"].slice(1, -1).replace("https://thebagdropgolf.com", "");

  const bad = url.replace(/t=([a-f0-9])/, (m, c) => "t=" + (c === "0" ? "1" : "0"));
  await call(bad, { method: "POST", body: "List-Unsubscribe=One-Click",
    headers: { "Content-Type": "application/x-www-form-urlencoded" } });
  assert.equal([...kv.m.keys()].filter((k) => k.startsWith("sub:")).length, 1);

  assert.match(await (await call(url)).text(), /Yes, stop emailing me/);
  assert.equal([...kv.m.keys()].filter((k) => k.startsWith("sub:")).length, 1);

  const r = await call(url, { method: "POST", body: "List-Unsubscribe=One-Click",
    headers: { "Content-Type": "application/x-www-form-urlencoded" } });
  assert.equal(r.status, 200);
  assert.equal([...kv.m.keys()].filter((k) => k.startsWith("sub:")).length, 0);
});

test("re-subscribing keeps old unsubscribe links working", async () => {
  await signUp("a@x.com", "c1");
  const before = [...kv.m.values()].find((v) => v.metadata && v.metadata.u).metadata.u;
  await signUp("a@x.com", "c1");
  const subs = [...kv.m.entries()].filter(([k]) => k.startsWith("sub:"));
  assert.equal(subs.length, 1);
  assert.equal(subs[0][1].metadata.u, before);
});

test("emails escape club names", async () => {
  feed.clubs.c1[1] = "<script>x</script>";
  await post("/api/alerts/subscribe", { email: "a@x.com", club: "c1" });
  assert.ok(!sent[0].html.includes("<script>"));
});
