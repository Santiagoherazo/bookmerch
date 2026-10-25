<template>
  <div class="mx-auto max-w-5xl">
    <header class="mb-8 flex items-baseline justify-between">
      <div>
        <p class="text-xs uppercase tracking-widest text-zinc-400">Estudio de diseño</p>
        <h1 class="mt-1 text-2xl font-black">{{ store.design?.idea_nombre || store.currentIdea?.tipo || "Studio" }}</h1>
      </div>
      <div class="flex items-center gap-2">
        <span v-if="!store.design" class="text-xs text-zinc-400">{{ store.currentIdea?.nombre }}</span>
        <span v-else class="inline-flex items-center gap-1.5 text-xs"
          :class="{ 'text-emerald-400': store.design.status === 'done', 'text-amber-300': store.design.status === 'awaiting_approval', 'text-red-400': store.design.status === 'error' }">
          <span class="size-1.5 rounded-full"
            :class="{ 'bg-emerald-400': store.design.status === 'done', 'bg-amber-300': store.design.status === 'awaiting_approval', 'bg-red-400': store.design.status === 'error' }"></span>
          {{ phaseLabel(store.design.status) }}
        </span>
      </div>
    </header>

    <p v-if="store.error" class="mb-5 flex items-start gap-3 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">
      <span class="flex-1">{{ store.error }}</span>
      <button class="shrink-0 text-xs text-red-400/70 hover:text-red-200" title="Descartar el mensaje" @click="store.clearError()">✕</button>
    </p>

    <section v-if="recentDesigns.length" class="card mb-5 overflow-hidden">
      <div class="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-5 py-3">
        <div>
          <span class="text-xs uppercase tracking-widest text-amber-300">Diseños recientes</span>
          <p class="mt-1 text-xs text-zinc-400">Hacé clic en una imagen para verla en el 3D.</p>
        </div>
        <button class="elevated-button px-3 py-1.5 text-xs" @click="store.loadJobs()">Actualizar</button>
      </div>
      <div class="grid gap-2 p-4 sm:grid-cols-2 lg:grid-cols-3">
        <button v-for="job in recentDesigns" :key="job.id" type="button"
          class="flex min-w-0 items-center gap-3 rounded-lg border p-2 text-left transition disabled:cursor-not-allowed disabled:opacity-50"
          :class="[
            store.design?.id === job.id
              ? 'border-amber-400/60 bg-amber-400/10'
              : 'border-zinc-800 bg-zinc-900/50',
            hasImage(job) ? 'cursor-pointer hover:border-zinc-600 hover:bg-zinc-900' : '',
          ]"
          :disabled="!hasImage(job)" :aria-pressed="store.design?.id === job.id"
          @click="selectRecentDesign(job)">
          <img v-if="hasImage(job)" :src="job.image_url" :alt="job.idea_nombre || 'Diseño reciente'"
            class="size-14 shrink-0 rounded-md border border-zinc-700 object-cover" loading="lazy" />
          <span v-else class="flex size-14 shrink-0 items-center justify-center rounded-md border border-zinc-800 bg-zinc-900 text-center text-xs uppercase tracking-widest text-zinc-400">
            {{ job.status === 'error' ? 'Falló' : 'Sin img' }}
          </span>
          <span class="min-w-0 flex-1">
            <span class="block truncate text-xs font-semibold text-zinc-200">{{ job.idea_nombre || job.idea_tipo || 'Diseño' }}</span>
            <span class="mt-1 block truncate text-xs text-zinc-400">{{ phaseLabel(job.status) }}</span>
          </span>
          <span v-if="!hasImage(job)" class="shrink-0 text-xs text-zinc-400">Sin imagen</span>
          <span v-else class="shrink-0 text-xs text-amber-300">
            {{ store.design?.id === job.id ? 'Activo' : 'Usar →' }}
          </span>
        </button>
      </div>
    </section>

    <section class="mb-5 grid gap-3 sm:grid-cols-3" v-if="store.currentIdea">
      <div class="card p-4 text-sm">
        <span class="text-xs uppercase tracking-widest text-zinc-400">Elemento central</span>
        <p class="mt-1 font-semibold text-amber-200">{{ store.currentIdea.elemento_central }}</p>
      </div>
      <div class="card p-4 text-sm">
        <span class="text-xs uppercase tracking-widest text-zinc-400">Composición</span>
        <p class="mt-1 font-semibold">{{ store.currentIdea.fuente_narrativa }}</p>
      </div>
      <div class="card p-4 text-sm">
        <span class="text-xs uppercase tracking-widest text-zinc-400">Técnica</span>
        <p class="mt-1 font-semibold">{{ store.currentIdea.tipo }}</p>
      </div>
    </section>

    <div v-if="store.currentIdea && !store.design" class="grid gap-6 lg:grid-cols-2">
      <section class="card overflow-hidden">
        <div class="flex aspect-[3/4] items-center justify-center bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-8">
          <template v-if="store.currentIdea.paleta?.length">
            <div class="flex gap-1">
              <div v-for="c in store.currentIdea.paleta" :key="c"
                class="size-14 rounded-lg border border-white/10 shadow-lg" :style="{ background: c }"></div>
            </div>
          </template>
          <div v-else class="aspect-[3/4] max-w-[240px] w-full rounded-lg border border-dashed border-zinc-700 bg-zinc-900/80"
            style="background-image: repeating-conic-gradient(#fff2 0% 25%, transparent 0% 50%); background-size: 20px 20px;"></div>
        </div>
        <div class="border-t border-zinc-800 px-5 py-4">
          <span class="text-xs uppercase tracking-widest text-zinc-400">Paleta sugerida</span>
          <p v-if="store.currentIdea.paleta?.length" class="mt-2 flex items-center gap-1">
            <span v-for="c in store.currentIdea.paleta.slice(0, 6)" :key="c"
              class="inline-block size-4 rounded-full border border-white/20 shadow" :style="{ background: c }"></span>
            <span class="ml-2 text-xs text-zinc-400">{{ store.currentIdea.paleta.length }} colores</span>
          </p>
          <p v-else class="mt-1 text-sm text-zinc-400">Sin paleta asignada</p>
        </div>
      </section>

      <section class="space-y-6">
        <div class="card p-5">
          <span class="text-xs uppercase tracking-widest text-amber-300">Descripción narrativa</span>
          <p class="mt-3 text-sm leading-relaxed text-zinc-300">{{ store.currentIdea.descripcion }}</p>
        </div>

        <div class="card p-5">
          <div class="flex items-baseline justify-between gap-3">
            <span class="text-xs uppercase tracking-widest text-amber-300">Prompt para Flux</span>
            <span v-if="store.design?.prompt_used" class="text-xs uppercase tracking-widest text-emerald-400">
              Refinado — el que se generó la imagen
            </span>
            <span v-else class="text-xs uppercase tracking-widest text-zinc-400">
              Borrador — se refina al generar
            </span>
          </div>
          <!--
            Sólo DESPUÉS de generar se conoce el prompt real: el worker lo refina
            con Ollama, le inyecta el cerebro técnico, el estilo aprendido, las
            técnicas de Flux y el blueprint, y recién ahí lo manda a ComfyUI.
            Antes de eso lo único que existe es idea.prompt_en, que es el
            borrador. Mostrar siempre el borrador bajo el título "Prompt para
            Flux" hacía creer que esa era la pieza que se había generado, y no
            tiene nada que ver: refined llega a ser otra frase entera.
          -->
          <p class="mt-3 whitespace-pre-wrap text-xs leading-relaxed text-zinc-300">
            {{ store.design?.prompt_used || store.currentIdea.prompt_en }}
          </p>
          <p class="mt-4 border-t border-zinc-800 pt-3 text-xs text-zinc-400">
            {{ store.currentIdea.negative_prompt }}
          </p>
        </div>

        <div class="flex gap-3">
          <button id="generate-cta" class="btn btn-primary btn-sm flex-1" @click="generate()" :disabled="store.loading || store.designPolling">
            <template v-if="store.designPolling">
              <span class="size-2 animate-pulse rounded-full bg-zinc-900"></span>
              {{ phaseLabel(store.design?.status || 'queued') }}
            </template>
            <template v-else-if="store.loading">Generando en Flux…</template>
            <template v-else>Generar pieza de arte →</template>
          </button>
        </div>
      </section>
    </div>

    <!-- Panel de resultado (también visible desde el historial) -->
    <section v-if="store.design?.id" class="space-y-5">
      <div class="card overflow-hidden">
        <div class="flex items-center justify-between border-b border-zinc-800 px-5 py-3">
          <span class="text-xs uppercase tracking-widest text-amber-300">Resultado del diseño</span>
          <button class="btn btn-ghost btn-sm" @click="goBack()">← Volver a la idea</button>
        </div>

        <div v-if="store.designPolling" class="flex flex-col items-center gap-4 px-6 py-10 text-center">
          <p class="text-sm font-semibold text-amber-300">{{ phaseLabel(store.design?.status || 'queued') }}</p>
          <!-- El render en vivo: si el worker ya publicó capas, se ven acá
               mientras sigue componiendo, en vez de una pantalla vacía. -->
          <div v-if="liveLayerCount" class="w-full max-w-[420px]">
            <SceneCanvas :scene="store.design.scene" side="back" editable
              @mutate="onSceneMutate" />
            <p class="mt-2 text-xs text-zinc-400">
              La IA está componiendo en vivo — {{ liveLayerCount }} capas por ahora.
            </p>
          </div>
          <div v-else class="flex flex-col items-center gap-3">
            <span class="size-2 animate-pulse rounded-full bg-amber-400"></span>
            <p class="text-xs text-zinc-400">Encolando el primer trazo…</p>
          </div>
          <!-- Barra de la generación: antes el progreso era sólo el texto
               "Progreso: 45%", sin ninguna señal visual de avance. -->
          <div class="w-full max-w-xs">
            <div class="h-2 w-full overflow-hidden rounded-full bg-zinc-800">
              <div class="h-full rounded-full bg-amber-400 transition-all duration-300 ease-out"
                   :style="{ width: designProgress + '%' }"></div>
            </div>
            <p class="mt-1 font-mono text-xs tabular-nums text-zinc-400">
              {{ designProgress }}% · faltan {{ designRemaining }}
            </p>
          </div>
        </div>

        <div v-else-if="store.designError" class="px-6 py-12 text-center">
          <p class="text-sm text-red-300">{{ store.designError }}</p>
          <RouterLink to="/history" class="btn btn-ghost btn-sm mt-3">Revisar el historial →</RouterLink>
        </div>

        <template v-else>
          <div v-if="assets.length" class="flex flex-wrap gap-1 border-b border-zinc-800 px-5 py-3">
            <button v-for="a in assets" :key="a.label" @click="activeTab = a.label"
              class="rounded-md px-3 py-1 text-xs uppercase tracking-widest transition"
              :class="activeTab === a.label ? 'bg-amber-400 text-black' : 'text-zinc-400 hover:text-zinc-200'">
              {{ a.label }}
            </button>
          </div>
          <!-- Primero el diseño: la pieza de arte tal como salió. Es lo que el
               usuario creó, y desde acá se entiende de dónde sale todo lo demás. -->
          <div v-if="activeTab === 'Diseño' || activeTab === 'Silueta'"
            class="flex aspect-[3/4] max-h-[70vh] items-center justify-center bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-6">
            <img :src="activeAsset?.url" :alt="activeAsset?.label || 'Diseño'"
              class="max-h-full max-w-full rounded-lg border border-white/10 object-contain" loading="lazy" />
          </div>
          <!-- Después sus componentes: la original arriba y cada pieza en su
               cuadro. Es donde se puede ver —y tocar— de qué se arma la prenda.
               Con esto, "cambiale el estilo a este emblema" se escribe en el
               cuadro del emblema y no hay que reconstruir la camiseta entera. -->
          <div v-else-if="activeTab === 'Componentes'" class="bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-4">
            <section v-if="components.length">
              <h3 class="mb-2 text-[11px] font-semibold uppercase tracking-widest text-zinc-400">
                Original y componentes
              </h3>
              <figure class="mb-3">
                <div class="flex aspect-square items-center justify-center overflow-hidden rounded-lg border border-white/10 bg-zinc-900">
                  <img v-if="originalUrl" :src="originalUrl"
                    alt="Arte original tal como lo generó el modelo" class="max-h-full max-w-full object-contain" />
                </div>
                <figcaption class="mt-1 text-center text-[11px] text-zinc-500">Original</figcaption>
              </figure>
              <div class="grid grid-cols-2 gap-3 sm:grid-cols-3">
                <figure v-for="cpt in components" :key="cpt.id" class="flex flex-col">
                  <div class="relative flex aspect-square items-center justify-center overflow-hidden rounded-lg border border-white/10 bg-zinc-900">
                    <img :src="cpt.url" :alt="cpt.name" class="max-h-full max-w-full object-contain" />
                    <span v-if="regenerating && busyComponent === cpt.id"
                      class="absolute inset-0 flex items-center justify-center bg-black/60 text-[11px] text-amber-300">
                      Redibujando…
                    </span>
                    <span v-else-if="cpt.ink != null"
                      class="absolute bottom-1 right-1 rounded bg-black/70 px-1 py-0.5 font-mono text-[10px] text-zinc-300"
                      title="Porcentaje de la caja con dibujo. Un 0% es un componente vacío.">
                      {{ (cpt.ink * 100).toFixed(1) }}% tinta
                    </span>
                  </div>
                  <figcaption class="mt-1 text-center text-[11px] text-zinc-400">
                    {{ cpt.name }}
                    <span v-if="cpt.description" class="mt-0.5 block text-zinc-500">«{{ cpt.description }}»</span>
                  </figcaption>
                  <textarea v-model="drafts[cpt.id]" rows="2" :aria-label="`Nueva descripción para ${cpt.name}`"
                    placeholder="Describí el cambio: más floral, más angular, un emblema más grande…"
                    class="mt-1.5 w-full resize-none rounded border border-white/10 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 placeholder:text-zinc-600 focus:border-amber-400/60 focus:outline-none" />
                  <button class="btn btn-ghost btn-sm mt-1 text-[11px]"
                    :disabled="regenerating && busyComponent === cpt.id || (drafts[cpt.id] || '').trim().length < 3"
                    @click="regenerateComponent(cpt)">
                    {{ regenerating && busyComponent === cpt.id ? 'Redibujando…' : 'Redibujar este' }}
                  </button>
                </figure>
              </div>
            </section>
            <p v-else class="py-10 text-center text-xs text-zinc-400">
              Todavía no hay componentes: se arman al construir la camiseta.
            </p>
          </div>
          <div v-else-if="activeTab === '3D'" class="bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-4">
            <ShirtViewer3D :front-url="store.design.cutout_url || store.design.front_art_url || store.design.print_asset_url"
              :back-url="store.design.cutout_url || store.design.print_asset_url"
              :garment="garment" />
          </div>
          <div v-else-if="activeTab === 'Escena'" class="flex items-center justify-center bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-6">
            <div class="w-full max-w-[440px]">
              <SceneCanvas :scene="store.design.scene" side="back" editable
                @mutate="onSceneMutate" />
              <p class="mt-3 text-center text-xs text-zinc-400">
                {{ (store.design.scene?.layers || []).length }} capas ·
                arrastrá una capa para ajustarla.
              </p>
              <!-- Bitácora del copiloto: la IA y vos escriben en el mismo
                   grafo, así que tiene que quedar claro quién tocó qué y con
                   qué motivo. Sin esto el ajuste automático parece un fallo. -->
              <ul v-if="store.agentLog.length" class="mt-4 space-y-1.5 text-left">
                <li v-for="(n, i) in store.agentLog.slice().reverse()" :key="i"
                  class="flex items-start gap-2 rounded border border-white/5 bg-zinc-900/60 px-2.5 py-1.5 text-[11px]">
                  <span :class="n.source === 'agente' ? 'text-sky-300' : 'text-amber-200'"
                    class="shrink-0 font-semibold uppercase tracking-wider">
                    {{ n.source === 'agente' ? 'IA' : 'vos' }}
                  </span>
                  <span class="text-zinc-400">{{ n.layer || 'composición' }}</span>
                  <span class="text-zinc-300">{{ n.reason }}</span>
                </li>
              </ul>
            </div>
          </div>
          <!-- El render de la prenda viene cuadrado (1024x1024), así que no va en la
               caja vertical de los SVG. -->
          <div v-else-if="activeTab === 'Camiseta'"
            class="flex items-center justify-center bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-6">
            <img :src="activeAsset?.url" :alt="activeAsset?.label || 'Camiseta'"
              class="max-h-[70vh] max-w-full rounded-lg border border-white/10 object-contain" loading="lazy" />
          </div>
          <!-- El desglose es una hoja alta (la original arriba, los cuadros de
               cada componente abajo), no una proporción de camiseta: lleva un
               contenedor propio para no recortarla ni dejar márgenes muertos. -->
          <div v-else-if="activeTab === 'Desglose'"
               class="flex max-h-[80vh] items-start justify-center overflow-y-auto bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-4">
            <img :src="activeAsset?.url"
              alt="Desglose de la composición: la imagen original arriba y cada componente en su cuadro"
              class="max-w-full rounded-lg border border-amber-500/30" />
          </div>
          <div v-else class="flex aspect-[3/4] max-h-[70vh] items-center justify-center bg-gradient-to-br from-zinc-800 via-zinc-900 to-black p-6">
            <img :src="activeAsset?.url" :alt="activeAsset?.label || 'Diseño'"
              class="max-h-full max-w-full rounded-lg border border-white/10 object-contain" loading="lazy" />
          </div>
          <div v-if="regenError" role="alert"
               class="border-t border-red-900/40 bg-red-950/30 px-5 py-2 text-xs text-red-300">
            {{ regenError }}
          </div>
          <div class="flex flex-wrap items-center gap-2 border-t border-zinc-800 px-5 py-4">
            <a v-if="activeAsset?.url" :href="activeAsset.url" target="_blank" rel="noopener"
              class="btn btn-ghost btn-sm">Abrir en pestaña →</a>
            <!-- Herramienta "Quitar fondo": recorta el fondo de la pieza y deja
                 el sujeto sobre transparencia real. El asset de impresión del
                 pipeline sólo saca fondos claros; éste funciona con cualquier
                 color de fondo porque lo estima del borde de la imagen. -->
            <button v-if="store.design.image_url && store.design.status !== 'error'"
              class="btn btn-ghost btn-sm" :disabled="store.removingBackground" @click="removeBg()"
              title="Recorta el fondo y deja el sujeto sobre transparencia (PNG)">
              {{ store.removingBackground ? 'Quitando fondo…' : 'Quitar fondo' }}
            </button>
            <span v-if="store.design.status === 'done'" class="ml-1 inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-400">
              <svg class="size-3.5" viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M16.704 4.153a.75.75 0 01.143 1.052l-8 10.5a.75.75 0 01-1.127.075l-4.5-4.5a.75.75 0 011.06-1.06l3.894 3.893 7.48-9.817a.75.75 0 011.05-.143z" clip-rule="evenodd"/></svg>
              Confirmado ✓
            </span>
            <span class="ml-auto flex flex-wrap items-center gap-2">
              <button v-if="store.currentIdea" class="btn btn-ghost btn-sm" :disabled="store.loading || store.designPolling"
                @click="goBackAndGenerate()">
                Generar otra variante →
              </button>
              <!-- F3 Asset Forge. Aparece apenas hay imagen y todavía no se
                   forjó la prenda. Aprobar sin forjar aprobaría una foto suelta
                   en blanco, así que la aprobación queda detrás del forjado. -->
              <button v-if="canBuildShirt" class="btn btn-primary btn-sm"
                :disabled="store.buildingShirt" @click="buildShirt()">
                {{ store.buildingShirt ? 'Construyendo…' : 'Construir camiseta →' }}
              </button>
              <button v-else-if="store.design.status !== 'done' && store.design.status !== 'error'"
                class="btn btn-primary btn-sm" :disabled="store.approvingDesign" @click="approve()">
                {{ store.approvingDesign ? 'Confirmando…' : 'Aprobar pieza →' }}
              </button>
              <button v-if="canRebuildShirt" class="btn btn-ghost btn-sm"
                :disabled="store.buildingShirt" @click="buildShirt()" title="Volver a forjar la camiseta sin perder las capas que ya salieron">
                ↻ Reconstruir
              </button>
              <button v-if="store.design.status === 'done'" class="btn btn-ghost btn-sm"
                :disabled="store.catalogPending" @click="makeCatalog()">
                {{ store.catalogPending ? 'Generando PDF…' : 'Descargar catálogo PDF' }}
              </button>
              <button class="btn btn-sm border border-red-900/50 text-red-400 hover:bg-red-950/40" @click="destroy()">Eliminar</button>
            </span>
          </div>
          <!-- F3: por qué hace falta esto. El forjado tarda varios minutos (Flux por
           el frente y por cada extra, y después el render de la prenda) y la
           escena en vivo sólo se mueve cuando sale una capa. Entre capa y
           capa la pantalla no cambia nada, así que el que pulsó el botón no
           tenía forma de saber si seguía trabajando o si se había colgado.
           La barra contesta eso sin pedirle fe: % real y la fase en curso. -->
          <div v-if="store.design.status === 'building'"
            class="border-t border-zinc-800 px-5 py-3" role="status" aria-live="polite">
            <div class="flex items-baseline justify-between gap-3 text-xs">
              <span class="font-semibold text-amber-300 truncate">{{ store.buildPhase || 'Forjando la camiseta' }}</span>
              <span class="tabular-nums text-zinc-400 shrink-0">{{ store.buildProgress }}%</span>
            </div>
            <div class="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
              <div class="h-full rounded-full bg-amber-400 transition-[width] duration-700 ease-out"
                :style="{ width: store.buildProgress + '%' }"></div>
            </div>
            <p class="mt-1.5 text-[11px] text-zinc-500">
              Esto tarda unos minutos. Podés seguir mirando; la pantalla se actualiza sola.
            </p>
            <!-- F3: durante "Creando composición" se muestra el desglose real: la
                 original arriba y debajo un cuadro por elemento. Es la única forma
                 de ver QUÉ parte de la composición salió mal en vez de mirar un
                 resultado final y adivinar. -->
            <figure v-if="liveBreakdownUrl" class="mt-3">
              <img :src="liveBreakdownUrl" alt="Desglose de la composición: la original y cada elemento por separado"
                class="w-full rounded border border-amber-500/30 bg-zinc-950" />
              <figcaption class="mt-1 text-[11px] text-amber-400/90">
                Mirando la composición pieza por pieza: la original arriba y debajo
                cada elemento por separado.
              </figcaption>
            </figure>
            <p v-else-if="store.buildPhase === 'Creando composición'"
               class="mt-1.5 text-[11px] text-amber-400/90">
              Armando la composición pieza por pieza…
            </p>
          </div>

          <a v-if="store.catalogUrl" :href="store.catalogUrl" target="_blank" rel="noopener"
            class="block border-t border-zinc-800 px-5 py-3 text-xs font-semibold text-amber-300 hover:text-amber-200">
            Catálogo PDF generado — abrir PDF →
          </a>
          <!-- F3: el desglose queda guardado, no se pierde al terminar el
               forjado. Es el registro de qué se compuso y qué salió vacío. -->
          <a v-if="store.design.composition_breakdown_url"
             :href="store.design.composition_breakdown_url" target="_blank" rel="noopener"
             class="block border-t border-zinc-800 px-5 py-3 text-xs font-semibold text-amber-300 hover:text-amber-200">
            Ver la composición pieza por pieza — desglose →
          </a>
          <p v-if="store.design.storypoints?.length" class="border-t border-zinc-800 px-5 py-4 text-xs text-zinc-400">
            Línea de composición: {{ store.design.storypoints.join(' → ') }}
          </p>
        </template>
      </div>
    </section>

    <div v-if="!store.currentIdea && !store.design && !store.designPolling" class="mt-12 flex flex-col items-center gap-3 text-center">
      <template v-if="!store.books.length">
        <p class="text-sm font-semibold text-zinc-400">Todavía no hay ningún libro cargado.</p>
        <p class="max-w-sm text-xs text-zinc-400">Subí un libro y el motor extrae ideas de merch. Después volvé acá para diseñar cada idea.</p>
        <RouterLink to="/generate" class="btn btn-primary btn-sm mt-1">Subir un libro →</RouterLink>
      </template>
      <template v-else>
        <p class="text-sm text-zinc-400">No hay una idea seleccionada.</p>
        <RouterLink to="/" class="btn btn-ghost btn-sm">Ir a la biblioteca →</RouterLink>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, reactive, onMounted, watch, nextTick, onUnmounted, defineAsyncComponent } from "vue"
import { useStudioStore, designPhaseLabel, DESIGN_INFLIGHT } from "../stores/studio"
import { fmtRemaining, fmtEta, estimateRemainingMs } from "../services/format"

// three.js pesa ~600 KB — solo se baja cuando el usuario abre la pestaña 3D.
const ShirtViewer3D = defineAsyncComponent(() => import("./../components/ShirtViewer3D.vue"))
// El canvas de escena es liviano (sin dependencias), se carga junto al resto.
import SceneCanvas from "./../components/SceneCanvas.vue"

const store = useStudioStore()
const phaseLabel = (s) => designPhaseLabel(s)
const activeTab = ref('3D')
const designId = computed(() => store.design?.id)
const recentDesigns = computed(() => store.jobs.slice(0, 6))
// F3: el desglose de la composición viaja por la escena en vivo como una capa
// llamada 'breakdown'. Largarlo a la pantalla había que dibujarlo, no sólo
// mencionarlo en un texto: el worker publica la capa y el navegador la recibía,
// pero nadie la pintaba, así que la fase "Creando composición" no mostraba nada.
// No nos atamos a la fase porque el texto de la fase viene del polling (cada
// 4s) y la capa viene por SSE: van con relojes distintos y el texto siempre
// llega tarde. Si la capa está, se muestra.
const liveBreakdownUrl = computed(() => {
  const layers = store.design?.scene?.layers
  if (!Array.isArray(layers)) return ''
  const bd = layers.find(l => l?.id === 'breakdown' || /breakdown/i.test(l?.id || ''))
  return (bd?.asset_url || '').trim()
})
const hasImage = (job) => Boolean(String(job?.image_url || '').trim())
// Antes vivía como DESIGN_POLLING_STATUSES, una copia local de la misma lista
// que tenía el store. Dos copias de "qué estados están en vuelo" es
// exactamente cómo 'awaiting_approval' terminó clasificado como trabajo en
// curso en el Historial. Ahora sale del store.

// ── Progreso de la generación ─────────────────────────────────────────────
// El backend expone design.progress, pero en varias fases viene en 0 o null
// durante minutos (espera en cola, swap de VRAM). Una barra clavada en 0% es
// indistinguible de "colgado", que es justo la sensación que había que eliminar.
// Por eso: piso no-cero mientras se pollée + cuenta regresiva, para que siempre
// haya una señal de vida aunque el backend no reporte avance. La cuenta
// regresiva (no el elapsed) es lo que el usuario pidió: "faltan ~18 min" da
// contexto de espera; "ya lleva 2 min" no dice si falta poco o mucho.
const pollStart = ref(Date.now())
const tick = ref(Date.now())
let timer = null
watch(() => store.designPolling, (on) => {
  if (on) {
    pollStart.value = Date.now()
    if (!timer) timer = setInterval(() => { tick.value = Date.now() }, 1000)
  } else if (timer) {
    clearInterval(timer); timer = null
  }
})
onUnmounted(() => { if (timer) clearInterval(timer); store.stopLiveScene() })

const designProgress = computed(() => {
  const raw = Number(store.design?.progress ?? 0)
  if (raw > 0) return Math.min(99, raw)
  // Sin avance reportado: al menos mostrar ~8% mientras el job está vivo, para
  // que la barra exista y se mueva. El 99 se reserva para el estado real casi listo.
  return store.designPolling ? 8 : 0
})
// ETA realista: estima a partir del progreso que reporta el backend y el
// tiempo ya transcurrido (remaining = elapsed*(100-p)/p). Si el flujo está en
// cola/swap de VRAM y aún no hay progreso (>0), estima 1-2 min en vez del
// deadline fijo de 20 min que era engañoso.
const designRemaining = computed(() => {
  void tick.value // dependency: recalcula cada segundo
  const p = Number(store.design?.progress ?? 0)
  const elapsed = tick.value - pollStart.value
  const eta = estimateRemainingMs(p, elapsed)
  if (eta != null) return fmtEta(eta) || '…'
  // Sin progreso aún (en cola o swap VRAM): como el pipeline de Flux real
  // suele tardar ~2-4 min, mostramos una ETA corta y decreciente.
  return fmtRemaining(pollStart.value + 4 * 60 * 1000 - tick.value)
})

const garment = computed(() => store.design?.garment_type || store.design?.garment || 'tshirt')

// ── El diseño se ve SOLO en 3D (lo que ves es lo que se estampa); los otros
// assets son formatos técnicos de impresión, no vistas previas 2D.
const assets = computed(() => {
  const d = store.design
  if (!d) return []
const list = [
    // El diseño generado es lo primero que se ve: la pieza de arte tal como
    // salió. Después sus componentes —las piezas que arman la prenda— y recién
    // al final la camiseta forjada, que es el resultado de todo lo anterior.
    { label: 'Diseño', url: d.image_url },
    // Herramienta "Quitar fondo": PNG del sujeto sin fondo (transparente).
    // Sólo aparece cuando ya se corrió la herramienta sobre este diseño.
    { label: 'Silueta', url: d.cutout_url },
    { label: 'Componentes', url: null },
    { label: '3D', url: null },
    { label: 'Print SVG', url: d.print_svg_url },
    { label: 'Asset impresión', url: d.print_asset_url },
    { label: 'Perfil color', url: d.color_profile_svg_url },
    // Desglose: la original arriba y cada elemento de la composición en su
    // cuadro. Antes esto sólo aparecía como enlace de texto al pie del
    // panel de progreso, y durante el forjado como un destello de 6 segundos:
    // en ninguno de los dos casos se veía. Es el registro de qué se compuso y
    // qué salió vacío, así que tiene que ser una vista de primer nivel.
    { label: 'Desglose', url: d.composition_breakdown_url },
    // La camiseta forjada va al final: es el resultado que se arma a partir del
    // diseño y sus componentes, no la puerta de entrada.
    { label: 'Camiseta', url: d.composed_url },
  ]
  // Escena: el grafo de capas. Solo aparece cuando el compositor lo emitió.
  if (d.scene?.layers?.length) list.splice(3, 0, { label: 'Escena', url: null })
  return list.filter((a) => (a.label === '3D' || a.label === 'Escena' || a.label === 'Componentes') || a.url)
})

const activeAsset = computed(() => assets.value.find((a) => a.label === activeTab.value) || assets.value[0])

// Cuántas capas tiene ya la escena en vivo (para decidir si mostrarla durante
// la generación en vez de la pantalla vacía con el punto pulsante).
const liveLayerCount = computed(() =>
  (store.design?.scene?.layers || []).filter((l) => l.side === 'back' || l.side === 'both').length)

// Un arrastre en el canvas llega acá como deltas; el store los manda al servidor
// y adopta la versión persistida (mismo camino que usará la IA).
const onSceneMutate = (deltas) => {
  const id = store.design?.id
  if (id) store.mutateDesign(id, deltas)
}

// La pestaña con la que se abre un diseño es el diseño mismo: la pieza de arte
// que generó el modelo. La camiseta forjada queda al final de la lista porque es
// el resultado de armar el diseño con sus componentes, no la puerta de entrada.
const tabPorDefecto = () => {
  if (store.design?.image_url) return 'Diseño'
  if (store.design?.scene?.layers?.length) return 'Escena'
  return '3D'
}

watch(designId, () => { activeTab.value = tabPorDefecto() })

// Cuando el forjado termina, la camiseta aparece como pestaña al final de la
// lista. No se salta sola a ella: el diseño y sus componentes siguen siendo lo
// primero, y la camiseta es el resultado al que se llega cuando el usuario
// quiere verla.
watch(() => store.design?.composed_url, (url) => {
  if (url && activeTab.value === 'Escena') activeTab.value = '3D'
})

// ── Componentes editables ────────────────────────────────────────────────
// Salen de las capas `graphic_*` del SceneGraph, que es el mismo dato que ve el
// desglose y que pinto el compositor: si se tomaran de otro lugar, el cuadro
// podría mostrar un archivo que la composición no usa.
const originalUrl = computed(() => String(store.design?.image_url || '').trim())
const components = computed(() => {
  const layers = store.design?.scene?.layers
  if (!Array.isArray(layers)) return []
  return layers
    .filter((l) => /^graphic_\d+_/.test(String(l?.id || '')))
    .map((l) => ({
      id: String(l.id),
      name: String(l?.name || l.id),
      url: String(l?.asset_url || '').trim(),
      // La tinta se mide en el backend y se guarda en la capa. Si no está, se
      // deja en null y el chip no aparece, en vez de mentir con un 0%.
      ink: typeof l?.meta?.ink === 'number' ? l.meta.ink : null,
      description: String(l?.meta?.description || '').trim(),
    }))
    .filter((c) => c.url)
})

// El texto que se está escribiendo NO puede vivir dentro de `components`: ese
// es un computed que se recalcula cada vez que el store se actualiza, y el
// watcher del build refresca el diseño cada 4 s. Con el borrador adentro, lo
// que la persona estaba escribiendo se perdía a los cuatro segundos y el botón
// se volvía a deshabilitar solo.
const drafts = reactive({})
watch(components, (list) => {
  for (const c of list) {
    // Sólo se siembra lo que todavía no existe: pisar el borrador en cada
    // refresco sería el mismo bug por otro lado.
    if (!(c.id in drafts)) drafts[c.id] = c.description
  }
  for (const id of Object.keys(drafts)) {
    if (!list.some((c) => c.id === id)) delete drafts[id]
  }
}, { immediate: true })

const busyComponent = ref('')
const regenError = ref('')

const regenerateComponent = async (cpt) => {
  const id = store.design?.id
  if (!id || busyComponent.value) return
  const description = String(drafts[cpt.id] || '').trim()
  if (description.length < 3) return
  busyComponent.value = cpt.id
  tokenAlPulsar.value = tokenDe(composedUrl.value) ?? 0
  regenError.value = ''
  try {
    await store.regenerateComponent(id, cpt.id, description)
    store.startLiveScene(id)
  } catch (e) {
    regenError.value = e?.response?.data?.detail?.message
      || e?.response?.data?.detail
      || 'No se pudo redibujar el componente.'
    busyComponent.value = ''
    tokenAlPulsar.value = null
  }
}

// El POST responde enseguida —encola el job y vuelve— mientras el trabajo de
// verdad lo hace el worker. Liberar el bloqueo en el `finally` de la llamada
// hacía que "Redibujando…" desapareciera en ~100 ms y el cuadro quedara quieto
// los 3 s siguientes sin explicar nada.
//
// Atarlo a `design.status` tampoco servía: al abrir el SSE para este diseño el
// servidor reenvía el último estado publicado, que sigue siendo
// 'awaiting_approval' del build anterior, y el diseño volvía a "terminado" en
// el mismo instante en que arrancaba el trabajo.
//
// La señal de "terminó" es el token de versión del `composed_url`, que el
// worker escribe en su ÚLTIMA escritura —después del adorno, del desglose y del
// mockup—. Se mira ése y no el del componente: el compositor publica la escena
// nueva en la fase "recomponiendo" (55%), así que esperar sólo al `asset_url`
// del cuadro daba por terminado el redibujado con la camiseta todavía mostrando
// el render anterior.
//
// Sólo "cambió" tampoco alcanza: el SSE reenvía fotogramas viejos, y como el
// token es una marca de tiempo se exige que sea POSTERIOR al que había al
// pulsar.
const tokenDe = (url) => {
  const m = /[?&]v=(\d+)/.exec(String(url || ''))
  return m ? Number(m[1]) : null
}
const composedUrl = computed(() => String(store.design?.composed_url || ''))
const regenerating = computed(() => Boolean(busyComponent.value))
const tokenAlPulsar = ref(null)
watch(composedUrl, (url) => {
  if (!busyComponent.value || tokenAlPulsar.value == null) return
  const t = tokenDe(url)
  if (t != null && t > tokenAlPulsar.value) {
    busyComponent.value = ''
    tokenAlPulsar.value = null
  }
})

const selectRecentDesign = async (job) => {
  if (!hasImage(job)) return
  try {
    const design = await store.viewDesign(job.id)
    if (DESIGN_INFLIGHT.includes(design?.status)) {
      store.pollDesign(job.id)
      store.startLiveScene(job.id)
      return
    }
    await nextTick()
    activeTab.value = tabPorDefecto()
  } catch {}
}

const generate = async () => {
  try {
    const r = await store.generateArt()
    if (store.error) return
    store.design = r
    if (r?.design_id && r.status !== 'error') {
      store.pollDesign(r.design_id)
      store.startLiveScene(r.design_id)
    }
  } catch { /* error ya está en store.error */ }
}

const approve = async () => {
  try { await store.approveDesign(store.design.id) }
  catch (e) { /* el error queda en store.error */ }
}

// Herramienta "Quitar fondo": recorta el fondo de la pieza y guarda el PNG con
// transparencia. Al terminar salta a la pestaña "Silueta" para que se vea el
// resultado sin tener que buscarlo.
const removeBg = async () => {
  try {
    await store.removeBackgroundDesign(store.design.id, 'image')
    activeTab.value = 'Silueta'
  } catch (e) { /* el error queda en store.error */ }
}

// F3 Asset Forge. "Forjado" = el compositor ya grabó la prenda compuesta. Ese
// es el único estado que distingue "tengo una foto" de "tengo una camiseta".
const shirtIsBuilt = computed(() => Boolean(store.design?.composed_url))
const canBuildShirt = computed(() => {
  const d = store.design
  if (!d?.image_url) return false
  if (store.buildingShirt) return false
  if (DESIGN_INFLIGHT.includes(d.status)) return false
  return !shirtIsBuilt.value
})
// Relanzar el forjado completa lo que faltó sin tirar lo que ya salió.
const canRebuildShirt = computed(() => {
  const d = store.design
  if (!d?.image_url) return false
  if (d.status === 'done' || d.status === 'error') return false
  if (store.buildingShirt || DESIGN_INFLIGHT.includes(d.status)) return false
  return shirtIsBuilt.value
})

const buildShirt = async () => {
  try {
    await store.buildShirt(store.design.id)
    // El canal en vivo ya se había cerrado al terminar la generación. Hay que
    // reabrirlo: las capas del forjado llegan por SSE y sin esto la pantalla
    // se quedaría quieta durante los minutos del build.
    store.startLiveScene(store.design.id)
  }
  catch { /* error en store.error */ }
}

const destroy = async () => {
  if (!window.confirm('¿Eliminar este diseño? No se puede deshacer.')) return
  try { await store.deleteDesign(store.design.id) }
  catch { /* error en store.error */ }
}

const makeCatalog = async () => {
  try { await store.generateCatalog([store.design.id]) }
  catch { /* error en store.error */ }
}

const closeResult = () => {
  store.design = null
  store.designError = ''
  store.catalogUrl = ''
}

// Volver a la vista de la idea: cierra el resultado y sube arriba para que la
// idea y el botón «Generar» queden a la vista (antes el usuario quedaba
// atrapado sin forma de generar otro diseño).
const goBack = () => {
  store.stopLiveScene()
  store.closeDesign()
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

const goBackAndGenerate = () => {
  goBack()
  nextTick(() => {
    const btn = document.getElementById('generate-cta')
    btn?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  })
}

onMounted(() => {
  if (!store.currentIdea) store.loadPending()
  store.loadJobs()
})
</script>