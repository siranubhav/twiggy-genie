/** Everything the page needs from the backend. */

export type Item = { dish_id: string; name: string; quantity: number; unit_price: number; line_total: number };
export type Cart = {
  restaurant_name: string | null; items: Item[]; total: number; eta_minutes: number | null; problems: string[];
};
export type Preview = {
  confirmation_id: string; restaurant_name: string; items: Item[]; total: number; eta_minutes: number;
  address: string; needs_extra_confirmation: boolean; extra_confirmation_reason: string | null;
};
export type Order = {
  order_id: string; status: string; can_cancel: boolean; restaurant_name: string; items: Item[];
  total: number; eta_minutes: number; address: string;
};
export type Profile = {
  name: string; email: string | null; diet: string; allergens: string[]; city: string; address: string;
  budget: number | null;
};
export type ChatEvent =
  | { type: "text"; text: string }
  | { type: "tool_call"; id: string; name: string; args: Record<string, unknown> }
  | { type: "tool_result"; id: string; name: string; ok: boolean; result: unknown; error: string | null }
  | { type: "error"; message: string }
  | { type: "done" };

const KEY = "twiggy_token";
export const getToken = () => localStorage.getItem(KEY);
export const setToken = (token: string | null) =>
  token ? localStorage.setItem(KEY, token) : localStorage.removeItem(KEY);

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function send(method: string, path: string, body?: unknown): Promise<Response> {
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!response.ok) throw new ApiError(response.status, await readError(response));
  return response;
}

async function readError(response: Response): Promise<string> {
  const data = await response.json().catch(() => null);
  if (data?.message) return data.message;
  if (Array.isArray(data?.detail)) {
    // FastAPI's own validation errors name the field and the problem.
    return data.detail.map((d: { loc: string[]; msg: string }) => `${d.loc.at(-1)}: ${d.msg}`).join(". ");
  }
  return "Something went wrong. Please try again.";
}

export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await send(method, path, body);
  return response.status === 204 ? (undefined as T) : response.json();
}

/** Send one message and handle Genie's reply piece by piece, as it arrives. */
export async function streamChat(message: string, onEvent: (event: ChatEvent) => void) {
  const response = await send("POST", "/api/chat", { message });
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop()!; // the last part may be incomplete
    for (const part of parts) if (part.startsWith("data: ")) onEvent(JSON.parse(part.slice(6)));
  }
}
