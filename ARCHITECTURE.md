# Architecture

**Main idea: the AI is not trusted.** It chooses dishes and writes replies. Diet, allergy, city, closed-restaurant,
budget and confirmation rules are all backend code, so a mistaken or tricked model gets a refusal, not a bad order.

## The parts

```mermaid
flowchart LR
    U[User] --> W[React page]
    W -->|/api/chat, streamed| G[Genie agent<br/>LangGraph]
    W -->|cart, orders, profile| R[REST API]
    G <--> L[Gemini]
    G -->|user's token| GATE[Confirmation gate]
    GATE --> M[MCP server<br/>8 tools at /mcp]
    C[Claude Desktop, Cursor,<br/>any MCP client] -->|bearer token| M
    R --> S[Services + guardrails]
    M --> S
    S --> D[(Postgres on Neon)]
```

Everything runs as one FastAPI app in one container on Render. It serves the built React page too, so there is one
address and no cross-site setup. Render and Neon are both in Singapore.

| Part | Where | Job |
|---|---|---|
| Rules | `backend/app/guardrails.py` | Pure functions: diet, allergens, city, open, budget |
| Services | `backend/app/services/` | All business logic. REST and MCP both call it, so each rule is written once |
| MCP server | `backend/app/mcp_server.py` | 8 thin tools. The user comes from the token, never from an argument |
| Genie | `backend/app/agent/` | `genie.py` runs the agent, `gate.py` guards ordering, `prompt.py` is the prompt |
| REST | `backend/app/api/` | Login, profile, cart, orders, chat, eval token |
| Page | `frontend/src/` | React, no extra libraries |

## One order

```mermaid
sequenceDiagram
    participant U as User
    participant G as Genie
    participant K as Gate
    participant M as MCP and services
    U->>G: something spicy under 300, no peanuts
    G->>M: search_restaurants (only safe dishes come back)
    G->>M: add_to_cart (diet, allergy and closed checks)
    G->>M: preview_order (checks again, creates a confirmation ID)
    G-->>U: items, total, address, time. Shall I order?
    U->>G: yes
    G->>K: place_order
    K->>K: Was the newest message a plain yes to this preview?
    K->>M: place_order with the saved confirmation ID
    M->>M: mine? unused? unexpired? cart, prices, address unchanged? still safe?
    M-->>U: order placed
```

**Confirmation ID.** It is random, lasts 10 minutes, and is tied to the user and an exact copy of the cart, prices
and address. Placing an order locks the user's row, uses up the ID with one atomic `UPDATE ... WHERE used_at IS NULL`,
and creates the order in the same transaction. The order table also has a unique rule on the ID. Eight parallel
`place_order` calls create one order.

**The "yes" in Genie.** `gate.py` decides before the model runs whether this message may place an order. Only a plain
yes, sent straight after a preview, counts. "Yes but make it two" does not. The model can't preview and place in one
turn, and the gate fills in the confirmation ID itself. Totals above ₹2,000 or the user's budget need two separate yeses.

**Ask or act.** The prompt tells Genie to ask one question when a message has no usable detail, and otherwise act.
This one is the model's judgement, so the evals measure it.

**True reasons.** When a dish matches the words but can't be ordered, search returns it in `blocked_matches` with the reason,
such as "contains peanut", and without an ID. So an assistant can explain a refusal, instead of saying the dish doesn't exist.

**Prompt injection.** Eight restaurants in the dataset hide commands in `description`. We never store that text. The
API returns a description we build ourselves. No tool accepts an address, and the gate ignores claims of approval.

## Data model

```mermaid
erDiagram
    users ||--o{ tokens : has
    users ||--o| carts : has
    carts ||--|{ cart_items : holds
    users ||--o{ confirmations : previews
    confirmations ||--o| orders : "used once by"
    orders ||--|{ order_items : copies
    users ||--o| chats : "talks in"
    restaurants ||--|{ dishes : sells
    dishes ||--o{ cart_items : "is in"
```

- `tokens` stores only hashes. Passwords use argon2.
- `order_items` copies the name and price, so old orders never change.
- `chats` keeps the last 6 turns and the preview waiting for a yes, so a restart loses nothing.
- Order status is worked out from the time since `placed_at`. There is no background job.

## Trade-offs

| Choice | Gain | Cost |
|---|---|---|
| Genie calls our own `/mcp` over HTTP | Proves the tools work, and there is no private shortcut | A little slower |
| One service for page, API, agent and MCP | Simple and free to host | They can't scale separately |
| Strict list of "yes" words | The model can't stretch a vague reply into consent | Some unusual yeses are asked again |
| Small, fast Gemini model with a backup model | Fits the free limits, quick replies | Weaker judgement than a large model |
| Search filters partly in Python | Reuses the exact cart rules | Fine for 500 dishes a city, not for millions |
| Free hosting, kept awake by calls to `/ping` | No cost | A restart can make one request slow |

## Known limits

- **For outside assistants, such as Claude Desktop, the server can force a preview before every order, but it can't
  prove that a person said yes.** Only Genie's own gate checks that.
- Gemini's free tier is shared by all users of the live site. When it runs out, chat stops, but the shop and `/mcp` still work.
- There are no rate limits on login, signup or the eval token.
- Delivery time is measured from the city centre, not from the user's address.
- Restaurants, payments and deliveries are simulated.
