# API контракт системи списків покупок

**Версія:** `lab04-spec` (оновлено `API-11` для ЛР4 на основі `lab01-spec`). **Команда:** Данченко Денис; Пархоменко Олександр.

Контракт описує десять базових маршрутів `FR-01`–`FR-08` (`API-01`–`API-10`) і маршрут семантичної рекомендації категорії `FR-09` (`API-11`, реалізований у ЛР4). Схеми, нормалізація, допустимі поля й бізнес-правила визначені у [requirements.md](requirements.md), розділи 4–6 (включно з проєктними рішеннями `D-11`–`D-15`).

## 1 Спільні правила

- Базова локальна адреса майбутнього застосунку: http://127.0.0.1:8000. Body запитів — JSON-об’єкт із Content-Type: application/json; відповіді з тілом — application/json. DELETE 204 не містить тіла й не потребує JSON Content-Type відповіді.
- Доступ локальний, авторизаційні заголовки та ролі не вводяться. Імена авторів роботи не використовуються як акаунти системи.
- Path list_id і item_id — додатні десяткові цілі від 1 до 2147483647; недопустимий формат або межа дає 422. JSON integer-поля не приймають boolean, дроби або числові рядки.
- GET і DELETE не приймають body. Маршрути без описаних query-параметрів не приймають query. Зайві та повторені query-параметри — 422.
- Невідомі, системні та недозволені body-поля відхиляються з 422. Null не допускається в поточних вхідних полях.
- Усі зміни атомарні; порядок виявлення помилок заданий BR-06. Необроблені збої дають 500 internal_error без часткового запису. Деталі винятків або стек не повертаються користувачу.
- У Create успіх — 201; GET і PATCH — 200; видалення — 204. Відсутній ресурс — 404; некоректний вхід — 422; непідтримуваний Content-Type у запиті з тілом — 415. Для невідомого методу або шляху застосовуються стандартні 405 або 404 маршрутизації. Бізнес-коду 409 у поточній моделі немає, оскільки всі переходи покупки допустимі.
- GET /lists/{list_id} повертає метадані списку та вкладений масив items. Окремий маршрут читання однієї позиції не потрібний для погоджених FR.

### Формат помилки

Усі прикладні помилки й помилки валідації адаптуються до одного формату. code є стабільним машинним кодом, message — зрозумілим поясненням, fields — масивом об’єктів field/message (порожнім для загальної помилки). Повторювані помилки одного типу мають однаковий HTTP-код.

```json
{
  "detail": {
    "code": "validation_error",
    "message": "Кількість повинна бути додатною.",
    "fields": [
      {
        "field": "body.quantity",
        "message": "Мінімум 0.001; для шт/уп потрібне ціле."
      }
    ]
  }
}
```

| HTTP | detail.code | Умова |
| --- | --- | --- |
| 422 | validation_error | Форма, тип, діапазон, обов’язковість, зайве поле або некоректна пара quantity/unit |
| 422 | category_not_found | Категорія з коректним integer id не входить у довідник |
| 404 | list_not_found | Список не існує |
| 404 | item_not_found | Позиція відсутня або не належить списку |
| 415 | unsupported_media_type | Тип вхідного тіла не application/json |
| 500 | internal_error | Внутрішній збій; незавершений запис відкочується |
| 503 | ai_unavailable | Для `API-11`: недоступність підсистеми рекомендацій унаслідок критичної помилки її ініціалізації (наприклад, невалідний `AI_PROVIDER`/`AI_MODE` або пошкоджені/відсутні картки в активному режимі). Ручний вибір категорії та базові маршрути `API-01`–`API-10` (`FR-01`–`FR-08`) залишаються повністю доступними (`NFR-05`). Помилки безпосередньо провайдера (`timeout`, `unavailable`, `invalid_output`) і режим `disabled` повертають `HTTP 200` із `rule_based` fallback (`D-11`) |

### Приклади та спільні об’єкти

Часи й id нижче — синтетичні. Кожен приклад є окремим сценарієм; Create демонструє стан до існування показаного id, решта сценаріїв використовує початкові fixtures. У базовому fixture є список 10 і дві позиції 101 та 102; інших списків і позицій немає. Успішні об’єкти не містять полів, не визначених контрактом.

ShoppingList:

```json
{
  "id": 10,
  "name": "На тиждень",
  "created_at": "2026-11-19T16:00:00Z"
}
```

ShoppingItem:

```json
{
  "id": 101,
  "list_id": 10,
  "name": "Молоко",
  "quantity": 2,
  "unit": "л",
  "category_id": 1,
  "is_purchased": false,
  "created_at": "2026-11-19T16:01:00Z"
}
```

## 2 Поточні маршрути

| № | Метод і шлях | Призначення | FR |
| --- | --- | --- | --- |
| 1 | GET /health | Перевірка запуску HTTP API | NFR-01 |
| 2 | GET /categories | Читання фіксованого довідника | FR-02, FR-04, FR-07, FR-08 |
| 3 | POST /lists | Створення списку | FR-01 |
| 4 | GET /lists | Перегляд списків | FR-03 |
| 5 | GET /lists/{list_id} | Метадані та позиції списку, фільтрація | FR-03, FR-07 |
| 6 | POST /lists/{list_id}/items | Створення позиції | FR-02 |
| 7 | PATCH /lists/{list_id}/items/{item_id} | Зміна основних полів | FR-04 |
| 8 | DELETE /lists/{list_id}/items/{item_id} | Видалення позиції | FR-05 |
| 9 | PATCH /lists/{list_id}/items/{item_id}/purchase | Зміна придбання | FR-06 |
| 10 | GET /lists/{list_id}/statistics | Загальна статистика й категорії | FR-08 |

### API-01 GET /health

**Вхід:** path/query/body відсутні. **Запит:** GET /health.

**Успіх 200:** технічна готовність маршрутизації процесу, без перевірки AI або гарантії доступності БД.

```json
{
  "status": "ok"
}
```

**Помилки:** 422 при зайвому query/body, 500 при внутрішньому збої. Стандартний формат спільний.

### API-02 GET /categories

**Вхід:** path/query/body відсутні. **Запит:** GET /categories.

**Успіх 200:** усі десять об’єктів Category, порядок id ASC. Кожен має integer id, string name і string description. Нормативний довідник визначено в requirements.md, розділ 4.3. Повний приклад відповіді:

```json
[
  {
    "id": 1,
    "name": "Молочні продукти",
    "description": "Молоко тваринного походження, кисломолочні продукти, сир, вершкове масло. Рослинні замінники належать до категорії 7."
  },
  {
    "id": 2,
    "name": "Овочі",
    "description": "Свіжі та заморожені овочі, зелень. Готові соуси належать до категорії 8."
  },
  {
    "id": 3,
    "name": "Фрукти",
    "description": "Свіжі та заморожені фрукти, ягоди."
  },
  {
    "id": 4,
    "name": "М’ясо та риба",
    "description": "М’ясо, птиця, риба та морепродукти."
  },
  {
    "id": 5,
    "name": "Хліб та випічка",
    "description": "Хліб, лаваш, несолодкі булочки та інша несолодка випічка. Солодощі належать до категорії 10."
  },
  {
    "id": 6,
    "name": "Крупи та макаронні вироби",
    "description": "Рис, гречка, інші крупи, пластівці та макаронні вироби."
  },
  {
    "id": 7,
    "name": "Рослинні напої",
    "description": "Рослинні замінники питного молока: вівсяні, соєві, мигдальні та інші напої. Кулінарне кокосове молоко для соусів належить до категорії 8."
  },
  {
    "id": 8,
    "name": "Продукти для приготування страв",
    "description": "У цьому довіднику: готові соуси, приправи, кулінарні суміші та кокосове молоко для приготування страв. Свіжі овочі, м’ясо і крупи зберігають свої окремі категорії."
  },
  {
    "id": 9,
    "name": "Побутова хімія",
    "description": "Мийні й чистильні засоби для дому, прання та посуду. Харчові продукти сюди не належать."
  },
  {
    "id": 10,
    "name": "Кондитерські вироби",
    "description": "Цукерки, шоколад, печиво, торти та інші солодощі, зокрема солодка випічка."
  }
]
```

**Помилки:** 422 при зайвому вході; 500 при збої читання/початкового наповнення. Категорії не створюються через цей маршрут.

### API-03 POST /lists

**Вхід:** query/path немає; body містить обов’язкове name, інші поля заборонені. Умови довжини — контракт ShoppingList.

**Запит:** POST /lists

```json
{
  "name": "  На тиждень  "
}
```

**Успіх 201:**

```json
{
  "id": 10,
  "name": "На тиждень",
  "created_at": "2026-11-19T16:00:00Z"
}
```

**Помилки:** 422 validation_error, 415 unsupported_media_type, 500 internal_error. Приклад: body {"name":"   "} → 422:

```json
{
  "detail": {
    "code": "validation_error",
    "message": "Назва списку не може бути порожньою.",
    "fields": [
      {
        "field": "body.name",
        "message": "Після видалення крайніх пробілів потрібен щонайменше 1 символ."
      }
    ]
  }
}
```

### API-04 GET /lists

**Вхід:** path/query/body немає. **Запит:** GET /lists.

**Успіх 200:** масив ShoppingList без вкладених позицій, порядок (created_at, id) ASC. За відсутності списків — []. Для fixture:

```json
[
  {
    "id": 10,
    "name": "На тиждень",
    "created_at": "2026-11-19T16:00:00Z"
  }
]
```

**Помилки:** 422 при зайвому вході; 500 internal_error.

### API-05 GET /lists/{list_id}

**Path:** list_id. **Body:** відсутнє. **Необов’язкові query:** category_id (додатний integer із довідника), is_purchased (рівно true або false у URL). Правила AND, відсутності збігів і порядку — BR-04. Без фільтрів повертаються всі позиції вибраного списку.

**Запит:** GET /lists/10?category_id=1&is_purchased=false

**Успіх 200:** ShoppingList з додатковим полем items — масив ShoppingItem, що відповідає фільтрам. Метадані самого списку не змінюються.

```json
{
  "id": 10,
  "name": "На тиждень",
  "created_at": "2026-11-19T16:00:00Z",
  "items": [
    {
      "id": 101,
      "list_id": 10,
      "name": "Молоко",
      "quantity": 2,
      "unit": "л",
      "category_id": 1,
      "is_purchased": false,
      "created_at": "2026-11-19T16:01:00Z"
    }
  ]
}
```

При GET /lists/10 без фільтрів у базовому fixture items містить item 101 та item 102. Для наявного порожнього списку або відсутності збігів items=[].

**Помилки:** 404 list_not_found; 422 validation_error або category_not_found; 500 internal_error. GET /lists/999 → 404:

```json
{
  "detail": {
    "code": "list_not_found",
    "message": "Список 999 не знайдено.",
    "fields": []
  }
}
```

### API-06 POST /lists/{list_id}/items

**Path:** list_id. **Query:** відсутні. **Body:** обов’язкові name, quantity, unit, category_id; жодних додаткових полів. Типи, межі та зв’язки — контракт ShoppingItem і BR-01. Стан автоматично false.

**Запит:** POST /lists/10/items

```json
{
  "name": "Молоко",
  "quantity": 2,
  "unit": "л",
  "category_id": 1
}
```

**Успіх 201:**

```json
{
  "id": 101,
  "list_id": 10,
  "name": "Молоко",
  "quantity": 2,
  "unit": "л",
  "category_id": 1,
  "is_purchased": false,
  "created_at": "2026-11-19T16:01:00Z"
}
```

**Помилки:** 404 list_not_found; 422 validation_error або category_not_found; 415 unsupported_media_type; 500 internal_error. Приклад з quantity=0 у наявному списку → 422:

```json
{
  "detail": {
    "code": "validation_error",
    "message": "Кількість поза допустимими межами.",
    "fields": [
      {
        "field": "body.quantity",
        "message": "Має бути від 0.001 до 10000 з урахуванням одиниці вимірювання."
      }
    ]
  }
}
```

### API-07 PATCH /lists/{list_id}/items/{item_id}

**Path:** list_id, item_id. **Query:** немає. **Body:** будь-яка підмножина name, quantity, unit, category_id. Порожнє {} допустиме; відсутній body — 422. Null, is_purchased і системні поля заборонені. Відсутні поля залишаються без змін; перевіряється кінцева пара quantity/unit. Повна семантика та атомарність — BR-03.

**Запит:** PATCH /lists/10/items/101

```json
{
  "name": "Молоко безлактозне"
}
```

**Успіх 200:** повний поточний ShoppingItem:

```json
{
  "id": 101,
  "list_id": 10,
  "name": "Молоко безлактозне",
  "quantity": 2,
  "unit": "л",
  "category_id": 1,
  "is_purchased": false,
  "created_at": "2026-11-19T16:01:00Z"
}
```

**Помилки:** 404 list_not_found або item_not_found; 422 validation_error або category_not_found; 415 unsupported_media_type; 500 internal_error. Приклад body {"name":"Нова назва","quantity":0} → 422; початкова назва Молоко залишається без змін:

```json
{
  "detail": {
    "code": "validation_error",
    "message": "Оновлення відхилено без збереження змін.",
    "fields": [
      {
        "field": "body.quantity",
        "message": "Недопустима кількість."
      }
    ]
  }
}
```

### API-08 DELETE /lists/{list_id}/items/{item_id}

**Path:** list_id, item_id. **Query/body:** відсутні. **Запит:** DELETE /lists/10/items/101.

**Успіх 204:** тіло відповіді відсутнє. Після успіху позиція не повертається при читанні, статистика її не рахує. Дозволено для обох станів покупки.

**Помилки:** 404 list_not_found або item_not_found; 422 для некоректного path/зайвого входу; 500 internal_error. Повторний DELETE після успіху → 404:

```json
{
  "detail": {
    "code": "item_not_found",
    "message": "Позицію 101 у списку 10 не знайдено.",
    "fields": []
  }
}
```

### API-09 PATCH /lists/{list_id}/items/{item_id}/purchase

**Path:** list_id, item_id. **Query:** немає. **Body:** рівно одне обов’язкове boolean-поле is_purchased. Матриця всіх чотирьох переходів — BR-02. {} та null не допускаються для цієї операції.

**Запит:** PATCH /lists/10/items/101/purchase

```json
{
  "is_purchased": true
}
```

**Успіх 200:**

```json
{
  "id": 101,
  "list_id": 10,
  "name": "Молоко",
  "quantity": 2,
  "unit": "л",
  "category_id": 1,
  "is_purchased": true,
  "created_at": "2026-11-19T16:01:00Z"
}
```

Повторний запит з true повертає ту саму позицію без нових записів; наступний запит з false знімає позначку.

**Помилки:** 404 list_not_found або item_not_found; 422 validation_error; 415 unsupported_media_type; 500 internal_error. Приклад body {"is_purchased":"true"} → 422:

```json
{
  "detail": {
    "code": "validation_error",
    "message": "Стан придбання має бути boolean.",
    "fields": [
      {
        "field": "body.is_purchased",
        "message": "Передайте JSON true або false без лапок."
      }
    ]
  }
}
```

### API-10 GET /lists/{list_id}/statistics

**Path:** list_id. **Query/body:** відсутні. Статистика описана BR-05: весь вибраний список, усі десять категорій, без застосування попередніх фільтрів. Підсумки — невід’ємні integer-лічильники позицій.

**Запит:** GET /lists/10/statistics

**Успіх 200:** list_id, total_items, purchased_items, unpurchased_items та categories. Кожен категорійний рядок має category_id, category_name й три аналогічні лічильники. Для базового fixture:

```json
{
  "list_id": 10,
  "total_items": 2,
  "purchased_items": 1,
  "unpurchased_items": 1,
  "categories": [
    {
      "category_id": 1,
      "category_name": "Молочні продукти",
      "total_items": 1,
      "purchased_items": 0,
      "unpurchased_items": 1
    },
    {
      "category_id": 2,
      "category_name": "Овочі",
      "total_items": 0,
      "purchased_items": 0,
      "unpurchased_items": 0
    },
    {
      "category_id": 3,
      "category_name": "Фрукти",
      "total_items": 1,
      "purchased_items": 1,
      "unpurchased_items": 0
    },
    {
      "category_id": 4,
      "category_name": "М’ясо та риба",
      "total_items": 0,
      "purchased_items": 0,
      "unpurchased_items": 0
    },
    {
      "category_id": 5,
      "category_name": "Хліб та випічка",
      "total_items": 0,
      "purchased_items": 0,
      "unpurchased_items": 0
    },
    {
      "category_id": 6,
      "category_name": "Крупи та макаронні вироби",
      "total_items": 0,
      "purchased_items": 0,
      "unpurchased_items": 0
    },
    {
      "category_id": 7,
      "category_name": "Рослинні напої",
      "total_items": 0,
      "purchased_items": 0,
      "unpurchased_items": 0
    },
    {
      "category_id": 8,
      "category_name": "Продукти для приготування страв",
      "total_items": 0,
      "purchased_items": 0,
      "unpurchased_items": 0
    },
    {
      "category_id": 9,
      "category_name": "Побутова хімія",
      "total_items": 0,
      "purchased_items": 0,
      "unpurchased_items": 0
    },
    {
      "category_id": 10,
      "category_name": "Кондитерські вироби",
      "total_items": 0,
      "purchased_items": 0,
      "unpurchased_items": 0
    }
  ]
}
```

**Помилки:** 404 list_not_found; 422 при некоректному path або будь-якому query/body; 500 internal_error. Для порожнього наявного списку та його категорій — 200 із нулями; для GET /lists/999/statistics → 404:

```json
{
  "detail": {
    "code": "list_not_found",
    "message": "Список 999 не знайдено.",
    "fields": []
  }
}
```

## 3 Операція рекомендації категорії ЛР4

### API-11 POST /recommendations/category

Маршрут реалізує `FR-09` (`US-09`, `BR-07`) і не виконує жодних операцій запису до БД (`shopping_lists`, `shopping_items` та `categories` залишаються незмінними). Контракт оновлено проєктними рішеннями `D-11`–`D-14` (розширена плоска схема відповіді й `HTTP 200` із `rule_based` fallback при провайдерних збоях не є абсолютно зворотно сумісними з чернеткою `lab01-spec`).

**Path/query:** відсутні (будь-які query-параметри відхиляються з `422` до звернення до провайдера). **Content-Type:** обов’язково `application/json` (інакше `415 unsupported_media_type` до звернення до провайдера). **Body:** JSON-об’єкт із єдиним обов’язковим полем `name` (правила `ShoppingItem.name`: `strip()`, `1..160` символів Unicode, `strict=True`, `extra="forbid"`, `null` заборонено). Клієнт не передає власний список категорій: сервіс використовує фіксований довідник із БД і картки `C-01`–`C-10` із `data/category_cards.json`.

**Запит:** `POST /recommendations/category`

```json
{
  "name": "Вівсяне молоко без цукру"
}
```

**Структура успішної та резервної відповіді (`HTTP 200`):**

| Поле | Тип | Хто формує | Опис і обмеження |
| --- | --- | --- | --- |
| `status` | `"suggested" \| "needs_clarification"` | Провайдер або `RuleBasedClassifier` | Статус рекомендації |
| `category_id` | `integer (1..10) \| null` | Провайдер або `RuleBasedClassifier` | Обов’язково `1..10` для `suggested`; обов’язково `null` для `needs_clarification` |
| `category_name` | `string \| null` | **Лише сервер** (з довідника БД) | Точна назва категорії з БД для `suggested`; `null` для `needs_clarification` |
| `reason` | `string` (`1..160` після `strip()`) | Провайдер або `RuleBasedClassifier` | Стисле пояснення вибору або потреби уточнення |
| `source` | `"llm" \| "mock" \| "rule_based"` | **Лише сервер** | Джерело фінальної поради |
| `fallback_used` | `boolean` | **Лише сервер** | `false` при успішній відповіді `mock`/`llm`; `true` при переході на `RuleBasedClassifier` або `provider=disabled` |
| `error_code` | `"timeout" \| "invalid_output" \| "unavailable" \| "disabled" \| null` | **Лише сервер** | `null` при успішній відповіді провайдера; машиночитана причина при `fallback_used=true` |
| `needs_review` | `boolean` | **Лише сервер** | Завжди `true` — остаточне рішення приймає людина |
| `retrieved_card_ids` | `list[string]` | **Лише сервер** | Ідентифікатори карток (`C-01`–`C-10`), тексти яких фактично включено до промпту після початку обробки виклику провайдером (не стверджується підтверджена доставка на віддалений сервер). Якщо провайдер відсутній, бюджет вичерпано до відправлення або синхронний виклик перервано за тайм-аутом у черзі до початку обробки — картка не додається й повертається `[]` |
| `latency_ms` | `number >= 0` | **Лише сервер** | Виміряний час обробки запиту сервісом рекомендацій у мілісекундах |

**Приклад `200` (успішна відповідь провайдера `mock`):**

```json
{
  "status": "suggested",
  "category_id": 7,
  "category_name": "Рослинні напої",
  "reason": "Назва описує рослинний замінник питного молока.",
  "source": "mock",
  "fallback_used": false,
  "error_code": null,
  "needs_review": true,
  "retrieved_card_ids": ["C-07", "C-01"],
  "latency_ms": 0.85
}
```

**Приклад `200` для неоднозначного тексту «Крем» (`needs_clarification`, режим `disabled`):**

```json
{
  "status": "needs_clarification",
  "category_id": null,
  "category_name": null,
  "reason": "Недостатньо контексту для однозначної категорії; уточніть призначення товару.",
  "source": "rule_based",
  "fallback_used": true,
  "error_code": "disabled",
  "needs_review": true,
  "retrieved_card_ids": [],
  "latency_ms": 0.12
}
```

**Класифікація збоїв і резервна відповідь (`HTTP 200` + `rule_based` fallback):**

- **Внутрішня схема провайдера (`ProviderSuggestion`):** поля `status`, `category_id` (обов’язкове поле — ціле `1..10` для `suggested` або явний `null` для `needs_clarification`; відсутнє поле `category_id` відхиляється), `reason` (`1..160` символів).
- **Порушення зовнішнього HTTP-конверта або тексту моделі (`invalid_output`):** стиснута відповідь (`Content-Encoding != identity`, відхиляється до декодування; запит надсилає `Accept-Encoding: identity`), надмірний `Content-Length` або фактичний сирий HTTP 200 конверт Ollama `> 65536` байт (потокове читання `iter_raw`/`aiter_raw` із перевіркою розміру фрагмента до додавання в буфер), пошкоджений зовнішній JSON або відсутнє рядкове поле `response`, сира відповідь моделі `> 4096` байт UTF-8 (до парсингу JSON), невалідний внутрішній JSON, Markdown-обгортка, зайве поле (`execute`, `command`, `source` тощо), невірний тип (`true`/`false`/`7.0`/`"7"` для `category_id`), `category_id` поза `1..10`, неузгоджена пара `(status, category_id)`, порожній або `> 160` символів `reason`, заборонена чи повторна дія агента → `HTTP 200`, `source="rule_based"`, `fallback_used=true`, `error_code="invalid_output"`.
- **Перевищення дедлайну виклику (`timeout`):** наскрізний дедлайн одного асинхронного виклику провайдера `LLM_TIMEOUT_SECONDS` (скінченне число у межах `(0, 8.0]`, типово `8.0` с через `asyncio.wait_for` із закриттям потоку; для двокрокового агента сумарно до `2 × 8.0 = 16.0` с) → `HTTP 200`, `source="rule_based"`, `fallback_used=true`, `error_code="timeout"`.
- **Недоступність або бюджет провайдера (`unavailable`):** транспортна помилка, HTTP-статус `!= 200` (включно з `302` редіректом, який не переслідується), відсутній провайдер, некоректні змінні `LLM_*` (включно з некоректним портом або забороненим URL) при `AI_PROVIDER=llm` або вичерпання спільного бюджету `CallBudget` (до `30` викликів у межах одного експериментального контексту `ExperimentBudgetContext`) → `HTTP 200`, `source="rule_based"`, `fallback_used=true`, `error_code="unavailable"`.
- **Вимкнений провайдер (`AI_PROVIDER=disabled`):** `HTTP 200`, `source="rule_based"`, `fallback_used=true`, `error_code="disabled"`, `retrieved_card_ids=[]`, `0` викликів провайдера.
- Автоматичні повтори запиту до провайдера заборонені. Внутрішнє поле `action` агентного режиму не повертається у зовнішній відповіді HTTP.

**Помилки HTTP:** `422 validation_error` (некоректне тіло, межі `name`, зайві поля або query-параметри — відхиляється до виклику провайдера), `415 unsupported_media_type` (не `application/json` — до виклику провайдера), `503 ai_unavailable` (недоступність підсистеми рекомендацій унаслідок критичної помилки її ініціалізації — наприклад, невалідні `AI_PROVIDER`/`AI_MODE` або пошкоджені картки в активному режимі; ручний вибір категорії та `API-01`–`API-10` залишаються повністю доступними), `500 internal_error` (непередбачений внутрішній збій без витоку стеку).

Для збереження позиції користувач надсилає обрану `category_id` у звичайному `POST /lists/{list_id}/items` або `PATCH /lists/{list_id}/items/{item_id}`. Автоматичного прийняття рекомендації та автоматичного запису в БД немає.


## 4 Розподіл відповідальності за документ

Данченко Денис: API-01, API-02, API-04, API-05, API-10 — п’ять GET-операцій, фільтри, статистика та схеми їхніх відповідей. Пархоменко Олександр: API-03, API-06, API-07, API-08, API-09 — п’ять поточних операцій запису, коди помилок і атомарність. Майбутню API-11 та загальні правила обидва учасники узгоджують спільно.
