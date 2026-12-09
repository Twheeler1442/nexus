"""Export simulated people's conversations for the browser brain's learning check (mnemo/web/test/learn.mjs).

python scripts/export_sim.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mnemo.sim import PROBES, Persona, conversation  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
out = []
for seed in range(2000, 2006):  # the same held-out personas the Python evaluation reports on
    p = Persona(seed)
    msgs = [[round(ts, 1), text, meta] for ts, text, meta in conversation(p, days=60)]
    out.append(
        {
            "seed": seed,
            "messages": msgs,
            "held_out": {i: p.truth(i, False) for i in p.held_out},
            "flips": p.flips,
            "facts": {"dog": p.dog.lower(), "sister": p.sister.lower(), "lives in": p.home.lower()},
            "probes": list(PROBES),
        }
    )
path = ROOT / "mnemo" / "web" / "test" / "sim.json"
path.write_text(json.dumps(out))
print(len(out), "personas,", sum(len(o["messages"]) for o in out), "messages,", round(path.stat().st_size / 1e3), "KB")
