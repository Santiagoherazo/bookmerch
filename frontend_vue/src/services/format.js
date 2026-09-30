// Formato de cuenta regresiva (cuánto FALTA, no cuánto lleva).
// El usuario pidió que todos los contadores de proceso sean regresivos:
// un cronómetro de "ya lleva 3 min" no dice nada útil; "faltan ~17 min"
// sí. deadlineMs y nowMs en epoch (ms).

export function remainingMs(deadlineMs, nowMs) {
  const rest = deadlineMs - nowMs
  return rest > 0 ? rest : 0
}

// "~17 min 32s" / "58s" / "agotado"
export function fmtRemaining(ms) {
  const total = Math.max(0, Math.round(ms / 1000))
  const m = Math.floor(total / 60)
  const s = total % 60
  if (total <= 0) return 'agotado'
  if (m <= 0) return `${s}s`
  if (m >= 60) {
    const h = Math.floor(m / 60)
    return `~${h} h ${m % 60} min`
  }
  return `~${m} min ${s}s`
}

// ETA realista a partir del progreso del backend (0-100) y el tiempo que ya
// pasó: remaining = elapsed*(100-progress)/progress. Devuelve null cuando el
// backend aún no reportó progreso (progress<=0). El progreso de los jobs sube
// por etapas (no lineal), así que es una aproximación, pero refleja la
// duración real del proceso, no un deadline arbitrario.
export function estimateRemainingMs(progress, elapsedMs) {
  const p = Number(progress) || 0
  if (p <= 0 || !Number.isFinite(elapsedMs) || elapsedMs <= 0) return null
  const ratio = (100 - Math.min(100, p)) / Math.min(100, p)
  return Math.max(0, Math.round(elapsedMs * ratio))
}

// Compacta un ETA: "~4 min" / "~35s" / null cuando no hay dato.
export function fmtEta(ms) {
  if (ms == null) return null
  const s = Math.max(0, Math.round(ms / 1000))
  if (s <= 0) return null
  if (s >= 60) return `~${Math.round(s / 60)} min`
  return `~${s}s`
}