import html
import json
import os
import re
import signal
import socket
import time
from datetime import datetime, timezone

import redis
import requests
from kafka import KafkaConsumer
from kafka.errors import NoBrokersAvailable

KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "url_tasks")
KAFKA_GROUP_ID = os.getenv("KAFKA_GROUP_ID", "url-checker-workers")
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "5"))

WORKER_ID = socket.gethostname()
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)

running = True


def handle_stop(signum, frame):
    global running
    print(f"[worker {WORKER_ID}] Received stop signal, shutting down...")
    running = False


signal.signal(signal.SIGTERM, handle_stop)
signal.signal(signal.SIGINT, handle_stop)


def connect_consumer() -> KafkaConsumer:
    for attempt in range(1, 21):
        try:
            consumer = KafkaConsumer(
                KAFKA_TOPIC,
                bootstrap_servers=KAFKA_BOOTSTRAP_SERVERS.split(","),
                group_id=KAFKA_GROUP_ID,
                auto_offset_reset="earliest",
                enable_auto_commit=True,
                max_poll_records=1,
                value_deserializer=lambda v: json.loads(v.decode("utf-8")),
            )
            print(f"[worker {WORKER_ID}] Connected to Kafka, listening on '{KAFKA_TOPIC}'")
            return consumer
        except NoBrokersAvailable:
            print(f"[worker {WORKER_ID}] Kafka not ready yet (attempt {attempt}/20)...")
            time.sleep(2)

    raise RuntimeError("Could not connect to Kafka broker")


def extract_title(response: requests.Response) -> str | None:
    content_type = response.headers.get("Content-Type", "")
    if "html" not in content_type.lower():
        return None
    match = TITLE_RE.search(response.text[:16384])
    if not match:
        return None
    title = html.unescape(match.group(1))
    return " ".join(title.split())[:120]


def check_url(task_id: str, url: str, partition: int) -> dict:
    start = time.perf_counter()
    try:
        resp = requests.get(
            url,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": "UnixLab-UrlChecker/1.0"},
        )
        elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        return {
            "task_id": task_id,
            "url": url,
            "status": "done",
            "http_status": resp.status_code,
            "ok": resp.ok,
            "response_time_ms": elapsed_ms,
            "title": extract_title(resp),
            "worker_id": WORKER_ID,
            "partition": partition,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
    except requests.RequestException as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        return {
            "task_id": task_id,
            "url": url,
            "status": "error",
            "error": str(exc),
            "response_time_ms": elapsed_ms,
            "worker_id": WORKER_ID,
            "partition": partition,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }


def main():
    redis_client = redis.Redis(
        host=REDIS_HOST,
        port=REDIS_PORT,
        decode_responses=True,
    )
    consumer = connect_consumer()

    try:
        while running:
            records = consumer.poll(timeout_ms=1000)
            for topic_partition, messages in records.items():
                for msg in messages:
                    payload = msg.value
                    task_id = payload["task_id"]
                    url = payload["url"]

                    print(
                        f"[worker {WORKER_ID}] Checking {url} "
                        f"(task={task_id}, partition={topic_partition.partition})"
                    )
                    result = check_url(task_id, url, topic_partition.partition)

                    redis_client.set(f"task:{task_id}", json.dumps(result))
                    redis_client.sadd("task_ids", task_id)

                    outcome = result.get("http_status") or result.get("error")
                    print(f"[worker {WORKER_ID}] Done {url} -> {outcome}")
    finally:
        consumer.close()
        print(f"[worker {WORKER_ID}] Stopped.")


if __name__ == "__main__":
    main()
