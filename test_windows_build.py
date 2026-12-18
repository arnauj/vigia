"""Prueba de los binarios Windows en un runner aislado de GitHub Actions."""
import json
from pathlib import Path
import subprocess
import threading
import time
from urllib.request import urlopen

from vigia_version import VERSION


def main():
    import socketio

    root = Path('dist/windows')
    assert (root / 'vigia-launcher/vigia-launcher.exe').is_file()
    url = 'http://127.0.0.1:51325'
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
        processes.append(subprocess.Popen([root / 'vigia-servidor/vigia-servidor.exe',
                                           '--no-browser', '51325']))
        for _ in range(60):
            try:
                with urlopen(url + '/api/version', timeout=2) as response:
                    assert json.load(response)['version'] == VERSION
                break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError('No arrancó el servidor')
        panel.connect(url, transports=['websocket'])
        panel.call('register_teacher', timeout=5)
        processes.append(subprocess.Popen([root / 'vigia-cliente/vigia-cliente.exe',
                                           '127.0.0.1', '51325']))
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
