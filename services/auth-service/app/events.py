"""RabbitMQ publisher (best effort). Topology must match every other publisher/consumer."""
from __future__ import annotations

import json
import os
import uuid

import pika

from app.core import correlation_id_var, log_error, log_info, now_iso

EVENT_USER_LOGGED_IN = "user.logged_in"


def _env(name: str, default: str) -> str:
    return os.getenv(name) or default


def declare_topology(ch) -> None:
    exchange = _env("RABBITMQ_EXCHANGE", "bank.events")
    dlx = _env("RABBITMQ_DLX_EXCHANGE", "bank.events.dlx")
    dead = _env("RABBITMQ_DEAD_LETTER_QUEUE", "bank.events.dead")
    ch.exchange_declare(exchange=exchange, exchange_type="topic", durable=True)
    ch.exchange_declare(exchange=dlx, exchange_type="fanout", durable=True)
    ch.queue_declare(queue=dead, durable=True)
    ch.queue_bind(queue=dead, exchange=dlx, routing_key="")
    for q in (_env("RABBITMQ_QUEUE_TRANSFER_COMPLETED", "transfer.completed"),
              _env("RABBITMQ_QUEUE_USER_LOGGED_IN", "user.logged_in")):
        ch.queue_declare(queue=q, durable=True, arguments={"x-dead-letter-exchange": dlx})
        ch.queue_bind(queue=q, exchange=exchange, routing_key=q)


def publish(event_type: str, payload: dict, correlation_id: str) -> None:
    """Never raises: broker failures are logged with the correlation id."""
    tok = correlation_id_var.set(correlation_id)
    try:
        envelope = {"event_id": str(uuid.uuid4()), "event_type": event_type, "occurred_at": now_iso(),
                    "correlation_id": correlation_id, "payload": payload}
        params = pika.URLParameters(os.getenv("RABBITMQ_URL", ""))
        params.connection_attempts = 1
        params.socket_timeout = 3
        params.blocked_connection_timeout = 3
        conn = pika.BlockingConnection(params)
        try:
            ch = conn.channel()
            declare_topology(ch)
            ch.basic_publish(
                exchange=_env("RABBITMQ_EXCHANGE", "bank.events"), routing_key=event_type,
                body=json.dumps(envelope),
                properties=pika.BasicProperties(delivery_mode=2, content_type="application/json",
                                                correlation_id=correlation_id,
                                                headers={"x-correlation-id": correlation_id}))
        finally:
            conn.close()
        log_info("event published", event_type=event_type, event_id=envelope["event_id"])
    except Exception as exc:  # noqa: BLE001 - best effort
        log_error("event publish failed", event_type=event_type, reason=type(exc).__name__)
    finally:
        correlation_id_var.reset(tok)


def publish_user_logged_in(user_id: str, logged_in_at: str, correlation_id: str) -> None:
    publish(EVENT_USER_LOGGED_IN, {"user_id": user_id, "logged_in_at": logged_in_at}, correlation_id)
