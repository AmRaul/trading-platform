"""
Исследовательский движок kandle: HTTP API журнала гипотез (бэкенд, api/routes/research.py → kandle MCP).

Гипотеза = вариация готовой стратегии против базы на тех же данных (hypothesis_runner.py, движки из research/).
Задачи идут по очереди (backtest_queue.FairSlots, BACKTEST_MAX_PARALLEL, по умолчанию 1) — контейнеру выделено
одно ядро. Итог пишется на диск (results/research) и переживает рестарт.

Наружу сервис не открыт: к нему ходит только бэкенд внутри docker-сети.
"""
import json
import logging
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, request

from backtest_queue import FairSlots

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("research_api")

app = Flask(__name__)

slots = FairSlots(int(os.environ.get("BACKTEST_MAX_PARALLEL", "1")))
RESEARCH_DIR = Path(__file__).resolve().parent / "results" / "research"
tasks = {}  # task_id -> {'status', 'progress', 'error', 'base', 'changes'}


def _file(task_id: str) -> Path:
    return RESEARCH_DIR / f"{task_id}.json"


def _run(task_id: str, base: str, changes: dict) -> None:
    import hypothesis_runner as hr
    task = tasks[task_id]
    slots.acquire(task_id)
    try:
        task["status"] = "running"
        result = hr.run_hypothesis(base, changes, RESEARCH_DIR, progress=lambda msg: task.__setitem__("progress", msg))
        RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
        _file(task_id).write_text(json.dumps(result, ensure_ascii=False, default=str))
        task["status"] = "completed"
    except Exception as e:
        logger.exception("[RESEARCH] %s", task_id)
        task["status"], task["error"] = "error", str(e)[:500]
    finally:
        slots.release()


@app.route("/health")
def health():
    return jsonify({"status": "healthy", "timestamp": datetime.now().isoformat()}), 200


@app.route("/api/research/bases")
def bases():
    import hypothesis_runner as hr
    return jsonify(hr.bases_public())


@app.route("/api/research/run", methods=["POST"])
def run():
    import hypothesis_runner as hr
    body = request.json or {}
    base, changes = body.get("base"), body.get("changes") or {}
    try:
        hr.resolve(base, changes)  # проверить до постановки в очередь
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    task_id = str(uuid.uuid4())
    tasks[task_id] = {"status": "pending", "progress": "в очереди", "error": None, "base": base, "changes": changes}
    threading.Thread(target=_run, args=(task_id, base, changes), daemon=True).start()
    return jsonify({"task_id": task_id, "status": "pending"})


@app.route("/api/research/status/<task_id>")
def status(task_id):
    task = tasks.get(task_id)
    if task is None:
        if _file(task_id).exists():  # сервис перезапускался — итог на диске
            return jsonify({"task_id": task_id, "status": "completed"})
        return jsonify({"error": "Задача не найдена"}), 404
    return jsonify({"task_id": task_id, "status": task["status"], "progress": task["progress"],
                    "error": task["error"], "queue_position": slots.position(task_id)})


@app.route("/api/research/result/<task_id>")
def result(task_id):
    f = _file(task_id)
    if not f.exists():
        return jsonify({"error": "Результата нет"}), 404
    return app.response_class(f.read_text(), mimetype="application/json")
