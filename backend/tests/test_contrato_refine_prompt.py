"""El contrato de refine_prompt, que es donde se pierde la tendencia en silencio.

Bug real: el worker llama siempre a `c.llm.refine_prompt(..., trend_key=...)`.
El adaptador local lo aceptaba; el del orquestrador no. En modo orquestrador
cada refinamiento reventaba con

    TypeError: OrchestratorLlmAdapter.refine_prompt() got an unexpected
    keyword argument 'trend_key'

el worker lo tragaba con un WARN y seguía con el prompt original. El build
terminaba "OK" y la tendencia elegida no había influenced nada. Estos tests
comparan las FIRMAS entre los tres lados para que un parámetro nuevo no pueda
volver a colgarse de un lado solo.
"""
import inspect

import pytest


def _params(fn) -> set:
    return set(inspect.signature(fn).parameters)


def test_el_cliente_rpc_acepta_lo_mismo_que_el_worker_manda():
    from infrastructure.orchestrator_client import OrchestratorLlmAdapter
    from core.ports import LlmPort

    cliente = _params(OrchestratorLlmAdapter.refine_prompt)
    puerto = _params(LlmPort.refine_prompt)
    faltan = puerto - cliente
    assert not faltan, f"el cliente RPC no acepta {faltan}: el worker pasaria el kwarg y reventaria"


def test_el_cliente_rpc_reenvia_la_tendencia():
    """No alcanza con que la firma lo acepte: tiene que ir en el kwargs del RPC."""
    from infrastructure import orchestrator_client as oc

    enviado = {}

    async def fake_rpc(url, target, method, kwargs, progress_channel=None, label=""):
        enviado.update(kwargs)
        return {"prompt": "x"}

    oc._rpc = fake_rpc
    import asyncio

    adaptador = oc.OrchestratorLlmAdapter("http://x", "redis://x")
    asyncio.run(adaptador.refine_prompt(object(), "tshirt", "lineart",
                                         trend_key="hyperpop_graphic",
                                         trend_section="TENDENCIA ELEGIDA: metal"))
    assert enviado.get("trend_key") == "hyperpop_graphic"
    assert "metal" in enviado.get("trend_section", ""), "la sección armada no viaja por el RPC"


def test_la_seccion_de_tendencia_se_arma_una_sola_vez():
    """El orquestrador no puede resolver CURRENT_TRENDS: su contenedor monta
    ./orchestrator como /app y no tiene `infrastructure.skills`. Por eso la
    redacción vive en el backend y viaja ya armada."""
    from infrastructure.skills import build_trend_section

    assert build_trend_section("") == ""
    assert build_trend_section("no-existe") == ""
    seccion = build_trend_section("hyperpop_graphic")
    assert "TENDENCIA ELEGIDA" in seccion, "una tendencia real tiene que dar sección"


def test_la_firma_del_orquestrador_tiene_trend_section():
    """El lado que ejecuta la RPC necesita el kwarg o revienta al unpicklear."""
    import pathlib
    raiz = pathlib.Path(__file__).resolve().parents[2]
    f = raiz / "orchestrator" / "infrastructure" / "ollama" / "__init__.py"
    if not f.exists():
        pytest.skip("el arbol del orquestrador no está presente")
    src = f.read_text()
    assert "trend_section" in src, "el adaptador del orquestrador no acepta trend_section"
    assert "TENDENCIA ELEGIDA" not in src, (
        "el orquestrador no debe redactar la sección: no tiene CURRENT_TRENDS, "
        "si la arma ahí queda vacía en silencio")
