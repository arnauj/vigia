"""Aviso de versiones del panel sin depender de GitHub."""
import io
import unittest
from unittest.mock import patch

import server


class UpdateTests(unittest.TestCase):
    def test_numeric_versions(self):
        with patch.object(server, 'VERSION', '1.2.5'):
            self.assertEqual(server._newer_release('v1.2.10'), '1.2.10')
            for tag in ('1.2.5', 'v1.1.99', 'v2.0.0-beta', None):
                self.assertIsNone(server._newer_release(tag))

    def test_shared_cache_and_offline(self):
        client = server.app.test_client()
        with patch.object(server, 'VERSION', '1.2.5'), \
             patch.object(server, '_update_next_check', 0), \
             patch.object(server, '_update_available', None), \
             patch('server.urllib.request.urlopen') as get:
            get.return_value = io.BytesIO(b'{"tag_name":"v1.3.0"}')
            for _ in range(2):
                self.assertEqual(client.get('/api/update').json['version'], '1.3.0')
            self.assertEqual(get.call_count, 1)
            server._update_next_check = 0
            get.side_effect = TimeoutError()
            self.assertEqual(client.get('/api/update').json['version'], '1.3.0')
            self.assertEqual(get.call_count, 2)
