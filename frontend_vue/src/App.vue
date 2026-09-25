<template>
  <div class="flex min-h-screen">
    <!-- Sidebar principal: w-14 (íconos) en <640px, w-60 completo desde sm -->
    <aside class="flex w-14 shrink-0 flex-col border-r border-zinc-800 bg-zinc-950 p-2 sm:w-60 sm:p-4">
      <div class="mb-6 flex items-center justify-center gap-2 px-1 sm:mb-8 sm:justify-normal sm:px-2">
        <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-amber-400 font-black text-zinc-950">M</div>
        <div class="hidden sm:block">
          <p class="text-sm font-bold leading-none">MAD WAYS</p>
          <p class="text-[10px] uppercase tracking-[0.2em] text-zinc-500">Studio</p>
        </div>
      </div>
      <nav class="flex flex-1 flex-col gap-1">
        <RouterLink
          v-for="l in links" :key="l.to"
          :to="l.to"
          :title="l.label" :aria-label="l.label"
          class="flex items-center justify-center gap-2 rounded-lg px-2 py-2 text-sm text-zinc-400 transition-colors hover:bg-zinc-900 hover:text-zinc-100 sm:justify-start sm:px-3"
          :class="{ 'bg-zinc-900 text-amber-300': route.path === l.to }">
          <span class="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] font-bold text-zinc-300 sm:hidden">{{ l.code }}</span>
          <span class="hidden sm:inline">{{ l.label }}</span>
        </RouterLink>
      </nav>
      <div class="mt-6 hidden border-t border-zinc-800 px-2 pt-4 sm:block">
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
  { to: '/',         label: 'Biblioteca',        code: 'Bi' },
  { to: '/gallery',  label: 'Galería',           code: 'Ga' },
  { to: '/generate', label: 'Generar ideas de producto', code: 'Ge' },
  { to: '/studio',   label: 'Estudio de diseño', code: 'Es' },
  { to: '/history',  label: 'Historial',         code: 'Hi' },
  { to: '/services', label: 'Servicios',         code: 'Se' },
  { to: '/skills',   label: 'Habilidades',       code: 'Ha' },
]
</script>