const BASE = '/api'

// EJ-7 seguridad: el gateway exige X-Api-Key en requests mutantes
// (POST/PUT/DELETE/PATCH) y la adjuntamos en TODAS las llamadas (más simple y
// futuro-proof). El valor se inyecta en build time desde VITE_API_KEY — ver
// Dockerfile/compose (build-arg). Vacío ⇒ no se manda el header (dev sin gate).
const VITE_API_KEY = import.meta.env.VITE_API_KEY || ''

function apiFetch(input, init = {}) {
  const headers = new Headers(init.headers || {})
  if (VITE_API_KEY) headers.set('X-Api-Key', VITE_API_KEY)
  return fetch(input, { ...init, headers })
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
  deleteDesign:     (id) => `${BASE}/designs/${encodeURIComponent(id)}`,
  mockup:           (id, qs) => `${BASE}/designs/${encodeURIComponent(id)}/mockup${qs || ''}`,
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
}

async function req(url, opts = {}) {
  const res = await apiFetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    let text = ''
    try { text = await res.text() } catch { /* noop */ }
    let msg = text.slice(0, 200)
    try {
      const body = JSON.parse(text)
      const detail = body?.detail
      if (typeof detail === 'string') msg = detail
      else if (detail?.message) msg = detail.message
      else if (detail?.msg) msg = detail.msg
    } catch { /* noop */ }
    throw new Error(`HTTP ${res.status}: ${msg}`)
  }
  if (res.status === 204) return null
  return res.json()
}

export const api = {
  listBooks:       () => req(API.books()),
  uploadBook:      (file) => {
    const fd = new FormData()
    fd.append('file', file)
    const res = apiFetch(API.bookUpload(), { method: 'POST', body: fd })
    return res.then(async (r) => {
      if (!r.ok) {
        const text = await r.text().catch(() => '')
        throw new Error(`HTTP ${r.status}: ${text.slice(0, 200)}`)
      }
      return r.json()
    })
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
        let msg = text.slice(0, 200)
        try {
          const detail = JSON.parse(text).detail
          msg = Array.isArray(detail) ? detail.map((d) => d.msg).filter(Boolean).join(', ') : (detail || msg)
        } catch { /* noop */ }
        throw new Error(`HTTP ${r.status}: ${msg}`)
      }
      return r.json()
    })
  },
  deleteLearnedStyle: (styleId) => req(`${API.learnedStyles()}/${styleId}`, { method: 'DELETE' }),
  matchStyles:     (idea) =>
    req(API.matchStyles(), { method: 'POST', body: JSON.stringify({ idea: idea || {} }) })
      .catch(() => ({ match: null })),

  // Cerebro técnico (v48): documentación de producción → directivas de ideas/prompts.
  techDocs:            () => req(API.technicalDocs()).catch(() => []),
  uploadTechDoc:       (file, title = '') => {
    const fd = new FormData()
    fd.append('file', file)
    if (title) fd.append('title', title)
    return apiFetch(API.technicalDocsUpload(), { method: 'POST', body: fd }).then(async (r) => {
      if (!r.ok) {
        const text = await r.text().catch(() => '')
        let msg = text.slice(0, 200)
        try { msg = JSON.parse(text).detail || msg } catch { /* noop */ }
        throw new Error(`HTTP ${r.status}: ${msg}`)
      }
      return r.json()
    })
  },
  deleteTechDoc:       (id) => req(`${API.technicalDocs()}/${id}`, { method: 'DELETE' }),
  techDocSourceText:   (id) =>
    apiFetch(API.technicalDocSource(id)).then(async (res) => {
      if (!res.ok) {
        const text = await res.text().catch(() => '')
        throw new Error(`HTTP ${res.status}: ${text.slice(0, 200)}`)
      }
      return res.text()
    }).catch((e) => { throw e }),
  matchTechDocs:       (ctx) =>
    req(API.technicalDocsMatch(), { method: 'POST', body: JSON.stringify(ctx || {}) })
      .catch(() => ({ matches: [] })),

  // --- EJ-7: Studio / Biblioteca ---
  moreIdeas:       (id, opts = {}) =>
    req(API.moreIdeas(id), { method: 'POST', body: JSON.stringify(opts) }),
  generateVariations: (id, ideaIndex, n = 3) =>
    req(API.variations(id, ideaIndex), { method: 'POST', body: JSON.stringify({ idea_index: ideaIndex, n_variations: n }) }),
  approveDesign:   (id) => req(API.approveDesign(id), { method: 'POST' }),
  deleteDesign:    (id) => req(API.deleteDesign(id), { method: 'DELETE' }),
  designMockupUrl: (id, garment = 'tshirt', color = '1A1A1A') =>
    API.mockup(id, `?garment=${encodeURIComponent(garment)}&color=${encodeURIComponent(color)}`),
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

  // Aliases heredados de las vistas — apuntan a las rutas reales del backend.
  listGallery:     () => req(API.designs()).catch(() => []),
  listCatalog:     () => req(API.designs()).catch(() => []),
  getServices:     () => req(API.designs()).catch(() => []),
  getJobsFor:      () => req(API.designs()).catch(() => []),
}