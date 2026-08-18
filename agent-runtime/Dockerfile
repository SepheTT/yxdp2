FROM node:22.19.0-bookworm-slim AS build

WORKDIR /workspace
COPY agent-runtime/package.json agent-runtime/package-lock.json ./agent-runtime/
COPY third_party/pi/0.84.1-yxdp.5 ./third_party/pi/0.84.1-yxdp.5
COPY agent-runtime/.offline/npm-cache /npm-cache
WORKDIR /workspace/agent-runtime
RUN npm ci --ignore-scripts --offline --cache /npm-cache
COPY agent-runtime/tsconfig.json ./tsconfig.json
COPY agent-runtime/src ./src
COPY backend/app/contracts/agent-runtime/v1 /workspace/contracts/agent-runtime/v1
RUN npm run build \
    && npm sbom --omit=dev --sbom-format cyclonedx > /workspace/agent-runtime-phase6.cdx.json \
    && npm prune --omit=dev --ignore-scripts \
    && npm cache clean --force

FROM node:22.19.0-bookworm-slim AS runtime

RUN groupadd --gid 10001 agent-runtime \
    && useradd --uid 10001 --gid 10001 --home-dir /home/agent-runtime --create-home --shell /usr/sbin/nologin agent-runtime
ENV NODE_ENV=production \
    HOME=/home/agent-runtime
WORKDIR /app/agent-runtime
COPY --from=build --chown=10001:10001 /workspace/agent-runtime/package.json ./package.json
COPY --from=build --chown=10001:10001 /workspace/agent-runtime/node_modules ./node_modules
COPY --from=build --chown=10001:10001 /workspace/agent-runtime/dist ./dist
COPY --from=build --chown=10001:10001 /workspace/contracts /app/contracts
COPY --from=build --chown=10001:10001 /workspace/agent-runtime-phase6.cdx.json /app/agent-runtime-phase6.cdx.json
USER 10001:10001
EXPOSE 8091
CMD ["node", "dist/server.js"]
