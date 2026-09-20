<template>
  <div class="mx-auto max-w-4xl">
    <header class="mb-8 flex items-baseline justify-between">
      <h1 class="text-2xl font-black">Historial de generación</h1>
      <span v-if="store.hasActiveDesigns" class="flex items-center gap-2 text-xs text-amber-300">
        <span class="size-1.5 animate-pulse rounded-full bg-amber-400"></span>Jobs activos — actualizando
      </span>
    </header>
    <p v-if="store.error" class="mb-5 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">{{ store.error }}</p>
    <div v-if="store.loading" class="py-16 text-center text-sm text-zinc-500">Cargando…</div>
    <div v-else class="overflow-hidden rounded-xl border border-zinc-800">
      <table class="w-full text-left text-sm">
        <thead class="bg-zinc-900 text-[10px] uppercase tracking-widest text-zinc-400">
          <tr><th class="px-4 py-3">Diseño</th><th class="px-4 py-3">Libro</th><th class="px-4 py-3">Estado</th><th class="px-4 py-3">Idea</th><th class="px-4 py-3 text-right">Acciones</th></tr>
        </thead>
        <tbody class="divide-y divide-zinc-800">
          <tr v-for="job in store.jobs" :key="job.id" class="hover:bg-zinc-900/40">
            <td class="px-4 py-3">
              <div class="flex items-center gap-3">
                <img v-if="job.image_url" :src="job.image_url" :alt="job.idea_nombre"
                  class="size-12 shrink-0 rounded-lg border border-zinc-700 object-cover" loading="lazy" />
                <span v-else class="flex size-12 shrink-0 items-center justify-center rounded-lg border border-zinc-800 bg-zinc-900/70 text-[9px] uppercase tracking-widest text-zinc-600">
                  {{ job.status === 'error' ? 'falló' : 'sin img' }}
                </span>
                <div class="min-w-0">
                  <p class="max-w-[160px] truncate text-xs font-semibold">{{ job.design_id?.slice(0, 12) || job.id.slice(0, 12) }}</p>
                  <p class="text-[10px] text-zinc-600">{{ job.error || '—' }}</p>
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
            <td class="max-w-[140px] truncate px-4 py-3 text-xs text-zinc-500">{{ job.idea_nombre || job.idea_tipo || "—" }}</td>
            <td class="px-4 py-3">
              <div class="flex items-center justify-end gap-1.5">
                <button class="btn btn-ghost btn-sm" @click="view(job)">Ver</button>
                <button class="btn btn-sm border border-red-900/50 text-red-400 hover:bg-red-950/40" @click="del(job)">Eliminar</button>
              </div>
            </td>
          </tr>
          <tr v-if="!store.jobs.length"><td colspan="5" class="px-4 py-10 text-center text-sm text-zinc-600">Sin jobs todavía.</td></tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
<script setup>
import { onMounted, onUnmounted } from "vue"
import { useRouter } from "vue-router"
import { useStudioStore, designPhaseLabel } from "../stores/studio"
const store = useStudioStore(), router = useRouter()
const ACTIVE = ['queued', 'refining_prompt', 'generating', 'processing', 'awaiting_approval']
const phaseLabel = (s) => designPhaseLabel(s)
const active = (j) => ACTIVE.includes(j.status)
const done = (j) => j.status === 'done' || j.status === 'completed' || j.status === 'awaiting_approval'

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