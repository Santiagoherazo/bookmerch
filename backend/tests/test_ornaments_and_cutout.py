"""
Tests de los adornos deterministas y del recorte de fondo por regiones.

Contexto, medido sobre el diseño efb37074 (build real del 2026-10-02):

  - 5 de 6 componentes devueltos por Flux eran lienzos en blanco, 93–100% de
    píxeles claros y ~0% de tinta. El recorte de fondo los terminaba dejando en
    0,0% de cobertura.
  - El recorte por umbral global (`lum > 240 y sat < 25`) no distingue el fondo
    del blanco encerrado en el dibujo: al hero de 22,6% de tinta lo dejó en
    36% en vez de 51,1%.

Lo que fijan estos tests:

  1. Un adorno SIEMPRE tiene tinta y es reproducible byte a byte con la misma
     semilla. Es la diferencia entre "a veces sale en blanco" y "no puede".
  2. El color de la tinta se deriva de la paleta aunque la paleta sea basura
     (["#FFFFFF", "#0000"], que fue lo que devolvió el LLM en el diseño real).
  3. El recorte por regiones conserva el blanco que está encerrado dentro del
     dibujo y sólo borra el que tiene una ruta hasta el borde.

Ejecutar:
    python -m pytest tests/test_ornaments_and_cutout.py -v
"""

from __future__ import annotations
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pytest
from PIL import Image, ImageDraw

from core.use_cases.ornaments import (
    derive_ink_color,
    ink_coverage,
    is_usable,
    render_ornament,
    seed_for,
)
from core.use_cases.background_removal import remove_background_edge_fill


def _rgba(img_bytes: bytes) -> np.ndarray:
    return np.array(Image.open(io.BytesIO(img_bytes)).convert("RGBA"))


def _alpha(img_bytes: bytes) -> np.ndarray:
    return _rgba(img_bytes)[:, :, 3]


# ── adornos ────────────────────────────────────────────────────────────────

ROLES = ["badge", "motif", "corner", "border"]


@pytest.mark.parametrize("role", ROLES)
def test_ornamento_siempre_tiene_tinta(role):
    """El fallo que motivó todo: el componente salía en blanco y el build lo
    contaba igual como generado."""
    img = render_ornament(
        role=role, description="emblema circular con espinas de laurel",
        ink=(45, 41, 36), design_id="efb37074|1",
    )
    assert ink_coverage(img) >= 0.012, f"{role} salió sin tinta"
    assert is_usable(img)


@pytest.mark.parametrize("role", ROLES)
def test_ornamento_es_determinista(role):
    """Dos builds del mismo diseño tienen que dar el mismo componente; si no,
    la composición no se puede comparar entre corridas."""
    a = render_ornament(role=role, description="laurel", ink=(45, 41, 36),
                        design_id="efb37074|2")
    b = render_ornament(role=role, description="laurel", ink=(45, 41, 36),
                        design_id="efb37074|2")
    ba, bb = io.BytesIO(), io.BytesIO()
    a.save(ba, format="PNG")
    b.save(bb, format="PNG")
    assert ba.getvalue() == bb.getvalue()


TEXTOS = (
    "hoja bordada en hilo verde",
    "circulo desgastado con la palabra REFIJAR",
    "triangulo geometrico cromado",
    "mariposa con alas de crystals",
)


@pytest.mark.parametrize("role", ROLES)
def test_cada_descripcion_cambia_el_adorno(role):
    """Bug real: 6 de los 14 componentes de un build eran el mismo archivo
    byte a byte, y los cuatro textos de prueba daban un solo dibujo en
    applique. Los dibujadores de badge|motif|border|corner no consumen el azar
    y solo reaccionan a pick_flavor, que es una palabra clave entre diez, asi
    que "Redibujar este" con otro texto no cambiaba nada de lo que se veia."""
    vistos = set()
    for texto in TEXTOS:
        img = render_ornament(role=role, description=texto, ink=(45, 41, 36),
                              design_id="efb37074|3")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        vistos.add(buf.getvalue())
        assert ink_coverage(img) >= 0.012, f"{role} se quedo sin tinta"
    assert len(vistos) == len(TEXTOS), f"{role}: dos textos dieron el mismo dibujo"


@pytest.mark.parametrize("role", ROLES)
def test_la_variante_no_rompe_el_determinismo(role):
    """La inclinacion viene de la semilla estable, no de un azar de corrida:
    la misma descripcion tiene que seguir dando el mismo PNG."""
    a = render_ornament(role=role, description=TEXTOS[1], ink=(45, 41, 36),
                        design_id="efb37074|4")
    b = render_ornament(role=role, description=TEXTOS[1], ink=(45, 41, 36),
                        design_id="efb37074|4")
    ba, bb = io.BytesIO(), io.BytesIO()
    a.save(ba, format="PNG")
    b.save(bb, format="PNG")
    assert ba.getvalue() == bb.getvalue()


def test_semilla_depende_del_id_del_rol_y_de_la_descripcion():
    assert seed_for("diseño-a", "badge", "x") != seed_for("diseño-b", "badge", "x")
    assert seed_for("diseño-a", "badge", "x") != seed_for("diseño-a", "motif", "x")
    assert seed_for("diseño-a", "badge", "x") != seed_for("diseño-a", "badge", "y")
    assert seed_for("diseño-a", "badge", "x") == seed_for("diseño-a", "badge", "x")


def test_descripcion_distinta_cambia_el_resultado():
    """Es lo que permite "más floral, menos geométrico" sin rehacer el build."""
    floral = render_ornament(role="motif", description="ramas y hojas orgánicas",
                             ink=(20, 20, 20), design_id="x|0")
    geom = render_ornament(role="motif", description="rombo geométrico angular",
                           ink=(20, 20, 20), design_id="x|0")
    assert floral.tobytes() != geom.tobytes()


def test_tolerancia_a_descripcion_vacia():
    """Un plan sin descripción no debe tumbar el build."""
    img = render_ornament(role="motif", description="", ink=(30, 30, 30),
                          design_id="x|0")
    assert is_usable(img)


# ── color ──────────────────────────────────────────────────────────────────

def test_paleta_basura_no_produce_tinta_blanca():
    """La paleta real del diseño de prueba era ["#FFFFFF", "#0000"]."""
    ink = derive_ink_color(["#FFFFFF", "#0000"], (230, 228, 224))
    assert ink != (255, 255, 255)
    assert sum(ink) < 720, f"la tinta salió demasiado clara: {ink}"
    assert sum(ink) > 0, "la tinta salió negra pura y desaparecería en el fondo"


def test_herencia_del_hero_cuando_la_paleta_no_sirve():
    from_hero = derive_ink_color(["#FFFFFF", "#0000"], (198, 92, 44))
    assert from_hero != (255, 255, 255)


def test_paleta_util_se_respeta():
    assert derive_ink_color(["#2B4C7E", "#E8DCC0"], None) != (255, 255, 255)


# ── recorte por regiones ───────────────────────────────────────────────────

def _png(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, format="PNG")
    return b.getvalue()


def test_recorta_el_fondo_y_conserva_el_dibujo():
    im = Image.new("RGBA", (1024, 1024), (255, 255, 255, 255))
    ImageDraw.Draw(im).ellipse((300, 300, 724, 724), fill=(20, 20, 20, 255))
    al = _alpha(remove_background_edge_fill(_png(im)))
    assert al[0, 0] == 0, "el fondo exterior no se volvió transparente"
    cov = (al > 20).mean()
    esperado = np.pi * (212 ** 2) / (1024 ** 2)
    assert abs(cov - esperado) < 0.03, f"tinte {cov:.3f} vs círculo ideal {esperado:.3f}"


def test_blanco_encerrado_sobrevive():
    """La diferencia con el umbral global: esto es lo que el umbral borraba."""
    im = Image.new("RGBA", (1024, 1024), (255, 255, 255, 255))
    d = ImageDraw.Draw(im)
    d.ellipse((200, 200, 824, 824), fill=(20, 20, 20, 255))
    d.ellipse((380, 380, 644, 644), fill=(255, 255, 255, 255))
    al = _alpha(remove_background_edge_fill(_png(im)))
    assert al[0, 0] == 0
    assert al[512, 512] > 20, "se comió el blanco encerrado en el dibujo"
    assert al[300, 512] > 20, "se comió el anillo"


def test_blanco_conectado_al_borde_si_se_recorta():
    im = Image.new("RGBA", (1024, 1024), (255, 255, 255, 255))
    d = ImageDraw.Draw(im)
    d.ellipse((200, 200, 824, 824), fill=(20, 20, 20, 255))
    d.rectangle((512, 512, 1023, 620), fill=(255, 255, 255, 255))
    al = _alpha(remove_background_edge_fill(_png(im)))
    assert al[0, 0] == 0
    assert al[512, 900] == 0, "el túnel abierto al borde debía recortarse"
    assert al[512, 300] > 20, "el lado opuesto del anillo debía intacto"


def test_lienzo_blanco_no_se_vacia():
    """Devolver una hoja vacía era exactamente el síntoma que delató el fallo."""
    im = Image.new("RGBA", (1024, 1024), (255, 255, 255, 255))
    al = _alpha(remove_background_edge_fill(_png(im)))
    assert (al > 20).mean() > 0.98


def test_imagen_a_sangre_no_se_toca():
    im = Image.new("RGBA", (1024, 1024), (30, 60, 120, 255))
    d = ImageDraw.Draw(im)
    d.ellipse((100, 100, 900, 900), fill=(220, 40, 40, 255))
    al = _alpha(remove_background_edge_fill(_png(im)))
    assert al[0, 0] > 20, "no había fondo que quitar y se recortó igual"
    assert (al > 20).mean() > 0.99


def test_ya_transparente_no_se_toca():
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((60, 60, 196, 196), fill=(20, 20, 20, 255))
    al = _alpha(remove_background_edge_fill(_png(im)))
    assert al[0, 0] == 0
    assert (al > 20).mean() < 0.75, "un recorte ya hecho se volvió a recortar"


# ═══════════════════════════════════════════════════════════════════════════
#  COMPOSICIÓN DE 15 ELEMENTOS
#
#  Medido sobre el diseño real: la composición salía con UN elemento gráfico
#  (un sello) porque el plan se recortaba a los 3 primeros y sólo había tres
#  esquinas donde colocar nada. El recorte estaba en el contrato, no en el
#  modelo. Estos tests fijan el mínimo como invariante.
# ═══════════════════════════════════════════════════════════════════════════

from core.domain.complements import (  # noqa: E402
    ComplementPlan, ElementRole, ElementSide, GraphicElementSpec,
    WordmarkSpec, SealSpec,
    DEFAULT_ELEMENT_INVENTORY, MIN_COMPOSITION_ELEMENTS, MAX_EXTRA_ELEMENTS,
    ensure_minimum_elements,
)
from core.use_cases.layer_compositor import LayerCompositor  # noqa: E402


def _plan_minimo_llm() -> ComplementPlan:
    """Lo que el LLM devolvía de verdad: un elemento y cuatro textos."""
    return ComplementPlan(
        render_description="hero streetwear",
        dominant_palette=["#FFFFFF", "#0000"],
        wordmark=WordmarkSpec(text="STREETWEAR", subtext="Y2K"),
        seal=SealSpec(text="ATELIER"),
        body_copy="BIGGER DREAMS",
        graphic_elements=[
            GraphicElementSpec(prompt="Insignia circular", role=ElementRole.BADGE),
        ],
    )


def test_plan_llm_corto_no_llega_al_minimo():
    """El caso real: con un elemento el plan queda muy por debajo."""
    assert _plan_minimo_llm().count_layers("back") < MIN_COMPOSITION_ELEMENTS


def test_ensure_minimum_elements_llega_al_minimo():
    plan = _plan_minimo_llm()
    added = ensure_minimum_elements(plan, side="back")
    assert added > 0, "el plan tenía un solo elemento y no se completó"
    assert plan.count_layers("back") >= MIN_COMPOSITION_ELEMENTS


def test_ensure_minimum_elements_es_idempotente():
    plan = _plan_minimo_llm()
    ensure_minimum_elements(plan, side="back")
    n = len(plan.graphic_elements)
    ensure_minimum_elements(plan, side="back")
    assert len(plan.graphic_elements) == n, "la segunda llamada duplicó elementos"
    assert plan.count_layers("back") >= MIN_COMPOSITION_ELEMENTS


def test_ensure_minimum_elements_no_toca_el_lado_contrario():
    plan = _plan_minimo_llm()
    plan.graphic_elements.append(
        GraphicElementSpec(prompt="Solo frente", side=ElementSide.FRONT)
    )
    ensure_minimum_elements(plan, side="back")
    front = [el for el in plan.graphic_elements if el.side is ElementSide.FRONT]
    assert len(front) == 1, "se metieron elementos de reverso en el frente"


def test_elementos_completados_traen_texto_o_descripcion():
    """Un adorno sin descripción no se puede regenerar desde el panel."""
    plan = _plan_minimo_llm()
    ensure_minimum_elements(plan, side="back")
    for el in plan.graphic_elements:
        assert el.prompt.strip(), f"elemento {el.role.value} sin descripción"


def test_el_inventario_alcanza_el_minimo_solo():
    """El inventario por sí solo tiene que bastar para llegar a 15."""
    assert len(DEFAULT_ELEMENT_INVENTORY) >= MIN_COMPOSITION_ELEMENTS - 4


def test_plan_no_acepta_mas_extras_que_el_techo():
    from core.domain.complements import ComplementPlan as CP
    d = CP.from_dict({"graphic_elements": [
        {"prompt": f"e{i}", "role": "badge"} for i in range(40)
    ]})
    assert len(d.graphic_elements) == MAX_EXTRA_ELEMENTS


def test_rol_con_texto_lo_persiste():
    d = ComplementPlan.from_dict({
        "graphic_elements": [{"prompt": "cinta", "role": "ribbon", "text": "BOLDER MOVES"}],
    })
    assert d.graphic_elements[0].text == "BOLDER MOVES"
    assert d.graphic_elements[0].role is ElementRole.RIBBON


# ── slots: quince elementos tienen que caber sin pisarse ──────────────────

def _cajas(n: int, size: int = 1024):
    comp = LayerCompositor()
    return [
        comp.graphic_geometry("motif", 0.14, size, index=i, total=n)[1:]
        for i in range(n)
    ]


def test_quince_slots_no_se_superponen():
    cajas = _cajas(15)
    for i, (x1, y1, s1) in enumerate(cajas):
        for j, (x2, y2, s2) in enumerate(cajas):
            if i == j:
                continue
            sep_x = x1 + s1 <= x2 or x2 + s2 <= x1
            sep_y = y1 + s1 <= y2 or y2 + s2 <= y1
            assert sep_x or sep_y, f"los slots {i} y {j} se pisan"


def test_los_slots_quedan_dentro_del_lienzo():
    size = 1024
    for x, y, s in _cajas(15, size):
        assert x >= 0 and y >= 0
        assert x + s <= size and y + s <= size


def test_sin_indice_el_rollover_antiguo_no_cambia():
    """Los callers que compone un elemento suelto siguen igual que antes."""
    comp = LayerCompositor()
    _, x, y, s = comp.graphic_geometry("badge", 0.22, 1024)
    m = int(1024 * 0.06)
    assert (x, y) == (m, 1024 - m - s)


def test_cada_extra_ocupa_una_plaza_distinta():
    """La plaza sale del índice GLOBAL, no de la plaza de honor del rol más el
    índice: esa suma parecía evitar que un motivo y una insignia se pisaran y no
    lo hacía. Con los roles mezclados del inventario real, 14 extras daban 4
    colisiones, dos con caja idéntica al píxel.

    Este test usaba un único rol ("motif"), justo el caso donde la suma vieja sí
    era inyectiva, así que no veía el problema. Ahora usa el reparto real."""
    plan = ComplementPlan(
        render_description="x",
        wordmark=WordmarkSpec(text="STREETWEAR", subtext="Y2K"),
    )
    ensure_minimum_elements(plan, side=ElementSide.BOTH)
    comp = LayerCompositor()
    cajas = []
    for i, el in enumerate(plan.graphic_elements):
        _, x, y, sz = comp.graphic_geometry(el.role, el.scale, 1024, index=i)
        cajas.append((x, y, sz))
    assert len(cajas) == len(set(cajas)), "dos adornos caían en la misma caja"

    # Ni dos cajas se solapan de verdad, que es lo que se ve en la camiseta.
    for a in range(len(cajas)):
        for b in range(a + 1, len(cajas)):
            ax, ay, asz = cajas[a]
            bx, by, bsz = cajas[b]
            sep_x = ax + asz <= bx or bx + bsz <= ax
            sep_y = ay + asz <= by or by + bsz <= ay
            assert sep_x or sep_y, f"las cajas {a} y {b} se solapan: {cajas[a]} vs {cajas[b]}"


def test_el_subtext_no_se_cuenta_dos_veces():
    """Bug real: wordmark y subtext se sumaban en el bloque del titular y otra
    vez en el loop, así que el plan se declaraba una capa más de la que hay."""
    plan = ComplementPlan(
        render_description="x",
        wordmark=WordmarkSpec(text="STREETWEAR", subtext="Y2K"),
    )
    # hero + titular + subtítulo = 3. Con el doble conteo daba 4.
    assert plan.count_layers("back", hero=True) == 3


def test_count_layers_no_cuenta_el_hero_dos_veces():
    plan = ComplementPlan(
        render_description="x",
        wordmark=WordmarkSpec(text="W", subtext="S"),
        seal=SealSpec(text="A"),
        body_copy="B",
    )
    assert plan.count_layers("back", hero=True) == 5
    assert plan.count_layers("back", hero=False) == 4


def test_build_scene_declara_el_body_copy():
    """El copy se pintaba en el PNG pero no existía en el grafo: por eso no se
    podía mover y por eso el conteo no cerraba."""
    comp = LayerCompositor()
    g = comp.build_scene(
        target_size=1024,
        complement_plan={
            "wordmark": {"text": "STREETWEAR", "subtext": "Y2K", "side": "back"},
            "body_copy": "BOLDER MOVES",
            "seal": {"text": "ATELIER", "side": "both"},
        },
    )
    ids = [l.id for l in g.layers]
    assert "body_copy" in ids, f"el copy no se declaró; capas={ids}"
    assert "subtext" in ids, f"el subtítulo no se declaró; capas={ids}"
    copy_layer = g.by_id("body_copy")
    assert copy_layer.text == "BOLDER MOVES"


def test_el_grafo_declara_tantas_capas_como_el_plan_dice():
    """El conteo del dominio y el conteo real del grafo tienen que coincidir: es
    la única forma de que 'quince elementos' sea una promesa auditable."""
    plan = _plan_minimo_llm()
    ensure_minimum_elements(plan, side="back")
    comp = LayerCompositor()
    g = comp.build_scene(
        target_size=1024,
        complement_plan=plan.to_dict(),
        graphic_assets=[
            {"role": el.role.value, "scale": el.scale, "filename": f"g{i}.png",
             "ink": 0.05, "description": el.prompt, "text": el.text}
            for i, el in enumerate(plan.graphic_elements, start=1)
        ],
    )
    # El grafo de este test no lleva hero (no se le pasa hero_url), así que se
    # compara contra el plan sin hero, que es lo que el grafo puede representar.
    declared = plan.count_layers("back", hero=False)
    assert len(g.layers) == declared, (
        f"el plan declara {declared} capas y el grafo tiene {len(g.layers)}"
    )
    assert g.meta["element_count"] == len(g.layers)


def test_el_relleno_sube_las_dos_caras():
    """Caso medido en un build real: el LLM mandó 4 de sus 11 extras al frente
    y el reverso quedó en 14 capas con un total de 18. Rellenar con BACK no
    alcanzaba, porque el hueco estaba en el reparto, no en la cantidad."""
    plan = _plan_minimo_llm()
    # el LLM reparte: 4 al frente, el resto al reverso
    for _ in range(4):
        plan.graphic_elements.append(
            GraphicElementSpec(prompt=f"extra frente {_}", side=ElementSide.FRONT)
        )
    added = ensure_minimum_elements(plan, side=ElementSide.BOTH)
    assert plan.count_layers("back") >= MIN_COMPOSITION_ELEMENTS, (
        f"el reverso quedó en {plan.count_layers('back')}"
    )
    assert plan.count_layers("front") >= MIN_COMPOSITION_ELEMENTS
    assert plan.count_layers() >= MIN_COMPOSITION_ELEMENTS
    assert added > 0


def test_count_layers_sin_side_cuenta_la_prenda_entera():
    plan = _plan_minimo_llm()
    plan.graphic_elements.append(
        GraphicElementSpec(prompt="solo frente", side=ElementSide.FRONT)
    )
    front_only = [el for el in plan.graphic_elements if el.side is ElementSide.FRONT]
    back = plan.count_layers("back")
    total = plan.count_layers()
    # El total suma el texto de cualquier cara más TODOS los extras; el reverso
    # sólo ve los suyos. Lo que diferencia a los dos son exactamente los extras
    # que el LLM mandó al frente y no llegaron al reverso.
    assert total == back + len(front_only)
    assert total > back, "el total tiene que contar también lo del frente"


def test_el_elemento_relleno_es_de_ambas_caras():
    plan = _plan_minimo_llm()
    ensure_minimum_elements(plan, side=ElementSide.BOTH)
    nuevos = plan.graphic_elements[1:]
    assert all(el.side is ElementSide.BOTH for el in nuevos), (
        "el relleno tiene que contar para frente y reverso"
    )


class _Repo:
    def __init__(self, obj=None):
        self.obj = obj
        self.saved = None

    def find_by_id(self, _id):
        return self.obj

    def save(self, obj):
        self.saved = obj


class _JobRepo:
    def __init__(self):
        self.job = None

    def enqueue(self, job):
        self.job = job


class _Idea:
    prompt_en = "a bookshop sign"
    negative_prompt = "blurry"


class _Book:
    id = "b1"
    ideas = [_Idea(), _Idea()]
    analysis = None


def _crear(**kw):
    from core.use_cases.design_use_cases import CreateDesignUseCase

    uc = CreateDesignUseCase(_Repo(), _Repo(_Book()), _JobRepo())
    return uc._build_design_and_job(_Book(), "b1", 0, "tshirt", "lineart", "", "", None, **kw)


def test_la_tendencia_entra_al_prompt_del_hero():
    from infrastructure.skills import CURRENT_TRENDS

    suffix = CURRENT_TRENDS["y2k_revival"]["prompt_suffix"]
    _design, job = _crear(trend_key="y2k_revival")
    assert suffix in job.prompt, "el prompt del hero tiene que llevar la tendencia"
    assert suffix not in _crear()[1].prompt, (
        "sin tendencia el prompt no puede llevar el sufijo: sería inventarlo"
    )


def test_una_tendencia_que_no_existe_no_altera_el_prompt():
    base = _crear()[1].prompt
    _d, job = _crear(trend_key="no_existe")
    assert job.prompt == base


def test_el_relleno_garantiza_la_prenda_entera_no_cada_cara():
    """Documenta el límite real de la garantía: se cumple el TOTAL, no cada
    cara. Build medido: 18 capas con sólo 13 en el reverso porque el LLM mandó
    5 elementos al frente. La prenda cumple lo que se le prometió a quien la
    mira; una cara suelta puede quedar corta, y por eso el meta publica los dos
    números en vez de esconder el corto detrás del total."""
    plan = _plan_minimo_llm()
    for _ in range(6):
        plan.graphic_elements.append(
            GraphicElementSpec(prompt="extra al frente", side=ElementSide.FRONT)
        )
    ensure_minimum_elements(plan, side=ElementSide.BOTH)
    assert plan.count_layers() >= MIN_COMPOSITION_ELEMENTS
    # El frente quedó sobrado y el reverso corto: es exactamente el caso que
    # motivó publicar element_count_side.
    assert plan.count_layers("front") > plan.count_layers("back")


def test_la_tendencia_sobrevive_a_la_persistencia():
    """El campo vivía sólo en el GpuJob: al releer el diseño de Redis la
    tendencia desaparecía, y sin columna en Postgres tampoco se guardaba."""
    import dataclasses
    from core.domain.entities import Design, GarmentType, DesignStyle
    from infrastructure.redis import _design_to_dict, _dict_to_design

    d = Design(id="d1", book_id="b1", idea_index=0,
               garment=GarmentType.TSHIRT, style=DesignStyle.LINEART,
               trend_key="y2k_revival")
    assert dataclasses.fields(Design) and "trend_key" in {
        f.name for f in dataclasses.fields(Design)
    }, "la entidad Design tiene que declarar trend_key"
    vuelta = _dict_to_design(_design_to_dict(d))
    assert vuelta.trend_key == "y2k_revival"

    sin = Design(id="d2", book_id="b1", idea_index=0,
                 garment=GarmentType.TSHIRT, style=DesignStyle.LINEART)
    assert _dict_to_design(_design_to_dict(sin)).trend_key is None


def test_refine_prompt_no_tira_la_tendencia():
    """refine_prompt RECONSTRUYE el prompt desde la idea, así que la tendencia
    que aplicaba la puerta de generate se perdía en el refinamiento. Antes de
    este arreglo, un diseño generado con y2k_revival terminaba con un prompt
    refinado sin una sola palabra de Y2K."""
    import inspect
    from infrastructure.ollama import OllamaLlmAdapter as OllamaClient

    src = inspect.getsource(OllamaClient.refine_prompt)
    assert "trend_key" in inspect.signature(OllamaClient.refine_prompt).parameters, (
        "refine_prompt tiene que aceptar trend_key"
    )
    assert "trend_section" in src, "la tendencia tiene que entrar al prompt"

    # La redacción se mudó a infrastructure.skills.build_trend_section para que el
    # orquestrador, que corre en otro contenedor, pueda recibirla ya armada. Lo
    # que no puede cambiar es de dónde sale: el catálogo de tendencias.
    from infrastructure.skills import build_trend_section
    assert "CURRENT_TRENDS" in inspect.getsource(build_trend_section), (
        "la sección tiene que salir del catálogo de tendencias")
    assert build_trend_section("hyperpop_graphic"), (
        "una tendencia del catálogo tiene que dar sección")
    assert build_trend_section("no-existe") == "", (
        "una tendencia inexistente no puede inventar texto")


def test_per_side_rellena_hasta_que_las_dos_caras_llegan():
    """La garantía por prenda total dejaba 13 de un lado y 18 del otro: la
    prenda sumaba, pero ese lado se veía ralo. per_side sube la vara."""
    plan = _plan_minimo_llm()
    # el LLM manda 5 al frente: la cara más atrasada es el reverso
    for _ in range(5):
        plan.graphic_elements.append(
            GraphicElementSpec(prompt="extra frente", side=ElementSide.FRONT)
        )
    ensure_minimum_elements(plan, side=ElementSide.BOTH, per_side=True)
    assert plan.count_layers("back")  >= MIN_COMPOSITION_ELEMENTS
    assert plan.count_layers("front") >= MIN_COMPOSITION_ELEMENTS
    assert plan.count_layers() >= MIN_COMPOSITION_ELEMENTS


def test_per_side_no_hace_dano_si_ya_alcanza():
    plan = _plan_minimo_llm()
    ensure_minimum_elements(plan, side=ElementSide.BOTH, per_side=True)
    n = len(plan.graphic_elements)
    ensure_minimum_elements(plan, side=ElementSide.BOTH, per_side=True)
    assert len(plan.graphic_elements) == n, "no debe rellenar de más al rellamar"


def test_per_side_promueve_en_lugar_de_rebasar_el_tope():
    """Con el tope de 16 extras no siempre hay margen para agregar: si el LLM
    reparte 5 al frente y 9 al reverso, la única forma de que el frente llegue
    es promover un adorno existente a "both", que no crea nada nuevo."""
    plan = _plan_minimo_llm()          # ya trae 1 extra
    # Ajustado al nuevo tope MAX_EXTRA_ELEMENTS = 16
    for _ in range(4):                 # 1 + 4 + 11 = 16, justo el tope
        plan.graphic_elements.append(
            GraphicElementSpec(prompt="frente", side=ElementSide.FRONT)
        )
    for _ in range(11):
        plan.graphic_elements.append(
            GraphicElementSpec(prompt="reverso", side=ElementSide.BACK)
        )
    n_antes = len(plan.graphic_elements)
    assert n_antes == MAX_EXTRA_ELEMENTS
    ensure_minimum_elements(plan, side=ElementSide.BOTH, per_side=True)
    assert plan.count_layers("back")  >= MIN_COMPOSITION_ELEMENTS
    assert plan.count_layers("front") >= MIN_COMPOSITION_ELEMENTS
    assert len(plan.graphic_elements) <= MAX_EXTRA_ELEMENTS, (
        "no hay que pasarse del tope de extras"
    )
    assert len(plan.graphic_elements) - n_antes >= 0
    assert any(el.side is ElementSide.BOTH for el in plan.graphic_elements), (
        "hubo que promover adornos a ambas caras"
    )
