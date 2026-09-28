<template>
  <div class="flex min-h-screen">
    <!-- ══ Sidebar ══
         < sm : rail de íconos (w-16) con ícono real + etiqueta corta.
         ≥ sm : sidebar completa con etiquetas largas.
         Se evita el patrón roto anterior: códigos de 2 letras ("Bi", "Ge") a
         10px, que obligaban a memorizar el mapa y erantargets de 40px. -->
    <aside class="flex w-16 shrink-0 flex-col border-r border-zinc-800 bg-zinc-950 p-2 sm:w-60 sm:p-4">
      <div class="mb-4 flex items-center justify-center gap-2 sm:mb-8 sm:justify-start sm:px-2">
        <div class="grid size-9 shrink-0 place-items-center rounded-lg bg-amber-400 font-black text-zinc-950">M</div>
        <div class="hidden min-w-0 sm:block">
          <p class="truncate text-sm font-bold leading-none">MAD WAYS</p>
          <p class="eyebrow mt-1">Studio</p>
        </div>
      </div>

      <!-- overflow-y-auto: con el área táctil de 44px, 7 destinos no entran en
           una pantalla de teléfono baja; scrollea en vez de recortarse. -->
      <nav class="flex flex-1 flex-col gap-1 overflow-y-auto">
        <RouterLink
          v-for="l in links" :key="l.to"
          :to="l.to"
          :title="l.label" :aria-label="l.label" :aria-current="route.path === l.to ? 'page' : undefined"
          class="group flex min-h-11 flex-col items-center justify-center gap-1 rounded-lg px-1 py-2
                 text-zinc-400 transition-colors hover:bg-zinc-900 hover:text-zinc-100
                 sm:flex-row sm:justify-start sm:gap-3 sm:px-3
                 lg:min-h-0"
          :class="{ 'bg-zinc-900 text-amber-300': route.path === l.to }">
          <span class="grid size-6 shrink-0 place-items-center" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
                 stroke-linecap="round" stroke-linejoin="round" class="size-5">
              <path :d="l.icon" />
            </svg>
          </span>
          <span class="w-full truncate text-center text-xs font-medium leading-tight sm:hidden">{{ l.short }}</span>
          <span class="hidden min-w-0 truncate text-sm sm:block">{{ l.label }}</span>
        </RouterLink>
      </nav>

      <div class="mt-4 hidden border-t border-zinc-800 px-2 pt-4 sm:block">
        <p class="eyebrow">API · gateway :9000</p>
      </div>
    </aside>

    <!-- Contenido. El padding y el tope de ancho salen de .page (style.css),
         que estaba definida desde el sistema responsive pero sin un solo uso:
         el main traía su propio p-4 sm:p-6 lg:p-10 y ninguna medida máxima, así
         que el contenido iba de 576px (Generar) a 1780px (Biblioteca, Skills,
         Servicios) a 1920px. Las vistas que necesiten menos ancho siguen
         declarando su max-w-* adentro. -->
    <main class="flex-1 overflow-y-auto bg-zinc-950">
      <div class="page">
        <RouterView />
      </div>
    </main>
  </div>
</template>

<script setup>
import { useRoute } from 'vue-router'

const route = useRoute()

// `icon` es un path SVG de Heroicons (24x24, stroke). `short` es la etiqueta
// corta que se ve en el rail del teléfono.
const links = [
  { to: '/', label: 'Biblioteca', short: 'Libros', code: 'Bi',
    icon: 'M3.75 9.75h16.5m-16.5 0V6a1.5 1.5 0 0 1 1.5-1.5h13.5A1.5 1.5 0 0 1 19.5 6v3.75m-16.5 0v9A1.5 1.5 0 0 0 4.5 19.5h15a1.5 1.5 0 0 0 1.5-1.5v-9m-16.5 0h16.5' },
  { to: '/gallery', label: 'Galería', short: 'Galería', code: 'Ga',
    icon: 'M2.25 15.75l5.159-5.159a2.25 2.25 0 0 1 3.182 0l5.159 5.159m-1.5-1.5l1.409-1.409a2.25 2.25 0 0 1 3.182 0l2.909 2.909M3.75 21h16.5A1.5 1.5 0 0 0 21.75 19.5V4.5A1.5 1.5 0 0 0 20.25 3H3.75A1.5 1.5 0 0 0 2.25 4.5v15A1.5 1.5 0 0 0 3.75 21z' },
  { to: '/generate', label: 'Generar ideas de producto', short: 'Generar', code: 'Ge',
    icon: 'M12 4.5v15m7.5-7.5h-15' },
  { to: '/studio', label: 'Estudio de diseño', short: 'Estudio', code: 'Es',
    icon: 'M9.53 16.122a3 3 0 0 0-5.78 1.128 2.25 2.25 0 0 1-2.4 2.245 4.5 4.5 0 0 0-8.4 2.245c0 1.201.839 2.002 2.005 2.22a48.264 48.264 0 0 1 .665 2.475c.819 2.332 3.036 4.04 5.442 4.04a6 6 0 0 0 1.5-.189V21m6.719-8.39a3 3 0 0 0 5.755-1.138 2.25 2.25 0 0 1 2.4-2.245 4.5 4.5 0 0 0 8.4-2.245c0-1.201-.839-2.002-2.005-2.22a48.264 48.264 0 0 1-.665-2.475c-.819-2.332-3.036-4.04-5.442-4.04a6 6 0 0 0-1.5.189V3' },
  { to: '/history', label: 'Historial', short: 'Historial', code: 'Hi',
    icon: 'M12 6v6h4.5m4.5 0a9 9 0 1 1-18 0 9 9 0 0 1 18 0z' },
  { to: '/services', label: 'Servicios', short: 'Servicios', code: 'Se',
    icon: 'M20.25 7.5l-.625 10.632a2.25 2.25 0 0 1-2.247 2.118H6.622a2.25 2.25 0 0 1-2.247-2.118L3.75 7.5M10 11v6m4-6v6m5-9.5V7.5A2.25 2.25 0 0 0 16.75 5.25h-9.5A2.25 2.25 0 0 0 5 7.5v1.5m14.25-3.75L18.75 3H5.25L3.75 5.25' },
  { to: '/skills', label: 'Habilidades', short: 'Habilidades', code: 'Ha',
    icon: 'M4.26 10.147a60.438 60.438 0 0 0-.491 6.347A48.62 48.62 0 0 1 12 20.904a48.62 48.62 0 0 1 8.232-4.41 60.46 60.46 0 0 0-.491-6.347m-15.482 0a50.636 50.636 0 0 0-2.658-.813A59.906 59.906 0 0 1 12 3.493a59.903 59.903 0 0 1 10.399 5.84c-.896.248-1.783.52-2.658.814m-15.482 0A50.717 50.717 0 0 1 12 13.489a50.702 50.702 0 0 1 7.74-3.471M3.75 13.5l.74-.398a11.937 11.937 0 0 1 10.02 0l.74.398m-11.5 0a9.413 9.413 0 0 0-.001 2.184M20.25 13.5a9.413 9.413 0 0 1-.001 2.184' },
]
</script>
