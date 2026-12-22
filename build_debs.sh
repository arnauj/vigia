#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="$(python3 "$SCRIPT_DIR/vigia_version.py")"
DIST_DIR="$SCRIPT_DIR/dist"
mkdir -p "$DIST_DIR"

# Check for dpkg-deb
if ! command -v dpkg-deb >/dev/null 2>&1; then
  echo "[!] dpkg-deb not found."
  exit 1
fi

# ─────────────────────────────────────────────────────────────────────────────
# NOTA DE COMPATIBILIDAD (Kubuntu 26.04 / Wayland / Python moderno):
#  - Las dependencias Python con extensiones nativas (Pillow, numpy, pynput,
#    aiortc) se resuelven SIEMPRE vía apt (Depends), nunca via wheels pip:
#    un wheel binario construido para cp312 no instala en el Python de
#    Kubuntu 26 y rompía el postinst ("problema con Pillow").
#  - Los wheels empaquetados son solo paquetes Python PUROS (py3-none-any),
#    válidos para cualquier versión de Python y utilizables sin red.
#  - eventlet se eliminó (depende de greenlet, extensión C frágil);
#    el servidor usa threading + simple-websocket.
# ─────────────────────────────────────────────────────────────────────────────

# --- BUILD SERVER PACKAGE ---
echo "Building vigia-server..."
SERVER_PKG_NAME="vigia-server"
SERVER_BUILD_DIR="$DIST_DIR/build/${SERVER_PKG_NAME}_${VERSION}_amd64"
rm -rf "$SERVER_BUILD_DIR"
mkdir -p "$SERVER_BUILD_DIR/DEBIAN"
mkdir -p "$SERVER_BUILD_DIR/opt/vigia-server/templates"
mkdir -p "$SERVER_BUILD_DIR/opt/vigia-server/img"
mkdir -p "$SERVER_BUILD_DIR/usr/share/pixmaps"
mkdir -p "$SERVER_BUILD_DIR/usr/bin"

cp "$SCRIPT_DIR/server.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/vigia-launcher.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/platform_utils.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/screen_capture.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/kwin_info.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/desktop_session.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/desktop_setup.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/server_runtime.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/vigia_version.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/streaming.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/movil.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/tunel.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/vigia_firma.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp -r "$SCRIPT_DIR/static" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/pipewire_capture.py" "$SERVER_BUILD_DIR/opt/vigia-server/"
cp "$SCRIPT_DIR/templates/"* "$SERVER_BUILD_DIR/opt/vigia-server/templates/"
cp "$SCRIPT_DIR/img/logo2.png" "$SERVER_BUILD_DIR/opt/vigia-server/img/"
cp "$SCRIPT_DIR/img/logo2_mini.png" "$SERVER_BUILD_DIR/opt/vigia-server/img/"
cp "$SCRIPT_DIR/img/logo2_mini.png" "$SERVER_BUILD_DIR/usr/share/pixmaps/vigia-server.png"
# En hicolor manda sobre pixmaps, y Plasma renueva así el icono que tenía guardado.
install -D -m 644 "$SCRIPT_DIR/img/logo.svg" "$SERVER_BUILD_DIR/usr/share/icons/hicolor/scalable/apps/vigia-server.svg"
# Alias ocultos para fijar VIGIA en el gestor de tareas de KDE: en Wayland la
# ventana de Chrome --app se llama chrome-localhost__-Default, no «vigia».
mkdir -p "$SERVER_BUILD_DIR/usr/share/applications"
(cd "$SCRIPT_DIR" && python3 - "$SERVER_BUILD_DIR/usr/share/applications" <<'PYEOF'
import sys
from pathlib import Path
import desktop_setup
for app_id in desktop_setup.chrome_app_ids('http://localhost:5000/'):
    entry = desktop_setup.chrome_alias_entry(
        app_id, '/opt/vigia-server/venv/bin/python3 /opt/vigia-server/vigia-launcher.py',
        'vigia-server')
    Path(sys.argv[1], f'{app_id}.desktop').write_text(entry, encoding='utf-8')
PYEOF
)
[ -f "$SCRIPT_DIR/img/icon-192.png" ] && cp "$SCRIPT_DIR/img/icon-192.png" "$SERVER_BUILD_DIR/opt/vigia-server/img/"
[ -f "$SCRIPT_DIR/img/icon-512.png" ] && cp "$SCRIPT_DIR/img/icon-512.png" "$SERVER_BUILD_DIR/opt/vigia-server/img/"

# Wheels Python PUROS para instalación offline (válidos en cualquier Python 3)
echo "Construyendo wheels Python puros para servidor (instalación offline)..."
mkdir -p "$SERVER_BUILD_DIR/opt/vigia-server/wheels"
pip3 wheel --wheel-dir "$SERVER_BUILD_DIR/opt/vigia-server/wheels/" \
    mss simple-websocket flask-socketio python-socketio python-engineio bidict \
    2>/dev/null || echo "[!] Aviso: no se pudieron pre-construir wheels; los paquetes apt cubrirán las dependencias."
# Eliminar cualquier wheel binario (cpXXX) que se haya colado: solo py puros
find "$SERVER_BUILD_DIR/opt/vigia-server/wheels/" -name '*.whl' \
    ! -name '*-py2.py3-none-any.whl' ! -name '*-py3-none-any.whl' -delete 2>/dev/null || true
# mss no existe como paquete apt en todas las versiones soportadas. No generar
# un .deb incompleto si falta su wheel portable para captura X11.
compgen -G "$SERVER_BUILD_DIR/opt/vigia-server/wheels/mss-*-py3-none-any.whl" >/dev/null || {
    echo '[!] Falta el wheel de mss. Instala pip y vuelve a ejecutar make build.'
    exit 1
}

cat > "$SERVER_BUILD_DIR/DEBIAN/control" <<EOF
Package: $SERVER_PKG_NAME
Version: $VERSION
Architecture: amd64
Maintainer: VIGIA
Section: education
Priority: optional
Depends: python3, python3-venv, python3-flask, python3-flask-socketio, python3-socketio, python3-engineio, python3-pil, python3-cryptography, kde-spectacle, qt6-wayland, libkf6config-bin | libkf5config-bin, xdg-desktop-portal, xdg-desktop-portal-kde
Recommends: python3-simple-websocket, python3-gi, python3-dbus, python3-gst-1.0, gstreamer1.0-pipewire, gstreamer1.0-plugins-base, gir1.2-gstreamer-1.0, gir1.2-gtk-3.0, gir1.2-webkit2-4.1, libwebkit2gtk-4.1-0, libgtk-3-0, chromium-browser | chromium | google-chrome-stable
Description: VIGIA Server - Classroom Monitoring System (Teacher)
 VIGIA allows teachers to monitor student screens in real-time.
 This package installs the teacher's dashboard and relay server.
EOF

cat > "$SERVER_BUILD_DIR/DEBIAN/postinst" <<'EOF'
#!/bin/bash
set -e
VIGIA_DIR=/opt/vigia-server

REAL_USER="$(python3 "$VIGIA_DIR/desktop_setup.py" --installation-user || true)"
REAL_HOME="$(getent passwd "$REAL_USER" | cut -d: -f6)"
PYTHON3="/opt/vigia-server/venv/bin/python3"

chmod +x "$VIGIA_DIR"/*.py 2>/dev/null || true

if [ -n "$REAL_USER" ] && [ "$REAL_USER" != "root" ]; then
  REAL_UID="$(id -u "$REAL_USER")"
  _user_systemctl() {
    runuser -u "$REAL_USER" -- env \
      "XDG_RUNTIME_DIR=/run/user/$REAL_UID" \
      "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$REAL_UID/bus" \
      systemctl --user "$@"
  }
  _user_systemctl stop vigia-servidor 2>/dev/null || true
fi
# Un servidor lanzado desde Chrome/VIGIA no pertenece a la unidad systemd.
# Retirar también esos procesos exactos ANTES de reemplazar su venv, y el
# antiguo arranque automático de CUALQUIER usuario: se instalaba en quien
# ejecutaba la instalación, que no siempre es el profesor, y ese servidor de
# otro usuario ocupaba el puerto sin poder capturar la sesión del profesor.
python3 "$VIGIA_DIR/server_runtime.py" --retire-all "$VIGIA_DIR"

# ── Entorno Python ────────────────────────────────────────────
# Se recrea SIEMPRE el venv: un venv heredado de otra versión de Python
# (p.ej. tras actualizar a Kubuntu 26) queda roto. --system-site-packages
# permite usar los paquetes apt (python3-flask, python3-pil, …).
echo "Configurando entorno Python del servidor..."
rm -rf "$VIGIA_DIR/venv"
python3 -m venv --system-site-packages "$VIGIA_DIR/venv"
VPY="$VIGIA_DIR/venv/bin/python3"
VPIP="$VIGIA_DIR/venv/bin/pip"

# Instalar SOLO lo que falte; nunca abortar la instalación del paquete.
# pip escribe sus "ERROR:" por stdout: silenciar AMBOS flujos para que los
# intentos fallidos (p.ej. --no-index sin wheel) no asusten durante apt install.
_pip_install() {
    "$VPIP" install -q --no-warn-script-location --no-index \
        --find-links "$VIGIA_DIR/wheels/" "$1" >/dev/null 2>&1 \
    || "$VPIP" install -q --no-warn-script-location "$1" >/dev/null 2>&1 \
    || echo "[!] Aviso: no se pudo instalar $1 (se usará el paquete del sistema si existe)."
}
# Solo paquetes Python PUROS. Pillow es NATIVA y va por apt (Depends:
# python3-pil); intentar instalarla con pip aquí producía
# "No matching distribution found for Pillow" en Kubuntu 26.
for spec in "flask:flask" "flask_socketio:flask-socketio" \
            "socketio:python-socketio" "engineio:python-engineio" \
            "simple_websocket:simple-websocket" "mss:mss"; do
    mod="${spec%%:*}"; pkg="${spec#*:}"
    "$VPY" -c "import $mod" 2>/dev/null || _pip_install "$pkg"
done
# La captura X11 es obligatoria y su wheel viene dentro del paquete.
"$VPY" -c 'import mss' 2>/dev/null || {
    echo '[!] No se pudo instalar mss desde el wheel incluido en vigia-server.'
    exit 1
}
if "$VPY" -c "import flask, flask_socketio, PIL" 2>/dev/null; then
    echo "[OK] Dependencias Python del servidor verificadas."
else
    echo "[!] AVISO: faltan dependencias Python del servidor."
    echo "    Instala manualmente: sudo apt install python3-flask python3-flask-socketio python3-pil"
fi

# ── Clave con la que se firman las órdenes a los alumnos ─────
# Una para todo el equipo: la usa cualquier profesor que abra VIGIA aquí. Los
# alumnos solo obedecen a esta, así que se conserva al actualizar y desinstalar.
mkdir -p /etc/vigia
[ -s /etc/vigia/servidor.key ] || python3 -c 'import os; print(os.urandom(32).hex())' > /etc/vigia/servidor.key
chmod 644 /etc/vigia/servidor.key

# ── Acceso directo en el menú inicio ─────────────────────────
APPS_DIR=/usr/share/applications
cat > "$APPS_DIR/vigia-server.desktop" <<EOD
[Desktop Entry]
Type=Application
Name=VIGIA Servidor
Comment=Panel del profesor — supervisión de aula
Exec=$PYTHON3 /opt/vigia-server/vigia-launcher.py
Icon=vigia-server
Terminal=false
Categories=Education;
StartupWMClass=vigia
StartupNotify=true
EOD
chmod 644 "$APPS_DIR/vigia-server.desktop"

# ── Sin arranque automático ──────────────────────────────────
# El servidor NO arranca con el equipo: lo abre el profesor desde el menú
# (VIGIA Servidor) y vigia-launcher.py lo arranca y lo para con la ventana.
# Retirar el servicio systemd de versiones anteriores, que sí arrancaba solo.
if [ -n "$REAL_USER" ] && [ "$REAL_USER" != "root" ]; then
  _user_systemctl disable vigia-servidor 2>/dev/null || true
  rm -f "$REAL_HOME/.config/systemd/user/vigia-servidor.service" 2>/dev/null || true
  _user_systemctl daemon-reload 2>/dev/null || true
  # No reiniciar el compositor: cerraría las aplicaciones de la sesión.
  runuser -u "$REAL_USER" -- env \
    "XDG_RUNTIME_DIR=/run/user/$REAL_UID" \
    "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$REAL_UID/bus" \
    "$PYTHON3" "$VIGIA_DIR/desktop_setup.py" || \
    echo '[!] La configuración de KDE se volverá a comprobar al abrir VIGIA.'
  echo "VIGIA Servidor no arranca automáticamente: ábrelo desde el menú de inicio."
fi

# ── Sudo sin contraseña (necesario para exec_command remoto) ──
# Crea /etc/sudoers.d/vigia-<usuario> con NOPASSWD:ALL para el usuario real.
if [ -n "$REAL_USER" ] && [ "$REAL_USER" != "root" ]; then
  SUDOERS_FILE="/etc/sudoers.d/vigia-${REAL_USER}"
  echo "${REAL_USER} ALL=(ALL) NOPASSWD: ALL" > "$SUDOERS_FILE"
  chmod 0440 "$SUDOERS_FILE"
  if visudo -c -f "$SUDOERS_FILE" 2>/dev/null; then
    echo "Sudo sin contraseña configurado para $REAL_USER."
  else
    rm -f "$SUDOERS_FILE"
    echo "Advertencia: no se pudo validar el fichero sudoers; skipping."
  fi
fi

echo "VIGIA Server installed successfully."
EOF
chmod 755 "$SERVER_BUILD_DIR/DEBIAN/postinst"

cat > "$SERVER_BUILD_DIR/DEBIAN/prerm" <<'EOF'
#!/bin/bash
REAL_USER="${SUDO_USER:-$(logname 2>/dev/null || echo "$USER")}"
REAL_HOME="$(getent passwd "$REAL_USER" | cut -d: -f6)"
# Detener y deshabilitar el servicio
su - "$REAL_USER" -c \
  "systemctl --user stop vigia-servidor 2>/dev/null; systemctl --user disable vigia-servidor 2>/dev/null" \
  2>/dev/null || true
rm -f "$REAL_HOME/.config/systemd/user/vigia-servidor.service" 2>/dev/null || true
python3 /opt/vigia-server/server_runtime.py --retire-all /opt/vigia-server 2>/dev/null || true
rm -f /usr/share/applications/vigia-server.desktop 2>/dev/null || true
# Eliminar regla sudoers de vigia
rm -f "/etc/sudoers.d/vigia-${REAL_USER}" 2>/dev/null || true
EOF
chmod 755 "$SERVER_BUILD_DIR/DEBIAN/prerm"

cat > "$SERVER_BUILD_DIR/DEBIAN/postrm" <<'EOF'
#!/bin/bash
case "$1" in
    remove|purge)
        rm -rf /opt/vigia-server 2>/dev/null || true
        # Con «if»: un «[ … ] &&» falso como última orden hace fallar la desinstalación.
        if [ "$1" = purge ]; then rm -f /etc/vigia/servidor.key; fi
        ;;
esac
EOF
chmod 755 "$SERVER_BUILD_DIR/DEBIAN/postrm"

dpkg-deb --root-owner-group --build "$SERVER_BUILD_DIR" "$DIST_DIR/${SERVER_PKG_NAME}_${VERSION}_amd64.deb"


# --- BUILD CLIENT PACKAGE ---
echo "Building vigia-client..."
CLIENT_PKG_NAME="vigia-client"
CLIENT_BUILD_DIR="$DIST_DIR/build/${CLIENT_PKG_NAME}_${VERSION}_all"
rm -rf "$CLIENT_BUILD_DIR"
mkdir -p "$CLIENT_BUILD_DIR/DEBIAN"
mkdir -p "$CLIENT_BUILD_DIR/opt/vigia-client/img"
mkdir -p "$CLIENT_BUILD_DIR/opt/vigia-client/ui"
mkdir -p "$CLIENT_BUILD_DIR/usr/share/pixmaps"

cp "$SCRIPT_DIR/client.py"          "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/vigia_overlay.py"   "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/platform_utils.py"  "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/screen_capture.py"  "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/kwin_info.py"       "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/desktop_session.py" "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/streaming.py"       "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/pipewire_capture.py" "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/vigia_input.py"     "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR"/vigia_{agente,firma,terminal}.py "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR/vigia_ui.py"        "$CLIENT_BUILD_DIR/opt/vigia-client/"
cp "$SCRIPT_DIR"/ui/*.html "$SCRIPT_DIR"/ui/*.css "$SCRIPT_DIR"/ui/*.js "$CLIENT_BUILD_DIR/opt/vigia-client/ui/"
cp "$SCRIPT_DIR/img/logo2_mini.png" "$CLIENT_BUILD_DIR/opt/vigia-client/img/"
cp "$SCRIPT_DIR/img/logo2_mini.png" "$CLIENT_BUILD_DIR/usr/share/pixmaps/vigia-client.png"
# En hicolor manda sobre pixmaps, y Plasma renueva así el icono que tenía guardado.
install -D -m 644 "$SCRIPT_DIR/img/logo.svg" "$CLIENT_BUILD_DIR/usr/share/icons/hicolor/scalable/apps/vigia-client.svg"

# Wheels Python PUROS para instalación offline (válidos en cualquier Python 3)
echo "Construyendo wheels Python puros para cliente (instalación offline)..."
mkdir -p "$CLIENT_BUILD_DIR/opt/vigia-client/wheels"
pip3 wheel --wheel-dir "$CLIENT_BUILD_DIR/opt/vigia-client/wheels/" \
    mss python-socketio python-engineio websocket-client bidict simple-websocket \
    2>/dev/null || echo "[!] Aviso: no se pudieron pre-construir wheels; los paquetes apt cubrirán las dependencias."
find "$CLIENT_BUILD_DIR/opt/vigia-client/wheels/" -name '*.whl' \
    ! -name '*-py2.py3-none-any.whl' ! -name '*-py3-none-any.whl' -delete 2>/dev/null || true

# Control file
cat > "$CLIENT_BUILD_DIR/DEBIAN/control" <<EOF
Package: $CLIENT_PKG_NAME
Version: $VERSION
Architecture: all
Maintainer: VIGIA
Section: education
Priority: optional
Depends: python3, python3-venv, python3-tk, python3-pil, python3-pil.imagetk, python3-socketio, python3-engineio, python3-websocket, python3-requests, python3-pynput, python3-numpy, xdotool, ydotool, kde-spectacle | grim | gnome-screenshot, python3-gi, python3-dbus, python3-gst-1.0, gstreamer1.0-pipewire, gstreamer1.0-plugins-base, gir1.2-gstreamer-1.0, python3-evdev, python3-aiortc, python3-av, python3-cryptography, debconf
Recommends: xdg-desktop-portal, xdg-desktop-portal-kde, xclip, wl-clipboard, python3-gi-cairo, gir1.2-gtk-3.0, gir1.2-webkit2-4.1, libwebkit2gtk-4.1-0
Description: VIGIA Client - Classroom Monitoring System (Student)
 VIGIA allows teachers to monitor student screens in real-time.
 This package installs the student client.
EOF

# Templates for debconf
cat > "$CLIENT_BUILD_DIR/DEBIAN/templates" <<EOF
Template: vigia-client/server_ip
Type: string
Description: IP del Servidor VIGIA:
 Por favor, introduce la dirección IP del equipo del profesor.
EOF

# Config script for debconf
cat > "$CLIENT_BUILD_DIR/DEBIAN/config" <<'EOF'
#!/bin/bash
set -e
. /usr/share/debconf/confmodule

# Intentar calcular la IP por defecto (x.x.x.2) cada vez que se configura
_IP_LOCAL="$(ip route get 8.8.8.8 2>/dev/null | grep -oP 'src \K\S+' || ip route get 1.1.1.1 2>/dev/null | grep -oP 'src \K\S+' || hostname -I | awk '{print $1}')"

if [ -n "$_IP_LOCAL" ]; then
    DEFAULT_IP="$(echo "$_IP_LOCAL" | awk -F. '{print $1"."$2"."$3".2"}')"

    # Solo establecemos el valor si no hay uno previo o queremos sugerir el nuevo
    db_get vigia-client/server_ip || true
    if [ -z "$RET" ]; then
        db_set vigia-client/server_ip "$DEFAULT_IP"
    fi
fi

# Forzar que se muestre la pregunta (marcar como no vista)
db_fset vigia-client/server_ip seen false
db_input high vigia-client/server_ip || true
db_go
EOF
chmod 755 "$CLIENT_BUILD_DIR/DEBIAN/config"

# Postinst script
cat > "$CLIENT_BUILD_DIR/DEBIAN/postinst" <<'EOF'
#!/bin/bash
set -e
. /usr/share/debconf/confmodule

db_get vigia-client/server_ip
SERVER_IP="$RET"

VIGIA_DIR=/opt/vigia-client
REAL_USER="${SUDO_USER:-$(logname 2>/dev/null || echo "$USER")}"
REAL_HOME="$(getent passwd "$REAL_USER" | cut -d: -f6)"
PYTHON3="/opt/vigia-client/venv/bin/python3"

chmod +x "$VIGIA_DIR"/*.py 2>/dev/null || true

# ── Guardar IP del servidor (config global) ───────────────────
mkdir -p /etc/vigia
echo "$SERVER_IP" > /etc/vigia/client.conf

# ── Entorno Python ────────────────────────────────────────────
# Recrear SIEMPRE el venv (un venv de otra versión de Python queda roto).
# --system-site-packages reutiliza los paquetes apt (python3-pil, numpy…).
echo "Configurando entorno Python del cliente..."
rm -rf "$VIGIA_DIR/venv"
python3 -m venv --system-site-packages "$VIGIA_DIR/venv"
VPY="$VIGIA_DIR/venv/bin/python3"
VPIP="$VIGIA_DIR/venv/bin/pip"

# pip escribe sus "ERROR:" por stdout: silenciar AMBOS flujos.
_pip_install() {
    "$VPIP" install -q --no-warn-script-location --no-index \
        --find-links "$VIGIA_DIR/wheels/" "$1" >/dev/null 2>&1 \
    || "$VPIP" install -q --no-warn-script-location "$1" >/dev/null 2>&1 \
    || echo "[!] Aviso: no se pudo instalar $1 (se usará el paquete del sistema si existe)."
}
# Solo paquetes Python PUROS. Pillow y pynput son NATIVOS y van por apt
# (Depends: python3-pil, python3-pil.imagetk, python3-pynput); con pip
# fallaban en Kubuntu 26 ("No matching distribution found for Pillow").
for spec in "socketio:python-socketio" "engineio:python-engineio" \
            "websocket:websocket-client" "requests:requests" \
            "simple_websocket:simple-websocket" "mss:mss"; do
    mod="${spec%%:*}"; pkg="${spec#*:}"
    "$VPY" -c "import $mod" 2>/dev/null || _pip_install "$pkg"
done
if "$VPY" -c "import socketio, PIL" 2>/dev/null; then
    echo "[OK] Dependencias Python del cliente verificadas."
else
    echo "[!] AVISO: faltan dependencias Python del cliente."
    echo "    Instala manualmente: sudo apt install python3-socketio python3-pil python3-pil.imagetk"
fi

# ── ydotool (control remoto en Wayland — Kubuntu 26 es solo Wayland) ──
# El paquete 'ydotool' de Ubuntu NO trae unidad de sistema: solo una unidad
# de USUARIO (/usr/lib/systemd/user/ydotool.service) que además falla porque
# /dev/uinput es root:input 0660 y el alumno no está en el grupo 'input'
# (y meterle requeriría re-login). Solución: unidad de SISTEMA propia con
# ydotoold como root y socket accesible para la sesión del alumno.
# Asegurar que el módulo uinput está cargado AHORA y en cada arranque: ydotoold
# necesita /dev/uinput para crear el dispositivo virtual que inyecta los eventos.
modprobe uinput 2>/dev/null || true
echo uinput > /etc/modules-load.d/vigia-uinput.conf 2>/dev/null || true
# NO añadir al alumno al grupo 'input': podría leer el teclado y competir con
# el bloqueo por los dispositivos.
if command -v ydotoold >/dev/null 2>&1; then
  _YDOTOOLD="$(command -v ydotoold)"
  cat > /etc/systemd/system/vigia-ydotoold.service <<UNIT
[Unit]
Description=Demonio ydotoold para control remoto VIGIA (Wayland)
Documentation=man:ydotoold(8)

[Service]
Type=simple
RuntimeDirectory=ydotoold
ExecStartPre=-/sbin/modprobe uinput
ExecStart=$_YDOTOOLD --socket-path=/run/ydotoold/socket --socket-perm=0666
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload 2>/dev/null || true
  if systemctl enable --now vigia-ydotoold.service 2>/dev/null; then
    echo "[OK] Servicio vigia-ydotoold habilitado (control remoto Wayland)."
  else
    echo "[!] Aviso: no se pudo habilitar vigia-ydotoold (control remoto Wayland limitado)."
  fi
elif command -v ydotool >/dev/null 2>&1; then
  echo "[!] Aviso: ydotoold no encontrado (control remoto Wayland limitado)."
fi

# ── vigia-input: demonio root con dispositivo uinput ABSOLUTO ──
# El dispositivo de ydotool solo tiene ejes RELATIVOS, así que en Wayland el
# ratón se queda pegado en la esquina (y dispara los hot-corners de KDE). Este
# demonio crea un uinput con eje ABSOLUTO (mapeo 1:1) para el puntero y, además,
# bloquea el input físico del alumno (EVIOCGRAB) en el modo «bloquear pantalla».
# Corre como root (necesita /dev/uinput y /dev/input/event*).
cat > /etc/systemd/system/vigia-input.service <<UNIT
[Unit]
Description=Demonio de inyeccion de input y bloqueo VIGIA (Wayland, uinput absoluto)

[Service]
Type=simple
ExecStartPre=-/sbin/modprobe uinput
ExecStart=/usr/bin/python3 /opt/vigia-client/vigia_input.py --daemon
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload 2>/dev/null || true
systemctl enable vigia-input.service 2>/dev/null || true
if systemctl restart vigia-input.service 2>/dev/null; then
  echo "[OK] Servicio vigia-input habilitado (raton absoluto + bloqueo Wayland)."
else
  echo "[!] Aviso: no se pudo habilitar vigia-input (raton/bloqueo Wayland limitados)."
fi

# ── vigia-agente: servicio de administrador (vigia_agente.py) ──
# Sostiene el bloqueo aunque el alumno mate el cliente, da la consola de
# administrador al profesor y vuelve a abrir el cliente si alguien lo cierra.
# Solo obedece al primer servidor que ve: reinstalar olvida el anterior.
rm -f /etc/vigia/servidor.pub
cat > /etc/systemd/system/vigia-agente.service <<UNIT
[Unit]
Description=Servicio de administrador de VIGIA (bloqueo y consola del profesor)
After=network.target vigia-input.service
StartLimitIntervalSec=0

[Service]
Type=simple
ExecStart=$PYTHON3 $VIGIA_DIR/vigia_agente.py
Restart=always
RestartSec=2
# El cliente y los programas que abre no son del servicio: que le sobrevivan.
KillMode=process

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload 2>/dev/null || true
systemctl enable vigia-agente.service 2>/dev/null || true
if systemctl is-active --quiet vigia-agente.service 2>/dev/null; then
  # Quizá se está actualizando DESDE la consola de VIGIA, que es hija de este
  # servicio: reiniciarlo ya cortaría la instalación a medias.
  systemd-run --quiet --on-active=20 systemctl restart vigia-agente.service 2>/dev/null \
    || systemctl restart vigia-agente.service 2>/dev/null || true
  echo "[OK] Servicio vigia-agente actualizado."
elif systemctl start vigia-agente.service 2>/dev/null; then
  echo "[OK] Servicio vigia-agente habilitado (bloqueo y consola de administrador)."
else
  echo "[!] Aviso: no se pudo iniciar vigia-agente (sin consola de administrador)."
fi

# ── Script lanzador global ────────────────────────────────────
# Lee la IP del servidor en tiempo de ejecución desde /etc/vigia/client.conf,
# de modo que funciona para cualquier usuario sin necesitar la IP en el .desktop
cat > /usr/local/bin/vigia-client <<LAUNCHER
#!/bin/bash
SERVER_IP="\$(cat /etc/vigia/client.conf 2>/dev/null | tr -d '[:space:]')"
# Una sola instancia por usuario: el autostart de la sesión y el arranque del
# postinst no deben conectar dos veces el mismo equipo.
_LOCK="\${XDG_RUNTIME_DIR:-/tmp}/vigia-client-\$(id -u).lock"
if { exec 9>"\$_LOCK"; } 2>/dev/null; then flock -n 9 || exit 0; fi
exec $PYTHON3 $VIGIA_DIR/client.py "\$SERVER_IP"
LAUNCHER
chmod 755 /usr/local/bin/vigia-client

# ── Acceso directo en el menú inicio (global, todos los usuarios) ─
cat > /usr/share/applications/vigia-client.desktop <<EOD
[Desktop Entry]
Type=Application
Name=VIGIA Alumno
Comment=Cliente de supervisión de aula
Exec=/usr/local/bin/vigia-client
Icon=vigia-client
Terminal=false
Categories=Education;
EOD
chmod 644 /usr/share/applications/vigia-client.desktop

# ── XDG autostart global (todos los usuarios de la máquina) ──
# /etc/xdg/autostart/ es procesado por KDE/GNOME/XFCE para CUALQUIER usuario
# que inicie sesión gráfica, no solo el que instaló el paquete.
mkdir -p /etc/xdg/autostart
cat > /etc/xdg/autostart/vigia-alumno.desktop <<EOD
[Desktop Entry]
Type=Application
Name=VIGIA Alumno
Comment=Cliente de supervisión VIGIA — inicio automático de sesión
Exec=/usr/local/bin/vigia-client
Terminal=false
Hidden=false
X-GNOME-Autostart-enabled=true
Categories=Education;
EOD
chmod 644 /etc/xdg/autostart/vigia-alumno.desktop

# ── Arrancar el cliente YA en TODAS las sesiones gráficas abiertas ─
# El autostart global solo actúa al iniciar sesión. Para no esperar al
# siguiente login se arranca en cada sesión gráfica local abierta, de
# cualquier usuario (no solo de quien instala: los alumnos no lo abren).
# Detener primero las instancias previas de TODOS los usuarios.
pkill -f "/opt/vigia-client/client\.py" 2>/dev/null || true
sleep 0.3
# IMPORTANTE: cerrar los descriptores heredados de apt/dpkg/debconf antes
# de lanzar el cliente en segundo plano. Si el cliente mantiene abiertos
# esos pipes, apt se queda esperando su EOF y la barra de progreso se
# congela (~96%) aunque el postinst ya haya terminado.
db_stop 2>/dev/null || true
_SESS_USERS=""
for _s in $(loginctl list-sessions --no-legend --no-pager 2>/dev/null | awk '{print $1}'); do
  _props="$(loginctl show-session "$_s" -p Name -p Type -p Remote -p State 2>/dev/null || true)"
  echo "$_props" | grep -qE '^Type=(wayland|x11)$' || continue
  echo "$_props" | grep -q '^Remote=no$' || continue
  echo "$_props" | grep -q '^State=closing$' && continue
  _u="$(echo "$_props" | sed -n 's/^Name=//p')"
  [ -n "$_u" ] && [ "$_u" != "root" ] || continue
  case " $_SESS_USERS " in *" $_u "*) continue ;; esac
  _SESS_USERS="$_SESS_USERS $_u"
done
for _u in $_SESS_USERS; do
  # Entorno gráfico del usuario leído de sus procesos. En Kubuntu 26
  # (Wayland) DISPLAY puede ser el de XWayland y WAYLAND_DISPLAY /
  # XDG_RUNTIME_DIR son imprescindibles para que spectacle/ydotool funcionen.
  _SESS_ENV=""
  for _pid in $(pgrep -u "$_u" 2>/dev/null | head -60); do
    [ -r "/proc/$_pid/environ" ] || continue
    _CAND="$(tr '\0' '\n' < "/proc/$_pid/environ" 2>/dev/null \
             | grep -E '^(DISPLAY|WAYLAND_DISPLAY|XDG_SESSION_TYPE|XDG_RUNTIME_DIR|XDG_CURRENT_DESKTOP|DBUS_SESSION_BUS_ADDRESS|XAUTHORITY)=' || true)"
    if echo "$_CAND" | grep -qE '^(DISPLAY|WAYLAND_DISPLAY)='; then
      _SESS_ENV="$_CAND"
      break
    fi
  done
  [ -n "$_SESS_ENV" ] || continue
  _ENV_PREFIX="$(echo "$_SESS_ENV" | sed "s/'/'\\\\''/g; s/^\(.*\)$/'\1'/" | tr '\n' ' ')"
  # Registro POR USUARIO: un /tmp/vigia-cliente.log común era de quien lo
  # creó primero y la redirección fallaba (sin cliente) para los demás.
  su "$_u" -s /bin/bash -c "
    for _fd in /proc/self/fd/*; do
      _n=\"\${_fd##*/}\"
      [ \"\$_n\" -gt 2 ] 2>/dev/null && eval \"exec \$_n>&-\" || true
    done
    mkdir -p \"\$HOME/.cache/vigia\" 2>/dev/null
    env $_ENV_PREFIX setsid /usr/local/bin/vigia-client \
        >\"\$HOME/.cache/vigia/cliente.log\" 2>&1 </dev/null &
  " 2>/dev/null || true
  echo "Cliente VIGIA iniciado para $_u."
done

# ── Retirar el sudo sin contraseña de versiones anteriores ──
# Lo necesitaba la consola remota; ahora la de administrador va por vigia-agente
# y, con él, un alumno podía parar los servicios y desbloquearse. Si el equipo es
# también el del profesor, se respeta el del paquete del servidor.
[ -d /opt/vigia-server ] || rm -f /etc/sudoers.d/vigia-* 2>/dev/null || true

echo "VIGIA Client installed successfully. Server IP: $SERVER_IP"
EOF
chmod 755 "$CLIENT_BUILD_DIR/DEBIAN/postinst"

cat > "$CLIENT_BUILD_DIR/DEBIAN/prerm" <<'EOF'
#!/bin/bash
# Al actualizar, el agente sigue: puede ser quien está ejecutando dpkg.
if [ "$1" != upgrade ]; then
  systemctl disable --now vigia-agente.service 2>/dev/null || true
  rm -f /etc/systemd/system/vigia-agente.service /etc/vigia/servidor.pub 2>/dev/null || true
fi
# Matar instancias del cliente por ruta exacta (evitar matar a dpkg mismo)
pkill -f "/opt/vigia-client/client\.py" 2>/dev/null || true
# Parar/eliminar el demonio de input (libera cualquier grab de teclado/ratón)
systemctl stop vigia-input.service 2>/dev/null || true
systemctl disable vigia-input.service 2>/dev/null || true
rm -f /etc/systemd/system/vigia-input.service 2>/dev/null || true
systemctl daemon-reload 2>/dev/null || true
rm -f /etc/xdg/autostart/vigia-alumno.desktop 2>/dev/null || true
rm -f /usr/share/applications/vigia-client.desktop 2>/dev/null || true
rm -f /usr/local/bin/vigia-client 2>/dev/null || true
EOF
chmod 755 "$CLIENT_BUILD_DIR/DEBIAN/prerm"

cat > "$CLIENT_BUILD_DIR/DEBIAN/postrm" <<'EOF'
#!/bin/bash
case "$1" in
    remove|purge)
        rm -rf /opt/vigia-client 2>/dev/null || true
        ;;
esac
EOF
chmod 755 "$CLIENT_BUILD_DIR/DEBIAN/postrm"

dpkg-deb --root-owner-group --build "$CLIENT_BUILD_DIR" "$DIST_DIR/${CLIENT_PKG_NAME}_${VERSION}_all.deb"

chmod 644 "$DIST_DIR"/*.deb

# Copiar los .deb a /tmp para que apt pueda acceder a ellos sin el aviso
# «_apt no puede leer el archivo en home/» (el sandbox _apt no puede
# atravesar directorios de usuario con permisos 750).
TMP_VIGIA="/tmp/vigia-dist"
mkdir -p "$TMP_VIGIA"
cp "$DIST_DIR/${SERVER_PKG_NAME}_${VERSION}_amd64.deb" "$TMP_VIGIA/"
cp "$DIST_DIR/${CLIENT_PKG_NAME}_${VERSION}_all.deb"   "$TMP_VIGIA/"
chmod 644 "$TMP_VIGIA"/*.deb

echo "Build finished. Packages are in $DIST_DIR"
echo ""
echo "Para instalar sin avisos de permisos:"
echo "  sudo apt install $TMP_VIGIA/${SERVER_PKG_NAME}_${VERSION}_amd64.deb"
echo "  sudo apt install $TMP_VIGIA/${CLIENT_PKG_NAME}_${VERSION}_all.deb"
