import { createServer } from "node:http";
import { loadRuntimeConfig } from "./config.js";
const config = loadRuntimeConfig();
const server = createServer((request, response) => {
    if (request.method === "GET" && request.url === "/healthz") {
        response.writeHead(200, { "content-type": "application/json" });
        response.end(JSON.stringify({ status: "ok", phase: "phase1-foundation" }));
        return;
    }
    if (request.method === "GET" && request.url === "/readyz") {
        const status = config.enabled ? 200 : 503;
        response.writeHead(status, { "content-type": "application/json" });
        response.end(JSON.stringify({ ready: config.enabled, phase: "phase1-foundation" }));
        return;
    }
    response.writeHead(404, { "content-type": "application/json" });
    response.end(JSON.stringify({ error: "not_found" }));
});
server.listen(config.port, config.host, () => {
    process.stdout.write(`agent-runtime phase1 foundation listening on ${config.host}:${config.port}\n`);
});
//# sourceMappingURL=server.js.map