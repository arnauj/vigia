# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What is VIGIA

Classroom monitoring software for Linux (Kubuntu/Ubuntu). The teacher runs a server (Flask) that displays a live grid of student screens. The teacher's dashboard appears as a **native desktop window** launched by `vigia-launcher.py` (Chrome/Chromium `--app` mode as primary, GTK+WebKit2GTK as fallback). Each student runs a client that captures and streams their screen.

**Critical constraint (sesiones gráficas):** `mss` (captura) y `xdotool`/`pynput` (control remoto) solo funcionan en X11. Kubuntu 25.10+/26.04 usa **Wayland como única sesión por defecto**, así que existe una capa de compatibilidad:
- **Captura:** `screen_capture.py` abstrae el backend — `mss` en X11/Windows; en Wayland se prefiere **PipeWire vía el portal ScreenCast** (`pipewire_capture.py`, ~30-60 fps, fluido como RustDesk) y, si el portal no está/se deniega, cae a `spectacle -b -n -f -o` (KDE), `grim` (wlroots) o `gnome-screenshot` (GNOME) (~1-3 fps). El portal PipeWire muestra UN diálogo de permiso la primera vez por usuario; con `restore_token` (guardado en `~/.config/vigia/screencast.token`) las siguientes sesiones son silenciosas.
- **Detección de sesión robusta:** `session_type()` detecta Wayland aunque el proceso se lance sin `WAYLAND_DISPLAY` (sondea el socket `wayland-*` en `XDG_RUNTIME_DIR`) y fija el entorno para los hijos (spectacle/ydotool). Sin esto, el cliente veía solo `DISPLAY=:0` (XWayland), usaba `mss` y capturaba el root vacío de XWayland = **pantalla negra**.
- **Control remoto:** en Wayland el **puntero** (mover/clic/scroll) va por `vigia_input.py` — un demonio root propio que crea un dispositivo uinput con eje **ABSOLUTO** (servicio `vigia-input`). Es imprescindible: el dispositivo de ydotool solo tiene ejes RELATIVOS, así que `ydotool mousemove -a` deja el cursor pegado en la esquina superior izquierda (disparando además los hot-corners de KDE). El **teclado** va también por ese demonio (comando `{"t":"k"}`, códigos de kernel) cuando anuncia la capacidad `kb`: cada tecla por `ydotool` costaba un fork+exec (~20-30 ms) y escribir en remoto se notaba pegajoso. `ydotool` (servicio `vigia-ydotoold`) sigue siendo el respaldo y el único que escribe caracteres Unicode arbitrarios (`type`). xdotool/pynput son el backend X11.
- **Bloqueo de pantalla:** en Wayland `grab_set_global()` (XGrabKeyboard) NO funciona. El bloqueo real lo hace el demonio `vigia-input` con `EVIOCGRAB` sobre los dispositivos de entrada FÍSICOS del alumno (su teclado/ratón quedan inertes), mientras el ratón virtual del profesor sigue inyectando. Se libera automáticamente si la conexión del cliente se cae (fail-safe: el alumno nunca queda bloqueado permanentemente).
- **Compartir una ventana concreta del profesor en Wayland (KDE):** sin portal ninguna herramienta captura una ventana suelta, así que `kwin_info.py` pregunta a KWin (script por D-Bus) la geometría de monitores y ventanas y el servidor la recorta de la captura de todo el escritorio (spectacle). La ventana se trae al frente al empezar (si otra la tapa, los alumnos ven lo que la tapa).
- Bloqueo global de pantalla (Tk) y captura a ~30 fps siguen requiriendo X11 (`plasma-session-x11` sigue en el archive de Ubuntu 26.04, sin soporte oficial de Kubuntu).

## Running the application

```bash
# Servidor — lanzador nativo (Chrome --app → WebKit2GTK → navegador)
python3 vigia-launcher.py [puerto]

# Servidor — solo el servidor Flask (sin ventana)
python3 server.py [puerto]

# Cliente (equipo del alumno)
python3 client.py [ip_servidor] [puerto]
```

## Installation scripts

```bash
bash instalar.sh                               # Instalador gráfico tkinter (servidor o cliente)
bash instalar_servidor.sh                      # Instala deps Python + desktop (sin arranque automático)
bash instalar_cliente.sh [IP_DEL_SERVIDOR]     # Idem para alumnos; auto-detecta X.X.X.2 si no se pasa IP
bash build_debs.sh                             # Genera dist/vigia-server_1.5.2_amd64.deb y vigia-client_1.5.2_all.deb
```

## Architecture

```
server.py ──────────────────────────────────────────────────────────
  Flask + Flask-SocketIO (puerto 5000). async_mode: eventlet si está
  instalado, si no threading (con simple-websocket para WS). En los .deb
  ya NO se instala eventlet (greenlet es una extensión C que se rompe
  con cada versión nueva de Python — p.ej. Kubuntu 26).
  IMPORTANTE: no pasar broadcast=True a socketio.emit() — provoca
  TypeError con python-socketio/flask-socketio modernos de apt; emitir
  sin 'to' ya difunde a todos.
  Estado en memoria:
    students = {sid: {name, key, ip, screenshot, last_seen, locked, …}}
    viewers  = {student_sid: {prof_sid, mode}}   # sesiones activas view/control
    _class_settings = {teacher_on_top}           # ajustes del aula (Configuración)
    _student_order  = [clave, …]                 # orden de las tarjetas del panel
    _student_groups = {actual, grupos: {grupo: {clave: nombre visible}}}
                                                 # nombres puestos por el profesor, por grupo
    _panel_settings = {theme, size}              # apariencia del PANEL (no alumnos)
  Ajustes del aula: update_class_settings (panel) → class_settings (a todos;
  también al registrarse alumno/panel). Persisten en ~/.config/vigia/aula.json.
  Apariencia del panel: theme 'dark'|'light' (por defecto dark) y size (ancho
  de tarjeta en px, 160-720; el antiguo density s/m/l se migra al leer).
  update_panel_settings {theme?, size?} (parcial, se fusiona; lo inválido se
  ignora campo a campo) → panel.json →
  panel_settings SOLO a la sala 'professors' (también al registrarse el panel).
  La ruta / pasa panel_settings a la plantilla, que pinta <html data-theme> ya
  con el tema guardado (sin parpadeo); /manifest.json toma sus colores también.
  Orden de las tarjetas: el profesor las arrastra en el panel (drag & drop) →
  update_student_order [nombres] → se guarda en ~/.config/vigia/orden.json y se
  manda student_order a los paneles (también al registrarse). Va por NOMBRE (el
  sid cambia en cada conexión) y en el servidor, no en localStorage (Chrome
  --app usa un perfil temporal). Los ausentes conservan su hueco; los nuevos
  van al final. Configuración tiene «Ordenar por nombre».
  Nombres de los alumnos: la CLAVE de un alumno es el nombre con el que se
  registra el cliente («usuario - equipo»); 'name' es el visible. El profesor lo
  cambia con el lápiz de la tarjeta (o doble clic) o en Configuración → Alumnos
  → rename_student {key, name} (vacío = volver a la clave) → se guarda en
  ~/.config/vigia/nombres.json, se avisa con student_renamed {sid,key,name} y
  student_aliases, y se aplica al volver a registrarse. El orden va por clave:
  renombrar no mueve la tarjeta.
  GRUPOS DE NOMBRES: en un aula entran grupos distintos cada hora y en cada
  equipo se sienta otra persona, así que los nombres van por grupo:
  nombres.json = {"actual": grupo, "grupos": {grupo: {clave: nombre}}} (el
  formato antiguo, un {clave: nombre} plano, se lee como el grupo «General»).
  rename_student escribe en el grupo ACTUAL (_current_aliases()). El panel
  elige grupo en la barra lateral (#group-select) o en Configuración → Alumnos
  (Nuevo/Renombrar/Eliminar): select_student_group {name} (si no existe se crea
  vacío), rename_student_group {old, name} (no pisa uno existente),
  delete_student_group {name} (siempre queda uno). Al cambiar, _anunciar_grupo()
  manda student_renamed de los conectados que cambian + student_aliases +
  student_groups {groups, current}. El grupo actual se guarda: al abrir VIGIA
  se carga el ÚLTIMO usado. El orden de las tarjetas es común a todos los
  grupos (va por equipo, que no se mueve).
  CHAT profesor ↔ alumno: _chats {clave: [msg]} en memoria (por CLAVE: sobrevive
  a reconexiones; máx. 200 mensajes, los datos de adjuntos solo de los 15 más
  recientes con adjuntos). msg = {id, from 'prof'|'alumno', html, files
  [{name,type,size,data}], ts}. Solo los paneles registrados (_teacher_sids)
  pueden chat_open/chat_send/chat_end/chat_clear. El HTML del alumno lo genera
  el SERVIDOR con su texto escapado (_chat_html_alumno; code=True → <pre>): un
  alumno no puede inyectar HTML en el panel. _chat_abiertos: al reconectarse el
  alumno se le reabre la ventana con el historial (sin datos de adjuntos).
  teacher_on_top=False por defecto: la ventana del profesor en el alumno NO va
  siempre encima (el alumno puede trabajar en sus ventanas).
  Señalización WebRTC: relaya webrtc_offer/answer/ice entre dashboard
  y cliente usando viewers para autorización.
  Ruta /manifest.json: Web App Manifest para PWA/Chrome app (icono VIGIA).
  Ruta /img/<filename>: sirve iconos estáticos (icon-192.png, icon-512.png).
  _teacher_capture_loop: usa socketio.start_background_task + socketio.sleep;
  captura vía screen_capture (mss en X11, spectacle/grim en Wayland).
  No reenvía frames idénticos (pantalla quieta = 0 tráfico; refresco forzado
  cada 2 s para los que acaban de conectarse), escala con BILINEAR a
  _share_cfg['width'] y manda la vista previa al profesor a 2 fps.
  Captura de ventana individual: en X11/Windows región con mss (+ xdotool);
  en Wayland _VentanaWayland: recorta la ventana de la captura completa con la
  geometría de kwin_info, la activa al empezar (kwin_info.activar) y relee
  posición y apilamiento DESPUÉS de cada captura. Minimizada = no se envía
  nada; TAPADA por otra ventana (kwin_info.tapada; p. ej. el propio panel, que
  enseñaría las pantallas de los compañeros) = no se envía y se avisa una vez
  con teacher_screen_preview {aviso}; cerrada = {ended} y el panel para.
  Tamaño enviado: _escalar_para_compartir limita por ÁREA (max_w a 16:9), no
  solo por ancho: dos monitores (3840×1080) a 1600 px quedaban en 1600×450.
  Pantalla del profesor como VÍDEO (vía preferente): _teacher_stream guarda
  {active, sid, sids, codec, w, h} y los eventos teacher_stream_start/chunk/stop
  se reparten con _emitir_a_alumnos(). Los bytes del trozo NO se tocan (se
  reenvía el mismo dict). Al registrarse un alumno con la clase empezada se le
  manda el start; el fotograma clave (cada 2 s) le compone la imagen.

screen_capture.py ──────────────────────────────────────────────────
  Abstracción de captura compartida por server.py y client.py.
  session_type() → 'x11' | 'wayland' | 'windows' | 'unknown'
  create_capturer() → MssBackend (X11/Win) o CliBackend (Wayland:
  spectacle/grim/gnome-screenshot, orden según XDG_CURRENT_DESKTOP).
  API: .grab(max_age=0) → PIL.Image RGB, .monitor() → {left,top,width,height},
  .close(). MssBackend además: .set_monitor(i), .monitors().
  max_age reutiliza el último frame capturado si es más reciente que ese
  tiempo (miniaturas + WebRTC comparten frame en vez de capturar dos veces);
  grab_shared(cap, max_age) lo aplica tolerando backends antiguos.
  Importa mss/PIL de forma perezosa (los tests los mockean).
  En Wayland prueba PRIMERO PipeWireBackend (pipewire_capture) compartido por
  refcount (un solo stream/sesión del portal para miniaturas + WebRTC); si falla
  se marca _pw_disabled y no se reintenta (evita repetir diálogos).
  Monitores en Wayland (wayland_monitors): 1º KWin (kwin_info, la geometría
  exacta con la que KWin compone la captura), 2º kscreen-doctor -j, 3º xrandr.
  OJO kscreen-doctor: «size» YA viene girado (solo el tamaño del modo va sin
  girar); desde libkscreen 6.8 «enabled» falta si la salida no se puede
  desactivar (no significa apagada); las réplicas (replicationSource, modo
  espejo) no ocupan sitio propio. recortar(img, zona, todo) recorta monitor o
  ventana (coordenadas lógicas → píxeles físicos, HiDPI); caja_total(mons).

kwin_info.py ────────────────────────────────────────────────────────
  Monitores y ventanas según KWin (Plasma 5 y 6). Carga un script JS por D-Bus
  (org.kde.KWin /Scripting loadScript → /Scripting/ScriptN run → unloadScript)
  que responde con callDBus() a un objeto exportado en nuestro nombre único:
  {screens:[{x,y,w,h,name,scale}], windows:[{id(internalId),title,cls,res,app,
  x,y,w,h,min,vis,skip}], activada}. Ventanas normales, de arriba abajo; vis =
  no minimizada y en el escritorio virtual actual; skip = fuera de la barra de
  tareas (no se ofrece, pero cuenta para tapada()). El D-Bus (Gio, python3-gi)
  va en un proceso auxiliar PERSISTENTE (`kwin_info.py --servir`: «consultar» /
  «activar ID» por stdin, JSON por línea; se rearranca si muere y se mata si
  KWin no contesta) para no mezclar GLib con el bucle del servidor y porque la
  ventana compartida se consulta en cada fotograma. API: consultar(max_age)
  (caché), activar(id), monitores(datos), ventanas(datos, todas), ventana(datos,
  id), tapada(datos, id). Fuera de KDE (XDG_CURRENT_DESKTOP) o sin python3-gi
  devuelve None y todo sigue con kscreen-doctor/xrandr y sin ventanas.
  Prueba manual en el equipo: `python3 kwin_info.py` (o `--activar ID`).
  PUNTERO (modo «Puntero» al compartir): sin pantalla aparte ni opción extra.
  En Wayland los clics salen de kwin_info.clics() (`--clics`: activa el efecto
  «mouseclick» de KWin y avisa cuando aparece en activeEffects; al terminar
  restaura su estado). X11/Windows: platform_utils.desktop_pointer() (botón 1).
  Si la fuente no tiene geometría conocida → pointer_unavailable y se apaga.

pipewire_capture.py ─────────────────────────────────────────────────
  Captura fluida en Wayland vía PipeWire + xdg-desktop-portal ScreenCast
  (la vía de RustDesk). PortalScreenCast hace el handshake D-Bus
  (CreateSession → SelectSources → Start → OpenPipeWireRemote) bombeando el
  contexto GLib EN EL MISMO HILO (libdbus no es thread-safe con un loop en
  otro hilo). PipeWireBackend tira frames con GStreamer
  (pipewiresrc fd=.. path=.. ! videoconvert ! BGRx ! appsink, drop=true,
  max-buffers=1). BGRx es el formato NATIVO de KWin → videoconvert queda en
  passthrough (forzar RGB convertía el frame completo por software a 30-60
  fps y ralentizaba todo el equipo del alumno). API extra: .grab_raw() →
  (data BGRx, w, h, stride) sin pasar por PIL (vía rápida WebRTC).
  La tasa se negocia con tope MAX_FPS=30 (caps framerate=[0/1,30/1]): KWin
  compone y copia la mitad de frames que a 60 Hz. Si esa negociación falla se
  reconstruye la tubería sin tope (fd duplicado por intento).
  persist_mode=2 → restore_token persistido en
  ~/.config/vigia/screencast.token (1 diálogo por usuario, luego silencioso).
  cursor_mode=2 (embedded) para que el cursor del alumno viaje en el vídeo.
  Deps (apt): python3-gi, python3-dbus, python3-gst-1.0, gstreamer1.0-pipewire,
  gstreamer1.0-plugins-base, gir1.2-gstreamer-1.0, xdg-desktop-portal-kde.
  Ejecutable en solitario para probar: `python3 pipewire_capture.py`.

vigia_overlay.py ────────────────────────────────────────────────────
  Pizarra del alumno en Linux (GTK+Cairo, XWayland, click-through con XFixes).
  Comandos JSON por stdin; item_de_comando() los convierte en elementos
  (probable sin pantalla). Coordenadas normalizadas × tamaño REAL de la
  ventana en cada repintado; el láser se desvanece (LASER_VIDA) con un
  temporizador de 25 ms solo mientras hay rastro. La ventana se recorta al
  monitor GDK donde cae (llegaba en píxeles físicos con HiDPI). En Windows,
  _VentanaPizarra.comando() (Tk; el rotulador se simula con stipple).

vigia_input.py ──────────────────────────────────────────────────────
  Inyección de input ABSOLUTO + bloqueo en Wayland (demonio root + cliente).
  Demonio (`python3 vigia_input.py --daemon`, servicio `vigia-input`):
  crea un uinput con ABS_X/ABS_Y (0..32767 → toda la pantalla, mapeo 1:1),
  BTN_LEFT/RIGHT/MIDDLE y REL_WHEEL/HWHEEL. Escucha JSON por líneas en
  /run/vigia-input.sock (0666): {"t":"m","x","y"} mover abs,
  {"t":"b","btn","s"} botón, {"t":"s","dy"} rueda, {"t":"grab","on"} bloquear
  (EVIOCGRAB de los dispositivos físicos del alumno excepto el virtual). El
  grab se libera SOLO si la conexión que lo pidió se cierra (fail-safe).
  El dispositivo declara además TODO el teclado (códigos 1..248) y acepta
  {"t":"k","code","s"}: las teclas dejan de costar un fork+exec de ydotool
  (~20-30 ms cada una). {"t":"hello"} responde {"ok":1,"feat":["kb"]}; un
  demonio antiguo no contesta y el cliente sigue con ydotool (compatibilidad).
  Cliente: clase VigiaInput (la usa client.py). Requiere python3-evdev (apt).
  Coordenadas: client.py normaliza x_px/ancho_monitor*32767 antes de enviar.

vigia_ui.py + ui/ ───────────────────────────────────────────────────
  Ventanas del ALUMNO en HTML, con la misma tecnología y diseño que el panel:
  ui/mensaje.html (mensaje del profesor: HTML enriquecido + adjuntos),
  ui/chat.html (burbujas, emojis, adjuntos por botón/arrastrar/pegar; Enter
  envía, Mayús+Enter salto; sin botón de código/consola; ventana normal que
  se redimensiona y minimiza; minimizada, un mensaje nuevo solo la hace
  parpadear en la barra de tareas) y ui/bloqueo.html (un velo
  por monitor, siempre encima, grab de GDK). ui/vigia.css copia los TOKENS de
  color del panel: test_ui_html.py falla si se separan (al cambiar la paleta
  del panel, copiarla también allí) y prohíbe colores literales en sus reglas.
  ui/comun.js: puente (vigia.recibir / vigia.enviar → postMessage «vigia»),
  iconos lucide EN LÍNEA (el alumno puede no tener Internet; Geist va por
  Google Fonts con respaldo del sistema) y vigia.sanear() (quita script,
  on*, javascript:) para el HTML del profesor.
  vigia_ui.py: proceso GTK + WebKit2GTK aparte (como la pizarra), JSON por
  stdin/stdout, GDK_BACKEND=x11 (en Wayland nativo GTK3 no hace «siempre
  encima»), sin GPU como el lanzador. Sale con código 3 si no hay GTK/WebKit.
  En client.py, _UiHtml lo arranca la primera vez que hace falta (espera
  «listo» hasta 8 s; 3 reintentos) y _mensaje_html/_chat_html/_BloqueoHtml le
  pasan los datos; si no está disponible (Windows o faltan paquetes) se usan
  las ventanas Tk de RESPALDO, que también llevan el estilo del panel (_T,
  _ui_boton, _ui_cabecera… en client.py). Los adjuntos los guarda client.py en
  Descargas y a la página solo le llega {name,size,ruta}; «abrir» solo abre
  rutas dentro de Descargas. Si el proceso muere con la pantalla bloqueada,
  el bucle de Tk vuelve a bloquear. El bloqueo real en Wayland sigue siendo
  EVIOCGRAB vía vigia-input (_agarrar_input).
  Prueba fuera de pantalla: VIGIA_UI_PRUEBA=1 (Gtk.OffscreenWindow + comando
  «evaluar» que devuelve el resultado de un JS).

vigia_agente.py + vigia_firma.py + vigia_terminal.py ───────────────
  SERVICIO DE ADMINISTRADOR del equipo del alumno: root (systemd vigia-agente)
  o SYSTEM (tarea «VIGIA Agente», el mismo vigia-cliente.exe con --agente…, que
  client.py atiende ANTES que nada). Se conecta al servidor por su cuenta y se
  relaciona con el alumno por platform_utils.machine_key().
  - BLOQUEO: es del EQUIPO (_bloqueados en server.py), no de la conexión. Lo
    sostiene el agente cada 3 s; client.py solo pone el velo (Linux) o nada
    (Windows con agente: velo de vigia_bloqueo_win.py como SYSTEM, ganchos de
    bajo nivel que descartan lo NO inyectado y directivas para Ctrl+Alt+Supr,
    guardadas en politicas.json para restaurarlas). Sin red sigue bloqueado; al
    reiniciar no se recuerda en disco: el servidor lo repite.
    vigia_input._Grabber: cada CONEXIÓN pide y suelta lo suyo; se suelta cuando
    no queda ninguna. Agarra también lo que se enchufe después.
  - FIRMA: Ed25519. El agente fija la clave del primer servidor (servidor.pub)
    y exige nonce por conexión: sin esto, un alumno que tomara la IP del
    profesor sería root en toda el aula. NUNCA añadir una orden sin firma ni
    leer la IP del servidor de la configuración del usuario.
    /etc/vigia/servidor.key la crea el postinst del servidor.
  - CONSOLA: vigia_terminal.Consola, la misma en el agente (admin) y en
    client.py (usuario). Órdenes numeradas (i) para ejecutarlas en orden; la
    salida va con acuse (sio.call) = contrapresión.
  - Vuelve a abrir el cliente si falta en la sesión gráfica.
  - Actualizar desde la propia consola: el postinst reinicia el agente 20 s
    después (systemd-run) y el prerm no lo para en «upgrade».
  Al alumno NO se le da sudo sin contraseña ni el grupo input.
  test_consola.py (de punta a punta, sin tocar el equipo), test_consola_browser.py
  y test_equipo_real.py (instala de verdad; solo en GitHub Actions, equipo.yml).

vigia-launcher.py ──────────────────────────────────────────────────
  Lanzador principal del panel del profesor. Orden de preferencia:
  1. Chrome/Chromium en modo --app (getDisplayMedia nativo, sin toolbar,
     --class=vigia para icono correcto en KDE). Perfil temporal aislado.
  2. GTK + WebKit2GTK con GPU/DMA-buf desactivado (WEBKIT_DISABLE_DMABUF_RENDERER,
     WEBKIT_DISABLE_COMPOSITING_MODE, LIBGL_ALWAYS_SOFTWARE) para evitar
     pantalla negra en KWin.
  3. Navegador del sistema (webbrowser.open) como último recurso.
  Detecta si Flask ya corre (wait_for_port 1.5 s; p.ej. server.py a mano) y lo
  reutiliza sin arrancar un segundo proceso ni matarlo al cerrar la ventana.
  PERO si ese servidor nació fuera de la sesión gráfica (/api/version devuelve
  graphical=False o un XDG_SESSION_ID distinto: el antiguo servicio systemd del
  arranque) lo retira (systemctl stop/disable + server_runtime.stop_installed_
  servers) y arranca uno propio: un servidor así no podía usar spectacle y el
  panel acababa siempre en el selector de Chrome hasta matarlo a mano.
  Si ese servidor es de OTRO usuario (uid distinto en /api/version: el servicio
  se instalaba en quien hizo la instalación, p.ej. «profesor», y con linger
  arrancaba al encender aunque nadie iniciara sesión con él) pide root UNA vez
  (sudo -n → pkexec) para `server_runtime.py --retire-all`, que borra el
  servicio y su enlace default.target.wants de TODOS los usuarios y para los
  servidores de la instalación. El postinst y el prerm también lo ejecutan.
  VARIOS USUARIOS en el equipo del profesor (profesor, juanra, …): cada uno
  abre su propio servidor desde el menú. --retire-all también hace
  `loginctl disable-linger` de los usuarios limpiados. El servidor abierto por
  el lanzador recibe VIGIA_PARENT_PID y se cierra solo si el lanzador muere
  (logout sin cerrar la ventana), así no deja el puerto ocupado al siguiente.
  Si el servidor es de otro usuario CON sesión gráfica abierta a la vez (cambio
  rápido de usuario) no se le cierra la clase: se reutiliza con
  ?capture=browser (su captura directa vería la otra sesión) y se avisa.
  /api/version → {app, version, pid, uid, user, graphical, session}.
  WINDOWS: si en el puerto responde un servidor de OTRA versión (o uno tan
  viejo que no tiene /api/version), el lanzador hace taskkill de
  vigia-servidor.exe y arranca el suyo; si no puede (proceso elevado) lo avisa
  con MessageBox (antes salía sin decir nada). Ese servidor viejo lo deja el
  arranque automático (clave Run) y servía el panel ANTIGUO: p. ej. la vista en
  directo «pequeña» (max-width/max-height), corregida hace tiempo en Linux.
  Los instaladores .iss cierran (PrepareToInstall + taskkill) servidor,
  lanzador y cliente ANTES de copiar archivos.
  server_runtime.py y todo lo que importa el lanzador debe cargar en Windows:
  NADA de `import pwd`/`fcntl` a nivel de módulo (un `import pwd` arriba tumbó
  vigia-launcher.exe en Windows desde 3406a5f sin dejar rastro).
  Relanzado con pythonw (.py en Windows): el .vbs generado debe DOBLAR las
  comillas dentro del literal de VBScript.
  Anclado en KDE: en Wayland la ventana Chrome --app NO se llama «vigia» sino
  chrome-localhost__-Default (--class solo afecta a X11). Sin un .desktop con
  ese nombre, «Fijar en el gestor de tareas» se perdía al reiniciar. El .deb
  instala alias ocultos (NoDisplay) chrome-/chromium-localhost__-Default.desktop
  y el lanzador los crea por usuario si faltan (desktop_setup.install_chrome_app_aliases).

movil.py + templates/movil.html + static/movil.{js,css} + docs/ ─────
  CONTROL DESDE EL MÓVIL. Configuración → «Control desde el móvil» pinta un QR
  con http://IP:puerto/movil#c=CÓDIGO.
  docs/ es la app de GitHub Pages (https://arnauj.github.io/vigia/, la publica
  .github/workflows/pages.yml): SOLO lee el QR y NAVEGA a esa dirección. Pages
  es HTTPS y no puede abrir conexiones a http://192.168.x.x (contenido mixto),
  así que la interfaz del móvil la sirve el propio server.py en /movil. El
  lector solo acepta IP privadas y https://….trycloudflare.com (esTunel).
  ACCESO (_acceso_peticion en server.py): 'local' (el equipo del profesor:
  loopback o una de sus IP, movil.es_local), 'movil' (cookie vigia_movil de un
  dispositivo vinculado) o None. TODO evento de profesor lleva @solo_profesor
  (local o móvil) o @solo_equipo_profesor (vincular/desvincular): un evento
  nuevo del panel sin decorador lo podría usar cualquier alumno. / redirige a
  /movil sin permiso; mismo_origen() corta CSRF y DNS rebinding.
  movil.Dispositivos: código de un solo uso, 5 min, 10 fallos/5 min por IP;
  en ~/.config/vigia/moviles.json solo va el HASH del testigo.
  Salas: 'professors' (paneles y móviles), 'equipo_profesor' (solo local),
  'miniaturas' y 'miniaturas_movil' (una cada MINIATURA_MOVIL_S, y solo con la
  página visible: movil_visible), 'alumnos'. Lo que es para los alumnos se
  emite a 'alumnos', no a todos. Miniatura idéntica = update_screenshot SIN
  «image» (solo refresca la hora).
  Compartir desde el móvil comparte la pantalla del EQUIPO del profesor
  (captura del servidor) y sigue aunque el teléfono se desconecte;
  compartir_estado mantiene en sintonía paneles y móviles.
  static/movil.js: gestos con Pointer Events (toque = clic, mantener = botón
  derecho, deslizar = rueda, dos dedos = zoom). touchstart se anula en
  #escena: si no, Chrome calcula una inercia y se pierde el toque siguiente.
  El teclado táctil no da keydown fiables: se compara el texto del campo.
  Capas: #chat 20, #vivo 40, #hojas 50, #avisos 60 (las hojas del portapapeles
  y del texto de la pizarra se abren SOBRE la vista en directo).

tunel.py ───────────────────────────────────────────────────────────
  ACCESO DESDE OTRA RED (el móvil NO tiene por qué estar en la del aula).
  Configuración → «Acceso desde cualquier red» → movil_tunel {activo} → Tunel
  descarga cloudflared (versión y SHA-256 fijados en el archivo) en
  ~/.config/vigia/tunel, lo lanza con --config propio (el de ~/.cloudflared
  impide los túneles rápidos) y saca la URL https://….trycloudflare.com de su
  salida. Desactivado siempre al arrancar; muere con el servidor (PDEATHSIG).
  PELIGRO: cloudflared entrega las peticiones desde 127.0.0.1. No decidir NUNCA
  permisos con request.remote_addr: usar _acceso_peticion()/_accesos.
  movil.por_tunel() las reconoce (cabeceras Cf-*, Host) y es_local() las niega.
  _filtrar_tunel (before_request) solo deja a un desconocido la página de
  vincular; on_connect rechaza su socket (tampoco entran alumnos).
  Los vinculados por el túnel son «temporal»: la cookie es de esa dirección, se
  revocan al cerrarlo y no se cargan al reiniciar.
  Desde fuera: sala 'miniaturas_fuera' (360 px, cada 6 s) y vista en directo
  por JPEG con acuse (FUERA en movil.js: el alumno no es alcanzable por P2P).
  test_tunel.py lo simula; test_tunel_real.py entra por Internet y solo corre
  en GitHub Actions (tunel.yml), también en Windows.

templates/dashboard.html ───────────────────────────────────────────
  SPA con JS vanilla + Socket.IO 4.x + Bootstrap 5 + lucide + Geist, con copias LOCALES en static/vendor/
  (el aula puede no tener Internet; nada de CDN). Versiones y licencias en
  static/vendor/LICENCIAS.txt.
  Sin proceso de build. Editar directamente el HTML.
  Diseño «consola»: #app = rejilla con #sidebar (marca, «Alumnos» con
  #count-badge, acciones para toda la clase con atajo S/M/T/V, estado del
  servidor #server-card, selector de tema, Configuración) + #main (#live-badge =
  franja EN DIRECTO con #share-preview, #topbar con estadísticas, buscador y
  deslizador de tamaño (.card-size), #selection-bar, #grid). A ≤900 px la barra lateral pasa arriba.
  Tarjeta: captura (.card-screen), nombre + «IP · hora» y 4 botones .card-act
  (ver, controlar, bloquear, más). «Más» abre UN menú compartido #card-menu
  (mensaje, comando, renombrar, apagar) que se coloca junto al botón.
  TEMA CLARO/OSCURO: todos los colores salen de variables en
  :root[data-theme="dark"|"light"] (bg, bg-soft, well, card-bg, card-bg-2,
  field-bg, card-border, text, text-2, muted, faint, accent = tinta, accent-fill
  + on-accent = botón relleno, green/red/amber y sus -soft, live-*, code-*…).
  NUNCA un color literal en un estilo nuevo: se vería mal en uno de los temas.
  Excepciones a propósito (colores de CONTENIDO o sobre fondo siempre oscuro):
  pizarra/#lv-floating-text, velo de bloqueo, vista ampliada y fondo del vídeo.
  aplicarTema()/elegirTema() y aplicarTamano()/elegirTamano(): se aplican y
  se guardan al momento (barra lateral y Configuración → «Apariencia del
  panel»); no van con Aplicar/Cancelar. data-bs-theme acompaña a data-theme.
  Atajos (manejador en fase de CAPTURA en document): solo sin modal abierto
  (_hayModalAbierto, incluye la vista en directo, donde las teclas son del
  alumno), sin menú abierto y fuera de campos de texto; Ctrl+K enfoca el
  buscador; Esc termina la selección. Bootstrap ya define .placeholder (un
  bloque gris): no reutilizar ese nombre de clase (la tarjeta usa .card-wait).
  WebRTC: RTCPeerConnection con _iniciarWebRTC(sid, mode). En modo
  control crea DOS DataChannels con priority:'high':
    - 'vigia-mouse' (ordered:false, maxRetransmits:0) → ratón (UDP-like)
    - 'vigia-input' (ordered:true) → teclado (fiable, en orden)
  _enviarInput() enruta ratón a vigia-mouse y teclado a vigia-input;
  _moverRaton(): máx. 1 movimiento/10 ms SIN perder el último (envío
  diferido) y, parado 80 ms, reenvía la posición final por el canal fiable;
  usa Socket.IO como fallback si los canales no están abiertos.
  _webrtcActivo se activa cuando llega el track de vídeo (ontrack),
  tanto en modo ver como en modo control.
  _fallbackJPEG: resetea _webrtcActivo=false + limpia _dc_mouse/_dc_kbd
  antes de volver a JPEG. También se activa si ICE falla tras P2P activo.
  Resolución de pantalla: viene de screen_info (Socket.IO); onloadedmetadata
  solo actúa como fallback si screen_info aún no llegó (valores 1280×720).
  Compartir pantalla: en KDE/Wayland local la vía por defecto es la captura
  DIRECTA del servidor (spectacle), con selector propio: «Pantalla completa:
  los N monitores» + «Monitor 1», «Monitor 2»… (geometría de KWin, respaldo
  kscreen-doctor/xrandr; CliBackend.set_monitor recorta el monitor de la
  captura completa, escalando a HiDPI) + «Ventanas» (kwin_info; las
  minimizadas, sin miniatura). Con un solo monitor solo sale «Pantalla
  completa». Las miniaturas van con object-fit:contain (con «cover» la de dos
  monitores, 32:9, salía recortada: media pantalla de cada monitor).
  Si la captura directa falla (screens_list/teacher_screen_preview con
  error) se abre SOLO el selector de Chrome (_respaldoNavegador); si tampoco,
  se muestra el error con el botón «Usar el selector de Chrome…».
  El servidor NO arranca solo con el equipo (lo abre el profesor). El lanzador
  (que sí corre en la sesión) envía su entorno a POST /api/session-env (solo
  localhost) → desktop_session.set_session_override, y la captura reintenta
  (_crear_capturador_profesor) mientras Plasma termina de arrancar: get_screens
  espera hasta 30 s avisando con screens_status («Esperando a que el
  escritorio…») y solo entonces recurre al selector de Chrome.
  Tabulaciones en mensajes: Tab inserta <span style="white-space:pre">\t</span>
  (en listas sangra/desangra) y _protegerTabs() envuelve las sueltas al pegar o
  enviar; client.py conserva \t y &nbsp; (solo colapsa espacios/saltos del HTML).
  Configuración por PESTAÑAS (.settings-tabs + .settings-panel, elegirPestana):
  General, Imagen y red, Alumnos, Móvil.
  TERMINAL: un alumno con caps.consola → xterm.js (#terminal-xterm, _consola);
  varios → comandos con salida en directo (command_progress) y «Parar». Las
  teclas van en consola_orden de una en una, esperando el acuse (los eventos se
  atienden en hilos y se desordenarían). Esc es de la consola, no cierra.
  Modal de Configuración: TODO con las clases comunes (.settings-section, h4 con
  icono, .settings-hint 0.74rem, .settings-row 0.82rem, .settings-btn); nada de
  estilos sueltos o la sección nueva desentona (pasó con «Orden de los alumnos»).
  lucide ignora size=: el tamaño de los iconos se fija por CSS (svg {width}).
  CHAT: UNA VENTANA POR ALUMNO (_chatWins {clave: ventana}, creada desde
  <template id="chat-tpl"> por _crearVentanaChat): varias a la vez, no modales
  (z 900+, la activa encima, por encima de la vista en directo). Se arrastran
  por la cabecera (la cabecera nunca sale de la pantalla), se redimensionan
  por cualquier borde (.chat-rz n/s/e/w/ne/nw/se/sw, mín. 300×300) y se
  minimizan (botón, doble clic en la cabecera o Esc) a pestañas centradas
  abajo (#chat-dock, con los no leídos). Nada de ids dentro de la plantilla:
  todo va por clases y data-a/data-fmt. Se abre con «Más → Abrir chat» o el
  globo de no leídos de la tarjeta (.chat-badge). Editor contenteditable:
  negrita/cursiva/listas/enlace y EMOJIS (EMOJIS + _selectorEmojis, la misma
  lista que ui/comun.js: test_ui_html.py lo comprueba; un mensaje solo de
  emojis se pinta grande, .solo-emoji). SIN botones de código ni de consola
  (el usuario los quitó; un <pre> pegado se limpia con _limpiarHtmlChat). Adjuntos (botón, arrastrar o pegar) hasta 10 MB. Las teclas
  del panel de chat hacen stopPropagation (no son atajos ni van al alumno).
  PIZARRA: dock flotante #pz-dock (herramientas _PZ_TOOLS con atajo de una
  letra: M ratón, P pincel, H rotulador, L línea, A flecha, R rect, E elipse,
  T texto, X láser; colores, 3 grosores, deshacer Ctrl+Z, Supr borra). Modelo
  _pzItems en coordenadas NORMALIZADAS (0..1): el lienzo local se redibuja al
  redimensionar y el alumno escala a su ventana. Eventos: overlay_draw {id, n:
  [x0,y0,x1,y1], alpha, x0..y1 px para clientes antiguos}, overlay_shape {id,
  shape, n}, overlay_text {id, n:[x,y], text}, overlay_laser {n}, overlay_undo
  {id}, overlay_clear. Dibujando, el teclado es de la pizarra; con el campo de
  texto abierto, las teclas van a él (foco SÍNCRONO: con setTimeout las
  primeras letras se tomaban como atajos).
  CONTROL REMOTO: cada evento lleva q (secuencia); el cliente descarta los
  mousemove con q menor que el último evento ejecutado (el canal del ratón no
  tiene orden: un movimiento atrasado movía el cursor con el botón pulsado).
  Con un botón pulsado los movimientos van por el canal fiable; el mouseup se
  escucha en window (soltar fuera de la imagen) y _soltarBotones() al cerrar o
  perder el foco. Rueda acumulada (_ruedaAcum: los touchpads daban 0 pasos).
  En modo control Esc va al alumno; dos Esc (< 0,6 s) cierran la vista.
  Coordenadas: _traducirCoords devuelve x,y (px del alumno) y nx,ny (0..1,
  calculadas con la relación de aspecto INTRÍNSECA del vídeo/imagen visible en
  _areaContenido, no con screen_info). El cliente usa nx/ny si vienen.
  Adjuntos en mensajes: _composeFiles [], _addFiles(), _renderFileList().
  IMPORTANTE: declarar `let _composeFiles` antes de cualquier código
  que pueda lanzar excepciones (riesgo de TDZ en JS).

client.py ──────────────────────────────────────────────────────────
  Socket.IO client + captura screen_capture + Tkinter (ventanas flotantes)
  Hilo daemon unificado `bucle_capturas`: screenshots normales (~1 s);
  frames JPEG HD solo cuando _en_observacion y NOT _webrtc_activo.
  Control remoto: en Wayland ydotool (_YDO_CMD, mapa _YDO_KEY_MAP con
  códigos del kernel); en X11 xdotool (preferido) → pynput (fallback).
  Ratón absoluto en Wayland (_procesar_pointer_vigia): KWin reparte el eje
  0..32767 de uinput por TODO el escritorio, pero PipeWire captura UN monitor:
  _mapa_abs = (zona del monitor capturado, caja del escritorio) sitúa la
  fracción dentro de la caja. La zona sale del portal (position/size del
  stream → PipeWireBackend.zona_logica()) o, si no la da, del monitor con la
  misma relación de aspecto; se recalcula en viewer_start (máx. cada 10 s).
  Con un solo monitor no hay mapa (directo).
  _VentanaChat: chat con el profesor en Tk, RESPALDO de ui/chat.html. Enter
  envía, Mayús+Enter salto. Adjuntos del profesor
  a ~/Descargas (_guardar_adjunto). _render_html_mensaje(txt, html, prefijo):
  el prefijo separa los tags de cada mensaje en el mismo Text; <pre> sale con
  estilo consola (tag vigia_consola).
  Auto-instala sus dependencias pip al arrancar si faltan.
  _VentanaMensaje: muestra texto enriquecido + archivos adjuntos recibidos.
    Los adjuntos (base64) se guardan en ~/Descargas y se abren con xdg-open.
  Pantalla del profesor por vídeo: hilo `vigia-stream` (_bucle_stream_profesor)
    descodifica los trozos H.264/VP8 con PyAV y escala con swscale al tamaño de
    la ventana (_prof_destino) antes de pasar la PIL.Image a Tk. Si se pierde
    un trozo (cola llena) se marca _stream_perdido y se espera al siguiente
    fotograma clave en vez de pintar basura. El alumno anuncia en `register`
    caps={'vstream': _AV_OK} y el panel solo usa esta vía si TODOS pueden.
  Las miniaturas usan grab_shared(cap, max_age=…): si WebRTC acaba de
  capturar un frame se reaprovecha (ni doble captura ni pelea por el
  appsink de PipeWire) y se escalan con BILINEAR+reducing_gap, no LANCZOS.
  WebRTC (opcional, requiere python3-aiortc):
    - Hilo asyncio dedicado (_asyncio_runner / _webrtc_loop).
    - ScreenStreamTrack: captura vía screen_capture en un executor propio de
      1 hilo. Vía rápida: .grab_raw() (PipeWire/mss) entrega BGRx crudo y
      swscale hace escala+conversión a yuv420p en UN paso SIMD
      (frame.reformat con FAST_BILINEAR); el encoder VP8 recibe yuv420p y no
      reconvierte.
    - PTS por RELOJ REAL (no por contador de frames). Con el contador, un
      equipo que solo daba 15 de los 30 fps pedidos marcaba cada frame con el
      doble de duración: el navegador lo reproducía a cámara lenta y el
      retardo del control remoto crecía sin parar.
    - Resolución ADAPTATIVA (_ESCALONES 1920→1600→1280→1024→800). Se mide el
      intervalo real entre llamadas a recv() (captura+escala+codificación) y
      se baja un escalón si no se llega al objetivo. Del intervalo se DESCUENTA
      el tiempo de captura (_t_grab): PipeWire bloquea hasta que la pantalla
      cambia (pantalla quieta = keepalive de 1 fps) y medirlo hacía oscilar
      la resolución sin motivo; bajar solo abarata escalado + codificación. Si bajar NO mejora el
      ritmo (cuello de botella en la captura, p. ej. spectacle), se vuelve al
      escalón anterior y se congela la adaptación (60 s, duplicándose).
    - Topes de bitrate de aiortc elevados de 1.5 a 8 Mbps al importar. OJO: el
      módulo es `aiortc.codecs.vpx` (NO `vp8`, que no existe en aiortc ≥1.x);
      con el nombre equivocado el parche se perdía en silencio y el vídeo
      seguía capado a 1.5 Mbps = borroso a 1080p.
    - number_of_threads() de aiortc se sustituye para que libvpx use todos los
      núcleos (el reparto original dejaba 1080p con 2 hilos en un PC de 4).
    - H.264 EN VEZ DE VP8 (WEBRTC_H264): _preferir_h264(pc) llama a
      setCodecPreferences ANTES de setRemoteDescription — si no, aiortc respeta
      el orden del navegador, que pone VP8 primero. Además _H264EncoderRapido
      sustituye a aiortc.codecs.H264Encoder porque el original crea x264 SIN
      preset (= «medium», codificación offline) y con level 3.1 fijo: con
      preset ultrafast + tune zerolatency + multihilo, 1080p de escritorio baja
      de ~9 ms/frame (VP8) a ~3 ms. Solo se activa si libx264 existe de verdad
      en el libavcodec del equipo; si no, VP8 (nunca vídeo negro). VP8 va al
      final de las preferencias, así que un Chromium sin H.264 sigue conectando.
    - aiortc 1.18 cambió la API de los encoders (encode(…, config=…), sin
      target_bitrate): profile_encoder (streaming.py), _Vp8EncoderNitido y
      _H264EncoderRapido aceptan las dos. Si el vídeo cae a JPEG tras subir de
      versión, el error solo sale en el registro de aiortc («RTCRtpsender …
      Traceback»); lo detecta test_streaming_browser.py.
    - NITIDEZ (imagen «borrosa a ratos»): aiortc rehacía el códec cada vez que
      el REMB de Chrome variaba >10 % (fotograma clave + control de tasa desde
      cero; las zonas quietas se quedaban borrosas) y usaba tasa media/CBR.
      Ahora H.264 va en CRF (_crf_para: 18/23/25 según perfil) y VP8 (aiortc
      sobre PyAV) en calidad constrained sin filtro de ruido, ambos con tope
      VBV = max(REMB, ½ perfil) y búfer de 2 s. _Recreacion solo rehace el
      códec si cambian tamaño/fps/perfil o el tope ×1.5 (máx. cada 5 s).
      Medido con texto 1080p: tras un cambio, +5 frames 49-53 dB (antes 29-38)
      a 3 Mbps; solo el frame exacto del cambio sale algo más suave.
    - _procesar_offer: crea RTCPeerConnection, añade track, gestiona
      DataChannel entrante (llama a on_do_input con los mensajes JSON).
    - _webrtc_activo = True cuando ICE conecta; suprime envío JPEG.
    - _cerrar_webrtc: llamado al recibir viewer_stop.

instalar.py ────────────────────────────────────────────────────────
  Instalador gráfico tkinter. Radiobuttons Servidor/Cliente.
  En modo cliente muestra campo IP (auto-detectado como X.X.X.2).
  scrolledtext para output en tiempo real del script bash.
  Logo: logo2.png subsample(5,5) → ~153×153 px sin Pillow.

instalar_servidor.sh ───────────────────────────────────────────────
  Instala deps de sistema (python3-flask, python3-flask-socketio,
  python3-pil, kde-spectacle) con apt y deps Python puras con pip
  (flask, flask-socketio, simple-websocket, mss). Sin eventlet.
  Crea ~/.local/share/applications/vigia-servidor.desktop con
  Exec apuntando a vigia-launcher.py.
  NO arranca con el equipo: retira el servicio systemd vigia-servidor de
  versiones anteriores; el profesor lo abre desde el menú.

instalar_cliente.sh ────────────────────────────────────────────────
  Instala deps de sistema vía apt (python3-tk, python3-pil[.imagetk],
  python3-pynput, xdotool, ydotool, kde-spectacle, python3-aiortc,
  python3-numpy — las nativas SIEMPRE por apt, nunca pip) y deps
  Python puras con pip (python-socketio[client], websocket-client, mss).
  En Wayland habilita el servicio ydotoold.
  Crea desktop entry en el menú de inicio.
  Crea ~/.config/autostart/vigia-alumno.desktop (XDG autostart).
  Arranca el cliente inmediatamente sin esperar al siguiente reinicio.

test_kwin_info.py ───────────────────────────────────────────────────
  kwin_info sin escritorio: normalización, caché, errores y una prueba de
  integración con un KWin SIMULADO en un bus privado (dbus-run-session;
  requiere python3-gi, si no se omite). El selector y el compartir ventana del
  servidor se prueban en test_streaming.py; kscreen-doctor/recorte en
  test_desktop_session.py.

test_chat.py / test_chat_browser.py / test_pizarra_browser.py / test_ui_html.py
  Chat en el servidor (test client de Flask-SocketIO) y en Chrome (playwright:
  editor, adjuntos, escapado, avisos), y pizarra + control remoto del
  panel en Chrome con un alumno sintético.

test_movil.py / test_movil_browser.py
  Vinculación, permisos y salas; y el camino entero en Chrome táctil: el QR del
  panel leído por la cámara (falsa) del lector de docs/, y el móvil manejando a
  cuatro alumnos sintéticos.

test_remote_control.py ─────────────────────────────────────────────
  Suite de tests (unittest) para el control remoto. 85 tests. Ejecutar:
    python3 test_remote_control.py
  Cubre: mapas de teclas xdotool, _procesar_input (ratón + teclado),
  backend ydotool (Wayland), teclado por uinput (vigia_input), caché de
  capturas (grab_shared), stream de vídeo del profesor (teacher_stream_*),
  detección de sesión de screen_capture,
  encolado en _input_q, traducción de coordenadas (letterbox/pillarbox),
  enrutamiento DataChannel (_enviarInput). No requiere servidor ni X11.

build_debs.sh ──────────────────────────────────────────────────────
  Script principal de empaquetado. Genera dos .deb en dist/:
  - vigia-server_1.5.2_amd64.deb  → instala en /opt/vigia-server/
      postinst: recrea el venv (--system-site-packages), instala solo lo
      que falte (wheels puros → red → aviso, nunca aborta), crea desktop
      en /usr/share/applications/ y retira el antiguo servicio systemd
      (el servidor ya NO arranca solo: se abre desde el menú).
  - vigia-client_1.5.2_all.deb   → instala en /opt/vigia-client/
      usa debconf para preguntar la IP del servidor durante la instalación.
      postinst: idem venv + deps, habilita ydotoold (Wayland), crea
      desktop + XDG autostart GLOBAL (/etc/xdg/autostart: se abre solo al
      iniciar sesión CUALQUIER usuario; los alumnos no lo abren) y arranca
      el cliente YA en TODAS las sesiones gráficas locales abiertas
      (loginctl; entorno leído de /proc de cada usuario), con registro por
      usuario en ~/.cache/vigia/cliente.log (un /tmp común fallaba para
      el segundo usuario). /usr/local/bin/vigia-client usa flock en
      $XDG_RUNTIME_DIR: una sola instancia por usuario.
      prerm: para el cliente (ruta exacta) y elimina autostart.
  REGLAS CLAVE de empaquetado (Kubuntu 26):
  - Librerías nativas (Pillow, numpy, pynput, aiortc) SIEMPRE por apt
    (Depends); jamás wheels pip (un wheel cp312 no instala en Python
    nuevo y rompía el postinst).
  - Los wheels embebidos son solo py3-none-any (se borran los binarios).
  - WebKit2GTK/chromium/spectacle/ydotool van en Recommends, no Depends,
    para que un rename de paquete no haga el .deb «no instalable».
```

## Socket.IO event flow

| Evento | Dirección | Descripción |
|---|---|---|
| `register` | cliente → servidor | Alumno se anuncia con nombre |
| `screenshot` | cliente → servidor | JPEG base64 cada ~1 s |
| `update_screenshot` | servidor → dashboard | Retransmisión del screenshot |
| `start_view` / `stop_view` | dashboard → servidor | Iniciar/parar observación remota |
| `viewer_start` / `viewer_stop` | servidor → cliente | Notificación al alumno |
| `remote_frame` | cliente → servidor | Frame HD JPEG durante observación (fallback) |
| `live_frame` | servidor → dashboard | Retransmisión del frame HD (fallback) |
| `remote_input` | dashboard → servidor → cliente | Eventos ratón/teclado (fallback Socket.IO) |
| `register_agente` / `agente_clave` / `agente_listo` | agente ↔ servidor | Presentación, clave pública y si acepta a este servidor |
| `agente_orden` | servidor → agente | Orden firmada `{m, f}`: bloqueo, apagar, abrir, escribir, tam, cerrar, ejecutar, parar |
| `consola` | servidor → cliente | Las mismas órdenes de consola, con permisos del alumno |
| `consola_abrir` / `consola_orden` | dashboard → servidor | Abrir terminal (acuse `{t, admin, aviso}`) / teclas, tamaño y cierre |
| `consola_salida` / `consola_fin` | agente/cliente → servidor → dashboard | Salida (bytes) y fin de una terminal |
| `run_command` / `cancel_command` | dashboard → servidor | Comando a varios equipos `{sids, command, cmd_id, como}` / pararlo |
| `command_partial` → `command_progress`, `command_output` → `command_result` | agente/cliente → servidor → dashboard | Salida en marcha y resultado |
| `lock_screen` / `unlock_screen` | servidor → cliente | Bloqueo de pantalla (grab X11 global) |
| `show_message` | servidor → cliente | Popup con HTML + adjuntos base64 |
| `send_message` | dashboard → servidor | Enviar mensaje a todos (title, body, attachments) |
| `send_message_to` | dashboard → servidor | Enviar mensaje a un alumno (sid, title, body, attachments) |
| `teacher_screenshot` | dashboard → servidor → clientes | Pantalla del profesor en alumnos (respaldo JPEG) |
| `teacher_stream_start` | dashboard → servidor → clientes | Empieza el vídeo del profesor (codec, w, h) |
| `teacher_stream_chunk` | dashboard → servidor → clientes | Trozo codificado `{k: clave?, d: bytes}` |
| `screens_status` | servidor → dashboard | Aviso mientras get_screens espera a Plasma |
| `update_class_settings` | dashboard → servidor | Ajustes del aula (`teacher_on_top`) |
| `class_settings` | servidor → dashboard/clientes | Difusión de los ajustes del aula |
| `update_panel_settings` | dashboard → servidor | Apariencia del panel `{theme?, size?}` (parcial) |
| `panel_settings` | servidor → dashboards | Tema y tamaño guardados (`panel.json`), no va a los alumnos |
| `update_student_order` | dashboard → servidor | Nuevo orden de las tarjetas (lista de nombres) |
| `student_order` | servidor → dashboards | Orden guardado de las tarjetas |
| `rename_student` | dashboard → servidor | Cambiar el nombre visible `{key, name}` (vacío = original) |
| `student_renamed` | servidor → dashboards | Un alumno conectado cambia de nombre `{sid, key, name}` |
| `student_aliases` | servidor → dashboards | Nombres del grupo actual `{clave: nombre}` |
| `select_student_group` | dashboard → servidor | Cargar (o crear vacío) un grupo de nombres `{name}` |
| `rename_student_group` | dashboard → servidor | Renombrar un grupo `{old, name}` |
| `delete_student_group` | dashboard → servidor | Borrar un grupo y sus nombres `{name}` |
| `student_groups` | servidor → dashboards | Grupos guardados y el actual `{groups, current}` |
| `chat_open` | dashboard → servidor → cliente | Abrir la conversación `{sid}` → `chat_history` al panel y `chat_open {messages}` al alumno |
| `chat_send` | dashboard → servidor | Mensaje del profesor `{sid, html, files}` |
| `chat_reply` | cliente → servidor | Mensaje del alumno `{text, code, files}` (el servidor lo escapa) |
| `chat_message` | servidor → dashboards/cliente | Mensaje nuevo `{sid, key, msg}` (al alumno, `{msg}`) |
| `chat_history` | servidor → dashboard | Historial de una conversación `{sid, key, messages}` |
| `chat_end` / `chat_close` | dashboard → servidor → cliente | Terminar: cierra la ventana del alumno |
| `chat_clear` | dashboard → servidor | Borrar el historial `{key}` |
| `teacher_stream_stop` | dashboard → servidor → clientes | Fin del vídeo del profesor |
| `movil_codigo` / `movil_codigo_anular` | dashboard (equipo del profesor) → servidor | Pedir o cancelar el código del QR |
| `movil_vinculado` / `moviles` | servidor → dashboard (equipo del profesor) | Dispositivo nuevo / lista de vinculados |
| `movil_desvincular` | dashboard (equipo del profesor) → servidor | Quitar un dispositivo |
| `movil_tunel` | dashboard (equipo del profesor) ↔ servidor | Abrir/cerrar el acceso desde otra red `{activo}` / su estado `{estado, url?, progreso?, error?}` |
| `movil_visible` | móvil → servidor | Pausar las miniaturas con la página oculta |
| `compartir_estado` | servidor → dashboards/móviles | Si se comparte la pantalla del profesor y desde dónde |
| `parar_compartir` / `detener_compartir` | dashboard/móvil → servidor → dashboard | Parar lo que se comparte desde otro sitio |
| `acceso_denegado` | servidor → dashboard/móvil | Sin permiso (dispositivo desvinculado) |
| `webrtc_offer` | dashboard → servidor → cliente | SDP offer para WebRTC |
| `webrtc_answer` | cliente → servidor → dashboard | SDP answer para WebRTC |
| `webrtc_ice` | bidireccional vía servidor | ICE candidates |

**Flujo de la pantalla del profesor (vía preferente, «una codificación → N envíos»):**
```
Panel (WebCodecs)  : getDisplayMedia → MediaStreamTrackProcessor → VideoEncoder
Panel → servidor   : teacher_stream_start {codec,w,h[,sids]}  +  teacher_stream_chunk {k,d}
Servidor → alumnos : los MISMOS bytes, sin recodificar ni copiar
Alumno (PyAV)      : CodecContext.decode → reformat(swscale) → PIL → Tk
```
Requisitos: navegador con WebCodecs (Chrome/Chromium) y TODOS los alumnos
destinatarios con `python3-av` (`caps.vstream`). Si falta cualquiera de las dos
cosas se usa el camino JPEG de siempre, que sigue intacto.

**Flujo WebRTC (P2P tras señalización):**
```
Dashboard → servidor → cliente : webrtc_offer (SDP)
Cliente → servidor → dashboard : webrtc_answer (SDP)
Ambos ↔ servidor ↔ ambos      : webrtc_ice (candidates)
Cliente → Dashboard            : stream vídeo H.264/VP9 (RTCPeerConnection, UDP)
Dashboard → Cliente            : eventos ratón  (RTCDataChannel 'vigia-mouse', unordered, priority:high)
Dashboard → Cliente            : eventos teclado (RTCDataChannel 'vigia-input', ordered,   priority:high)
```

## Key implementation details

- **Sin base de datos.** Todo el estado vive en los dicts `students` y `viewers` de `server.py`. Al reiniciar el servidor se pierde.
- **Imágenes como base64.** Los frames JPEG se envían como `data:image/jpeg;base64,…` por Socket.IO (máx. 8 MB). Solo se usan como fallback cuando WebRTC no está activo.
- **Pantalla del profesor en vídeo, no en JPEG.** Enviar un JPEG de 1600 px 10 veces por segundo son ~20 Mbps POR ALUMNO: con 30 equipos se come una red de gigabit entera. El panel codifica una sola vez con WebCodecs (H.264, VP8 de respaldo) y el servidor reparte los mismos bytes: ~1-2 Mbps en total y el alumno descodifica en C con PyAV (~3 ms/frame) en vez de descomprimir un JPEG enorme y reescalarlo con PIL. Se conserva el camino JPEG completo como respaldo automático.
- **WebRTC P2P.** Si `python3-aiortc` está instalado en el cliente, el stream de vídeo viaja directamente alumno→profesor por UDP (H.264 preferido, VP8 de respaldo). Los eventos de input van por dos DataChannels con `priority:'high'`: `vigia-mouse` (unordered, sin retransmisiones) para ratón y `vigia-input` (ordered, fiable) para teclado. Fallback automático a JPEG si WebRTC falla (incluido tras P2P establecido).
- **Lanzador Chrome --app.** `vigia-launcher.py` usa un perfil temporal aislado (`tempfile.mkdtemp`) para no interferir con el Chrome del usuario. `--class=vigia` hace que KDE asocie la ventana al `.desktop` y muestre el icono correcto.
- **Detección de Flask ya activo.** `vigia-launcher.py` sondea el puerto 5000 durante 1,5 s antes de arrancar Flask. Si ya corre (p.ej. `server.py` lanzado a mano), lo reutiliza y no lo mata al cerrar la ventana.
- **GPU desactivado en WebKit2GTK.** Las variables `WEBKIT_DISABLE_DMABUF_RENDERER=1`, `WEBKIT_DISABLE_COMPOSITING_MODE=1`, `LIBGL_ALWAYS_SOFTWARE=1` se fijan antes de importar GTK para evitar el deadlock con KWin/KDE que produce pantalla negra.
- **`_instalar()` en client.py** detecta si pip falta, lo instala vía `apt-get python3-pip` y hace fallback a `pip3` si `python -m pip` falla. aiortc NO se auto-instala (requiere apt por las libs nativas).
- **Tkinter en client.py** se usa solo para ventanas flotantes (pantalla del profesor, mensajes, bloqueo). Si no está disponible el cliente sigue funcionando pero sin UI.
- **Bloqueo de pantalla** usa `grab_set_global()` de Tkinter (XGrabPointer + XGrabKeyboard) para capturar todos los eventos X11.
- **Backends de control remoto:** en Wayland, ydotool (uinput) es el único que inyecta en todo el escritorio; `_procesar_input` lo usa en exclusiva si `_YDO_CMD` está definido. En X11, xdotool es el backend principal y pynput el fallback automático.
- **Captura en Wayland:** spectacle/grim escriben un PNG por frame (~0,5 s), así que la observación en vivo baja a ~1-3 fps y WebRTC se autorregula a ese ritmo. Las miniaturas de 1 s no se ven afectadas.
- **Rendimiento (dónde se va el tiempo).** Las palancas que de verdad mueven la aguja en Kubuntu 26, en orden:
  1. *Bitrate del encoder*: el parche de `MAX_BITRATE` debe apuntar a `aiortc.codecs.vpx`. Si al arrancar el cliente no aparece «Bitrate WebRTC elevado a 8 Mbps», el vídeo irá capado a 1.5 Mbps (borroso a 1080p).
  2. *PTS por reloj real* en `ScreenStreamTrack.recv()`: cualquier vuelta a un contador de frames reintroduce el retardo creciente del control remoto.
  3. *Hilos de libvpx*: sin el parche de `number_of_threads`, 1080p usa 2 hilos en un PC de 4 núcleos.
  4. *Capturar una sola vez*: miniaturas y WebRTC comparten frame con `max_age`; capturar dos veces satura el appsink de PipeWire (max-buffers=1) y el compositor.
  5. *No reenviar lo que no cambia*: la pantalla compartida del profesor omite los frames idénticos (dashboard y servidor).
  6. *Teclado sin fork*: con el demonio `vigia-input` nuevo las teclas van por uinput; con uno antiguo, cada pulsación cuesta un proceso ydotool.
- **Tamaño de la vista en vivo:** `<img>` y `<video>` usan `width:100%;height:100%;object-fit:contain` (NO `max-width/max-height`: con eso se pintaban a su tamaño intrínseco y la vista encogía/crecía cada vez que la resolución adaptativa del alumno cambiaba de escalón). `_traducirCoords`/`_canvasCoords` descuentan las bandas negras con la relación de aspecto de `screen_info`.
- **Teclado español en Wayland:** uinput/ydotool inyectan códigos físicos y `ydotool type` asume teclado US («/» salía como «-»). `client.py` traduce cada carácter con `_LAYOUT_ES` (Shift, AltGr y teclas muertas ´ ¨ ` ^) y lo inyecta por el demonio `vigia-input` o `ydotool key`; `ydotool type` solo queda para caracteres que no existen en el teclado español.
- **Adjuntos en mensajes:** el dashboard codifica los archivos en base64 (límite 10 MB total) y los envía junto al mensaje. El cliente los decodifica y guarda en `~/Descargas`, con botón para abrir cada uno con `xdg-open`.
- **IP por defecto del cliente:** `instalar_cliente.sh` auto-detecta la IP local con `ip route get 1.1.1.1` y sustituye el último octeto por `.2` para apuntar al servidor por convención.
- **Logotipo.** `img/logo.svg` es el original; `python3 img/generar.py` crea los PNG y el ICO (también los de docs/). No editar esos a mano.
- **Web App Manifest.** `server.py` sirve `/manifest.json` con iconos `icon-192.png` e `icon-512.png` para que Chrome muestre el icono de VIGIA en lugar del icono genérico de Chrome en modo `--app`.
- **instalar.sh / instalar.py:** lanzador bash + GUI tkinter que permite elegir servidor/cliente. Usa `PhotoImage.subsample(5,5)` para escalar el logo sin Pillow.

## Dependencies

| Componente | Python (pip, solo puros) | Sistema (apt) |
|---|---|---|
| Servidor | `flask flask-socketio simple-websocket mss` | `python3-flask python3-flask-socketio python3-pil python3-cryptography` |
| Cliente | `python-socketio[client] websocket-client mss` | `python3-tk python3-pil python3-pil.imagetk python3-pynput python3-cryptography xdotool` |
| Cliente (WebRTC + vídeo del profesor) | — | `python3-aiortc python3-av python3-numpy` |
| Cliente (Wayland) | — | `ydotool` + `kde-spectacle`/`grim`/`gnome-screenshot` |
| Ventana nativa fallback (profesor) | — | `python3-gi gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0 libgtk-3-0` |
| Cliente Windows (.exe) | `requirements_windows.txt`: además `numpy av aiortc` (wheels binarios de Windows: FFmpeg con libx264 y libvpx) | — |

En Windows el cliente lleva WebRTC (H.264, como en Linux) y la pantalla del
profesor como vídeo: `build_windows.bat` empaqueta `--collect-all aiortc aioice
av pylibsrtp google_crc32c` (+numpy). Sin esos `--collect-all` aiortc carga sus
códecs con importlib y PyInstaller no los ve → el .exe cae a JPEG sin avisar.
Comprobación: en `%APPDATA%\vigia\client.log` debe salir «Encoder H.264 (x264
ultrafast) preferido» (el log va con búfer: cerrar el cliente sin /F).

Regla general: **cualquier librería con extensión nativa va por apt**; pip solo
para paquetes Python puros (sus wheels `py3-none-any` valen en cualquier Python).

## Packaging

```bash
bash build_debs.sh   # genera dist/vigia-server_1.5.2_amd64.deb y vigia-client_1.5.2_all.deb

# Instalar
sudo apt install ./dist/vigia-server_1.5.2_amd64.deb
sudo apt install ./dist/vigia-client_1.5.2_all.deb

# Desinstalar
sudo dpkg -r vigia-server
sudo dpkg -r vigia-client
```

El servidor se instala en `/opt/vigia-server/`. El cliente en `/opt/vigia-client/`.
`postinst` del servidor crea el desktop entry y retira el antiguo servicio systemd (el servidor no arranca automáticamente).
`postinst` del cliente usa debconf para preguntar la IP, crea autostart XDG y arranca el cliente.
`prerm` del servidor para y deshabilita el servicio systemd.
`prerm` del cliente mata el proceso y elimina el autostart.

## REGLA OBLIGATORIA: regenerar los .deb tras cada cambio

**Cada vez que se modifique cualquier archivo del proyecto, es OBLIGATORIO regenerar los paquetes `.deb` afectados en `./dist/` ejecutando:**

```bash
bash build_debs.sh
```

Esto garantiza que `dist/vigia-server_1.5.2_amd64.deb` y `dist/vigia-client_1.5.2_all.deb` estén siempre sincronizados con el código fuente.

### Qué cambios afectan a qué paquete

| Archivo/componente modificado | Paquete a regenerar |
|---|---|
| `server.py`, `movil.py`, `tunel.py`, `vigia-launcher.py`, `templates/`, `static/`, `instalar_servidor.sh`, `img/` | `vigia-server_1.5.2_amd64.deb` |
| `client.py`, `vigia_agente.py`, `vigia_terminal.py`, `vigia_bloqueo_win.py`, `vigia_overlay.py`, `vigia_input.py`, `vigia_ui.py`, `ui/`, `instalar_cliente.sh` | `vigia-client_1.5.2_all.deb` |
| `platform_utils.py`, `vigia_firma.py`, `screen_capture.py`, `kwin_info.py`, `pipewire_capture.py` o cualquier cambio global | **Ambos** paquetes |

> Nunca entregar ni documentar un cambio sin haber ejecutado `bash build_debs.sh` y verificado que los `.deb` de `dist/` se han actualizado correctamente.
