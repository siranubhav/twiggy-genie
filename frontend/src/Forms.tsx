import { useState, type FormEvent } from "react";
import { api, setToken, type Profile } from "./api";

const DIETS = ["veg", "jain", "eggetarian", "nonveg"];
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];

/** Runs a form's request, and keeps its error message and busy state. */
function useSubmit(work: (form: FormData) => Promise<void>) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await work(form);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }
  return { error, busy, submit };
}

function readProfile(form: FormData) {
  const address = String(form.get("address")).trim();
  const budget = String(form.get("budget"));
  return {
    name: String(form.get("name")),
    diet: String(form.get("diet")),
    city: String(form.get("city")),
    allergens: form.getAll("allergens").map(String),
    budget: budget ? Number(budget) : null,
    ...(address ? { address } : {}),
  };
}

function ProfileFields({ profile }: { profile?: Profile }) {
  return (
    <>
      <label>Name<input name="name" autoComplete="name" required maxLength={80} defaultValue={profile?.name} /></label>
      <div className="row">
        <label>Diet
          <select name="diet" defaultValue={profile?.diet}>{DIETS.map((d) => <option key={d}>{d}</option>)}</select>
        </label>
        <label>City
          <select name="city" defaultValue={profile?.city}>{CITIES.map((c) => <option key={c}>{c}</option>)}</select>
        </label>
      </div>
      <fieldset>
        <legend>Allergies</legend>
        {ALLERGENS.map((a) => (
          <label key={a} className="check">
            <input type="checkbox" name="allergens" value={a} defaultChecked={profile?.allergens.includes(a)} />
            {a.replace("_", " ")}
          </label>
        ))}
      </fieldset>
      <label>Delivery address (optional)
        <input name="address" autoComplete="street-address" maxLength={300} defaultValue={profile?.address} />
      </label>
      <label>Budget per order in ₹ (optional)
        <input name="budget" type="number" inputMode="numeric" min={1} defaultValue={profile?.budget ?? ""} />
      </label>
    </>
  );
}

export function AuthForm({ onDone }: { onDone: () => Promise<void> }) {
  const [isNew, setIsNew] = useState(false);
  const { error, busy, submit } = useSubmit(async (form) => {
    const login = { email: String(form.get("email")), password: String(form.get("password")) };
    const { token } = isNew
      ? await api<{ token: string }>("POST", "/api/auth/signup", { ...readProfile(form), ...login })
      : await api<{ token: string }>("POST", "/api/auth/login", login);
    setToken(token);
    await onDone();
  });

  return (
    <div className="auth">
      <h1>🧞 Twiggy Genie</h1>
      <p>Tell Genie what you feel like eating. It finds food that is safe for you, and orders only after you say yes.</p>
      {/* The key makes a new form when switching, so old values and errors don't stay behind. */}
      <form className="card" onSubmit={submit} key={String(isNew)}>
        <h2>{isNew ? "Create an account" : "Log in"}</h2>
        <label>Email<input name="email" type="email" autoComplete="username" required /></label>
        <label>Password{isNew && " (at least 8 characters)"}
          <input name="password" type="password" required minLength={isNew ? 8 : undefined} maxLength={128}
            autoComplete={isNew ? "new-password" : "current-password"} />
        </label>
        {isNew && <ProfileFields />}
        {error && <p className="error" role="alert">{error}</p>}
        <button disabled={busy}>{busy ? "Please wait…" : isNew ? "Sign up" : "Log in"}</button>
        <button type="button" className="link" onClick={() => setIsNew(!isNew)}>
          {isNew ? "I already have an account" : "New here? Create an account"}
        </button>
      </form>
    </div>
  );
}

export function ProfileForm({ profile, onSaved }: { profile: Profile; onSaved: (profile: Profile) => void }) {
  const { error, busy, submit } = useSubmit(async (form) => {
    const changes = readProfile(form);
    // Moving city without a new address: leave it out, and the server sets one in the new city.
    if (changes.city !== profile.city && changes.address === profile.address) delete changes.address;
    onSaved(await api<Profile>("PATCH", "/api/me", changes));
  });
  return (
    <form className="card" onSubmit={submit}>
      <h2>Profile</h2>
      <ProfileFields profile={profile} />
      {error && <p className="error" role="alert">{error}</p>}
      <button disabled={busy}>{busy ? "Saving…" : "Save"}</button>
    </form>
  );
}
