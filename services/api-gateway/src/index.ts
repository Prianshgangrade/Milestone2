import { createApp } from "./app";
import { loadConfig } from "./config";
import { logInfo } from "./core";
import { RedisStore } from "./store";

const PORT = 8000;
const config = loadConfig();
const app = createApp({ config, store: new RedisStore(config.redisUrl) });

app.listen(PORT, "0.0.0.0", () => logInfo("api-gateway listening", { port: PORT }));

process.on("SIGTERM", () => process.exit(0));
process.on("SIGINT", () => process.exit(0));
