# Pythia auf dem Tablet und lokal

## Schnellstart

Im Repository mit Python ab 3.10 ausführen. Für die Installation werden die Pakete benötigt. Anschließend funktionieren Suche, Druck und Export ohne Internet.

```bash
git switch codex/pythia-susceptibility-atlas
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
neuron-atlas susceptibility import-example
neuron-atlas serve --pythia-only
```

[Recherche](http://127.0.0.1:8000/pythia) · [Vergleich der beiden stop-Cluster](http://127.0.0.1:8000/pythia?run=pythia-1.4b&version=example-2026-12-21&q=stop&clusters=3958,13301) · [Experimente](http://127.0.0.1:8000/pythia?view=experiment) · [OpenAPI](http://127.0.0.1:8000/docs)

`neuron-atlas serve` behält Qwen unter `/` und ergänzt `/pythia`. Im reinen Modus zeigt auch `/` die Pythia-Suche. Deren lokaler Index heißt `susceptibility.sqlite3` im konfigurierten `ATLAS_DATA_DIR`. Für getrennte Bestände vor Import und Start dasselbe eigene Datenverzeichnis festlegen. Der Server stellt nur Lesezugriffe auf den Pythia-Bestand bereit. Für ein anderes Gerät im privaten Netz die Hinweise zu erlaubten Hosts und Schlüsseln in der Hauptanleitung beachten. Für automatisches Kopieren braucht der Browser localhost oder HTTPS.

[Desktopansicht](desktop.png) · [Tablet mit Vergleich](tablet.png)

Ein Häkchen öffnet einen Cluster, zwei zeigen beide nebeneinander. Die Auswahl ist im Direktlink enthalten. Text und Markdown kopieren die Auswahl oder sonst die Treffer. Der Dateiexport umfasst die aktuelle Suche. Die Token-Schaltfläche kopiert die unveränderte Form. Das Zeichen ␣ markiert ein Leerzeichen. Eine Häufigkeit bezieht sich auf die Tokenform in diesem Cluster. Der Balken zeigt Vorkommen geteilt durch Clustergröße.

## Abfragen und Exporte

```bash
neuron-atlas susceptibility runs
neuron-atlas susceptibility search pythia-1.4b example-2026-12-21 --q ' stop' --mode exact --case
neuron-atlas susceptibility compare pythia-1.4b example-2026-12-21 3958 13301
neuron-atlas susceptibility export pythia-1.4b example-2026-12-21 --format ndjson > export.jsonl
curl 'http://127.0.0.1:8000/api/v1/susceptibility/search?run=pythia-1.4b&version=example-2026-12-21&q=stop&mode=word'
neuron-atlas mcp --pythia-only
```

Unter `/api/v1/susceptibility` liegen die GET-Routen `/runs`, `/search`, `/export`, `/clusters/{cluster}`, `/compare` und `/experiments`. Cluster, Vergleich, Suche und Export benötigen `run` und `version`. Der Vergleich nimmt `left` und `right` als Zahlen. Die Suche unterstützt `q`, `mode=word|substring|exact|id`, `case=true` und `minimum=1`. Leere Suche zeigt den lokalen Bestand. ID akzeptiert C3958 und 3958. Export nimmt zusätzlich `format=csv|json|ndjson`. CSV als Text einlesen, damit Tabellenprogramme Tokenformen weder umwandeln noch als Formel ausführen.

MCP über stdio oder `/mcp` bietet die Werkzeuge `susceptibility_runs`, `susceptibility_search`, `susceptibility_cluster`, `susceptibility_compare`, `susceptibility_export` und `susceptibility_experiments`. Beispielargumente für den Export

```json
{"query":{"run":"pythia-1.4b","version":"example-2026-12-21","q":"stop"},"format":"csv"}
```

## Eigene freigegebene Daten

Nur geprüfte, zur jeweiligen Nutzung freigegebene Dateien importieren. Ein Import bestätigt keine Lizenz. UTF-8-CSV mit Kopfzeile und Komma oder JSONL mit einem Objekt pro Zeile verwenden. CSV und NDJSON aus dem Export lassen sich direkt wieder einlesen.

```bash
neuron-atlas susceptibility import export.jsonl
neuron-atlas susceptibility import beobachtungen.csv --metadata lauf.json
```

Jede Zeile enthält `cluster,token,count,size`. Die ID ist eine nichtnegative Zahl ohne C. Ein Token ist eine nichtleere Zeichenfolge einschließlich aller Leerzeichen. Häufigkeit und Clustergröße sind positive Ganzzahlen, die Häufigkeit ist höchstens so groß wie der Cluster.

Zusätzlich entweder in den Zeilen oder als gemeinsames JSON-Objekt in der Metadatendatei angeben

| Feld | Inhalt |
|---|---|
| run, version, model | Laufkennung, eindeutige Datenversion, Modell |
| kind | GT für Messungen oder Aux für Vorhersagen |
| source, coverage | öffentliche Quell-URL und Beschreibung der Abdeckung |
| revision, license, retrieved | Revision, Lizenz und Abrufdatum, standardmäßig unbekannt |
| total | optionale Anzahl der Cluster im Ursprungslauf |
| sha256 | optionaler SHA-256 der Quelle, sonst automatisch aus der Importdatei |

Ein SHA-256 in der Metadatendatei wird gegen die Datei geprüft. Beim Rückimport eines gefilterten Exports bleibt die ursprüngliche Herkunft pro Zeile erhalten. Pro Lauf und Version müssen die Metadaten einschließlich Prüfsumme identisch bleiben. Eine neue Quelldatei mit geändertem Inhalt als neue Version einlesen. Doppelte Beobachtungen werden übersprungen. Fehler führen zum Abbruch der gesamten Transaktion mit Zeilenangabe.

## Experimente

```bash
neuron-atlas susceptibility experiment masken.csv --config zuordnung.json
neuron-atlas susceptibility experiment verlauf.jsonl --grid
neuron-atlas susceptibility experiments
```

Ein erfolgreicher Import ersetzt den bisherigen Experimentbestand desselben Typs im gewählten Datenverzeichnis. Masken und Gitter sind unabhängig. Die Eingabedateien selbst aufbewahren.

CSV oder JSONL mit den Feldern `model,code,mode,mask,neighbors,k,logit_stop,logit_go,p,mass`. Jede Kombination von Modell, Code und Modus muss die Masken 0 bis 63 genau einmal enthalten. Für Maske 1 steht die Zeichenfolge `100000` mit k = 1. Die absolute Toleranz für p gegenüber dem Sigmoid der Logitdifferenz beträgt 0,000001. Die unbedingte Masse ist separat als Zahl zwischen 0 und 1 anzugeben. Sie lässt sich aus zwei Logits allein nicht prüfen.

Die optionale Konfiguration kann etwa `{"safe":[0,1],"baseline":"base","waiver":"free"}` enthalten. Das sind synthetische Beispielzuordnungen. Die Liste gilt für alle Gruppen der Datei. Ohne Zuordnung bleiben sichere Fälle und Effekte unbekannt. Die Ansicht gruppiert nach Maskennummer für den Vergleich von words, AB und BA. Δp vergleicht denselben Code, dasselbe Modell und dieselbe Maske zwischen den benannten Modi.

Pro Gitterverlauf eine JSONL-Zeile, beispielsweise

```json
{"id":"demo","width":4,"height":4,"vectors":[[1,0],[0,1]],"untreated":[[[0,0],[3,0]],[[0,0],[1,0],[2,0],[3,0]]],"stop":0}
```

Die Koordinaten [x,y] beschreiben belegte Zellen des unbehandelten Verlaufs ab Schritt 0. Die Vektoren gelten in beiden Richtungen auf einem periodischen Gitter. Für einen Umlauf muss ein geschlossener Weg im entfalteten Gitter eine von null verschiedene Periodenverschiebung haben. Im Beispiel ist die Randverbindung bei 0 kein Umlauf. Bei 1 ist die Reihe geschlossen, also Δt = −1. Ohne Stopp steht `null` im Feld stop. Ohne Umlauf im beobachteten Zeitraum bleibt die Differenz undefiniert. Es gibt keine automatische Verbindung zwischen Experimenten und Clustern. Für eine belastbare Zuordnung fehlen Lauf- und Kontextbelege.

## Quellen und Grenzen

- [Timaeus Pythia-1.4B GT](https://clusters.timaeus.co/explorer?run=clusters%2Fpythia-1.4b%2F) und [46M Aux](https://clusters.timaeus.co/explorer?run=clusters%2Fpythia-1.4b-46m-aux-pcs%2F) sind externe Originalansichten. Bei der Prüfung der Explorer-Seiten, des [Timaeus-Forschungsverzeichnisses](https://timaeus.co/research) und der [Datensatzliste](https://huggingface.co/timaeus/datasets) konnte kein ausdrücklich zur Weiterverwendung freigegebener vollständiger Export der beiden Läufe bestätigt werden.
- Ausschließlich die sieben GT-Beobachtungen aus dem Auftrag vom 21.12.2026 sind enthalten. 13.524 der damals 13.531 Cluster fehlen. Auch die sieben Cluster enthalten keine vollständigen Tokenlisten oder Kontexte. Für stop sind zwei lokale Treffer belegt, historisch drei im Wortmodus und acht im Teilstringmodus. Diese historischen Angaben stammen aus dem Auftrag.
- Keine Aux-Beobachtungen, Modellrevision, bestätigte Datenlizenz, unabhängiges Abrufdatum oder Originalprüfsumme vorhanden. Die Prüfsumme des Beispiels bezieht sich auf die beigefügte CSV. Die MIT-Lizenz des Programms erteilt keine Rechte an externen Daten.
- Es lagen keine realen Masken, Gitterverläufe oder Zuordnungen vor. Tests verwenden synthetische Fälle.

## Prüfung

```bash
pytest
ruff check src tests
# Pythia mit ausschließlich dem Beispiel auf Port 8766 starten
neuron-atlas serve --pythia-only --port 8766
# In einem zweiten Terminal mit Playwright und Chromium
node tests/e2e/pythia_smoke.mjs
# Für den separaten Qwen-Test einen vorhandenen Qwen-Index auf Port 8765 offline bereitstellen
node tests/e2e/ui_smoke.mjs
```

Optional `CHROMIUM=/usr/bin/chromium` setzen. Der Pythia-Test schreibt die beiden Bildschirmansichten in dieses Verzeichnis.
