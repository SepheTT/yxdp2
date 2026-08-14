import { createServer } from "node:http";
import { loadRuntimeConfig } from "./config.js";
const config = loadRuntimeConfig();
const server = createServer((request, response) => {
    if (request.method === "GET" && request.url === "/healthz") {
        response.writeHead(200, { "content-type": "application/json" });
        response.end(JSON.stringify({ status: "ok", phase: "phase2-r2-r7" }));
        return;
    }
    if (request.method === "GET" && request.url === "/readyz") {
        const status = config.enabled ? 200 : 503;
        response.writeHead(status, { "content-type": "application/json" });
        response.end(JSON.stringify({ ready: config.enabled, phase: "phase2-r2-r7" }));
        return;
    }
    response.writeHead(404, { "content-type": "application/json" });
    response.end(JSON.stringify({ error: "not_found" }));
});
server.listen(config.port, config.host, () => {
    process.stdout.write(`agent-runtime phase2 R2-R7 listening on ${config.host}:${config.port}\n`);
});
//# sourceMappingURL=server.js.map