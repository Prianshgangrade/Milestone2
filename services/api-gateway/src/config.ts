// Configuration from environment variables only (names as in .env.example).
export interface Config {
  authUrl: string;
  customerUrl: string;
  accountUrl: string;
  transactionUrl: string;
  notificationUrl: string;
  documentUrl: string;
  aiUrl: string;
  redisUrl: string;
  aiLimit: number;
  globalLimit: number;
  proxyTimeoutMs: number;
  aiTimeoutMs: number;
  ingestTimeoutMs: number;
  internalTimeoutMs: number;
  internalMaxRetries: number;
  internalBackoffMs: number;
  corsOrigins: string[];
}

function num(env: NodeJS.ProcessEnv, name: string, dflt: number): number {
  const v = Number(env[name]);
  return env[name] !== undefined && env[name] !== "" && Number.isFinite(v) ? v : dflt;
}

const trim = (u: string) => u.replace(/\/+$/, "");

export function loadConfig(env: NodeJS.ProcessEnv = process.env): Config {
  return {
    authUrl: trim(env.AUTH_SERVICE_URL || "http://auth-service:8001"),
    customerUrl: trim(env.CUSTOMER_SERVICE_URL || "http://customer-service:8002"),
    accountUrl: trim(env.ACCOUNT_SERVICE_URL || "http://account-service:8003"),
    transactionUrl: trim(env.TRANSACTION_SERVICE_URL || "http://transaction-service:8004"),
    notificationUrl: trim(env.NOTIFICATION_SERVICE_URL || "http://notification-service:8005"),
    documentUrl: trim(env.DOCUMENT_SERVICE_URL || "http://document-service:8006"),
    aiUrl: trim(env.AI_ASSISTANT_SERVICE_URL || "http://ai-assistant-service:8007"),
    redisUrl: env.REDIS_URL || "redis://redis:6379/0",
    aiLimit: num(env, "AI_RATE_LIMIT_PER_MINUTE", 10),
    globalLimit: num(env, "GLOBAL_RATE_LIMIT_PER_MINUTE", 120),
    proxyTimeoutMs: num(env, "GATEWAY_PROXY_TIMEOUT_SECONDS", 10) * 1000,
    aiTimeoutMs: num(env, "GATEWAY_AI_PROXY_TIMEOUT_SECONDS", 60) * 1000,
    ingestTimeoutMs: num(env, "GATEWAY_INGEST_TIMEOUT_SECONDS", 180) * 1000,
    internalTimeoutMs: num(env, "INTERNAL_HTTP_TIMEOUT_SECONDS", 5) * 1000,
    internalMaxRetries: num(env, "INTERNAL_HTTP_MAX_RETRIES", 2),
    internalBackoffMs: num(env, "INTERNAL_HTTP_BACKOFF_SECONDS", 0.3) * 1000,
    corsOrigins: (env.CORS_ALLOWED_ORIGINS || "http://localhost:5173")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  };
}
