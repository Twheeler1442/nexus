import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { Encoder, Brain } from "../brain.js";
const here = dirname(fileURLToPath(import.meta.url));
const read = (f) => JSON.parse(readFileSync(join(here, "..", "data", f), "utf8"));
export const data = { items: read("items.json"), stages: read("stages.json") };
export const enc = new Encoder(read("words.json"));
export const newBrain = (seed = 1, name = "Pip", opts = {}) => { const b = new Brain(enc, data, { seed, ...opts }); b.hatch(name, 1767225600); return b; };
