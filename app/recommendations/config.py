import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ProviderKind = Literal["disabled", "mock", "llm"]
AlgorithmMode = Literal["basic", "agent"]

DEFAULT_TIMEOUT_SECONDS = 8.0
DEFAULT_MAX_PROVIDER_CALLS = 30
MAX_PROVIDER_RESPONSE_BYTES = 4096
PROMPT_VERSION = "v1"

DEFAULT_CARDS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "category_cards.json"
)

_ALLOWED_PROVIDERS: frozenset[str] = frozenset({"disabled", "mock", "llm"})
_ALLOWED_MODES: frozenset[str] = frozenset({"basic", "agent"})


@dataclass(frozen=True)
class RecommendationConfig:
    provider: ProviderKind = "disabled"
    mode: AlgorithmMode = "basic"
    cards_path: Path = DEFAULT_CARDS_PATH
    llm_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = "llama3.2"
    llm_timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    llm_max_calls: int = DEFAULT_MAX_PROVIDER_CALLS
    llm_api_key: str | None = None

    def __post_init__(self) -> None:
        if self.provider not in _ALLOWED_PROVIDERS:
            raise ValueError(
                f"Невідомий режим провайдера AI_PROVIDER: {self.provider!r}."
            )
        if self.mode not in _ALLOWED_MODES:
            raise ValueError(f"Невідомий режим алгоритму AI_MODE: {self.mode!r}.")
        if self.llm_timeout_seconds <= 0:
            raise ValueError("LLM_TIMEOUT_SECONDS має бути додатним числом.")
        if self.llm_max_calls < 1:
            raise ValueError("LLM_MAX_CALLS має бути не менше 1.")

    @classmethod
    def from_env(cls) -> "RecommendationConfig":
        raw_provider = os.getenv("AI_PROVIDER", "disabled").strip().lower()
        raw_mode = os.getenv("AI_MODE", "basic").strip().lower()
        raw_cards_path = os.getenv("AI_CARDS_PATH", "").strip()
        raw_base_url = os.getenv("LLM_BASE_URL", "http://127.0.0.1:11434").strip()
        raw_model = os.getenv("LLM_MODEL", "llama3.2").strip() or "llama3.2"
        raw_timeout = os.getenv(
            "LLM_TIMEOUT_SECONDS",
            str(DEFAULT_TIMEOUT_SECONDS),
        ).strip()
        raw_max_calls = os.getenv(
            "LLM_MAX_CALLS",
            str(DEFAULT_MAX_PROVIDER_CALLS),
        ).strip()
        raw_api_key = os.getenv("LLM_API_KEY")

        if raw_provider not in _ALLOWED_PROVIDERS:
            raise ValueError(
                f"Невідомий режим провайдера AI_PROVIDER: {raw_provider!r}."
            )
        if raw_mode not in _ALLOWED_MODES:
            raise ValueError(f"Невідомий режим алгоритму AI_MODE: {raw_mode!r}.")

        timeout_seconds = float(raw_timeout)
        max_calls = int(raw_max_calls)
        cards_path = Path(raw_cards_path) if raw_cards_path else DEFAULT_CARDS_PATH

        return cls(
            provider=raw_provider,  # type: ignore[arg-type]
            mode=raw_mode,  # type: ignore[arg-type]
            cards_path=cards_path,
            llm_base_url=raw_base_url or "http://127.0.0.1:11434",
            llm_model=raw_model,
            llm_timeout_seconds=timeout_seconds,
            llm_max_calls=max_calls,
            llm_api_key=raw_api_key if raw_api_key else None,
        )
