---
title: Historial de versiones
description: Notas originales de iteraciones v36 → v62 y resumen consolidado
---

# Historial de versiones

El resumen consolidado de cambios v36 → v62 (formato Keep a Changelog) vive
en el [`CHANGELOG.md` de la raíz del repo](https://github.com/Santiagoherazo/bookmerch/blob/main/CHANGELOG.md),
junto con el `README.md` como entrada canónica del proyecto.

Acá se conservan las **notas originales** de cada iteración, que aportan el
contexto que no cabe en el changelog consolidado:

| Documento | Contenido |
|---|---|
| [Mejoras v36](historial/mejoras-v36) | Migración a PostgreSQL, caché SHA-256, rate-limit Redis, SSE, WebContainer/WorkerContainer |
| [Mejoras v57](historial/mejoras-v57) | PrintZone (7 zonas anatómicas) y NarrativeDiptych (6 patrones frente/reverso) |
| [Fixes v54](historial/fixes-v54) | FIX-SESSION: lock de generación, 409 `GENERATION_IN_PROGRESS`, TTL 25 min |
| [Fixes v58](historial/fixes-v58) | PDF Analyzer (`MAX_CHARS` 60k, fallback OCR) y Gemini Teacher |
| [Optimizaciones RTX 4050](historial/optimizaciones-rtx4050) | Modelos `llama3.2:3b`, `num_ctx`, límites de RAM, flags de ComfyUI para 6 GB VRAM |

> La auditoría técnica v62 está disponible en PDF:
> [descargar auditoria_tecnica.pdf](/auditoria_tecnica.pdf).

## Resumen por versión (línea gruesa)

| Versión | Foco |
|---|---|
| v10 | Fundación: PNG fondo blanco, skills system, estilos, CPU/GPU auto-detect, Flutter |
| v20–v23 | Galería, watermark, cola de generación, barra de progreso |
| v22 | ComfyUI-GGUF con fallback de instalación |
| v24 | MinIO para style references |
| v26 | Eliminado alias `QWEN` de `GpuOwner` (Python 3.11+) |
| v28–v31 | Sistema de cola/jobs GPU |
| v32–v35 | Iteraciones de cola, worker y monitor |
| v36 | PostgreSQL 16, caché, rate-limit, SSE, containers separados, job recovery |
| v37 | Loop asyncio dedicado para el worker; brechas repo/port |
| v38 | Higiene: `APP_VERSION`, health endpoints, deadlines sincronizados |
| v40 | LayerCompositor/ColorProfile/NarrativeCopy en el worker |
| v43–v45 | Fix prompt ComfyUI/KSampler; art-director vía sistema |
| v48 | Compositor MADWAYS, tech packs, `APP_VERSION=48.0.0` |
| v54 | FIX-SESSION, FIX-GALLERY, crashfix `_wait_ready` |
| v57 | PrintZone, NarrativeDiptych, GarmentColorContext, tipografía |
| v58 | Auto-mejora: force_regenerate, variaciones, Gemini/Teacher, SelfTeacher |
| v59 | Lectura profunda multi-chunk, `tono_dominante` objetivo |
| v60 | Estabilidad de memoria (ComfyUI 8G) |
| v62 | Auditoría de producción: MinIO quay.io, puertos localhost, HF_TOKEN |
| 2026-09-19 | Frontend Vue cableado a API real, fixes de workers, docs VitePress |