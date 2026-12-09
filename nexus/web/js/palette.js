// The visual vocabulary: what each colour means, which module each event touches, and which brain region it lights.
// Defaults come straight from section 05 of the specification.
export const COLORS = {
  general: "#48e0ff", language: "#4f8dff", planning: "#a27bff", memory: "#45e39a", analysis: "#f2c14e",
  search: "#ff8f3d", synthesis: "#f4f8ff", voice: "#ff6fb5", approval: "#ffb02e", error: "#ff4d5e",
};
export const CATEGORY_LABEL = {
  general: "General processing", language: "Language (model exchange)", planning: "Planning and routing", memory: "Memory and profile",
  analysis: "Analysis and data", search: "Search and web API", synthesis: "Synthesis and delivery", voice: "Voice", approval: "Approvals and budget", error: "Errors",
};

export const MODULE_LABEL = {
  ui: "You", orchestrator: "Orchestrator", router: "Router", profile: "Profile", memory: "Memory", vector: "Search index", database: "Database",
  documents: "Documents", research: "Research", speech: "Speech", compute: "Compute", approvals: "Approvals", budget: "Budget",
};
export const INTERNAL = ["orchestrator", "router", "profile", "memory", "vector", "database", "documents", "research", "speech", "compute", "approvals", "budget", "ui"];

export function moduleLabel(id, providers) {
  if (id && id.startsWith("provider:")) {
    const p = (providers || []).find((x) => x.provider_id === id.slice(9));
    return p ? p.label : id.slice(9);
  }
  return MODULE_LABEL[id] || id;
}

const PURPOSE_CAT = {
  "research.search": "search", "research.synthesis": "synthesis", synthesis: "synthesis", "council.synthesis": "synthesis", "council.critique": "analysis",
  plan: "planning", "agent.step": "language", compare: "language", nl2sql: "analysis",
};

export function category(ev) {
  const t = ev.type || "";
  if (ev.status === "error" || t.endsWith(".error") || t === "task.failed") return "error";
  if (t === "model.retry" || t === "model.fallback" || t.startsWith("approval") || t.startsWith("budget") || t === "context.withheld" || t === "task.blocked") return "approval";
  if (t.startsWith("model.")) return PURPOSE_CAT[(ev.meta || {}).purpose] || "language";
  if (t.startsWith("route") || t.startsWith("plan") || t.startsWith("agent") || t === "council.convened" || t === "task.created" || t === "task.started") return "planning";
  if (t.startsWith("memory") || t.startsWith("profile") || t === "context.search" || t === "documents.retrieve" || t === "db.write") return "memory";
  if (t.startsWith("research")) return "search";
  if (t.startsWith("db.") || t.startsWith("documents.")) return "analysis";
  if (t.startsWith("speech")) return "voice";
  if (t === "task.completed") return "synthesis";
  return "general";
}

// brain regions (indices match the mesh) and what lights them
export const REGIONS = ["prefrontal", "motor", "parietal", "temporal", "occipital", "cerebellum", "brainstem", "corpus_callosum", "thalamus", "hippocampus", "amygdala"];
export const REGION_LABEL = {
  prefrontal: "Prefrontal: planning, routing", motor: "Motor: tools, speech animation", parietal: "Parietal: data and analysis", temporal: "Temporal: language, documents, speech",
  occipital: "Occipital: images", cerebellum: "Cerebellum: workflow coordination", brainstem: "Brainstem: system monitoring", corpus_callosum: "Corpus callosum: module exchange",
  thalamus: "Thalamus: routing relay", hippocampus: "Hippocampus: memory", amygdala: "Amygdala: context classification",
};
// The Regions tab: each region's colour (the category of work that lights it) and the NEXUS work mapped to it.
// This is a labelled metaphor for which module is busy, not a claim about how models compute.
export const REGION_INFO = {
  prefrontal: { name: "Prefrontal cortex", color: COLORS.planning, tasks: ["Choosing a route and a model", "Planning and agent plans", "Council convening and synthesis", "Budget and approval decisions"] },
  motor: { name: "Motor cortex", color: COLORS.voice, tasks: ["Speech and lip movement", "Tool steps"] },
  parietal: { name: "Parietal lobe", color: COLORS.analysis, tasks: ["Database queries and SQL", "Research sources and data analysis"] },
  temporal: { name: "Temporal lobe", color: COLORS.language, tasks: ["Model requests and answers", "Documents being read", "Speech in and out"] },
  occipital: { name: "Occipital lobe", color: COLORS.general, tasks: ["Images (when a vision model is used)"] },
  cerebellum: { name: "Cerebellum", color: COLORS.general, tasks: ["Task lifecycle: created, started, finished", "Workflow coordination"] },
  brainstem: { name: "Brainstem", color: COLORS.general, tasks: ["System health and task state"] },
  corpus_callosum: { name: "Corpus callosum", color: COLORS.language, tasks: ["Exchange between NEXUS and a model"] },
  thalamus: { name: "Thalamus", color: COLORS.planning, tasks: ["Routing relay: sending work to the right module"] },
  hippocampus: { name: "Hippocampus", color: COLORS.memory, tasks: ["Memory and profile retrieval", "Context search", "Document recall"] },
  amygdala: { name: "Amygdala", color: COLORS.approval, tasks: ["Classifying context as sensitive or local-only", "Withholding items by your rules"] },
};

export function regionsFor(ev) {
  const t = ev.type || "";
  const out = [];
  const add = (...r) => out.push(...r);
  if (t.startsWith("route") || t.startsWith("plan") || t === "council.convened" || t.startsWith("approval") || t.startsWith("budget") || t.startsWith("agent")) add("prefrontal", "thalamus");
  if (t.startsWith("model.")) add("temporal", "corpus_callosum");
  if ((ev.meta || {}).purpose && String(ev.meta.purpose).includes("synthesis")) add("prefrontal");
  if (t === "context.search" || t.startsWith("memory")) add("hippocampus");
  if (t.startsWith("profile") || t === "context.withheld") add("amygdala", "hippocampus");
  if (t.startsWith("documents")) add("temporal", "hippocampus");
  if (t.startsWith("db.")) add("parietal");
  if (t.startsWith("research")) add("parietal", "temporal");
  if (t.startsWith("speech")) add("motor", "temporal");
  if (t.startsWith("task.")) add("cerebellum", "brainstem");
  return out;
}

export function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16 & 255) / 255, (n >> 8 & 255) / 255, (n & 255) / 255];
}
