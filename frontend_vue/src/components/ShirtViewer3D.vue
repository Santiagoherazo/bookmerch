<template>
  <div class="grid gap-3 md:grid-cols-[1fr_220px]">
    <div class="relative aspect-[3/4] overflow-hidden rounded-lg border border-white/10 bg-[radial-gradient(circle_at_50%_38%,#d9dce2_0%,#b9bec9_45%,#7e8797_100%)]">
      <canvas ref="canvasRef" class="block size-full cursor-grab active:cursor-grabbing"></canvas>

      <div v-if="state === 'loading'" class="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-black/60 text-center backdrop-blur-sm">
        <span class="size-2 animate-pulse rounded-full bg-amber-400"></span>
        <p class="text-sm text-zinc-300">Cargando modelo 3D y arte…</p>
      </div>

      <div v-else-if="state === 'error'" class="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-black/60 px-6 text-center backdrop-blur-sm">
        <p class="text-sm text-red-300">{{ errorMsg }}</p>
      </div>

      <span v-else class="pointer-events-none absolute left-3 top-3 rounded-full border border-white/10 bg-black/50 px-2 py-0.5 text-[10px] uppercase tracking-widest text-zinc-400 backdrop-blur">
        Arrastrá para rotar · rueda para zoom
      </span>
    </div>

    <aside v-if="state === 'ready'" class="space-y-4">
      <div class="card p-4">
        <span class="text-xs uppercase tracking-widest text-amber-300">Color de prenda</span>
        <div class="mt-3 flex flex-wrap gap-1.5" role="radiogroup" aria-label="Color de la remera">
          <button v-for="c in palette" :key="c" type="button"
            class="size-7 rounded-full border transition"
            :class="color === c ? 'border-amber-300 ring-2 ring-amber-300/40' : 'border-white/15 hover:border-white/40'"
            :style="{ background: swatchBg(c), boxShadow: isDark(c) ? 'inset 0 0 0 1px rgba(255,255,255,.08)' : '' }"
            :title="c" :aria-label="`Color ${c}`" :aria-pressed="color === c"
            @click="setColor(c)"></button>
        </div>
        <p class="mt-2 font-mono text-[11px] text-zinc-500">#{{ color }}</p>
      </div>

      <div class="card p-4">
        <span class="text-xs uppercase tracking-widest text-amber-300">Posición del estampado</span>
        <div class="mt-3 flex flex-wrap gap-1">
          <button v-for="p in positions" :key="p.position" type="button"
            class="rounded-md px-2 py-0.5 text-xs uppercase tracking-widest transition"
            :class="position === p.position
              ? 'bg-amber-400 text-black'
              : 'bg-zinc-900 text-zinc-400 hover:text-zinc-200'"
            :title="p.label" :aria-pressed="position === p.position"
            @click="setPosition(p.position)">{{ p.label }}</button>
        </div>
      </div>

      <div class="card p-4">
        <span class="text-xs uppercase tracking-widest text-amber-300">Opción</span>
        <div class="mt-3 space-y-2">
          <label class="flex items-center justify-between gap-2 text-sm text-zinc-300">
            <span>Espejo (flip)</span>
            <input type="checkbox" class="h-4 w-4 accent-amber-400" :checked="mirror" @change="setMirror($event.target.checked)" />
          </label>
        </div>
      </div>
    </aside>
  </div>
</template>

<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { DecalGeometry } from 'three/examples/jsm/geometries/DecalGeometry.js'
import { apiFetch } from '../services/api'

const props = defineProps({
  frontUrl: { type: String, default: '' },
  backUrl:  { type: String, default: '' },
  garment:  { type: String, default: 'tshirt' },
})

// ── Estado ───────────────────────────────────────────────────────────────────
const state = ref('loading')
const errorMsg = ref('')
const color = ref('FFFFFF')
const position = ref('center_chest')
const mirror = ref(false)
const autoRotate = ref(false)

const canvasRef = ref(null)

// Misma paleta que el backend (mockup.py _ALLOWED_COLORS).
const palette = [
  '080808', '1A1A1A', '2C2C2C', '4A5568', 'F2F2F2',
  'B8B8B8', 'FFFFFF', '29FF14', '0D47FF', 'E8E8E8',
]
const isDark = (hex) => {
  const r = parseInt(hex.slice(0, 2), 16)
  const g = parseInt(hex.slice(2, 4), 16)
  const b = parseInt(hex.slice(4, 6), 16)
  return (0.299 * r + 0.587 * g + 0.114 * b) / 255 < 0.5
}
const swatchBg = (hex) => `#${hex}`

// Posiciones F3: mismas zonas que el backend (PRINT_ZONES en cm → m). El
// modelo shirt_baked.glb está a escala real (1u = 1m): ancho pecho 0.55,
// largo 0.61, cuello en y≈0.257, frente z+ (0.144), espalda z− (−0.125).
// Cada zona define la cara (side), el centro del rectángulo de impresión en
// metros y su tamaño en metros (width×height). scale mantiene el aspect
// original del arte (cuadrado) para no deformarlo: se usa el menor de w/h.
const positions = [
  { position: 'center_chest', label: 'Centro', side: 'front', cm: [30, 30], ref: 8,  zz: 0.126, w: 0.30, h: 0.30 },
  { position: 'left_chest',   label: 'Pecho izq', side: 'front', cm: [8, 8],  ref: 6,  zz: 0.126, w: 0.08, h: 0.08 },
  { position: 'full_back',    label: 'Espalda', side: 'back', cm: [35, 45], ref: 5,  zz: -0.108, w: 0.35, h: 0.45 },
  { position: 'back_upper',   label: 'Alta', side: 'back', cm: [25, 12], ref: 4,  zz: -0.108, w: 0.25, h: 0.12 },
  { position: 'sleeve_left',  label: 'Manga', side: 'front', cm: [6, 18],  ref: 0,  zz: 0.02,  w: 0.06, h: 0.18 },
  { position: 'hem_bottom',   label: 'Bajo', side: 'front', cm: [32, 10], ref: 42, zz: 0.124, w: 0.32, h: 0.10 },
]

// y del modelo: dobladillo ≈ -0.352, cuello ≈ +0.257. El estampado se cuelga
// del cuello: top = neckY - ref/100, centro = top - h/2.
const NECK_Y = 0.257
const HEM_Y = -0.352
function zoneCenter(zone) {
  const top = NECK_Y - (zone.ref / 100)
  const cy = Math.max(HEM_Y + zone.h / 2, top - zone.h / 2)
  const cx = zone.position === 'left_chest' ? -0.115 : 0
  const cz = zone.position === 'sleeve_left' ? 0.02 : zone.zz
  return [cx, cy, cz]
}

// ── Escena three.js ──────────────────────────────────────────────────────────
let renderer, scene, camera, controls
let shirtMesh, shirtMat, holder, decalsGroup
let frontCanvas, backCanvas
let loadSeq = 0
let raf = 0
let resizeObserver

function makeCanvasTexture(canvas) {
  const tex = new THREE.CanvasTexture(canvas)
  tex.colorSpace = THREE.SRGBColorSpace
  tex.anisotropy = renderer.capabilities.getMaxAnisotropy()
  return tex
}

// Aísla el motivo del arte quitándole el fondo uniforme (blanco/gris/claro u
// oscuro) que rodea al sujeto, y recorta el lienzo al contenido real. Es el
// mismo problema que en el render 2D (el arte es un rectángulo flotando sobre
// la prenda): un threshold de blanco puro (≥240) dejaba el fondo casi-blanco
// (230-239) como un recuadro duro. Flood-fill desde los bordes con tolerancia
// de color → alpha 0; lo que queda dentro (la flor, los textos del motivo) se
// mantiene opaco, y el crop al bbox elimina el "efecto caja".
function isolateSubject(canvas) {
  const W = canvas.width, H = canvas.height
  if (W < 4 || H < 4) return canvas
  const ctx = canvas.getContext('2d')
  const img = ctx.getImageData(0, 0, W, H)
  const data = img.data

  // Color de fondo = color más repetido en el perímetro (2px).
  const edge = new Map()
  const tally = (x, y) => {
    const i = (y * W + x) * 4
    const key = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2]
    edge.set(key, (edge.get(key) || 0) + 1)
  }
  for (let y = 0; y < H; y++) { for (const x of [0, 1, W - 1, W - 2]) if (x < W) tally(x, y) }
  for (let x = 0; x < W; x++) { for (const y of [0, 1, H - 1, H - 2]) if (y < H) tally(x, y) }
  let bgKey = 0, bgN = -1
  for (const [k, n] of edge) if (n > bgN) { bgN = n; bgKey = k }
  const br = (bgKey >> 16) & 255, bg = (bgKey >> 8) & 255, bbT = bgKey & 255

  const TOL = 38 // tolerancia RGB del fondo (permite gradientes de luz suaves)
  const tol2 = TOL * TOL
  const dist2 = (i) => {
    const dr = data[i] - br, dg = data[i + 1] - bg, db = data[i + 2] - bbT
    return dr * dr + dg * dg + db * db
  }

  // Flood fill desde los bordes: píxeles de fondo CONECTADOS → alpha 0. El
  // blanco interno del motivo (ej. pétalos de la flor) no se toca porque no
  // está conectado al borde a través de fondo.
  const visited = new Uint8Array(W * H)
  const stack = []
  const push = (i) => { if (!visited[i] && dist2(i) <= tol2) { visited[i] = 1; stack.push(i) } }
  for (let y = 0; y < H; y++) { push(y * W); push(y * W + W - 1) }
  for (let x = 0; x < W; x++) { push(x); push((H - 1) * W + x) }
  while (stack.length) {
    const i = stack.pop()
    const x = i % W, y = (i / W) | 0
    if (x > 0) push(i - 1)
    if (x < W - 1) push(i + 1)
    if (y > 0) push(i - W)
    if (y < H - 1) push(i + W)
  }

  for (let i = 0; i < data.length; i += 4) {
    if (visited[i >> 2]) {
      data[i + 3] = 0
    } else {
      data[i + 3] = 255
    }
  }
  ctx.putImageData(img, 0, 0)

  // Bbox del contenido (alpha > 0), con un pequeño margen.
  let minX = W, minY = H, maxX = -1, maxY = -1
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      if (data[(y * W + x) * 4 + 3] > 0) {
        if (x < minX) minX = x
        if (x > maxX) maxX = x
        if (y < minY) minY = y
        if (y > maxY) maxY = y
      }
    }
  }
  if (maxX < 0) return canvas // todo era fondo

  const pad = Math.max(2, Math.round(Math.max(W, H) * 0.015))
  const x0 = Math.max(0, minX - pad), y0 = Math.max(0, minY - pad)
  const x1 = Math.min(W, maxX + 1 + pad), y1 = Math.min(H, maxY + 1 + pad)
  const cut = document.createElement('canvas')
  cut.width = x1 - x0
  cut.height = y1 - y0
  cut.getContext('2d').drawImage(canvas, x0, y0, cut.width, cut.height, 0, 0, cut.width, cut.height)
  return cut
}

async function loadArtAsCanvas(url, flip) {
  // Las URLs del arte son /api/... y requieren X-Api-Key — las traemos con
  // apiFetch. Si la imagen ya es transparente (print_asset_url: PNG RGBA que
  // generó remove_background_ai) se usa tal cual; si es un render con fondo,
  // aislamos el motivo con isolateSubject para que el decal sea una estampa
  // real (fondo transparente, recortada), no un rectángulo pegado a la prenda.
  const res = await apiFetch(url)
  if (!res.ok) throw new Error(`Arte no disponible (${res.status})`)
  const blob = await res.blob()
  const bmp = await createImageBitmap(blob)

  const canvas = document.createElement('canvas')
  canvas.width = bmp.width
  canvas.height = bmp.height
  const ctx = canvas.getContext('2d')
  ctx.drawImage(bmp, 0, 0)
  bmp.close?.()

  let prepared
  if (canvasAlreadyTransparent(canvas)) {
    prepared = cropContent(canvas) // ya sin fondo: solo recortar al bbox real
  } else {
    prepared = isolateSubject(canvas)
  }

  if (flip) {
    const flipped = document.createElement('canvas')
    flipped.width = prepared.width
    flipped.height = prepared.height
    const fctx = flipped.getContext('2d')
    fctx.translate(flipped.width, 0)
    fctx.scale(-1, 1)
    fctx.drawImage(prepared, 0, 0)
    return flipped
  }
  return prepared
}

// ¿El canvas ya tiene transparencia real (PNG RGBA sin fondo, ej. el que
// genera remove_background_ai)? Sampleamos el borde perimetral: si hay píxeles
// con alpha<240 la imagen ya vino recortada y no hay que volver a aislar.
function canvasAlreadyTransparent(canvas) {
  const W = canvas.width, H = canvas.height
  if (W < 4 || H < 4) return false
  const ctx = canvas.getContext('2d')
  const data = ctx.getImageData(0, 0, W, H).data
  let probes = 0, transparent = 0
  const probe = (x, y) => {
    probes++
    if (data[(y * W + x) * 4 + 3] < 240) transparent++
  }
  const step = Math.max(1, Math.round(Math.min(W, H) / 32))
  for (let y = 0; y < H; y += step) { probe(0, y); probe(W - 1, y) }
  for (let x = 0; x < W; x += step) { probe(x, 0); probe(x, H - 1) }
  return probes > 0 && transparent / probes > 0.15
}

// Recorta el canvas al bbox del contenido (alpha>0) con un margen, sin tocar
// los canales. Útil para un PNG que ya viene sin fondo (ahorra memoria y
// centra el motivo en el decal).
function cropContent(canvas) {
  const W = canvas.width, H = canvas.height
  if (W < 4 || H < 4) return canvas
  const ctx = canvas.getContext('2d')
  const data = ctx.getImageData(0, 0, W, H).data
  let minX = W, minY = H, maxX = -1, maxY = -1
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      if (data[(y * W + x) * 4 + 3] > 8) {
        if (x < minX) minX = x
        if (x > maxX) maxX = x
        if (y < minY) minY = y
        if (y > maxY) maxY = y
      }
    }
  }
  if (maxX < 0) return canvas // todo transparente
  const pad = Math.max(2, Math.round(Math.max(W, H) * 0.015))
  const x0 = Math.max(0, minX - pad), y0 = Math.max(0, minY - pad)
  const x1 = Math.min(W, maxX + 1 + pad), y1 = Math.min(H, maxY + 1 + pad)
  const cut = document.createElement('canvas')
  cut.width = x1 - x0
  cut.height = y1 - y0
  cut.getContext('2d').drawImage(canvas, x0, y0, cut.width, cut.height, 0, 0, cut.width, cut.height)
  return cut
}

function makeDecalGeo(side, x, y, z, w, h) {
  // DecalGeometry proyecta el plano sobre la malla de la remera. El centro se
  // coloca justo fuera de la superficie (z±) y se mira hacia el mesh.
  const pos = new THREE.Vector3(x, y, side === 'front' ? 0.15 : -0.15)
  const size = new THREE.Vector3(w, h, Math.max(w, h))
  const target = new THREE.Vector3(x, y, side === 'front' ? -1 : 1)
  const orientation = new THREE.Matrix4().lookAt(pos, target, new THREE.Vector3(0, 1, 0))
  return new DecalGeometry(shirtMesh, pos, orientation, size)
}

function makeDecalMaterial(texture) {
  return new THREE.MeshBasicMaterial({
    map: texture,
    transparent: true,
    alphaTest: 0.1, // fondo del arte recortado (alpha=0) → no dibuja halo
    depthTest: true,
    depthWrite: false,
    polygonOffset: true,
    polygonOffsetFactor: -4,
  })
}

function clearDecals() {
  if (!decalsGroup) return
  for (const m of [...decalsGroup.children]) {
    decalsGroup.remove(m)
    m.geometry?.dispose()
    if (m.material?.map) { m.material.map = null; m.material.dispose() }
  }
}

function rebuildDecals() {
  if (!shirtMesh || !decalsGroup) return
  clearDecals()

  const zone = positions.find((p) => p.position === position.value) || positions[0]
  const frontZone = zone.side === 'front' ? zone : positions.find((p) => p.position === 'center_chest') || zone
  const backZone = zone.side === 'back' ? zone : positions.find((p) => p.position === 'full_back') || zone

  // Cada cara lleva SIEMPRE su propio arte: el frente el front_art y la espalda
  // el image_back, en la zona pedida (si es de esa cara) o en su zona estándar.
  //
  // FIX solapamiento: si no hay front_art, los props pueden resolver al MISMO
  // archivo (el `||` del StudioView cae a print_asset_url en ambas caras) y la
  // misma imagen se pintaba gigante en pecho y espalda a la vez — el usuario lo
  // veía como "dos imágenes superpuestas". Cuando el frente no tiene arte
  // propio, se deja vacío: es preferible una camiseta limpia en el frente que
  // el mismo motivo duplicado en las dos caras.
  // OJO: los props se leen como props.frontUrl / props.backUrl — este archivo
  // usa `const props = defineProps(...)`, no destructuring, así que los nombres
  // sueltos no existen y referenciarlos lanza ReferenceError.
  const sameArt = props.frontUrl && props.backUrl && props.frontUrl === props.backUrl
  const configs = [
    frontCanvas && !sameArt && { tex: frontCanvas, side: 'front', zone: frontZone },
    backCanvas && { tex: backCanvas, side: 'back', zone: backZone },
  ].filter(Boolean)

  for (const cfg of configs) {
    const [x, y, z] = zoneCenter(cfg.zone)
    // El arte se recortó al contenido (ya no es 1:1): escalamos dentro de la
    // zona respetando su aspect real para no deformar el motivo.
    const aspect = cfg.tex.width / cfg.tex.height
    let dw = cfg.zone.w, dh = cfg.zone.h
    if (aspect > 0) {
      if (cfg.zone.w / cfg.zone.h > aspect) dh = cfg.zone.h
      else dh = cfg.zone.w / aspect
      dw = dh * aspect
    }
    let geo
    try {
      geo = makeDecalGeo(cfg.side, x, y, z, dw, dh)
    } catch (e) { continue }
    const mat = makeDecalMaterial(makeCanvasTexture(cfg.tex))
    decalsGroup.add(new THREE.Mesh(geo, mat))
  }
}

function applyColor() {
  if (!shirtMat) return
  shirtMat.color = new THREE.Color('#' + color.value)
}

async function loadDecalTextures() {
  const seq = ++loadSeq
  try {
    const flip = mirror.value
    const tasks = []
    // Solo recargamos las caras que faltan (o todas si el flip cambió, porque
    // setMirror vacía la caché antes).
    if (props.frontUrl && !frontCanvas) {
      tasks.push(loadArtAsCanvas(props.frontUrl, flip).then((c) => { frontCanvas = c }))
    }
    if (props.backUrl && !backCanvas) {
      tasks.push(loadArtAsCanvas(props.backUrl, flip).then((c) => { backCanvas = c }))
    }
    await Promise.all(tasks)
    if (seq !== loadSeq) return // llegó una carga más nueva
    rebuildDecals()
  } catch (e) {
    if (seq === loadSeq) {
      state.value = 'error'
      errorMsg.value = 'No se pudo cargar el arte: ' + (e?.message || '')
    }
  }
}

function applySize() {
  const canvas = canvasRef.value
  if (!canvas || !renderer || !camera) return
  const w = canvas.clientWidth || 1
  const h = canvas.clientHeight || 1
  renderer.setSize(w, h, false)
  camera.aspect = w / h
  camera.updateProjectionMatrix()
}

function animate() {
  raf = requestAnimationFrame(animate)
  if (controls) controls.update()
  if (autoRotate.value && holder) {
    holder.rotation.y += 0.004
  }
  renderer?.render(scene, camera)
}

function initThree() {
  const canvas = canvasRef.value
  if (!canvas) return

  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
  renderer.shadowMap.enabled = true
  renderer.outputColorSpace = THREE.SRGBColorSpace

  scene = new THREE.Scene()
  // Fondo en la escena (no en el CSS): claro y neutro, sin depender de
  // transparencia WebGL. El ping-pong de canvas opaco tapaba el gradiente
  // del contenedor y dejaba la prenda en negro.
  scene.background = new THREE.Color(0xdde1e8)

  camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100)
  camera.position.set(0.85, 0.0, 1.35)

  controls = new OrbitControls(camera, canvas)
  controls.enableDamping = true
  controls.dampingFactor = 0.08
  controls.enablePan = false
  controls.minDistance = 0.9
  controls.maxDistance = 3.2
  controls.maxPolarAngle = Math.PI / 2 + 0.2
  controls.target.set(0, -0.05, 0)

  // NOTE: desde three r155+ el renderer usa unidades físicas (useLegacyLights
  // deshabilitado por defecto), así que las intensidades van mucho más altas.
  const amb = new THREE.AmbientLight(0xffffff, 3.2)
  scene.add(amb)
  const key = new THREE.DirectionalLight(0xffffff, 4.5)
  key.position.set(2, 3, 3.5)
  scene.add(key)
  const rim = new THREE.DirectionalLight(0xffffff, 2.2)
  rim.position.set(-2, 1.5, -2.5)
  scene.add(rim)
  const fill = new THREE.DirectionalLight(0xffffff, 1.8)
  fill.position.set(0, 0.5, -1.5)
  scene.add(fill)

  const ground = new THREE.Mesh(
    new THREE.CircleGeometry(2.2, 48),
    new THREE.ShadowMaterial({ opacity: 0.18 })
  )
  ground.rotation.x = -Math.PI / 2
  ground.position.y = -0.42
  ground.receiveShadow = true
  scene.add(ground)

  holder = new THREE.Group()
  scene.add(holder)
  decalsGroup = new THREE.Group()
  holder.add(decalsGroup)

  const loader = new GLTFLoader()
  loader.load('/models/shirt_baked.glb', (gltf) => {
    const root = gltf.scene
    shirtMesh = root.getObjectByName('T_Shirt_male') || root
    shirtMat = (Array.isArray(shirtMesh.material) ? shirtMesh.material[0] : shirtMesh.material) || new THREE.MeshLambertMaterial()

    root.traverse((n) => {
      if (n.isMesh) {
        n.castShadow = true
        n.receiveShadow = true
        if (n.material?.map) n.material.map = null // tela tintada plana; el arte va en decals
      }
    })

    holder.add(root)
    state.value = 'ready'
    applyColor()
    loadDecalTextures()
  }, undefined, (err) => {
    state.value = 'error'
    errorMsg.value = 'No se pudo cargar el modelo 3D: ' + (err?.message || 'desconocido')
  })

  applySize()
  resizeObserver = new ResizeObserver(() => applySize())
  if (canvas.parentElement) resizeObserver.observe(canvas.parentElement)
}

function setColor(c) { color.value = c; applyColor() }
function setPosition(p) { position.value = p; rebuildDecals() }
function setMirror(v) {
  mirror.value = v
  // Vaciar caché para forzar recarga con el flip aplicado.
  frontCanvas = null
  backCanvas = null
  loadDecalTextures()
}

// Cambio de diseño seleccionado: limpiar la caché y recargar las texturas de
// frente/reverso, para que la camiseta cambie dinámicamente.
watch(() => [props.frontUrl, props.backUrl], () => {
  if (state.value === 'loading') return
  frontCanvas = null
  backCanvas = null
  loadDecalTextures()
})

onMounted(() => {
  initThree()
  animate()
})

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  resizeObserver?.disconnect()
  clearDecals?.()
  renderer?.dispose()
  renderer = null
})
</script>