const BASE = '/api'

// EJ-7 seguridad: el gateway exige X-Api-Key en requests mutantes
// (POST/PUT/DELETE/PATCH) y la adjuntamos en TODAS las llamadas (más simple y
// futuro-proof). El valor se inyecta en build time desde VITE_API_KEY — ver
// Dockerfile/compose (build-arg). Vacío ⇒ no se manda el header (dev sin gate).
const VITE_API_KEY = import.meta.env.VITE_API_KEY || ''
// B1: clave administrativa (opcional). Vacía ⇒ no se manda (modo clave única).
// Configurada ⇒ las acciones de administrador viajan con X-Admin-Key y el
// backend entra en modo estricto (ADMIN_KEY en .env del backend).
const VITE_ADMIN_KEY = import.meta.env.VITE_ADMIN_KEY || ''

// El mensaje crudo de fetch es "Failed to fetch": en inglés y sin decir qué
// hacer. Era lo único que veía la persona cuando el backend no contestaba,
// junto a un "todavía no hay libros" que Mentía sobre los tres libros que sí
// había. Traducirlo acá, donde nace, es el único lugar que hace falta.
export const NETWORK_MSG = 'No se pudo contactar al servidor. Puede que esté reiniciando; si sigue así, revisá que el backend esté levantado.'

export function apiFetch(input, init = {}) {
  const headers = new Headers(init.headers || {})
  if (VITE_API_KEY) headers.set('X-Api-Key', VITE_API_KEY)
  if (VITE_ADMIN_KEY) headers.set('X-Admin-Key', VITE_ADMIN_KEY)
  return fetch(input, { ...init, headers }).catch((err) => {
    // fetch() sólo rechaza cuando no hubo respuesta: servidor caído, DNS,
    // CORS, offline.
    throw new ApiError(0, NETWORK_MSG, 'NETWORK', null, { causa: err })
  })
}


export const API = {
  books:         () => `${BASE}/books`,
  bookUpload:    () => `${BASE}/books/upload`,
  bookStatus:    (id) => `${BASE}/books/${id}/status`,
  analyze:       (id) => `${BASE}/books/${id}/analyze`,
  designs:       (bookId) => (bookId ? `${BASE}/designs?book_id=${encodeURIComponent(bookId)}` : `${BASE}/designs`),
  designDetail:  (id) => `${BASE}/designs/${encodeURIComponent(id)}`,
  generate:      () => `${BASE}/designs/generate`,
  genreBlocks:   () => `${BASE}/skills/genre/blocks`,
  trends:        () => `${BASE}/skills/trends`,
  skills:        () => `${BASE}/skills/`,
  learnedStyles: () => `${BASE}/skills/learned-styles`,
  learnStyle:    () => `${BASE}/skills/learn-style`,
  matchStyles:   () => `${BASE}/skills/styles/match`,
  technicalDocs:        () => `${BASE}/technical-docs`,
  technicalDocsUpload:  () => `${BASE}/technical-docs/upload`,
  technicalDocsMatch:   () => `${BASE}/technical-docs/match`,
  technicalDocSource:   (id) => `${BASE}/technical-docs/${id}/source`,

  // EJ-7: Biblioteca / Studio / Sistema
  moreIdeas:        (id) => `${BASE}/books/${id}/more-ideas`,
  variations:       (id, i) => `${BASE}/books/${id}/ideas/${i}/variations`,
  approveDesign:    (id) => `${BASE}/designs/${encodeURIComponent(id)}/approve`,
  buildDesign:      (id) => `${BASE}/designs/${encodeURIComponent(id)}/build`,
  // F3: redibuja UN componente con una descripción nueva, sin rehacer el build.
  regenComponent:   (id, cid) => `${BASE}/designs/${encodeURIComponent(id)}/components/${encodeURIComponent(cid)}/regenerate`,
  mutateDesign:     (id) => `${BASE}/designs/${encodeURIComponent(id)}/mutate`,
  // Herramienta "Quitar fondo" del Studio: recorta el fondo de una imagen del
  // diseño. `source` = image|front|back|print.
  removeBackground: (id, source) => `${BASE}/designs/${encodeURIComponent(id)}/remove-background?source=${encodeURIComponent(source || 'image')}`,
  deleteDesign:     (id) => `${BASE}/designs/${encodeURIComponent(id)}`,
  mockup:           (id, qs) => `${BASE}/designs/${encodeURIComponent(id)}/mockup${qs || ''}`,
  designPositions:  () => `${BASE}/designs/positions`,
  catalog:          () => `${BASE}/designs/catalog`,
  setupStatus:      () => `${BASE}/jobs/setup/status`,
  fluxStatus:       () => `${BASE}/jobs/flux/status`,
  llmMode:          () => `${BASE}/jobs/llm/mode`,
  vram:             () => `${BASE}/jobs/vram`,
  clearQueue:       () => `${BASE}/jobs/vram/clear-queue`,
  gpuStatus:        () => `${BASE}/gpu/status`,
  gpuQueue:         () => `${BASE}/gpu/queue`,
  gpuQueueJob:      (id) => `${BASE}/gpu/queue/${encodeURIComponent(id)}`,

  // Docencia (gemini)
  geminiTeacherStats: () => `${BASE}/skills/gemini/teacher/stats`,
  geminiExamples:     () => `${BASE}/skills/gemini/examples`,
  geminiExample:      (id) => `${BASE}/skills/gemini/examples/${encodeURIComponent(id)}`,
  geminiFinetune:     () => `${BASE}/skills/gemini/finetune/status`,
  styleImage:         (id, side) => `${BASE}/skills/styles/${encodeURIComponent(id)}/image/${encodeURIComponent(side)}`,

  // Knowledge
  knowledgeBackups: () => `${BASE}/knowledge/backups`,

  // FASE 1 (v2): scoring de ideas y feedback (gateway proxya a backend).
  ideaCriteria: (id) => `${BASE}/v2/ideas/criterio?book_id=${encodeURIComponent(id)}`,
  ideaFeedback: () => `${BASE}/v2/ideas/feedback`,
  ideaCounts:   (id) => `${BASE}/v2/ideas/counts?book_id=${encodeURIComponent(id)}`,
}

// El backend responde con detail de tres formas distintas: string pelado,
// {message}, o {code, active_id, message} (PIPELINE_BUSY). Antes concatenábamos
// todo a un string, así que el 409 llegaba a la vista como "HTTP 409: [object
// Object]" y el frontend no tenía NINGUNA forma de distinguir "el pipeline está
// ocupado, esperá" de "se rompió algo". Esto tipa el error.
export class ApiError extends Error {
  constructor(status, message, code = null, payload = null, extra = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.payload = payload
    if (extra) Object.assign(this, extra)
  }
  // Hay un análisis/generación en curso. No es un fallo: es una espera.
  get isPipelineBusy() {
    return this.status === 409 && this.code === 'PIPELINE_BUSY'
  }
}

// Texto para mostrarle a la persona. Para 409 preferimos un mensaje propio:
// el del backend menciona el id del job y suena a error de sistema.
export function humanError(e, fallback = 'Algo salió mal. Probá de nuevo.') {
  if (!e) return fallback
  if (e instanceof ApiError && e.isPipelineBusy) {
    return 'Ya hay un análisis o una generación en curso. Esperá a que termine y volvé a intentar.'
  }
  const raw = e.message || ''
  if (raw.startsWith('HTTP ')) {
    // req() ya extrajo el texto legible; si llegó acá es que no había cuerpo.
    const detail = raw.replace(/^HTTP \d+:\s*/, '').trim()
    return detail || fallback
  }
  return raw || fallback
}

function parseErrorBody(status, text) {
  let msg = (text || '').slice(0, 200)
  let code = null
  let payload = null
  try {
    const body = JSON.parse(text)
    const detail = body?.detail
    if (typeof detail === 'string') {
      msg = detail
    } else if (detail && typeof detail === 'object') {
      payload = detail
      code = detail.code || null
      msg = detail.message || detail.detail || detail.msg || msg
    } else if (body?.message) {
      msg = body.message
    }
  } catch { /* cuerpo no-JSON: nos quedamos con el texto plano recortado */ }
  if (!msg) msg = `HTTP ${status}`
  return { msg, code, payload }
}

async function req(url, opts = {}) {
  const res = await apiFetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    let text = ''
    try { text = await res.text() } catch { /* noop */ }
    const { msg, code, payload } = parseErrorBody(res.status, text)
    throw new ApiError(res.status, msg, code, payload)
  }
  if (res.status === 204) return null
  return res.json()
}

// Subida con progreso real. fetch() no puede reportar progreso de subida (sólo
// de descarga), así que para el byte-a-byte hace falta XMLHttpRequest: el evento
// upload.onprogress trae loaded/total mientras el archivo viaja. Para un PDF de
// 76 MB la diferencia es "Subiendo…" contra una barra que avanza de verdad.
function uploadWithProgress(url, formData, { onProgress, timeoutMs = 0 } = {}) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    if (timeoutMs) xhr.timeout = timeoutMs
    xhr.open('POST', url, true)
    if (VITE_API_KEY) xhr.setRequestHeader('X-Api-Key', VITE_API_KEY)
    if (VITE_ADMIN_KEY) xhr.setRequestHeader('X-Admin-Key', VITE_ADMIN_KEY)
    // NO seteamos Content-Type a mano: el browser tiene que poner el boundary
    // multipart. Si lo forzamos, FastAPI no parsea el form y responde 422.
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(e.loaded, e.total)
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        let body = null
        try { body = JSON.parse(xhr.responseText) } catch { /* noop */ }
        return resolve(body)
      }
      const { msg, code, payload } = parseErrorBody(xhr.status, xhr.responseText)
      reject(new ApiError(xhr.status, msg, code, payload))
    }
    xhr.onerror   = () => reject(new Error('Error de red al subir el archivo'))
    xhr.ontimeout = () => reject(new Error('La subida excedió el tiempo de espera'))
    xhr.send(formData)
  })
}

export const api = {
  listBooks:       () => req(API.books()),
  uploadBook:      (file, opts = {}) => {
    const fd = new FormData()
    fd.append('file', file)
    return uploadWithProgress(API.bookUpload(), fd, opts)
  },
  getBookStatus:   (id) => req(API.bookStatus(id)),
  listIdeas:       (id) => req(API.bookStatus(id)).then((r) => r.ideas || []),
  analyzeBook:     (id, force = true) =>
    req(API.analyze(id), { method: 'POST', body: JSON.stringify({ force_regenerate: force }) }),
  listDesigns:     (bookId) => req(API.designs(bookId)),
  getDesignDetail: (id) => req(API.designDetail(id)),
  generateDesign:  (body) => req(API.generate(), { method: 'POST', body: JSON.stringify(body) }),
  getGenreBlocks:  () => req(API.genreBlocks()),
  getTrends:       () => req(API.trends()),
  getSkills:       () => req(API.skills()),
  getLearnedStyles: () =>
    req(API.learnedStyles()).then((r) => r?.styles || []).catch(() => []),
  learnStyle:      (formData) => {
    return apiFetch(API.learnStyle(), { method: 'POST', body: formData }).then(async (r) => {
      if (!r.ok) {
        const text = await r.text().catch(() => '')
        // v73.5 — FastAPI manda detail como OBJETO {code, active_id, message}:
        // el parser común lo desenvuelve y además deja el code disponible.
        const { msg, code, payload } = parseErrorBody(r.status, text)
        throw new ApiError(r.status, msg, code, payload)
      }
      return r.json()
    })
  },
  deleteLearnedStyle: (styleId) => req(`${API.learnedStyles()}/${styleId}`, { method: 'DELETE' }),
  // v73.6 — edición en vivo (PUT, mismo reuso del API.deleteLearnedStyle:141:
  // firma updateLearnedStyle(id, body) → PUT con JSON; el router skills.py
  // 459-474 acepta solo {name, description, prompt_modifier, negative_modifier, garment_type}
  updateLearnedStyle: (styleId, body) =>
    req(`${API.learnedStyles()}/${styleId}`, {
      method: 'PUT',
      body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json' },
    }),
  matchStyles:     (idea) =>
    req(API.matchStyles(), { method: 'POST', body: JSON.stringify({ idea: idea || {} }) })
      .catch(() => ({ match: null })),

  // Cerebro técnico (v48): documentación de producción → directivas de ideas/prompts.
  techDocs:            () => req(API.technicalDocs()).catch(() => []),
  uploadTechDoc:       (file, title = '', opts = {}) => {
    const fd = new FormData()
    fd.append('file', file)
    if (title) fd.append('title', title)
    // XHR (no fetch) para poder reportar bytes: un PDF de 76 MB tarda lo
    // suficiente como para que el usuario piense que colgó. fetch() no expone
    // progreso de subida.
    return uploadWithProgress(API.technicalDocsUpload(), fd, opts)
  },
  deleteTechDoc:       (id) => req(`${API.technicalDocs()}/${id}`, { method: 'DELETE' }),
  // v73.6: antes pegaba GET /source, que devuelve el PDF binario completo
  // (76 MB, sin Range) y el browser lo pasaba por res.text() — la página se
  // quedaba pensando. /preview devuelve el texto extraído, acotado.
  techDocSourceText:   (id) =>
    req(`${API.technicalDocs()}/${id}/preview`, { method: 'GET' })
      .then((d) => {
        const head = d.truncated
          ? `(mostrando ${(d.text || '').length.toLocaleString('es-AR')} de ${(d.total_chars || 0).toLocaleString('es-AR')} caracteres)\n\n`
          : ''
        return head + (d.text || '')
      }),
  matchTechDocs:       (ctx) =>
    req(API.technicalDocsMatch(), { method: 'POST', body: JSON.stringify(ctx || {}) })
      .catch(() => ({ matches: [] })),

  // --- EJ-7: Studio / Biblioteca ---
  moreIdeas:       (id, opts = {}) =>
    req(API.moreIdeas(id), { method: 'POST', body: JSON.stringify(opts) }),
  generateVariations: (id, ideaIndex, n = 3) =>
    req(API.variations(id, ideaIndex), { method: 'POST', body: JSON.stringify({ idea_index: ideaIndex, n_variations: n }) }),
  approveDesign:   (id) => req(API.approveDesign(id), { method: 'POST' }),
  // Herramienta "Quitar fondo": recorta el fondo y devuelve la URL del PNG RGBA.
  removeBackground: (id, source) => req(API.removeBackground(id, source), { method: 'POST' }),
  // F3 Asset Forge. Devuelve enseguida: el trabajo real sigue en el worker y se
  // ve por SSE, así que no tiene sentido esperar el forjado entero acá.
  buildDesign:     (id) => req(API.buildDesign(id), { method: 'POST' }),
  // F3: "cambiale el estilo a este emblema". Va al worker igual que un build,
  // así que también devuelve enseguida y el resultado llega por SSE.
  regenComponent:  (id, cid, description) =>
    req(API.regenComponent(id, cid), { method: 'POST', body: JSON.stringify({ description }) }),
  // F2: aplica deltas al SceneGraph en vivo (mover/escalar/rotar/texto/color).
  // Un 409 significa que otro actor (el agente) tenía la escena taken en ese
  // instante: se reintenta con backoff, porque el conflicto es transitorio y
  // desde la UI no hay nada que el usuario pueda hacer al respecto.
  mutateDesign: async (id, deltas, tries = 3) => {
    for (let i = 0; ; i++) {
      try {
        return await req(API.mutateDesign(id), { method: 'POST', body: JSON.stringify({ deltas }) })
      } catch (e) {
        const conflict = e?.status === 409 || e?.statusCode === 409
        if (!conflict || i >= tries - 1) throw e
        await new Promise((r) => setTimeout(r, 120 * (i + 1)))
      }
    }
  },
  deleteDesign:    (id) => req(API.deleteDesign(id), { method: 'DELETE' }),
  designMockupUrl: (id, garment = 'tshirt', color = '1A1A1A', extra = {}) => {
    // F3: position/mirror/size/nonce opcionales — el mockup on-demand los aplica.
    const qs = new URLSearchParams({ garment, color })
    if (extra.position) qs.set('position', String(extra.position))
    if (extra.mirror) qs.set('mirror', 'true')
    if (extra.size) qs.set('size', String(extra.size))
    if (extra.side) qs.set('side', String(extra.side))
    if (extra.nonce) qs.set('t', String(extra.nonce))
    return API.mockup(id, `?${qs.toString()}`)
  },
  designPositions: () => req(API.designPositions()),
  generateCatalog: (designIds) =>
    req(API.catalog(), { method: 'POST', body: JSON.stringify({ design_ids: designIds }) }),

  // --- EJ-7: Estado del sistema ---
  setupStatus:     () => req(API.setupStatus()).catch((e) => ({ ready: false })),
  fluxStatus:      () => req(API.fluxStatus()).catch(() => ({ ok: false })),
  llmMode:         () => req(API.llmMode()).catch(() => null),
  setLlmMode:      (mode) => req(API.llmMode(), { method: 'POST', body: JSON.stringify({ mode }) }),
  vram:            () => req(API.vram()).catch(() => null),
  clearQueue:      () => req(API.clearQueue(), { method: 'POST' }).catch(() => ({ jobs_removed: 0 })),
  gpuStatus:       () => req(API.gpuStatus()).catch(() => null),
  gpuQueue:        () => req(API.gpuQueue()).catch(() => null),
  deleteGpuQueueJob: (id) => req(API.gpuQueueJob(id), { method: 'DELETE' }),

  // --- EJ-7: Docencia ---
  geminiTeacherStats: () => req(API.geminiTeacherStats()).catch(() => null),
  geminiExamples:  (limit = 20) => req(API.geminiExamples() + `?limit=${limit}`).catch(() => []),
  deleteGeminiExample: (id) => req(API.geminiExample(id), { method: 'DELETE' }),
  geminiFinetune:  () => req(API.geminiFinetune()).catch(() => null),
  styleImageUrl:   (id, side) => API.styleImage(id, side),

  // --- EJ-7: Knowledge ---
  listBackups:     () => req(API.knowledgeBackups()).catch(() => []),
  createBackup:    (label = 'manual') =>
    req(API.knowledgeBackups(), { method: 'POST', body: JSON.stringify({ label }) }).catch(() => null),

  // --- FASE 1 (v2): scoring de ideas + feedback ---
  getIdeaCriteria: async (bookId) => {
    try {
      const r = await req(API.ideaCriteria(bookId))
      if (!r) return null
      const list = Array.isArray(r) ? r : (r?.ideas || r?.results || r?.items || [])
      const map = {}
      for (const it of list) {
        if (it && it.idea_index != null) map[it.idea_index] = it
      }
      return map
    } catch (e) {
      console.warn('[v2] criterio no disponible para', bookId, '—', e.message)
      return null
    }
  },
  sendIdeaFeedback: (payload) =>
    req(API.ideaFeedback(), { method: 'POST', body: JSON.stringify(payload) }),
  getIdeaCounts:   (bookId) => req(API.ideaCounts(bookId)).catch(() => null),

  // Aliases heredados de las vistas — apuntan a las rutas reales del backend.
  listGallery:     () => req(API.designs()).catch(() => []),
  listCatalog:     () => req(API.designs()).catch(() => []),
  getServices:     () => req(API.designs()).catch(() => []),
  getJobsFor:      () => req(API.designs()).catch(() => []),
}