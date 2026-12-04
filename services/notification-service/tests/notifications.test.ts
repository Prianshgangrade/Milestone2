import { readFileSync } from "node:fs";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import { Client } from "pg";
import request from "supertest";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const ADMIN_URL = process.env.TEST_PG_ADMIN_URL || "postgresql://postgres@127.0.0.1:55433/postgres";
const DB_NAME = `notification_service_test_${process.pid}`;

let admin: Client;
let mod: {
  app: ReturnType<typeof import("../src/app").createApp>;
  consumer: typeof import("../src/consumer");
  db: typeof import("../src/db");
};

const ALICE = randomUUID();
const BOB = randomUUID();

function transferEvent(eventId = randomUUID()) {
  return {
    event_id: eventId,
    event_type: "transfer.completed",
    occurred_at: "2026-12-04T10:15:00Z",
    correlation_id: "corr-transfer-0001",
    payload: {
      transaction_id: randomUUID(),
      requestId: "req-1",
      from_user_id: ALICE,
      to_user_id: BOB,
      from_account_id: randomUUID(),
      from_account_number: "BK0010000001",
      to_account_id: randomUUID(),
      to_account_number: "BK0010000002",
      amount: 500,
      currency: "INR",
      completed_at: "2026-12-04T10:15:00Z",
    },
  };
}

function loginEvent(userId: string) {
  return {
    event_id: randomUUID(),
    event_type: "user.logged_in",
    occurred_at: "2026-12-04T10:20:00Z",
    correlation_id: "corr-login-0001",
    payload: { user_id: userId, logged_in_at: "2026-12-04T10:20:00Z" },
  };
}

async function rowsFor(userId: string) {
  const c = new Client({ connectionString: process.env.NOTIF_DB_URL });
  await c.connect();
  const r = await c.query("SELECT * FROM notifications WHERE user_id = $1 ORDER BY type", [userId]);
  await c.end();
  return r.rows;
}

beforeAll(async () => {
  admin = new Client({ connectionString: ADMIN_URL });
  await admin.connect();
  await admin.query(`DROP DATABASE IF EXISTS ${DB_NAME} WITH (FORCE)`);
  await admin.query(`CREATE DATABASE ${DB_NAME}`);
  const url = new URL(ADMIN_URL);
  url.pathname = `/${DB_NAME}`;
  process.env.NOTIF_DB_URL = url.toString();

  const c = new Client({ connectionString: process.env.NOTIF_DB_URL });
  await c.connect();
  await c.query(readFileSync(join(__dirname, "..", "db", "init.sql"), "utf8"));
  await c.end();

  const appMod = await import("../src/app");
  mod = { app: appMod.createApp(), consumer: await import("../src/consumer"), db: await import("../src/db") };
});

afterAll(async () => {
  await mod?.db.closePool();
  await admin.query(`DROP DATABASE IF EXISTS ${DB_NAME} WITH (FORCE)`);
  await admin.end();
});

beforeEach(async () => {
  await mod.db.getPool().query("TRUNCATE notifications");
});

describe("consumer handler", () => {
  it("transfer.completed creates sender and recipient rows with exact messages", async () => {
    const inserted = await mod.consumer.handleMessage(JSON.stringify(transferEvent()));
    expect(inserted).toBe(2);

    const [sent] = await rowsFor(ALICE);
    expect(sent.type).toBe("TRANSFER_SENT");
    expect(sent.message).toBe("INR 500.00 sent from account BK0010000001 to account ending 0002.");
    expect(sent.correlation_id).toBe("corr-transfer-0001");
    expect(sent.payload.requestId).toBe("req-1");

    const [received] = await rowsFor(BOB);
    expect(received.type).toBe("TRANSFER_RECEIVED");
    expect(received.message).toBe("INR 500.00 received in account BK0010000002 from account ending 0001.");
  });

  it("redelivery of the same event is idempotent", async () => {
    const body = JSON.stringify(transferEvent());
    expect(await mod.consumer.handleMessage(body)).toBe(2);
    expect(await mod.consumer.handleMessage(body)).toBe(0);
    expect(await rowsFor(ALICE)).toHaveLength(1);
    expect(await rowsFor(BOB)).toHaveLength(1);
  });

  it("user.logged_in creates a LOGIN row", async () => {
    await mod.consumer.handleMessage(Buffer.from(JSON.stringify(loginEvent(ALICE))));
    const rows = await rowsFor(ALICE);
    expect(rows).toHaveLength(1);
    expect(rows[0].type).toBe("LOGIN");
    expect(rows[0].message).toBe("New login to your account at 2026-12-04T10:20:00Z.");
  });

  it("invalid JSON is nacked without requeue (dead-letter)", async () => {
    const ch = { ack: vi.fn(), nack: vi.fn() };
    const msg = {
      content: Buffer.from("{not json"),
      fields: { routingKey: "transfer.completed" },
      properties: { headers: { "x-correlation-id": "corr-bad-00001" }, correlationId: "corr-bad-00001" },
    };
    await mod.consumer.onMessage(ch, msg as never);
    expect(ch.ack).not.toHaveBeenCalled();
    expect(ch.nack).toHaveBeenCalledWith(msg, false, false);
  });
});

describe("GET /notifications", () => {
  it("returns only the caller's rows, newest first", async () => {
    await mod.consumer.handleMessage(JSON.stringify(transferEvent()));
    await mod.consumer.handleMessage(JSON.stringify(loginEvent(ALICE)));
    await mod.db.getPool().query(
      "UPDATE notifications SET created_at = now() + interval '1 minute' WHERE type = 'LOGIN'",
    );

    const res = await request(mod.app)
      .get("/notifications")
      .set("X-User-Id", ALICE)
      .set("X-User-Role", "CUSTOMER")
      .set("X-Correlation-ID", "test-corr-123");
    expect(res.status).toBe(200);
    expect(res.headers["x-correlation-id"]).toBe("test-corr-123");
    expect(res.body.total).toBe(2);
    expect(res.body.items.map((i: { type: string }) => i.type)).toEqual(["LOGIN", "TRANSFER_SENT"]);
    expect(Object.keys(res.body.items[0]).sort()).toEqual(
      ["correlation_id", "created_at", "message", "notification_id", "type"],
    );
    expect(res.body.items[0].created_at).toMatch(/Z$/);
  });

  it("missing identity headers -> 401 UNAUTHORIZED", async () => {
    const res = await request(mod.app).get("/notifications");
    expect(res.status).toBe(401);
    expect(res.body.error.code).toBe("UNAUTHORIZED");
    expect(res.body.error.correlation_id).toBe(res.headers["x-correlation-id"]);
  });

  it("bad limit -> 422 VALIDATION_ERROR", async () => {
    const res = await request(mod.app)
      .get("/notifications?limit=500")
      .set("X-User-Id", ALICE)
      .set("X-User-Role", "CUSTOMER");
    expect(res.status).toBe(422);
    expect(res.body.error.code).toBe("VALIDATION_ERROR");
    expect(res.body.error.message).toMatch(/^limit:/);
  });

  it("unknown route -> 404 ROUTE_NOT_FOUND error shape", async () => {
    const res = await request(mod.app).get("/nope");
    expect(res.status).toBe(404);
    expect(res.body).toEqual({
      error: { code: "ROUTE_NOT_FOUND", message: "Route not found", correlation_id: res.headers["x-correlation-id"] },
    });
  });
});
