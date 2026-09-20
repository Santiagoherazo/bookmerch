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
| **B1** | **Sin autenticación real.** Los comentarios "FIX-AUDITORÍA: ahora exige admin" en `jobs.py`, `gpu_monitor.py`, `knowledge.py` y `logs.py` son engañosos: no existe dependency `admin` ni Authorization. La migración `0008_remove_users` eliminó la tabla de usuarios; el diseño es "acceso libre, sin cuentas". Todo el sistema puede mutar sin credenciales. | Aceptado (diseño) |
| **B2** | `gemini_teacher_stats` **duplicada** en `skills.py` (un router `_gemini_router` muerto nunca montado, L522, + la rota real en `router`). | Corregido 2026-09-19 |
| **B3** | **Dos routers en `/api/designs`** (`designs_router` y `mockup_router`). Funcionaba por especificidad de FastAPI, pero era fuente de colisiones silenciosas. | Corregido 2026-09-19 |
| **B4** | **Endpoints inexistentes** frente al antiguo frontend: `/api/gallery`, `GET /api/designs/catalog` (listado), `/api/skills/genre/jobs` → 404. Ya corregido en `frontend_vue` (apunta a rutas reales). | Corregido 2026-09-19 |
| **B5** | `minio_public_url` declarada pero **sin política pública**: `ensure_bucket()` crea el bucket sin policy pública → las URLs públicas no sirven objetos sin firmar. | Conocido |
| **B6** | **Filtros `halftone` y `noise_gradient` sin cablear** en `LayerCompositor`/`ProductionFilters`. Solo `chiaroscuro` y `distressed` se activan en flujos reales. La API invita a usarlos sin efecto. | Documentado |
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
  acceso autenticado del backend, que es lo que se usa).
- **Auth**: si en el futuro se necesita multiusuario, re-habilitar la tabla de
  usuarios y cablear una dependency real (hoy es deliberadamente sin cuentas).

## Referencias

- [API](/arquitectura/api) · [Arquitectura](/arquitectura/vision)
- [Historial de versiones](/cambios/historial) · [Inventario](/estructura/inventario)
- [Pruebas de regresión 2026-09-19 (B2/B3)](/pruebas/2026-09-19-regresion-completa)
- Auditoría v62: [descargar PDF](/auditoria_tecnica.pdf)