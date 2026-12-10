"""HTTP API гипотез: очередь, статус, итог с диска после рестарта (hypothesis_runner подменён)."""
import json
import sys
import time
import types

import pytest

import research_api as api


@pytest.fixture
def client(tmp_path, monkeypatch):
    fake = types.SimpleNamespace(
        bases_public=lambda: {"short_alts": {"name": "шорт альтов"}},
        resolve=lambda base, changes: (_ for _ in ()).throw(ValueError("нет такой базы")) if base != "short_alts" else None,
        run_hypothesis=lambda base, changes, d, progress: {"base": base, "changes": changes, "ok": True},
    )
    monkeypatch.setitem(sys.modules, "hypothesis_runner", fake)
    monkeypatch.setattr(api, "RESEARCH_DIR", tmp_path)
    api.tasks.clear()
    return api.app.test_client()


def test_health_and_bases(client):
    assert client.get("/health").status_code == 200
    assert client.get("/api/research/bases").json == {"short_alts": {"name": "шорт альтов"}}


def test_bad_base_rejected_before_queue(client):
    r = client.post("/api/research/run", json={"base": "nope", "changes": {}})
    assert r.status_code == 400 and "нет такой базы" in r.json["error"]
    assert api.tasks == {}


def test_run_status_result_and_restart(client):
    tid = client.post("/api/research/run", json={"base": "short_alts", "changes": {"tp": 6}}).json["task_id"]
    for _ in range(50):
        if client.get(f"/api/research/status/{tid}").json["status"] == "completed":
            break
        time.sleep(0.05)
    assert client.get(f"/api/research/result/{tid}").json == {"base": "short_alts", "changes": {"tp": 6}, "ok": True}
    api.tasks.clear()  # рестарт сервиса: задачи в памяти пропали, итог на диске
    assert client.get(f"/api/research/status/{tid}").json["status"] == "completed"
    assert client.get("/api/research/status/unknown").status_code == 404
