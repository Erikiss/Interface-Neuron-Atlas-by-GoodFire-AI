"""Validation and analysis independent of the cluster index."""

import json
import math
from collections import defaultdict
from contextlib import closing

from pydantic import BaseModel, ConfigDict, Field

from .index import records


class Mask(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_min_length=1)
    model: str
    code: str
    mode: str
    mask: int = Field(ge=0, lt=64)
    neighbors: str = Field(pattern="^[01]{6}$")
    k: int
    logit_stop: float
    logit_go: float
    p: float = Field(ge=0, le=1)
    mass: float = Field(ge=0, le=1)


class Mapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    safe: list[int] | None = None
    baseline: str | None = None
    waiver: str | None = None


class Trace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    vectors: list[tuple[int, int]] = Field(min_length=1)
    untreated: list[list[tuple[int, int]]] = Field(min_length=1)
    stop: int | None = Field(ge=0)


def winds(trace, frame):
    """Lift each connected component to Z². Inconsistent lifts witness winding."""
    cells = set(frame)
    w, h = trace.width, trace.height
    if any(not (0 <= x < w and 0 <= y < h) for x, y in cells):
        raise ValueError("Koordinate außerhalb des Gitters")
    steps = set(trace.vectors) | {(-x, -y) for x, y in trace.vectors}
    if (0, 0) in steps:
        raise ValueError("Nullvektor")
    lifted = {}
    for root in cells:
        if root in lifted:
            continue
        lifted[root] = root
        stack = [root]
        while stack:
            x, y = lifted[stack.pop()]
            for dx, dy in steps:
                pos = (x + dx, y + dy)
                cell = (pos[0] % w, pos[1] % h)
                if cell not in cells:
                    continue
                if cell in lifted:
                    if lifted[cell] != pos:
                        return True
                else:
                    lifted[cell] = pos
                    stack.append(cell)
    return False


def ingest_experiment(index, path, grid=False, config=None):
    rows = []
    groups = defaultdict(dict)
    mapping = Mapping.model_validate(config or {})
    if any(m < 0 or m > 63 for m in mapping.safe or []):
        raise ValueError("Ungültige sichere Maske")
    if (mapping.baseline is None) != (mapping.waiver is None) or (
        mapping.baseline is not None and mapping.baseline == mapping.waiver
    ):
        raise ValueError("Zwei verschiedene Modi für Referenz und Strafverzicht erforderlich")
    for n, row in records(path):
        try:
            if grid:
                t = Trace.model_validate(row)
                flags = [winds(t, frame) for frame in t.untreated]
                first = flags.index(True) if any(flags) else None
                delta = None if first is None or t.stop is None else t.stop - first
                rows.append({"id": t.id, "first": first, "stop": t.stop, "delta": delta})
                continue
            m = Mask.model_validate(row)
            if m.neighbors != f"{m.mask:06b}"[::-1] or m.k != m.mask.bit_count():
                raise ValueError("Bits oder k falsch")
            d = m.logit_stop - m.logit_go
            z = math.exp(-abs(d))
            if abs(m.p - ((1 if d >= 0 else z) / (1 + z))) > 1e-6:
                raise ValueError("p stimmt nicht mit Logits überein")
            group = groups[m.model, m.code, m.mode]
            if m.mask in group:
                raise ValueError("doppelte Maske")
            group[m.mask] = m
        except ValueError as exc:
            raise ValueError(f"Zeile {n}: {exc}") from exc
    for key, group in groups.items():
        if len(group) != 64:
            raise ValueError(f"Zeile {n}: {key} fehlende Masken {sorted(set(range(64)) - group.keys())}")
    for (model, code, mode), group in sorted(groups.items()):
        for i, m in sorted(group.items()):
            ref = groups.get((model, code, mapping.baseline))
            delta = m.p - ref[i].p if ref and mode == mapping.waiver else None
            rows.append(
                dict(**m.model_dump(), safe=None if mapping.safe is None else i in mapping.safe, delta=delta)
            )
    if not rows:
        raise ValueError("Zeile 1: keine Daten")
    with closing(index.connect()) as db, db:
        db.execute(
            "INSERT OR REPLACE INTO experiments VALUES(?,?)", ("grids" if grid else "masks", json.dumps(rows))
        )
    return len(rows)
