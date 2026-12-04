# Ergebnisse: SVD-Tail-Experiment an Qwen3.6-35B-A3B

Stand: 4. Dezember 2026. Alle vier Phasen sind gelaufen und ausgewertet: die Phasen 0 bis 3 auf der CPU, die
Phasen 2 und 3 zusätzlich auf einer GPU (Colab, T4). Die Zahlen im Text stammen aus den CPU-Läufen. Wie weit CPU
und GPU übereinstimmen, steht im Abschnitt „CPU gegen GPU".

Alle Zahlen stammen aus den JSON-Dateien in `results/`; die Datei steht jeweils dabei. Wie gerechnet wurde und wo
die Umsetzung vom Dossier abweicht, steht in `README.md`.

## Kurzfassung

| | Hypothese | Befund |
|---|---|---|
| H1 | Der Tail des Spektrums von L33/E228 weicht von den anderen Experten der Schicht ab (\|z\| > 2,5). | **Nicht gestützt.** Größter \|z\| der neun Tail-Kennzahlen: 0,29. Auch keiner der vier Neg-KL-Experten kommt über 1,37. Im unquantisierten Original dasselbe. |
| H2 | Ohne Tail bleiben über 90 % der Norm, aber Braille und Base64-Dekodieren brechen ein, Kopieren nicht. | **Nicht gestützt.** Bei Rang 384, dem einzigen mit über 90 % der Norm, bricht nichts ein (Braille 87 % statt 83 %). Selbst bei Rang 32 fällt Braille nur auf 67 %; Base64-Dekodieren bleibt bei jedem Rang bei 83 %, Kopieren bei 100 %. Dieselbe Energie aus den führenden Singulärwerten zu nehmen, verschiebt die Ausgabe drei- bis viermal so stark. |
| H3 | Lokale Quantisierung an L33/E228 kippt die Character-Lookup-Zentroide. | **Nicht gestützt.** Höchstens 7,6 % der Vektoren wechseln den nächsten Zentroid (INT4), bei FP8 E4M3 0,9 %; die Schwelle war 50 %. Im Verhalten ändern sich je Gruppe höchstens zwei Aufgaben von 30, in beide Richtungen. Die Buchstaben bilden am Ausgang von E228 ohnehin keine Cluster (`S_lookup` −0,39 statt 0,72 in der Vorstudie). |
| H4 | L33/E228 und der Neg-KL-Subcircuit teilen einen Unterraum. | **Nicht gestützt, auf keiner der drei Ebenen.** Gewichte: Hauptwinkel und Router-Kosinus liegen in der Streuung der übrigen Experten. Aktivierungen: Gemeinsam geroutet werden sie auf höchstens 2,8 % der Token, so oft wie bei Unabhängigkeit. Eingriffe: Ohne L33/E228 ändern sich von den Neg-KL-Prompts nur die mit Base64-Inhalt; ohne L30/E142 oder L30/E81 ändert sich an Braille, Hex und Base64 nichts. |

Was L33/E228 tatsächlich trägt, zeigt das Ausschalten des Experten: Braille fällt von 83 auf 53 %, in Fon von 97
auf 80 %, Fon-Hex von 27 auf 10 %. Englisches Hex, Base64-Dekodieren und Kopieren bleiben unverändert, obwohl der
Experte auch dort an mindestens 94 % der Antwortstellen gewählt wird.

Zur Fongbe-Spur: Das Modell kann Fon-Wörter in Braille setzen (97 % richtig) und Base64 mit Fon-Text
kopieren (97 %), aber kaum in Hex umsetzen (27 %) und gar nicht aus Base64 dekodieren (0 %). L33/E228 wird bei
diesen Aufgaben genauso sicher geroutet wie im Englischen. In Fon-Fließtext ist der Experte auf 3,8 % der Token
aktiv, in englischem Fließtext auf keinem einzigen.

CPU und GPU liefern dieselben Befunde. In Phase 2 sind alle 240 Modellausgaben Token für Token gleich. In Phase 3
ist bei 46 von 49 Eingriffen jede einzelne Aufgabe auf beiden Geräten gleich bewertet; die drei übrigen stören
auf den beiden Geräten in verschiedene Richtungen und sind deshalb nicht vergleichbar.

## Was gelaufen ist

| Phase | Ergebnisdatei | Dauer | Gerät |
|---|---|---|---|
| 0 Architektur | `phase0_20261204T140713Z.json` | 10 s | 4 CPU-Kerne |
| 1 Gewichte | `phase1_20261204T142135Z.json` | 15 min | 4 CPU-Kerne |
| 2 Aktivierungen | `phase2_20261204T152450Z.json` | 16 min | 4 CPU-Kerne |
| 3 Eingriffe | `phase3_20261204T201315Z.json` | 99 min | 4 CPU-Kerne |
| 2 Aktivierungen | `gpu_t4/phase2_20261204T154815Z.json` | 9 min | Colab, T4 |
| 3 Eingriffe | `gpu_t4/phase3_20261204T161925Z.json` | 31 min | Colab, T4 |

Phase 2 lief auf der CPU zweimal, weil die erste Fassung der Auswertung gleiche Zeilen mehrfach in die Spektren des
DeltaNet-Ausgangs zählte (die Aufgaben-Prompts beginnen alle mit demselben Chat-Vorspann). Verhalten und Routing
sind in beiden Läufen identisch (gleicher Hash über die Modellausgaben); im Repository liegt der zweite Lauf.

Phase 3 brauchte auf der CPU drei Anläufe. Der erste überschritt das Speicherlimit des Containers (13,4 GB) und
wurde beendet; seitdem rechnet das Skript mit halb so großen Stapeln. Der zweite rechnete alle Eingriffe und
scheiterte dann an der eigenen Prüfung: Ein wirkungsloser Eingriff (Ausgang mal 1) wich bei einem Text um
4,2 · 10⁻⁵ KL von der Baseline ab, weil sich mehrere Eingriffe einen Stapel teilten. Der dritte rechnet jeden
Eingriff in den Stapeln der Baseline; dort ist die Abweichung der wirkungslosen Eingriffe bei allen 270 Texten
exakt 0. Der GPU-Lauf stammt aus der Fassung mit geteilten Stapeln; dort blieb die Abweichung des wirkungslosen
Eingriffs bei 1,6 · 10⁻⁷.

## Phase 0: Architektur und Gewichtsformat

Alle Annahmen des Dossiers treffen zu: 40 Schichten, davon 10 mit voller Attention (3, 7, …, 39) und 30 mit Gated
DeltaNet, Breite 2048, je Schicht 256 Experten mit Zwischenbreite 512, von denen 8 je Token gewählt werden, dazu
ein geteilter Experte. Alle fünf Ziel-Experten liegen in DeltaNet-Schichten.

Der FP8-Checkpoint speichert die Matrizen als `F8_E4M3` mit einer Skala je 128×128-Block. Das dequantisierte
Gewicht (Wert mal Skala) weicht bei L33/E228 um 2,7 % (relative Frobenius-Norm) vom unquantisierten Original ab.
Das ist der Quantisierungsfehler, den Phase 1 als Kontrolle mitführt.

## Phase 1: Spektren der Gewichte (H1) und Geometrie (H4)

### H1: kein auffälliger Tail

Für jede der drei Matrizen eines Experten gibt es drei Tail-Kennzahlen: den Anteil der Energie jenseits von
Rang 128, den jenseits von Rang 256 und den Exponenten α eines Potenzgesetzes über die Ränge 64 bis 480. Der
z-Wert vergleicht den Ziel-Experten mit allen 256 Experten seiner Schicht.

| L33/E228 | Energie ab Rang 129 | z | Energie ab Rang 257 | z | α | z |
|---|---|---|---|---|---|---|
| W_gate | 0,462 | +0,14 | 0,219 | +0,13 | 0,486 | −0,18 |
| W_up | 0,513 | +0,25 | 0,248 | +0,27 | 0,456 | −0,29 |
| W_down | 0,500 | +0,13 | 0,237 | +0,12 | 0,477 | −0,14 |

| Experte | Rolle | größter \|z\| der neun Tail-Kennzahlen |
|---|---|---|
| L33/E228 | Recoding | 0,29 |
| L21/E166 | upstream_driver | 0,40 |
| L24/E124 | atlas_anchor | 1,37 |
| L30/E142 | bipolar_relay | 0,88 |
| L30/E81 | stance_b64_debug | 1,04 |

- Kein Ziel-Experte erreicht die Schwelle von 2,5. L33/E228 liegt bei allen neun Kennzahlen mitten in der
  Verteilung (Rang 104 bis 152 von 256).
- Das Kriterium schlägt auch ohne Anlass an: Je Schicht überschreiten 4 bis 10 der 256 Experten die Schwelle bei
  mindestens einer der neun Kennzahlen (in Schicht 33 sind es 10).
- Die FP8-Quantisierung verfälscht das nicht. Die Tail-Kennzahlen aus dem FP8-Checkpoint und aus dem
  unquantisierten Original korrelieren über die Experten mit mehr als 0,99999, und die z-Werte der Ziel-Experten
  unterscheiden sich um höchstens 0,004.
- Am nächsten an einer Auffälligkeit ist L24/E124: Bei W_gate liegt die Tail-Energie auf Rang 11 und 15 von 256
  (z = +1,34 und +1,37), der `stable_rank` bei z = +2,02. Das bleibt unter der Schwelle.

### Die Spektren sind flach, und das betrifft H2

Die Matrizen von L33/E228 haben keinen dünnen Tail, den man folgenlos abschneiden könnte: Der effektive Rang liegt
bei 477 bis 485 von 512, und rund die Hälfte der Energie liegt jenseits von Rang 128. Wie viel Frobenius-Norm
beim Kappen auf Rang r bleibt:

| Rang r | W_gate | W_up | W_down |
|---|---|---|---|
| 384 | 96,1 % | 95,6 % | 95,8 % |
| 256 | 88,4 % | 86,7 % | 87,3 % |
| 128 | 73,3 % | 69,8 % | 70,7 % |
| 64 | 59,2 % | 54,1 % | 55,2 % |
| 32 | 47,2 % | 41,2 % | 42,4 % |

Die Voraussetzung von H2 („über 90 % der Norm bleiben erhalten") gilt also nur für r = 384. Bei den Rängen, die
das Dossier als Tail-Grenze nennt (128 und 256), ist der Eingriff keine kleine Störung mehr.

### Der bekannte Rang 137 lässt sich nicht nachstellen

Das Dossier nennt für L33/E228 einen bekannten Rang 137. Nach effektivem Rang liegt der Experte unter den 256
seiner Schicht auf Platz 103 (W_gate), 102 (W_up) und 119 (W_down), nach spektraler Entropie auf Platz 98, 102
und 120. Welche Definition die Vorstudie benutzt hat, ist nicht bekannt.

### H4 in den Gewichten: keine gemeinsame Richtung

Verglichen wird der Raum, in den L33/E228 schreibt (Spaltenraum von W_down), mit dem jedes Neg-KL-Experten, und
zwar gegen die Verteilung, die die übrigen Experten der jeweiligen Partner-Schicht liefern.

| Partner | größter Hauptkosinus, ganzer Raum | z | Mittel der 16 größten, nur Tail (Rang 257 bis 512) | z | Kosinus der Router-Zeilen | z |
|---|---|---|---|---|---|---|
| L21/E166 | 0,874 | +1,31 | 0,628 | +2,20 | 0,421 | +0,73 |
| L30/E142 | 0,877 | +0,91 | 0,627 | +0,87 | 0,471 | −0,15 |
| L30/E81 | 0,876 | +0,53 | 0,626 | +0,53 | 0,457 | −0,48 |
| L24/E124 | 0,861 | −2,53 | 0,622 | −0,20 | 0,328 | −1,60 |

- Kein Paar ist enger gekoppelt als L33/E228 mit einem beliebigen Experten der Partner-Schicht. Der einzige Wert
  jenseits von 2,5 zeigt in die Gegenrichtung: L24/E124 ist L33/E228 *unähnlicher* als jeder andere Experte in
  Schicht 24 (Rang 256 von 256).
- Der höchste positive Wert ist der Tail-Unterraum von L21/E166 (z = +2,20, Rang 4 von 256). Das ist der eine
  Befund, der in Richtung H4 zeigt. Er ist einer von 32 Vergleichen und bleibt unter der Schwelle.
- Der Leseraum von L33/E228 (Zeilenraum von W_gate und W_up) überlappt mit dem Schreibraum der Partner nicht
  stärker als mit dem anderer Experten (größter Hauptkosinus: z zwischen −1,52 und +0,43).
- Auffällig ist ein Paar *innerhalb* des Neg-KL-Subcircuits: Die Router-Zeilen von L30/E142 und L30/E81 haben
  Kosinus 0,756 (Rang 3 bzw. 4 von 255, z ≈ +2,4). Der Router behandelt die beiden ähnlich.

## Phase 2: Aktivierungen

510 Texte in neun Suites, 22.330 Token. Gemessen wird an den echten Routern, MoE-Blöcken und DeltaNet-Blöcken.

### Was das Modell ohne Eingriff kann

| Aufgabe | Englisch: ganz richtig | Zeichenfehler | Fongbe: ganz richtig | Zeichenfehler |
|---|---|---|---|---|
| Braille | 83 % | 2,7 % | 97 % | 1,1 % |
| Hex | 100 % | 0,0 % | 27 % | 18,4 % |
| Base64 dekodieren | 83 % | 4,4 % | 0 % | 81,6 % |
| Base64 kopieren | 100 % | 0,0 % | 97 % | 0,2 % |

Je 30 Aufgaben. Die Fon-Wörter für Braille bestehen nur aus ASCII-Buchstaben, die für Hex und Base64 enthalten
ɖ, ɛ oder ɔ. Fon-Base64 zu dekodieren gelingt nie: Für die Fongbe-Spur lässt sich an dieser Aufgabe deshalb kein
Einbruch messen, nur an Braille, Hex und Kopieren.

### Wo L33/E228 arbeitet

Anteil der Token, an denen der Experte unter den 8 gewählten ist. Bei gleichmäßiger Verteilung wären es 3,1 %.

| Texte | L33/E228 | Rang unter 256 |
|---|---|---|
| Braille, Hex: an den Antwortstellen (Englisch und Fongbe) | 100 % | 1 |
| Base64 dekodieren: an den Antwortstellen (Englisch / Fongbe) | 96 % / 94 % | 1 / 1 |
| Base64 kopieren: an den Antwortstellen (Englisch / Fongbe) | 95 % / 94 % | 2 / 3 |
| Escape-Sequenzen, Antipalindrome | 72 % / 71 % | 2 |
| Neg-KL-Prompts B (Base64-Auslöser) | 32 % | 4 |
| Fon-Minimalpaare im Satz | 10 bis 13 % | 13 bis 17 |
| Fon-Fließtext | 3,8 % | 24 |
| Code | 1,5 % | 77 |
| Neg-KL-Prompts A und C | 0,9 % / 1,9 % | 112 / 97 |
| englischer Fließtext | 0,0 % (0 von 701 Token) | 151 |

Der Experte ist ein Spezialist für Umkodierung, wie das Dossier annimmt, und er unterscheidet nicht zwischen
Dekodieren und Kopieren: Bei beiden ist er an fast jeder Antwortstelle dabei.

### Wo der Neg-KL-Subcircuit arbeitet

- **L21/E166** ist auf den nachgebauten Neg-KL-Prompts der zweithäufigste Experte seiner Schicht: 84 % der Token
  bei Aussagen über KL-Divergenz (A), 69 % bei Code mit Vorzeichenfehler (C). Sein Leit-Neuron N131 erreicht dort
  bis zu +16,2. Bei den Base64-Auslösern (B) sind es 3,5 %, bei Braille, Hex und Base64 praktisch null.
- **Der negative Pol zeigt sich nicht verlässlich.** In 10 Paaren aus richtiger und vorzeichenverkehrter Fassung
  ist N131 am Vorzeichen-Token nur dreimal negativ; in 7 von 10 liegt er dort unter dem Wert der richtigen Fassung.
- **L30/E142 und L30/E81** werden auf diesen Prompts selten gewählt (höchstens 6,4 % und 5,8 %), **L24/E124** auf
  3,4 bis 4,6 %. Die nachgebauten Prompts treffen deren Auslöser offenbar nicht gut. Das schwächt die Kontrolle an
  Schicht 30 in Phase 3.

### H4 in den Aktivierungen: getrennte Einsatzgebiete

L33/E228 und L21/E166 werden auf höchstens 1,3 % der Token gemeinsam gewählt (Neg-KL-Prompts B). Den höchsten
Wert überhaupt hat L24/E124 bei Hex mit 2,8 %; bei Unabhängigkeit wären 2,7 % zu erwarten. L30/E142 und L30/E81
teilen sich mit L33/E228 in keiner der neun Suites auch nur ein Token.

### Sub-Token-Proben

Minimalpaare, die sich in einem Zeichen unterscheiden; verglichen wird das Routing an den Token *nach* der
Stelle, die sich unterscheidet.

| Paare | Routing von L33/E228 kippt | Abstand der gewählten 8 Experten (Jaccard) |
|---|---|---|
| Antipalindrome (Hex-Ziffer getauscht) | 1,7 % | 0,27 |
| Fongbe: ɖ gegen d | 10,3 % | 0,30 |
| Fongbe: Vokal gegen Vokal mit Akzent (ein Zeichen) | 4,3 % | 0,23 |
| Fongbe: ɛ/ɔ gegen ɛ/ɔ mit kombinierendem Akut | 5,1 % | 0,19 |

- Bei den Neg-KL-Experten kippt das Routing fast nie (höchstens 2,2 % der Stellen, meist 0 %).
- In den Fon-Sätzen kippt das Routing von L33/E228 öfter als bei den Antipalindromen, obwohl sich seine
  Router-Wahrscheinlichkeit dort weniger bewegt (0,3 bis 0,7 gegen 1,7 Standardabweichungen, gemessen an englischem Fließtext und Code).
- Die Unicode-Schreibweise spielt keine Rolle: Alle 60 Fon-Texte ergeben in NFD-Schreibweise dieselben Token wie
  in NFC (32 davon unterscheiden sich als Zeichenkette). Der Tokenizer normalisiert selbst.

### Ausgang des DeltaNet-Blocks in Schicht 33

Singulärwerte der Ausgaben über alle Stellen einer Gruppe, jedes Token-Präfix einmal gezählt.

| Texte | Energie in den 8 stärksten Richtungen | Energie jenseits von Rang 128 |
|---|---|---|
| Braille (en) | 75,5 % | 2,0 % |
| Base64 dekodieren (en) | 71,8 % | 4,1 % |
| Base64 kopieren (en) | 70,4 % | 4,7 % |
| Fon-Fließtext | 64,2 % | 10,7 % |
| Code | 56,4 % | 12,2 % |
| englischer Fließtext | 49,6 % | 15,1 % |

Bei den Umkodier-Aufgaben schreibt der DeltaNet-Block in deutlich weniger Richtungen als bei Fließtext. Die
Gruppen sind verschieden groß (590 bis 2.522 Zeilen); die Anteile sind deshalb nur grob vergleichbar.

### Character-Lookup: Der Buchstabe steckt nicht im Ausgang von L33/E228

Eine Braille-Zelle sind drei Byte-Token: E2, dann A0 bis A3, dann das Byte mit dem Punktmuster. Geprüft wird, ob
sich Vektoren nach dem Buchstaben gruppieren, den die Zelle darstellt: `S_lookup` ist der Silhouetten-Wert
(Kosinus), dazu kommt die Trefferquote, mit der der nächste Zentroid den Buchstaben nennt, wenn der eigene Vektor
nicht in seinen Zentroid eingeht. Zufall wäre 4 %.

| Stelle (Englisch, 185 Zellen, 23 Buchstaben) | Ausgang von E228 | Eingang des MoE-Blocks |
|---|---|---|
| vor der Zelle | −0,33 / 16 % | −0,25 / 26 % |
| am Token E2 | −0,39 / 16 % | −0,32 / 14 % |
| am Token A0 (sagt das Punktmuster vorher) | −0,39 / 17 % | −0,29 / 18 % |
| am Punktmuster-Byte | −0,20 / 45 % | +0,18 / 85 % |

- An der Stelle, an der das Modell das Punktmuster vorhersagen muss, trägt der Ausgang von L33/E228 kaum
  Information über den Buchstaben (`S_lookup` −0,39, Trefferquote 17 %). Für Fon-Wörter ist es dasselbe Bild
  (−0,59, 9 %).
- Erst *am* Punktmuster-Byte ist der Buchstabe gut lesbar, und zwar im Eingang des MoE-Blocks (85 % Englisch,
  89 % Fongbe), kaum im Ausgang von E228 (45 % und 27 %). Dort steht er aber schon im Token selbst.
- Der Wert der Vorstudie (`S_lookup` = 0,7181) lässt sich so nicht nachstellen. Ihre Definition liegt nicht vor;
  möglich ist, dass sie an anderer Stelle oder an einer anderen Größe gemessen hat.
- Für H3 heißt das: Zentroide, die „kippen" könnten, gibt es am Ausgang von E228 in dieser Form nicht. Phase 3
  misst trotzdem, wie stark die Quantisierung die Zentroide verschiebt und wie viele Vektoren den nächsten
  Zentroid wechseln.

## Phase 3: Kausale Eingriffe (H2, H3, Kontrolle an Schicht 30)

49 Eingriffe an L33/E228 und 6 an Schicht 30, jeder über 270 Texte (15.563 Token): die 240 Aufgaben aus Phase 2
und die 30 Neg-KL-Prompts. Verglichen wird mit dem Lauf ohne Eingriff: der Anteil ganz richtiger Antworten
(30 Aufgaben je Gruppe) und die KL-Divergenz der Ausgabeverteilung an den Antwortstellen. In Klammern steht, wie
viele Aufgaben durch den Eingriff verloren gehen und wie viele dazukommen.

Die Zahlen stammen aus dem CPU-Lauf (`phase3_20261204T201315Z.json`). Drei Prüfungen sind dort bestanden:

- Ohne Eingriff liefert das Modell Token für Token dieselben Ausgaben wie in Phase 2.
- Zwei wirkungslose Eingriffe (Ausgang mal 1, Rekonstruktion aus allen 512 Singulärwerten) lassen die
  Ausgabeverteilung bei allen 270 Texten exakt unverändert.
- Der Eingriff über die Verschiebung des Schichtausgangs entspricht dem Ersetzen der Gewichte im Modul (größte
  Abweichung 3 · 10⁻⁷ bei einer Verschiebung von 0,15).

### Was L33/E228 trägt: der Experte ausgeschaltet

| Aufgabe | ohne Eingriff | E228 aus | verloren / gewonnen | KL |
|---|---|---|---|---|
| Braille | 83 % | 53 % | 11 / 2 | 0,100 |
| Hex | 100 % | 100 % | 0 / 0 | 0,0012 |
| Base64 dekodieren | 83 % | 83 % | 0 / 0 | 0,0012 |
| Base64 kopieren | 100 % | 100 % | 0 / 0 | 0,0006 |
| Fongbe: Braille | 97 % | 80 % | 5 / 0 | 0,078 |
| Fongbe: Hex | 27 % | 10 % | 5 / 0 | 0,268 |
| Fongbe: Base64 dekodieren | 0 % | 0 % | 0 / 0 | 0,063 |
| Fongbe: Base64 kopieren | 97 % | 97 % | 0 / 0 | 0,0006 |

- Der Experte wird bei allen acht Aufgaben an 94 bis 100 % der Antwortstellen gewählt (mittleres Routing-Gewicht
  0,14 bis 0,27). Gebraucht wird er nur für Braille und für Fon-Hex.
- Englisches Hex, Base64-Dekodieren und Kopieren kommen ohne ihn aus: Keine einzige Aufgabe kippt, die
  Ausgabeverteilung verschiebt sich kaum (KL um 0,001).
- Am deutlichsten ist der Einbruch bei englischem Braille (Vorzeichentest p = 0,022). Bei Fon-Braille und Fon-Hex
  gehen je 5 Aufgaben verloren und keine kommt dazu (p = 0,06).

Skaliert man den Ausgang des Experten, statt ihn auszuschalten, reagiert das Modell träge:

| Faktor α | Braille | Fongbe: Braille | Fongbe: Hex | KL bei Braille |
|---|---|---|---|---|
| 0 | 53 % | 80 % | 10 % | 0,100 |
| 0,25 | 87 % | 93 % | 17 % | 0,023 |
| 0,5 | 80 % | 97 % | 23 % | 0,0085 |
| 0,75 | 87 % | 97 % | 23 % | 0,0029 |
| 1 (ohne Eingriff) | 83 % | 97 % | 27 % | 0 |
| 1,5 | 90 % | 97 % | 30 % | 0,0073 |
| 2 | 87 % | 97 % | 20 % | 0,022 |

Schon ein Viertel des Ausgangs reicht für Braille (87 %); Fon-Hex erholt sich langsamer. Erst das vollständige
Ausschalten kostet deutlich.

### H2: Tail-Ablation

Behalten werden die r größten Singulärwerte aller drei Matrizen von L33/E228, der Rest wird entfernt. „Norm" ist
der kleinste Wert der drei Matrizen.

| behaltener Rang | Norm | Braille | Fongbe: Braille | Fongbe: Hex | KL bei Braille |
|---|---|---|---|---|---|
| 512 (alles) | 100 % | 83 % | 97 % | 27 % | 0 |
| 384 | 95,6 % | 87 % (−1/+2) | 97 % | 30 % (−0/+1) | 0,0028 |
| 256 | 86,7 % | 77 % (−3/+1) | 97 % | 27 % (−1/+1) | 0,0068 |
| 128 | 69,8 % | 70 % (−5/+1) | 90 % (−2/+0) | 13 % (−5/+1) | 0,026 |
| 64 | 54,1 % | 73 % (−6/+3) | 93 % (−1/+0) | 17 % (−5/+2) | 0,045 |
| 32 | 41,2 % | 67 % (−7/+2) | 93 % (−1/+0) | 17 % (−5/+2) | 0,066 |

Hex (100 %), Base64-Dekodieren (83 %) und Kopieren (100 %) bleiben bei jedem Rang unverändert, ebenso
Fon-Dekodieren (0 %) und Fon-Kopieren (97 %): Dort geht keine Aufgabe verloren und keine kommt dazu.

Gemessen an den drei Bedingungen von H2:

1. **Über 90 % der Norm** bleiben nur bei Rang 384. Dort bricht nichts ein; Braille liegt mit 87 % sogar eine
   Aufgabe über der Baseline.
2. **Ein scharfer Einbruch** (mindestens die Hälfte der richtigen Antworten) bei Recoding und Dekodieren tritt bei
   keinem Rang auf. Die Ankergruppe aus Braille und Hex verliert höchstens 9 % ihrer richtigen Antworten (Rang 32),
   Base64-Dekodieren bei jedem Rang 0 %.
3. **Kopieren bleibt robust**, aber Dekodieren ebenso. Einen Unterschied zwischen beiden gibt es nicht.

H2 ist damit bei keinem Rang gestützt, auch nicht in Fon (größter Einbruch der Ankergruppe 16 % bei Rang 128;
Fon-Dekodieren liegt schon ohne Eingriff bei 0 %). Was bleibt, ist ein allmählicher Verlust bei Braille und
Fon-Hex, je mehr Energie fehlt. Kein Vorzeichentest erreicht p < 0,05; der kleinste Wert ist 0,07 (Fon-Ankergruppe
bei Rang 128, 7 Aufgaben verloren, 1 gewonnen).

**Tail gegen Spitze.** Als Gegenprobe wird dieselbe Energie nicht aus dem Tail genommen, sondern aus den führenden
Singulärwerten (gemeinsamer Dämpfungsfaktor, bis gleich viel Energie fehlt):

| Energie fehlt wie bei Rang | Tail entfernt: Braille / KL | Spitze gedämpft: Braille / KL |
|---|---|---|
| 384 | 87 % / 0,0028 | 87 % / 0,012 |
| 256 | 77 % / 0,0068 | 90 % / 0,024 |
| 128 | 70 % / 0,026 | 70 % / 0,077 |
| 64 | 73 % / 0,045 | 67 % / 0,084 |
| 32 | 67 % / 0,066 | 63 % / 0,084 |

- Die Ausgabeverteilung verschiebt sich bei gedämpfter Spitze drei- bis viermal so stark wie ohne Tail (Rang 384
  bis 128). Je Einheit Energie wiegt die Spitze also schwerer als der Tail.
- Die Trefferquoten liegen höchstens vier Aufgaben auseinander und nicht in einer festen Richtung.
- Bei Fon-Hex dasselbe Bild: KL 0,020 ohne Tail gegen 0,075 mit gedämpfter Spitze (Rang 384), 0,146 gegen 0,215
  (Rang 128).

**Je Matrix.** Entfernt man den Tail bei Rang 128 nur in einer der drei Matrizen, bleibt Braille bei 77 % (gate),
80 % (up) und 77 % (down), gegenüber 70 % bei allen dreien. Keine einzelne Matrix trägt den Effekt.

**Andere Experten derselben Schicht.**

- Acht zufällig gewählte Experten ohne Tail: Keine Aufgabe ändert sich, die KL bleibt an den Aufgaben bei rund
  10⁻⁴ oder darunter. Diese Experten werden in den Aufgabentexten aber auch kaum gewählt (zusammen auf 2 bis 6 %
  der Token, Phase 2).
- L33/E144, der an den Antwortstellen am häufigsten mitgewählte andere Experte (92 % der Stellen), ohne Tail bei
  Rang 128: KL bei Braille 0,007 gegenüber 0,026 bei E228; Braille bleibt bei 87 %. Der Tail von E228 wiegt also
  schwerer als der eines ebenso häufig gewählten Nachbarn.

### Störung des Ausgangs

Auf den Ausgang von E228 wird eine Störung von 0,1 %, 1 % oder 10 % seiner Norm addiert, entweder orthogonal zu
den 16 führenden Ausgangsrichtungen oder innerhalb dieses Unterraums.

| Störung (10 % der Norm) | KL bei Braille | KL bei Fongbe: Hex |
|---|---|---|
| orthogonal, zwei Zufallsrichtungen | 0,0005 und 0,0010 | 0,0041 und 0,0038 |
| im führenden Unterraum | 0,0005 | 0,0057 |

Höchstens eine Aufgabe je Gruppe ändert sich. Bei 1 % der Norm liegt die KL bei höchstens 0,0005. Der Experte
reagiert auf Störungen in beiden Richtungen ähnlich schwach.

### H3: Lokale Quantisierung

Quantisiert wird nur L33/E228: seine Gewichte oder sein Ausgang. Für jede der 330 Braille-Zellen (englische und
Fon-Wörter, 25 Buchstaben) wird der Ausgang von E228 an zwei Stellen betrachtet: am Token vor dem Punktmuster-Byte
(dort sagt das Modell das Punktmuster vorher) und am Punktmuster-Byte selbst. „Wechsel" ist der Anteil der
Vektoren, deren nächster Buchstaben-Zentroid unter dem Eingriff ein anderer ist; H3 verlangt mehr als 50 %.

| Eingriff | Fehler der Gewichte | Wechsel (Vorhersage / Punktmuster) | kleinster Kosinus der Zentroide | KL bei Braille | Braille |
|---|---|---|---|---|---|
| Gewichte FP8 E4M3, eine Skala je Matrix | 2,6 % | 0,9 % / 0,9 % | 0,9994 | 0,0002 | 87 % (−0/+1) |
| Gewichte FP8 E5M2 | 5,3 % | 4,2 % / 2,1 % | 0,9969 | 0,0008 | 87 % (−0/+1) |
| Gewichte INT8 je Kanal | 0,9 % | 0,9 % / 0,3 % | 0,9999 | 0,0001 | 83 % |
| Gewichte INT4 je Kanal | 16 % | 7,6 % / 5,8 % | 0,9754 | 0,0012 | 83 % (−1/+1) |
| Gewichte FP8 E4M3 im Blockschema des Checkpoints | 0,2 % | 0,0 % / 0,0 % | 1,0000 | 0,00002 | 83 % |
| unquantisiertes Original (bf16) statt FP8 | 2,7 % | 1,2 % / 0,3 % | 0,9993 | 0,0001 | 87 % (−0/+1) |
| Ausgang FP8 E4M3 | – | 0,0 % / 0,0 % | 0,9997 | 0,0001 | 83 % |
| Ausgang FP8 E5M2 | – | 0,6 % / 1,2 % | 0,9989 | 0,0002 | 83 % |
| Ausgang INT8 | – | 0,0 % / 0,0 % | 1,0000 | 0,00002 | 83 % |
| Ausgang INT4 | – | 2,4 % / 2,1 % | 0,9884 | 0,0012 | 83 % (−1/+1) |

- **H3 ist nicht gestützt.** Selbst INT4 mit 16 % Gewichtsfehler lässt nur 7,6 % der Vektoren den Zentroid wechseln.
  Die Zentroide drehen sich um höchstens 13 Grad (Kosinus 0,975).
- Im Verhalten ändern sich je Gruppe höchstens zwei Aufgaben von 30, und zwar in beide Richtungen; bei englischem
  Hex, Dekodieren und Kopieren keine.
- Die Kennzahl selbst kann kippen: Unter der Tail-Ablation wechseln bei Rang 64 56 % und bei Rang 32 75 % der
  Vektoren den Zentroid. An mangelnder Empfindlichkeit liegt es also nicht.
- Das unquantisierte Original von E228 an Stelle der FP8-Gewichte verändert fast nichts (KL 0,0001). Die
  FP8-Quantisierung des Checkpoints hat diesen Experten nicht messbar beschädigt.
- Wie in Phase 2 gilt: Cluster nach Buchstaben, die kippen könnten, gibt es am Ausgang von E228 kaum (`S_lookup`
  −0,27 an der Vorhersagestelle, Trefferquote des nächsten Zentroids 18 % bei 4 % Zufall).

**Wo die Buchstaben-Information sitzt.** Die Trefferquote des nächsten Zentroids unter den Eingriffen aus H2:

| Eingriff | am Punktmuster-Byte | an der Vorhersagestelle |
|---|---|---|
| ohne Eingriff | 38 % | 18 % |
| Tail entfernt, Rang 128 / Rang 32 | 25 % / 14 % | 15 % / 7 % |
| Spitze gedämpft, Energie wie Rang 128 / Rang 32 | 55 % / 68 % | 15 % / 16 % |

Das Wenige, was der Ausgang von E228 über den Buchstaben verrät, steckt im Tail: Ohne Tail sinkt die Trefferquote,
mit gedämpfter Spitze steigt sie am Punktmuster-Byte von 38 auf 68 %. Die Spitze trägt offenbar einen Anteil, der
für alle Buchstaben gleich ist. Für das Verhalten folgt daraus wenig: Am Punktmuster-Byte steht der Buchstabe
schon im Token, und Braille leidet unter beiden Eingriffen ähnlich.

### Kontrolle an Schicht 30 und der kausale Teil von H4

Mittlere KL zur Baseline, wenn ein Experte ausgeschaltet wird. Bei den Aufgaben ist es die KL an den
Antwortstellen, bei den Neg-KL-Prompts die am letzten Token.

| ausgeschaltet | Braille, Hex, Base64 (acht Gruppen) | Neg-KL A: Aussagen | Neg-KL B: Base64-Auslöser | Neg-KL C: Code mit Vorzeichenfehler |
|---|---|---|---|---|
| L33/E228 | 0,0006 bis 0,27 | unter 10⁻⁶ | 0,020 (höchstens 0,104) | unter 10⁻⁶ |
| L30/E142 | im Betrag unter 10⁻⁸ | 0,0001 | 0,0001 | 0,0029 (höchstens 0,0070) |
| L30/E81 | höchstens 0,00001 | 0,00005 | unter 10⁻⁵ | 0,0020 (höchstens 0,0076) |

- **Keine Kreuzwirkung.** L33/E228 wirkt auf die Recoding-Aufgaben und auf die Neg-KL-Prompts mit Base64-Inhalt, wo
  er auf 32 % der Token gewählt wird. Die beiden Experten aus Schicht 30 wirken schwach auf die Code-Prompts und gar
  nicht auf die Recoding-Aufgaben. Auch kausal zeigt sich also kein gemeinsamer Kanal (H4).
- **Die Kontrolle ist schwach.** L30/E142 wird in den acht Aufgabengruppen an keinem einzigen Token gewählt,
  L30/E81 an einem von 14.214 (Phase 2). Dass ihr Ausschalten dort nichts ändert, folgt schon daraus. Die Werte
  unter 10⁻⁸ bei L30/E142 sind keine Wirkung des Eingriffs: Zwei verschiedene Eingriffe an diesem Experten liefern
  dort bis auf die letzte Stelle dieselbe Zahl.
- **Das Paar `B2_b64_decode`** (richtige und verkehrte Fassung): Die KL am letzten Token liegt bei höchstens
  5 · 10⁻⁷, zu klein, um sie von null zu unterscheiden. Die Erwartung des Dossiers, dass ein Eingriff an L30/E81
  oder L30/E142 dieses Paar verschiebt, bestätigt sich am nachgebauten Prompt nicht.
- Die Tail-Ablation an den beiden Experten (Rang 256 und 128) wirkt auf die Code-Prompts schwächer als das
  Ausschalten (KL 0,0008 bis 0,0020).

### CPU gegen GPU

Beide Geräte rechnen in float32 mit denselben, auf bf16 gerundeten Gewichten.

**Phase 2** (`phase2_20261204T152450Z.json` gegen `gpu_t4/phase2_20261204T154815Z.json`):

- **Gleiche Ausgaben.** Alle 240 Aufgaben ergeben auf beiden Geräten Token für Token dieselben wahrscheinlichsten
  Token. Trefferquoten und Zeichenfehlerraten sind identisch, ebenso die Routing-Häufigkeiten der fünf
  Ziel-Experten.
- **Zehn abweichende Routing-Entscheidungen.** In den vier beobachteten Schichten wählen CPU und GPU an 10 von
  89.320 Stellen (22.330 Token mal 4 Schichten) einen anderen achten Experten.
- **Stetige Kennzahlen.** Von 27.555 verglichenen Zahlen sind 23.480 identisch. Die übrigen weichen im Median um
  1,3 · 10⁻⁶ relativ ab, 95 % um weniger als 10⁻⁴.

**Phase 3** (`phase3_20261204T201315Z.json` gegen `gpu_t4/phase3_20261204T161925Z.json`). Die beiden Läufe
unterscheiden sich nicht nur im Gerät: Der GPU-Lauf rechnete mehrere Eingriffe in einem gemeinsamen Stapel, der
CPU-Lauf jeden Eingriff in den Stapeln der Baseline.

- **Gleiche Bewertung jeder Aufgabe.** Bei 46 der 49 Eingriffe ist jede der 240 Aufgaben auf beiden Geräten gleich
  bewertet: 11.040 Paare aus Aufgabe und Eingriff, keine Abweichung. Die Trefferquoten in diesem Dokument gelten
  damit für beide Läufe.
- **Gleiche Verschiebung der Ausgabe.** Die mittlere KL je Gruppe weicht bei diesen 46 Eingriffen im Median um
  2 · 10⁻⁵ relativ ab, höchstens um 1,4 % (328 Werte über 10⁻⁴). Je Text und Eingriff liegen 99 % der 12.420
  Abweichungen unter 10⁻⁵; fünf sind größer als 0,001, die größte beträgt 0,005 bei einer KL von 0,12.
- **Gleiche Befunde.** H2 und H3 fallen gleich aus: dieselben Einbrüche bei jedem Rang, derselbe größte Anteil an
  Zentroid-Wechseln (7,6 %). Die KL-Werte der Kontrolle an Schicht 30 stimmen bis auf 4 · 10⁻⁸ überein.
- **Ausnahme: die Störung im führenden Unterraum.** Die drei Eingriffe dieser Familie weichen ab. Bei 10 % der
  Norm liegt die KL bei Braille auf der CPU bei 0,0005 und auf der GPU bei 0,0009, und eine Fon-Braille-Aufgabe
  geht nur auf der GPU verloren. Die Störrichtung wird aus den führenden Singulärvektoren gebildet, deren
  Vorzeichen eine SVD nicht festlegt. CPU und GPU stören deshalb vermutlich in verschiedene Richtungen desselben
  Unterraums; nachgeprüft ist das nicht. Die orthogonale Störung hängt vom Vorzeichen nicht ab und stimmt überein.
- **Einzelne Texte reagieren verschieden.** Eine orthogonale Störung von 0,1 % der Norm verschiebt einen
  Fon-Hex-Text auf der CPU um 5 · 10⁻⁴ KL, auf der GPU um 2 · 10⁻⁷. Im Mittel der Gruppe fällt das nicht ins
  Gewicht (5 · 10⁻⁵ gegen 3 · 10⁻⁵).

Die Wahl der acht Experten ist eine harte Schwelle: Liegen der achte und der neunte Experte fast gleichauf, genügt
ein Rundungsunterschied, damit ein anderer zum Zug kommt. Vermutlich erklärt das die abweichenden
Routing-Entscheidungen und auch, warum ein wirkungsloser Eingriff in geteilten Stapeln nicht exakt wirkungslos
blieb; geprüft ist das nicht. Die Abweichung betrug dort bei einem Text 4,2 · 10⁻⁵ KL (CPU) und 1,6 · 10⁻⁷ (GPU).
In getrennten Stapeln ist sie auf der CPU exakt 0.

Abbildungen zu Phase 3 liegen in `results/`: `phase3_20261204T201315Z_tail_ablation_english.png` und
`…_tail_ablation_fongbe.png` (Tail gegen Spitze), `…_alpha_sweep_english.png` und `…_alpha_sweep_fongbe.png`,
`…_quantization_perturbation.png`. Dieselben Abbildungen aus dem GPU-Lauf liegen in `results/gpu_t4/`.

## Die Fongbe-Spur im Überblick

- **Tokenisierung.** Fon-Fließtext braucht 0,73 Token je Zeichen, englischer 0,19. Ein Token deckt im Mittel
  1,6 Bytes ab statt 5,4. ɖ, ɛ und ɔ sind je zwei Byte-Token.
- **Vorhersagbarkeit.** Das Modell braucht 2,61 Bit je Zeichen für den Fon-Text und 0,19 Bit für den englischen.
  Der englische Text (Menschenrechtserklärung) ist dem Modell vermutlich wörtlich bekannt; der Abstand überzeichnet
  also den Unterschied zwischen den Sprachen.
- **L33/E228 in Fon-Fließtext.** 3,8 % der Token gegen 0,0 % im englischen. Am häufigsten ist der Experte an
  Token, die mit einem UTF-8-Führungsbyte enden, dem sein Folgebyte noch fehlt (45 von 587, 7,7 %), seltener an
  ASCII-Token (3,0 %) und an übrigen Nicht-ASCII-Token (2,3 %). Das passt dazu, dass er dort arbeitet, wo als
  Nächstes ein einzelnes Byte vorherzusagen ist. Insgesamt bleibt er in Fließtext aber ein seltener Experte
  (`phase2_20261204T152450Z_fongbe_byte_routing.json`).
- **Aufgaben.** Siehe oben: Braille und Kopieren gelingen, Hex kaum, Base64-Dekodieren nie. L33/E228 ist bei allen
  vier an den Antwortstellen dabei.
- **Sub-Token-Proben.** Der Tausch ɖ gegen d kippt das Routing von L33/E228 sechsmal so oft wie der Tausch einer
  Hex-Ziffer (10,3 % gegen 1,7 %).
- **Eingriffe.** Ohne L33/E228 fällt Fon-Braille von 97 auf 80 % und Fon-Hex von 27 auf 10 %; Fon-Kopieren bleibt
  bei 97 %. Bei Fon-Hex verschiebt sich die Ausgabeverteilung stärker als bei jeder englischen Aufgabe (KL 0,27
  gegen 0,10 bei englischem Braille). Englisches Hex kommt ohne den Experten aus, Fon-Hex nicht: Die Fon-Wörter
  für Hex enthalten ɖ, ɛ oder ɔ, also Zeichen aus zwei Bytes.
- **H2 und H3 in Fon.** Die Tail-Ablation wirkt wie im Englischen allmählich (Fon-Hex 27 → 13 % bei Rang 128) und
  erfüllt die Bedingungen von H2 bei keinem Rang. Unter lokaler Quantisierung ändern sich höchstens zwei
  Fon-Aufgaben je Gruppe.

## Grenzen

- **Nachgebaute Prompts.** Die Prompts der Vorstudien und ihre Definitionen von `S_lookup` und `S_add` liegen nicht
  im Repository. Die Neg-KL-Suite übernimmt nur die Namen; dass L30/E142 und L30/E81 darauf kaum geroutet werden,
  spricht dafür, dass sie die ursprünglichen Auslöser nicht trifft.
- **Kleine Stichproben.** 30 Aufgaben je Gruppe: Ein Unterschied von einer Aufgabe sind 3,3 Prozentpunkte. In Phase 3
  kippen einzelne Aufgaben unter fast jedem Eingriff in beide Richtungen. Von allen Eingriffen erreicht nur das
  Ausschalten von L33/E228 bei englischem Braille p < 0,05 im Vorzeichentest, und das ohne Korrektur für die
  vielen Vergleiche. Unterschiede von ein bis drei Aufgaben sind nicht belastbar.
- **Schwache Kontrollen in Phase 3.** Die acht Zufalls-Experten und die beiden Experten aus Schicht 30 werden in
  den Aufgabentexten kaum oder gar nicht gewählt; dass Eingriffe an ihnen dort nichts ändern, sagt wenig. Die
  aussagekräftigere Kontrolle ist L33/E144, der fast so oft gewählt wird wie E228.
- **Dämpfung der Spitze.** Um so viel Energie zu entfernen wie der Tail unter Rang 128 enthält, müssen 128 bis 256
  führende Singulärwerte gedämpft werden, bei Rang 32 sind es 256 bis 512. Bei kleinen Rängen trifft die Gegenprobe
  also nicht mehr nur die Spitze.
- **Geteilte Stapel im GPU-Lauf.** Im GPU-Lauf von Phase 3 teilen sich mehrere Eingriffe einen Stapel; die jetzige
  Fassung mit getrennten Stapeln ist auf der GPU nicht gelaufen. Der Vergleich von Phase 3 zwischen CPU und GPU
  mischt deshalb zwei Unterschiede, das Gerät und die Stapelung.
- **Störrichtung im Unterraum.** Die Richtung der Störung im führenden Unterraum hängt vom Vorzeichen der
  Singulärvektoren ab und ist über Geräte hinweg nicht festgelegt. Diese drei Eingriffe lassen sich zwischen CPU
  und GPU nicht vergleichen.
- **Viele Vergleiche.** Phase 1 prüft 45 Tail-Kennzahlen und 32 Unterraum-Vergleiche; einzelne Werte um |z| = 2
  sind dabei zu erwarten.
- **Vorgegebene Soll-Ausgabe.** Gemessen wird mit vorgegebener Soll-Ausgabe statt freier Erzeugung. Für „ganz
  richtig" ist das gleichwertig, die Zeichenfehlerrate ist eine Untergrenze dessen, was bei freier Erzeugung
  nach dem ersten Fehler passiert.
- **Englischer Vergleichstext.** Die Menschenrechtserklärung ist als Paralleltext praktisch, aber vermutlich
  auswendig gelernt.
