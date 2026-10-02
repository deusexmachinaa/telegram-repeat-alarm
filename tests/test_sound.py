import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from telegram_alarm.model import Settings
from telegram_alarm.sound import AlarmSound, SOUND_LABELS
from telegram_alarm.storage import load_settings, save_settings


def make_wave(path):
    with wave.open(str(path), 'wb') as output:
        output.setparams((1, 2, 22050, 0, 'NONE', 'not compressed'))
        output.writeframes(b''.join(struct.pack('<h', int(1000 * math.sin(i*0.1))) for i in range(11025)))


class SoundTests(unittest.TestCase):
    def test_presets_are_distinct_pcm_and_do_not_clip(self):
        with tempfile.TemporaryDirectory() as folder:
            sound = AlarmSound(Path(folder))
            payloads = []
            with patch('telegram_alarm.sound.winsound.PlaySound'):
                for preset in ('bell', 'clock', 'low'):
                    sound.configure(preset)
                    sound.play()
                    with wave.open(str(sound.current_path()), 'rb') as wav:
                        self.assertGreaterEqual(wav.getnframes()/wav.getframerate(), 1.8)
                        frames = wav.readframes(wav.getnframes())
                        samples = struct.unpack('<' + 'h'*(len(frames)//2), frames)
                        self.assertGreater(max(samples), 8000)
                        self.assertLess(max(abs(x) for x in samples), 32767)
                        payloads.append(frames)
            self.assertEqual(len(set(payloads)), 3)

    def test_custom_audio_is_copied_and_original_can_move(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / '내 알람.wav'
            make_wave(source)
            sound = AlarmSound(root / 'app-data')
            stored = sound.import_file(source)
            source.unlink()
            sound.configure('custom', stored)
            self.assertTrue(sound.current_path().exists())
            self.assertEqual(sound.current_path().parent, root / 'app-data')

    def test_invalid_file_is_rejected_without_overwriting_import(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'broken.mp3'
            source.write_bytes(b'not an audio file')
            sound = AlarmSound(root / 'app-data')
            with self.assertRaises((ValueError, RuntimeError)):
                sound.import_file(source)
            self.assertFalse((root / 'app-data' / 'custom-alarm.mp3').exists())

    def test_sound_settings_survive_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings.json'
            settings = Settings(sound='custom', custom_sound='custom-alarm.mp3')
            save_settings(path, settings)
            self.assertEqual(load_settings(path), settings)
            path.write_text('{"mode":"all","interval_seconds":10}', encoding='utf-8')
            self.assertEqual(load_settings(path).sound, 'bell')

    def test_native_custom_playback_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'test.wav'
            with wave.open(str(source), 'wb') as output:
                output.setparams((1, 2, 22050, 0, 'NONE', 'not compressed'))
                output.writeframes(b'\0\0' * 22050)
            sound = AlarmSound(root / 'app-data')
            stored = sound.import_file(source)
            sound.configure('custom', stored)
            # Silent PCM exercises the real decoder/device without audible output.
            try:
                sound.play()
                self.assertIn(sound.mci(f'status {sound.alias} mode'), ('playing', 'stopped'))
            finally:
                sound.stop()
            self.assertFalse(sound.custom_open)

    def test_device_error_while_stopping_does_not_break_controls(self):
        with tempfile.TemporaryDirectory() as folder:
            sound = AlarmSound(Path(folder))
            sound.custom_open = True
            with patch.object(sound, 'mci', side_effect=RuntimeError('device unavailable')):
                sound.stop()
            self.assertFalse(sound.custom_open)
