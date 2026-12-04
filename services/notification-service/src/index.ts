import { createApp } from "./app";
import { startConsumer, stopConsumer } from "./consumer";
import { logInfo, logWarn } from "./core";
import { closePool, waitForDb } from "./db";

const PORT = 8005;

const server = createApp().listen(PORT, () => logInfo("notification-service listening", { port: PORT }));

void (async () => {
  if (!(await waitForDb())) logWarn("database still unavailable after startup retries");
  await startConsumer();
})();

async function shutdown(): Promise<void> {
  await stopConsumer();
  server.close();
  await closePool().catch(() => undefined);
  process.exit(0);
}
process.on("SIGTERM", () => void shutdown());
process.on("SIGINT", () => void shutdown());
