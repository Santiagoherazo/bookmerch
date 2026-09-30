"""
Tests del SceneGraph (F0) — el modelo que sostiene toda la edición en vivo.

El grafo es la fuente de verdad del diseño: lo muta el agente y lo muta la
persona. Si el dominio acepta basura, el error aparece en pantalla como
"la camiseta se movió sola", y es mucho más difícil de rastrear que acá.

Ejecutar:
    python -m pytest tests/test_scene_domain.py -v
"""

from __future__ import annotations
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from core.domain.scene import (
    Delta, DeltaOp, Layer, LayerKind, SceneGraph, Transform,
)


# ── Helpers ────────────────────────────────────────────────────────────────

def hero(id: str = "hero", **kw) -> dict:
    d = {"id": id, "kind": "image", "asset_url": f"{id}.png",
         "natural_size": [400, 400], "transform": {"x": 0.5, "y": 0.5, "scale": 1.0}}
    d.update(kw)
    return d

def wordmark(id: str = "wordmark", text: str = "FLORA", **kw) -> dict:
    d = {"id": id, "kind": "text", "text": text, "font_size": 0.09,
         "transform": {"x": 0.5, "y": 0.8, "scale": 1.0}}
    d.update(kw)
    return d

def graph(*layers) -> SceneGraph:
    return SceneGraph.from_dict({"canvas": 1024, "layers": list(layers)})


# ── Construcción y serialización ───────────────────────────────────────────

class TestRoundTrip:
    def test_roundtrip_preserva_todo(self):
        g = graph(hero(), wordmark(), hero("badge", side="front"))
        d = g.to_dict()
        g2 = SceneGraph.from_dict(d)
        assert g2.to_dict() == d

    def test_orden_de_pintado_por_z(self):
        g = graph(hero("a", z=2), hero("b", z=0), hero("c", z=1))
        assert [l.id for l in g.ordered()] == ["b", "c", "a"]

    def test_side_filtrado_incluye_both(self):
        g = graph(hero("a", side="back"), hero("b", side="front"), hero("c", side="both"))
        assert [l.id for l in g.visible("back")] == ["a", "c"]
        assert [l.id for l in g.visible("front")] == ["b", "c"]

    def test_capa_invisible_no_entra_en_bbox(self):
        g = graph(hero("a"), hero("b", visible=False, transform={"x": 0.01, "y": 0.01}))
        x0, y0, x1, y1 = g.bbox()
        assert x0 > 0.2, "una capa invisible no debería ampliar la caja envolvente"

    def test_graph_vacio_no_revienta(self):
        g = SceneGraph.from_dict({})
        assert g.to_dict() == {"canvas": 1024, "layers": []}
        assert g.bbox() == (0.0, 0.0, 1.0, 1.0)
        assert g.overlaps("nope", "nada") is False


# ── Geometría ──────────────────────────────────────────────────────────────

class TestGeometry:
    def test_imagen_escala_linealmente(self):
        l = Layer.from_dict(hero(transform={"x": .5, "y": .5, "scale": 2.0}))
        assert l.size_at(1000) == (800, 800)

    def test_texto_escala_LINEALmente_no_al_cuadrado(self):
        """size_at es la base de bbox() y overlaps(); si el texto escala al
        cuadrado, el agente razona sobre cajas infladas y cree que hay
        solapamientos donde no los hay."""
        l = Layer.from_dict(wordmark(text="AB"))
        base = l.size_at(1000)[1]
        l2 = Layer.from_dict(wordmark(text="AB", transform={"x": .5, "y": .5, "scale": 2.0}))
        assert l2.size_at(1000)[1] == pytest.approx(base * 2, rel=0.05), \
            f"texto escala al cuadrado: base={base} escala2={l2.size_at(1000)[1]}"

    def test_texto_vacio_no_da_ancho_cero(self):
        l = Layer.from_dict(wordmark(text="   "))
        w, h = l.size_at(1000)
        assert w >= 1 and h >= 1

    def test_transform_se_clampa(self):
        t = Transform(x=99, y=-99, scale=0, rotation=400, opacity=5).clamped()
        assert t.x <= 1.5 and t.y >= -0.5
        assert t.scale >= 0.02
        assert 0.0 <= t.opacity <= 1.0
        assert 0.0 <= t.rotation < 360.0

    def test_overlaps_detecta_solape_real(self):
        g = graph(hero("a"), hero("b", transform={"x": 0.5, "y": 0.5, "scale": 1.0}))
        assert g.overlaps("a", "b") is True

    def test_overlaps_no_ve_solape_cuando_no_lo_hay(self):
        g = graph(
            hero("a", transform={"x": 0.1, "y": 0.1, "scale": 0.2}),
            hero("b", transform={"x": 0.9, "y": 0.9, "scale": 0.2}),
        )
        assert g.overlaps("a", "b") is False


# ── Deltas: el camino que usan la IA y el usuario ──────────────────────────

class TestDeltas:
    def test_update_texto(self):
        g = graph(wordmark())
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "wordmark", "set": {"text": "Flora"}}}))
        assert g.by_id("wordmark").text == "Flora"

    def test_update_transform_hace_merge(self):
        """Mover no debe pisar escala/rotación: el canvas manda sólo x,y."""
        g = graph(hero(transform={"x": .5, "y": .5, "scale": 1.7, "rotation": 12}))
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "hero", "set": {"transform": {"x": 0.3}}}}))
        t = g.by_id("hero").transform
        assert (t.x, t.y, t.scale, t.rotation) == (0.3, 0.5, 1.7, 12.0)

    def test_update_color(self):
        g = graph(wordmark())
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "wordmark", "set": {"fill": [255, 0, 0, 255]}}}))
        assert tuple(g.by_id("wordmark").fill) == (255, 0, 0, 255)

    def test_update_de_capa_inexistente_no_crea_nada(self):
        g = graph(hero())
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "fantasma", "set": {"x": 9}}}))
        assert [l.id for l in g.layers] == ["hero"]

    def test_remove(self):
        g = graph(hero(), wordmark())
        g.apply(Delta.from_dict({"op": "remove_layer", "payload": {"id": "hero"}}))
        assert [l.id for l in g.layers] == ["wordmark"]

    def test_reorder(self):
        g = graph(hero("a"), hero("b"), hero("c"))
        g.apply(Delta.from_dict({"op": "reorder", "payload": {"order": ["c", "a", "b"]}}))
        assert [l.id for l in g.ordered()] == ["c", "a", "b"]

    def test_add_layer(self):
        g = graph(hero())
        g.apply(Delta.from_dict({"op": "add_layer",
                                 "payload": {"layer": hero("sello", z=9)}}))
        assert "sello" in [l.id for l in g.layers]
        assert [l.id for l in g.ordered()][-1] == "sello", "z=9 debe quedar arriba"

    def test_z_queda_renumerado_sin_colisiones(self):
        g = graph(hero("a"), hero("b"), hero("c"))
        g.apply(Delta.from_dict({"op": "reorder", "payload": {"order": ["c", "b", "a"]}}))
        # Se mira el orden de pintado, no el orden de la lista original: tras
        # el reorder el grafo queda ordenado por z y z vuelve a ser 0..n-1.
        assert [l.id for l in g.ordered()] == ["c", "b", "a"]
        assert [l.z for l in g.ordered()] == [0, 1, 2]

    def test_note_no_toca_el_grafo(self):
        g = graph(hero())
        g.apply(Delta.from_dict({"op": "note", "payload": {}, "reason": "pensando"}))
        assert len(g.layers) == 1

    def test_apply_all_es_ordenado(self):
        g = graph(hero("a"), hero("b"))
        g.apply_all([Delta.from_dict(d) for d in [
            {"op": "update_layer", "payload": {"id": "a", "set": {"transform": {"x": 0.2}}}},
            {"op": "reorder", "payload": {"order": ["b", "a"]}},
        ]])
        assert [l.id for l in g.ordered()] == ["b", "a"]


# ── Robustez: lo que puede mandar un LLM o un cliente roto ────────────────

class TestRobustez:
    def test_delta_con_op_desconocida(self):
        with pytest.raises(ValueError):
            Delta.from_dict({"op": "borrar_todo", "payload": {}})

    def test_delta_sin_op(self):
        with pytest.raises(KeyError):
            Delta.from_dict({"payload": {}})

    def test_transform_con_clave_inventada_no_revienta(self):
        """El sanitizer del agente lo impide, pero un cliente cualquiera no lo
        pasa por el saneador: el dominio no puede romperse con un delta raro."""
        g = graph(hero())
        g.apply(Delta.from_dict({
            "op": "update_layer",
            "payload": {"id": "hero", "set": {"transform": {"ancho": 300, "x": 0.4}}},
        }))
        assert g.by_id("hero").transform.x == 0.4

    def test_set_con_clave_inexistente_se_ignora(self):
        g = graph(hero())
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "hero", "set": {"inventado": 1}}}))
        assert not hasattr(g.by_id("hero"), "inventado")

    def test_add_layer_sin_layer_no_revienta(self):
        g = graph(hero())
        g.apply(Delta.from_dict({"op": "add_layer", "payload": {}}))
        assert len(g.layers) == 1

    def test_remove_layer_sin_id_no_revienta(self):
        g = graph(hero())
        g.apply(Delta.from_dict({"op": "remove_layer", "payload": {}}))
        assert len(g.layers) == 1

    def test_z_como_texto_no_revienta_el_orden(self):
        """Con una sola capa `sorted()` nunca compara y el bug pasa inadvertido.
        Con tres, un z textual tumba el lote entero de mutaciones."""
        g = graph(hero("a"), hero("b"), hero("c"))
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "b", "set": {"z": "alto"}}}))
        assert [l.id for l in g.ordered()] == ["a", "b", "c"]
        assert all(isinstance(l.z, int) for l in g.layers)

    def test_kind_invalido_se_ignora(self):
        """Un kind mentiroso haría que el compositor trate una imagen como texto
        sin decir nada."""
        g = graph(hero())
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "hero", "set": {"kind": "banana"}}}))
        assert g.by_id("hero").kind is LayerKind.IMAGE

    def test_fill_con_largo_incorrecto_se_ignora(self):
        g = graph(wordmark())
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "wordmark", "set": {"fill": [1, 2]}}}))
        assert len(tuple(g.by_id("wordmark").fill)) == 4

    def test_no_se_puede_cambiar_el_id_por_delta(self):
        """Cambiar el id rompería las referencias del agente y del historial."""
        g = graph(hero("a"))
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "a", "set": {"id": "otro"}}}))
        assert g.by_id("a") is not None and g.by_id("otro") is None

    def test_natural_size_invalido_se_ignora(self):
        g = graph(hero())
        g.apply(Delta.from_dict({"op": "update_layer",
                                 "payload": {"id": "hero", "set": {"natural_size": [1]}}}))
        assert tuple(g.by_id("hero").natural_size) == (400, 400)

    def test_delta_con_payload_no_dict_no_revienta(self):
        g = graph(hero())
        d = Delta.from_dict({"op": "update_layer"})
        d.payload = ["no", "es", "dict"]
        g.apply(d)
        assert len(g.layers) == 1

    def test_capa_con_clave_desconocida_al_parsear(self):
        """Un scene guardado por una versión futura con un campo extra no
        debe dejar de poder leerse hoy."""
        g = SceneGraph.from_dict({"canvas": 1024, "layers": [
            {"id": "x", "kind": "image", "campo_del_futuro": 42}]})
        assert g.by_id("x") is not None
