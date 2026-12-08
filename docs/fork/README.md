# Копия форка хаба для разработки

Слово владельца (08.12.2026): основной и личный хабы никак не пересекаются с форком; форк — только его разработка. Поэтому копия — **чистый хаб без импорта**: пустые задачи, сессии, расписания, направления. Импорт личного хаба (этап 1) сохранён в архиве и не используется. `tools/fork_copy.py` остаётся в репозитории, но копию им не собирают.

## Где лежат файлы копии

- Всё внутри `~/.hub-fork`: состояние, настройки (`~/.hub-fork/config/hub.json`), рабочие папки сессий (`~/.hub-fork/workspaces/<имя>`), папка центрального хаба (`~/.hub-fork/hub-home`).
- Архив прежнего импортированного состояния — `~/.hub-fork/archive/imported-<дата>/`: его не удаляют. В нём же старые настройки (`settings-hub.json`, `config-dir-hub-fork`) и запись реестра хабов (`registry-entry-fork.json`).
- Страница копии: `http://127.0.0.1:8801` (заголовок `Fork dev`), сервер файлов `http://127.0.0.1:8802`.
- В реестр хабов машины (`~/.config/agents-hub/hubs`) копия не пишет: песочница не даёт, `hub-up` пишет «instance: not adopted» и работает дальше.

## Входы движков (ничего не копируется)

- Codex: `~/.hub-fork/codex-home/auth.json` — симлинк на `~/.codex/auth.json` (`tools/fork_codex_link.py` создаёт его при запуске). Бинарь — `/opt/homebrew/bin/codex`, не обёртка `~/.local/bin/codex`.
- Claude: долгий токен владельца (`claude setup-token`) лежит в секретах хаба под именем `fork-claude-token`. Если секрет есть, `fork_up.sh` перезапускает себя через `hub secret exec` и передаёт токен копии как `CLAUDE_CODE_OAUTH_TOKEN`; папка Claude у копии — `~/.hub-fork/claude-home`. Значение нигде не печатается и не пишется. Секрета нет — вход Claude у копии не настроен (ответ «Not logged in»). Имя секрета меняет `FORK_CLAUDE_SECRET`; `FORK_CLAUDE_CONFIG_DIR` задаёт папку Claude вручную. `~/.claude-work` форк не трогает.
- agy: обычный вход `agy` (`~/.gemini`). OpenCode: обычные входы (`~/.local/share/opencode`, `~/.config/opencode`).

## Защита

1. Копия запускается только через `tools/fork_up.sh`, под `sandbox-exec`. Профиль строит `tools/fork_guard.py`: **запись под домашней папкой запрещена**, кроме `~/.hub-fork`, временных папок и того, что нужно входам движков (`~/.claude-work` — если папку Claude задали вручную, `~/.claude.json`, `~/.codex/auth.json`, `~/.gemini`, папки OpenCode, кэши). Личный хаб закрыт всегда. Остальное открывается намеренно через `FORK_WRITE_ALLOW` (пути через двоеточие). Чтение не ограничено, сеть не режется.
2. Копия помечена `copy` в состоянии: расписание идёт «вхолостую», ядро не начинает работу само — ни напоминаний об задачах, ни пробуждений, ни уборки рабочих папок (`daemon.COPY_SKIPS`). Работает только то, о чём просит владелец.
3. Не поднимаются `telegram`, `tailnet`, `bus-relay`, `update`, `cloudflare`, расширения и модули; MCP нет; браузеров нет.
4. Окружение вызывающей сессии не просачивается: `fork_up.sh` снимает `HUB_SESSION`, `HUB_TREE`, `HUB_OWNER_CLAUDE_CONFIG_DIR`, `CLAUDE_CODE_OAUTH_TOKEN` и подобное.

## Собрать чистую копию

Копию сначала останавливают. Прежнее состояние целиком уходит в архив:

```bash
cd ~/code/hub-fork
tools/fork_hub.sh stop || true
python3.12 tools/fork_new.py ~/.hub-fork ~/.hub-fork/config
```

Уже чистую копию команда не трогает (`--force` архивирует и её).

## Запуск

Запуск — фоновой задачей сессии (`run_in_background`, `timeout 7200000`) или в терминале:

```bash
cd ~/code/hub-fork
tools/fork_up.sh > ~/.hub-fork/logs/hub-up.log 2>&1
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8801/
```

Если Mac с закрытой крышкой (`DarkWake`), ядро откладывает запуск сессий; для разработки на таком Mac копию запускают с шимом пробы `ioreg` вне репозитория (`PYTHONPATH` на папку с `sitecustomize.py`, который подменяет ответ `ioreg`).

## Команды CLI копии

```bash
tools/fork_hub.sh status
tools/fork_hub.sh session new dev-agy
tools/fork_hub.sh session model dev-agy agy/gemini-4-neon --effort low
tools/fork_hub.sh send dev-agy "Скажи, в какой ты папке."
tools/fork_hub.sh limits
tools/fork_hub.sh stop
```

## Удаление копии

Архив с прежним состоянием удаляет только владелец:

```bash
tools/fork_hub.sh stop || true
# ~/.hub-fork целиком, вместе с archive/ — только по слову владельца
```
