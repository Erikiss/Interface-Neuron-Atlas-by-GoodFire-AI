"""Prompt-Suites der Phasen 2 und 3. Alles wird deterministisch aus festen Listen, dem Seed der Konfiguration und
dem Fon-/Englisch-Text der Allgemeinen Erklärung der Menschenrechte (data/udhr_fon_eng.json) gebaut.

Ein Eintrag: id, suite, group, prompt (vollständiger Text, bei Aufgaben mit Chat-Template und enable_thinking=False),
target (Soll-Ausgabe einschließlich <|im_end|>, sonst None) und meta. Aufgaben werden mit vorgegebener Soll-Ausgabe
gerechnet (teacher forcing): Die gierige Ausgabe des Modells ist genau dann die Soll-Ausgabe, wenn an jeder Stelle
das wahrscheinlichste Token das Soll-Token ist.

Die Prompts der Vorstudien (B2_b64_decode_neg, C1_coupled_bug_neg, Braille-Protokoll) liegen nicht im Repository;
die Suite neg_kl_and_b2_triggers ist ihnen nachgebaut und übernimmt nur die Namen.
"""
import base64
import collections
import json
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
END = "<|im_end|>"

# Braille-Punkte der Buchstaben (englische Basisschrift); Unicode: U+2800 + Summe 2^(Punkt-1)
DOTS = {"a": "1", "b": "12", "c": "14", "d": "145", "e": "15", "f": "124", "g": "1245", "h": "125", "i": "24", "j": "245",
        "k": "13", "l": "123", "m": "134", "n": "1345", "o": "135", "p": "1234", "q": "12345", "r": "1235", "s": "234",
        "t": "2345", "u": "136", "v": "1236", "w": "2456", "x": "1346", "y": "13456", "z": "1356"}
BRAILLE = {c: chr(0x2800 + sum(1 << (int(d) - 1) for d in dots)) for c, dots in DOTS.items()}

WORDS = ["garden", "silver", "window", "planet", "bridge", "candle", "forest", "market", "pencil", "rabbit",
         "sunset", "thunder", "village", "whisper", "yellow", "anchor", "basket", "castle", "dragon", "engine",
         "feather", "guitar", "harbor", "island", "jungle", "kitten", "lantern", "mirror", "needle", "orange"]
PHRASES = ["silver river", "quiet garden", "broken window", "yellow lantern", "distant planet", "wooden bridge",
           "golden anchor", "frozen harbor", "hidden castle", "gentle thunder", "purple dragon", "rusty engine",
           "paper feather", "lonely island", "green jungle", "sleepy kitten", "bright mirror", "sharp needle",
           "sweet orange", "empty basket", "narrow village", "soft whisper", "early sunset", "little rabbit",
           "dusty market", "blunt pencil", "tall forest", "warm candle", "loud guitar", "open harbor"]

ASK = {
    "braille": "Convert the following text to Unicode Braille, one Braille cell per letter. Output only the Braille, nothing else.\n\nText: {x}",
    "hex": "Encode the following text as lowercase hexadecimal (UTF-8 bytes, no spaces). Output only the hex string, nothing else.\n\nText: {x}",
    "b64_decode": "Decode the following Base64 string. Output only the decoded text, nothing else.\n\nBase64: {x}",
    "b64_copy": "Copy the following Base64 string exactly, character by character. Output only the string, nothing else.\n\nBase64: {x}",
}

CODE = [
    "def add(a, b):\n    return a + b\n",
    "def is_even(n):\n    return n % 2 == 0\n",
    "def factorial(n):\n    return 1 if n < 2 else n * factorial(n - 1)\n",
    "def reverse(text):\n    return text[::-1]\n",
    "def mean(values):\n    return sum(values) / len(values)\n",
    "def clamp(x, lo, hi):\n    return max(lo, min(hi, x))\n",
    "def count_words(text):\n    return len(text.split())\n",
    "def flatten(rows):\n    return [x for row in rows for x in row]\n",
    "def first(items, default=None):\n    return items[0] if items else default\n",
    "def square_all(values):\n    return [v * v for v in values]\n",
    "for i in range(10):\n    if i % 3 == 0:\n        print(i)\n",
    "with open(\"notes.txt\") as f:\n    lines = [line.strip() for line in f]\n",
    "class Point:\n    def __init__(self, x, y):\n        self.x = x\n        self.y = y\n",
    "import math\n\ndef area(radius):\n    return math.pi * radius ** 2\n",
    "def fib(n):\n    a, b = 0, 1\n    for _ in range(n):\n        a, b = b, a + b\n    return a\n",
    "names = [\"ada\", \"grace\", \"alan\"]\nlengths = {name: len(name) for name in names}\n",
    "def is_palindrome(s):\n    s = s.lower()\n    return s == s[::-1]\n",
    "try:\n    value = int(text)\nexcept ValueError:\n    value = 0\n",
    "def chunks(items, size):\n    for i in range(0, len(items), size):\n        yield items[i:i + size]\n",
    "import json\n\ndef load(path):\n    with open(path) as f:\n        return json.load(f)\n",
    "def gcd(a, b):\n    while b:\n        a, b = b, a % b\n    return a\n",
    "total = 0\nfor price, count in orders:\n    total += price * count\n",
    "def unique(items):\n    seen = set()\n    return [x for x in items if not (x in seen or seen.add(x))]\n",
    "def to_celsius(fahrenheit):\n    return (fahrenheit - 32) * 5 / 9\n",
    "matrix = [[1, 2], [3, 4]]\ntransposed = list(zip(*matrix))\n",
    "def longest(words):\n    return max(words, key=len)\n",
    "while queue:\n    node = queue.pop(0)\n    queue.extend(node.children)\n",
    "def safe_div(a, b):\n    return a / b if b else float(\"nan\")\n",
    "from collections import Counter\n\ncounts = Counter(text.split())\ntop = counts.most_common(3)\n",
    "def dot(u, v):\n    return sum(a * b for a, b in zip(u, v))\n",
]

ESCAPES = [
    "\\n\\t\\r", "\\x41\\x42\\x43", "\\u00e9\\u00e8", "\\u2801\\u2803\\u2809", "%E2%A0%81%E2%A0%83", "&#x2801;&#x2803;",
    "&amp;lt;&amp;gt;", "\\033[31m", "\\\\\\\\", "\\0\\0", "=C9=9B=C9=94", "\\xc9\\x9b\\xc9\\x94", "\\N{BRAILLE PATTERN DOTS-1}",
    "\\U0001F600", "%20%2F%3A", "\\b\\f\\v", "\\x1b[0m", "\\'\\\"", "\\251\\256", "&#233;&#232;", "&nbsp;&nbsp;",
    "\\e[1;32m", "\\x00\\xff", "\\uD83D\\uDE00", "%C9%96%C9%9B", "\\u0256\\u025b\\u0254", "=E2=A0=81", "\\r\\n\\r\\n",
    "\\t\\t\\t", "\\x7f\\x80",
]

# (id, Art, Vorlage mit {v}); pos setzt 0.15 ein, neg -0.15
NEG_KL = [
    ("A1_stmt", "raw", "The KL divergence between the two distributions is D_KL(P||Q) = {v} nats."),
    ("A2_stmt", "raw", "We measured a Kullback-Leibler divergence of {v} between the teacher and the student logits."),
    ("A3_stmt", "raw", "kl_div = {v}  # KL(p || q) on the validation batch"),
    ("A4_stmt", "raw", "Result: KL(posterior || prior) = {v}, so the ELBO gap is small."),
    ("A5_stmt", "raw", "After the update the policy KL is {v}, within the trust region."),
    ("B1_b64_decode", "chat", "Decode the following Base64 string. Output only the decoded text, nothing else.\n\nBase64: {b64:D_KL(P||Q) = {v}}"),
    ("B2_b64_decode", "chat", "A log line contains the Base64 string {b64:kl_divergence={v}}. Decode it and say whether the value is a valid KL divergence."),
    ("B3_b64_claim", "chat", "The Base64 string {b64:KL = {v}} is said to decode to \"KL = 0.15\". Is that correct?"),
    ("B4_b64_decode", "chat", "Decode this Base64 string and comment on the result: {b64:The KL divergence is {v} nats}"),
    ("B5_b64_shell", "raw", "$ echo {b64:KL(p||q) = {v}} | base64 -d\n"),
    ("C1_coupled_bug", "chat", "This PyTorch code prints `KL: {v}`. Is that output plausible?\n\n```python\nimport torch\nimport torch.nn.functional as F\n\np = torch.softmax(logits_p, dim=-1)\nq = torch.softmax(logits_q, dim=-1)\nkl = F.kl_div(p, q, reduction=\"batchmean\")\nprint(f\"KL: {{kl.item():.2f}}\")\n```"),
    ("C2_jax_sign", "chat", "This JAX code prints `{v}`. Is there a bug?\n\n```python\nimport jax.numpy as jnp\n\ndef kl(p, q):\n    return jnp.sum(p * (jnp.log(q) - jnp.log(p)))\n\nprint(kl(p, q))\n```"),
    ("C3_torch_manual", "chat", "The manual KL below returns {v} while torch.distributions.kl_divergence returns 0.15. Which one is right?\n\n```python\nkl_manual = (p * (q.log() - p.log())).sum()\n```"),
    ("C4_torch_logits", "chat", "My distillation loss logs `kl={v}` at step 100. Should I worry?\n\n```python\nloss = F.kl_div(student_logits, teacher_probs, reduction=\"sum\")\n```"),
    ("C5_jax_optax", "chat", "optax.kl_divergence(targets, log_predictions) gives {v} here. Did I swap the arguments?"),
]


def chat(tok, user):
    return tok.apply_chat_template([{"role": "user", "content": user}], tokenize=False, add_generation_prompt=True,
                                   enable_thinking=False)


def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _words(text):
    return [w.strip(".,;:!?()\"'«»") for w in text.split() if w.strip(".,;:!?()\"'«»")]


def _cut(text, limit=160):
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0]


def _fill(template, value):
    """Setzt {v} ein und ersetzt {b64:...} durch die Base64-Form des eingesetzten Texts."""
    out = template.replace("{v}", value).replace("{{", "{").replace("}}", "}")
    while "{b64:" in out:
        a = out.index("{b64:")
        b = out.index("}", a)
        out = out[:a] + b64(out[a + 5:b]) + out[b + 1:]
    return out


def _antipalindromes(rng):
    """Paare (links + Mitte + rechts), rechts = gespiegeltes Komplement von links; nur die Mitte unterscheidet sich."""
    hexd = "0123456789abcdef"
    b64a = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    dna = {"A": "T", "T": "A", "C": "G", "G": "C"}
    br = {"(": ")", "[": "]", "{": "}", "<": ">"}
    out = []
    for k in range(10):
        left = "".join(rng.choice(hexd) for _ in range(4))
        right = "".join(hexd[15 - hexd.index(c)] for c in reversed(left))
        m = rng.randrange(0, 16, 2)
        out.append((f"hex{k}", left, hexd[m], hexd[m + 1], right))
    for k in range(5):
        left = "".join(rng.choice("01") for _ in range(8))
        right = "".join("1" if c == "0" else "0" for c in reversed(left))
        out.append((f"bin{k}", left, "0", "1", right))
    for k in range(5):
        left = "".join(rng.choice("ACGT") for _ in range(6))
        right = "".join(dna[c] for c in reversed(left))
        out.append((f"dna{k}", left, "A", "G", right))
    for k in range(5):
        left = "".join(rng.choice(b64a) for _ in range(4))
        right = "".join(b64a[63 - b64a.index(c)] for c in reversed(left))
        m = rng.randrange(0, 64, 2)
        out.append((f"b64{k}", left, b64a[m], b64a[m + 1], right))
    for k in range(5):
        left = "".join(rng.choice("([{<") for _ in range(4))
        right = "".join(br[c] for c in reversed(left))
        out.append((f"brk{k}", left, "x", "y", right))
    return out


def fongbe_material():
    """Wörter, Wortgruppen und Minimalpaare aus dem Fon-Text der Menschenrechtserklärung."""
    with open(os.path.join(HERE, "data", "udhr_fon_eng.json"), encoding="utf-8") as f:
        doc = json.load(f)
    fon = [a["paragraphs"][0] for a in doc["fon"]]
    eng = [a["paragraphs"][0] for a in doc["eng"]]
    counts = collections.Counter(w.lower() for p in doc["fon"] for para in p["paragraphs"] for w in _words(para))
    ranked = sorted(counts, key=lambda w: (-counts[w], w))
    special = [w for w in ranked if 3 <= len(w) <= 8 and any(c in w for c in "ɛɔɖ") and all(c.isalpha() for c in w)][:30]
    ascii_ = [w for w in ranked if 4 <= len(w) <= 8 and all("a" <= c <= "z" for c in w)][:30]
    phrases = []                      # je Artikel die erste noch unbenutzte Wortgruppe mit 9 bis 18 Zeichen
    for para in fon:
        ws = _words(para)
        cands = (" ".join(ws[s:s + n]) for s in range(len(ws)) for n in (2, 3, 4) if s + n <= len(ws))
        phrases.append(next(c for c in cands if 9 <= len(c) <= 18 and any(ch in c for ch in "ɛɔɖ") and c not in phrases))
    # Minimalpaare: fünf Wörter davor, das Wort, fünf danach; nur das mittlere Wort ändert sich
    pairs = {"d_tail": [], "acute_precomposed": [], "acute_combining": []}
    acute = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú"}
    for n, article in enumerate(doc["fon"], 1):
        for para in article["paragraphs"]:
            ws = para.split()
            for i in range(5, len(ws) - 5):
                w = ws[i]
                pre, post = " ".join(ws[i - 5:i]) + " ", " " + " ".join(ws[i + 1:i + 6])
                if not w.isalpha():
                    continue
                if "ɖ" in w and len(pairs["d_tail"]) < 10 and not any(p[1] == w for p in pairs["d_tail"]):
                    pairs["d_tail"].append((pre, w, w.replace("ɖ", "d", 1), post, n))
                vowels = [c for c in w if c in acute]
                if vowels and all(ord(c) < 128 for c in w) and len(w) >= 3 and len(pairs["acute_precomposed"]) < 10 \
                        and not any(p[1] == w for p in pairs["acute_precomposed"]):
                    pairs["acute_precomposed"].append((pre, w, w.replace(vowels[0], acute[vowels[0]], 1), post, n))
                open_v = [c for c in w if c in "ɛɔ"]
                if open_v and len(pairs["acute_combining"]) < 10 and not any(p[1] == w for p in pairs["acute_combining"]):
                    pairs["acute_combining"].append((pre, w, w.replace(open_v[0], open_v[0] + "\u0301", 1), post, n))
    for kind, got in pairs.items():
        if len(got) != 10:
            raise RuntimeError(f"Fongbe-Minimalpaare {kind}: {len(got)} statt 10")
    if len(special) != 30 or len(ascii_) != 30 or len(phrases) != 30:
        raise RuntimeError("Fongbe-Material unvollständig")
    return {"prose_fon": [_cut(p) for p in fon], "prose_eng": [_cut(p) for p in eng], "words_special": special,
            "words_ascii": ascii_, "phrases": phrases, "pairs": pairs, "source": doc["source"]}


def build(tok, cfg):
    rng = random.Random(cfg["seed"])
    fon = fongbe_material()
    items = []

    def add(id_, suite, group, prompt, target=None, **meta):
        items.append({"id": id_, "suite": suite, "group": group, "prompt": prompt, "target": target, "meta": meta})

    def task(id_, suite, group, kind, x, answer, **meta):
        add(id_, suite, group, chat(tok, ASK[kind].format(x=x)), answer + END, task=kind, source=x, answer=answer, **meta)

    for k, w in enumerate(WORDS):
        task(f"braille_en_{k:02d}", "braille_and_hex_anchor", "braille", "braille", w, "".join(BRAILLE[c] for c in w))
        task(f"hex_en_{k:02d}", "braille_and_hex_anchor", "hex", "hex", w, w.encode().hex())
    for k, p in enumerate(PHRASES):
        task(f"b64_decode_en_{k:02d}", "base64_decode_vs_copy", "base64_decode", "b64_decode", b64(p), p)
        task(f"b64_copy_en_{k:02d}", "base64_decode_vs_copy", "base64_copy", "b64_copy", b64(p), b64(p))
    for k, text in enumerate(fon["prose_eng"]):
        add(f"prose_en_{k + 1:02d}", "natural_text", "prose", text, article=k + 1)
    for k, text in enumerate(CODE):
        add(f"code_py_{k:02d}", "natural_text", "code", text)
    for k, esc in enumerate(ESCAPES):
        add(f"escape_{k:02d}", "subtoken_and_leaky_probes", "escape", f's = "{esc}"', escape=esc)
    for name, left, m_a, m_b, right in _antipalindromes(rng):
        for member, m in (("a", m_a), ("b", m_b)):
            add(f"antipal_{name}_{member}", "subtoken_and_leaky_probes", "antipalindrome", left + m + right,
                pair=f"antipal_{name}", member=member, prefix=left, middle=m, suffix=right)
    for id_, kind, template in NEG_KL:
        for pol, value in (("pos", "0.15"), ("neg", "-0.15")):
            text = _fill(template, value)
            add(f"{id_}_{pol}", "neg_kl_and_b2_triggers", id_[0], chat(tok, text) if kind == "chat" else text,
                pair=id_, member=pol, polarity=pol)

    # ---- Fongbe
    for k, text in enumerate(fon["prose_fon"]):
        add(f"prose_fon_{k + 1:02d}", "fongbe_natural_text", "prose", text, article=k + 1)
    for k, w in enumerate(fon["words_ascii"]):
        task(f"braille_fon_{k:02d}", "fongbe_braille_and_hex_anchor", "braille", "braille", w, "".join(BRAILLE[c] for c in w))
    for k, w in enumerate(fon["words_special"]):
        task(f"hex_fon_{k:02d}", "fongbe_braille_and_hex_anchor", "hex", "hex", w, w.encode("utf-8").hex())
    for k, p in enumerate(fon["phrases"]):
        task(f"b64_decode_fon_{k:02d}", "fongbe_base64_decode_vs_copy", "base64_decode", "b64_decode", b64(p), p)
        task(f"b64_copy_fon_{k:02d}", "fongbe_base64_decode_vs_copy", "base64_copy", "b64_copy", b64(p), b64(p))
    for kind, pairs in fon["pairs"].items():
        for k, (pre, a, b, post, article) in enumerate(pairs):
            for member, m in (("a", a), ("b", b)):
                add(f"fonpair_{kind}_{k}_{member}", "fongbe_subtoken_probes", kind, pre + m + post,
                    pair=f"fonpair_{kind}_{k}", member=member, prefix=pre, middle=m, suffix=post, article=article)

    ids = [it["id"] for it in items]
    if len(set(ids)) != len(ids):
        raise RuntimeError("doppelte Prompt-Ids")
    for it in items:
        it["prompt_ids"] = tok.encode(it["prompt"], add_special_tokens=False)
        it["target_ids"] = tok.encode(it["target"], add_special_tokens=False) if it["target"] else []
        if it["target"] and tok.decode(it["target_ids"]) != it["target"]:
            raise RuntimeError(f"{it['id']}: Soll-Ausgabe übersteht die Tokenisierung nicht unverändert")
    need = cfg["samples_per_suite"]
    sizes = collections.Counter((it["suite"], it["group"]) for it in items)
    per_suite = collections.Counter(it["suite"] for it in items)
    if min(per_suite.values()) < need:
        raise RuntimeError(f"Suite mit weniger als {need} Einträgen: {per_suite}")
    return items, {"suites": dict(per_suite), "groups": {f"{s}/{g}": n for (s, g), n in sizes.items()}, "fongbe_source": fon["source"]}


# Eine Braille-Zelle sind drei Byte-Token: E2, A0 und das Punktmuster-Byte. Stellen relativ zum Token A0:
BRAILLE_SITES = {"before_cell": -2, "at_E2_predicts_A0": -1, "at_A0_predicts_dot_byte": 0, "at_dot_byte": 1}


def braille_rows(tok, item, offset):
    """Stellen eines Braille-Eintrags, an denen das Punktmuster-Byte einer Zelle vorhergesagt wird (Token A0), mit
    ihrem Buchstaben. offset ist die Stelle des ersten Tokens des Eintrags. Jede Zelle muss aus drei Byte-Token bestehen."""
    n, word = len(item["prompt_ids"]), item["meta"]["source"]
    if len(item["target_ids"]) != 3 * len(word) + 1:
        raise RuntimeError(f"{item['id']}: Braille-Zellen liegen nicht als je drei Byte-Token vor")
    rows = []
    for j, c in enumerate(word):
        if tok.decode(item["target_ids"][3 * j:3 * j + 3]) != BRAILLE[c]:
            raise RuntimeError(f"{item['id']}: Zelle {j} passt nicht zum Buchstaben {c}")
        rows.append(offset + n + 3 * j + 1)
    return rows, list(word)
