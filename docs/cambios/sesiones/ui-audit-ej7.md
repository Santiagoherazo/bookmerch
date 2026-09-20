# Auditoría Visual EJ-7 — Paneles Nuevos y Consistencia de Estados

- Fecha: 2026-09-20 · Ronda: EJ-5 → EJ-7
- Rol: ui-designer (reporte escrito; sin edición de código)
- Lectura EJ-7: `GenerateView`, `GalleryView`, `StudioView`, `HistoryView`, `HomeView`, `ServicesView`, `SkillsView`, `stores/studio.js`, `services/api.js`, `style.css`, `router/index.js`
- Contexto: frontend-dev incorpora paneles nuevos (tabs de pieza image/back/mockup/print, Aprobar/Eliminar, galería con Variaciones, Estado del sistema con toggles/barras, Cola de generación, visor de docencia, source en `<pre>`). Este reporte especifica el diseño visual de esos paneles en el sistema actual (zinc/ámbar, `card`, `btn`, `elevated-button`, `design-tile`, sin librerías nuevas) y audita los riesgos ya presentes.

---

## Estado EJ-5 → EJ-7: qué mejoró y qué sigue

Mejoró (no regresar): `seedingProgress` con barra real (`GenerateView`), `seedingMessage` con `bookStatusLabel` por fase, `designPolling` + panel "Generación en curso" con label de fase, resultado `store.design.image_url` pintado en Studio, tabla de historial con thumbnail y auto-refresh 5s, `designPhaseLabel` en español.

Problemas que persisten y condicionan los paneles nuevos:
1. **Bug de color en Historial y Studio (awaiting vs done).** En `HistoryView.vue:34-37` `active()` y `done()` son verdaderos a la vez para `awaiting_approval` (`ACTIVE` y `done()` incluyen el mismo status, `HistoryView.vue:52,55`) → se aplican `text-amber-300` y `text-emerald-400` simultáneamente; el ganador depende de la hoja de estilos. En `StudioView.vue:89` el chip "Esperando aprobación" es **verde** (`text-emerald-400`) cuando debería ser **dorado** (âmbar). Semaántica: dorado = esperando/lock-in aprobación, verde = aprobado. Este bug debe resolverse antes/co junto con los paneles Aprobar/Eliminar.
2. Sin `aria-live`/`role="status"` en ningún panel transitorio (seeding, poll, cola).
3. Sin `focus-visible` global; los `<table>`/`<article @click>` no son operables por teclado.
4. Contraste: `text-zinc-600` en hints de 10–11px sobre `zinc-950` sigue por debajo de 4.5:1.
5. Botones destructivos son **links de texto** (`text-red-400 hover:underline`) en SkillsView, no botones; no hay estándar rojo.

---

## Specs de diseño para los paneles nuevos

### 1. Resultado de pieza con pestañas image / back / mockup / print (StudioView)

Contexto: el resultado actual es un único `<img>` en `aspect-square` (`StudioView.vue:83`). Con back/mockup/print el usuario necesita alternar vistas sin perder contexto.

Propuesta — tab bar nativa (sin libs), soporte `role="tablist"`, activa subrayada en ámbar:

```html
<div class="card mt-4 overflow-hidden">
  <div role="tablist" aria-label="Vistas de la pieza" class="flex border-b border-zinc-800 bg-zinc-900/60">
    <button v-for="t in tabs" :key="t.id" role="tab" :aria-selected="active === t.id"
      class="flex-1 px-4 py-2.5 text-xs font-bold uppercase tracking-widest transition-colors"
      :class="active === t.id
        ? 'border-b-2 border-amber-400 bg-zinc-950/50 text-amber-300'
        : 'text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200'">
      {{ t.label }}
    </button>
  </div>
  <div role="tabpanel" class="flex aspect-[3/4] items-center justify-center bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-6">
    <img v-if="currentUrl" :src="currentUrl" class="max-h-full max-w-full rounded-lg border border-white/10 object-contain"
      :alt="'Vista ' + activeLabel" loading="lazy" />
    <div v-else class="aspect-[3/4] w-full max-w-[240px] rounded-lg border border-dashed border-zinc-700 bg-zinc-900/80"
      style="background-image: repeating-conic-gradient(#fff2 0% 25%, transparent 0% 50%); background-size: 20px 20px;"></div>
  </div>
</div>
```

Detalles:
- Las 4 pestañas ahora constantes; `aspect-[3/4]` unificado con la columna izquierda (hoy `aspect-square`) para que el resultado no cambie de proporción al cambiar tab.
- Badge en la pestaña que tenga contenido no pintado aún: `after` no, usar chip `.size-1.5 rounded-full bg-amber-400` junto al label cuando la vista esté pendiente.
- Si mockup/print aún no existen en backend: mostrar el checkerboard + hint "En proceso de generación — aparecerá acá".

Fase del resultado (chip de estado mutuamente excluyente, dorado vs verde):

```html
<span class="inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] font-bold uppercase tracking-widest"
  :class="{
    'bg-emerald-950 text-emerald-300': design.status === 'done',
    'bg-amber-950 text-amber-300':    design.status === 'awaiting_approval',
    'bg-red-950/60 text-red-300':     design.status === 'error',
  }">
  <span class="size-1.5 rounded-full" :class="{
    'bg-emerald-400': design.status === 'done',
    'bg-amber-300 animate-pulse': design.status === 'awaiting_approval',
    'bg-red-400': design.status === 'error'
  }"></span>
  {{ chipLabel(design.status) }}
</span>
```

Prioridad: Alta.

### 2. Botones Aprobar / Eliminar sobre la pieza

Contexto: hoy el pie del resultado es solo un link "Ver en el historial →" (`StudioView.vue:92`).

Propuesta — barra de acciones con semántica de tono:
- **Aprobar** = confirmación positiva irreversible → `btn btn-primary` (ámbar lleno). No compite con rojo.
- **Eliminar** = destructiva → nueva clase `.btn-danger`; **Cancelar** una destructiva en fuga → `btn-ghost`.
- Al aprobar: estado intermedio "Aprobando…" (`disabled` + pulse) y toast/live `"Aprobado ✓"`.

```html
<div class="flex flex-wrap items-center gap-2 border-t border-zinc-800 px-5 py-4">
  <chip de estado (spec 1) />
  <span class="text-[10px] tabular-nums text-zinc-500">#{{ design.id?.slice(0,8) }}</span>
  <button class="btn btn-primary btn-sm ml-auto" :disabled="approving" @click="approve(design)">
    <span v-if="approving" class="size-2 animate-pulse rounded-full bg-zinc-900"></span>
    {{ approving ? 'Aprobando…' : 'Aprobar ✓' }}
  </button>
  <button class="btn btn-danger btn-sm" @click="remove(design)">Eliminar</button>
</div>
```

Estado "aprobado" persistente: tras aprobar, el chip pasa a `done`/verde y los botones colapsan a "Aprobar ✓" deshabilitado + `link de descarga`.

Prioridad: Alta.

### 3. Galería: Más ideas / Variaciones

Contexto: la grilla de Gallery hoy es monótona (`aspect-square`, `GalleryView.vue:13-31`); no diferencia "ideas" de "variaciones de una pieza".

Propuesta — secciones separadas con encabezado ancla:
- Cabecera de vista con acciones: "Más ideas ✦" (elevated) + filtro "Todas / Aprobadas / En espera" (`select` del sistema).
- Variaciones de una pieza = sub-grid con thumbnail de la *misma* pieza (image/back/mockup/print) en tiles compactos, no ideas nuevas.
- Unificar `aspect-[3/4]` en toda la galería (EJ-5 pendiente).

```html
<section class="mt-8">
  <div class="mb-3 flex items-baseline justify-between">
    <h2 class="text-[11px] uppercase tracking-widest text-amber-300">Variaciones de «{{ pieza.nombre }}»</h2>
    <span class="text-[10px] text-zinc-500">{{ pieza.variantes.length }} variantes · {{ pieza.tipo }}</span>
  </div>
  <div class="grid grid-cols-2 gap-4 sm:grid-cols-4">
    <article v-for="v in pieza.variantes" :key="v.id"
      class="design-tile overflow-hidden cursor-pointer" tabindex="0" role="button"
      @click="open(v)" @keydown.enter="open(v)"
      :class="{ 'ring-1 ring-amber-400/60': v.aprobado }">
      <div class="aspect-[3/4] overflow-hidden bg-zinc-900">
        <img :src="v.thumb" :alt="v.label" class="h-full w-full object-cover" loading="lazy" />
      </div>
      <div class="flex items-center justify-between px-3 py-2">
        <span class="text-[10px] uppercase tracking-widest text-zinc-400">{{ v.label }}</span>
        <span v-if="v.aprobado" class="rounded-full bg-emerald-950 px-2 py-0.5 text-[9px] font-bold uppercase tracking-widest text-emerald-300">OK</span>
      </div>
    </article>
  </div>
</section>
```

Prioridad: Media.

### 4. Panel "Estado del sistema" con toggles y barras

Contexto: no existe. Debe sentir "máquina trabajando" sin simular datos.

Propuesta — dos sub-bloques:

Switch simple (toggle de capacidad, puro Tailwind):

```html
<button
  role="switch" :aria-checked="on === 'true'" :aria-label="label"
  @click="flip" :disabled="busy"
  class="relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors
         focus-visible:ring-2 focus-visible:ring-amber-400/60"
  :class="on === 'true' ? 'bg-amber-400' : 'bg-zinc-800'">
  <span class="inline-block size-4 rounded-full bg-zinc-100 transition-transform"
        :class="on === 'true' ? 'translate-x-6' : 'translate-x-1'"></span>
</button>
```

Barra de métrica (reusar patrón de skills/trends, `SkillsView.vue:12-14`):

```html
<div class="flex items-center gap-3">
  <span class="w-32 truncate text-xs text-zinc-300">{{ stat.label }}</span>
  <div class="h-1.5 flex-1 overflow-hidden rounded bg-zinc-800" role="progressbar"
       :aria-valuenow="stat.pct" aria-valuemin="0" aria-valuemax="100" :aria-label="stat.label">
    <div class="h-full rounded bg-amber-400 transition-all duration-700" :style="{ width: Math.min(100, stat.pct) + '%' }"></div>
  </div>
  <span class="w-10 text-right text-[10px] tabular-nums text-zinc-400">{{ stat.pct }}%</span>
</div>
```

Layout: panel `.card p-5`, filas `space-y-3`, sección toggles en grid `sm:grid-cols-2` con label 12px, value en `tabular-nums`. Estado "off" de un toggle = la barra asociada baja a `bg-zinc-800` ancho 0 — feed-back instantáneo (no fake: reflejar el valor real).

Prioridad: Alta (percepción de motor vivo, mismo objetivo que EJ-5).

### 5. Sección "Cola de generación"

Contexto: hoy la cola solo se ve en History como tabla completa. Un panel dedicado debe mostrar "lo que viene" en vivo.

Propuesta — lista compacta con `aria-live="polite"` y estado por job, prioridad visual: en curso (âmbar pulse) → próximos (círculo `zinc-600`) → done (verde ✓):

```html
<section class="card p-5" aria-live="polite">
  <div class="flex items-baseline justify-between">
    <h2 class="text-[11px] uppercase tracking-widest text-amber-300">Cola de generación</h2>
    <span class="text-[10px] text-zinc-500">{{ queue.length }} en cola · actualizado cada 4s</span>
  </div>
  <ol class="mt-4 divide-y divide-zinc-800/70">
    <li v-for="(j, i) in queue" :key="j.id" class="flex items-center gap-3 py-2.5">
      <span class="size-2 shrink-0 rounded-full"
        :class="{ 'bg-amber-400 animate-pulse': i === 0, 'bg-zinc-600': i > 0, 'bg-emerald-400': j.done }"></span>
      <p class="min-w-0 flex-1 truncate text-sm text-zinc-200">{{ j.idea_nombre || 'Diseño sin nombre' }}</p>
      <span class="rounded bg-zinc-800 px-2 py-0.5 text-[10px] uppercase tracking-widest text-zinc-400">{{ j.status }}</span>
      <span class="text-[10px] tabular-nums text-zinc-500">#{{ j.position }}</span>
      <button class="btn btn-ghost btn-sm" :disabled="j.done" @click="cancel(j.id)">Cancelar</button>
    </li>
  </ol>
  <p v-if="!queue.length" class="mt-3 text-sm text-zinc-500">Cola vacía — todo al día ✦</p>
</section>
```

Nota: no paginar; cap a 5–8 filas con `max-h-80 overflow-auto` para no competir con History como fuente de verdad.

Prioridad: Alta.

### 6. Visor de docencia (ejemplos / finetune / learned styles con imágenes)

Contexto: hoy los estilos aprendidos son filas listas con thumb 64×80 (`SkillsView.vue:107-138`); no hay un modo "galería" para revisar y comparar los estilos que finetunean el motor.

Propuesta — grilla de tarjetas figura (misma firma de tile que Home/Gallery), thumb `aspect-[3/4]`, sección ampliable:

```html
<div class="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
  <figure v-for="s in learned" :key="s.id" class="design-tile group overflow-hidden cursor-pointer"
    tabindex="0" role="button" @click="openStyle(s)" @keydown.enter="openStyle(s)">
    <div class="aspect-[3/4] overflow-hidden bg-zinc-900">
      <img v-if="thumb(s)" :src="thumb(s)" :alt="s.name" loading="lazy"
        class="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]" />
      <div v-else class="grid h-full place-items-center border border-dashed border-zinc-700 bg-zinc-900/80 text-[10px] leading-tight text-zinc-600">sin foto</div>
    </div>
    <figcaption class="flex items-center justify-between gap-2 p-3">
      <p class="truncate text-sm font-semibold">{{ s.name }}</p>
      <span class="rounded bg-zinc-800 px-2 py-0.5 text-[9px] uppercase tracking-widest text-zinc-400">{{ garment(s.garment_type) }}</span>
    </figcaption>
  </figure>
</div>
```

Visor ampliado (lightbox puro Tailwind, sin libs) con navegación prev/next y cierre `Esc`/botón:

```html
<div v-if="openStyle" class="fixed inset-0 z-50 grid place-items-center bg-zinc-950/90 p-6 backdrop-blur-sm" @click.self="closeStyle">
  <div class="card w-full max-w-2xl overflow-hidden" role="dialog" aria-modal="true" aria-label="Estilo aprendido">
    <div class="flex aspect-[4/5] items-center justify-center bg-zinc-950 p-4">
      <img :src="openStyle.url" :alt="openStyle.name" class="max-h-full rounded-lg object-contain" />
    </div>
    <div class="flex items-center gap-2 border-t border-zinc-800 p-4">
      <p class="min-w-0 flex-1 truncate text-sm font-semibold">{{ openStyle.name }}</p>
      <button class="btn btn-ghost btn-sm">←</button>
      <button class="btn btn-ghost btn-sm">→</button>
      <button class="btn btn-danger btn-sm" @click="del(openStyle)">Eliminar</button>
    </div>
  </div>
</div>
```

Prioridad: Media.

### 7. Docs source en `<pre>` con scroll

Contexto: hoy el destinatario de un doc es solo el link `fuente` (`SkillsView.vue:180`). frontend-dev quiere ver el source en la UI.

Propuesta — `<pre>` con altura máxima, scroll y supresión del desborde horizontal (prosa)*:

```html
<div class="mt-3 overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950/80">
  <div class="flex items-center justify-between border-b border-zinc-800 px-3 py-2">
    <span class="text-[10px] uppercase tracking-widest text-zinc-500">{{ d.source_filename }}</span>
    <button class="btn btn-ghost btn-sm" @click="copy(d)">Copiar</button>
  </div>
  <pre class="max-h-64 overflow-auto p-4 text-[11px] leading-relaxed text-zinc-300" role="region"
       :aria-label="'Contenido de ' + d.source_filename">{{ d.source }}</pre>
</div>
```

Notas:
- Prosa → `whitespace-pre-wrap`; logs/código largo → `overflow-x-auto` con `whitespace-pre`. Una sola pantalla no debe romper el layout: el `<pre>` está dentro de un contenedor con `min-w-0`.
- "Copiar" con `navigator.clipboard` + confirmación `role="status"` ("Copiado").
- Loading del source: skeleton de 3 líneas `animate-pulse` en lugar de texto "Cargando…".

Prioridad: Media.

---

## Cruces sistémicos (aplicar a vista y a los paneles nuevos)

### A. Botones destructivos: rojo vs ghost (estandarización)
- Definir en `style.css`: `.btn-danger { @apply border border-red-900/70 text-red-300 hover:border-red-500/70 hover:bg-red-950/40; }`. Misma geometría que `.btn`/`.btn-ghost`.
- Reemplazar los links de texto `text-red-400 hover:underline` ("eliminar" en SkillsView) por `.btn btn-danger btn-sm`; link-hover rojo se reserva para enlaces dentro de prosa.
- Regla de par: **destructiva irreversible** → `btn-danger` (llena vs borde? Mantener borde, acorde al sistema zinc). **Acción que cancela/no confirma** → `btn-ghost`. Nunca dos rojos compitiendo; Aprobar siempre `btn-primary` (âmbar).
- Prioridad: Alta.

### B. focus-visible global
- `style.css`: `:focus-visible { outline: 2px solid #fbbf24; outline-offset: 2px; }` cubre nav (`App.vue`), tiles con `@click`, tabs, switches, filas de cola. Los tiles además `role="button"` + `tabindex="0"` + `@keydown.enter`.
- Prioridad: Alta.

### C. aria-live / role=status en estados transitorios
- Generate (seeding/progress), Studio (poll), Cola, Estado del sistema: `aria-live="polite"` + `aria-busy` en el contenedor en curso. Errores: `role="alert"` (mantener banner). Actualizaciones de cola cada 4s: `aria-relevant="additions"` para no anunciar todo.
- Prioridad: Alta.

### D. Contraste
- Subir texto de soporte (hints 10–11px) de `text-zinc-600` a `text-zinc-400`; `zinc-500` solo en no-esencial ≥ 11px. Chips de estado: verdes/ambre/rojo 950+300 (ya el patrón es bueno, no usarlo en 400 sobre 800).
- Error semántico a corregir: `HistoryView.vue:34-37` y `StudioView.vue:89` (dorado vs verde, spec 1). Implementar con `maps exclusivos` (if/else-if), nunca `:class` con overlap.
- Prioridad: Alta (el bug de color es determinista).

---

## Resumen ejecutivo — Top 5 mejoras de EJ-7

1. **Tabs de resultado + chips de estado dorado/verde (Alta).** El panel image/back/mockup/print con `role="tablist"`, tab activa subrayada ámbar, y el chip "Esperando aprobación" en **dorado** (`bg-amber-950 text-amber-300`) vs "Aprobado" en **verde**, con exclusividad mutua. Corrige el overlap actual en History/Studio que pinta ambos colores a la vez.
2. **Aprobar / Eliminar con tono semántico (Alta).** `btn-primary` (âmbar) para Aprobar, nueva `.btn-danger` (borde rojo, fondo red-950/40) para Eliminar, `btn-ghost` para cancelar. Reemplazar todos los links `text-red-400 hover:underline` por botones reales.
3. **Cola de generación y Estado del sistema "vivos" (Alta).** Lista de cola con indicador de posición + `aria-live`, switch simple (knob `bg-zinc-100`, track ámbar/zinc-800, `role="switch"` con `aria-checked`) y barras con `role="progressbar"` y `transition-all`; nada estático/mock.
4. **Visor de docencia + lightbox (Media).** Learned styles como figuras `aspect-[3/4]` con `object-cover` y hover `scale-[1.03]`, modal puro Tailwind (`fixed inset-0`, `aria-modal`) con prev/next.
5. **Sistema de foco + contraste + `<pre>` con scroll (Media).** `:focus-visible` global ámbar, hints a `text-zinc-400`, y viewer de source en `<pre>` con `max-h` + scroll + "Copiar".

### Lista priorizada

Alta:
- Tabs image/back/mockup/print con `role=tablist` y aspect 3/4 unificado (StudioView).
- Chip de estado excluyente: dorado `awaiting_approval` / verde `done` — corregir overlap en `HistoryView.vue:34,52,55` y `StudioView.vue:89` antes de los botones.
- Barra de acciones Aprobar/Eliminar (`.btn-primary` + `.btn-danger` propuesta).
- Cola de generación en vivo (+ `aria-live`, cap 5-8 filas, cancelar).
- Panel Estado del sistema: toggles `role=switch` + barras `role=progressbar` con valores reales.
- `:focus-visible` global en `style.css`; tiles con `role="button"`/`tabindex`/`enter`.
- Contraste: reemplazar `text-zinc-600` de hints por `text-zinc-400`; `aria-live`/`role="alert"` en estados transitorios.

Media:
- Galería con Variaciones (sub-grid con badge OK velde por pieza aprobada) y filtro de aprobadas.
- Visor de docencia (figuras + lightbox puro Tailwind) en Skills/programa.
- Docs source en `<pre>` con scroll + copiar con `role="status"`.
- Skelleton de source en vez de "Cargando…" (3 líneas `animate-pulse`).

Baja:
- Tokens `.label`/`.label-accent`, `h1` único (`text-2xl font-black`), escalas `mb-8`/`p-5`/`gap-5` (arrastro de EJ-5).
- `aspect-[3/4]` en galería (Home y Gallery) para que variaciones e ideas compartan firma.