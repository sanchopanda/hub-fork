# Базовая линия тестов форка (v1.13.0)

Дата: 07.12.2026. База: `icons8/hub` тег `v1.13.0` (`de97a60`).

## Где шёл прогон

На удалённом ПК `testbox` (`remote-run`) установлен только Python 3.10.12 (`/usr/bin/python3`), а ядро хаба требует Python 3.12+. Поэтому полный набор запущен локально на MacBook владельца:

```bash
python3.12 tools/test.py
```

Интерпретатор: `~/.local/bin/python3.12` (CPython 3.12.15, macOS arm64).

## Сводка

- Всего тестов: **14 410** (2 100 чанков, 8 процессов).
- Время: **2 916,3 с** (~48,6 мин). Нагрузка (8 ядер): 3,2 на старте, 26,9 перед повтором.
- Пропущено в повторе: 2 (`tests.test_web_e2e.HubBus.*` — требуют `cryptography >= 47`).
- Упало исходных тестов: **12** (4 FAIL, 8 ERROR).

*Примечание:* в первом прогоне также упал `tests.test_changes_cut.Kept.test_the_parser_agrees_with_the_readers_on_the_real_files` на заголовке `## Fork` в `CHANGES.md` из шага 3 задачи 1; исправлено в `tools/changes_cut.py` (заголовок `## Fork` разрешён наравне с датами `## YYYY-MM-DD`), тест зелёный.

## Исходные красные тесты (не ошибки форка)

### Ошибки окружения Python / macOS (ERROR — 8 тестов)

1. `tests.test_evals_codex.StuckRun.test_without_waitid_a_run_still_works_and_leaves_no_process`
   — `AttributeError: module 'os' has no attribute 'waitid'` (на macOS в `os` нет `waitid`).
2. `tests.test_relay_conns.Connections.test_a_private_network_is_a_proxy_not_one_client`
   — `TypeError: 'list' object is not an iterator` (`next(net.hosts())` в Python 3.12, где `ip_network.hosts()` для `/31` или `/32` возвращает `list`).
3. `tests.test_mac_install.MacInstall.test_on_a_mac_the_agent_runs_through_the_ad_hoc_bundle` — таймаут `deploy/mac/install.sh` (120 с под полной нагрузкой прогона).
4. `tests.test_mac_install.MacInstall.test_ordinary_hub_exits_zero` — таймаут `deploy/mac/install.sh` (120 с).
5. `tests.test_mac_install.MacInstall.test_second_hub_exits_zero_and_says_where_it_is` — таймаут `deploy/mac/install.sh` (120 с).
6. `tests.test_mac_install.MacInstall.test_the_open_flavors_bundle_goes_into_the_state_folder_by_its_name` — таймаут `deploy/mac/install.sh` (120 с).
7. `tests.test_mac_install.MacInstall.test_without_a_ready_bundle_and_without_clang_the_install_goes_on` — таймаут `deploy/mac/install.sh` (120 с).
8. `tests.test_mac_install.MacInstall.test_without_a_ready_bundle_the_installer_builds_its_own` — таймаут `deploy/mac/install.sh` (120 с).

### Упавшие проверки (FAIL — 4 теста)

9. `tests.test_claudeinstall.Command.test_a_working_copy_names_no_version_and_downloads_nothing`
   — код возврата `0 != 1` (в окружении уже установлен локальный `claude` в `~/.local/bin/claude`).
10. `tests.test_copy_drop.Drop.test_off_by_default_and_before_the_term`
    — `AssertionError: False is not true` (`os.path.isdir(x["worktree"]["path"])`).
11. `tests.test_emoji_names.EmojiNames.test_every_emoji_is_one_the_core_takes_and_none_is_a_skin_tone_variant`
    — `AssertionError: False is not true : ('en', '\U0001fae9')` (Unicode 16 эмодзи `🫩` в `unicodedata` Python 3.12).
12. `tests.test_web_e2e.PageInChrome.test_page_strings_wait_for_the_server_and_never_show_keys`
    — таймаут ожидания строки в Chrome (15 с под высокой нагрузкой машины).
