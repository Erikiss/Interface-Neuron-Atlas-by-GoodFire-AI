import json
import socket

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from neuron_atlas.api import create_app
from neuron_atlas.cli import app
from neuron_atlas.susceptibility.experiments import ingest_experiment
from neuron_atlas.susceptibility.index import EXAMPLE, SAMPLE, Index, Query, serialize

from .test_mcp import rpc

BASE = "/api/v1/susceptibility"
KEY = {k: SAMPLE[k] for k in ("run", "version")}


def test_offline_start(settings, monkeypatch):
    def deny(*args):
        pytest.fail("network connection or Qwen initialization")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr("neuron_atlas.api.Atlas", deny)
    with TestClient(create_app(settings=settings, pythia_only=True)) as c:
        assert c.get("/pythia").status_code == 200
        assert c.get(BASE + "/runs").json() == []
        Index(settings.data_dir).ingest(EXAMPLE, SAMPLE)
        assert c.get(BASE + "/runs").json()[0]["local"] == 7
        assert (
            c.get(BASE + "/compare", params={**KEY, "left": 3958, "right": 13301}).json()[1][0]["count"]
            == 124
        )
        assert c.get(BASE + "/clusters/3958", params=KEY).json()[0]["size"] == 158
        assert c.get("/api/v1/info").status_code == 404


@pytest.mark.parametrize("fmt", ["csv", "ndjson", "json"])
def test_exports(settings, tmp_path, fmt):
    index = Index(settings.data_dir)
    assert index.ingest(EXAMPLE, SAMPLE) == 7
    assert index.ingest(EXAMPLE, SAMPLE) == 0
    query = {**KEY, "q": "stop"}
    with TestClient(create_app(settings=settings, pythia_only=True)) as c:
        content = c.get(BASE + "/export", params={**query, "format": fmt}).content
        result = rpc(
            c, "tools/call", {"name": "susceptibility_export", "arguments": {"query": query, "format": fmt}}
        ).json()["result"]
        assert result["content"][0]["text"].encode() == content
    result = CliRunner().invoke(
        app,
        [
            "--data-dir",
            str(settings.data_dir),
            "susceptibility",
            "export",
            *KEY.values(),
            "--q",
            "stop",
            "--format",
            fmt,
        ],
    )
    assert result.stdout_bytes == content
    if fmt != "json":
        path = tmp_path / f"export.{fmt}"
        path.write_bytes(content)
        other = Index(tmp_path / "new")
        assert other.ingest(path) == 2
        assert serialize(list(other.search(Query(**query))), fmt).encode() == content


def test_matches(tmp_path):
    idx = Index(tmp_path)
    idx.ingest(EXAMPLE, SAMPLE)
    idx.ingest(EXAMPLE, {**SAMPLE, "run": "other", "kind": "Aux"})
    assert len(idx.runs()) == 2

    def matches(q, mode="word", **kw):
        return [r["cluster"] for r in idx.search(Query(**KEY, q=q, mode=mode, **kw))]

    assert matches("STOP") == matches("top", "substring") == matches(" stop", "exact") == [3958, 13301]
    assert matches("C3958", "id") == matches("stop", minimum=130) == [3958]
    assert not matches("stop", "exact")
    assert not matches("Stop", case=True)
    assert not matches("top")


@pytest.mark.parametrize("bad", ["1, y,1,7", "1, x,2,6", "2, b,0,1", "2, c,4,3", "oops"])
def test_rollback(tmp_path, bad):
    idx = Index(tmp_path)
    p = tmp_path / "bad.csv"
    p.write_text("cluster,token,count,size\n1, x,1,6\n" + bad)
    with pytest.raises(ValueError, match="Zeile 3"):
        idx.ingest(p, SAMPLE)
    assert idx.runs() == []


def write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def test_masks(tmp_path):
    idx = Index(tmp_path)
    rows = [
        {
            "model": "test",
            "code": code,
            "mode": mode,
            "mask": i,
            "neighbors": f"{i:06b}"[::-1],
            "k": i.bit_count(),
            "logit_stop": 0,
            "logit_go": 0,
            "p": 0.5,
            "mass": 0.08,
        }
        for code in ("words", "AB", "BA")
        for mode in ("base", "free")
        for i in range(64)
    ]
    path = tmp_path / "test.jsonl"
    assert (
        ingest_experiment(idx, write(path, rows), config={"baseline": "base", "waiver": "free", "safe": [0]})
        == 384
    )
    assert idx.experiments()["masks"][64]["delta"] == 0
    for bad in [{"p": 0.1}, {"mass": 2}, {"neighbors": "000001"}, {"k": 2}]:
        with pytest.raises(ValueError, match="Zeile 2"):
            ingest_experiment(idx, write(path, [rows[0], {**rows[1], **bad}]))
    for values in [rows[:-1], rows + [rows[0]]]:
        with pytest.raises(ValueError, match="Zeile"):
            ingest_experiment(idx, write(path, values))


def test_winding(tmp_path):
    idx = Index(tmp_path)
    edge = [[0, 0], [3, 0]]
    ring = [[x, 0] for x in range(4)]
    frames = [[edge], [ring], [edge, ring], [[], edge, ring]]
    rows = [
        {"id": str(i), "width": 4, "height": 4, "vectors": [[1, 0], [0, 1]], "untreated": f, "stop": 1}
        for i, f in enumerate(frames)
    ]
    ingest_experiment(idx, write(tmp_path / "grid.jsonl", rows), grid=True)
    assert [(r["first"], r["delta"]) for r in idx.experiments()["grids"]] == [
        (None, None),
        (0, 1),
        (1, 0),
        (2, -1),
    ]
