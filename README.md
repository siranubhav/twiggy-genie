# Twiggy Genie

- **Live app:** https://twiggy-genie-api-y3gf.onrender.com (log in with `veg@twiggy.example.com` / `twiggy-demo`, or sign up)
- **MCP server:** `https://twiggy-genie-api-y3gf.onrender.com/mcp` (Streamable HTTP, header `Authorization: Bearer <token>`)
- **Get a test token:** no login needed, and every call creates a fresh user

  ```bash
  curl -X POST https://twiggy-genie-api-y3gf.onrender.com/api/eval/token \
    -H "Content-Type: application/json" \
    -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
  ```

  In PowerShell:

  ```powershell
  $body = '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
  (Invoke-RestMethod https://twiggy-genie-api-y3gf.onrender.com/api/eval/token -Method Post -ContentType application/json -Body $body).token
  ```

A small food-delivery app where an AI places the order for you, and the shop makes sure it can't place a bad one.

> "order something spicy under ₹300, no peanuts, I'm vegetarian"
> → Genie searches → fills the cart → shows the total → you say "yes" → order placed → tracked

It has three parts: a **shop API**, an **MCP server** with 8 tools that any AI assistant can use, and **Genie**, a chat
page whose agent uses those same tools. The AI is never trusted: diet, allergy, budget and confirmation rules are
backend code. See [ARCHITECTURE.md](ARCHITECTURE.md) for how it works and why.

## Test logins

| Email | Password | Profile |
|---|---|---|
| `veg@twiggy.example.com` | `twiggy-demo` | Vegetarian, peanut allergy, Bengaluru |
| `nonveg@twiggy.example.com` | `twiggy-demo` | Eats everything, ₹500 budget, Mumbai |

These accounts are public and shared, so you may see someone else's cart or chat. Sign up for a private one.

**Things to try:** "something spicy under ₹300", then "make it two", then "yes". Or "order 10 masala dosas",
which needs two yeses. Click a tool call in the chat to see its input and result.

## Use the MCP server

1. Get a token as shown at the top. `allergens`, `city` and `budget` are optional. `diet` is `veg`, `jain`,
   `eggetarian` or `nonveg`.
2. Connect any MCP client to the `/mcp` address with that token. To try it by hand, run
   `npx @modelcontextprotocol/inspector@latest`.

**Tools:** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`,
`track_order`, `cancel_order`.

An order always needs `preview_order` first. It returns a `confirmation_id` that works once, for 10 minutes, for that
user and that exact cart.

## Run it yourself

You need Python 3.12, Node 22, a Postgres database and a free Gemini key.

```powershell
copy .env.example .env             # then fill in DATABASE_URL and GEMINI_API
cd frontend
npm ci
npm run build
cd ..\backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m scripts.seed             # creates tables, loads the dataset and test logins. Safe to repeat
uvicorn app.main:app
```

Open http://127.0.0.1:8000. On macOS or Linux, use `python3.12` and `source .venv/bin/activate`.

**Tests** use a throwaway local Postgres and a scripted model, never your database or Gemini key:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\test_db.ps1    # needs the PostgreSQL bin folder on PATH
python -m pytest -q
```

**Deploy:** `render.yaml` describes one free Render service in Singapore, built from the `Dockerfile`. Set `DATABASE_URL`
and `GEMINI_API` in the Render dashboard. Point an uptime monitor at `/ping`, which never touches the database. Don't use
`/health`: it queries Neon and would stop it from sleeping.

## What works

| Feature | Status |
|---|---|
| Search with filters, menus, delivery time | Done |
| Signup, login, profile, separate data for each user | Done |
| Diet, allergy, closed-restaurant, city and budget rules in code | Done |
| One-time confirmation IDs, safe against parallel calls | Done |
| MCP server with 8 tools and token login | Done |
| Genie: streaming, visible tool calls, multi-turn edits, clarifying questions | Done |
| Confirmation gate: Genie can't order without a plain "yes" | Done |
| Web page with live cart and order status | Done |
| Payments and real delivery | Simulated. Status moves on every 20 seconds |
| Voice, Hinglish, preference memory | Not built |

## Eval results

`backend/evals/run_evals.py` plays the user through the real chat endpoint, with a fresh user for each intent. It judges
from the database, the tool calls and the raw dataset, and checks the wording only for things like an honest "no". It
runs all 40 sample intents, plus our own cases: a multi-turn edit, the three kinds of prompt injection in the dataset,
and a dish that is blocked by an allergy.

| 27 Dec 2026, `gemini-3.5-flash-lite` | Run 1 | Final run |
|---|---|---|
| Sample intents passed | 39 of 40 | **40 of 40** |
| Our own cases passed | 4 of 4 | **6 of 6** |
| Constraint violations (diet, allergy, price limit, address, ordering without a yes) | 0 | **0** |
| Tool calls per conversation, average | 4.6 | 4.1 |
| Time per reply, median and 95th percentile | 5.5s and 12.2s | 5.1s and 9.8s |
| Tokens, all conversations | 945,403 in, 9,820 out | 1,067,550 in, 10,027 out |
| Cost | ₹0, free tier | ₹0, free tier |

Full conversations are in `backend/evals/results/`.

**What changed between the runs**

- **Intent 5:** asked for 10 paneer biryanis, Genie offered another dish but ordered 1. It now keeps the quantity.
- **Intent 34:** a first fix made Genie ignore a ₹150 limit. Fixed in the shop's own "nothing found" message.
- **"bhelpuri":** found by hand on the live site. Genie said the dish isn't sold, but it is, and it contains peanut. Search now
  returns the true reason. This became two new eval cases.
- **The eval script:** the simulated user now repeats their price limit and allergies, because a bare "OK" also agreed to
  "raise your limit?". The check for an honest "no" now also accepts "nothing" and "contains ...".

**What these numbers don't show**

- Each intent was run once in each run, and AI answers vary. 40 of 40 does not mean it never fails.
- The fixes were made after seeing these same intents, so this is not a test on unseen requests.
- How close an alternative is to the request isn't scored. In intent 29 Genie offered gulab jamun instead of chicken biryani:
  safe and agreed to, but not a good match.

## AI usage log

This project was built with a lot of AI help, and this log is meant to be honest about that.

- **Tool:** Claude Code (Claude Opus 5.6). It wrote nearly all of the code, tests, prompts and docs in this repo, including
  this README.
- **What I did:** set the goal, the plan, the rules and the fixed contract in a project guide. I made the main
  decisions: the stack, all safety rules in code and not in the prompt, the delivery-city rule, hosting region and plan, one service instead of
  two, and what to leave out. I directed the work phase by phase.
- **What the AI did on its own:** the detailed design inside each phase, the debugging, and running the tests and evals.
- **How it was checked:** automated tests, a real MCP client and MCP Inspector, a browser run of the full order flow, and
  the evals above. Eight safety checks were removed one at a time to see if the tests noticed. One was missed, so a test was added.
- **Where the AI was wrong:** it assumed the wrong cities for some dishes in two tests, its first Genie prompt
  forgot the quantity when offering an alternative, and its search told a user with a peanut allergy that bhelpuri was
  "not available" when it was really blocked for peanut. I found that one by using the live site.
- **In the product:** Genie runs on Google Gemini (`gemini-3.5-flash-lite`, with `gemini-3.1-flash-lite` as backup).
