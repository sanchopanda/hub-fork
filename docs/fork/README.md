# Копия личного хаба (этап 1 форка)

Копия работает из репозитория `~/code/hub-fork` на импортированных данных личного хаба и изолирована от него и от внешнего мира.

## Где лежат файлы копии

- Состояние: `~/.hub-fork`
- Настройки: `~/.config/hub-fork`
- Имя экземпляра: `fork` (`~/.hub-fork/instance.json`, ветки исполнителей `task/@fork/...`)
- Страница копии: `http://127.0.0.1:8801` (заголовок `Fork copy`)
- Сервер файлов: `http://127.0.0.1:8802`
- Вход Codex копии: `~/.hub-fork/codex-home/auth.json` — симлинк на `~/.codex/auth.json` (тот же файл, что у личного хаба и терминала)

## Защита личного хаба

1. Импорт (`tools/fork_copy.py`) только читает `~/.hub-personal` и `~/.config/hub-personal`.
2. Все сессии получают новые `session_id` и засыпают (бодрствует только центральный хаб).
3. Активные расписания остаются активными с меткой `dry_schedule: true`: часы копии засчитывают слоты «вхолостую» (`dry_runs`), не запуская команды, предпроверки и сессии.
4. Процесс копии (`tools/fork_up.sh`) запускается только под `sandbox-exec`, который запрещает запись в `~/.hub-personal` и `~/.config/hub-personal`. Без `sandbox-exec` запуск запрещён.
5. Не поднимаются части `telegram`, `tailnet`, `bus-relay`, `update`, `cloudflare`, расширения и модули. Из MCP по умолчанию оставлен только `framelink-figma`.

## Импорт с нуля или пересборка снимка

Перед повторным импортом остановите копию и удалите старые папки копии (если хотите сохранить вход Codex копии — сохраните `~/.hub-fork/codex-home` в сторону и верните после импорта):

```bash
cd ~/code/hub-fork
tools/fork_hub.sh stop || true
rm -rf ~/.hub-fork ~/.config/hub-fork ~/.config/agents-hub/hubs/fork.json
python3.12 tools/fork_copy.py ~/.hub-personal ~/.config/hub-personal ~/.hub-fork ~/.config/hub-fork
```

## Вход в Codex для копии

Входить не нужно. `tools/fork_up.sh` сам делает `~/.hub-fork/codex-home/auth.json` симлинком на `~/.codex/auth.json` (`tools/fork_codex_link.py`), если файла там нет. Токен обновления Codex одноразовый, поэтому делится именно **файл**, а не копия токена: обновлённый ключ пишется в тот же файл, и копии не расходятся (так же устроен личный хаб).

Не используйте `~/.local/bin/codex` для копии: это обёртка, она жёстко ставит `CODEX_HOME=~/.codex`. `fork_up.sh` берёт настоящий бинарь (`/opt/homebrew/bin/codex`) и отказывается от обёртки. Вход в `~/.codex` — как обычно, `codex login` в терминале.

## Запуск копии

```bash
cd ~/code/hub-fork
mkdir -p ~/.hub-fork/logs
nohup tools/fork_up.sh > ~/.hub-fork/logs/hub-up.log 2>&1 &
```

Проверка готовности страницы:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8801/
```

## Команды CLI копии

Используйте обёртку `tools/fork_hub.sh` вместо глобального `hub`:

```bash
tools/fork_hub.sh status
tools/fork_hub.sh schedule list
tools/fork_hub.sh schedule run <id>
```

Если расписание ссылается на папку личного хаба, `schedule run` откажет с кодом `2` и покажет найденные пути (флаг `--anyway` снимает программную проверку, но `sandbox-exec` всё равно не даст записать в папки личного хаба).

## Остановка копии

```bash
cd ~/code/hub-fork
tools/fork_hub.sh stop
```

## Полное удаление копии

```bash
cd ~/code/hub-fork
tools/fork_hub.sh stop || true
rm -rf ~/.hub-fork ~/.config/hub-fork ~/.config/agents-hub/hubs/fork.json
```
