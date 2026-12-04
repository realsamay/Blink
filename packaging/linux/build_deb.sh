#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BUILD_DIR="${PROJECT_ROOT}/build/deb"
CACHE_DIR="${PROJECT_ROOT}/build/cache"
DIST_DIR="${PROJECT_ROOT}/dist"
VERSION="2.2.13"
PKG_NAME="blink_${VERSION}_amd64"
STAGE_DIR="${BUILD_DIR}/${PKG_NAME}"

PYTHON_STANDALONE_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.11.18%2B20261201-x86_64-unknown-linux-gnu-install_only.tar.gz"
PYTHON_TARBALL="${CACHE_DIR}/cpython-3.11.18-x86_64-install_only.tar.gz"

echo "=== Building Self-Contained Blink ${VERSION} Debian/Ubuntu (.deb) Package ==="

for tool in curl tar dpkg-deb pkg-config gcc; do
    if ! command -v "${tool}" >/dev/null 2>&1; then
        echo "[!] Missing required build tool: ${tool}" >&2
        exit 1
    fi
done

if ! pkg-config --exists gobject-introspection-1.0 cairo; then
    echo "[!] Missing system development headers for PyGObject/pycairo." >&2
    echo "    Install them with: sudo apt-get install -y libgirepository1.0-dev libcairo2-dev pkg-config gcc" >&2
    exit 1
fi

rm -rf "${STAGE_DIR}"
mkdir -p "${CACHE_DIR}" "${DIST_DIR}"
mkdir -p "${STAGE_DIR}/DEBIAN"
mkdir -p "${STAGE_DIR}/usr/bin"
mkdir -p "${STAGE_DIR}/usr/lib/blink"
mkdir -p "${STAGE_DIR}/usr/share/applications"
mkdir -p "${STAGE_DIR}/usr/lib/systemd/user"

# 1. Embed standalone relocatable Python 3.11 runtime + all Blink dependencies
echo "[*] Preparing relocatable Python 3.11 runtime..."
if [ ! -s "${PYTHON_TARBALL}" ] || ! gzip -t "${PYTHON_TARBALL}" 2>/dev/null; then
    echo "[*] Downloading python-build-standalone (3.11.18)..."
    curl -fsSL --retry 3 "${PYTHON_STANDALONE_URL}" -o "${PYTHON_TARBALL}.tmp"
    mv "${PYTHON_TARBALL}.tmp" "${PYTHON_TARBALL}"
fi

tar -xzf "${PYTHON_TARBALL}" -C "${STAGE_DIR}/usr/lib/blink"
BUNDLED_PY_DIR="${STAGE_DIR}/usr/lib/blink/python"
BUNDLED_PY="${BUNDLED_PY_DIR}/bin/python3"

echo "[*] Installing bundled runtime packages (OpenCV, ONNX Runtime, Cryptography, D-Bus, Evdev, GTK bindings)..."
mkdir -p "${CACHE_DIR}/pip"
CC="${CC:-gcc}" CXX="${CXX:-g++}" PIP_CACHE_DIR="${CACHE_DIR}/pip" "${BUNDLED_PY}" -m pip install --disable-pip-version-check \
    "opencv-python-headless>=4.8.0" \
    "onnxruntime>=1.16.0" \
    "numpy>=1.24.0" \
    "cryptography>=41.0.0" \
    "pydbus>=0.6.0" \
    "evdev>=1.6.0" \
    "python-pam>=2.0.2" \
    "Pillow>=10.0.0" \
    "pycairo>=1.20.0" \
    "PyGObject>=3.42.0,<3.51.0"

echo "[*] Verifying bundled Python imports..."
GI_TYPELIB_PATH="/usr/lib/x86_64-linux-gnu/girepository-1.0:/usr/lib/girepository-1.0:/usr/lib64/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}" \
    "${BUNDLED_PY}" -c "
import cv2, onnxruntime, numpy, cryptography, pydbus, evdev, pam, PIL, cairo, gi
assert hasattr(cv2, 'FaceDetectorYN'), 'cv2.FaceDetectorYN missing!'
from pathlib import Path
if any(Path(d, 'Gtk-3.0.typelib').exists() for d in ['/usr/lib/x86_64-linux-gnu/girepository-1.0', '/usr/lib/girepository-1.0']):
    gi.require_version('Gtk', '3.0')
    gi.require_version('Gdk', '3.0')
    gi.require_version('GdkPixbuf', '2.0')
    from gi.repository import Gtk, Gdk, GLib, GdkPixbuf, Gio
    print('Bundled runtime + GTK verified:', cv2.__version__, onnxruntime.__version__)
else:
    print('Bundled runtime verified (GTK typelibs checked on target install):', cv2.__version__, onnxruntime.__version__)
"

echo "[*] Trimming build-only headers, test suites, and packaging caches..."
rm -rf \
    "${BUNDLED_PY_DIR}/include" \
    "${BUNDLED_PY_DIR}/share" \
    "${BUNDLED_PY_DIR}/lib/python3.11/test" \
    "${BUNDLED_PY_DIR}/lib/python3.11/idlelib" \
    "${BUNDLED_PY_DIR}/lib/python3.11/tkinter" \
    "${BUNDLED_PY_DIR}/lib/python3.11/turtledemo" \
    "${BUNDLED_PY_DIR}/lib/python3.11/ensurepip" \
    "${BUNDLED_PY_DIR}/lib/python3.11/site-packages/"{pip,pip-*,setuptools,setuptools-*,wheel,wheel-*,_distutils_hack,distutils-precedence.pth} \
    "${BUNDLED_PY_DIR}/lib/pkgconfig"
find "${BUNDLED_PY_DIR}" -name "*.a" -delete 2>/dev/null || true

# 2. Copy Blink core application code
echo "[*] Copying core application code..."
cp -r "${PROJECT_ROOT}/blink" "${STAGE_DIR}/usr/lib/blink/"
find "${STAGE_DIR}/usr/lib/blink/blink" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
"${BUNDLED_PY}" -m compileall -q "${STAGE_DIR}/usr/lib/blink/blink"

# 3. Copy production neural models
echo "[*] Copying neural models (YuNet + ArcFace + 106-point landmarks)..."
mkdir -p "${STAGE_DIR}/usr/lib/blink/models"
cp "${PROJECT_ROOT}/models/face_detection_yunet.onnx" "${STAGE_DIR}/usr/lib/blink/models/"
cp "${PROJECT_ROOT}/models/w600k_mbf.onnx" "${STAGE_DIR}/usr/lib/blink/models/"
if [ -f "${PROJECT_ROOT}/models/2d106det.onnx" ]; then
    cp "${PROJECT_ROOT}/models/2d106det.onnx" "${STAGE_DIR}/usr/lib/blink/models/"
fi

# 4. Create /usr/bin/blink executable wrapper
echo "[*] Creating /usr/bin/blink executable wrapper..."
cat << 'EOF' > "${STAGE_DIR}/usr/bin/blink"
#!/usr/bin/env bash
export PYTHONUNBUFFERED=1
export PYTHONPATH="/usr/lib/blink${PYTHONPATH:+:$PYTHONPATH}"
export GI_TYPELIB_PATH="/usr/lib/x86_64-linux-gnu/girepository-1.0:/usr/lib/girepository-1.0:/usr/lib64/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"

if [ -x "/usr/lib/blink/python/bin/python3" ]; then
    PY_BIN="/usr/lib/blink/python/bin/python3"
elif [ -f "/usr/lib/blink/.venv/bin/python" ]; then
    PY_BIN="/usr/lib/blink/.venv/bin/python"
elif /usr/bin/python3 -c "import cv2, gi, onnxruntime, pydbus" 2>/dev/null; then
    PY_BIN="/usr/bin/python3"
elif [ -f "$HOME/.local/share/blink/venv/bin/python" ]; then
    PY_BIN="$HOME/.local/share/blink/venv/bin/python"
elif [ -f "$HOME/blink/.venv/bin/python" ]; then
    PY_BIN="$HOME/blink/.venv/bin/python"
else
    PY_BIN="python3"
fi

exec "${PY_BIN}" -u /usr/lib/blink/blink/main.py "$@"
EOF
chmod 0755 "${STAGE_DIR}/usr/bin/blink"

# 5. Create desktop application launcher
echo "[*] Creating desktop application menu entry..."
cat << 'EOF' > "${STAGE_DIR}/usr/share/applications/blink.desktop"
[Desktop Entry]
Version=1.0
Type=Application
Name=Blink
GenericName=Face ID
Comment=Native Face ID Biometric Authentication for Linux
Exec=/usr/bin/blink settings
Icon=blink
Terminal=false
StartupNotify=true
StartupWMClass=blink
Categories=Utility;Security;Settings;System;GTK;
Keywords=face;id;unlock;biometric;security;blink;camera;
Actions=DaemonRestart;LockscreenTest;

[Desktop Action DaemonRestart]
Name=Restart Face ID Daemon
Exec=systemctl --user restart blink.service

[Desktop Action LockscreenTest]
Name=Test Dynamic Island
Exec=/usr/bin/blink test-scan
EOF
chmod 0644 "${STAGE_DIR}/usr/share/applications/blink.desktop"

# 6. Create systemd user service
echo "[*] Creating systemd user service..."
cat << 'EOF' > "${STAGE_DIR}/usr/lib/systemd/user/blink.service"
[Unit]
Description=Blink Face Unlock Daemon
After=graphical-session.target
StartLimitIntervalSec=0

[Service]
Type=simple
PassEnvironment=DISPLAY WAYLAND_DISPLAY XDG_SESSION_TYPE XDG_CURRENT_DESKTOP XAUTHORITY XDG_SESSION_ID
ExecStart=/usr/bin/blink daemon
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
EOF
chmod 0644 "${STAGE_DIR}/usr/lib/systemd/user/blink.service"

# 6b. Install Nemo Actions & MIME Associations for Blink Lock
echo "[*] Installing file manager context actions and MIME types..."
mkdir -p "${STAGE_DIR}/usr/share/nemo/actions"
cat << 'EOF' > "${STAGE_DIR}/usr/share/nemo/actions/blink_lock.nemo_action"
[Nemo Action]
Active=true
Name=Lock with Blink
Comment=Protect and encrypt this file or folder with Blink Face ID
Exec=/usr/bin/blink lock %F
Icon-Name=blink
Selection=notnone
Extensions=any;
Quote=double
EOF

cat << 'EOF' > "${STAGE_DIR}/usr/share/nemo/actions/blink_unlock.nemo_action"
[Nemo Action]
Active=true
Name=Unlock with Blink
Comment=Authenticate with Face ID to decrypt this item
Exec=/usr/bin/blink shield --path %F
Icon-Name=blink
Selection=notnone
Extensions=any;
Quote=double
EOF

cat << 'EOF' > "${STAGE_DIR}/usr/share/nemo/actions/blink_lock_app.nemo_action"
[Nemo Action]
Active=true
Name=Lock App with Blink
Comment=Require Face ID every time this application is opened
Exec=/usr/bin/blink lock-desktop-app %F
Icon-Name=blink
Selection=notnone
Extensions=desktop;
Quote=double
EOF

mkdir -p "${STAGE_DIR}/usr/share/mime/packages"
cat << 'EOF' > "${STAGE_DIR}/usr/share/mime/packages/blink-lock.xml"
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
    <mime-type type="application/x-blink-lock">
        <comment>Blink Protected Container</comment>
        <magic priority="100">
            <match type="string" offset="0" value="BLINKLOCK"/>
        </magic>
        <glob pattern="*.blinklock"/>
        <icon name="blink"/>
    </mime-type>
</mime-info>
EOF

cat << 'EOF' > "${STAGE_DIR}/usr/share/applications/blink-unlock.desktop"
[Desktop Entry]
Version=1.0
Type=Application
Name=Blink Unlock
GenericName=Face ID Unlocker
Comment=Unlock encrypted files and folders with Face ID
Exec=/usr/bin/blink shield --path %f
Icon=blink
Terminal=false
MimeType=application/x-blink-lock;
Categories=Utility;Security;
NoDisplay=true
EOF
chmod 0644 "${STAGE_DIR}/usr/share/applications/blink-unlock.desktop"

# 7. Install scalable and multi-res icons (using bundled cv2)
echo "[*] Installing icons..."
ICON_SRC="${PROJECT_ROOT}/blink/resources/final.png"
if [ -f "${ICON_SRC}" ]; then
    "${BUNDLED_PY}" -c "
import cv2, os
src = '${ICON_SRC}'
img = cv2.imread(src, cv2.IMREAD_UNCHANGED)
for sz in [16, 24, 32, 48, 64, 128, 256, 512]:
    d = '${STAGE_DIR}/usr/share/icons/hicolor/' + f'{sz}x{sz}/apps'
    os.makedirs(d, exist_ok=True)
    res = cv2.resize(img, (sz, sz), interpolation=cv2.INTER_AREA)
    cv2.imwrite(f'{d}/blink.png', res)
"
fi

SVG_SRC="${PROJECT_ROOT}/blink/resources/blink-logo.svg"
if [ -f "${SVG_SRC}" ]; then
    mkdir -p "${STAGE_DIR}/usr/share/icons/hicolor/scalable/apps"
    cp "${SVG_SRC}" "${STAGE_DIR}/usr/share/icons/hicolor/scalable/apps/blink.svg"
fi

# 8. Create DEBIAN/control file (zero host python3-* dependency requirements)
echo "[*] Writing DEBIAN/control..."
INSTALLED_SIZE=$(du -sk "${STAGE_DIR}" | cut -f1)

cat << EOF > "${STAGE_DIR}/DEBIAN/control"
Package: blink
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: amd64
Installed-Size: ${INSTALLED_SIZE}
Maintainer: Samay <realsamay@users.noreply.github.com>
Depends: libc6 (>= 2.31), gir1.2-gtk-3.0, gir1.2-gdkpixbuf-2.0, libcairo2, libcairo-gobject2, libgirepository-1.0-1, librsvg2-common, libxss1, libx11-6, x11-utils, libevdev2, libpam0g
Recommends: wmctrl
Homepage: https://github.com/realsamay/Blink
Description: Native Face ID & Biometric Screen Unlock for Linux
 Blink brings Apple-style biometric Face ID to Linux desktops with a
 self-contained Python 3.11 + OpenCV + ONNX Runtime environment bundled inside.
 Completely on-device, hands-free, and private with zero cloud telemetry.
EOF

# 9. Create DEBIAN/postinst script
echo "[*] Writing DEBIAN/postinst..."
cat << 'EOF' > "${STAGE_DIR}/DEBIAN/postinst"
#!/bin/sh
set -e

# Setup persistent uinput kernel module + udev rule so desktop users can inject keystrokes
RULE_FILE="/etc/udev/rules.d/99-blink-uinput.rules"
MOD_FILE="/etc/modules-load.d/blink-uinput.conf"
mkdir -p /etc/udev/rules.d /etc/modules-load.d
echo 'KERNEL=="uinput", GROUP="input", MODE="0660", TAG+="uaccess", OPTIONS+="static_node=uinput"' > "$RULE_FILE"
echo 'uinput' > "$MOD_FILE"
modprobe uinput 2>/dev/null || true
udevadm control --reload-rules 2>/dev/null || true
udevadm trigger --sysname-match=uinput 2>/dev/null || true

# Ensure input & video groups exist and include desktop user(s)
getent group input >/dev/null 2>&1 || groupadd -r input 2>/dev/null || true
getent group video >/dev/null 2>&1 || groupadd -r video 2>/dev/null || true
TARGET_USERS=""
if [ -n "${SUDO_USER:-}" ] && [ "${SUDO_USER}" != "root" ]; then
    TARGET_USERS="${SUDO_USER}"
elif [ -n "${PKEXEC_UID:-}" ] && [ "${PKEXEC_UID}" != "0" ]; then
    PK_USER="$(getent passwd "${PKEXEC_UID}" 2>/dev/null | cut -d: -f1 || true)"
    [ -n "${PK_USER}" ] && TARGET_USERS="${PK_USER}"
fi
if [ -z "${TARGET_USERS}" ]; then
    TARGET_USERS="$(awk -F: '$3 >= 1000 && $3 < 60000 && $7 !~ /(nologin|false)/ {print $1}' /etc/passwd 2>/dev/null || true)"
fi
for u in $TARGET_USERS; do
    usermod -aG input,video "$u" 2>/dev/null || true
done

# Globally enable user service preset and refresh active caller session if running
systemctl --global enable blink.service 2>/dev/null || true
for u in $TARGET_USERS; do
    UID_NUM="$(id -u "$u" 2>/dev/null || true)"
    if [ -n "${UID_NUM}" ] && [ -d "/run/user/${UID_NUM}" ] && command -v runuser >/dev/null 2>&1; then
        runuser -u "$u" -- env XDG_RUNTIME_DIR="/run/user/${UID_NUM}" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${UID_NUM}/bus" \
            systemctl --user daemon-reload 2>/dev/null || true
        runuser -u "$u" -- env XDG_RUNTIME_DIR="/run/user/${UID_NUM}" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${UID_NUM}/bus" \
            systemctl --user enable blink.service 2>/dev/null || true
    fi
done

# Update desktop, icon, and MIME databases
if which update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
if which update-mime-database >/dev/null 2>&1; then
    update-mime-database /usr/share/mime || true
fi
if which gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor || true
fi
EOF
cat << EOF >> "${STAGE_DIR}/DEBIAN/postinst"
echo "=========================================================="
echo " Blink Face ID v${VERSION} installed successfully!"
echo " 1. Open 'Blink' from your app menu or run 'blink settings'."
echo " 2. Run 'systemctl --user enable --now blink.service'"
echo "=========================================================="
exit 0
EOF
chmod 0755 "${STAGE_DIR}/DEBIAN/postinst"

# 10. Package final .deb
echo "[*] Packaging self-contained .deb archive..."
dpkg-deb --build --root-owner-group "${STAGE_DIR}" "${DIST_DIR}/${PKG_NAME}.deb"

echo "[✓] Successfully built: ${DIST_DIR}/${PKG_NAME}.deb"
ls -lh "${DIST_DIR}/${PKG_NAME}.deb"
