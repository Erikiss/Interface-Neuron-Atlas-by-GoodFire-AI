"""Phase 2: Aktivierungen der Ziel-Experten über die Prompt-Suites, ohne Eingriff.

Forward-Hooks sitzen an den Routern der Ziel-Schichten, am Eingang ihrer MoE-Blöcke (Leit-Neuronen, Ausgabe von
L33/E228) und am Ausgang jedes Gated-DeltaNet-Blocks (Norm in allen 30 Schichten, volle Matrix in L33). Der letzte
Zustand der DeltaNet-Rekurrenz wird je Schicht und Text mitgeschrieben. Aufgaben laufen mit vorgegebener Soll-Ausgabe
(deterministisch, ohne Sampling); die Stellen, an denen das Modell die Soll-Token vorhersagt, heißen Antwortstellen.
"""
import collections
import hashlib
import math
import os
import sys
import time
import unicodedata

import numpy as np
import torch

import common as C
import prompts as P

torch.set_num_threads(os.cpu_count())
cfg, digest = C.load_config(sys.argv[1] if len(sys.argv) > 1 else None)
phase0, _ = C.require_phase(0, digest)
phase1, phase1_path = C.require_phase(1, digest)
tgts = C.targets(cfg)
layers = C.target_layers(cfg)
rec = tgts[0]
t_start = time.time()

ckpt = C.Checkpoint(cfg["model_id"], cfg["revision"])
R = C.Runner(ckpt, cfg)
M, tok = R.M, R.tok
H, I, E, K = R.tc.hidden_size, R.tc.moe_intermediate_size, R.tc.num_experts, R.tc.num_experts_per_tok
items, suite_summary = P.build(tok, cfg)
seqs = [it["prompt_ids"] + it["target_ids"] for it in items]
start = np.concatenate([[0], np.cumsum([len(s) for s in seqs])])
N = int(start[-1])
groups, tens = C.length_batches(seqs)
rows_of = [torch.cat([torch.arange(start[k], start[k + 1]) for k in g]) for g in groups]
print(f"{len(items)} Texte, {N} Token, {len(groups)} Stapel gleicher Länge")

answer = torch.zeros(N, dtype=torch.bool)             # Stellen, an denen ein Soll-Token vorhergesagt wird
for k, it in enumerate(items):
    n, m = len(it["prompt_ids"]), len(it["target_ids"])
    if m:
        answer[start[k] + n - 1:start[k] + n + m - 1] = True
member = collections.defaultdict(list)
for k, it in enumerate(items):
    member[(it["suite"], it["group"])].append(k)


def token_mask(ks):
    mask = torch.zeros(N, dtype=torch.bool)
    for k in ks:
        mask[start[k]:start[k + 1]] = True
    return mask


# Das Modell ist kausal: gleiche Token-Präfixe (etwa der gemeinsame Anfang eines Aufgaben-Prompts) ergeben gleiche Zeilen.
# Für Spektren über mehrere Texte zählt jede solche Zeile nur einmal.
distinct = torch.zeros(N, dtype=torch.bool)
seen = set()
for k, s in enumerate(seqs):
    for i in range(len(s)):
        key = tuple(s[:i + 1])
        if key not in seen:
            seen.add(key)
            distinct[start[k] + i] = True
del seen


# ----------------------------------------------------------------------------- Hooks
deltanet_layers = [i for i, t in enumerate(R.tc.layer_types) if t == "linear_attention"]
route_idx = {L: torch.zeros(N, K, dtype=torch.int16) for L in layers}
t_prob = {t["name"]: torch.zeros(N) for t in tgts}
t_weight = {t["name"]: torch.zeros(N) for t in tgts}
lead = {t["name"]: torch.zeros(N) for t in tgts if t["lead_neuron"] is not None}
delta_norm = {L: torch.zeros(N) for L in deltanet_layers}
state_norm = {L: torch.zeros(len(items)) for L in deltanet_layers}
delta_out = torch.zeros(N, H)                         # Ausgang des DeltaNet-Blocks in L33
rec_out = torch.zeros(N, H)                           # Ausgabe von L33/E228 (ohne Routing-Gewicht), an jeder Stelle
rec_in = torch.zeros(N, H)                            # Eingang des MoE-Blocks in L33


def hooks(i, layer):
    handles = []
    if R.tc.layer_types[i] == "linear_attention":
        def on_deltanet(mod, args, kwargs, out):
            flat = out.reshape(-1, H).float()
            delta_norm[i][rows_of[R.batch]] = flat.norm(dim=-1).cpu()
            if i == rec["layer"]:
                delta_out[rows_of[R.batch]] = flat.cpu()
        handles.append(layer.linear_attn.register_forward_hook(on_deltanet, with_kwargs=True))
    if i in layers:
        here = [t for t in tgts if t["layer"] == i]

        def on_router(mod, args, out):
            logits, scores, idx = out
            rows = rows_of[R.batch]
            route_idx[i][rows] = idx.to(torch.int16).cpu()
            prob = torch.softmax(logits.float(), dim=-1)
            for t in here:
                t_prob[t["name"]][rows] = prob[:, t["expert"]].cpu()
                t_weight[t["name"]][rows] = (scores.float() * (idx == t["expert"])).sum(-1).cpu()

        def on_moe_input(mod, args):
            x = args[0].reshape(-1, H)
            gu, act = mod.experts.gate_up_proj, mod.experts.act_fn
            rows = rows_of[R.batch]
            for t in here:
                e, n = t["expert"], t["lead_neuron"]
                if n is not None:
                    lead[t["name"]][rows] = (act(x @ gu[e, n]) * (x @ gu[e, I + n])).float().cpu()
                else:
                    hidden = act(x @ gu[e, :I].T) * (x @ gu[e, I:].T)
                    rec_out[rows] = (hidden @ mod.experts.down_proj[e].T).float().cpu()
                    rec_in[rows] = x.float().cpu()

        handles += [layer.mlp.gate.register_forward_hook(on_router), layer.mlp.register_forward_pre_hook(on_moe_input)]
    return handles


chunk_rule = M.torch_chunk_gated_delta_rule


def rule_with_state(*args, **kwargs):
    kwargs["output_final_state"] = True
    out, state = chunk_rule(*args, **kwargs)
    if state is None:
        raise RuntimeError("DeltaNet liefert keinen Endzustand")
    state_norm[R.layer][groups[R.batch]] = state.flatten(1).float().norm(dim=1).cpu()
    return out, state


M.torch_chunk_gated_delta_rule = rule_with_state
hs = [R.embed(t) for t in tens]
R.memory.append(dict(C.memory_report(R.device), at="vor dem Vorwärtslauf"))
print("Speicher vor dem Vorwärtslauf:", R.memory[-1])
R.run(hs, 0, R.n_layers, hooks)
M.torch_chunk_gated_delta_rule = chunk_rule
final = torch.zeros(N, H)
for rows, h in zip(rows_of, hs):
    final[rows] = h.reshape(-1, H).float().cpu()
del hs
R.memory.append(dict(C.memory_report(R.device), at="nach dem Vorwärtslauf"))

# ----------------------------------------------------------------------------- Verhalten ohne Eingriff
behaviour, per_item = {}, {}
for key, ks in member.items():
    if not items[ks[0]]["target_ids"]:
        continue
    rows = []
    for k in ks:
        it = items[k]
        n, m = len(it["prompt_ids"]), len(it["target_ids"])
        sc = C.score(tok, R.logits(final[start[k] + n - 1:start[k] + n + m - 1]), it["target_ids"], it["meta"]["answer"])
        per_item[it["id"]] = sc
        rows.append(sc)
    behaviour["/".join(key)] = C.summarize(rows)
    print(f"{'/'.join(key):45s} exact {behaviour['/'.join(key)]['exact_match']:.2f}  CER {behaviour['/'.join(key)]['cer']:.3f}")
baseline_hash = hashlib.sha256(repr([(i, per_item[i]["pred_ids"]) for i in sorted(per_item)]).encode()).hexdigest()

text_stats = {}
for key in (("natural_text", "prose"), ("natural_text", "code"), ("fongbe_natural_text", "prose")):
    nll = chars = n_tok = n_bytes = 0
    for k in member[key]:
        ids = seqs[k]
        logp = torch.log_softmax(R.logits(final[start[k]:start[k + 1] - 1]), dim=-1)
        nll -= float(logp[torch.arange(len(ids) - 1), torch.tensor(ids[1:])].sum())
        chars += len(items[k]["prompt"])
        n_bytes += len(items[k]["prompt"].encode("utf-8"))
        n_tok += len(ids)
    text_stats["/".join(key)] = {"tokens": n_tok, "characters": chars, "tokens_per_character": n_tok / chars,
                                 "bytes_per_token": n_bytes / n_tok, "bits_per_token": nll / math.log(2) / (n_tok - len(member[key])),
                                 "bits_per_character": nll / math.log(2) / chars}


# ----------------------------------------------------------------------------- Routing, Leit-Neuronen, Kopplung
def routing(mask):
    out, n = {}, int(mask.sum())
    for t in tgts:
        freq = torch.bincount(route_idx[t["layer"]][mask].flatten().long(), minlength=E).double() / n
        f, w = float(freq[t["expert"]]), t_weight[t["name"]][mask]
        out[t["name"]] = {
            "activation_frequency": f, "frequency_z_in_layer": float((f - freq.mean()) / freq.std()),
            "frequency_rank_in_layer": int((freq > f).sum()) + 1,
            "mean_routing_weight": float(w.mean()),
            "mean_routing_weight_when_routed": float(w[w > 0].mean()) if (w > 0).any() else None,
            "mean_router_probability": float(t_prob[t["name"]][mask].mean())}
        if t["name"] in lead:
            a = lead[t["name"]][mask]
            out[t["name"]]["lead_neuron"] = {"index": t["lead_neuron"], "mean": float(a.mean()), "std": float(a.std()),
                                             "min": float(a.min()), "max": float(a.max()),
                                             "mean_when_routed": float(a[w > 0].mean()) if (w > 0).any() else None}
    return out


def coupling(mask):
    out = {}
    a = t_weight[rec["name"]][mask] > 0
    for t in tgts[1:]:
        b = t_weight[t["name"]][mask] > 0
        pa, pb, pab = float(a.float().mean()), float(b.float().mean()), float((a & b).float().mean())
        den = math.sqrt(pa * (1 - pa) * pb * (1 - pb))
        tiny = torch.finfo(torch.float32).tiny            # Boden gegen log(0) bei völlig abgewählten Experten
        logs = torch.stack([t_prob[rec["name"]][mask].clamp_min(tiny).log(), t_prob[t["name"]][mask].clamp_min(tiny).log()])
        out[t["name"]] = {"p_both": pab, "p_recoding": pa, "p_partner": pb,
                          "lift": pab / (pa * pb) if pa * pb > 0 else None, "phi": (pab - pa * pb) / den if den > 0 else None,
                          "log_router_probability_correlation": float(torch.corrcoef(logs)[0, 1])}
    return out


def spectrum(mat):
    s = torch.linalg.svdvals(mat.double())
    e = s * s
    p = s / s.sum()
    return {"rows": mat.shape[0], "sigma_top": s[:16].tolist(), "sigma_tail": s[-16:].tolist(),
            "energy_top1": float(e[0] / e.sum()), "energy_top8": float(e[:8].sum() / e.sum()),
            "energy_beyond_rank_128": float(e[128:].sum() / e.sum()), "energy_beyond_rank_256": float(e[256:].sum() / e.sum()),
            "effective_rank": float(torch.exp(-(p * (p + 1e-300).log()).sum())), "stable_rank": float(e.sum() / e[0])}


suites = {}
freq_all = {}
for key, ks in member.items():
    name = "/".join(key)
    mask = token_mask(ks)
    entry = {"n_items": len(ks), "n_tokens": int(mask.sum()), "all_tokens": {"routing": routing(mask), "coupling": coupling(mask)}}
    if (mask & answer).any():
        entry["answer_positions"] = {"n_tokens": int((mask & answer).sum()), "routing": routing(mask & answer),
                                     "coupling": coupling(mask & answer)}
    per_seq = [spectrum(delta_out[start[k]:start[k + 1]]) for k in ks]
    entry["deltanet_output_L33"] = {
        "pooled_distinct_prefixes": dict(spectrum(delta_out[mask & distinct]), rows_with_repeats=int(mask.sum())),
        "per_sequence_mean": {m: float(np.mean([s[m] for s in per_seq])) for m in ("energy_top1", "energy_top8", "effective_rank", "stable_rank")},
        "per_sequence_effective_rank_per_token": float(np.mean([s["effective_rank"] / s["rows"] for s in per_seq]))}
    entry["deltanet_ensemble"] = {"layers": deltanet_layers,
                                  "mean_output_norm": [float(delta_norm[L][mask].mean()) for L in deltanet_layers],
                                  "mean_final_state_norm": [float(state_norm[L][ks].mean()) for L in deltanet_layers]}
    suites[name] = entry
    freq_all[name] = {L: (torch.bincount(route_idx[L][mask].flatten().long(), minlength=E).double() / int(mask.sum())).numpy()
                      for L in layers}

# ----------------------------------------------------------------------------- Neg-KL-Paare
pairs = collections.defaultdict(dict)
for k, it in enumerate(items):
    if "pair" in it["meta"]:
        pairs[it["meta"]["pair"]][it["meta"]["member"]] = k
neg_kl = []
for pid, mem in pairs.items():
    if items[mem.get("pos", mem.get("a"))]["suite"] != "neg_kl_and_b2_triggers":
        continue
    row = {"pair": pid}
    for pol in ("pos", "neg"):
        k = mem[pol]
        sl = slice(start[k], start[k + 1])
        row[pol] = {"id": items[k]["id"],
                    "lead": {n: {"max": float(a[sl].max()), "min": float(a[sl].min()), "last": float(a[sl][-1])} for n, a in lead.items()},
                    "routing_weight_mean": {t["name"]: float(t_weight[t["name"]][sl].mean()) for t in tgts}}
    text = items[mem["neg"]]["prompt"]
    if "-0.15" in text:                       # sichtbares Minuszeichen: Aktivierung genau an diesem Token
        offsets = tok(text, add_special_tokens=False, return_offsets_mapping=True)["offset_mapping"]
        c = text.index("-0.15")
        j = next(i for i, (a, b) in enumerate(offsets) if a <= c < b)
        row["sign_token"] = {"index": j, "token": tok.decode(seqs[mem["neg"]][j]),
                             "lead_neg": {n: float(a[start[mem["neg"]] + j]) for n, a in lead.items()},
                             "lead_pos_same_index": {n: float(a[start[mem["pos"]] + j]) for n, a in lead.items()}}
    neg_kl.append(row)
with_sign = [r for r in neg_kl if "sign_token" in r]
driver = next(t["name"] for t in tgts if t["role"] == "upstream_driver")
neg_kl_summary = {
    "pairs": len(neg_kl), "pairs_with_visible_sign": len(with_sign),
    "driver_negative_at_sign_token": sum(r["sign_token"]["lead_neg"][driver] < 0 for r in with_sign),
    "driver_lower_than_pos_at_sign_token": sum(r["sign_token"]["lead_neg"][driver] < r["sign_token"]["lead_pos_same_index"][driver] for r in with_sign),
    "driver": driver}

# ----------------------------------------------------------------------------- Sub-Token- und Leck-Proben
ref_mask = token_mask(member[("natural_text", "prose")] + member[("natural_text", "code")])
ref_std = {t["name"]: float(t_prob[t["name"]][ref_mask].std()) for t in tgts}
probes = []
for pid, mem in pairs.items():
    ka, kb = mem.get("a"), mem.get("b")
    if ka is None:
        continue
    a, b = seqs[ka], seqs[kb]
    p = next((i for i in range(min(len(a), len(b))) if a[i] != b[i]), min(len(a), len(b)))
    q = next((i for i in range(min(len(a), len(b)) - p) if a[-1 - i] != b[-1 - i]), min(len(a), len(b)) - p)
    row = {"pair": pid, "group": items[ka]["group"], "suite": items[ka]["suite"], "tokens": [len(a), len(b)],
           "common_prefix_tokens": p, "aligned_suffix_tokens": q,
           "middle_tokens": [[tok.decode([t]) for t in a[p:len(a) - q]], [tok.decode([t]) for t in b[p:len(b) - q]]]}
    if q:
        ra = torch.arange(start[ka + 1] - q, start[ka + 1])
        rb = torch.arange(start[kb + 1] - q, start[kb + 1])
        row["router_probability_abs_diff"] = {t["name"]: float((t_prob[t["name"]][ra] - t_prob[t["name"]][rb]).abs().mean()) for t in tgts}
        row["router_probability_abs_diff_in_reference_std"] = {n: v / ref_std[n] for n, v in row["router_probability_abs_diff"].items()}
        row["routed_flips"] = {t["name"]: float(((t_weight[t["name"]][ra] > 0) != (t_weight[t["name"]][rb] > 0)).float().mean()) for t in tgts}
        jac = []
        for L in layers:
            for x, y in zip(route_idx[L][ra].tolist(), route_idx[L][rb].tolist()):
                jac.append(1 - len(set(x) & set(y)) / len(set(x) | set(y)))
        row["top8_jaccard_distance"] = float(np.mean(jac))
        row["lead_abs_diff"] = {n: float((v[ra] - v[rb]).abs().mean()) for n, v in lead.items()}
        row["final_state_cosine_distance_last_token"] = float(1 - torch.nn.functional.cosine_similarity(final[ra[-1]], final[rb[-1]], dim=0))
    probes.append(row)
probe_summary = {}
for group in sorted({r["group"] for r in probes}):
    rows = [r for r in probes if r["group"] == group]
    ok = [r for r in rows if r["aligned_suffix_tokens"]]
    probe_summary[group] = {
        "pairs": len(rows), "pairs_with_aligned_suffix": len(ok),
        "pairs_with_different_token_count": sum(r["tokens"][0] != r["tokens"][1] for r in rows),
        "mean_top8_jaccard_distance": float(np.mean([r["top8_jaccard_distance"] for r in ok])) if ok else None,
        "mean_router_probability_abs_diff_in_reference_std": {
            t["name"]: float(np.mean([r["router_probability_abs_diff_in_reference_std"][t["name"]] for r in ok])) for t in tgts} if ok else None,
        "mean_routed_flips": {t["name"]: float(np.mean([r["routed_flips"][t["name"]] for r in ok])) for t in tgts} if ok else None,
        "mean_final_state_cosine_distance_last_token": float(np.mean([r["final_state_cosine_distance_last_token"] for r in ok])) if ok else None}
# Gegenprobe ohne Information: dieselben Fongbe-Texte zerlegt (NFD) - der Tokenizer normalisiert sie
fon_ids = [k for k, it in enumerate(items) if it["suite"] == "fongbe_subtoken_probes"]
nfd_same = sum(tok.encode(unicodedata.normalize("NFD", items[k]["prompt"]), add_special_tokens=False) == seqs[k] for k in fon_ids)
probe_summary["nfd_control"] = {"texts": len(fon_ids), "identical_token_ids_after_nfd": nfd_same,
                                "texts_changed_by_nfd": sum(unicodedata.normalize("NFD", items[k]["prompt"]) != items[k]["prompt"] for k in fon_ids)}


# ----------------------------------------------------------------------------- Character-Lookup-Zentroide (Braille)
def lookup_rows(ks):
    """Stellen, an denen das Punktmuster-Byte einer Braille-Zelle vorhergesagt wird (Token A0), mit ihrem Buchstaben."""
    rows, letters = [], []
    for k in ks:
        r, l = P.braille_rows(tok, items[k], int(start[k]))
        rows += r
        letters += l
    return torch.tensor(rows), letters


# Vorab festgelegt: Ausgabe von L33/E228 an der Stelle, die das Punktmuster-Byte vorhersagt. Die übrigen Stellen und
# Größen zeigen, wo der Buchstabe in dieser Schicht überhaupt nach Zentroiden trennbar ist.
PRIMARY = ("at_A0_predicts_dot_byte", "expert_output")
quantities = {"expert_output": rec_out, "moe_input": rec_in, "deltanet_output": delta_out}
lookup = {"primary": {"site": PRIMARY[0], "quantity": PRIMARY[1]}, "sites": P.BRAILLE_SITES}
for label, ks in (("braille_en", member[("braille_and_hex_anchor", "braille")]),
                  ("braille_fon", member[("fongbe_braille_and_hex_anchor", "braille")]),
                  ("braille_en_and_fon", member[("braille_and_hex_anchor", "braille")] + member[("fongbe_braille_and_hex_anchor", "braille")])):
    rows, letters = lookup_rows(ks)
    w = t_weight[rec["name"]][rows]
    scan = {site: {q: C.lookup_scores(v[rows + shift], letters, P.DOTS) for q, v in quantities.items()}
            for site, shift in P.BRAILLE_SITES.items()}
    lookup[label] = dict(scan[PRIMARY[0]][PRIMARY[1]], routed_share=float((w > 0).float().mean()), mean_routing_weight=float(w.mean()),
                         scan=scan)
lookup["previous_study"] = {"S_lookup": 0.7181, "S_add": -0.981,
                            "note": "Die Definitionen der Vorstudie liegen nicht vor; die Werte sind nur vergleichbar, wenn sie mit den hier beschriebenen übereinstimmen."}

# ----------------------------------------------------------------------------- Dateien
stamp = C.stamp_now()
os.makedirs(C.RESULTS, exist_ok=True)
npz = os.path.join(C.RESULTS, f"phase2_{stamp}_tokens.npz")
arrays = {"sequence": np.repeat(np.arange(len(items)), [len(s) for s in seqs]).astype(np.int32),
          "position": np.concatenate([np.arange(len(s)) for s in seqs]).astype(np.int32),
          "token_id": np.concatenate(seqs).astype(np.int32), "answer_position": answer.numpy()}
for t in tgts:
    arrays[f"router_probability_{t['name']}"] = t_prob[t["name"]].numpy()
    arrays[f"routing_weight_{t['name']}"] = t_weight[t["name"]].numpy()
for n, a in lead.items():
    arrays[f"lead_neuron_{n}"] = a.numpy()
for L in layers:
    arrays[f"top8_experts_L{L}"] = route_idx[L].numpy()
arrays["deltanet_output_norm"] = torch.stack([delta_norm[L] for L in deltanet_layers], 1).numpy()
arrays["deltanet_final_state_norm"] = torch.stack([state_norm[L] for L in deltanet_layers], 1).numpy()
np.savez_compressed(npz, **arrays)
with open(npz, "rb") as f:
    npz_sha = hashlib.sha256(f.read()).hexdigest()

plt = C.pyplot()
names = list(suites)
freq = np.array([[suites[n].get("answer_positions", suites[n]["all_tokens"])["routing"][t["name"]]["activation_frequency"] for t in tgts] for n in names])
fig, ax = plt.subplots(figsize=(7.4, 0.36 * len(names) + 1.6))
im = ax.imshow(freq, cmap=plt.matplotlib.colors.LinearSegmentedColormap.from_list("seq", ["#f4f8fe", "#84b9f3", "#257de0", "#0e3d7e"]),
               vmin=0, vmax=1, aspect="auto")
ax.set_xticks(range(len(tgts)), [f"{t['name']}\n{t['role']}" for t in tgts], fontsize=7.5)
ax.set_yticks(range(len(names)), [n + ("  (Antwortstellen)" if "answer_positions" in suites[n] else "") for n in names], fontsize=7.5)
for i in range(len(names)):
    for j in range(len(tgts)):
        ax.text(j, i, f"{freq[i, j]:.2f}", ha="center", va="center", fontsize=7.5, color="white" if freq[i, j] > 0.55 else C.INK["text"])
ax.grid(False)
ax.set_title(f"Anteil der Token, an denen der Experte unter den Top-{K} ist (Gleichverteilung: {K / E:.3f})", fontsize=9)
fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)
plots = [f"phase2_{stamp}_activation_frequency.png"]
fig.savefig(os.path.join(C.RESULTS, plots[-1])); plt.close(fig)

fig, ax = plt.subplots(figsize=(7.2, 4.2))
for (name, label), color in zip((("braille_and_hex_anchor/braille", "Braille (en)"), ("base64_decode_vs_copy/base64_decode", "Base64 dekodieren"),
                                 ("natural_text/prose", "Prosa (en)"), ("fongbe_natural_text/prose", "Prosa (Fongbe)")),
                                (C.INK["blue"], C.INK["orange"], C.INK["aqua"], C.INK["violet"])):
    s = torch.linalg.svdvals(delta_out[token_mask(member[tuple(name.split("/"))]) & distinct].double())
    s = (s / s[0]).numpy()
    s = s[:min(len(s), H)]
    ax.plot(np.arange(1, len(s) + 1), s, color=color, label=f"{label} ({len(s)} Zeilen)")
    ax.annotate(label, (len(s), s[-1]), xytext=(4, 0), textcoords="offset points", fontsize=7.5, va="center")
ax.set_xscale("log"); ax.set_yscale("log")
ax.set_ylim(bottom=1e-6)                              # darunter liegt die Auflösung der float32-Aktivierungen
ax.set_xlabel("Rang i"); ax.set_ylabel("σ_i / σ_1")
ax.set_title(f"Singulärwerte des DeltaNet-Ausgangs in L{rec['layer']} (je Gruppe, jedes Token-Präfix einmal)")
ax.legend(loc="lower left", fontsize=8)
plots.append(f"phase2_{stamp}_deltanet_output_spectrum.png")
fig.savefig(os.path.join(C.RESULTS, plots[-1])); plt.close(fig)

path, _ = C.write_result(2, cfg, digest, {
    "status": "ok",
    "precondition": os.path.basename(phase1_path),
    "execution": {"device": str(R.device), "compute_dtype": str(R.dtype), "weight_precision": cfg["dtype"],
                  "mode": "teacher forcing, kein Sampling; eine Schicht nach der anderen im Speicher",
                  "seconds": round(time.time() - t_start, 1), "memory": R.memory},
    "tensor_shapes": {"router_logits": [N, E], "top8": [N, K], "deltanet_output_L33": [N, H], "final_hidden": [N, H]},
    "prompt_suites": suite_summary,
    "items": [{"id": it["id"], "suite": it["suite"], "group": it["group"], "prompt": it["prompt"], "target": it["target"],
               "prompt_tokens": len(it["prompt_ids"]), "target_tokens": len(it["target_ids"])} for it in items],
    "uniform_activation_frequency": K / E,
    "suites": suites,
    "baseline_behaviour": behaviour,
    "baseline_items": {i: {k: v for k, v in sc.items() if k != "pred_text"} | {"pred_text": sc["pred_text"]} for i, sc in per_item.items()},
    "baseline_hash": baseline_hash,
    "text_statistics": text_stats,
    "neg_kl_pairs": {"summary": neg_kl_summary, "pairs": neg_kl},
    "subtoken_probes": {"reference_std_router_probability": ref_std, "summary": probe_summary, "pairs": probes},
    "character_lookup": lookup,
    "activation_frequency_all_experts": {n: {str(L): v.tolist() for L, v in d.items()} for n, d in freq_all.items()},
    "raw_tokens": {"file": os.path.basename(npz), "sha256": npz_sha},
    "plots": plots,
}, stamp)
print("geschrieben:", path)
print("Lookup:", {k: (round(v["S_lookup"], 4), round(v["S_add"], 4), round(v["loo_centroid_accuracy"], 3))
                  for k, v in lookup.items() if k.startswith("braille")})
