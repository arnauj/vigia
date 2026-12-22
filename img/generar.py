"""Genera los PNG y el ICO del logotipo a partir de logo.svg (necesita playwright y Pillow)."""

import io
import os
import shutil

from PIL import Image
from playwright.sync_api import sync_playwright

IMG = os.path.dirname(os.path.abspath(__file__))
PNG = {'img/logo2.png': 768, 'img/logo2_mini.png': 150, 'img/icon-192.png': 192, 'img/icon-512.png': 512,
       'docs/icon-192.png': 192, 'docs/icon-512.png': 512}

with open(os.path.join(IMG, 'logo.svg'), encoding='utf-8') as f:
    svg = f.read()
with sync_playwright() as p:
    navegador = p.chromium.launch(executable_path=os.environ.get('VIGIA_TEST_CHROME') or shutil.which('google-chrome'))
    pagina = navegador.new_page()

    def pintar(lado):
        pagina.set_viewport_size({'width': lado, 'height': lado})
        pagina.set_content(f'<style>body{{margin:0}}svg{{display:block;width:{lado}px}}</style>{svg}')
        return Image.open(io.BytesIO(pagina.screenshot(omit_background=True)))
    for ruta, lado in PNG.items():
        pintar(lado).save(os.path.join(IMG, '..', ruta), optimize=True)
    # Cada tamaño del ICO se dibuja aparte: reducidos quedarían borrosos.
    tallas = [pintar(n) for n in (256, 128, 64, 48, 32, 16)]
    tallas[0].save(os.path.join(IMG, 'logo2.ico'), sizes=[t.size for t in tallas], append_images=tallas[1:])
    navegador.close()
