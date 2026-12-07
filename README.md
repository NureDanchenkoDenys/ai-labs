# Інтелектуальна система керування списком покупок

Навчальний проєкт із дисципліни «Штучний інтелект у програмній інженерії» (ЛР №1–№4).

**Команда:** Данченко Денис; Пархоменко Олександр.  
**Базова специфікація (ЛР1):** `lab01-spec` (19.11.2026).  
**Перевірена версія ЛР3:** `lab03-verified` (`25e2ca4`).  
**Поточний етап (ЛР4, `lab04/development`):** до базового REST API (`FR-01`–`FR-08`, `API-01`–`API-10`) додано ізольований AI-компонент рекомендації категорій `FR-09` (`API-11 POST /recommendations/category`) із базовим і двокроковим агентним режимами, відтворюваним офлайн-оцінюванням, тестами безпеки `A1–A4` та Skill `tracker-slice` v2.

## Мета та функціональність системи

Система є локальним вебсервісом для ведення списків покупок на **Python, FastAPI, Pydantic, SQLite, pytest** із документацією Swagger UI (`/docs`). Користувач може:

- створювати іменовані списки покупок і переглядати їх (`FR-01`, `FR-03`);
- читати фіксований довідник із 10 категорій товарів (`API-02`);
- додавати товарні позиції з назвою, кількістю, одиницею вимірювання (`шт`, `кг`, `г`, `л`, `мл`, `уп`) та категорією (`FR-02`);
- частково редагувати поля позиції з атомарною перевіркою та rollback при помилці (`FR-04`);
- видаляти позиції (`FR-05`) та змінювати стан придбання у двох напрямках (`FR-06`);
- фільтрувати позиції списку за `category_id` та `is_purchased` з логічним `AND` (`FR-07`);
- отримувати загальну та покатегорійну статистику позицій у списку (`FR-08`);
- отримувати рекомендацію категорії товару через `API-11 POST /recommendations/category` у базовому або агентному режимі (`FR-09`) із `needs_review=true`, без автоматичного запису до БД та з контрольованим fallback на `RuleBasedClassifier`.

> Усі базові операції `FR-01`–`FR-08` працюють повністю незалежно від доступності AI (`NFR-05`). Поза обсягом проєкту залишаються автентифікація, ролі, ціни, бюджет, пріоритети товарів, видалення чи перейменування списків і редагування довідника категорій через API (див. [docs/requirements.md](docs/requirements.md)).

## Реалізовані HTTP-маршрути (`API-01`–`API-11`)

Повні схеми запитів, відповідей і формат помилок (`detail.code`, `detail.message`, `detail.fields`) визначено в [docs/api-contract.md](docs/api-contract.md).

| ID | Метод і шлях | Призначення | Вимоги |
| --- | --- | --- | --- |
| `API-01` | `GET /health` | Перевірка запуску HTTP API | `NFR-01` |
| `API-02` | `GET /categories` | Читання фіксованого довідника (10 категорій) | `FR-02`, `FR-04`, `FR-07`, `FR-08`, `FR-09` |
| `API-03` | `POST /lists` | Створення списку | `FR-01` |
| `API-04` | `GET /lists` | Перегляд списків | `FR-03` |
| `API-05` | `GET /lists/{list_id}` | Метадані та позиції списку, фільтрація | `FR-03`, `FR-07` |
| `API-06` | `POST /lists/{list_id}/items` | Створення позиції | `FR-02` |
| `API-07` | `PATCH /lists/{list_id}/items/{item_id}` | Зміна основних полів | `FR-04` |
| `API-08` | `DELETE /lists/{list_id}/items/{item_id}` | Видалення позиції | `FR-05` |
| `API-09` | `PATCH /lists/{list_id}/items/{item_id}/purchase` | Зміна придбання | `FR-06` |
| `API-10` | `GET /lists/{list_id}/statistics` | Загальна статистика й категорії | `FR-08` |
| `API-11` | `POST /recommendations/category` | Рекомендація категорії (базовий / агентний режим, без запису в БД) | `FR-09`, `NFR-05`, `NFR-07` |

## Як працюють правила класифікації та картки категорій (ЛР4)

- **`RuleBasedClassifier` (`app/recommendations/classifier.py`):** нормалізує вхідну назву (`strip()`, `casefold()`, уніфікація апострофів, стиснення пробілів), виділяє слова-токени (послідовності Unicode-літер із збереженням внутрішнього апострофа) та рахує кількість унікальних збігів із замороженим словником цілих токенів для 10 категорій (сформованим виключно на 20 `development`-прикладах і описах довідника `docs/requirements.md §4.3`). Повертає єдину категорію з максимальним додатним рахунком; при `0` збігів або рівності максимумів повертає `status="needs_clarification"` із `category_id=null`.
- **Картки категорій (`data/category_cards.json`) та `CardRetriever` (`app/recommendations/retriever.py`):** 10 карток `C-01`–`C-10` із точними `category_id`, `name`, `description` довідника, правилами розмежування та ключовими основами. `CardRetriever` відбирає до 2 карток із найбільшим додатним числом збігів (тай-брейк — `category_id ASC`); за 0 збігів повертає `[]` (доменна адаптація `D-14`).
- **Режими та перемикачі середовища (`app/recommendations/config.py`):**
  - `AI_PROVIDER`: `disabled` (типово для локального запуску без мережі), `mock` (сценарний `MockLLM` із прямим асинхронним `agenerate()`), `llm` (опційний локальний асинхронний адаптер `OllamaProvider`: скінченний дедлайн `(0, 8.0]` с на 1 виклик, єдиний бюджет `ExperimentBudgetContext` / `CallBudget` `<= 30` викликів у межах одного експериментального запуску, `http://` лише для loopback і обов’язковий `https://` для дозволених віддалених хостів незалежно від ключа, `trust_env=False`, `follow_redirects=False`, `Accept-Encoding: identity` та потокове обмеження сирого HTTP-конверта `<= 65536` байт).
  - `AI_MODE`: `basic` (типово — 1 виклик провайдера із до 2 дібраними картками) або `agent` (двокроковий агент: `finish` за 1 виклик або `lookup_card` → 1 картка → `finish` за 2 виклики, сумарно до `16.0` с, без 3-го виклику).
  - Секрети (наприклад, `LLM_API_KEY`) читаються лише зі змінних середовища й ніколи не зберігаються у Git і не передаються у промпт. Помилки ініціалізації AI ізольовані від запуску `FR-01`–`FR-08` (`NFR-05`).

## Структура проєкту

```text
.
├── app/
│   ├── __init__.py
│   ├── main.py                       # create_app(), маршрути API-01–API-11, обробники помилок
│   ├── schemas.py                    # Pydantic-схеми FR-01–FR-08
│   ├── services.py                   # Бізнес-правила FR-01–FR-08
│   ├── db.py                         # SQLite-схема, 10 категорій, транзакції
│   └── recommendations/              # Ізольований AI-компонент ЛР4 (FR-09, read-only)
│       ├── config.py                 # Налаштування AI_PROVIDER, AI_MODE, ліміти
│       ├── schemas.py                # Строгі схеми ProviderSuggestion, ReadCardAction, FinishAction
│       ├── cards.py                  # Завантаження та валідація data/category_cards.json
│       ├── classifier.py             # Детермінований RuleBasedClassifier (baseline)
│       ├── retriever.py              # Пошук до 2 карток CardRetriever
│       ├── providers.py              # TextProvider, MockLLM, опційний OllamaProvider
│       ├── prompts.py                # Шаблони промптів v1 (UNTRUSTED_INPUT_JSON)
│       ├── agent.py                  # AgentState і двокроковий цикл run_agent
│       └── service.py                # RecommendationService (basic, agent, fallback)
├── data/
│   ├── category_cards.json           # 10 карток категорій C-01..C-10
│   ├── recommendations-dev.jsonl     # 20 development-прикладів (2×10)
│   ├── recommendations-test.jsonl    # 40 контрольних test-прикладів (4×10)
│   └── recommendations-ambiguous.jsonl # 5 неоднозначних прикладів
├── scripts/
│   └── evaluate_recommendations.py   # Відтворюваний скрипт оцінювання ЛР4 (без мережі)
├── tests/
│   ├── conftest.py                   # Ізольована тимчасова SQLite (tmp_path) і TestClient
│   ├── test_*.py                     # 172 незмінні тести T1 (ЛР2–ЛР3)
│   ├── test_recommendations_api.py   # 45 тестів API-11, строгої валідації, fallback, OllamaProvider
│   ├── test_recommendations_security.py # 4 тести prompt injection A1–A4 + синтетичні секрети
│   ├── test_recommendations_agent.py # 17 тестів агентного режиму (2 шляхи, обмеження, збої)
│   ├── test_recommendations_audit_fixes.py # 38 постаудитних тестів (H1-H2, M1-M4, L2)
│   └── test_evaluate_recommendations.py # 12 юніт-тестів скрипта оцінювання (M5-M6, L3, L5, timing_runs)
├── reports/
│   ├── lr3/                          # Артефакти ЛР3
│   └── lr4/                          # Первинний експеримент (cadd45c), post-audit/ та final-verification/ ЛР4
├── docs/                             # Специфікація, звіти ЛР1–ЛР4, traceability, ai-log, захист
├── .agents/skills/tracker-slice/     # Skill v2 (зрізи A–F)
├── requirements-lr4-lock.txt         # Зафіксовані залежності середовища ЛР4
└── README.md
```

## Вимоги та встановлення (Windows PowerShell)

- **Python:** **`>= 3.11`** (відповідно до зафіксованих версій `fastapi==0.165.0`, `starlette==1.10.0`, `coverage==7.18.0` у [requirements-lr4-lock.txt](requirements-lr4-lock.txt); перевірено на `Python 3.14.5`).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-lr4-lock.txt
python -m pip check
```

*(За обмежень політики виконання PowerShell викликайте `.\.venv\Scripts\python.exe` напряму без активації.)*

## Локальний запуск без мережі

1. Базовий запуск із вимкненим провайдером (`AI_PROVIDER=disabled`, працює `RuleBasedClassifier`, без мережі й ключів):

```powershell
$env:AI_PROVIDER="disabled"
$env:AI_MODE="basic"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

2. Перемикання в агентний режим (`AI_MODE=agent`):

```powershell
$env:AI_PROVIDER="disabled"
$env:AI_MODE="agent"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

3. Перевірка роботи локально (офлайн через HTTP / OpenAPI):
   - `GET http://127.0.0.1:8000/health` → `200 OK`, `{"status": "ok"}`;
   - `GET http://127.0.0.1:8000/openapi.json` → повна схема OpenAPI локально без інтернету;
   - `POST http://127.0.0.1:8000/recommendations/category` з тілом `{"name": "Кефір нежирний"}` → `200 OK`, рекомендація з `source="rule_based"`, `fallback_used=true`, `error_code="disabled"`, `needs_review=true`:
     ```powershell
     Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/recommendations/category -ContentType "application/json; charset=utf-8" -Body '{"name":"Кефір нежирний"}'
     ```
   - Swagger UI: `http://127.0.0.1:8000/docs` *(примітка: стандартний Swagger UI FastAPI завантажує клієнтські JS/CSS ресурси з CDN, тому для повністю офлайн-демонстрації використовуйте HTTP-запити та `/openapi.json`)*.

## Запуск тестів, оцінювання, демонстрації агента й аналізаторів (без мережі)

```powershell
# 1. Усі тести T1 (172) + ЛР4 (116) = 288 тестів
.\.venv\Scripts\python.exe -m pytest -q

# 2. Покриття рядків і гілок
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-branch --cov-report=term-missing

# 3. Демонстрація обох шляхів і обмежень агента (MockLLM, офлайн)
.\.venv\Scripts\python.exe -m pytest tests/test_recommendations_agent.py -v

# 4. Безпечний повторний прогін оцінювання (пише в окремий каталог, не перезаписує reports/lr4/)
.\.venv\Scripts\python.exe scripts/evaluate_recommendations.py --output-dir reports/lr4/rerun

# 5. Статичний аналіз і безпека
.\.venv\Scripts\python.exe -m ruff check app tests scripts --select E4,E7,E9,F,I
.\.venv\Scripts\python.exe -m bandit -r app
```

*(У `Bandit` зберігається одне відоме спростоване в ЛР3 попередження `B608` у `app/db.py:327`; у всьому коді ЛР4 `app/recommendations/` — `0` зауважень.)*

## Документація та артефакти проєкту

### Артефакти ЛР4

| Файл | Зміст |
| --- | --- |
| [docs/lab-04.md](docs/lab-04.md) | Звіт ЛР4: адаптація, архітектура, схема агента, метрики на 40 test + 5 ambiguous, аналіз помилок, A1–A4, парне порівняння, обмеження |
| [docs/lab-04-audit.md](docs/lab-04-audit.md) | Реєстр усунення всіх 16 зауважень незалежного аудиту Codex (`H1–H2`, `M1–M7`, `L1–L7`) |
| [docs/lab-04-defense.md](docs/lab-04-defense.md) | Матеріали до захисту: сценарій демонстрації та відповіді на 7 питань розділу 11 |
| [docs/requirements.md](docs/requirements.md) | Оновлені `BR-07`, `US-09` (`AC-09-01`–`AC-09-04`), проєктні рішення `D-11`–`D-15` |
| [docs/api-contract.md](docs/api-contract.md) | Актуальний контракт `API-01`–`API-11` |
| [docs/architecture.md](docs/architecture.md) | Компоненти, схема агентного режиму (§2.1), `ADR-01`–`ADR-03` |
| [docs/traceability.csv](docs/traceability.csv) | Повна простежуваність `FR-01`–`FR-09` до фактичних тестів |
| [docs/ai-log.md](docs/ai-log.md) | Чесний журнал використання AI у ЛР1–ЛР4 (включно зі Skill `tracker-slice` v2, зріз F) |
| [.agents/skills/tracker-slice/SKILL.md](.agents/skills/tracker-slice/SKILL.md) | Skill v2 (зрізи A–E + зріз F для `FR-09`) |
| [reports/lr4/eval-metrics.json](reports/lr4/eval-metrics.json) | Фактичні метрики, матриця помилок, час і SHA-256 заморожених файлів |
| [reports/lr4/eval-summary-review.md](reports/lr4/eval-summary-review.md) | Таблиця 5 фактичних `reason` для ручної перевірки учасниками (`PENDING`) |
| [reports/lr4/eval-injection-a1-a4.csv](reports/lr4/eval-injection-a1-a4.csv) | Фактичні результати сценаріїв безпеки `A1–A4` |
| [reports/lr4/eval-agent-comparison.json](reports/lr4/eval-agent-comparison.json) | 4 записи парного порівняння базового й агентного режимів + перевірки обмежень |

### Попередні лабораторні роботи
- ЛР1 (`lab01-spec`): [docs/lab-01.md](docs/lab-01.md), [docs/Shopping_Spec.txt](docs/Shopping_Spec.txt)
- ЛР2 (`lab02-implemented`): [docs/lab-02.md](docs/lab-02.md), [docs/experiment-lr2.csv](docs/experiment-lr2.csv), `experiments/lr2/`
- ЛР3 (`lab03-verified`): [docs/lab-03.md](docs/lab-03.md), `reports/lr3/`
