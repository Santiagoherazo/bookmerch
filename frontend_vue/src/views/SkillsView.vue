<template>
  <div>
    <header class="mb-2"><h1 class="text-2xl font-black">Habilidades MAD WAYS</h1></header>
    <p class="mb-8 text-sm text-zinc-400">Lo aprendido del oficio: estilos dominados, tendencias y pedidos reales que enseñan al motor.</p>
    <p v-if="store.error" class="mb-5 rounded-lg bg-red-950/60 px-4 py-3 text-sm text-red-300">{{ store.error }}</p>

    <section class="rounded-xl border border-zinc-800 bg-zinc-900/40 p-5">
      <h2 class="text-xs uppercase tracking-widest text-amber-300">Tendencias detectadas</h2>
      <div v-if="store.trends.length" class="mt-4 space-y-3">
        <div v-for="t in store.trends" :key="t.id" class="flex items-center gap-4">
          <span class="w-40 truncate text-sm text-zinc-200">{{ t.nombre }}</span>
          <div class="h-1.5 flex-1 overflow-hidden rounded bg-zinc-800">
            <div class="h-full rounded bg-amber-400" :style="{ width: Math.min(100, (t.impacto||50)) + '%' }"></div>
          </div>
          <span class="w-8 text-right text-xs text-zinc-400">{{ t.impacto||50 }}%</span>
        </div>
      </div>
      <p v-else class="mt-4 text-sm text-zinc-400">Sin tendencias aún.</p>
    </section>

    <section class="mt-6 rounded-xl border border-zinc-800 bg-zinc-900/40 p-5">
      <h2 class="text-xs uppercase tracking-widest text-amber-300">Estilos dominados</h2>
      <div v-if="store.skills.length" class="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div v-for="s in store.skills" :key="s.id||s.nombre" class="flex items-center justify-between rounded-lg bg-zinc-950/60 px-4 py-3">
          <p class="text-sm font-medium">{{ s.nombre || s.titulo }}</p>
          <span class="rounded bg-zinc-800 px-2 py-0.5 text-xs text-zinc-400">{{ s.nivel||s.proficiency||0 }}/10</span>
        </div>
      </div>
      <p v-else class="mt-4 text-sm text-zinc-400">Sin skills registradas.</p>
    </section>

    <section class="mt-6 rounded-xl border border-zinc-800 bg-zinc-900/40 p-5">
      <h2 class="text-xs uppercase tracking-widest text-amber-300">Entrená al motor — aprende de tus referencias</h2>
      <p class="mt-1 text-sm text-zinc-400">Subí fotos de diseños que te gusten (frente, reverso o hasta 3 referencias). El sistema analiza el estilo, los colores y la composición, y lo aplica en ideas y prompts futuros.</p>

      <form class="mt-4 rounded-lg bg-zinc-950/60 p-4" @submit.prevent="doLearnStyle">
        <div class="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div class="sm:col-span-2">
            <label class="text-xs text-zinc-400">Nombre del estilo (requerido)</label>
            <input
              v-model="lsName"
              required
              placeholder="Ej: Gráfica vintage urbana"
              class="mt-1 w-full rounded bg-zinc-900 px-3 py-2 text-sm text-zinc-200 placeholder-zinc-400 outline-none ring-amber-400 focus:ring-1"
            />
          </div>
          <div>
            <label class="text-xs text-zinc-400">Prenda</label>
            <select
              v-model="lsGarment"
              class="mt-1 w-full cursor-pointer rounded bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none ring-amber-400 focus:ring-1"
            >
              <option v-for="(label, val) in garmentOptions" :key="val" :value="val">{{ label }}</option>
            </select>
          </div>
        </div>

        <div class="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label class="text-xs text-zinc-400">Frente (opcional)</label>
            <input
              type="file"
              accept=".jpg,.jpeg,.png,.webp"
              class="block w-full cursor-pointer rounded bg-zinc-900 px-3 py-2 text-sm text-zinc-300 file:mr-3 file:cursor-pointer file:rounded file:bg-amber-400 file:px-3 file:py-1 file:text-xs file:font-bold file:text-zinc-900"
              @change="e => lsFront = e.target.files[0] || null"
            />
            <p class="mt-1 truncate text-xs text-zinc-400">{{ lsFront ? lsFront.name : 'Sin archivo' }}</p>
          </div>
          <div>
            <label class="text-xs text-zinc-400">Reverso (opcional)</label>
            <input
              type="file"
              accept=".jpg,.jpeg,.png,.webp"
              class="block w-full cursor-pointer rounded bg-zinc-900 px-3 py-2 text-sm text-zinc-300 file:mr-3 file:cursor-pointer file:rounded file:bg-amber-400 file:px-3 file:py-1 file:text-xs file:font-bold file:text-zinc-900"
              @change="e => lsBack = e.target.files[0] || null"
            />
            <p class="mt-1 truncate text-xs text-zinc-400">{{ lsBack ? lsBack.name : 'Sin archivo' }}</p>
          </div>
          <div>
            <label class="text-xs text-zinc-400">Referencias extra (hasta 3)</label>
            <input
              type="file"
              accept=".jpg,.jpeg,.png,.webp"
              multiple
              class="block w-full cursor-pointer rounded bg-zinc-900 px-3 py-2 text-sm text-zinc-300 file:mr-3 file:cursor-pointer file:rounded file:bg-amber-400 file:px-3 file:py-1 file:text-xs file:font-bold file:text-zinc-900"
              @change="pickRefs"
            />
            <p v-if="lsRefs.length" class="mt-1 truncate text-xs text-zinc-400">{{ lsRefs.map(f => f.name).join(', ') }}</p>
            <p v-else class="mt-1 text-xs text-zinc-400">Sin archivos</p>
          </div>
        </div>

        <button
          type="submit"
          :disabled="!lsName.trim() || (!lsFront && !lsBack && !lsRefs.length) || lsUploading"
          class="mt-4 rounded bg-amber-400 px-4 py-2 text-sm font-bold text-zinc-900 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {{ lsUploading ? 'Analizando estilo… puede tardar 1–3 min' : 'Aprender este estilo' }}
        </button>
        <p v-if="lsMsg" :class="[lsErr ? 'mt-2 text-xs text-red-400' : 'mt-2 text-xs text-emerald-400']">{{ lsMsg }}</p>
        <p class="mt-2 text-xs text-zinc-400">Máx. 10 MB por imagen (JPG, PNG, WEBP). Se necesitan frente, reverso o al menos una referencia.</p>
      </form>

      <div v-if="lsLoading" class="mt-6 text-sm text-zinc-400">Cargando estilos aprendidos…</div>
      <div v-else-if="store.learnedStyles.length" class="mt-6">
        <h3 class="text-sm font-semibold text-zinc-300">Estilos aprendidos ({{ store.learnedStyles.length }})</h3>
        <div class="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div v-for="s in store.learnedStyles" :key="s.id" class="flex gap-3 rounded-lg bg-zinc-950/60 p-3">
            <div class="shrink-0">
              <div v-if="okSkipPreviews(s).length" class="flex gap-1.5">
                <a
                  v-for="(u, ui) in okSkipPreviews(s)"
                  :key="ui"
                  :href="u"
                  target="_blank"
                  :title="u"
                >
                  <img
                    :src="u"
                    alt="preview del estilo"
                    @error="onImgError(s, $event)"
                    :class="['rounded border border-zinc-800 bg-zinc-900 object-cover', okSkipPreviews(s).length > 1 ? 'h-16 w-12' : 'h-20 w-16']"
                  />
                </a>
              </div>
              <div v-else class="flex h-20 w-16 items-center justify-center rounded border border-dashed border-zinc-800 text-center text-xs leading-tight text-zinc-400">sin foto</div>
            </div>
              <div class="min-w-0 flex-1">
                <div class="flex items-start justify-between gap-2">
                  <p class="truncate text-sm font-medium">{{ s.name }}</p>
                  <div class="flex shrink-0 items-center gap-2">
                    <!-- v73.6 — EDITAR inline EN VIVO (PUT reactivo: editingId===s.id abre el form debajo; guardar→updateLearnedStyle→reloadLearned() actualiza SOLO esa celda sin recargar página = exactamente el "tiempo real" que pediste. La cancela: editingId=null) -->
                    <button @click="editingId = s.id" class="rounded px-2 py-1 text-xs text-zinc-400 hover:bg-zinc-800 hover:underline">editar</button>
                    <button @click="delLearnedStyle(s)" class="rounded px-2 py-1 text-xs text-red-400 hover:bg-red-950/40 hover:underline">eliminar</button>
                  </div>
                </div>
                <p class="mt-0.5 text-xs uppercase tracking-wide text-zinc-400">{{ garmentLabel(s.garment_type) }}</p>
                <p class="mt-1 truncate text-xs text-zinc-400" :title="s.description">{{ s.description }}</p>

                <!-- form inline (solo el estilo en edición) — v-model sobre s.* del STORE = la lista se recarga sin recargar la página porque :key="s.id" en el v-for re-renderiza SOLO esa celda -->
                <form v-if="editingId === s.id" class="mt-2 space-y-1.5 rounded border border-amber-400/20 bg-amber-400/5 p-2" @submit.prevent="saveLearnedForm(s)">
                  <input v-model="s.name" class="w-full rounded bg-zinc-900 px-1.5 py-1 text-xs text-zinc-100 outline-none ring-1 ring-zinc-800 focus:ring-amber-400" placeholder="nombre" />
                  <textarea v-model="s.prompt_modifier" rows="2" class="w-full resize-none rounded bg-zinc-900 px-1.5 py-1 text-xs text-zinc-100 outline-none ring-1 ring-zinc-800 focus:ring-amber-400" placeholder="modificador de prompt"></textarea>
                  <div class="flex items-center justify-end gap-2 pt-0.5">
                    <button type="button" @click="editingId = null" class="text-xs text-zinc-400 hover:underline">cancelar</button>
                    <button type="submit" class="rounded bg-amber-400 px-2 py-0.5 text-xs font-semibold text-zinc-900 hover:bg-amber-300">Guardar</button>
                  </div>
                </form>
              <div class="mt-2 flex items-center gap-1.5">
                <span
                  v-for="(c, i) in (s.key_colors || []).slice(0, 5)"
                  :key="i"
                  class="h-4 w-4 rounded-full border border-zinc-700"
                  :style="{ backgroundColor: /^#[0-9a-f]{3,8}$/i.test(c) ? c : '#888' }"
                  :title="c"
                ></span>
                <span v-if="refCount(s)" class="ml-auto text-xs text-zinc-400">{{ refCount(s) }} ref(s)</span>
              </div>
            </div>
          </div>
        </div>
      </div>
      <p v-else class="mt-6 text-sm text-zinc-400">Sin estilos aprendidos aún.</p>
    </section>

    <section class="mt-6 rounded-xl border border-zinc-800 bg-zinc-900/40 p-5">
      <h2 class="text-xs uppercase tracking-widest text-amber-300">Cerebro técnico — documentación de producción</h2>
      <p class="mt-1 text-sm text-zinc-400">Subí manuales/cursos de estampado, color, prendas o tipografía. El sistema extrae reglas y las aplica como limitaciones técnicas en ideas y prompts.</p>

      <form class="mt-4 rounded-lg bg-zinc-950/60 p-4" @submit.prevent="doUpload">
        <label class="text-xs text-zinc-400">Título (opcional)</label>
        <input
          v-model="newTitle"
          placeholder="Manual de DTG 2024"
          class="mt-1 w-full rounded bg-zinc-900 px-3 py-2 text-sm text-zinc-200 placeholder-zinc-400 outline-none ring-amber-400 focus:ring-1"
        />
        <input
          type="file"
          accept=".pdf,.txt,.md,.markdown"
          class="mt-3 block w-full cursor-pointer rounded bg-zinc-900 px-3 py-2 text-sm text-zinc-300 file:mr-3 file:cursor-pointer file:rounded file:bg-amber-400 file:px-3 file:py-1 file:text-xs file:font-bold file:text-zinc-900"
          @change="e => newFile = e.target.files[0] || null"
        />
        <button
          type="submit"
          :disabled="!newFile || uploading"
          class="mt-3 rounded bg-amber-400 px-4 py-2 text-sm font-bold text-zinc-900 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {{ uploading ? (upDone ? 'Analizando en el servidor…' : 'Subiendo…') : 'Subir y analizar' }}
        </button>
        <!-- v73.5: barra de subida + reloj. El endpoint lee el archivo entero en
             RAM y después extrae texto y llama al LLM, así que el 100% de los
             bytes NO significa "terminó": el texto lo aclara. -->
        <div v-if="uploading" class="mt-3">
          <div class="flex items-baseline justify-between text-xs text-zinc-400">
            <span>{{ upDone ? 'Analizando en el servidor (puede tardar ~1–3 min)' : (upPct >= 100 ? 'Subida completa, analizando…' : 'Subiendo archivo') }}</span>
            <span class="tabular-nums">{{ upPct }}% · faltan {{ upRemaining }}</span>
          </div>
          <div class="mt-1 h-2 overflow-hidden rounded bg-zinc-800">
            <div
              class="h-full rounded bg-amber-400 transition-all duration-300"
              :class="upDone ? 'animate-pulse' : ''"
              :style="{ width: upPct + '%' }"
            ></div>
          </div>
        </div>
        <p v-if="uploadMsg" :class="uploadErr ? 'mt-2 text-xs text-red-400' : 'mt-2 text-xs text-emerald-400'">{{ uploadMsg }}</p>
      </form>

      <div v-if="techDocsWithCounts.length" class="mt-4 space-y-3">
        <div v-for="d in techDocsWithCounts" :key="d.id" class="rounded-lg bg-zinc-950/60 px-4 py-3">
          <div class="flex items-center gap-3">
            <p class="flex min-w-0 flex-1 items-center gap-2 truncate text-sm font-medium">
              <span class="truncate">{{ d.title }}</span>
              <span
                v-if="d.duplicateCount > 1"
                class="shrink-0 rounded bg-zinc-800 px-1.5 py-0.5 text-xs font-semibold text-amber-300"
                :title="`${d.duplicateCount} documentos con el mismo contenido`"
              >×{{ d.duplicateCount }}</span>
            </p>
            <span :class="`rounded px-2 py-0.5 text-xs ${statusClass(d.status)}`">{{ statusLabel(d.status) }}</span>
          </div>
          <p class="mt-1 truncate text-xs text-zinc-400">{{ d.summary || d.extraction_error || d.source_filename }}</p>
          <div class="mt-2 flex flex-wrap items-center gap-4 text-xs">
            <span class="rounded bg-zinc-800 px-2 py-0.5 text-xs text-zinc-400">{{ d.category }}</span>
            <span v-if="d.rules_count" class="text-zinc-400">{{ d.rules_count }} reglas</span>
            <span v-else class="text-zinc-400">{{ d.source_filename }}</span>
            <button v-if="d.status === 'analyzed'" class="text-amber-400 hover:underline" @click="toggleAnalysis(d.id)">
              {{ analysisOpen[d.id] ? 'ocultar análisis' : 'ver análisis' }}
            </button>
            <button class="text-amber-400 hover:underline" @click="toggleSource(d.id)">{{ sourceOpen[d.id] ? 'ocultar' : 'ver fuente' }}</button>
            <button @click="doDelete(d)" class="ml-auto rounded px-2 py-1 text-xs text-red-400 hover:bg-red-950/40 hover:underline">eliminar</button>
          </div>

          <!-- v73.5: el análisis se mostraba sólo como un número suelto.
               El usuario esperaba ver qué se ekstrajo del documento. -->
          <div v-if="analysisOpen[d.id]" class="mt-3 space-y-3 rounded-md bg-zinc-950 p-3 text-xs">
            <p v-if="!d.knowledge" class="text-zinc-400">Sin conocimiento extraído.</p>
            <template v-else>
              <div v-if="d.knowledge.estetica">
                <p class="text-xs uppercase tracking-widest text-zinc-400">Estética</p>
                <p class="mt-0.5 text-zinc-300">{{ d.knowledge.estetica }}</p>
              </div>
              <div v-for="f in designFields(d)" :key="f.label" v-show="f.values.length">
                <p class="text-xs uppercase tracking-widest text-zinc-400">{{ f.label }}</p>
                <div class="mt-1 flex flex-wrap gap-1.5">
                  <span v-for="v in f.values" :key="v" class="rounded bg-zinc-900 px-2 py-0.5 text-xs text-zinc-300">{{ v }}</span>
                </div>
              </div>
              <div v-if="(d.knowledge.rules || []).length">
                <p class="text-xs uppercase tracking-widest text-zinc-400">
                  Restricciones de producción ({{ d.knowledge.rules.length }})
                </p>
                <ul class="mt-1 list-disc space-y-0.5 pl-4 text-zinc-400">
                  <li v-for="(r, i) in d.knowledge.rules" :key="i">{{ r.rule || r }}</li>
                </ul>
              </div>
              <div v-if="(d.knowledge.prohibitions || []).length">
                <p class="text-xs uppercase tracking-widest text-zinc-400">Prohibiciones</p>
                <ul class="mt-1 list-disc space-y-0.5 pl-4 text-zinc-400">
                  <li v-for="(p, i) in d.knowledge.prohibitions" :key="i">{{ p }}</li>
                </ul>
              </div>
            </template>
          </div>
          <pre v-if="sourceOpen[d.id]" class="mt-3 overflow-x-auto whitespace-pre-wrap rounded-md bg-zinc-950 p-3 text-xs leading-relaxed text-zinc-400">{{ sourceText[d.id] || 'Cargando fuente…' }}</pre>
        </div>
      </div>
      <p v-else class="mt-4 text-sm text-zinc-400">Sin documentos técnicos subidos.</p>
    </section>

    <section class="mt-6 rounded-xl border border-zinc-800 bg-zinc-900/40 p-5">
      <h2 class="text-xs uppercase tracking-widest text-amber-300">Docencia — Gemini aprende de tu feedback</h2>
      <p class="mt-1 text-sm text-zinc-400">Cada aprobación/descarte ajusta el prompt final con ejemplos reales. Estado del fine-tune y del corpus de ejemplos.</p>

      <div class="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div class="rounded-lg bg-zinc-950/60 p-4">
          <p class="text-xs uppercase tracking-widest text-zinc-400">Gemini</p>
          <p class="mt-1 text-sm font-bold" :class="store.geminiStats?.gemini_enabled ? 'text-emerald-400' : 'text-red-400'">
            {{ store.geminiStats?.gemini_enabled ? 'habilitado' : 'no habilitado' }}
          </p>
          <p class="mt-1 text-xs text-zinc-400">{{ (store.geminiStats?.total_examples ?? 0) }} ejemplos en el corpus</p>
        </div>
        <div class="rounded-lg bg-zinc-950/60 p-4">
          <p class="text-xs uppercase tracking-widest text-zinc-400">Fine-tune</p>
          <p class="mt-1 text-sm font-bold" :class="store.finetuneStatus?.ready ? 'text-emerald-400' : 'text-amber-300'">
            {{ store.finetuneStatus?.ready ? 'modelo listo' : 'entrenando / pendiente' }}
          </p>
          <p class="mt-1 text-xs text-zinc-400">
            {{ store.finetuneStatus?.total_examples ?? 0 }}/{{ store.finetuneStatus?.min_required ?? '—' }} ejemplos
            <template v-if="store.finetuneStatus?.model_name"> · {{ store.finetuneStatus.model_name }}</template>
          </p>
          <p v-if="store.finetuneStatus?.message" class="mt-1 text-xs text-zinc-400">{{ store.finetuneStatus.message }}</p>
        </div>
        <div class="rounded-lg bg-zinc-950/60 p-4">
          <p class="text-xs uppercase tracking-widest text-zinc-400">Corpus por categoría</p>
          <p class="mt-1 text-xs text-zinc-300" v-if="Object.keys(byCategory).length">
            {{ Object.entries(byCategory).map(([k, v]) => `${k.split(':')[0]}:${v}`).join(' · ') }}
          </p>
          <p v-else class="mt-1 text-xs text-zinc-400">Sin datos.</p>
        </div>
      </div>

      <div class="mt-4">
        <h3 class="text-sm font-semibold text-zinc-300">Ejemplos recientes ({{ store.geminiExamples.length }})</h3>
        <div v-if="store.geminiExamples.length" class="mt-2 space-y-2">
          <div v-for="ex in store.geminiExamples" :key="ex.id" class="flex items-center gap-3 rounded-lg bg-zinc-950/60 px-3 py-2">
            <div class="min-w-0 flex-1">
              <p class="truncate text-xs text-zinc-300"><span class="text-zinc-400">{{ ex.category }}</span>{{ ex.genero ? ' · ' + ex.genero : '' }} — {{ ex.tipo || ex.name }}</p>
              <p class="mt-0.5 truncate text-xs text-zinc-400" :title="ex.input_context">{{ ex.input_context }}</p>
            </div>
            <span class="shrink-0 text-xs text-zinc-400">mejora {{ ex.score_before }} → {{ ex.score_after }}</span>
            <button @click="delExample(ex)" class="shrink-0 rounded px-2 py-1 text-xs text-red-400 hover:bg-red-950/40 hover:underline">eliminar</button>
          </div>
        </div>
        <p v-else class="mt-2 text-sm text-zinc-400">Sin ejemplos aún — aparecen cuando aprobás piezas.</p>
      </div>
    </section>
  </div>
</template>
<script setup>
import { onMounted, ref, computed } from "vue"
import { useStudioStore } from "../stores/studio"
import { api } from "../services/api"
import { fmtEta, estimateRemainingMs } from "../services/format"
const store = useStudioStore()
const byCategory = computed(() => store.geminiStats?.by_category || {})

const techDocKey = (d) => {
  const hash = [d?.content_hash, d?.doc_hash]
    .map((value) => String(value ?? '').trim())
    .find(Boolean)
  return hash ? hash.toLowerCase() : null
}
const techDocsWithCounts = computed(() => {
  const docs = Array.isArray(store.techDocs) ? store.techDocs : []
  const keys = docs.map(techDocKey)
  const counts = new Map()
  keys.forEach((key) => {
    if (key) counts.set(key, (counts.get(key) || 0) + 1)
  })
  return docs.map((d, index) => ({
    ...d,
    duplicateCount: keys[index] ? (counts.get(keys[index]) || 1) : 1,
  }))
})

const newTitle = ref("")
const newFile = ref(null)
const uploading = ref(false)
const uploadMsg = ref("")
const uploadErr = ref(false)
const upPct = ref(0)
const upDone = ref(false)
const upStart = ref(Date.now())
const tick = ref(Date.now())
const UPLOAD_DEADLINE_MS = 15 * 60 * 1000 // techo de seguridad (no se muestra)
let timer = null
const upRemaining = computed(() => {
  void tick.value
  // ETA realista: subida de bytes + extracción de texto + LLM del doc técnico.
  // Estimamos a partir del % ya subido y el tiempo transcurrido cuando hay
  // datos; si el backend no manda progreso aún, corta cuenta con techo ~5 min.
  const elapsed = tick.value - upStart.value
  const pct = Number(upPct.value ?? 0)
  if (pct > 0 && elapsed > 0) {
    const eta = estimateRemainingMs(pct, elapsed)
    if (eta != null) { const f = fmtEta(eta); if (f) return f }
  }
  const s = Math.max(0, Math.round((upStart.value + 5 * 60 * 1000 - tick.value) / 1000))
  return s >= 60 ? `~${Math.floor(s / 60)} min ${s % 60}s` : `${s}s`
})
const sourceOpen = ref({})
const sourceText = ref({})
const analysisOpen = ref({})

function toggleAnalysis(id) {
  analysisOpen.value = { ...analysisOpen.value, [id]: !analysisOpen.value[id] }
}

const DESIGN_FIELD_KEYS = [
  { key: 'paleta_dominante', label: 'Paleta dominante', cap: 10 },
  { key: 'motivos', label: 'Motivos y formas', cap: 10 },
  { key: 'materiales', label: 'Materiales', cap: 8 },
  { key: 'tecnicas_artisticas', label: 'Técnicas artísticas', cap: 8 },
]

function designFields(d) {
  const k = (d && d.knowledge) || {}
  return DESIGN_FIELD_KEYS.map(({ key, label, cap }) => ({
    label,
    values: (Array.isArray(k[key]) ? k[key] : []).map(String).filter(Boolean).slice(0, cap),
  }))
}

async function toggleSource(id) {
  if (sourceOpen.value[id]) { sourceOpen.value[id] = false; return }
  sourceOpen.value = { ...sourceOpen.value, [id]: true }
  if (sourceText.value[id] == null) {
    try {
      sourceText.value = { ...sourceText.value, [id]: await api.techDocSourceText(id) }
    } catch (e) {
      sourceText.value = { ...sourceText.value, [id]: `Error al leer la fuente: ${e.message}` }
    }
  }
}

async function delExample(ex) {
  if (!confirm(`Eliminar el ejemplo «${ex.tipo || ex.id}»?`)) return
  try { await store.deleteGeminiExample(ex.id) }
  catch { /* error ya en store.error */ }
}

function statusLabel(s) {
  return { analyzed: "analizado", extracting: "analizando", failed: "falló análisis", extraction_error: "sin texto" }[s] || s
}
function statusClass(s) {
  const map = {
    analyzed: "bg-emerald-950 text-emerald-300",
    extracting: "bg-amber-950 text-amber-300",
    failed: "bg-orange-950 text-orange-300",
    extraction_error: "bg-red-950 text-red-300",
  }
  return map[s] || "bg-zinc-800 text-zinc-400"
}

const garmentOptions = {
  tshirt: 'Remera',
  hoodie: 'Hoodie',
  longsleeve: 'Longsleeve',
  totebag: 'Tote bag',
  cap: 'Gorra',
  poster: 'Poster',
}
const garmentLabel = (g) => garmentOptions[g] || g || '—'

const lsName = ref("")
const lsGarment = ref("tshirt")
const lsFront = ref(null)
const lsBack = ref(null)
const lsRefs = ref([])
const lsUploading = ref(false)
const lsMsg = ref("")
const lsErr = ref(false)
const lsLoading = ref(false)
const lsBroken = ref({})

function pickRefs(e) {
  lsRefs.value = Array.from(e.target.files || []).slice(0, 3)
}

const STYLE_SIDE_ORDER = ["frente", "reverso", "ref1", "ref2", "ref3"]

function stylePreviewUrls(s) {
  const sides = s.sides || []
  const objs = s.minio_objects || {}
  const found = []
  for (const k of STYLE_SIDE_ORDER) {
    if (sides.includes(k) || objs[k]) found.push(k)
  }
  for (const k of Object.keys(objs)) {
    if (!STYLE_SIDE_ORDER.includes(k) && !found.includes(k)) found.push(k)
  }
  return found.map(k => `/api/skills/styles/${s.id}/image/${k}`)
}

function okSkipPreviews(s) {
  return stylePreviewUrls(s).filter(u => !lsBroken[`${s.id}:${u}`])
}

function stylePreviewUrl(s) {
  const urls = stylePreviewUrls(s)
  return urls.length ? urls[0] : null
}

function refCount(s) {
  return s.reference_count || (s.sides && s.sides.length) || Object.keys(s.minio_objects || {}).length || 0
}

function onImgError(s, e) {
  const u = e && e.target && e.target.src
  if (u) {
    const key = `${s.id}:${u}`
    lsBroken.value = { ...lsBroken.value, [key]: true }
  } else {
    lsBroken.value = { ...lsBroken.value, [s.id]: true }
  }
}

async function reloadLearned() {
  lsLoading.value = true
  try { await store.loadLearnedStyles() } finally { lsLoading.value = false }
}

// v73.6 — edición REACTIVA en vivo (el form inline del tile 132 la llama).
// MisMO patrón que delLearnedStyle (359-365): try/catch → TRUE sec para que el
// formulario cierre (editingId=null) SOLO si el PUT 200 llegó; si NO → la celda
// del v-for NO se re-renderiza con :key (el PUT falló) pero lsErr/lsMsg muestran
// el detail del gateway SIN recargar la página = "tiempo real" de la edición,
// con el mismo contrato de error que ya conocés de eliminar.
const editingId = ref(null)

async function saveLearnedEdit(s) {
  lsErr.value = false; lsMsg.value = ''
  try {
    await api.updateLearnedStyle(s.id, {
      name:                s.name,
      description:         s.description,
      prompt_modifier:     s.prompt_modifier,
      negative_modifier:   s.negative_modifier,
      garment_type:        s.garment_type,
    })
    editingId.value = null
    await reloadLearned()
  } catch (e) {
    lsErr.value = true
    lsMsg.value = e.message || 'No se pudo guardar la edición'
  }
}

async function doLearnStyle() {
  if (!lsName.value.trim()) return
  lsUploading.value = true
  lsMsg.value = ""
  lsErr.value = false
  const fd = new FormData()
  fd.append("name", lsName.value.trim())
  fd.append("garment_type", lsGarment.value)
  if (lsFront.value) fd.append("front", lsFront.value)
  if (lsBack.value) fd.append("back", lsBack.value)
  lsRefs.value.forEach(f => fd.append("images", f))
  try {
    const r = await api.learnStyle(fd)
    lsMsg.value = r.message || "Estilo aprendido"
    await reloadLearned()
    lsName.value = ""
    lsGarment.value = "tshirt"
    lsFront.value = null
    lsBack.value = null
    lsRefs.value = []
  } catch (e) {
    lsErr.value = true
    lsMsg.value = e.message
  } finally {
    lsUploading.value = false
  }
}

async function delLearnedStyle(s) {
  if (!confirm(`Eliminar el estilo aprendido '${s.name}'?`)) return
  try {
    await api.deleteLearnedStyle(s.id)
    await reloadLearned()
  } catch (e) {
    lsErr.value = true
    lsMsg.value = e.message
  }
}

async function doUpload() {
  if (!newFile.value) return
  uploading.value = true
  uploadMsg.value = ""
  uploadErr.value = false
  upPct.value = 0
  upDone.value = false
  const t0 = Date.now()
  upStart.value = t0
  tick.value = t0
  timer = setInterval(() => { tick.value = Date.now() }, 1000)
  try {
    // onProgress cubre SOLO los bytes; cuando llegan al 100% el request aún
    // sigue en el servidor (extrayendo texto + LLM). Por eso el mensaje cambia
    // a "analizando" y corre un reloj aparte: sin eso el usuario ve la barra
    // en 100% y asume que terminó, cuando el análisis puede tardar minutos.
    const r = await api.uploadTechDoc(newFile.value, newTitle.value, {
      onProgress: (loaded, total) => {
        if (total) upPct.value = Math.round((loaded / total) * 100)
      },
    })
    upDone.value = true
    upPct.value = 100
    uploadMsg.value = r.message
    await store.loadTechDocs()
    newFile.value = null
    newTitle.value = ""
  } catch (e) {
    uploadErr.value = true
    uploadMsg.value = e.message
    await store.loadTechDocs()
  } finally {
    if (timer) { clearInterval(timer); timer = null }
    uploading.value = false
  }
}

async function doDelete(d) {
  if (!confirm(`Eliminar '${d.title}'?`)) return
  try {
    await api.deleteTechDoc(d.id)
    await store.loadTechDocs()
  } catch (e) {
    uploadErr.value = true
    uploadMsg.value = e.message
  }
}

onMounted(() => {
  store.loadTrends(); store.loadSkills(); store.loadTechDocs(); reloadLearned()
  store.loadGeminiPanel().catch(() => {})
})
</script>
