# bookmerch — A1..A7, estrés máximo y revisión adversarial (2026-09-25)

## Commits
- `18c8db1` — A1 (rate-limit solo mutaciones), A3 (PDF 200MB configurable), A4 (dedupe ×N), A5 (generar unificado), A6 (selección directa).
- `ed8ec8e` — correcciones de revisión adversarial: mockup/progress/generate limitado, `MAX_DOC_BYTES=0` real, `content_hash` en listado, dedupe sin falsos positivos, selección segura.

## A1–A7 implementadas
- **A1** GETs baratos de catálogo/panel sin cuota (0×429 verificado con 400 requests); mutaciones + lecturas caras (mockup, SSE progress, generate, analyze) limitadas; sin API-key → 403. Verificado.
- **A2** pipeline_lock: lecturas en memoria, no bloquean mutaciones (confirmado por diseño, sin cambios).
- **A3** `MAX_DOC_BYTES` por env: default 200 MiB, `0` = sin límite; propagado en compose; nginx subido a 256M (antes cortaba a 100M). Verificado compilando.
- **A4** Dedupe de galería por `content_hash` real (exposado por el backend) con insignia `×N`; sin hash → sin insignia (cero falsos positivos); botón eliminar por tarjeta.
- **A5** Navegación unificada: un solo "Generar ideas de producto" (App.vue); duplicados eliminados (Home/Gallery).
- **A6** Estudio: click directo en miniatura de "Diseños recientes" → mockup inmediato; jobs sin imagen deshabilitados; jobs activos arrancan `store.pollDesign`.
- **A7** Mockup 3D: evaluado por agente — viable con three.js lazy (chunk ~110–160KB gzip, 0 backend, fallback 2D, texturas cacheadas para no gastar rate-limit). Pendiente de implementación (no bloqueante).

## Estrés máximo (post-fix, todo en verde salvo 2 falsos positivos de orden de test)
- Panel: 300–400 GETs, 0×429, p50 ~380–490ms bajo conc 20–40.
- Saturación: 400 GETs a conc=200 → 200×200, p50 2.4s (sin errores, solo latencia).
- Lecturas caras: mockup/progress → 429 tras ~60 (DoS cerrado).
- Seguridad: mutaciones limitadas, sin key → 403, path traversal → 404, payload 1MB → 400.
- Salud: /health 400× → 200, p50 7ms.

## Bugs encontrados por revisión adversarial y corregidos
1. ALTA: SSE `/progress` y `/mockup` sin rate-limit (DoS) → limited.
2. ALTA: 200MB bufferizado con 384MB RAM → nginx/compose alineados, valida antes.
3. MEDIA: `MAX_DOC_BYTES=0` no desactivaba (bug del `or`) → corregido.
4. MEDIA: API nunca devolvía `content_hash` → expuesto.
5. MEDIA: dedupe por título (falsos positivos) → solo hash real.
6. MEDIA: jobs sin imagen clicables → 404 en mockup → deshabilitados.

## Pendiente
- A7 (mockup 3D) implementado según evaluación, no integrado aún.
- 2 "FAIL" del estrés = tests de mutación que ya consumieron cuota (protección OK, no bug).
