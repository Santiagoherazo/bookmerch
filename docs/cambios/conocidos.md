---
title: Bugs y mejoras conocidas
description: Deuda técnica confirmada y correcciones aplicadas en la sesión 2026-09-19
---

# Bugs y mejoras conocidas

Estado de la auditoría técnico-funcional de la sesión 2026-09-19. Los bugs
B1–B9 se confirmaron leyendo el código; el resto son notas operativas.

## Confirmados en el código

| ID | Descripción | Estado |
|---|---|---|
| **B1** | **Sin autenticación real.** Los comentarios "FIX-AUDITORÍA: ahora exige admin" en `jobs.py`, `gpu_monitor.py`, `knowledge.py` y `logs.py` son engañosos: no existe dependency `admin` ni Authorization. La migración `0008_remove_users` eliminó la tabla de usuarios; el diseño es "acceso libre, sin cuentas". Todo el sistema puede mutar sin credenciales. | Corregido 2026-09-22 |
| **B2** | `gemini_teacher_stats` **duplicada** en `skills.py` (un router `_gemini_router` muerto nunca montado, L522, + la rota real en `router`). | Corregido 2026-09-19 |
| **B3** | **Dos routers en `/api/designs`** (`designs_router` y `mockup_router`). Funcionaba por especificidad de FastAPI, pero era fuente de colisiones silenciosas. | Corregido 2026-09-19 |
| **B4** | **Endpoints inexistentes** frente al antiguo frontend: `/api/gallery`, `GET /api/designs/catalog` (listado), `/api/skills/genre/jobs` → 404. Ya corregido en `frontend_vue` (apunta a rutas reales). | Corregido 2026-09-19 |
| **B5** | `minio_public_url` declarada pero **sin política pública**: `ensure_bucket()` crea el bucket sin policy pública → las URLs públicas no sirven objetos sin firmar. | Cerrado 2026-09-22 (campo muerto eliminado) |
| **B6** | **Filtros `halftone` y `noise_gradient` sin cablear** en `LayerCompositor`/`ProductionFilters`. Solo `chiaroscuro` y `distressed` se activaban en flujos reales: el gap estaba en `LayerCompositor` — `_compose_centered_icon` aplicaba halftone/noise pero los otros 5 modos (`TEXT_OVER_ART`, `ART_BLEEDS_TEXT`, `FULL_BLEED`, `SPLIT_DIPTYCH`, `EDITORIAL_STAMP`) y el `print_asset` exportado solo aplicaban chiaroscuro. Unificado en `_apply_production_filters_to_hero()` (helper único aplica chiaroscuro→halftone→noise en todos los modos y en el print asset; deduplica la lista `filters_applied`). La API ya la usaba sin efecto en esos modos. | Corregido 2026-09-22 |
| **B7** | `GET /api/health/worker` depende de `pgrep` + heartbeat en Redis; si el worker muere sin limpiar la clave puede reportar "activo" hasta el vencimiento del TTL. | Aceptable |
| **B8** | Lock de generación `bookmerch:generation:active_design_id` es **global** (sin `user_id`): dos usuarios distintos compiten por la misma sesión y el segundo recibe 409. Consecuencia de B1. | Aceptado |
| **B9** | Cronología de migraciones: 0007 creó usuarios y 0008 los eliminó. Código heredado puede referir `user_id`; no se observó dependencia real. | Documentado |

## Corregido en la sesión 2026-09-19

- **B2 — `_gemini_router` muerto eliminado** de `skills.py`: la copia
  duplicada de `gemini_teacher_stats` (en un router nunca montado) se
  eliminó; queda una sola ruta `/api/skills/gemini/teacher/stats`.
- **B3 — un solo router en `/api/designs`**: `GET /{design_id}/mockup` se
  movió al router de `designs.py`; `api/routers/mockup.py` quedó como
  librería de helpers (`get_mockup`, `compose_madways_mockup`, `TextConfig`).
  `mockup_router` ya no se monta en `main.py` ni se exporta desde
  `api/routers/__init__.py`.
- **nginx de `frontend_vue`: bloques de proxy con `^~`** — la regla regex de
  caché de assets (`location ~* \.(png|svg|...)$`) interceptaba las rutas
  proxyadas con extensión (`/api/designs/file/<id>/palette.svg`, `/outputs/*.png`)
  y las servía desde el HTML estático → **404**. Detectado en el flujo completo
  E2E; heredado del `nginx.conf` de Flutter. Ahora `/api/` y `/outputs/` usan
  `^~` y ganan sobre el regex.
- **Frontend Vue cableado a la API real** (B4): rutas inexistentes eliminadas,
  store Pinia completa (métodos que pedían las vistas) y normalización de
  respuestas, clases CSS faltantes agregadas, vistas adaptadas a los datos
  reales. `npm run build` verificado (38 módulos) y shapes contrastados contra
  `:9000` en vivo.
- **`_save_index` read-modify-write** en `infrastructure/skills`: con
  `--workers 2` cada worker sobreescribía los estilos del otro; ahora mergea
  desde disco antes de escribir.
- **Swatches del worker** (`generation_swatches`): `pantone_name`/`visual_weight`
  → `pantone_code`/`weight_pct` (nombres reales de `ColorSwatch`).
- **Dedup de ideas** en `infrastructure/ollama` y `orchestrator` (lote 1/2).

## Deuda pendiente y decisiones abiertas

- **Commiteo de fixes**: el fix de `skills/__init__.py`, swatches, dedup, todo
  `frontend_vue`, la limpieza B2/B3 y la nueva documentación VitePress siguen
  **sin commitear** (rama `main`, commit `21ea1b6`).
- **B5**: decidir si `ensure_bucket()` debe aplicar política pública (hoy solo
  acceso autenticado del backend, que es lo que se usa). → CERRADO 2026-09-22:
  las imágenes se sirven vía backend con autorización; el campo muerto
  `minio_public_url` se eliminó de `config.py`. No aplicar policy pública.
- **Auth**: si en el futuro se necesita multiusuario, re-habilitar la tabla de
  usuarios y cablear una dependency real. 2026-09-22: dependency `admin_required`
  real en `api/dependencies/__init__.py` (DI puro, sin cuentas). `ADMIN_KEY`
  vacía ⇒ clave compartida (X-Api-Key); configurada ⇒ modo estricto X-Admin-Key.
- **F5 hallazgo 2 (BUG `/activate`)**: **CORREGIDO 2026-09-22**. El modelo
  activo ahora se persiste en Redis (`llm:model`); `RedisLlmConfigPort.get_config()`
  aplica el override a `model` y `proposer_model`. `/activate` usa el port y está
  protegido con `admin_required`; se añadió `/deactivate`. Detalle en
  `sesiones/f5-arranque.md` §C.
- **F5 veredicto A/B (2026-09-22)**: **no activar** `madways-llama3`. Δ global
  −0.07 vs base (0.875 vs 0.806), negativo en los 3 libros, 100% con ángulo ambos.
  La destilación bake-in (17 ejemplos) no supera al few-shot completo con el motor
  F1. Default intacto (proposer `qwen2.5:7b`). Re-evaluar solo con ≥40 winners o
  LoRA real.
- **Test stale del teacher (2026-09-22)**: `test_f4_teacher_angular.py` mockeaba
  `_gemini_chat_text` pero desde la refactor v58.5 `evaluate_and_teach_ideas`
  scorea con `_gemini_chat` → los 2 tests de fallback local fallaban silencioso
  (falsos negativos en área flag-off). `_run_teach` ahora mockea `_gemini_chat`.
  Suite completa: **193 passed, 0 failed**.

## Referencias

- [API](/arquitectura/api) · [Arquitectura](/arquitectura/vision)
- [Historial de versiones](/cambios/historial) · [Inventario](/estructura/inventario)
- [Pruebas de regresión 2026-09-19 (B2/B3)](/pruebas/2026-09-19-regresion-completa)
- Auditoría v62: [descargar PDF](/auditoria_tecnica.pdf)