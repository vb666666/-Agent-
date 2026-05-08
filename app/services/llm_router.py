"""OpenAI-compatible LLM provider router for Agent Core Phase 1."""
import os
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional

from langchain_openai import ChatOpenAI


LLMRouteName = Literal["fast", "pro", "standard", "extract"]


def _get_pii_callback():
    """Load the PII callback lazily to avoid import cycles."""
    try:
        from app.core.callbacks import pii_callback

        return pii_callback
    except ImportError:
        return None


@dataclass(frozen=True)
class LLMProviderConfig:
    """Runtime config for one OpenAI-compatible provider."""

    provider: str
    base_url: str
    api_key: str
    fast_model: str
    pro_model: str
    is_primary: bool = False

    @property
    def is_configured(self) -> bool:
        """Whether this provider has enough config to create chat clients."""
        return bool(self.base_url and self.api_key and self.fast_model and self.pro_model)


@dataclass(frozen=True)
class LLMRouteInfo:
    """Resolved provider/model for a model route."""

    route: LLMRouteName
    provider: str
    model: str
    base_url: str


class LLMRouter:
    """Route OpenAI-compatible calls across Mimo primary and Ark fallback."""

    def __init__(self, enable_pii_anonymize: bool = True):
        self.enable_pii_anonymize = enable_pii_anonymize
        self.temperature = float(os.getenv("LLM_TEMPERATURE", "0.7"))
        self.temperature_fast = float(os.getenv("LLM_TEMPERATURE_FAST", "0.7"))
        self.temperature_extract = float(os.getenv("LLM_TEMPERATURE_EXTRACT", "0.2"))
        self.request_timeout = float(os.getenv("LLM_REQUEST_TIMEOUT", "120"))
        self.max_retries = int(os.getenv("LLM_MAX_RETRIES", "2"))
        self.primary_provider = os.getenv("LLM_PRIMARY_PROVIDER", "mimo").strip().lower()
        self._clients: Dict[str, ChatOpenAI] = {}

    def describe_routes(self) -> Dict[str, Dict[str, str]]:
        """Return non-secret route metadata for Agent Run metadata and UI."""
        return {
            route: {
                "provider": info.provider,
                "model": info.model,
                "base_url": info.base_url,
            }
            for route, info in {
                "fast": self.resolve_route("fast"),
                "pro": self.resolve_route("pro"),
                "standard": self.resolve_route("standard"),
                "extract": self.resolve_route("extract"),
            }.items()
        }

    def resolve_route(self, route: LLMRouteName) -> LLMRouteInfo:
        """Resolve a logical route to an available provider/model."""
        provider = self._choose_provider()
        if route in {"pro", "standard"}:
            model = provider.pro_model
        else:
            model = provider.fast_model
        return LLMRouteInfo(
            route=route,
            provider=provider.provider,
            model=model,
            base_url=provider.base_url,
        )

    def chat(self, route: LLMRouteName) -> ChatOpenAI:
        """Create or reuse a ChatOpenAI client for a logical route."""
        info = self.resolve_route(route)
        cache_key = f"{info.provider}:{route}:{info.model}"
        if cache_key not in self._clients:
            temperature = self._temperature_for_route(route)
            self._clients[cache_key] = ChatOpenAI(
                model=info.model,
                temperature=temperature,
                api_key=self._provider_by_name(info.provider).api_key,
                base_url=info.base_url,
                callbacks=self._callbacks(),
                timeout=self.request_timeout,
                max_retries=self.max_retries,
            )
        return self._clients[cache_key]

    def validate_primary_provider(self) -> Optional[str]:
        """Return a human-readable warning if the preferred primary is unavailable."""
        primary = self._provider_by_name(self.primary_provider)
        if primary.is_configured:
            return None
        return (
            f"主模型供应商 {self.primary_provider} 未完整配置，"
            "将尝试使用 Ark/Doubao fallback。请检查 MIMO_API_KEY、MIMO_BASE_URL、"
            "MIMO_MODEL_FAST、MIMO_MODEL_PRO。"
        )

    def _choose_provider(self) -> LLMProviderConfig:
        primary = self._provider_by_name(self.primary_provider)
        if primary.is_configured:
            return primary
        fallback = self._provider_by_name("ark")
        if fallback.is_configured:
            return fallback
        raise RuntimeError(
            "没有可用的 OpenAI-compatible 模型配置。请配置 MIMO_API_KEY/MIMO_BASE_URL "
            "或 ARK_API_KEY/ARK_BASE_URL。"
        )

    def _provider_by_name(self, name: str) -> LLMProviderConfig:
        normalized = (name or "mimo").strip().lower()
        if normalized == "ark":
            return LLMProviderConfig(
                provider="ark",
                base_url=os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
                api_key=os.getenv("ARK_API_KEY", ""),
                fast_model=os.getenv("LLM_MODEL_FAST", "doubao-seed-1-6-flash-250828"),
                pro_model=os.getenv("LLM_MODEL", "doubao-seed-1-8-251228"),
            )
        return LLMProviderConfig(
            provider="mimo",
            base_url=os.getenv("MIMO_BASE_URL", "https://token-plan-cn.xiaomimimo.com/v1"),
            api_key=os.getenv("MIMO_API_KEY", ""),
            fast_model=os.getenv("MIMO_MODEL_FAST", "mimo-v2.5"),
            pro_model=os.getenv("MIMO_MODEL_PRO", "mimo-v2.5-pro"),
            is_primary=True,
        )

    def _temperature_for_route(self, route: LLMRouteName) -> float:
        if route == "extract":
            return self.temperature_extract
        if route == "fast":
            return self.temperature_fast
        return self.temperature

    def _callbacks(self) -> Optional[List]:
        if not self.enable_pii_anonymize:
            return None
        callback = _get_pii_callback()
        return [callback] if callback else None


llm_router = LLMRouter()
