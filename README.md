# VIGIA
### Vigilancia e Integración para la Gestión Inteligente de Aulas

<div align="center">
  <img src="img/logo2.png" alt="VIGIA Logo" width="100">
</div>

> Software de monitoreo de aula en tiempo real. El profesor ve, controla y gestiona todos los equipos del aula desde una sola ventana.

---

## Descargas

> **Red del aula.** El panel solo se abre en el equipo del profesor y en los móviles vinculados con el código QR. La conexión va sin cifrar (HTTP) y los clientes no comprueban la identidad del servidor: usa VIGIA en la red del aula y no abras su puerto en el router. Para entrar desde fuera, usa el [acceso desde cualquier red](#desde-otra-red).

<div align="center">

### Windows

[![Descargar Servidor Windows](https://img.shields.io/badge/⬇%20Servidor%20Windows-vigia--server--setup.exe-0078D4?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/arnauj/vigia/releases/download/v1.5.2/vigia-server-setup.exe)
&nbsp;&nbsp;
[![Descargar Cliente Windows](https://img.shields.io/badge/⬇%20Cliente%20Windows-vigia--client--setup.exe-0078D4?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/arnauj/vigia/releases/download/v1.5.2/vigia-client-setup.exe)

### Linux (Debian / Ubuntu / Kubuntu)

[![Descargar Servidor Linux](https://img.shields.io/badge/⬇%20Servidor%20Linux-vigia--server__1.5.2__amd64.deb-E95420?style=for-the-badge&logo=debian&logoColor=white)](https://github.com/arnauj/vigia/raw/master/dist/vigia-server_1.5.2_amd64.deb)
&nbsp;&nbsp;
[![Descargar Cliente Linux](https://img.shields.io/badge/⬇%20Cliente%20Linux-vigia--client__1.5.2__all.deb-E95420?style=for-the-badge&logo=debian&logoColor=white)](https://github.com/arnauj/vigia/raw/master/dist/vigia-client_1.5.2_all.deb)

</div>

<div align="center">

| | Servidor (profesor) | Cliente (alumno) |
|:---:|:---:|:---:|
| **Windows** | [vigia-server-setup.exe](https://github.com/arnauj/vigia/releases/download/v1.5.2/vigia-server-setup.exe) | [vigia-client-setup.exe](https://github.com/arnauj/vigia/releases/download/v1.5.2/vigia-client-setup.exe) |
| **Linux .deb** | [vigia-server_1.5.2_amd64.deb](https://github.com/arnauj/vigia/raw/master/dist/vigia-server_1.5.2_amd64.deb) | [vigia-client_1.5.2_all.deb](https://github.com/arnauj/vigia/raw/master/dist/vigia-client_1.5.2_all.deb) |

</div>

---

## Novedades de la versión 1.5.2

- **Corregido:** desinstalar el servidor en Linux fallaba con «postrm … exit status 1». Si te ha pasado, instala esta versión encima y ya podrás quitarla.
- Instrucciones de instalación en Linux que evitan el aviso final de `apt` sobre el usuario `_apt`.

## Novedades de la versión 1.5.1

- **Logotipo nuevo**, plano y en tonos pastel, con el ojo en el centro: en el menú, la barra de tareas, el panel, el móvil y los instaladores.

## Novedades de la versión 1.5.0

> **Actualiza también los equipos de los alumnos**: el bloqueo reforzado y la consola de administrador están en el cliente.

- **Bloqueo que el alumno no puede quitar.** Lo sostiene un servicio de administrador (`vigia-agente`), no el programa del alumno: sigue puesto aunque cierre VIGIA, enchufe otro teclado, desconecte la red o entre con otro usuario. En Windows cubre todos los monitores y anula Alt+Tab, la tecla Windows y el administrador de tareas.
- **Consola de administrador.** La terminal de un equipo es ahora interactiva de verdad (root en Linux, PowerShell como SYSTEM en Windows): `apt`, `nano`, `htop`, `sudo`, contraseñas, Ctrl+C, colores… sin límite de tiempo y sin molestar al alumno. Con **Administrador / Alumno** eliges los permisos; con «Alumno» puedes abrirle programas en su escritorio. Los comandos a varios equipos muestran la salida según llega y se pueden parar.
- **Configuración por pestañas**: General, Imagen y red, Alumnos y Móvil.
- **Tamaño de las pantallas con un deslizador**, en lugar de S/M/L.
- **Más seguridad:** los alumnos solo obedecen las órdenes de administrador firmadas por el primer servidor que ven, y se retira el `sudo` sin contraseña que se daba a su cuenta.

En Linux, la clave que firma esas órdenes la pueden leer todas las cuentas del equipo del profesor: no dejes que los alumnos inicien sesión en él.

Límites que conviene conocer: apagar el equipo con el botón quita el bloqueo hasta que vuelve a conectarse con VIGIA (se bloquea de nuevo al iniciar sesión). Si el equipo del profesor deja de funcionar con alumnos bloqueados, vuelve a abrir VIGIA o reinícialos. Si **reinstalas el sistema del equipo del profesor** o usas otro, reinstala el cliente en los alumnos para vincularlos, o conserva una copia de `/etc/vigia/servidor.key` (en Windows, `%ProgramData%\vigia\servidor.key`).

## Novedades de la versión 1.4.0

- **El móvil ya no tiene que estar en la misma red.** Activa **Configuración → Control desde el móvil → Acceso desde cualquier red** y lee el código con 4G/5G o desde otra Wi-Fi. No hace falta cuenta ni abrir puertos en el router. [Cómo funciona](#desde-otra-red).

## Novedades de la versión 1.3.0

- **Control desde el móvil.** En **Configuración → Control desde el móvil** aparece un código QR. Léelo con la app [arnauj.github.io/vigia](https://arnauj.github.io/vigia/) o con la cámara del teléfono para ver las pantallas, chatear, bloquear, enviar mensajes y comandos, compartir la pantalla del profesor y manejar los equipos con el dedo. [Cómo se usa](#control-desde-el-móvil).
- **Panel protegido.** Antes, cualquier equipo de la red podía abrir `http://IP:5000` y usar el panel. Ahora solo funciona en el equipo del profesor y en los dispositivos vinculados. Para abrirlo en otro ordenador, vincúlalo con el código.
- **Sin Internet.** El panel lleva dentro sus librerías y tipografías: abre antes y funciona en un aula sin conexión.
- **Menos tráfico.** Las miniaturas que no cambian no se reenvían, y los avisos entre alumnos y panel llegan solo a quien los necesita.
- **Vídeo en directo con aiortc 1.18.** Con esa versión la vista en directo pasaba a imágenes JPEG sin avisar. Actualiza también los clientes.

## Novedades de la versión 1.2.9

- El láser sigue el ratón sin pulsar. La pizarra separa el rastro de los trazos y el escritorio compartido ajusta la pausa al tiempo de captura.

## Novedades de la versión 1.2.8

- **Puntero** activa a la vez el aro y las ondas de clic sobre la pantalla compartida. Puedes seguir usando la aplicación del profesor. Para desactivarlo, pulsa de nuevo **Puntero** o **Esc** en el panel.
- En KDE Wayland, VIGIA utiliza el efecto de clics de KWin durante la sesión y al terminar restaura el estado anterior. Si el navegador no identifica la zona compartida, por ejemplo una pestaña aislada, el panel avisa y mantiene la transmisión.

## Novedades de la versión 1.2.7

- **Puntero** con bordes suavizados y una onda que marca dónde hace clic el profesor.
- **Texto en control remoto**. Ctrl+C y Ctrl+X copian y cortan la selección del alumno. Ctrl+V pega texto del profesor en la aplicación remota. Con Ctrl+Mayús+C puedes revisar el portapapeles del alumno, copiarlo o editar el texto y enviarlo. Si el navegador no permite la copia automática, usa el cuadro de texto. Admite hasta 500 000 caracteres de texto plano.
- Actualiza el servidor y los clientes para utilizar ambas mejoras.

## Novedades de la versión 1.2.6

- **Puntero al compartir pantalla**. Pulsa **Puntero** en la barra de directo para que los alumnos vean un aro rojo alrededor del cursor. Vuelve a pulsar el botón o usa **Esc** en el panel para quitarlo. Actualiza también los clientes.
- **Pizarra**. La goma (**G**) permite borrar por zonas con tres grosores. **Ctrl+Z** deshace la última pasada.
- **Configuración** ocupa toda la ventana. El panel comprueba cada hora si hay una versión estable nueva en GitHub y muestra un enlace de descarga.

## Novedades de la versión 1.2.5

- **Ver y controlar** conserva el JPEG hasta que se presenta el primer fotograma WebRTC en navegadores compatibles y recupera el JPEG si el vídeo se detiene.
- **Ratón** conserva la última posición de cada ráfaga y libera los botones al cerrar la sesión.
- **Alta calidad** conserva más detalle en texto de color mediante JPEG 4:4:4 y mejora el escalado WebRTC. El perfil permite hasta 1920 píxeles de ancho y 60 fps por WebRTC. La resolución y la fluidez dependen del equipo y de la red.
- **Windows** incluye el lanzador en la compilación automática. Antes de publicar se comprueban el registro del alumno y la recepción de una captura con los ejecutables empaquetados.

## Novedades de la versión 1.2.4

- **Varios chats a la vez** — abrir el chat de otro alumno ya no cierra el anterior: cada conversación tiene su propia ventana, que se puede **arrastrar** por la cabecera, **redimensionar** desde cualquier borde y **minimizar** (botón, doble clic en la cabecera o Esc) a una pestaña en la parte inferior que muestra los mensajes sin leer.
- **Emojis en el chat** — selector de emojis por categorías en el panel y en la ventana del alumno; un mensaje que solo tiene emojis se ve en grande.
- **Chat del alumno** — su ventana se puede redimensionar y minimizar; minimizada, un mensaje nuevo del profesor la hace parpadear en la barra de tareas en vez de abrirla de golpe.

## Novedades de la versión 1.2.3

- **Ventanas del alumno renovadas** — los mensajes, el chat y la pantalla de bloqueo del alumno se muestran ahora en HTML con el mismo diseño que el panel del profesor (tema oscuro, acento lima, misma tipografía e iconos). Los **mensajes del profesor llegan con su formato completo** (negritas, listas, enlaces, bloques de código) y con los adjuntos como botones que abren el archivo. Si el equipo no tiene WebKit2GTK (o en Windows), se usan ventanas clásicas con el mismo estilo.
- **Chat más sencillo** — se quitan los botones de código y de consola: el chat queda con texto enriquecido, enlaces y archivos adjuntos.

## Novedades de la versión 1.2.2

- **Chat con cada alumno** — desde «Más → Abrir chat» en la tarjeta se abre una conversación en una ventana flotante (se puede seguir usando el panel, incluso durante el control remoto). Admite texto enriquecido y **archivos adjuntos** (hasta 10 MB, con botón, arrastrando o pegando). El alumno responde desde su propia ventana con texto o archivos; si escribe con el chat cerrado, su tarjeta muestra un aviso de mensajes nuevos. El historial se conserva aunque el alumno se reconecte.
- **Pizarra renovada** — barra de herramientas lateral con pincel, rotulador translúcido, línea, flecha, rectángulo, elipse, texto (se escribe donde se hace clic) y **puntero láser** que se desvanece. Colores rápidos, tres grosores, deshacer y borrar todo, con atajos de teclado (M ratón, P, H, L, A, R, E, T, X, Ctrl+Z, Supr). Los dibujos se adaptan al tamaño real de la pantalla del alumno.
- **Control remoto más preciso** — el cursor del alumno queda exactamente donde apunta el profesor (también en equipos Wayland con varias pantallas o con proyector), sin arrastres involuntarios al hacer clic, sin botones que se quedan pulsados al soltar fuera de la imagen, y con desplazamiento correcto desde el touchpad.
- **Esc para el alumno** — en control remoto la tecla Esc se envía al equipo del alumno (para cerrar sus diálogos y menús); para salir de la vista se pulsa **Esc dos veces**.

> Para actualizar hay que instalar los **dos** paquetes: el servidor en el equipo del profesor y el cliente en cada alumno (el chat, la pizarra, el ratón preciso y las ventanas nuevas necesitan el cliente nuevo).
>
> Los instaladores de Windows actualizados se distribuyen en [GitHub Releases](https://github.com/arnauj/vigia/releases). Las copias de `dist/installers` en el repositorio corresponden a la versión 1.5.2.

## ¿Qué es VIGIA?

VIGIA es una herramienta para profesores que permite **ver y controlar en tiempo real las pantallas de todos los alumnos del aula** desde un único panel. Sin servidores externos, sin internet, sin configuración compleja. Funciona completamente dentro de la red local del aula.

```
  Alumno 1 ──┐
  Alumno 2 ──┼──►  Servidor VIGIA (equipo del profesor)  ──►  Panel nativo
  Alumno 3 ──┘          Flask + Socket.IO + WebRTC               Chrome --app
  Alumno N ──┘                                                  GTK / WebKit
```

---

## Funcionalidades

### Monitoreo

- **Cuadrícula en tiempo real** — el panel muestra una miniatura actualizada de la pantalla de cada alumno conectado. Las miniaturas se refrescan automáticamente.
- **Nombre e IP de cada alumno** — cada tarjeta muestra el nombre con el que se registró el cliente y su dirección IP en la red local.
- **Estado de conexión** — los alumnos desconectados desaparecen automáticamente del panel.

### Observación y control remoto

- **Modo solo ver** — amplía la pantalla de un alumno concreto a pantalla completa en el panel del profesor, con calidad alta.
- **Modo control remoto** — el profesor toma el control total del ratón y el teclado del equipo del alumno directamente desde su propio escritorio.
- **WebRTC P2P** — cuando `python3-aiortc` está instalado en el cliente, el stream de vídeo viaja directamente por UDP (H.264, con VP8 de respaldo) con latencia menor a 150 ms en LAN. Los eventos de ratón van por un DataChannel sin orden (máxima velocidad) y los de teclado por un canal fiable y en orden.
- **Fallback automático a JPEG** — si WebRTC no está disponible o falla (incluso tras haberse establecido), el sistema vuelve automáticamente a transmisión JPEG vía Socket.IO sin interrumpir la sesión.
- **Indicador de transporte** — un badge en el visor muestra en todo momento si el stream activo es **WebRTC P2P** (verde) o **JPEG** (gris).
- **Pizarra sobre la pantalla del alumno** — durante el control remoto, el botón **Pizarra** abre una barra de herramientas para dibujar, escribir, marcar con formas y señalar con un puntero láser directamente sobre la pantalla del alumno.
- **Terminal remota** — consola interactiva de administrador (root o SYSTEM) o con la cuenta del alumno, y comandos a varios equipos a la vez.

### Gestión del aula

- **Bloqueo de pantalla** — bloquea teclado y ratón del alumno con un velo a pantalla completa en todos sus monitores (en Wayland, el servicio `vigia-input` bloquea los dispositivos físicos). El alumno no puede usar su equipo hasta que el profesor lo desbloquea; si el cliente se cae, el equipo se desbloquea solo.
- **Chat con los alumnos** — una conversación por alumno, con **varias ventanas abiertas a la vez** que se pueden arrastrar, redimensionar desde cualquier borde y minimizar a pestañas con los mensajes sin leer. Texto enriquecido, enlaces, **emojis** y archivos en ambos sentidos. El historial se conserva aunque el alumno se reconecte, y si escribe con su chat cerrado la tarjeta muestra un aviso.
- **Mensajes emergentes** — envía mensajes de texto enriquecido a un alumno concreto o a toda la clase. El alumno los recibe con su formato completo (negritas, listas, enlaces, código) en una ventana con el mismo diseño que el panel.
- **Ventanas del alumno con el diseño del panel** — mensajes, chat y bloqueo se muestran en HTML (GTK + WebKit2GTK) con el mismo tema oscuro, acento lima, tipografía e iconos que el panel del profesor. Sin WebKit2GTK (o en Windows) se usan ventanas clásicas con el mismo estilo.
- **Adjuntos en mensajes** — los mensajes pueden incluir archivos adjuntos (límite 10 MB total). Los adjuntos se guardan automáticamente en `~/Descargas` del alumno y se pueden abrir con un solo clic.
- **Pantalla del profesor en alumnos** — comparte la pantalla del profesor en todos los equipos del aula simultáneamente, útil para explicaciones o demostraciones. Se envía como vídeo comprimido (H.264/VP8): el panel codifica una sola vez y el servidor reparte los mismos datos, así que la red del aula soporta 30 equipos sin despeinarse. Si el navegador o algún alumno no lo admiten, se usa automáticamente el envío por imágenes JPEG de siempre.
- **Envío a uno o a todos** — cualquier acción (mensaje, bloqueo, pantalla del profesor) puede dirigirse a un alumno específico o lanzarse a todos a la vez.

En el panel local de **KDE/Wayland**, **Compartir mi pantalla** abre el selector
de VIGIA: pulsa **Pantalla completa** (con varios monitores, todos a la vez),
**Monitor 1**, **Monitor 2**… o una de las **Ventanas** abiertas para iniciar el
envío. Al compartir una ventana se trae al frente: se recorta de la captura del
escritorio, así que lo que se ponga encima también se verá. Esta
captura usa Spectacle y evita el diálogo Chrome/KDE cuyo botón **Compartir** puede
quedar deshabilitado. Envía imágenes JPEG (la fluidez depende de Spectacle).
**Pestaña o ventana del navegador…** permite abrir el selector del navegador si
necesitas compartir solo ese contenido. En X11, Windows y paneles abiertos desde
otro equipo se mantiene la selección del navegador.

Si al actualizar sigue apareciendo el selector bloqueado de Chrome, **solo hace
falta actualizar el servidor**, no los clientes. Cierra la ventana de VIGIA,
reinstala el nuevo paquete con `sudo apt install --reinstall ./vigia-server_1.5.2_amd64.deb`
y vuelve a abrir **VIGIA Servidor**. El instalador detiene el servicio y también
las instancias de `/opt/vigia-server/server.py` abiertas por un lanzador anterior,
y comprueba que la versión nueva responde antes de anunciar que está activo. También puedes abrir `http://localhost:5000/?capture=server`
en el equipo del profesor para elegir explícitamente la captura directa.

El panel muestra la versión en el título y se puede comprobar el proceso activo
con `curl http://localhost:5000/api/version`. Debe devolver
`{"app":"vigia-server","version":"1.5.2"}`. El lanzador ya no reutiliza
un puerto ocupado sin verificar la versión del servidor. Si sigue apareciendo
el error antiguo con «sesión unknown» y el consejo de instalación duplicado,
el proceso que responde todavía tiene el código anterior.

El `.deb` instala como dependencias **Spectacle, Qt Wayland, las herramientas de
configuración de KDE y su portal de escritorio**. Incluye el wheel portable de
**mss** para X11; la compilación falla si falta ese wheel. Instálalo con `apt
install` (no solo `dpkg -i`) para resolver también las dependencias del sistema.

El servidor recupera `DISPLAY`, `WAYLAND_DISPLAY`, `XAUTHORITY` y el bus de la
sesión del mismo usuario al solicitar una captura. Así puede compartir aunque
systemd lo haya arrancado antes del inicio de sesión. Si aún no hay escritorio
abierto, muestra un mensaje específico en lugar de intentar herramientas que
fallan por falta de conexión gráfica.

Si KDE muestra **«Tipo de composición no permitido»** al grabar, KWin no está
usando un compositor OpenGL compatible. Cambiar los clientes de VIGIA no lo
resuelve y las capturas directas de Spectacle también pueden fallar. Hay que
revisar la composición del equipo del profesor. **El instalador detecta
automáticamente `KWIN_COMPOSE=Q` o `Backend=QPainter`**, prepara la excepción del
servicio de KWin y selecciona OpenGL. Reconoce también al usuario que instala
desde Discover/PackageKit. El lanzador repite la comprobación para instalaciones
realizadas sin sesión gráfica activa. Si se aplica la corrección, **guarda el
trabajo y reinicia el equipo**: el instalador no cierra la sesión actual.

Si QPainter se debe a un fallo del controlador y no a una configuración forzada,
hay que revisar el arranque de OpenGL. Para recoger los datos:

```bash
qdbus6 org.kde.KWin /KWin org.kde.KWin.supportInformation
lspci -nnk | grep -A3 -E 'VGA|3D|Display'
```

El requisito de OpenGL se comprueba en el
[código de captura de KWin](https://github.com/KDE/kwin/blob/Plasma/6.6/src/plugins/screencast/screencastmanager.cpp).

Si `printenv KWIN_COMPOSE` devuelve **`Q`**, la sesión está forzando QPainter,
aunque el controlador NVIDIA esté instalado. En una sesión de Plasma iniciada
por `plasma-kwin_wayland.service`, se puede impedir que KWin herede esa variable
sin cambiar el resto del entorno. El instalador automatiza los siguientes pasos;
para aplicarlos manualmente, ejecuta **en el equipo afectado, como el usuario del
profesor y sin sudo**:

```bash
mkdir -p ~/.config/systemd/user/plasma-kwin_wayland.service.d
cat > ~/.config/systemd/user/plasma-kwin_wayland.service.d/90-vigia-opengl.conf <<'EOF'
[Service]
UnsetEnvironment=KWIN_COMPOSE
EOF
kwriteconfig6 --file kwinrc --group Compositing --key Backend OpenGL
systemctl --user unset-environment KWIN_COMPOSE
systemctl --user daemon-reload
```

Guarda el trabajo y reinicia el equipo desde el menú de KDE. El compositor de
la sesión actual conserva su entorno; cerrar VIGIA o hacer `unset` en una
terminal no basta. Después comprueba:

```bash
qdbus6 org.kde.KWin /KWin org.kde.KWin.supportInformation | grep 'Compositing Type'
```

El resultado esperado es **`Compositing Type: OpenGL`**. Si sigue mostrando
QPainter, hay que revisar los errores EGL/OpenGL del nuevo arranque. La
configuración anterior no fuerza el arranque de un OpenGL que no funcione:
restaura su selección preferida y permite el respaldo de KWin si falla.
Para retirar esta excepción basta eliminar
`~/.config/systemd/user/plasma-kwin_wayland.service.d/90-vigia-opengl.conf`
y ejecutar `systemctl --user daemon-reload`.

### Infraestructura y automatización

- **Sin base de datos** — el estado de la clase vive en memoria; solo se guardan pequeñas preferencias (orden de las tarjetas, nombres por grupo, tema del panel) en `~/.config/vigia/`.
- **Servidor bajo demanda** — en Linux el servidor no arranca solo con el equipo: el profesor lo abre desde el menú (**VIGIA Servidor**) y se cierra con la ventana. En Windows arranca con la clave Run de HKLM.
- **Autostart del cliente** — el cliente del alumno arranca al encender el equipo (XDG autostart en Linux, clave Run de HKLM en Windows, para TODAS las cuentas del equipo). No requiere intervención manual.
- **Ventana nativa** — el lanzador (`vigia-launcher.py`) abre el panel en modo aplicación nativa. Orden de preferencia: Chrome/Chromium `--app` → GTK + WebKit2GTK → navegador del sistema.
- **Detección de Flask activo** — si el servidor ya está corriendo como servicio, el lanzador lo reutiliza sin arrancar un proceso duplicado ni matarlo al cerrar la ventana.
- **Perfil Chrome aislado** — el modo `--app` usa un perfil temporal para no interferir con el Chrome personal del profesor.
- **PWA / icono correcto** — VIGIA sirve un Web App Manifest con iconos propios para que Chrome muestre el icono de VIGIA en lugar del genérico de Chrome.

### Instalación

- **Instaladores Windows** — asistentes `.exe` generados con Inno Setup para servidor y cliente. Sin consola, sin configuración manual.
- **Paquetes `.deb` listos** — un paquete para el servidor y otro para el cliente, generados con `build_debs.sh`.
- **Instalador gráfico** — una ventana tkinter (`instalar.sh`) permite elegir entre instalar servidor o cliente y muestra el progreso en tiempo real.
- **Scripts de línea de comandos** — `instalar_servidor.sh` e `instalar_cliente.sh` para entornos sin GUI o despliegue masivo.
- **Autodetección de IP** — el instalador del cliente detecta la IP local y propone automáticamente la IP del servidor (`x.x.x.2` por convención).
- **Auto-instalación de dependencias** — el cliente detecta si faltan módulos pip al arrancar y los instala sin intervención manual.

---

## Instalación rápida

### Windows

Descarga el instalador correspondiente desde los botones de arriba y ejecútalo. El asistente instala todo automáticamente.

- **Servidor:** instala el servicio, crea acceso directo en el escritorio y deja el auto-arranque configurado. Arranca al terminar la instalación, sin preguntar.
- **Cliente:** pide la IP del servidor durante la instalación, configura el auto-arranque para cualquier cuenta del equipo y se conecta inmediatamente.
  Para despliegue desatendido en aula: `vigia-client-setup.exe /VERYSILENT /SERVERIP=192.168.1.2`

### Linux (Debian / Ubuntu / Kubuntu)

Copia la orden en una terminal: descarga el paquete y lo instala. Sirve también para actualizar.

> Si prefieres instalar un `.deb` que ya tienes en Descargas, `apt` termina con el aviso «La descarga se realiza sin aislamiento como root…». No es un error: `apt` no puede leer tu carpeta personal sin permisos de administrador. Para que no salga: `sudo apt -o APT::Sandbox::User=root install ./paquete.deb`

**En el equipo del profesor (servidor):**

```bash
cd /tmp && wget -O vigia-server_1.5.2_amd64.deb https://github.com/arnauj/vigia/releases/download/v1.5.2/vigia-server_1.5.2_amd64.deb && sudo apt install ./vigia-server_1.5.2_amd64.deb
```

Aparece **VIGIA Servidor** en el menú de inicio; ábrelo desde ahí al empezar la clase.

**En los equipos de los alumnos (cliente):**

```bash
cd /tmp && wget -O vigia-client_1.5.2_all.deb https://github.com/arnauj/vigia/releases/download/v1.5.2/vigia-client_1.5.2_all.deb && sudo apt install ./vigia-client_1.5.2_all.deb
```

Durante la instalación se pedirá la IP del servidor (se sugiere automáticamente). El cliente arranca solo al iniciar sesión.

> **Kubuntu 25.10 / 26.04 (Wayland):** estas versiones ya no incluyen sesión X11; VIGIA lo detecta y captura la pantalla con `spectacle`/`grim` (~1-3 fps) y controla el ratón/teclado con `ydotool` (el instalador habilita su servicio). Para rendimiento completo (~30 fps y captura de ventanas individuales) puedes instalar la sesión X11 clásica: `sudo apt install plasma-session-x11` y seleccionarla en la pantalla de login.

---

## Instalación alternativa (Linux)

### Servidor

```bash
# Script automatizado
bash instalar_servidor.sh

# Manual
sudo apt install python3-pip python3-gi gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0
pip3 install --break-system-packages flask flask-socketio eventlet
python3 vigia-launcher.py
```

### Cliente

```bash
# Script automatizado (IP auto-detectada)
bash instalar_cliente.sh

# Script con IP manual
bash instalar_cliente.sh 192.168.X.X

# Manual
sudo apt install python3-pip python3-tk xdotool python3-aiortc python3-av python3-numpy
pip3 install --break-system-packages "python-socketio[client]" websocket-client mss Pillow
python3 client.py 192.168.X.X
```

### Instalador gráfico

```bash
bash instalar.sh
```

---

## Uso

### 1 — Averigua la IP del servidor

```bash
# Linux
ip a | grep "inet " | grep -v 127

# Windows
ipconfig
```

### 2 — Inicia el servidor (profesor)

Haz doble clic en **VIGIA Servidor** en el menú de inicio, o desde terminal:

```bash
python3 vigia-launcher.py
```

### 3 — Los alumnos se conectan

El cliente arranca solo al iniciar sesión. También puede lanzarse manualmente:

```bash
python3 client.py 192.168.X.X
```

### 4 — Acciones del panel

| Acción | Cómo |
|---|---|
| Ver pantalla de un alumno | Clic en la miniatura → modo **solo ver** |
| Tomar el control | Botón de control en el visor → modo **control remoto** (Esc va al alumno; **Esc Esc** cierra) |
| Dibujar o señalar | En control remoto, botón **Pizarra** → herramientas en la barra lateral |
| Chatear con un alumno | Botón **Más** de la tarjeta → **Abrir chat** (se pueden tener varios abiertos) |
| Mover / redimensionar / minimizar un chat | Arrastra la cabecera · arrastra cualquier borde · botón **–**, doble clic en la cabecera o **Esc** |
| Abrir terminal remota | Botón de terminal en el visor |
| Bloquear / desbloquear | Botón de candado en la tarjeta del alumno |
| Enviar mensaje | Botón de mensaje → escribe texto y adjunta archivos si quieres |
| Compartir tu pantalla | Botón "Pantalla del profesor" → se muestra en todos los alumnos |
| Enviar mensaje a toda la clase | Icono de broadcast en la barra superior |

---

## Control desde el móvil

1. En VIGIA abre **Configuración → Control desde el móvil**.
2. Si el teléfono está en la misma red que el equipo del profesor, pulsa **Vincular un móvil**. Si está en otra, activa **Acceso desde cualquier red** y espera a que aparezca el código.
3. En el teléfono abre [arnauj.github.io/vigia](https://arnauj.github.io/vigia/), pulsa **Leer código QR** y apunta a la pantalla. También sirve la cámara del teléfono o escribir a mano la dirección y el código.

El código vale para un solo dispositivo y caduca a los cinco minutos. En la misma red, el teléfono queda vinculado para las siguientes clases; en esa misma sección puedes desvincularlo.

La web de GitHub Pages solo lee el código y abre la dirección del equipo del profesor. En la misma red, las pantallas y los mensajes van directos por la red del aula.

Al controlar un equipo: toca para hacer clic, mantén pulsado para el botón derecho, desliza para desplazar y usa dos dedos para el zoom. Con **Arrastrar**, el dedo mueve con el botón pulsado.

Si el teléfono no conecta en la misma red, comprueba que la Wi-Fi no aísla los dispositivos entre sí (habitual en redes de invitados) y que el cortafuegos permite el puerto 5000. También puedes activar el acceso desde cualquier red.

### Desde otra red

Al activar **Acceso desde cualquier red**, el equipo del profesor abre un túnel con [cloudflared](https://github.com/cloudflare/cloudflared), el programa oficial de Cloudflare. La primera vez lo descarga (40-55 MB) y comprueba su huella SHA-256.

- **Privacidad.** Lo que ves y haces desde el móvil pasa por los servidores de Cloudflare: cifrado en Internet, pero Cloudflare lo descifra para reenviarlo. Son pantallas de alumnos: comprueba que tu centro lo permite. Está desactivado hasta que lo enciendes.
- **Quién entra.** La dirección es aleatoria y, sin el código, solo muestra la página para vincularse.
- **Cuánto dura.** Hasta que lo desactivas o cierras VIGIA. La dirección cambia cada vez, así que hay que leer un código nuevo en cada clase.
- **Imagen.** La vista en directo va como imágenes sucesivas, no como vídeo, y gasta datos del móvil. Con poca cobertura, elige la calidad **Ligero**.
- **Si no conecta.** La red del centro debe permitir la salida por el puerto 7844 (TCP o UDP). Es un servicio gratuito de Cloudflare, sin garantía de disponibilidad.

---

## Requisitos del sistema

| | Windows | Linux |
|---|---|---|
| **SO** | Windows 10/11 | Kubuntu 22.04/24.04 o Debian/Ubuntu moderno |
| **Python** | 3.10+ (incluido en instaladores) | 3.10+ |
| **Sesión gráfica** | Escritorio estándar | **Wayland** (KDE Plasma, recomendado) o X11 |
| **Red** | Misma red local | Misma red local |

> **Linux con Wayland** (Kubuntu 25.10/26.04 por defecto): la pantalla del alumno se captura por PipeWire. La primera vez, KDE pide permiso para compartir la pantalla una sola vez por usuario. El control remoto y el bloqueo usan el servicio `vigia-input`, que instala el paquete del cliente.
>
> Comprueba tu sesión con `echo $XDG_SESSION_TYPE`.

### Dependencias por componente (Linux)

| Componente | Python (pip) | Sistema (apt) |
|---|---|---|
| Servidor | `flask flask-socketio simple-websocket mss` | `python3-flask python3-flask-socketio python3-pil` |
| Cliente | `python-socketio[client] websocket-client mss` | `python3-tk python3-pil python3-pil.imagetk python3-pynput xdotool` |
| Cliente (WebRTC + pantalla del profesor) | — | `python3-aiortc python3-av python3-numpy` |
| Cliente (Wayland) | — | `ydotool python3-evdev python3-gst-1.0 gstreamer1.0-pipewire xdg-desktop-portal-kde` |
| Cliente (ventanas con el diseño del panel) | — | `gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0` |
| Ventana nativa del panel (si no hay Chrome) | — | `python3-gi gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0` |

Las librerías con partes nativas van siempre por `apt`; los paquetes `.deb` ya las declaran como dependencias.

---

## Red y firewall

El servidor escucha en el **puerto 5000 TCP**. WebRTC usa puertos UDP efímeros para el stream P2P.

```bash
# Linux
sudo ufw allow 5000/tcp

# Windows (el instalador lo configura automáticamente)
netsh advfirewall firewall add rule name="VIGIA" dir=in action=allow protocol=TCP localport=5000
```

Todos los equipos deben estar en la **misma red local**. Si la WiFi tiene AP isolation activado, el stream WebRTC no funcionará, pero el fallback JPEG seguirá operativo.

---

## Solución de problemas

**Pantalla negra al abrir el panel**
- Si Chrome/Chromium está instalado, el lanzador lo usa automáticamente (sin pantalla negra).
- Si no, verifica que tienes instalado `gir1.2-webkit2-4.1` y `libwebkit2gtk-4.1-0`.

**La pantalla del alumno no aparece (o sale negra)**
- En Wayland, acepta el diálogo de KDE para compartir la pantalla la primera vez que el alumno inicia sesión.
- Verifica que la IP del servidor es correcta y el puerto 5000 está accesible.

**El control remoto o el bloqueo no hacen nada en Wayland**
- Comprueba el servicio del alumno: `systemctl status vigia-input`

**Las ventanas del alumno se ven con el estilo clásico**
- Falta WebKit2GTK en el equipo del alumno: `sudo apt install gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0`
- El motivo queda registrado en `/tmp/vigia_ui.log`.

**El visor siempre muestra JPEG en lugar de WebRTC P2P**
- Instala aiortc en el equipo del alumno: `sudo apt install python3-aiortc python3-av python3-numpy`
- Comprueba que la red no tiene AP isolation.

**El alumno no consigue conectar**
- Verifica que el profesor ha abierto **VIGIA Servidor** y que responde: `curl http://IP_DEL_SERVIDOR:5000/api/version` (en Windows, comprueba el Administrador de tareas).
- Abre el puerto: `sudo ufw allow 5000/tcp`

**"No module named pip"**
```bash
sudo apt install python3-pip
```

**"externally-managed-environment"**
```bash
pip3 install --break-system-packages <paquete>
```

---

## Estructura del proyecto

```
vigia/
├── server.py                  — Servidor Flask + Socket.IO (profesor)
├── tunel.py                   — Acceso del móvil desde otra red (túnel de Cloudflare)
├── movil.py                   — Vinculación de móviles por QR y permisos de acceso
├── client.py                  — Cliente del alumno (captura, control remoto, WebRTC)
├── vigia_ui.py                — Ventanas del alumno en HTML (GTK + WebKit2GTK)
├── ui/                        — Páginas del alumno: mensaje, chat y bloqueo (mismo diseño que el panel)
├── vigia_input.py             — Demonio de ratón/teclado absoluto y bloqueo en Wayland (uinput)
├── vigia_agente.py            — Servicio de administrador del alumno: sostiene el bloqueo y la consola
├── vigia_terminal.py          — Terminales interactivas (PTY en Linux, ConPTY en Windows)
├── vigia_firma.py             — Firma de las órdenes de administrador
├── vigia_bloqueo_win.py       — Velo y filtro de teclado y ratón en Windows
├── screen_capture.py          — Captura de pantalla: mss (X11/Windows), PipeWire o Spectacle (Wayland)
├── pipewire_capture.py        — Captura fluida en Wayland por el portal ScreenCast
├── kwin_info.py               — Monitores y ventanas según KWin (compartir una ventana en KDE)
├── streaming.py               — Perfiles de calidad del vídeo
├── vigia-launcher.py          — Lanzador: Chrome --app → GTK/WebKit2GTK → navegador
├── platform_utils.py          — Abstracción multiplataforma (Windows/Linux)
├── desktop_session.py         — Recuperación del entorno gráfico para captura
├── desktop_setup.py           — Corrección condicional de QPainter en KDE
├── instalar.py                — Instalador gráfico (tkinter)
├── instalar.sh                — Lanzador del instalador gráfico
├── instalar_servidor.sh       — Instalación servidor Linux (deps + acceso en el menú)
├── instalar_cliente.sh        — Instalación cliente Linux (deps + desktop + autostart)
├── instalar_servidor.ps1      — Instalación servidor Windows (venv + tarea programada)
├── instalar_cliente.ps1       — Instalación cliente Windows (venv + startup)
├── build_debs.sh              — Genera ambos .deb en dist/
├── build_windows.bat          — Genera los .exe con PyInstaller
├── vigia-server.iss           — Script Inno Setup (instalador servidor Windows)
├── vigia-client.iss           — Script Inno Setup (instalador cliente Windows)
├── vigia_overlay.py           — Pizarra transparente en el equipo del alumno (GTK)
├── test_remote_control.py     — Tests del control remoto
├── test_chat.py               — Tests del chat en el servidor
├── test_ui_html.py            — Tests de las ventanas HTML del alumno (WebKit)
├── test_*_browser.py          — Pruebas del panel en Chrome (playwright)
├── templates/
│   ├── dashboard.html         — Panel SPA del profesor (JS vanilla + Socket.IO)
│   └── movil.html             — Página para manejar el aula desde el móvil
├── static/                    — Código de la página móvil y librerías locales (vendor/)
├── docs/                      — Lector de QR publicado en GitHub Pages
├── img/
│   ├── logo.svg               — Logotipo original (`python3 img/generar.py` crea los demás)
│   ├── logo2.png
│   ├── logo2_mini.png
│   ├── icon-192.png           — Icono PWA/Chrome app
│   └── icon-512.png
└── dist/
    ├── vigia-server_1.5.2_amd64.deb
    ├── vigia-client_1.5.2_all.deb
    └── installers/
        ├── vigia-server-setup.exe
        └── vigia-client-setup.exe
```

---

## Comprobar el directo

Con Chrome, Playwright, aiortc y las dependencias del servidor y el cliente instaladas, ejecuta `python3 test_streaming_browser.py`. La prueba usa una pantalla sintética local. Mide los FPS y el tiempo desde una tecla simulada hasta el cambio de color en el vídeo. También detiene la reproducción para comprobar la recuperación por JPEG y cierra la vista durante un arrastre.

## Generar los paquetes

El flujo de GitHub Actions publica en Releases los dos instaladores de Windows y los dos paquetes de Linux cuando el último commit enviado a `master` incluye `[release]` y pasan las pruebas y compilaciones. Actualiza primero `vigia_version.py` y los enlaces de descarga de esta página.

### Linux (.deb)

```bash
make build                    # Ejecuta ./build_debs.sh y regenera ambos .deb
```

### Windows (.exe)

```bash
build_windows.bat          # Genera los .exe con PyInstaller
iscc vigia-server.iss      # Genera el instalador del servidor
iscc vigia-client.iss      # Genera el instalador del cliente
```

---

*Desarrollado para aulas con Kubuntu y Windows.*
