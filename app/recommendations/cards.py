import json
from pathlib import Path

from app.db import CATEGORIES
from app.recommendations.config import DEFAULT_CARDS_PATH
from app.recommendations.schemas import CARD_IDS, CategoryCard


def load_category_cards(
    cards_path: str | Path = DEFAULT_CARDS_PATH,
) -> tuple[CategoryCard, ...]:
    path = Path(cards_path)
    raw_data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw_data, list):
        raise ValueError("Файл карток категорій має містити JSON-масив.")

    cards = tuple(CategoryCard.model_validate(item) for item in raw_data)
    if len(cards) != len(CATEGORIES):
        raise ValueError(
            f"Очікується рівно {len(CATEGORIES)} карток категорій, отримано {len(cards)}."
        )

    actual_ids = tuple(card.card_id for card in cards)
    if actual_ids != CARD_IDS:
        raise ValueError(
            "Ідентифікатори карток мають бути C-01..C-10 у зростаючому порядку."
        )

    actual_catalog = tuple(
        (card.category_id, card.name, card.description) for card in cards
    )
    if actual_catalog != CATEGORIES:
        raise ValueError(
            "Картки категорій не відповідають нормативному довіднику app.db.CATEGORIES."
        )

    return cards


def format_card_for_prompt(card: CategoryCard) -> str:
    return (
        f"[{card.card_id}] Категорія {card.category_id} — {card.name}\n"
        f"Опис довідника: {card.description}\n"
        f"Правило: {card.rule_text}"
    )
