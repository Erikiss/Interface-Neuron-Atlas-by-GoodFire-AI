"""Local observations, keyed independently of Goodfire poles."""

import csv
import hashlib
import io
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

GT = "https://clusters.timaeus.co/explorer?run=clusters%2Fpythia-1.4b%2F"
AUX = "https://clusters.timaeus.co/explorer?run=clusters%2Fpythia-1.4b-46m-aux-pcs%2F"
EXAMPLE = Path(__file__).with_name("example.csv")
SAMPLE = {
    "run": "pythia-1.4b",
    "version": "example-2026-12-21",
    "model": "pythia-1.4b",
    "kind": "GT",
    "source": GT,
    "coverage": "4.5M · Teilindex laut Auftrag vom 21.12.2026",
    "total": 13531,
}


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid", str_min_length=1)
    run: str
    version: str
    model: str
    kind: Literal["GT", "Aux"]
    source: str = Field(pattern=r"^https?://")
    coverage: str
    total: int | None = Field(default=None, gt=0)
    revision: str = "unbekannt"
    license: str = "unbekannt"
    retrieved: str = "unbekannt"
    sha256: str = Field(pattern="^[0-9a-f]{64}$")

    @field_validator("source")
    @classmethod
    def validate_source(cls, value: str) -> str:
        parsed = urlsplit(value)
        if not parsed.hostname or parsed.username is not None or any(c.isspace() for c in value):
            raise ValueError("Öffentliche Quell-URL ohne Anmeldedaten erwartet")
        return value


class Observation(Run):
    cluster: int = Field(ge=0, le=10**18 - 1)
    token: str
    count: int = Field(gt=0)
    size: int = Field(gt=0)


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run: str
    version: str
    q: str = ""
    mode: Literal["word", "substring", "exact", "id"] = "word"
    case: bool = False
    minimum: int = Field(default=1, ge=1, le=2**63 - 1)


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix.lower() == ".csv":
            reader = csv.DictReader(stream, strict=True)
            try:
                if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                    raise ValueError("Zeile 1: ungültige Spalten")
                for row in reader:
                    yield reader.line_num, row
            except csv.Error as exc:
                raise ValueError(f"Zeile {reader.reader.line_num}: {exc}") from exc
        else:
            for n, line in enumerate(stream, 1):
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("Objekt erwartet")
                    yield n, row
                except ValueError as exc:
                    raise ValueError(f"Zeile {n}: {exc}") from exc


def serialize(rows, fmt):
    if fmt == "csv":
        buf = io.StringIO(newline="")
        writer = csv.DictWriter(buf, fieldnames=list(Observation.model_fields))
        writer.writeheader()
        writer.writerows(rows)
        return buf.getvalue()
    if fmt == "ndjson":
        return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False) + "\n"
    raise ValueError("csv, json oder ndjson erwartet")


class Index:
    def __init__(self, directory: Path):
        self.path = directory / "susceptibility.sqlite3"

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS runs(run TEXT,version TEXT,metadata TEXT,PRIMARY KEY(run,version));
        CREATE TABLE IF NOT EXISTS clusters(run TEXT,version TEXT,cluster INTEGER,size INTEGER,PRIMARY KEY(run,version,cluster));
        CREATE TABLE IF NOT EXISTS tokens(run TEXT,version TEXT,cluster INTEGER,token TEXT,count INTEGER,PRIMARY KEY(run,version,cluster,token));
        CREATE INDEX IF NOT EXISTS forms ON tokens(run,version,token);
        CREATE TABLE IF NOT EXISTS experiments(name TEXT PRIMARY KEY,data TEXT);
        """)
        return db

    def ingest(self, path, metadata=None):
        checksum = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
        digest = checksum.hexdigest()
        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError("Metadaten müssen ein JSON-Objekt sein")
        if metadata and metadata.get("sha256", digest) != digest:
            raise ValueError("SHA-256 stimmt nicht mit der Eingabedatei überein")
        added = 0
        n = 0
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for n, row in records(path):
                try:
                    if None in row:
                        raise ValueError("zusätzliche Spalte")
                    if row.get("total") == "":
                        row["total"] = None
                    if metadata and any(k in metadata for k in row):
                        raise ValueError("doppelte Metadaten")
                    data = {**(metadata or {}), **row}
                    data.setdefault("sha256", digest)
                    item = Observation.model_validate(data)
                    if item.count > item.size:
                        raise ValueError("Vorkommen > Clustergröße")
                    key = (item.run, item.version)
                    meta = item.model_dump_json(include=set(Run.model_fields))
                    db.execute("INSERT OR IGNORE INTO runs VALUES(?,?,?)", (*key, meta))
                    if (
                        db.execute("SELECT metadata FROM runs WHERE run=? AND version=?", key).fetchone()[0]
                        != meta
                    ):
                        raise ValueError("widersprüchliche Laufdaten")
                    cid = (*key, item.cluster)
                    db.execute("INSERT OR IGNORE INTO clusters VALUES(?,?,?,?)", (*cid, item.size))
                    if (
                        db.execute(
                            "SELECT size FROM clusters WHERE run=? AND version=? AND cluster=?", cid
                        ).fetchone()[0]
                        != item.size
                    ):
                        raise ValueError("widersprüchliche Clustergröße")
                    ident = (*cid, item.token)
                    added += db.execute(
                        "INSERT OR IGNORE INTO tokens VALUES(?,?,?,?,?)", (*ident, item.count)
                    ).rowcount
                    if (
                        db.execute(
                            "SELECT count FROM tokens WHERE run=? AND version=? AND cluster=? AND token=?",
                            ident,
                        ).fetchone()[0]
                        != item.count
                    ):
                        raise ValueError("widersprüchliche Häufigkeit")
                except (ValueError, OverflowError) as exc:
                    raise ValueError(f"Zeile {n}: {exc}") from exc
            if not n:
                raise ValueError("Zeile 1: keine Daten")
        return added

    def runs(self):
        with closing(self.connect()) as db:
            return [
                dict(json.loads(meta), local=num)
                for meta, num in db.execute(
                    "SELECT metadata,count(*) FROM runs JOIN clusters USING(run,version) GROUP BY run,version ORDER BY run,version"
                )
            ]

    def search(self, query: Query):
        sql = """SELECT metadata,cluster,token,count,size FROM tokens JOIN clusters USING(run,version,cluster)
        JOIN runs USING(run,version) WHERE run=? AND version=? AND count>=?"""
        args = [query.run, query.version, query.minimum]
        term = query.q if query.case else query.q.casefold()
        if query.mode == "id" and term:
            if not re.fullmatch("[Cc]?[0-9]{1,18}", term):
                raise ValueError("Cluster-ID erwartet")
            sql += " AND cluster=?"
            args.append(int(term.lstrip("Cc")))
        elif query.mode == "exact" and query.case and term:
            sql += " AND token=?"
            args.append(term)
        word = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)")
        with closing(self.connect()) as db:
            for meta, c, t, n, s in db.execute(sql + " ORDER BY count DESC,cluster,token", args):
                value = t if query.case else t.casefold()
                if term and (
                    (query.mode == "exact" and value != term)
                    or (query.mode == "word" and not word.search(value))
                    or (query.mode == "substring" and term not in value)
                ):
                    continue
                yield dict(json.loads(meta), cluster=c, token=t, count=n, size=s)

    def detail(self, run: str, version: str, cluster: int):
        rows = list(self.search(Query(run=run, version=version, q=str(cluster), mode="id")))
        if not rows:
            raise ValueError("Cluster nicht lokal vorhanden")
        return rows

    def compare(self, run: str, version: str, left: int, right: int):
        return [self.detail(run, version, c) for c in (left, right)]

    def experiments(self):
        with closing(self.connect()) as db:
            return {k: json.loads(v) for k, v in db.execute("SELECT name,data FROM experiments")}
