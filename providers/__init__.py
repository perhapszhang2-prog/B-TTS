"""引擎注册表。新增引擎时在这里加一行即可。"""

from providers.base import ModelEntry, ProviderNotInstalled, TTSProvider
from providers.qwen3_tts import Qwen3TTSProvider

_REGISTRY = {
    Qwen3TTSProvider.id: Qwen3TTSProvider(),
}


def all_providers():
    return list(_REGISTRY.values())


def get_provider(provider_id):
    return _REGISTRY.get(provider_id)


def default_provider():
    return _REGISTRY["qwen3-tts"]
