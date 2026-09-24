# gate-f2-qa.md — QA · FASE 2 ola 2 (proposer v2: ángulo obligatorio + métrica estadisticas)

**Rol:** QA · **Fecha:** 2026-09-20 · **Estado:** v1 · **Sin commits.**
**Contra:** `http://localhost:3000` (gateway) con `X-Api-Key` del `.env`; libros: `4f9a0969…` (libro_prueba), `70ecf7e6…` (harrypotter), `9644b225…` (Tempestades).
**Evidencia:** `/tmp/opencode/ej5qa/ui/f2_qa/` (`b1_galeria.png`, `b2_feedback_click.png`, `b3_reload.png`, `b4_movil.png`, `d1_tempestades.png`, `C_*.png`, `ui_run.log`, `f2qa_results.json`).
**Sin commits.**

---

## A) Contrato/API — `GET /api/v2/ideas/criterio` (3 libros)

| Check | Resultado | Evidencia |
|---|---|---|
| `estadisticas` presente en los 3 | **PASS** | `{total:4, sin_angulo:4, pct_sin_angulo:100.0, angulos_por_idea:{0..3}}` |
| pct coherente (0–100 y = control `100·sin/total`) | **PASS** | control=100.0 == pct=100.0 (los 3); 4 keys en `angulos_por_idea` |
| `parroting_bloqueado` sigue presente | **PASS** | True solo donde `parroting ≥0.55` (libro_prueba: Cámara del Fuego 0.977, Llave que Brota 0.959; harrypotter/Tempestades: False máximo 0.154) |
| **`angulo_detail` presente por idea** | **FAIL → D-F2-1** | **AUSENTE**: el serializer `v2.py:82-96` emite `angulo, idea_score, creatividad, cumplimiento, reglas, parroting, parroting_bloqueado`; **no** `angulo_detail` |
| GET sin key (público) | **PASS** | 200 |
| POST sin key / key inválida → 403 | **PASS** | (campaña previa) |

**A: contrato shape = 5/6 (1 defecto de contrato, D-F2-1).** `estadisticas` y `parroting_bloqueado` OK, pct herméticamente coherente.

**Valores observados (todas las ideas):**
- libro_prueba: `angulo=""` (ideas de era previa), scores 0.150–0.175
- harrypotter: `angulo="SIN_ANGULO"` ×4, scores 0.219–0.262
- Tempestades (re-analizada, v2): `angulo="SIN_ANGULO"` ×4, scores 0.262–0.306
- **pct_sin_angulo = 100.0 en los 3 libros → métrica honesta (ver D-F2-2).**

---

## B) UI Chromium — galería (libro_prueba + flow de feedback en harrypotter 0/0)

| Check | Resultado | Evidencia |
|---|---|---|
| 4 tiles con sticker (score % con zinc <0.35) | **PASS** | 15%/18%/15%/15% — `bg-zinc-700/80` (NO rojo: `scoreClass` zinc<0.35, ámbar≥0.35, esmeralda≥0.55) |
| **0 stickers rojos** (rojo reservado a bloqueos) | **PASS** | — |
| Badge "repetida" SOLO ideas True | **PASS** | `truetruefalsefalse` = solo idx0 Cámara del Fuego + idx1 Llave que Brota (coincide con API) |
| Header contador = GET counts (server-truth) | **PASS** | server like=3 dis=1 == UI `👍 3 · 👎 1` |
| Header oculto cuando total=0 | **PASS** (x-diseño) | `v-if="headerCounts.total"` → harrypotter 0 votos: chip ausente; aparece tras el primer voto |
| 👍 clic → **+1** y header actualizado | **PASS** | harrypotter `0/0 → 👍 1 · 👎 0` (POST 201, verificado vía counts GET) |
| 👍 **persiste al recargar** | **PASS** | reload → header `👍 1 · 👎 0` == servidor (like=1) |
| 0 pageerrors todo el flujo | **PASS** | — |
| Móvil 390px: **tile ancho >250px** (nada de 102px) | **PASS** | **tile=286px** (gridX=80 — shell colapsa `aside` <768px) |
| Móvil 390px sin overflow | **PASS** | dx=0 |

**B total: 11/11 PASS.** D-F1.5 aplicado: zinc ≠ rojo, chip server-truth, shell responsive real (286px medidos vs 102px en F1).

---

## C) Regresión EJ-7 + rutas nuevas

`/` (756ch) · `/gallery/70ecf7e6…` (1293ch) · `/skills` (8316ch) · `/history` (6705ch) — todas cargan, 0 pageerrors, **0×4xx/5xx en monitoreo de red** (no hubo peticiones sin key a propósito). **PASS (9/9).**

---

## D) Métrica hermética — proposer v2 ¿produce ángulos REALES?

**Conclusión de calidad (1 línea):** **NO — 0/12 ideas con ángulo canónico real; `pct_sin_angulo=100%` en los 3 libros al día de hoy; el proposer v2 re-analizado (Tempestades) dejó TODAS sus ideas en fallback `SIN_ANGULO`, y el pill violeta lo muestra literalmente al usuario.**

Detalle:
- Tempestades (re-analizada v2, `done`): 4/4 `angulo="SIN_ANGULO"` (fallback explícito NO canónico), pill violeta 4/4 con el texto **"SIN_ANGULO"**. No hay un ángulo real visible en UI.
- harrypotter: 4/4 `SIN_ANGULO`. libro_prueba: 4/4 `""` (era previa; también contado como sin-ángulo).
- Parroting en la re-analizada: **0 ideas bloqueadas** (`parroting` máx 0.154 < 0.55) — el best-of-K/de-diversificación no está dejando parrots en el caso reciente.
- La métrica es **honesta y coherente** (cuenta `""` y `SIN_ANGULO`); el problema es el motor: el "ángulo obligatorio + best-of-K" **cae al fallback en el 100% de los casos** (ningún candidato canónico sobrevive). Sugerencia: revisar `canonical_angulo`/normalización vs la salida LLM real y el log de `refine_slot` (máx retries 8) — o re-disparar una re-análisis con el pipeline nuevo y mirar el worker.

---

## Defectos nuevos

### D-F2-1 — (contrato) `angulo_detail` no se expone en criterio
`GET /api/v2/ideas/criterio` NO incluye `angulo_detail` aunque el contrato de la ola lo pide y `proposer_v2.parse_candidate` lo produce en la entidad. Falta agregarlo al serializer (`backend/api/routers/v2.py` — bloque de `items.append`).

### D-F2-2 — (calidad proposer, P0) proposer v2 = 100% fallback SIN_ANGULO hoy
0/12 ideas con giro canónico en toda la BD; la métrica (qué honesta) lo deja a la vista: `pct_sin_angulo=100` en los 3 libros. El objetivo de la F2 (ángulo obligatorio) no se está cumpliendo en el pipeline real. Es la causa raíz de que **ningún sticker salga de la banda roja/zinc** (score máx 0.306).

### D-F2-3 — (UX, menor) el pill violeta muestra "SIN_ANGULO" (código interno)
`anguloOf()` toma `criteria[i].angulo` → los re-análisis con fallback exponen el literal interno **SIN_ANGULO** como si fuera un ángulo del producto (4/4 en Tempestades, 4/4 en harrypotter). Debería ocultarse el pill cuando `angulo=="SIN_ANGULO"` (o usar etiqueta neutra "en revisión"). Con D-F2-2 arreglado desaparece, pero hoy ensucia la UI.

### D-F2-4 — (info, x-diseño) chip 0/0 oculto por `v-if="headerCounts.total"`
El contador de feedback no se muestra hasta el primer voto. Correcto según `v-if`; documentado como comportamiento deliberado (no defecto).

### O-F2-5 — (cosmético) D-F1-1 corregido: 422 de `action` ahora en español ("action debe ser 'like' o 'dislike'"), pero Pydantic le antepone el prefijo inglés "Value error,". Riesgo bajo.

---

## Resumen
- **A: 5/6 (1 defecto de contrato D-F2-1) · B: 11/11 · C: 9/9 · D: métrica coherente, motor en fallback total.**
- D-F1-1 (idioma 422) verificado **corregido**; D-F1.5 aplicado (zinc, server-truth, shell responsive 286px).
- Sin 500/4xx no esperados, 0 pageerrors, feedback idempotente y persistente.
- **Golpe real del QA: el proposer v2 no está generando ángulos — métrica en 100%, innovación del producto bloqueada en fallback (D-F2-2).**
---

## F2.1 — Re-medición (qwen2.5:7b + fixes) · 2026-09-21 · CIERRA D-F2-2

**Cambios aplicados (espejos backend/orchestrator, byte-idénticos en ollama + proposer_v2):**
- Pedagogía de códigos: la consigna de ángulo ahora lista los 8 códigos literales y exige "NO traduzcas, NO parafrasees".
- Normalización DIFUSA en `canonical_angulo` (acentos+plurales, matcheo por token) para cuando qwen expresa el giro en lenguaje natural.
- `max_tokens` best-of-K 640→1600; Lote1 → `max(4200,n*650)`; Lote2 → `max(2800,n*600)` (se acabó la truncación de JSON).
- Limpieza de `error` stale: `update_status_async` y `update_analysis_async` (postgres) ahora ponen `error=NULL` en toda transición/suceso.

**Re-medición Tempestades (brief n_ideas:8, mismo book):**

| Check | Antes (B9FA9F95) | Después (E54682CA) |
|---|---|---|
| Lote 1 | 6 ideas, truncado | **8/8 en una sola llamada** |
| Slots | 8/8 → `SIN_ANGULO` | 8/8 ángulos canónicos |
| `pct_sin_angulo` | **100.0** | **0.0** |
| `error` en status | stale (DesignIdea unpickle) | **`None`** |
| Estado | done 65→100 | `done 100`, err None |

`estadisticas` ahora: `{total:4, sin_angulo:0, pct_sin_angulo:0.0, angulos_por_idea:{0:METAFORA_MATERIAL, 1:OBJETO_COTIDIANO→EMBLEMA, 2:OBJETO_COTIDIANO→EMBLEMA, 3:MICRO_EXTRAÑO}}` — TODAS las ideas supervivientes (tras prune a 4) con giro canónico real.

**Verificación:** `python -m pytest tests/test_proposer_v2.py` → **22 passed** (incluye 2 tests nuevos de normalización difusa + actualización del contrato anti-basura). Objetivo de la F2 (<35%) → **MET (0.0%).**

**Pendiente F2 (menor):** job D-G0-2 (stale error) resuelto de raíz; revisar en equipos si Tempestades ahora muestra pill violeta con etiquetas reales; baremo de puntajes (0.306 max) sigue pendiente de re-estimar con ángulos reales (gap F3).
