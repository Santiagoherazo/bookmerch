# b6-cableado-filtros.md — B6: halftone/noise_gradient ahora sí llegan a todos los modos y al print asset

**Rol:** B6 · **Fecha:** 2026-09-22 · **Estado:** Corregido · **Sin commits.**
**Bug:** "Los filtros `halftone` y `noise_gradient` se invitaban desde la API sin
efecto en flujos reales". La investigación mostró que el diagnóstico original era
**parcialmente obsoleto** y el gap real era de **consistencia entre modos**.

---

## Diagnóstico

- `ProductionFilters.from_dict` **sí** parsea los 4 flags; `GenreRouter._BLOCK_DEFAULT_FILTERS`
  los setea por bloque (A/E → `halftone`, B → halftone+chiaroscuro+distressed,
  C/D → `noise_gradient`, etc.). El blueprint **sí** entregaba los flags.
- `LayerCompositor` tenía **3 call-sites inconsistentes**:
  - `compose()` (post-composición): solo `distressed_cloth` (canvas) y `chiaroscuro` (print asset, L165-167).
  - `_compose_centered_icon` (default): sí aplicaba chiaroscuro→halftone→noise (L367-377).
  - Los otros 5 modos (`TEXT_OVER_ART`, `ART_BLEEDS_TEXT`, `FULL_BLEED`, `SPLIT_DIPTYCH`, `EDITORIAL_STAMP`): solo `chiaroscuro`.
- Resultado: un diseño con `halftone_overlay`/`noise_gradient` solo mostraba efecto
  en CENTERED_ICON; en el resto de modos la API "invitaba a usarlos sin efecto", y
  el `print_asset` exportado nunca reflejaba halftone/noise.

## Cambio

- Nuevo helper `LayerCompositor._apply_production_filters_to_hero(hero, blueprint, filters_applied)`
  = chiaroscuro → halftone (dot_size=4) → noise_gradient, deduplicando `filters_applied`.
- Reemplazados los 6 bloques duplicados de los `_compose_*` por el helper.
- `print_asset = hero_img.copy() + chiaroscuro` → `print_asset = helper(hero_img, ...)`,
  así el exportado coincide visualmente con el canvas.

## Verificación

- `tests/test_layer_compositor.py`: +6 tests — parametrizado de los 5 modos
  no-centered (halftone+noise llegan al canvas) y print asset con filtros.
- `pytest tests/test_layer_compositor.py -q` → **52 passed**.
- Suite completa → **186 passed** / 2 failed pre-existentes en
  `test_f4_teacher_angular.py` (self-teacher mock, fuera de alcance; fallan también
  en el árbol pristino).