# Diagnóstico F3 — por qué no se veían los componentes

Fecha: 2026-10-02. Diseño de prueba: `efb37074-cd81-4822-9037-ac5bec1b8cf7` ("Caja de libros").
Todo lo de abajo está medido sobre esa corrida, no deducido.

---

## 1. Resumen

El pipeline **sí ejecuta las 12 etapas y termina_reportando éxito**. El problema es que
**cinco de los seis componentes gráficos no existen**: Flux devuelve lienzos blancos y el
recorte de fondo termina borrándolos por completo. La interfaz mostraba el desglose de
esos componentes vacíos, así que los cuadros se veían en negro.

Peor: el fallo real de ComfyUI (OOM) se captura como `WARN` y el build **igual reporta
`OK`**. Un componente que no se generó es indistinguible de uno que sí.

Cuatro fallos independientes, ninguno en el compositor:

| # | Fallo | Efecto medido |
|---|-------|---------------|
| 1 | ComfyUI muere por RAM y el error se traga | 1 de 6 extras perdidos sin aviso |
| 2 | Flux devuelve lienzos blancos | 5 de 6 extras con 94–100% blanco |
| 3 | El recorte de fondo borra la imagen, no el fondo | hero 100% → 36%; dos extras a 0.0% |
| 4 | El plan de extras lo decide el LLM en cada build | 1, luego 3, luego 1, luego 2 extras |

---

## 2. El proceso completo, etapa por etapa

Medido en la corrida con ventana de 840 s (navegador real, SSE, reloj del navegador).

| t (s) | Etapa | Qué produce | Estado |
|-------|-------|-------------|--------|
| 0.0 | `/studio` → click en la tarjeta | carga el diseño | ✅ |
| 8.2 | `POST /designs/{id}/build` | acepta el job | ✅ 200 |
| 8.8 | `Preparando los complementos` 5% | pide el ComplementPlan al LLM | ⚠️ no determinista |
| 45.6 | `Generando extra 1 de 1` 30% | Flux, 1 llamada | ⚠️ 134 s |
| 179.9 | `Armando las capas` 58% | `LayerCompositor.compose()` | ✅ 8 capas |
| 181.0 | `Creando composición` 62% | `build_composition_breakdown()` | ⚠️ cuadro vacíos |
| 186.8 | `Midiendo los colores` 64% | paleta + SVG | ✅ |
| 194.1 | `Camiseta lista` 100% | mockups MADWAYS | ⚠️ ver §4 |

Coste real: **~195 s con 1 extra, ~400 s con 2**. El 70% del tiempo es Flux generando
ornamentos que en su mayoría no sirven.

### 2.1 El plan de extras (etapa de 8.8 s)

`ComplementPlan` lo genera el LLM en cada build desde `plan.graphic_elements[:3]`.
Para **el mismo diseño**, en corridas distintas:

```
graphics=1   (corner)
graphics=3   (motif, border, corner)
graphics=1   (badge)
graphics=2   (badge, border)
```

No hay caché ni seed. El plan cambia entre corridas, así que los nombres
`graphic_1_badge` / `graphic_2_border` apuntan a elementos distintos según cuándo se mire,
y los `_raw_` viejos quedan huérfanos mezclados con los nuevos.

### 2.2 La generación de cada extra (etapa de 45–180 s)

`backend/worker/gpu_worker.py:2049` llama a `c.flux.generate(...)` una vez por extra.
Medición del contenido de salida (blanco = `lum>240 y sat<25`, oscuro = `lum<128`):

```
graphic_1_badge_raw   98.9% blanco    0.0% oscuro   VACÍO
graphic_1_corner_raw  98.0% blanco    0.7% oscuro   VACÍO
graphic_1_motif_raw   93.6% blanco    1.6% oscuro   VACÍO
graphic_2_motif_raw   98.7% blanco    0.0% oscuro   VACÍO
graphic_3_corner_raw 100.0% blanco    0.0% oscuro   VACÍO
graphic_2_border_raw  79.3% blanco    6.8% oscuro   el único con contenido
artwork (hero)        63.8% blanco   22.6% oscuro   OK
```

Flux **sí dibuja algo** (`std` 45–54), pero casi todo blanco: es un boceto lavado, no un
ornamento. El hero, con el mismo modelo y los mismos parámetros, sale bien.

Probado con el mismo adaptador, dos prompts:

| prompt | blanco | oscuro |
|--------|--------|--------|
| el actual (`_ISOLATED_SUBJECT`, "pure white background") | 94.7% | 4.0% |
| reescrito, sin mencionar blanco | 94.1% | 5.2% |
| sin mencionar fondo alguno | (generación abortada por crash, §3.1) | — |

**El prompt no es la causa.** Dos variantes muy distintas dan lo mismo.

Detalle de configuración que impide corregirlo por prompt
(`backend/infrastructure/comfyui/__init__.py:330,338`):

```
"guidance": 1.0     ← Flux Schnell destilado
"cfg":      1.0     ← el negative prompt se ignora
```

El negative enorme (`"scenery, landscape, environment, ground, floor, …"`) **no se aplica**;
el propio código lo admite en la línea 17. Y `cfg=1.0` hace que el texto pese muy poco.

### 2.3 El recorte de fondo (lo que borra los componentes)

`backend/core/use_cases/background_removal.py:54` — `remove_background_ai()` **nunca usa IA**:

```python
if _os.getenv("BOOKMERCH_REMBG") != "1":
    return remove_background_threshold(img_bytes)      # background_removal.py:73
```

`BOOKMERCH_REMBG` no está definido, así que siempre cae al umbral de color, que en
`background_removal.py:38` pone alpha 0 a **todo** píxel `lum>240 y sat<25`. No mira qué
está conectado al borde: borra el blanco **dentro** de la ilustración también.

Efecto medido, entrada → salida:

```
graphic_1_badge    100.0% →   0.0%    (vacío absoluto)
graphic_3_corner   100.0% →   0.0%    (vacío absoluto)
graphic_1_corner   100.0% →   1.9%
graphic_1_motif    100.0% →   6.2%
graphic_2_border   100.0% →  20.5%
artwork            100.0% →  36.0%
```

### 2.4 El desglose (lo que se ve en pantalla)

`build_composition_breakdown()` dibuja la original arriba y los componentes en cuadros.
La estructura **existe y es correcta**: banda superior de 411 px (la original) y dos filas
de 282 px (los cuadros), con separadores. Pero la tinta dentro de los cuadros:

```
fila 1 col1   variación 2.3   98.6% negro   ← vacío
fila 1 col2   variación 2.3   95.9% negro   ← vacío
fila 1 col3   variación 1.5   65.7% negro   ← casi vacío
fila 2 col1   variación 8.1   88.9% negro   ← el único con algo
fila 2 col2   variación 2.3   98.1% negro   ← vacío
fila 2 col3   variación 2.3   95.7% negro   ← vacío
```

Cinco de seis cuadros vacíos. El desglose **funciona**: está mostrando con fidelidad que
los componentes no existen.

### 2.5 La composición 2D y la camiseta

`print_flat_*.png` sale de `render_scene_print()` (`layer_compositor.py:2125`), que pega
hero + textos + extras por separado. Con los extras vacíos queda un rectángulo plano:
es la imagen que el usuario describe como basura.

`mockup_front` / `mockup_back` los compone MADWAYS: 1024×1024 RGB, 100% opaco, medio
`[40 38 35]`. Son mockups 2D, no 3D.

El **3D real sí existe**: `frontend_vue/src/components/ShirtViewer3D.vue` carga
`/models/shirt_baked.glb` con three.js y proyecta el estampado con `DecalGeometry`.

Pero la pestaña por defecto es la equivocada — `StudioView.vue:469`:

```js
const tabPorDefecto = () => {
  if (store.design?.composed_url) return 'Camiseta'   // ← mockup 2D de MADWAYS
  if (store.design?.scene?.layers?.length) return 'Escena'
  return '3D'                                          // ← el 3D real, nunca por defecto
}
```

`composed_url` apunta a `mockup_front`. Consecuencia: la app abre en el render 2D y el 3D
real queda escondido detrás de una pestaña.

---

## 3. Los cuatro fallos

### 3.1 ComfyUI muere por RAM y el build no se entera

`backend/infrastructure/comfyui/__init__.py` — al perder el job:

```
ComfyUI job bf806e72 desapareció de la cola Y de /history (154s) — probable crash
```

Y en el contenedor:

```
/opt/ai-dock/bin/supervisor-comfyui.sh: line 17: 856 Killed  python main.py ${ARGS_COMBINED}
```

**Killed** = OOM killer del cgroup. El contenedor tiene
`Memory=9126805504` (8.5 GiB) con `MemorySwap` igual → **cero swap**. La VRAM está libre
(5709 MiB libres), así que no es VRAM: es RAM de host.

Ocurrió en el build real:

```
WARN ⚠ graphic_elements[2] (border) falló: ... desapareció de la cola ... (154s)
```

Y otra vez, en mi propia prueba de prompts, en este diagnóstico. No es raro: es intermitente.

El agravante está en `gpu_worker.py:2079`:

```python
except Exception as _ele:
    L.warn(f"graphic_elements[{_i}] ({_el.role.value}) falló: {_ele}")
```

Se registra un `WARN`, el ciclo sigue, y dos líneas después:

```
OK ✓ ComplementPlan OK — … graphics=1
```

El build **reporta éxito con un componente menos**. Quien lee el resultado no tiene forma
de saber que falta algo.

### 3.2 Flux devuelve lienzos blancos

Ver §2.2. 5 de 6. No es el prompt (dos variantes distintas → mismo resultado), no es el
modelo (el hero sale bien con el mismo), y no es la VRAM.

Lo que sí es: `cfg=1.0` ignora el negative, y el extra se pide con
`_ISOLATED_SUBJECT = "single subject isolated on a plain pure white background, …"`
combinado con `"filling the frame"`. Con adherence tan baja, lo que sobrevive es la orden
que el modelo mejor entiende: lienzo blanco.

### 3.3 El recorte de fondo destruye la imagen

`background_removal.py:38`. Un umbral global de blanco no es un recorte de fondo: es una
máscara de "píxeles claros", y se lleva por delante los whites internos del dibujo.

### 3.4 El plan de extras no es determinista

Ver §2.1. Sin seed ni caché, cada build pide un conjunto distinto.

---

## 4. Por qué la interfaz aggravationó el problema

- El desglose se mostraba **solo como enlace de texto** al pie del panel de progreso.
- Durante la fase "Creando composición" había un `F3_BREAKDOWN_DWELL = 6`: **6 segundos**.
- El comentario del código decía *"el canvas muestra el desglose"* y **no había ninguna
  imagen**: sólo un párrafo. El worker publicaba la capa `breakdown` por SSE, el navegador
  la recibía, y nadie la pintaba.

Verificado midiendo píxeles entre capturas de la corrida real:

```
captura 58% → captura 62% "Creando composición":  0.61% de píxeles distintos
```

Si el panel con la original y los cuadros hubiera aparecido, ese número sería de decenas
de puntos porcentuales. 0.61% es el texto de la fase cambiando. **No se mostró nada.**

Además la pestaña por defecto era el mockup 2D (§2.5), así que la primera imagen que se
veía al abrir el diseño era precisamente la que el usuario llama basura.

---

## 5. Corrección, en orden

1. **Ornamentos deterministas en vez de Flux.** Un ornamento geométrico (motivo, borde,
   sello, insignia) no necesita un modelo de difusión para existir. Elimina los crash de
   ComfyUI, los lienzos blancos y los ~134 s por componente, y hace que siempre haya
   algo que mostrar. Flux se queda para el hero, que es lo único que lo necesita.
2. **Recorte de fondo por relleno desde el borde.** Sólo se vuelve transparente lo que
   está conectado al borde. El blanco interno de la ilustración sobrevive.
3. **Rechazar componentes vacíos.** Si un componente sale por debajo de un umbral de
   contenido, no se publica y se dice. Nada de cuadros en negro.
4. **3D real como vista principal.** `tabPorDefecto()` devuelve `'3D'`, y la vista 3D
   muestra la original arriba y los componentes en cuadros abajo, cada uno con su
   descripción y un botón para regenerarlo.
5. **Iteración por componente.** Regenerar un solo componente con una descripción nueva,
   sin rehacer el build entero (que hoy son ~4–7 min).
6. **La composición 2D deja de ser la vista principal.** Pasa a ser un asset más, para
   quien la quiera exportar; no es lo primero que se ve.

---

## 6. Lo que este diagnóstico no cubre

- No verifiqué si `graphic_2_border` (el único bueno) es reproducible o fue suerte.
- No probé el recorte por relleno desde el borde contra los assets existentes; el punto 2
  está especificado pero no implementado.
- No medí el coste en VRAM de los ornamentos deterministas (debería ser cero).
