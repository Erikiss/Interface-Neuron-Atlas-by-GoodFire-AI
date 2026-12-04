"""Phase 3: kausale Eingriffe an L33/E228 - Tail-Ablation, Routing-Sweep mit Störung, lokale Quantisierung -
und als Kontrolle Eingriffe an L30/E81 und L30/E142.

Ablauf je Eingriffsschicht: alle Texte bis zu dieser Schicht rechnen, dort Eingang und Routing des MoE-Blocks
festhalten, für jede Bedingung den Beitrag der betroffenen Experten ersetzen und jede Variante durch die übrigen
Schichten rechnen. Der Block summiert die gewichteten Ausgaben der gewählten Experten; ein geänderter Experte e
verschiebt den Ausgang der Schicht also um Gewicht_e * (E'_e(x) - E_e(x)). Das Skript prüft an einem Stapel, dass
dies dem Ersetzen der Gewichte im Modul entspricht. Gemessen wird mit vorgegebener Soll-Ausgabe (teacher forcing).
"""
import collections
import math
import os
import random
import sys
import time

import numpy as np
import torch

import common as C
import prompts as P

torch.set_num_threads(os.cpu_count())
cfg, digest = C.load_config(sys.argv[1] if len(sys.argv) > 1 else None)
phase2, phase2_path = C.require_phase(2, digest)
tgts = C.targets(cfg)
rec = tgts[0]
t_start = time.time()

ckpt = C.Checkpoint(cfg["model_id"], cfg["revision"])
R = C.Runner(ckpt, cfg)
tok = R.tok
H, I, E, K = R.tc.hidden_size, R.tc.moe_intermediate_size, R.tc.num_experts, R.tc.num_experts_per_tok
all_items, _ = P.build(tok, cfg)
task_items = [it for it in all_items if it["target_ids"]]
kl_items = [it for it in all_items if it["suite"] == "neg_kl_and_b2_triggers"]
MAX_TOKENS = 4096                                           # Token je Stapel; eine DeltaNet-Schicht braucht dafür kurzzeitig rund 2 GB
CHUNK = 4 if R.device.type == "cpu" else 16                 # Bedingungen je Durchgang durch die Schichten nach dem Eingriff
EVAL_ROWS = 256                                             # Auswertungsstellen je Aufruf der Ausgabematrix (1 MB Logits je Stelle)
LOOKUP_SITES = ("at_A0_predicts_dot_byte", "at_dot_byte")   # Stellen der Braille-Zelle, an denen die Zentroide gebildet werden
H3_FLIP = 0.5                                               # H3: mehr als dieser Anteil der Vektoren wechselt den nächsten Zentroid


def as_model(w):
    """Ein ersetztes Gewicht in der Präzision des Modells (gerundet auf bf16), im Rechentyp."""
    return w.float().to(R.weight_dtype).to(R.device, R.dtype)


def apply_part(kind, payload, x_rows, y, act):
    """Ausgabe eines geänderten Experten: mit ersetzten Gewichten aus dem Eingang x_rows oder als Funktion der
    ursprünglichen Ausgabe y."""
    if kind == "weights":
        with torch.inference_mode():
            return C.expert_out(payload, x_rows.to(R.device, R.dtype), act).float().cpu()
    return payload(y)


def group_of(it):
    """Auswertungsgruppen: Braille und Hex gemeinsam als Anker, Base64 getrennt nach Dekodieren und Kopieren."""
    pre = "fongbe_" if it["suite"].startswith("fongbe_") else ""
    if it["group"] in ("braille", "hex"):
        return [pre + "braille_and_hex_anchor", pre + it["group"]]
    return [pre + it["group"]]


# ----------------------------------------------------------------------------- Eingriff an einer Schicht
def intervene(site, items, build_conditions, reference):
    """Liefert (Bedingungen, Endzustände an den Auswertungsstellen je Bedingung, Stellen je Eintrag, Kontext).
    reference: wahrscheinlichste Token je Eintrag ohne Eingriff aus einem früheren Lauf; weicht der Lauf davon ab,
    bricht er nach dem ersten Stapel ab."""
    seqs = [it["prompt_ids"] + it["target_ids"] for it in items]
    start = [0] + np.cumsum([len(s) for s in seqs]).tolist()
    N = start[-1]
    groups, tens = C.length_batches(seqs, MAX_TOKENS)
    rows_of = [torch.cat([torch.arange(start[k], start[k + 1]) for k in g]) for g in groups]
    spans = []                                   # Auswertungsstellen: Antwortstellen, sonst das letzte Token
    for k, it in enumerate(items):
        n, m = len(it["prompt_ids"]), len(it["target_ids"])
        spans.append((start[k] + n - 1, start[k] + n + m - 1) if m else (start[k + 1] - 1, start[k + 1]))
    eval_rows = torch.cat([torch.arange(a, b) for a, b in spans])
    cuts = [0] + np.cumsum([b - a for a, b in spans]).tolist()

    hs = [R.embed(t) for t in tens]
    R.run(hs, 0, site)
    x, idx, wts = torch.zeros(N, H), torch.zeros(N, K, dtype=torch.long), torch.zeros(N, K)

    def hooks(i, layer):
        def on_router(mod, args, out):
            idx[rows_of[R.batch]] = out[2].cpu()
            wts[rows_of[R.batch]] = out[1].float().cpu()

        def on_moe_input(mod, args):
            x[rows_of[R.batch]] = args[0].reshape(-1, H).float().cpu()
        return [layer.mlp.gate.register_forward_hook(on_router), layer.mlp.register_forward_pre_hook(on_moe_input)]

    h_in = [h.clone() for h in hs]
    R.run(hs, site, site + 1, hooks)
    layer = R.loaded
    base = torch.zeros(N, H)
    for rows, h in zip(rows_of, hs):
        base[rows] = h.reshape(-1, H).float().cpu()
    del hs
    act = layer.mlp.experts.act_fn

    frozen, routed = {}, {}

    def weights(e):
        """Gewichte des Experten e in dieser Schicht. Das Modul wird später mit anderen Schichten überschrieben,
        deshalb gibt es nur Kopien, die gezogen wurden, solange die Schicht geladen war."""
        if e not in frozen:
            if R.layer != site:
                raise RuntimeError(f"Gewichte von Experte {e} wurden nicht gesichert, solange Schicht {site} geladen war")
            gu = layer.mlp.experts.gate_up_proj[e]
            frozen[e] = (gu[:I].clone(), gu[I:].clone(), layer.mlp.experts.down_proj[e].clone())
        return frozen[e]

    def routed_rows(e):
        if e not in routed:
            hit = idx == e
            rows = hit.any(1).nonzero().squeeze(1)
            w = (wts * hit).sum(1)[rows]
            with torch.inference_mode():
                y = C.expert_out(weights(e), x[rows].to(R.device, R.dtype), act).float().cpu()
            routed[e] = (rows, w, y)
        return routed[e]

    eval_mask = torch.zeros(N, dtype=torch.bool)
    eval_mask[eval_rows] = True
    ctx = {"weights": weights, "x": x, "idx": idx, "wts": wts, "eval_mask": eval_mask, "act": act, "N": N, "start": start, "items": items}
    conds = build_conditions(ctx)
    for c in conds:                              # Ausgaben aller betroffenen Experten sichern, solange die Schicht geladen ist
        for e, _, _ in c["parts"]:
            routed_rows(e)

    def delta(cond):
        d = torch.zeros(N, H)
        for e, kind, payload in cond["parts"]:
            rows, w, y = routed_rows(e)
            d[rows] += w[:, None] * (apply_part(kind, payload, x[rows], y, act) - y)
        return d

    # Gegenprobe: Gewichte im Modul ersetzen und die Schicht rechnen ergibt dasselbe wie die Verschiebung
    probe = next(c for c in conds if c["parts"] and all(p[1] == "weights" for p in c["parts"]) and c.get("selfcheck"))
    hit = torch.zeros(N)
    for e, _, _ in probe["parts"]:
        hit[routed_rows(e)[0]] += 1
    pb = max(range(len(groups)), key=lambda b: float(hit[rows_of[b]].sum()))

    def put(ws):
        for e, w in ws.items():
            layer.mlp.experts.gate_up_proj[e, :I].copy_(w[0]); layer.mlp.experts.gate_up_proj[e, I:].copy_(w[1])
            layer.mlp.experts.down_proj[e].copy_(w[2])

    with torch.inference_mode():
        put({e: w for e, _, w in probe["parts"]})
        R.batch = pb
        patched = R.apply(layer, site, h_in[pb]).reshape(-1, H).float().cpu()
        put({e: weights(e) for e, _, _ in probe["parts"]})
    del h_in
    shift = delta(probe)[rows_of[pb]]
    err, moved = float((patched - base[rows_of[pb]] - shift).abs().max()), float(shift.abs().max())
    print(f"Gegenprobe {probe['name']} an {int(hit[rows_of[pb]].sum())} Stellen: Ersetzen im Modul gegen Verschiebung, "
          f"größte Abweichung {err:.2e} bei größter Verschiebung {moved:.2e}")
    if not (moved > 0 and err < 0.02 * moved):
        raise RuntimeError(f"Eingriff über die Verschiebung weicht vom Ersetzen der Gewichte ab ({err:.2e} bei {moved:.2e})")

    finals, noop = {}, {}
    todo = [{"name": "baseline", "parts": []}] + sorted(conds, key=lambda c: "noop_below" not in c)   # wirkungslose Eingriffe zuerst
    for c0 in range(0, len(todo), CHUNK):
        chunk = todo[c0:c0 + CHUNK]
        variants = [base + delta(c) if c["parts"] else base for c in chunk]
        hs_c, where = [], []
        for b, g in enumerate(groups):           # jede Bedingung in denselben Stapeln wie ohne Eingriff: das Ergebnis eines
            for v in variants:                   # Textes hängt in float32 leicht davon ab, was sonst im Stapel liegt
                hs_c.append(v[rows_of[b]].reshape(len(g), -1, H).to(R.device, R.dtype))
                where.append(b)
        del variants
        R.run(hs_c, site + 1, R.n_layers)
        fin = torch.zeros(len(chunk), N, H)
        for b, g in enumerate(groups):
            block = torch.cat([h for h, wb in zip(hs_c, where) if wb == b]).float().cpu()
            fin[:, rows_of[b]] = block.reshape(len(chunk), -1, H)
        for ci, c in enumerate(chunk):
            finals[c["name"]] = fin[ci][eval_rows].clone()
        del hs_c, fin
        if c0 == 0:
            for k, it in enumerate(items):
                if it["id"] in reference and R.logits(finals["baseline"][cuts[k]:cuts[k + 1]]).argmax(-1).tolist() != reference[it["id"]]:
                    raise RuntimeError(f"nicht reproduzierbare Baseline: {it['id']} weicht an Schicht {site} vom früheren Lauf ab")
            print(f"  Baseline stimmt mit dem früheren Lauf überein ({len(reference)} Einträge)")
        for c in chunk:
            if "noop_below" in c:                # ein wirkungsloser Eingriff darf die Ausgabe nicht verändern
                noop[c["name"]] = max(r["kl"] for r in evaluate(items, [c], finals, cuts, score=False)[c["name"]].values())
                print(f"  wirkungsloser Eingriff {c['name']}: größte KL je Eintrag {noop[c['name']]:.2e}", flush=True)
                if not noop[c["name"]] < c["noop_below"]:
                    raise RuntimeError(f"wirkungsloser Eingriff {c['name']} verändert die Ausgabe: KL {noop[c['name']]:.2e}")
        R.memory.append(dict(C.memory_report(R.device), at=f"Schicht {site}: {c0 + len(chunk)} von {len(todo)} Bedingungen"))
        print(f"  Bedingungen {c0 + len(chunk)}/{len(todo)} fertig, {time.time() - t_start:.0f}s | {R.memory[-1]}", flush=True)
    ctx.update(routed_rows=routed_rows, noop=noop)
    return conds, finals, cuts, ctx


def evaluate(items, conds, finals, cuts, score=True):
    """Kennzahlen je Bedingung und Eintrag; KL ist KL(ohne Eingriff || mit Eingriff) an den Auswertungsstellen.
    Gerechnet wird in Blöcken ganzer Einträge: jeder Aufruf der Ausgabematrix liest 2 GB."""
    names = ["baseline"] + [c["name"] for c in conds]
    out = {n: {} for n in names}
    k0 = 0
    for k1 in range(1, len(items) + 1):
        if k1 < len(items) and cuts[k1 + 1] - cuts[k0] <= EVAL_ROWS:
            continue
        a, b = cuts[k0], cuts[k1]
        base_logits = R.logits(finals["baseline"][a:b])
        base_logp = torch.log_softmax(base_logits, dim=-1)
        base_p, base_top = base_logp.exp(), base_logp.argmax(-1)
        for n in names:
            logits = base_logits if n == "baseline" else R.logits(finals[n][a:b])
            logp = torch.log_softmax(logits, dim=-1)
            kl, changed = (base_p * (base_logp - logp)).sum(-1), (logp.argmax(-1) != base_top).float()
            for k in range(k0, k1):
                it, sl = items[k], slice(cuts[k] - a, cuts[k + 1] - a)
                row = {"kl": float(kl[sl].mean()), "top1_changed": float(changed[sl].mean())}
                if score and it["target_ids"]:
                    row.update(C.score(tok, logits[sl], it["target_ids"], it["meta"]["answer"]))
                out[n][it["id"]] = row
        k0 = k1
    return out


# ----------------------------------------------------------------------------- Bedingungen für L33/E228
def recoding_conditions(ctx):
    e = rec["expert"]
    W = ctx["weights"](e)
    parts = [C.svd_parts(w) for w in W]
    names = ("gate", "up", "down")
    total = [float((p[1] ** 2).sum()) for p in parts]
    conds = []

    def tail(svd, r):
        return as_model(C.truncate(svd, r))

    def retained(r, which=(0, 1, 2)):
        return {names[m]: math.sqrt(float((parts[m][1][:r] ** 2).sum()) / total[m]) if m in which else 1.0 for m in range(3)}

    for r in cfg["ablation_ranks"]:
        conds.append({"name": f"tail_r{r}", "family": "tail_ablation", "rank": r, "retained_norm": retained(r),
                      "selfcheck": r == cfg["ablation_ranks"][3], "parts": [(e, "weights", tuple(tail(p, r) for p in parts))]})
        if r == I:
            conds[-1]["noop_below"] = 1e-3       # voller Rang: nur die Rundung der Rekonstruktion
    for r in cfg["per_matrix_ranks"]:
        for m in range(3):
            w = tuple(tail(parts[j], r) if j == m else W[j] for j in range(3))
            conds.append({"name": f"tail_r{r}_{names[m]}", "family": "tail_ablation_single_matrix", "rank": r, "matrix": names[m],
                          "retained_norm": retained(r, (m,)), "parts": [(e, "weights", w)]})
    for r in cfg["ablation_ranks"][1:]:
        damped = [C.damp_top(p, float((p[1][r:] ** 2).sum())) for p in parts]
        conds.append({"name": f"top_damp_r{r}", "family": "top_only_damping", "rank": r,
                      "retained_norm": {names[m]: math.sqrt(1 - float((parts[m][1][r:] ** 2).sum()) / total[m]) for m in range(3)},
                      "damped_singular_values": {names[m]: damped[m][1] for m in range(3)},
                      "damping_factor": {names[m]: damped[m][2] for m in range(3)},
                      "parts": [(e, "weights", tuple(as_model(d[0]) for d in damped))]})

    # Kontrollen an anderen Experten derselben Schicht
    rng = random.Random(cfg["seed"])
    others = rng.sample([i for i in range(E) if i != e], cfg["random_control_experts"])
    counts = torch.bincount(ctx["idx"][ctx["eval_mask"]].flatten(), minlength=E)
    counts[e] = -1
    matched = int(counts.argmax())
    svd_other = {o: [C.svd_parts(w) for w in ctx["weights"](o)] for o in others + [matched]}
    for r in cfg["control_ranks"]:
        conds.append({"name": f"random{len(others)}_tail_r{r}", "family": "random_expert_tail_ablation", "rank": r, "experts": others,
                      "parts": [(o, "weights", tuple(tail(p, r) for p in svd_other[o])) for o in others]})
        conds.append({"name": f"matched_tail_r{r}", "family": "matched_expert_tail_ablation", "rank": r, "experts": [matched],
                      "routed_share_at_eval": float(counts[matched]) / int(ctx["eval_mask"].sum()),
                      "parts": [(matched, "weights", tuple(tail(p, r) for p in svd_other[matched]))]})

    # Routing-Sweep und Störung des Ausgangs
    for a in cfg["alpha_sweep"]:
        conds.append({"name": f"alpha_{a}", "family": "alpha_sweep", "alpha": a, "parts": [(e, "output", lambda y, a=a: a * y)]})
        if a == 1:
            conds[-1]["noop_below"] = 1e-6       # unveränderter Ausgang
    U_top = parts[2][0][:, :cfg["ortho_top_k"]].float().cpu()
    for seed in range(cfg["ortho_seeds"]):
        g = torch.Generator().manual_seed(cfg["seed"] + seed)
        v = torch.randn(H, generator=g)
        ortho = torch.nn.functional.normalize(v - U_top @ (U_top.T @ v), dim=0)
        para = torch.nn.functional.normalize(U_top @ torch.randn(U_top.shape[1], generator=g), dim=0)
        for eps in cfg["ortho_eps"]:
            conds.append({"name": f"ortho_eps{eps}_s{seed}", "family": "orthogonal_perturbation", "eps": eps, "seed": seed,
                          "parts": [(e, "output", lambda y, n=ortho, eps=eps: y + eps * y.norm(dim=1, keepdim=True) * n)]})
            if seed == 0:
                conds.append({"name": f"para_eps{eps}", "family": "in_subspace_perturbation", "eps": eps,
                              "parts": [(e, "output", lambda y, n=para, eps=eps: y + eps * y.norm(dim=1, keepdim=True) * n)]})

    # lokale Quantisierung der Gewichte und des Ausgangs
    quant = {"wq_fp8_e4m3": lambda w: C.fq_fp8(w, "e4m3"), "wq_fp8_e5m2": lambda w: C.fq_fp8(w, "e5m2"),
             "wq_int8_channel": lambda w: C.fq_int(w, 8, dim=1), "wq_int4_channel": lambda w: C.fq_int(w, 4, dim=1),
             "wq_fp8_e4m3_block128": lambda w: C.fq_fp8(w, "e4m3", block=128)}
    for name, fn in quant.items():
        q = tuple(as_model(fn(w.float().cpu())) for w in W)
        conds.append({"name": name, "family": "weight_quantization",
                      "weight_rel_error": {names[m]: float((q[m].float() - W[m].float()).norm() / W[m].float().norm()) for m in range(3)},
                      "parts": [(e, "weights", q)]})
    orig = C.Checkpoint(cfg["original_model_id"], cfg["original_revision"])
    gu = orig.remote(f"{C.PREFIX}layers.{rec['layer']}.mlp.experts.gate_up_proj", e)
    w_orig = (as_model(gu[:I]), as_model(gu[I:]), as_model(orig.remote(f"{C.PREFIX}layers.{rec['layer']}.mlp.experts.down_proj", e)))
    conds.append({"name": "orig_bf16", "family": "unquantized_original",
                  "weight_rel_error": {names[m]: float((w_orig[m].float() - W[m].float()).norm() / W[m].float().norm()) for m in range(3)},
                  "parts": [(e, "weights", w_orig)]})
    out_quant = {"oq_fp8_e4m3": lambda y: C.fq_fp8(y, "e4m3", dim=1), "oq_fp8_e5m2": lambda y: C.fq_fp8(y, "e5m2", dim=1),
                 "oq_int8": lambda y: C.fq_int(y, 8, dim=1), "oq_int4": lambda y: C.fq_int(y, 4, dim=1)}
    for name, fn in out_quant.items():
        conds.append({"name": name, "family": "output_quantization", "parts": [(e, "output", fn)]})

    # Character-Lookup-Zentroide (H3): Ausgabe von E228 je Braille-Zelle, ohne Eingriff und unter jedem Eingriff an E228
    rows, letters = [], []
    for k, it in enumerate(ctx["items"]):
        if it["group"] == "braille":
            r, l = P.braille_rows(tok, it, ctx["start"][k])
            rows += r
            letters += l
    cos = torch.nn.functional.cosine_similarity
    base, ctx["lookup_base"] = {}, {"scope": "englische und Fon-Wörter gemeinsam", "n_vectors": len(letters), "n_letters": len(set(letters))}
    for site in LOOKUP_SITES:
        at = torch.tensor(rows) + P.BRAILLE_SITES[site]
        y0 = apply_part("weights", W, ctx["x"][at], None, ctx["act"])
        cent0 = C.centroids(y0, letters)[1]
        base[site] = (ctx["x"][at], y0, cent0, C.nearest(y0, cent0))
        ctx["lookup_base"][site] = {"S_lookup": C.silhouette(y0, letters), "loo_centroid_accuracy": C.loo_centroid_accuracy(y0, letters),
                                    "chance": 1 / len(set(letters)), "routed_share": float((ctx["idx"][at] == e).any(1).float().mean())}
    for c in conds:
        if len(c["parts"]) != 1 or c["parts"][0][0] != e:
            continue
        c["lookup"] = {}
        for site, (xs, y0, cent0, near0) in base.items():
            y = apply_part(c["parts"][0][1], c["parts"][0][2], xs, y0, ctx["act"])
            if float(y.norm()) == 0:
                continue
            cc = cos(C.centroids(y, letters)[1], cent0, dim=1)
            c["lookup"][site] = {"S_lookup": C.silhouette(y, letters), "loo_centroid_accuracy": C.loo_centroid_accuracy(y, letters),
                                 "centroid_cosine_to_baseline": float(cc.mean()), "min_centroid_cosine_to_baseline": float(cc.min()),
                                 "assignment_flip_rate": float((C.nearest(y, cent0) != near0).float().mean()),
                                 "output_norm_ratio": float(y.norm() / y0.norm())}
    return conds


def control_conditions(ctx):
    """Kontrolle an den Neg-KL-Experten der Schicht 30: Ausschalten und Tail-Ablation."""
    conds = []
    for t in tgts:
        if t["layer"] != control_layer:
            continue
        parts = [C.svd_parts(w) for w in ctx["weights"](t["expert"])]
        conds.append({"name": f"{t['name']}_alpha_0.0", "family": "alpha_sweep", "alpha": 0.0, "expert": t["name"],
                      "parts": [(t["expert"], "output", lambda y: 0.0 * y)]})
        for r in cfg["per_matrix_ranks"]:
            conds.append({"name": f"{t['name']}_tail_r{r}", "family": "tail_ablation", "rank": r, "expert": t["name"],
                          "selfcheck": True, "parts": [(t["expert"], "weights", tuple(as_model(C.truncate(p, r)) for p in parts))]})
    return conds


# ----------------------------------------------------------------------------- Hauptlauf an L33/E228
R.memory.append(dict(C.memory_report(R.device), at="vor dem Hauptlauf"))
print("Speicher vor dem Hauptlauf:", R.memory[-1])
main_items = task_items + kl_items
reference = {it["id"]: phase2["baseline_items"][it["id"]]["pred_ids"] for it in task_items}
conds, finals, cuts, ctx = intervene(rec["layer"], main_items, recoding_conditions, reference)
results = evaluate(main_items, conds, finals, cuts)
del finals
R.memory.append(dict(C.memory_report(R.device), at="nach dem Hauptlauf"))

noop, recon = ctx["noop"]["alpha_1.0"], ctx["noop"][f"tail_r{I}"]
print(f"Baseline wie in Phase 2; wirkungslose Eingriffe: alpha=1 KL {noop:.1e}, Rekonstruktion mit Rang {I} KL {recon:.1e}")

by_group = collections.defaultdict(list)
for it in task_items:
    for g in group_of(it):
        by_group[g].append(it["id"])
by_group["neg_kl_and_b2_triggers"] = [it["id"] for it in kl_items]


def group_table(res, groups):
    table = {}
    for g, ids in groups.items():
        rows = [res[i] for i in ids]
        entry = {"n": len(rows), "kl_to_baseline": float(np.mean([r["kl"] for r in rows])),
                 "top1_changed": float(np.mean([r["top1_changed"] for r in rows]))}
        if "exact" in rows[0]:
            entry.update(C.summarize(rows))
        table[g] = entry
    return table


baseline = group_table(results["baseline"], by_group)
E_rows, E_w, _ = ctx["routed_rows"](rec["expert"])
routed_mask = torch.zeros(ctx["N"], dtype=torch.bool)
routed_mask[E_rows] = True
weight_all = torch.zeros(ctx["N"])
weight_all[E_rows] = E_w
start_of = {it["id"]: ctx["start"][k] for k, it in enumerate(main_items)}
for g, ids in by_group.items():
    rows = []
    for i in ids:
        it = next(x for x in main_items if x["id"] == i)
        n, m = len(it["prompt_ids"]), len(it["target_ids"])
        rows += list(range(start_of[i] + n - 1, start_of[i] + n + m - 1)) if m else [start_of[i] + n - 1]
    baseline[g]["recoding_expert_routed_share"] = float(routed_mask[rows].float().mean())
    baseline[g]["recoding_expert_mean_routing_weight"] = float(weight_all[rows].mean())

conditions = {}
for c in conds:
    entry = {k: v for k, v in c.items() if k not in ("name", "parts", "selfcheck", "noop_below")}
    entry["groups"] = group_table(results[c["name"]], by_group)
    for g, ids in by_group.items():
        if "exact" in results["baseline"][ids[0]]:
            lost = sum(results["baseline"][i]["exact"] and not results[c["name"]][i]["exact"] for i in ids)
            gained = sum(results[c["name"]][i]["exact"] and not results["baseline"][i]["exact"] for i in ids)
            entry["groups"][g].update(lost=lost, gained=gained, sign_test_p=C.sign_test(lost, gained))
    conditions[c["name"]] = entry
per_item = {n: {i: {k: v for k, v in r.items() if k in ("exact", "cer", "entropy", "kl", "token_accuracy")} for i, r in res.items()}
            for n, res in results.items()}


# ----------------------------------------------------------------------------- H2, H3
def rel_drop(name, group, metric="exact_match"):
    b = baseline[group][metric]
    return (b - conditions[name]["groups"][group][metric]) / b if b > 0 else None


def h2_table(pre):
    """H2 je Rang: Norm bleibt über der Schwelle, Recoding und Dekodieren brechen ein, Kopieren bleibt robuster."""
    table = {"criteria": cfg["h2"], "ranks": {}}
    for r in cfg["ablation_ranks"]:
        name = f"tail_r{r}"
        drops = {g: rel_drop(name, pre + g) for g in ("braille_and_hex_anchor", "base64_decode", "base64_copy")}
        norm = min(conditions[name]["retained_norm"].values())
        usable = all(v is not None for v in drops.values())
        least = min(drops["braille_and_hex_anchor"], drops["base64_decode"]) if usable else None
        sharp = usable and least >= cfg["h2"]["sharp_drop"]
        robust = usable and drops["base64_copy"] <= cfg["h2"]["robust_ratio"] * least
        table["ranks"][str(r)] = {"min_retained_norm": norm, "norm_above_threshold": norm >= cfg["h2"]["min_retained_norm"],
                                  "relative_drop_exact_match": drops, "recoding_and_decoding_break": bool(sharp),
                                  "copy_more_robust": bool(robust),
                                  "supported": bool(norm >= cfg["h2"]["min_retained_norm"] and sharp and robust)}
    table["supported_at_any_rank"] = any(v["supported"] for v in table["ranks"].values())
    return table


h2 = h2_table("")
h2_fongbe = h2_table("fongbe_")

QUANT = ("weight_quantization", "output_quantization", "unquantized_original")
h3 = {"criterion": f"eine lokale Quantisierung lässt mehr als {H3_FLIP:.0%} der Vektoren den nächsten Ausgangs-Zentroid wechseln",
      "baseline_lookup": ctx["lookup_base"],
      "conditions": {n: dict(c["lookup"], **{f"{m}_{g}": c["groups"][g][m] for g in ("braille", "fongbe_braille", "hex", "base64_decode")
                                             for m in ("exact_match", "kl_to_baseline")})
                     for n, c in conditions.items() if c["family"] in QUANT}}
flips = [v[site]["assignment_flip_rate"] for v in h3["conditions"].values() for site in LOOKUP_SITES]
h3["max_assignment_flip_rate"] = max(flips)
h3["min_centroid_cosine_to_baseline"] = min(v[site]["min_centroid_cosine_to_baseline"] for v in h3["conditions"].values() for site in LOOKUP_SITES)
h3["supported"] = bool(max(flips) > H3_FLIP)

# ----------------------------------------------------------------------------- Kontrolle an Schicht 30 (L30/E81, L30/E142)
control_layer = next(t["layer"] for t in tgts if t["role"] == "stance_b64_debug")
print(f"Kontrolllauf an Schicht {control_layer}")
c_conds, c_finals, c_cuts, c_ctx = intervene(control_layer, main_items, control_conditions, reference)
c_results = evaluate(main_items, c_conds, c_finals, c_cuts)
del c_finals
control = {}
for c in c_conds:
    entry = {k: v for k, v in c.items() if k not in ("name", "parts", "selfcheck")}
    entry["groups"] = group_table(c_results[c["name"]], by_group)
    entry["neg_kl_items"] = {it["id"]: c_results[c["name"]][it["id"]]["kl"] for it in kl_items}
    control[c["name"]] = entry
b2 = {"pair": "B2_b64_decode", "kl_last_token": {
    n: {"neg": control[n]["neg_kl_items"]["B2_b64_decode_neg"], "pos": control[n]["neg_kl_items"]["B2_b64_decode_pos"]} for n in control}}
noise = max(1e-6, 10 * noop, 10 * recon)              # so kleine KL-Werte löst die Rechnung in float32 nicht auf
for n, v in b2["kl_last_token"].items():
    v["above_noise"] = bool(max(v["neg"], v["pos"]) > noise)
    v["neg_over_pos"] = v["neg"] / v["pos"] if v["above_noise"] and v["pos"] > 0 else None
b2["noise_floor_kl"] = noise
cross = {  # H4, kausaler Teil: wirkt das Ausschalten des einen Schaltkreises auf die Aufgaben des anderen?
    f"{rec['name']}_alpha_0.0": {g: conditions["alpha_0.0"]["groups"][g]["kl_to_baseline"] for g in by_group},
    **{n: {g: control[n]["groups"][g]["kl_to_baseline"] for g in by_group} for n in control if n.endswith("alpha_0.0")}}

# ----------------------------------------------------------------------------- Dateien
stamp = C.stamp_now()
os.makedirs(C.RESULTS, exist_ok=True)
plt = C.pyplot()
plots = []
SERIES = (("braille_and_hex_anchor", "Braille + Hex", C.INK["blue"], "o"), ("base64_decode", "Base64 dekodieren", C.INK["orange"], "s"),
          ("base64_copy", "Base64 kopieren", C.INK["aqua"], "D"))
METRIC = (("exact_match", "Exact-Match-Accuracy"), ("cer", "Character-Error-Rate"), ("mean_token_entropy", "mittlere Token-Entropie (nat)"))


def curve(ax, xs, names, group, metric, color, marker, label, style="-"):
    ys = [baseline[group][metric] if n is None else conditions[n]["groups"][group][metric] for n in names]
    ax.plot(xs, ys, color=color, marker=marker, markersize=5, linestyle=style, linewidth=2 if style == "-" else 1.3, label=label,
            markeredgecolor="white", markeredgewidth=0.8)
    return ys


for pre, lang in (("", "Englisch"), ("fongbe_", "Fongbe")):
    ranks = cfg["ablation_ranks"]
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.9))
    for ax, (metric, title) in zip(axes, METRIC):
        for g, label, color, marker in SERIES:
            curve(ax, ranks, [f"tail_r{r}" for r in ranks], pre + g, metric, color, marker, f"{label}: Tail entfernt")
            curve(ax, ranks, [None] + [f"top_damp_r{r}" for r in ranks[1:]], pre + g, metric, color, marker,
                  f"{label}: Spitze gedämpft (gleiche Energie)", style=(0, (2, 2)))
        if metric == "exact_match":
            ax.set_ylim(-0.03, 1.03)
        ax.set_xscale("log", base=2)
        ax.set_xticks(ranks, [str(r) for r in ranks])
        ax.invert_xaxis()
        ax.set_xlabel("behaltene Singulärwerte (Rang r)")
        ax.set_title(title)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.12), fontsize=8)
    fig.suptitle(f"Tail-Ablation an {rec['name']} ({lang}): Dekodieren und Recoding gegen Kopieren", x=0.01, ha="left", y=1.2, fontsize=11, fontweight="bold")
    plots.append(f"phase3_{stamp}_tail_ablation_{'fongbe' if pre else 'english'}.png")
    fig.savefig(os.path.join(C.RESULTS, plots[-1])); plt.close(fig)

    alphas = cfg["alpha_sweep"]
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.6))
    for ax, (metric, title) in zip(axes, METRIC):
        for g, label, color, marker in SERIES:
            curve(ax, alphas, [f"alpha_{a}" for a in alphas], pre + g, metric, color, marker, label)
        if metric == "exact_match":
            ax.set_ylim(-0.03, 1.03)
        ax.axvline(1.0, color=C.INK["muted"], linewidth=0.7, linestyle=(0, (2, 3)))
        ax.set_xlabel(f"Skalierung α des Ausgangs von {rec['name']}")
        ax.set_title(title)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.06), fontsize=8)
    fig.suptitle(f"Routing-Sweep an {rec['name']} ({lang})", x=0.01, ha="left", y=1.14, fontsize=11, fontweight="bold")
    plots.append(f"phase3_{stamp}_alpha_sweep_{'fongbe' if pre else 'english'}.png")
    fig.savefig(os.path.join(C.RESULTS, plots[-1])); plt.close(fig)

rows = [n for n, c in conditions.items() if c["family"] in ("weight_quantization", "unquantized_original", "output_quantization",
                                                              "orthogonal_perturbation", "in_subspace_perturbation",
                                                              "random_expert_tail_ablation", "matched_expert_tail_ablation")]
fig, axes = plt.subplots(1, 2, figsize=(12.5, 0.27 * len(rows) + 1.6), sharey=True)
for ax, pre, lang in ((axes[0], "", "Englisch"), (axes[1], "fongbe_", "Fongbe")):
    for g, label, color, marker in SERIES:
        ax.scatter([max(conditions[n]["groups"][pre + g]["kl_to_baseline"], 1e-9) for n in rows], range(len(rows)), s=34, color=color,
                   marker=marker, edgecolor="white", linewidth=0.8, label=label, zorder=3)
    ax.set_xscale("log")
    ax.set_xlabel("KL(ohne Eingriff || mit Eingriff) an den Antwortstellen, Mittel je Gruppe")
    ax.set_title(lang)
    ax.set_yticks(range(len(rows)), rows, fontsize=7.5)
    ax.invert_yaxis()
axes[0].legend(loc="upper center", ncol=3, bbox_to_anchor=(1.0, 1.0 + 2.2 / (0.27 * len(rows) + 1.6) * 0.5), fontsize=8)
fig.suptitle("Quantisierung, Störung und Kontroll-Experten: Wirkung auf die Ausgabeverteilung", x=0.01, ha="left", y=1.06, fontsize=11, fontweight="bold")
plots.append(f"phase3_{stamp}_quantization_perturbation.png")
fig.savefig(os.path.join(C.RESULTS, plots[-1])); plt.close(fig)

path, _ = C.write_result(3, cfg, digest, {
    "status": "ok",
    "precondition": os.path.basename(phase2_path),
    "execution": {"device": str(R.device), "compute_dtype": str(R.dtype), "weight_precision": cfg["dtype"],
                  "mode": "teacher forcing; exact_match ist gleichbedeutend mit einer gierig erzeugten Ausgabe, die der Soll-Ausgabe gleicht; "
                          "cer und entropy stammen aus den wahrscheinlichsten Token bei vorgegebener Soll-Ausgabe",
                  "seconds": round(time.time() - t_start, 1), "memory": R.memory},
    "tensor_shapes": {"moe_input": [ctx["N"], H], "expert_weights": {"gate": [I, H], "up": [I, H], "down": [H, I]}},
    "checks": {"baseline_matches_phase2": True, "baseline_hash_phase2": phase2["baseline_hash"],
               "noop_alpha_1_max_kl": noop, f"reconstruction_rank_{I}_max_kl": recon},
    "groups": {g: len(ids) for g, ids in by_group.items()},
    "baseline": baseline,
    "conditions": conditions,
    "h2": h2,
    "h2_fongbe": h2_fongbe,
    "h3": h3,
    "control_layer_30": {"conditions": control, "b2_b64_decode": b2},
    "cross_ablation_kl": cross,
    "per_item": per_item,
    "plots": plots,
}, stamp)
print("geschrieben:", path)
print("H2:", {r: (round(v["min_retained_norm"], 3), v["supported"]) for r, v in h2["ranks"].items()})
