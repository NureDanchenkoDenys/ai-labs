# Інтелектуальна система керування списком покупок

Навчальний проєкт із дисципліни «Штучний інтелект у програмній інженерії» (ЛР №1–№3).

**Команда:** Данченко Денис; Пархоменко Олександр.
**Базова специфікація (ЛР1):** `lab01-spec` (19.11.2026).
**Базова реалізація (ЛР2):** реалізовано локальний REST API на **Python, FastAPI, SQLite, pytest** у межах `FR-01`–`FR-08` (зрізи `A–E`, маршрути `API-01`–`API-10`) та проведено експеримент порівняння реалізації без AI та з AI.

## Мета та функціональність системи

Система є локальним вебсервісом для ведення списків покупок через REST API та інтерактивну документацію Swagger UI (`/docs`). Користувач може:

- створювати іменовані списки покупок і переглядати їх (`FR-01`, `FR-03`);
- читати фіксований довідник із 10 категорій товарів (`API-02`);
- додавати товарні позиції з назвою, кількістю, одиницею вимірювання (`шт`, `кг`, `г`, `л`, `мл`, `уп`) та категорією (`FR-02`);
- частково редагувати поля позиції з атомарною перевіркою та rollback при помилці (`FR-04`);
- видаляти позиції (`FR-05`) та змінювати стан придбання у двох напрямках (`FR-06`);
- фільтрувати позиції списку за `category_id` та `is_purchased` з логічним `AND` (`FR-07`);
- отримувати загальну та покатегорійну статистику позицій у списку (`FR-08`).

> **Поза обсягом ЛР2 (`ЛР4`):** `FR-09` (`API-11 POST /recommendations/category` — семантична NLP-рекомендація категорії з підтвердженням користувача) свідомо відкладено до ЛР4 і в поточній версії не реалізовано. Також поза обсягом специфікації залишаються автентифікація, ролі, ціни, бюджет, видалення або перейменування списків і редагування довідника категорій через API (див. [docs/requirements.md](docs/requirements.md)).

## Реалізовані HTTP-маршрути (`API-01`–`API-10`)

Повні схеми запитів, відповідей і формат помилок (`detail.code`, `detail.message`, `detail.fields`) визначено в [docs/api-contract.md](docs/api-contract.md).

| ID | Метод і шлях | Призначення | Вимоги |
| --- | --- | --- | --- |
| `API-01` | `GET /health` | Перевірка запуску HTTP API | `NFR-01` |
| `API-02` | `GET /categories` | Читання фіксованого довідника | `FR-02`, `FR-04`, `FR-07`, `FR-08` |
| `API-03` | `POST /lists` | Створення списку | `FR-01` |
| `API-04` | `GET /lists` | Перегляд списків | `FR-03` |
| `API-05` | `GET /lists/{list_id}` | Метадані та позиції списку, фільтрація | `FR-03`, `FR-07` |
| `API-06` | `POST /lists/{list_id}/items` | Створення позиції | `FR-02` |
| `API-07` | `PATCH /lists/{list_id}/items/{item_id}` | Зміна основних полів | `FR-04` |
| `API-08` | `DELETE /lists/{list_id}/items/{item_id}` | Видалення позиції | `FR-05` |
| `API-09` | `PATCH /lists/{list_id}/items/{item_id}/purchase` | Зміна придбання | `FR-06` |
| `API-10` | `GET /lists/{list_id}/statistics` | Загальна статистика й категорії | `FR-08` |

*Майбутній маршрут `API-11 POST /recommendations/category` (`FR-09`) відкладено до ЛР4.*

## Структура проєкту

```text
.
├── app/
│   ├── __init__.py
│   ├── main.py              # Фабрика create_app(), маршрути API-01–API-10, обробники помилок
│   ├── schemas.py           # Pydantic-схеми входу/виходу та валідація полів і quantity
│   ├── services.py          # Бізнес-правила, перевірка зв'язків, PATCH, стани, статистика
│   └── db.py                # SQLite-схема, 10 категорій, транзакції та параметризовані SQL-запити
├── tests/
│   ├── conftest.py          # Фікстури ізольованої тимчасової БД (tmp_path) і TestClient
│   ├── test_health_and_db.py# Тести API-01, API-02, ініціалізації БД та ізоляції
│   ├── test_lists.py        # Тести FR-01, FR-03 (API-03, API-04, API-05 без фільтрів)
│   ├── test_items.py        # Тести FR-02, FR-04, FR-05, FR-06 (API-06–API-09)
│   ├── test_filters.py      # Тести FR-07 (фільтрація API-05)
│   ├── test_statistics.py   # Тести FR-08 (API-10)
│   └── test_experiment_lr2.py # 42 контрактні тести для обох варіантів експерименту ЛР2
├── experiments/
│   └── lr2/
│       ├── task_brief.md    # Заморожене формулювання задачі експерименту (FR-07)
│       ├── manual_impl.py   # Самостійна реалізація без AI (manual-01)
│       └── ai_impl.py       # Реалізація з AI в окремому чистому сеансі (ai-01)
├── docs/                    # Нормативна специфікація ЛР1, трасованість, звіт і CSV ЛР2
├── .agents/
│   └── skills/
│       └── tracker-slice/
│           ├── SKILL.md     # Skill v1 для реалізації вертикальних зрізів A–E
│           └── references/
│               └── slices.md# Межі контексту зрізів A–E та посилання на docs/
├── requirements.txt         # Прямі залежності проєкту (без фіксації версій)
├── requirements-lock.txt    # Зафіксовані версії всіх залежностей для відтворення середовища
└── README.md
```

## Збереження даних у SQLite

- **Робоча база даних:** локальний файл `database.db` у корені репозиторію (`DEFAULT_DB_PATH` у `app/db.py`, ігнорується Git).
- **Ініціалізація та довідник:** під час запуску FastAPI (`lifespan`) виконується ідемпотентна функція `init_db()`, яка створює таблиці `categories`, `shopping_lists`, `shopping_items`, індекси `(list_id, created_at, id)` і `(list_id, category_id, is_purchased)` та наповнює 10 нормативних категорій (`id` `1..10`) за [docs/requirements.md](docs/requirements.md) через `INSERT OR IGNORE`.
- **Цілісність і точність кількості:** на кожному з'єднанні вмикається `PRAGMA foreign_keys = ON`. Поле `quantity` зберігається в БД як ціле `quantity_milli = quantity × 1000` (`1..10_000_000`) із десятковою арифметикою без тихого округлення (для `шт` і `уп` `quantity_milli % 1000 = 0`).
- **Транзакції:** операції запису виконуються в `BEGIN IMMEDIATE` із `rollback` при помилці; обчислення загальної й покатегорійної статистики (`API-10`) виконується в одній read-транзакції (`BEGIN DEFERRED`) для узгодженого знімка даних.
- **Ізоляція тестів (`NFR-04`):** інтеграційні тести API й БД використовують ізольовані тимчасові SQLite-бази через `tmp_path` (`tests/conftest.py`) і не змінюють робочий файл `database.db`, а тести експериментальних чистих Python-функцій (`tests/test_experiment_lr2.py`) працюють без SQLite.

## Вимоги та встановлення (Windows PowerShell)

- **Python:** версія **не нижче 3.10** (у коді та тестах використовуються синтаксис об'єднання типів `X | Y` та `zip(..., strict=True)`).

1. Створіть віртуальне середовище `.venv` у корені репозиторію:

   ```powershell
   python -m venv .venv
   ```

2. Активуйте віртуальне середовище:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```

   *(Якщо політика виконання PowerShell обмежує скрипти активації, усі наступні команди можна запускати без активації через `.\.venv\Scripts\python.exe`.)*

3. Встановіть зафіксовані версії залежностей із [requirements-lock.txt](requirements-lock.txt):

   ```powershell
   python -m pip install -r requirements-lock.txt
   ```

   Файл [requirements.txt](requirements.txt) містить лише перелік прямих залежностей верхнього рівня (`fastapi`, `uvicorn`, `httpx`, `pytest`, `ruff`) без зафіксованих версій — для відтворюваного встановлення використовуйте [requirements-lock.txt](requirements-lock.txt).

> **Підтверджено локально (`NFR-01`):** у чистому тимчасовому середовищі (Windows PowerShell, Python `3.14.5`) встановлено 24 пакети з [requirements-lock.txt](requirements-lock.txt), запущено FastAPI/Uvicorn (`GET http://127.0.0.1:8000/health` → HTTP `200`, `{"status":"ok"}`), `python -m pytest -q` показав `163 passed, 1 StarletteDeprecationWarning` (`3.91 s`), `Ruff` — `All checks passed`.

## Запуск API та перевірка роботи

1. Запустіть локальний сервер FastAPI:

   ```powershell
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

2. Перевірте доступність сервісу (`API-01`):
   - `GET http://127.0.0.1:8000/health` — очікувана відповідь `200 OK` з тілом `{"status": "ok"}`.
3. Відкрийте інтерактивну документацію Swagger UI:
   - `http://127.0.0.1:8000/docs`.

## Запуск тестів і статичного аналізу

Виконуйте команди з кореня репозиторію в активованому `.venv`:

```powershell
python -m pytest -q
python -m ruff check app tests experiments --select E4,E7,E9,F,I
```

## Документація та артефакти проєкту

### Артефакти ЛР2 (реалізація, Skill, експеримент)

| Файл | Зміст |
| --- | --- |
| [docs/lab-02.md](docs/lab-02.md) | Звіт ЛР2: перевірка Skill v0, рев'ю першого AI-патча, оновлення Skill v0 → v1, реалізація зрізів A–E, експеримент без AI / з AI, висновки й обмеження |
| [docs/experiment-lr2.csv](docs/experiment-lr2.csv) | Фактичні метрики експерименту `manual-01` (без AI) та `ai-01` (з AI) |
| [experiments/lr2/task_brief.md](experiments/lr2/task_brief.md) | Заморожене формулювання задачі `matches_item_filter` для експерименту ЛР2 |
| [.agents/skills/tracker-slice/SKILL.md](.agents/skills/tracker-slice/SKILL.md) | Інструкція Skill v1 для мінімальної реалізації одного вертикального зрізу |
| [.agents/skills/tracker-slice/references/slices.md](.agents/skills/tracker-slice/references/slices.md) | Карта зрізів A–E та меж читання контексту для Skill v1 |

### Базовий комплект специфікації ЛР1 (`lab01-spec`)

*AI-інструмент команди у ЛР1: ChatGPT, GPT 6.1 Sol, режим «Дуже високе» — за даними, наданими Данченком Денисом. Нормативні документи ЛР1 збережено як єдине джерело правил.*

| Файл | Зміст |
| --- | --- |
| [README.md](README.md) | Опис проєкту, навігація, інструкції запуску та розподіл відповідальності |
| [docs/Shopping_Spec.txt](docs/Shopping_Spec.txt) | Постановка задачі за розділами 0–9 наданого прикладу |
| [docs/requirements.md](docs/requirements.md) | 9 FR, 7 NFR, 9 US, 31 AC, дані, бізнес-правила, 10 категорій та план перевірки NLP (ЛР4) |
| [docs/architecture.md](docs/architecture.md) | Три сутності, три поточні компоненти, два ADR та планова структура |
| [docs/api-contract.md](docs/api-contract.md) | 10 поточних маршрутів (`API-01`–`API-10`) і окремий майбутній маршрут рекомендації (`API-11`) |
| [docs/traceability.csv](docs/traceability.csv) | Зв'язки кожного AC із FR, історією, API та тестом |
| [docs/ai-log.md](docs/ai-log.md) | Журнал фактичних взаємодій із AI у ЛР1 та спосіб перевірки результатів |
| [docs/lab-01.md](docs/lab-01.md) | Звіт ЛР1, підсумок перевірки, командне рев'ю та розподіл роботи |

## Розподіл роботи команди (базова специфікація ЛР1)

| Артефакт | Данченко Денис | Пархоменко Олександр |
| --- | --- | --- |
| `README.md` | Опис проєкту, мета та склад команди | Навігація комплектом, структура й порядок здавання |
| `Shopping_Spec.txt` | Проблема, бачення, користувачі, потреби та обсяг | Пріоритизація, залежності, ризики та етапи реалізації |
| `requirements.md` | FR, User Stories, критерії приймання | NFR, контракт даних, матриця станів і PATCH |
| `architecture.md` | Модель сутностей та межа AI-рекомендації | Схема компонентів, збереження та два ADR |
| `api-contract.md` | П'ять операцій GET і схеми відповідей читання | П'ять поточних операцій запису, помилки й атомарність |
| `traceability.csv` | Зв'язки поточних FR-01–FR-04; спільно FR-09 | Зв'язки поточних FR-05–FR-08; спільно FR-09 |
| `ai-log.md` | Підготовка контексту, постановка запитів, ведення записів | Аналіз пропозицій, перевірка рішень і зв'язків з артефактами |
| `lab-01.md` | Мета, аналіз постановки, ключові рішення, висновки | Опис використання AI, перевірок, покриття та оформлення звіту |

## ЛР3 — тестування, діагностика та виправлення дефектів

Лабораторну роботу №3 виконано на базі `lab02-implemented`. Перевірену версію опубліковано під тегом `lab03-verified`.

### Результати експерименту

| Метрика | T0 | T1 |
|---|---:|---:|
| Успішні тести | 163/163 | 172/172 |
| Покриття рядків | 95,84% | 95,84% |
| Покриття гілок | 85,11% | 85,11% |
| Виявлені мутації | 2/3 | 3/3 |
| Mutation Score | 66,67% | 100% |

Приріст Mutation Score становить 33,33 відсоткового пункту для трьох контрольованих мутацій.

- M1 — виправлено за допомогою Codex та Skill v1 tracker-slice.
- M2 — досліджено порушення атомарності PATCH.
- M3 — виявлено новим тестом T1 та виправлено спотворення назви з апострофом.
- Фінальний pytest — 172 passed.
- Ruff — All checks passed.
- Функціональні перевірки безпеки — 12/12 passed.

### Артефакти ЛР3

| Артефакт | Посилання |
|---|---|
| Основний звіт | [lab-03.md](docs/lab-03.md) |
| Журнал використання AI | [ai-log.md](docs/ai-log.md) |
| Матриця простежуваності | [traceability.csv](docs/traceability.csv) |
| Експериментальні докази | [reports/lr3](reports/lr3/) |
| Матриця мутацій | [mutation-matrix.csv](reports/lr3/mutation-matrix.csv) |
| Реєстр висновків AI та Bandit | [findings-register.csv](reports/lr3/findings-register.csv) |
| Зафіксовані залежності | [requirements-lr3-lock.txt](requirements-lr3-lock.txt) |

### Відтворення перевірок ЛР3

Експеримент проведено з Python 3.14.6.

```powershell
python -m pip install -r requirements-lr3-lock.txt
python -m pytest -q
python -m ruff check app tests --select E4,E7,E9,F,I
python -m pytest --cov=app --cov-branch --cov-report=term-missing
python -m bandit -r app
```

### Експериментальні гілки

- [lab03/release](https://github.com/NureDanchenkoDenys/ai-labs/tree/lab03/release) — фінальна версія.
- [lab03/m1-status](https://github.com/NureDanchenkoDenys/ai-labs/tree/lab03/m1-status) — M1 та виправлення.
- [lab03/m2-atomicity](https://github.com/NureDanchenkoDenys/ai-labs/tree/lab03/m2-atomicity) — M2.
- [lab03/m3-apostrophe](https://github.com/NureDanchenkoDenys/ai-labs/tree/lab03/m3-apostrophe) — M3 та виправлення.

Навмисно дефектний код не інтегровано у фінальну версію. Методологічні обмеження експерименту та фактичне походження тестів наведено у звіті ЛР3.