<template>
  <div class="flex min-h-screen">
    <!-- Sidebar principal -->
    <aside class="flex w-60 shrink-0 flex-col border-r border-zinc-800 bg-zinc-950 p-4">
      <div class="mb-8 flex items-center gap-2 px-2">
        <div class="grid size-9 place-items-center rounded-lg bg-amber-400 font-black text-zinc-950">M</div>
        <div>
          <p class="text-sm font-bold leading-none">MAD WAYS</p>
          <p class="text-[10px] uppercase tracking-[0.2em] text-zinc-500">Studio</p>
        </div>
      </div>
      <nav class="flex flex-1 flex-col gap-1">
        <RouterLink
          v-for="l in links" :key="l.to"
          :to="l.to"
          class="rounded-lg px-3 py-2 text-sm text-zinc-400 transition-colors hover:bg-zinc-900 hover:text-zinc-100"
          :class="{ 'bg-zinc-900 text-amber-300': route.path === l.to }">
          {{ l.label }}
        </RouterLink>
      </nav>
      <div class="mt-6 border-t border-zinc-800 px-2 pt-4">
        <p class="text-[10px] uppercase tracking-widest text-zinc-600">API · gateway :9000</p>
      </div>
    </aside>

    <!-- Contenido -->
    <main class="flex-1 overflow-y-auto bg-zinc-950 p-6 lg:p-10">
      <RouterView />
    </main>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const links = [
  { to: '/',         label: 'Biblioteca' },
  { to: '/gallery',  label: 'Galería' },
  { to: '/generate', label: 'Generar ideas' },
  { to: '/studio',   label: 'Estudio de diseño' },
  { to: '/history',  label: 'Historial' },
  { to: '/services', label: 'Servicios' },
  { to: '/skills',   label: 'Habilidades' },
]
</script>
