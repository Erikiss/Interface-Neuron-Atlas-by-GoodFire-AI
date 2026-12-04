"""Gemeinsame Bausteine der vier Phasen: Konfiguration, Zugriff auf den FP8-Checkpoint, Dequantisierung,
schichtweiser Vorwärtslauf und Ergebnisdateien.

Geschrieben gegen transformers 5.26.0 (Modelltyp qwen3_5_moe). Der Checkpoint Qwen/Qwen3.6-35B-A3B-FP8 legt
jede Schicht in eine eigene Datei `layers-<i>.safetensors` und speichert große Matrizen als F8_E4M3 mit einer
Skala je 128x128-Block (`<name>_scale_inv`); das Gewicht ist Wert mal Skala. Experten liegen einzeln vor
(`mlp.experts.<e>.{gate,up,down}_proj.weight`), transformers 5 führt sie verschmolzen als `gate_up_proj`.
"""
import datetime
import glob
import hashlib
import json
import math
import os
import resource
import subprocess
import time
import urllib.request

import torch
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "results")
DTYPES = {"BF16": torch.bfloat16, "F32": torch.float32, "F16": torch.float16, "F8_E4M3": torch.float8_e4m3fn}
PREFIX = "model.language_model."


# ----------------------------------------------------------------------------- Konfiguration und Ergebnisse
def load_config(path=None):
    path = path or os.path.join(HERE, "config.yaml")
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    digest = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()
    return cfg, digest


def targets(cfg):
    """Die fünf Ziel-Experten als Liste von dicts: name, layer, expert, lead_neuron, role."""
    r = cfg["recoding_expert"]
    out = [{"name": f"L{r['layer_idx']}_E{r['expert_id']}", "layer": r["layer_idx"], "expert": r["expert_id"],
            "lead_neuron": None, "role": "recoding"}]
    for n in cfg["neg_kl_experts"]:
        out.append({"name": f"L{n['layer_idx']}_E{n['expert_id']}", "layer": n["layer_idx"], "expert": n["expert_id"],
                    "lead_neuron": n["lead_neuron"], "role": n["role"]})
    return out


def target_layers(cfg):
    return sorted({t["layer"] for t in targets(cfg)})


def _git_commit():
    try:
        return subprocess.run(["git", "-C", HERE, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return None


def write_result(phase, cfg, digest, payload, stamp=None):
    """Schreibt results/phase<phase>_<Zeitstempel>.json und liefert (Pfad, Zeitstempel)."""
    import transformers
    os.makedirs(RESULTS, exist_ok=True)
    stamp = stamp or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    doc = {"phase": phase, "timestamp": stamp, "config_hash": digest, "config": cfg, "git_commit": _git_commit(),
           "versions": {"torch": torch.__version__, "transformers": transformers.__version__}, **payload}
    path = os.path.join(RESULTS, f"phase{phase}_{stamp}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1, allow_nan=False)
    return path, stamp


def require_phase(phase, digest):
    """Vorbedingung: das jüngste Ergebnis der Phase mit demselben Config-Hash und Status ok."""
    paths = sorted(glob.glob(os.path.join(RESULTS, f"phase{phase}_*.json")))
    for path in reversed(paths):
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        if doc.get("config_hash") == digest and doc.get("status") == "ok":
            return doc, path
    raise RuntimeError(f"Vorbedingung fehlt: kein bestandenes Ergebnis von Phase {phase} mit Config-Hash {digest[:12]} in {RESULTS}")


def stamp_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ----------------------------------------------------------------------------- Checkpoint
def _http(url, a=None, b=None, tries=4):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={} if a is None else {"Range": f"bytes={a}-{b}"})
            with urllib.request.urlopen(req, timeout=600) as r:
                return r.read()
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(3 * (k + 1))


class Checkpoint:
    """Ein safetensors-Checkpoint auf dem Hub. Kopfzeilen werden per Bereichsanfrage gelesen, Gewichte aus
    lokalen Dateien unter `model_dir` (fehlende Dateien werden geladen)."""

    def __init__(self, model_id, revision, model_dir=None):
        self.model_id, self.revision = model_id, revision
        base = model_dir or os.environ.get("SVD_TAIL_MODEL_DIR") or os.path.join(HERE, "model_cache")
        self.dir = os.path.join(base, model_id.replace("/", "__"))
        self._headers, self._handles, self._map = {}, {}, None

    def url(self, file):
        return f"https://huggingface.co/{self.model_id}/resolve/{self.revision}/{file}"

    def local(self, file):
        path = os.path.join(self.dir, file)
        if not os.path.exists(path):
            from huggingface_hub import hf_hub_download
            hf_hub_download(self.model_id, file, revision=self.revision, local_dir=self.dir)
        return path

    def json(self, file):
        path = os.path.join(self.dir, file)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        return json.loads(_http(self.url(file)))

    @property
    def weight_map(self):
        if self._map is None:
            self._map = self.json("model.safetensors.index.json")["weight_map"]
        return self._map

    def header(self, file):
        """Kopfzeilen einer .safetensors-Datei: (Einträge, Versatz der Daten). Liest nur die ersten Bytes."""
        if file not in self._headers:
            path = os.path.join(self.dir, file)
            if os.path.exists(path):
                with open(path, "rb") as f:
                    n = int.from_bytes(f.read(8), "little")
                    h = json.loads(f.read(n))
            else:
                n = int.from_bytes(_http(self.url(file), 0, 7), "little")
                h = json.loads(_http(self.url(file), 8, 8 + n - 1))
            h.pop("__metadata__", None)
            self._headers[file] = (h, 8 + n)
        return self._headers[file]

    def info(self, name):
        if name not in self.weight_map:
            raise KeyError(f"Tensor fehlt im Index von {self.model_id}: {name}")
        h, _ = self.header(self.weight_map[name])
        if name not in h:
            raise KeyError(f"Tensor steht im Index, fehlt aber in {self.weight_map[name]}: {name}")
        return h[name]

    def raw(self, name):
        """Der Tensor, wie er gespeichert ist (aus der lokalen Datei)."""
        from safetensors import safe_open
        file = self.weight_map[name] if name in self.weight_map else None
        if file is None:
            raise KeyError(f"Tensor fehlt im Index von {self.model_id}: {name}")
        if file not in self._handles:
            self._handles[file] = safe_open(self.local(file), "pt")
        return self._handles[file].get_tensor(name)

    def remote(self, name, index=None):
        """Der Tensor per Bereichsanfrage, ohne die Datei zu laden; mit index nur dieser Ausschnitt der ersten Achse."""
        info = self.info(name)
        _, base = self.header(self.weight_map[name])
        a, b = info["data_offsets"]
        shape = info["shape"]
        if index is not None:
            per = (b - a) // shape[0]
            a, b, shape = a + index * per, a + (index + 1) * per, shape[1:]
        buf = _http(self.url(self.weight_map[name]), base + a, base + b - 1)
        if len(buf) != b - a:
            raise IOError(f"kurze Antwort für {name}: {len(buf)} statt {b - a} Bytes")
        return torch.frombuffer(bytearray(buf), dtype=DTYPES[info["dtype"]]).reshape(shape)

    def weight(self, name, dtype=torch.float64):
        """Das Gewicht in `dtype`; FP8-Matrizen werden dabei mit ihrer Blockskala dequantisiert."""
        w = self.raw(name)
        scale = name + "_scale_inv"
        if w.dtype == torch.float8_e4m3fn:
            if scale not in self.weight_map:
                raise KeyError(f"FP8-Tensor ohne Skala: {name}")
            return dequant(w, self.raw(scale), dtype)
        return w.to(dtype)

    def close(self):
        self._handles.clear()


def dequant(w, scale_inv, dtype=torch.float64):
    """FP8-Wert mal Skala; die Skala gilt je Block (hier 128x128)."""
    if w.ndim != 2 or scale_inv.ndim != 2:
        raise ValueError(f"Dequantisierung erwartet Matrizen, bekam {tuple(w.shape)} und {tuple(scale_inv.shape)}")
    r0, r1 = w.shape[0] // scale_inv.shape[0], w.shape[1] // scale_inv.shape[1]
    if (r0 * scale_inv.shape[0], r1 * scale_inv.shape[1]) != tuple(w.shape):
        raise ValueError(f"Skala {tuple(scale_inv.shape)} teilt die Matrix {tuple(w.shape)} nicht in gleiche Blöcke")
    return w.to(dtype) * scale_inv.to(dtype).repeat_interleave(r0, 0).repeat_interleave(r1, 1)


def expert_keys(layer, expert):
    p = f"{PREFIX}layers.{layer}.mlp.experts.{expert}."
    return {m: p + f"{m}_proj.weight" for m in ("gate", "up", "down")}


def expert_weights(ckpt, layer, expert, dtype=torch.float64):
    """gate [I,H], up [I,H], down [H,I] eines Experten, dequantisiert."""
    return {m: ckpt.weight(k, dtype) for m, k in expert_keys(layer, expert).items()}


# ----------------------------------------------------------------------------- schichtweiser Vorwärtslauf
def memory_report(device):
    out = {}
    with open("/proc/meminfo") as f:
        mem = {line.split(":")[0]: int(line.split()[1]) for line in f}
    out["ram_total_gib"] = round(mem["MemTotal"] / 2**20, 2)
    out["ram_available_gib"] = round(mem["MemAvailable"] / 2**20, 2)
    out["process_peak_rss_gib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 2)
    if torch.device(device).type == "cuda":
        free, total = torch.cuda.mem_get_info(device)
        out["vram_total_gib"], out["vram_free_gib"] = round(total / 2**30, 2), round(free / 2**30, 2)
        out["vram_allocated_gib"] = round(torch.cuda.memory_allocated(device) / 2**30, 2)
    else:
        out["vram"] = "keine GPU: Lauf auf der CPU"
    return out


class Runner:
    """Rechnet den Textteil Schicht für Schicht: immer nur eine Schicht liegt im Speicher, sie wird auf alle
    Eingaben angewandt und dann durch die nächste ersetzt. Die Schichten sind die Module aus transformers
    (Qwen3_5MoeDecoderLayer); Hooks sitzen also an den echten Modulen.

    Gewichte: FP8 mal Blockskala, gerundet auf `cfg['dtype']` (bf16). Gerechnet wird in float32, auf der GPU wie auf
    der CPU: So hängen die Ergebnisse nicht vom Gerät ab, und Eingriffe lassen sich gegen den Lauf ohne Eingriff prüfen,
    ohne dass bf16-Rundung die Unterschiede überdeckt. Eingaben sind Listen von Tensoren [B, T, H] ohne Auffüllung
    (gleiche Länge je Tensor).
    """

    def __init__(self, ckpt, cfg, device=None, log=print):
        from transformers import AutoConfig, AutoTokenizer
        from transformers.models.qwen3_5_moe import modeling_qwen3_5_moe as M
        self.M, self.ckpt, self.cfg, self.log = M, ckpt, cfg, log
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.weight_dtype = getattr(torch, cfg["dtype"])
        self.dtype = torch.float32
        if self.device.type == "cuda":              # volles float32 auch in der Faltung des DeltaNet (kein TF32)
            torch.backends.cuda.matmul.allow_tf32 = torch.backends.cudnn.allow_tf32 = False
        for f in ("config.json", "tokenizer.json", "tokenizer_config.json", "vocab.json", "merges.txt", "chat_template.jinja"):
            ckpt.local(f)
        self.tok = AutoTokenizer.from_pretrained(ckpt.dir)
        self.tc = AutoConfig.from_pretrained(ckpt.dir).text_config
        self.tc._attn_implementation = "sdpa"
        self.n_layers = self.tc.num_hidden_layers
        self.rotary = M.Qwen3_5MoeTextRotaryEmbedding(config=self.tc).to(self.device)
        self._skeleton = {}
        self._embed = None
        self.memory = [dict(memory_report(self.device), at="start")]
        log(f"Gerät {self.device}, Rechentyp {self.dtype}, Gewichte gerundet auf {self.weight_dtype} | {self.memory[0]}")

    # -- Gewichte
    def _param(self, name):
        return self.ckpt.weight(name, torch.float32).to(self.weight_dtype).to(self.device, self.dtype)

    def embed(self, ids):
        if self._embed is None:
            self._embed = self.ckpt.raw(PREFIX + "embed_tokens.weight")
        return self._embed[ids.cpu()].to(self.device, self.dtype)

    def load_layer(self, i):
        """Baut Schicht i aus dem Checkpoint. Das Gerüst je Schichtart wird wiederverwendet."""
        kind = self.tc.layer_types[i]
        if kind not in self._skeleton:
            first = self.tc.layer_types.index(kind)
            with torch.no_grad(), torch.device("meta"):
                skel = self.M.Qwen3_5MoeDecoderLayer(self.tc, first)
            if self._skeleton:                      # der MoE-Block (der große Teil) wird zwischen den Schichtarten geteilt
                skel.mlp = next(iter(self._skeleton.values())).mlp
            for n, p in list(skel.named_parameters()):
                if p.is_meta:
                    owner = skel.get_submodule(n.rpartition(".")[0])
                    setattr(owner, n.rpartition(".")[2], torch.nn.Parameter(
                        torch.empty(p.shape, dtype=self.dtype, device=self.device), requires_grad=False))
            self._skeleton[kind] = skel.eval()
        layer = self._skeleton[kind]
        mixer = layer.linear_attn if kind == "linear_attention" else layer.self_attn
        mixer.layer_idx = i
        pre = f"{PREFIX}layers.{i}."
        file = f"layers-{i}.safetensors"
        header, _ = self.ckpt.header(file)
        params = dict(layer.named_parameters())
        I = self.tc.moe_intermediate_size
        filled, experts = set(), set()
        with torch.no_grad():
            for key in header:
                if key.endswith("_scale_inv"):
                    continue
                if not key.startswith(pre):
                    raise KeyError(f"{file}: fremder Tensor {key}")
                name = key[len(pre):]
                w = self._param(key)
                parts = name.split(".")
                if name.startswith("mlp.experts."):
                    e, mat = int(parts[2]), parts[3]
                    if mat == "down_proj":
                        layer.mlp.experts.down_proj[e].copy_(w)
                    elif mat in ("gate_proj", "up_proj"):
                        rows = slice(0, I) if mat == "gate_proj" else slice(I, 2 * I)
                        layer.mlp.experts.gate_up_proj[e, rows].copy_(w)
                    else:
                        raise KeyError(f"{file}: unbekannte Expertenmatrix {key}")
                    experts.add((e, mat))
                else:
                    if name not in params:
                        raise KeyError(f"{file}: Tensor {key} hat kein Gegenstück im Modul")
                    if tuple(params[name].shape) != tuple(w.shape):
                        raise ValueError(f"{key}: Form {tuple(w.shape)} statt {tuple(params[name].shape)}")
                    params[name].copy_(w)
                    filled.add(name)
        want = set(params) - {"mlp.experts.gate_up_proj", "mlp.experts.down_proj"}
        if filled != want:
            raise KeyError(f"Schicht {i}: nicht gefüllt {sorted(want - filled)[:5]}")
        if len(experts) != 3 * self.tc.num_experts:
            raise KeyError(f"Schicht {i}: {len(experts)} Expertenmatrizen statt {3 * self.tc.num_experts}")
        self.ckpt.close()                           # Datei der Schicht wieder freigeben
        return layer

    # -- Rechnung
    def tokens(self, text):
        return self.tok.encode(text, add_special_tokens=False)

    def _kwargs(self, h, kind):
        B, T, _ = h.shape
        pos = torch.arange(T, device=h.device).view(1, 1, -1).expand(4, B, -1)
        mask_fn = self.M.create_causal_mask if kind == "full_attention" else self.M.create_recurrent_attention_mask
        return {"position_embeddings": self.rotary(h, pos[1:]), "position_ids": pos[0],
                "attention_mask": mask_fn(config=self.tc, inputs_embeds=h, attention_mask=None, cache=None, position_ids=pos[0])}

    def apply(self, layer, i, h):
        out = layer(h, **self._kwargs(h, self.tc.layer_types[i]))
        if not torch.isfinite(out).all():
            raise FloatingPointError(f"NaN oder Inf im Ausgang von Schicht {i}")
        return out

    def run(self, hs, start, stop, hooks=None):
        """Wendet die Schichten start..stop-1 auf alle Tensoren in hs an (in place). hooks(i, layer) meldet
        Hooks an und liefert ihre Handles; self.batch ist der Index des gerade gerechneten Tensors."""
        with torch.inference_mode():
            for i in range(start, stop):
                t0 = time.time()
                layer = self.load_layer(i)
                self.layer, self.loaded = i, layer
                t1 = time.time()
                handles = hooks(i, layer) if hooks else []
                try:
                    for b in range(len(hs)):
                        self.batch = b
                        hs[b] = self.apply(layer, i, hs[b])
                finally:
                    for hd in handles:
                        hd.remove()
                self.log(f"Schicht {i:2d} ({self.tc.layer_types[i][:6]}): laden {t1 - t0:.1f}s, rechnen {time.time() - t1:.1f}s")
        return hs

    def logits(self, h):
        """Endnorm und Ausgabematrix für Zeilen h [N, H] -> Logits [N, V] (float32, auf der CPU)."""
        if not hasattr(self, "_head"):
            self._norm_w = self.ckpt.raw(PREFIX + "norm.weight").to(self.device, torch.float32)
            self._head = self.ckpt.raw("lm_head.weight").to(self.device, self.dtype)
            self._embed = None
        with torch.inference_mode():
            x = h.to(self.device, torch.float32)
            x = x * torch.rsqrt(x.pow(2).mean(-1, keepdim=True) + self.tc.rms_norm_eps) * (1.0 + self._norm_w)
            out = (x.to(self.dtype) @ self._head.T).float().cpu()
        if not torch.isfinite(out).all():
            raise FloatingPointError("NaN oder Inf in den Logits")
        return out


def length_batches(seqs, max_tokens=4096):
    """Gruppiert Token-Listen gleicher Länge zu Tensoren [B, T]; liefert (Liste von Indexlisten, Liste von Tensoren)."""
    by_len = {}
    for k, s in enumerate(seqs):
        by_len.setdefault(len(s), []).append(k)
    groups, tensors = [], []
    for T in sorted(by_len):
        ks = by_len[T]
        step = max(1, max_tokens // T)
        for c in range(0, len(ks), step):
            part = ks[c:c + step]
            groups.append(part)
            tensors.append(torch.tensor([seqs[k] for k in part], dtype=torch.long))
    return groups, tensors


# ----------------------------------------------------------------------------- Experten und Eingriffe
def expert_out(w, x, act=torch.nn.functional.silu):
    """Ausgabe eines SwiGLU-Experten mit w = (gate [I,H], up [I,H], down [H,I]) für Zeilen x [N,H]."""
    gate, up, down = w
    return (act(x @ gate.T) * (x @ up.T)) @ down.T


def svd_parts(w):
    """U, S, Vh einer Gewichtsmatrix in float64."""
    return torch.linalg.svd(w.double(), full_matrices=False)


def truncate(parts, rank):
    """Behält die größten `rank` Singulärwerte, setzt die übrigen auf null."""
    U, S, Vh = parts
    return (U[:, :rank] * S[:rank]) @ Vh[:rank]


def damp_top(parts, energy):
    """Dämpft die größten Singulärwerte gleichmäßig, bis `energy` (Summe sigma^2) entfernt ist. Begonnen wird mit
    den obersten 16; reicht ihre Energie nicht, wird die Zahl verdoppelt. Liefert (Matrix, Anzahl, Faktor)."""
    U, S, Vh = parts
    m = 16
    while float((S[:m] ** 2).sum()) < energy and m < len(S):
        m *= 2
    top = float((S[:m] ** 2).sum())
    if top < energy:
        raise ValueError("zu entfernende Energie übersteigt die Energie der Matrix")
    factor = math.sqrt(max(0.0, 1.0 - energy / top))
    S2 = S.clone()
    S2[:m] *= factor
    return (U * S2) @ Vh, m, factor


FP8 = {"e4m3": (torch.float8_e4m3fn, 448.0), "e5m2": (torch.float8_e5m2, 57344.0)}


def fq_fp8(w, fmt, dim=None, block=None):
    """Fake-Quantisierung nach FP8: Skala aus dem größten Betrag (gesamt, je Zeile mit dim=1 oder je Block),
    Rundung auf das FP8-Raster, zurück in den Ausgangstyp."""
    dtype, fmax = FP8[fmt]
    if block:
        r, c = w.shape[0] // block, w.shape[1] // block
        amax = w.abs().reshape(r, block, c, block).amax(dim=(1, 3)).repeat_interleave(block, 0).repeat_interleave(block, 1)
    else:
        amax = w.abs().amax() if dim is None else w.abs().amax(dim=dim, keepdim=True)
    scale = (amax / fmax).clamp_min(1e-30)
    return (w / scale).to(dtype).to(w.dtype) * scale


def fq_int(w, bits, dim=None):
    """Symmetrische Ganzzahl-Quantisierung mit 2^(bits-1)-1 Stufen je Vorzeichen; Skala gesamt oder je Zeile (dim=1)."""
    qmax = 2 ** (bits - 1) - 1
    amax = w.abs().amax() if dim is None else w.abs().amax(dim=dim, keepdim=True)
    scale = (amax / qmax).clamp_min(1e-30)
    return (w / scale).round().clamp(-qmax, qmax) * scale


def silhouette(vectors, labels):
    """Mittlerer Silhouettenwert mit Kosinus-Abstand; Vektoren ohne zweiten Vertreter ihrer Klasse zählen nicht."""
    X = torch.nn.functional.normalize(vectors.double(), dim=1)
    D = 1 - X @ X.T
    uniq = sorted(set(labels))
    masks = {c: torch.tensor([lab == c for lab in labels]) for c in uniq}
    vals = []
    for i, c in enumerate(labels):
        n = int(masks[c].sum())
        if n < 2:
            continue
        a = float(D[i][masks[c]].sum() / (n - 1))
        b = min(float(D[i][masks[o]].mean()) for o in uniq if o != c)
        vals.append((b - a) / max(a, b))
    return sum(vals) / len(vals)


def centroids(vectors, labels):
    uniq = sorted(set(labels))
    return uniq, torch.stack([vectors[torch.tensor([lab == c for lab in labels])].double().mean(0) for c in uniq])


def lookup_scores(vectors, labels, dots):
    """S_lookup: Silhouettenwert der Vektoren nach Buchstabe (Kosinus-Abstand).
    S_add: R² eines additiven 6-Punkt-Modells für die Buchstaben-Zentroide, je Buchstabe aus den übrigen vorhergesagt
    (negativ heißt: schlechter als der Mittelwert der übrigen Zentroide)."""
    uniq, cent = centroids(vectors, labels)
    feats = torch.tensor([[1.0] + [float(str(d) in dots[c]) for d in range(1, 7)] for c in uniq], dtype=torch.float64)
    sse = sst = 0.0
    for i in range(len(uniq)):
        keep = torch.arange(len(uniq)) != i
        coef = torch.linalg.lstsq(feats[keep], cent[keep]).solution
        sse += float((cent[i] - feats[i] @ coef).pow(2).sum())
        sst += float((cent[i] - cent[keep].mean(0)).pow(2).sum())
    fit = feats @ torch.linalg.lstsq(feats, cent).solution
    return {"n_vectors": len(labels), "n_letters": len(uniq), "S_lookup": silhouette(vectors, labels), "S_add": 1 - sse / sst,
            "additive_r2_in_sample": float(1 - (cent - fit).pow(2).sum() / (cent - cent.mean(0)).pow(2).sum()),
            "loo_centroid_accuracy": loo_centroid_accuracy(vectors, labels), "chance": 1 / len(uniq)}


def nearest(vectors, cent):
    """Index des nächsten Zentroids (Kosinus) je Vektor."""
    return (torch.nn.functional.normalize(vectors.double(), dim=1) @ torch.nn.functional.normalize(cent.double(), dim=1).T).argmax(1)


def loo_centroid_accuracy(vectors, labels):
    """Anteil der Vektoren, deren nächster Zentroid (Kosinus) der ihres Buchstabens ist. Der Vektor selbst ist aus
    seinem Zentroid herausgenommen; Buchstaben mit nur einem Vertreter zählen nicht."""
    uniq = sorted(set(labels))
    idx = torch.tensor([uniq.index(lab) for lab in labels])
    onehot = torch.nn.functional.one_hot(idx, len(uniq)).double()
    v = vectors.double()
    sums, counts = onehot.T @ v, onehot.sum(0)
    hit = n = 0
    for i in range(len(labels)):
        if counts[idx[i]] < 2:
            continue
        cent = sums / counts[:, None]
        cent[idx[i]] = (sums[idx[i]] - v[i]) / (counts[idx[i]] - 1)
        hit += int(nearest(v[i:i + 1], cent)) == int(idx[i])
        n += 1
    return hit / n


def sign_test(lost, gained):
    """Zweiseitiger exakter Vorzeichentest (McNemar) für gepaarte Treffer: p-Wert unter der Annahme, dass ein Eintrag
    ebenso leicht verloren geht wie hinzukommt."""
    n, k = lost + gained, min(lost, gained)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n) if n else 1.0


# ----------------------------------------------------------------------------- Verhalten an den Soll-Stellen
def levenshtein(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def score(tok, logits, gold_ids, answer):
    """Kennzahlen eines Eintrags aus den Logits an seinen Soll-Stellen [n, V] (teacher forcing).

    exact: jedes wahrscheinlichste Token ist das Soll-Token, also ist die gierige Ausgabe genau die Soll-Ausgabe.
    cer: Editierabstand zwischen der Zeichenkette der wahrscheinlichsten Token (ohne Endmarke) und der Soll-Antwort,
    geteilt durch deren Länge. entropy: mittlere Entropie der Verteilung des nächsten Tokens in nat."""
    logp = torch.log_softmax(logits.float(), dim=-1)
    pred = logp.argmax(-1).tolist()
    gold = torch.tensor(gold_ids)
    hit = [p == g for p, g in zip(pred, gold_ids)]
    text = tok.decode(pred[:-1])
    return {"exact": all(hit), "token_accuracy": sum(hit) / len(hit), "first_error": hit.index(False) if not all(hit) else None,
            "cer": levenshtein(text, answer) / max(1, len(answer)), "entropy": float(-(logp.exp() * logp).sum(-1).mean()),
            "gold_logprob": float(logp[torch.arange(len(gold_ids)), gold].mean()), "pred_ids": pred, "pred_text": text}


def summarize(rows):
    """Mittelwerte über Einträge: Exact-Match-Accuracy, Token-Accuracy, CER, mittlere Token-Entropie."""
    n = len(rows)
    return {"n": n, "exact_match": sum(r["exact"] for r in rows) / n, "token_accuracy": sum(r["token_accuracy"] for r in rows) / n,
            "cer": sum(r["cer"] for r in rows) / n, "mean_token_entropy": sum(r["entropy"] for r in rows) / n,
            "gold_logprob": sum(r["gold_logprob"] for r in rows) / n}


# ----------------------------------------------------------------------------- Abbildungen
INK = {"blue": "#257de0", "orange": "#f47230", "aqua": "#00b894", "violet": "#6a4ce2", "text": "#191919",
       "muted": "#666666", "grid": "#e6e6e6", "band_outer": "#e9e9e9", "band_inner": "#cfcfcf", "median": "#8a8a8a"}


def pyplot():
    """matplotlib ohne Bildschirm, mit zurückhaltenden Achsen und Gittern."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "figure.dpi": 160, "savefig.bbox": "tight", "font.size": 9, "axes.titlesize": 10, "axes.titleweight": "bold",
        "axes.titlelocation": "left", "axes.edgecolor": INK["muted"], "axes.labelcolor": INK["muted"],
        "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": INK["grid"],
        "grid.linewidth": 0.6, "xtick.color": INK["muted"], "ytick.color": INK["muted"], "text.color": INK["text"],
        "lines.linewidth": 2, "legend.frameon": False, "axes.axisbelow": True,
    })
    return plt
