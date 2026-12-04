# Ergebnisse: SVD-Tail-Experiment an Qwen3.6-35B-A3B

Stand: 4. Dezember 2026. Die Phasen 0 bis 2 sind gelaufen und unten ausgewertet. **Phase 3 (kausale Eingriffe,
H2 und H3) läuft noch**; ihre Abschnitte sind als offen markiert und werden nachgetragen.

Alle Zahlen stammen aus den JSON-Dateien in `results/`; die Datei steht jeweils dabei. Wie gerechnet wurde und wo
die Umsetzung vom Dossier abweicht, steht in `README.md`.

## Kurzfassung

| | Hypothese | Befund |
|---|---|---|
| H1 | Der Tail des Spektrums von L33/E228 weicht von den anderen Experten der Schicht ab (\|z\| > 2,5). | **Nicht gestützt.** Größter \|z\| der neun Tail-Kennzahlen: 0,29. Auch keiner der vier Neg-KL-Experten kommt über 1,37. Im unquantisierten Original dasselbe. |
| H2 | Ohne Tail bleiben über 90 % der Norm, aber Braille und Base64-Dekodieren brechen ein, Kopieren nicht. | **Offen (Phase 3).** Fest steht schon: Über 90 % der Norm bleiben nur beim Kappen auf Rang 384. Schon bei Rang 256 sind es 87 bis 88 %. |
| H3 | Lokale Quantisierung an L33/E228 kippt die Character-Lookup-Zentroide. | **Offen (Phase 3).** Fest steht schon: Am Ausgang von E228 bilden die Buchstaben keine Cluster, die kippen könnten (`S_lookup` −0,39 statt 0,72 in der Vorstudie). |
| H4 | L33/E228 und der Neg-KL-Subcircuit teilen einen Unterraum. | **In Gewichten und Aktivierungen kein Hinweis.** Hauptwinkel und Router-Kosinus liegen in der Streuung der übrigen Experten; gemeinsam geroutet werden sie auf höchstens 2,8 % der Token, so oft wie bei Unabhängigkeit zu erwarten. Der kausale Teil ist offen (Phase 3). |

Zur Fongbe-Spur bisher: Das Modell kann Fon-Wörter in Braille setzen (97 % richtig) und Base64 mit Fon-Text
kopieren (97 %), aber kaum in Hex umsetzen (27 %) und gar nicht aus Base64 dekodieren (0 %). L33/E228 wird bei
diesen Aufgaben genauso sicher geroutet wie im Englischen. In Fon-Fließtext ist der Experte auf 3,8 % der Token
aktiv, in englischem Fließtext auf keinem einzigen.

## Was gelaufen ist

| Phase | Ergebnisdatei | Dauer | Gerät |
|---|---|---|---|
| 0 Architektur | `phase0_20261204T140713Z.json` | 10 s | 4 CPU-Kerne |
| 1 Gewichte | `phase1_20261204T142135Z.json` | 15 min | 4 CPU-Kerne |
| 2 Aktivierungen | `phase2_20261204T152450Z.json` | 16 min | 4 CPU-Kerne |
| 3 Eingriffe | läuft | | 4 CPU-Kerne |

Phase 2 lief zweimal, weil die erste Fassung der Auswertung gleiche Zeilen mehrfach in die Spektren des
DeltaNet-Ausgangs zählte (die Aufgaben-Prompts beginnen alle mit demselben Chat-Vorspann). Verhalten und Routing
sind in beiden Läufen identisch (gleicher Hash über die Modellausgaben); im Repository liegt der zweite Lauf.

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

Läuft. Der Lauf rechnet rund 50 Eingriffe an L33/E228 über 270 Texte (15.563 Token): Tail-Ablation bei sechs
Rängen, je Matrix einzeln, Dämpfung der führenden Singulärwerte, zwei Kontrollen mit anderen Experten, das
Routing-Gewicht von 0 bis 2, Störungen orthogonal und parallel zum führenden Unterraum und lokale Quantisierung
(FP8 E4M3 und E5M2, INT8, INT4) an Gewichten und am Ausgang.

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

## Grenzen

- **Nachgebaute Prompts.** Die Prompts der Vorstudien und ihre Definitionen von `S_lookup` und `S_add` liegen nicht
  im Repository. Die Neg-KL-Suite übernimmt nur die Namen; dass L30/E142 und L30/E81 darauf kaum geroutet werden,
  spricht dafür, dass sie die ursprünglichen Auslöser nicht trifft.
- **Kleine Stichproben.** 30 Aufgaben je Gruppe: Ein Unterschied von einer Aufgabe sind 3,3 Prozentpunkte.
- **Viele Vergleiche.** Phase 1 prüft 45 Tail-Kennzahlen und 32 Unterraum-Vergleiche; einzelne Werte um |z| = 2
  sind dabei zu erwarten.
- **Vorgegebene Soll-Ausgabe.** Gemessen wird mit vorgegebener Soll-Ausgabe statt freier Erzeugung. Für „ganz
  richtig" ist das gleichwertig, die Zeichenfehlerrate ist eine Untergrenze dessen, was bei freier Erzeugung
  nach dem ersten Fehler passiert.
- **Englischer Vergleichstext.** Die Menschenrechtserklärung ist als Paralleltext praktisch, aber vermutlich
  auswendig gelernt.
