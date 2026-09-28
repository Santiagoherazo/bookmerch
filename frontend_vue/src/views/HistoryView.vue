<template>
  <div class="mx-auto max-w-4xl">
    <header class="mb-6 flex flex-col gap-2 sm:mb-8 sm:flex-row sm:items-baseline sm:justify-between">
      <h1 class="text-xl font-black sm:text-2xl">Historial de generación</h1>
      <span v-if="store.hasActiveDesigns" class="flex items-center gap-2 text-xs text-amber-300">
        <span class="size-1.5 animate-pulse rounded-full bg-amber-400"></span>Jobs activos — actualizando
      </span>
    </header>
    <p v-if="store.error" class="mb-5 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">{{ store.error }}</p>
    <div v-if="store.loading" class="py-16 text-center text-sm text-zinc-400">Cargando…</div>

    <div v-else-if="!store.jobs.length" class="empty-state">
      <strong>Todavía no generaste ningún diseño</strong>
      Cuando generes uno va a aparecer acá con su prompt y su imagen.
    </div>

    <!-- ══ MÓVIL (< md): tarjetas ══
         Antes había una sola tabla de 5 columnas (710px) dentro de un wrapper
         de 254px con overflow-hidden: 456px quedaban recortados, sin scroll y
         sin forma de verlos. En móvil la columna "Acciones" era
         completamente inalcanzable. Acá cada job es una tarjeta apilada. -->
    <template v-else>
    <ul class="flex flex-col gap-3 md:hidden">
      <li v-for="job in store.jobs" :key="job.id"
          class="rounded-xl border border-zinc-800 bg-zinc-900/60 p-3">
        <div class="flex items-start gap-3">
          <img v-if="job.image_url" :src="job.image_url" :alt="job.idea_nombre"
            class="size-14 shrink-0 rounded-lg border border-zinc-700 object-cover" loading="lazy" />
          <span v-else class="grid size-14 shrink-0 place-items-center rounded-lg border border-zinc-800 bg-zinc-900/70 text-center text-xs uppercase tracking-widest text-zinc-400">
            {{ job.status === 'error' ? 'falló' : 'sin img' }}
          </span>
          <div class="min-w-0 flex-1">
            <p class="truncate text-sm font-semibold">{{ job.design_id?.slice(0, 12) || job.id.slice(0, 12) }}</p>
            <span class="mt-1 inline-flex items-center gap-1.5 text-xs"
              :class="{ 'text-amber-300': active(job), 'text-emerald-400': done(job), 'text-red-400': job.status === 'error' || job.status === 'failed' }">
              <span class="size-1.5 rounded-full"
                :class="{ 'bg-amber-300 animate-pulse': active(job), 'bg-emerald-400': done(job), 'bg-red-400': job.status === 'error' || job.status === 'failed' }"></span>
              {{ phaseLabel(job.status) }}
            </span>
          </div>
        </div>

        <dl class="mt-3 grid grid-cols-[auto,1fr] gap-x-3 gap-y-1 text-xs">
          <dt class="text-zinc-400">Libro</dt>
          <dd class="min-w-0 truncate font-medium">{{ job.book_title || job.libro || '—' }}</dd>
          <dt class="text-zinc-400">Idea</dt>
          <dd class="min-w-0 truncate text-zinc-400">{{ job.idea_nombre || job.idea_tipo || '—' }}</dd>
          <template v-if="job.error">
            <dt class="text-zinc-400">Error</dt>
            <dd class="min-w-0 break-words text-red-400">{{ job.error }}</dd>
          </template>
        </dl>

        <div class="mt-3 flex gap-2">
          <button class="btn btn-ghost btn-sm flex-1" @click="view(job)">Ver</button>
          <button class="btn btn-sm flex-1 border border-red-900/50 text-red-400 hover:bg-red-950/40" @click="del(job)">Eliminar</button>
        </div>
      </li>
    </ul>

    <!-- ══ ≥ md: tabla ══
         .table-scroll en vez de overflow-hidden: si algo no entra, scrollea en
         vez de desaparecer. -->
    <div class="table-scroll hidden rounded-xl border border-zinc-800 md:block">
      <table class="w-full text-left text-sm">
        <thead class="bg-zinc-900 text-xs font-semibold uppercase tracking-widest text-zinc-400">
          <tr><th class="px-4 py-3">Diseño</th><th class="px-4 py-3">Libro</th><th class="px-4 py-3">Estado</th><th class="px-4 py-3">Idea</th><th class="px-4 py-3 text-right">Acciones</th></tr>
        </thead>
        <tbody class="divide-y divide-zinc-800">
          <tr v-for="job in store.jobs" :key="job.id" class="hover:bg-zinc-900/40">
            <td class="px-4 py-3">
              <div class="flex items-center gap-3">
                <img v-if="job.image_url" :src="job.image_url" :alt="job.idea_nombre"
                  class="size-12 shrink-0 rounded-lg border border-zinc-700 object-cover" loading="lazy" />
                <span v-else class="grid size-12 shrink-0 place-items-center rounded-lg border border-zinc-800 bg-zinc-900/70 text-center text-xs uppercase tracking-widest text-zinc-400">
                  {{ job.status === 'error' ? 'falló' : 'sin img' }}
                </span>
                <div class="min-w-0">
                  <p class="max-w-[160px] truncate text-xs font-semibold">{{ job.design_id?.slice(0, 12) || job.id.slice(0, 12) }}</p>
                  <p class="max-w-[160px] truncate text-xs" :class="job.error ? 'text-red-400/80' : 'text-zinc-400'">{{ job.error || '—' }}</p>
                </div>
              </div>
            </td>
            <td class="max-w-[140px] truncate px-4 py-3 font-semibold">{{ job.book_title || job.libro || "—" }}</td>
            <td class="px-4 py-3">
              <span class="inline-flex items-center gap-1.5 text-xs"
                :class="{ 'text-amber-300': active(job), 'text-emerald-400': done(job), 'text-red-400': job.status === 'error' || job.status === 'failed' }">
                <span class="size-1.5 rounded-full"
                  :class="{ 'bg-amber-300 animate-pulse': active(job), 'bg-emerald-400': done(job), 'bg-red-400': job.status === 'error' || job.status === 'failed' }"></span>
                {{ phaseLabel(job.status) }}
              </span>
            </td>
            <td class="max-w-[140px] truncate px-4 py-3 text-xs text-zinc-400">{{ job.idea_nombre || job.idea_tipo || "—" }}</td>
            <td class="px-4 py-3">
              <div class="flex items-center justify-end gap-1.5">
                <button class="btn btn-ghost btn-sm" @click="view(job)">Ver</button>
                <button class="btn btn-sm border border-red-900/50 text-red-400 hover:bg-red-950/40" @click="del(job)">Eliminar</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    </template>
  </div>
</template>
<script setup>
import { onMounted, onUnmounted } from "vue"
import { useRouter } from "vue-router"
import { useStudioStore, designPhaseLabel, DESIGN_INFLIGHT, DESIGN_TERMINAL } from "../stores/studio"
const store = useStudioStore(), router = useRouter()
// Las listas viven en el store (una sola fuente de verdad). Antes se copiaban
// acá y por eso un diseño 'awaiting_approval' —que es terminal pero NO está en
// vuelo— aparecía al mismo tiempo en "en curso" y en "terminados".
const phaseLabel = (s) => designPhaseLabel(s)
const active = (j) => DESIGN_INFLIGHT.includes(j.status)
const done = (j) => DESIGN_TERMINAL.includes(j.status) || j.status === 'completed'

const view = async (job) => {
  try {
    await store.viewDesign(job.id)
    router.push({ name: 'studio' })
  } catch { /* error ya en store.error */ }
}
const del = async (job) => {
  if (!window.confirm('¿Eliminar este diseño? No se puede deshacer.')) return
  try { await store.deleteDesign(job.id) }
  catch { /* error ya en store.error */ }
}

let timer = null
const refresh = () => { if (store.hasActiveDesigns) store.loadJobs() }
onMounted(() => {
  store.loadJobs()
  timer = setInterval(refresh, 5000)
})
onUnmounted(() => clearInterval(timer))
</script>
