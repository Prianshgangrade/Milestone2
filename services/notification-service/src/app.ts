import express, { NextFunction, Request, Response } from "express";
import { brokerConnected } from "./consumer";
import {
  ApiError,
  correlationMiddleware,
  errorHandler,
  notFoundHandler,
  nowIso,
  SERVICE_NAME,
  UUID_RE,
} from "./core";
import { dbHealthy, getPool } from "./db";

function intParam(raw: unknown, name: string, def: number, min: number, max: number): number {
  if (raw === undefined) return def;
  if (typeof raw !== "string" || !/^\d+$/.test(raw)) {
    throw new ApiError(422, "VALIDATION_ERROR", `${name}: must be an integer`);
  }
  const n = Number(raw);
  if (n < min || n > max) {
    const range = max === Number.MAX_SAFE_INTEGER ? `>= ${min}` : `between ${min} and ${max}`;
    throw new ApiError(422, "VALIDATION_ERROR", `${name}: must be ${range}`);
  }
  return n;
}

export function createApp() {
  const app = express();
  app.disable("x-powered-by");
  app.use(correlationMiddleware);
  app.use(express.json());

  app.get("/health", async (_req: Request, res: Response) => {
    const database = (await dbHealthy()) ? "ok" : "down";
    const rabbitmq = brokerConnected() ? "ok" : "down";
    if (database === "ok" && rabbitmq === "ok") {
      res.json({ status: "ok", service: SERVICE_NAME, time: nowIso() });
    } else {
      res.status(503).json({ status: "degraded", service: SERVICE_NAME, checks: { database, rabbitmq } });
    }
  });

  app.get("/notifications", async (req: Request, res: Response, next: NextFunction) => {
    try {
      const userId = req.header("x-user-id");
      const role = req.header("x-user-role");
      if (!userId || !UUID_RE.test(userId) || (role !== "CUSTOMER" && role !== "ADMIN")) {
        throw new ApiError(401, "UNAUTHORIZED", "Missing or invalid identity headers");
      }
      const limit = intParam(req.query.limit, "limit", 50, 1, 200);
      const offset = intParam(req.query.offset, "offset", 0, 0, Number.MAX_SAFE_INTEGER);

      const pool = getPool();
      const [rows, count] = await Promise.all([
        pool.query(
          `SELECT notification_id, type, message, created_at, correlation_id
             FROM notifications WHERE user_id = $1
            ORDER BY created_at DESC, notification_id DESC
            LIMIT $2 OFFSET $3`,
          [userId, limit, offset],
        ),
        pool.query("SELECT count(*)::int AS total FROM notifications WHERE user_id = $1", [userId]),
      ]);
      res.json({
        items: rows.rows.map((r) => ({
          notification_id: r.notification_id,
          type: r.type,
          message: r.message,
          created_at: new Date(r.created_at).toISOString(),
          correlation_id: r.correlation_id,
        })),
        total: count.rows[0].total,
      });
    } catch (err) {
      next(err);
    }
  });

  app.use(notFoundHandler);
  app.use(errorHandler);
  return app;
}
