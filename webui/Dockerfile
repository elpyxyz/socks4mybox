FROM node:26-alpine AS build
WORKDIR /app
COPY package.json package-lock.json .npmrc ./
# Exactly the versions in package-lock.json, checked by their hashes.
RUN npm ci
COPY . .
RUN npm run build

# Neither Node nor the packages for building are in what runs.
FROM caddy:2.11-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
