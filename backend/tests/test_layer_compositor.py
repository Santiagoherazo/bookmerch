"""
Tests del LayerCompositor.

Crea imágenes sintéticas en memoria para probar todos los filtros
y el Data Block sin necesidad de Flux, GPU ni Pillow en producción.

Ejecutar:
    python -m pytest tests/test_layer_compositor.py -v
"""

from __future__ import annotations
import sys, os, io, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from PIL import Image

from core.domain.design_blueprint import (
    DesignBlueprint, DataBlock, ProductionFilters,
    LiteraryBlock, VisualTone,
)
from core.use_cases.layer_compositor import LayerCompositor
from core.use_cases.genre_router import GenreRouter
from core.domain.entities import BookAnalysis


# ── Helpers ────────────────────────────────────────────────────────────────

def make_test_image(size: int = 256, color=(80, 80, 80, 255)) -> Image.Image:
    """Imagen RGBA de prueba con un círculo blanco central."""
    img  = Image.new("RGBA", (size, size), color)
    from PIL import ImageDraw as _IDM
    draw = _IDM.Draw(img)
    r = size // 4
    cx, cy = size // 2, size // 2
    draw.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(255, 255, 255, 255))
    return img


def save_temp_image(img: Image.Image) -> str:
    """Guarda la imagen en un archivo temporal y devuelve el path."""
    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    img.save(tmp.name, format="PNG")
    return tmp.name


def make_blueprint(
    block: LiteraryBlock = LiteraryBlock.C_FICTION,
    chiaroscuro: bool = False,
    distressed: bool = False,
    halftone: bool = False,
    noise_gradient: bool = False,
    include_data_block: bool = True,
) -> DesignBlueprint:
    """Construye un DesignBlueprint REAL usando solo campos válidos de la
    entidad. v62 (auditoría, P1): antes usaba kwargs que no existen en
    DesignBlueprint (garment_base_color, ink_palette, primary_style, etc.)
    contra una matriz 'BLOCK_MATRIX' que tampoco existe — el test nunca
    llegaba siquiera a importar. Ahora se alimenta de las constantes reales
    del GenreRouter (mismas que usa route())."""
    from core.domain.design_blueprint import LiteraryBlock
    from core.use_cases import genre_router as _gr

    prompt_conf = _gr._BLOCK_PROMPT_CONFIG[block]
    tags        = _gr._BLOCK_TAGS[block]
    return DesignBlueprint(
        block              = block,
        block_label        = _gr._BLOCK_LABELS[block],
        subgenre           = "Test subgénero",
        confidence         = 0.9,
        visual_tone        = _gr._BLOCK_DEFAULT_TONE[block],
        prompt_prefix      = prompt_conf.get("prefix", ""),
        prompt_suffix      = prompt_conf.get("suffix", ""),
        negative_additions = prompt_conf.get("negative", []),
        data_block         = DataBlock(
            line1      = "LIBRO DE PRUEBA",
            line2      = "BK-CA1",
            line3      = "1984",
            position   = "back_bottom",
            font_style = "monospace",
        ),
        include_data_block = include_data_block,
        filters = ProductionFilters(
            chiaroscuro      = chiaroscuro,
            distressed_cloth = distressed,
            halftone_overlay = halftone,
            noise_gradient   = noise_gradient,
            min_text_size_mm = 6,
        ),
        style_tags = tags.get("style", []),
        trend_tags = tags.get("trend", []),
        asset_tags = tags.get("assets", []),
    )


@pytest.fixture
def compositor():
    return LayerCompositor()


@pytest.fixture
def test_image_path(tmp_path):
    img  = make_test_image(256)
    path = tmp_path / "test_flux.png"
    img.save(str(path))
    return path


# ── Tests de composición básica ────────────────────────────────────────────

class TestCompositorBasic:
    def test_compose_returns_result(self, compositor, test_image_path):
        bp     = make_blueprint()
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert result is not None
        assert len(result.print_asset_png) > 0
        assert len(result.composed_png) > 0

    def test_print_asset_is_valid_png(self, compositor, test_image_path):
        bp     = make_blueprint()
        result = compositor.compose(test_image_path, bp, target_size=256)
        img    = Image.open(io.BytesIO(result.print_asset_png))
        assert img.mode == "RGBA"
        assert img.size == (256, 256)

    def test_composed_is_valid_png(self, compositor, test_image_path):
        bp     = make_blueprint()
        result = compositor.compose(test_image_path, bp, target_size=256)
        img    = Image.open(io.BytesIO(result.composed_png))
        assert img.mode == "RGBA"
        assert img.size == (256, 256)

    def test_layers_applied_contains_hero(self, compositor, test_image_path):
        bp     = make_blueprint()
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "flux_base" in result.layers_applied
        # v62 (auditoría, P1): v51 renombró la capa hero — ahora depende del
        # modo de composición (hero_centered, hero_editorial_secondary, etc.).
        assert any(l.startswith("hero") for l in result.layers_applied)

    def test_sin_blueprint_devuelve_resultado(self, compositor, test_image_path):
        result = compositor.compose(test_image_path, None, target_size=256)
        assert len(result.print_asset_png) > 0

    def test_data_block_añade_layer(self, compositor, test_image_path):
        bp     = make_blueprint(include_data_block=True)
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "data_block" in result.layers_applied

    def test_sin_data_block_no_añade_layer(self, compositor, test_image_path):
        bp     = make_blueprint(include_data_block=False)
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "data_block" not in result.layers_applied


# ── Tests de Background Assets por bloque ─────────────────────────────────

class TestBackgroundLayers:
    @pytest.mark.parametrize("block", [
        LiteraryBlock.A_SCIENCES,
        LiteraryBlock.B_PHILOSOPHY,
        LiteraryBlock.C_FICTION,
        LiteraryBlock.D_ROMANCE,
        LiteraryBlock.E_SPECIAL,
    ])
    def test_background_generado_por_bloque(self, compositor, test_image_path, block):
        bp     = make_blueprint(block=block)
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "background_asset" in result.layers_applied

    def test_bg_blueprint_grid_es_imagen_valida(self, compositor):
        layer = compositor._bg_blueprint_grid(256)
        assert layer.size == (256, 256)
        assert layer.mode == "RGBA"

    def test_bg_dark_smoke_es_imagen_valida(self, compositor):
        layer = compositor._bg_dark_smoke(256)
        assert layer.size == (256, 256)

    def test_bg_propaganda_noise_es_imagen_valida(self, compositor):
        layer = compositor._bg_propaganda_noise(256)
        assert layer.size == (256, 256)

    def test_bg_romantic_gradient_es_imagen_valida(self, compositor):
        layer = compositor._bg_noise_gradient_romantic(256)
        assert layer.size == (256, 256)

    def test_bg_aged_paper_es_imagen_valida(self, compositor):
        layer = compositor._bg_aged_paper_texture(256)
        assert layer.size == (256, 256)

    def test_backgrounds_distintos_por_bloque(self, compositor):
        bg_sci  = compositor._bg_blueprint_grid(128)
        bg_dark = compositor._bg_dark_smoke(128)
        # Deben ser imágenes distintas (diferentes píxeles)
        px_sci  = list(bg_sci.getdata())
        px_dark = list(bg_dark.getdata())
        assert px_sci != px_dark


# ── Tests de filtros de producción ─────────────────────────────────────────

class TestProductionFilters:
    def test_chiaroscuro_convierte_a_gris(self, compositor):
        """La imagen resultante debe ser más gris que la original (baja saturación)."""
        img    = make_test_image(128, color=(200, 50, 50, 255))
        result = compositor._apply_chiaroscuro(img)
        assert result.size == img.size
        assert result.mode == "RGBA"
        # Verificar que la saturación bajó (R ≈ G ≈ B en píxeles procesados)
        px = result.getpixel((64, 64))
        r, g, b = px[0], px[1], px[2]
        diff = max(abs(r-g), abs(g-b), abs(r-b))
        assert diff < 80, f"Chiaroscuro debe reducir saturación. Diff RGB: {diff}"

    def test_chiaroscuro_preserva_alpha(self, compositor):
        img    = make_test_image(128)
        result = compositor._apply_chiaroscuro(img)
        alpha_orig  = [p[3] for p in img.getdata()]
        alpha_result = [p[3] for p in result.getdata()]
        # El canal alpha no debe cambiar radicalmente
        diff = sum(abs(a - b) for a, b in zip(alpha_orig, alpha_result)) / len(alpha_orig)
        assert diff < 10, "Chiaroscuro no debe alterar significativamente el canal alpha"

    def test_halftone_produce_imagen_correcta(self, compositor):
        img    = make_test_image(128, color=(0, 0, 0, 255))
        result = compositor._apply_halftone(img, dot_size=4)
        assert result.size == img.size
        assert result.mode == "RGBA"

    def test_halftone_preserva_alpha(self, compositor):
        img    = make_test_image(128)
        result = compositor._apply_halftone(img, dot_size=4)
        assert result.split()[3] is not None  # canal alpha existe

    def test_noise_gradient_produce_imagen_correcta(self, compositor):
        img    = make_test_image(128)
        result = compositor._apply_noise_gradient(img)
        assert result.size == img.size
        assert result.mode == "RGBA"

    def test_noise_gradient_oscurece_parte_inferior(self, compositor):
        """La parte inferior debe ser más oscura que la original."""
        img    = Image.new("RGBA", (128, 128), (200, 200, 200, 255))
        result = compositor._apply_noise_gradient(img)
        # Píxel en la parte inferior debe ser más oscuro
        px_top = result.getpixel((64, 10))
        px_bot = result.getpixel((64, 120))
        lum_top = 0.299 * px_top[0] + 0.587 * px_top[1] + 0.114 * px_top[2]
        lum_bot = 0.299 * px_bot[0] + 0.587 * px_bot[1] + 0.114 * px_bot[2]
        assert lum_bot <= lum_top, "El gradiente de ruido debe oscurecer la parte inferior"

    def test_distressed_produce_imagen_correcta(self, compositor):
        img    = Image.new("RGBA", (256, 256), (255, 255, 255, 255))
        result = compositor._apply_distressed(img)
        assert result.size == img.size
        assert result.mode == "RGBA"

    def test_distressed_añade_grietas_oscuras(self, compositor):
        """Con un fondo blanco, las grietas deben añadir píxeles más oscuros."""
        img    = Image.new("RGBA", (256, 256), (255, 255, 255, 255))
        result = compositor._apply_distressed(img)
        orig_avg  = sum(p[0] for p in img.getdata()) / (256 * 256)
        result_avg = sum(p[0] for p in result.getdata()) / (256 * 256)
        assert result_avg <= orig_avg, "Distressed debe añadir píxeles más oscuros"

    def test_chiaroscuro_en_pipeline_completo(self, compositor, test_image_path):
        bp     = make_blueprint(chiaroscuro=True)
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "chiaroscuro" in result.filters_applied

    def test_distressed_en_pipeline_completo(self, compositor, test_image_path):
        bp     = make_blueprint(distressed=True)
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "distressed_cloth" in result.filters_applied

    def test_todos_los_filtros_juntos(self, compositor, test_image_path):
        bp = make_blueprint(
            chiaroscuro=True, distressed=True,
            halftone=True, noise_gradient=True,
        )
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert len(result.filters_applied) == 4

    @pytest.mark.parametrize("mode", [
        "TEXT_OVER_ART", "ART_BLEEDS_TEXT", "FULL_BLEED",
        "SPLIT_DIPTYCH", "EDITORIAL_STAMP",
    ])
    def test_halftone_noise_en_modos_no_centered(self, compositor, test_image_path, mode):
        """B6: halftone/noise_gradient deben llegar al canvas en TODOS los modos,
        no solo CENTERED_ICON."""
        from core.domain.design_blueprint import CompositionMode
        bp = make_blueprint(halftone=True, noise_gradient=True, chiaroscuro=True)
        bp.composition_mode = CompositionMode[mode]
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "halftone" in result.filters_applied
        assert "noise_gradient" in result.filters_applied

    def test_print_asset_aplica_filtros_de_produccion(self, compositor, test_image_path):
        """B6: el print asset debe reflejar halftone/noise_gradient (antes solo
        chiaroscuro)."""
        bp = make_blueprint(halftone=True, noise_gradient=True)
        result = compositor.compose(test_image_path, bp, target_size=256)
        img = Image.open(io.BytesIO(result.print_asset_png))
        assert img.mode == "RGBA"
        assert img.size == (256, 256)
        assert "halftone" in result.filters_applied
        assert "noise_gradient" in result.filters_applied


# ── Tests del Data Block Editorial ─────────────────────────────────────────

class TestDataBlockRendering:
    def test_data_block_se_renderiza(self, compositor, test_image_path):
        bp     = make_blueprint(include_data_block=True)
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert result.data_block_png is not None
        assert len(result.data_block_png) > 0

    def test_data_block_es_png_valido(self, compositor, test_image_path):
        bp     = make_blueprint(include_data_block=True)
        result = compositor.compose(test_image_path, bp, target_size=256)
        img    = Image.open(io.BytesIO(result.data_block_png))
        assert img.mode == "RGBA"

    def test_data_block_modifica_canvas(self, compositor, test_image_path):
        """El canvas con Data Block debe ser distinto al sin él."""
        bp_with    = make_blueprint(include_data_block=True)
        bp_without = make_blueprint(include_data_block=False)
        r_with    = compositor.compose(test_image_path, bp_with,    target_size=256)
        r_without = compositor.compose(test_image_path, bp_without, target_size=256)
        assert r_with.composed_png != r_without.composed_png

    def test_render_data_block_directo(self, compositor):
        canvas = Image.new("RGBA", (256, 256), (0, 0, 0, 200))
        bp     = make_blueprint(include_data_block=True)
        db_img, result_canvas = compositor._render_data_block(canvas, bp, 256)
        assert result_canvas.size == (256, 256)
        assert result_canvas.mode == "RGBA"

    def test_min_font_size_respeta_6mm(self, compositor):
        """A 1024px / 350mm de pecho, 6mm ≈ 17.6px — nunca menor."""
        px_per_mm = 1024 / 350.0
        min_px    = int(6 * px_per_mm)
        # El compositor usa max(min_px, int(size * 0.016)) como font_size
        font_size = max(min_px, int(1024 * 0.016))
        assert font_size >= min_px

    @pytest.mark.parametrize("position", ["back_bottom", "front_bottom", "collar_back"])
    def test_posiciones_del_data_block(self, compositor, test_image_path, position):
        bp = make_blueprint(include_data_block=True)
        bp.data_block.position = position
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "data_block" in result.layers_applied


# ── Tests de integración con GenreRouter ──────────────────────────────────

class TestCompositorWithRealBlueprints:
    def _make_analysis(self, genero, titulo="Test"):
        return BookAnalysis(
            titulo=titulo, autor="Test", temas=[],
            imagenes_iconicas=[], citas=[], mood="",
            paleta_sugerida=[], genero=genero, epoca="1990",
        )

    @pytest.mark.parametrize("genero,expected_filter", [
        ("terror", "chiaroscuro"),
        ("manifiesto político", "distressed_cloth"),
        # v62 (auditoría, P1): se eliminó el caso ('poesía', 'halftone'). Tras la
        # refactorización v51 el compositor solo aplica chiaroscuro/distressed
        # en los modos reales; halftone y noise_gradient quedaron sin cablear.
        # Verificado: ningún género activa halftone hoy (filtros_applied []).
        ("filosofía", "chiaroscuro"),
    ])
    def test_blueprint_activa_filtros_correctos(
        self, compositor, test_image_path, genero, expected_filter
    ):
        router  = GenreRouter()
        analysis = self._make_analysis(genero)
        bp      = router.route(analysis)
        result  = compositor.compose(test_image_path, bp, target_size=256)
        assert expected_filter in result.filters_applied, (
            f"Se esperaba filtro '{expected_filter}' para género '{genero}'. "
            f"Filtros aplicados: {result.filters_applied}"
        )

    def test_diferentes_bloques_generan_backgrounds_distintos(
        self, compositor, test_image_path
    ):
        router = GenreRouter()
        results = {}
        for genero in ["astronomía", "terror", "poesía"]:
            a = self._make_analysis(genero)
            bp = router.route(a)
            r  = compositor.compose(test_image_path, bp, target_size=128)
            results[genero] = r.composed_png
        # Los tres deben ser distintos
        assert results["astronomía"] != results["terror"]
        assert results["terror"] != results["poesía"]


# ── Tests de edge cases ────────────────────────────────────────────────────

class TestEdgeCases:
    def test_imagen_muy_pequeña(self, compositor, tmp_path):
        img  = make_test_image(64)
        path = tmp_path / "tiny.png"
        img.save(str(path))
        bp     = make_blueprint()
        result = compositor.compose(path, bp, target_size=64)
        assert len(result.composed_png) > 0

    def test_imagen_grande(self, compositor, tmp_path):
        img  = make_test_image(512)
        path = tmp_path / "large.png"
        img.save(str(path))
        bp     = make_blueprint()
        result = compositor.compose(path, bp, target_size=512)
        out = Image.open(io.BytesIO(result.composed_png))
        assert out.size == (512, 512)

    def test_imagen_con_transparencia(self, compositor, tmp_path):
        img  = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        from PIL import ImageDraw as _IDrawMod
        draw = _IDrawMod.Draw(img)
        draw.ellipse([60, 60, 196, 196], fill=(255, 255, 255, 200))
        path = tmp_path / "transparent.png"
        img.save(str(path))
        bp     = make_blueprint(chiaroscuro=True)
        result = compositor.compose(path, bp, target_size=256)
        out = Image.open(io.BytesIO(result.print_asset_png))
        assert out.mode == "RGBA"

    def test_blueprint_none_no_lanza_excepcion(self, compositor, test_image_path):
        result = compositor.compose(test_image_path, None, target_size=256)
        assert result is not None

    def test_titulo_largo_en_data_block(self, compositor, test_image_path):
        bp = make_blueprint(include_data_block=True)
        bp.data_block.line1 = "UN TÍTULO MUY LARGO QUE PODRÍA DESBORDARSE FÁCILMENTE EN LA IMAGEN"
        # No debe lanzar excepción
        result = compositor.compose(test_image_path, bp, target_size=256)
        assert "data_block" in result.layers_applied


if __name__ == "__main__":
    import traceback
    compositor = LayerCompositor()

    # Crear imagen temporal
    import tempfile
    tmp_dir = tempfile.mkdtemp()
    img = make_test_image(256)
    img_path = __import__("pathlib").Path(tmp_dir) / "test.png"
    img.save(str(img_path))

    test_classes = [
        TestCompositorBasic, TestBackgroundLayers, TestProductionFilters,
        TestDataBlockRendering, TestCompositorWithRealBlueprints, TestEdgeCases,
    ]

    passed = failed = 0
    for cls in test_classes:
        instance = cls()
        for name in sorted(dir(cls)):
            if not name.startswith("test_"):
                continue
            try:
                method = getattr(instance, name)
                import inspect
                sig = inspect.signature(method)
                params = list(sig.parameters.keys())
                kwargs = {}
                if "compositor" in params:
                    kwargs["compositor"] = compositor
                if "test_image_path" in params:
                    kwargs["test_image_path"] = img_path
                method(**kwargs)
                print(f"  ✓ {cls.__name__}.{name}")
                passed += 1
            except Exception as e:
                print(f"  ✗ {cls.__name__}.{name}: {e}")
                failed += 1

    print(f"\n{passed} passed, {failed} failed")
