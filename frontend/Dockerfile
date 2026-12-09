FROM node:24-slim AS deps

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

FROM node:24-slim AS builder

WORKDIR /app

COPY --from=deps /app/node_modules ./node_modules
COPY . .

ARG NEXT_PUBLIC_API_URL
ARG NEXT_PUBLIC_MEDIA_HOST=""
ARG NEXT_PUBLIC_LEGACY_MEDIA_HOST=""
ARG NEXT_PUBLIC_DEMO_VIDEO_URL=""
ARG NEXT_PUBLIC_LEGAL_HOSTS=""
ARG NEXT_PUBLIC_BUILD_VERSION=""

ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    NEXT_PUBLIC_MEDIA_HOST=$NEXT_PUBLIC_MEDIA_HOST \
    NEXT_PUBLIC_LEGACY_MEDIA_HOST=$NEXT_PUBLIC_LEGACY_MEDIA_HOST \
    NEXT_PUBLIC_DEMO_VIDEO_URL=$NEXT_PUBLIC_DEMO_VIDEO_URL \
    NEXT_PUBLIC_LEGAL_HOSTS=$NEXT_PUBLIC_LEGAL_HOSTS \
    NEXT_PUBLIC_BUILD_VERSION=$NEXT_PUBLIC_BUILD_VERSION \
    NEXT_TELEMETRY_DISABLED=1

RUN npm run build

FROM node:24-slim AS runner

WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

RUN groupadd --gid 1001 nodejs \
    && useradd --uid 1001 --gid nodejs --no-create-home --shell /usr/sbin/nologin nextjs \
    && mkdir -p .next \
    && chown nextjs:nodejs .next

COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs

EXPOSE 3000

CMD ["node", "server.js"]
