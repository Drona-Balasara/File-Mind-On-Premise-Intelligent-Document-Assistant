# File Mind's web app, served by Caddy, which also passes /api to the server (deploy/compose.yaml).

FROM node:24.24.0-alpine3.25 AS build
WORKDIR /web
# Dependencies first: their layer stays cached while only the app's code changes.
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM caddy:2.11.9-alpine
COPY --from=build /web/dist /srv
