// Gateway routing table (context/01 section 3). First match wins.
import type { Config } from "./config";

export interface Route {
  upstream: string;
  timeoutMs: number;
  isPublic?: boolean;
  adminOnly?: boolean;
  aiLimited?: boolean; // shares the per-user AI counter
}

interface Rule {
  methods: string[] | "*";
  re: RegExp;
  build: (c: Config) => Route;
}

const SEG = "[^/]+";

const RULES: Rule[] = [
  { methods: ["POST"], re: /^\/auth\/(register|login)$/, build: (c) => ({ upstream: c.authUrl, timeoutMs: c.proxyTimeoutMs, isPublic: true }) },
  { methods: ["POST"], re: /^\/customers$/, build: (c) => ({ upstream: c.customerUrl, timeoutMs: c.proxyTimeoutMs }) },
  { methods: ["GET"], re: /^\/customers$/, build: (c) => ({ upstream: c.customerUrl, timeoutMs: c.proxyTimeoutMs, adminOnly: true }) },
  { methods: ["GET"], re: /^\/customers\/me$/, build: (c) => ({ upstream: c.customerUrl, timeoutMs: c.proxyTimeoutMs }) },
  { methods: ["POST"], re: new RegExp(`^/customers/${SEG}/kyc$`), build: (c) => ({ upstream: c.customerUrl, timeoutMs: c.proxyTimeoutMs, adminOnly: true }) },
  { methods: ["GET"], re: new RegExp(`^/accounts/${SEG}/statement$`), build: (c) => ({ upstream: c.transactionUrl, timeoutMs: c.proxyTimeoutMs }) },
  { methods: "*", re: /^\/accounts$/, build: (c) => ({ upstream: c.accountUrl, timeoutMs: c.proxyTimeoutMs }) },
  { methods: ["GET"], re: new RegExp(`^/accounts/${SEG}$`), build: (c) => ({ upstream: c.accountUrl, timeoutMs: c.proxyTimeoutMs }) },
  { methods: ["POST"], re: /^\/transactions\/.+$/, build: (c) => ({ upstream: c.transactionUrl, timeoutMs: c.proxyTimeoutMs }) },
  { methods: ["GET"], re: /^\/notifications$/, build: (c) => ({ upstream: c.notificationUrl, timeoutMs: c.proxyTimeoutMs }) },
  { methods: "*", re: new RegExp(`^/documents(/${SEG})?$`), build: (c) => ({ upstream: c.documentUrl, timeoutMs: c.proxyTimeoutMs, adminOnly: true }) },
  { methods: ["POST"], re: /^\/ai\/ingest$/, build: (c) => ({ upstream: c.aiUrl, timeoutMs: c.ingestTimeoutMs, adminOnly: true }) },
  { methods: ["GET"], re: /^\/ai\/(audit-logs|stats)$/, build: (c) => ({ upstream: c.aiUrl, timeoutMs: c.aiTimeoutMs, adminOnly: true }) },
  { methods: ["POST"], re: /^\/ai\/(chat|explain-transactions)$/, build: (c) => ({ upstream: c.aiUrl, timeoutMs: c.aiTimeoutMs, aiLimited: true }) },
];

/** Returns the route for method + path, or undefined (-> 404 ROUTE_NOT_FOUND). /internal/* and POST /auth/validate never match. */
export function matchRoute(method: string, path: string, config: Config): Route | undefined {
  for (const r of RULES) {
    if ((r.methods === "*" || r.methods.includes(method)) && r.re.test(path)) return r.build(config);
  }
  return undefined;
}
