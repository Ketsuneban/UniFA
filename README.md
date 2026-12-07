# UniFA

Самостоятельный файловый менеджер для Linux с настольным интерфейсом GTK, CLI, службой Unix socket и отдельным резервным интерфейсом. Текущая сборка разработки реализует пользовательский локальный профиль. Полный статус требований и интеграций приведён в [матрице D-008](docs/requirements-matrix.csv) и [ограничениях](docs/known-limitations.md).

## Запуск из исходников

На Ubuntu 24.04 или Zorin OS 18 нужны Python 3.11+, PyGObject, GTK 3 и системные значки GTK. Для изолированных миниатюр PNG/JPEG нужны Pillow и libseccomp. Для графического резерва дополнительно нужен Tk. Для CLI, службы и текстового резерва достаточно стандартной библиотеки Python на Linux с доступным `/proc`.

```bash
root="$(mktemp -d)"
mkdir -m 700 "$root/files" "$root/state"
printf '%s\n' 'Проверка UniFA' > "$root/files/Пример.txt"
/usr/bin/python3 -m unifa --root "$root/files" --state "$root/state" gui
```

| Сценарий | Команда после общих параметров |
| --- | --- |
| Запустить настольный менеджер | `gui` |
| Список в JSON | `op list '{"path":"/","limit":40}'` |
| Рекурсивный поиск по имени | `op search '{"path":"/","query":"Пример"}'` |
| История файловых заданий | `op jobs` |
| Текстовый резерв | `reserve` |
| Резерв Tk | `reserve --graphical` |
| Служба для `unifa request` | `serve` |

`--root` задаёт пользовательский каталог, соответствующий логическому `/`. Если параметр опущен, используется `UNIFA_ROOT` или домашний каталог. `--state` задаёт отдельный каталог профиля. `--read-only` запрещает файловые операции записи, приём входящих и изменения параметров через UniFA.

Для отдельного теста службы создайте личный `XDG_RUNTIME_DIR` с режимом 0700, запустите `serve` и в другом терминале задайте тот же runtime-каталог. Пример запроса `unifa request hello`. Служба запускается вручную.

## Сборка

```bash
/usr/bin/python3 packaging/build_deb.py dist
/usr/bin/python3 packaging/build_reserve.py dist/UniFA-reserve.tar.gz
/usr/bin/python3 packaging/build_appimage.py dist
GSETTINGS_BACKEND=memory xvfb-run -a /usr/bin/python3 -m unittest discover -s tests -v
```

AppImage использует системную среду Python/GTK. Сборщик загружает версионированный appimagetool и проверяет закреплённый SHA‑256 инструмента и runtime. Скриншоты можно воспроизвести на X11 через `xvfb-run -a /usr/bin/python3 packaging/capture_ui.py dist/screenshots`. Для этого требуются Tk, Pillow и libseccomp. `.deb` можно проверить распаковкой `dpkg-deb -x` без установки.

## Документация

- [Архитектура и миграция](docs/architecture.md)
- [API и клиент](docs/api.md)
- [Модель угроз](docs/security-threat-model.md)
- [Реестр форматов](docs/format-registry.md)
- [Настройки](docs/settings.md)
- [Контракт локального провайдера](docs/provider-contracts.md)
- [Автономный и резервный запуск](docs/standalone-and-reserve.md)
- [Контракты будущей интеграции](docs/future-iommu-integration.md)
- [Отчёт о проверке](docs/verification-report.md)
