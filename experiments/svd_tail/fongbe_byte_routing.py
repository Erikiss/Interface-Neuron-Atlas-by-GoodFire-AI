"""Nachauswertung zu Phase 2 (Fongbe-Spur): An welchen Token von Fließtext wird L33/E228 geroutet?

Liest nur die Rohdaten von Phase 2 (Token-Ids und Routing-Gewichte je Token) und den Tokenizer; rechnet kein Modell.
ɖ, ɛ und ɔ sind je zwei Byte-Token: das Führungsbyte C9 und ein Folgebyte. Die Frage ist, ob der Recoding-Experte
gerade dort arbeitet, wo das nächste Token ein Folgebyte sein muss.
"""
import collections
import json
import os
import sys

import numpy as np
from transformers import AutoTokenizer

import common as C

cfg, digest = C.load_config(sys.argv[1] if len(sys.argv) > 1 else None)
phase2, phase2_path = C.require_phase(2, digest)
rec = C.targets(cfg)[0]
tok = AutoTokenizer.from_pretrained(C.Checkpoint(cfg["model_id"], cfg["revision"]).dir)
raw = np.load(os.path.join(C.RESULTS, phase2["raw_tokens"]["file"]))
seq, tid = raw["sequence"], raw["token_id"]
routed = raw[f"routing_weight_{rec['name']}"] > 0
group = np.array([f"{it['suite']}/{it['group']}" for it in phase2["items"]])[seq]
pieces = {}

# Byte-Level-BPE: jedes Zeichen eines Token-Strings steht für ein Byte (druckbare Bytes für sich selbst, die übrigen ab U+0100)
printable = [b for b in range(256) if 33 <= b <= 126 or 161 <= b <= 172 or 174 <= b <= 255]
BYTE = {chr(b): b for b in printable}
BYTE.update({chr(256 + n): b for n, b in enumerate(b for b in range(256) if b not in printable)})


def token_bytes(t):
    if t not in pieces:
        pieces[t] = tok.convert_ids_to_tokens(t)
    return bytes(BYTE[c] for c in pieces[t])


def kind(t):
    """ascii: nur ASCII-Bytes; lead: endet mit einem UTF-8-Führungsbyte, dem ein Folgebyte fehlt; sonst other_non_ascii."""
    data = token_bytes(t)
    if all(b < 128 for b in data):
        return "ascii"
    need = 0
    for b in data:
        need = need - 1 if need else 3 if b >= 0xF0 else 2 if b >= 0xE0 else 1 if b >= 0xC0 else 0
    return "lead" if need else "other_non_ascii"


probe = "ɖɛɔ gbɛtɔ é ⠓"
if b"".join(token_bytes(t) for t in tok.encode(probe, add_special_tokens=False)) != probe.encode("utf-8"):
    raise RuntimeError("Zuordnung von Token-Zeichen zu Bytes passt nicht zum Tokenizer")

kinds = {int(t): kind(int(t)) for t in np.unique(tid)}
out = {}
for name in ("natural_text/prose", "natural_text/code", "fongbe_natural_text/prose", "fongbe_subtoken_probes/d_tail",
             "fongbe_subtoken_probes/acute_precomposed", "fongbe_subtoken_probes/acute_combining"):
    m = group == name
    ks = np.array([kinds[int(t)] for t in tid[m]])
    r = routed[m]
    entry = {"tokens": int(m.sum()), "routed_share": float(r.mean()), "by_token_kind": {}}
    for k in ("ascii", "lead", "other_non_ascii"):
        if (ks == k).any():
            entry["by_token_kind"][k] = {"tokens": int((ks == k).sum()), "share_of_tokens": float((ks == k).mean()),
                                         "routed": int(r[ks == k].sum()), "routed_share": float(r[ks == k].mean())}
    top = collections.Counter(int(t) for t, x in zip(tid[m], r) if x)
    seen = collections.Counter(int(t) for t in tid[m])
    entry["most_routed_tokens"] = [{"token": pieces[t], "bytes": token_bytes(t).hex(), "routed": n, "occurrences": seen[t]}
                                   for t, n in top.most_common(8)]
    out[name] = entry
    print(f"{name:45s} geroutet {entry['routed_share']:.3f} | " + " | ".join(
        f"{k}: {v['routed']}/{v['tokens']} = {v['routed_share']:.3f}" for k, v in entry["by_token_kind"].items()))

path = os.path.join(C.RESULTS, os.path.basename(phase2_path).replace(".json", "_fongbe_byte_routing.json"))
with open(path, "w", encoding="utf-8") as f:
    json.dump({"precondition": os.path.basename(phase2_path), "config_hash": digest, "expert": rec["name"],
               "token_kinds": {"ascii": "nur ASCII-Bytes", "lead": "endet mit einem UTF-8-Führungsbyte ohne sein Folgebyte",
                               "other_non_ascii": "enthält Nicht-ASCII-Bytes und ist vollständig oder ein Folgebyte"},
               "groups": out}, f, ensure_ascii=False, indent=1)
print("geschrieben:", path)
