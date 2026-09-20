<template>
  <div>
    <header class="mb-2 flex items-baseline justify-between">
      <div>
        <p class="text-[11px] uppercase tracking-widest text-zinc-500">Ideas para</p>
        <h1 class="mt-1 text-2xl font-black">{{ store.selectedBook?.titulo }}</h1>
      </div>
      <div class="flex items-center gap-2">
        <button class="btn btn-ghost btn-sm" :disabled="store.seeding || store.loading" @click="moreIdeas()">
          <span v-if="store.seeding" class="size-1.5 animate-pulse rounded-full bg-amber-400"></span>
          {{ store.seeding ? 'Generando…' : 'Más ideas ✚' }}
        </button>
        <RouterLink to="/generate" class="elevated-button hidden sm:inline-block">Generar más ✦</RouterLink>
      </div>
    </header>
    <p class="mb-6 text-xs text-zinc-500">{{ store.selectedBook?.autor }} · {{ store.selectedBook?.genero }}</p>
    <p v-if="store.error" class="mb-5 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">{{ store.error }}</p>

    <div v-if="store.seeding" class="card mb-5 flex items-center gap-3 px-5 py-3">
      <span class="size-2 animate-pulse rounded-full bg-amber-400"></span>
      <div class="min-w-0 flex-1">
        <p class="text-sm font-semibold text-amber-300">{{ store.seedingMessage }}</p>
        <p v-if="store.seedingProgress" class="text-[11px] text-zinc-500">{{ store.seedingStatus }} — {{ store.seedingProgress }}%</p>
      </div>
    </div>

    <div v-if="store.loading" class="py-16 text-center text-sm text-zinc-500">Abriendo el estudio…</div>
    <div v-else class="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
      <article v-for="(idea, i) in store.ideas" :key="i" class="design-tile group cursor-pointer" @click="open(idea)">
        <div class="relative flex aspect-square items-center justify-center overflow-hidden rounded-lg bg-zinc-900 p-5">
          <div class="absolute inset-0 bg-gradient-to-br from-zinc-800 to-black opacity-50"></div>
          <div class="relative z-10 text-center">
            <span class="mb-2 inline-block rounded bg-zinc-800/90 px-2 py-0.5 text-[10px] uppercase tracking-widest text-amber-300">{{ idea.tipo }}</span>
            <p class="text-sm leading-snug text-zinc-300">{{ idea.elemento_central }}</p>
          </div>
          <span v-if="(idea.paleta||[]).length" class="absolute left-3 top-3 flex items-center gap-1 text-[10px] text-zinc-400">
            <span class="size-3 rounded-full border border-white/20" :style="{ background: idea.paleta[0] }"></span>Pantone
          </span>
          <span v-if="idea.variacion" class="absolute right-3 top-3 rounded bg-violet-500/90 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-widest text-white">Variación</span>
          <button v-if="!store.seeding" class="absolute bottom-3 right-3 z-20 rounded bg-zinc-800/90 px-2 py-1 text-[10px] uppercase tracking-widest text-zinc-300 hover:text-amber-300"
            @click.stop="vary(idea, i)">Variaciones ⇄</button>
        </div>
        <div class="mt-3">
          <h3 class="text-sm font-bold leading-tight">{{ idea.nombre }}</h3>
          <p class="mt-1 line-clamp-2 text-xs leading-relaxed text-zinc-400">{{ idea.descripcion }}</p>
          <p class="mt-3 text-[10px] text-zinc-600">Abrir en Studio →</p>
        </div>
      </article>
    </div>
    <p v-if="!store.loading && !store.ideas.length" class="py-12 text-center text-sm text-zinc-600">
      Este libro todavía no tiene ideas. Generá la primera tanda.
    </p>
  </div>
</template>
<script setup>
import { watch } from "vue"
import { useRoute, useRouter } from "vue-router"
import { useStudioStore } from "../stores/studio"
const store = useStudioStore(), route = useRoute(), router = useRouter()
watch(() => route.params.bookId ?? route.params.id, (id) => { if (id) store.openGallery(id) }, { immediate: true })
const open = (idea) => { store.selectIdea(idea); router.push({ name: "studio" }) }
const moreIdeas = async () => {
  try { await store.loadMoreIdeas(store.selectedBookId) }
  catch { /* error ya en store.error */ }
}
const vary = async (idea, i) => {
  const n = window.prompt(`¿Cuántas variaciones de «${idea.nombre}»? (1-5)`, '3')
  const count = Math.max(1, Math.min(5, parseInt(n, 10) || 3))
  try { await store.generateVariations(store.selectedBookId, i, count) }
  catch { /* error ya en store.error */ }
}
</script>