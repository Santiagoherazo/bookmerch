---
title: Cerebro de ideas
description: "Diseño del \"cerebro\" de generación de ideas: cerebro creativo (libros, semillas, teachers) + cerebro técnico (documentación de producción). Qué decide cada uno y dónde vive."
---

# Cerebro de ideas — BookMerch

> El sistema de ideas tiene **dos cerebros** que opinan en momentos distintos
> del pipeline:
>
> - **Cerebro creativo** — decide **QUÉ contar** (análisis del libro, GéneroRouter,
>   NarrativeMatrix, teachers). Documentado en profundidad en
>   `[arquitectura/creatividad](/arquitectura/creatividad)`.
> - **Cerebro técnico (v48)** — decide **QUÉ SE PUEDE PRODUCIR BIEN**.
>   Ingiere documentación real de estampado/color/prenda/tipografía y la inyecta
>   como directiva en la generación de ideas y en el refine del prompt.
>
> Este documento describe el diseño del brain completo y las piezas concretas
> del cerebro técnico (cómo se sube conocimiento y cómo llega al proceso).

## 1. Qué resuelve el cerebro técnico

Antes de v48 el sistema sabía **qué** dibujar pero no **si su idea era viable**:
una idea de camiseta podía pedir un registro de impresión imposible, tinta al
100% de cobertura sobre tela negra sin base, o tipografía en 4 pt ilegible. Eso
se traducía en renders perfectos e **impresión inviable**.

El cerebro técnico convierte documentación real (manuales de DTG/DTF,
serigrafía, Pantone, construcción de prendas, cursos de diseño textil) en
**reglas accionables** que se inyectan a Ollama como restricciones de producción.

## 2. Flujo general

```
Usuario sube PDF/TXT/MD de documentación técnica (moda / estampado / color / tipografía)
        │
        ▼
POST /api/technical-docs/upload ── extract_doc_text (pypdf) ──► texto
        │
        ▼
analyze_technical_doc (Ollama /api/chat, temp 0.2) ──► knowledge estructurado
        │                                                  (categorías + reglas)
        ▼
TechnicalDocsDB ──► uploads/technical_docs/index.json + fuentes en
                    uploads/technical_docs/<doc_id>/<archivo>   (backup en knowledge_sync)

───────────────────────── en runtime del pipeline ─────────────────────────

generate_ideas  ──► get_technical_section_for_analysis(analysis) ──► _technical_guide
    (handle_analyze / handle_more_ideas)

refine_prompt   ──► get_technical_section_for_idea(idea, garment) ──► technical_section_block
    (handle_generate)
```

Ambas inyecciones son **scoring determinista de tokens** contra
`technical_docs/index.json` (sin llamar al LLM en el worker: no bloquea y no
cuesta VRAM). El LLM solo se usa una vez, **al subir** el documento, para
estructurar el conocimiento.

## 3. Arquitectura de archivos

| Archivo | Rol |
|---|---|
| `backend/infrastructure/technical_brain/__init__.py` | Módulo completo del cerebro técnico |
| `backend/api/routers/technical_docs.py` | API para subir/consultar/borrar documentos |
| `backend/infrastructure/ollama/__init__.py` | `generate_ideas` + `refine_prompt` — espejo backend |
| `orchestrator/infrastructure/ollama/__init__.py` | Espejo del orquestador (mismos cambios) |
| `backend/infrastructure/orchestrator_client/__init__.py` | Passthrough de `technical_section` por RPC |
| `backend/worker/gpu_worker.py` | Punto de inyección: `handle_analyze`, `handle_more_ideas`, `handle_generate` |
| `backend/knowledge_sync.py` | Backup/restore del conocimiento técnico |

> ⚠️ **Regla de espejos:** `backend/infrastructure/ollama/__init__.py` y
> `orchestrator/infrastructure/ollama/__init__.py` son espejos. El worker real
> habla con el orquestador vía `OrchestratorLlmAdapter` (RPC pickle/base64 a
> `orchestrator:8500`), así que **toda firma nueva debe agregarse en ambos
> archivos y en el adapter**, o el RPC revienta con `TypeError: unexpected
> keyword argument`.

## 4. Persistencia — `TechnicalDocsDB`

Mirror del patrón `StyleLearnerDB` (sobrevive a los 2 uvicorn workers con
read-modify-write):

```
DATA_DIR/technical_docs/
├── index.json                      # registros: id, title, category, status, summary, knowledge, content_hash
└── <doc_id>/
    └── <source_filename>           # original PDF/TXT/MD
```

- **Categorías controladas** (`TECH_DOC_CATEGORIES`): `printing`, `garment`,
  `color`, `typography`, `pattern`, `production`, `general`.
- **Reglas** (`RULE_CATEGORIES`): `ink_coverage`, `min_text_size`,
  `fabric_color`, `print_method`, `registration`, `substrate`, `composition`,
  `durability`, `cost`, `general`.
- **Dedup de subidas**: `content_hash` (sha256 del archivo) — si el mismo
  documento ya fue analizado, se reutiliza el registro sin volver a pagar el
  LLM.

## 5. Extracción de conocimiento — `analyze_technical_doc`

- **Soporte**: `.pdf` (pypdf), `.txt`, `.md`, `.markdown`. Máx. **50 MB**;
  texto limitado a **48.000 chars** (`_sample_text` conserva inicio + final).
- **Llamada**: Ollama `/api/chat` con `temperature=0.2`, `num_ctx=8192`,
  `num_predict=2048`, timeout 180s. Host/modelo por env: `OLLAMA_LOCAL_URL`
  (default `http://ollama:11434`) y `OLLAMA_MODEL` (default `llama3.1:8b`).
- **Salida JSON** (normalizada): `summary`, `categoria`, `main_topics`,
  `print_methods`, `rules[]` (con `category`, `rule`, `rationale`, `applies_to`),
  `production_notes`, `palette_rules`, `typography_rules`, `prohibitions`.
- Si el LLM no devuelve JSON válido → doc queda `status='failed'`. Si el PDF
  está escaneado y no tiene texto → `status='extraction_error'` + HTTP 400.

## 6. Matching determinista (sin LLM en runtime)

`match_docs_to_analysis` (pre-ideas) y `match_docs_to_idea` (pre-refine) calculan
el **solape de tokens** entre el contexto (análisis del libro o idea+prenda) y
el "fingerprint" de cada documento (`_doc_fingerprint`: summary + categoría +
topics + métodos + reglas + keywords de categoría).

- Score = `len(overlap) + bonus 3.0 si cat_tokens en contexto`.
- Se filtran los que no alcanzan `score >= 1.0` y se toman `top_n` (3 para idea,
  4 para análisis).
- La prenda pesa doble en `match_docs_to_idea` (un doc de DTG matcheará más para
  `tshirt` que para `totebag`).

## 7. Inyección en el prompt del LLM

### 7.1 En `generate_ideas` (ambos espejos)

Firma nueva: `... narrative_seeds_section=None, technical_section: str | None = None`.

Bloque `_technical_guide` construido con `build_technical_section(...)` y
concatenado en el f-string después de `{research_section}`:

```
…{_v57_section}{brief_section}{research_section}{_technical_guide}
```

Equivale, en el prompt, a "directiva de viabilidad que las IDEAS deben cumplir".

### 7.2 En `refine_prompt` (ambos espejos)

Firma nueva: `... tono_dominante="", technical_section: str | None = None`.
Bloque `technical_section_block` concatenado después de `{blueprint_section}`
(sección puramente técnica, al final del contexto:

```
f"{learned_section}{blueprint_section}{technical_section_block}"
```

Obliga a que el **prompt de Flux** describa un artwork que respeta cobertura de
tinta, registros posibles, contraste sobre el color de tela y tamaño mínimo de
texto; y a **reformular** la idea si contradice una regla.

### 7.3 Render del bloque (`build_technical_section`)

```
━━━ DIRECTIVA TÉCNICA — VIABILIDAD DE PRODUCCIÓN (cerebro técnico) ━━━
Prenda/enmarcación objetivo: <garment>.
▪ Fuente: <título doc> (categoría: <cat>)
  → Temas coincidentes: <topics>
  - [ink_coverage] <regla> — (<rationale>) [aplica a: dtg]
PROHIBICIONES TÉCNICAS: …
NOTAS DE PRODUCCIÓN: …
REGLAS DE COLOR/TINTA: …
REGLAS TIPOGRÁFICAS: …
```

Reglas duplicadas se deduplican por hash del texto (`rule[:80]`); las listas se
acotan a 8 ítems por bloque.

## 8. API

Prefijo `/api/technical-docs` (router `technical_docs.py`, registrado en
`backend/main.py`):

| Método | Ruta | Función |
|---|---|---|
| `POST` | `/upload` | sube doc (multipart: `file`, `title`) → extrae → analiza → persiste |
| `GET` | `/` | listado (sin `knowledge`) |
| `GET` | `/{doc_id}` | detalle con `knowledge` |
| `GET` | `/{doc_id}/source` | descarga el archivo fuente |
| `DELETE` | `/{doc_id}` | elimina registro + fuentes |
| `POST` | `/match` | transparencia: qué docs matchearían para una idea/analysis |

## 9. Conexión con el resto del sistema

- **Backup/restore** (`knowledge_sync.py` v2.2): `technical_docs/index.json` +
  fuentes viajan dentro del ZIP `bm_knowledge_*.zip` bajo
  `technical_docs/` (index y `sources/<doc_id>/`); restauración merge por `id`.
- **Frontend**: `frontend_vue/src/services/api.js` (endpoints `technicalDocs`) +
  sección de subida en `views/SkillsView.vue` ("Cerebro técnico").
- **Fallos tolerados**: `get_technical_section_*` nunca lanza: cualquier
  excepción devuelve `""` (sin directiva) y el pipeline corre igual que antes.
  El worker además envuelve la llamada en try/except y loguera "no crítico".

## 10. Mapas de knobs

| Quiero... | Dónde |
|---|---|
| Más/menos docs matcheados | `top_n` en `get_technical_section_for_idea/analysis` |
| Cambiar el modelo que analiza docs | env `OLLAMA_LOCAL_URL` / `OLLAMA_MODEL` |
| Agregar una categoría | `TECH_DOC_CATEGORIES` + `_CATEGORY_KEYWORDS` en `technical_brain` |
| Ajustar el umbral de match | `_score_context` / filtro `score >= 1.0` |
| Cambiar el texto de la directiva | `build_technical_section` y los bloques `_technical_guide` / `technical_section_block` |
| Backup más/menos frecuente | `BM_BACKUP_KEEP`, `BM_BACKUP_DIR` (ver `guia/despliegue`) |

## 11. Diagnóstico

- **La directiva no aparece en los logs**: revisar que hay documentos con
  `status='analyzed'` (`GET /api/technical-docs/`) y que matchean
  (`POST /api/technical-docs/match`). Los logs del worker muestran
  `Cerebro técnico: directiva de producción para IDEAS/REFINE (N chars)`.
- **Subida devuelve 400**: PDF escaneado sin texto (`extraction_error`) o
  extensión no soportada.
- **Análisis falla**: `analyze_technical_doc` devuelve `None` → doc queda
  `status='failed'`. Verificar que Ollama responde `/api/chat` (modelo 8b o mayor).