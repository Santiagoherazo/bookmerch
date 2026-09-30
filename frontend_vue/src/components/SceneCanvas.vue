<!--
  SceneCanvas — pinta el SceneGraph del diseño como una escena 2D en vivo.

  Es la cara visible de la fase F0/F1: hasta ahora el diseño solo existía como
  un PNG plano (lo que Flux + el compositor dejaron). Acá las capas vuelven a
  ser objetos separados y movibles, que es la condición para que la IA pueda
  diseñar en vivo y el usuario pueda ajustar.

  No inventa geometría: lee las posiciones del grafo, que a su vez salen del
  MISMO lugar que pinta el compositor (LayerCompositor.graphic_geometry), así
  que lo que se ve acá coincide con el PNG exportado.
-->
<template>
  <div ref="wrap" class="scene-wrap relative w-full overflow-hidden rounded-lg border border-white/10"
    :style="{ aspectRatio: '1 / 1', background: bg }">
    <!-- marco del área de estampado, para dar referencia espacial -->
    <div class="pointer-events-none absolute inset-0 opacity-40"
      style="background-image: repeating-conic-gradient(#ffffff08 0% 25%, transparent 0% 50%); background-size: 24px 24px;"></div>

    <template v-for="layer in visibleLayers" :key="layer.id">
      <component :is="'div'"
        class="scene-layer absolute"
        :class="{ 'ring-1 ring-amber-400/70': (hovered === layer.id || dragging === layer.id) && editable }"
        :style="layerStyle(layer)"
        @mouseenter="editable && (hovered = layer.id)"
        @mouseleave="editable && !dragging && (hovered = null)"
        @mousedown="editable && startDrag($event, layer)">
        <img v-if="layer.kind === 'image' && layer.asset_url" :src="layer.asset_url"
          :alt="layer.name || layer.id" class="h-full w-full select-none object-contain"
          draggable="false" />
        <span v-else-if="layer.kind === 'text'" class="block whitespace-pre-wrap text-center font-black leading-none"
          :style="textStyle(layer)">{{ layer.text }}</span>
      </component>
    </template>

    <div v-if="!visibleLayers.length"
      class="absolute inset-0 flex items-center justify-center text-xs uppercase tracking-widest text-zinc-500">
      La IA todavía no compuso capas
    </div>

    <!-- etiqueta de la capa bajo el cursor (sensación de "objeto", no de foto) -->
    <div v-if="editable && hoveredLayer"
      class="pointer-events-none absolute bottom-2 left-2 rounded bg-black/70 px-2 py-1 text-[10px] uppercase tracking-widest text-amber-200">
      {{ hoveredLayer.name || hoveredLayer.id }} · {{ hoveredLayer.kind === 'text' ? 'texto' : 'imagen' }}
    </div>
  </div>
</template>

<script setup>
import { computed, ref, onBeforeUnmount } from 'vue'

const props = defineProps({
  // El SceneGraph tal cual lo devuelve GET /designs/{id} → { canvas, layers: [...] }
  scene: { type: Object, default: null },
  // Lado de la prenda a mostrar ('back' por defecto; incluye capas 'both').
  side: { type: String, default: 'back' },
  // Habilita hover/etiquetas y arrastre de capas.
  editable: { type: Boolean, default: false },
  bg: { type: String, default: '#101013' },
})

// F2: al soltar una capa emitimos un delta. El padre lo manda al servidor; el
// canvas no decide la verdad, sólo propone el cambio — igual que la IA.
const emit = defineEmits(['mutate'])

const wrap = ref(null)
const hovered = ref(null)
const dragging = ref(null)
// Posición optimista durante el arrastre: el servidor no va a 60 fps, así que
// movemos la capa localmente y recién al soltar persistimos.
const dragPos = ref(null)

const canvas = computed(() => Number(props.scene?.canvas) || 1024)

const visibleLayers = computed(() => {
  const layers = props.scene?.layers
  if (!Array.isArray(layers)) return []
  return layers
    .filter((l) => l && l.visible !== false)
    .filter((l) => l.side === props.side || l.side === 'both')
    .slice()
    .sort((a, b) => (a.z ?? 0) - (b.z ?? 0))
})

const hoveredLayer = computed(() => visibleLayers.value.find((l) => l.id === hovered.value) || null)

// El grafo guarda el CENTRO normalizado (x,y en 0..1) y el tamaño real en px.
// Acá se traduce a porcentajes del contenedor, así el render es responsive sin
// recalcular nada por ResizeObserver.
function layerStyle(layer) {
  const t = layer.transform || {}
  // Durante el arrastre usamos la posición local optimista, no la del grafo.
  const dp = dragging.value === layer.id ? dragPos.value : null
  const cx = dp ? dp.x : Number(t.x ?? 0.5)
  const cy = dp ? dp.y : Number(t.y ?? 0.5)
  const scale = Number(t.scale ?? 1)
  const nat = layer.natural_size
  const base = {
    left: `${cx * 100}%`,
    top: `${cy * 100}%`,
    transform: `translate(-50%, -50%) rotate(${Number(t.rotation ?? 0)}deg) scale(${scale})`,
    opacity: String(t.opacity ?? 1),
    zIndex: String(layer.z ?? 0),
    mixBlendMode: blendToCss(layer.blend),
  }
  if (layer.kind === 'image' && Array.isArray(nat) && nat[0]) {
    // ancho relativo al canvas: un elemento de 180px en un canvas de 1024 es 17.5%.
    const pct = (nat[0] * scale) / canvas.value * 100
    base.width = `${pct}%`
  }
  return base
}

function textStyle(layer) {
  const fill = Array.isArray(layer.fill) ? layer.fill : [238, 236, 222, 255]
  const fs = Number(layer.font_size ?? 0.09)
  const align = layer.align === 'left' ? 'left' : layer.align === 'right' ? 'right' : 'center'
  return {
    // 1cqw = 1% del ancho del contenedor → font_size (fracción del canvas) × 100.
    fontSize: `${(fs * 100).toFixed(2)}cqw`,
    color: `rgba(${fill.slice(0, 3).join(',')}, ${((fill[3] ?? 255) / 255).toFixed(3)})`,
    letterSpacing: `${(Number(layer.tracking ?? 0) * 0.1).toFixed(2)}em`,
    lineHeight: String(layer.line_height ?? 1.15),
    textAlign: align,
    width: `${Math.min(90, fs * 100 * Math.max(3, (layer.text || '').length) * 0.6)}%`,
  }
}

function blendToCss(blend) {
  switch (blend) {
    case 'multiply': return 'multiply'
    case 'screen': return 'screen'
    case 'overlay': return 'overlay'
    case 'darken': return 'darken'
    case 'lighten': return 'lighten'
    default: return 'normal'
  }
}

// ── Arrastre ──────────────────────────────────────────────────────────────
let _dragCleanup = null

function startDrag(ev, layer) {
  if (!props.editable || layer.locked) return
  ev.preventDefault()
  const rect = wrap.value?.getBoundingClientRect()
  if (!rect) return
  const t = layer.transform || {}
  dragging.value = layer.id
  dragPos.value = { x: Number(t.x ?? 0.5), y: Number(t.y ?? 0.5) }
  const from = { x: ev.clientX, y: ev.clientY }
  const start = { ...dragPos.value }

  const onMove = (e) => {
    const dx = (e.clientX - from.x) / rect.width
    const dy = (e.clientY - from.y) / rect.height
    dragPos.value = { x: start.x + dx, y: start.y + dy }
  }
  const onUp = () => {
    window.removeEventListener('mousemove', onMove)
    window.removeEventListener('mouseup', onUp)
    _dragCleanup = null
    const final = dragPos.value
    dragging.value = null
    const moved = Math.abs(final.x - start.x) > 0.002 || Math.abs(final.y - start.y) > 0.002
    dragPos.value = null
    if (!moved) return
    emit('mutate', [{
      op: 'update_layer',
      payload: { id: layer.id, set: { transform: { x: round(final.x), y: round(final.y) } } },
      reason: 'ajuste manual',
    }])
  }
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
  _dragCleanup = () => {
    window.removeEventListener('mousemove', onMove)
    window.removeEventListener('mouseup', onUp)
  }
}

const round = (v) => Math.round(v * 1000) / 1000

onBeforeUnmount(() => { if (_dragCleanup) _dragCleanup() })
</script>

<style scoped>
.scene-wrap {
  container-type: inline-size;
}
.scene-layer {
  will-change: transform;
  transition: transform 180ms ease, opacity 180ms ease, filter 180ms ease;
}
</style>
