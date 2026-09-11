# Stage 1: Dependencies
FROM node:20-alpine AS deps
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json* .npmrc* ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --legacy-peer-deps --include=optional --ignore-scripts

# Stage 2: Build
FROM node:20-alpine AS builder
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run postinstall || true
ARG NEXT_PUBLIC_API_BASE_URL=/api/v1
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
ARG NEXT_PUBLIC_DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED=false
ARG NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED=false
ARG NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED=false
ENV NEXT_PUBLIC_DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED=$NEXT_PUBLIC_DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED \
    NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED=$NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED \
    NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED=$NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED
RUN npm run build

# Stage 3: Production
FROM node:20-alpine AS runner
WORKDIR /app
RUN apk add --no-cache libc6-compat
ENV NODE_ENV=production \
    HOSTNAME=0.0.0.0 \
    PORT=3000

COPY --from=builder --chown=node:node /app/public ./public
COPY --from=builder --chown=node:node /app/.next-build/standalone ./
COPY --from=builder --chown=node:node /app/.next-build/static ./.next-build/static

USER node

EXPOSE 3000

CMD ["node", "server.js"]
