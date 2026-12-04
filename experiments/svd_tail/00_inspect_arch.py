"""Phase 0: Aufbau und Tensor-Namen prüfen, bevor irgendetwas gerechnet wird.

Gelesen werden nur config.json, der Index und die Kopfzeilen der .safetensors-Dateien (Bereichsanfragen);
dazu drei Matrizen eines Experten (je 1 MB) und ihr Gegenstück im bf16-Original, um die Regel der
Dequantisierung zu prüfen. Jede Abweichung bricht ab.
"""
import sys

import torch

import common as C

cfg, digest = C.load_config(sys.argv[1] if len(sys.argv) > 1 else None)
tgts = C.targets(cfg)
layers = C.target_layers(cfg)
assert all(l % 4 != 3 for l in [21, 24, 30, 33])
assert all(l % 4 != 3 for l in layers), f"Ziel-Layer {layers}: nicht alle sind Gated-DeltaNet-Layer"

ckpt = C.Checkpoint(cfg["model_id"], cfg["revision"])
hf = ckpt.json("config.json")
tc = hf["text_config"]

# --- Eckdaten des Dossiers gegen config.json
expected = {
    "architectures": (hf["architectures"], ["Qwen3_5MoeForConditionalGeneration"]),
    "num_hidden_layers": (tc["num_hidden_layers"], 40),
    "full_attention_layers": ([i for i, t in enumerate(tc["layer_types"]) if t == "full_attention"], list(range(3, 40, 4))),
    "linear_attention_layers": (sum(t == "linear_attention" for t in tc["layer_types"]), 30),
    "hidden_size": (tc["hidden_size"], 2048),
    "vocab_size": (tc["vocab_size"], 248320),
    "tie_word_embeddings": (tc["tie_word_embeddings"], False),
    "linear_num_value_heads": (tc["linear_num_value_heads"], 32),
    "linear_num_key_heads": (tc["linear_num_key_heads"], 16),
    "linear_key_head_dim": (tc["linear_key_head_dim"], 128),
    "linear_value_head_dim": (tc["linear_value_head_dim"], 128),
    "linear_conv_kernel_dim": (tc["linear_conv_kernel_dim"], 4),
    "num_experts": (tc["num_experts"], 256),
    "num_experts_per_tok": (tc["num_experts_per_tok"], 8),
    "moe_intermediate_size": (tc["moe_intermediate_size"], 512),
    "shared_expert_intermediate_size": (tc["shared_expert_intermediate_size"], 512),
    "quantization": ((hf["quantization_config"]["quant_method"], hf["quantization_config"]["fmt"]), ("fp8", "e4m3")),
}
facts = {k: {"found": found, "expected": want, "ok": found == want or list(found) == list(want)}
         for k, (found, want) in expected.items()}
bad = [k for k, v in facts.items() if not v["ok"]]
if bad:
    raise RuntimeError(f"Eckdaten weichen ab: { {k: facts[k] for k in bad} }")
H, I, E = tc["hidden_size"], tc["moe_intermediate_size"], tc["num_experts"]
QKV = 2 * tc["linear_num_key_heads"] * tc["linear_key_head_dim"] + tc["linear_num_value_heads"] * tc["linear_value_head_dim"]
VDIM = tc["linear_num_value_heads"] * tc["linear_value_head_dim"]

# --- exakte Tensor-Keys der Ziel-Layer (nur Kopfzeilen)
def want_keys(layer):
    p = f"{C.PREFIX}layers.{layer}."
    w = {
        p + "input_layernorm.weight": ("BF16", [H]),
        p + "post_attention_layernorm.weight": ("BF16", [H]),
        p + "linear_attn.in_proj_qkv.weight": ("F8_E4M3", [QKV, H]),
        p + "linear_attn.in_proj_z.weight": ("F8_E4M3", [VDIM, H]),
        p + "linear_attn.in_proj_a.weight": ("BF16", [tc["linear_num_value_heads"], H]),
        p + "linear_attn.in_proj_b.weight": ("BF16", [tc["linear_num_value_heads"], H]),
        p + "linear_attn.conv1d.weight": ("BF16", [QKV, 1, tc["linear_conv_kernel_dim"]]),
        p + "linear_attn.A_log": ("BF16", [tc["linear_num_value_heads"]]),
        p + "linear_attn.dt_bias": ("BF16", [tc["linear_num_value_heads"]]),
        p + "linear_attn.norm.weight": ("BF16", [tc["linear_value_head_dim"]]),
        p + "linear_attn.out_proj.weight": ("F8_E4M3", [H, VDIM]),
        p + "mlp.gate.weight": ("BF16", [E, H]),
        p + "mlp.shared_expert_gate.weight": ("BF16", [1, H]),
    }
    for owner in [f"mlp.experts.{e}" for e in range(E)] + ["mlp.shared_expert"]:
        w[p + f"{owner}.gate_proj.weight"] = ("F8_E4M3", [I, H])
        w[p + f"{owner}.up_proj.weight"] = ("F8_E4M3", [I, H])
        w[p + f"{owner}.down_proj.weight"] = ("F8_E4M3", [H, I])
    for k, (dt, shape) in list(w.items()):
        if dt == "F8_E4M3":
            w[k + "_scale_inv"] = ("BF16", [shape[0] // 128, shape[1] // 128])
    return w


keys = {}
for layer in layers:
    file = f"layers-{layer}.safetensors"
    header, _ = ckpt.header(file)
    want = want_keys(layer)
    missing = sorted(set(want) - set(header))
    extra = sorted(set(header) - set(want))
    if missing or extra:
        raise KeyError(f"{file}: fehlend {missing[:5]} | unerwartet {extra[:5]}")
    for k, (dt, shape) in want.items():
        if header[k]["dtype"] != dt or header[k]["shape"] != shape:
            raise ValueError(f"{k}: {header[k]['dtype']} {header[k]['shape']} statt {dt} {shape}")
        if ckpt.weight_map.get(k) != file:
            raise KeyError(f"{k}: Index nennt {ckpt.weight_map.get(k)} statt {file}")
    if any(".self_attn." in k or k.endswith(("q_proj.weight", "k_proj.weight", "v_proj.weight")) for k in header):
        raise RuntimeError(f"{file}: Attention-Projektionen in einem DeltaNet-Layer")
    keep = [k for k in want if ".mlp.experts." not in k]
    for t in tgts:
        if t["layer"] == layer:
            keep += [k for k in want if f".mlp.experts.{t['expert']}." in k]
    keys[str(layer)] = {"file": file, "tensors_total": len(header),
                        "verified": {k: {"dtype": header[k]["dtype"], "shape": header[k]["shape"]} for k in sorted(keep)}}
    print(f"L{layer}: {len(header)} Tensoren, Namen, Formen und Dtypes stimmen ({file})")

for t in tgts:
    if not 0 <= t["expert"] < E:
        raise ValueError(f"{t['name']}: Experte außerhalb 0..{E - 1}")
    if t["lead_neuron"] is not None and not 0 <= t["lead_neuron"] < I:
        raise ValueError(f"{t['name']}: Leit-Neuron {t['lead_neuron']} außerhalb 0..{I - 1}")

# --- Namen gegen das Modul aus transformers (ohne Speicher: Gerät "meta")
from transformers import AutoConfig
from transformers.models.qwen3_5_moe.modeling_qwen3_5_moe import Qwen3_5MoeDecoderLayer

ckpt.local("config.json")
tcfg = AutoConfig.from_pretrained(ckpt.dir).text_config
with torch.device("meta"):
    skel = Qwen3_5MoeDecoderLayer(tcfg, layers[0])
module = {n: list(p.shape) for n, p in skel.named_parameters()}
if module.pop("mlp.experts.gate_up_proj") != [E, 2 * I, H] or module.pop("mlp.experts.down_proj") != [E, H, I]:
    raise RuntimeError("transformers führt die Experten nicht als gate_up_proj [E,2I,H] und down_proj [E,H,I]")
p = f"{C.PREFIX}layers.{layers[0]}."
plain = {k[len(p):]: v[1] for k, v in want_keys(layers[0]).items() if ".mlp.experts." not in k and not k.endswith("_scale_inv")}
if plain != module:
    raise RuntimeError(f"Modul und Checkpoint nennen verschiedene Gewichte: {sorted(set(plain) ^ set(module))[:6]}")
print("Modul aus transformers: Namen und Formen passen zum Checkpoint (Experten verschmolzen als gate_up_proj)")

# --- Regel der Dequantisierung gegen das bf16-Original (ein Experte, Bereichsanfragen)
orig = C.Checkpoint(cfg["original_model_id"], cfg["original_revision"])
t0 = tgts[0]
gu = orig.remote(f"{C.PREFIX}layers.{t0['layer']}.mlp.experts.gate_up_proj", t0["expert"]).double()
ref = {"gate": gu[:I], "up": gu[I:],
       "down": orig.remote(f"{C.PREFIX}layers.{t0['layer']}.mlp.experts.down_proj", t0["expert"]).double()}
dequant = {}
for m, k in C.expert_keys(t0["layer"], t0["expert"]).items():
    w = C.dequant(ckpt.remote(k), ckpt.remote(k + "_scale_inv"))
    err = float((w - ref[m]).norm() / ref[m].norm())
    dequant[m] = {"rel_frobenius_error_vs_bf16_original": err}
    if not err < 0.05:
        raise RuntimeError(f"Dequantisierung {t0['name']} {m}: relative Abweichung {err:.3f} zum Original")
    print(f"Dequantisierung {t0['name']} {m}: FP8 mal Blockskala weicht {err:.4f} (Frobenius, relativ) vom bf16-Original ab")

path, _ = C.write_result(0, cfg, digest, {
    "status": "ok",
    "architecture": facts,
    "targets": tgts,
    "target_layers": layers,
    "all_targets_in_deltanet_layers": True,
    "tensor_keys": keys,
    "storage": {"layout": "eine Datei je Schicht (layers-<i>.safetensors), Einbettung/Ausgabe/Endnorm in outside.safetensors",
                "fp8": "F8_E4M3, Gewicht = Wert * weight_scale_inv je 128x128-Block",
                "experts": "einzeln als mlp.experts.<e>.{gate,up,down}_proj.weight; transformers 5: gate_up_proj = [gate; up]"},
    "dequantization_check": dequant,
})
print("geschrieben:", path)
