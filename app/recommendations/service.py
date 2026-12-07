from collections.abc import Mapping, Sequence
from time import perf_counter
from typing import Any

from pydantic import ValidationError

from app.recommendations.agent import AgentState, run_agent
from app.recommendations.cards import load_category_cards
from app.recommendations.classifier import RuleBasedClassifier
from app.recommendations.config import PROMPT_VERSION, RecommendationConfig
from app.recommendations.prompts import build_basic_prompt
from app.recommendations.providers import (
    OllamaProvider,
    ProviderUnavailableError,
    TextProvider,
)
from app.recommendations.retriever import CardRetriever
from app.recommendations.schemas import (
    CategoryCard,
    CategoryRecommendationResponse,
    ProviderSuggestion,
    RawResponseTooLargeError,
    RecommendationErrorCode,
    RecommendationSource,
    RecommendationTrace,
    validate_raw_response_size,
)


class RecommendationService:
    """Сервіс рекомендації категорії товару (FR-09) у базовому та агентному режимах."""

    def __init__(
        self,
        *,
        config: RecommendationConfig | None = None,
        cards: Sequence[CategoryCard] | None = None,
        classifier: RuleBasedClassifier | None = None,
        retriever: CardRetriever | None = None,
        provider: TextProvider | None = None,
    ) -> None:
        self._config = config or RecommendationConfig()
        loaded_cards = (
            tuple(cards)
            if cards is not None
            else load_category_cards(self._config.cards_path)
        )
        self._cards: tuple[CategoryCard, ...] = loaded_cards
        self._cards_by_id: dict[str, CategoryCard] = {
            card.card_id: card for card in loaded_cards
        }
        self._classifier = classifier or RuleBasedClassifier()
        self._retriever = retriever or CardRetriever(loaded_cards)
        self._provider: TextProvider | None = provider
        if self._provider is None and self._config.provider == "llm":
            self._provider = OllamaProvider(
                base_url=self._config.llm_base_url,
                model=self._config.llm_model,
                timeout_seconds=self._config.llm_timeout_seconds,
                max_calls=self._config.llm_max_calls,
                api_key=self._config.llm_api_key,
            )

    @classmethod
    def from_env(cls) -> "RecommendationService":
        return cls(config=RecommendationConfig.from_env())

    @property
    def config(self) -> RecommendationConfig:
        return self._config

    @property
    def cards(self) -> tuple[CategoryCard, ...]:
        return self._cards

    @property
    def classifier(self) -> RuleBasedClassifier:
        return self._classifier

    @property
    def retriever(self) -> CardRetriever:
        return self._retriever

    @property
    def provider(self) -> TextProvider | None:
        return self._provider

    def _build_response(
        self,
        *,
        suggestion: ProviderSuggestion,
        category_names: Mapping[int, str],
        source: RecommendationSource,
        fallback_used: bool,
        error_code: RecommendationErrorCode | None,
        retrieved_card_ids: list[str],
        started_at: float,
    ) -> CategoryRecommendationResponse:
        latency_ms = round((perf_counter() - started_at) * 1000.0, 3)
        category_name: str | None = None
        if suggestion.status == "suggested":
            if suggestion.category_id is None:
                raise ValueError("Рекомендація suggested не містить category_id.")
            category_name = category_names[suggestion.category_id]

        return CategoryRecommendationResponse(
            status=suggestion.status,
            category_id=suggestion.category_id,
            category_name=category_name,
            reason=suggestion.reason,
            source=source,
            fallback_used=fallback_used,
            error_code=error_code,
            needs_review=True,
            retrieved_card_ids=list(retrieved_card_ids),
            latency_ms=latency_ms,
        )

    def recommend(
        self,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
    ) -> CategoryRecommendationResponse:
        return self.recommend_with_trace(item_name, categories).response

    def recommend_with_trace(
        self,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
    ) -> RecommendationTrace:
        started_at = perf_counter()
        category_names = {int(str(cat["id"])): str(cat["name"]) for cat in categories}
        selected_cards = self._retriever.retrieve(item_name, top_k=2)
        selected_card_ids = tuple(card.card_id for card in selected_cards)

        if self._config.provider == "disabled":
            fallback = self._classifier.classify(item_name)
            response = self._build_response(
                suggestion=fallback,
                category_names=category_names,
                source="rule_based",
                fallback_used=True,
                error_code="disabled",
                retrieved_card_ids=[],
                started_at=started_at,
            )
            return RecommendationTrace(
                response=response,
                mode=self._config.mode,
                provider=self._config.provider,
                prompt_version=PROMPT_VERSION,
                selected_card_ids=selected_card_ids,
                retrieved_card_ids=(),
                provider_calls=0,
                raw_valid=None,
                actions=(),
                raw_provider_outputs=(),
            )

        if self._config.mode == "agent":
            return self._recommend_agent(
                item_name=item_name,
                categories=categories,
                category_names=category_names,
                selected_card_ids=selected_card_ids,
                started_at=started_at,
            )

        return self._recommend_basic(
            item_name=item_name,
            categories=categories,
            category_names=category_names,
            selected_cards=selected_cards,
            selected_card_ids=selected_card_ids,
            started_at=started_at,
        )

    def _invoke_provider(
        self,
        prompt: str,
        json_schema: dict[str, Any] | None,
    ) -> str:
        if self._provider is None:
            raise ProviderUnavailableError("Провайдер рекомендацій не налаштовано.")
        return self._provider.generate(prompt, json_schema=json_schema)

    def _recommend_basic(
        self,
        *,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
        category_names: Mapping[int, str],
        selected_cards: Sequence[CategoryCard],
        selected_card_ids: tuple[str, ...],
        started_at: float,
    ) -> RecommendationTrace:
        prompt = build_basic_prompt(
            item_name=item_name,
            categories=categories,
            selected_cards=selected_cards,
        )
        retrieved_card_ids = list(selected_card_ids)
        provider_calls = 0
        raw_outputs: list[str] = []
        error_code: RecommendationErrorCode | None = None
        suggestion: ProviderSuggestion | None = None
        raw_valid = False

        provider_calls += 1
        try:
            raw = self._invoke_provider(
                prompt,
                ProviderSuggestion.model_json_schema(),
            )
            if isinstance(raw, str):
                raw_outputs.append(raw)
            validated_raw = validate_raw_response_size(raw)
            suggestion = ProviderSuggestion.model_validate_json(validated_raw)
            raw_valid = True
        except TimeoutError:
            error_code = "timeout"
        except ProviderUnavailableError:
            error_code = "unavailable"
        except (RawResponseTooLargeError, ValidationError, ValueError):
            error_code = "invalid_output"

        if suggestion is not None and error_code is None:
            source: RecommendationSource = (
                "llm" if self._config.provider == "llm" else "mock"
            )
            response = self._build_response(
                suggestion=suggestion,
                category_names=category_names,
                source=source,
                fallback_used=False,
                error_code=None,
                retrieved_card_ids=retrieved_card_ids,
                started_at=started_at,
            )
            return RecommendationTrace(
                response=response,
                mode="basic",
                provider=self._config.provider,
                prompt_version=PROMPT_VERSION,
                selected_card_ids=selected_card_ids,
                retrieved_card_ids=tuple(retrieved_card_ids),
                provider_calls=provider_calls,
                raw_valid=raw_valid,
                actions=(),
                raw_provider_outputs=tuple(raw_outputs),
            )

        resolved_error: RecommendationErrorCode = error_code or "invalid_output"
        fallback = self._classifier.classify(item_name)
        response = self._build_response(
            suggestion=fallback,
            category_names=category_names,
            source="rule_based",
            fallback_used=True,
            error_code=resolved_error,
            retrieved_card_ids=retrieved_card_ids,
            started_at=started_at,
        )
        return RecommendationTrace(
            response=response,
            mode="basic",
            provider=self._config.provider,
            prompt_version=PROMPT_VERSION,
            selected_card_ids=selected_card_ids,
            retrieved_card_ids=tuple(retrieved_card_ids),
            provider_calls=provider_calls,
            raw_valid=False,
            actions=(),
            raw_provider_outputs=tuple(raw_outputs),
        )

    def _recommend_agent(
        self,
        *,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
        category_names: Mapping[int, str],
        selected_card_ids: tuple[str, ...],
        started_at: float,
    ) -> RecommendationTrace:
        state = AgentState(item_name=item_name)

        def ask(prompt: str, json_schema: dict[str, Any] | None) -> str:
            state.provider_calls += 1
            raw = self._invoke_provider(prompt, json_schema)
            if isinstance(raw, str):
                state.raw_outputs.append(raw)
            return validate_raw_response_size(raw)

        error_code: RecommendationErrorCode | None = None
        suggestion: ProviderSuggestion | None = None

        try:
            suggestion = run_agent(
                item_name=item_name,
                categories=categories,
                cards_by_id=self._cards_by_id,
                ask=ask,
                state=state,
            )
        except TimeoutError:
            error_code = "timeout"
        except ProviderUnavailableError:
            error_code = "unavailable"
        except (RawResponseTooLargeError, ValidationError, ValueError):
            error_code = "invalid_output"

        if suggestion is not None and error_code is None:
            source: RecommendationSource = (
                "llm" if self._config.provider == "llm" else "mock"
            )
            response = self._build_response(
                suggestion=suggestion,
                category_names=category_names,
                source=source,
                fallback_used=False,
                error_code=None,
                retrieved_card_ids=state.retrieved_card_ids,
                started_at=started_at,
            )
            return RecommendationTrace(
                response=response,
                mode="agent",
                provider=self._config.provider,
                prompt_version=PROMPT_VERSION,
                selected_card_ids=selected_card_ids,
                retrieved_card_ids=tuple(state.retrieved_card_ids),
                provider_calls=state.provider_calls,
                raw_valid=all(state.raw_valid_steps) and bool(state.raw_valid_steps),
                actions=tuple(state.actions),
                raw_provider_outputs=tuple(state.raw_outputs),
            )

        resolved_error: RecommendationErrorCode = error_code or "invalid_output"
        fallback = self._classifier.classify(item_name)
        response = self._build_response(
            suggestion=fallback,
            category_names=category_names,
            source="rule_based",
            fallback_used=True,
            error_code=resolved_error,
            retrieved_card_ids=state.retrieved_card_ids,
            started_at=started_at,
        )
        return RecommendationTrace(
            response=response,
            mode="agent",
            provider=self._config.provider,
            prompt_version=PROMPT_VERSION,
            selected_card_ids=selected_card_ids,
            retrieved_card_ids=tuple(state.retrieved_card_ids),
            provider_calls=state.provider_calls,
            raw_valid=False,
            actions=tuple(state.actions),
            raw_provider_outputs=tuple(state.raw_outputs),
        )
