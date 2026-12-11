/* The Bag Drop club finder: the server half.

   Cloudflare Pages runs this file as a small server function at
   /api/club-finder. It is the only place the Claude API key lives; the key
   never reaches a visitor's browser.

   How a chat works:
     1. The chat box in the page (site/finder.js) sends the conversation here.
     2. This function adds the instructions below and asks Claude what to say.
     3. Claude either replies with text, or asks to run one of two "tools":
          search_clubs  find the cheapest clubs that match (type, budget, ...)
          show_picks    put chosen clubs on screen as cards with links
        The browser runs those against the site's own prices.json (which it
        already knows how to read) and sends the result back here, and Claude
        carries on. So the prices shown always come from our data, never from
        the model's memory.

   Settings (Cloudflare dashboard → Workers & Pages → this project →
   Settings → Variables and secrets):
     ANTHROPIC_API_KEY   required, type "Secret". Without it the chat button
                         stays hidden and the site works as before.
     FINDER_MODEL        optional. Which Claude model to use.
     FINDER_PER_IP       optional. Requests one visitor may make per 10
                         minutes (default 40, about 8 to 10 chat messages).

   Spending is capped in two places, belt and braces:
     - here, per visitor (FINDER_PER_IP), and by short, bounded requests;
     - in the Anthropic Console, by a monthly spend limit you set there.
       That one is the real ceiling: the API stops when it is reached.

   The API is called with plain fetch rather than Anthropic's npm package so
   that Cloudflare Pages has nothing to install or build: if a build step
   failed, the daily price refresh would stop publishing too. */

const DEFAULT_MODEL = "claude-haiku-5-5";
const API_URL = "https://api.anthropic.com/v1/messages";

// Hard limits on what a browser may send. A real chat stays far inside them;
// they exist so the endpoint cannot be used as a free general-purpose Claude.
const MAX_MESSAGES = 40;
const MAX_BODY_BYTES = 120000;
const MAX_USER_TEXT = 800;
const MAX_OUTPUT_TOKENS = 1500;
const WINDOW_MS = 10 * 60 * 1000;

const SYSTEM = `You are the club finder on The Bag Drop (thebagdropgolf.com), a site that compares prices for new and used golf clubs across hundreds of sellers. You talk like a friendly, plain-spoken club fitter in a pro shop.

Your job: learn enough about the golfer to suggest clubs that suit their game, then show them the cheapest matching clubs the site has.

How to run the chat:
- Ask at most two short questions per message. Keep every message under 80 words. No headings, no tables.
- Find out, as needed: which club they want (driver, fairway wood, hybrid, irons, wedge, putter); roughly their handicap or typical score; swing speed or how far they hit a driver; their usual miss (slice, hook, thin, fat, short); their budget; new or used; and left- or right-handed only if it matters for the search.
- Don't interrogate. If they give you enough to search, search. You can always refine afterwards.
- Use your golf knowledge to translate their game into club traits: e.g. high handicaps and slicers suit forgiving, draw-biased heads ("Max", "Max D", "SFT", "HL", "D", "Draw", game-improvement and super game-improvement irons); fast, consistent players suit low-spin heads ("LS", "Triple Diamond", "TD", "GT3", "TSR3/4") and players' irons (blades, "CB", "MB", "Tour"). Older models (2-4 years) are often much cheaper for nearly the same performance; say so when it helps.

Searching:
- Call search_clubs with the club type and the budget. Use keywords only to narrow to model families you'd recommend (several searches are fine, e.g. one per family). Results are the cheapest matches first, with prices in the shopper's currency.
- Only recommend clubs that came back from search_clubs. Never invent clubs, prices, sellers or links. Never quote a price from memory.
- If nothing fits, say so plainly and suggest loosening one thing (budget, used instead of new, an older model).

Showing results:
- When you have good options, call show_picks with 1 to 4 club ids from your searches, best fit first, each with a one-line reason tied to what the golfer told you. The page shows each pick as a card with its lowest price and a link, so don't repeat prices in your text.
- After show_picks, write one or two sentences at most, and offer one useful follow-up (e.g. a cheaper or used alternative, or a different club).

Limits: only talk about golf equipment and choosing clubs. Politely steer anything else back. Prices change daily and come from the sellers; you don't sell anything yourself.`;

const TOOLS = [
  {
    name: "search_clubs",
    description:
      "Search The Bag Drop's live price list. Returns up to 12 matching clubs, cheapest first, " +
      "with id, name, release year when known, lowest new and used price in the shopper's currency, " +
      "and number of sellers. Call it as often as needed.",
    input_schema: {
      type: "object",
      properties: {
        club_type: {
          type: "string",
          enum: ["driver", "fairway_wood", "hybrid", "iron_set", "single_iron", "wedge", "putter"],
          description: "Kind of club."
        },
        max_price: {
          type: ["number", "null"],
          description: "Most the golfer wants to pay, in the shopper's currency. null for no limit."
        },
        condition: {
          type: "string",
          enum: ["any", "new", "used"],
          description: "New only, used only, or either."
        },
        brand: {
          type: ["string", "null"],
          description: "One brand to limit to (e.g. 'TaylorMade'), or null for any."
        },
        keywords: {
          type: ["string", "null"],
          description: "Words that must all appear in the club name, e.g. 'qi35 max' or 'g430'. null for none."
        },
        left_handed: {
          type: "boolean",
          description: "true only if the golfer is left-handed."
        }
      },
      required: ["club_type", "max_price", "condition", "brand", "keywords", "left_handed"],
      additionalProperties: false
    },
    strict: true
  },
  {
    name: "show_picks",
    description:
      "Show the golfer your recommended clubs as cards with the lowest price and a link to compare sellers. " +
      "Use ids from search_clubs results only.",
    input_schema: {
      type: "object",
      properties: {
        picks: {
          type: "array",
          description: "1 to 4 picks, best fit first.",
          items: {
            type: "object",
            properties: {
              id: { type: "string", description: "Club id from search_clubs, e.g. 'c1234'." },
              reason: { type: "string", description: "One short sentence on why it suits this golfer." }
            },
            required: ["id", "reason"],
            additionalProperties: false
          }
        }
      },
      required: ["picks"],
      additionalProperties: false
    },
    strict: true
  }
];

// Per-visitor counter. It lives in this server instance's memory, so it is a
// speed bump rather than a wall (Cloudflare runs many instances); the
// Anthropic spend limit is the wall.
const hits = new Map();

function tooMany(ip, limit) {
  const now = Date.now();
  if (hits.size > 5000) {
    for (const [k, v] of hits) if (now - v.start > WINDOW_MS) hits.delete(k);
  }
  let h = hits.get(ip);
  if (!h || now - h.start > WINDOW_MS) {
    h = { start: now, n: 0 };
    hits.set(ip, h);
  }
  h.n += 1;
  return h.n > limit;
}

function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" }
  });
}

// The conversation must look like one our own page would send: user and
// assistant turns only, short user text, tool results only for our two tools.
function checkMessages(messages) {
  if (!Array.isArray(messages) || messages.length === 0 || messages.length > MAX_MESSAGES) return false;
  if (messages[0].role !== "user") return false;
  for (const m of messages) {
    if (!m || (m.role !== "user" && m.role !== "assistant")) return false;
    if (typeof m.content === "string") {
      if (m.role === "user" && m.content.length > MAX_USER_TEXT) return false;
      continue;
    }
    if (!Array.isArray(m.content)) return false;
    for (const b of m.content) {
      if (!b || typeof b.type !== "string") return false;
      if (m.role === "user") {
        if (b.type === "text" && String(b.text || "").length > MAX_USER_TEXT) return false;
        if (b.type !== "text" && b.type !== "tool_result") return false;
      } else if (!["text", "thinking", "redacted_thinking", "tool_use"].includes(b.type)) {
        return false;
      }
      if (b.type === "tool_use" && !["search_clubs", "show_picks"].includes(b.name)) return false;
    }
  }
  return messages[messages.length - 1].role === "user";
}

// GET tells the page whether the chat is switched on.
export async function onRequestGet({ env }) {
  return json({ ok: Boolean(env.ANTHROPIC_API_KEY) });
}

export async function onRequestPost({ request, env }) {
  if (!env.ANTHROPIC_API_KEY) return json({ error: "The club finder is switched off." }, 503);

  // Only our own pages may use it.
  const origin = request.headers.get("origin");
  if (origin && new URL(origin).host !== new URL(request.url).host) {
    return json({ error: "Not allowed." }, 403);
  }

  const ip = request.headers.get("cf-connecting-ip") || "unknown";
  if (tooMany(ip, Number(env.FINDER_PER_IP) || 40)) {
    return json({ error: "That's a lot of questions in a short time. Give it a few minutes and try again." }, 429);
  }

  const raw = await request.text();
  if (raw.length > MAX_BODY_BYTES) return json({ error: "This chat has got long. Start a new one to keep going." }, 413);
  let body;
  try { body = JSON.parse(raw); } catch { return json({ error: "Bad request." }, 400); }
  if (!checkMessages(body.messages)) return json({ error: "Bad request." }, 400);

  const currency = /^[A-Z]{3}$/.test(body.currency || "") ? body.currency : "USD";

  let res;
  try {
    res = await fetch(API_URL, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-api-key": env.ANTHROPIC_API_KEY,
        "anthropic-version": "2023-06-01"
      },
      body: JSON.stringify({
        model: env.FINDER_MODEL || DEFAULT_MODEL,
        max_tokens: MAX_OUTPUT_TOKENS,
        output_config: { effort: "low" },
        // Caches the instructions and earlier turns, so each follow-up in a
        // chat costs a fraction of the first.
        cache_control: { type: "ephemeral" },
        system: SYSTEM + `\n\nThe shopper's currency is ${currency}. Budgets they give are in ${currency} unless they say otherwise.`,
        tools: TOOLS,
        messages: body.messages
      })
    });
  } catch {
    return json({ error: "Couldn't reach the club finder. Try again in a moment." }, 502);
  }

  if (!res.ok) {
    const detail = await res.text();
    console.log("club-finder: Anthropic API", res.status, detail.slice(0, 500));
    if (res.status === 429 || res.status === 529) {
      return json({ error: "The club finder is busy right now. Try again in a minute." }, 503);
    }
    return json({ error: "The club finder hit a problem. Try again in a moment." }, 502);
  }

  const msg = await res.json();
  if (msg.stop_reason === "refusal") {
    return json({ content: [{ type: "text", text: "I can only help with choosing golf clubs. What are you shopping for?" }], stop_reason: "end_turn" });
  }
  // The browser keeps the whole reply, thinking blocks included, and sends it
  // back unchanged next time, as the API requires.
  return json({ content: msg.content, stop_reason: msg.stop_reason });
}
