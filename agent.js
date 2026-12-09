// Client for SnapCast USB Manager's remote-support agent on THIS computer (http://127.0.0.1:<port>).
// The agent answers only while "Allow remote support" is switched on in SnapCast, and only after this
// page pairs with the one-time 6-digit code SnapCast shows. Nothing is controlled until the person at
// the computer approves it in SnapCast.

export const DEFAULT_PORT = 47821;
const STORAGE_KEY = "snapcast.agent";

export class AgentError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function call(port, method, path, token, body) {
  let response;
  try {
    response = await fetch(`http://127.0.0.1:${port}${path}`, {
      method,
      headers: {
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      cache: "no-store",
    });
  } catch {
    throw new AgentError("SnapCast lagama helin kombiyuutarkan. Fur SnapCast USB Manager → Remote Support, shid "
      + "\"Allow remote support\", haddii browser-ku ku weydiiyana u oggolow website-kan inuu gaaro kombiyuutarkaaga.", 0);
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new AgentError(data.error || `SnapCast wuu diiday codsiga (${response.status}).`, response.status);
  return data;
}

export class Agent {
  constructor(port, token) { this.port = port; this.token = token; }

  static async pair(code, port = DEFAULT_PORT) {
    const digits = String(code).replace(/\D/g, "");
    if (digits.length !== 6) throw new AgentError("Geli code-ka 6-da lambar ah ee SnapCast ku tusay.", 400);
    const data = await call(port, "POST", "/pair", undefined, { code: digits });
    const agent = new Agent(port, String(data.token));
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ port, token: agent.token }));
    return agent;
  }

  /** Reconnect after a reload in the same tab, if SnapCast still accepts the pairing. */
  static async restore() {
    try {
      const saved = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || "null");
      if (!saved?.token) return null;
      const agent = new Agent(Number(saved.port) || DEFAULT_PORT, String(saved.token));
      await agent.status();
      return agent;
    } catch {
      sessionStorage.removeItem(STORAGE_KEY);
      return null;
    }
  }

  forget() { sessionStorage.removeItem(STORAGE_KEY); }
  status() { return call(this.port, "GET", "/status", this.token); }
  events(after) { return call(this.port, "GET", `/events?after=${after}`, this.token); }
  requestSession(guest) { return call(this.port, "POST", "/session/request", this.token, { guest }); }
  endSession() { return call(this.port, "POST", "/session/end", this.token, {}); }
  input(events) { return call(this.port, "POST", "/input", this.token, { events }); }
  service(id, action, params = {}) { return call(this.port, "POST", "/service", this.token, { id, action, params }); }
}

// Physical keys (KeyboardEvent.code) that SnapCast accepts.
const NAMED_KEYS = new Set([
  "Enter", "NumpadEnter", "Escape", "Backspace", "Tab", "Space", "Minus", "Equal", "BracketLeft", "BracketRight",
  "Backslash", "Semicolon", "Quote", "Backquote", "Comma", "Period", "Slash", "IntlBackslash", "CapsLock",
  "ShiftLeft", "ShiftRight", "ControlLeft", "ControlRight", "AltLeft", "AltRight", "MetaLeft", "MetaRight",
  "ContextMenu", "Insert", "Delete", "Home", "End", "PageUp", "PageDown", "ArrowUp", "ArrowDown", "ArrowLeft",
  "ArrowRight", "NumLock", "NumpadAdd", "NumpadSubtract", "NumpadMultiply", "NumpadDivide", "NumpadDecimal",
  "PrintScreen", "ScrollLock", "Pause",
]);

export const isSupportedKey = (code) =>
  NAMED_KEYS.has(code) || /^(Key[A-Z]|Digit\d|Numpad\d|F([1-9]|1[0-2]))$/.test(code);
