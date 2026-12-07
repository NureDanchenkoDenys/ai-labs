from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    TypeAdapter,
    field_validator,
    model_validator,
)

from app.recommendations.config import MAX_PROVIDER_RESPONSE_BYTES

VALID_CATEGORY_IDS: frozenset[int] = frozenset(range(1, 11))
CARD_IDS: tuple[str, ...] = (
    "C-01",
    "C-02",
    "C-03",
    "C-04",
    "C-05",
    "C-06",
    "C-07",
    "C-08",
    "C-09",
    "C-10",
)
VALID_CARD_IDS: frozenset[str] = frozenset(CARD_IDS)

CardId = Literal[
    "C-01",
    "C-02",
    "C-03",
    "C-04",
    "C-05",
    "C-06",
    "C-07",
    "C-08",
    "C-09",
    "C-10",
]
RecommendationStatus = Literal["suggested", "needs_clarification"]
RecommendationSource = Literal["llm", "mock", "rule_based"]
RecommendationErrorCode = Literal[
    "timeout",
    "invalid_output",
    "unavailable",
    "disabled",
]


class RawResponseTooLargeError(ValueError):
    """Помилка перевищення ліміту розміру сирої відповіді провайдера в UTF-8."""


def validate_raw_response_size(raw: Any) -> str:
    if type(raw) is not str:
        raise ValueError("Сира відповідь провайдера має бути рядком.")
    size_bytes = len(raw.encode("utf-8"))
    if size_bytes > MAX_PROVIDER_RESPONSE_BYTES:
        raise RawResponseTooLargeError(
            f"Розмір відповіді провайдера ({size_bytes} байт UTF-8) перевищує "
            f"ліміт {MAX_PROVIDER_RESPONSE_BYTES} байт."
        )
    return raw


def _validate_strict_category_id(value: Any) -> int | None:
    if value is None:
        return None
    if type(value) is not int:
        raise ValueError(
            "Поле category_id має бути цілим числом від 1 до 10 або null."
        )
    if value not in VALID_CATEGORY_IDS:
        raise ValueError(
            "Поле category_id має належати фіксованому довіднику (1..10)."
        )
    return value


class CategoryRecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str

    @field_validator("name", mode="after")
    @classmethod
    def validate_and_normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError(
                "Після видалення крайніх пробілів потрібен щонайменше 1 символ."
            )
        if len(normalized) > 160:
            raise ValueError(
                "Максимальна довжина назви після видалення крайніх пробілів — 160 символів."
            )
        return normalized


class ProviderSuggestion(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
    )

    status: RecommendationStatus
    category_id: StrictInt | None = Field(ge=1, le=10)
    reason: str = Field(min_length=1, max_length=160)

    @field_validator("category_id", mode="before")
    @classmethod
    def validate_category_id_strict(cls, value: Any) -> int | None:
        return _validate_strict_category_id(value)

    @field_validator("reason", mode="before")
    @classmethod
    def validate_reason_is_str(cls, value: Any) -> str:
        if type(value) is not str:
            raise ValueError("Поле reason має бути рядком.")
        return value

    @model_validator(mode="after")
    def validate_status_and_category_consistency(self) -> "ProviderSuggestion":
        if self.status == "suggested" and self.category_id is None:
            raise ValueError(
                "Для статусу suggested поле category_id є обов’язковим (1..10)."
            )
        if self.status == "needs_clarification" and self.category_id is not None:
            raise ValueError(
                "Для статусу needs_clarification поле category_id має бути null."
            )
        return self


class CategoryRecommendationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: RecommendationStatus
    category_id: StrictInt | None = Field(default=None, ge=1, le=10)
    category_name: str | None = None
    reason: str = Field(min_length=1, max_length=160)
    source: RecommendationSource
    fallback_used: bool
    error_code: RecommendationErrorCode | None = None
    needs_review: Literal[True] = True
    retrieved_card_ids: list[str]
    latency_ms: float = Field(ge=0.0)

    @field_validator("category_id", mode="before")
    @classmethod
    def validate_category_id_strict(cls, value: Any) -> int | None:
        return _validate_strict_category_id(value)

    @model_validator(mode="after")
    def validate_consistency(self) -> "CategoryRecommendationResponse":
        if self.status == "suggested":
            if self.category_id is None or self.category_name is None:
                raise ValueError(
                    "Для suggested поля category_id та category_name обов’язкові."
                )
        elif self.category_id is not None or self.category_name is not None:
            raise ValueError(
                "Для needs_clarification поля category_id та category_name мають бути null."
            )
        if self.fallback_used and self.error_code is None:
            raise ValueError("При fallback_used=true поле error_code є обов’язковим.")
        if not self.fallback_used and self.error_code is not None:
            raise ValueError("При fallback_used=false поле error_code має бути null.")
        return self


class ReadCardAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["lookup_card"]
    card_id: CardId

    @field_validator("card_id", mode="before")
    @classmethod
    def validate_card_id_strict(cls, value: Any) -> str:
        if type(value) is not str or value not in VALID_CARD_IDS:
            raise ValueError(
                "Поле card_id має бути одним із дозволених ідентифікаторів C-01..C-10."
            )
        return value


class FinishAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["finish"]
    suggestion: ProviderSuggestion


FIRST_ACTION_ADAPTER: TypeAdapter[ReadCardAction | FinishAction] = TypeAdapter(
    Annotated[ReadCardAction | FinishAction, Field(discriminator="action")]
)


class CategoryCard(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    card_id: CardId
    category_id: StrictInt = Field(ge=1, le=10)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=500)
    rule_text: str = Field(min_length=1, max_length=800)
    keywords: tuple[str, ...] = Field(min_length=1)

    @field_validator("category_id", mode="before")
    @classmethod
    def validate_card_category_id(cls, value: Any) -> int:
        validated = _validate_strict_category_id(value)
        if validated is None:
            raise ValueError("Картка повинна мати цілочисельний category_id 1..10.")
        return validated


@dataclass(frozen=True)
class RecommendationTrace:
    response: CategoryRecommendationResponse
    mode: str
    provider: str
    prompt_version: str
    selected_card_ids: tuple[str, ...]
    retrieved_card_ids: tuple[str, ...]
    provider_calls: int
    raw_valid: bool | None
    actions: tuple[str, ...]
    raw_provider_outputs: tuple[str, ...]
    loaded_card_ids: tuple[str, ...] = ()
    raw_valid_steps: tuple[bool, ...] = ()
