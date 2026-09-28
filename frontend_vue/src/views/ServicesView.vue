<template>
  <div>
    <header class="mb-2"><h1 class="text-2xl font-black">Servicios de merchandising</h1></header>
    <p class="mb-8 text-sm text-zinc-400">Curaduría de estilos según el género real del libro analizado.</p>
    <p v-if="store.error" class="mb-5 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">{{ store.error }}</p>
    <div v-if="store.loading" class="py-16 text-center text-sm text-zinc-400">Cargando…</div>
    <div v-else-if="store.genreBlocks.length" class="group-card-space grid grid-cols-1 gap-5 sm:grid-cols-2">
      <section v-for="b in store.genreBlocks" :key="b.genero || b.id" class="rounded-xl border border-zinc-800 bg-zinc-900/40 p-5">
        <h2 class="flex items-center gap-2 text-sm font-bold uppercase tracking-widest text-amber-300">
          <span class="size-2 rounded-full bg-amber-400"></span>{{ b.genero }}
        </h2>
        <p v-if="b.descripcion" class="mt-3 text-xs text-zinc-400">{{ b.descripcion }}</p>
        <div v-if="b.estilos" class="mt-4 flex flex-wrap gap-2">
          <span v-for="s in b.estilos" :key="s" class="rounded-full border border-zinc-700 px-3 py-1 text-xs text-zinc-300">{{ s }}</span>
        </div>
        <div v-if="b.tonos" class="mt-4">
          <span class="text-xs uppercase tracking-widest text-zinc-400">Tonos</span>
          <div class="mt-2 flex flex-wrap gap-2">
            <span v-for="t in (b.tonos||[]).slice(0,6)" :key="t" class="rounded bg-zinc-800 px-2 py-1 text-xs text-zinc-400">{{ t }}</span>
          </div>
        </div>
      </section>
    </div>
    <div v-else class="empty-state"><strong>Sin bloques de género</strong>La configuración de la biblioteca todavía no tiene bloques.</div>
  </div>
</template>
<script setup>
import { onMounted } from "vue"
import { useStudioStore } from "../stores/studio"
const store = useStudioStore()
onMounted(() => store.loadGenreBlocks())
</script>
