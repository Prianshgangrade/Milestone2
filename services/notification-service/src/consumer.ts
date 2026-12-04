// RabbitMQ consumer: transfer.completed + user.logged_in -> notifications rows (idempotent).
import amqp, { Channel, ConsumeMessage } from "amqplib";
import { randomUUID } from "node:crypto";
import { als, logError, logInfo, logWarn, UUID_RE, validCid } from "./core";
import { getPool } from "./db";

const EXCHANGE = process.env.RABBITMQ_EXCHANGE || "bank.events";
const DLX = process.env.RABBITMQ_DLX_EXCHANGE || "bank.events.dlx";
const DEAD_QUEUE = process.env.RABBITMQ_DEAD_LETTER_QUEUE || "bank.events.dead";
const Q_TRANSFER = process.env.RABBITMQ_QUEUE_TRANSFER_COMPLETED || "transfer.completed";
const Q_LOGIN = process.env.RABBITMQ_QUEUE_USER_LOGGED_IN || "user.logged_in";

type Conn = Awaited<ReturnType<typeof amqp.connect>>;

let connected = false;
let stopping = false;
let conn: Conn | null = null;

export function brokerConnected(): boolean {
  return connected;
}

export async function declareTopology(ch: Channel): Promise<void> {
  await ch.assertExchange(EXCHANGE, "topic", { durable: true });
  await ch.assertExchange(DLX, "fanout", { durable: true });
  await ch.assertQueue(DEAD_QUEUE, { durable: true });
  await ch.bindQueue(DEAD_QUEUE, DLX, "");
  for (const q of [Q_TRANSFER, Q_LOGIN]) {
    await ch.assertQueue(q, { durable: true, arguments: { "x-dead-letter-exchange": DLX } });
    await ch.bindQueue(q, EXCHANGE, q);
  }
}

// ----------------------------------------------------------------------------- handler
function money(v: unknown): string {
  const n = Number(v);
  if (v === null || v === undefined || v === "" || !Number.isFinite(n)) throw new Error("invalid amount");
  return n.toFixed(2);
}

function str(v: unknown, field: string): string {
  if (typeof v !== "string" || v.length === 0) throw new Error(`invalid ${field}`);
  return v;
}

function uuid(v: unknown, field: string): string {
  if (typeof v !== "string" || !UUID_RE.test(v)) throw new Error(`invalid ${field}`);
  return v;
}

const last4 = (accountNumber: string) => accountNumber.slice(-4);

interface Row {
  userId: string;
  type: "TRANSFER_SENT" | "TRANSFER_RECEIVED" | "LOGIN";
  message: string;
}

function buildRows(eventType: string, p: Record<string, unknown>): Row[] {
  if (eventType === "transfer.completed") {
    const amount = money(p.amount);
    const fromNo = str(p.from_account_number, "from_account_number");
    const toNo = str(p.to_account_number, "to_account_number");
    return [
      {
        userId: uuid(p.from_user_id, "from_user_id"),
        type: "TRANSFER_SENT",
        message: `INR ${amount} sent from account ${fromNo} to account ending ${last4(toNo)}.`,
      },
      {
        userId: uuid(p.to_user_id, "to_user_id"),
        type: "TRANSFER_RECEIVED",
        message: `INR ${amount} received in account ${toNo} from account ending ${last4(fromNo)}.`,
      },
    ];
  }
  if (eventType === "user.logged_in") {
    return [
      {
        userId: uuid(p.user_id, "user_id"),
        type: "LOGIN",
        message: `New login to your account at ${str(p.logged_in_at, "logged_in_at")}.`,
      },
    ];
  }
  throw new Error("unsupported event_type");
}

/**
 * Handle one event body. Throws on invalid JSON / unsupported or malformed events.
 * Returns the number of rows actually inserted (0 on redelivery).
 */
export async function handleMessage(
  content: Buffer | string,
  headers: Record<string, unknown> = {},
  amqpCorrelationId?: string,
  routingKey?: string,
): Promise<number> {
  const headerCid = validCid(headers["x-correlation-id"]) ?? validCid(amqpCorrelationId);
  let envelope: Record<string, unknown>;
  try {
    envelope = JSON.parse(content.toString());
  } catch {
    als.run({ correlationId: headerCid ?? randomUUID() }, () => logWarn("invalid JSON event"));
    throw new Error("invalid JSON");
  }
  if (!envelope || typeof envelope !== "object") throw new Error("invalid envelope");
  const cid = validCid(envelope.correlation_id) ?? headerCid ?? randomUUID();

  return als.run({ correlationId: cid }, async () => {
    const eventType = typeof envelope.event_type === "string" ? envelope.event_type : routingKey ?? "";
    const eventId = uuid(envelope.event_id, "event_id");
    const payload = (envelope.payload ?? {}) as Record<string, unknown>;
    if (typeof payload !== "object") throw new Error("invalid payload");
    const rows = buildRows(eventType, payload);

    const values: unknown[] = [];
    const tuples = rows.map((r, i) => {
      values.push(r.userId, eventId, r.type, r.message, JSON.stringify(payload), cid);
      const b = i * 6;
      return `($${b + 1}, $${b + 2}, $${b + 3}, $${b + 4}, $${b + 5}::jsonb, $${b + 6})`;
    });
    const result = await getPool().query(
      `INSERT INTO notifications (user_id, event_id, type, message, payload, correlation_id)
       VALUES ${tuples.join(", ")}
       ON CONFLICT (event_id, user_id) DO NOTHING`,
      values,
    );
    const inserted = result.rowCount ?? 0;
    logInfo(inserted ? "notification stored" : "duplicate event ignored", {
      event_type: eventType,
      event_id: eventId,
      inserted,
    });
    return inserted;
  });
}

/** amqplib consume callback: ack on success, nack(requeue=false) -> DLQ on any failure. */
export async function onMessage(ch: Pick<Channel, "ack" | "nack">, msg: ConsumeMessage | null): Promise<void> {
  if (!msg) return;
  try {
    await handleMessage(
      msg.content,
      (msg.properties.headers ?? {}) as Record<string, unknown>,
      msg.properties.correlationId,
      msg.fields.routingKey,
    );
    ch.ack(msg);
  } catch (err) {
    const cid = validCid(msg.properties.headers?.["x-correlation-id"]) ?? validCid(msg.properties.correlationId) ?? "-";
    als.run({ correlationId: cid }, () =>
      logError("event rejected to dead-letter queue", { queue: msg.fields.routingKey, reason: (err as Error).message }),
    );
    ch.nack(msg, false, false);
  }
}

// ----------------------------------------------------------------------------- connection loop
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Connect with backoff; never throws. Reconnects automatically when the connection closes. */
export async function startConsumer(url = process.env.RABBITMQ_URL || ""): Promise<void> {
  let delay = 1000;
  while (!stopping) {
    let c: Conn | null = null;
    try {
      c = await amqp.connect(url);
      c.on("error", (e: Error) => logWarn("broker connection error", { reason: e.message }));
      const ch = await c.createChannel();
      ch.on("error", (e: Error) => logWarn("broker channel error", { reason: e.message }));
      await declareTopology(ch);
      await ch.prefetch(10);
      for (const q of [Q_TRANSFER, Q_LOGIN]) {
        await ch.consume(q, (m) => void onMessage(ch, m), { noAck: false });
      }
      const current = c;
      ch.on("close", () => {
        if (!stopping) current.close().catch(() => undefined);
      });
      c.on("close", () => {
        connected = false;
        conn = null;
        if (!stopping) {
          logWarn("broker connection closed, reconnecting");
          void sleep(2000).then(() => startConsumer(url));
        }
      });
      conn = c;
      connected = true;
      logInfo("consumer connected", { queues: [Q_TRANSFER, Q_LOGIN] });
      return;
    } catch (err) {
      connected = false;
      if (c) await c.close().catch(() => undefined);
      logWarn("broker unavailable, retrying", { reason: (err as Error).message, retry_in_ms: delay });
      await sleep(delay);
      delay = Math.min(delay * 2, 30000);
    }
  }
}

export async function stopConsumer(): Promise<void> {
  stopping = true;
  connected = false;
  if (conn) await conn.close().catch(() => undefined);
  conn = null;
}
