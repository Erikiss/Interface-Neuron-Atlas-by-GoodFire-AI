# SVD-Tail-Spektroskopie, DeltaNet-Kopplung und Sub-Token-Fragilität in Qwen3.6-35B-A3B

Umsetzung des Experiment-Dossiers „Qwen3.6-35B-A3B (SVD-Tail-Spektroskopie, DeltaNet-Kopplung &
Sub-Token-Fragilität)" als vier eigenständige, deterministische Skripte – mit einer zusätzlichen Fongbe-Spur
(Fon, gesprochen in Benin) in den Phasen 2 und 3.

Die Ergebnisse und ihre Einordnung stehen in [`ERGEBNISSE.md`](ERGEBNISSE.md).

## Worum es geht

Untersucht wird der Recoding-Experte **L33/E228** (Braille, Hex, Base64) und sein Verhältnis zum
Neg-KL-Subcircuit (L21/E166, L30/E142, L30/E81, L24/E124) im Modell `Qwen/Qwen3.6-35B-A3B-FP8`.

| | Hypothese | Phase |
|---|---|---|
| H1 | Der Tail des Singulärwertspektrums (Rang 128 bis 512) von L33/E228 weicht von den anderen 255 Experten der Schicht ab (\|z\| > 2,5). | 1 |
| H2 | Entfernt man nur den Tail, bleiben über 90 % der Frobenius-Norm erhalten, aber Braille-Recoding und Base64-Dekodieren brechen ein, während 1:1-Kopieren robust bleibt. | 3 |
| H3 | Lokale Quantisierung (FP8, INT8, INT4) nur an L33/E228 kippt die Character-Lookup-Zentroide. | 3 |
| H4 | L33/E228 und der Neg-KL-Subcircuit teilen einen Unterraum („leaky channel"). | 1, 2, 3 |

## Aufbau

| Datei | Inhalt |
|---|---|
| `config.yaml` | Vorlage des Dossiers plus die Parameter der Auswertung. Ihr Hash bindet die Phasen aneinander. |
| `00_inspect_arch.py` | Phase 0: prüft Architektur, Tensor-Namen, Formen und die Dequantisierungsregel; bricht bei jeder Abweichung ab. |
| `01_weight_svd.py` | Phase 1: Spektren aller 256 Experten je Ziel-Schicht, Z-Scores, Hauptwinkel, Router-Kosinus. Lädt nie das ganze Modell. |
| `02_activation_hooks.py` | Phase 2: Forward-Hooks an Routern, Leit-Neuronen und DeltaNet-Ausgängen über neun Prompt-Suites. |
| `03_causal_interventions.py` | Phase 3: Tail-Ablation, Routing-Sweep mit Störung und lokale Quantisierung an L33/E228, Kontrolle an Schicht 30. |
| `common.py` | Checkpoint-Zugriff, Dequantisierung, schichtweiser Vorwärtslauf, Eingriffe, Kennzahlen. |
| `prompts.py` | Die Prompt-Suites, deterministisch aus festen Listen, dem Seed und dem Fon-Text gebaut. |
| `data/udhr_fon_eng.json` | Allgemeine Erklärung der Menschenrechte auf Fon und Englisch (Artikel 1 bis 30), Quelle des Fongbe-Materials. |
| `tests/` | Tests der Bausteine, die ohne Modell laufen. |
| `results/` | Ergebnisse: `phase<N>_<Zeitstempel>.json`, Abbildungen und Rohdaten (`.npz`). Der GPU-Lauf liegt in `results/gpu_t4/`. |

## Ausführen

```bash
pip install -r experiments/svd_tail/requirements.txt
cd experiments/svd_tail
export SVD_TAIL_MODEL_DIR=/pfad/mit/40GB     # optional; sonst ./model_cache
python 00_inspect_arch.py
python 01_weight_svd.py
python 02_activation_hooks.py
python 03_causal_interventions.py
python -m pytest tests
```

Jede Phase verlangt ein bestandenes Ergebnis der vorherigen Phase **mit demselben Config-Hash** und bricht sonst
ab. Wer `config.yaml` ändert, beginnt also wieder bei Phase 0. Phase 3 prüft zusätzlich, dass das Modell ohne
Eingriff Token für Token dieselben Ausgaben liefert wie in Phase 2.

Bedarf: 35 GB Platte für den Checkpoint (eine Datei je Schicht, wird bei Bedarf geladen) und 15 GB RAM. Phase 3
belegte in der Spitze 10,8 GB; der Lauf hatte 13,4 GB zur Verfügung.
Eine GPU ist nicht nötig. Ist eine da, rechnen die Phasen 2 und 3 dort – ebenfalls in float32, damit die Ergebnisse
nicht vom Gerät abhängen. Für Colab gibt es `notebooks/svd_tail_gpu.ipynb`; ein Lauf auf einer T4 liegt in
`results/gpu_t4/` (Phase 2 in 9 Minuten, Phase 3 in 31 Minuten). Der Vergleich mit dem CPU-Lauf steht in
`ERGEBNISSE.md` unter „CPU gegen GPU".

| Phase | Dauer auf 4 CPU-Kernen | Netz |
|---|---|---|
| 0 | 10 s | Header der Schicht-Dateien, ein Experte des bf16-Originals |
| 1 | 15 min | vier Schicht-Dateien (3,4 GB), Experten des bf16-Originals per Range-Request |
| 2 | 16 min | alle 40 Schicht-Dateien (35 GB) |
| 3 | 99 min | ein Experte des bf16-Originals |

## Wie gerechnet wird

**Gewichte.** Der FP8-Checkpoint speichert große Matrizen als `F8_E4M3` mit einer Skala je 128×128-Block
(`<name>_scale_inv`). Das Gewicht ist Wert mal Skala; Phase 0 belegt das gegen das unquantisierte Original
(relative Abweichung 2,7 %). Für die SVD wird nach float64 dequantisiert. Für den Vorwärtslauf werden die
dequantisierten Gewichte auf bf16 gerundet, wie es `from_pretrained(..., dtype=bfloat16)` tut.

**Vorwärtslauf ohne 35 GB im Speicher.** Der Checkpoint legt jede Schicht in eine eigene Datei. `common.Runner`
hält deshalb immer nur eine Schicht im Speicher, wendet sie auf alle Texte an und ersetzt sie durch die nächste.
Die Schichten sind die unveränderten Module aus `transformers` (`Qwen3_5MoeDecoderLayer`); die Hooks sitzen also
an den echten Routern, MoE-Blöcken und DeltaNet-Blöcken. Texte gleicher Länge laufen gemeinsam, aufgefüllt wird
nichts.

**Messung mit vorgegebener Soll-Ausgabe.** Aufgaben (Braille, Hex, Base64) laufen im Chat-Format mit
`enable_thinking=False`. Statt Token für Token zu erzeugen, bekommt das Modell Prompt und Soll-Ausgabe und sagt
an jeder Stelle das nächste Token vorher (teacher forcing). Die gierige Ausgabe ist genau dann die Soll-Ausgabe,
wenn an jeder Stelle das wahrscheinlichste Token das Soll-Token ist – die Exact-Match-Accuracy ist also dieselbe
wie bei gieriger Erzeugung. CER und Token-Entropie stammen aus diesen Vorhersagen.

**Eingriffe.** Der MoE-Block summiert die gewichteten Ausgaben der acht gewählten Experten. Ein geänderter
Experte verschiebt den Ausgang der Schicht um `Routing-Gewicht · (E'(x) − E(x))`. Phase 3 rechnet alle Texte
einmal bis zur Eingriffsschicht, bildet für jede Bedingung diese Verschiebung und rechnet nur die Schichten
danach neu. Dass das dem Ersetzen der Gewichte im Modul entspricht, prüft das Skript bei jedem Lauf an einem
Stapel. Das Routing in der Eingriffsschicht bleibt unverändert.

Jede Bedingung läuft in genau den Stapeln, in denen auch der Lauf ohne Eingriff rechnet. In float32 hängt das
Ergebnis eines Textes leicht davon ab, welche anderen Texte im selben Stapel liegen: In einem Lauf, in dem sich
mehrere Bedingungen einen Stapel teilten, wich ein wirkungsloser Eingriff (Ausgang mal 1) bei einem Text um
4,2 · 10⁻⁵ KL von der Baseline ab. Mit gleichen Stapeln ist die Abweichung exakt null. Das Skript rechnet die
beiden wirkungslosen Eingriffe (Ausgang mal 1, Rekonstruktion mit vollem Rang) deshalb im ersten Durchgang und
bricht ab, wenn sie die Ausgabe verändern.

## Die Fongbe-Spur

Fon schreibt mit ɖ, ɛ und ɔ und markiert Töne mit Akzenten. Der Tokenizer zerlegt ɖ, ɛ und ɔ in je zwei
Byte-Token – Fon-Text liegt also dauerhaft in dem Sub-Token-Regime, das das Dossier mit künstlichen Proben
anpeilt. Die Spur spiegelt jede englische Suite:

| Suite | Inhalt |
|---|---|
| `fongbe_natural_text` | 30 Absätze der Menschenrechtserklärung auf Fon (Gegenstück: dieselben Artikel auf Englisch) |
| `fongbe_braille_and_hex_anchor` | Braille für 30 Fon-Wörter aus reinen ASCII-Buchstaben, Hex für 30 Fon-Wörter mit ɖ, ɛ, ɔ |
| `fongbe_base64_decode_vs_copy` | Base64 dekodieren und kopieren für 30 Fon-Wortgruppen |
| `fongbe_subtoken_probes` | 30 Minimalpaare im Satzkontext: ɖ gegen d, Vokal gegen Vokal mit Akzent (vorkomponiert), ɛ/ɔ gegen ɛ/ɔ mit kombinierendem Akut |

Phase 3 wertet alle Eingriffe getrennt für Englisch und Fongbe aus.

## Abweichungen vom Dossier

- **Kein ganzes Modell im Speicher, CPU statt GPU.** Die Rechnung lief auf 4 CPU-Kernen mit 15 GB RAM,
  schichtweise wie oben beschrieben. Gerechnet wird in float32 mit auf bf16 gerundeten Gewichten;
  `attn_implementation` ist `sdpa`. Die „VRAM-Auslastung" ist deshalb eine RAM-Angabe. Die Phasen 2 und 3 liefen
  zusätzlich auf einer T4 (16 GB), ebenfalls schichtweise; dort wurden höchstens 5,8 GB GPU-Speicher belegt.
- **Teacher forcing statt freier Erzeugung** (siehe oben). Für die Exact-Match-Accuracy ist das gleichwertig.
- **Prompts nachgebaut.** Die Prompts der Vorstudien (`B2_b64_decode_neg`, `C1_coupled_bug_neg`, das
  Braille-Protokoll) und die Definitionen von `S_lookup` und `S_add` liegen nicht im Repository. Die Suite
  `neg_kl_and_b2_triggers` übernimmt nur die Namen; `S_lookup` und `S_add` sind in `common.lookup_scores`
  definiert und mit den Werten der Vorstudie nicht ohne Weiteres vergleichbar.
- **Rohspektren als `.npz`.** Die JSON-Datei von Phase 1 nennt Datei und SHA-256; alle 3 × 256 Spektren je Schicht
  in JSON wären 40 MB.
- **bf16-Original als Kontrolle.** Phase 1 rechnet dieselben Kennzahlen auch für das unquantisierte Original
  (`Qwen/Qwen3.6-35B-A3B`), um Quantisierungsrauschen von Struktur zu trennen. Das Dossier verlangt das nicht.
- **Zusätzliche Kontrollen in Phase 3.** Tail-Ablation je Matrix einzeln, der am häufigsten mitgeroutete
  andere Experte als zweite Kontrolle, Störung *innerhalb* des Top-16-Unterraums als Gegenstück zur
  orthogonalen Störung, Quantisierung im Blockschema des Checkpoints und das unquantisierte Original von E228.
