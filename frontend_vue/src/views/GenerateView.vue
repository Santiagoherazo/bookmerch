<template>
  <div class="mx-auto max-w-xl">
    <header class="mb-8">
      <h1 class="text-2xl font-black tracking-tight">Generar ideas</h1>
      <p class="mt-2 text-sm text-zinc-400">Subí un libro en PDF. MAD WAYS lo lee entero, extrae su esencia y genera 15 ideas de merch de colección.</p>
    </header>
    <p v-if="store.error" class="mb-5 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">{{ store.error }}</p>
    <div class="rounded-xl border border-dashed border-zinc-700 bg-zinc-900/40 p-8 text-center">
      <template v-if="!pending">
        <p class="text-sm text-zinc-400">Analizando texto del libro con {{ modelLabel }}… no cerrés esta pestaña.</p>
        <p class="mt-1 text-[10px] text-zinc-600">Lectura multi-fragmento · extracción narrativa · ventana 12k ctx</p>
        <div class="mx-auto mt-4 h-1 w-48 overflow-hidden rounded bg-zinc-800"><div class="h-full w-1/3 animate-pulse rounded bg-amber-400"></div></div>
      </template>
      <template v-else>
        <p class="text-lg font-bold text-amber-300">¡Libro analizado!</p>
        <p class="mt-1 text-sm text-zinc-400">{{ store.selectedBook?.titulo }}</p>
        <RouterLink :to="`/gallery/${store.selectedBook?.id}`" class="elevated-button mt-5 inline-block">Abrir en el estudio →</RouterLink>
      </template>
    </div>
    <div class="mt-6 rounded-xl border border-zinc-700 bg-zinc-900/40 p-5">
      <label class="mb-2 block text-xs uppercase tracking-widest text-zinc-500">Subir nuevo libro (PDF o TXT)</label>
      <label class="flex cursor-pointer items-center justify-center rounded-lg border border-dashed border-zinc-600 bg-zinc-900/60 px-4 py-6 text-center text-sm text-zinc-400 hover:border-amber-400 hover:text-amber-300 transition-colors">
        <input type="file" accept=".pdf,.txt" class="hidden" :disabled="store.uploading || store.seeding" @change="onFile" />
        <span v-if="store.uploading">Subiendo el archivo…</span>
        <span v-else-if="store.seeding">Analizando…</span>
        <span v-else>Elegí el archivo o arrastralo acá</span>
      </label>
      <p class="mt-2 text-[11px] text-zinc-600">Al subirlo se encola el análisis automáticamente.</p>

      <!-- Barra unificada de SUBIDA + ANÁLISIS.
           Antes la barra sólo existía durante el análisis y la subida era un
           texto suelto ("Subiendo… no cerrés esta pestaña"): para un PDF de
           76 MB eso es idéntico a verse colgado, que es justo lo que pasaba. -->
      <div v-if="store.uploading || store.seeding" class="mt-4 rounded-lg border border-zinc-700 bg-zinc-900/60 p-4">
        <div class="flex items-baseline justify-between gap-3">
          <span class="text-xs text-zinc-300">
            {{ store.uploading ? "Subiendo archivo" : (store.seedingMessage || "Procesando…") }}
          </span>
          <span class="font-mono text-xs tabular-nums text-amber-400">{{ barPct }}%</span>
        </div>
        <div class="mt-2 h-2 w-full overflow-hidden rounded-full bg-zinc-800">
          <div class="h-full rounded-full bg-amber-400 transition-all duration-300 ease-out"
               :style="{ width: barPct + '%' }"></div>
        </div>
        <p class="mt-2 text-[11px] text-zinc-500">{{ barDetail }}</p>
      </div>
    </div>
    <div class="mt-6">
      <label class="mb-2 block text-xs uppercase tracking-widest text-zinc-500">Elegí un libro ya analizado</label>
      <select v-model="store.selectedBook" :disabled="store.seeding || store.uploading" class="w-full rounded-lg border border-zinc-700 bg-zinc-900 p-3 text-sm">
        <option v-for="b in store.books" :key="b.id" :value="b">{{ b.titulo }}</option>
      </select>
      <button class="elevated-button mt-4 w-full" :disabled="store.seeding || store.uploading || !store.selectedBook" @click="seed(store.selectedBook)">
        {{ store.seeding ? "Generando ideas…" : "Generar o regenerar →" }}
      </button>
      <p v-if="store.seeding" class="mt-2 text-center text-[10px] text-zinc-600">
        Análisis completo del libro + web research. Un libro largo (200+ páginas) puede tardar
        bastante más que un minuto: la barra sigue avanzando, podés cambiar de pestaña.
      </p>
    </div>
  </div>
</template>
<script setup>
import { ref, computed } from "vue"
import { onMounted } from "vue"
import { useStudioStore } from "../stores/studio"
const store = useStudioStore(), pending = ref(false)
const modelLabel = import.meta.env.VITE_MODEL_LABEL || "llama3.2:3b"

// Porcentaje unificado: durante la subida manda el progreso de bytes del XHR;
// después, el progreso de fase que reporta el backend.
const barPct = computed(() =>
  store.uploading ? (store.uploadProgress || 0) : (store.seedingProgress || 0),
)
const barDetail = computed(() => {
  if (store.uploading) {
    const mb = (b) => (b / 1048576).toFixed(1)
    if (store.uploadTotal) return `${mb(store.uploadLoaded)} / ${mb(store.uploadTotal)} MB enviados`
    return "Enviando el archivo al servidor…"
  }
  return store.seedingStatus
    ? `Fase: ${store.seedingStatus}`
    : "Esperando a que el servidor tome el trabajo…"
})
onMounted(() => store.loadBooks())
const seed = async (b) => {
  store.selectedBook = b; await store.seedIdeas(b.id)
  pending.value = !store.error
}
const onFile = async (e) => {
  const file = e.target.files?.[0]
  if (!file) return
  try {
    await store.uploadBook(file)
    const b = store.selectedBook
    if (b) { await seed(b) }
    else { store.error = 'El libro se subió pero no se pudo seleccionar.' }
  } catch { /* error ya en store.error */ }
  e.target.value = ''
}
</script>
