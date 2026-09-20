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
        <span v-if="store.uploading || store.seeding">Subiendo y analizando… no cerrés esta pestaña.</span>
        <span v-else>Elegí el archivo o arrastralo acá</span>
      </label>
      <p class="mt-2 text-[11px] text-zinc-600">Al subirlo se encola el análisis automáticamente.</p>
    </div>
    <div class="mt-6">
      <label class="mb-2 block text-xs uppercase tracking-widest text-zinc-500">Elegí un libro ya analizado</label>
      <select v-model="store.selectedBook" :disabled="store.seeding || store.uploading" class="w-full rounded-lg border border-zinc-700 bg-zinc-900 p-3 text-sm">
        <option v-for="b in store.books" :key="b.id" :value="b">{{ b.titulo }}</option>
      </select>
      <button class="elevated-button mt-4 w-full" :disabled="store.seeding || store.uploading || !store.selectedBook" @click="seed(store.selectedBook)">
        {{ store.seeding ? "Generando ideas…" : "Generar o regenerar →" }}
      </button>
      <p v-if="store.seeding || store.uploading" class="mt-3 flex items-center justify-center gap-2 text-center text-xs text-zinc-400">
        <span class="size-1.5 animate-pulse rounded-full bg-amber-400"></span>
        {{ store.seedingMessage || "Subiendo y analizando…" }}
      </p>
      <div v-if="store.seeding && store.seedingProgress" class="mx-auto mt-2 h-1 w-48 overflow-hidden rounded bg-zinc-800">
        <div class="h-full rounded bg-amber-400 transition-all" :style="{ width: store.seedingProgress + '%' }"></div>
      </div>
      <p v-if="store.seeding" class="mt-2 text-center text-[10px] text-zinc-600">
        Análisis completo del libro + web research: puede tardar un par de minutos.
      </p>
    </div>
  </div>
</template>
<script setup>
import { ref } from "vue"
import { onMounted } from "vue"
import { useStudioStore } from "../stores/studio"
const store = useStudioStore(), pending = ref(false)
const modelLabel = import.meta.env.VITE_MODEL_LABEL || "llama3.2:3b"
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
