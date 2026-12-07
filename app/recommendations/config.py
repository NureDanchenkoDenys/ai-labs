import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import httpx

ProviderKind = Literal["disabled", "mock", "llm"]
AlgorithmMode = Literal["basic", "agent"]

DEFAULT_TIMEOUT_SECONDS = 8.0
MAX_TIMEOUT_SECONDS = 8.0
DEFAULT_MAX_PROVIDER_CALLS = 30
MAX_EXPERIMENT_PROVIDER_CALLS = 30
MAX_PROVIDER_RESPONSE_BYTES = 4096
MAX_HTTP_ENVELOPE_BYTES = 65536
PROMPT_VERSION = "v1"

DEFAULT_CARDS_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "category_cards.json"
)

_ALLOWED_PROVIDERS: frozenset[str] = frozenset({"disabled", "mock", "llm"})
_ALLOWED_MODES: frozenset[str] = frozenset({"basic", "agent"})
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_TRUTHY_ENV: frozenset[str] = frozenset({"1", "true", "yes"})
_FALSY_ENV: frozenset[str] = frozenset({"", "0", "false", "no"})


def validate_timeout_seconds(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("LLM_TIMEOUT_SECONDS має бути скінченним додатним числом.")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0.0 or numeric > MAX_TIMEOUT_SECONDS:
        raise ValueError(
            f"LLM_TIMEOUT_SECONDS має бути скінченним числом у межах (0, {MAX_TIMEOUT_SECONDS}]."
        )
    return numeric


def validate_max_calls(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("LLM_MAX_CALLS має бути цілим числом.")
    if not (1 <= value <= MAX_EXPERIMENT_PROVIDER_CALLS):
        raise ValueError(
            f"LLM_MAX_CALLS має бути в межах 1..{MAX_EXPERIMENT_PROVIDER_CALLS}."
        )
    return value


def validate_llm_base_url(
    base_url: str,
    *,
    allow_remote: bool = False,
    api_key: str | None = None,
) -> str:
    del api_key  # Для віддалених хостів HTTPS обов’язковий незалежно від наявності ключа (M4).
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in base_url):
        raise ValueError("LLM_BASE_URL містить недопустимі керівні символи.")
    cleaned = base_url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise ValueError("LLM_BASE_URL містить недопустимі пробільні символи.")

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(
            "LLM_BASE_URL має бути коректним URL зі схемою http або https."
        )
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("LLM_BASE_URL не повинен містити облікові дані в URL.")
    if parsed.params or parsed.query or parsed.fragment:
        raise ValueError(
            "LLM_BASE_URL не повинен містити параметрів, query-рядка або фрагмента."
        )

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("LLM_BASE_URL містить некоректний номер порту.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Порт у LLM_BASE_URL має бути в межах 1..65535.")

    host = parsed.hostname.lower()
    is_loopback = host in _LOOPBACK_HOSTS
    if not is_loopback and not allow_remote:
        raise ValueError(
            "Віддалений LLM_BASE_URL заборонено за замовчуванням; "
            "дозволено лише loopback (127.0.0.1, localhost, ::1) або явний LLM_ALLOW_REMOTE=true."
        )
    if not is_loopback and parsed.scheme != "https":
        raise ValueError(
            "Для дозволених віддалених підключень LLM_BASE_URL обов’язковий https://."
        )

    normalized = cleaned.rstrip("/")
    try:
        httpx.URL(normalized)
        httpx.URL(f"{normalized}/api/generate")
    except httpx.InvalidURL as exc:
        raise ValueError("LLM_BASE_URL не формує коректний маршрут Ollama.") from exc
    return normalized


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    lowered = raw.strip().lower()
    if lowered in _TRUTHY_ENV:
        return True
    if lowered in _FALSY_ENV:
        return False
    raise ValueError(f"Некоректне булеве значення для {name}: {raw!r}.")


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
    llm_allow_remote: bool = False

    def __post_init__(self) -> None:
        if self.provider not in _ALLOWED_PROVIDERS:
            raise ValueError(
                f"Невідомий режим провайдера AI_PROVIDER: {self.provider!r}."
            )
        if self.mode not in _ALLOWED_MODES:
            raise ValueError(f"Невідомий режим алгоритму AI_MODE: {self.mode!r}.")
        validate_timeout_seconds(self.llm_timeout_seconds)
        validate_max_calls(self.llm_max_calls)
        if self.provider == "llm":
            validate_llm_base_url(
                self.llm_base_url,
                allow_remote=self.llm_allow_remote,
                api_key=self.llm_api_key,
            )

    @classmethod
    def from_env(cls) -> "RecommendationConfig":
        raw_provider = os.getenv("AI_PROVIDER", "disabled").strip().lower()
        raw_mode = os.getenv("AI_MODE", "basic").strip().lower()
        raw_cards_path = os.getenv("AI_CARDS_PATH", "").strip()

        if raw_provider not in _ALLOWED_PROVIDERS:
            raise ValueError(
                f"Невідомий режим провайдера AI_PROVIDER: {raw_provider!r}."
            )
        if raw_mode not in _ALLOWED_MODES:
            raise ValueError(f"Невідомий режим алгоритму AI_MODE: {raw_mode!r}.")

        cards_path = Path(raw_cards_path) if raw_cards_path else DEFAULT_CARDS_PATH
        raw_base_url = (
            os.getenv("LLM_BASE_URL", "http://127.0.0.1:11434").strip()
            or "http://127.0.0.1:11434"
        )
        raw_model = os.getenv("LLM_MODEL", "llama3.2").strip() or "llama3.2"
        raw_api_key = os.getenv("LLM_API_KEY")
        api_key = raw_api_key if raw_api_key else None

        # У режимах disabled/mock неактивні помилкові змінні LLM_* не ламають конфігурацію (H2 / NFR-05).
        if raw_provider == "llm":
            timeout_seconds = validate_timeout_seconds(
                float(
                    os.getenv("LLM_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)).strip()
                )
            )
            max_calls = validate_max_calls(
                int(os.getenv("LLM_MAX_CALLS", str(DEFAULT_MAX_PROVIDER_CALLS)).strip())
            )
            allow_remote = _parse_bool_env("LLM_ALLOW_REMOTE", default=False)
            base_url = validate_llm_base_url(
                raw_base_url,
                allow_remote=allow_remote,
                api_key=api_key,
            )
        else:
            timeout_seconds = DEFAULT_TIMEOUT_SECONDS
            raw_timeout = os.getenv("LLM_TIMEOUT_SECONDS", "").strip()
            if raw_timeout:
                try:
                    timeout_seconds = validate_timeout_seconds(float(raw_timeout))
                except ValueError:
                    timeout_seconds = DEFAULT_TIMEOUT_SECONDS

            max_calls = DEFAULT_MAX_PROVIDER_CALLS
            raw_max_calls = os.getenv("LLM_MAX_CALLS", "").strip()
            if raw_max_calls:
                try:
                    max_calls = validate_max_calls(int(raw_max_calls))
                except ValueError:
                    max_calls = DEFAULT_MAX_PROVIDER_CALLS

            try:
                allow_remote = _parse_bool_env("LLM_ALLOW_REMOTE", default=False)
            except ValueError:
                allow_remote = False
            base_url = raw_base_url

        return cls(
            provider=raw_provider,  # type: ignore[arg-type]
            mode=raw_mode,  # type: ignore[arg-type]
            cards_path=cards_path,
            llm_base_url=base_url,
            llm_model=raw_model,
            llm_timeout_seconds=timeout_seconds,
            llm_max_calls=max_calls,
            llm_api_key=api_key,
            llm_allow_remote=allow_remote,
        )
