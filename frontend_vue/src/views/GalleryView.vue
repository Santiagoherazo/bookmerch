<template>
  <div>
    <header class="mb-2 flex items-baseline justify-between">
      <div>
        <p class="text-xs uppercase tracking-widest text-zinc-400">Ideas para</p>
        <h1 class="mt-1 text-2xl font-black">{{ store.selectedBook?.titulo }}</h1>
      </div>
      <div class="flex items-center gap-3">
        <span v-if="headerCounts.total" class="rounded bg-zinc-800/80 px-2 py-1 text-xs text-zinc-400" :aria-label="`Feedback del libro: ${headerCounts.like} buenas, ${headerCounts.dislike} malas`">
          👍 {{ headerCounts.like }} · 👎 {{ headerCounts.dislike }}
        </span>
        <button class="btn btn-ghost btn-sm" :disabled="store.seeding || store.loading" @click="moreIdeas()">
          <span v-if="store.seeding" class="size-1.5 animate-pulse rounded-full bg-amber-400"></span>
          {{ store.seeding ? 'Generando…' : 'Más ideas ✚' }}
        </button>
      </div>
    </header>
    <p class="mb-6 text-xs text-zinc-400">{{ store.selectedBook?.autor }} · {{ store.selectedBook?.genero }}</p>
    <p v-if="store.error" class="mb-5 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">{{ store.error }}</p>

    <div v-if="store.seeding" class="card mb-5 flex items-center gap-3 px-5 py-3">
      <span class="size-2 animate-pulse rounded-full bg-amber-400"></span>
      <div class="min-w-0 flex-1">
        <p class="text-sm font-semibold text-amber-300">{{ store.seedingMessage }}</p>
        <p v-if="store.seedingProgress" class="text-xs text-zinc-400">{{ store.seedingStatus }} — {{ store.seedingProgress }}%</p>
      </div>
    </div>

    <div v-if="store.loading" class="py-16 text-center text-sm text-zinc-400">Abriendo el estudio…</div>
    <div v-else class="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
      <article v-for="(idea, i) in store.ideas" :key="`${i}-${idea.nombre}`" class="design-tile group cursor-pointer" @click="open(idea)">
        <div class="relative flex aspect-square items-center justify-center overflow-hidden rounded-lg bg-zinc-900 p-5">
          <div class="absolute inset-0 bg-gradient-to-br from-zinc-800 to-black opacity-50"></div>
          <div class="relative z-10 text-center">
            <span class="mb-2 inline-block rounded bg-zinc-800/90 px-2 py-0.5 text-xs uppercase tracking-widest text-amber-300">{{ idea.tipo }}</span>
            <p class="text-sm leading-snug text-zinc-300">{{ idea.elemento_central }}</p>
          </div>

          <div class="absolute left-3 top-3 z-20 flex max-w-[calc(100%-6rem)] flex-col items-start gap-1">
            <span v-if="criteria[i]?.idea_score != null" class="rounded px-2 py-0.5 text-xs font-black tracking-wide shadow"
              :class="scoreClass(criteria[i].idea_score)"
              :title="scoreTitle(criteria[i])"
              :aria-label="scoreLabel(criteria[i])">{{ scoreText(criteria[i].idea_score) }}</span>

            <span v-if="(idea.paleta||[]).length" class="flex max-w-full items-center gap-1 rounded bg-zinc-900/80 px-1.5 py-0.5"
              :title="paletaTitle(idea)" :aria-label="paletaTitle(idea)">
              <span v-for="c in (idea.paleta||[]).slice(0, 3)" :key="c"
                class="size-2.5 rounded-full border border-white/20" :style="{ background: c }"></span>
              <span v-if="(idea.paleta||[]).length > 3" class="text-xs text-zinc-400">+{{ (idea.paleta||[]).length - 3 }}</span>
              <span class="text-xs uppercase tracking-widest text-zinc-400">Pantone</span>
            </span>

            <span v-if="anguloOf(idea, i)" class="max-w-full truncate rounded bg-violet-500/90 px-1.5 py-0.5 text-xs font-semibold uppercase tracking-wider text-white"
              :title="anguloOf(idea, i)" :aria-label="`Ángulo de la idea: ${anguloOf(idea, i)}`">{{ anguloOf(idea, i) }}</span>

            <span v-if="criteria[i]?.parroting_bloqueado" class="rounded bg-red-500/90 px-1.5 py-0.5 text-xs font-bold uppercase tracking-widest text-white"
              title="Idea descartada por parecerse demasiado a otra ya explorada"
              aria-label="Idea repetida: bloqueada por similitud con otra ya explorada">repetida</span>
          </div>

          <span v-if="idea.variacion" class="absolute right-3 top-3 z-20 rounded bg-violet-500/90 px-1.5 py-0.5 text-xs font-bold uppercase tracking-widest text-white">Variación</span>
          <button v-if="!store.seeding" class="absolute bottom-3 right-3 z-20 rounded bg-zinc-800/90 px-2 py-1 text-xs uppercase tracking-widest text-zinc-300 hover:text-amber-300"
            @click.stop="vary(idea, i)">Variaciones ⇄</button>

          <div class="absolute bottom-2 left-2 z-20 flex items-center gap-1" @click.stop>
            <button :disabled="feedbackBusy[keyOf(i)]" @click="feedback(i, 'like')"
              :aria-pressed="feedbackState(i, 'like')"
              :aria-label="feedbackState(i, 'like') ? 'Ya votaste esta idea como buena' : 'Votar idea como buena'"
              :title="feedbackState(i, 'like') ? 'Te gusta esta idea' : 'Marcar como buena'"
              class="grid h-10 min-w-10 place-items-center rounded text-base leading-none transition hover:scale-105 disabled:opacity-40"
              :class="feedbackState(i, 'like') ? 'bg-emerald-500/90 text-black' : 'bg-zinc-800/90 text-zinc-300 hover:text-emerald-300'">👍</button>
            <button :disabled="feedbackBusy[keyOf(i)]" @click="feedback(i, 'dislike')"
              :aria-pressed="feedbackState(i, 'dislike')"
              :aria-label="feedbackState(i, 'dislike') ? 'Ya votaste esta idea como mala' : 'Votar idea como mala'"
              :title="feedbackState(i, 'dislike') ? 'No te gusta esta idea' : 'Marcar como mala'"
              class="grid h-10 min-w-10 place-items-center rounded text-base leading-none transition hover:scale-105 disabled:opacity-40"
              :class="feedbackState(i, 'dislike') ? 'bg-red-500/90 text-black' : 'bg-zinc-800/90 text-zinc-300 hover:text-red-300'">👎</button>
          </div>
        </div>
        <div class="mt-3">
          <h3 class="text-sm font-bold leading-tight">{{ idea.nombre }}</h3>
          <p class="mt-1 line-clamp-2 text-xs leading-relaxed text-zinc-400">{{ idea.descripcion }}</p>
          <p class="mt-3 text-xs text-zinc-400">Abrir en Studio →</p>
        </div>
      </article>
    </div>
    <div v-if="!store.loading && !store.ideas.length" class="empty-state">
      <strong>Este libro todavía no tiene ideas</strong>
      Volvé a la sección de generación para encargar la primera tanda.
    </div>
  </div>
</template>
<script setup>
import { ref, computed, watch } from "vue"
import { useRoute, useRouter } from "vue-router"
import { useStudioStore } from "../stores/studio"
import { api } from "../services/api"
const store = useStudioStore(), route = useRoute(), router = useRouter()

const bookParam = () => route.params.bookId ?? route.params.id
watch(() => bookParam(), (id) => { if (id) store.openGallery(id) }, { immediate: true })

// --- FASE 1 (v2): scoring por idea_index + feedback de sesión ---
const criteria = ref({})
const feedbackBusy = ref({})
const keyOf = (i) => `${store.selectedBookId}:${i}`

const loadCriteria = async (bookId) => {
  if (!bookId) return
  criteria.value = await api.getIdeaCriteria(bookId) || {}
}

watch([() => bookParam(), () => store.selectedBookId, () => store.ideas.length], async ([p, sel]) => {
  if (p && sel && store.ideas.length) {
    await loadCriteria(sel)
    await store.loadFeedbackCounts(sel)
  }
}, { immediate: true })

// Ángulos canónicos (brain-v2 §2.1 — backend/api/schemas/brief.py ANGULOS_BRAIN_V2).
const CANONICAL_ANGULOS = [
  'OBJETO_COTIDIANO→EMBLEMA',
  'ANACRONISMO',
  'METAFORA_MATERIAL',
  'CONTRASTE_ESCALA',
  'SUBVERSION_CLICHE',
  'FIGURA_OCULTA',
  'BIFURCACION_TEMPORAL',
  'MICRO_EXTRAÑO',
]
// D-F2-3: pill violeta SOLO con etiqueta canónica; "SIN_ANGULO"/""/no canónicas → ''.
const canonicalAngulo = (v) =>
  typeof v === 'string' && CANONICAL_ANGULOS.includes(v.trim()) ? v.trim() : ''

const anguloOf = (idea, i) =>
  canonicalAngulo(criteria.value[i]?.angulo) || canonicalAngulo(idea.angulo)

const pct = (v) => {
  if (v == null || Number.isNaN(Number(v))) return 'n/d'
  const n = Number(v)
  return ((n <= 1 && n >= 0) ? Math.round(n * 100) + '%' : Math.round(n))
}
const scoreText = (s) => Number.isNaN(Number(s)) ? '—' : String(pct(s))
// F1.5 token: <0.35 → zinc (rojo reservado a bloqueos/errores)
const scoreClass = (s) => {
  const n = Number(s)
  if (Number.isNaN(n)) return 'bg-zinc-700 text-zinc-300'
  if (n >= 0.55) return 'bg-emerald-500 text-black'
  if (n >= 0.35) return 'bg-amber-400 text-black'
  return 'bg-zinc-700/80 text-zinc-100 shadow-none border border-zinc-500/60'
}
const scoreTitle = (c) => {
  return `Idea score: ${pct(c.idea_score)} — creatividad ${pct(c.creatividad)} · cumplimiento ${pct(c.cumplimiento)}`
}
const scoreLabel = (c) => {
  const reglas = c?.reglas ? `, reglas ${Object.entries(c.reglas || {}).filter(([, v]) => v).length}/8` : ''
  return `Idea score ${pct(c.idea_score)}: creatividad ${pct(c.creatividad)}, cumplimiento ${pct(c.cumplimiento)}${reglas}`
}
const paletaTitle = (idea) => `Paleta sugerida: ${(idea.paleta || []).join(', ') || 'sin colores'}`

const feedbackState = (i, action) => store.ideaFeedback[keyOf(i)] === action
const headerCounts = computed(() => {
  const c = store.feedbackCounts[store.selectedBookId] || {}
  const like = Number(c.like) || 0
  const dislike = Number(c.dislike) || 0
  return { like, dislike, total: like + dislike }
})

const feedback = async (i, action) => {
  if (!store.selectedBookId || feedbackBusy.value[keyOf(i)]) return
  feedbackBusy.value = { ...feedbackBusy.value, [keyOf(i)]: true }
  try {
    await store.sendFeedback(store.selectedBookId, i, action)
  } catch (e) {
    console.warn('[v2] feedback no enviado:', e.message)
  } finally {
    feedbackBusy.value = { ...feedbackBusy.value, [keyOf(i)]: false }
  }
}

// --- Flujos existentes (NO alterados) ---
const open = (idea) => { store.selectIdea(idea); router.push({ name: "studio" }) }
const moreIdeas = async () => {
  try { await store.loadMoreIdeas(store.selectedBookId) }
  catch { /* error ya en store.error */ }
}
const vary = async (idea, i) => {
  const n = window.prompt(`¿Cuántas variaciones de «${idea.nombre}»? (1-5)`, '3')
  // Cancelar el prompt devolvía null → parseInt(null) es NaN → NaN || 3 → 3, así
  // que "Cancelar" encendía la GPU y generaba 3 variaciones de todos modos.
  if (n === null) return
  const parsed = parseInt(n, 10)
  const count = Math.max(1, Math.min(5, Number.isNaN(parsed) ? 3 : parsed))
  try { await store.generateVariations(store.selectedBookId, i, count) }
  catch { /* error ya en store.error */ }
}
</script>