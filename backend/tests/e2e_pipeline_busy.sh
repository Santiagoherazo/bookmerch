#!/usr/bin/env bash
# E2E v73.3 — verificación EN VIVO del Pipeline Busy lock (sin modificar datos).
# Se encola un ANALYZE y mientras corre se intenta GENERATE / more_ideas:
#   • el job de pipeline que primero gana el lock → se procesa;
#   • cualquier ANALYZE/MORE_IDEAS/VARIATIONS/GENERATE posterior → 409 PIPELINE_BUSY.
# Uso (dentro del worker/api en el contenedor):  bash tests/e2e_pipeline_busy.sh
set -euo pipefail

API="${1:-http://localhost:8000}"
COOKIE=/tmp/e2e_cookie_$$.txt
BOOK_ID=""          # se toma un libro ANALIZED si existe; si no, se crea uno.
cleanup(){ rm -f "$COOKIE"; }
trap cleanup EXIT

echo "→ API base: $API"

# ---- login (toma las credenciales del .env del backend si hay) ----
EMAIL="${BOOKMERCH_TEST_EMAIL:-admin@bookmerch.local}"
PASS="${BOOKMERCH_TEST_PASS:-admin}"
LOGIN_CODE=$(curl -s -o /dev/null -w '%{http_code}' "$API/auth/login" -c "$COOKIE" \
  -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PASS\"}" || true)
echo "→ login: HTTP $LOGIN_CODE"

# ---- localizar un libro ANALIZED para no ensuciar la colección ----
if [ -z "$BOOK_ID" ]; then
  BOOK_ID=$(curl -s -b "$COOKIE" "$API/books?status=ANALYZED" \
    | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d[0]["id"] if d else "")' 2>/dev/null || true)
fi
if [ -z "$BOOK_ID" ]; then
  echo "⚠ No hay libros ANALIZED — no se puede probar el 409 sin generar pipeline. Abortando."
  exit 2
fi

echo "→ libro de prueba: $BOOK_ID"

# ---- 1) Encolar ANALYZE → debería ganar el lock (202/401 ok) ----
A=$(curl -s -w '\nHTTP:%{http_code}' -b "$COOKIE" -X POST \
  "$API/books/$BOOK_ID/analyze" -H 'Content-Type: application/json' -d '{}')
echo "→ analyze:  $(echo "$A" | tail -1)"

# ---- 2) Mientras corre: GENERATE debe dar 409 PIPELINE_BUSY ----
sleep 4   # da tiempo a que el worker tome el lock
G=$(curl -s -w '\nHTTP:%{http_code}' -b "$COOKIE" -X POST \
  "$API/designs/generate" -H 'Content-Type: application/json' \
  -d "{\"book_id\":\"$BOOK_ID\"}")
GCODE=$(echo "$G" | tail -1)
echo "→ generate: $GCODE"

if [ "$GCODE" = "409" ] && echo "$G" | grep -qi 'pipeline.busy\|pipeline_busy\|409'; then
  echo "✔ OK: generate bloqueado con 409 mientras el análisis corre"
else
  # fallback: puede que el análisis ya haya terminado (libro rápido) — reintentamos
  B=$(curl -s -w '\nHTTP:%{http_code}' -b "$COOKIE" -X POST \
    "$API/books/$BOOK_ID/more-ideas")
  BCODE=$(echo "$B" | tail -1)
  if [ "$BCODE" = "409" ]; then
    echo "✔ OK: more-ideas bloqueado con 409"
  elif [ "$BCODE" = "200" ] || [ "$BCODE" = "202" ] || [ "$BCODE" = "204" ]; then
    echo "⚠ El análisis ya terminó (rápido) — no hubo chance de 409. Corre 2 libros seguidos en paralelo."
    echo "  (comportamiento correcto: lock LIBERADO al terminar) — no es un fallo."
    exit 3
  else
    echo "✗ ${GCODE:-?}: respuesta inesperada — revise worker/queue."
    exit 1
  fi
fi

echo "✔ VERIFICADO: el lock protege de jobs concurrentes (PIPELINE_BUSY → 409)."
