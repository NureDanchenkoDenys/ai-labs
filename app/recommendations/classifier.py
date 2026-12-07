import re
from collections.abc import Mapping

from app.db import CATEGORIES
from app.recommendations.schemas import ProviderSuggestion

_APOSTROPHE_TRANSLATION = str.maketrans({"’": "'", "ʼ": "'", "`": "'"})
_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*", re.UNICODE)

# Словник цілих токенів для RuleBasedClassifier (заморожується за development-набором
# data/recommendations-dev.jsonl та описами нормативного довідника requirements.md §4.3).
DEFAULT_CATEGORY_KEYWORDS: Mapping[int, frozenset[str]] = {
    1: frozenset(
        {
            "молоко",
            "коров'яче",
            "козяче",
            "кисломолочний",
            "кисломолочні",
            "кефір",
            "йогурт",
            "сметана",
            "ряжанка",
            "сир",
            "вершкове",
            "масло",
            "вершки",
        }
    ),
    2: frozenset(
        {
            "овочі",
            "зелень",
            "помідори",
            "огірки",
            "броколі",
            "кріп",
            "кропу",
            "петрушка",
            "картопля",
            "морква",
            "цибуля",
            "капуста",
            "перець",
            "часник",
            "буряк",
        }
    ),
    3: frozenset(
        {
            "фрукти",
            "ягоди",
            "яблука",
            "банани",
            "груші",
            "вишні",
            "вишня",
            "полуниця",
            "малина",
            "чорниця",
            "апельсини",
            "лимони",
            "виноград",
        }
    ),
    4: frozenset(
        {
            "м'ясо",
            "птиця",
            "куряче",
            "курятина",
            "курка",
            "індичка",
            "філе",
            "свинина",
            "яловичина",
            "риба",
            "лосось",
            "морепродукти",
            "креветки",
            "фарш",
        }
    ),
    5: frozenset(
        {
            "хліб",
            "лаваш",
            "несолодкі",
            "несолодка",
            "булочки",
            "випічка",
            "батон",
            "багет",
            "пшеничний",
            "житній",
            "нарізний",
        }
    ),
    6: frozenset(
        {
            "крупи",
            "крупа",
            "рис",
            "гречка",
            "ядриця",
            "пластівці",
            "макаронні",
            "макарони",
            "спагеті",
            "вермішель",
            "пшоно",
            "булгур",
            "перловка",
        }
    ),
    7: frozenset(
        {
            "рослинні",
            "рослинний",
            "рослинне",
            "напій",
            "напої",
            "вівсяне",
            "вівсяний",
            "вівсяні",
            "соєве",
            "соєвий",
            "соєві",
            "мигдальне",
            "мигдальний",
            "мигдальні",
            "замінник",
            "замінники",
        }
    ),
    8: frozenset(
        {
            "соус",
            "соуси",
            "соусів",
            "приправи",
            "приправ",
            "приправа",
            "спеції",
            "кулінарні",
            "кулінарне",
            "суміш",
            "суміші",
            "приготування",
            "страв",
            "карі",
            "кокосове",
            "маринад",
        }
    ),
    9: frozenset(
        {
            "побутова",
            "хімія",
            "мийні",
            "мийний",
            "миття",
            "чистильні",
            "чистильний",
            "очищення",
            "засіб",
            "засоби",
            "прання",
            "посуду",
            "поверхонь",
            "порошок",
            "гель",
        }
    ),
    10: frozenset(
        {
            "кондитерські",
            "цукерки",
            "шоколад",
            "печиво",
            "торти",
            "торт",
            "солодощі",
            "солодке",
            "солодка",
            "тістечка",
            "вафлі",
            "зефір",
        }
    ),
}

_CATEGORY_NAME_BY_ID: Mapping[int, str] = {
    category_id: name for category_id, name, _ in CATEGORIES
}


def normalize_text(text: str) -> str:
    normalized = text.strip().translate(_APOSTROPHE_TRANSLATION).casefold()
    return _WHITESPACE_RE.sub(" ", normalized)


def tokenize_text(text: str) -> tuple[str, ...]:
    normalized = normalize_text(text)
    return tuple(_TOKEN_RE.findall(normalized))


def _truncate_reason(text: str, limit: int = 160) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


class RuleBasedClassifier:
    """Базовий детермінований класифікатор за цілими токенами (requirements.md §9)."""

    def __init__(
        self,
        category_keywords: Mapping[int, frozenset[str]] | None = None,
    ) -> None:
        source = (
            DEFAULT_CATEGORY_KEYWORDS
            if category_keywords is None
            else category_keywords
        )
        self._keywords: dict[int, frozenset[str]] = {
            category_id: frozenset(normalize_text(word) for word in words)
            for category_id, words in source.items()
        }

    def score(self, item_name: str) -> dict[int, tuple[str, ...]]:
        tokens = set(tokenize_text(item_name))
        matches: dict[int, tuple[str, ...]] = {}
        for category_id in sorted(self._keywords):
            matched = tuple(sorted(tokens & self._keywords[category_id]))
            matches[category_id] = matched
        return matches

    def classify(self, item_name: str) -> ProviderSuggestion:
        matches = self.score(item_name)
        best_score = max((len(words) for words in matches.values()), default=0)

        if best_score == 0:
            return ProviderSuggestion(
                status="needs_clarification",
                category_id=None,
                reason=(
                    "Ключових слів категорій не знайдено; уточніть назву "
                    "або призначення товару."
                ),
            )

        winners = [
            category_id
            for category_id, words in matches.items()
            if len(words) == best_score
        ]

        if len(winners) > 1:
            tied_labels = ", ".join(
                f"{cid} ({_CATEGORY_NAME_BY_ID[cid]})" for cid in winners[:3]
            )
            reason = _truncate_reason(
                f"Рівна кількість збігів ({best_score}) для категорій: "
                f"{tied_labels}; потрібне уточнення."
            )
            return ProviderSuggestion(
                status="needs_clarification",
                category_id=None,
                reason=reason,
            )

        winner_id = winners[0]
        matched_words = ", ".join(matches[winner_id])
        winner_name = _CATEGORY_NAME_BY_ID[winner_id]
        reason = _truncate_reason(
            f"Збіг ключових слів категорії «{winner_name}»: {matched_words}."
        )
        return ProviderSuggestion(
            status="suggested",
            category_id=winner_id,
            reason=reason,
        )
