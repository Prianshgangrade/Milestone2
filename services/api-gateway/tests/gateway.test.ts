import http from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import request from "supertest";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createApp } from "../src/app";
import { loadConfig } from "../src/config";
import { MemoryStore } from "../src/store";

const CUSTOMER = { user_id: "11111111-1111-4111-8111-111111111111", role: "CUSTOMER" };
const ADMIN = { user_id: "22222222-2222-4222-8222-222222222222", role: "ADMIN" };

interface Seen {
  method: string;
  url: string;
  headers: http.IncomingHttpHeaders;
  body: Buffer;
}

const servers: http.Server[] = [];

function listen(app: express.Express): Promise<string> {
  return new Promise((resolve) => {
    const s = app.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${(s.address() as AddressInfo).port}`));
    servers.push(s);
  });
}

/** Fake upstream that records every request (raw body bytes) and echoes a JSON summary. */
async function fakeUpstream(name: string, seen: Seen[]): Promise<string> {
  const app = express();
  app.use((req, res) => {
    const chunks: Buffer[] = [];
    req.on("data", (c: Buffer) => chunks.push(c));
    req.on("end", () => {
      seen.push({ method: req.method, url: req.originalUrl, headers: req.headers, body: Buffer.concat(chunks) });
      res.status(200).json({ service: name });
    });
  });
  return listen(app);
}

async function fakeAuth(): Promise<string> {
  const app = express();
  app.use(express.json());
  app.post("/auth/validate", (req, res) => {
    const token = req.body?.token;
    if (token === "cust-token") return res.json({ valid: true, email: "c@example.com", ...CUSTOMER });
    if (token === "admin-token") return res.json({ valid: true, email: "a@example.com", ...ADMIN });
    res.status(401).json({ error: { code: "INVALID_TOKEN", message: "Invalid token", correlation_id: "x" } });
  });
  app.use((req, res) => res.status(200).json({ service: "auth", path: req.path }));
  return listen(app);
}

async function deadUrl(): Promise<string> {
  const s = http.createServer();
  await new Promise<void>((r) => s.listen(0, "127.0.0.1", () => r()));
  const port = (s.address() as AddressInfo).port;
  await new Promise<void>((r) => s.close(() => r()));
  return `http://127.0.0.1:${port}`;
}

const seen: Record<string, Seen[]> = { customer: [], account: [], transaction: [], document: [], ai: [] };
let app: express.Express;
let store: MemoryStore;

beforeAll(async () => {
  const env: NodeJS.ProcessEnv = {
    AUTH_SERVICE_URL: await fakeAuth(),
    CUSTOMER_SERVICE_URL: await fakeUpstream("customer", seen.customer),
    ACCOUNT_SERVICE_URL: await fakeUpstream("account", seen.account),
    TRANSACTION_SERVICE_URL: await fakeUpstream("transaction", seen.transaction),
    NOTIFICATION_SERVICE_URL: await deadUrl(),
    DOCUMENT_SERVICE_URL: await fakeUpstream("document", seen.document),
    AI_ASSISTANT_SERVICE_URL: await fakeUpstream("ai", seen.ai),
    AI_RATE_LIMIT_PER_MINUTE: "3",
    GLOBAL_RATE_LIMIT_PER_MINUTE: "1000",
    GATEWAY_PROXY_TIMEOUT_SECONDS: "2",
    INTERNAL_HTTP_BACKOFF_SECONDS: "0.01",
  };
  store = new MemoryStore();
  app = createApp({ config: loadConfig(env), store });
});

afterAll(() => {
  for (const s of servers) s.close();
});

describe("api-gateway", () => {
  it("health is public; 503 degraded when the counter store is down", async () => {
    const ok = await request(app).get("/health");
    expect(ok.status).toBe(200);
    expect(ok.body).toMatchObject({ status: "ok", service: "api-gateway" });
    store.up = false;
    const down = await request(app).get("/health");
    store.up = true;
    expect(down.status).toBe(503);
    expect(down.body).toEqual({ status: "degraded", service: "api-gateway", checks: { redis: "down" } });
  });

  it("public auth routes need no token", async () => {
    const res = await request(app).post("/auth/login").send({ email: "a@b.c", password: "x" });
    expect(res.status).toBe(200);
    expect(res.body.path).toBe("/auth/login");
  });

  it("protected route: 401 without token, INVALID_TOKEN for non-Bearer, auth-service 401 passed through", async () => {
    const none = await request(app).get("/customers/me");
    expect(none.status).toBe(401);
    expect(none.body.error.code).toBe("UNAUTHORIZED");
    expect(none.body.error.correlation_id).toBe(none.headers["x-correlation-id"]);
    const basic = await request(app).get("/customers/me").set("Authorization", "Basic abc");
    expect(basic.body.error.code).toBe("INVALID_TOKEN");
    const bad = await request(app).get("/customers/me").set("Authorization", "Bearer nope");
    expect(bad.status).toBe(401);
    expect(bad.body.error).toEqual({ code: "INVALID_TOKEN", message: "Invalid token", correlation_id: "x" });
  });

  it("valid token: upstream sees injected identity, not spoofed headers or Authorization", async () => {
    const res = await request(app)
      .get("/customers/me?x=1")
      .set("Authorization", "Bearer cust-token")
      .set("X-User-Id", "spoofed")
      .set("X-User-Role", "ADMIN");
    expect(res.status).toBe(200);
    expect(res.body.service).toBe("customer");
    const got = seen.customer.at(-1)!;
    expect(got.url).toBe("/customers/me?x=1");
    expect(got.headers["x-user-id"]).toBe(CUSTOMER.user_id);
    expect(got.headers["x-user-role"]).toBe("CUSTOMER");
    expect(got.headers.authorization).toBeUndefined();
    expect(got.headers["x-correlation-id"]).toBe(res.headers["x-correlation-id"]);
  });

  it("CUSTOMER gets 403 FORBIDDEN_ROLE on ADMIN routes", async () => {
    const before = seen.document.length + seen.ai.length + seen.customer.length;
    for (const [method, path] of [["get", "/documents"], ["post", "/ai/ingest"], ["get", "/customers"], ["post", "/customers/123/kyc"]] as const) {
      const res = await request(app)[method](path).set("Authorization", "Bearer cust-token");
      expect(res.status).toBe(403);
      expect(res.body.error.code).toBe("FORBIDDEN_ROLE");
    }
    expect(seen.document.length + seen.ai.length + seen.customer.length).toBe(before);
  });

  it("/internal/* and POST /auth/validate are never routed", async () => {
    const a = await request(app).get("/internal/x").set("Authorization", "Bearer admin-token");
    const b = await request(app).post("/auth/validate").send({ token: "cust-token" });
    for (const res of [a, b]) {
      expect(res.status).toBe(404);
      expect(res.body.error.code).toBe("ROUTE_NOT_FOUND");
    }
  });

  it("backslash / dot-segment paths cannot reach /internal/*", async () => {
    const base = new URL(await listen(app));
    const rawGet = (path: string) =>
      new Promise<{ status: number; body: string }>((resolve, reject) => {
        const r = http.request({ hostname: base.hostname, port: base.port, path, method: "GET", headers: { Authorization: "Bearer cust-token" } }, (res) => {
          let body = "";
          res.on("data", (c) => (body += c));
          res.on("end", () => resolve({ status: res.statusCode ?? 0, body }));
        });
        r.on("error", reject);
        r.end();
      });
    const before = seen.account.length;
    for (const p of ["/accounts/..\\internal\\accounts\\abc", "/accounts/%2e%2e%5cinternal", "/accounts/..", "/accounts/%2E%2E"]) {
      const res = await rawGet(p);
      expect(res.status).toBe(404);
      expect(JSON.parse(res.body).error.code).toBe("ROUTE_NOT_FOUND");
    }
    expect(seen.account.length).toBe(before);
  });

  it("statement is routed to transaction-service, account detail to account-service", async () => {
    const st = await request(app).get("/accounts/abc/statement?limit=5").set("Authorization", "Bearer cust-token");
    expect(st.body.service).toBe("transaction");
    const acc = await request(app).get("/accounts/abc").set("Authorization", "Bearer cust-token");
    expect(acc.body.service).toBe("account");
  });

  it("correlation id: generated when absent/invalid, preserved when valid", async () => {
    const gen = await request(app).get("/nowhere").set("X-Correlation-ID", "bad id!");
    expect(gen.headers["x-correlation-id"]).toMatch(/^[0-9a-f-]{36}$/);
    const keep = await request(app).post("/auth/register").set("X-Correlation-ID", "demo-cid-12345").send({});
    expect(keep.headers["x-correlation-id"]).toBe("demo-cid-12345");
  });

  it("AI routes share a per-user limit: 429 RATE_LIMITED with headers after N", async () => {
    const statuses: number[] = [];
    let last: request.Response | undefined;
    for (const path of ["/ai/chat", "/ai/explain-transactions", "/ai/chat", "/ai/chat"]) {
      last = await request(app).post(path).set("Authorization", "Bearer admin-token").send({ question: "q" });
      statuses.push(last.status);
    }
    expect(statuses).toEqual([200, 200, 200, 429]);
    expect(last!.body.error.code).toBe("RATE_LIMITED");
    expect(Number(last!.headers["retry-after"])).toBeGreaterThan(0);
    expect(last!.headers["x-ratelimit-limit"]).toBe("3");
    expect(last!.headers["x-ratelimit-remaining"]).toBe("0");
  });

  it("upstream down -> 502 UPSTREAM_UNAVAILABLE", async () => {
    const res = await request(app).get("/notifications").set("Authorization", "Bearer cust-token");
    expect(res.status).toBe(502);
    expect(res.body.error.code).toBe("UPSTREAM_UNAVAILABLE");
    expect(res.body.error.correlation_id).toBe(res.headers["x-correlation-id"]);
  });

  it("multipart upload arrives upstream byte-identical", async () => {
    const boundary = "----testboundary42";
    const file = Buffer.from(Array.from({ length: 512 }, (_, i) => i % 256));
    const body = Buffer.concat([
      Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="x.pdf"\r\nContent-Type: application/pdf\r\n\r\n`),
      file,
      Buffer.from(`\r\n--${boundary}--\r\n`),
    ]);
    const res = await request(app)
      .post("/documents")
      .set("Authorization", "Bearer admin-token")
      .set("Content-Type", `multipart/form-data; boundary=${boundary}`)
      .send(body);
    expect(res.status).toBe(200);
    const got = seen.document.at(-1)!;
    expect(got.headers["content-type"]).toBe(`multipart/form-data; boundary=${boundary}`);
    expect(got.headers["x-user-role"]).toBe("ADMIN");
    expect(got.body.equals(body)).toBe(true);
  });

  it("CORS preflight is answered without auth", async () => {
    const res = await request(app)
      .options("/accounts")
      .set("Origin", "http://localhost:5173")
      .set("Access-Control-Request-Method", "POST");
    expect(res.status).toBe(204);
    expect(res.headers["access-control-allow-origin"]).toBe("http://localhost:5173");
    expect(res.headers["access-control-allow-methods"]).toBe("GET,POST,DELETE,OPTIONS");
    expect(res.headers["access-control-allow-headers"]).toContain("Authorization");
    expect(res.headers["access-control-expose-headers"]).toContain("Retry-After");
  });
});
