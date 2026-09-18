# ─────────────────────────────────────────────────────────────────────────
#  BookMerch Flutter — Dockerfile estable para Docker Desktop Windows/WSL2
#  Fix: git safe.directory + versión Flutter explícita desde releases API
# ─────────────────────────────────────────────────────────────────────────

# ── Stage 1: Build Flutter Web ───────────────────────────────────────────
FROM ubuntu:22.04 AS flutter-builder

ENV DEBIAN_FRONTEND=noninteractive
ENV FLUTTER_VERSION=3.24.5
ENV FLUTTER_HOME=/opt/flutter
ENV PATH="${FLUTTER_HOME}/bin:${PATH}"
# ── FIX CRÍTICO: decirle a git que confíe en /opt/flutter aunque sea root ──
ENV GIT_CONFIG_GLOBAL=/root/.gitconfig

# Dependencias mínimas
RUN apt-get update -qq && \
    apt-get install -y --no-install-recommends \
        curl \
        git \
        unzip \
        xz-utils \
        ca-certificates \
        libglu1-mesa \
    && rm -rf /var/lib/apt/lists/*

# ── FIX: registrar safe.directory ANTES de tocar Flutter ─────────────────
# Sin esto, git falla con "dubious ownership" al correr como root,
# y Flutter reporta versión 0.0.0-unknown → pub get falla con SDK mismatch
RUN git config --global --add safe.directory /opt/flutter && \
    git config --global --add safe.directory '*'

# Descargar e instalar Flutter SDK desde CDN oficial de Google
RUN curl -fsSL \
    "https://storage.googleapis.com/flutter_infra_release/releases/stable/linux/flutter_linux_${FLUTTER_VERSION}-stable.tar.xz" \
    -o /tmp/flutter.tar.xz && \
    tar -xf /tmp/flutter.tar.xz -C /opt/ && \
    rm /tmp/flutter.tar.xz

# Verificar que la versión es correcta antes de continuar
RUN flutter --version

# Deshabilitar analytics (evita prompts interactivos)
RUN flutter config --no-analytics && \
    flutter config --enable-web

# Pre-calentar solo herramientas web (no descarga Android/iOS/desktop)
RUN flutter precache --web --no-android --no-ios --no-linux --no-macos --no-windows --no-fuchsia

WORKDIR /app

# ── Dependencias primero (mejor cache de Docker) ──────────────────────────
COPY pubspec.yaml pubspec.lock* ./
RUN flutter pub get

# ── Código fuente ─────────────────────────────────────────────────────────
COPY . .

RUN mkdir -p assets/images

# Inicializar soporte web si no existe
RUN flutter create . --platforms web --project-name bookmerch 2>/dev/null || true

# ── Build release ─────────────────────────────────────────────────────────
RUN flutter build web \
        --release \
        --pwa-strategy=none \
        --no-tree-shake-icons

# ── Stage 2: Servidor Nginx ───────────────────────────────────────────────
FROM nginx:1.27-alpine

COPY --from=flutter-builder /app/build/web /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Pre-comprimir assets estáticos
RUN find /usr/share/nginx/html -type f \( -name "*.js" -o -name "*.css" -o -name "*.html" -o -name "*.json" \) \
    -exec gzip -k -9 {} \;

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
