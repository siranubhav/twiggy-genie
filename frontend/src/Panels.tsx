import { useState } from "react";
import { api, type Cart, type Item, type Order } from "./api";

const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const words = (status: string) => {
  const text = status.replaceAll("_", " ").toLowerCase();
  return text[0].toUpperCase() + text.slice(1);
};

export function CartPanel({ cart, onChange }: { cart: Cart | null; onChange: (cart: Cart) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function setQuantity(item: Item, quantity: number) {
    setBusy(true);
    setError("");
    try {
      onChange(await api<Cart>("POST", "/api/cart/items", { dish_id: item.dish_id, quantity, mode: "set" }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-label="Cart">
      <h2>Cart</h2>
      {!cart?.items.length ? (
        <p className="muted">Empty. Ask Genie for something.</p>
      ) : (
        <>
          <p className="muted">{cart.restaurant_name}</p>
          <ul>
            {cart.items.map((item) => (
              <li key={item.dish_id}>
                <span>{item.name}</span>
                <span className="stepper">
                  <button disabled={busy} aria-label={`One less ${item.name}`} onClick={() => setQuantity(item, item.quantity - 1)}>−</button>
                  {item.quantity}
                  <button disabled={busy} aria-label={`One more ${item.name}`} onClick={() => setQuantity(item, item.quantity + 1)}>+</button>
                </span>
                <span className="price">₹{item.line_total}</span>
              </li>
            ))}
          </ul>
          <p className="total"><span>Total</span><span>₹{cart.total}</span></p>
          {cart.eta_minutes !== null && <p className="muted">About {cart.eta_minutes} min</p>}
          {cart.problems.map((p) => <p key={p} className="error">{p}</p>)}
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

export function OrderPanel({ order, onChange }: { order: Order | null; onChange: (order: Order) => void }) {
  const [error, setError] = useState("");
  if (!order) return null;
  const step = STEPS.indexOf(order.status);

  async function cancel() {
    setError("");
    try {
      onChange(await api<Order>("POST", `/api/orders/${order!.order_id}/cancel`));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <section className="card" aria-label="Latest order">
      <h2>Latest order</h2>
      <p className="muted">{order.order_id} · {order.restaurant_name}</p>
      <p>{order.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")} · ₹{order.total}</p>
      <p role="status" className="status">{words(order.status)}</p>
      {step >= 0 && (
        <ol className="steps" aria-hidden="true">
          {STEPS.map((s, i) => <li key={s} className={i <= step ? "on" : ""} title={words(s)} />)}
        </ol>
      )}
      {order.can_cancel && <button className="quiet" onClick={cancel}>Cancel order</button>}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}
