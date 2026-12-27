import { useCallback, useEffect, useState } from "react";
import { api, ApiError, getToken, setToken, type Cart, type Order, type Profile } from "./api";
import { AuthForm, ProfileForm } from "./Forms";
import { Chat } from "./Chat";
import { CartPanel, OrderPanel } from "./Panels";

const FINISHED = ["DELIVERED", "CANCELLED"];

export function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(getToken() !== null);
  const [loadError, setLoadError] = useState("");
  const [editing, setEditing] = useState(false);
  const [cart, setCart] = useState<Cart | null>(null);
  const [order, setOrder] = useState<Order | null>(null);

  const logOut = useCallback(() => {
    setToken(null);
    setProfile(null);
    setCart(null);
    setOrder(null);
    setEditing(false);
  }, []);

  const loadShop = useCallback(async () => {
    const [newCart, newOrder] = await Promise.all([
      api<Cart>("GET", "/api/cart"),
      api<Order>("GET", "/api/orders/latest").catch((e) => {
        if (e instanceof ApiError && e.status === 404) return null; // no orders yet
        throw e;
      }),
    ]);
    setCart(newCart);
    setOrder(newOrder);
  }, []);

  const start = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      setProfile(await api<Profile>("GET", "/api/me"));
      await loadShop();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) logOut();
      else setLoadError("Could not reach Twiggy. The server may be waking up.");
    } finally {
      setLoading(false);
    }
  }, [loadShop, logOut]);

  useEffect(() => {
    if (getToken()) void start();
  }, [start]);

  // Follow an active order. Stops when it is finished, so an open tab doesn't keep the database awake.
  const active = order !== null && !FINISHED.includes(order.status);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => {
      api<Order>("GET", "/api/orders/latest").then(setOrder).catch(() => {});
    }, 5000);
    return () => clearInterval(timer);
  }, [active]);

  if (loading) return <p className="center" role="status">Loading…</p>;
  if (loadError)
    return (
      <div className="center">
        <p role="alert">{loadError}</p>
        <button onClick={() => void start()}>Try again</button>
      </div>
    );
  if (!profile) return <AuthForm onDone={start} />;

  return (
    <div className="app">
      <header>
        <h1>🧞 Twiggy Genie</h1>
        <p className="chips">
          <span>{profile.diet}</span>
          <span>{profile.city}</span>
          <span>{profile.allergens.length ? `no ${profile.allergens.join(", ").replace("_", " ")}` : "no allergies"}</span>
          {profile.budget && <span>budget ₹{profile.budget}</span>}
        </p>
        <nav>
          <button className="quiet" onClick={() => setEditing(!editing)} aria-expanded={editing}>Profile</button>
          <button className="quiet" onClick={logOut}>Log out</button>
        </nav>
      </header>
      <main>
        <Chat onShopChange={loadShop} onCart={setCart} />
        <aside>
          {editing && (
            <ProfileForm
              profile={profile}
              onSaved={(saved) => {
                setProfile(saved);
                setEditing(false);
                void loadShop();
              }}
            />
          )}
          <CartPanel cart={cart} onChange={setCart} />
          <OrderPanel order={order} onChange={setOrder} />
        </aside>
      </main>
    </div>
  );
}
