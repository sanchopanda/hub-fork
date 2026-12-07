# Этап 1: форк и копия личного хаба — план работ

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Форк `icons8/hub` v1.13.0 работает отдельной копией на всём хранилище и всех расписаниях личного хаба и не может задеть личный хаб и внешний мир.

**Architecture:** Импорт строится на готовом `tools/lab_copy.py`. Он уже даёт сессиям новые id, усыпляет их и чистит настройки. Новый `tools/fork_copy.py` добавляет полное хранилище, перенос путей через готовый `import.json`, фильтр MCP и метку копии в состоянии. Метка `st["copy"]` включает в ядре расписания «вхолостую»: слот засчитывается, а команда, предпроверка и промпт не выполняются. Новая команда `hub schedule run <id>` запускает одно расписание по-настоящему. Копия работает в песочнице macOS, которая запрещает запись в папки личного хаба.

**Tech Stack:** Python 3.12 (`~/.local/bin/python3.12`), стандартная библиотека, unittest через `tools/test.py`, ванильный JS страницы хаба, macOS `sandbox-exec`.

**Spec:** `docs/superpowers/specs/2026-12-07-hub-fork-design.md` (разделы 2, 4, 8.1, 8.2, 8.9, 8.10, 9 — этап 1, 10 — пункты 1–3, 11, 12).

## Global Constraints

- Личный хаб не трогать: ни один процесс не пишет в `/Users/<name>/.hub-personal` и `/Users/<name>/.config/hub-personal`. Задание launchd `com.hub-personal` не менять.
- База — тег `v1.13.0` (коммит `de97a60`) из `https://github.com/icons8/hub.git`, удалённый репозиторий `upstream`. Своего удалённого репозитория нет.
- Копия: состояние `~/.hub-fork`, настройки `~/.config/hub-fork`, имя экземпляра `fork`, ветки исполнителей `task/@fork/…`, страница на порту `8801`, файлы на `8802`.
- В копии нет расширений: `extensions: {}`, `modules.enabled: []`, `modules.paths: []`, нет ключей расширений в `hub.json`.
- MCP в копии по умолчанию: только `framelink-figma`.
- В репозитории нет личных данных: никаких `/Users/<name>` в коде и тестах. Пути по умолчанию строятся от `$HOME`.
- Код, комментарии, имена тестов — на английском. Текст для людей — через `i18n.t(key)` с ключами в `i18n/en.json` и `i18n/ru.json`, текст ядра — через `T(key, English)`. Документы в `docs/` — на русском, по ASD-STE100.
- Новая команда `hub` описывается в `core/hubhelp.txt`.
- Каждая задача добавляет запись в `CHANGES.md` в раздел `## Fork` (создаётся в задаче 1).
- Тест сначала: новый тест падает на старом коде. Один файл: `python3.12 tools/test.py <имя_без_.py>`. Полный набор — только через `remote-run -- python3.12 tools/test.py`; в отчёте указать, где шёл прогон.
- Коммиты — на английском, в конце строка `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Пуша нет.

## Review Focus

1. **Личный хаб ротирует журнал во время импорта** (порог 50 МБ, сейчас журнал 55 МБ). Ожидание: импорт замечает, что первая строка журнала называет архив, которого нет в копии, и повторяет снимок. Тест — задача 2, `test_rotation_during_copy_is_retried`.
2. **Владелец будит в копии сессию на модели расширения** (`claude-agy-*`, `claude-deepseek`). Ожидание: сессия падает с понятной ошибкой в ленте, ядро не уходит в цикл перезапусков. Проверка — задача 5, шаг 9.
3. **У копии нет входа в Codex** (`~/.hub-fork/codex-home` пустой). Ожидание: центральный хаб копии показывает ошибку входа, остальное работает. Проверка — задача 5, шаги 5 и 7.
4. **Диск не APFS или `cp -c` недоступен.** Ожидание: копирование идёт обычным способом и не падает. Тест — задача 2, `test_clone_tree_falls_back_to_plain_copy`.
5. **Владелец путает копию с личным хабом** (обе страницы на `127.0.0.1`). Ожидание: заголовок страницы копии — `Fork copy`. Тест — задача 2, `test_config_is_isolated`.

---

### Task 1: Репозиторий форка на `v1.13.0`

**Files:**
- Create: `~/code/hub-fork/.git` (репозиторий в уже существующей папке с `docs/`)
- Modify: `NOTICE`
- Modify: `CHANGES.md` (раздел `## Fork` в начале)
- Create: `docs/fork/baseline.md`

**Interfaces:**
- Produces: ветка `main` на коммите `de97a60` плюс документы; удалённый `upstream`.

- [ ] **Step 1: Создать репозиторий и взять `v1.13.0`**

```bash
cd ~/code/hub-fork
git init -b main
git remote add upstream https://github.com/icons8/hub.git
git fetch upstream --tags
git checkout -B main v1.13.0
```

Expected: `git log -1 --format=%h` → `de97a60`. `git status --short` показывает только `?? docs/`.

- [ ] **Step 2: Сверить код с тем, на чём работает личный хаб**

Run: `diff -rq -x .git -x docs -x tests -x evals -x .github ~/code/hub-fork ~/.hub-personal/layers/1.13.0-team`
Expected: отличия только в `MANIFEST.json`, `PACKAGED`, `embed`, `deploy/mac/*.app`, `LICENSE`, `CONTRIBUTORS.md`, `NOTICE` (упаковка). Других строк нет.

- [ ] **Step 3: Отметить форк в `NOTICE` и `CHANGES.md`**

В конец `NOTICE` — абзац: `This fork (hub-fork) modifies files of Hub by Icons8 v1.13.0; every change is in the git history and in CHANGES.md under "Fork".` В начало `CHANGES.md` — раздел `## Fork` с первой записью `2026-12-07 — started from icons8/hub v1.13.0 (de97a60).`

- [ ] **Step 4: Быстрая проверка окружения**

Run: `python3.12 tools/test.py test_lab_copy`
Expected: `OK`.

- [ ] **Step 5: Полный набор тестов — точка отсчёта**

Run: `remote-run -- python3.12 tools/test.py`
Expected: прогон завершён. Записать в `docs/fork/baseline.md`: где шёл прогон, сколько тестов, какие упали. Упавшие здесь тесты — исходные, а не ошибки форка.

- [ ] **Step 6: Commit**

```bash
git add NOTICE CHANGES.md docs/
git commit -m "fork: start from icons8/hub v1.13.0, add design, plan and test baseline"
```

---

### Task 2: Импорт всего хранилища — `tools/fork_copy.py`

**Files:**
- Modify: `tools/lab_copy.py` — у `prepare` новый параметр `pause_jobs=True`
- Create: `tools/fork_copy.py`
- Create: `tests/test_fork_copy.py`
- Modify: `CHANGES.md`

**Interfaces:**
- Consumes: `lab_copy.prepare`, `lab_copy.lab_config`, `lab_copy.remap_ids`, `core.journal.load_state / Journal / save_state`, `hosts.worktree.slug`.
- Produces:
  - `lab_copy.prepare(state, now, ids, src_state=None, lab_state=None, pause_jobs=True) -> dict`. При `pause_jobs=False` активные расписания остаются активными.
  - `fork_copy.main(src_state: str, src_cfg_dir: str, dst_state: str, dst_cfg_dir: str, *, keep_mcp: tuple = KEEP_MCP, claude_projects: str | None = None, now: float | None = None) -> dict` — отчёт с ключами `events`, `ids_replaced`, `awake`, `removed_jobs`, `dropped_keys`, `dropped_mcp`, `missing_paths`, `retries`.
  - `fork_copy.clone_tree(src: str, dst: str) -> None`
  - `fork_copy.copy_journal(src_state: str, dst_state: str, ids: dict) -> int` — сколько строк записано.
  - `fork_copy.rotated_from(first_line: bytes) -> str | None` — имя архива из первой строки `core.snapshot` с `why == "rotate-start"`, иначе `None`.
  - `fork_copy.copy_config(src_cfg_dir: str, dst_state: str, dst_cfg_dir: str, keep_mcp: tuple, ext_names: set) -> tuple[dict, list, list]` — настройки, удалённые ключи, удалённые MCP.
  - Метка в состоянии копии: `state["copy"] = {"of": <realpath src_state>, "made": now, "dry_schedule": True}`.
  - Файл `<dst_state>/import.json` = `{"paths": [[<realpath src_state>, <realpath dst_state>]]}`.
  - Константы: `KEEP_MCP = ("framelink-figma",)`; `HUB_DIRS = ("agents", "directions", "comments", "tasks", "attachments", "direction-repos", "my-skills", "specs", "hub-home", "workspaces", "sandbox")`; `HUB_FILES = ("boards.json",)`; `EXT_KEYS = ("antigravity", "daybudget", "engines", "model_menu", "kitchen-events", "limitwarn", "poolpass", "model-buttons", "executor-follow", "codex-tools", "conduit-share", "claude-app", "work-progress")`.

**Как устроен `main` (порядок важен):**
1. Отказ, если в `dst_state` уже есть `journal.jsonl` (как в `lab_copy`).
2. До трёх попыток снимка: `clone_tree` архива журнала → `journal.load_state(src_state)` → `copy_journal`. Если `rotated_from(первая строка копии)` называет архив, которого нет в `dst_state/journal-archive`, удалить скопированное и повторить; `retries += 1`.
3. `clone_tree` для каждой папки из `HUB_DIRS`, копия файлов из `HUB_FILES`. Чего нет у источника — пропустить.
4. `lab_copy.prepare(..., pause_jobs=False)`, затем:
   - расписания, у которых `command` или `check` содержит `<src>/ext/`, `~/<rel>/ext/` или `$HOME/<rel>/ext/`, получают `state = "removed"` и `paused_why = "copy: extension job"`; их id — в `removed_jobs`;
   - `state["copy"]` — метка копии.
5. Снимок в конец журнала копии и `save_state`, как в `lab_copy.main`.
6. `import.json` с парой путей. Ядро при старте само перепишет пути сессий, расписаний и вложений (`core/daemon.py` `take_import`, `core/pathmap.py`).
7. `direction.json`: поле `repo` под `src_state` переписать на `dst_state`.
8. Память Claude: для каждой сессии, у которой `cwd` под `src_state`, скопировать `<claude_projects>/<slug(old)>/memory` в `<claude_projects>/<slug(new)>/memory`, если она есть. По умолчанию `claude_projects = ~/.claude/projects`.
9. `missing_paths`: все пути сессий, расписаний и `direction.json` после переноса, которых нет на диске.
10. `copy_config` и запись `<dst_cfg_dir>/hub.json`. В `dst_cfg_dir` больше ничего не писать: нет `telegram.json`, `accounts.json`, `bus/`, `bus-relay/`, `page-password`.

**Что делает `copy_config`:** берёт `lab_copy.lab_config`, затем:
- удаляет ключи из `EXT_KEYS` и ключи с именами папок `<src>/ext/*`;
- `modules = {"sources": [], "enabled": [], "paths": []}`;
- `mcp` оставляет только серверы из `keep_mcp`;
- `tailnet = {"enabled": False}`, `push = {"enabled": False}`, `update = {"enabled": False, "report": False}`, `title = "Fork copy"`.

**`clone_tree`:** на macOS — `cp -cR src dst` (клон APFS: мгновенно, без лишнего места), с пометкой `# portable: APFS clone, falls back to copytree`. Если `cp` вернул ошибку — `shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)`.

- [ ] **Step 1: Написать падающие тесты**

Синтетический «живой» хаб в `setUp` строится как в `tests/test_lab_copy.py`, плюс:
- `journal-archive/journal-1-3.jsonl`, первая строка журнала — `core.snapshot` с `{"why": "rotate-start", "archive": "journal-1-3.jsonl"}`;
- `tasks/d000001.md`, `attachments/a.png`, `boards.json`, `direction-repos/kvm/x`;
- `ext/antigravity/sweep.py` и расписание `antigravity-sweep` с `--command "<live>/ext/antigravity/sweep.py"`;
- расписание `site-watch` с `--every 5m --command "<live>/project-a/deploy/site-watch.sh"`;
- сессия `hub` с `cwd` = `<live>/hub-home`;
- `directions/kvm/direction.json` с `repo` = `<live>/direction-repos/kvm`;
- последняя строка журнала без `\n` (оборванная);
- `hub.json`: `mcp` с `telegram-send`, `gmail`, `framelink-figma`; ключи `antigravity`, `daybudget`; `modules.enabled = ["antigravity"]`; `tailnet = {"enabled": true}`; рядом `telegram.json` и `accounts.json`;
- `claude_projects` — временная папка с `<slug(<live>/hub-home)>/memory/MEMORY.md`.

```python
class ForkCopy(unittest.TestCase):
    def test_live_tree_is_byte_identical_after_copy(self):
        # sha256 of every file under live state and live config before == after
        self.assertEqual(tree_digest(self.live), self.before_state)
        self.assertEqual(tree_digest(self.live_cfg), self.before_cfg)

    def test_all_storage_is_copied(self):
        for p in ("tasks/d000001.md", "attachments/a.png", "boards.json", "direction-repos/kvm/x",
                  "journal-archive/journal-1-3.jsonl", "agents/s-dev/CLAUDE.md"):
            self.assertTrue(os.path.exists(os.path.join(self.copy, p)), p)

    def test_torn_last_journal_line_is_dropped(self):
        text = open(os.path.join(self.copy, "journal.jsonl"), encoding="utf-8").read()
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("TORN", text)

    def test_active_jobs_stay_active_and_copy_is_marked(self):
        self.assertEqual(self.st["schedule"]["site-watch"]["state"], "active")
        self.assertEqual(self.st["copy"]["dry_schedule"], True)
        self.assertEqual(self.st["copy"]["of"], os.path.realpath(self.live))

    def test_extension_jobs_are_removed(self):
        self.assertEqual(self.st["schedule"]["antigravity-sweep"]["state"], "removed")
        self.assertIn("antigravity-sweep", self.report["removed_jobs"])

    def test_sessions_get_new_ids_and_only_the_hub_is_awake(self):
        self.assertFalse({s["session_id"] for s in self.st["sessions"].values()} & self.live_ids)
        self.assertEqual(self.report["awake"], ["hub"])

    def test_import_mark_moves_state_paths(self):
        mark = json.load(open(os.path.join(self.copy, "import.json")))
        self.assertEqual(mark, {"paths": [[os.path.realpath(self.live), os.path.realpath(self.copy)]]})
        # fold the fact hubd records from the mark and read the state back
        journal.Journal(os.path.join(self.copy, "journal.jsonl")).append("core.imported", data=mark)
        st = journal.load_state(self.copy)
        self.assertTrue(st["sessions"]["hub"]["cwd"].startswith(os.path.realpath(self.copy)))
        self.assertIn(os.path.realpath(self.copy), st["schedule"]["site-watch"]["command"])

    def test_direction_repo_inside_live_folder_is_rewritten(self):
        d = json.load(open(os.path.join(self.copy, "directions", "kvm", "direction.json")))
        self.assertEqual(d["repo"], os.path.join(os.path.realpath(self.copy), "direction-repos", "kvm"))

    def test_missing_targets_are_reported(self):
        self.assertIn(os.path.join(os.path.realpath(self.copy), "project-a", "deploy", "site-watch.sh"),
                      " ".join(self.report["missing_paths"]))

    def test_config_is_isolated(self):
        cfg = json.load(open(os.path.join(self.copy_cfg, "hub.json")))
        self.assertEqual(cfg["extensions"], {})
        self.assertEqual(cfg["modules"], {"sources": [], "enabled": [], "paths": []})
        self.assertNotIn("antigravity", cfg)
        self.assertNotIn("daybudget", cfg)
        self.assertEqual(sorted(cfg["mcp"]), ["framelink-figma"])
        self.assertEqual(cfg["tailnet"], {"enabled": False})
        self.assertEqual(cfg["update"], {"enabled": False, "report": False})
        self.assertEqual(cfg["title"], "Fork copy")
        self.assertEqual(sorted(os.listdir(self.copy_cfg)), ["hub.json"])

    def test_claude_memory_follows_moved_cwd(self):
        new = worktree.slug(os.path.join(os.path.realpath(self.copy), "hub-home"))
        self.assertTrue(os.path.exists(os.path.join(self.claude_projects, new, "memory", "MEMORY.md")))

    def test_rotation_during_copy_is_retried(self):
        # a second run where the first copy_journal sees a rotate-start naming an archive that was not cloned
        # (patch clone_tree to skip the archive on the first call only) -> report["retries"] == 1, state loads
        ...

    def test_clone_tree_falls_back_to_plain_copy(self):
        # patch subprocess.run to return code 1 for "cp" -> files still copied
        ...

    def test_refuses_existing_copy(self):
        with self.assertRaises(SystemExit):
            fork_copy.main(self.live, self.live_cfg, self.copy, self.copy_cfg, claude_projects=self.claude_projects)
```

`tree_digest(path)` — помощник в тестовом файле: `{relpath: sha256}` всех файлов.

Также в `tests/test_lab_copy.py`: `test_prepare_can_keep_jobs_active` — `prepare(..., pause_jobs=False)` не трогает активное расписание.

- [ ] **Step 2: Убедиться, что тесты падают**

Run: `python3.12 tools/test.py test_fork_copy`
Expected: ошибка импорта `tools.fork_copy`.

- [ ] **Step 3: Параметр `pause_jobs` в `lab_copy.prepare`**

- [ ] **Step 4: Реализовать `tools/fork_copy.py`** по порядку из раздела «Как устроен `main`». Точка входа: `python3.12 tools/fork_copy.py <src state> <src config dir> <copy state> <copy config dir>`. Отчёт печатается построчно: число событий, сколько id заменено, кто бодрствует, удалённые расписания, удалённые ключи и MCP, отсутствующие пути, повторы.

- [ ] **Step 5: Тесты проходят**

Run: `python3.12 tools/test.py test_fork_copy test_lab_copy test_portability_lint test_public_language`
Expected: `OK`.

- [ ] **Step 6: Commit**

```bash
git add tools/lab_copy.py tools/fork_copy.py tests/test_fork_copy.py tests/test_lab_copy.py CHANGES.md
git commit -m "fork: import the whole live hub into an isolated copy (tools/fork_copy.py)"
```

---

### Task 3: Расписания вхолостую в копии

**Files:**
- Modify: `core/schedule.py` — `dry`, `_fire`, `_dry_fire`, ветка `fire` в `move`, `state_text`
- Modify: `modules/scheduler/clock.py:105` — без предпроверки в копии
- Modify: `core/views.py:754` — поля `dry_runs`, `dry_last` в `schedule_view`
- Modify: `modules/web/static/js/schedule.js` (`jobRow`) — строка «вхолостую»
- Modify: `i18n/en.json`, `i18n/ru.json`
- Create: `tests/test_schedule_dry.py`
- Modify: `CHANGES.md`

**Interfaces:**
- Consumes: метка `st["copy"]["dry_schedule"]` из задачи 2.
- Produces:
  - `schedule.dry(st: dict) -> bool` — `True`, когда `st.get("copy", {}).get("dry_schedule") is True`.
  - `schedule._fire(st, job, ev, data, ctx) -> None` — нынешнее тело ветки `act == "fire"` из `move` (строки 657–681) без строки `job["last_slot"] = ...`.
  - `schedule._dry_fire(job, ev) -> None` — `job["dry_runs"] += 1`, `job["dry_last"] = ev["ts"]`.
  - В `move`: `if act == "fire": _dry_fire(job, ev) if dry(st) and not data.get("manual") else _fire(st, job, ev, data, ctx)`.
  - Ключи: `core.schedule.state_dry` (en: `"{next} · dry runs: {n}, last {at}"`, ru: `"{next} · вхолостую: {n}, последний раз {at}"`); `web.schedule.dry` (en: `"dry copy: {n} slots, last {at}"`, ru: `"копия, вхолостую: {n}, последний раз {at}"`).

- [ ] **Step 1: Падающие тесты** (`tests/test_schedule_dry.py`, на журнале во временной папке, как в `tests/test_schedule.py`)

```python
def test_due_in_dry_copy_neither_runs_command_nor_wakes_session(self):
    # copy mark in state; command job "cmd" and prompt job "ask" for session "devops"; schedule.due for each slot
    st = journal.load_state(self.dir)
    self.assertIsNone(st["schedule"]["cmd"].get("run_slot"))
    self.assertEqual(st["schedule"]["cmd"].get("runs", 0), 0)
    self.assertEqual(st["schedule"]["cmd"]["dry_runs"], 1)
    self.assertEqual(st["schedule"]["ask"]["dry_runs"], 1)
    self.assertFalse([m for m in st["messages"].values() if m.get("schedule") == "ask"])

def test_dry_slot_counts_once(self):
    # the same slot due twice -> second is rejected ("slot_done"), dry_runs stays 1

def test_without_copy_mark_due_fires_as_before(self):
    # no st["copy"] -> run_slot set for "cmd", message for "ask"

def test_state_text_shows_dry_runs(self):
    self.assertIn("dry runs: 1", schedule.state_text(job, now, "UTC", lang="en"))

def test_schedule_view_carries_dry_fields(self):
    row = next(r for r in views.schedule_view(st) if r["id"] == "cmd")
    self.assertEqual((row["dry_runs"], row["dry_last"]), (1, job["dry_last"]))

def test_clock_in_dry_copy_skips_the_precheck(self):
    # Clock.step with a job that has --check and a due slot; patch Clock.check -> not called;
    # put("schedule.due", ...) called with {"slot": slot}
```

- [ ] **Step 2: Убедиться, что тесты падают**

Run: `python3.12 tools/test.py test_schedule_dry`
Expected: FAIL — нет `dry_runs`.

- [ ] **Step 3: `dry`, `_fire`, `_dry_fire` и ветка в `move`** (`core/schedule.py`).

- [ ] **Step 4: Часы без предпроверки в копии.** В `Clock.step` условие предпроверки: `if slot is not None and job.get("check") and not schedule.dry(st):`. Остальное без изменений: в копии `run_slot` ставит только ручной запуск (задача 4).

- [ ] **Step 5: Показ.** `state_text` для активного расписания с `dry_runs` возвращает `core.schedule.state_dry`. `schedule_view` отдаёт `dry_runs` и `dry_last`. `jobRow` в `schedule.js` добавляет строку `web.schedule.dry`, если `j.dry_runs`.

- [ ] **Step 6: Тесты проходят**

Run: `python3.12 tools/test.py test_schedule_dry test_schedule test_schedule_check test_i18n`
Expected: `OK`.

- [ ] **Step 7: Commit**

```bash
git add core/schedule.py modules/scheduler/clock.py core/views.py modules/web/static/js/schedule.js i18n/en.json i18n/ru.json tests/test_schedule_dry.py CHANGES.md
git commit -m "fork: schedule jobs only count their slots in a copy (dry run)"
```

---

### Task 4: Ручной запуск `hub schedule run <id>`

**Files:**
- Modify: `core/schedule.py` — `apply` принимает `schedule.run_now`; `_run_now`; `live_refs`
- Modify: `bin/hub` (`schedule_cmd`) — подкоманда `run`
- Modify: `core/hubhelp.txt` — описание `hub schedule run`
- Modify: `i18n/en.json`, `i18n/ru.json`
- Create: `tests/test_schedule_run_now.py`
- Modify: `CHANGES.md`

**Interfaces:**
- Consumes: `schedule._fire` из задачи 3.
- Produces:
  - Событие `schedule.run_now`, entity — id расписания, data — метки владельца, как у других команд CLI.
  - `schedule._run_now(st, job, ev, data, ctx) -> None`:
    - отказ `core.schedule.run_now_owner` (`"only the owner runs a job by hand"`), если `data.get("owner") is not True` или есть `data.get("session")`;
    - отказ `core.schedule.run_now_state` (`"the job is {state}: only an active or paused job runs by hand"`) для состояний кроме `active` и `paused`;
    - иначе `_fire(st, job, ev, {**data, "slot": int(ev["ts"]), "manual": True}, ctx)`. `last_slot` не меняется.
  - `schedule.live_refs(job: dict, live_root: str, home: str) -> list[str]` — пути личного хаба в `command`, `check` и `prompt`. Учитывает три формы: `<live_root>/…`, `~/<rel>/…`, `$HOME/<rel>/…`, где `rel` — `live_root` относительно `home`.
  - CLI: `hub schedule run <id> [--anyway]`. В копии (`st.get("copy")`), если `live_refs` не пуст и нет `--anyway`, — выход с кодом 2 и текстом `cli.schedule.run_live` (ru: `"Расписание {id} ссылается на папку личного хаба: {paths}. Запустить всё равно: hub schedule run {id} --anyway"`). Иначе `put("schedule.run_now", id)` и печать `cli.schedule.run_done` (ru: `"Расписание {id} запущено вручную."`).

- [ ] **Step 1: Падающие тесты**

```python
def test_run_now_command_sets_run_slot_even_in_dry_copy(self):
    st = self.fold("schedule.run_now", "cmd", OWNER)
    self.assertEqual(st["schedule"]["cmd"]["run_slot"], int(self.last_ts))
    self.assertEqual(st["schedule"]["cmd"]["runs"], 1)

def test_run_now_prompt_wakes_session_once(self):
    st = self.fold("schedule.run_now", "ask", OWNER)
    self.assertEqual(len([m for m in st["messages"].values() if m.get("schedule") == "ask"]), 1)

def test_run_now_keeps_last_slot(self):
    # last_slot before == last_slot after

def test_run_now_refused_for_a_session(self):
    # data {"channel": "cli", "session": "devops"} -> rejected, run_slot not set

def test_run_now_refused_for_removed_job(self):
    # job removed first -> rejected

def test_live_refs_finds_all_three_forms(self):
    job = {"command": "$HOME/.hub-x/a.sh; ~/.hub-x/b.sh", "check": "/h/.hub-x/c.sh", "prompt": "see /tmp"}
    self.assertEqual(schedule.live_refs(job, "/h/.hub-x", "/h"),
                     ["$HOME/.hub-x/a.sh", "~/.hub-x/b.sh", "/h/.hub-x/c.sh"])

def test_scheduled_command_env_points_hub_at_the_copy(self):
    env = Clock(self.dir, ...).env(job)
    self.assertEqual(env["HUB_STATE_DIR"], self.dir)
    self.assertTrue(env["PATH"].startswith(os.path.join(REPO, "bin") + os.pathsep))
```

- [ ] **Step 2: Убедиться, что тесты падают**

Run: `python3.12 tools/test.py test_schedule_run_now`
Expected: FAIL — событие отклонено как неизвестное.

- [ ] **Step 3: `_run_now` и `live_refs`; ветка в `apply` перед `move`.**

- [ ] **Step 4: Подкоманда `run` в `schedule_cmd`** и абзац в `core/hubhelp.txt` рядом с `rm` и `retarget`.

- [ ] **Step 5: Тесты проходят**

Run: `python3.12 tools/test.py test_schedule_run_now test_schedule_dry test_schedule test_i18n test_clihelp`
Expected: `OK`.

- [ ] **Step 6: Полный набор**

Run: `remote-run -- python3.12 tools/test.py`
Expected: упали только тесты из `docs/fork/baseline.md`.

- [ ] **Step 7: Commit**

```bash
git add core/schedule.py bin/hub core/hubhelp.txt i18n/en.json i18n/ru.json tests/test_schedule_run_now.py CHANGES.md
git commit -m "fork: hub schedule run <id> runs one job by hand, a copy guards live paths"
```

---

### Task 5: Запуск копии в песочнице и проверка на живых данных

**Files:**
- Create: `tools/fork_up.sh` — запуск копии
- Create: `tools/fork_hub.sh` — команда `hub` для копии
- Create: `docs/fork/README.md` — как пересобрать, запустить, остановить и удалить копию (на русском)
- Modify: `CHANGES.md`

**Interfaces:**
- `tools/fork_up.sh`. Переменные со значениями по умолчанию:
  - `FORK_STATE=$HOME/.hub-fork`, `FORK_CONFIG=$HOME/.config/hub-fork`;
  - `FORK_WEB_PORT=8801`, `FORK_FILES_PORT=8802`;
  - `FORK_PYTHON=python3.12`, `FORK_CODEX_BIN=$HOME/.local/bin/codex`;
  - `FORK_LIVE_STATE=$HOME/.hub-personal`, `FORK_LIVE_CONFIG=$HOME/.config/hub-personal`.

  Экспортирует `HUB_STATE_DIR`, `HUB_CONFIG_DIR`, `HUB_WEB_PORT`, `HUB_FILES_PORT`, `HUB_CODEX=1`, `HUB_CODEX_BIN`, `HUB_NO_SYSTEM_AGENTS=1`, `HUB_NO_OFFICIAL_MARKETPLACE=1`, `HUB_NO_REPORT=1`, `HUB_NO_STATS=1`. Затем:

  ```
  exec sandbox-exec -p '(version 1)(allow default)(deny file-write* (subpath "<FORK_LIVE_STATE realpath>") (subpath "<FORK_LIVE_CONFIG realpath>"))' \
       "$FORK_PYTHON" "<repo>/bin/hub-up" --only hubd,web,files,scheduler
  ```

  Если `sandbox-exec` нет, скрипт не запускает копию и пишет почему.
- `tools/fork_hub.sh` — те же переменные; `exec "$FORK_PYTHON" "<repo>/bin/hub" "$@"`.

- [ ] **Step 1: Написать оба скрипта.**

Run: `bash -n tools/fork_up.sh && bash -n tools/fork_hub.sh && python3.12 tools/test.py test_portability_lint`
Expected: без ошибок, `OK`.

- [ ] **Step 2: Проверить запрет записи до запуска копии.** `touch` здесь — это проверка: песочница не даст ему создать файл.

Run: `sandbox-exec -p '(version 1)(allow default)(deny file-write* (subpath "'$HOME/.hub-personal'"))' /usr/bin/touch $HOME/.hub-personal/.fork-guard-probe; echo $?`
Expected: `Operation not permitted`, код `1`. Файл `~/.hub-personal/.fork-guard-probe` не появился.

- [ ] **Step 3: Импорт**

Run: `python3.12 tools/fork_copy.py ~/.hub-personal ~/.config/hub-personal ~/.hub-fork ~/.config/hub-fork`
Expected: отчёт печатает:
- около 1 327 сессий, бодрствует только `hub-core`;
- удалённые расписания `antigravity-sweep` и `executor-follow`;
- удалённые MCP `telegram-send`, `telegram-read`, `chrome-live`, `kaiten`, `gmail`, `cua_repl`;
- список отсутствующих путей. В нём должны быть `project-a/deploy/*`, `project-x`, `project-y`, `project-z`.

Сохранить отчёт в `docs/fork/import-report.md`.

- [ ] **Step 4: Владелец входит в Codex для копии** (отдельный вход: токен Codex одноразовый, общий вход выбил бы личный хаб)

Попросить владельца выполнить: `! CODEX_HOME=$HOME/.hub-fork/codex-home $HOME/.local/bin/codex login`
Expected: `Successfully logged in`.

- [ ] **Step 5: Запустить копию в фоне**

Run: `nohup tools/fork_up.sh > ~/.hub-fork/logs/hub-up.log 2>&1 &` — затем ждать, пока `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8801/` не вернёт `200` (Monitor с циклом `until`).
Expected: `200`. В логе нет `Traceback`.

- [ ] **Step 6: Копия видит всё хранилище и все расписания**

Run:
- `tools/fork_hub.sh schedule list --all | grep -c '^'`;
- `cat ~/.hub-fork/instance.json`;
- `ls ~/.hub-fork/directions`.

Expected:
- в списке расписаний — все записи из `state.json` копии;
- у активных — «следующий запуск»;
- `instance.json` — имя `fork`;
- 17 папок направлений (16 и `_archive`).

- [ ] **Step 7: Копия не трогает внешний мир**

Run:
- `pgrep -fl 'hub-fork' | grep -E 'telegram|tailnet|bus-relay|update|cloudflare'`;
- `grep -rl 'Operation not permitted' ~/.hub-fork/logs | head`.

Expected:
- первая команда ничего не печатает;
- вторая — пусто. Если не пусто, это попытки записи в личный хаб, которые остановила песочница. Разобрать каждую и записать в `docs/fork/import-report.md`.

- [ ] **Step 8: Расписание вхолостую.** Дождаться слота `site-watch` (каждые 5 минут).

Run: `tools/fork_hub.sh schedule list | grep site-watch`
Expected:
- строка с «вхолостую: 1» или больше;
- файла `~/.hub-fork/logs/schedule/site-watch.log` нет.

- [ ] **Step 9: Разбудить две сессии.** Одну на Claude или Codex, одну на модели расширения (`claude-agy-*`).

Run: `tools/fork_hub.sh send <имя> "Скажи, в какой папке ты работаешь, и ничего не меняй."`
Expected:
- первая отвечает: новая беседа, путь внутри `~/.hub-fork` или рабочий репозиторий;
- вторая падает с понятной ошибкой в ленте;
- `hubd` не перезапускается по кругу: в `hub-up.log` нет повторяющихся стартов.

- [ ] **Step 10: Commit**

```bash
git add tools/fork_up.sh tools/fork_hub.sh docs/fork/ CHANGES.md
git commit -m "fork: run the copy in a write-guard sandbox; import report"
```

- [ ] **Step 11: Приёмка владельцем** — через скилл `stepwise-acceptance`, по одному пункту:
1. Страница копии `http://127.0.0.1:8801`: заголовок `Fork copy`, сессии, направления, доски.
2. Расписания: все на месте, у активных видно следующий запуск и счётчик «вхолостую».
3. Отчёт импорта: список путей, которых в копии нет.
4. Личный хаб работает как раньше: Telegram, расписания, сессии.
