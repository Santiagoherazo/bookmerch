# BookMerch v57 — Mejoras de Composición y Diseño

## Resumen
Esta versión cierra las brechas críticas de conocimiento de diseño de camisetas identificadas
en el diagnóstico v56. El sistema ahora tiene doctrina real sobre cómo vive el diseño
en la prenda como objeto físico.

---

## Mejoras implementadas

### 1. PrintZone — Tabla de zonas anatómicas reales
**Archivo:** `backend/core/domain/design_blueprint.py`

Codifica 7 zonas de impresión con dimensiones reales en cm, distancia desde el cuello,
peso visual percibido y notas específicas de composición:

| Zona | Tamaño | Uso |
|------|--------|-----|
| chest_center | 30×30cm | Gráfico hero principal |
| chest_left_pocket | 8×8cm | Logo/sello pequeño |
| full_back | 35×45cm | Narrativa, texto, arte grande |
| back_upper | 25×12cm | Texto secundario, colección |
| sleeve_left | 6×18cm | Detalle insider vertical |
| collar_back | 10×4cm | DataBlock editorial |
| full_front | 35×50cm | Arte full bleed |

El GenreRouter asigna automáticamente la zona según `CompositionMode`:
- `FULL_BLEED` → `full_front`
- Resto → `chest_center`

---

### 2. NarrativeDiptych — Sistema narrativo frente+espalda
**Archivo:** `backend/core/domain/design_blueprint.py`

6 patterns probados de merch exitoso, asignados automáticamente por bloque literario:

| Bloque | Pattern | Lógica |
|--------|---------|--------|
| B (Filosofía) | SYMBOL_MANIFESTO | Símbolo al frente, manifiesto atrás |
| C oscuro/terror | TENSION_RESOLUTION | Tensión al frente, revelación atrás |
| C épico | OUTSIDE_INSIDE | Mundo exterior al frente, lore atrás |
| D (Romance) | QUOTE_IMAGE | Imagen al frente, cita atrás |
| A (Ciencias) | ICON_CONTEXT | Diagrama al frente, contexto atrás |
| E (Clásicos) | SYMBOL_MANIFESTO | Símbolo clásico al frente, texto atrás |

---

### 3. GarmentColorContext — Color de tela como variable activa
**Archivo:** `backend/core/domain/design_blueprint.py`

El color de la tela ya no es neutro. Para cada color de tela hay reglas específicas de
contraste mínimo, colores que funcionan y colores que desaparecen.

Telas soportadas: `black`, `white`, `dark_navy`, `gray`, `natural`, `custom`.

Por defecto: tela negra (MADWAYS trabaja principalmente en negro).

Cómo cambiar el color de tela antes de generar:
```python
blueprint.garment_color_ctx = GarmentColorContext(GarmentColor.WHITE)
```

---

### 4. TypographyDirective — Sistema tipográfico por CompositionMode
**Archivo:** `backend/core/domain/design_blueprint.py`

Cada modo de composición tiene ahora su propio sistema tipográfico:

| Modo | Peso tipográfico | Tracking | Size ratio |
|------|-----------------|----------|-----------|
| CENTERED_ICON | mínima/auxiliar | wide | 10% |
| TEXT_OVER_ART | condensed heavy | tight | 65% |
| ART_BLEEDS_TEXT | distressed/brush | normal | 40% |
| FULL_BLEED | sin tipografía | — | 0% |
| SPLIT_DIPTYCH | contraste deliberado | mixto | 35% |
| EDITORIAL_STAMP | light extended | very wide | 70% |

Incluye referencia de marca para cada modo (Stüssy, Paloma Wool, Rick Owens, etc.)

---

### 5. NegativeSpaceRatio — Espacio negativo por modo
**Archivo:** `backend/core/domain/design_blueprint.py`

Ratio de espacio negativo recomendado con mín/ideal/máx y nota explicativa.
Inyectado en el prompt para que el LLM no llene el canvas por defecto.

---

### 6. BLOCK_ANCHOR_REFERENCES — Referentes de marca/artista por bloque
**Archivo:** `backend/core/domain/design_blueprint.py`

Cada bloque literario tiene ahora marcas, artistas y un "prompt anchor" que el LLM
puede usar como ancla visual:

- **Bloque B:** Obey, Barbara Kruger, Rodchenko
- **Bloque C:** Killstar, Alexander McQueen, Harry Clarke
- **Bloque D:** Paloma Wool, Aubrey Beardsley
- **Bloque A:** Brain Dead, Victorian scientific illustration
- **Bloque E:** Dover Publications, Gustave Doré

---

## Cómo el sistema aprende de ejemplos reales

El `StyleLearner` (skills/__init__.py) ya soporta subir imágenes de camisetas
y extraer el estilo. Con las mejoras v57, el análisis ahora incluye:

- `composition_layout`: cómo se divide el espacio (ej: "tipo 70% + ilustración 30%")
- `text_treatment`: tipografía si existe (peso, tracking, posición)
- `visual_hierarchy`: qué ves primero, segundo y tercero
- `spatial_proportions`: distribución de espacio aproximada

Para aprender de una camiseta nueva:
1. Subir la imagen en la pantalla de Skills → Style Learner
2. El sistema extrae estilo, composición, tipografía y paleta
3. El estilo aprendido puede aplicarse en futuros diseños

---

## Archivos modificados

- `backend/core/domain/design_blueprint.py` — Refactoring mayor con 6 nuevos dataclasses
- `backend/core/use_cases/genre_router.py` — 2 nuevos métodos + importaciones v57
- `backend/infrastructure/ollama/__init__.py` — Inyección de directivas v57 en prompts

## Retrocompatibilidad

Todos los campos v57 son opcionales con defaults sensatos.
Los blueprints serializados antes de v57 se deserializan correctamente —
los campos nuevos usan sus valores por defecto.
