from collections.abc import Sequence

from app.recommendations.classifier import normalize_text, tokenize_text
from app.recommendations.schemas import CategoryCard


class CardRetriever:
    """Відбирає до двох найбільш релевантних карток категорій C-01..C-10.

    Доменна адаптація (D-14): у довіднику покупок немає фіктивної категорії
    `other`, тому за відсутності додатних збігів повертається порожній список.
    """

    def __init__(self, cards: Sequence[CategoryCard]) -> None:
        self._cards: tuple[CategoryCard, ...] = tuple(cards)
        self._normalized_keywords: dict[str, tuple[str, ...]] = {
            card.card_id: tuple(normalize_text(kw) for kw in card.keywords)
            for card in self._cards
        }

    @property
    def cards(self) -> tuple[CategoryCard, ...]:
        return self._cards

    def score_card(self, item_name: str, card: CategoryCard) -> int:
        normalized_name = normalize_text(item_name)
        tokens = tokenize_text(item_name)
        hits = 0

        for keyword in self._normalized_keywords[card.card_id]:
            if " " in keyword:
                if keyword in normalized_name:
                    hits += 1
            elif len(keyword) >= 3:
                if any(token.startswith(keyword) for token in tokens):
                    hits += 1
            else:
                if keyword in tokens:
                    hits += 1

        return hits

    def score_all(self, item_name: str) -> list[tuple[CategoryCard, int]]:
        scored = [(card, self.score_card(item_name, card)) for card in self._cards]
        scored.sort(key=lambda pair: (-pair[1], pair[0].category_id))
        return scored

    def retrieve(self, item_name: str, top_k: int = 2) -> list[CategoryCard]:
        if top_k < 1:
            return []
        scored = self.score_all(item_name)
        return [card for card, score in scored if score > 0][:top_k]
