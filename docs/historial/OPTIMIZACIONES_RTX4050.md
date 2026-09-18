# BookMerch — Optimizaciones para RTX 4050 6 GB

## Tu hardware
| Componente | Spec | Relevancia |
|---|---|---|
| CPU | Ryzen 5 8645HS 4.30 GHz | 6C/12T, eficiente para CPU-VAE |
| RAM | 16 GB 5600 MT/s | Suficiente para modelos en RAM overflow |
| GPU | RTX 4050 Laptop 6 GB | VRAM crítica — gestión agresiva necesaria |
| Almacenamiento | 477 GB (176 GB libre) | Modelos ~5 GB total |

---

## Cambios aplicados

### 1. `.env` — Modelo LLM más eficiente
```
OLLAMA_MODEL=llama3.2:3b   # antes: llama3.1:8b
```
**Por qué:** llama3.2:3b usa ~2 GB VRAM vs ~5 GB del 8b. La calidad de prompts de diseño
es comparable. Si notas prompts muy cortos, cambia a `llama3.1:8b`.

### 2. Ollama — opciones de inferencia GPU
```python
"num_ctx": 2048,    # antes: default 4096 — ahorra ~600 MB VRAM
"num_gpu": 99,      # todas las capas a GPU
"num_thread": 6,    # 6 threads CPU para layers que no caben en GPU
"f16_kv": True,     # KV cache en fp16 — menos VRAM, igual calidad
```

### 3. docker-compose — Ollama GPU overhead
```yaml
OLLAMA_GPU_OVERHEAD=536870912   # reserva 512 MB para OS GPU
OLLAMA_KV_CACHE_TYPE=q8_0       # KV cache cuantizado — menos VRAM
OLLAMA_FLASH_ATTENTION=1        # ya estaba, confirmado
```

### 4. docker-compose — ComfyUI fp8
```yaml
--fp8_e4m3fn-unet   # pesos UNet en fp8 durante inferencia (-400 MB VRAM)
```
Ya tenías `--lowvram --cpu-vae` que son los más importantes para 6 GB.

### 5. ComfyUI workflow — scheduler `simple`
```python
"scheduler": "simple"   # antes: "beta"
```
**Por qué:** `simple` está diseñado para modelos de pocos steps como Flux Schnell.
Con 4 steps da mejor detalle en bordes y texto que `beta`.

### 6. Redis — límite de memoria
```yaml
--maxmemory 256mb --maxmemory-policy allkeys-lru
```
Redis por default no tiene límite y puede crecer. 256 MB es más que suficiente.

### 7. Uvicorn — 2 workers
```yaml
--workers 2 --limit-concurrency 20
```
Con 1 worker (default), una request lenta bloquea el health check.
Con 2 workers se manejan requests paralelas sin competir con la GPU.

---

## Distribución típica de VRAM durante generación

```
Total VRAM: 6144 MB
├── OS / Driver:           ~200 MB
├── Ollama reserva:         512 MB (OLLAMA_GPU_OVERHEAD)
├── ComfyUI Flux GGUF Q4:  ~2300 MB
├── ComfyUI CLIP (T5/L):   ~700 MB
├── ComfyUI KSampler:      ~600 MB (pico durante steps)
├── Latent buffer 1024px:  ~200 MB
└── Libre (mínimo):        ~632 MB ✅
```
VAE decode corre en CPU → no consume VRAM adicional.

---

## Si quieres más calidad (sacrificando velocidad)

Edita `.env`:
```bash
OLLAMA_MODEL=llama3.1:8b    # prompts más creativos y detallados
FLUX_STEPS=4                # NO aumentar — Schnell está entrenado para 4 steps
PRINT_SIZE=1024             # NO aumentar con 6 GB VRAM
```

## Tiempos esperados (RTX 4050 Laptop)
| Operación | Tiempo estimado |
|---|---|
| Analizar libro (LLM 3b) | 5-15 segundos |
| Generar diseño 1024px (4 steps) | 15-25 segundos |
| Descarga modelos (primera vez) | 15-30 minutos |

---

## v54 — Resiliencia post-crash ComfyUI (hotfix 2026-06-09)

### Problema
Tres tipos de fallo observados en los logs, todos consecuencia de OOM en VRAM:

| Hora | Fallo | Duración perdida |
|------|-------|-----------------|
| 05:16 | ComfyUI crasheó (job desapareció de cola y /history) | 519s |
| 06:33 | Job entró en estado `error` en ComfyUI pero se esperó hasta el timeout de 20min | **1207s** |
| 13:31 | Job siguiente falló porque `_wait_ready(60s)` es insuficiente tras reinicio Docker | 64s |

### Causa raíz
1. **`_wait_ready(60s)` fijo:** Docker tarda 60–120s en reiniciar ComfyUI y cargar Flux. Con 60s de espera, el siguiente job siempre falla.
2. **Sin detección de `error` en la cola:** El poll loop detecta `error` en `/history` (bien), pero si el job queda en estado `error` en la **cola** de ComfyUI (raro pero posible), esperaba los 20min completos antes de abortar.
3. **Sin memoria entre jobs:** Cada `generate()` llamaba `_wait_ready(60)` sin saber si ComfyUI acababa de crashear.

### Fixes aplicados en `infrastructure/comfyui/__init__.py`

**Fix A — `_last_crash_ts` tracking:**
```python
# En __init__, nuevo atributo:
self._last_crash_ts: float = 0.0
```

**Fix B — `_wait_ready` adaptativo:**
```python
_since_crash = time.monotonic() - self._last_crash_ts
_ready_timeout = 180 if _since_crash < 300 else 60
```
Si ComfyUI crasheó hace menos de 5 minutos → espera 180s en lugar de 60s.

**Fix C — Registrar crash en todos los puntos de detección:**
- Cuando job desaparece de cola Y de /history (crash confirmado)
- Cuando se recibe `ConnectError` en el poll loop (primer error = crash OOM)

**Fix D — Abort temprano si la cola reporta `error`:**
```python
if state_val == "error":
    self._last_crash_ts = time.monotonic()
    raise RuntimeError(f"ComfyUI reportó error en cola para job {pid[:8]} ...")
```
Evita esperar los 20min completos.

### Corrección adicional en `.env`
`VRAM_WARNING_MB` estaba en `800` en `.env` pero `1200` en `docker-compose.yml` → unificado a `1200`.
