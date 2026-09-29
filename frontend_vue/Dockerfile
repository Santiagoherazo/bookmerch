# ─────────────────────────────────────────────────────────────────────────
#  BookMerch Vue — Dockerfile (construcción con Node + servido con nginx)
# ─────────────────────────────────────────────────────────────────────────

# ── Stage 1: Build Vue ────────────────────────────────────────────────────
FROM node:20-alpine AS vue-builder

WORKDIR /app

# Dependencias primero (mejor cache de Docker)
COPY package.json package-lock.json ./
RUN npm ci

# Código fuente
COPY index.html vite.config.js tailwind.config.js postcss.config.js ./
COPY src ./src
# Assets estáticos (modelos 3D, logos): el viewer los sirve desde /models/...
COPY public ./public

# EJ-7 seguridad: VITE_API_KEY viaja como build-arg (el build corre DENTRO del
# contenedor). Vite la expone como import.meta.env.VITE_API_KEY → el bundle la
# adjunta como X-Api-Key en las llamadas al gateway.
ARG VITE_API_KEY
ENV VITE_API_KEY=$VITE_API_KEY

# Build release
RUN npm run build

# ── Stage 2: Servidor Nginx ───────────────────────────────────────────────
FROM nginx:1.27-alpine

COPY --from=vue-builder /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Pre-comprimir assets estáticos
RUN find /usr/share/nginx/html -type f \( -name "*.js" -o -name "*.css" -o -name "*.html" -o -name "*.json" -o -name "*.svg" \) \
    -exec gzip -k -9 {} \;

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]