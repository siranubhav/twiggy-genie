import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, streamChat, type Cart, type ChatEvent, type Preview } from "./api";

type Tool = { kind: "tool"; id: string; name: string; args: Record<string, unknown>; ok?: boolean; result?: unknown; error?: string | null };
type Text = { kind: "text"; from: "user" | "genie" | "error"; text: string };
type Entry = Text | Tool;

const LABELS: Record<string, string> = {
  search_restaurants: "Searched restaurants", get_menu: "Read a menu", add_to_cart: "Changed the cart",
  view_cart: "Checked the cart", preview_order: "Previewed the order", place_order: "Placed the order",
  track_order: "Checked the order status", cancel_order: "Cancelled the order",
};
const EXAMPLES = ["Something spicy under ₹300", "A light lunch, not spicy", "Biryani for two"];

/** Add one streamed event to the conversation. */
function addEvent(entries: Entry[], event: ChatEvent): Entry[] {
  const last = entries.at(-1);
  switch (event.type) {
    case "text":
      return last?.kind === "text" && last.from === "genie"
        ? [...entries.slice(0, -1), { ...last, text: last.text + event.text }]
        : [...entries, { kind: "text", from: "genie", text: event.text }];
    case "tool_call":
      return [...entries, { kind: "tool", id: event.id, name: event.name, args: event.args }];
    case "tool_result":
      return entries.map((e) =>
        e.kind === "tool" && e.id === event.id ? { ...e, ok: event.ok, result: event.result, error: event.error } : e);
    case "error":
      return [...entries, { kind: "text", from: "error", text: event.message }];
    default:
      return entries;
  }
}

function ToolCall({ tool }: { tool: Tool }) {
  const state = tool.ok === undefined ? "running" : tool.ok ? "ok" : "refused";
  return (
    <details className={`tool ${state}`}>
      <summary>
        {{ running: "⏳", ok: "✓", refused: "✕" }[state]} {tool.ok ? LABELS[tool.name] ?? tool.name : tool.name}
        {state === "refused" && ": refused"} <code>{tool.name}</code>
      </summary>
      <pre>{JSON.stringify(tool.args, null, 2)}</pre>
      {tool.ok !== undefined && <pre>{tool.error ?? JSON.stringify(tool.result, null, 2)}</pre>}
    </details>
  );
}

/** Built from the shop's own answer, not from the AI's words, so the user confirms real numbers. */
function PreviewCard({ preview, onYes }: { preview: Preview; onYes?: () => void }) {
  return (
    <div className="card preview">
      <strong>{preview.restaurant_name}</strong>
      <ul>
        {preview.items.map((i) => (
          <li key={i.dish_id}><span>{i.quantity} × {i.name}</span><span className="price">₹{i.line_total}</span></li>
        ))}
      </ul>
      <p className="total"><span>Total</span><span>₹{preview.total}</span></p>
      <p className="muted">To {preview.address} · about {preview.eta_minutes} min</p>
      {preview.needs_extra_confirmation && (
        <p className="error">{preview.extra_confirmation_reason}. You will be asked to say yes twice.</p>
      )}
      {onYes && <button onClick={onYes}>Yes, place the order</button>}
    </div>
  );
}

export function Chat({ onShopChange, onCart }: { onShopChange: () => Promise<void>; onCart: (cart: Cart) => void }) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const log = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api<{ role: "user" | "genie"; text: string }[]>("GET", "/api/chat")
      .then((old) => setEntries((now) => (now.length ? now : old.map((m) => ({ kind: "text", from: m.role, text: m.text })))))
      .catch(() => {});
  }, []);

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [entries]);

  async function send(text: string) {
    if (busy || !text.trim()) return;
    setBusy(true);
    setDraft("");
    setEntries((e) => [...e, { kind: "text", from: "user", text }]);
    try {
      await streamChat(text, (event) => {
        setEntries((e) => addEvent(e, event));
        if (event.type === "tool_result" && event.ok && ["add_to_cart", "view_cart"].includes(event.name))
          onCart(event.result as Cart);
      });
    } catch (e) {
      setEntries((old) => addEvent(old, { type: "error", message: (e as Error).message }));
    }
    await onShopChange().catch(() => {});
    setBusy(false);
    input.current?.focus();
  }

  async function newChat() {
    try {
      await api("DELETE", "/api/chat");
      setEntries([]);
    } catch (e) {
      setEntries((old) => addEvent(old, { type: "error", message: (e as Error).message }));
    }
  }

  // The yes button belongs to the newest preview, and only until the user says something else.
  const lastUser = entries.findLastIndex((e) => e.kind === "text" && e.from === "user");
  const lastPreview = entries.findLastIndex((e) => e.kind === "tool" && e.name === "preview_order" && e.ok === true);

  return (
    <section className="chat" aria-label="Chat with Genie">
      <div className="log" ref={log} role="log" aria-busy={busy} tabIndex={0} aria-label="Conversation">
        {entries.length === 0 && (
          <div className="hello">
            <h2>What would you like to eat?</h2>
            {EXAMPLES.map((x) => <button key={x} className="quiet" onClick={() => send(x)}>{x}</button>)}
          </div>
        )}
        {entries.map((entry, i) =>
          entry.kind === "text" ? (
            <p key={i} className={`bubble ${entry.from}`}>{entry.text}</p>
          ) : (
            <div key={i}>
              <ToolCall tool={entry} />
              {entry.name === "preview_order" && entry.ok && (
                <PreviewCard
                  preview={entry.result as Preview}
                  onYes={i === lastPreview && i > lastUser && !busy ? () => send("yes") : undefined}
                />
              )}
            </div>
          ),
        )}
        {busy && <p className="muted">Genie is working…</p>}
      </div>
      <form onSubmit={(e: FormEvent) => { e.preventDefault(); void send(draft); }}>
        <button type="button" className="quiet" onClick={newChat} disabled={busy}>New chat</button>
        <input ref={input} value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={1000}
          aria-label="Message to Genie" placeholder="Order something spicy under ₹300" autoComplete="off" />
        <button disabled={busy || !draft.trim()}>Send</button>
      </form>
    </section>
  );
}
