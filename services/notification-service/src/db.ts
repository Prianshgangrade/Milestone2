// Postgres (notif-db) access. Pool is created lazily so a down DB never crashes startup.
import { Pool } from "pg";
import { logWarn } from "./core";

let pool: Pool | null = null;

export function getPool(): Pool {
  if (!pool) {
    pool = new Pool({ connectionString: process.env.NOTIF_DB_URL, max: 10, connectionTimeoutMillis: 3000 });
    pool.on("error", () => logWarn("idle database client error"));
  }
  return pool;
}

export async function dbHealthy(): Promise<boolean> {
  try {
    await getPool().query("SELECT 1");
    return true;
  } catch {
    return false;
  }
}

/** Retry the first DB connection for ~30 s so start order is forgiving. Never throws. */
export async function waitForDb(attempts = 30): Promise<boolean> {
  for (let i = 1; i <= attempts; i++) {
    if (await dbHealthy()) return true;
    logWarn("database not ready, retrying", { attempt: i });
    await new Promise((r) => setTimeout(r, 1000));
  }
  return false;
}

export async function closePool(): Promise<void> {
  if (pool) {
    const p = pool;
    pool = null;
    await p.end();
  }
}
