"""RabbitMQ publisher (pika). Best effort, after the DB commit, never fails the API call."""
from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from urllib.parse import urlparse

import pika

from app.core import correlation_id_var, log_error, log_info, now_iso

EXCHANGE = os.getenv("RABBITMQ_EXCHANGE", "bank.events")
DLX = os.getenv("RABBITMQ_DLX_EXCHANGE", "bank.events.dlx")
DEAD_QUEUE = os.getenv("RABBITMQ_DEAD_LETTER_QUEUE", "bank.events.dead")
QUEUES = (os.getenv("RABBITMQ_QUEUE_TRANSFER_COMPLETED", "transfer.completed"),
          os.getenv("RABBITMQ_QUEUE_USER_LOGGED_IN", "user.logged_in"))


def _url() -> str:
    return os.getenv("RABBITMQ_URL", "")


def _connect() -> pika.BlockingConnection:
    params = pika.URLParameters(_url())
    params.connection_attempts = 1
    params.socket_timeout = 3
    params.blocked_connection_timeout = 3
    return pika.BlockingConnection(params)


def declare_topology(ch) -> None:
    """Byte-identical in every publisher and the consumer (context/01 section 5)."""
    ch.exchange_declare(exchange=EXCHANGE, exchange_type="topic", durable=True)
    ch.exchange_declare(exchange=DLX, exchange_type="fanout", durable=True)
    ch.queue_declare(queue=DEAD_QUEUE, durable=True)
    ch.queue_bind(queue=DEAD_QUEUE, exchange=DLX, routing_key="")
    for q in QUEUES:
        ch.queue_declare(queue=q, durable=True, arguments={"x-dead-letter-exchange": DLX})
        ch.queue_bind(queue=q, exchange=EXCHANGE, routing_key=q)


def publish_event(event_type: str, payload: dict, correlation_id: str) -> None:
    """Publish one envelope. Called from BackgroundTasks with an EXPLICIT correlation id."""
    tok = correlation_id_var.set(correlation_id)
    try:
        envelope = {"event_id": str(uuid.uuid4()), "event_type": event_type, "occurred_at": now_iso(),
                    "correlation_id": correlation_id, "payload": payload}
        conn = _connect()
        try:
            ch = conn.channel()
            declare_topology(ch)
            ch.basic_publish(exchange=EXCHANGE, routing_key=event_type, body=json.dumps(envelope),
                             properties=pika.BasicProperties(
                                 delivery_mode=2, content_type="application/json",
                                 correlation_id=correlation_id,
                                 headers={"x-correlation-id": correlation_id}))
        finally:
            conn.close()
        log_info("event published", event_type=event_type, event_id=envelope["event_id"])
    except Exception as exc:  # noqa: BLE001 - best effort, never fail the request
        log_error("event publish failed", event_type=event_type, reason=type(exc).__name__)
    finally:
        correlation_id_var.reset(tok)


def ping() -> bool:
    """TCP reachability of the broker (health check)."""
    u = urlparse(_url())
    if not u.hostname:
        return False
    with socket.create_connection((u.hostname, u.port or 5672), timeout=2):
        return True


def declare_on_startup(seconds: float = 30.0) -> None:
    """Declare topology idempotently in a daemon thread, retrying for ~30 s."""
    if not _url():
        return

    def _run() -> None:
        deadline = time.monotonic() + seconds
        while True:
            try:
                conn = _connect()
                try:
                    declare_topology(conn.channel())
                finally:
                    conn.close()
                log_info("rabbitmq topology declared")
                return
            except Exception as exc:  # noqa: BLE001
                if time.monotonic() >= deadline:
                    log_error("rabbitmq not reachable at startup", reason=type(exc).__name__)
                    return
                time.sleep(2)

    threading.Thread(target=_run, daemon=True).start()
