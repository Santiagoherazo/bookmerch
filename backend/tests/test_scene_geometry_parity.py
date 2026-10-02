"""
Paridad del compositor vs SceneGraph (F0).

La invariante que sostiene todo lo demás: el grafo tiene que DESCRIBIR lo que
el compositor ya pintaba. Si divergen, el creador muestra una composición y el
PNG exportado es otra — dos verdades, el problema exacto que el grafo vino a
eliminar.

Se comparan las dos rutas de la misma geometría, capa por capa, sobre una
malla de escalas y roles. No necesita GPU ni Flux: sólo geometría.

Ejecutar:
    python -m pytest tests/test_scene_geometry_parity.py -v
"""

from __future__ import annotations
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from core.use_cases.layer_compositor import LayerCompositor


ROLES = ["badge", "motif", "corner", "otro-rol-desconocido", None, ""]
SCALES = [0.05, 0.08, 0.1, 0.15, 0.22, 0.3, 0.4, 0.5, 0.6, 0.9, None, 0.0, -1.0]
SIZES = [256, 512, 1024]


def comp():
    """LayerCompositor sin dependencias de plantilla ni de disco: sólo hace
    falta para la geometría y la construcción del grafo."""
    return LayerCompositor()


def _px_center(transform: dict, w: int, h: int) -> tuple[int, int]:
    return (round(transform["x"] * w), round(transform["y"] * h))


class TestGraphicGeometryParity:
    def test_una_sola_fuente_de_geometria(self):
        """El pintado y el grafo tienen que llamar a la MISMA función. No se
        puede verificar por inspección en runtime, así que se fija el
        contrato: la firma y el orden de los valores devueltos."""
        margin, x, y, el = LayerCompositor.graphic_geometry("badge", 0.22, 1024)
        assert isinstance(margin, int) and isinstance(x, int)
        assert isinstance(y, int) and isinstance(el, int)

    @pytest.mark.parametrize("role", ROLES)
    @pytest.mark.parametrize("scale", SCALES)
    @pytest.mark.parametrize("size", SIZES)
    def test_geometria_coherente(self, role, scale, size):
        margin, x, y, el = LayerCompositor.graphic_geometry(role, scale, size)
        zone = size - margin * 2
        # el tamaño del extra nunca se sale de la zona imprimible
        assert margin <= x and x + el <= size - margin + 1, f"x fuera de zona: {x}+{el} en {size}"
        assert margin <= y and y + el <= size - margin + 1, f"y fuera de zona: {y}+{el} en {size}"
        assert el >= 24, "el mínimo de 24 px existe para que un extra no sea invisible"
        assert el <= zone, "nunca más grande que la zona"

    def test_escala_se_acota(self):
        """Un scale de 0.9 no puede cubrir la prenda entera."""
        _, _, _, grande = LayerCompositor.graphic_geometry("badge", 0.9, 1024)
        _, _, _, chico = LayerCompositor.graphic_geometry("badge", 0.05, 1024)
        assert grande < chico * 13, "el tope de escala no está acotando"
        assert LayerCompositor.graphic_geometry("badge", 0.0, 1024)[3] == \
               LayerCompositor.graphic_geometry("badge", None, 1024)[3], \
               "scale 0 y None deben caer al default"

    def test_posiciones_por_rol(self):
        m, bx, by, el = LayerCompositor.graphic_geometry("badge", 0.2, 1024)
        _, mx, my, _ = LayerCompositor.graphic_geometry("motif", 0.2, 1024)
        _, cx, cy, _ = LayerCompositor.graphic_geometry("corner", 0.2, 1024)
        assert (mx, my) == (m, m), "motif va arriba a la izquierda"
        assert (bx, by) == (m, 1024 - m - el), "badge va abajo a la izquierda"
        assert (cx, cy) == (1024 - m - el, 1024 - m - el), "corner va abajo a la derecha"
        # los tres roles tienen que ser distinguibles, si no el rol no importa
        assert len({(bx, by), (mx, my), (cx, cy)}) == 3

    def test_build_scene_reproduce_la_geometria(self):
        """Ésta es la paridad que importa: lo que el grafo dice que está en
        (x, y) tiene que ser lo que el compositor pinta."""
        size = 1024
        for role, scale in [("badge", 0.2), ("motif", 0.15), ("corner", 0.3)]:
            g = comp().build_scene(
                target_size=size,
                complement_plan=None,
                graphic_assets=[{"role": role, "scale": scale, "url": "a.png"}],
            )
            layer = next(l for l in g.to_dict()["layers"] if l["kind"] == "image")
            # Con índice: es lo que llaman los callers reales al componer, y
            # desde que hay quince plazas la posición depende del orden.
            _, ex, ey, el = LayerCompositor.graphic_geometry(
                role, scale, size, index=0, total=1,
            )
            cx, cy = _px_center(layer["transform"], size, size)
            # el grafo expresa el CENTRO de la capa; la geometría, la esquina
            assert abs(cx - (ex + el / 2)) <= 1, f"x del grafo no coincide con el pintado ({role})"
            assert abs(cy - (ey + el / 2)) <= 1, f"y del grafo no coincide con el pintado ({role})"
            # y el tamaño escalado del grafo tiene que ser el del compositor
            nw, nh = layer["natural_size"]
            assert abs(nw * layer["transform"]["scale"] - el) <= 1, f"ancho no coincide ({role})"
            assert abs(nh * layer["transform"]["scale"] - el) <= 1, f"alto no coincide ({role})"

    def test_paridad_con_varios_elementos_a_la_vez(self):
        """El caso que faltaba: con quince elementos, cada índice del grafo tiene
        que seguir apuntando a la misma caja que pinta el índice equivalente.

        Antes los extras se repartían entre tres esquinas fijas, así que un solo
        elemento bastaba para que grafo y PNG coincidieran y el test pasaba sin
        comprobar el caso que de verdad importa: quince cosas en el mismo cuadro.
        """
        size = 1024
        assets = [
            {"role": r, "scale": s, "url": f"{i}.png"}
            for i, (r, s) in enumerate([
                ("applique", 0.17), ("badge", 0.15), ("hardware", 0.13),
                ("motif", 0.14), ("ribbon", 0.17), ("corner", 0.13),
                ("label", 0.12), ("number", 0.16), ("splatter", 0.10),
            ])
        ]
        g = comp().build_scene(target_size=size, complement_plan=None,
                                graphic_assets=assets)
        layers = [l for l in g.to_dict()["layers"] if l["kind"] == "image"]
        assert len(layers) == len(assets)
        for i, (layer, asset) in enumerate(zip(layers, assets)):
            _, ex, ey, el = LayerCompositor.graphic_geometry(
                asset["role"], asset["scale"], size, index=i, total=len(assets),
            )
            cx, cy = _px_center(layer["transform"], size, size)
            assert abs(cx - (ex + el / 2)) <= 1, f"x no coincide en el índice {i}"
            assert abs(cy - (ey + el / 2)) <= 1, f"y no coincide en el índice {i}"

    def test_build_scene_sin_extras_no_inventa_capas(self):
        g = comp().build_scene(target_size=1024, complement_plan=None,
                                graphic_assets=[])
        assert g.to_dict()["layers"] == [] or \
               all(l["kind"] == "text" for l in g.to_dict()["layers"])


class TestSceneTextPlacement:
    def test_texto_queda_dentro_del_lienzo(self):
        g = comp().build_scene(
            target_size=1024,
            complement_plan={"wordmark": {"text": "Flora", "subtext": "noche"},
                             "seal": {"text": "ediciones", "style": "stamp"}},
        )
        d = g.to_dict()
        texts = [l for l in d["layers"] if l["kind"] == "text"]
        assert texts, "con wordmark y sello deberían salir capas de texto"
        for l in texts:
            assert 0.0 <= l["transform"]["x"] <= 1.0
            assert 0.0 <= l["transform"]["y"] <= 1.0
