# Nocturne 2.15

Одна общая кодовая база для ПК и телефона:

* `core/` — поиск, история, статистика, плейлисты, источники, кэш, LAN-синхронизация, брейкпоинты раскладки (`layout.py`), абстракция аудиобэкенда;
* `desktop/` — нативное ПК-приложение на PySide6 (Qt Widgets, Qt WebEngine для мини-браузера сервисов со встроенным AdBlock, воспроизведение через `mpv`);
* `phone/` — мобильное приложение на Flet (`flet_audio`) + legacy-виджет `Nocturne.owl`;
* `.github/workflows/build-apk.yml` — облачная сборка APK.

Данные хранятся локально (Local-First) в `~/.local/share/nocturne/` (на Windows — `%USERPROFILE%\.local\share\nocturne\`), репозиторий данные пользователя не затрагивает. Путь можно переопределить переменной окружения `NOCTURNE_HOME`.

---

## Быстрая установка в один клик (Releases)

Готовые установщики собираются автоматически при каждом обновлении и лежат в разделе **[Releases](https://github.com)**:
- **Windows (`Nocturne-Setup-x64.exe`):** скачай и запусти установщик — программа установится без прав администратора и создаст ярлык на Рабочем столе.
- **Linux (`nocturne_amd64.deb`):** скачай пакет и открой двойным кликом в Центре приложений (кнопка «Установить»).
- **Android (`Nocturne.apk`):** скачай и установи на смартфон или планшет.

---

## Установка и запуск на Windows

### Вариант 1. Автоматически через `install-windows.bat` (рекомендуется)

1. Установи **Python 3.11 или новее** с официального сайта: https://www.python.org/downloads/.
   В установщике обязательно отметь галочку **Add python.exe to PATH**.
2. Склонируй репозиторий или скачай ZIP и распакуй его в удобную папку.
3. Дважды кликни по файлу **`install-windows.bat`** в корне проекта (или запусти его из терминала: `install-windows.bat`).

Скрипт автоматически:
* создаст виртуальное окружение `venv` в папке проекта;
* установит зависимости из `requirements.txt` (`PySide6`);
* создаст на Рабочем столе ярлык **Nocturne** с иконкой `assets/icon.ico`, который запускает `venv\Scripts\pythonw.exe -m desktop.app` — **без окна консоли**.

После завершения запускай Nocturne двойным кликом по ярлыку **Nocturne** на Рабочем столе.

### Вариант 2. Вручную (Windows)

В терминале (PowerShell или cmd), находясь в корне репозитория:

```bat
py -3 -m venv venv
venv\Scripts\python.exe -m pip install --upgrade pip
venv\Scripts\python.exe -m pip install -r requirements.txt
venv\Scripts\pythonw.exe -m desktop.app
```

`pythonw.exe` запускает приложение без консоли. Если нужно видеть логи/ошибки в консоли, запусти:
`venv\Scripts\python.exe -m desktop.app`.

### Проигрыватель `mpv` на Windows

Для воспроизведения музыки нужен `mpv.exe` в `PATH`:
* через winget: `winget install mpv` (или `winget install --id shinchiro.mpv`), либо скачай сборку с https://mpv.io/installation/;
* после установки `mpv` закрой и заново открой Nocturne (или перезагрузи ПК, чтобы обновился `PATH`).

---

## Установка и запуск на Linux

### Вариант 1. Через `install-desktop.sh` (рекомендуется)

1. Установи системные пакеты: `python3`, `python3-venv` (для Debian/Ubuntu) и `mpv` (проигрыватель музыки):
   * Debian / Ubuntu: `sudo apt update && sudo apt install python3-venv python3-pip mpv`
   * Fedora: `sudo dnf install python3 mpv`
   * Arch Linux: `sudo pacman -S --needed python mpv`
   * Qt WebEngine (мини-браузер сервисов) уже входит в pip-пакет `PySide6`; если системе не хватает библиотек (`libnss3`, `libgbm1`, `libasound2`/`libasound2t64`), установи их через пакетный менеджер дистрибутива.
2. Перейди в папку репозитория и запусти скрипт:

```bash
chmod +x install-desktop.sh
./install-desktop.sh
```

Скрипт:
* создаёт (или использует существующий) venv `~/.local/share/nocturne/venv` (переопределяется переменной `NOCTURNE_VENV`);
* ставит зависимости из `requirements.txt`;
* создаёт лаунчер `~/.local/bin/nocturne`, ярлык приложения в меню и иконки.

3. Запуск:
* командой `nocturne` в терминале (убедись, что `~/.local/bin` есть в `PATH`);
* или через меню приложений → **Nocturne**.

### Вариант 2. Вручную (Linux)

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m desktop.app
```

---

## Быстрый предпросмотр мобильного интерфейса (Flet) на ПК

Мобильный UI на Flet использует то же общее ядро `core/` и адаптивную сетку профиля (`core/layout.py`).

В активированном виртуальном окружении доустанови Flet-зависимости и запусти веб-предпросмотр:

```bash
# Linux / macOS (после: source .venv/bin/activate или source venv/bin/activate)
pip install -r phone/requirements.txt
flet run phone --web -p 8550
```

```bat
:: Windows (после активации: venv\Scripts\activate)
pip install -r phone\requirements.txt
flet run phone --web -p 8550
```

Открой в браузере `http://127.0.0.1:8550` (порт можно поменять флагом `-p`).
Чтобы открыть мобильный интерфейс в отдельном окне вместо браузера, убери `--web` из команды `flet run` или выполни `python phone/main.py` (`phone/main.py` сам добавляет корень проекта в `sys.path`).

## Сборка APK без Android SDK на ПК

Никакой тяжёлый SDK локально не нужен. Сделай форк/клон этого репозитория в свой GitHub и отправь изменения:

```bash
git remote set-url origin https://github.com/<твой-логин>/nocturne.git
git push -u origin main
```

GitHub Actions (`Build Nocturne APK`) сам:
1. копирует общий `core/` в `phone/core`,
2. ставит `flet==1.2.0` и `flet-audio==1.2.0` (`phone/requirements.txt`),
3. выполняет `flet build apk phone`,
4. кладёт `Nocturne.apk` в **Artifacts** и прикрепляет к релизу **latest-apk** (Releases).

Из Releases можно скачать `Nocturne.apk` и отправить друзьям. Каждый новый пуш обновляет APK в том же релизе.

## Синхронизация ПК ↔ телефон

* На ПК: `nocturne` → вкладка «Синхронизация» → 6-значный код и IP в локальной сети.
* На телефоне: вкладка «Офлайн и Настройки» → «Найти ПК» или вручную `http://<IP-ПК>:8750` + код → «Сопряжь».
* Общие: история, статистика, плейлисты, источники. Локальные: очередь и позиция воспроизведения.
