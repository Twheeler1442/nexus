// The three ways to run NEXUS, and the pieces of interface that differ between them: the key vault (browser
// editions), moving data between copies, installing, and the first-run welcome.
import { desktopInstall, EDITION, IN_BROWSER, info as rt } from "./runtime.js";
import { $, fmt, guard, h, input, mount, sheet, toast } from "./ui.js";

export const SITE = "https://twheeler1442.github.io/nexus/";
export const REPO = "https://github.com/Twheeler1442/nexus";
export const LABEL = { local: "On this computer", web: "In this browser", claude: "Inside claude.ai" };
const SHORT = { local: "Local", web: "Browser", claude: "claude.ai" };

export const INSTALL = {
  mac: `curl -fsSL ${REPO}/raw/main/install.sh | sh`,
  win: `irm ${REPO}/raw/main/install.ps1 | iex`,
  pip: `pipx install "git+${REPO}" && nexus app`,
};

export function badge() {
  const where = EDITION === "local" ? "The NEXUS server on this computer runs the backend; data is in your NEXUS folder."
    : EDITION === "web" ? "The whole backend runs in this tab (CPython on WebAssembly); data stays in this browser's storage."
      : "The backend runs in this tab inside claude.ai; answers come from Claude through this page.";
  return h("div", { class: `meter edition ed-${EDITION}`, title: where }, h("span", { class: "meter-label" }, "Runs"), h("span", { class: "meter-val" }, SHORT[EDITION]));
}

function copyRow(cmd) {
  const b = h("button", { class: "btn sm", onclick: async () => { try { await navigator.clipboard.writeText(cmd); toast("Copied"); } catch { toast("Select the command and copy it", true); } } }, "Copy");
  return h("div", { class: "cmd" }, h("code", {}, cmd), b);
}

// ------------------------------------------------------------------------------------------------- key vault
export async function vaultCard(api, onChange) {
  if (!IN_BROWSER) return null;
  const v = await api.get("/api/vault");
  const pass = input({ type: "password", placeholder: v.state === "not_set" ? "New passphrase, 8 characters or more" : "Passphrase", autocomplete: v.state === "not_set" ? "new-password" : "current-password", style: { flex: "1" } });
  const act = async (path, msg) => { if (!pass.value) return; const r = await guard(() => api.post(path, { passphrase: pass.value }), msg); pass.value = ""; if (r) onChange(); };
  pass.onkeydown = (e) => { if (e.key === "Enter") (v.state === "not_set" ? act("/api/vault/setup", "Vault created: keys are now kept, encrypted") : act("/api/vault/unlock", "Vault unlocked")); };
  const note = EDITION === "claude"
    ? "This copy runs inside claude.ai, which lets the page reach Claude but no other provider. Use the website or your computer for OpenAI, Gemini, Perplexity and the rest."
    : "Calls go straight from this tab to each provider; nothing passes through a NEXUS server. A provider that does not accept calls from web pages shows as blocked when you test it: use it from your computer, or through OpenRouter.";
  const states = {
    not_set: () => [h("p", {}, `Keys you add now last until you close this tab${v.keys.length ? ` (${v.keys.length} held now)` : ""}. Set a passphrase to keep them in this browser, encrypted with a key derived from it (PBKDF2-SHA256, Fernet). The passphrase is never stored, so it cannot be recovered.`),
      h("div", { class: "row" }, pass, h("button", { class: "btn primary", onclick: () => act("/api/vault/setup", "Vault created: keys are now kept, encrypted") }, "Set passphrase"))],
    locked: () => [h("p", {}, `${v.keys.length} saved key${v.keys.length === 1 ? "" : "s"} (${v.keys.join(", ")}), locked. Unlock to use them in this tab.`),
      h("div", { class: "row" }, pass, h("button", { class: "btn primary", onclick: () => act("/api/vault/unlock", "Vault unlocked") }, "Unlock"))],
    unlocked: () => [h("p", {}, `Unlocked for this tab. ${v.keys.length} key${v.keys.length === 1 ? "" : "s"} saved, encrypted with your passphrase (${fmt.n(v.iterations)} PBKDF2 rounds).`),
      h("div", { class: "row" }, h("button", { class: "btn", onclick: async () => { await guard(() => api.post("/api/vault/lock"), "Vault locked"); onChange(); } }, "Lock now"))],
  };
  const body = states[v.state] ? states[v.state]() : [];
  return h("div", { class: `card vault vault-${v.state}` }, h("h3", {}, "Key vault in this browser"), ...body, h("p", { class: "note" }, note));
}

// ------------------------------------------------------------------------------------- moving between copies
export function transferCard(api, rerender) {
  const file = h("input", { type: "file", accept: ".db,.enc", class: "in" });
  file.onchange = async () => {
    const f = file.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("file", f);
    const r = await guard(() => api.upload("/api/backups/upload", fd));
    if (r) { toast(`Imported and tested: ${fmt.n(r.counts.profile_attributes)} characteristics, ${fmt.n(r.counts.messages)} messages. Restore it from the list.`); rerender(); }
  };
  return h("div", { class: "card" }, h("h3", {}, "Move NEXUS to another copy"),
    h("p", {}, "Every copy runs the same code and the same database, so a plain backup moves your profile, memory, documents and history between the browser and your computer. Make a backup with Encrypt off, download it, then bring it in on the other side and restore it. Keys never travel: add them again there."),
    h("label", { class: "f" }, "Bring in a backup", file));
}

// ----------------------------------------------------------------------------------------- run it anywhere
export async function editionCard() {
  const rows = [];
  if (IN_BROWSER) {
    const s = rt.summary || {};
    let est = null;
    try { est = navigator.storage && navigator.storage.estimate ? await navigator.storage.estimate() : null; } catch { est = null; }
    rows.push(["Backend", `CPython ${s.python || "3.14"} on WebAssembly, in a Web Worker (Pyodide), started in ${fmt.ms(s.ms)}`],
      ["Your data", rt.persistent ? `IndexedDB in this browser${rt.saved ? `, saved ${fmt.ago(new Date(rt.saved).toISOString())}` : ""}` : "This session only (this view has no storage)"],
      ["Storage used", est ? `${fmt.bytes(est.usage || 0)} of ${fmt.bytes(est.quota || 0)} available to this site` : "n/a"]);
  } else rows.push(["Backend", "Python server on this computer (FastAPI, SQLite)"], ["Your data", "Your NEXUS folder (default ~/.nexus)"]);
  const card = h("div", { class: "card wide" }, h("h3", {}, `Where this copy runs: ${LABEL[EDITION].toLowerCase()}`),
    h("dl", { class: "kv" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    h("h3", { style: { marginTop: "14px" } }, "Run it the other ways"),
    h("div", { class: "editions" },
      h("div", {}, h("b", {}, "In any browser"), h("p", {}, "Nothing to install. The backend runs in the tab and your data stays in that browser. Use your own keys for providers that accept calls from web pages."),
        h("a", { href: SITE, target: "_blank", rel: "noopener" }, SITE.replace("https://", ""))),
      h("div", {}, h("b", {}, "On your computer"), h("p", {}, "Every provider, local Ollama models, page fetching for research, the OS keychain, and a desktop window. macOS or Linux:"),
        copyRow(INSTALL.mac), h("p", {}, "Windows (PowerShell):"), copyRow(INSTALL.win), h("p", {}, "Or with pipx:"), copyRow(INSTALL.pip)),
      h("div", {}, h("b", {}, "Inside claude.ai"), h("p", {}, "The artifact edition answers with Claude through your Claude plan, with no API key. Install it as a desktop app from the Claude desktop app."))));
  const d = await desktopInstall();
  if (d && d.state === "available") card.append(h("button", { class: "btn primary", onclick: () => d.request() }, "Install as a desktop app"));
  return card;
}

// --------------------------------------------------------------------------------------------- first visit
export function welcome(onFixture, onKeys) {
  let seen = false;
  try { seen = localStorage.getItem("nexus-welcomed") === "1"; localStorage.setItem("nexus-welcomed", "1"); } catch { /* storage may be off */ }
  if (seen || !IN_BROWSER) return;
  const claude = EDITION === "claude";
  sheet(h("div", { class: "welcome" },
    h("h2", {}, claude ? "NEXUS, running inside claude.ai" : "NEXUS, running in your browser"),
    h("p", {}, "The whole backend you just watched boot (database, profile, memory, routing, budgets, the privacy rules) is Python running in this tab. Nothing you do here goes to a NEXUS server, because there is none."),
    h("ul", {},
      h("li", {}, rt.persistent ? "Your profile, memory and conversations are saved in this browser's storage." : "This view has no storage, so this session is all you get."),
      h("li", {}, claude ? "Answers come from Claude through this page, on your Claude plan." : "Answers come from the providers you add with your own keys, called straight from this tab."),
      h("li", {}, "Want everything, including local models and research page fetching? Settings, System shows how to run it on your computer.")),
    h("div", { class: "row" },
      claude ? h("button", { class: "btn primary", onclick: () => { $("#sheet").hidden = true; } }, "Start") : h("button", { class: "btn primary", onclick: () => { $("#sheet").hidden = true; onKeys(); } }, "Add a model key"),
      h("button", { class: "btn", onclick: () => { $("#sheet").hidden = true; onFixture(); } }, "Try it with the test fixture"))));
}
export { mount };
