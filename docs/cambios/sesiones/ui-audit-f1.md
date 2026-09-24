# UI Audit — FASE 1 GalleryView (score + feedback)

Fecha: 2026-09-20 · Sesión: ui-designer · App desplegada en localhost:3000 (build FASE 1)

Alcance: sticker `idea_score`, pill `angulo`, badge `repetida`, botones 👍/👎 y contador de
header en **GalleryView.vue** (build que ya corre el v2 en vivo). Auditado contra el sistema de
diseño zinc/ámbar de roof sky (cards EJ-5/EJ-7, chips semánticos de HistoryView). NO se implementó
nada — solo diagnóstico + retokes sugeridos (archivo:línea).

---

## 0. Contexto y evidencia

### Datos reales en vivo (no mock)
- `GET /api/v2/ideas/criterio?book_id=…` desplegado y respondiendo.
- Las 3 bibliotecas con ideas (`9644b225…`, `70ecf7e6…`, `4f9a0969…`) dan **scores en 0.0–0.175**
  → **todo el grid se pinta rojo** (nada ≥ 0.35). `angulo` llega **vacío en los 3 libros** → la pill
  violeta nunca aparece en datos reales. `parroting_bloqueado` solo en `4f9a0969` (2 de 4 tiles).
- `POST /api/v2/ideas/feedback` verificado **201 real** dentro del bundle (X-Api-Key inyectado en
  build): header pasa a `👍 1 · 👎 0` y el botón queda resaltado. Sin errores de consola.

### Capturas (playwright-core + /usr/bin/chromium, headless)
`/tmp/opencode/ej5qa/ui/f1_ui/`

| archivo | qué muestra |
|---|---|
| `live_1280_libro_prueba.png` | galería desktop 1280, libro_prueba (repetida + red scores) |
| `live_1280_harry_scores0.png` | desktop 1280, harrypotter (4 stickers 0/18/0/0 todos rojos) |
| `live_390_libro_prueba.png` | viewport 390 (tiles comprimidos por sidebar fija w-60) |
| `tile_hover_thumbs.png` | hover sobre 👍 (estado idle→hover) |
| `tile_after_vote.png` | tile tras voto 👍 real (resaltado emerald + contador) |
| `ref_history_chips.png` | referencia de chips semánticos HistoryView (ámbar/verde/rojo) |
| p-gallery.png (`/tmp/opencode/uicheck/`) | ANTES (EJ-5): galería sin sticker/thumbs — base de comparación |

Base: geometría medida (bounding boxes) en 1280 y 390, ratios de contraste WCAG calculados.

---

## 1. Consistencia de color (sticker vs chips de estado)

### Observado
- HistoryView utiliza: `amber` = proceso/activo (pulso), `emerald` = done/confirmado,
  `red` = error/fallo (HistoryView.vue:33-37). El sticker de score usa exactamente el mismo
  espectro (verde ≥0.55 / ámbar 0.35–0.55 / rojo <0.35) → **misma paleta, distinto significado**.
- Con datos reales el rojo del score (15-18) y el rojo del estado "error" de un job se vuelven
  indistinguibles para quien mira el dashboard: un libro con 4 ideas flojas parece "4 errores".
- El «verde confirmado» (EJ-7) y el «verde score alto» se leen como el mismo estado si conviven en
  la misma pantalla.
- Sí matiza bien: el sticker es un chip numérico pequeño, los chips de estado llevan dot + etiqueta;
  compiten sobre todo por el **rojo** (semántica negativa dominante).

### Diagnóstico
El rojo debería reservarse para estados de fallo/problema reales. Un score bajo es una *señal de
calidad* (para curear la tanda), no un fallo. Con umbrales continuos el grid entero se apaga en rojo.

### Propuesta de tokens (no aplicados)
Extender el tema `tailwind.config.js` con semántica propia para FASE 2:

```
--chip-score-high   = emerald-400 (text black)      ≥ 0.55
--chip-score-mid    = amber-400   (text black)      0.35–0.55
--chip-score-low    = zinc-600    (text white/amber-100)  <0.35   ← en vez de red
--chip-parroting    = red-500/90  (bloqueado/repetida, reservado a bloqueos)
--chip-feedback-on  = emerald-500/90 (👍), red-500/90 (👎)  ← voto ACTIVO, no estado
```

> Nota: el verdecillo del 👍 activo también "compite" con el emerald "done" — es aceptable en
> contexto de acción, pero conviene mantenerlo apilado bajo el score (ya lo está).

---

## 2. Espaciado / alineación en el tile (1280 y 390)

### 1280px (descanso)
- Grid 3-col, tile 307×406, art square ~307px. **Sin overlap** (medido). Columna de stacks:
  - score `top-3` (13px desde top), si el libro además tiene Pantone este chip pasa a `top-3` de
    favor por el `v-if/else-if` → el Pantone **desaparece** cuando hay score (GalleryView.vue:40-43).
  - `angulo` `top-10` → queda colgando CON gap de ~13px bajo el score; `repetida` `top-16` → otro
    gap. El stack izquierdo puede tener hasta **4 elementos estáticos** (Pantone, score, angulo,
    repetida) que solo son legibles porque el fondo del square es oscuro; estéticamente queda
    "cinturón de herramientas" disperso, sin agrupar.
- thumb 👍/👎 (29×22) vs botón "Variaciones ⇄" (105×23): ok en 1280, `bottom-2 left-2` y
  `bottom-3 right-3` no colisionan (medido).

### 390px (móvil)
- **Causa de fondo pre-existente**: `App.vue:4` sidebar `w-60 shrink-0` fija, nunca colapsa →
  main queda con ~150px, art square ~100px (medido: main 150px, tile 102px).
- Con 100px de art square la FASE 1 **se pisa** (bounding boxes medidos):
  - `repetida` (top-16 ≈ 64px, h 18) vs 👍 (bottom-2 ≈ top 94px) → **overlap ~12px**.
  - `Variaciones ⇄` (95×38) vs fila de thumbs → **overlap** (variar arranca en y263, thumbs en
    y283).
  - El flujo táctil (tap) no tiene hover → las dos acciones compiten en la misma esquina.

### Diagnóstico
En desktop la sobrecarga es tolerable pero mal jerarquizada (3 chips sueltos en cascada); en móvil
rompe. El `aspect-square` + `absolute` por esquina no escala: hay que pasar a un **layout en
bandas** (badges arriba en fila, thumbs abajo, o un "action bar" bajo el square) cuando el ancho
baja de `sm`.

---

## 3. Estados de los botones 👍/👎

Verificado por favicon + geometría + network:

1. **Idle**: `bg-zinc-800/90 text-zinc-300` — 10.22:1 sobre el square (pasa AA con holgura).
2. **Hover** (solo puntero): 👍 → `hover:text-emerald-300`, 👎 → `hover:text-red-300` (cambio de
   color de label no de fondo; hay `hover:scale-110`). Correcto en desktop, ya que no hay hover en
   táctil.
3. **Activo (votado)**: 👍 → `bg-emerald-500/90 text-black`, 👎 → `bg-red-500/90 text-black`;
   resaltado fuerte + `title` cambia a "Te gusta esta idea"/"No te gusta esta idea". Verificado 201
   real → estado y header `👍 1 · 👎 0` OK.
4. **Revert (fallo)**: `store.sendFeedback` optimista con rollback (stores/studio.js `sendFeedback`
   → si el POST falla restaura el estado previo y propaga el error a catch de GalleryView →
   `console.warn`). Verificado en la pasada previa (404 → vuelve a idle, sin crash). Buena.
5. **Durante**: `:disabled` por tile vía `feedbackBusy` — no hay indicador visual de "enviando"
   (queda "congelado"); el único feedback es el resaltado post-2xx. Para el usuario parece lento
   offline; sugerir indicador sutil (`opacity-50` mientras busy).

### Diagnóstico
No hay forma de **des-votar** o **toggle** (2º tap en mismo botón reenvía el mismo POST en vez de
cancelar). El `title` refleja estado; el dot del "active" dependería de la propuesta de tokens.

---

## 4. Contraste y tooltips

### "repetida" (rojo sobre fondo oscuro)
- Ficha: white sobre `red-500/90`. Ratio medido: **4.39:1** sobre zinc-900, **4.33:1** sobre el
  gradiente zinc-800. Texto 9px/700 → es texto *normal* para WCAG → **falla AA (4.5)** por poco.
- Además `red-500/90` sobre ornamentos del square puede bajar más (caso imagen clara).
- El sticker de score rojo (`red-500/80` white) mide **5.2:1** → pasa, pero con margen escueto;
  y el ámbar (12.58) / esmeralda (8.28) pasan con holgura.

### title-tooltip
- Los cinco `title` (score, angulo, repetida, 👍, 👎) son tooltip NATIVO: contraste bien pero
  (a) **invisible en táctil** (390px: imposible ver el breakdown creatividad·cumplimiento),
  (b) no accesible por teclado, (c) no descubrible. El tooltip del score es la ÚNICA vía para ver
  `creatividad · cumplimiento`.

---

## 5. Accesibilidad mínima

- `grep aria-` en GalleryView.vue → **0 atributos**.
- Pills/stickers: `<span>` con `title` → un screen reader los lee según la cadena de texto ("15",
  "repetida", el angulo), pero no el significado del chip. Faltan `aria-label`s:
  - sticker: `Idea score 15 de 100 — creatividad 20 · cumplimiento 75` (hoy solo en tooltip).
  - pill angulo: `Ángulo: …`.
  - repetida: `Idea repetida (bloqueada por similitud)`.
  - 👍/👎: además de `title`, falta **`aria-pressed`** (toggle state) y `aria-label` fijo
    ("Votar idea como buena/mala") ya que el emoji es el único label.
- Botones táctiles 29×22px ≈ 20×22 → bajo el mínimo 44×44px (WCAG 2.5.5 target size) en el square
  de 100px es inevitable; al mover el layout a banda se puede subir.
- El `article` clickeable (GalleryView.vue:32, cursor-pointer) no tiene `role="button"`/`@keydown`
  — pre-existente, no es FASE 1, pero el tile ahora tiene 3 zonas de click anidadas (tile, thumbs,
  variar) que un lector lineal no distingue; al menos `@click.stop` ya está en thumbs/variar.

---

## Micro-retokes sugeridos (NO implementados)

### FASE 1 pendiente (cambios en el código actual)
1. **GalleryView.vue:40-43** — no descartar el chip Pantone cuando hay score: agrupar en un mismo
   stack `score①` + `pantone` en fila (`flex gap-1`) en vez de `v-if/v-else-if`.
2. **GalleryView.vue:47-49** — `angulo` `top-10` + `repetida` `top-16` dejan huecos: agruparios en
   una columna `flex` continua bajo el score (`left-3 top-10`) con gap de 0.25rem.
3. **GalleryView.vue:49 / scoreClass :113** — por consistencia (punto 1): mapear `<0.35` a
   `bg-zinc-600 text-amber-100` (o `text-white`) y reservar `red-500/90` solo para `repetida`
   (bloqueado).
4. **GalleryView.vue:56-64** — cuando el art square es chico (`sm:` o ventana <~480px) pasar el
   par 👍/👎 y "Variaciones ⇄" a una fila fija debajo del square (fuera del `absolute`), y reducir
   el área de la pill "repetida" para evitar el overlap medido en 390.
5. **GalleryView.vue:57-64** — añadir `aria-pressed` + `aria-label` estable a 👍/👎; mientras
   `feedbackBusy` agregar `opacity-50` + `aria-busy="true"`.
6. **GalleryView.vue:40,47,49** — `aria-label` en los tres chips (texto de breakdown hoy solo en
   tooltip), y un `role="img"`/`aria-hidden` si se usa emoji adornado.
7. **GalleryView.vue:9-10 / scoreTitle:120** — el contador del header (`👍 n`) no indica a qué
   libro pertenece; si hay más de un libro con votos, aclarar `· en este libro`. (Opcional: moverlo
   bajo el título del libro.)
8. **stores/studio.js:sendFeedback** — ya hace rollback; considerar un `toggle` (mismo action →
   desvotar) para el doble tap (punto 3).

### Fuera de FASE 1 pero detectado (bloqueante para UX móvil)
9. **App.vue:4** — sidebar `w-60 shrink-0` sin breakpoint: en <640px colapsar a topbar o drawer;
   sin esto cualquier retoque del tile en 390px se ve a 102px y los chips seguirán pisándose.
10. **HistoryView / estilos globales** — el `title` heredado de EJ-5 en chips de estado ya existe en
    el código base como tooltip nativo; si se formalizan tokens (punto 1) aplicar en ambos views.

---

## Resumen para decisión
- Rojo de score compite con rojo de error → cambiar `score-low` a zinc (chip de calidad ≠ fallo).
- Desktop: no rompe, pero agrupar el stack izquierdo (pantone/score/ángulo/repetida).
- Móvil (390): pre-existente falta de responsive en App.vue → los chips de FASE 1 se pisan.
- `repetida` rojo/90 falla AA por 0.1 → subir a `red-400` o `red-500` sólido (no /90).
- `aria-*`: 0 hoy → mínimo `aria-pressed` en thumbs + `aria-label` en chips y tooltip alternativo.