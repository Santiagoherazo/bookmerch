"""Tests de RedisLlmConfigPort — F5: modelo activo persistido en Redis (llm:model)."""
import pytest

from infrastructure.redis import RedisLlmConfigPort
from core.domain.entities import LlmMode, OllamaConfig


class StubAsyncRedis:
    def __init__(self, initial: dict | None = None):
        self._data = dict(initial or {})

    async def get(self, key):
        return self._data.get(key)

    async def set(self, key, value):
        self._data[key] = value

    async def delete(self, key):
        self._data.pop(key, None)


@pytest.fixture
def port(monkeypatch):
    from infrastructure import redis as _redis_mod

    def fake_make(url):
        return StubAsyncRedis()

    monkeypatch.setattr(_redis_mod, "_make_async_redis", fake_make)
    default_cfg = OllamaConfig(
        url="http://ollama:11434", token="",
        model="qwen2.5:7b", mode=LlmMode.LOCAL,
        proposer_model="",
    )
    return RedisLlmConfigPort("redis://x", default_cfg)


@pytest.mark.anyio
class TestModelOverride:
    async def test_sin_override_usa_defaults(self, port):
        cfg = await port.get_config()
        assert cfg.model == "qwen2.5:7b"
        assert cfg.proposer_model == ""

    async def test_proposer_vacio_cae_a_model(self, port):
        cfg = await port.get_config()
        assert cfg.proposer_model == ""

    async def test_set_model_persistido_en_redis(self, port):
        await port.set_model("madways-llama3")
        cfg = await port.get_config()
        assert cfg.model == "madways-llama3"
        assert cfg.proposer_model == "madways-llama3"

    async def test_clear_model_revierte_a_default(self, port):
        await port.set_model("madways-llama3")
        await port.clear_model()
        cfg = await port.get_config()
        assert cfg.model == "qwen2.5:7b"

    async def test_override_sobrevive_recreacion_del_port(self, monkeypatch):
        from infrastructure import redis as _redis_mod
        store = {"llm:model": "madways-llama3"}

        def fake_make(url):
            return StubAsyncRedis(store)

        monkeypatch.setattr(_redis_mod, "_make_async_redis", fake_make)
        default_cfg = OllamaConfig(
            url="http://ollama:11434", token="",
            model="qwen2.5:7b", mode=LlmMode.LOCAL, proposer_model="",
        )
        p = RedisLlmConfigPort("redis://x", default_cfg)
        cfg = await p.get_config()
        assert cfg.model == "madways-llama3"