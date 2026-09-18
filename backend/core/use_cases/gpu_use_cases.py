"""GPU, LLM config and system use cases."""

from __future__ import annotations
from core.domain.entities import GpuState, SetupState, LlmMode, GpuOwner
from core.ports import (
    GpuStatePort, GpuJobRepository, SetupStatePort,
    LlmConfigPort, LlmPort,
)


class GetGpuStatusUseCase:
    def __init__(
        self,
        gpu_state_port: GpuStatePort,
        job_repo:       GpuJobRepository,
        llm_port:       LlmPort,
        flux_port=None,
    ):
        self._gpu  = gpu_state_port
        self._jobs = job_repo
        self._llm  = llm_port
        self._flux = flux_port

    async def execute(self) -> dict:
        state = await self._gpu.get_state()
        vram_free_mb  = 0
        vram_total_mb = 0

        if state.owner == GpuOwner.FLUX and self._flux:
            # Flux activo — VRAM reportada por ComfyUI
            flux_ping = await self._flux.ping()
            vram_free_mb  = flux_ping.get("vram_free_mb",  0)
            vram_total_mb = flux_ping.get("vram_total_mb", 0)
        else:
            # Ollama activo o idle — VRAM reportada por Ollama
            llm_ping = await self._llm.ping()
            vram_free_mb  = llm_ping.get("vram_free_mb",  0)
            vram_total_mb = llm_ping.get("vram_total_mb", 0)

        return {
            "gpu_owner":     state.owner.value,
            "status":        state.status,
            "queue_len":     await self._jobs.queue_length(),
            "vram_free_mb":  vram_free_mb,
            "vram_total_mb": vram_total_mb,
            "owner":         state.owner.value,
        }


class ClearGpuQueueUseCase:
    def __init__(self, job_repo: GpuJobRepository, gpu_state_port: GpuStatePort):
        self._jobs = job_repo
        self._gpu  = gpu_state_port

    async def execute(self) -> int:
        removed = await self._jobs.clear_queue()
        await self._gpu.set_idle()
        return removed


class GetSetupStatusUseCase:
    def __init__(self, setup_state: SetupStatePort):
        self._setup = setup_state

    async def execute(self) -> SetupState:
        return await self._setup.get_state()


class SwitchLlmModeUseCase:
    def __init__(self, llm_config: LlmConfigPort, llm_port: LlmPort):
        self._config = llm_config
        self._llm    = llm_port

    async def execute(self, mode: str) -> dict:
        await self._config.set_mode(LlmMode(mode))
        ping = await self._llm.ping()
        return {
            "mode":          mode,
            "ollama_online": ping.get("ok", False),
            "models":        ping.get("models", []),
        }


class GetLlmModeUseCase:
    def __init__(self, llm_config: LlmConfigPort, llm_port: LlmPort):
        self._config = llm_config
        self._llm    = llm_port

    async def execute(self) -> dict:
        cfg  = await self._config.get_config()
        ping = await self._llm.ping()
        return {
            "active_mode": cfg.mode.value,
            "local": {
                "online": ping.get("ok") if cfg.mode == LlmMode.LOCAL else False,
                "models": ping.get("models", []) if cfg.mode == LlmMode.LOCAL else [],
            },
            "remote": {
                "online": ping.get("ok") if cfg.mode == LlmMode.REMOTE else False,
                "models": ping.get("models", []) if cfg.mode == LlmMode.REMOTE else [],
            },
        }
