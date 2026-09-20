<template>
  <div>
    <header class="mb-8">
      <h1 class="text-3xl font-black tracking-tight">Biblioteca</h1>
      <p class="mt-2 text-sm text-zinc-400">Todos los libros analizados por el motor de ideas MAD WAYS.</p>
      <RouterLink to="/generate" class="elevated-button mt-6 mb-1 inline-block">+ Generar ideas para un libro</RouterLink>
    </header>
    <p v-if="store.error" class="mb-5 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">{{ store.error }}</p>

    <div class="mb-8 grid gap-5 lg:grid-cols-2">
      <section class="card overflow-hidden">
        <div class="flex items-center justify-between border-b border-zinc-800 px-5 py-3">
          <span class="text-[10px] uppercase tracking-widest text-amber-300">Estado del sistema</span>
          <button class="text-xs text-zinc-500 hover:text-zinc-300" @click="refreshSystem()">Refrescar ⟳</button>
        </div>
        <div class="space-y-3 px-5 py-4" v-if="store.system">
          <div class="flex items-center justify-between text-sm">
            <span class="text-zinc-400">Pipeline (setup)</span>
            <span class="inline-flex items-center gap-1.5 text-xs font-semibold"
              :class="store.system.setup?.ready ? 'text-emerald-400' : 'text-amber-300'">
              <span class="size-1.5 rounded-full" :class="store.system.setup?.ready ? 'bg-emerald-400' : 'bg-amber-300 animate-pulse'"></span>
              {{ store.system.setup?.ready ? 'Listo — fase ' + (store.system.setup?.phase || 'complete') : 'Incompleto' }}
            </span>
          </div>
          <div class="flex items-center justify-between text-sm">
            <span class="text-zinc-400">Flux</span>
            <span class="text-xs font-semibold" :class="store.system.flux?.ok ? 'text-emerald-400' : 'text-red-400'">
              {{ store.system.flux?.ok ? 'online' : 'offline' }}
              <template v-if="store.system.flux?.vram_total_mb"> · {{ gb(store.system.flux.vram_free_mb) }} / {{ gb(store.system.flux.vram_total_mb) }} GB VRAM</template>
            </span>
          </div>
          <div class="flex items-center justify-between text-sm">
            <span class="text-zinc-400">LLM (modo activo)</span>
            <span class="flex items-center gap-1.5">
              <span class="inline-flex items-center gap-1.5 text-xs font-bold"
                :class="store.system.llm?.active_mode === 'local' ? 'text-emerald-400' : 'text-violet-400'">
                <span class="size-1.5 rounded-full"
                  :class="store.system.llm?.active_mode === 'local' ? 'bg-emerald-400' : 'bg-violet-400'"></span>
                {{ store.system.llm?.active_mode || 'unknown' }}
              </span>
              <span class="flex gap-1">
                <button @click="switchMode('local')" :disabled="switching"
                  class="rounded px-2 py-0.5 text-[10px] uppercase tracking-widest"
                  :class="store.system.llm?.active_mode === 'local' ? 'bg-amber-400 text-black' : 'bg-zinc-800 text-zinc-400 hover:text-zinc-200'">Local</button>
                <button @click="switchMode('remote')" :disabled="switching"
                  class="rounded px-2 py-0.5 text-[10px] uppercase tracking-widest"
                  :class="store.system.llm?.active_mode === 'remote' ? 'bg-amber-400 text-black' : 'bg-zinc-800 text-zinc-400 hover:text-zinc-200'">Remoto</button>
              </span>
            </span>
          </div>
          <p class="text-[11px] text-zinc-600">
            Local (Ollama: {{ store.system.llm?.local?.models?.length || 0 }} modelos) ·
            Remoto (Gemini: {{ store.system.llm?.remote?.online ? 'sí' : 'no' }})
          </p>
          <div v-if="store.system.vram" class="flex items-center justify-between text-sm">
            <span class="text-zinc-400">GPU / VRAM</span>
            <span class="text-xs font-semibold text-zinc-300">
              {{ gb(store.system.vram.vram_free_mb) }} / {{ gb(store.system.vram.vram_total_mb) }} GB libres
            </span>
          </div>
        </div>
        <div v-else class="px-5 py-6 text-center text-xs text-zinc-600">—</div>
      </section>

      <section class="card overflow-hidden">
        <div class="flex items-center justify-between border-b border-zinc-800 px-5 py-3">
          <span class="text-[10px] uppercase tracking-widest text-amber-300">Cola de generación (GPU)</span>
          <div class="flex items-center gap-2">
            <button class="text-xs text-zinc-500 hover:text-zinc-300" @click="refreshQueue()">Refrescar ⟳</button>
            <button class="text-xs text-red-400 hover:text-red-300" @click="clearQueue()">Vaciar cola</button>
          </div>
        </div>
        <div v-if="store.gpuQueue" class="px-5 py-4">
          <div class="mb-3 flex flex-wrap items-center gap-4 text-xs text-zinc-400">
            <span class="inline-flex items-center gap-1.5"
              :class="store.gpuQueue.gpu_status === 'busy' ? 'text-amber-300' : 'text-emerald-400'">
              <span class="size-1.5 rounded-full" :class="store.gpuQueue.gpu_status === 'busy' ? 'bg-amber-300 animate-pulse' : 'bg-emerald-400'"></span>
              GPU: {{ store.gpuQueue.gpu_status }} ({{ store.gpuQueue.gpu_owner || '—' }})
            </span>
            <span>{{ store.gpuQueue.pending_count ?? 0 }} pendientes</span>
            <span>{{ store.gpuQueue.active ? '1 en proceso' : 'nadie procesando' }}</span>
          </div>
          <div v-if="store.gpuQueue.active" class="mb-3 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2">
            <p class="truncate text-xs text-amber-200">
              <span class="mr-2 size-1.5 inline-block animate-pulse rounded-full bg-amber-400"></span>
              {{ displayJob(store.gpuQueue.active) }}
            </p>
          </div>
          <ul v-if="(store.gpuQueue.pending || []).length" class="divide-y divide-zinc-800 text-xs">
            <li v-for="job in store.gpuQueue.pending" :key="job.id"
              class="flex items-center justify-between gap-2 py-2">
              <span class="min-w-0 truncate text-zinc-400">{{ displayJob(job) }}</span>
              <button class="shrink-0 rounded px-1.5 py-0.5 text-[10px] text-red-400 hover:bg-red-950/40" @click="removeJob(job.id)">quitar</button>
            </li>
          </ul>
          <p v-else class="text-xs text-zinc-600">Cola vacía.</p>
        </div>
        <div v-else class="px-5 py-6 text-center text-xs text-zinc-600">—</div>
      </section>
    </div>

    <div v-if="store.loading" class="py-16 text-center text-sm text-zinc-500">Cargando biblioteca…</div>
    <div v-else class="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
      <article v-for="book in store.books" :key="book.id" class="design-tile group cursor-pointer" @click="go(book)">
        <div class="relative flex aspect-[3/4] items-center justify-center overflow-hidden rounded-lg bg-zinc-900 p-6">
          <div class="absolute inset-0 bg-gradient-to-br from-zinc-800 via-zinc-900 to-black opacity-60"></div>
          <div class="relative text-center">
            <span class="mb-3 inline-block rounded-full border border-amber-400/30 bg-amber-400/10 px-3 py-1 text-[10px] uppercase tracking-widest text-amber-300">{{ book.genero }}</span>
            <h2 class="text-lg font-bold leading-tight">{{ book.titulo }}</h2>
            <p class="mt-1 text-xs text-zinc-400">{{ book.autor }}</p>
          </div>
          <span class="absolute bottom-3 right-3 text-[10px] text-zinc-500">{{ book.status }}</span>
        </div>
        <div class="mt-2 flex items-center justify-between text-xs text-zinc-500">
          <span class="group-hover:text-amber-300">Ver ideas en estudio →</span>
          <span class="rounded bg-zinc-800 px-2 py-0.5 text-[10px]">{{ book.ideas_count ?? 0 }} ideas</span>
        </div>
      </article>
    </div>
    <p v-if="!store.loading && !store.books.length" class="py-12 text-center text-sm text-zinc-600">
      Todavía no hay libros analizados. Comenzá subiendo el primer PDF.
    </p>
  </div>
</template>
<script setup>
import { onMounted, onUnmounted, ref } from "vue"
import { useRouter } from "vue-router"
import { useStudioStore } from "../stores/studio"
const store = useStudioStore(), router = useRouter()
const switching = ref(false)

const gb = (mb) => (mb ? (mb / 1024).toFixed(1) : '0')
const displayJob = (j) => {
  const label = j?.job_type === 'generate' ? 'generate' : (j?.job_type || 'job')
  const desc = j?.description || j?.idea_nombre || j?.book_title || ''
  return `#${(j?.sequence ?? '').toString().slice(0, 6) || ''} ${label} — ${desc}`.trim()
}

const refreshSystem = async () => { switching.value = false; await store.loadSystemStatus().catch(() => {}) }
const refreshQueue = async () => { await store.loadGpuQueue() }
const switchMode = async (mode) => {
  switching.value = true
  try { await store.switchLlmMode(mode) } catch { /* error en store.error */ }
  switching.value = false
}
const clearQueue = async () => {
  const r = await store.clearGpuQueue()
  if (r?.jobs_removed) store.error = `${r.jobs_removed} job(s) removidos de la cola`
}
const removeJob = async (id) => { await store.removeGpuQueueJob(id) }
const go = (b) => { store.selectedBook = b; router.push(`/gallery/${b.id}`) }

let timer = null
onMounted(() => {
  store.loadBooks()
  refreshSystem()
  refreshQueue()
  timer = setInterval(() => { refreshSystem(); refreshQueue() }, 15000)
})
onUnmounted(() => clearInterval(timer))
</script>