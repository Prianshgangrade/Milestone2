// Rate-limit counter stores: Redis in production, in-memory for tests.
import Redis from "ioredis";
import { logError, logInfo } from "./core";

export interface CounterStore {
  /** INCR key then EXPIRE key ttl; returns the new count. Rejects if the store is unreachable. */
  incr(key: string, ttlSeconds: number): Promise<number>;
  ping(): Promise<boolean>;
}

export class MemoryStore implements CounterStore {
  counts = new Map<string, number>();
  up = true;
  async incr(key: string): Promise<number> {
    if (!this.up) throw new Error("store down");
    const n = (this.counts.get(key) ?? 0) + 1;
    this.counts.set(key, n);
    return n;
  }
  async ping(): Promise<boolean> {
    return this.up;
  }
}

export class RedisStore implements CounterStore {
  private client: Redis;
  private connected = false;

  constructor(url: string) {
    // enableOfflineQueue=false: commands fail fast while Redis is down, so requests are never blocked.
    this.client = new Redis(url, { enableOfflineQueue: false, maxRetriesPerRequest: 1 });
    this.client.on("ready", () => {
      this.connected = true;
      logInfo("redis connected");
    });
    this.client.on("error", (err: Error) => {
      if (this.connected) logError("redis error", { exception: err.name });
      this.connected = false;
    });
  }

  async incr(key: string, ttlSeconds: number): Promise<number> {
    const res = await this.client.multi().incr(key).expire(key, ttlSeconds).exec();
    if (!res || res[0][0]) throw res?.[0][0] ?? new Error("redis exec failed");
    return Number(res[0][1]);
  }

  async ping(): Promise<boolean> {
    try {
      const pong = await Promise.race([
        this.client.ping(),
        new Promise<never>((_, rej) => setTimeout(() => rej(new Error("timeout")), 1000)),
      ]);
      return pong === "PONG";
    } catch {
      return false;
    }
  }
}
