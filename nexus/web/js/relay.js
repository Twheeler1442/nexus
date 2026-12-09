// The relay dock: requests waiting on one of your own chat sessions. Copy the prepared message, paste it into your
// signed-in chat, paste the reply back. Nothing here types into or reads from the chat sites by itself.
import { EDITION } from "./runtime.js";
import { $, guard, h, mount, toast } from "./ui.js";

export class RelayDock {
  constructor(ctx) {
    this.ctx = ctx;
    this.items = new Map();
    this.root = h("div", { class: "relay-dock", hidden: "" });
    $("#stage").append(this.root);
    this.load();
  }

  async load() {
    try { for (const r of await this.ctx.api.get("/api/relays")) this.items.set(r.relay_id, r); } catch { /* none waiting */ }
    this.draw();
  }

  async onMessage(m) {
    if (m.kind === "relay") {
      try { const all = await this.ctx.api.get("/api/relays"); for (const r of all) this.items.set(r.relay_id, r); } catch { this.items.set(m.relay_id, m); }
      this.draw();
      toast(`${m.label} is waiting for you: copy the message, paste it into your chat, then paste the reply back.`);
    } else if (m.kind === "relay_done") { this.items.delete(m.relay_id); this.draw(); }
  }

  open(r) {
    if (EDITION === "local") return this.ctx.api.post("/api/sessions/open", { provider_ids: [r.provider_id], dedicated: !!(this.ctx.S.settings || {})["relay.dedicated_windows"] }).catch(() => window.open(r.url, "_blank", "noopener"));
    return null;
  }

  card(r) {
    const reply = h("textarea", { class: "in", rows: 4, placeholder: `Paste ${r.label}'s reply here` });
    const send = async (text) => {
      if (!text || !text.trim()) { toast("Paste the reply first", true); return; }
      const ok = await guard(() => this.ctx.api.post(`/api/relays/${r.relay_id}/answer`, { text }), "Reply received");
      if (ok) { this.items.delete(r.relay_id); this.draw(); }
    };
    const copy = h("a", { class: "btn primary", href: r.url, target: "_blank", rel: "noopener",
      onclick: (e) => {
        navigator.clipboard.writeText(r.prompt).then(() => toast("Message copied: paste it into the chat"), () => toast("Copy the message from 'Show message' below", true));
        if (EDITION === "local") { e.preventDefault(); this.open(r); }
      } }, `1. Copy and open ${r.label.replace(" (your chat)", "")}`);
    const clip = EDITION === "claude" ? null : h("button", { class: "btn", onclick: async () => {
      try { await send(await navigator.clipboard.readText()); } catch { toast("This browser would not read the clipboard: paste into the box instead", true); }
    } }, "2. Paste reply from clipboard");
    return h("div", { class: "relay" },
      h("div", { class: "relay-head" }, h("b", {}, r.label), h("span", { class: "note" }, `${r.chars.toLocaleString()} characters prepared, your privacy rules applied`)),
      h("div", { class: "row" }, copy, clip),
      reply,
      h("div", { class: "row" }, h("button", { class: "btn", onclick: () => send(reply.value) }, clip ? "Send pasted reply" : "2. Send pasted reply"),
        h("button", { class: "btn ghost", onclick: async () => { await guard(() => this.ctx.api.post(`/api/relays/${r.relay_id}/skip`)); this.items.delete(r.relay_id); this.draw(); } }, "Skip")),
      h("details", {}, h("summary", {}, "Show message"), h("pre", { class: "relay-msg" }, r.prompt)));
  }

  draw() {
    const list = [...this.items.values()];
    this.root.hidden = !list.length;
    mount(this.root, h("div", { class: "relay-title" }, `Waiting on your chats (${list.length})`), ...list.map((r) => this.card(r)));
  }
}

// ------------------------------------------------------------------------------- OpenRouter: connect, no key copying
const b64url = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
export async function openRouterStart() {
  const verifier = b64url(crypto.getRandomValues(new Uint8Array(48)));
  const challenge = b64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
  try { sessionStorage.setItem("nexus-or-verifier", verifier); localStorage.setItem("nexus-or-verifier", verifier); } catch { /* fine */ }
  const cb = location.origin + location.pathname;
  return { verifier, url: `https://openrouter.ai/auth?code_challenge=${challenge}&code_challenge_method=S256&callback_url=${encodeURIComponent(cb)}` };
}

export async function openRouterFinish(api, code, verifier) {
  let v = verifier;
  try { v = v || sessionStorage.getItem("nexus-or-verifier") || localStorage.getItem("nexus-or-verifier"); } catch { /* fine */ }
  if (!v) throw new Error("start the connection again from the Model lab");
  const r = await api.post("/api/providers/openrouter/oauth", { code, verifier: v });
  try { sessionStorage.removeItem("nexus-or-verifier"); localStorage.removeItem("nexus-or-verifier"); } catch { /* fine */ }
  return r;
}
