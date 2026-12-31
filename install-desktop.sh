#!/usr/bin/env bash
# Установка нативного Nocturne на ПК (Linux, Wayland/X11).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
VENV="${NOCTURNE_VENV:-$HOME/.local/share/nocturne/venv}"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" \
         "$HOME/.local/share/icons/hicolor/scalable/apps" \
         "$HOME/.local/share/icons/hicolor/512x512/apps" \
         "$HOME/.local/share/icons/hicolor/256x256/apps" \
         "$HOME/.local/share/nocturne"

echo "== Nocturne: установка на ПК =="
if ! command -v mpv >/dev/null 2>&1; then
  echo "!! Внимание: mpv не найден в PATH — для воспроизведения музыки"
  echo "   установите mpv (например: sudo apt install mpv / sudo dnf install mpv / sudo pacman -S mpv)."
fi
if [ ! -x "$VENV/bin/python" ]; then
  echo "-> Создаю venv: $VENV"
  python3 -m venv "$VENV"
fi
if [ -f "$HERE/requirements.txt" ]; then
  echo "-> Ставлю зависимости из requirements.txt в venv..."
  "$VENV/bin/python" -m pip install --upgrade pip
  "$VENV/bin/python" -m pip install -r "$HERE/requirements.txt"
elif ! "$VENV/bin/python" -c "import PySide6" >/dev/null 2>&1; then
  echo "-> Ставлю PySide6 в venv..."
  "$VENV/bin/python" -m pip install --upgrade pip PySide6
fi

ln -sf "$HERE/bin/nocturne" "$HOME/.local/bin/nocturne"
cp -f "$HERE/desktop/nocturne.desktop" "$HOME/.local/share/applications/nocturne.desktop"
sed -i "s|^Exec=nocturne$|Exec=$HOME/.local/bin/nocturne|" \
  "$HOME/.local/share/applications/nocturne.desktop"
cp -f "$HERE/desktop/nocturne.svg" \
  "$HOME/.local/share/icons/hicolor/scalable/apps/nocturne.svg"
# PNG-иконки Hollow Smile (док Wayland/меню приложений берут hicolor-размеры)
if [ -f "$HERE/assets/icon.png" ]; then
  cp -f "$HERE/assets/icon.png" \
    "$HOME/.local/share/icons/hicolor/512x512/apps/nocturne.png"
fi
if [ -f "$HERE/assets/icon_256.png" ]; then
  cp -f "$HERE/assets/icon_256.png" \
    "$HOME/.local/share/icons/hicolor/256x256/apps/nocturne.png"
fi
gtk-update-icon-cache -f "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

# Перенос старых данных, если они ещё не импортированы
PYTHONPATH="$HERE" "$VENV/bin/python" -m core.cli migrate \
  "$HOME/.local/share/omusic" "/root/.local/share/omusic" >/dev/null 2>&1 || true

echo "-> Готово. Запуск: nocturne  (или выбери Nocturne в меню приложений)"
