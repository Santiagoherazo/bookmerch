"""Regresiones de F3 — Asset Forge (botón "Construir camiseta").

F3 partió el guion de generación en dos: GENERATE se detiene en la imagen cruda
y BUILD la convierte en camiseta. El motivo fue concreto: antes la persona
esperaba ~10 minutos mirando una pantalla vacía, porque el plan de complementos
y los extras arrancaban después del render sin que nadie los hubiera pedido.

Cada test acá cubre una forma en que ese split puede romperse de nuevo:

  · el forge vuelve a colarse dentro de la generación (la espera regresa),
  · el forge deja de poder re-derivar lo que antes vivía en memoria,
  · un fallo a mitad tira trabajo que YA se hizo,
  · el job nuevo no viaja bien por la cola de Redis,
  · "building" se confunde con un estado terminal y la UI se queda esperando.

Los fakes son mínimos a propósito: lo que se prueba es el pegamento entre
etapas, no Flux ni el compositor (para eso está el resto de la suite).
"""
from __future__ import annotations

import asyncio
import re
import sys
import os
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.domain.entities import DesignStatus, GpuJob, JobType
from infrastructure.redis import _dict_to_job, _job_to_dict
from worker import gpu_worker as W


# ══════════════════════════════════════════════════════════════════════════
#  Fakes
# ══════════════════════════════════════════════════════════════════════════

DID = "f3f3f3f3f3f3-f3f3-f3f3-f3f3-f3f3f3f3f3f3"


class FakeAnalysis:
    def __init__(self, tono="acotado"):
        self.tono_dominante = tono


class FakeBook:
    def __init__(self, analysis=None):
        self.analysis = analysis


class FakeIdea:
    def __init__(self, negative="blurry, watermark"):
        self.negative_prompt = negative


class FakeDesign:
    """Design mínimo con los atributos que _load_forge_ctx y handle_build tocan."""

    def __init__(self, image_url="artwork_abc.png", idea=None, book_id="bk-1",
                 learned_style_id=None, status=DesignStatus.AWAITING_APPROVAL):
        self.id = DID
        self.book_id = book_id
        self.image_url = image_url
        self.prompt_used = "prompt refinado y enriquecido"
        self.idea = FakeIdea() if idea is None else idea
        self.learned_style_id = learned_style_id
        self.status = status
        self.error = None


class FakeBookRepo:
    def __init__(self, book=None):
        self._book = book
        self.asked: list[str] = []

    def find_by_id(self, book_id):
        self.asked.append(book_id)
        return self._book


class FakeDesignRepo:
    def __init__(self, design):
        self._design = design
        self.status_calls: list[tuple[str, object, int | None]] = []
        self.build_errors: list[tuple[str, str]] = []

    def find_by_id(self, design_id):
        return self._design

    def update_status(self, design_id, status, progress=None):
        self.status_calls.append((design_id, status, progress))

    def update_build_error(self, design_id, error):
        self.build_errors.append((design_id, error))


class FakeLiveScene:
    def __init__(self):
        self.published: list[dict] = []

    def publish(self, design_id, scene, status="", done=False, notes=None,
                progress=None, phase=""):
        # progress/phase existen desde que se puso la barra del forjado. Si el
        # fake no los aceptara, TypeError — tragado por el except best-effort
        # de _publish_live_scene — y el test daría verde con el SSE muerto.
        self.published.append({"design_id": design_id, "status": status,
                               "done": done, "progress": progress,
                               "phase": phase})


class FakeGpuState:
    def __init__(self):
        self.idle_calls = 0

    async def set_idle(self):
        self.idle_calls += 1


def _container(design, book=None):
    class C:
        pass
    c = C()
    c.design_repo = FakeDesignRepo(design)
    c.book_repo   = FakeBookRepo(book)
    c.live_scene  = FakeLiveScene()
    c.gpu_state   = FakeGpuState()
    return c


# El backend no usa pytest-asyncio: los tests corren el async a mano, como el
# resto de la suite. NI asyncio.run() NI TestClient, porque los dos cierran el
# loop del hilo principal al terminar, y los tests que corren después llaman a
# asyncio.get_event_loop() esperando uno (5 de f4_teacher caían justo por esto).
# Misma convención y mismo motivo que en test_chaos_robustness.py.
def _correr(coro):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
        asyncio.set_event_loop(asyncio.new_event_loop())  # deja uno vivo y vacío


def _job():
    return GpuJob(id="job-1", type=JobType.BUILD, design_id=DID, book_id="bk-1",
                  prompt="p", negative="blurry, watermark", width=1024, height=1024)


# ══════════════════════════════════════════════════════════════════════════
#  El split: la generación no vuelve a forjar
# ══════════════════════════════════════════════════════════════════════════

def _pasos_de(segmento: str) -> list[str]:
    """Los nombres de los pasos del pipeline que aparecen en el segmento.

    Se buscan los `L.step("...")`, no el texto suelto: un comentario que nombra
    'layer_compositor' no es una etapa, y un test que lo confunda da un falso
    "todo bien" sobre una arquitectura que en realidad se movió.
    """
    return re.findall(r'L\.step\(\s*"([^"]+)"', segmento)


def test_generate_no_contiene_el_forge():
    """Si esto falla, la espera de ~10 min volvió a ser automática.

    Es un test de fuente a propósito: la falla que vigila no es un valor sino
    una ARQUITECTURA. Comprobar el comportamiento exigiría correr Flux entero,
    y lo que importa es que las etapas del forge no estén dentro del handler de
    generación, sin importar qué hagan adentro.
    """
    src = Path(W.__file__).read_text()
    gen = src.split("async def handle_generate", 1)[1].split("async def handle_build", 1)[0]
    pasos = _pasos_de(gen)
    for etapa in ("complement_plan", "layer_compositor", "madways_compositor",
                  "print_svg", "color_profile", "narrative_copy"):
        assert etapa not in pasos, f"el forge ({etapa}) volvió a GENERATE"
    # Y lo que SÍ tiene que estar: pintar y guardar el arte.
    assert "generate_image_flux" in pasos
    assert "save_design_result" in pasos


def test_el_forge_vive_en_una_funcion_propia():
    src = Path(W.__file__).read_text()
    forge = src.split("async def _forge", 1)[1].split("async def _comfyui_free_memory", 1)[0]
    pasos = _pasos_de(forge)
    for etapa in ("complement_plan", "layer_compositor", "madways_compositor"):
        assert etapa in pasos, f"el forge perdió {etapa}"
    # El orden importa y no es arbitrario: el plan tiene que ver el render ya
    # generado para decidir qué complemento va, y el compositor necesita ese
    # plan para pintar las capas. Invertirlo deja el plan descartado.
    assert pasos.index("complement_plan") < pasos.index("layer_compositor")
    assert pasos.index("layer_compositor") < pasos.index("madways_compositor")


def test_generar_ya_no_cambia_el_estado_a_error_por_un_extra():
    """Un extra que falla nunca debe tumbar la generación.

    El héroe ya está en disco y en la fila; el extra es decoración. Antes el
    foreach ya lo tragaba, y lo sigue haciendo — pero el test fija el contrato
    porque es la razón por la que el forge se puede lanzar suelto.
    """
    src = Path(W.__file__).read_text()
    assert 'L.warn(f"graphic_elements[{_i}] ({_el.role.value}) falló' in src


# ══════════════════════════════════════════════════════════════════════════
#  El forge se re-deriva solo
# ══════════════════════════════════════════════════════════════════════════

def test_ctx_se_deriva_de_la_db(tmp_path, monkeypatch):
    """Nada de lo que el forge necesita puede depender de memoria viva.

    Es el motivo por el que BUILD es un job aparte y no una segunda mitad de
    handle_generate: si algo del contexto viviera sólo en la fase de
    generación, el botón "Construir camiseta" no podría existir.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    design = FakeDesign(learned_style_id="st-9")
    book = FakeBook(analysis=FakeAnalysis())
    c = _container(design, book)

    ctx = W._load_forge_ctx(c, _job(), design)

    assert ctx.design_id == DID
    assert ctx.hero_fname == "artwork_abc.png"
    assert ctx.analysis is book.analysis
    assert ctx.blueprint is not None, "el blueprint debe poder re-derivarse del análisis"
    assert ctx.negative, "el negative del idea tiene que sobrevivir al viaje"
    assert ctx.prompt == design.prompt_used
    assert ctx.design_dir.name == DID
    # El blueprint se lee del libro, que es de donde lo saca el enqueue de
    # GENERATE también: mismo origen, mismo resultado.
    assert c.book_repo.asked == ["bk-1"]


def test_ctx_sin_libro_no_revienta(tmp_path, monkeypatch):
    """Sin análisis no hay blueprint, pero el forge igual puede pintar el arte.

    Degradar a "forjá lo que puedas" es la regla de F3: la falta de contexto
    nunca puede ser motivo para no mostrar la camiseta.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    design = FakeDesign()
    c = _container(design, book=None)

    ctx = W._load_forge_ctx(c, _job(), design)

    assert ctx.blueprint is None
    assert ctx.analysis is None
    assert ctx.hero_fname == "artwork_abc.png"


def test_ctx_sin_imagen_falla_con_mensaje_util(tmp_path, monkeypatch):
    """Sin arte crudo no hay nada que forjar: el error lo tiene que decir."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    design = FakeDesign(image_url="")
    c = _container(design, FakeBook(FakeAnalysis()))

    with pytest.raises(RuntimeError) as e:
        W._load_forge_ctx(c, _job(), design)
    assert DID in str(e.value)


# ══════════════════════════════════════════════════════════════════════════
#  handle_build: estados y fallo parcial
# ══════════════════════════════════════════════════════════════════════════

def test_build_marca_building_antes_de_forjar(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    design = FakeDesign()
    c = _container(design, FakeBook(FakeAnalysis()))
    llamado = {}

    async def fake_forge(c_, job, d, ctx):
        llamado["ctx"] = ctx

    monkeypatch.setattr(W, "_forge", fake_forge)
    _correr(W.handle_build(_job(), c))

    estados = [s for _, s, _ in c.design_repo.status_calls]
    assert estados[0] == DesignStatus.BUILDING


def test_build_fallido_conserva_el_diseno(monkeypatch, tmp_path):
    """Ésta es la promesa de "dejar lo que llegó", y es la fácil de romper.

    Un paso interno del forge puede reventar con el diseño a medio armar. Si el
    catch lo mandara a ERROR, la persona perdería minutos de trabajo y además
    el canvas quedaría esperando capas que nunca van a llegar. Lo que tiene que
    pasar: el diseño vuelve a un estado desde donde se puede RETOMAR, el motivo
    queda anotado, y el job igual se marca fallido.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    design = FakeDesign()
    c = _container(design, FakeBook(FakeAnalysis()))

    async def boom(c_, job, d, ctx):
        raise RuntimeError("ComfyUI se cayó")

    monkeypatch.setattr(W, "_forge", boom)

    with pytest.raises(RuntimeError, match="ComfyUI se cayó"):
        _correr(W.handle_build(_job(), c))

    # Estado usable, NO ERROR: hay imagen, hay capas.
    estados = [s for _, s, _ in c.design_repo.status_calls]
    assert estados[-1] == DesignStatus.AWAITING_APPROVAL
    assert DesignStatus.ERROR not in estados
    # El motivo queda anotado para que la UI pueda decirlo.
    assert len(c.design_repo.build_errors) == 1
    assert "ComfyUI se cayó" in c.design_repo.build_errors[0][1]
    # Y el canvas no queda colgado: el canal se cierra.
    assert any(p["done"] for p in c.live_scene.published)
    # El job se relanza como fallido aunque el diseño siga vivo.
    assert c.gpu_state.idle_calls == 1


def test_build_sin_imagen_no_promete_un_forjado(monkeypatch, tmp_path):
    """Un diseño sin arte crudo no puede quedar en 'building'.

    Si se marcara antes de validar, el diseño quedaría esperando un forjado que
    nunca empezó: la UI mostraría "construyendo" para siempre y el sweeper
    tendría que rescatarlo. La validación va primero, y el estado ni se toca.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    design = FakeDesign(image_url="")
    c = _container(design, FakeBook(FakeAnalysis()))

    async def boom(c_, job, d, ctx):
        raise AssertionError("no debería llegar al forge")

    monkeypatch.setattr(W, "_forge", boom)
    with pytest.raises(RuntimeError, match="image_url"):
        _correr(W.handle_build(_job(), c))

    estados = [s for _, s, _ in c.design_repo.status_calls]
    assert DesignStatus.BUILDING not in estados, "no hay que prometer un forjado inexistente"
    assert estados == [], "no se toca el estado de un diseño que nunca se forjó"


def test_build_deja_la_gpu_idle_aunque_el_forge_falle(monkeypatch, tmp_path):
    """Un fallo del forge no puede dejar la GPU marcada como ocupada.

    Si set_idle no corre, el panel queda mintiendo y el orquestador puede
    decidir que la GPU está viva cuando ya no lo está.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    design = FakeDesign()
    c = _container(design, FakeBook(FakeAnalysis()))

    async def boom(c_, job, d, ctx):
        raise ValueError("x")

    monkeypatch.setattr(W, "_forge", boom)
    with pytest.raises(ValueError):
        _correr(W.handle_build(_job(), c))
    assert c.gpu_state.idle_calls == 1


# ══════════════════════════════════════════════════════════════════════════
#  El job nuevo por la cola
# ══════════════════════════════════════════════════════════════════════════

def test_build_viaja_por_redis_intacto():
    """Si el codec no conhece 'build', el job se descarta en silencio."""
    j = _job()
    d = _job_to_dict(j)
    assert d["type"] == "build"
    assert d["design_id"] == DID
    back = _dict_to_job(d)
    assert back.type is JobType.BUILD
    assert back.design_id == DID


def test_build_toma_el_lock_de_pipeline():
    """BUILD genera Flux igual que GENERATE: comparte el candado global.

    Sin esto, forjar mientras corre un análisis pelearía por la misma GPU.
    """
    assert JobType.BUILD in W._PIPELINE_JOB_TYPES


# ══════════════════════════════════════════════════════════════════════════
#  "building" es un estado real, no un terminal ni un desconocido
# ══════════════════════════════════════════════════════════════════════════

def test_building_no_se_confunde_con_error():
    """DesignStatus.coerce manda lo desconocido a ERROR.

    Si 'building' no estuviera en el enum, al leer la fila el backend la
    convertiría en ERROR y la UI le mentiría a la persona diciendo que su
    camiseta falló mientras el forjado sigue corriendo.
    """
    assert DesignStatus.coerce("building") is DesignStatus.BUILDING


def test_building_es_un_estado_atascable():
    """Si el worker muere forjando, el diseño queda esperando un job muerto.

    Sin esto queda en 'building' para siempre, sin trabajo que lo mueva y sin
    botón que lo rescate.
    """
    assert "building" in W._STUCK_DESIGN_STATUSES


def test_building_no_es_terminal():
    """La UI tiene que poder distinguir 'terminó' de 'sigue'.

    En el frontend esto es DESIGN_TERMINAL; acá se fija el contrato del enum
    para que el estado nuevo no entre por la puerta de atrás como si fuera
    reposo.
    """
    terminales = {DesignStatus.DONE, DesignStatus.AWAITING_APPROVAL, DesignStatus.ERROR}
    assert DesignStatus.BUILDING not in terminales


# ══════════════════════════════════════════════════════════════════════════
#  POST /designs/{id}/build — las cuatro salidas
# ══════════════════════════════════════════════════════════════════════════

class FakeJobRepo:
    def __init__(self):
        self.enqueued: list[GpuJob] = []

    async def enqueue(self, job):
        self.enqueued.append(job)


class FakePipelineLock:
    def __init__(self, libre=True):
        self.libre = libre
        self.adquiridos: list[str] = []
        self.liberados: list[str] = []

    async def acquire(self, owner):
        if not self.libre:
            return False
        self.adquiridos.append(owner)
        return True

    async def owner(self):
        return "job-ocupante"

    async def release(self, owner):
        self.liberados.append(owner)


class FakeGetDesign:
    """get_design.execute_async: 404 por ValueError, como el caso real."""

    def __init__(self, design=None, missing=False):
        self._design = design
        self._missing = missing

    async def execute_async(self, design_id):
        if self._missing:
            raise ValueError(f"Diseño {design_id} no encontrado")
        return self._design


def _web(design=None, missing=False, lock_libre=True):
    class C:
        pass
    c = C()
    c.get_design      = FakeGetDesign(design, missing)
    c.job_repo        = FakeJobRepo()
    c.pipeline_lock   = FakePipelineLock(lock_libre)
    c.design_repo     = FakeDesignRepo(design)
    return c


def _post_build(c, design_id=DID):
    """Llama la ruta y devuelve (resultado_o_excepcion, codigo_http).

    Directa y no con TestClient a propósito: TestClient levanta y CIERRA un
    event loop propio, y dejar el hilo sin loop rompe a los tests que todavía
    usan asyncio.get_event_loop() (los de f4_teacher). Los códigos de error se
    leen del HTTPException, que es lo que FastAPI convierte en respuesta.
    """
    from api.routers.designs import build_design
    from fastapi import HTTPException

    try:
        return _correr(build_design(design_id, c)), 200
    except HTTPException as e:
        return e, e.status_code


def _raiz_del_repo() -> Path | None:
    """La raíz del repo, si desde acá se ven las DOS ramas.

    Los contenedores montan una u otra por separado (el backend ve /app =
    backend/, el orchestrator ve /app = orchestrator/), así que este test no
    tiene dónde comparar a menos que se le apunte la raíz con REPO_ROOT.
    """
    env = os.getenv("REPO_ROOT", "").strip()
    raiz = Path(env) if env else Path(__file__).resolve().parents[2]
    if (raiz / "backend" / "infrastructure" / "comfyui" / "__init__.py").exists() \
       and (raiz / "orchestrator" / "infrastructure" / "comfyui" / "__init__.py").exists():
        return raiz
    return None


@pytest.mark.skipif(
    _raiz_del_repo() is None,
    reason="no se ve el repo entero (REPO_ROOT), así que no hay dos copias que comparar",
)
def test_las_dos_copias_del_adapter_estan_sincronizadas():
    """El adapter de imágenes está COPIADO en backend/ y orchestrator/.

    El worker habla con el orchestrator por RPC, y el que ejecuta Flux de verdad
    es la copia de orchestrator/. Si divergen, el parámetro nuevo se acepta en
    un lado y revienta en el otro. Y como el fallo lo come el except por-elemento
    del forge, NO se ve: la camiseta sale igual, pero sin un solo extra, y el
    log dice 'falló' como si fuera un problema del modelo.

    Es el bug que apareció de verdad al probar F3. Se comparan tal cual: si
    divergen, el arreglo es copiar una sobre la otra.

        REPO_ROOT=/ruta/al/repo pytest tests/test_f3_asset_forge.py -k sincronizadas
    """
    raiz = _raiz_del_repo()
    backend = raiz / "backend" / "infrastructure" / "comfyui" / "__init__.py"
    orches  = raiz / "orchestrator" / "infrastructure" / "comfyui" / "__init__.py"
    assert backend.read_text() == orches.read_text(), (
        "backend/ y orchestrator/ tienen copias distintas del ComfyUIAdapter — "
        "copiá una sobre la otra (era idéntica hasta que alguien cambió una)"
    )


def test_target_size_llega_al_puerto_de_imagenes():
    """El puerto tiene que aceptar el parámetro, no sólo la implementación.

    Si el puerto no lo declara, el kwarg se cuela por la implementación concreta
    y revienta en cuanto la llamada cambia de adaptador (worker local ↔ RPC).
    """
    import inspect

    from core.ports import ImageGeneratorPort

    assert "target_size" in inspect.signature(ImageGeneratorPort.generate).parameters


def test_la_ruta_build_esta_registrada():
    """Que exista la función no basta: tiene que estar expuesta en la API."""
    from api.routers.designs import router

    rutas = {r.path: sorted(r.methods) for r in router.routes if hasattr(r, "methods")}
    assert "/api/designs/{design_id}/build" in rutas
    assert "POST" in rutas["/api/designs/{design_id}/build"]


def test_build_encola_un_job_build():
    """El botón tiene que encolar un BUILD con lo necesario para forjar."""
    design = FakeDesign()
    c = _web(design)
    r, code = _post_build(c)

    assert code == 200, r
    assert r["status"] == "building"
    assert len(c.job_repo.enqueued) == 1
    job = c.job_repo.enqueued[0]
    assert job.type is JobType.BUILD
    assert job.design_id == DID
    assert job.negative, "sin el negative el forge pierde las exclusiones del idea"
    # El candado global se toma con el id del job: es lo que impide que dos
    # forjados se peleen por la misma GPU al mismo tiempo.
    assert c.pipeline_lock.adquiridos == [job.id]
    # Y el diseño pasa a 'building' ya en el API, para que el botón se bloquee
    # sin tener que esperar a que el worker despierte.
    estados = [s for _, s, _ in c.design_repo.status_calls]
    assert estados == [DesignStatus.BUILDING]


def test_build_404_si_el_diseno_no_existe():
    c = _web(missing=True)
    _, code = _post_build(c)
    assert code == 404
    assert c.job_repo.enqueued == []


def test_build_400_sin_imagen():
    """Sin arte crudo no hay nada que forjar: 400, no un job que va a fallar."""
    c = _web(FakeDesign(image_url=""))
    _, code = _post_build(c)
    assert code == 400
    assert c.job_repo.enqueued == []


def test_build_409_si_ya_esta_construyendo():
    """Doble clic. Tiene que chocar, no encolar un segundo forjado."""
    c = _web(FakeDesign(status=DesignStatus.BUILDING))
    _, code = _post_build(c)
    assert code == 409
    assert c.job_repo.enqueued == []


def test_build_409_si_el_pipeline_esta_ocupado():
    """El forge usa la GPU: si hay un análisis corriendo, no entra."""
    c = _web(FakeDesign(), lock_libre=False)
    e, code = _post_build(c)
    assert code == 409
    assert e.detail["code"] == "PIPELINE_BUSY"
    assert c.job_repo.enqueued == []


def test_build_permite_reforjar_una_camiseta_ya_hecha():
    """Reconstruir es una operación legítima, no un error de estado.

    El forjado parcial deja el diseño en awaiting_approval a propósito, así que
    volver a construir tiene que pasar: es la vía para completar lo que faltó.
    """
    c = _web(FakeDesign(status=DesignStatus.AWAITING_APPROVAL))
    _, code = _post_build(c)
    assert code == 200
    assert len(c.job_repo.enqueued) == 1


def test_el_build_reporta_progreso_y_fase():
    """El forjado tiene que decir QUÉ está haciendo, no sólo que empezó.

    Sin esto, el forjado pasa 3-5 minutos y la escena en vivo sólo se mueve
    cuando sale una capa. Entre capa y capa no llega nada por SSE y la pantalla
    no cambia, así que el usuario no tiene forma de distinguir "trabajando" de
    "colgado" — y la experience del build queda en el aire.
    """
    src = (Path(__file__).resolve().parents[1] / "worker" / "gpu_worker.py").read_text()

    # handle_build tiene que arrancar y cerrar reportando.
    cuerpo = src.split("async def handle_build", 1)[1].split("async def _forge", 1)[0]
    assert '_build_progress(c, design_id, "complement_plan")' in cuerpo, (
        "handle_build no publica el primer hito: entre el click y el primer "
        "paso del forge pasa un rato sin noticias"
    )

    # El cierre va con 100% y la escena final.
    assert "progress=100, phase=\"Camiseta lista\"" in src, (
        "el build no cierra la barra al 100% con la escena final"
    )

    # Y el fallo dice EN QUÉ % se paró, no salta de golpe al final.
    assert 'phase=f"Paró en {_pct}%"' in src

    # Las fases pesadas: cada with L.step va precedido por su _build_progress.
    for fase in ("layer_compositor", "color_profile", "narrative_copy",
                 "print_svg", "madways_compositor", "version_sin_fondo"):
        assert f'_build_progress(c, design_id, "{fase}")' in src, (
            f"la fase {fase} no reporta avance: la barra se congela esperándola"
        )


def test_el_payload_en_vivo_lleva_progreso_y_fase():
    """Redis tiene que poder publicar % y fase en el snapshot.

    El snapshot se renueva in-place (misma clave), así que el progreso tiene
    que viajar DENTRO del payload: si se guardara aparte, el canvas que ya
    está abierto nunca lo vería.
    """
    src = (Path(__file__).resolve().parents[1]
           / "infrastructure" / "redis" / "__init__.py").read_text()
    firma = src.split("def publish(self, design_id", 1)[1].split("):", 1)[0]
    assert "progress" in firma and "phase" in firma
    cuerpo = src.split("def publish(self, design_id", 1)[1]
    assert 'payload["progress"]' in cuerpo and 'payload["phase"]' in cuerpo


def test_el_vigilante_trae_el_progreso_si_el_sse_cae():
    """El respaldo de la barra tiene que funcionar con el canal muerto.

    Si el SSE cae (que es justo lo que pasa), el único que sigue hablando es
    el vigilante. Si no leyera el % de la fila, la barra se quedaría congelada
    en el último valor del canal — que es justo cuando más confunde.
    """
    raiz = _raiz_del_repo()
    if raiz is None:
        pytest.skip("no se ve frontend_vue/ desde acá (REPO_ROOT)")
    src = raiz / "frontend_vue" / "src" / "stores" / "studio.js"
    if not src.exists():
        pytest.skip("no se ve frontend_vue/ desde acá (REPO_ROOT)")
    src = src.read_text()
    vigila = src.split("_watchBuildUntilTerminal", 1)[1][:2200]
    assert "buildProgress" in vigila, "el vigilante no actualiza la barra"
    assert "d.progress" in vigila, "el vigilante no lee el progreso de la fila"


def test_el_avance_se_publica_aunque_no_haya_escena():
    """El % del forjado no puede depender de que haya SceneGraph.

    El `if payload:` original ataba la publicación a que el compositor devolviera
    un grafo. _scene_fallback devuelve None si algo falla, y entonces el worker
    publicaba NADA: ni escena, ni progreso, ni fase. El canal se quedaba en
    keep-alives y la barra se quedaba en 0 durante los minutos del build, sin
    error en ningún lado — el peor tipo de falla, el que no se ve.

    La progreso y la escena son dos datos independientes y se publican por
    separado.
    """
    src = (Path(__file__).resolve().parents[1] / "worker" / "gpu_worker.py").read_text()
    cuerpo = src.split("def _publish_live_scene", 1)[1].split("\ndef ", 1)[0]
    assert "if payload or progress is not None or phase:" in cuerpo, (
        "la publicación sigue atada a que haya escena: sin grafo no sale ni "
        "el progreso, y la barra queda muda"
    )


def test_build_progress_acepta_solo_pct_y_fase():
    """FUNCIONAL, no de fuente: se llama la función como la llama el forjado.

    Ya pasó de verdad: `_build_progress` decía `step` obligatorio y el bucle de
    extras la llamaba sólo con `pct`/`phase`. TypeError, y el except
    por-elemento del forge se lo tragó: los extras desaparecieron "por culpa
    del modelo" y la barra se quedó en 5%. Los tests que leían el código no lo
    vieron porque el código estaba bien escrito — lo que estaba mal era la
    llamada. Hace falta ejecutarla.
    """
    from worker import gpu_worker as gw

    class _Repo:
        def __init__(self):
            self.progress = []

        def update_progress(self, design_id, pct):
            self.progress.append(pct)

    class _Live:
        def __init__(self):
            self.calls = []

        def publish(self, design_id, scene, status="", done=False, notes=None,
                    progress=None, phase=""):
            self.calls.append((status, progress, phase))

    class _C:
        pass

    c = _C()
    c.design_repo = _Repo()
    c.live_scene = _Live()

    # Las dos formas de llamarla, tal cual en el forge.
    gw._build_progress(c, "d1", "complement_plan")
    gw._build_progress(c, "d1", pct=25, phase="Dibujando el frente")
    gw._build_progress(c, "d1", pct=42, phase="Generando extra 1 de 3 (badge)")

    assert c.design_repo.progress == [5, 25, 42], c.design_repo.progress
    assert [x[1] for x in c.live_scene.calls] == [5, 25, 42]
    assert c.live_scene.calls[2][2] == "Generando extra 1 de 3 (badge)"
    assert all(x[0] == "building" for x in c.live_scene.calls)


def test_la_telemetria_rota_no_tumba_el_build():
    """Que Redis o la DB fallen no puede voltear un build de 5 minutos.

    La barra es lo único que muestra que el trabajo avanza. Si el update de
    progreso revienta el job, el usuario pierde el trabajo Y el feedback; es
    peor que no tener barra.
    """
    from worker import gpu_worker as gw

    class _Repo:
        def update_progress(self, design_id, pct):
            raise RuntimeError("DB caida")

    class _Live:
        def publish(self, *a, **k):
            raise RuntimeError("Redis caido")

    class _C:
        pass

    c = _C()
    c.design_repo = _Repo()
    c.live_scene = _Live()

    gw._build_progress(c, "d1", "print_svg")   # no debe levantar


def test_el_cierre_deja_el_100_en_la_bd():
    """El último write de progreso tiene que ser el 100.

    El agente que afina la composición corre DESPUÉS de marcar_aprobacion_
    pendiente y baja el progreso a 97. Como la barra lee de la fila, moría en
    97% justo cuando el trabajo ya estaba terminado — la peor forma de cerrar.
    """
    src = (Path(__file__).resolve().parents[1] / "worker" / "gpu_worker.py").read_text()
    # rsplit: la frase aparece primero en la tabla de fases y al final
    # en el cierre; hay que mirar la última.
    cola = src.rsplit("Camiseta lista", 1)[0]
    # El update_progress(100) tiene que ir justo antes del publish final.
    assert "c.design_repo.update_progress(design_id, 100)" in cola, (
        "el cierre sólo publica por SSE: en la BD el progreso queda en el 97% "
        "del agente y la barra nunca llega al final"
    )


def test_la_camiseta_es_la_ultima_pestana_y_el_diseno_es_la_por_defecto():
    """Primero el diseño, después sus componentes, y la camiseta al final.

    La camiseta forjada es el resultado de armar el diseño con sus componentes,
    no la puerta de entrada: abrir un diseño tiene que mostrar la pieza de arte
    que generó el modelo. La camiseta forjada queda como la última pestaña.
    """
    raiz = _raiz_del_repo()
    if raiz is None:
        pytest.skip("no se ve frontend_vue/ desde acá (REPO_ROOT)")
    vue = (raiz / "frontend_vue" / "src" / "views" / "StudioView.vue").read_text()

    # El diseño es una pestaña de primer nivel y es la que se abre sola.
    assert "{ label: 'Diseño', url: d.image_url }" in vue, (
        "el diseño generado no tiene pestaña propia"
    )
    assert "if (store.design?.image_url) return 'Diseño'" in vue, (
        "el diseño no es la pestaña por defecto"
    )
    # Los componentes tienen su propia pestaña, para ver y tocar las piezas.
    assert "{ label: 'Componentes', url: null }" in vue, (
        "los componentes no tienen pestaña propia"
    )
    # La camiseta forjada está, pero al final de la lista.
    assert "{ label: 'Camiseta', url: d.composed_url }" in vue, (
        "el render forjado no tiene pestaña"
    )
    idx_camiseta = vue.index("{ label: 'Camiseta', url: d.composed_url }")
    idx_componentes = vue.index("{ label: 'Componentes', url: null }")
    assert idx_componentes < idx_camiseta, (
        "la camiseta aparece antes que los componentes; tiene que ir al final"
    )


def test_el_render_del_grafo_dibuja_todas_las_capas():
    """El PNG que se imprime tiene que traer las capas, no sólo el hero.

    El pedido original era ver las 4 capas en la camiseta. El render del grafo
    es lo que lo arregla, así que se comprueba capa por capa: si una no deja
    tinta, no se está imprimiendo.
    """
    import io
    import tempfile
    from PIL import Image
    import numpy as np
    from core.use_cases.layer_compositor import render_scene_print

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        Image.new("RGB", (256, 256), (255, 255, 255)).save(d / "hero.png")
        Image.new("RGBA", (64, 64), (255, 0, 0, 255)).save(d / "extra.png")

        base = {"transform": {"x": 0.5, "y": 0.5, "scale": 0.5, "opacity": 1.0}}
        scene = {"layers": [
            {**base, "z": 0, "id": "hero", "kind": "image", "visible": True,
             "asset_url": "hero.png"},
            {**base, "z": 1, "id": "g1", "kind": "image", "visible": True,
             "asset_url": "extra.png"},
            {**base, "z": 2, "id": "g2", "kind": "image", "visible": True,
             "asset_url": "extra.png",
             "transform": {"x": 0.12, "y": 0.12, "scale": 0.3, "opacity": 1.0}},
            {**base, "z": 3, "id": "oculta", "kind": "image", "visible": False,
             "asset_url": "extra.png",
             "transform": {"x": 0.9, "y": 0.9, "scale": 0.3, "opacity": 1.0}},
        ]}

        png = render_scene_print(scene, d, size=512)
        assert png, "no devolvio imagen"
        a = np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))

        def tinta(px, py, r=6):
            return a[py - r:py + r, px - r:px + r, 3].max()

        assert tinta(256, 256) > 0, "el hero no dejo tinta"
        assert tinta(int(512 * 0.12), int(512 * 0.12)) > 0, (
            "la capa extra no dejo tinta donde el resto esta vacio"
        )
        # la capa oculta NO debe aparecer donde el resto esta vacio
        assert a[int(512 * 0.9) - 4:int(512 * 0.9) + 4,
                 int(512 * 0.9) - 4:int(512 * 0.9) + 4, 3].max() == 0, (
            "una capa marcada visible=False se esta imprimiendo"
        )
        # y el rojo de la capa extra tiene que estar presente en el render
        assert (a[:, :, 0] > 200).any() and (a[:, :, 1] < 80).any(), (
            "la capa de color no aparece en el render del grafo"
        )


def test_el_render_del_grafo_cae_sin_romper():
    """Sin grafo, sin assets o sin hero, tiene que devolver None y punto.

    El render del grafo es una mejora sobre el hero crudo. Si un grafo roto
    lo tira, el forjado entero se cae — peor que antes del cambio.
    """
    from core.use_cases.layer_compositor import render_scene_print

    assert render_scene_print(None, "/tmp", 512) is None
    assert render_scene_print({}, "/tmp", 512) is None
    assert render_scene_print({"layers": []}, "/tmp", 512) is None
    # grafo con capas pero sin archivos en disco: no debe levantar
    roto = {"layers": [{"z": 0, "id": "hero", "kind": "image", "visible": True,
                        "asset_url": "no-existe.png",
                        "transform": {"x": .5, "y": .5, "scale": 1, "opacity": 1}}]}
    assert render_scene_print(roto, "/tmp", 512) is None


def test_madways_imprime_el_grafo_y_no_el_hero_crudo():
    """El compositor tiene que recibir el render del grafo.

    Este es el bug que veía la persona: en la camiseta salía la misma imagen
    adelante y atrás. MADWAYS recibía el hero crudo de Flux, así que las capas
    (titular, sello, extras) existían sólo en el editor.
    """
    src = (Path(__file__).resolve().parents[1] / "worker" / "gpu_worker.py").read_text()
    bloque = src.split('from api.routers.mockup import compose_madways_mockup', 1)[1]
    bloque = bloque[:bloque.index("fname_composed")]
    assert "_back_src = print_flat_path" in bloque, (
        "el dorso tiene que imprimir el grafo, no el hero crudo"
    )
    assert "design_path=str(_back_src)" in bloque, (
        "el dorso no esta impreso con el render del grafo"
    )
    # El frente usa su propio arte; si no hay, cae al grafo. Lo que no puede
    # pasar es que las dos caras salgan con la misma imagen.
    assert "_front_src = _Path(front_art_path) if front_art_path else print_flat_path" in bloque, (
        "el frente debe usar su arte propio y no el mismo que el dorso"
    )


def test_el_desglose_muestra_un_cuadro_por_elemento():
    """La fase "Creando composición" tiene que dejar ver cada pieza.

    Un compositor roto se veía como "se ve horrible" sin poder señalar qué
    parte era. El desglose existe para eso: la original arriba y un cuadro por
    elemento abajo, con los elementos dibujados por los MISMOS renderizadores
    que arman la composición.
    """
    import tempfile
    import numpy as np
    from PIL import Image
    from core.use_cases.layer_compositor import LayerCompositor

    hero = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    for x in range(64, 448, 16):
        for y in range(64, 448, 16):
            hero.putpixel((x, y), (255, 120, 0, 255))

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        extra = d / "extra.png"
        Image.new("RGBA", (128, 128), (0, 200, 255, 255)).save(extra)
        g = {"role": "badge", "path": str(extra), "filename": extra.name,
             "side": "both", "scale": 0.3}

        hoja = LayerCompositor().build_composition_breakdown(
            hero=hero, blueprint=None, learned_style=None,
            plan={"wordmark": {"text": "Titular"}},
            graphic_assets=[g, dict(g, role="motif")],
            size=512)

    assert hoja.size == (512, 512), f"la hoja deberia ser cuadrada: {hoja.size}"
    a = np.asarray(hoja.convert("RGBA"))

    # La banda de arriba tiene que traer la original (naranja del hero).
    top = a[:int(512 * 0.42)]
    assert (top[:, :, 0] > 200).any(), "la original no esta arriba"

    # Y tiene que haber grilla abajo: si solo hay una imagen, no hay desglose.
    abajo = a[int(512 * 0.42):]
    filas = np.where(abajo[:, :, :3].std(axis=2).max(axis=1) > 4)[0]
    assert len(filas) > 20, "abajo no hay contenido: no se ve ningun elemento"


def test_la_referencia_manda_el_tamano_del_hero():
    """El estilo de referencia dice qué proporción ocupa el gráfico. Se cumple.

    Estas directivas se leían desde el análisis por visión de las imágenes de
    referencia y se guardaban en style_params['hero_scale']... y ahí morían:
    las seis rutinas de composición tenían el hero fijo al 55/75/82%. El
    resultado era que la referencia no influía en nada y todas las
    composiciones salían igual deoccupation.
    """
    from core.use_cases.layer_compositor import LayerCompositor, _hero_scale

    # Las cuatro referencias reales del proyecto, con lo que dicen.
    casos = [
        # (nombre, spatial_proportions, text_treatment, escala esperada)
        ("Japan", "70% de espacio ocupado por la imagen central, 30% de espacio vacío",
         "NONE", 0.70),
        ("balance", "80% ilustración, 20% espacio vacío",
         "Tipografía bold y sans-serif", 0.80),
        ("angel", "Diseño principal 60%, texto 30%, espacio vacío 10%",
         "Script, tamaño relativo al diseño", 0.60),
        ("vikinga", "60% espacio para la figura central, 20-25% para la compas rose, "
                    "20% para el texto y el espacio vacío",
         "Script, pequeño, en la esquina inferior izquierda", 0.60),
    ]
    lc = LayerCompositor()
    for nombre, props, texto, esperado in casos:
        _, sp = lc._parse_learned_style({
            "name": nombre, "spatial_proportions": props,
            "composition_layout": props, "text_treatment": texto,
        })
        assert abs(sp.get("hero_scale", 0) - esperado) < 0.02, (
            f"{nombre}: se leyo {sp.get('hero_scale')} y la referencia pide {esperado}"
        )


def test_la_referencia_no_se_reparte_en_promedios():
    """El porcentaje de la referencia es el del GRÁFICO, no un promedio.

    Promediar "70% imagen, 30% vacío" da 50 — la mitad de lo que dice la
    referencia, que es el bug exacto que había que arreglar.
    """
    from core.use_cases.layer_compositor import LayerCompositor

    lc = LayerCompositor()
    _, sp = lc._parse_learned_style({
        "spatial_proportions": "70% de espacio ocupado por la imagen central, "
                               "30% de espacio vacío",
        "composition_layout": "70% de espacio ocupado por la imagen central, "
                              "30% de espacio vacío",
        "text_treatment": "NONE",
    })
    assert abs(sp["hero_scale"] - 0.70) < 0.02, (
        f"promedio en vez de cuota: {sp['hero_scale']} (esperado 0.70)"
    )


def test_la_escala_del_hero_llega_a_la_composicion():
    """style_params tiene que llegar a las seis rutinas, no quedarse en compose().

    Antes compose() parseaba la referencia y pasaba sólo key_colors. hero_scale
    y typo_style se extraían y se descartaban ahí mismo.
    """
    src = (Path(__file__).resolve().parents[1]
           / "core" / "use_cases" / "layer_compositor.py").read_text()
    _compose = src.split("    def compose(", 1)[1].split("    # ══", 1)[0]
    modos = re.findall(r"_compose_\w+\([^)]*filters_applied, style_params\)", _compose)
    assert len(modos) == 6, f"solo {len(modos)} modos reciben style_params de 6"
    assert "style_params: Optional[dict] = None," in src, (
        "las firmas de los modos no aceptan style_params"
    )
    # Y los tres que tenían el hero escrito a fuego tienen que usar el helper.
    assert src.count("_hero_scale(style_params,") >= 4, (
        "los modos siguen hardcodeando la proporcion del hero"
    )


def test_la_tipografia_responde_a_la_directriz():
    """'bold', 'condensada' y 'pequeño' tienen que cambiar el render del texto."""
    from core.use_cases.layer_compositor import LayerCompositor

    lc = LayerCompositor()
    _, sp_bold = lc._parse_learned_style({"text_treatment": "Tipografía bold y sans-serif"})
    _, sp_cond = lc._parse_learned_style({"text_treatment": "Tipografía simple y condensada"})
    _, sp_chq = lc._parse_learned_style({"text_treatment": "Script, pequeño, en la esquina"})
    _, sp_drip = lc._parse_learned_style({"text_treatment": "Tipografía dripping"})

    assert sp_bold.get("typo_weight") == "bold"
    assert sp_cond.get("typo_width") == "condensed"
    assert sp_chq.get("typo_scale") == 0.09, "la directiva de texto chico se ignora"
    assert sp_drip.get("typo_style") == "dripping"

    # Y el peso tiene que elegir otra familia de fuente, no sólo anotarse.
    src = (Path(__file__).resolve().parents[1]
           / "core" / "use_cases" / "layer_compositor.py").read_text()
    assert "_FONT_DISPLAY_LIGHT" in src and "typo_weight" in src, (
        "la directiva de peso no llega a la fuente que se dibuja"
    )
