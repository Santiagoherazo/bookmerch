"""F3 B1 — arte de frente independiente (crop determinista del render central)."""

import io

import pytest

from core.domain.complements import ComplementPlan, FrontStrategy, FrontDesignSpec
from core.use_cases.front_art import crop_front_art, parse_crop_region


def _sample_image_bytes(w=1024, h=768, color=(200, 60, 30)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.parametrize("hint,expected", [
    (None, "center"),
    ("", "center"),
    ("centro del motivo", "center"),
    ("cabeza y hombros del ángel, sin las alas", "top"),
    ("la parte superior del diseño", "top"),
    ("pies y la base del escenario", "bottom"),
    ("el elemento de la izquierda", "left"),
    ("lateral derecho", "right"),
    ("the head and shoulders only", "top"),
    ("bottom part", "bottom"),
    ("left corner", "left"),
    ("right side", "right"),
    ("sin indicación útil", "center"),
])
def test_parse_crop_region(hint, expected):
    assert parse_crop_region(hint) == expected


def test_crop_front_art_output_is_square_png():
    out = crop_front_art(_sample_image_bytes(), crop_hint=None, out_size=1024)
    assert out.startswith(b"\x89PNG")
    from PIL import Image
    with Image.open(io.BytesIO(out)) as im:
        assert im.size == (1024, 1024)


def test_crop_front_art_regions_differ():
    from PIL import Image
    w, h = 256, 192
    buf = io.BytesIO()
    grad = Image.new("RGB", (w, h))
    for y in range(h):
        v = int(255 * y / h)
        grad.paste((v, v, v), (0, y, w, y + 1))
    grad.save(buf, format="PNG")
    base = buf.getvalue()

    top = crop_front_art(base, crop_hint="cabeza", out_size=64)
    bottom = crop_front_art(base, crop_hint="pies", out_size=64)
    assert top != bottom


def test_crop_front_art_zoom_bounds():
    out = crop_front_art(_sample_image_bytes(w=512, h=512), crop_hint=None, zoom=0)
    from PIL import Image
    with Image.open(io.BytesIO(out)) as im:
        assert im.size == (1024, 1024)

    out = crop_front_art(_sample_image_bytes(w=512, h=512), crop_hint=None, zoom=1.5)
    with Image.open(io.BytesIO(out)) as im:
        assert im.size == (1024, 1024)


def test_complement_plan_roundtrip_with_front_design():
    plan = ComplementPlan(
        render_description="render",
        wordmark=None,
        seal=None,
        front_design=FrontDesignSpec(strategy=FrontStrategy.CROP, crop_hint="cabeza"),
    )
    d = plan.to_dict()
    assert d["front_design"]["strategy"] == "crop"
    restored = ComplementPlan.from_dict(d)
    assert restored.front_design.strategy == FrontStrategy.CROP
    assert restored.front_design.crop_hint == "cabeza"


def test_complement_plan_bad_enum_degrades_only_front_design():
    d = {
        "render_description": "x",
        "front_design": {"strategy": "no_existe", "crop_hint": "centro"},
        "seal": {"text": "MADWAYS", "style": "stamp"},
    }
    plan = ComplementPlan.from_dict(d)
    assert plan.front_design.strategy == FrontStrategy.NONE
    assert plan.seal is not None and plan.seal.text == "MADWAYS"