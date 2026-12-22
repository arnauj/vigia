"""Prueba de los binarios Windows en un runner aislado de GitHub Actions."""
import json
import os
import sys
from pathlib import Path
import subprocess
import threading
import time
from urllib.request import urlopen

from vigia_version import VERSION


def main():
    import socketio

    install = '--install' in sys.argv
    root = Path('dist/windows')
    if install and (os.getenv('GITHUB_ACTIONS') != 'true' or os.getenv('RUNNER_OS') != 'Windows'):
        raise RuntimeError('La prueba de instalación requiere un runner Windows desechable')
    port = '5000' if install else '51325'
    url = 'http://127.0.0.1:' + port

    def setup(role):
        subprocess.run([Path('dist/installers') / f'vigia-{role}-setup.exe',
                        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
                        '/SERVERIP=127.0.0.1'], check=True, timeout=120)

    panel = socketio.Client(reconnection=False)
    registered = threading.Event()
    frame = threading.Event()
    student = {}

    @panel.on('student_connected')
    def connected(data):
        student.update(data)
        registered.set()

    @panel.on('live_frame')
    def received(data):
        if data['session'] == 'smoke' and data['image'].startswith(b'\xff\xd8'):
            frame.set()

    processes = []
    try:
        if install:
            setup('server')
            launcher = Path(os.environ['ProgramFiles']) / 'VIGIA Server/launcher/vigia-launcher.exe'
        else:
            launcher = root / 'vigia-launcher/vigia-launcher.exe'
            processes.append(subprocess.Popen([root / 'vigia-servidor/vigia-servidor.exe',
                                               '--no-browser', port]))
        assert launcher.is_file(), launcher
        for _ in range(60):
            try:
                with urlopen(url + '/api/version', timeout=2) as response:
                    assert json.load(response)['version'] == VERSION
                # El panel, la página del móvil y sus archivos van en el paquete.
                for ruta in ('/', '/movil', '/static/movil.js', '/static/vendor/socket.io.min.js'):
                    with urlopen(url + ruta, timeout=5) as response:
                        assert response.status == 200, ruta
                break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError('No arrancó el servidor')
        panel.connect(url, transports=['websocket'])
        panel.call('register_teacher', timeout=5)
        if install:
            setup('client')
        else:
            processes.append(subprocess.Popen([root / 'vigia-cliente/vigia-cliente.exe',
                                               '127.0.0.1', port]))
        assert registered.wait(45), 'No se registró el cliente'
        assert student['webrtc'], 'Falta WebRTC en el ejecutable'
        panel.emit('start_view', {'sid': student['sid'], 'session': 'smoke',
                                  'mode': 'view', 'binary_frames': True, 'frame_ack': True})
        assert frame.wait(20), 'No llegó el JPEG de la captura'
    finally:
        panel.disconnect()
        for process in reversed(processes):
            process.terminate()
            process.wait(timeout=10)


if __name__ == '__main__':
    main()
