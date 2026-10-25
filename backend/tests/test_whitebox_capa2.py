"""
Capa 2 de tests de caja blanca: código escrito hace poco y con poca cobertura.

Qué fija este archivo, por módulo:

  1. remove_background_edge_fill — el recorte por relleno desde el borde es el
     que evita las hojas en blanco que hizo inútil el forjado de componentes.
     Se prueban los bordes duros: lienzo liso, 1x1, alfa previo, bytes basura.
  2. ensure_minimum_elements / count_layers — el mínimo de quince elementos es
     una invariante del dominio, no una confianza en el LLM.
  3. Los dibujadores deterministas de ornaments — la promesa central del
     producto: un adorno SIEMPRE tiene tinta y es reproducible byte a byte.
  4. build_scene — el grafo es la fuente de verdad; si el grafo y el PNG
     divergen, "quince elementos" deja de ser auditable.
  5. El round-trip de Design en Redis — si un campo no se serializa, se pierde
     al releer el diseño y nadie lo nota hasta que falta en la UI.

Ejecutar:
    python -m pytest tests/test_whitebox_capa2.py -q
"""

from __future__ import annotations

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pytest
from PIL import Image, ImageDraw

from core.domain.complements import (
    DEFAULT_ELEMENT_INVENTORY,
    MAX_EXTRA_ELEMENTS,
    MIN_COMPOSITION_ELEMENTS,
    ComplementPlan,
    ElementRole,
    ElementSide,
    FrontStrategy,
    GraphicElementSpec,
    SealSpec,
    WordmarkSpec,
    ensure_minimum_elements,
)
from core.use_cases.background_removal import remove_background_edge_fill
from core.use_cases.layer_compositor import LayerCompositor
from core.use_cases.ornaments import (
    MIN_INK_COVERAGE,
    TEXT_ROLES,
    _ROLE_DRAW,
    ink_coverage,
    is_usable,
    render_ornament,
)


# ── utilidades ─────────────────────────────────────────────────────────────

def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _alpha(img_bytes: bytes) -> np.ndarray:
    return np.array(Image.open(io.BytesIO(img_bytes)).convert("RGBA"))[:, :, 3]


def _cobertura(img_bytes: bytes) -> float:
    return float((_alpha(img_bytes) > 20).mean())


def _lienzo_blanco_con_figura(size: int, box: tuple[int, int, int, int],
                              color=(20, 20, 20, 255)) -> Image.Image:
    im = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    ImageDraw.Draw(im).rectangle(box, fill=color)
    return im


# ═══════════════════════════════════════════════════════════════════════════
#  1. RECORTE DE FONDO POR RELLENO DESDE EL BORDE
# ═══════════════════════════════════════════════════════════════════════════

def test_lienzo_totalmente_blanco_no_se_devuelve_vacio():
    """La hoja en blanco era exactamente el síntoma que delató el fallo: el
    build contaba el componente como generado y el PNG no tenía nada."""
    salida = remove_background_edge_fill(_png(Image.new("RGBA", (512, 512), (255, 255, 255, 255))))
    assert _cobertura(salida) > 0.98, "un lienzo blanco no tiene nada que recortar"


def test_el_dibujo_del_centro_sobrevive_al_recorte_de_fondo():
    im = _lienzo_blanco_con_figura(512, (206, 206, 306, 306))
    a = _alpha(remove_background_edge_fill(_png(im)))
    assert a[0, 0] == 0, "el fondo exterior no se volvió transparente"
    assert a[256, 256] == 255, "el relleno central se comió el recorte"
    ideal = (100 * 100) / (512 * 512)
    assert abs(float((a > 20).mean()) - ideal) < 0.02


def test_una_imagen_ya_recortada_no_se_vuelve_a_procesar():
    """Un recorte previo siempre le gana a uno nuevo: reprocesarlo arrasa lo
    que el paso anterior dejó y vuelve a vaciar el PNG."""
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((60, 60, 196, 196), fill=(30, 30, 90, 255))
    entrada = _png(im)
    salida = remove_background_edge_fill(entrada)
    assert np.array_equal(_alpha(salida), _alpha(entrada)), (
        "el alfa de un recorte ya hecho no puede cambiar"
    )


def test_rgb_y_rgba_llegan_al_mismo_recorte():
    """La entrada real de Flux viene en RGB; el recorte tiene que dar el mismo
    resultado que si ya viniera con canal alfa."""
    box = (80, 80, 180, 180)
    rgb = Image.new("RGB", (256, 256), (255, 255, 255))
    ImageDraw.Draw(rgb).rectangle(box, fill=(20, 20, 20))
    rgba = rgb.convert("RGBA")
    a_rgb = _alpha(remove_background_edge_fill(_png(rgb)))
    a_rgba = _alpha(remove_background_edge_fill(_png(rgba)))
    assert np.array_equal(a_rgb, a_rgba)
    assert a_rgb[0, 0] == 0 and a_rgba[128, 128] == 255


@pytest.mark.parametrize("lado", [1, 2, 10])
def test_las_imagenes_diminutas_no_reventan(lado):
    """1x1 es el caso degenerado de `scipy.ndimage.label`: si el recorte no lo
    guarda, un thumbnail rompe el build entero."""
    im = Image.new("RGBA", (lado, lado), (255, 255, 255, 255))
    px = im.load()
    for y in range(lado):
        for x in range(lado):
            if x < lado // 2 and y < lado // 2:
                px[x, y] = (10, 10, 10, 255)
    salida = remove_background_edge_fill(_png(im))
    assert Image.open(io.BytesIO(salida)).size == (lado, lado)
    assert _cobertura(salida) > 0.0, "una imagen diminuta no puede salir vacía"


def test_una_imagen_totalmente_negra_no_se_recorta():
    """No hay nada pálido que sea fondo: no hay nada que quitar."""
    salida = remove_background_edge_fill(_png(Image.new("RGBA", (256, 256), (0, 0, 0, 255))))
    a = _alpha(salida)
    assert int(a.min()) == 255 and _cobertura(salida) > 0.99


def test_la_tolerancia_decide_hasta_que_claro_se_recorta():
    """`tolerance` es un parámetro público de la firma y el cuerpo no lo leía:
    los umbrales estaban fijos en 220/40, así que tolerance=0 y tolerance=255
    daban el mismo PNG. Ahora las dos tolerancias extremas se distinguen."""
    im = Image.new("RGBA", (200, 200), (255, 255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle((40, 40, 140, 140), fill=(20, 20, 20, 255))    # 25% del lienzo
    d.rectangle((150, 150, 185, 185), fill=(240, 240, 240, 255))  # gris claro, no blanco
    entrada = _png(im)

    gris_en_0 = _alpha(remove_background_edge_fill(entrada, tolerance=0))[168, 168]
    gris_en_34 = _alpha(remove_background_edge_fill(entrada, tolerance=34))[168, 168]

    assert gris_en_0 == 255, (
        "con tolerance=0 sólo cae el blanco puro; un gris claro tiene que "
        "sobrevivir, y es justo el caso que el umbral fijo se llevaba por "
        "delante"
    )
    assert gris_en_34 == 0, "con el valor por defecto el gris claro sí es fondo"


def test_tolerance_al_maximo_no_devuelve_una_hoja_vacia():
    """Con tolerance=255 todo el lienzo califica como fondo. Ahí el guard de
    seguridad manda: no recorta nada y devuelve la imagen entera, porque una
    hoja vacía es peor que no recortar. Documentado para que no parezca un
    parámetro roto."""
    im = Image.new("RGBA", (200, 200), (255, 255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle((40, 40, 140, 140), fill=(20, 20, 20, 255))
    salida = remove_background_edge_fill(_png(im), tolerance=255)
    a = _alpha(salida)
    assert int(a.min()) == 255, "no debe recortar cuando todo sería fondo"
    assert _cobertura(salida) > 0.99, "la imagen tiene que volver entera"


@pytest.mark.parametrize("basura", [b"", b"esto no es una imagen", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64])
def test_una_entrada_corrupta_lanza_un_error_claro(basura):
    """Bytes basura tienen que salir como un error de Pillow identificable, no
    como un IndexError a tres stacks más arriba ni como un segfault."""
    with pytest.raises(OSError) as exc:
        remove_background_edge_fill(basura)
    assert "identify" in str(exc.value).lower(), (
        f"el error no dice qué pasó: {exc.value!r}"
    )


# ═══════════════════════════════════════════════════════════════════════════
#  2. MÍNIMO DE ELEMENTOS — ensure_minimum_elements / count_layers
# ═══════════════════════════════════════════════════════════════════════════

def _plan_corto() -> ComplementPlan:
    """Lo que el LLM devolvía de verdad: un adorno y cuatro textos."""
    return ComplementPlan(
        render_description="hero streetwear",
        wordmark=WordmarkSpec(text="STREETWEAR", subtext="Y2K"),
        seal=SealSpec(text="ATELIER"),
        body_copy="BIGGER DREAMS",
        graphic_elements=[GraphicElementSpec(prompt="Insignia circular", role=ElementRole.BADGE)],
    )


def test_un_plan_vacio_se_completa_hasta_el_minimo():
    plan = ComplementPlan(render_description="nada")
    assert plan.count_layers() == 1, "sin nada declarado sólo está el hero"
    added = ensure_minimum_elements(plan, side="back")
    assert added > 0
    assert plan.count_layers("back") >= MIN_COMPOSITION_ELEMENTS
    assert all(el.prompt.strip() for el in plan.graphic_elements), (
        "un adorno sin descripción no se puede regenerar desde el panel"
    )


def test_un_plan_que_ya_cumple_no_recibe_nada():
    plan = _plan_corto()
    ensure_minimum_elements(plan, side="back")
    referencia = plan.to_dict()
    assert ensure_minimum_elements(plan, side="back") == 0
    assert plan.to_dict() == referencia, "rellenó por encima del mínimo"


def test_rellenar_tres_veces_da_el_mismo_plan():
    plan = _plan_corto()
    ensure_minimum_elements(plan, side="back")
    referencia = plan.to_dict()
    for _ in range(2):
        assert ensure_minimum_elements(plan, side="back") == 0
        assert plan.to_dict() == referencia, "la idempotencia se rompió al repetir"


def test_el_side_se_acepta_igual_como_string_que_como_enum():
    """El worker lo pasa como ElementSide y el endpoint como string: los dos
    tienen que producir el mismo plan, byte a byte."""
    a, b = _plan_corto(), _plan_corto()
    ensure_minimum_elements(a, side="back")
    ensure_minimum_elements(b, side=ElementSide.BACK)
    assert a.to_dict() == b.to_dict()


def test_per_side_con_reparto_desigual_lleva_las_dos_caras_al_minimo():
    plan = _plan_corto()
    for i in range(6):
        plan.graphic_elements.append(
            GraphicElementSpec(prompt=f"extra del frente {i}", side=ElementSide.FRONT)
        )
    ensure_minimum_elements(plan, side=ElementSide.BOTH, per_side=True)
    assert plan.count_layers("back") >= MIN_COMPOSITION_ELEMENTS
    assert plan.count_layers("front") >= MIN_COMPOSITION_ELEMENTS
    assert plan.count_layers() >= MIN_COMPOSITION_ELEMENTS


@pytest.mark.parametrize("side_invalido", ["lateral", None, 7, "BOTH"])
def test_un_lado_invalido_cae_a_ambas_caras_sin_reventar(side_invalido):
    """Un valor que no es un ElementSide no puede tumbar el build: degrada a
    BOTH, que es el lado que levanta las dos caras a la vez."""
    plan = _plan_corto()
    added = ensure_minimum_elements(plan, side=side_invalido)
    assert added > 0
    nuevos = plan.graphic_elements[1:]
    assert all(el.side is ElementSide.BOTH for el in nuevos), (
        f"un side inválido tiene que cair a BOTH, no a {side_invalido!r}"
    )
    assert plan.count_layers("back") >= MIN_COMPOSITION_ELEMENTS
    assert plan.count_layers("front") >= MIN_COMPOSITION_ELEMENTS


def test_ensure_minimum_elements_con_plan_none_no_reventa():
    assert ensure_minimum_elements(None, side="back") == 0


def test_el_relleno_se_detiene_en_el_tope_de_extras_aunque_falte_margen():
    """Con 14 extras ya puestos y un mínimo inalcanzable, el tope manda: no se
    puede pasar de MAX_EXTRA_ELEMENTS ni inventar quince capas."""
    plan = ComplementPlan(render_description="lleno")
    for i in range(MAX_EXTRA_ELEMENTS):
        plan.graphic_elements.append(GraphicElementSpec(prompt=f"extra {i}"))
    ensure_minimum_elements(plan, side="back", minimum=30)
    assert len(plan.graphic_elements) == MAX_EXTRA_ELEMENTS
    assert len(plan.graphic_elements) <= MAX_EXTRA_ELEMENTS


def test_el_relleno_normal_no_supera_el_tope_de_extras():
    plan = ComplementPlan(render_description="nada")
    ensure_minimum_elements(plan, side="both", minimum=40)
    assert len(plan.graphic_elements) <= MAX_EXTRA_ELEMENTS


def test_los_roles_y_lados_invalidos_del_plan_degradan_sin_reventar():
    """Cada campo enum se valida por separado: uno malo no puede tumbar el
    from_dict entero y perder el plan completo."""
    plan = ComplementPlan.from_dict({
        "wordmark": {"text": "W", "side": "lateral"},
        "seal": {"text": "A", "side": "inventado"},
        "front_design": {"strategy": "inventado"},
        "graphic_elements": [
            {"prompt": "e", "role": "inventado", "side": "lateral", "scale": "abc"},
            {"prompt": "f", "scale": 9},
        ],
    })
    assert plan.wordmark.side is ElementSide.BACK
    assert plan.seal.side is ElementSide.BOTH
    assert plan.front_design.strategy is FrontStrategy.NONE
    roles = [(e.role, e.side) for e in plan.graphic_elements]
    assert roles == [(ElementRole.BADGE, ElementSide.BACK),
                     (ElementRole.BADGE, ElementSide.BACK)]
    escalas = [e.scale for e in plan.graphic_elements]
    assert escalas == [0.22, 0.60], "una escala no numérica o fuera de rango se normaliza"


def test_los_lados_de_los_elementos_son_enums_y_no_strings():
    """`elements_for_side` y `count_layers` leen `el.side.value`: un string
    guardado a mano en el dataclass las revienta más tarde, lejos de su causa."""
    plan = _plan_corto()
    ensure_minimum_elements(plan, side="back")
    assert all(isinstance(el.side, ElementSide) for el in plan.graphic_elements)
    assert all(isinstance(el.role, ElementRole) for el in plan.graphic_elements)
    plan.elements_for_side("front")   # no debe lanzar


def test_el_inventario_de_relleno_trae_letra_en_los_roles_que_la_necesitan():
    """Un numeral, una cinta o una etiqueta mudos son adornos mudos: el
    usuario pidió letras y textos, no formas."""
    plan = ComplementPlan(render_description="nada")
    ensure_minimum_elements(plan, side="back")
    con_texto = {el.role for el in plan.graphic_elements if el.text.strip()}
    for role in (ElementRole.NUMBER, ElementRole.RIBBON, ElementRole.LABEL):
        assert role in con_texto, f"el relleno dejó un {role.value} sin texto"


def test_el_relleno_respeta_el_orden_de_lectura_del_inventario():
    """El inventario es una taxonomía medida y sus entradas están ordenadas por
    lectura (esquinas y centro primero); el relleno tiene que consumirlas en ese
    orden para que quince adornos no salgan amontonados en el mismo rincón."""
    plan = ComplementPlan(render_description="nada")
    ensure_minimum_elements(plan, side="back")
    assert [el.prompt for el in plan.graphic_elements] == [
        desc for _role, desc, _text, _scale in DEFAULT_ELEMENT_INVENTORY
    ]


def test_count_layers_cuenta_hero_textos_y_extras_de_la_cara():
    plan = ComplementPlan(
        render_description="x",
        wordmark=WordmarkSpec(text="W", subtext="S", side=ElementSide.FRONT),
        seal=SealSpec(text="A", side=ElementSide.BOTH),
        body_copy="B",
        graphic_elements=[
            GraphicElementSpec(prompt="b1", side=ElementSide.BACK),
            GraphicElementSpec(prompt="b2", side=ElementSide.BACK),
            GraphicElementSpec(prompt="f1", side=ElementSide.FRONT),
        ],
    )
    # hero + titular + subtítulo + copy + sello + 3 extras
    assert plan.count_layers() == 8
    # el titular es del frente: al reverso sólo le quedan sello, copy y 2 extras
    assert plan.count_layers("back") == 5
    # el sello es "both" y el titular es del frente: frente = hero + 2 + sello + 1
    assert plan.count_layers("front") == 5


def test_count_layers_sin_hero_no_cuenta_el_arte_central():
    plan = ComplementPlan(
        render_description="x",
        wordmark=WordmarkSpec(text="W", subtext="S"),
        seal=SealSpec(text="A"),
        body_copy="B",
    )
    assert plan.count_layers("back", hero=True) == 5
    assert plan.count_layers("back", hero=False) == 4


def test_elements_for_side_ignora_los_elementos_sin_descripcion():
    plan = ComplementPlan(render_description="x", graphic_elements=[
        GraphicElementSpec(prompt="", side=ElementSide.BACK),
        GraphicElementSpec(prompt="con texto", side=ElementSide.BACK),
    ])
    assert len(plan.elements_for_side("back")) == 1
    assert plan.count_layers("back") == 2, "sin prompt el adorno no se pinta: no cuenta"


# ═══════════════════════════════════════════════════════════════════════════
#  3. ADORNOS DETERMINISTAS — la promesa de "nada sale invisible"
# ═══════════════════════════════════════════════════════════════════════════

TODOS_LOS_ROLES = sorted(_ROLE_DRAW)
ROLES_SIN_TEXTO = ["badge", "motif", "corner", "border", "splatter"]


@pytest.mark.parametrize("role", TODOS_LOS_ROLES)
def test_cada_rol_devuelve_rgba_de_1024(role):
    """El contrato de tamaño y modo es lo que espera el resto del pipeline
    (pegar, recortar, medir tinta)."""
    img = render_ornament(role=role, description="adorno de prueba",
                          ink=(40, 36, 32), design_id="d1|0")
    assert img.mode == "RGBA"
    assert img.size == (1024, 1024)


@pytest.mark.parametrize("role", TODOS_LOS_ROLES)
def test_cada_rol_es_determinista_byte_a_byte(role):
    """Dos corridas del mismo componente tienen que dar el mismo PNG: sin esto
    no se puede comparar una composición con la anterior."""
    a = render_ornament(role=role, description="laurel", ink=(45, 41, 36), design_id="d1|0")
    b = render_ornament(role=role, description="laurel", ink=(45, 41, 36), design_id="d1|0")
    assert _png(a) == _png(b)


@pytest.mark.parametrize("role", TODOS_LOS_ROLES)
def test_ningun_rol_sale_sin_tinta(role):
    """El fallo que motivó los adornos deterministas: 5 de 6 componentes
    salieron en blanco y el build los contaba igual como generados."""
    img = render_ornament(role=role, description="emblema con laurel",
                          ink=(40, 36, 32), design_id="d1|0",
                          text="24" if role in TEXT_ROLES else "")
    assert ink_coverage(img) >= MIN_INK_COVERAGE, f"{role} salió sin tinta"
    assert is_usable(img)


@pytest.mark.parametrize("role", TODOS_LOS_ROLES)
def test_ningun_rol_sale_al_cero_de_cobertura(role):
    """El síntoma medido era 0,0% de tinta; el corte es > 0 para que un
    dibujador que se rompe nunca pueda pasar por 'vacío pero no tanto'."""
    img = render_ornament(role=role, description="cualquier cosa",
                          ink=(12, 12, 12), design_id="d2|0")
    assert ink_coverage(img) > 0.0


@pytest.mark.parametrize("role", TEXT_ROLES)
def test_los_roles_con_texto_dibujan_el_texto(role):
    """Dos textos distintos tienen que dar dos PNG distintos: si el texto se
    ignorara, una cinta con lema sería un rectángulo vacío."""
    a = render_ornament(role=role, description="lema", ink=(20, 20, 20),
                        design_id="d3|0", text="MM")
    b = render_ornament(role=role, description="lema", ink=(20, 20, 20),
                        design_id="d3|0", text="WW")
    assert _png(a) != _png(b), f"{role} ignoró el texto"


@pytest.mark.parametrize("role", ROLES_SIN_TEXTO)
def test_un_rol_sin_texto_no_cambia_cuando_cambia_el_texto(role):
    """El otro lado del contrato: el texto sólo pesa donde el rol lo estampa,
    si no, cambiarlo regeneraría un componente idéntico."""
    a = render_ornament(role=role, description="motivo", ink=(20, 20, 20),
                        design_id="d4|0", text="AAA")
    b = render_ornament(role=role, description="motivo", ink=(20, 20, 20),
                        design_id="d4|0", text="BBB")
    assert _png(a) == _png(b)


def test_el_numeral_ocupa_el_centro_del_lienzo():
    """El numeral es lo único que se dibuja en esa banda: sin letra, la banda
    central del lienzo queda vacía."""
    img = render_ornament(role="number", description="season", ink=(20, 20, 20),
                          design_id="d5|0", text="24")
    a = np.array(img.getchannel("A"))
    banda = a[int(1024 * 0.35):int(1024 * 0.65), :]
    assert float((banda > 24).mean()) > 0.10, "no se dibujó el numeral en el centro"


def test_el_texto_de_la_etiqueta_ocupa_el_interior_del_recuadro():
    """El interior del recuadro de la etiqueta está vacío salvo por la marca:
    si la marca no se estampa, esa caja no tiene nada."""
    img = render_ornament(role="label", description="tejida", ink=(20, 20, 20),
                          design_id="d6|0", text="LTD")
    a = np.array(img.getchannel("A"))
    interior = a[int(1024 * 0.42):int(1024 * 0.58), int(1024 * 0.25):int(1024 * 0.75)]
    assert float((interior > 24).mean()) > 0.05, "no se estampó la marca en la etiqueta"


def test_un_rol_desconocido_cae_al_default_sin_excepcion():
    for role in ("inventado", "", None, "BADGE "):
        img = render_ornament(role=role, description="x", ink=(30, 30, 30), design_id="d7|0")
        assert img.size == (1024, 1024)
        assert is_usable(img), f"{role!r} cayó a un default sin tinta"


def test_el_rol_desconocido_cae_exactamente_al_badge():
    a = render_ornament(role="inventado", description="x", ink=(30, 30, 30), design_id="d8|0")
    b = render_ornament(role="badge", description="x", ink=(30, 30, 30), design_id="d8|0")
    assert _png(a) == _png(b), "el default del rol desconocido no es el badge"


def test_un_dibujador_que_falla_no_deja_el_cuadro_vacio(monkeypatch):
    """La red de seguridad del try/except: si el dibujador del rol revienta,
    tiene que salir un adorno dibujado, nunca el lienzo en blanco."""
    def _boom(*_a, **_k):
        raise RuntimeError("dibujador roto")

    monkeypatch.setitem(_ROLE_DRAW, "ribbon", _boom)
    img = render_ornament(role="ribbon", description="cinta", ink=(20, 20, 20),
                          design_id="d9|0", text="BOLDER MOVES")
    assert img.size == (1024, 1024)
    assert is_usable(img), "el fallback dejó el lienzo vacío"


def test_el_dibujador_real_no_esta_cayendo_al_fallback_en_silencio():
    """Un dibujador que lance se convierte en un badge sin que nadie se entere
    (por eso existe _ell). Este test falla si un rol vuelve a dibujarse como
    otro; el propio badge se salta porque ES el destino del fallback."""
    for role in [r for r in TODOS_LOS_ROLES if r != "badge"]:
        real = render_ornament(role=role, description="motivo floral",
                               ink=(20, 20, 20), design_id="d10|0")
        fallback = render_ornament(role="badge", description="motivo floral",
                                   ink=(20, 20, 20), design_id="d10|0")
        assert _png(real) != _png(fallback), f"{role} está cayendo al badge"


# ═══════════════════════════════════════════════════════════════════════════
#  4. SCENE GRAPH — build_scene
# ═══════════════════════════════════════════════════════════════════════════

def _plan_dict() -> dict:
    return {
        "wordmark": {"text": "STREETWEAR", "subtext": "Y2K", "side": "back"},
        "seal": {"text": "ATELIER", "side": "both"},
        "body_copy": "BIGGER DREAMS",
    }


def _assets(plan: ComplementPlan) -> list[dict]:
    return [
        {"role": el.role.value, "scale": el.scale, "filename": f"g{i}.png",
         "side": el.side.value, "ink": 0.05, "description": el.prompt, "text": el.text}
        for i, el in enumerate(plan.graphic_elements, start=1)
    ]


def _plan_relleno() -> ComplementPlan:
    plan = _plan_corto()
    ensure_minimum_elements(plan, side=ElementSide.BOTH)
    return plan


def test_dos_composiciones_del_mismo_plan_dan_el_mismo_grafo():
    plan = _plan_relleno()
    comp = LayerCompositor()
    kwargs = dict(target_size=1024, complement_plan=plan.to_dict(),
                  graphic_assets=_assets(plan), hero_url="hero.png", side="back")
    assert comp.build_scene(**kwargs).to_dict() == comp.build_scene(**kwargs).to_dict()


def test_las_capas_de_texto_aparecen_en_orden_y_con_z_consecutivo():
    """El orden de pintado del texto sale del bucle de tiers; si dos capas
    comparten z, el que se ve depende del orden del listado."""
    g = LayerCompositor().build_scene(1024, complement_plan=_plan_dict(), hero_url="h.png")
    assert [l.id for l in g.ordered()] == ["hero", "wordmark", "subtext", "seal", "body_copy"]
    assert [l.z for l in g.ordered()] == [0, 1, 2, 3, 4]


def test_el_transform_del_texto_corresponde_a_su_clave():
    """Cada clave del plan tiene su caja nominal; si dos claves distintas
    compartieran transform, el creador no podría mover una sin mover la otra."""
    g = LayerCompositor().build_scene(1024, complement_plan=_plan_dict())
    esperado = {
        "wordmark": (0.5, 0.80),
        "subtext": (0.5, 0.90),
        "seal": (0.24, 0.24),
        "body_copy": (0.5, 0.90),
    }
    for lid, (x, y) in esperado.items():
        capa = g.by_id(lid)
        assert capa is not None, f"falta la capa {lid}"
        assert (capa.transform.x, capa.transform.y) == (x, y), lid


def test_los_extras_del_plan_real_no_se_solapan_entre_si():
    """Quince adornos tienen que caber en el print zone. El allocator reparte
    por plaza usando el índice global más la plaza de honor del rol, así que
    con los roles mezclados del inventario real dos extras caen en la misma
    plaza y se pisan."""
    plan = _plan_relleno()
    capas = [g for g in LayerCompositor().build_scene(
        1024, graphic_assets=_assets(plan)).layers]
    cajas = []
    for capa in capas:
        w, h = capa.natural_size
        x = capa.transform.x * 1024 - w / 2
        y = capa.transform.y * 1024 - h / 2
        cajas.append((capa.id, x, y, w))

    for i in range(len(cajas)):
        for j in range(i + 1, len(cajas)):
            id1, x1, y1, s1 = cajas[i]
            id2, x2, y2, s2 = cajas[j]
            sep_x = x1 + s1 <= x2 or x2 + s2 <= x1
            sep_y = y1 + s1 <= y2 or y2 + s2 <= y1
            assert sep_x or sep_y, f"{id1} y {id2} comparten caja"


def test_la_caja_del_grafo_es_la_misma_que_calcula_el_pintado():
    """`graphic_geometry` es la única fuente de la geometría: si el grafo y el
    pintado dejaran de llamarla, el grafo describiría otra composición."""
    plan = _plan_relleno()
    assets = _assets(plan)
    g = LayerCompositor().build_scene(1024, graphic_assets=assets)
    for i, (capa, ga) in enumerate(zip(g.layers, assets)):
        _m, x, y, s = LayerCompositor.graphic_geometry(
            ga["role"], ga["scale"], 1024, index=i, total=len(assets))
        assert capa.natural_size == (s, s)
        assert capa.transform.x == pytest.approx((x + s / 2) / 1024)
        assert capa.transform.y == pytest.approx((y + s / 2) / 1024)


def test_el_pintado_real_usa_la_caja_que_declara_el_grafo(tmp_path):
    """Comprobación sobre el PNG, no sobre el código: se pinta un bloque opaco
    del tamaño del adorno y se mide dónde quedó la tinta."""
    ruta = tmp_path / "extra.png"
    Image.new("RGBA", (40, 40), (200, 30, 30, 255)).save(ruta)
    ga = [{"role": "motif", "scale": 0.14, "filename": "extra.png", "path": str(ruta)}]

    canvas = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    _applied, pintado = LayerCompositor()._place_graphic_elements(canvas, ga, 1024)

    g = LayerCompositor().build_scene(1024, graphic_assets=ga)
    capa = g.by_id("graphic_1_motif")
    w, h = capa.natural_size
    x_grafo = capa.transform.x * 1024 - w / 2
    y_grafo = capa.transform.y * 1024 - h / 2

    a = np.array(pintado.getchannel("A"))
    ys, xs = np.nonzero(a > 20)
    assert xs.min() == pytest.approx(x_grafo, abs=1)
    assert ys.min() == pytest.approx(y_grafo, abs=1)
    assert xs.max() == pytest.approx(x_grafo + w - 1, abs=1)
    assert ys.max() == pytest.approx(y_grafo + h - 1, abs=1)


def test_element_count_cuadra_con_las_capas_que_se_pintan():
    plan = _plan_relleno()
    g = LayerCompositor().build_scene(
        1024, complement_plan=plan.to_dict(), graphic_assets=_assets(plan), hero_url="hero.png")
    pintadas = len(g.visible())
    assert pintadas == 1 + 4 + len(plan.graphic_elements), "faltan capas por contar"
    assert g.meta["element_count"] == pintadas
    assert g.meta["element_count_side"] == pintadas
    assert g.meta["minimum_elements"] == MIN_COMPOSITION_ELEMENTS


def test_element_count_side_cuadra_con_lo_pintado_en_esa_cara():
    plan = _plan_corto()
    for i in range(3):
        plan.graphic_elements.append(
            GraphicElementSpec(prompt=f"solo frente {i}", side=ElementSide.FRONT))
    assets = _assets(plan)
    g = LayerCompositor().build_scene(
        1024, complement_plan=plan.to_dict(), graphic_assets=assets, hero_url="hero.png")

    esperadas = [l for l in g.layers if l.side in ("back", "both")]
    esperadas_front = [l for l in g.layers if l.side in ("front", "both")]
    assert g.meta["element_count_side"] == len(esperadas)
    assert g.meta["element_count_side"] == len(g.visible("back"))
    assert len(g.visible("front")) == len(esperadas_front)
    assert g.meta["element_count"] > g.meta["element_count_side"], (
        "con adornos de las dos caras el total tiene que ser mayor que el de una"
    )


def test_el_grafo_no_declara_capas_para_lo_que_el_plan_no_pinta():
    """Un plan sin wordmark no puede declarar un titular: el conteo del dominio
    y el del grafo tienen que cerrar con lo mismo."""
    plan = ComplementPlan(render_description="x")
    ensure_minimum_elements(plan, side="back")
    g = LayerCompositor().build_scene(
        1024, complement_plan=plan.to_dict(), graphic_assets=_assets(plan))
    assert [l.id for l in g.layers if l.id in ("wordmark", "subtext", "seal", "body_copy")] == []
    assert g.meta["element_count"] == plan.count_layers("back", hero=False)


# ═══════════════════════════════════════════════════════════════════════════
#  5. ROUND-TRIP DE DESIGN EN REDIS
# ═══════════════════════════════════════════════════════════════════════════

def _design(**kw):
    from core.domain.entities import Design, DesignStyle, GarmentType

    base = dict(id="d1", book_id="b1", idea_index=3,
                garment=GarmentType.HOODIE, style=DesignStyle.BRUTALIST)
    base.update(kw)
    return Design(**base)


def test_el_round_trip_conserva_la_tendencia_y_los_campos_tech_pack():
    """Estos campos se escriben al final del build y se releen del repo para
    pintar la vista de producción: si no sobreviven al viaje, el Tech Pack
    aparece vacío aunque el build lo haya generado."""
    from infrastructure.redis import _design_to_dict, _dict_to_design

    d = _design(trend_key="y2k_revival", narrative={"pitch": "algo"},
                print_svg_url="prints/print.svg", print_svg_layers={"capa": ["M 0 0"]},
                print_svg_paths=7, print_svg_mm_w=350.0, print_svg_mm_h=410.5,
                color_profile_svg_url="prints/color.svg",
                color_profile_data={"inks": ["#101010"]},
                composed_url="composed.png", print_asset_url="print.png",
                compositor_meta={"scene": {"canvas": 1024}})
    vuelta = _dict_to_design(_design_to_dict(d))

    assert vuelta.trend_key == "y2k_revival"
    for campo in ("narrative", "print_svg_url", "print_svg_layers", "print_svg_paths",
                  "print_svg_mm_w", "print_svg_mm_h", "color_profile_svg_url",
                  "color_profile_data", "composed_url", "print_asset_url",
                  "compositor_meta"):
        assert getattr(vuelta, campo) == getattr(d, campo), f"se perdió {campo}"


def test_el_round_trip_no_pierde_los_campos_f3_de_la_composicion():
    """Mismo fallo que el de los campos Tech Pack: `front_art_url` y
    `complement_plan` existen en la entidad y en Postgres, pero no están ni en
    `_design_to_dict` ni en `_dict_to_design`, así que se pierden al releer el
    diseño desde Redis."""
    from infrastructure.redis import _design_to_dict, _dict_to_design

    d = _design(front_art_url="outputs/front.png",
                complement_plan={"wordmark": {"text": "STREETWEAR"}})
    vuelta = _dict_to_design(_design_to_dict(d))

    assert vuelta.front_art_url == "outputs/front.png", "se perdió front_art_url"
    assert vuelta.complement_plan == d.complement_plan, "se perdió complement_plan"


def test_un_dict_viejo_sin_las_claves_nuevas_no_reventa():
    """Redis guarda diseños de despliegues anteriores: un dict sin trend_key ni
    Tech Pack tiene que seguir leyéndose, con esos campos en None."""
    from infrastructure.redis import _dict_to_design

    viejo = {"id": "x", "book_id": "b", "garment": "tshirt",
             "style": "lineart", "status": "queued"}
    design = _dict_to_design(viejo)

    assert design.id == "x" and design.book_id == "b"
    assert design.trend_key is None
    for campo in ("narrative", "print_svg_url", "print_svg_layers", "print_svg_paths",
                  "print_svg_mm_w", "print_svg_mm_h", "color_profile_svg_url",
                  "color_profile_data", "composed_url", "print_asset_url",
                  "compositor_meta", "idea", "image_url", "error"):
        assert getattr(design, campo) is None, campo
    assert design.progress == 0 and design.idea_index == 0


def test_un_dict_viejo_con_la_idea_serializada_tambien_se_relee():
    from infrastructure.redis import _design_to_dict, _dict_to_design

    d = _design()
    d.idea = None
    vuelta = _dict_to_design(_design_to_dict(d))
    assert vuelta.idea is None and vuelta.learned_style_id is None

    from core.domain.entities import DesignIdea

    d.idea = DesignIdea(nombre="n", tipo="t", descripcion="d",
                        elemento_central="e", paleta=["#000000"],
                        prompt_en="p", negative_prompt="n")
    vuelta = _dict_to_design(_design_to_dict(d))
    assert vuelta.idea is not None
    assert vuelta.idea.prompt_en == "p"
    assert vuelta.idea.paleta == ["#000000"]


def test_el_round_trip_conserva_el_cutout_de_la_herramienta_quitar_fondo():
    """La herramienta "Quitar fondo" guarda cutout_url; si no viaja por Redis,
    el asset "Silueta" desaparece al releer el diseño."""
    from infrastructure.redis import _design_to_dict, _dict_to_design

    d = _design(cutout_url="d1/cutout_image_d1.png")
    vuelta = _dict_to_design(_design_to_dict(d))
    assert vuelta.cutout_url == "d1/cutout_image_d1.png"


def test_quitar_fondo_auto_recorta_fondos_claros_y_oscuros():
    """El asset de impresión del pipeline sólo saca fondos claros. La
    herramienta tiene que sacar también un fondo oscuro y recortar el marco."""
    import io
    import numpy as np
    from PIL import Image, ImageDraw
    from core.use_cases.background_removal import remove_background_auto

    def _png(bg, fg):
        im = Image.new("RGB", (200, 160), bg)
        ImageDraw.Draw(im).ellipse((60, 40, 140, 120), fill=fg)
        b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()

    for bg, fg in [((255, 255, 255), (200, 30, 30)), ((0, 0, 0), (230, 200, 40))]:
        out = np.array(Image.open(io.BytesIO(remove_background_auto(_png(bg, fg)))).convert("RGBA"))
        # El fondo (borde) tiene que quedar transparente…
        assert out[0, 0, 3] == 0, f"el borde no se volvió transparente con bg={bg}"
        # …y el sujeto opaco, y el marco recortado (< 200 de ancho original).
        assert out.shape[1] < 200 and out.shape[0] < 160, "no se recortó el marco"
        assert (out[:, :, 3] > 245).any(), "se perdió el sujeto"

