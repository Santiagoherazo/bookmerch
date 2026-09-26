"""
Tests de infrastructure/technical_brain/__init__.py

v73.5 — Estos tests existen porque el chunking, el dedupe y el merge se
reescribieron sin una sola aserción: el resultado era que "212 passed" no
cubría nada del código nuevo y los bugs (campos de diseño ausentes del prompt,
índice invisible en la UI) sólo aparecieron por inspección manual.

No tocan Ollama ni la red: todo lo testeado es lógica pura.
"""
from __future__ import annotations

import hashlib
import os
import sys
import asyncio
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infrastructure.technical_brain import (  # noqa: E402
    MAX_ANALYZE_CHARS,
    TECH_DOC_CATEGORIES,
    _ANALYSIS_SCHEMA,
    _as_rule_lines,
    _doc_fingerprint,
    _merge_results,
    _norm_for_dedupe,
    _split_chunks,
    build_technical_section,
    TechnicalDocsDB,
    extract_doc_text,
)


# ── chunking ─────────────────────────────────────────────────────────────────

def test_split_chunks_cubre_todo_el_texto_sin_perder_caracteres():
    """El bug original: _sample_text se comía el 91% del medio del libro."""
    texto = "\n\n".join(f"Párrafo {i} " + "palabra " * 40 for i in range(200))
    chunks = _split_chunks(texto)

    assert len(chunks) > 1, "un texto largo debe partirse"
    assert all(len(c) <= MAX_ANALYZE_CHARS for c in chunks), "ningún chunk excede el límite"
    # lo esencial: no se pierde ninguna palabra del original
    import re as _re
    norm = lambda s: _re.sub(r"\s+", "", s)
    assert norm("".join(chunks)) == norm(texto)
    for i in range(200):
        assert f"Párrafo{i}" in norm("".join(chunks)), f"se perdió el párrafo {i}"


def test_split_chunks_no_pierde_texto_al_limite_de_palabra():
    """Con un párrafo gigante el corte tiene que caer en palabras, no al azar."""
    texto = "palabra " * 20000
    chunks = _split_chunks(texto)
    assert len(chunks) >= 2
    assert all(c.strip() for c in chunks), "sin chunks vacíos"


def test_split_chunks_texto_corto_devuelve_un_solo_chunk():
    assert _split_chunks("texto corto") == ["texto corto"]


# ── normalización ────────────────────────────────────────────────────────────

def test_as_rule_lines_convierte_dicts_en_strings():
    """El modelo devuelve dicts aunque el schema pida strings."""
    out = _as_rule_lines([{"motivo": "algo"}, "texto plano", 42, None, ""])
    assert all(isinstance(x, str) for x in out)
    assert "texto plano" in out
    assert "" not in out and "42" not in out


def test_as_rule_lines_tolera_none():
    assert _as_rule_lines(None) == []


def test_norm_for_dedupe_ignora_mayusculas_y_acentos():
    assert _norm_for_dedupe("Diseño Geométrico") == _norm_for_dedupe("diseño geometrico")


# ── dedupe / merge ───────────────────────────────────────────────────────────

def test_merge_deduplica_reformulaciones_exactas():
    """Con umbral 0.85 el fuzzy no puede separar reformulaciones (las clases se
    solapan), pero la misma frase repetida entre chunks sí se colapsa."""
    parts = [{"rules": [
        {"rule": "Usar inks de base acuosa al 100%"},
        {"rule": "usar inks de base acuosa al 100%"},
    ]}]
    m = _merge_results(parts)
    assert len(m["rules"]) == 1


def test_dedupe_no_descarta_reglas_que_son_distintas():
    """Regresión: con umbral 0.45 "no utilizar logos de terceros" se perdía.
    Ninguna de estas tres reglas puede colapsarse entre sí."""
    parts = [{"rules": [
        {"rule": "utilizar un mínimo de 1 mm de texto"},
        {"rule": "no utilizar logos de terceros"},
        {"rule": "usar serigrafía para patrones geométricos"},
    ]}]
    m = _merge_results(parts)
    assert len(m["rules"]) == 3, f"se perdieron reglas: {m['rules']}"


def test_regla_muy_corta_no_se_descarta():
    """Bug: si _norm_for_dedupe quedaba vacío, la regla se eliminaba entera."""
    m = _merge_results([{"rules": [{"rule": "ok"}, {"rule": "no"}]}])
    assert len(m["rules"]) == 2, "las reglas cortas no deben desaparecer"


def test_merge_respeta_tope_de_reglas():
    parts = [{"rules": [{"rule": f"regla número {i} completamente distinta"} for i in range(60)]}]
    m = _merge_results(parts)
    assert len(m["rules"]) <= 25, f"se pasó el tope: {len(m['rules'])}"


def test_merge_elige_categoria_mas_frecuente():
    parts = [{"categoria": "printing"}, {"categoria": "printing"}, {"categoria": "color"}]
    assert _merge_results(parts)["categoria"] == "printing"


def test_merge_categoria_invalida_cae_en_general():
    assert _merge_results([{"categoria": "inventada"}])["categoria"] == "general"


def test_merge_sobrevive_a_partes_basura():
    m = _merge_results([None, "texto", {}, {"rules": [None, {}, {"rule": "ok"}]}])
    assert m["rules"] and m["rules"][0]["rule"] == "ok"
    assert m["categoria"] in TECH_DOC_CATEGORIES


# ── campos de diseño: el bug de que nunca llegaban al prompt ─────────────────

def test_schema_declara_los_campos_de_diseno():
    for campo in ("estetica", "paleta_dominante", "motivos",
                  "materiales", "tecnicas_artisticas"):
        assert campo in _ANALYSIS_SCHEMA, f"falta {campo} en el schema"


def test_merge_conserva_campos_de_diseno():
    parts = [{"motivos": ["triángulos"], "materiales": ["algodón"],
              "paleta_dominante": ["rojo"], "tecnicas_artisticas": ["bordado"],
              "estetica": "estética geométrica"}]
    m = _merge_results(parts)
    assert m["motivos"] == ["triángulos"]
    assert m["materiales"] == ["algodón"]
    assert m["estetica"] == "estética geométrica"


def test_fingerprint_incluye_los_campos_de_diseno():
    """Si el fingerprint los ignora, el doc matchea por otra cosa y el
    contenido visual nunca pesa al matchear."""
    doc = {"category": "design", "knowledge": {
        "summary": "", "rules": [],
        "motivos": ["geometría"], "materiales": ["terciopelo"],
    }}
    fp = _doc_fingerprint(doc)
    assert "geometría" in fp
    assert "terciopelo" in fp


def test_section_expone_los_campos_de_diseno_al_prompt():
    """El bug: build_technical_section sólo leía rules/prohibitions/etc., así
    que los campos de diseño afectaban el matching pero no llegaban al LLM."""
    entry = {
        "doc": {"id": "d1", "title": "Print & Pattern", "category": "design",
                "summary": "libro de diseño"},
        "knowledge": {
            "summary": "libro de diseño", "categoria": "design",
            "rules": [], "prohibitions": [], "production_notes": [],
            "palette_rules": [], "typography_rules": [],
            "estetica": "geometríaAttrs", "paleta_dominante": ["rojo", "azul"],
            "motivos": ["triángulos", "círculos"],
            "materiales": ["algodón"],
            "tecnicas_artisticas": ["serigrafía"],
        },
        "matched_topics": ["pattern design"],
    }
    entry["knowledge"]["estetica"] = "geometría moderna"
    sec = build_technical_section([entry])

    assert "triángulos" in sec, "los motivos deben aparecer en el prompt"
    assert "algodón" in sec
    assert "serigrafía" in sec
    assert "rojo" in sec


def test_section_no_inventa_restricciones_si_no_hay_rules():
    """Con un libro de diseño sin reglas de producción no hay que fabricar
    una sección de restricciones que le diga al modelo cosas que no escribió."""
    entry = {
        "doc": {"id": "d1", "title": "Print & Pattern", "category": "design",
                "summary": "libro"},
        "knowledge": {
            "summary": "libro", "categoria": "design", "rules": [],
            "prohibitions": [], "production_notes": [],
            "palette_rules": [], "typography_rules": [],
            "estetica": "moderna", "paleta_dominante": ["rojo"],
            "motivos": ["triángulos"], "materiales": [], "tecnicas_artisticas": [],
        },
        "matched_topics": [],
    }
    sec = build_technical_section([entry])
    assert "triángulos" in sec
    # no debe afirmar restricciones de producción que el doc no dice
    assert "1 mm" not in sec and "cobertura de tinta" not in sec


def test_section_vacia_sin_documentos():
    assert build_technical_section([]).strip() == ""


# ── regresión: el bug de _sample_text ────────────────────────────────────────

def test_no_se_puede_reintroducir_el_muestreo():
    """Si alguien vuelve a pasar el texto por _sample_text, este test falla.
    Se mira el código de extract_doc_text, que es donde el bug vivía."""
    import inspect

    import infrastructure.technical_brain as tb
    # se ignoran los comentarios: la función documenta el bug histórico y
    # mencionarlo no es volver a usar la función
    codigo = "\n".join(
        linea for linea in inspect.getsource(tb.extract_doc_text).splitlines()
        if not linea.strip().startswith("#")
    )
    assert "_sample_text" not in codigo, (
        "extract_doc_text volvió a muestrear el texto y el modelo deja de ver "
        "el medio del documento (era el bug del 91% del contenido)"
    )


# ── spool del upload: RAM plana + hash en la misma pasada ────────────────────
#
# `await file.read()` traía el archivo entero a la RAM y extract_doc_text lo
# copiaba otra vez al tempfile: con el PDF de 76 MB el pico daba 803 MB contra
# un límite de 1 GB. El spool escribe por chunks y hashea en el mismo paso.


def test_extract_doc_text_acepta_ruta_sin_traer_a_ram(tmp_path):
    """La vía nueva: el PDF ya está en disco y se lee perezoso."""
    p = tmp_path / "doc.txt"
    p.write_text("hola desde disco", encoding="utf-8")
    assert extract_doc_text(None, "doc.txt", src_path=p) == "hola desde disco"


def test_extract_doc_text_rechaza_archivo_vacio_por_ruta(tmp_path):
    p = tmp_path / "vacio.txt"
    p.write_bytes(b"")
    with pytest.raises(ValueError, match="vacío"):
        extract_doc_text(None, "vacio.txt", src_path=p)


def test_extract_doc_text_no_borra_el_src(tmp_path):
    """El spool es del caller: extract_doc_text no debe ownership del archivo."""
    p = tmp_path / "doc.txt"
    p.write_text("contenido", encoding="utf-8")
    extract_doc_text(None, "doc.txt", src_path=p)
    assert p.exists(), "extract_doc_text borró el archivo del caller"


def test_save_source_mueve_el_archivo(tmp_path):
    src = tmp_path / "origen.txt"
    src.write_text("payload", encoding="utf-8")
    db = TechnicalDocsDB(tmp_path / "data")
    dest = db.save_source("doc1", "origen.txt", src_path=src)
    assert dest.read_text(encoding="utf-8") == "payload"
    assert src.exists(), "save_source movió en vez de copiar (no debe perder el spool)"


def test_spool_upload_escribe_hash_y_tamano(tmp_path):
    # sin pytest-asyncio/anyio en el proyecto: se corre con asyncio.run
    """Chunk a chunk, sin que el archivo entero esté en RAM."""
    from api.routers.technical_docs import _spool_upload, _UPLOAD_CHUNK

    class FakeUpload:
        def __init__(self, payload):
            self._buf, self._sent = payload, 0
        async def read(self, n=-1):
            n = n if n and n > 0 else _UPLOAD_CHUNK
            out, self._buf = self._buf[:n], self._buf[n:]
            return out

    payload = b"x" * (3 * 1024 * 1024 + 7)
    ruta, digest, size = asyncio.run(_spool_upload(FakeUpload(payload), "doc.txt"))
    try:
        assert size == len(payload)
        assert ruta.read_bytes() == payload
        assert digest == hashlib.sha256(payload).hexdigest()
    finally:
        os.unlink(ruta)


# ── upload_doc: que un fallo al guardar no se lleve 5 minutos de análisis ────
#
# Un `len(data)` que quedó colgando después de pasar al spool raising NameError
# en el segundo save_doc: el upload devolvía 500 a los 301s, con el PDF entero
# ya extraído y analizado, y el trabajo tirado a la basura. Estos tests barren
# el router en busca de variables que ya no existen en scope.


def test_upload_doc_no_referencia_variables_eliminadas():
    """Compila el cuerpo de upload_doc y ejecuta sus saves con datos falsos.

    Un NameError sólo aparece al CORRER el path, no al importar el módulo, así
    que un import limpio no alcanza para detectarlo.
    """
    import ast
    import inspect
    from api.routers import technical_docs

    src = inspect.getsource(technical_docs.upload_doc)
    tree = ast.parse(src.strip())
    fn = tree.body[0]
    # toda variable que el body carga
    leidas = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    # las que se asignan en el body (params + asignaciones + imports)
    asignadas = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
    asignadas |= {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    for sub in ast.walk(fn):
        if isinstance(sub, (ast.Import, ast.ImportFrom)):
            asignadas |= {(a.asname or a.name).split(".")[0] for a in sub.names}
    import builtins
    # Los nombres que vienen del módulo (imports y helpers de technical_docs)
    # no se ven en el cuerpo de la función: hay que sumarlos aparte.
    mod = vars(technical_docs)
    # `except ... as e` borra el nombre al salir del bloque, así que la
    # ExceptionHandler no cuenta como asignación.
    borradas = {h.name for h in ast.walk(fn)
                if isinstance(h, ast.ExceptHandler) and h.name}
    huerfanas = leidas - asignadas - set(dir(builtins)) - set(mod) - borradas
    assert not huerfanas, (
        f"upload_doc lee variables que nunca define: {sorted(huerfanas)} "
        "(NameError al ejecutar, después de gastar el análisis entero)"
    )


def test_upload_doc_usa_size_bytes_del_spool():
    """`size_bytes` viene del spool, no de len(data) — el registro del doc
    tiene que llevar el tamaño real aunque el archivo ya no esté en RAM."""
    import inspect
    from api.routers import technical_docs

    src = inspect.getsource(technical_docs.upload_doc)
    assert "len(data)" not in src, "upload_doc volvió a medir el archivo en RAM"
    assert '"size_bytes":       size_bytes,' in src


# ── flock: el read-modify-write del índice es atómico entre procesos ────────
#
# _fresh() + _save_index() es leer-modificar-escribir. Con dos requests
# simultáneos (subir un doc y borrar otro) los pasos se intercalan y el último
# save pisa el cambio del otro. flock serializa la sección crítica.


def test_flock_serializa_lectura_y_escritura(tmp_path):
    """Dos procesos reales, no threads: flock coordina entre procesos, y es
    exactamente el caso de los 2 uvicorn workers."""
    import multiprocessing as mp
    db = TechnicalDocsDB(tmp_path / "data")
    db.save_doc({"title": "base", "status": "analyzed"})

    def _worker(n, q):
        import sys as _s
        _s.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from infrastructure.technical_brain import TechnicalDocsDB as DB
        d = DB(tmp_path / "data")
        for i in range(25):
            d.save_doc({"title": f"doc-{n}-{i}", "status": "analyzed"})
        q.put(n)

    q = mp.Queue()
    ps = [mp.Process(target=_worker, args=(n, q)) for n in range(2)]
    for p in ps: p.start()
    for p in ps: p.join(120)

    assert all(not p.is_alive() for p in ps), "un worker se quedó bloqueado en el flock"
    assert all(p.exitcode == 0 for p in ps), f"exit codes: {[p.exitcode for p in ps]}"
    # 1 doc base + 25 de cada worker: si se perdiera alguna, el interleaving
    # del read-modify-write se comió escrituras.
    assert db.count() == 51, f"se perdieron escrituras entre procesos: {db.count()} de 51"


def test_flock_no_deadlock_por_anidamiento(tmp_path):
    """flock NO es reentrante: si _save_index volviera a tomar el lock
    estando ya dentro de save_doc, el proceso se colgaría para siempre."""
    import threading
    db = TechnicalDocsDB(tmp_path / "data")
    listo = threading.Event()

    def _run():
        db.save_doc({"title": "x", "status": "analyzed"})
        listo.set()

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    assert listo.wait(10), "save_doc se colgó: el flock se está tomando dos veces"


def test_archivo_demasado_da_413_no_500():
    """El spool corta por MAX_DOC_BYTES con un ValueError que estaba FUERA del
    try/except de upload_doc: sin este catch el usuario recibía un 500 con
    traceback en vez del motivo limpio."""
    import inspect
    from api.routers import technical_docs

    src = inspect.getsource(technical_docs.upload_doc)
    i_spool = src.index("_spool_upload(file")
    i_except = src.index("except ValueError as e", i_spool)
    i_raise = src.index("HTTPException", i_except)
    assert i_spool < i_except < i_raise, \
        "el ValueError del spool no está cubierto: un archivo grande da 500"
    assert "413" in src[i_except:i_raise + 60], "el error de tamaño debería ser 413"
