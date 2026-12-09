# Передача работы (Handoff): Форк хаба — Этап 1

Дата: 07.12.2026. Репозиторий: `~/code/hub-fork` (ветка `main`, пуш запрещён).

## 1. Что уже сделано и закоммичено

База форка — `icons8/hub` тег `v1.13.0` (`de97a60`), удалённый репозиторий `upstream`. Выполнены задачи 1–4 полностью и задача 5 до шага 4 включительно:

1. **Task 1 (`3f452ab`)** — репозиторий `~/code/hub-fork` на `v1.13.0`, отметки в `NOTICE` и `CHANGES.md` (раздел `## Fork`, поддержан в `tools/changes_cut.py`), прогнан полный набор тестов (`14 410` тестов локально на `python3.12`), 12 исходных красных тестов окружения записаны в `docs/fork/baseline.md`.
2. **Task 2 (`627e7d7`)** — `tools/fork_copy.py` и `pause_jobs=False` в `tools/lab_copy.py` + `tests/test_fork_copy.py`. Полный импорт хранилища с APFS-клоном (`cp -cR`), защитой от ротации журнала на лету, новыми `session_id`, усыплением сессий кроме `hub-core`, удалением расписаний и настроек расширений, фильтром MCP (`framelink-figma`), меткой `st["copy"]`, `import.json` и копированием памяти Claude.
3. **Task 3 (`c331ff9`)** — расписания «вхолостую» в копии (`core/schedule.py`, `modules/scheduler/clock.py`, `core/views.py`, `modules/web/static/js/schedule.js`, `i18n/{en,ru,sync}.json`, `tests/test_schedule_dry.py`). При `st["copy"]["dry_schedule"] == True` слоты засчитываются в `dry_runs`/`dry_last`, команды, предпроверки и сессии не запускаются.
4. **Task 4 (`da72a7d`)** — ручной запуск `hub schedule run <id> [--anyway]` (`core/schedule.py`, `bin/hub`, `core/hubhelp.txt`, `i18n/`, `tests/test_schedule_run_now.py`). Прогнан полный набор тестов (`14 439` тестов локально): ни одного нового красного теста сверх `docs/fork/baseline.md`.
5. **Исследования к этапам 2+ (`f546207` и текущий коммит):**
   - `docs/fork/warm-sessions-research.md` — анализ прогретых сессий (отказ от спекулятивного пула с «Ответь OK» в пользу общего сервера `opencode serve` / `codex app-server`, бесплатного `prewarm` по открытию чата и стабильного префикса системного промпта) + требование слабой связности адаптеров провайдеров (без `if provider == "..."` в `core/`).
   - `docs/fork/native-unrestricted-mode.md` — требование владельца убрать чрезмерные запреты хаба (`deny_hint`, `minihub` блокировки, запрет родных субагентов) и добавить режим свободных/временных пространств с нативным поведением CLI.
6. **Task 5, шаги 1–3 (готовы и проверены на живых данных):**
   - Написаны `tools/fork_up.sh`, `tools/fork_hub.sh` и `docs/fork/README.md`.
   - Проверен запрет записи `sandbox-exec` в `~/.hub-personal` (`Operation not permitted`, код `1`, файл не появился).
   - Выполнен живой импорт в `~/.hub-fork` и `~/.config/hub-fork` (`647 236` событий, `1 343` `session_id` заменено, `145` записей расписаний, `33` активных). Отчёт сохранён в `docs/fork/import-report.md`. Вызовов CLI удалённых расширений в активных расписаниях не обнаружено (0).

## 2. Точка остановки — с чего продолжать следующему агенту

Работа остановлена ровно на **Task 5, Step 4** плана `docs/superpowers/plans/2026-12-07-hub-fork-stage1-copy.md` (копия ещё **не запущена**, `~/.hub-fork` и `~/.config/hub-fork` уже созданы и готовы к старту):

1. **Шаг 4 (снят, 08.12):** вход в Codex для копии не нужен. `~/.local/bin/codex` — обёртка с `CODEX_HOME=~/.codex`, поэтому вход владельца ушёл в `~/.codex`. `tools/fork_up.sh` делает `~/.hub-fork/codex-home/auth.json` симлинком на `~/.codex/auth.json` (один файл, как у личного хаба) и берёт `/opt/homebrew/bin/codex`, не обёртку.
2. **Шаг 5:** запустить копию в песочнице в фоне:
   ```bash
   nohup ~/code/hub-fork/tools/fork_up.sh > ~/.hub-fork/logs/hub-up.log 2>&1 &
   ```
   и дождаться HTTP `200` от `http://127.0.0.1:8801/`, убедиться в отсутствии `Traceback` в `~/.hub-fork/logs/hub-up.log`.
3. **Шаги 6–9:** выполнить проверки по плану:
   - `tools/fork_hub.sh schedule list --all | grep -c '^'`, `cat ~/.hub-fork/instance.json` (`fork`), `ls ~/.hub-fork/directions`;
   - отсутствие внешних процессов (`telegram|tailnet|bus-relay|update|cloudflare`) и отсутствие `Operation not permitted` в `~/.hub-fork/logs`;
   - дождаться тика `site-watch` (раз в 5 минут): счётчик «вхолостую: 1+», файла `~/.hub-fork/logs/schedule/site-watch.log` нет;
   - разбудить две сессии (`tools/fork_hub.sh send ...`): одну на Claude/Codex (отвечает в новой беседе) и одну на `claude-agy-*` (падает с понятной ошибкой без цикла перезапусков `hubd`).
4. **Шаг 10:** закоммитить обновлённый `docs/fork/import-report.md` (если добавлялись заметки при проверке).
5. **Шаг 11:** провести пошаговую приёмку с владельцем по 4 пунктам плана (по одному пункту, следующий — только после «ок»).

## 3. Жёсткие правила, о которых должен помнить следующий агент

- **Никогда не писать** в `~/.hub-personal` и `~/.config/hub-personal`, не трогать `launchd` `com.hub-personal` и процессы личного хаба.
- Копию запускать **только через `tools/fork_up.sh`** (внутри `sandbox-exec`).
- **Пуш запрещён** (`git push` не делать). Коммиты на английском с `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Никаких `/Users/<имя>` в коде и тестах (`python3.12 tools/test.py test_portability_lint test_public_language test_changes_cut`).
- На удалённом `remote-run` (`testbox`) стоит Python 3.10.12, поэтому тесты запускаются локально через `~/.local/bin/python3.12 tools/test.py <модуль>`.


## Поправка 08.12.2026 (вечер): копия — чистая, без импорта

Слово владельца: основной и личный хабы никак не пересекаются с форк-хабом; форк — только его разработка. Что изменилось после этапов 1–3:

- Копия **не импортирует** личный хаб: `tools/fork_new.py` собирает чистое состояние в `~/.hub-fork` (настройки — `~/.hub-fork/config`), прежний импорт лежит в `~/.hub-fork/archive/imported-<дата>/` (не удалять).
- Песочница запрещает запись под домашней папкой, кроме `~/.hub-fork` и нужного входам движков (`tools/fork_guard.py`). Вход Claude — родной вход Claude Code машины (`~/.claude`, поправка 09.12), Codex — симлинк на `~/.codex/auth.json`.
- Ядро копии само не начинает работу (`daemon.COPY_SKIPS`, расписание вхолостую): причина инцидента 08.12, описанного в `docs/fork/import-report.md`.
- Шаг 4 этапа 1 (вход в Codex) и шаги импорта в этом документе устарели: актуальная процедура — `docs/fork/README.md`.
