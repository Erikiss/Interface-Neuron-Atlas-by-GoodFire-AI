"""Phase 1: statische Spektroskopie der Expertengewichte, ohne Vorwärtslauf.

Für alle 256 Experten jeder Ziel-Schicht: Singulärwerte von W_gate, W_up, W_down (dequantisiert nach float64),
Kennzahlen des Spektrums und z-Werte innerhalb der Schicht. Dazu die Geometrie zwischen L33/E228 und den
Neg-KL-Experten (Hauptwinkel der Spaltenräume von W_down, Kosinus der Router-Zeilen), jeweils mit allen
256 Experten der Partner-Schicht als Vergleich. Kontrolle: dieselben Kennzahlen aus dem unquantisierten
bf16-Original, um zu sehen, was vom Tail die FP8-Quantisierung ist.

Geladen werden nur die Dateien der Ziel-Schichten; das Original kommt in Ausschnitten per Bereichsanfrage.
"""
import concurrent.futures
import hashlib
import math
import os
import sys
import time

import numpy as np
import torch

import common as C

torch.set_num_threads(os.cpu_count())
cfg, digest = C.load_config(sys.argv[1] if len(sys.argv) > 1 else None)
phase0, phase0_path = C.require_phase(0, digest)
tgts = C.targets(cfg)
layers = C.target_layers(cfg)
rec = tgts[0]
MATS = ("gate", "up", "down")
N_ANG = cfg["principal_angles"]
LO, HI = cfg["powerlaw_range"]
ZT = cfg["z_threshold"]
METRICS = ("frobenius", "sigma_max", "stable_rank", "effective_rank", "spectral_entropy", "tail_energy_ratio_128",
           "tail_energy_ratio_256", "tail_powerlaw_alpha", "tail_powerlaw_r2")
H1_METRICS = ("tail_energy_ratio_128", "tail_energy_ratio_256", "tail_powerlaw_alpha")


def metrics(s):
    """Kennzahlen eines absteigend sortierten Spektrums (float64)."""
    if not (torch.isfinite(s).all() and s[-1] > 0):
        raise FloatingPointError("Spektrum mit NaN, Inf oder Null-Singulärwert")
    e = s * s
    tot = e.sum()
    p, pe = s / s.sum(), e / tot
    idx = torch.arange(1, len(s) + 1, dtype=torch.float64)
    sel = (idx >= LO) & (idx <= HI)
    x, y = idx[sel].log(), s[sel].log()
    xc, yc = x - x.mean(), y - y.mean()
    slope = (xc * yc).sum() / (xc * xc).sum()
    r2 = 1 - ((yc - slope * xc) ** 2).sum() / (yc * yc).sum()
    return [math.sqrt(tot), float(s[0]), float(tot / e[0]), float(torch.exp(-(p * p.log()).sum())),
            float(-(pe * pe.log()).sum()), float(e[128:].sum() / tot), float(e[256:].sum() / tot), float(-slope), float(r2)]


def zscores(values):
    """Exakte z-Werte über alle Experten der Schicht (Grundgesamtheit, ddof=0) und Rang (1 = größter Wert)."""
    z = (values - values.mean(0)) / values.std(0)
    rank = (-values).argsort(0).argsort(0) + 1
    return z, rank


def cosines(A, B, n=N_ANG):
    """Die ersten n Kosinus der Hauptwinkel zwischen den von A und B aufgespannten Räumen (orthonormale Spalten)."""
    return torch.linalg.svdvals(A.T @ B)[:n].clamp(max=1.0)


# ----------------------------------------------------------------------------- Spektren aus dem FP8-Checkpoint
ckpt = C.Checkpoint(cfg["model_id"], cfg["revision"])
shapes = {}
spectra = {}                       # Schicht -> [256, 3, 512]
left = {}                          # Schicht -> U von W_down der Ziel-Experten
geom = {}                          # Schicht -> Variante -> [256, n]
routers = {}

E = phase0["architecture"]["num_experts"]["found"]
if cfg["control_expert_sample_size"] != E:
    raise ValueError("control_expert_sample_size muss alle Experten der Schicht umfassen")
I = phase0["architecture"]["moe_intermediate_size"]["found"]
TOP, TAIL = 64, I // 2


def analyse_layer(layer, ref):
    """Spektren aller Experten der Schicht; mit ref (Basis von L33/E228) auch die Geometrie gegen jeden Experten."""
    S = torch.empty(E, 3, I, dtype=torch.float64)
    G = {k: torch.empty(E, N_ANG, dtype=torch.float64) for k in ("down_full", "down_top64", "down_tail", "write_to_read_top64")}
    cap = torch.empty(E, 2, dtype=torch.float64)
    t0 = time.time()
    for e in range(E):
        w = C.expert_weights(ckpt, layer, e)
        for m in MATS:
            shapes.setdefault(m, list(w[m].shape))
            if list(w[m].shape) != shapes[m]:
                raise ValueError(f"L{layer}/E{e} {m}: Form {list(w[m].shape)} statt {shapes[m]}")
        S[e, 0] = torch.linalg.svdvals(w["gate"])
        S[e, 1] = torch.linalg.svdvals(w["up"])
        U, s, _ = torch.linalg.svd(w["down"], full_matrices=False)
        S[e, 2] = s
        if ref is None:
            if e == rec["expert"]:
                _, _, Vh = torch.linalg.svd(torch.cat([w["gate"], w["up"]]), full_matrices=False)
                left[layer] = {"U": U.clone(), "read_top": Vh[:TOP].T.clone()}
        else:
            G["down_full"][e] = cosines(ref["U"], U)
            G["down_top64"][e] = cosines(ref["U"][:, :TOP], U[:, :TOP])
            G["down_tail"][e] = cosines(ref["U"][:, TAIL:], U[:, TAIL:])
            G["write_to_read_top64"][e] = cosines(ref["read_top"], U[:, :TOP])
            cap[e, 0] = (U.T @ ref["router"]).norm()
            cap[e, 1] = (U[:, :TOP].T @ ref["router"]).norm()
        if (e + 1) % 64 == 0:
            print(f"  L{layer}: {e + 1}/{E} Experten, {time.time() - t0:.0f}s", flush=True)
    return S, G, cap


def router_rows(layer):
    w = ckpt.weight(f"{C.PREFIX}layers.{layer}.mlp.gate.weight")
    return w / w.norm(dim=1, keepdim=True)


for layer in layers:
    routers[layer] = router_rows(layer)
print(f"L{rec['layer']}: Spektren und Basis von {rec['name']}")
spectra[rec["layer"]], _, _ = analyse_layer(rec["layer"], None)
ref = dict(left[rec["layer"]], router=routers[rec["layer"]][rec["expert"]])
capture = {}
for layer in layers:
    if layer == rec["layer"]:
        continue
    print(f"L{layer}: Spektren und Geometrie gegen {rec['name']}")
    spectra[layer], geom[layer], capture[layer] = analyse_layer(layer, ref)
# Vergleich innerhalb von L33 (die anderen 255 Experten derselben Schicht), nur Geometrie
print(f"L{rec['layer']}: Geometrie gegen die übrigen Experten derselben Schicht")
geom[rec["layer"]] = {k: torch.empty(E, N_ANG, dtype=torch.float64) for k in ("down_full", "down_top64", "down_tail")}
for e in range(E):
    U = torch.linalg.svd(C.expert_weights(ckpt, rec["layer"], e)["down"], full_matrices=False)[0]
    geom[rec["layer"]]["down_full"][e] = cosines(ref["U"], U)
    geom[rec["layer"]]["down_top64"][e] = cosines(ref["U"][:, :TOP], U[:, :TOP])
    geom[rec["layer"]]["down_tail"][e] = cosines(ref["U"][:, TAIL:], U[:, TAIL:])
ckpt.close()

# ----------------------------------------------------------------------------- Kontrolle: bf16-Original
orig = C.Checkpoint(cfg["original_model_id"], cfg["original_revision"])
spectra_orig = {}
pool = concurrent.futures.ThreadPoolExecutor(8)
for layer in layers:
    t0 = time.time()
    S = torch.empty(E, 3, I, dtype=torch.float64)
    gu_name, dn_name = (f"{C.PREFIX}layers.{layer}.mlp.experts.{n}" for n in ("gate_up_proj", "down_proj"))
    if orig.info(gu_name)["shape"] != [E, 2 * I, shapes["gate"][1]] or orig.info(dn_name)["shape"] != [E, *shapes["down"]]:
        raise ValueError(f"Original L{layer}: unerwartete Form der Expertengewichte")
    fetched = pool.map(lambda e: (orig.remote(gu_name, e), orig.remote(dn_name, e)), range(E))
    for e, (gu, dn) in enumerate(fetched):
        gu = gu.double()
        S[e, 0], S[e, 1], S[e, 2] = torch.linalg.svdvals(gu[:I]), torch.linalg.svdvals(gu[I:]), torch.linalg.svdvals(dn.double())
    spectra_orig[layer] = S
    print(f"Original L{layer}: {E} Experten, {time.time() - t0:.0f}s", flush=True)
pool.shutdown()

# ----------------------------------------------------------------------------- Kennzahlen, z-Werte, H1
def table(S):
    return torch.tensor([[metrics(S[e, m]) for m in range(3)] for e in range(E)], dtype=torch.float64)   # [256, 3, M]


out_layers, h1 = {}, []
base_rate = {}
for layer in layers:
    T, To = table(spectra[layer]), table(spectra_orig[layer])
    Z, R = zscores(T)
    Zo, Ro = zscores(To)
    q = torch.tensor([0.05, 0.25, 0.5, 0.75, 0.95], dtype=torch.float64)
    entry = {"metrics": {}, "percentile_band": {}, "fp8_vs_original": {}}
    for mi, m in enumerate(MATS):
        entry["metrics"][m] = {name: T[:, mi, k].tolist() for k, name in enumerate(METRICS)}
        entry["percentile_band"][m] = {"quantiles": q.tolist(), "sigma": torch.quantile(spectra[layer][:, mi], q, dim=0).tolist()}
        entry["fp8_vs_original"][m] = {
            name: {"pearson_r_across_experts": float(torch.corrcoef(torch.stack([T[:, mi, k], To[:, mi, k]]))[0, 1]),
                   "mean_ratio_fp8_over_original": float((T[:, mi, k] / To[:, mi, k]).mean())}
            for k, name in enumerate(METRICS)}
    out_layers[str(layer)] = entry
    flagged = torch.zeros(E, dtype=torch.bool)
    for name in H1_METRICS:
        flagged |= (Z[:, :, METRICS.index(name)].abs() > ZT).any(1)
    base_rate[str(layer)] = {"experts_with_any_h1_flag": int(flagged.sum()), "of": E}
    for t in tgts:
        if t["layer"] != layer:
            continue
        e = t["expert"]
        row = {"name": t["name"], "role": t["role"], "matrices": {}}
        for mi, m in enumerate(MATS):
            row["matrices"][m] = {
                "sigma": spectra[layer][e, mi].tolist(),
                "sigma_original_bf16": spectra_orig[layer][e, mi].tolist(),
                "metrics": {name: {"value": float(T[e, mi, k]), "z": float(Z[e, mi, k]), "rank": int(R[e, mi, k]),
                                   "value_original": float(To[e, mi, k]), "z_original": float(Zo[e, mi, k]),
                                   "rank_original": int(Ro[e, mi, k])}
                            for k, name in enumerate(METRICS)}}
        flags = [{"matrix": m, "metric": name, "z": row["matrices"][m]["metrics"][name]["z"],
                  "z_original": row["matrices"][m]["metrics"][name]["z_original"]}
                 for m in MATS for name in H1_METRICS if abs(row["matrices"][m]["metrics"][name]["z"]) > ZT]
        row["h1_flags"] = flags
        row["h1_supported"] = bool(flags)
        row["h1_supported_in_original"] = any(abs(row["matrices"][m]["metrics"][name]["z_original"]) > ZT
                                              for m in MATS for name in H1_METRICS)
        h1.append(row)

# Plausibilitätsprobe gegen den Vorbefund: Rang 137/256 bei Spectral Entropy und Effective Rank für L33/E228
rec_row = next(r for r in h1 if r["name"] == rec["name"])
sanity = {m: {name: rec_row["matrices"][m]["metrics"][name]["rank"] for name in ("effective_rank", "spectral_entropy")} for m in MATS}
sanity = {"expert": rec["name"], "rank_of_256": sanity, "known_rank": 137,
          "reproduced": any(v == 137 for m in MATS for v in sanity[m].values()),
          "note": "Die Definition der Vorstudie liegt nicht vor; geprüft sind die hier beschriebenen Definitionen je Matrix."}

# ----------------------------------------------------------------------------- Geometrie (H4, statischer Teil)
def against_null(values, e, skip_self=False):
    """z-Wert des Experten e gegen alle Experten der Schicht (ohne ihn selbst, wenn skip_self)."""
    keep = torch.ones(len(values), dtype=torch.bool)
    if skip_self:
        keep[e] = False
    pop = values[keep]
    return {"value": float(values[e]), "null_mean": float(pop.mean()), "null_std": float(pop.std()),
            "z": float((values[e] - pop.mean()) / pop.std()), "rank": int((pop > values[e]).sum()) + 1, "of": int(keep.sum())}


geometry = {"reference": rec["name"], "subspaces": {
    "down_full": f"Spaltenraum von W_down (Rang {I}) gegen Spaltenraum von W_down",
    "down_top64": "die 64 stärksten linken Singulärvektoren von W_down, beide Seiten",
    "down_tail": f"linke Singulärvektoren zu den Rängen {TAIL + 1}..{I} von W_down, beide Seiten",
    "write_to_read_top64": f"Schreibraum des Partners (Top-64 von W_down) gegen Leseraum von {rec['name']} (Top-64 Zeilenraum von [W_gate; W_up])",
    "router_capture": f"Anteil der Router-Zeile von {rec['name']} im Spaltenraum von W_down des Partners (Norm der Projektion)",
}, "pairs": []}
for t in tgts[1:]:
    L, e = t["layer"], t["expert"]
    pair = {"partner": t["name"], "role": t["role"], "principal_cosines": {}}
    for k, vals in geom[L].items():
        pair["principal_cosines"][k] = {"cos": vals[e].tolist(), "null_mean_cos": vals.mean(0).tolist(),
                                        "cos_theta1": against_null(vals[:, 0], e), "mean_cos": against_null(vals.mean(1), e)}
    pair["router_capture"] = {"full": against_null(capture[L][:, 0], e), "top64": against_null(capture[L][:, 1], e)}
    geometry["pairs"].append(pair)
geometry["within_layer_reference"] = {
    k: {"null_mean_cos": vals[torch.arange(E) != rec["expert"]].mean(0).tolist()} for k, vals in geom[rec["layer"]].items()}

names = [t["name"] for t in tgts]
rows = torch.stack([routers[t["layer"]][t["expert"]] for t in tgts])
router = {"targets": names, "cosine": (rows @ rows.T).tolist(), "against_layer": []}
for a, ta in enumerate(tgts):
    for b, tb in enumerate(tgts):
        if a != b:
            same = ta["layer"] == tb["layer"]
            cos = routers[tb["layer"]] @ rows[a]
            router["against_layer"].append(dict(against_null(cos, tb["expert"], skip_self=False) if not same else
                                                against_null(torch.cat([cos[:ta["expert"]], cos[ta["expert"] + 1:]]),
                                                             tb["expert"] - (tb["expert"] > ta["expert"])),
                                                row=ta["name"], partner=tb["name"], partner_layer=tb["layer"]))

# ----------------------------------------------------------------------------- Dateien
stamp = C.stamp_now()
os.makedirs(C.RESULTS, exist_ok=True)
npz = os.path.join(C.RESULTS, f"phase1_{stamp}_spectra.npz")
arrays = {}
for layer in layers:
    arrays[f"sigma_fp8_L{layer}"] = spectra[layer].numpy().astype(np.float32)
    arrays[f"sigma_original_L{layer}"] = spectra_orig[layer].numpy().astype(np.float32)
    for k, vals in geom[layer].items():
        arrays[f"cos_{k}_L{layer}"] = vals.numpy().astype(np.float32)
np.savez_compressed(npz, **arrays)
with open(npz, "rb") as f:
    npz_sha = hashlib.sha256(f.read()).hexdigest()

plt = C.pyplot()
x = np.arange(1, I + 1)
plots = []
for row in h1:
    L = row["name"].split("_")[0][1:]
    fig, axes = plt.subplots(1, 3, figsize=(12.5, 3.9), sharey=False)
    for ax, m in zip(axes, MATS):
        band = np.array(out_layers[L]["percentile_band"][m]["sigma"])
        ax.fill_between(x, band[0], band[4], color=C.INK["band_outer"], label=f"{E} Experten der Schicht, 5–95 %", linewidth=0)
        ax.fill_between(x, band[1], band[3], color=C.INK["band_inner"], label="25–75 %", linewidth=0)
        ax.plot(x, band[2], color=C.INK["median"], linewidth=1.2, label="Median")
        ax.plot(x, row["matrices"][m]["sigma"], color=C.INK["blue"], linewidth=2.6, label=f"{row['name']}, FP8 dequantisiert")
        ax.plot(x, row["matrices"][m]["sigma_original_bf16"], color=C.INK["orange"], linewidth=1.1, linestyle=(0, (1, 2)),
                label=f"{row['name']}, bf16-Original (deckungsgleich)")
        for r in cfg["tail_ranks"]:
            ax.axvline(r, color=C.INK["muted"], linewidth=0.7, linestyle=(0, (2, 3)))
            ax.annotate(f"Rang {r}", (r, 0.02), xycoords=("data", "axes fraction"), fontsize=7, color=C.INK["muted"],
                        ha="right", va="bottom", rotation=90, xytext=(-2, 0), textcoords="offset points")
        ax.set_xscale("log"); ax.set_yscale("log")
        ax.set_title(f"W_{m}")
        ax.set_xlabel("Rang i")
        mt = row["matrices"][m]["metrics"]
        ax.text(0.03, 0.05, f"Tail-Energie ab 129: {mt['tail_energy_ratio_128']['value']:.3f} (z {mt['tail_energy_ratio_128']['z']:+.2f})\n"
                            f"Potenzgesetz α: {mt['tail_powerlaw_alpha']['value']:.3f} (z {mt['tail_powerlaw_alpha']['z']:+.2f})",
                transform=ax.transAxes, fontsize=7.5, color=C.INK["text"], va="bottom")
    axes[0].set_ylabel("Singulärwert σ_i")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=5, bbox_to_anchor=(0.5, 1.02), fontsize=8)
    fig.suptitle(f"Singulärwerte von {row['name']} ({row['role']}) gegen alle Experten der Schicht", x=0.01, ha="left", y=1.1, fontsize=11, fontweight="bold")
    p = os.path.join(C.RESULTS, f"phase1_{stamp}_spectrum_{row['name']}.png")
    fig.savefig(p); plt.close(fig); plots.append(os.path.basename(p))

fig, ax = plt.subplots(figsize=(8.2, 5.2))
ylabels, y = [], 0
colors = dict(zip(H1_METRICS, (C.INK["blue"], C.INK["orange"], C.INK["aqua"])))
markers = dict(zip(H1_METRICS, ("o", "s", "D")))
for row in h1:
    for m in MATS:
        for name in H1_METRICS:
            mt = row["matrices"][m]["metrics"][name]
            ax.scatter(mt["z"], y, s=46, color=colors[name], marker=markers[name], edgecolor="white", linewidth=1.2, zorder=3,
                       label=name if y == 0 else None)
            ax.scatter(mt["z_original"], y, s=46, facecolor="none", edgecolor=colors[name], marker=markers[name], linewidth=1.1, zorder=2,
                       label=f"{name} (bf16-Original)" if y == 0 else None)
        ylabels.append(f"{row['name']}  W_{m}")
        y += 1
    y += 0.6
    ylabels.append("")
ticks = [i for i, lab in zip(np.cumsum([1.0 if lab else 0.6 for lab in ylabels]) - 1, ylabels) if lab]
pos, cur = [], 0.0
for lab in ylabels:
    if lab:
        pos.append(cur); cur += 1
    else:
        cur += 0.6
ax.set_yticks(pos, [lab for lab in ylabels if lab])
ax.invert_yaxis()
for s in (-ZT, ZT):
    ax.axvline(s, color=C.INK["muted"], linewidth=0.9, linestyle=(0, (4, 3)))
ax.axvline(0, color=C.INK["muted"], linewidth=0.6)
ax.annotate(f"|z| = {ZT}", (ZT, 0.0), xycoords=("data", "axes fraction"), fontsize=7.5, color=C.INK["muted"], ha="right", va="bottom",
            xytext=(-3, 3), textcoords="offset points")
lim = max(ZT + 0.5, max(abs(v) for v in ax.get_xlim()))
ax.set_xlim(-lim, lim)
ax.set_xlabel("z-Wert innerhalb der Schicht (256 Experten)")
ax.set_title("H1: Tail-Kennzahlen der Ziel-Experten", pad=28)
ax.legend(loc="upper center", ncol=3, bbox_to_anchor=(0.45, 1.09), fontsize=7.5, handletextpad=0.2, columnspacing=1.0)
ax.grid(axis="y", visible=False)
p = os.path.join(C.RESULTS, f"phase1_{stamp}_h1_zscores.png")
fig.savefig(p); plt.close(fig); plots.append(os.path.basename(p))

fig, axes = plt.subplots(1, len(geometry["pairs"]), figsize=(12.5, 3.6), sharey=True)
k = np.arange(1, N_ANG + 1)
for ax, pair in zip(axes, geometry["pairs"]):
    L = int(pair["partner"].split("_")[0][1:])
    for key, color, label in (("down_top64", C.INK["blue"], "Top-64"), ("down_tail", C.INK["orange"], f"Tail ({TAIL + 1}–{I})")):
        vals = geom[L][key].numpy()
        ax.fill_between(k, np.quantile(vals, 0.05, 0), np.quantile(vals, 0.95, 0), color=color, alpha=0.16, linewidth=0,
                        label=f"{label}: alle {E} Experten, 5–95 %")
        ax.plot(k, pair["principal_cosines"][key]["cos"], color=color, marker="o", markersize=3.5, label=f"{label}: Ziel-Experte")
    ax.set_title(f"{rec['name']} ↔ {pair['partner']}")
    ax.set_xlabel("Hauptwinkel k")
axes[0].set_ylabel("cos θ_k")
handles, labels = axes[0].get_legend_handles_labels()
fig.legend(handles, labels, loc="upper center", ncol=4, bbox_to_anchor=(0.5, 1.08), fontsize=8)
p = os.path.join(C.RESULTS, f"phase1_{stamp}_principal_angles.png")
fig.savefig(p); plt.close(fig); plots.append(os.path.basename(p))

path, _ = C.write_result(1, cfg, digest, {
    "status": "ok",
    "precondition": os.path.basename(phase0_path),
    "weights": "FP8 mal Blockskala in float64, ohne Rundung auf bf16",
    "tensor_shapes": shapes,
    "definitions": {
        "stable_rank": "sum(sigma^2) / sigma_1^2",
        "effective_rank": "exp(Entropie von sigma / sum(sigma))",
        "spectral_entropy": "Entropie von sigma^2 / sum(sigma^2)",
        "tail_energy_ratio_128": "sum_{i=129..512} sigma_i^2 / sum_{i=1..512} sigma_i^2",
        "tail_energy_ratio_256": "sum_{i=257..512} sigma_i^2 / sum_{i=1..512} sigma_i^2",
        "tail_powerlaw_alpha": f"negative Steigung von log sigma_i gegen log i für i in [{LO}, {HI}]",
        "z": "exakt über alle 256 Experten der Schicht (ddof = 0)", "rank": "1 = größter Wert",
    },
    "metric_names": list(METRICS),
    "layers": out_layers,
    "targets": h1,
    "h1": {"criterion": f"|z| > {ZT} bei tail_energy_ratio_128, tail_energy_ratio_256 oder tail_powerlaw_alpha in W_gate, W_up oder W_down",
           "tests_per_expert": 9, "base_rate_per_layer": base_rate,
           "supported": {r["name"]: r["h1_supported"] for r in h1},
           "supported_in_original": {r["name"]: r["h1_supported_in_original"] for r in h1}},
    "sanity_known_rank_137": sanity,
    "geometry": geometry,
    "router_cosine": router,
    "raw_spectra": {"file": os.path.basename(npz), "sha256": npz_sha,
                    "content": "sigma_fp8_L<l> und sigma_original_L<l>: [256 Experten, 3 Matrizen (gate, up, down), 512]; cos_<Variante>_L<l>: [256, 16]"},
    "plots": plots,
}, stamp)
print("geschrieben:", path)
for r in h1:
    print(r["name"], "H1:", r["h1_supported"], [(f["matrix"], f["metric"], round(f["z"], 2)) for f in r["h1_flags"]])
print("Rang 137:", sanity)
