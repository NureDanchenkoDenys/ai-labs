from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.recommendations.cards import format_card_for_prompt
from app.recommendations.prompts import (
    build_agent_first_prompt,
    build_agent_second_prompt,
)
from app.recommendations.schemas import (
    CARD_IDS,
    FIRST_ACTION_ADAPTER,
    CategoryCard,
    FinishAction,
    ProviderSuggestion,
    RawResponseTooLargeError,
    ReadCardAction,
)

AskProviderFn = Callable[[str, dict[str, Any] | None, tuple[str, ...]], str]
AsyncAskProviderFn = Callable[
    [str, dict[str, Any] | None, tuple[str, ...]],
    Awaitable[str],
]


@dataclass
class AgentState:
    """Ізольований стан опрацювання одного запиту в агентному режимі."""

    item_name: str
    provider_calls: int = 0
    actions: list[str] = field(default_factory=list)
    loaded_card_ids: list[str] = field(default_factory=list)
    retrieved_card_ids: list[str] = field(default_factory=list)
    raw_valid_steps: list[bool] = field(default_factory=list)
    raw_outputs: list[str] = field(default_factory=list)


def _prepare_second_step(
    *,
    first_prompt: str,
    decision: ReadCardAction | FinishAction,
    cards_by_id: Mapping[str, CategoryCard],
    state: AgentState,
) -> tuple[ProviderSuggestion | None, str | None, str | None]:
    if isinstance(decision, FinishAction):
        state.actions.append(decision.action)
        return decision.suggestion, None, None

    if not isinstance(decision, ReadCardAction):
        state.raw_valid_steps[-1] = False
        raise ValueError("Непідтримувана дія агента на першому кроці.")

    card_id = decision.card_id
    if card_id not in cards_by_id:
        state.raw_valid_steps[-1] = False
        raise ValueError(f"Невідомий ідентифікатор картки: {card_id}")

    state.actions.append(decision.action)
    card = cards_by_id[card_id]
    card_text = format_card_for_prompt(card)
    # Картку прочитано локально; до retrieved_card_ids вона потрапить лише при
    # фактичній спробі відправлення 2-го промпту провайдеру (M1).
    state.loaded_card_ids.append(card_id)

    second_prompt = build_agent_second_prompt(
        first_prompt=first_prompt,
        card_id=card_id,
        card_text=card_text,
    )
    return None, card_id, second_prompt


def run_agent(
    *,
    item_name: str,
    categories: Sequence[Mapping[str, object]],
    cards_by_id: Mapping[str, CategoryCard],
    ask: AskProviderFn,
    state: AgentState,
) -> ProviderSuggestion:
    """Синхронний двокроковий агентний цикл (максимум 1 картка, максимум 2 виклики)."""
    first_prompt = build_agent_first_prompt(
        item_name=item_name,
        categories=categories,
        card_ids=CARD_IDS,
    )

    try:
        raw_first = ask(first_prompt, FIRST_ACTION_ADAPTER.json_schema(), ())
        decision = FIRST_ACTION_ADAPTER.validate_json(raw_first)
    except (RawResponseTooLargeError, ValidationError, ValueError):
        state.raw_valid_steps.append(False)
        raise

    state.raw_valid_steps.append(True)
    early_suggestion, card_id, second_prompt = _prepare_second_step(
        first_prompt=first_prompt,
        decision=decision,
        cards_by_id=cards_by_id,
        state=state,
    )
    if early_suggestion is not None:
        return early_suggestion

    if card_id is None or second_prompt is None:
        raise ValueError("Не вдалося підготувати другий крок агента.")

    try:
        raw_second = ask(second_prompt, FinishAction.model_json_schema(), (card_id,))
        final = FinishAction.model_validate_json(raw_second)
    except (RawResponseTooLargeError, ValidationError, ValueError):
        state.raw_valid_steps.append(False)
        raise

    state.raw_valid_steps.append(True)
    state.actions.append(final.action)
    return final.suggestion


async def run_agent_async(
    *,
    item_name: str,
    categories: Sequence[Mapping[str, object]],
    cards_by_id: Mapping[str, CategoryCard],
    ask: AsyncAskProviderFn,
    state: AgentState,
) -> ProviderSuggestion:
    """Асинхронний двокроковий агентний цикл без блокування event loop (H1)."""
    first_prompt = build_agent_first_prompt(
        item_name=item_name,
        categories=categories,
        card_ids=CARD_IDS,
    )

    try:
        raw_first = await ask(first_prompt, FIRST_ACTION_ADAPTER.json_schema(), ())
        decision = FIRST_ACTION_ADAPTER.validate_json(raw_first)
    except (RawResponseTooLargeError, ValidationError, ValueError):
        state.raw_valid_steps.append(False)
        raise

    state.raw_valid_steps.append(True)
    early_suggestion, card_id, second_prompt = _prepare_second_step(
        first_prompt=first_prompt,
        decision=decision,
        cards_by_id=cards_by_id,
        state=state,
    )
    if early_suggestion is not None:
        return early_suggestion

    if card_id is None or second_prompt is None:
        raise ValueError("Не вдалося підготувати другий крок агента.")

    try:
        raw_second = await ask(
            second_prompt,
            FinishAction.model_json_schema(),
            (card_id,),
        )
        final = FinishAction.model_validate_json(raw_second)
    except (RawResponseTooLargeError, ValidationError, ValueError):
        state.raw_valid_steps.append(False)
        raise

    state.raw_valid_steps.append(True)
    state.actions.append(final.action)
    return final.suggestion
