import json
import os
import time
import uuid
from datetime import datetime, timezone

import redis
from flask import Flask, jsonify, request
from kafka import KafkaProducer
from kafka.errors import NoBrokersAvailable

app = Flask(__name__)

KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "url_tasks")
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))

redis_client = redis.Redis(
    host=REDIS_HOST,
    port=REDIS_PORT,
    decode_responses=True,
)

_producer = None


def get_producer() -> KafkaProducer:
    global _producer
    if _producer is not None:
        return _producer

    for attempt in range(1, 16):
        try:
            _producer = KafkaProducer(
                bootstrap_servers=KAFKA_BOOTSTRAP_SERVERS.split(","),
                value_serializer=lambda v: json.dumps(v).encode("utf-8"),
                key_serializer=lambda k: k.encode("utf-8") if k else None,
            )
            print(f"[controller] Connected to Kafka at {KAFKA_BOOTSTRAP_SERVERS}")
            return _producer
        except NoBrokersAvailable:
            print(f"[controller] Kafka not ready yet (attempt {attempt}/15)...")
            time.sleep(2)

    raise RuntimeError("Could not connect to Kafka broker")


def normalize_url(raw_url: str) -> str:
    url = raw_url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


@app.route("/", methods=["GET"])
def index():
    return jsonify(
        {
            "service": "URL Availability Checker (Controller)",
            "endpoints": {
                "POST /check": 'Отправить ссылку или список ссылок: {"url": "..."} или {"urls": [...]}',
                "GET /status/<task_id>": "Получить статус и результат одной задачи",
                "GET /results": "Список всех задач и статистика распределения по воркерам",
            },
        }
    )


@app.route("/check", methods=["POST"])
def create_check():
    data = request.get_json(silent=True) or {}

    urls = []
    if isinstance(data.get("url"), str) and data["url"].strip():
        urls.append(data["url"])
    elif isinstance(data.get("urls"), list):
        urls = [u for u in data["urls"] if isinstance(u, str) and u.strip()]

    if not urls:
        return jsonify({"error": "Provide 'url' (string) or 'urls' (list of strings)"}), 400

    producer = get_producer()
    created_tasks = []

    for raw_url in urls:
        url = normalize_url(raw_url)
        task_id = uuid.uuid4().hex[:8]
        task_record = {
            "task_id": task_id,
            "url": url,
            "status": "queued",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        redis_client.set(f"task:{task_id}", json.dumps(task_record))
        redis_client.sadd("task_ids", task_id)

        producer.send(
            KAFKA_TOPIC,
            key=task_id,
            value={"task_id": task_id, "url": url},
        )
        created_tasks.append({"task_id": task_id, "url": url, "status": "queued"})

    producer.flush()

    return jsonify({"queued": len(created_tasks), "tasks": created_tasks}), 202


@app.route("/status/<task_id>", methods=["GET"])
def get_status(task_id: str):
    raw = redis_client.get(f"task:{task_id}")
    if not raw:
        return jsonify({"error": "Task not found"}), 404
    return jsonify(json.loads(raw))


@app.route("/results", methods=["GET"])
def get_results():
    task_ids = redis_client.smembers("task_ids")
    tasks = []
    by_worker = {}

    for task_id in task_ids:
        raw = redis_client.get(f"task:{task_id}")
        if not raw:
            continue
        task = json.loads(raw)
        tasks.append(task)
        worker_id = task.get("worker_id")
        if worker_id:
            by_worker[worker_id] = by_worker.get(worker_id, 0) + 1

    tasks.sort(key=lambda t: t.get("checked_at") or t.get("created_at") or "", reverse=True)

    return jsonify(
        {
            "total": len(tasks),
            "by_worker": by_worker,
            "tasks": tasks,
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
