# Этап 2: движки — план работ

> **Для исполнителя:** задачи идут по порядку. Шаги отмечены флажками (`- [ ]`). Тест пишется первым и сначала падает.

**Цель:** в ядре форка четыре родных движка — `claude`, `codex`, `agy`, `opencode`. Движок сессии берётся из поля «провайдер». Выбор модели — три поля: провайдер, модель, усилие. Старые строки моделей читаются и переводятся. Копия показывает рабочие сессии на всех четырёх движках и окно выбора из трёх полей.

**Архитектура:**
- `core/engines.py` — единственное место, где ядро знает имена движков. Там реестр движков, паспорт возможностей (`Capabilities`), разбор и перевод строк моделей. Остальное ядро спрашивает паспорт и не сравнивает имя движка.
- `hosts/router.py` — маршрутизатор на N хостов вместо двухстороннего `MuxHost`. Хост выбирает реестр по провайдеру сессии.
- `hosts/agy.py` и `hosts/opencode.py` — два новых хоста. Каждый — подкласс `StreamHost`, как `CodexHost`: процессы, выпуск, очистка и очередь фактов остаются общими. Свои у хоста: запуск, разбор событий движка, ввод, прерывание.
- Строка модели остаётся носителем выбора в событиях и в состоянии: `opus`, `codex/<id>`, `agy/<id>`, `opencode/<провайдер>/<id>`. Провайдер выводится из неё одной функцией (`engines.provider_of`). Старые строки (`claude-agy-*`, `claude-deepseek`, `claude-kimi`, `claude-qwen`) переводятся на входе и при чтении журнала. Три поля (`provider`, `model`, `effort`) видны во всех видах состояния, в CLI и на странице.

**Технологии:** Python 3.12 (`~/.local/bin/python3.12`), стандартная библиотека, `unittest` через `tools/test.py`, ванильный JS страницы.

**Спека:** `docs/superpowers/specs/2026-12-07-hub-fork-design.md` (разделы 2, 5, 7, 8.3, 8.4, 8.10, 9 — этап 2, 10 — пункты 3, 5, 10, 11). Исследования: `docs/fork/warm-sessions-research.md` (слабая связность), `docs/fork/native-unrestricted-mode.md`.

## Что входит и что нет

Входит: маршрутизатор, паспорт возможностей, хосты `agy` и `opencode`, три поля выбора, перевод старых строк, каталог моделей каждого движка, окно выбора из трёх полей (рабочий минимум), проверка на копии.

Не входит (следующие этапы по спеке): показ лимитов и окно выбора с «Перейдут: N потомков» (этап 3); правила смены, каскад, передача дел, обрыв по лимиту (этап 4); проекты (этап 5). Здесь смена провайдера у живой сессии работает как смена модели в `MuxHost` сегодня: новый процесс на новом хосте, лента та же, передача дел — этап 4. Ослабление запретов хаба (`native-unrestricted-mode.md`) — отдельная работа по слову владельца; в этом этапе хосты `agy` и `opencode` не копируют запреты расширения (`deny.py`, `agy_guard.py`).

## Global Constraints

- Личный хаб не трогать: ни записи в `~/.hub-personal` и `~/.config/hub-personal`, ни его процессов, ни `launchd com.hub-personal`. Пуша нет.
- Копию запускать только через `tools/fork_up.sh`. Вход Codex у копии — симлинк на `~/.codex/auth.json`; бинарь — `/opt/homebrew/bin/codex`, не обёртка `~/.local/bin/codex`.
- Входы `agy` и `opencode` не копировать и не менять. Хосты запускают бинарь так, как это делает терминал владельца. Если движку нужен вход владельца — сообщить hub-dev команду.
- В репозитории нет `/Users/<имя>`: пути строятся от `$HOME`. Код, комментарии, тесты — на английском; текст для людей — `i18n.t(key)` с ключами в `i18n/en.json` и `i18n/ru.json`, текст ядра — `T(key, English)`; документы — на русском.
- Никаких `if provider == "<имя>"` и `engine == "codex"` в `core/` в новом коде. Ядро опирается на `engines.caps(provider)`. Старые ветки не растут: ратчет `tests/test_engine_branches.py` (задача 4) считает их и падает при росте.
- Движок не меняет модель сам: хосты принимают выбор из ядра и не подставляют запасную модель.
- Тест сначала: новый тест падает на старом коде. Запуск: `~/.local/bin/python3.12 tools/test.py <имя_без_.py>`. Перед коммитом: `test_portability_lint test_public_language test_changes_cut` и затронутые. Полный набор — в конце этапа, на Маке группами под `caffeinate`, с `< /dev/null`; красные сверять с `docs/fork/baseline.md`.
- Каждая задача: запись в `CHANGES.md` (раздел `## Fork`), коммит на `main` форка, строка `hub task note "этап2: задача k/N готова: …"`.
- Коммиты — на английском, в конце строка `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Строка модели из старого журнала** (`claude-agy-gemini-4-hydrogen-high`, `claude-deepseek`) приходит в событии `session.model_set` или в состоянии. Ожидание: перевод на входе, воспроизведение без ошибок. Тест — задача 1 и `test_replay_old_model_strings` (задача 2).
2. **Сессия `agy` или `opencode` падает** (нет входа, квота, бинаря нет). Ожидание: понятная строка ошибки в ленте, один отказ, без цикла перезапусков `hubd`. Тесты — задачи 6 и 7.
3. **Два хоста пишут один и тот же файл или порт** (`opencode serve` на хаб — один сервер на все сессии). Ожидание: общий сервер запускается один раз, гаснет после простоя; порт не занят чужим. Тест — задача 7.
4. **Новый движок «подмешался» в ядро** (`provider ==`). Ожидание: ратчет не растёт. Тест — задача 4.
5. **Смена провайдера у живой сессии** оставляет два процесса. Ожидание: старый процесс останавливается до запуска нового, лента одна. Тест — задача 3.

---

### Task 1: Выбор из трёх полей и перевод старых строк (`core/engines.py`)

**Files:**
- Create: `core/engines.py`
- Create: `tests/test_engines.py`
- Modify: `CHANGES.md`

**Interfaces:**
- `Choice(provider, model, effort)` — именованный кортеж; `model` может быть пустой строкой («модель по умолчанию»).
- `engines.parse(text, *, models=None) -> Choice` — любая строка модели (новая или старая) в три поля. Пустая строка → `Choice("", "", "")` (выбор наследуется).
- `engines.dump(choice) -> str` — каноническая строка: `claude` — без префикса; остальные — `<провайдер>/<модель>`.
- `engines.provider_of(text) -> str` — провайдер строки; пустая — `""`.
- `engines.PROVIDERS = ("claude", "codex", "agy", "opencode")`.
- `Capabilities` — неизменяемая запись: `limits_source`, `resume`, `steer`, `deny_style`, `mcp_style`, `hooks`, `efforts` (допустимые уровни), `shared_server` (общий демон или процесс на сессию), `prewarm`. Данные, без поведения.
- `engines.caps(provider) -> Capabilities`; неизвестный провайдер — `KeyError` с понятным текстом.

Таблица перевода (спека 8.4): `codex/<id>` → `codex`/`<id>`; `claude-agy-<id>` → `agy`/`<id без суффикса усилия>`/`<усилие>`; `claude-agy` → `agy`/``/``; `claude-deepseek` → `opencode`/`deepseek/deepseek-v4-pro`; `claude-kimi` → `opencode`/`kimi`; `claude-qwen` → `opencode`/`lmstudio/qwen/qwen3-coder-30b`; `opus`, `sonnet`, `haiku`, `fable`, `claude-<семейство>-…` → `claude`/как есть.

- [ ] **Step 1: Написать падающие тесты** (`tests/test_engines.py`)
  - `test_new_strings_roundtrip`: `parse(dump(c)) == c` для четырёх провайдеров.
  - `test_legacy_table`: каждая строка таблицы выше → ожидаемый `Choice`.
  - `test_agy_effort_suffix_is_split`: `claude-agy-gemini-4-neon-high` → модель `gemini-4-neon`, усилие `high`; `…-xhigh` → `high` (спека: `xhigh` у agy не показывать).
  - `test_unknown_string_is_claude`: `claude-sonnet-5-5` → `claude`.
  - `test_provider_of_empty_inherits`: `provider_of("") == ""`.
  - `test_caps_cover_all_providers`: `caps(p)` есть у всех четырёх; у неизвестного — `KeyError`.
  - `test_efforts_per_provider`: Claude `low…max`, Codex до `ultra`, agy `low, medium, high`.
- [ ] **Step 2: Реализовать `core/engines.py`** (чистые функции, без ввода-вывода). Таблицу старых строк держать данными.
- [ ] **Step 3:** `~/.local/bin/python3.12 tools/test.py test_engines` → `OK`.
- [ ] **Step 4: Commit** `fork: engine registry, three-field model choice and legacy string translation`.

### Task 2: Ядро принимает и показывает три поля

**Files:**
- Modify: `core/reducer.py` (`session.model_set`, `_remember_choice` и места, где строка модели проверяется по `known_model`/`codex_state`)
- Modify: `core/catalog.py` (`known_model` — через `engines`), `core/delegations.py` (`--model` исполнителя), `core/views.py` (поля сессии для страницы)
- Modify: `bin/hub` (`hub session model <имя> <провайдер>/<модель> [--effort <уровень>]`), `core/hubhelp.txt`, `i18n/{en,ru}.json`
- Create: `tests/test_model_choice.py`

**Interfaces:**
- `session.model_set` принимает старую или новую строку, кладёт в состояние `sess["model"]` каноническую строку. Старая строка в журнале даёт тот же результат при воспроизведении.
- `views.snapshot` отдаёт у сессии `provider`, `model`, `effort` (модель без префикса провайдера).
- `hub session model` принимает `<провайдер>/<модель>`, `<провайдер>`, `<модель>` (провайдер находится по каталогу) и `default`; отказ — с перечислением допустимых.

- [ ] **Step 1: Падающие тесты** (`tests/test_model_choice.py`)
  - `test_model_set_accepts_every_provider`: события `model_set` со строками четырёх провайдеров → `sess["model"]` и `views` дают три поля.
  - `test_replay_old_model_strings`: журнал со старыми строками (`claude-agy-gemini-4-hydrogen-high`, `claude-deepseek`) воспроизводится без `Rejected`, провайдер — `agy` и `opencode`.
  - `test_model_set_refuses_unknown_provider_with_list`.
  - `test_hub_session_model_cli_forms` — формы команды из интерфейса.
- [ ] **Step 2: Реализовать.** Ветки `known_model(..., codex_state)` в редьюсере заменить вызовом `engines.parse` и проверкой по паспорту. Поведение для Claude и Codex не меняется (тесты `test_codex_host`, `test_models*` остаются зелёными).
- [ ] **Step 3:** `test_model_choice test_engines` и затронутые (`test_reducer*`, `test_codex_model`, `test_modelrule`) → `OK`.
- [ ] **Step 4: Commit** `fork: model choice as provider, model and effort in the core, CLI and views`.

### Task 3: Маршрутизатор на N хостов (`hosts/router.py`)

**Files:**
- Create: `hosts/router.py`
- Modify: `hosts/codex.py` (`MuxHost` → тонкая обёртка над маршрутизатором, чтобы тесты и старые вызовы работали), `core/daemon.py` (`make_host`)
- Create: `tests/test_engine_router.py`

**Interfaces:**
- `EngineRouter(hosts: dict[provider -> host], default)` — тот же набор методов, что у `MuxHost` (spawn, alive, info, leaving, sessions, stamped, poll, reap, resumable, shutdown, kill_server, type, respond, recap, compact, interrupt, release, kill, end_tree, mcp_*).
- Хост сессии — `engines.provider_of(model)`; пустой — `default`. Сессия связи (`liaison`) всегда на `default`.
- Реестр хостов: функции-фабрики в `hosts/__init__`-стиле, в `engines` их нет (ядро не импортирует хосты): `daemon.make_host` собирает словарь из доступных движков (`claude` всегда; `codex` при `HUB_CODEX`; `agy` и `opencode` — если бинарь найден).
- Смена провайдера у живой сессии: старый процесс останавливается до запуска нового (как у `MuxHost`).

- [ ] **Step 1: Падающие тесты** (`tests/test_engine_router.py`, на подставных хостах)
  - `test_routes_by_provider_of_model`;
  - `test_provider_change_stops_old_process_first`;
  - `test_stamped_merges_all_hosts_in_one_poll_moment` (как у `MuxHost`: строки после момента опроса уходят в следующий);
  - `test_liaison_goes_to_default`;
  - `test_setattr_reaches_every_host` (hubd подключает модули и `tool_flags` во все).
- [ ] **Step 2: Реализовать маршрутизатор;** `MuxHost(stream, codex)` стал `EngineRouter({"claude": stream, "codex": codex}, "claude")` с теми же атрибутами (`codex_models`, `stream`, `codex`).
- [ ] **Step 3:** `test_engine_router test_codex_host test_codex_model test_daemon*` → `OK`.
- [ ] **Step 4: Commit** `fork: N-engine router replaces the two-way MuxHost`.

### Task 4: Паспорт возможностей вместо веток по имени и ратчет

**Files:**
- Modify: `core/engines.py` (паспорта), места ядра, которые решают по имени движка в путях модели (`core/catalog.py`, `core/modelrule.py`, `core/daemon.py:codex_tick` — только те, что трогает этап)
- Create: `tests/test_engine_branches.py`

**Interfaces:**
- Ратчет: тест читает `core/*.py` и считает `startswith("codex/")`, `== "codex"`, `engine == `, `is_codex`; число не должно расти; текущее число записано в тесте. Новый код считается только через `engines`.
- Паспорт `shared_server` и `prewarm` читает `daemon` вместо проверок имени.

> **Решение исполнителя (08.12, техническое):** на старте этапа в `core/` 62 ветки по имени движка. Почти все решают про лимиты, аккаунты и расход (`engine == "codex"` в событиях лимитов) — их обобщение делает этап 3, где лимиты становятся данными паспорта. Здесь ратчет фиксирует 62 и не даёт числу расти; путь модели (`core/engines.py`, редьюсер `model_set`, `modelrule`, CLI) уже идёт через `engines`. Откат: удалить `tests/test_engine_branches.py`.

- [ ] **Step 1: Падающий тест** — число веток сейчас N; тест `<= N` проходит, поэтому пишется вместе с проверкой, что файл `core/engines.py` сам в счёт не входит, а `core/` без него не содержит строк `provider ==`.
- [ ] **Step 2:** перевести на паспорт пути, затронутые задачами 2–3; уменьшить N на число переведённых; записать новое N в тесте.
- [ ] **Step 3:** `test_engine_branches` + затронутые → `OK`.
- [ ] **Step 4: Commit** `fork: capability passport instead of engine-name branches; ratchet test`.

### Task 5: Каталог моделей каждого движка

**Files:**
- Create: `core/enginecatalog.py`
- Modify: `modules/web/server.py` (`GET /api/engines` — провайдеры, модели, уровни усилия, доступность), `bin/hub` (`hub engines`)
- Create: `tests/test_engine_catalog.py`

**Interfaces:**
- `enginecatalog.read(provider, state_dir, now) -> {"models": [{"id", "label", "efforts"}], "age": секунды, "ok": bool, "error": str|None}`; кэш в `<state>/cache/engine-models-<провайдер>.json`, живёт 5 минут (спека 8.4).
- Источники: `agy models` (id вида `gemini-4-neon-high` → модель `gemini-4-neon` с усилиями из суффиксов; `xhigh` скрыт); `opencode models` (строки `провайдер/модель`; DeepSeek, Kimi, LM Studio и добавленные владельцем); Codex — `model/list` как в `core/codexcli` (если есть вход, иначе ошибка входа в `error`); Claude — постоянный список `catalog.MODELS`.
- Ошибка источника (нет бинаря, нет входа) — `ok: false`, `error` — одна понятная строка; старый кэш отдаётся с возрастом.
- Источник запускается с таймаутом и без вывода секретов.

- [ ] **Step 1: Падающие тесты** — на подставных бинарях (скрипты во временной папке, вывод как у `agy models` и `opencode models` из проб 08.12): разбор, кэш 5 минут, `xhigh` скрыт, ошибка бинаря → `ok: false`, отдача устаревшего кэша с возрастом.
- [ ] **Step 2: Реализовать.**
- [ ] **Step 3:** `test_engine_catalog` + `test_web*` затронутые → `OK`.
- [ ] **Step 4: Commit** `fork: per-engine model catalogs (agy, opencode, codex, claude) with a 5-minute cache`.

### Task 6: Хост `agy` (`hosts/agy.py`)

**Files:**
- Create: `hosts/agy.py`
- Modify: `core/engines.py` (паспорт `agy`), `core/daemon.py` (`make_host`)
- Create: `tests/test_agy_host.py`, `tests/fixtures/agy_stream.jsonl` (события из живой пробы, без секретов)

**Interfaces:**
- `AgyHost(StreamHost)`: на сессию один долгий процесс `agy -p= --input-format stream-json --output-format stream-json` в папке сессии; режим из ядра: `bypassPermissions` → `--dangerously-skip-permissions`, `plan` → `--mode plan`, `acceptEdits`/`default` → `--mode accept-edits`, `auto` → `--mode auto`. Модель — `--model`, усилие — часть id модели.
- События `agy` разбираются в факты ядра прямо в хосте, без перевода в формат Claude Code. Формат (проверен пробами расширения, agy 1.5.x): `init`; `step_update` (`step_index`, `state` ACTIVE|DONE|ERROR, `step_type` user_input|agent_response|tool|checkpoint, `text_delta`, `tool_info{name, parameters, output, error}`, `usage`); `result` (`status`, `response`, `error`, `usage` накопительный). Факты: `session.started`, `turn.started` (метка `[hub:mN]` из первого `user_input`), `session.said`, `turn.tool`, `turn.tool_result`, `turn.stopped`, `turn.result`.
- Смена модели между ходами: процесс закрывается чистым концом stdin и стартует заново с `--conversation <id>` и новым `--model` — разговор продолжается (проверено расширением на agy 1.5.18; проверить на установленной версии).
- Ошибки — одна понятная строка в `turn.result` (`is_error`): нет бинаря, нет входа, квота (`resets in …`), обрыв процесса; `hubd` не перезапускает процесс по кругу (один отказ на ход).
- Потолок одновременных процессов (`agy.max_sessions` в `hub.json`, по умолчанию 5), очистка дочерних процессов группой, без `agunlocker` (проверка нужен ли — на копии, шаг 6). **Решение исполнителя (08.12):** сверх потолка запуск отказывает понятной строкой (`host.error`), а не ждёт: ожидание внутри `spawn` держало бы такт `hubd`. Откат — очередь отложенных действий `hubd` (`delayed`), если владельцу понадобится ожидание.
- Вне этапа: запреты `PreToolUse`, MCP-мост, группы квоты — этапы 3–4 и решение по `native-unrestricted-mode.md`.

- [ ] **Step 1: Падающие тесты** (подставной `agy`: скрипт, который читает stdin и печатает события из `fixtures/agy_stream.jsonl`):
  - `test_turn_facts`: ход → `session.started`, `turn.started`, `session.said`, `turn.tool`/`turn.tool_result`, `turn.stopped`, `turn.result` в этом порядке;
  - `test_model_change_between_turns_resumes_conversation`: второй запуск с `--conversation` и новой `--model`;
  - `test_error_is_one_line_and_no_restart_loop`: нет входа, квота, бинаря нет — один `turn.result` с `is_error`, нет повторного запуска;
  - `test_the_ceiling_of_live_processes`: шестой процесс отказывает с понятной строкой, после освобождения запускается;
  - `test_children_are_cleaned_on_release`.
- [ ] **Step 2: Снять проба-фикстуру** — короткий реальный ход `agy` в пустой временной папке (одна фраза, без записи файлов), событий сохранить в `fixtures/`, содержимое проверить на секреты.
- [ ] **Step 3: Реализовать хост.**
- [ ] **Step 4:** `test_agy_host test_engine_router` → `OK`.
- [ ] **Step 5: Commit** `fork: native agy host`.

### Task 7: Хост `opencode` (`hosts/opencode.py`)

**Files:**
- Create: `hosts/opencode.py`
- Modify: `core/engines.py` (паспорт `opencode`: `shared_server: True`), `core/daemon.py`
- Create: `tests/test_opencode_host.py`

**Interfaces:**
- `OpencodeHost(StreamHost)`: один общий `opencode serve --port 0 --hostname 127.0.0.1` на хаб; запускается при первой сессии, гаснет после 30 минут простоя всех сессий (исследование 4.1). Порт берётся из строки `opencode server listening on http://127.0.0.1:<порт>` стартового вывода.
- Сессия хаба = сессия OpenCode (`POST /session`, папка — в заголовке/параметре `directory`); сообщение — `POST /session/{id}/message` или `prompt_async` с `model {providerID, modelID}`; события — `GET /event` (SSE). Продолжение разговора — по сохранённому id сессии OpenCode (файл `<state>/opencode-sessions.json`). Прерывание — `POST /session/{id}/abort`.
- События OpenCode разбираются в те же факты ядра, что у `agy`.
- Модель в каждом сообщении: смена модели внутри движка — просто новое значение в следующем сообщении.
- Секрет `OPENCODE_SERVER_PASSWORD`: хост задаёт случайный пароль на запуск и передаёт его в запросах; пароль не пишется в логи и в состояние.
- Ошибка сервера или провайдера (нет ключа, нет сети) — одна строка в `turn.result`.

- [ ] **Step 1: Падающие тесты** (подставной HTTP-сервер на `http.server` в тесте, вывод и события как у OpenCode 1.18 из пробы OpenAPI 08.12):
  - `test_server_starts_once_and_stops_after_idle`;
  - `test_turn_facts_from_event_stream`;
  - `test_model_goes_in_each_message`;
  - `test_resume_uses_stored_session_id`;
  - `test_error_is_one_line_and_no_restart_loop`;
  - `test_password_is_not_logged`.
- [ ] **Step 2: Реализовать хост.**
- [ ] **Step 3:** `test_opencode_host test_engine_router` → `OK`.
- [ ] **Step 4: Commit** `fork: native opencode host over one shared server`.

### Task 8: Окно выбора из трёх полей на странице

**Files:**
- Modify: `modules/web/static/js/modelpicker.js` (и подключающие файлы), `modules/web/static/…css`, `modules/web/server.py` (`POST /api/session/<имя>/model` принимает `provider`, `model`, `effort`), `i18n/{en,ru}.json`
- Create: `tests/test_web_model_picker.py` и e2e-сценарий в `tests/test_web_e2e.py` по образцу существующих

**Interfaces:**
- Одно окно: ряд кнопок «Провайдер» (Claude, Codex, Antigravity, OpenCode; недоступный — серым с причиной), список «Модель» выбранного провайдера из `/api/engines`, ряд «Усилие» — только допустимые провайдеру. Кнопка «Применить» вызывает ту же команду, что CLI. Лимиты в окне — этап 3.
- Открывается из шапки сессии (как нынешний выбор модели).

- [ ] **Step 1: Падающие тесты.** Серверный: `POST` с тремя полями → событие `session.model_set` с канонической строкой; `GET /api/engines` отдаёт четыре провайдера. e2e: окно открывается, смена провайдера меняет список моделей и ряд усилий, «Применить» меняет подпись в шапке.
- [ ] **Step 2: Реализовать.** Снимок «до» и «после» окна — `hub shot` (путь в отчёт).
- [ ] **Step 3:** `test_web_model_picker`, e2e-сценарий (отдельно, под `caffeinate`) → `OK`.
- [ ] **Step 4: Commit** `fork: model picker with provider, model and effort`.

### Task 9: Проверка на копии и приёмка

**Files:**
- Modify: `docs/fork/import-report.md` (раздел «Этап 2: проверка»), `docs/fork/README.md`
- Create: `tests/test_stage2_replay.py` (воспроизведение копии журнала: старые строки моделей без ошибок)

- [ ] **Step 1: Перезапустить копию** (`tools/fork_hub.sh stop`, затем `tools/fork_up.sh` в фоне с `timeout 7200000`).
- [ ] **Step 2: Четыре сессии.** По одной на `claude`, `codex`, `agy`, `opencode`: `hub session new <имя>` → `hub session model <имя> <провайдер>/<модель>` → `hub send <имя> "Скажи, в какой ты папке, ничего не меняй."`. Каждая отвечает. Если движку нужен вход владельца — записать команду и сообщить hub-dev.
- [ ] **Step 3: Смена внутри движка** на каждом из четырёх: вторая модель того же провайдера, следующий ход продолжает разговор (модель помнит факт из первого хода).
- [ ] **Step 4: Окно выбора на странице** копии: `hub shot` до и после смены провайдера.
- [ ] **Step 5: Старые строки.** Воспроизвести копию журнала личного хаба (`tests/test_stage2_replay.py` и живая копия `~/.hub-fork`): ни одной ошибки перевода; число сессий с `claude-agy-*`, `claude-deepseek` после перевода записать в отчёт.
- [ ] **Step 6: Полный набор тестов** группами на Маке под `caffeinate`, красные — по `docs/fork/baseline.md`.
- [ ] **Step 7: Commit** `fork: stage 2 verification notes`.

## Критерии приёмки владельцем (что он видит на странице копии `http://127.0.0.1:8801`)

1. В шапке сессии окно «Модель»: четыре провайдера в ряд, под выбранным — его модели, ниже — допустимые уровни усилия. Недоступный провайдер серый, с причиной (например, «нет входа»).
2. Четыре сессии на `claude`, `codex`, `agy`, `opencode` отвечают на «в какой ты папке». У каждой в шапке видно провайдера, модель и усилие.
3. Смена модели внутри провайдера: следующий ответ идёт уже на новой модели, разговор продолжается (сессия помнит прежний ход).
4. Старые сессии на `claude-agy-*` и `claude-deepseek` в списке показаны как `Antigravity` и `OpenCode` без ошибок.
5. Что не вошло и когда придёт: лимиты рядом с провайдерами (этап 3), каскад и передача дел при смене провайдера (этап 4).
