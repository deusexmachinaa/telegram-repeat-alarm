import json
import tempfile
import unittest
import subprocess
import sys
from pathlib import Path

from telegram_alarm.model import Settings
from telegram_alarm.storage import load_settings, save_settings, load_connection, save_connection


class StorageTests(unittest.TestCase):
    def test_settings_roundtrip_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings.json'
            self.assertEqual(load_settings(path), Settings())
            settings = Settings('selected', frozenset({1, -10077}), 3)
            save_settings(path, settings)
            self.assertEqual(load_settings(path), settings)
            path.write_text('{broken', encoding='utf-8')
            with self.assertRaises(ValueError):
                load_settings(path)

    def test_auth_inputs_are_not_persisted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'connection.json'
            save_connection(path, 12345, 'a' * 32)
            self.assertEqual(json.loads(path.read_text()), {'api_id': 12345, 'api_hash': 'a'*32})
            self.assertEqual(load_connection(path), (12345, 'a'*32))

    def test_duplicate_instance_rejected(self):
        from telegram_alarm.storage import acquire_instance_lock, release_instance_lock
        with tempfile.TemporaryDirectory() as folder:
            handle = acquire_instance_lock(Path(folder))
            self.assertIsNotNone(handle)
            try:
                result = subprocess.run([sys.executable, '-c',
                    'import sys; from pathlib import Path; from telegram_alarm.storage import acquire_instance_lock; '
                    'print(acquire_instance_lock(Path(sys.argv[1])) is None)', folder],
                    capture_output=True, text=True, check=True)
                self.assertEqual(result.stdout.strip(), 'True')
            finally:
                release_instance_lock(handle)

    def test_shutdown_releases_instance_lock(self):
        from telegram_alarm.storage import acquire_instance_lock, release_instance_lock
        with tempfile.TemporaryDirectory() as folder:
            handle = acquire_instance_lock(Path(folder))
            release_instance_lock(handle)
            handle = acquire_instance_lock(Path(folder))
            self.assertIsNotNone(handle)
            release_instance_lock(handle)


if __name__ == '__main__':
    unittest.main()
