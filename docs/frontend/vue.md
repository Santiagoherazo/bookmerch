---
title: Interfaz Vue
description: La interfaz MAD WAYS Studio — stack, rutas, store, cliente API y despliegue
---

# Interfaz Vue (MAD WAYS Studio)

La interfaz del sistema es una SPA en **Vue 3 + Pinia + Tailwind**, construida
con Vite y servida por nginx en el servicio `frontend` del compose (`:3000`).
Consume la API del backend a través del gateway (`:9000`) en su mismo origen.

> El frontend Flutter (`frontend_flutter/`) que existió como interfaz
> heredada fue **retirado** en la sesión 2026-09-19: `frontend_vue` pasó a
> ser el servicio `frontend` de Docker.

## Stack y config

- Vue 3, `vue-router`, `pinia`, Tailwind CSS v3 (`@apply` en `style.css`).
- `vite.config.js`: dev server en `:3000` con **proxy** `/api` →
  `http://localhost:9000`.
- `package.json` scripts: `dev`, `build`, `preview`.
- Despliegue: multi-stage `Dockerfile` (build con Node → nginx),
  `nginx.conf` reenvía `/api` y `/outputs` al gateway.

## Estructura

```
frontend_vue/
├── Dockerfile / nginx.conf        imagen de producción
├── index.html                     host SPA
├── vite.config.js                 proxy /api → :9000
├── tailwind.config.js
├── src/
│   ├── main.js                    createApp + pinia + router
│   ├── App.vue                    layout (sidebar MAD WAYS + RouterView)
│   ├── style.css                  base + clases custom (.card, .btn,
│   │                              .elevated-button, .design-tile, .group-card-space)
│   ├── router/index.js            rutas de la SPA
│   ├── services/api.js            cliente HTTP centralizado (fetch JSON)
│   ├── stores/studio.js           store Pinia global
│   └── views/                     Home · Gallery · Generate · Studio ·
│                                  History · Services · Skills
```

## Rutas

| Ruta | Componente | Contenido |
|---|---|---|
| `/` | `HomeView.vue` | Biblioteca: grid de libros (`GET /api/books`) |
| `/gallery` y `/gallery/:bookId` | `GalleryView.vue` | Ideas de un libro (`GET /api/books/{id}/status` → `ideas`) |
| `/generate` | `GenerateView.vue` | Upload/regenerar ideas (`POST /api/books/{id}/analyze` + polling) |
| `/studio` | `StudioView.vue` | Detalle de idea + generar pieza (`POST /api/designs/generate`) |
| `/history` | `HistoryView.vue` | Historial = tabla de diseños (`GET /api/designs`) |
| `/services` | `ServicesView.vue` | Bloques literarios A–E (`GET /api/skills/genre/blocks`) |
| `/skills` | `SkillsView.vue` | Tendencias y skills (`GET /api/skills/trends`, `GET /api/skills/`) |

## Cliente API — `src/services/api.js`

`fetch` JSON con `Content-Type: application/json`. Endpoints usados, **todos
existentes** en el backend (verificado contra el gateway en ejecución):

```
GET  /api/books                          → lista libros
GET  /api/books/{id}/status              → análisis + ideas + estado
POST /api/books/{id}/analyze             → { force_regenerate } (202)
GET  /api/designs?book_id=               → lista diseños
POST /api/designs/generate               → encola generación (409 si hay sesión)
GET  /api/skills/genre/blocks            → { blocks: [A–E] }
GET  /api/skills/trends                  → { trends: [...] }
GET  /api/skills/                        → { skills: { id: {name,description,icon} } }
POST /api/skills/styles/match            → { match, ranking } (antes se llamaba con GET)
```

No se usan rutas legacy inexistentes (`/api/gallery`, `/api/designs/catalog`
como lista, `/api/skills/genre/jobs`); quedan alias internos apuntando a
`/api/designs` para no romper imports.

## Store Pinia — `src/stores/studio.js`

Normaliza las respuestas reales del backend a los campos que esperan las
vistas. Mapa de normalización:

| Fuente (API) | Salida de la store |
|---|---|
| libros (sin análisis) | `book.id`=book_id, `titulo`=filename, `status`, `ideas_count` |
| `status` de un libro | `selectedBook.{titulo,autor,genero,epoca}` desde `analysis`; `ideas[]` |
| diseño (`/api/designs`) | `jobs[]` con `book_title`=book_id, `ideas_count`=idea_index, `corr_id`=idea_nombre |
| bloques A–E | `genero`=label, `estilos`=genres, `tonos`=[color_hint] |
| trends | `nombre`=label, `impacto`=commercial_score×10 (%) |
| skills (dict) | array `{id, nombre, nivel:'Disponible', icon}` |

Métodos: `loadBooks`, `openBook`, `openGallery`, `seedIdeas` (polling 3s,
máx 6 intentos), `loadGallery`, `loadJobs`, `loadGenreBlocks`, `loadTrends`,
`loadSkills`, `loadServices`, `loadStudio`, `loadPending` (restaura la última
idea desde `sessionStorage`), `selectIdea`, `generateArt` (mapea
`currentIdea` → `idea_index` real).

## Desarrollo y build

```bash
cd frontend_vue
npm install
npm run dev        # dev server :3000 con proxy /api → :9000
npm run build      # → dist/ (verificado, 38 módulos)
```

## Notas de diseño

- Las ideas serializadas por el backend exponen `nombre, tipo, descripcion,
  elemento_central, paleta, prompt_en, negative_prompt, fuente_narrativa`.
  No incluyen `composicion`, `tecnica` ni `pantone_name`; las vistas usan
  `fuente_narrativa`/`tipo` y la `paleta` real.
- `generateArt` resuelve el `idea_index` buscando la idea por nombre; si la
  idea no está en la lista del libro actual, cae a `0` (o el índice explícito
  del parámetro `opts`).