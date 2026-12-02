## Обраний зріз

**Slice C · API-09** — `PATCH /lists/{list_id}/items/{item_id}/purchase`. Діагноз стосується коміту `2651102a2ac3148425d61f98724439ad92b4e0eb` у гілці `lab03/m1-status`.

## Прочитані джерела

- Skill v1 і межі Slice C. [SKILL.md](/D:/ai-labs-m1/.agents/skills/tracker-slice/SKILL.md) · [slices.md](/D:/ai-labs-m1/.agents/skills/tracker-slice/references/slices.md)
- Спільні правила та API-09, вимога FR-06, поле `ShoppingItem.is_purchased`, правила BR-01, BR-02, BR-06, критерії US-06 і рядки простежуваності FR-06. [Спільні правила](/D:/ai-labs-m1/docs/api-contract.md:7) · [API-09](/D:/ai-labs-m1/docs/api-contract.md:376) · [Вимоги](/D:/ai-labs-m1/docs/requirements.md:24) · [Простежуваність](/D:/ai-labs-m1/docs/traceability.csv:19)
- Обробник PATCH, вхідна схема, сервіс зміни стану, запис у SQLite, фікстури й цільові тести. Для пояснення третього падіння також переглянув агрегацію статистики та рядок простежуваності AC-08-03. [main.py](/D:/ai-labs-m1/app/main.py:600) · [schemas.py](/D:/ai-labs-m1/app/schemas.py:205) · [services.py](/D:/ai-labs-m1/app/services.py:270) · [db.py](/D:/ai-labs-m1/app/db.py:481) · [conftest.py](/D:/ai-labs-m1/tests/conftest.py:10) · [Агрегація](/D:/ai-labs-m1/app/db.py:519) · [AC-08-03](/D:/ai-labs-m1/docs/traceability.csv:27)

## Критерії приймання та пов’язані тести

| Критерій | Перевірка |
| --- | --- |
| **AC-06-01** | Обидва переходи `false → true` і `true → false` повертають HTTP 200 та зберігають новий стан. `test_purchase_forward_and_reverse` падає на порівнянні відповіді після зворотного переходу. [test_items.py, рядок 1369](/D:/ai-labs-m1/tests/test_items.py:1369) |
| **AC-06-02 / BR-02** | Усі чотири комбінації допустимі. Повторне встановлення стану зберігає `created_at` і кількість позицій. `test_purchase_repeated_state_matrix` падає на `true → false`. Тест також перевіряє відсутність зайвого SQL `UPDATE` для повторних станів. [test_items.py, рядок 1437](/D:/ai-labs-m1/tests/test_items.py:1437) |
| **AC-06-03** | Відсутнє поле або некоректний тип дає HTTP 422 зі збереженням попереднього стану. Пов’язаний тест `test_purchase_invalid_types`. [test_items.py, рядок 1506](/D:/ai-labs-m1/tests/test_items.py:1506) |
| **AC-08-03** | `test_statistics_after_changes_and_filters` після зняття позначки очікує для категорії 8 кортеж `(1, 0, 1)` та отримує `(1, 1, 0)`. [Сценарій](/D:/ai-labs-m1/tests/test_statistics.py:492) · [Порівняння, рядок 125](/D:/ai-labs-m1/tests/test_statistics.py:125) |

## Першопричина та вплив на статистику

Коміт M1 додав до умови раннього повернення в `update_shopping_item_purchase` гілку `current_item["is_purchased"] is True`. При `true → false` вона спрацьовує незалежно від значення в запиті. Сервіс повертає поточну позицію, а обробник формує HTTP 200 з `is_purchased=true`. Виклик `update_shopping_item_purchase_in_tx` пропускається, тому SQLite зберігає `1` і повторний GET також повертає `true`. [Умова в сервісі](/D:/ai-labs-m1/app/services.py:284) · [Обробник PATCH](/D:/ai-labs-m1/app/main.py:600) · [Запис у SQLite](/D:/ai-labs-m1/app/db.py:481)

Статистика рахує позиції зі збереженим `1` як придбані, а з `0` як непридбані. Через пропущений запис позиція залишається у лічильнику придбаних. Тому категорія 8 має `(1, 1, 0)` замість очікуваного `(1, 0, 1)` у порядку `(усього, придбані, непридбані)`. У підсумку списку також на одну придбану більше й на одну непридбану менше за очікуване. [SQL-агрегація](/D:/ai-labs-m1/app/db.py:519) · [Підсумки списку](/D:/ai-labs-m1/app/services.py:321)

## План виправлення

1. Після підтвердження відновити в `app/services.py` раннє повернення лише за збігу поточного й запитаного станів.
2. Переглянути diff і звірити всі чотири комбінації BR-02. Обидва переходи мають використовувати наявний транзакційний `UPDATE`, а повтори — повертати поточну позицію без запису.
3. Запустити заморожені набори T0 і T1 командою `python -m pytest -q` та перевірити три зафіксовані падіння. Виконати `python -m ruff check app tests --select E4,E7,E9,F,I` і зафіксувати фактичні результати.

## Запропонований мінімальний diff

```diff
diff --git a/app/services.py b/app/services.py
--- a/app/services.py
+++ b/app/services.py
@@ -282,10 +282,7 @@ def update_shopping_item_purchase(
             raise ItemNotFoundError(list_id=list_id, item_id=item_id)
 
         current_item, _ = found
-        if (
-            current_item["is_purchased"] is True
-            or current_item["is_purchased"] is payload.is_purchased
-        ):
+        if current_item["is_purchased"] is payload.is_purchased:
             return ShoppingItemResponse.model_validate(current_item)
 
         updated = update_shopping_item_purchase_in_tx(
```

Файли не редагував, комітів не створював. `pytest` і `ruff` не запускав. Чекаю на підтвердження плану.