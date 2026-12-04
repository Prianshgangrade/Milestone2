// Express app: correlation ID -> CORS -> health -> route match -> rate limit -> JWT -> RBAC -> proxy.
import express, { type NextFunction, type Request, type Response } from "express";
import type { Config } from "./config";
import { ApiError, SERVICE_NAME, als, correlationId, correlationMiddleware, errorHandler, logError, logWarn, nowIso, sendError } from "./core";
import { proxy, type Identity } from "./proxy";
import { matchRoute } from "./routes";
import type { CounterStore } from "./store";

export interface AppDeps {
  config: Config;
  store: CounterStore;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const RETRYABLE = new Set([502, 503, 504]);

function cors(origins: string[]) {
  return (req: Request, res: Response, next: NextFunction): void => {
    const origin = req.header("origin");
    const allowed = !!origin && origins.includes(origin);
    if (allowed) {
      res.setHeader("Access-Control-Allow-Origin", origin as string);
      res.setHeader("Vary", "Origin");
      res.setHeader("Access-Control-Expose-Headers", "X-Correlation-ID, Retry-After, X-RateLimit-Limit, X-RateLimit-Remaining");
    }
    if (req.method === "OPTIONS") {
      if (allowed) {
        res.setHeader("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS");
        res.setHeader("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Correlation-ID");
        res.setHeader("Access-Control-Max-Age", "600");
      }
      res.status(204).end();
      return;
    }
    next();
  };
}

export function createApp({ config, store }: AppDeps): express.Express {
  const app = express();
  app.disable("x-powered-by");
  app.set("etag", false);

  /** Fixed-window limit. Returns false (and sends 429) when over the limit; allows on store failure. */
  async function rateLimit(res: Response, scope: string, id: string, max: number): Promise<boolean> {
    const nowSec = Math.floor(Date.now() / 1000);
    const key = `rl:${scope}:${id}:${Math.floor(nowSec / 60)}`;
    let count: number;
    try {
      count = await store.incr(key, 70);
    } catch (err) {
      logError("rate limiter unavailable, allowing request", { exception: (err as Error).message });
      return true;
    }
    res.setHeader("X-RateLimit-Limit", String(max));
    res.setHeader("X-RateLimit-Remaining", String(Math.max(0, max - count)));
    if (count > max) {
      res.setHeader("Retry-After", String(60 - (nowSec % 60)));
      logWarn("rate limited", { scope });
      sendError(res, 429, "RATE_LIMITED", `Rate limit exceeded: ${max} requests per minute`);
      return false;
    }
    return true;
  }

  /** Validates the bearer token via auth-service. Returns undefined when a response was already sent. */
  async function authenticate(req: Request, res: Response): Promise<Identity | undefined> {
    const header = req.header("authorization");
    if (!header) throw new ApiError(401, "UNAUTHORIZED", "Missing Authorization header");
    const m = /^Bearer\s+(\S+)\s*$/i.exec(header);
    if (!m) throw new ApiError(401, "INVALID_TOKEN", "Authorization header must be 'Bearer <token>'");

    let upstream: globalThis.Response | undefined;
    for (let attempt = 0; attempt <= config.internalMaxRetries; attempt++) {
      if (attempt > 0) await sleep(config.internalBackoffMs * 2 ** (attempt - 1));
      try {
        upstream = await fetch(`${config.authUrl}/auth/validate`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Correlation-ID": correlationId() },
          body: JSON.stringify({ token: m[1] }),
          signal: AbortSignal.timeout(config.internalTimeoutMs),
        });
        if (!RETRYABLE.has(upstream.status)) break;
      } catch (err) {
        upstream = undefined;
        logWarn("auth-service call failed", { attempt: attempt + 1, exception: (err as Error).name });
      }
    }
    if (upstream?.status === 200) {
      const body = (await upstream.json()) as { user_id?: string; role?: string };
      if (body.user_id && body.role) return { userId: body.user_id, role: body.role };
    } else if (upstream?.status === 401) {
      // Pass auth-service's 401 (INVALID_TOKEN / TOKEN_EXPIRED) through unchanged.
      const text = await upstream.text();
      res.status(401).type(upstream.headers.get("content-type") || "application/json").send(text);
      return undefined;
    }
    logError("auth-service unavailable", { upstream_status: upstream?.status ?? null });
    throw new ApiError(502, "UPSTREAM_UNAVAILABLE", "Authentication service unavailable");
  }

  app.use(correlationMiddleware);
  app.use(cors(config.corsOrigins));

  app.get("/health", async (_req, res) => {
    if (await store.ping()) {
      res.json({ status: "ok", service: SERVICE_NAME, time: nowIso() });
    } else {
      res.status(503).json({ status: "degraded", service: SERVICE_NAME, checks: { redis: "down" } });
    }
  });

  app.use((req: Request, res: Response, next: NextFunction) => {
    (async () => {
      // Reject backslashes, encoded dots/slashes and dot segments so the path cannot be normalised to /internal/*.
      const unsafe = /\\|%5c|%2e|%2f|(^|\/)\.\.?(\/|$)/i.test(req.path);
      const route = unsafe ? undefined : matchRoute(req.method, req.path, config);
      if (!route) throw new ApiError(404, "ROUTE_NOT_FOUND", "Route not found");

      if (!route.aiLimited && !(await rateLimit(res, "ip", req.ip || req.socket.remoteAddress || "unknown", config.globalLimit))) return;

      let identity: Identity | undefined;
      if (!route.isPublic) {
        identity = await authenticate(req, res);
        if (!identity) return;
        const ctx = als.getStore();
        if (ctx) ctx.userId = identity.userId;
        if (route.adminOnly && identity.role !== "ADMIN") throw new ApiError(403, "FORBIDDEN_ROLE", "ADMIN role required");
        if (route.aiLimited && !(await rateLimit(res, "ai", identity.userId, config.aiLimit))) return;
      }

      await proxy(req, res, route, identity);
    })().catch(next);
  });

  app.use(errorHandler);
  return app;
}
