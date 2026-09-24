# ux-audit-f1.md — Auditoría UX · FASE 1 (score en galería)

**Rol:** ux-designer · **Fecha:** 2026-09-20 · **Estado:** v1 · **Sin commits.**
**Ámbito:** `/gallery/4f9a0969-9e42-4bc8-ac30-a1944b3d9748` (libro_prueba, 4 ideas) y cruce `/gallery/70ecf7e6…` (harrypotter). Chromium real (playwright-core, `/usr/bin/chromium`) a 1440, 768 y 390 px.
**Evidencia:** `/tmp/opencode/ej5qa/ui/f1_ux/` (`f1_desktop_all.png`, `f1_feedback_like.png`, `f1_mobile_all.png`, `f1_mobile_precise.png`, `f1_mobile_zoom_tile.png`, `f1_degradado.png`, `f1_other_book.png`, `probe_run.log`, `ux_probe.json`).
**Sobre el código:** `frontend_vue/src/views/GalleryView.vue` (criteria→score/ángulo/repetida/👍👎) · `frontend_vue/src/services/api.js` (`getIdeaCriteria` catch→null) · `backend/api/routers/v2.py` (gate `V2_IDEA_SCORE`, criterio read-only, feedback→Postgres) · `backend/core/use_cases/idea_score.py` (motor: `idea_score = creatividad × cumplimiento`, 8 reglas binarias, umbral parroting 0.55).

---

## 1. SEMÁNTICA — "0.150" no es accionable

**Qué ve el usuario hoy (datos reales del desplegado):**

| idea | sticker | tooltip (hover) | reglas incumplidas |
|---|---|---|---|
| Cámara del Fuego | **15** (rojo) | Idea score: 15% — creatividad 20% · cumplimiento 75% | R2 prompt<60 · R6 técnica no whitelist |
| Llave que Brota | **18** (rojo) | 18% — creatividad 20% · cumplimiento 88% | R2 prompt<60 |
| Cámara Obscura | **15** (rojo) | 15% — creatividad 20% · cumplimiento 75% | R2 · R6 |
| Jardín de las Rosas | **15** (rojo) | 15% — creatividad 20% · cumplimiento 75% | R2 · R6 |

- **El número solo (0–100) no traslada significado.** El usuario no sabe qué es un 15, a qué se refiere (¿calidad estética? ¿viabilidad de impresión?), ni en qué unidad (%). El breakdown `creatividad · cumplimiento` existe pero **solo en el `title` (hover)** → invisible en móvil y no accesible por teclado.
- **El score hoy es no-discriminativo: techo estructural rojo.** El motor (idea_score.py L200–223) fija `creatividad = 0.2` cuando la idea no tiene `angulo` canónico (todas vacías, F2 pendiente). Producto: `score ≤ 0.2 × cumplimiento(≤1) = 0.2 < umbral ámbar 0.35`. **Ninguna idea podrá ver jamás ámbar/verde mientras falten ángulos.** Con la data actual (0.150–0.175) la galería es un muro rojo 📕 que no separa "mejor idea" de "peor idea" (Llave que Brota=18 es la única con cumplimiento 88%, pero visualmente es otro rojo).
- **No hay regla visible → no hay acción.** Quejarme de "15" sin decir qué rompió no me deja mejorar nada. El breakdown de reglas (`reglas: {r1…r8}`) existe en la API pero la UI no lo muestra. El ejemplo del pedido ("rompió 3 reglas: técnica no whitelist, prompt<60, paleta OK") es exactamente lo que falta en pantalla.
- **Semántica del umbral ambigua:** verde/ámbar/rojo sugieren "bueno/regular/malo", pero el score es *potencial de producción* con el techo estructural de 0.2; los umbrales 0.55/0.35 fueron calibrados para el caso con ángulo (F2), no para el estado actual.

## 2. JERARQUÍA — el sticker compite con la idea; "repetida" y "rojo" se confunden

- La "thumbnail" es texto (chip `tipo` + `elemento_central` sobre gradiente) — no hay imagen real. **El sticker rojo 11px bold es el elemento más saturado del tile** y polariza la mirada lejos del `elemento_central` (que es el contenido). El color de estado rojo 🍅 roba jerarquía a la idea misma.
- **"repetida" (rojo) y score rojo comparten esquina y color.** Son dos señales distintas (parroting bloqueado vs score bajo) pero se leen como una. Además **semántica contradictoria:** el badge dice `"Idea descartada por parecerse demasiado a otra ya explorada"` pero la idea **no está descartada**: sigue clickeable, con score, con 👍/👎 y con "Variaciones ⇄". Si está "repetida", ¿por qué puedo variarla y votarla? Falta un tratamiento visual distinto (tile atenuado / sin acciones) o renombrar el objetivo del badge (ej. "≈ otra idea ya explorada").
- **Pill del ángulo (violeta): hoy ausente en 100% de los tiles** (angulo='' en las 4 ideas; 4/4 sin pill). El espacio reservado queda vacío — bien como diseño, pero conviene ocultarlo hasta F2 y no dejar esquinas que cambian de altura según señales presentes.

## 3. FLUJO DE FEEDBACK — contador local confunde; falta contexto de propósito

- **👍/👎 funcionan** (verificado): click → botón pasa a estado activo (emerald/red) y el header muestra `👍 1 · 👎 0`. **Pero el contador es de sesión local** (computed sobre `store.ideaFeedback`, clave `bookId:index`) → desaparece al recargar y **no coincide con lo que el servidor persiste** (`POST /api/v2/ideas/feedback` hace upsert y devuelve `counts` que la UI nunca usa). El usuario no sabe si su voto "quedó" o si los números que ve son suyos o de todos.
- **No hay meta de calibración:** nada dice cuántas ideas faltan votar para "calibrar" (ej. "votaste 2 de 12 ideas — votá al menos 8 para afinar"). El `n` pequeño actual (4 ideas) no da confianza de que el voto tenga efecto.
- **No se comunica que el voto entrena al teacher:** feedback → Postgres (`feedback_repo.upsert_async`), pero la UI no explica que votar mejora el corpus/curriculum del generador. Si el objetivo de F4 es usar estos votos como ejemplos, falta la transparencia (y si NO se consumen aún, el usuario se siente votando a un buzón).

## 4. DEGRADACIÓN — coherente, sin roturas

- Test real (ruta abortada en Chromium, exactamente el caso endpoint caído/gate `V2_IDEA_SCORE` off): **4 tiles siguen renderizándose, sin pageerror, con el fallback "Pantone"** (dot de paleta) en lugar del sticker. `getIdeaCriteria` captura el error y devuelve `{}` (api.js L197–211).
- La degradación deja: tiles + pantone + 👍/👎 + "Variaciones" — **UI idéntica a pre-F1**. ✔ No hay sticker fantasma ni medidas vacías.
- Matiz: el fallback usa `idea.paleta` (si vacía → corner vacío); el pill y el badge también desaparecen (dependen de criteria). Coherente. Sugerencia menor: en estado degradado el header podría mostrar "score no disponible" en vez de nada, para no "silencio" sin explicación.

## 5. MÓVIL 390px — colapso del shell, los elementos F1 se enciman

- **Hallazgo principal (pre-existente, pero F1 lo expone):** el app-shell deja una `aside` de **240px fija** en todos los anchos → a 390px el `main` queda en **150px** y el grid de galería en **102px** (medido: `gridW=102`, `gridX=264`). El contenido es inusable a 390.
- Dentro de un tile de 102px (medido en el probe móvil) los elementos F1 colisionan geométricamente:

| elemento | top rel | x rel | size | resultado |
|---|---|---|---|---|
| score "15" | 12 | 12 | 29×21 | solo (ok) |
| "Variaciones ⇄" | 50 | -7 | 95×38 | **ocupa x -7..88 — tapa el tile** |
| badge "repetida" | 64 | 12 | 65×18 | **debajo del botón Variaciones (x 12..77 ∩ y 50..88)** |
| 👍 | 70 | 8 | 29×22 | **solapa con Variaciones** |
| 👎 | 70 | 41 | 29×22 | **solapa con Variaciones** |

- A 768px ya mejora (grid 480 → tiles ~235px; todo entra), y en 1280 (tiles ~300px) está cómodo. **El problema es exclusivo <=640px por el sidebar fijo.**
- Recomendación estructural (no solo de F1): el sidebar debe colapsar a `<768px` (drawer/hamburguesa). Sin eso, ninguna cantidad de ajuste de badges arregla F1 en móvil.

---

## TOP 3 CAMBIOS para F1.5 (prioridad)

1. **Calibrar el score para el estado sin ángulo (F2 pendiente) o no mostrar sticker aún.**
   Hoy: `creatividad=0.2` → techo 0.2 → **todo rojo**, sticker sin poder discriminativo. Dos alternativas: (a) escalar transitoriamente el umbral rojo a `≤0.25` y añadir línea de "techo (sin ángulo)" para que ámbar/verde signifiquen algo mañana, o (b) **ocultar el sticker hasta que F2 llene `angulo`/`tension`** y mostrar solo el breakdown en tooltip. Acompañar con microleyenda inline: "la creatividad 20% te está tapando el score — falta el giro (ángulo)". Es el hallazgo que hoy degrada toda la pantalla.

2. **Breakdown accionable en la propia tile, no solo en hover:**
   Sustituir el número crudo por `score + compt` breakdown visible (ej. `${creatividad} / ${cumplimiento}` también numéricos), tooltip por popover con las **reglas rotas concretas** ("rompió 3: técnica no whitelist · prompt<60 · paleta OK") accesible en click y teclado (móvil no tiene hover). Así el 15 se vuelve "qué le falta" (→ accionable: regenerar con brief, cambiar técnica).

3. **Responsive del shell + layouts de corner desacoplados (para móvil):**
   - Colapsar la `aside` 240px → drawer/hamburguesa en `<768px` (pre-existente; sin esto no se puede diseñar F1 en móvil).
   - En tiles pequeños: reordenar la esquina L-S (quitar "Variaciones ⇄" inline en móvil o moverlo al body del tile debajo de la descripción), colocar thumbs en la parte inferior derecha fuera del área de badges superiores, y separar visualmente "repetida" (tile atenuado + sin acciones activas) del score rojo (cambiar su píldora a gris/anillo + texto "repetida" en lugar de píldora roja).

**NOTAS complementarias (no punitivas):**
- El copy del badge "repetida" dice "descartada" pero la idea está activa → revisar texto ("≈ ya explorada") o atenuar el tile.
- El contador del header: aclarar que es local ("tus votos en esta sesión") y/o sumar los `counts` que ya devuelve el servidor (feedback_repo) para una cifra coherente.
- El pill violeta hoy no aparece nunca (0/4) — ok ocultarlo hasta F2.
- Verificado end-to-end: 0 pageerror, 0 overflow viewport, degradación sin roturas, feedback funcional.