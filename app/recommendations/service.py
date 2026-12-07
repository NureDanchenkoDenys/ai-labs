import asyncio
import threading
from collections.abc import Callable, Mapping, Sequence
from time import perf_counter
from typing import Any

from pydantic import ValidationError

from app.recommendations.agent import AgentState, run_agent, run_agent_async
from app.recommendations.cards import load_category_cards
from app.recommendations.classifier import RuleBasedClassifier
from app.recommendations.config import PROMPT_VERSION, RecommendationConfig
from app.recommendations.prompts import build_basic_prompt
from app.recommendations.providers import (
    CallBudget,
    OllamaProvider,
    ProviderBudgetExceededError,
    ProviderInvalidEnvelopeError,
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


class RecommendationSubsystemError(RuntimeError):
    """Критична помилка ініціалізації підсистеми рекомендацій (ізольована від FR-01–FR-08)."""


def _append_unique(target: list[str], items: Sequence[str]) -> None:
    for item in items:
        if item not in target:
            target.append(item)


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
        budget: CallBudget | None = None,
        provider_init_error: str | None = None,
    ) -> None:
        self._config = config or RecommendationConfig()
        if cards is not None:
            loaded_cards = tuple(cards)
        elif self._config.provider == "disabled":
            # У режимі disabled класифікатор за правилами не залежить від файлу карток (H2 / NFR-05).
            try:
                loaded_cards = load_category_cards(self._config.cards_path)
            except (OSError, ValueError):
                loaded_cards = ()
        else:
            try:
                loaded_cards = load_category_cards(self._config.cards_path)
            except (OSError, ValueError) as exc:
                raise RecommendationSubsystemError(
                    "Не вдалося завантажити нормативні картки категорій."
                ) from exc

        self._cards: tuple[CategoryCard, ...] = loaded_cards
        self._cards_by_id: dict[str, CategoryCard] = {
            card.card_id: card for card in loaded_cards
        }
        self._classifier = classifier or RuleBasedClassifier()
        self._retriever = retriever or CardRetriever(loaded_cards)
        self._provider_init_error = provider_init_error
        self._provider: TextProvider | None = provider
        if (
            self._provider is None
            and self._provider_init_error is None
            and self._config.provider == "llm"
        ):
            self._provider = OllamaProvider(
                base_url=self._config.llm_base_url,
                model=self._config.llm_model,
                timeout_seconds=self._config.llm_timeout_seconds,
                max_calls=self._config.llm_max_calls,
                api_key=self._config.llm_api_key,
                allow_remote=self._config.llm_allow_remote,
                budget=budget,
            )

    @classmethod
    def from_env(cls) -> "RecommendationService":
        return cls(config=RecommendationConfig.from_env())

    @classmethod
    def from_env_isolated(cls) -> "RecommendationService":
        """Створює сервіс із ізоляцією помилок налаштування LLM-провайдера (H2).

        Якщо AI_PROVIDER='llm', але змінні LLM_* некоректні, сервіс ініціалізується
        у деградованому стані (provider=None), щоб API-11 повертав rule-based fallback
        з error_code='unavailable'. Якщо ж пошкоджено самі AI_PROVIDER/AI_MODE або
        картки у не-disabled режимі — піднімається RecommendationSubsystemError.
        """
        import os

        raw_provider = os.getenv("AI_PROVIDER", "disabled").strip().lower()
        raw_mode = os.getenv("AI_MODE", "basic").strip().lower()
        try:
            config = RecommendationConfig.from_env()
        except ValueError as exc:
            if raw_provider == "llm" and raw_mode in {"basic", "agent"}:
                raw_cards_path = os.getenv("AI_CARDS_PATH", "").strip()
                from pathlib import Path

                from app.recommendations.config import DEFAULT_CARDS_PATH

                cards_path = (
                    Path(raw_cards_path) if raw_cards_path else DEFAULT_CARDS_PATH
                )
                fallback_cfg = RecommendationConfig(
                    provider="llm",
                    mode=raw_mode,  # type: ignore[arg-type]
                    cards_path=cards_path,
                )
                return cls(
                    config=fallback_cfg,
                    provider=None,
                    provider_init_error=str(exc),
                )
            raise RecommendationSubsystemError(str(exc)) from exc

        return cls(config=config)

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

    def _check_provider_ready(self) -> TextProvider:
        if self._provider is None:
            raise ProviderUnavailableError(
                self._provider_init_error or "Провайдер рекомендацій не налаштовано."
            )
        if (
            isinstance(self._provider, OllamaProvider)
            and self._provider.budget.remaining <= 0
        ):
            raise ProviderBudgetExceededError(
                f"Вичерпано ліміт викликів провайдера ({self._provider.max_calls})."
            )
        return self._provider

    def _invoke_provider_sync(
        self,
        prompt: str,
        json_schema: dict[str, Any] | None,
        sent_card_ids_target: list[str],
        card_ids_in_prompt: tuple[str, ...],
    ) -> str:
        provider = self._check_provider_ready()
        if isinstance(provider, OllamaProvider):
            # Картки вважаються переданими у спробі виклику лише після проходження
            # перевірки бюджету всередині generate() (якщо бюджет вичерпано — не додаємо).
            try:
                # Споживання бюджету й відправлення відбуваються всередині generate;
                # якщо бюджет не вичерпався до відправлення, фіксуємо card_ids_in_prompt.
                raw = provider.generate(prompt, json_schema=json_schema)
            except ProviderBudgetExceededError:
                raise
            except Exception:
                _append_unique(sent_card_ids_target, card_ids_in_prompt)
                raise
            _append_unique(sent_card_ids_target, card_ids_in_prompt)
            return raw

        _append_unique(sent_card_ids_target, card_ids_in_prompt)
        return provider.generate(prompt, json_schema=json_schema)

    async def _invoke_provider_async(
        self,
        prompt: str,
        json_schema: dict[str, Any] | None,
        sent_card_ids_target: list[str],
        card_ids_in_prompt: tuple[str, ...],
        on_call_started: Callable[[], None] | None = None,
    ) -> str:
        provider = self._check_provider_ready()
        agenerate = getattr(provider, "agenerate", None)
        if callable(agenerate):
            if on_call_started is not None:
                on_call_started()
            try:
                raw = await agenerate(prompt, json_schema=json_schema)
            except ProviderBudgetExceededError:
                raise
            except Exception:
                _append_unique(sent_card_ids_target, card_ids_in_prompt)
                raise
            _append_unique(sent_card_ids_target, card_ids_in_prompt)
            return str(raw)

        # Для синхронних сторонніх провайдерів (через executor): фіксуємо
        # фактичний старт виклику та retrieved_card_ids лише після початку
        # виконання в робочому потоці, а не під час очікування в черзі executor (M1).
        cancelled_before_start = threading.Event()
        started_lock = threading.Lock()

        def _run_sync_provider() -> str:
            with started_lock:
                if cancelled_before_start.is_set():
                    raise TimeoutError("Виклик скасовано до фактичного початку обробки.")
                if on_call_started is not None:
                    on_call_started()
                _append_unique(sent_card_ids_target, card_ids_in_prompt)
            return provider.generate(prompt, json_schema=json_schema)

        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_run_sync_provider),
                timeout=self._config.llm_timeout_seconds,
            )
        except (TimeoutError, asyncio.TimeoutError) as exc:
            with started_lock:
                cancelled_before_start.set()
            raise TimeoutError("Перевищено дедлайн виклику провайдера.") from exc

    def _disabled_trace(
        self,
        *,
        item_name: str,
        category_names: Mapping[int, str],
        selected_card_ids: tuple[str, ...],
        started_at: float,
    ) -> RecommendationTrace:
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
            loaded_card_ids=(),
            raw_valid_steps=(),
        )

    def recommend(
        self,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
    ) -> CategoryRecommendationResponse:
        return self.recommend_with_trace(item_name, categories).response

    async def recommend_async(
        self,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
    ) -> CategoryRecommendationResponse:
        return (await self.recommend_with_trace_async(item_name, categories)).response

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
            return self._disabled_trace(
                item_name=item_name,
                category_names=category_names,
                selected_card_ids=selected_card_ids,
                started_at=started_at,
            )

        if self._config.mode == "agent":
            return self._recommend_agent_sync(
                item_name=item_name,
                categories=categories,
                category_names=category_names,
                selected_card_ids=selected_card_ids,
                started_at=started_at,
            )

        return self._recommend_basic_sync(
            item_name=item_name,
            categories=categories,
            category_names=category_names,
            selected_cards=selected_cards,
            selected_card_ids=selected_card_ids,
            started_at=started_at,
        )

    async def recommend_with_trace_async(
        self,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
    ) -> RecommendationTrace:
        started_at = perf_counter()
        category_names = {int(str(cat["id"])): str(cat["name"]) for cat in categories}
        selected_cards = self._retriever.retrieve(item_name, top_k=2)
        selected_card_ids = tuple(card.card_id for card in selected_cards)

        if self._config.provider == "disabled":
            return self._disabled_trace(
                item_name=item_name,
                category_names=category_names,
                selected_card_ids=selected_card_ids,
                started_at=started_at,
            )

        if self._config.mode == "agent":
            return await self._recommend_agent_async(
                item_name=item_name,
                categories=categories,
                category_names=category_names,
                selected_card_ids=selected_card_ids,
                started_at=started_at,
            )

        return await self._recommend_basic_async(
            item_name=item_name,
            categories=categories,
            category_names=category_names,
            selected_cards=selected_cards,
            selected_card_ids=selected_card_ids,
            started_at=started_at,
        )

    def _finalize_basic_trace(
        self,
        *,
        item_name: str,
        category_names: Mapping[int, str],
        selected_card_ids: tuple[str, ...],
        retrieved_card_ids: list[str],
        provider_calls: int,
        raw_outputs: list[str],
        suggestion: ProviderSuggestion | None,
        error_code: RecommendationErrorCode | None,
        raw_valid: bool,
        started_at: float,
    ) -> RecommendationTrace:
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
                loaded_card_ids=selected_card_ids,
                raw_valid_steps=(True,),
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
            loaded_card_ids=selected_card_ids,
            raw_valid_steps=(False,) if provider_calls > 0 else (),
        )

    def _recommend_basic_sync(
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
        retrieved_card_ids: list[str] = []
        provider_calls = 1
        raw_outputs: list[str] = []
        error_code: RecommendationErrorCode | None = None
        suggestion: ProviderSuggestion | None = None
        raw_valid = False

        try:
            raw = self._invoke_provider_sync(
                prompt,
                ProviderSuggestion.model_json_schema(),
                retrieved_card_ids,
                selected_card_ids,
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
        except (
            ProviderInvalidEnvelopeError,
            RawResponseTooLargeError,
            ValidationError,
            ValueError,
        ):
            error_code = "invalid_output"

        return self._finalize_basic_trace(
            item_name=item_name,
            category_names=category_names,
            selected_card_ids=selected_card_ids,
            retrieved_card_ids=retrieved_card_ids,
            provider_calls=provider_calls,
            raw_outputs=raw_outputs,
            suggestion=suggestion,
            error_code=error_code,
            raw_valid=raw_valid,
            started_at=started_at,
        )

    async def _recommend_basic_async(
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
        retrieved_card_ids: list[str] = []
        provider_calls = 0
        raw_outputs: list[str] = []
        error_code: RecommendationErrorCode | None = None
        suggestion: ProviderSuggestion | None = None
        raw_valid = False

        def _mark_started() -> None:
            nonlocal provider_calls
            provider_calls += 1

        try:
            raw = await self._invoke_provider_async(
                prompt,
                ProviderSuggestion.model_json_schema(),
                retrieved_card_ids,
                selected_card_ids,
                on_call_started=_mark_started,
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
        except (
            ProviderInvalidEnvelopeError,
            RawResponseTooLargeError,
            ValidationError,
            ValueError,
        ):
            error_code = "invalid_output"

        return self._finalize_basic_trace(
            item_name=item_name,
            category_names=category_names,
            selected_card_ids=selected_card_ids,
            retrieved_card_ids=retrieved_card_ids,
            provider_calls=provider_calls,
            raw_outputs=raw_outputs,
            suggestion=suggestion,
            error_code=error_code,
            raw_valid=raw_valid,
            started_at=started_at,
        )

    def _finalize_agent_trace(
        self,
        *,
        item_name: str,
        category_names: Mapping[int, str],
        selected_card_ids: tuple[str, ...],
        state: AgentState,
        suggestion: ProviderSuggestion | None,
        error_code: RecommendationErrorCode | None,
        started_at: float,
    ) -> RecommendationTrace:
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
                loaded_card_ids=tuple(state.loaded_card_ids),
                raw_valid_steps=tuple(state.raw_valid_steps),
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
            loaded_card_ids=tuple(state.loaded_card_ids),
            raw_valid_steps=tuple(state.raw_valid_steps),
        )

    def _recommend_agent_sync(
        self,
        *,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
        category_names: Mapping[int, str],
        selected_card_ids: tuple[str, ...],
        started_at: float,
    ) -> RecommendationTrace:
        state = AgentState(item_name=item_name)

        def ask(
            prompt: str,
            json_schema: dict[str, Any] | None,
            card_ids_in_prompt: tuple[str, ...],
        ) -> str:
            state.provider_calls += 1
            raw = self._invoke_provider_sync(
                prompt,
                json_schema,
                state.retrieved_card_ids,
                card_ids_in_prompt,
            )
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
            state.raw_valid_steps.append(False)
            error_code = "timeout"
        except ProviderUnavailableError:
            state.raw_valid_steps.append(False)
            error_code = "unavailable"
        except (
            ProviderInvalidEnvelopeError,
            RawResponseTooLargeError,
            ValidationError,
            ValueError,
        ):
            error_code = "invalid_output"

        return self._finalize_agent_trace(
            item_name=item_name,
            category_names=category_names,
            selected_card_ids=selected_card_ids,
            state=state,
            suggestion=suggestion,
            error_code=error_code,
            started_at=started_at,
        )

    async def _recommend_agent_async(
        self,
        *,
        item_name: str,
        categories: Sequence[Mapping[str, object]],
        category_names: Mapping[int, str],
        selected_card_ids: tuple[str, ...],
        started_at: float,
    ) -> RecommendationTrace:
        state = AgentState(item_name=item_name)

        async def ask(
            prompt: str,
            json_schema: dict[str, Any] | None,
            card_ids_in_prompt: tuple[str, ...],
        ) -> str:
            def _mark_started() -> None:
                state.provider_calls += 1

            raw = await self._invoke_provider_async(
                prompt,
                json_schema,
                state.retrieved_card_ids,
                card_ids_in_prompt,
                on_call_started=_mark_started,
            )
            if isinstance(raw, str):
                state.raw_outputs.append(raw)
            return validate_raw_response_size(raw)

        error_code: RecommendationErrorCode | None = None
        suggestion: ProviderSuggestion | None = None

        try:
            suggestion = await run_agent_async(
                item_name=item_name,
                categories=categories,
                cards_by_id=self._cards_by_id,
                ask=ask,
                state=state,
            )
        except TimeoutError:
            state.raw_valid_steps.append(False)
            error_code = "timeout"
        except ProviderUnavailableError:
            state.raw_valid_steps.append(False)
            error_code = "unavailable"
        except (
            ProviderInvalidEnvelopeError,
            RawResponseTooLargeError,
            ValidationError,
            ValueError,
        ):
            error_code = "invalid_output"

        return self._finalize_agent_trace(
            item_name=item_name,
            category_names=category_names,
            selected_card_ids=selected_card_ids,
            state=state,
            suggestion=suggestion,
            error_code=error_code,
            started_at=started_at,
        )
