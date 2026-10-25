import { defineStore } from 'pinia'
import { api, humanError } from '../services/api'
import { fmtEta, estimateRemainingMs } from '../services/format'

const IDEA_KEY = 'bookmerch:idea'

// Conexión SSE de la escena en vivo (F1). Vive FUERA del state a propósito:
// un EventSource no es serializable y no tiene nada que hacer en el store
// reactivo; sólo necesitamos una referencia para poder cerrarlo.
let _liveEs = null

// Token del vigilante de build (F3). El build no lo maneja pollDesign sino el
// canal en vivo, así que si el EventSource se cae (proxy, recarga de red,
// el navegador lo corta) el diseño queda 'building' en pantalla para siempre
// aunque el forjado haya terminado. El token sirve para que un vigilante viejo
// no pise al nuevo si el usuario reconstruye mientras el otro sigue vivo.
let _buildWatchToken = 0

// Las dos listas responden preguntas DISTINTAS, y por eso un estado puede —y a
// veces debe— estar en una y no en la otra. Tenerlas separadas y nombradas
// evita el error de meter 'awaiting_approval' en las dos (pasaba: el diseño
// aparece simultáneamente "en curso" y "terminado", y el panel de sistema
// reportaba el pipeline ocupado sin que lo estuviera).
//
//   DESIGN_TERMINAL → el render terminó de produceirse: pollDesign deja de
//                     consultar. 'awaiting_approval' SÍ va acá: la imagen ya
//                     existe, lo único que falta es que un humano la apruebe.
//   DESIGN_INFLIGHT → hay trabajo real corriendo en la máquina (spinner, pipeline
//                     ocupado). 'awaiting_approval' NO va acá: no ocupa nada.
//                     'building' sí: el forge está usando la GPU.
export const DESIGN_INFLIGHT = ['queued', 'refining_prompt', 'generating', 'processing', 'building']
export const DESIGN_TERMINAL = ['done', 'awaiting_approval', 'error']

export function designPhaseLabel(status) {
  const map = {
    queued: 'Encargado el diseño — en cola…',
    refining_prompt: 'Refinando prompt con el LLM…',
    generating: 'Pintando en Flux… (1–4 min)',
    building: 'Construyendo la camiseta — las capas van apareciendo…',
    awaiting_approval: '¡Render listo! Esperando aprobación',
    done: 'Diseño listo ✓',
    error: 'El diseño falló',
  }
  return map[status] || status || '—'
}

export function bookStatusLabel(status, progress) {
  const map = {
    uploaded: 'Libro subido',
    queued: 'En cola…',
    extracting: 'Extrayendo texto del PDF…',
    analyzing: 'Analizando la obra (lectura completa)…',
    generating_ideas: 'Componiendo las ideas de merch…',
    done: 'Análisis completo',
    error: 'Error en el análisis',
  }
  const base = map[status] || status || '…'
  return progress != null ? `${base} (${progress}%)` : base
}

// ETA estimada a partir del progreso real; null si aún no hay dato. Acá el
// deadline fijo era engañoso ("faltan ~45 min" cuando el job tarda 3) — el
// backend reporta progress por etapas, así que esto refleja mejor la realidad.
export function etaLabel(ms) {
  return fmtEta(ms)
}

function readPendingIdea() {
  const raw = window.sessionStorage.getItem(IDEA_KEY)
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw)
    if (parsed && parsed.idea && parsed.book_id) {
      return { idea: parsed.idea, book_id: parsed.book_id }
    }
    // Compatibilidad con la clave vieja: solo la idea, sin book_id.
    return { idea: parsed, book_id: null }
  } catch {
    return null
  }
}

export const useStudioStore = defineStore('studio', {
  state: () => ({
    books: [],
    ideas: [],
    gallery: [],
    genreBlocks: [],
    trends: [],
    skills: [],
    techDocs: [],
    learnedStyles: [],
    jobs: [],
    services: [],
    selectedBookId: null,
    selectedBook: null,
    currentIdea: null,
    loading: false,
    seeding: false,
    seedingMessage: '',
    seedingStatus: '',
    seedingProgress: 0,
    uploading: false,
    uploadProgress: 0,
    uploadLoaded: 0,
    uploadTotal: 0,
    design: null,
    designPolling: false,
    designError: '',
    // F3: "Construir camiseta" en vuelo. El botón queda bloqueado mientras
    // corre, pero el forjado NO bloquea la pantalla: se mira cómo crecen las
    // capas por el canvas.
    buildingShirt: false,
    // Avance del forjado. El canal en vivo sólo cambiaba cuando salía una capa,
    // así que entre capa y capa la pantalla se quedaba muda varios minutos y
    // no había forma de saber si seguía trabajando. Ahora el worker manda el %
    // y en qué fase está, y esto lo muestra sin adivinar.
    buildProgress: 0,
    buildPhase: '',
    // F2: bitácora de quién cambió qué y por qué (agente o arrastre manual).
    agentLog: [],
    error: '',
    // EJ-7: sistema / cola / docencia / knowledge
    system: null,
    gpuQueue: null,
    geminiStats: null,
    geminiExamples: [],
    finetuneStatus: null,
    knowledgeBackups: [],
    catalogPending: false,
    catalogUrl: '',
    // FASE 1 (v2): feedback de ideas persistido en la sesión (mapa por book:idea).
    ideaFeedback: {},
    // FASE 1.5: verdad del server — { [bookId]: {like, dislike} }
    feedbackCounts: {},
  }),
  actions: {
    async loadBooks() {
      this.loading = true; this.error = ''
      try {
        const list = (await api.listBooks()) || []
        this.books = list.map((b) => ({
          ...b,
          id: b.id || b.book_id,
          titulo: b.titulo || b.filename || 'Libro sin título',
          autor: b.autor || '',
          genero: b.genero || b.status || '—',
          epoca: b.epoca || '',
          ideas: b.ideas || [],
        }))
      } catch (e) {
        // El mensaje ya viene traducido desde api.js. No dejar que un error
        // de red haga parecer que no hay libros.
        this.error = e?.message || 'No se pudo cargar la biblioteca.'
      }
      finally { this.loading = false }
    },

    async openBook(id) {
      this.selectedBookId = id
      this.ideas = []
      this.loading = true; this.error = ''
      try {
        const r = await api.getBookStatus(id)
        const an = r.analysis
        this.selectedBook = {
          id: r.book_id, book_id: r.book_id, filename: r.filename,
          status: r.status, progress: r.progress, error: r.error,
          titulo: an?.titulo || r.filename || 'Libro',
          autor: an?.autor || '',
          genero: an?.genero || '',
          epoca: an?.epoca || '',
          paleta_sugerida: an?.paleta_sugerida || [],
        }
        this.ideas = r.ideas || []
      } catch (e) { this.error = e.message }
      finally { this.loading = false }
    },

    openGallery(id) { return this.openBook(id) },

    async uploadBook(file) {
      this.uploading = true; this.error = ''
      this.uploadProgress = 0; this.uploadLoaded = 0
      this.uploadTotal = file.size || 0
      try {
        const r = await api.uploadBook(file, {
          onProgress: (loaded, total) => {
            this.uploadLoaded = loaded
            this.uploadTotal = total || this.uploadTotal
            this.uploadProgress = total ? Math.round((loaded / total) * 100) : 0
          },
        })
        // El archivo ya está en el servidor: la barra de subida llega a 100 y
        // ahora empieza la barra de análisis, que es otra fase.
        this.uploadProgress = 100
        await this.loadBooks()
        const nuevo = this.books.find((b) => b.id === r.book_id)
        if (nuevo) this.selectedBook = nuevo
        return r
      } catch (e) { this.error = e.message; throw e }
      finally { this.uploading = false }
    },

    async seedIdeas(bookId, opts = {}) {
      const bid = bookId || this.selectedBookId
      if (!bid) return
      this.selectedBookId = bid
      this.seeding = true; this.error = ''
      this.seedingMessage = 'Encargando el análisis (web research incluido)…'
      this.seedingStatus = ''
      this.seedingProgress = 0
      const forceRegen = opts.force_regenerate !== false
      const started = Date.now()
      // Techo generoso, no un timeout de UI. Antes eran 6 min: con un libro de
      // 305 páginas el backend seguía trabajando a los 8 min y la barra se
      // congelaba en 65% para siempre, que se ve idéntico a "se colgó". Un
      // trabajo legítimamente largo tiene que seguir mostrando avance; si de
      // verdad se traba, el backend lo marca como error y lo vemos abajo.
      const deadline = Date.now() + 45 * 60 * 1000 // techo de seguridad (no se muestra)
      const remaining = () => {
        const s = Math.max(0, Math.round((deadline - Date.now()) / 1000))
        return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60}s` : `${s}s`
      }
      try {
        const r = await api.analyzeBook(bid, forceRegen)
        while (Date.now() < deadline) {
          await new Promise((res) => setTimeout(res, 3000))
          const s = await api.getBookStatus(bid)
          this.seedingStatus = s.status
          this.seedingProgress = s.progress ?? 0
          this.seedingMessage = `${bookStatusLabel(s.status, s.progress)} · faltan ${etaLabel(estimateRemainingMs(s.progress, Date.now() - started)) || `~${remaining()}`}`
          if (s.ideas?.length) {
            this.ideas = s.ideas
            const secs = Math.round((Date.now() - started) / 1000)
            this.seedingMessage = `¡${s.ideas.length} ideas listas en ${Math.floor(secs / 60)} min ${secs % 60}s!`
            await this.openBook(bid)
            return r
          }
          if (s.status && ['done', 'error', 'failed'].includes(s.status)) {
            if (!s.ideas?.length && ['error', 'failed'].includes(s.status)) {
              this.error = s.error || `El análisis terminó con estado ${s.status}`
            }
            this.seedingMessage = bookStatusLabel(s.status)
            return r
          }
        }
        const final = await api.getBookStatus(bid)
        this.ideas = final.ideas || []
        this.seedingMessage = `Sigue trabajando (faltan ${etaLabel(estimateRemainingMs(final.progress, Date.now() - started)) || `~${remaining()}`}). Podés seguir con la biblioteca.`
        return r
      } catch (e) { this.error = humanError(e) }
      finally { this.seeding = false }
    },

    async loadGallery() {
      this.loading = true; this.error = ''
      try { this.gallery = (await api.listGallery()) || [] }
      catch (e) { this.error = e.message } finally { this.loading = false }
    },

    async loadJobs() {
      this.loading = true; this.error = ''
      try {
        const list = (await api.listDesigns()) || []
        this.jobs = list.map((j) => ({
          ...j,
          id: j.id,
          book_title: j.book_id,
          status: j.status,
          ideas_count: j.idea_index,
          corr_id: j.idea_nombre || j.design_id,
          image_url: j.image_url || null,
          idea_nombre: j.idea_nombre || '',
          error: j.error || '',
        }))
      } catch (e) { this.error = e.message } finally { this.loading = false }
    },

    async loadGenreBlocks() {
      this.loading = true; this.error = ''
      try {
        const r = await api.getGenreBlocks()
        this.genreBlocks = (r?.blocks || []).map((b) => ({
          ...b,
          genero: b.label,
          descripcion: b.visual_tone || 'Bloque literario con estilos visuales propios.',
          estilos: b.genres || [],
          tonos: b.color_hint ? [b.color_hint] : [],
        }))
      } catch (e) { this.error = e.message } finally { this.loading = false }
    },

    async loadTrends() {
      this.loading = true; this.error = ''
      try {
        const r = await api.getTrends()
        this.trends = (r?.trends || []).map((t) => ({
          ...t,
          nombre: t.label,
          impacto: Math.max(0, Math.min(100, (t.commercial_score || 5) * 10)),
        }))
      } catch (e) { this.error = e.message } finally { this.loading = false }
    },

    async loadSkills() {
      this.loading = true; this.error = ''
      try {
        const r = await api.getSkills()
        const obj = r?.skills || {}
        this.skills = Object.entries(obj).map(([id, s]) => ({
          id,
          nombre: s?.name || id,
          nivel: 'Disponible',
          descripcion: s?.description || '',
          icon: s?.icon || '',
        }))
      } catch (e) { this.error = e.message } finally { this.loading = false }
    },

    async loadTechDocs() {
      this.loading = true; this.error = ''
      try {
        const r = await api.techDocs()
        this.techDocs = Array.isArray(r) ? r : (r?.docs || [])
      } catch (e) { this.error = e.message } finally { this.loading = false }
    },

    async loadLearnedStyles() {
      this.loading = true; this.error = ''
      try { this.learnedStyles = (await api.getLearnedStyles()) || [] }
      catch (e) { this.error = e.message } finally { this.loading = false }
    },

    async loadServices() {
      this.loading = true; this.error = ''
      try { this.services = (await api.getServices()) || [] }
      catch (e) { this.error = e.message } finally { this.loading = false }
    },

    async loadStudio() {
      await Promise.all([this.loadGenreBlocks(), this.loadTrends(), this.loadSkills(), this.loadServices()])
    },

    async loadPending() {
      if (!this.books.length) await this.loadBooks().catch(() => {})
      try {
        const pending = readPendingIdea()
        if (pending) {
          this.currentIdea = pending.idea
          if (pending.book_id) {
            this.selectedBookId = pending.book_id
            try {
              await this.openBook(pending.book_id)
            } catch {
              // El libro ya no existe (p.ej. base reiniciada): no dejamos el
              // Studio atrapado en un error. Descartamos la idea obsoleta para
              // que el usuario vea el estado vacío con su llamada a la acción.
              this.forgetIdea()
              return
            }
            // openBook no lanza, pero deja this.error si falló: si el libro no
            // está en la lista real, la idea es obsoleta → la descartamos.
            if (this.error) {
              this.forgetIdea()
              return
            }
          }
        }
      } catch { /* noop */ }
    },

    // Descarta la idea pendiente (incluye sessionStorage) y deja el Studio
    // en estado navegable en vez de mostrar un error irrecuperable.
    forgetIdea() {
      this.currentIdea = null
      this.selectedBookId = null
      this.ideas = []
      this.error = ''
      this.designError = ''
      try { window.sessionStorage.removeItem(IDEA_KEY) } catch { /* noop */ }
    },

    // Cierra el panel de resultado y devuelve al usuario a la idea, para poder
    // volver a generar sin perder el contexto.
    backToIdea() {
      this.design = null
      this.designError = ''
      this.catalogUrl = ''
      this.designPolling = false
    },

    clearError() { this.error = '' },

    selectIdea(idea) {
      this.currentIdea = idea
      try {
        window.sessionStorage.setItem(IDEA_KEY, JSON.stringify({
          idea,
          book_id: this.selectedBookId || null,
        }))
      } catch { /* noop */ }
    },

    async generateArt(opts = {}) {
      if (!this.selectedBookId || !this.currentIdea) {
        this.error = 'Seleccioná un libro y una idea primero'
        return
      }
      this.loading = true; this.error = ''; this.designError = ''
      const idx = this.ideas.findIndex((i) => i.nombre === this.currentIdea.nombre)
      try {
        return await api.generateDesign({
          book_id: this.selectedBookId,
          idea_index: idx >= 0 ? idx : (opts.idea_index ?? 0),
          garment: opts.garment || 'tshirt',
          style: opts.style || 'lineart',
          custom_prompt: opts.custom_prompt || '',
          learned_style_id: opts.learned_style_id || '',
          garment_color: opts.garment_color || '1A1A1A',
          trend_key: opts.trend_key || '',
        })
      } catch (e) { this.error = humanError(e); throw e }
      finally { this.loading = false }
    },

    async pollDesign(designId, opts = {}) {
      const interval = opts.interval ?? 4000
      // Antes 6 min. Flux en una 4050 con lowvram tarda legítimamente varios
      // minutos por imagen y a veces hay cola: 6 min cortaba con jobs que iban
      // bien y el usuario veía "tarda demasiado" sobre un render que salía a
      // los 7. Mismo criterio que en seedIdeas: el techo es para no colgarse
      // para siempre, no para abandonar trabajo sano.
      const timeoutMs = opts.timeoutMs ?? 20 * 60 * 1000
      this.designPolling = true
      this.designError = ''
      this.design = null
      const started = Date.now()
      try {
        while (Date.now() - started < timeoutMs) {
          const d = await api.getDesignDetail(designId)
          // La escena en vivo (SSE) puede haber puesto capas que el detalle
          // todavía no tiene persistidas (se guardan al final). No las pisamos
          // con un null: preservamos lo que ya mostró el canvas hasta que el
          // grafo definitivo llegue a la fila del diseño.
          const prevScene = this.design?.id === d?.id ? this.design.scene : null
          this.design = (d?.scene || !prevScene) ? d : { ...d, scene: prevScene }
          const st = d?.status
          if (DESIGN_TERMINAL.includes(st)) {
            if (st === 'error') {
              this.designError = d.error || 'El diseño falló en Flux. Revisá el historial.'
            }
            if (st === 'done' || st === 'awaiting_approval') {
              await this.loadJobs().catch(() => {})
            }
            this.stopLiveScene()
            return d
          }
          await new Promise((r) => setTimeout(r, interval))
        }
        this.designError = 'La generación tarda demasiado. Revisá el estado en el historial.'
        return this.design
      } catch (e) {
        this.designError = e.message
        return null
      } finally {
        this.designPolling = false
      }
    },

    // F2: aplica deltas al grafo y adopta la versión del servidor. La IA y la
    // persona pasan por acá, así siempre hay una sola verdad.
    async mutateDesign(designId, deltas) {
      if (!designId || !deltas?.length) return null
      try {
        const r = await api.mutateDesign(designId, deltas)
        if (r?.scene && this.design?.id === designId) {
          this.design = { ...this.design, scene: r.scene }
        }
        // Mismo feed que el SSE: un cambio manual también queda anotado con su
        // motivo, así se puede ver la secuencia completa de decisiones.
        if (r?.notes?.length) this._pushAgentNotes(r.notes, designId)
        return r
      } catch (e) {
        this.designError = humanError(e)
        return null
      }
    },

    // F2: las notas llegan por SSE (agente) o por la respuesta (arrastre).
    // Un solo acumulador para las dos, con tope para no crecer sin fin.
    _pushAgentNotes(notes, designId) {
      if (this.design?.id !== designId) return
      for (const n of notes) this.agentLog.push({ ...n, ts: Date.now() / 1000 })
      if (this.agentLog.length > 30) {
        this.agentLog.splice(0, this.agentLog.length - 30)
      }
    },

    // F1: escucha la escena en vivo mientras el worker compone. Cada hito
    // (héroe listo, cada extra, plan, compositor) actualiza el canvas sin
    // esperar al render final. La fuente cierra sola al recibir done.
    startLiveScene(designId) {
      this.stopLiveScene()
      if (!designId || typeof EventSource === 'undefined') return
      try {
        const es = new EventSource(`/api/designs/${encodeURIComponent(designId)}/live`)
        _liveEs = es
        es.onmessage = (ev) => {
          let payload
          try { payload = JSON.parse(ev.data) } catch { return }
          if (payload?.scene && this.design?.id === designId) {
            this.design = { ...this.design, scene: payload.scene }
          }
          // F2: el canal trae el porqué de cada cambio. Un copiloto que mueve
          // cosas sin explicar no es un copiloto, así que cada nota se muestra
          // junto al canvas.
          if (payload?.notes?.length) this._pushAgentNotes(payload.notes, designId)
          // F3: la barra del forjado. El worker publica % y fase en cada hito;
          // si el canal se cae, el vigilante de abajo los trae desde la fila.
          if (payload?.progress != null && payload.status === 'building') {
            this.buildProgress = Number(payload.progress) || 0
            if (payload.phase) this.buildPhase = payload.phase
          }
          // F3: al cerrar el canal hay que volver a leer la fila. El status que
          // viaja por SSE no siempre es el final —un forjado a medias publica
          // "error" pero deja el diseño en awaiting_approval para que se pueda
          // retomar—, así que la fuente de verdad es la design, no el stream.
          if (payload?.done) {
            this.stopLiveScene()
            // El vigilante del build ya salio por su cuenta: invalidarlo para
            // que no siga preguntando durante los próximos 4 s.
            _buildWatchToken++
            if (this.design?.id === designId) {
              api.getDesignDetail(designId).then((d) => {
                if (this.design?.id !== designId) return
                const prevScene = this.design.scene
                this.design = (d?.scene || !prevScene) ? d : { ...d, scene: prevScene }
              }).catch(() => {})
            }
          }
        }
        es.onerror = () => this.stopLiveScene()
      } catch { /* EventSource no disponible: el polling sigue funcionando solo */ }
    },

    stopLiveScene() {
      if (_liveEs) {
        try { _liveEs.close() } catch { /* noop */ }
        _liveEs = null
      }
    },

    async loadFeedbackCounts(bookId) {
      if (!bookId) return null
      try {
        const r = await api.getIdeaCounts(bookId)
        if (r?.counts) this.feedbackCounts[bookId] = r.counts
        return r?.counts || null
      } catch { return null }
    },

    async sendFeedback(bookId, ideaIndex, action) {
      const key = `${bookId}:${ideaIndex}`
      const prev = this.ideaFeedback[key] || null
      this.ideaFeedback[key] = action
      try {
        const r = await api.sendIdeaFeedback({ book_id: bookId, idea_index: ideaIndex, action })
        if (r?.counts) this.feedbackCounts[bookId] = { ...(this.feedbackCounts[bookId] || {}), ...r.counts }
        return r
      } catch (e) {
        if (prev) this.ideaFeedback[key] = prev
        else delete this.ideaFeedback[key]
        throw e
      }
    },

    async loadMoreIdeas(bookId, opts = {}) {
      const bid = bookId || this.selectedBookId
      if (!bid) return
      this.selectedBookId = bid
      this.seeding = true; this.error = ''
      this.seedingMessage = 'Encargando más ideas…'
      this.seedingStatus = ''
      this.seedingProgress = 0
      const started = Date.now()
      try {
        const r = await api.moreIdeas(bid, opts)
        const deadline = Date.now() + 10 * 60 * 1000
        const remaining = () => {
          const s = Math.max(0, Math.round((deadline - Date.now()) / 1000))
          return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60}s` : `${s}s`
        }
        const before = this.ideas.length
        while (Date.now() < deadline) {
          await new Promise((res) => setTimeout(res, 5000))
          const s = await api.getBookStatus(bid)
          this.seedingStatus = s.status
          this.seedingProgress = s.progress ?? 0
          if (s.ideas?.length > before) {
            const secs = Math.round((Date.now() - started) / 1000)
            this.seedingMessage = `¡${s.ideas.length} ideas en total en ${secs}s!`
            await this.openBook(bid)
            return r
          }
          if (s.ideas?.length) this.ideas = s.ideas
          this.seedingMessage = `${bookStatusLabel(s.status, s.progress)} · faltan ${etaLabel(estimateRemainingMs(s.progress, Date.now() - started)) || `~${remaining()}`}`
          if (s.ideas?.length && ['done', 'error', 'failed'].includes(s.status)) {
            this.seedingMessage = `Análisis terminado — ${s.ideas.length} ideas`
            return r
          }
        }
        this.error = 'Las ideas extra tardan demasiado. Revisá la biblioteca.'
        return r
      } catch (e) { this.error = humanError(e) }
      finally { this.seeding = false }
    },

    async generateVariations(bookId, ideaIndex, n = 3, opts = {}) {
      const bid = bookId || this.selectedBookId
      if (bid == null || ideaIndex == null) return
      this.selectedBookId = bid
      this.seeding = true; this.error = ''
      this.seedingMessage = 'Generando variaciones…'
      this.seedingStatus = ''
      this.seedingProgress = 0
      const started = Date.now()
      const before = this.ideas.length
      try {
        const r = await api.generateVariations(bid, ideaIndex, n)
        const deadline = Date.now() + 8 * 60 * 1000
        const remaining = () => {
          const s = Math.max(0, Math.round((deadline - Date.now()) / 1000))
          return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60}s` : `${s}s`
        }
        while (Date.now() < deadline) {
          await new Promise((res) => setTimeout(res, 5000))
          const s = await api.getBookStatus(bid)
          this.seedingStatus = s.status
          this.seedingProgress = s.progress ?? 0
          if (s.ideas?.length > before) {
            const newOnes = s.ideas.slice(before).map((i) => ({ ...i, variacion: true }))
            this.ideas = [...s.ideas.slice(0, before), ...newOnes]
            const secs = Math.round((Date.now() - started) / 1000)
            this.seedingMessage = `¡${newOnes.length} variaciones listas en ${secs}s!`
            return r
          }
          this.seedingMessage = `${bookStatusLabel(s.status, s.progress)} · faltan ${etaLabel(estimateRemainingMs(s.progress, Date.now() - started)) || `~${remaining()}`}`
        }
        this.error = 'Las variaciones tardan demasiado. Revisá la biblioteca.'
        return r
      } catch (e) { this.error = humanError(e) }
      finally { this.seeding = false }
    },

    // F3 Asset Forge. Encola el forjado y devuelve enseguida; el progreso se ve
    // por SSE en el canvas. No bloquea la pantalla a propósito: mirar cómo se
    // arma la camiseta es justo la mitad del placer.
    // F3: regenera un solo componente. No reutiliza buildShirt a propósito:
    // aquele además levanta la pantalla de progreso completa del forjado y este
    // atajo tarda ~14 s. El watcher común es el que espera al worker.
    async regenerateComponent(designId, componentId, description) {
      this.error = ''
      try {
        const r = await api.regenComponent(designId, componentId, description)
        if (this.design && this.design.id === designId) {
          this.design = { ...this.design, status: 'building' }
        }
        this._watchBuildUntilTerminal(designId)
        return r
      } catch (e) { this.error = humanError(e); throw e }
    },

    async buildShirt(designId) {
      this.buildingShirt = true; this.error = ''
      this.buildProgress = 0; this.buildPhase = 'Arrancando el forjado'
      try {
        const r = await api.buildDesign(designId)
        if (this.design && this.design.id === designId) {
          this.design = { ...this.design, status: 'building' }
        }
        await this.loadJobs().catch(() => {})
        this._watchBuildUntilTerminal(designId)
        return r
      } catch (e) { this.error = humanError(e); throw e }
      finally { this.buildingShirt = false }
    },

    // Respaldo del canal en vivo durante el build. El SSE es lo lindo (las
    // capas van apareciendo solas) pero es la parte frágil: una conexión
    // HTTP larga que un proxy, una recarga de red o el navegador pueden cortar
    // sin previo aviso. Si eso pasa el diseño queda en 'building' en pantalla
    // hasta que el usuario recargue a mano, con el trabajo hecho del lado
    // server. Esto relee la fila hasta que llegue a un estado terminal.
    //
    // No compite con el SSE: ambos leen la misma fila y convergen al mismo
    // resultado, y se preserva la escena previa para que el vigilante no
    // vacíe el canvas mientras llegan capas.
    _watchBuildUntilTerminal(designId) {
      const token = ++_buildWatchToken
      const timeoutMs = 25 * 60 * 1000
      const started = Date.now()
      const tick = async () => {
        if (token !== _buildWatchToken) return
        if (Date.now() - started > timeoutMs) return
        try {
          const d = await api.getDesignDetail(designId)
          if (token !== _buildWatchToken) return
          if (this.design?.id === designId) {
            const prevScene = this.design.scene
            this.design = (d?.scene || !prevScene) ? d : { ...d, scene: prevScene }
            // Respaldo de la barra: si el SSE está caído, el % sigue llegando
            // por la fila. Sin esto la barra se congela aunque el build vaya.
            if (d?.status === 'building') {
              this.buildProgress = Number(d.progress) || 0
            }
          }
          if (DESIGN_TERMINAL.includes(d?.status)) {
            this.buildProgress = 100
            this.buildPhase = 'Camiseta lista'
            return
          }
        } catch { /* el build puede tardar: se reintenta */ }
        setTimeout(tick, 4000)
      }
      setTimeout(tick, 4000)
    },

    async approveDesign(designId) {
      this.approvingDesign = true; this.error = ''
      try {
        const r = await api.approveDesign(designId)
        if (this.design && this.design.id === designId) {
          this.design = { ...this.design, status: 'done', print_asset_url: r.print_asset_url || this.design.print_asset_url }
        }
        await this.loadJobs().catch(() => {})
        return r
      } catch (e) { this.error = e.message; throw e }
      finally { this.approvingDesign = false }
    },

    async removeBackgroundDesign(designId, source = 'image') {
      this.removingBackground = true; this.error = ''
      try {
        const r = await api.removeBackground(designId, source)
        if (this.design && this.design.id === designId) {
          this.design = { ...this.design, cutout_url: r.cutout_url || null }
        }
        return r
      } catch (e) { this.error = e.message; throw e }
      finally { this.removingBackground = false }
    },

    async deleteDesign(designId) {
      this.loading = true; this.error = ''
      try {
        const r = await api.deleteDesign(designId)
        if (this.design && this.design.id === designId) this.design = null
        this.catalogUrl = ''
        await this.loadJobs().catch(() => {})
        return r
      } catch (e) { this.error = e.message; throw e }
      finally { this.loading = false }
    },

    async viewDesign(designId) {
      this.error = ''; this.designError = ''; this.agentLog = []
      try {
        this.design = await api.getDesignDetail(designId)
        return this.design
      } catch (e) { this.error = e.message; throw e }
    },

    // Cierra el panel de resultado y vuelve a la idea activa para poder
    // generar otra variante sin perder el contexto.
    closeDesign() { this.backToIdea() },

    async generateCatalog(designIds) {
      this.catalogPending = true; this.error = ''
      try {
        const r = await api.generateCatalog(designIds)
        this.catalogUrl = r?.url || ''
        return r
      } catch (e) { this.error = e.message; throw e }
      finally { this.catalogPending = false }
    },

    // --- EJ-7: Estado del sistema y cola GPU ---
    async loadSystemStatus() {
      // v73.4 — KPI modelo activo: gpuStatus() añadido al mismo refresh (sin timer nuevo)
      const [setup, flux, llm, vram, gpu] = await Promise.all([
        api.setupStatus(), api.fluxStatus(), api.llmMode(), api.vram(), api.gpuStatus(),
      ])
      this.system = {
        setup: setup || { ready: false },
        flux: flux || { ok: false },
        llm: llm || { active_mode: 'unknown' },
        vram: vram || null,
        // v73.4 — payload real de GET /api/gpu/status (ollama.loaded_model puede ser null)
        gpu: gpu || null,
        loadedModel: gpu?.ollama?.loaded_model || null,
        loadedAt: Date.now(),
      }
      return this.system
    },

    async switchLlmMode(mode) {
      this.error = ''
      try {
        await api.setLlmMode(mode)
        await this.loadSystemStatus()
      } catch (e) { this.error = e.message; throw e }
    },

    async loadGpuQueue() {
      try { this.gpuQueue = await api.gpuQueue() } catch { /* noop */ }
      return this.gpuQueue
    },

    async clearGpuQueue() {
      this.error = ''
      try {
        const r = await api.clearQueue()
        await this.loadGpuQueue()
        return r
      } catch (e) { this.error = e.message }
    },

    async removeGpuQueueJob(jobId) {
      this.error = ''
      try {
        await api.deleteGpuQueueJob(jobId)
        await this.loadGpuQueue()
      } catch (e) { this.error = e.message }
    },

    // --- EJ-7: Docencia / knowledge ---
    async loadGeminiPanel() {
      const [stats, examples, finetune] = await Promise.all([
        api.geminiTeacherStats(), api.geminiExamples(30), api.geminiFinetune(),
      ])
      this.geminiStats = stats
      this.geminiExamples = ((Array.isArray(examples) ? examples : examples?.examples) || [])
      this.finetuneStatus = finetune
      return this.geminiStats
    },

    async deleteGeminiExample(exampleId) {
      this.error = ''
      try {
        await api.deleteGeminiExample(exampleId)
        await this.loadGeminiPanel()
      } catch (e) { this.error = e.message }
    },

    async loadBackups() {
      this.knowledgeBackups = (await api.listBackups()) || []
      return this.knowledgeBackups
    },

    async createBackup(label = 'manual') {
      this.error = ''
      try {
        await api.createBackup(label)
        await this.loadBackups()
      } catch (e) { this.error = e.message }
    },
  },

  // getters va en su PROPIO bloque. Antes `hasActiveDesigns` estaba escrito como
  // el último método de `actions`, y el store no tenía bloque `getters` en
  // absoluto: no se instalaba como getterComputed sino como un booleano fijo,
  // evaluado una vez cuando `jobs` todavía estaba vacío. En pantalla quedaba
  // congelado en `false` para siempre — el banner "Jobs activos" del Historial
  // no aparecía nunca y su polling (HistoryView: refresh()) jamás llegó a
  // disparar. Dos síntomas, una sola causa: no había getters.
  getters: {
    hasActiveDesigns: (state) =>
      Array.isArray(state.jobs) &&
      state.jobs.some((j) => DESIGN_INFLIGHT.includes(j.status)),
  },
})