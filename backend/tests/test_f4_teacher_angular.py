"""Tests FASE 4 — teacher angular + única-fuente + loser→winner (E5/E6).

Cubren (sin red):
  - commit_winner_example / commit_loser_example: flag V2_TEACHER_ANGULAR OFF
    → no-op sobre el corpus (docencia inactiva por defecto); ON → ejemplo
    con origin correcto, winner_angulo, y anti-ejemplo aislado.
  - evaluate_and_teach_ideas: ruteo de fallo → self-teacher local
    (origin=self_teacher) cuando está disponible la chat local; winner_angulo
    normalizado vía canonical_angulo desde la versión ideal.
  - _gemini_teach_json: agotados → None + contador fail-open (nada silencioso).
  - config.py: flags por defecto (teacher angular off, única-fuente on).

Ejecutar (en el container gpu-worker/backend):
    python -m pytest tests/test_f4_teacher_angular.py -v
"""

from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from core.domain.entities import Design, DesignIdea, DesignStatus, DesignStyle, GarmentType

from infrastructure import gemini as gemini_mod


# ── Fakes ─────────────────────────────────────────────────────────────────────

class _FakeChatResult:
    def __init__(self, ok=True, blocked=False, text="", error=""):
        self.ok = ok
        self.blocked = blocked
        self.text = text
        self.error = error


class _FakeGeminiChat:
    def __init__(self, result):
        self._result = result

    async def __call__(self, prompt, model=None, timeout_extra=None):
        return self._result


_IDEAL_JSON = [
    {
        "nombre": "Llave oxidada",
        "tipo": "emblema",
        "descripcion": "Una llave antigua suspendida.",
        "elemento_central": "llave de bronce con grabado",
        "composicion": "llave centrada 60%",
        "fuente_narrativa": "la llave que abre la cripta",
        "paleta": ["#1A1A1A", "#C9A227", "#FFF8E7"],
        "prompt_en": "An antique brass key with intricate engravings floating centered, etching technique, isolated graphic composition, pure white background, DTG print ready, high contrast, no text",
        "negative_prompt": "background scene, watermark, gradient background",
        "angulo": "objeto_cotidiano→emblema",
        "tension": "el objeto que abre la tumba ahora abre la camiseta",
    },
    {
        "nombre": "Astronauta de época",
        "tipo": "collage",
        "descripcion": "Un astronauta victoriano.",
        "elemento_central": "casco de cobre",
        "composicion": "retrato 70%",
        "fuente_narrativa": "la máquina voladora del libro",
        "paleta": ["#3A2B1F", "#D9C48A"],
        "prompt_en": "A victorian astronaut with copper helmet wearing antique aviator goggles, risograph technique, centered portrait, isolated graphic composition, pure white background, high contrast, no text",
        "negative_prompt": "background scene, watermark",
        "angulo": "anacronismo",
        "tension": "el futuro visto con ojos del pasado",
    },
]

_SCORE_JSON = '{"score": 4.0, "problemas": ["genérico", "cliché"], "fortalezas": ["fiel al libro"]}'
_VALIDATION_JSON = '{"score": 9.0}'


def _idea(**over) -> DesignIdea:
    base = dict(
        nombre="Idea base",
        tipo="emblema",
        descripcion="Descripción",
        elemento_central="objeto",
        paleta=["#fff"],
        prompt_en="Un objeto sobre fondo blanco, isolated graphic composition, pure white background, DTG print ready, no text",
        negative_prompt="background, watermark",
        angulo="objeto_cotidiano→emblema",
        angulo_detail="la llave de la cripta como emblema del libro",
    )
    base.update(over)
    return DesignIdea(**base)


def _design(idea_index: int = 3) -> Design:
    return Design(
        id="f4-test-design-1",
        book_id="f4-book",
        idea_index=idea_index,
        garment=GarmentType.TSHIRT,
        style=DesignStyle.MINIMAL,
        status=DesignStatus.AWAITING_APPROVAL,
        idea=_idea(),
    )


@pytest.fixture(autouse=True)
def _f4_env(monkeypatch, tmp_path):
    db = gemini_mod.GeminiExamplesDB(tmp_path)
    teacher = gemini_mod.GeminiTeacher(db)
    monkeypatch.setattr(gemini_mod, "_V2_TEACHER_ANGULAR", False)
    monkeypatch.setattr(gemini_mod, "_V2_UNICA_FUENTE", True)
    monkeypatch.setattr(gemini_mod, "is_enabled", lambda: True)
    monkeypatch.setattr(gemini_mod, "get_teacher", lambda data_dir=None: teacher)
    # GeminiTeacher se une a _last_teach_time global — aislar contadores de fallo.
    gemini_mod._FAIL_OPEN_COUNTERS.clear()
    gemini_mod._FAIL_OPEN_LAST.clear()
    yield teacher, db


# ── flags por defecto (config) ───────────────────────────────────────────────

def test_flags_default_config():
    from config import settings
    assert settings.v2_teacher_angular is False
    assert settings.v2_unica_fuente is True


# ── commit_winner_example ────────────────────────────────────────────────────

def test_commit_winner_flag_off_noop(_f4_env):
    _, db = _f4_env
    before = db.count()
    assert gemini_mod.commit_winner_example(_design()) is None
    assert db.count() == before


def test_commit_winner_flag_on_guarda_ejemplo_con_angulo(_f4_env, monkeypatch):
    _, db = _f4_env
    monkeypatch.setattr(gemini_mod, "_V2_TEACHER_ANGULAR", True)
    d = _design()
    ex_id = gemini_mod.commit_winner_example(d)
    assert ex_id is not None
    stored = next(
        (e for e in db._examples.get("generate_ideas:__no_genre__", []) if e["id"] == ex_id),
        None,
    )
    assert stored is not None, "debe haber ejemplo winner"
    assert stored["origin"] == "human_winner"
    assert stored["winner_angulo"] == "OBJETO_COTIDIANO→EMBLEMA"
    assert stored["tipo"] == "winner_human"


# ── commit_loser_example ─────────────────────────────────────────────────────

def test_commit_loser_flag_off_noop(_f4_env):
    _, db = _f4_env
    before = db.count()
    assert gemini_mod.commit_loser_example(_design(), reason="mal ángulo") is None
    assert db.count() == before


def test_commit_loser_flag_on_aisla_anti_ejemplo(_f4_env, monkeypatch):
    _, db = _f4_env
    monkeypatch.setattr(gemini_mod, "_V2_TEACHER_ANGULAR", True)
    ex_id = gemini_mod.commit_loser_example(_design(), reason="cliché de silueta")
    assert ex_id is not None
    key = "generate_ideas_anti:__no_genre__"
    assert any(e["category"] == "generate_ideas_anti" for e in db._examples.get(key, [])), (
        "anti-ejemplos deben ir a categoría aislada"
    )
    stored = next(e for e in db._examples[key] if e["id"] == ex_id)
    assert stored["origin"] == "human_loser"
    assert stored["loser_failure"] == "cliché de silueta"
    assert stored["tipo"] == "loser_human"


# ── ruteo de fallo → self-teacher local (evaluate_and_teach_ideas) ───────────

async def _run_teach(teacher, genero, local_chat_fn, monkeypatch):
    async def _teach_fail(*a, **k):
        return None

    monkeypatch.setattr(gemini_mod, "_gemini_teach_json", _teach_fail)

    # v58.5: evaluate_and_teach_ideas scorea con _gemini_chat (no _gemini_chat_text)
    async def _chat(*a, **k):
        return _FakeChatResult(ok=True, text=_SCORE_JSON)

    monkeypatch.setattr(gemini_mod, "_gemini_chat", _chat)

    async def _chat_text(*a, **k):
        return _SCORE_JSON

    monkeypatch.setattr(gemini_mod, "_gemini_chat_text", _chat_text)

    await teacher.evaluate_and_teach_ideas(
        ideas_json='[{"nombre": "x"}]',
        genero=genero,
        mood="misterio",
        titulo="Libro de prueba F4",
        local_chat_fn=local_chat_fn,
    )


def test_fallback_local_no_flag_no_usado(_f4_env, monkeypatch):
    teacher, db = _f4_env
    calls = []

    async def _local_probe(prompt, **kw):
        calls.append(prompt)
        import json
        return json.dumps(_IDEAL_JSON)

    asyncio.get_event_loop().run_until_complete(
        _run_teach(teacher, "terror", _local_probe, monkeypatch)
    )
    assert calls == [], "sin V2_TEACHER_ANGULAR el fallback local NO debe usarse"


def test_fallback_local_con_flag_origin_self_teacher(_f4_env, monkeypatch):
    teacher, db = _f4_env
    monkeypatch.setattr(gemini_mod, "_V2_TEACHER_ANGULAR", True)
    import json

    async def _local(prompt, **kw):
        return json.dumps(_IDEAL_JSON)

    asyncio.get_event_loop().run_until_complete(
        _run_teach(teacher, "novela negra", _local, monkeypatch)
    )

    best = db.get_best("generate_ideas", "novela negra", n=5, strict=False)
    assert best, "debe guardarse ejemplo vía self-teacher local"
    ex = best[0]
    assert ex.origin == "self_teacher"
    assert ex.winner_angulo == "OBJETO_COTIDIANO→EMBLEMA"


def test_fallback_local_con_promesa_filtra_mal_json(_f4_env, monkeypatch):
    teacher, _ = _f4_env
    monkeypatch.setattr(gemini_mod, "_V2_TEACHER_ANGULAR", True)

    async def _local_broken(prompt, **kw):
        return "no es json en absoluto"

    asyncio.get_event_loop().run_until_complete(
        _run_teach(teacher, "fantasía", _local_broken, monkeypatch)
    )
    st = gemini_mod.fail_open_stats()
    assert st["total"] >= 1
    assert "ideas_local_fallback" in st["counts"] or "ideas_teach" in st["counts"]


# ── fail-open contado en _gemini_teach_json ──────────────────────────────────

def test_teach_json_agotado_cuenta_fail_open(_f4_env, monkeypatch):
    _, _ = _f4_env
    monkeypatch.setattr(
        gemini_mod,
        "_gemini_chat",
        _FakeGeminiChat(_FakeChatResult(ok=True, text="esto no es json")),
    )
    res = asyncio.get_event_loop().run_until_complete(
        gemini_mod._gemini_teach_json("prompt", attempts=2, timeout_extra=0)
    )
    assert res is None
    st = gemini_mod.fail_open_stats()
    assert st["total"] == 1
    assert st["counts"].get("teach_json", 0) == 1


def test_teach_json_bloqueado_safety_devuelve_none(_f4_env, monkeypatch):
    """Un bloqueo de safety no es un fallo de alcance: solo se asegura None."""
    _, _ = _f4_env
    monkeypatch.setattr(
        gemini_mod,
        "_gemini_chat",
        _FakeGeminiChat(_FakeChatResult(ok=False, blocked=True, text="", error="BLOCKED")),
    )
    res = asyncio.get_event_loop().run_until_complete(
        gemini_mod._gemini_teach_json("prompt", attempts=2, timeout_extra=0)
    )
    assert res is None
    st = gemini_mod.fail_open_stats()
    assert st["counts"].get("teach_json_timeout", 0) == 0