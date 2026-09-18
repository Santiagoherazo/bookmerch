# Templates de Prendas MADWAYS

## Formato requerido
PNG con fondo transparente (canal alpha), 2000×2000 px mínimo.

## Naming convention
`{garment}_{colorhex_minusculas}.png`

## Colores MADWAYS disponibles
- `tshirt_080808.png`   — Negro MADWAYS
- `tshirt_1a1a1a.png`   — Grafito MADWAYS
- `tshirt_f2f2f2.png`   — Blanco Roto MADWAYS
- `tshirt_29ff14.png`   — Verde Neón MADWAYS
- `tshirt_0d47ff.png`   — Azul Eléctrico MADWAYS

## Sin templates
Si no hay PNG, el sistema sintetiza la prenda automáticamente con sombras y pliegues realistas.

## Subir templates via API
POST /api/garments/templates/upload
  - image: foto de prenda (JPG/PNG con fondo blanco)
  - garment: tshirt|hoodie|longsleeve|totebag|cap|poster
  - color_hex: 1A1A1A (sin #)
  - remove_bg: true (remueve fondo automáticamente)
