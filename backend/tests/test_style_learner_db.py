"""
Tests de infrastructure/skills/__init__.py — StyleLearnerDB

v73.6 — Estos tests existen por un bug que el usuario reportó como "aprendí un
estilo y no sale". La causa: skills.py crea un StyleLearnerDB a nivel de módulo
y el backend corre con `uvicorn --workers 2`, así que cada worker tenía su
propia copia del índice en memoria. Un estilo aprendido por el worker A nunca
llegaba al worker B: la MISMA llamada a GET /learned-styles devolvía 1 o 0
estilos según cuál worker atendiera.

Se reproduce acá con dos instancias separadas del mismo StyleLearnerDB, que es
exactamente lo que hacen los dos workers.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infrastructure.skills import StyleLearnerDB  # noqa: E402


@pytest.fixture
def dos_workers(tmp_path):
    """Dos instancias sobre el MISMO data_dir = los dos workers de uvicorn."""
    worker_a = StyleLearnerDB(tmp_path)
    worker_b = StyleLearnerDB(tmp_path)
    return worker_a, worker_b


def _save(db: StyleLearnerDB, name: str = "Japan") -> str:
    return db.save_style(
        name=name,
        description="ilustraciones en línea",
        prompt_modifier="bold illustration",
        negative_modifier="photograph",
        reference_count=2,
        minio_objects={"frente": f"style_references/x/frente.png"},
    )


# ── el bug reportado ─────────────────────────────────────────────────────────

def test_un_estilo_aprendido_se_ve_desde_el_otro_worker(dos_workers):
    """Si esto falla, el estilo aprendido 'no sale' en la interfaz."""
    a, b = dos_workers
    style_id = _save(a)

    assert style_id in [s["id"] for s in b.list_styles()], (
        "el worker B no ve el estilo que aprendió el worker A: el índice se "
        "cachea en memoria y con --workers 2 cada proceso tiene una copia"
    )


def test_list_styles_es_consistente_entre_workers(dos_workers):
    """La misma lectura tiene que dar lo mismo en los dos workers."""
    a, b = dos_workers
    _save(a, "Japan")
    _save(a, "Bowie")

    ids_a = sorted(s["id"] for s in a.list_styles())
    ids_b = sorted(s["id"] for s in b.list_styles())
    assert ids_a == ids_b
    assert len(ids_b) == 2


def test_get_style_desde_el_otro_worker(dos_workers):
    a, b = dos_workers
    style_id = _save(a)
    assert b.get_style(style_id) is not None
    assert b.get_style(style_id)["name"] == "Japan"


# ── escrituras: no perder ni resucitar ───────────────────────────────────────

def test_borrar_en_un_worker_no_lo_resucita_el_otro(dos_workers):
    """El _save_index mergeaba con el disco, pero partía de la copia cacheada:
    un borrado hecho en el worker B volvía en el próximo guardado del worker A."""
    a, b = dos_workers
    style_id = _save(a)

    assert b.delete_style(style_id) is True
    assert b.list_styles() == [], "el borrado no se persistió"

    # el worker A todavía tiene la copia vieja en memoria
    otro = _save(a, "Bowie")
    assert len(a.list_styles()) == 1, "el estilo borrado reapareció"
    assert a.get_style(otro)["name"] == "Bowie"


def test_update_style_desde_el_otro_worker(dos_workers):
    a, b = dos_workers
    style_id = _save(a)
    updated = b.update_style(style_id, name="Japan Editado")
    assert updated is not None
    assert updated["name"] == "Japan Editado"
    assert a.get_style(style_id)["name"] == "Japan Editado"


def test_update_style_inexistente_devuelve_none(dos_workers):
    a, _ = dos_workers
    assert a.update_style("noexiste", name="x") is None


def test_save_style_persiste_los_campos_completos(dos_workers):
    a, b = dos_workers
    style_id = _save(a)
    s = b.get_style(style_id)
    for campo in ("id", "name", "description", "prompt_modifier",
                  "negative_modifier", "reference_count", "minio_objects",
                  "created_at"):
        assert campo in s, f"falta {campo} en el estilo guardado"


def test_indice_corrupto_no_revienta(dos_workers):
    """Si index.json queda como lista o JSON inválido, se arranca vacío en vez
    de propagar un 500 al panel."""
    a, b = dos_workers
    (Path(b._index_path)).write_text("[1, 2, 3]")
    assert b.list_styles() == []
    (Path(b._index_path)).write_text("{roto")
    assert b.list_styles() == []


# ── lock del pipeline: un worker muerto no puede dejar la subida bloqueada ────

def test_learn_style_no_usa_el_ttl_default_de_90_min():
    """El default de RedisPipelineLock es 5400s y learn-style tarda ~1 min.
    Si el worker muere, el finally no corre y el lock bloquea 83 minutos: eso
    se reportó como un 502 seguido de 'no puedo subir estilos'."""
    import inspect
    from api.routers import skills

    src = inspect.getsource(skills.learn_from_images)
    codigo = "\n".join(
        l for l in src.splitlines() if not l.strip().startswith("#")
    )
    assert "ttl=_LOCK_TTL" in codigo, (
        "learn_style tiene que pasar un TTL corto al lock, no usar el default"
    )
    assert "pipeline_lock.refresh" in codigo, (
        "falta el heartbeat: sin refresh, un job lento pierde el lock a mitad de camino"
    )


# ── TrendsDB: mismo bug de 2 workers que tenía StyleLearnerDB ───────────────

def _mk_trends(tmp_path):
    from infrastructure.skills import TrendsDB
    return TrendsDB(tmp_path)


def test_trends_add_es_visible_para_otra_instancia(tmp_path):
    """Replica el patrón real: skills.py construye UN TrendsDB por worker, y
    el backend corre con --workers 2. UnTrendsDB distinto en el mismo disco
    tiene que ver lo que el primero escribió."""
    a, b = _mk_trends(tmp_path), _mk_trends(tmp_path)
    a.add("Serigrafía", "serigraphy")
    assert any(t["label"] == "Serigrafía" for t in b.list()), \
        "una tendencia creada en el worker A es invisible en el worker B"


def test_trends_update_y_delete_ven_lo_del_otro_worker(tmp_path):
    a, b = _mk_trends(tmp_path), _mk_trends(tmp_path)
    tid = a.add("Holográfico", "holographic", commercial_score=5)["id"]
    assert b.update(tid, label="Holográfico corregido") is not None, \
        "b.update() dio None por un id que existe en disco (copia cacheada)"
    assert b.delete(tid) is True, \
        "b.delete() dio False por un id que existe en disco (copia cacheada)"
    assert a.get(tid) is None, "el borrado del worker B no llegó al worker A"


def test_trends_no_pisa_concurrencia_entre_workers(tmp_path):
    """El peor caso: b arranca antes de que a escriba y guarda después.
    Sin _fresh() el save de b pisa el de a y la tendencia se pierde."""
    a, b = _mk_trends(tmp_path), _mk_trends(tmp_path)
    a.add("A", "a")
    b.add("B", "b")
    labels = {t["label"] for t in a.list()}
    assert {"A", "B"} <= labels, f"se perdió una escritura entre workers: {labels}"
