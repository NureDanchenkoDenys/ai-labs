# Звіт про усунення зауважень незалежного аудиту ЛР4

**Проєкт:** «Інтелектуальна система керування списком покупок»  
**Гілка:** `lab04/development`  
**Ревізія, що проходила аудит:** `1ef26464d2953d1f31f1ce1f1a8ac6e15b977c78`  
**Незалежний AI-рев’юер:** Codex (статус аудиту на `1ef2646`: `NOT READY FOR RELEASE`, 16 зауважень: `2 HIGH`, `7 MEDIUM`, `7 LOW`, `0 CRITICAL`).  
**AI-агент реалізації й виправлень:** Antigravity (Gemini).  
**Коміти технічних виправлень до регресійного прогону:**
- `f3855d3` — `Fix H1/H2 availability, M1-M4 provider safety, and L2 schema strictness`
- `b86c6eb` — `Fix M5-M7/L3/L5 evaluator reproducibility and add audit regression tests` (`b86c6eb1f9c616af8347ea53ea239dfa55c0c842`)

**Збереження наукової коректності первинного експерименту:**
- Первинна заморожена реалізація (`d9406c7`), контрольні набори (`04e549b`) і всі історичні артефакти в корені `reports/lr4/` (`cadd45c`) залишилися недоторканими.
- Класифікатор `app/recommendations/classifier.py`, пошук карток `app/recommendations/retriever.py`, картки `data/category_cards.json` і всі три набори даних (`dev`, `test`, `ambiguous`) **не змінювалися** після перегляду контрольних результатів.
- Повторний прогін у [reports/lr4/post-audit/](../reports/lr4/post-audit/) є **регресійною перевіркою**, а не новим незалежним контрольним експериментом; він підтвердив ідентичні метрики (`accuracy = 31/40 = 77.50%`, `macro-F1 = 0.8619`, `Hit@2 = 35/40 = 87.50%`, `ambiguous = 3/5 = 60.00%`).

---

## Реєстр усіх 16 зауважень аудиту (`H1–H2`, `M1–M7`, `L1–L7`)

### HIGH

#### `H1` — Блокування event loop FastAPI синхронним HTTP-запитом і відсутність наскрізного дедлайну 8 с
- **Статус:** `FIXED`
- **Вихідна проблема:** `async def post_category_recommendation` викликав синхронний `httpx.Client.post`, блокуючи цикл подій FastAPI для `/health` і базових операцій покупок; `httpx.Timeout(8.0)` обмежував лише окремі фази/чанки, а не повний час виклику.
- **Обґрунтування та рішення:** додано асинхронні `OllamaProvider.agenerate()` (`httpx.AsyncClient.stream` усередині `asyncio.wait_for(..., timeout=timeout_seconds)` із коректним закриттям потоку при скасуванні), `run_agent_async()` і `RecommendationService.recommend_async()`. Маршрут `API-11` викликає `await service.recommend_async(...)`; синхронні провайдери виносяться в `asyncio.to_thread` із `asyncio.wait_for`. У документації явно розмежовано дедлайн 1 виклику (`<= 8.0 с`), сумарний час 2-крокового агента (`<= 16.0 с`) і час HTTP-запиту.
- **Змінені файли:** `app/recommendations/providers.py`, `app/recommendations/agent.py`, `app/recommendations/service.py`, `app/main.py`, `docs/api-contract.md`, `docs/architecture.md`, `docs/requirements.md`.
- **Тести:** `tests/test_recommendations_audit_fixes.py::test_h1_slow_llm_does_not_block_health_or_lists_and_enforces_total_deadline`.
- **Фактичний результат:** `PASS` — `/health`, `POST /lists` і `GET /lists` відповідають `< 0.12 с` під час очікування повільного потокового LLM; наскрізний дедлайн `0.18 с` перериває потік (`stream.closed is True`), повертає `HTTP 200` fallback `timeout` за 1 виклик.
- **Коміт:** `f3855d3` (код), `b86c6eb` (тест), фінальний комміт документації.
- **Залишкові обмеження:** для довільного стороннього синхронного блокуючого коду у `asyncio.to_thread` CPython не може примусово вбити потік ОС після скасування `wait_for`; у штатному режимі `llm` `OllamaProvider` працює нативно через асинхронний `agenerate()`.

#### `H2` — Помилки налаштування AI ламають старт базового застосунку `FR-01`–`FR-08` (`NFR-05`)
- **Статус:** `FIXED`
- **Вихідна проблема:** `create_app()` при запуску безумовно створював `RecommendationService.from_env()`, через що відсутні/пошкоджені картки або невалідні змінні `LLM_*` ламали старт усього застосунку навіть у режимі `disabled`.
- **Обґрунтування та рішення:**
  1. У `RecommendationConfig.from_env()` у режимах `disabled`/`mock` неактивні помилкові змінні `LLM_*` ігноруються з безпечними типовими значеннями.
  2. У `RecommendationService.__init__()` у режимі `disabled` відсутні або пошкоджені картки не перешкоджають роботі `RuleBasedClassifier` (`cards=()`).
  3. `RecommendationService.from_env_isolated()` і `create_app()` ізолюють усі помилки ініціалізації AI: `FR-01`–`FR-08` запускаються завжди; при невалідних `LLM_*` у режимі `llm` `API-11` віддає `HTTP 200` fallback (`unavailable`); при критично невалідних `AI_PROVIDER`/`AI_MODE` або пошкоджених картках в активному режимі лише `API-11` повертає контрольований `HTTP 503 ai_unavailable` без фіктивної рекомендації.
- **Змінені файли:** `app/recommendations/config.py`, `app/recommendations/service.py`, `app/main.py`, `docs/api-contract.md`, `docs/architecture.md`.
- **Тести:**
  - `tests/test_recommendations_audit_fixes.py::test_h2_disabled_mode_boots_and_serves_core_and_fallback_despite_bad_llm_env_and_cards`
  - `tests/test_recommendations_audit_fixes.py::test_h2_llm_mode_with_bad_llm_env_boots_core_and_falls_back_on_api11`
  - `tests/test_recommendations_audit_fixes.py::test_h2_broken_recommendation_subsystem_keeps_core_api_up_and_returns_503_on_api11` (4 параметризації).
- **Фактичний результат:** `6/6 PASS`.
- **Коміт:** `f3855d3` (код), `b86c6eb` (тести).
- **Залишкові обмеження:** при `503 ai_unavailable` (пошкоджені `AI_PROVIDER`/`AI_MODE` або картки в активному режимі) оператор має виправити змінні середовища й перезапустити процес для відновлення `API-11`.

---

### MEDIUM

#### `M1` — Неточна семантика `retrieved_card_ids` до фактичного відправлення запиту
- **Статус:** `FIXED`
- **Вихідна проблема:** `retrieved_card_ids` заповнювався до перевірки наявності провайдера і бюджету викликів, тому при `provider=None` або вичерпанні бюджету перед кроком 2 агента повертав картку як передану, хоча відправлення не відбулося.
- **Обґрунтування та рішення:** розмежовано `selected_card_ids` (`CardRetriever`), `loaded_card_ids` (локально прочитані в агенті) і `retrieved_card_ids` (картки, включені у промпт, фактично переданий у спробу виклику провайдера після перевірки наявності провайдера й бюджету). У контракті уточнено, що при мережевому збої не стверджується підтверджена доставка на віддалений сервер.
- **Змінені файли:** `app/recommendations/schemas.py`, `app/recommendations/agent.py`, `app/recommendations/service.py`, `docs/api-contract.md`, `docs/architecture.md`.
- **Тести:** `tests/test_recommendations_audit_fixes.py::test_m1_missing_provider_and_budget_exhausted_do_not_report_cards_as_retrieved`.
- **Фактичний результат:** `PASS` (для відсутнього провайдера `selected=('C-01',)`, `retrieved=[]`; при вичерпаному бюджеті перед кроком 2 `loaded=('C-08',)`, `retrieved=[]`, `transport_calls=1`).
- **Коміт:** `f3855d3` (код), `b86c6eb` (тест).
- **Залишкові обмеження:** при розриві TCP після початку відправлення HTTP-запиту застосунок фіксує спробу передавання картки у промпті, але не може гарантувати факт отримання віддаленим хостом.

#### `M2` — Необмежене буферизування зовнішнього HTTP-конверта та класифікація його помилок
- **Статус:** `FIXED`
- **Вихідна проблема:** `OllamaProvider` повністю буферизував HTTP-відповідь до парсингу JSON і відносив пошкоджений HTTP 200 конверт до `unavailable`.
- **Обґрунтування та рішення:** реалізовано потокове читання (`client.stream` / `async_client.stream`) із лімітом `MAX_HTTP_ENVELOPE_BYTES = 65536` байт і негайною зупинкою при перевищенні; помилки зовнішнього HTTP 200 конверта (`ProviderInvalidEnvelopeError`) класифікуються як `invalid_output`, а транспортні помилки й HTTP `!= 200` — як `unavailable`. Ліміт `4096` байт UTF-8 для тексту моделі до розбору JSON збережено.
- **Змінені файли:** `app/recommendations/config.py`, `app/recommendations/providers.py`, `app/recommendations/service.py`, `docs/api-contract.md`.
- **Тести:** `tests/test_recommendations_audit_fixes.py::test_m2_http_envelope_size_limit_and_corrupt_envelope_classification`.
- **Фактичний результат:** `PASS` (потік зупинено до прочитання всіх 20 чанків, `stream.closed is True`, пошкоджений конверт і межі `4096`/`4097` байт класифіковано коректно).
- **Коміт:** `f3855d3` (код), `b86c6eb` (тест).
- **Залишкові обмеження:** обмеження діє на тіло відповіді HTTP; розмір заголовків обмежується на рівні `httpx`/`h11`.

#### `M3` — `NaN`/`Infinity` у тайм-ауті та локальний бюджет 30 викликів на окремий примірник
- **Статус:** `FIXED`
- **Вихідна проблема:** `validate_timeout_seconds` не відхиляв `NaN`/`Infinity`/`> 8.0`; `max_calls` не мав верхньої межі `30` і міг бути обійдений створенням нового примірника `OllamaProvider`.
- **Обґрунтування та рішення:** додано `validate_timeout_seconds` (`math.isfinite` і `(0, 8.0]`), `validate_max_calls` (`1..30`) та потокобезпечний спільний `CallBudget(max_calls)` для всіх примірників адаптера та обох кроків агента в межах одного експерименту/процесу. Явно задокументовано, що це бюджет у межах процесу, а не міжпроцесна квота між перезапусками.
- **Змінені файли:** `app/recommendations/config.py`, `app/recommendations/providers.py`, `app/recommendations/service.py`, `docs/architecture.md`.
- **Тести:**
  - `tests/test_recommendations_audit_fixes.py::test_m3_rejects_invalid_timeout_values` (8 випадків)
  - `tests/test_recommendations_audit_fixes.py::test_m3_rejects_invalid_max_calls` (5 випадків)
  - `tests/test_recommendations_audit_fixes.py::test_m3_shared_budget_of_30_enforced_across_instances_and_agent_steps`.
- **Фактичний результат:** `14/14 PASS`.
- **Коміт:** `f3855d3` (код), `b86c6eb` (тести).
- **Залишкові обмеження:** між незалежними перезапусками ОС-процесу лічильник скидається (персистентний міжпроцесний ліміт не вводився і не заявляється).

#### `M4` — Політика безпеки `LLM_BASE_URL`, HTTPS для ключа, неявні проксі й редіректи
- **Статус:** `FIXED`
- **Вихідна проблема:** адаптер дозволяв довільний HTTP-URL із передачею Bearer-ключа, враховував проксі середовища за замовчуванням і не вимикав редіректи явно.
- **Обґрунтування та рішення:** у `validate_llm_base_url()` дозволено лише loopback (`127.0.0.1`, `localhost`, `::1`) за замовчуванням (`LLM_ALLOW_REMOTE=false`), заборонено облікові дані в URL, а при `allow_remote=True` із `api_key` обов’язковий `https://`. У `OllamaProvider` встановлено `trust_env=False` і `follow_redirects=False`; ключ не потрапляє у повідомлення помилок.
- **Змінені файли:** `app/recommendations/config.py`, `app/recommendations/providers.py`, `docs/architecture.md`.
- **Тести:** `tests/test_recommendations_audit_fixes.py::test_m4_network_url_policy_https_proxy_and_redirect_restrictions`.
- **Фактичний результат:** `PASS`.
- **Коміт:** `f3855d3` (код), `b86c6eb` (тест).
- **Залишкові обмеження:** реальний віддалений LLM-сервер не тестувався в мережі.

#### `M5` — Ризик перезапису артефактів оцінювачем і хешування стандартних шляхів замість фактичних
- **Статус:** `FIXED`
- **Вихідна проблема:** запуск `scripts/evaluate_recommendations.py` без `--output-dir` перезаписував вихідні файли в `reports/lr4/` (зокрема таблицю ручного ревью), а маніфест хешував фіксовані шляхи `data/recommendations-*.jsonl` замість фактичних `--test-path`/`--ambiguous-path`.
- **Обґрунтування та рішення:** типовий `--output-dir` змінено на `reports/lr4/rerun`; додано захист від перезапису існуючих артефактів (`FileExistsError` без явного `--overwrite`); `compute_frozen_hashes()` хешує фактично передані файли `test_path` і `ambiguous_path` (без витоку абсолютних приватних шляхів). Команди в `README.md` і `docs/lab-04-defense.md` оновлено.
- **Змінені файли:** `scripts/evaluate_recommendations.py`, `tests/test_evaluate_recommendations.py`, `README.md`, `docs/lab-04-defense.md`.
- **Тести:** `tests/test_evaluate_recommendations.py::test_run_evaluation_end_to_end_on_synthetic_mini_dataset`.
- **Фактичний результат:** `PASS`.
- **Коміт:** `b86c6eb` (код і тест), фінальний комміт документації.
- **Залишкові обмеження:** історичний файл `reports/lr4/experiment-config.json` збережено без змін.

#### `M6` — Відсутність повної вибірки окремих вимірів затримки (120 + 15)
- **Статус:** `FIXED`
- **Вихідна проблема:** історичні JSONL містили лише 40 + 5 записів першого проходу, через що агрегати по 120 + 15 вимірах не можна було перерахувати з вихідних рядків.
- **Обґрунтування та рішення:** у `scripts/evaluate_recommendations.py` додано збереження всіх окремих вимірів у `eval-latency-samples.jsonl` (`id`, `split`, `mode`, `repeat`, `latency_ms`). У `reports/lr4/post-audit/eval-latency-samples.jsonl` збережено всі **135** вимірів (`120` test + `15` ambiguous). Історичні файли не дописувалися заднім числом.
- **Змінені файли:** `scripts/evaluate_recommendations.py`, `tests/test_evaluate_recommendations.py`, `reports/lr4/post-audit/eval-latency-samples.jsonl`.
- **Тести:** `tests/test_evaluate_recommendations.py::test_run_evaluation_end_to_end_on_synthetic_mini_dataset`.
- **Фактичний результат:** `PASS` (у регресійному прогоні збережено рівно 120 test + 15 ambiguous = 135 вимірів).
- **Коміт:** `b86c6eb` (код і тест), комміт артефактів `post-audit`.
- **Залишкові обмеження:** історичний прогін `cadd45c` у корені `reports/lr4/` залишено незмінним із 45 рядками першого проходу.

#### `M7` — Надмірне формулювання про «100 балів», відсутність посилання на фінальну ревізію та статус тегу
- **Статус:** `FIXED` (технічна частина); людські дії залишаються `PENDING`.
- **Вихідна проблема:** `experiment-config.json` містив формулювання «усі 100 балів відтворено», а в документації бракувало чіткого розмежування технічних/сценарних/людських етапів і ревізій.
- **Обґрунтування та рішення:** видалено формулювання про «100 балів» у `scripts/evaluate_recommendations.py` і документації; у `docs/lab-04.md` чітко розмежовано технічні перевірки, сценарні перевірки `MockLLM`, невиміряну реальну LLM (`N/A`), ручні оцінки учасників (`PENDING`), погодження викладача (`PENDING`) та майбутній захист (`PENDING`); зазначено хеші виправлень (`f3855d3`, `b86c6eb`). Тег `lab04-triage` свідомо не створювався до дозволу користувача.
- **Змінені файли:** `scripts/evaluate_recommendations.py`, `docs/lab-04.md`, `docs/lab-04-defense.md`, `docs/ai-log.md`, `README.md`.
- **Тести:** `tests/test_evaluate_recommendations.py::test_run_evaluation_end_to_end_on_synthetic_mini_dataset` (перевіряє відсутність `"100 балів"`).
- **Фактичний результат:** `PASS`.
- **Коміт:** `b86c6eb` та фінальний комміт документації.
- **Залишкові обмеження:** ручні оцінки 5 пояснень, перехресне ревью, погодження викладача, захист і тег `lab04-triage` можуть виконати лише люди.

---

### LOW

| ID | Проблема | Статус | Рішення, файли, тести, коміт і обмеження |
| --- | --- | --- | --- |
| **L1** | Різний результат `RuleBasedClassifier` для NFC і NFD форми «йогурт» | **`DEFERRED`** | Свідомо відкладено до майбутньої версії: зміна `classifier.py` або `retriever.py` після перегляду контрольного набору заборонена методологією експерименту. Зафіксовано в обмеженнях `docs/lab-04.md`. |
| **L2** | `ProviderSuggestion` пропускав `needs_clarification` без поля `category_id` через `default=None` | **`FIXED`** | Прибрано `default=None` у `app/recommendations/schemas.py`; тепер `"category_id": null` обов’язкове явно. Тест `test_l2_needs_clarification_requires_explicit_null_category_id` (`PASS`). Коміти `f3855d3`, `b86c6eb`. |
| **L3** | `raw_valid_rate` рахував 1 ознаку на запис замість покрокової валідності 2-крокового агента | **`FIXED`** | У `RecommendationTrace` додано `raw_valid_steps`; `compute_classification_metrics()` підсумовує валідність кожного кроку окремо (`2/2` і `1/2` перевірено тестом `test_l3_raw_valid_rate_counts_per_step_for_two_step_agent`, `PASS`). Коміти `f3855d3`, `b86c6eb`. |
| **L4** | `README.md` вказував Python `>= 3.10` (lock потребує `>= 3.11`) і не згадував CDN Swagger UI | **`FIXED`** | У `README.md` і `docs/lab-04-defense.md` оновлено вимогу до Python `>= 3.11`, пояснено CDN-залежність `/docs` та додано офлайн-команди через HTTP і `GET /openapi.json`. Фінальний комміт документації. |
| **L5** | У маніфесті SHA-256 були відсутні `app/recommendations/__init__.py` і `scripts/evaluate_recommendations.py` | **`FIXED`** | Обидва файли додано до `FROZEN_COMPONENT_PATHS`; у `reports/lr4/post-audit/experiment-config.json` зафіксовано всі 16 SHA-256 (13 файлів коду + оцінювач + 2 фактичні контрольні файли). Перевірено в `test_evaluate_recommendations.py`. Коміт `b86c6eb`. |
| **L6** | Надто широкі формулювання («ФС недоступна», «знімок у кожному тесті», «бюджет 30 у тесті при 3») | **`FIXED`** | Уточнено в `docs/lab-04.md`, `docs/lab-04-defense.md`, `docs/architecture.md`: додаток не надає моделі файлового інструмента, повні знімки БД звірено в інтеграційних API-сценаріях, бюджет перевірено і при `3`, і при спільному `CallBudget(30)`. Фінальний комміт документації. |
| **L7** | Відсутній окремий історичний `pytest-pre-test.log` для 238 тестів на `d9406c7` | **`FIXED`** | Чесно зафіксовано відсутність історичного текстового лога (історично збережено лише `coverage-pre-test.json`); на експортованому архіві `d9406c7` поза робочим деревом відтворено `238 passed, 1 warning in 7.99s` і збережено у `reports/lr4/post-audit/pytest-d9406c7-repro.log` із фактичною UTC-датою як постаудитне відтворення. |

---

## Підсумок постаудитної верифікації (`reports/lr4/post-audit/`)

- `python -m pip check` → `No broken requirements found.`
- `python -m pytest -q` → **`270 passed, 1 warning in 8.60s`** (`172` T1 + `66` базових/безпеки/агента + `6` оцінювача + `26` постаудитних регресійних тестів).
- `python -m pytest --cov=app --cov-branch` → **`270 passed in 8.99s`**, рядки **1391 / 1484 (93.73%)**, гілки **314 / 382 (82.20%)**, комбіновано **91.37%** (`app/main.py` — **100%**).
- `python -m ruff check app tests scripts --select E4,E7,E9,F,I` → `All checks passed!`.
- `python -m bandit -r app` → **0 попереджень** у коді ЛР4; збережено 1 відоме `B608` у `app/db.py:327` без `#nosec`.
- Регресійний прогін `reports/lr4/post-audit/eval-metrics.json`: **`accuracy = 31/40 (77.50%)`**, **`macro-F1 = 0.8619`**, **`Hit@2 = 35/40 (87.50%)`**, **`ambiguous = 3/5 (60.00%)`**, **135** збережених індивідуальних вимірів часу (`eval-latency-samples.jsonl`).
