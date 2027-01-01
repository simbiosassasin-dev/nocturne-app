#!/usr/bin/env bash
# Сборка nocturne_amd64.deb из PyInstaller onedir-выдачи dist/Nocturne.
#
# Использование (из корня репозитория):
#   pyinstaller packaging/nocturne.spec --noconfirm
#   bash packaging/linux/build_deb.sh [VERSION] [ARCH]
#
# Результат: packaging/linux/nocturne_<ARCH>.deb (или nocturne_amd64.deb).
# Пакет ставит приложение в /opt/nocturne, добавляет симлинк /usr/bin/nocturne,
# .desktop-файл и иконку hicolor. Пользовательские данные живут в
# ~/.local/share/nocturne и обновление пакета их не трогает.
set -euo pipefail

VERSION="${1:-2.15.0}"
ARCH="${2:-amd64}"
PKG_NAME="nocturne_${VERSION}_${ARCH}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DIST_APP="${ROOT}/dist/Nocturne"
STAGE="${SCRIPT_DIR}/pkg/${PKG_NAME}"
OUT_DEB="${SCRIPT_DIR}/nocturne_${ARCH}.deb"

if [[ ! -d "${DIST_APP}" ]]; then
  echo "dist/Nocturne не найден — запускаю PyInstaller..." >&2
  (cd "${ROOT}" && pyinstaller packaging/nocturne.spec --noconfirm)
fi
if [[ ! -f "${DIST_APP}/Nocturne" ]]; then
  echo "Ошибка: ${DIST_APP}/Nocturne отсутствует после сборки." >&2
  exit 1
fi

rm -rf "${STAGE}"
mkdir -p \
  "${STAGE}/opt/nocturne" \
  "${STAGE}/usr/bin" \
  "${STAGE}/usr/share/applications" \
  "${STAGE}/usr/share/icons/hicolor/256x256/apps" \
  "${STAGE}/DEBIAN"

# 1) Файлы приложения в /opt/nocturne
cp -a "${DIST_APP}/." "${STAGE}/opt/nocturne/"
chmod 0755 "${STAGE}/opt/nocturne/Nocturne"
find "${STAGE}/opt/nocturne" -type d -exec chmod 0755 {} +

# 2) Симлинк в PATH
ln -s /opt/nocturne/Nocturne "${STAGE}/usr/bin/nocturne"

# 3) .desktop и иконка
install -m 0644 "${SCRIPT_DIR}/nocturne.desktop" \
  "${STAGE}/usr/share/applications/nocturne.desktop"
install -m 0644 "${ROOT}/assets/icon_256.png" \
  "${STAGE}/usr/share/icons/hicolor/256x256/apps/nocturne.png"

# 4) control
INSTALLED_KB="$(du -sk "${STAGE}/opt/nocturne" | cut -f1)"
cat > "${STAGE}/DEBIAN/control" <<EOF
Package: nocturne
Version: ${VERSION}
Architecture: ${ARCH}
Maintainer: Nocturne <nocturne@local>
Installed-Size: ${INSTALLED_KB}
Section: sound
Priority: optional
Depends: libgl1, libegl1, libxkbcommon0, libdbus-1-3, libfontconfig1,
 libxcb-cursor0, libxcb-xinerama0, libxcb-icccm4, libxcb-image0,
 libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0,
 libxcb-xkb1, libxcb1, libx11-6, libglib2.0-0, libasound2t64 | libasound2
Recommends: mpv, ffmpeg
Description: Nocturne — готический музыкальный плеер
 Поиск музыки, плейлисты, история, стикеры, друзья и P2P-лента.
 Десктопный клиент PySide6; воспроизведение через системный mpv.
EOF
chmod 0755 "${STAGE}/DEBIAN"
chmod 0644 "${STAGE}/DEBIAN/control"

# 5) Сборка deb (root-владелец внутри архива)
rm -f "${OUT_DEB}"
dpkg-deb --build --root-owner-group "${STAGE}" "${OUT_DEB}"
chmod 0755 "${OUT_DEB}"
echo "Готово: ${OUT_DEB}"
dpkg-deb --info "${OUT_DEB}" | sed -n '1,16p'
dpkg-deb --contents "${OUT_DEB}" | grep -E "usr/bin/nocturne|applications/nocturne.desktop|hicolor/256|opt/nocturne/Nocturne$" | head
