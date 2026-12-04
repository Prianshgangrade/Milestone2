// Streaming reverse proxy: bodies are never parsed (multipart passes through byte-identical).
import http from "node:http";
import https from "node:https";
import type { Request, Response } from "express";
import { correlationId, logError, logWarn, sendError } from "./core";
import type { Route } from "./routes";

export interface Identity {
  userId: string;
  role: string;
}

// Client headers never forwarded (identity is re-injected by the gateway only) + hop-by-hop headers.
const STRIP_REQUEST = ["authorization", "x-user-id", "x-user-role", "x-correlation-id", "host", "connection", "keep-alive", "proxy-connection", "upgrade", "te", "trailer"];
const STRIP_RESPONSE = ["connection", "keep-alive", "transfer-encoding", "proxy-connection", "upgrade", "trailer", "x-correlation-id"];

function sendOnce(url: URL, req: Request, headers: http.OutgoingHttpHeaders, timeoutMs: number, withBody: boolean): Promise<http.IncomingMessage> {
  return new Promise((resolve, reject) => {
    const mod = url.protocol === "https:" ? https : http;
    // Raw path (no WHATWG normalisation of "..", "\\" or "%2e").
    const upReq = mod.request({ protocol: url.protocol, hostname: url.hostname, port: url.port, path: req.originalUrl, method: req.method, headers }, (upRes) => {
      clearTimeout(timer);
      resolve(upRes);
    });
    const timer = setTimeout(() => upReq.destroy(new Error("upstream timeout")), timeoutMs);
    upReq.on("error", (err) => {
      clearTimeout(timer);
      reject(err);
    });
    if (withBody) req.pipe(upReq);
    else upReq.end();
  });
}

function readAll(stream: http.IncomingMessage): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    stream.on("data", (c: Buffer) => chunks.push(c));
    stream.on("end", () => resolve(Buffer.concat(chunks)));
    stream.on("error", reject);
  });
}

function hasErrorShape(body: Buffer): boolean {
  try {
    const j = JSON.parse(body.toString("utf8"));
    return typeof j?.error?.code === "string";
  } catch {
    return false;
  }
}

export async function proxy(req: Request, res: Response, route: Route, identity?: Identity): Promise<void> {
  const target = new URL(route.upstream); // host only; the path is forwarded raw in sendOnce
  const isGet = req.method === "GET" || req.method === "HEAD";

  const headers: http.OutgoingHttpHeaders = { ...req.headers };
  for (const h of STRIP_REQUEST) delete headers[h];
  if (isGet) {
    delete headers["content-length"];
    delete headers["transfer-encoding"];
  }
  headers["x-correlation-id"] = correlationId();
  if (identity) {
    headers["x-user-id"] = identity.userId;
    headers["x-user-role"] = identity.role;
  }

  // Retry a GET once on connection error / timeout; never retry other methods.
  const attempts = isGet ? 2 : 1;
  let upRes: http.IncomingMessage | undefined;
  for (let i = 1; i <= attempts && !upRes; i++) {
    try {
      upRes = await sendOnce(target, req, headers, route.timeoutMs, !isGet);
    } catch (err) {
      logWarn("upstream request failed", { upstream: target.host, attempt: i, exception: (err as Error).message });
    }
  }
  if (!upRes) {
    logError("upstream unavailable", { upstream: target.host, method: req.method, path: req.path });
    return sendError(res, 502, "UPSTREAM_UNAVAILABLE", "Upstream service unavailable");
  }

  const status = upRes.statusCode ?? 502;
  const outHeaders: http.OutgoingHttpHeaders = { ...upRes.headers };
  for (const h of STRIP_RESPONSE) delete outHeaders[h];
  outHeaders["x-correlation-id"] = correlationId();

  if (status >= 500) {
    // 5xx without a body of our error shape -> 502 UPSTREAM_UNAVAILABLE.
    const body = await readAll(upRes);
    if (!hasErrorShape(body)) {
      logError("upstream returned 5xx without error body", { upstream: target.host, upstream_status: status });
      return sendError(res, 502, "UPSTREAM_UNAVAILABLE", "Upstream service unavailable");
    }
    outHeaders["content-length"] = String(body.length);
    res.writeHead(status, outHeaders);
    res.end(body);
    return;
  }

  res.writeHead(status, outHeaders);
  upRes.pipe(res);
}
