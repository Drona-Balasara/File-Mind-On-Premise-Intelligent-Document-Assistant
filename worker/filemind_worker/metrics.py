"""Machine load reported with every heartbeat. The server uses it to see and, later, to schedule."""

import platform
from functools import cache
from typing import Any

import psutil

from filemind_worker import __version__


@cache
def _nvml() -> Any:
    """The NVML module when an NVIDIA driver is present, else None (AMD, Intel, Mac)."""
    try:
        import pynvml  # from nvidia-ml-py

        pynvml.nvmlInit()
        return pynvml
    except Exception:  # noqa: BLE001 - no driver or no NVIDIA GPU: GPU metrics are optional
        return None


def gpus() -> list[dict[str, Any]]:
    nvml = _nvml()
    if nvml is None:
        return []
    out = []
    try:
        for i in range(nvml.nvmlDeviceGetCount()):
            handle = nvml.nvmlDeviceGetHandleByIndex(i)
            mem = nvml.nvmlDeviceGetMemoryInfo(handle)
            out.append(
                {
                    "name": nvml.nvmlDeviceGetName(handle),
                    "vram_total_mb": mem.total // 2**20,
                    "vram_free_mb": mem.free // 2**20,
                    "util_percent": nvml.nvmlDeviceGetUtilizationRates(handle).gpu,
                }
            )
    except nvml.NVMLError:
        return []
    return out


def collect() -> dict[str, Any]:
    ram = psutil.virtual_memory()
    return {
        "cpu_percent": psutil.cpu_percent(interval=None),
        "cpu_count": psutil.cpu_count(),
        "ram_total_mb": ram.total // 2**20,
        "ram_available_mb": ram.available // 2**20,
        "gpus": gpus(),
        "os": platform.system(),
        "worker_version": __version__,
    }
