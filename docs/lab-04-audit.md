# Звіт про незалежний аудит і цикли виправлень ЛР4

**Проєкт:** «Інтелектуальна система керування списком покупок»  
**Гілка:** `lab04/development`  
**Незалежний AI-рев’юер:** Codex  
**AI-агент реалізації й виправлень:** Antigravity (Gemini)

---

## 1. Хронологія трьох етапів аудиту й виправлень

1. **Етап 1 — Перший незалежний аудит Codex (`1ef2646`):** виявлено 16 зауважень (`2 HIGH`, `7 MEDIUM`, `7 LOW`, `0 CRITICAL`); статус `NOT READY FOR RELEASE`; попередня оцінка рев’юера `79/100` *(не є оцінкою викладача)*.
2. **Етап 2 — Перший цикл виправлень Antigravity (`f3855d3`, `b86c6eb`, `1147dce`, `6322669`):** усунуто `H1`, `H2`, `M6`, `M7`, `L2–L7` і частково `M1–M5`; виконано першу регресійну перевірку в `reports/lr4/post-audit/` (`270 passed`).
3. **Етап 3 — Повторний аудит Codex (`6322669`) та остаточні точкові виправлення Antigravity (`5cc3e5f`, `8f77b48`):**
   - Codex підтвердив **10** зауважень як **`VERIFIED FIXED`** (`H1`, `H2`, `M6`, `M7` технічна частина, `L2–L7`), **1** як **`DEFERRED`** (`L1`), і відтворив **5** точкових дефектів (`M1–M5`) + додатковий дефект **`timing_runs < 1`** (попередня оцінка рев’юера `84/100`, агентна частина `20/20` — *не є оцінкою викладача*).
   - Antigravity вніс точкові виправлення лише по цих 6 дефектах (`5cc3e5f`, `8f77b48`), уточнив формулювання `HTTP 503` і виконав фінальне регресійне відтворення в [reports/lr4/final-verification/](../reports/lr4/final-verification/) (`288 passed`). Статус усіх 6 нових виправлень — **`FIXED / PENDING INDEPENDENT VERIFICATION`** (до повторної перевірки незалежним рев’юером).

**Наукова коректність збережена:** первинний заморожений коміт (`d9406c7`), контрольні набори (`04e549b`), артефакти в корені `reports/lr4/` (`cadd45c`), попередній каталог `reports/lr4/post-audit/` (`1147dce`), а також `classifier.py`, `retriever.py`, `category_cards.json`, `dev`/`test`/`ambiguous` і всі `172` тести T1 залишилися незмінними.

---

## 2. Повний статус усіх 16 зауважень аудиту + `timing_runs`

### Підтверджені Codex (`VERIFIED FIXED`) та відкладені (`DEFERRED`)

| ID | Проблема | Статус | Коміти | Докази |
| --- | --- | --- | --- | --- |
| **H1** | Блокування event loop і сквозний дедлайн 8 с | **`VERIFIED FIXED`** | `f3855d3`, `b86c6eb` | `test_h1_slow_llm_does_not_block_health_or_lists_and_enforces_total_deadline` (`PASS`) |
| **H2** | Ізоляція старту `FR-01`–`FR-08` від помилок AI (`NFR-05`) | **`VERIFIED FIXED`** | `f3855d3`, `b86c6eb` | 6 тестів `test_h2_*` (`PASS`); уточнено формулювання `HTTP 503` у `api-contract.md` |
| **M6** | Збереження всіх 135 індивідуальних вимірів затримки | **`VERIFIED FIXED`** | `b86c6eb`, `1147dce` | `eval-latency-samples.jsonl` (120 test + 15 ambiguous) |
| **M7** | Точні формулювання балів, ревізій і меж перевірки | **`VERIFIED FIXED`** *(ручні дії `PENDING`)* | `b86c6eb`, `6322669` | Вилучено твердження про «100 балів»; ручні оцінки й тег `PENDING` |
| **L1** | NFC/NFD нормалізація «йогурт» у `RuleBasedClassifier` | **`DEFERRED`** | — | Свідомо не змінено `classifier.py` після перегляду test-даних |
| **L2** | Явний `category_id: null` для `needs_clarification` | **`VERIFIED FIXED`** | `f3855d3`, `b86c6eb` | `test_l2_needs_clarification_requires_explicit_null_category_id` (`PASS`) |
| **L3** | Покроковий `raw_valid_rate` для 2-крокового агента | **`VERIFIED FIXED`** | `f3855d3`, `b86c6eb` | `test_l3_raw_valid_rate_counts_per_step_for_two_step_agent` (`PASS`) |
| **L4** | Вимога Python `>= 3.11` та офлайн HTTP/OpenAPI замість CDN Swagger UI | **`VERIFIED FIXED`** | `6322669` | `README.md`, `docs/lab-04-defense.md` |
| **L5** | Повний маніфест SHA-256 (`__init__.py` та оцінювач) | **`VERIFIED FIXED`** | `b86c6eb`, `1147dce` | 16 ключів у `experiment-config.json` |
| **L6** | Точні формулювання меж безпеки, знімків БД і бюджету | **`VERIFIED FIXED`** | `6322669` | `docs/lab-04.md`, `docs/lab-04-defense.md` |
| **L7** | Відтворення 238 тестів `d9406c7` поза робочим деревом | **`VERIFIED FIXED`** | `1147dce`, `6322669` | `reports/lr4/post-audit/pytest-d9406c7-repro.log` (`238 passed`) |

### Остаточні точкові виправлення за повторним аудитом (`FIXED / PENDING INDEPENDENT VERIFICATION`)

#### `M1` — Реєстрація фактичного початку виклику провайдера та `retrieved_card_ids`
- **Статус:** **`FIXED / PENDING INDEPENDENT VERIFICATION`**
- **Першопричина (повторний аудит):** `MockLLM` не мав прямого `agenerate()` і потрапляв у чергу `asyncio.to_thread`; при тайм-ауті в черзі executor до початку `generate()` `retrieved_card_ids` і `provider_calls=1` уже були записані, хоча провайдер не отримав жодного промпту.
- **Точкове виправлення:**
  1. У `app/recommendations/providers.py` (`MockLLM.agenerate`) додано прямий асинхронний інтерфейс без черги executor.
  2. У `app/recommendations/service.py` (`_invoke_provider_async`, `_recommend_basic_async`, `_recommend_agent_async`) `provider_calls` та `retrieved_card_ids` для синхронних провайдерів реєструються через `on_call_started` і `started_lock` лише після фактичного старту в робочому потоці; при тайм-ауті в черзі виставляється `cancelled_before_start`, і виклик не починається (`calls=0`, `retrieved_card_ids=[]`).
- **Регресійний тест:** `tests/test_recommendations_audit_fixes.py::test_m1_mock_llm_direct_async_and_sync_executor_queue_timeout_before_start` (`PASS`).
- **Коміти:** `5cc3e5f` (код), `8f77b48` (тест).
- **Обмеження:** при розриві мережі після старту відправлення застосунок фіксує лише початок передачі, а не підтверджену доставку віддаленому серверу.

#### `M2` — Відхилення стиснутих відповідей до декодування та сире потокове обмеження HTTP-конверта
- **Статус:** **`FIXED / PENDING INDEPENDENT VERIFICATION`**
- **Першопричина (повторний аудит):** `iter_bytes()` / `aiter_bytes()` у `httpx` автоматично розпаковували стиснуте тіло до перевірки ліміту розміру.
- **Точкове виправлення:** у `app/recommendations/providers.py` (`_build_request`, `_validate_http_response_headers`, `OllamaProvider.generate`, `OllamaProvider.agenerate`):
  - надсилається `Accept-Encoding: identity`;
  - заголовок `Content-Encoding` перевіряється до читання тіла — будь-яке стиснення (`!= identity`) відхиляється з `ProviderInvalidEnvelopeError` (`invalid_output`);
  - перевіряється `Content-Length` за наявності до читання потоку;
  - тіло читається через `iter_raw(chunk_size=4096)` / `aiter_raw(chunk_size=4096)` без авторозпакування, а розмір `len(buf) + len(chunk) > max_envelope_bytes` перевіряється **до** `buf.extend(chunk)`; окремий ліміт `4096` байт UTF-8 на внутрішній текст моделі збережено.
- **Регресійний тест:** `tests/test_recommendations_audit_fixes.py::test_m2_compressed_response_content_length_missing_length_and_exact_envelope_boundary` (`PASS`).
- **Коміти:** `5cc3e5f` (код), `8f77b48` (тест).
- **Обмеження:** захист діє на рівні HTTP-відповіді Python-клієнта й не заявляється як абсолютний захист від вичерпання пам’яті на рівні ОС або зовнішнього транспорту.

#### `M3` — Єдиний контекст бюджету експерименту (`ExperimentBudgetContext`)
- **Статус:** **`FIXED / PENDING INDEPENDENT VERIFICATION`**
- **Першопричина (повторний аудит):** створення двох окремих `OllamaProvider(...)` без ручної передачі спільного `budget=` дозволяло `31+` викликів у межах одного запуску.
- **Точкове виправлення:** у `app/recommendations/providers.py` додано `ExperimentBudgetContext` (на базі `contextvars.ContextVar`) із фабрикою `create_ollama_provider()`; будь-який `OllamaProvider(...)`, створений усередині активного `ExperimentBudgetContext`, автоматично прив’язується до його єдиного `CallBudget(<= 30)` (спроба передати інший `budget` усередині контексту піднімає `ValueError`). Після виходу з контексту новий незалежний експеримент отримує власний чистий бюджет.
- **Регресійний тест:** `tests/test_recommendations_audit_fixes.py::test_m3_experiment_budget_context_blocks_31st_call_across_independent_provider_instances` (`PASS`).
- **Коміти:** `5cc3e5f` (код), `8f77b48` (тест).
- **Обмеження:** діє в межах одного експериментального контексту/запуску і не є міжпроцесним лімітом між незалежними перезапусками.

#### `M4` — Повна валідація URL (порт, компоненти, обов’язковий HTTPS для віддалених хостів) і fallback замість HTTP 500
- **Статус:** **`FIXED / PENDING INDEPENDENT VERIFICATION`**
- **Першопричина (повторний аудит):** некоректний порт (`http://127.0.0.1:badport`) не перевірявся при налаштуванні та викликав `httpx.InvalidURL` → `HTTP 500`; віддалений HTTP без ключа допускався при `allow_remote=True`.
- **Точкове виправлення:** у `app/recommendations/config.py` (`validate_llm_base_url`) додано перевірку керівних/пробільних символів до `strip()`, явну перевірку `parsed.port` (`1..65535`), заборону `params`/`query`/`fragment`/облікових даних, обов’язковий `https://` для всіх дозволених віддалених хостів **незалежно від наявності API-ключа**, а також перевірку фінального `httpx.URL(f"{normalized}/api/generate")`. У `providers.py` додано перехоплення `httpx.InvalidURL` → `ProviderUnavailableError`. У результаті некоректний порт у `LLM_BASE_URL` при `AI_PROVIDER=llm` дає контрольований `HTTP 200` fallback (`unavailable`), а не `HTTP 500`.
- **Регресійні тести:** `test_m4_rejects_bad_ports_url_components_and_plaintext_remote_http` (9 параметризацій) і `test_m4_invalid_port_in_env_degrades_to_http_200_fallback_not_500` (`PASS`).
- **Коміти:** `5cc3e5f` (код), `8f77b48` (тести).

#### `M5` — Однозначні рольові ключі маніфесту SHA-256 (без колізій однакових імен файлів)
- **Статус:** **`FIXED / PENDING INDEPENDENT VERIFICATION`**
- **Першопричина (повторний аудит):** два зовнішні файли з однаковим іменем `input.jsonl` у різних каталогах конфліктували за ключем `<external>/input.jsonl`, втрачаючи один SHA-256.
- **Точкове виправлення:** у `scripts/evaluate_recommendations.py` (`_safe_manifest_key`, `compute_frozen_hashes`, `build_input_datasets_manifest`) додано рольовий словник `input_datasets_sha256` (`category_cards`, `development`, `test`, `ambiguous`) і рольовий префікс `<external:test>/...` та `<external:ambiguous>/...` для зовнішніх файлів без збереження приватних абсолютних шляхів; захист від перезапису збережено.
- **Регресійний тест:** `tests/test_evaluate_recommendations.py::test_m5_two_external_files_with_same_basename_do_not_collide_in_manifest` (`PASS`).
- **Коміт:** `8f77b48`.

#### Додатковий дефект — Валідація `timing_runs >= 1`
- **Статус:** **`FIXED / PENDING INDEPENDENT VERIFICATION`**
- **Першопричина (повторний аудит):** `timing_runs=0` або від’ємні значення пропускали цикл оцінювання та створювали звіт із нульовими знаменниками.
- **Точкове виправлення:** у `scripts/evaluate_recommendations.py` додано `validate_timing_runs()` на початку `evaluate_service_on_examples()` і `run_evaluation()` (до створення каталогу й запису файлів) та `_positive_int` для CLI-аргумента `--timing-runs`.
- **Регресійний тест:** `tests/test_evaluate_recommendations.py::test_timing_runs_rejects_non_positive_programmatically_and_via_cli` (4 параметризації: `0`, `-1`, `-5`, `False`, `PASS`).
- **Коміт:** `8f77b48`.

---

## 3. Підсумок фінальної регресійної верифікації (`reports/lr4/final-verification/`, коміт `8f77b48`)

- `python -m pip check` → `No broken requirements found.`
- `python -m pytest -q` → **`288 passed, 1 warning`** (`172` T1 + `116` тестів ЛР4).
- `python -m pytest --cov=app --cov-branch` → **`288 passed`**, рядки **1472 / 1574 (93.52%)**, гілки **339 / 420 (80.71%)**, комбіновано **90.82%** (`app/main.py` — **100%**).
- `python -m ruff check app tests scripts --select E4,E7,E9,F,I` → `All checks passed!`.
- `python -m bandit -r app` → **0 попереджень** у коді ЛР4; 1 прежнє `B608` у `app/db.py:327` без `#nosec`.
- Регресійне відтворення метрик (`reports/lr4/final-verification/eval-metrics.json`): **`accuracy = 31/40 (77.50%)`**, **`macro-F1 = 0.8619`**, **`Hit@2 = 35/40 (87.50%)`**, **`ambiguous = 3/5 (60.00%)`**, **135** окремих вимірів затримки, **4** ролі в `input_datasets_sha256` та **16** ключів у `frozen_component_sha256`.
