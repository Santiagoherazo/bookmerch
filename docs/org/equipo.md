---
title: Equipo de desarrollo
description: Organigrama, responsabilidades y flujos de handoff del equipo de agentes de BookMerch — MAD WAYS Studio
---

# Equipo de desarrollo — BookMerch

> El proyecto se desarrolla como una **pequeña empresa de estudio** con roles
> especializados: cada rol es un agente de opencode definido en
> `.opencode/agent/<rol>.md`, con su dominio, sus permisos y sus reglas de
> trabajo. El agente principal (build) hace de **lead**: descompone el trabajo,
> delega en los roles, integra resultados y garantiza los handoffs.

## 1. Organigrama

```
                         ┌──────────────────────────┐
                         │  build (agente principal  │
                         │  = PM / Tech Lead)        │
                         └────────────┬─────────────┘
      ┌──────────┬───────────┬────────┼───────────┬────────────┬──────────┐
      ▼          ▼           ▼        ▼           ▼            ▼          ▼
 UI Designer  UX Designer  Frontend  Data Analyst  Backend     QA       Security
             ┌───────────┬──────────┼───────────┬───────────┐
             ▼           ▼          ▼           ▼           ▼
        (diseño)    (estética)  (controllers)   (lógica)   (gate de calidad)
```

Ruta de un cambio típico: `UX/UI proponen → Frontdev/Backdev implementan →
Data refina el modelo → QA verifica ejecutando → Security audita → merge`.

## 2. Roles y responsabilidades

| Rol (agente) | Dominio | Entregable principal |
|---|---|---|
| `ui-designer` | Sistema visual de `frontend_vue/` (tokens, estados, dark theme, consistencia) | Plantillas y estilos verificados con build |
| `ux-designer` | Flujos de usuario, IA, accesibilidad, copy, estados vacío/error/éxito | Specs de flujo en `docs/frontend/` |
| `frontend-dev` | Vue 3 + Tailwind + Pinia + Vite; contrato con la API (`services/api.js`) | Vistas integradas a endpoints reales, build OK |
| `data-analyst` | Calidad del modelo: prompts (2 espejos), Gemini/Self Teacher, fine-tuning, umbrales, evaluación | Experimentos con antes/después y métricas |
| `backend-dev` | Lógica de negocio: FastAPI, worker, orchestrator, espejos Ollama, knowledge_sync | Endpoints/jobs verificados con pytest |
| `qa` | Verificación ejecutada: pytest, build, contratos, sync de espejos, regresión | Reportes con reproducción + tests de regresión |
| `security` | OWASP, secretos, subidas, zip-slip/path traversal, RPC pickle, CORS, SSRF, deps, Docker | Hallazgos con severidad + propuestas |

Todos están en `mode: all`: se pueden invocar directo (`@backend-dev`) o como
subagente de una tarea delegada. No tienen modelo fijo: heredan el modelo activo.

## 3. Dinámica diaria

- **El lead descompone**: una consigna amplia ("mejorar la calidad de ideas")
  se parte en tareas por dominio y se delegan en paralelo.
- **Trabajo concurrente**: los roles pueden ejecutar a la vez; los handoffs se
  resuelven por archivos y mensajes, no por colas.
- **Evidencia obligatoria**: QA y security **no aprueban nada sin ejecutar**.
  Si un entorno falta (pytest/deps docker), se reporta literalmente
  `NO EJECUTADO — requiere entorno Docker`, nunca se da por bueno.
- **Los espejos de Ollama van juntos**: cualquier cambio de prompt/firma en
  `backend/infrastructure/ollama` se replica en `orchestrator/...` (+ el RPC
  adapter), o el worker truena con `TypeError`.

## 4. Canales de handoff

| De | A | Cuándo | Qué se entrega |
|---|---|---|---|
| `ux-designer` | `ui-designer`, `frontend-dev` | Flujo nuevo o fricción detectada | Spec de flujo + estados + copy exacto |
| `ui-designer` | `frontend-dev` | Sistema visual o pantalla nueva | Tokens/plantillas + reglas de uso |
| `frontend-dev` | `backend-dev` | Falta un endpoint o el shape no coincide | Contrato esperado (`services/api.js`) + repro |
| `backend-dev` | `frontend-dev` | API nueva o cambiada | Documentación del endpoint y fields |
| `data-analyst` | `backend-dev` | Necesita métricas/knobs nuevos | Qué medir y dónde exponerlo |
| `data-analyst` | `backend-dev`, `qa` | Cambió prompt/umbral/dedup | Qué cambió, por qué, antes/después |
| `qa` | `backend-dev`/`frontend-dev` | Bug encontrado | Severidad + pasos de repro + test de regresión |
| `security` | `backend-dev`/`frontend-dev` | Hallazgo (severe: CRÍTICO/ALTO/MEDIO/BAJO) | Evidencia + propuesta archivo/línea; no toca código |
| Cualquier rol | `build` (lead) | Punto de integración | Reporte parcial para consolidar y decidir |

## 5. Definition of Done (todo cambio "terminado")

1. Implementado por el/los roles dueños (con código del estilo del repo).
2. `python -m pytest tests/ -v` (backend) y/o `npm run build` (frontend) **ejecutados**.
3. Espejos de Ollama sincronizados (si aplica) — verificado con `rg` sobre los 2 archivos.
4. QA ejecutó la suite/edge cases y **aprobó con salida**.
5. Security sin pendientes CRÍTICO/ALTO (o riesgo aceptado explícito).
6. Docs actualizadas (`docs/`) y referencia API si hubo endpoints nuevos.

## 6. Rituales

- **Inicio de sesión**: el lead revisa `git status`, `git log --oneline -5` y el
  estado de tests; el equipo arranca desde lo más riesgoso.
- **Feature**: `build` descompone → roles implementan en paralelo → `qa` gate →
  `security` scan → `build` integra y cierra.
- **Semanal**: auditoría `security` (escaneo de secretos, deps con `pip/npm
  audit`, revisión de endpoints de subida) + revisión de métricas de
  `data-analyst` (scores de few-shots, dedup, calidad de ideas).
- **Regresión**: cada merge corre el set completo de pruebas del `qa`.

## 7. Cómo invocar al equipo

1. Configuración nueva → **salir y reiniciar opencode** dentro de
   `~/Proyectos/bookmerch` (la config se carga al arrancar).
2. Delegar a un rol con `Task` (subagente) o conversar directo con `@<rol>`.
3. Ejemplos:

```
Revisá el estado del proyecto y priorizá las 3 mejoras de mayor impacto.
   (el lead descompone y delega)

@qa — corré la suite completa del backend y el build del frontend y reportá.
@security — escaneá secretos y subidas de archivos; mandá el informe.
@data-analyst — evaluá la calidad de ideas actual y proponé un experimento.
```