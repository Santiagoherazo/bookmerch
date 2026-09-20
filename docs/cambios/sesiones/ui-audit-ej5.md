# Auditoría Visual EJ-5 — UX de Generación de Ideas e Imágenes

- Fecha: 2026-09-20
- Rol: ui-designer (auditoría visual, sin edición de código)
- Alcance: vistas `GenerateView`, `GalleryView`, `StudioView`, `HistoryView`, `HomeView`, `ServicesView`, `SkillsView`, `App.vue`, `style.css`, store `studio.js`
- Queja del usuario: "la experiencia de generación no es tan buena" y "no genera nada" (estados de carga/resultado ausentes).

---

## Diagnóstico raíz (por qué "no genera nada")

El flujo de generación promete trabajo de 1–4 minutos pero **no comunica progreso ni muestra resultado**:

1. **Studio (`generateArt`)** — `store.loading` solo cambia el texto del botón a "Generando en Flux…". No hay barra de progreso, cronómetro ni slot de resultado: el payload de `generateDesign` se devuelve al caller y **nunca se pinta**. El usuario espera minutos, el botón vuelve a su estado original y la pantalla queda idéntica → percepción de "no generó nada". (`StudioView.vue:62`, `studio.js:200`)
2. **`seedIdeas`** — el polling corre solo 6×3s (~18 s) contra un análisis real de minutos. El backend sigue trabajando pero la UI ya "terminó": `pending=true` muestra "¡Libro analizado!" aunque el libro siga procesando. Desconexión tiempo-real vs. UI. (`studio.js:77`)
3. **`GenerateView` idle false-positive** — `pending = ref(false)` en frío hace que `v-if="!pending"` muestre **"Analizando texto del libro…" antes de subir nada**. Falsa sensación de actividad desde el primer render. (`GenerateView.vue:9`)
4. **Barra de progreso decorativa** — `w-1/3 animate-pulse` es una barra fija al 33% que parpadea; parece trabada, no progresa. (`GenerateView.vue:12`)
5. **Sin representación del retorno** — en ningún punto del flujo (upload → análisis → ideas → arte) la UI muestra el trabajo terminado (imagen, badge, toast o navegación automática).

---

## Auditoría estado por estado

### 1. Idle (GenerateView)
- Problema: Muestra "Analizando texto del libro…" sin haberse subido nada. Tres bloques de similar peso visual (panel de estado, label de upload, selector) compiten sin jerarquía.
- Propuesta: Estado idle = CTA de upload protagonista + panel neutral "Esperando un libro…". Dos niveles jerárquicos claros, no tres. Añadir `aria-busy="false"`.
- Prioridad: Alta (falsa actividad confunde desde el minuto cero).

### 2. Subiendo / Analizando (upload)
- Problema: Solo texto estático "Subiendo y analizando… no cerrés esta pestaña." dentro del label. Sin spinner, sin progreso, sin diferenciación entre upload y análisis. Los minutos reales de análisis no se reflejan.
- Propuesta: Stepper de 3 fases (nativo, sin librerías) + cronómetro de sesión:
```html
<ol class="flex items-center gap-2 text-[11px] text-zinc-400" aria-live="polite" aria-busy="true">
  <li class="flex items-center gap-1.5"><span class="grid size-4 place-items-center rounded-full bg-amber-400 text-[10px] text-zinc-950">✓</span>Subido</li>
  <li class="h-px w-8 bg-amber-400/50"></li>
  <li class="flex items-center gap-1.5"><span class="size-4 animate-spin rounded-full border-2 border-amber-400 border-t-transparent"></span>Analizando</li>
  <li class="h-px w-8 bg-zinc-800"></li>
  <li class="text-zinc-500">Ideas</li>
</ol>
<p class="mt-3 text-right text-[11px] tabular-nums text-zinc-500">00:00 · ~1–4 min</p>
```
- Prioridad: Alta.

### 3. Generando ideas (seed / análisis 1–4 min)
- Problema: A los ~18 s el polling corta y se muestra "¡Libro analizado!" aunque el estado real sea `processing`. La "barra" es una barra fija al 33% con pulse (parece deadlock). No hay navegación automática a la galería al terminar.
- Propuesta:
  - Barra real con ancho creciente por fase (33 → 66 → 100%) con `transition-all duration-1000`; nunca `animate-pulse` en modo indeterminado.
  - Marco con `role="progressbar"`, `aria-label="Análisis del libro"`, `aria-valuenow` cuando el backend reporte progreso (ya existe `s.progress` en `openBook`).
  - Al terminar con `ideas.length` > 0: `router.push('/gallery/:id')`.
  - Nunca mostrar éxito si `status !== done`.
- Prioridad: Alta.

### 4. Generando arte (StudioView · flux) — el peor estado
- Problema: `store.loading` true → botón "Generando en Flux…" sin progreso visible, y **al resolver no aparece ninguna imagen**. El panel izquierdo es un "canvas" decorativo (gradiente + swatches de paleta) que no se convierte en el resultado. El retorno de `generateDesign` se descarta.
- Propuesta: bajo el botón, alternar panel de espera ↔ panel de resultado en el mismo slot:
```html
<div v-if="store.loading" role="status" aria-live="polite" class="card mt-4 p-4">
  <p class="text-xs text-zinc-400">Flux está creando tu pieza… <span class="tabular-nums text-amber-300">{{ elapsed }}s</span></p>
  <div class="mt-3 h-2 overflow-hidden rounded bg-zinc-800" aria-busy="true">
    <div class="h-full w-1/3 animate-pulse rounded bg-amber-400"></div>
  </div>
</div>
<div v-else-if="design" class="card mt-4 overflow-hidden">
  <div class="aspect-[3/4] bg-zinc-900"><img :src="design.url" :alt="'Arte generado para ' + (store.currentIdea?.nombre ?? 'la idea')" class="h-full w-full object-cover" /></div>
  <div class="flex gap-2 border-t border-zinc-800 p-4">
    <button class="btn btn-ghost btn-sm">Descargar</button>
    <button class="btn btn-primary btn-sm flex-1">Guardar en historial</button>
  </div>
</div>
```
  El panel izquierdo actual debería ser ese mismo slot (placeholder checkerboard existente en `StudioView.vue:35` hasta que llegue la imagen), no un canvas decorativo paralelo.
- Prioridad: Alta (impacto directo en "no genera nada").

### 5. Éxito
- Problema: No hay estado de éxito sostenido/claramente distinto. "¡Libro analizado!" es texto ámbar dentro de la misma caja punteada; se confunde con el estado de análisis y no conduce a la galería.
- Propuesta: Card de éxito explícito:
```html
<div class="card border-amber-400/40 bg-amber-400/5 p-6 text-center" aria-live="assertive">
  <div class="mx-auto grid size-10 place-items-center rounded-full bg-amber-400 font-black text-zinc-950">✓</div>
  <p class="mt-3 text-lg font-bold text-amber-300">¡Listo! Tenés {{ ideas.length }} ideas</p>
  <p class="mt-1 text-sm text-zinc-400">{{ store.selectedBook?.titulo }}</p>
  <RouterLink :to="`/gallery/${store.selectedBook?.id}`" class="elevated-button mt-5 inline-block">Ver en el estudio →</RouterLink>
</div>
```
- Prioridad: Media-Alta.

### 6. Error
- Problema: Banner rojo funcional pero idéntico y copiado 6 veces; sin cierre, sin retry. En `GenerateView` el error convive con el panel que sigue diciendo "Analizando…" (estados en conflicto visual).
- Propuesta: Componente `UiError` con `role="alert"`, icono, texto y botón "Reintentar" (`btn btn-ghost btn-sm`), más correlación en texto silencioso. En `GenerateView`, ante error volver a estado idle (nunca "analizando/success" simultáneo).
- Prioridad: Media.

### 7. Vacío
- Problema: Mensajes planos (`py-12 text-center text-sm text-zinc-600`) sin elemento visual ni acción. Gallery "no tiene ideas" no invita a generar; Studio "No hay una idea seleccionada." es frío.
- Propuesta: empty-state reutilizable con icono + titular + CTA:
```html
<div class="flex flex-col items-center gap-3 rounded-xl border border-dashed border-zinc-800 py-14 text-center">
  <div class="grid size-12 place-items-center rounded-full bg-zinc-900 text-2xl text-zinc-500">✦</div>
  <p class="text-sm font-semibold text-zinc-300">Este libro todavía no tiene ideas</p>
  <p class="max-w-xs text-xs text-zinc-500">Generá la primera tanda y aparecerá acá.</p>
  <RouterLink to="/generate" class="btn btn-primary btn-sm mt-1">Generar ideas →</RouterLink>
</div>
```
- Prioridad: Media.

### 8. Carga (listas / tablas)
- Problema: `py-16 text-center text-sm text-zinc-500` ("Cargando…", "Abriendo el estudio…", "Cargando biblioteca…") sin spinner ni skeleton; estilos distintos entre vistas.
- Propuesta: Skeletons con la grilla real (evita el salto de layout):
```html
<div class="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true" aria-label="Cargando galería">
  <div v-for="i in 6" :key="i" class="overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900/40">
    <div class="aspect-[3/4] animate-pulse bg-zinc-900"></div>
    <div class="space-y-2 p-4"><div class="h-3 w-2/3 rounded bg-zinc-800 animate-pulse"></div><div class="h-3 w-1/2 rounded bg-zinc-800 animate-pulse"></div></div>
  </div>
</div>
```
- Prioridad: Media.

---

## Consistencia vertical

### Tipografía / jerarquía
- Problema: `text-3xl` en Home vs `text-2xl` en el resto para secciones del mismo nivel. Patrón de labels de 10px uppercase tracking-widest repetido a mano (~20 veces) con variantes (`text-amber-300` a veces, `text-zinc-500` otras). SkillsView usa `text-[11px]` y `uppercase tracking-wide` (dos escalas distintas).
- Propuesta: Tokens en `style.css`: `.label { @apply text-[10px] uppercase tracking-widest text-zinc-500; }` y `.label-accent { @apply ... text-amber-300; }`. Un solo `h1` acordado (`text-2xl font-black tracking-tight`).
- Prioridad: Baja.

### Botones
- Problema: Tres sistemas coexisten: `elevated-button`, `btn btn-primary` y botones crudos `rounded bg-amber-400 px-4 py-2` (`SkillsView.vue:96,163`). Distintos radios, pesos y hover.
- Propuesta: Unificar SkillsView al sistema `.btn/.btn-primary/.btn-ghost`. Definir CTA de generación = `.btn-primary` (con spinner interno cuando está `disabled`), y `elevated-button` para navegación principal.
- Prioridad: Media.

### Espaciado / radios
- Problema: Cabeceras con `mb-2` / `mb-6` / `mb-8` mezclados; grids con `gap-5`, `gap-3` y `group-card-space`; cards con `p-4`/`p-5` sin distinción semántica.
- Propuesta: Escala fija: cabecera `mb-8`, card de cuerpo `p-5`, card interior `p-4`. Unificar grillas en `gap-5` (compactas `gap-3`).
- Prioridad: Baja.

### Grid de tiles (Home / Gallery)
- Problema: Home usa `aspect-[3/4]`, Gallery usa `aspect-square` → las ideas se perciben de otro sistema. Los tiles con `@click` **no tienen foco visible, ni `role`, ni soporte de teclado**. En Gallery, el thumbnail de idea es texto sobre gradiente decorativo (legibilidad pobre).
- Propuesta: Unificar `aspect-[3/4]` en ambas grillas. Tiles accesibles: `tabindex="0" role="button"` + `focus-visible:border-amber-400/60 focus-visible:ring-2 focus-visible:ring-amber-400/40`. En Gallery, mostrar la paleta real como mini-composición de color (reusar swatches de `StudioView.vue:40`) en vez de solo texto.
- Prioridad: Media (accesibilidad) / Baja (estética).

### Accesibilidad / contraste
- Problema: `text-zinc-500/600` sobre `bg-zinc-950` (y sobre `zinc-900/40`) está por debajo de ~4.5:1 (zinc-600 ≈ 3.2:1). Chips `text-zinc-400` sobre `bg-zinc-800` (tipo "Pantone", contadores) son pequeños y de bajo contraste. El estado en `HistoryView` mezcla color + label (aceptable) pero `queued`/otros caen al gris genérico y en inglés. **No hay `aria-live` / `role="status"` / `role="alert"` en ningún estado transitorio.** Los `<article @click>` no son operables por teclado.
- Propuesta:
  - Subir texto de soporte: mínimo `text-zinc-400` en fondo oscuro; reservar `zinc-500` solo para `text-[11px]` no crítico; eliminar `text-zinc-600` para contenido legible (usar `text-zinc-400/500`).
  - Foco visible global en `style.css`: `:focus-visible { outline: 2px solid #fbbf24; outline-offset: 2px; }`.
  - `aria-live="polite"` en paneles de estado (Generate, Studio), `role="alert"` en banner de error, `aria-busy` en cargas.
  - History: mapear estados a badges con label en español + ícono, nunca color-only.
- Prioridad: Alta (contraste de estados de carga) / Media (lo demás).

---

## Resumen ejecutivo — Top 5 mejoras visuales con mayor impacto en la percepción de "que sí genera"

1. **Slot de resultado en Studio** (Alta) — Mostrar la pieza generada por Flux en el mismo lugar del placeholder (crea–espera–muestra). Es la causa directa de "no genera nada": sin imagen de retorno, la app "no genera".
2. **Progreso real y honesto de largas tareas** (Alta) — Stepper de fases + cronómetro + barra que avanza (no el `w-1/3 animate-pulse` fijo). Aplica a upload, análisis y arte. La app "hace" minutos; la UI debe "mostrar" que hace.
3. **Corregir el estado idle falso y sincronizar el éxito** (Alta) — Idle no debe decir "Analizando…", y el éxito debe llegar solo con `status=done` + navegación automática a la galería.
4. **Carga con skeleton en vez de texto suelto** (Media) — Grillas esqueleto en Home/Gallery/History para que la espera se perciba como trabajo real y no como pantalla rota.
5. **Reforzar foco, contraste y anuncio de estados** (Media) — `focus-visible` global, subir `zinc-500/600` → `zinc-400`, y `aria-live`/`role="alert"` en todos los estados transitorios ("Generando", "Listo", "Error").

### Lista priorizada

Alta:
- Studio: slot de resultado de `generateArt` (imagen + descargar/guardar). `StudioView.vue:62`, `studio.js:200`
- Progreso real (stepper + cronómetro + barra que avanza) en upload, seed y arte. `GenerateView.vue:12`, `studio.js:85`
- Corregir idle falso de GenerateView y gate de éxito a `status=done` + auto-navegación a galería. `GenerateView.vue:9`
- `focus-visible` global y mínimo `text-zinc-400` para texto de soporte. `style.css`

Media:
- Skeletons en Home/Gallery/History (grilla real, sin salto de layout). `HomeView.vue:9`, `GalleryView.vue:12`, `HistoryView.vue:5`
- Empty-states ilustrados con CTA (Gallery/Studio). `GalleryView.vue:32`
- Componente `UiError` con retry + `role="alert"`; error no conviva con estado "analizando". `GenerateView.vue:7`
- Unificar sistema de botones (`btn`/`btn-primary`), eliminar botones crudos en SkillsView.
- Tiles accesibles: `role="button"`, `tabindex`, foco visible, aspect ratio 3/4 unificado.
- Badges de estado en español + ícono en History (colores + texto).

Baja:
- Tokens tipográficos `.label` / `.label-accent`; unificar `h1` y escalas de espaciado (`mb-8`, `p-5`/`p-4`, `gap-5`).
- Thumbnails de ideas con paleta real en Gallery.
- Consistencia de gradientes y utilidades decorativas (`group-card-space`).