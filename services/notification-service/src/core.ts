// Shared conventions: JSON logs, correlation ID (AsyncLocalStorage), uniform errors.
import { AsyncLocalStorage } from "node:async_hooks";
import { randomUUID } from "node:crypto";
import type { NextFunction, Request, Response } from "express";

export const SERVICE_NAME = process.env.SERVICE_NAME || "notification-service";
export const CID_RE = /^[A-Za-z0-9._-]{8,64}$/;
export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

interface Ctx {
  correlationId: string;
  userId?: string;
}
export const als = new AsyncLocalStorage<Ctx>();

export function correlationId(): string {
  return als.getStore()?.correlationId ?? "-";
}

export function validCid(value: unknown): string | undefined {
  return typeof value === "string" && CID_RE.test(value) ? value : undefined;
}

export function nowIso(): string {
  return new Date().toISOString();
}

// ----------------------------------------------------------------------------- logging
const LEVELS: Record<string, number> = { DEBUG: 10, INFO: 20, WARN: 30, WARNING: 30, ERROR: 40 };
const MIN_LEVEL = LEVELS[(process.env.LOG_LEVEL || "INFO").toUpperCase()] ?? 20;

function log(level: "INFO" | "WARN" | "ERROR", message: string, fields: Record<string, unknown> = {}): void {
  if ((LEVELS[level] ?? 20) < MIN_LEVEL) return;
  const store = als.getStore();
  const line: Record<string, unknown> = {
    timestamp: nowIso(),
    level,
    service: SERVICE_NAME,
    correlation_id: store?.correlationId ?? "-",
    message,
  };
  if (store?.userId) line.user_id = store.userId;
  process.stdout.write(JSON.stringify({ ...line, ...fields }) + "\n");
}
export const logInfo = (m: string, f?: Record<string, unknown>) => log("INFO", m, f);
export const logWarn = (m: string, f?: Record<string, unknown>) => log("WARN", m, f);
export const logError = (m: string, f?: Record<string, unknown>) => log("ERROR", m, f);

// ----------------------------------------------------------------------------- errors
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

export function sendError(res: Response, status: number, code: string, message: string): void {
  const cid = correlationId();
  res.status(status).set("X-Correlation-ID", cid).json({ error: { code, message, correlation_id: cid } });
}

// ----------------------------------------------------------------------------- middleware
export function correlationMiddleware(req: Request, res: Response, next: NextFunction): void {
  const cid = validCid(req.header("x-correlation-id")) ?? randomUUID();
  const userId = req.header("x-user-id") || undefined;
  res.setHeader("X-Correlation-ID", cid);
  const start = process.hrtime.bigint();
  als.run({ correlationId: cid, userId }, () => {
    res.on("finish", () => {
      if (req.path === "/health") return;
      als.run({ correlationId: cid, userId }, () =>
        logInfo("request", {
          method: req.method,
          path: req.path,
          status: res.statusCode,
          duration_ms: Math.round(Number(process.hrtime.bigint() - start) / 1e6),
        }),
      );
    });
    next();
  });
}

export function notFoundHandler(_req: Request, res: Response): void {
  sendError(res, 404, "ROUTE_NOT_FOUND", "Route not found");
}

// eslint-disable-next-line @typescript-eslint/no-unused-vars
export function errorHandler(err: unknown, _req: Request, res: Response, _next: NextFunction): void {
  if (err instanceof ApiError) return sendError(res, err.status, err.code, err.message);
  const e = err as { type?: string; status?: number };
  if (e?.type === "entity.parse.failed") return sendError(res, 400, "BAD_REQUEST", "Malformed JSON body");
  if (e?.status && e.status >= 400 && e.status < 500) return sendError(res, 400, "BAD_REQUEST", "Bad request");
  logError("unhandled error", { exception: (err as Error)?.name ?? "Error" });
  sendError(res, 500, "INTERNAL_ERROR", "Internal server error");
}
