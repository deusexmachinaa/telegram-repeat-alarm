import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from queue import Queue

from telegram_alarm.telegram_client import ChatInfo, WorkerEvent
from telegram_alarm.ui import AlarmApp


class FakeWorker:
    def __init__(self):
        self.events = Queue()
        self.calls = []

    def __getattr__(self, name):
        return lambda *args: self.calls.append((name, args))


class FakeSound:
    def __init__(self):
        self.plays = 0
        self.stops = 0

    def play(self):
        self.plays += 1

    def stop(self):
        self.stops += 1

    def configure(self, preset, custom_file=''):
        if preset == 'custom' and not custom_file:
            raise ValueError('파일을 불러와 주세요.')
        self.preset = preset
        self.custom_file = custom_file


class UITests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = tk.Tk()
        self.root.withdraw()
        self.worker = FakeWorker()
        self.sound = FakeSound()
        self.app = AlarmApp(self.root, self.worker, Path(self.folder.name) / 'settings.json', self.sound)

    def tearDown(self):
        if not self.app.closed:
            self.app.close()
        self.folder.cleanup()

    def status(self, paused=False, count=1):
        return WorkerEvent('pending', 2, {'active': True, 'paused': paused, 'ready': True,
                                        'count': count, 'chats': ['테스트'] if count else []})

    def test_invalid_interval_stays_in_ui(self):
        self.app.authorized = True
        self.app.interval.set('2')
        self.app.start()
        self.assertFalse(any(name == 'start_monitor' for name, _ in self.worker.calls))
        self.assertIn('3~3600', self.app.status.get())

    def test_restart_reuses_saved_connection_without_phone_or_code(self):
        from telegram_alarm.storage import save_connection
        folder = Path(self.folder.name)
        save_connection(folder / 'connection.json', 123, 'a' * 32)
        (folder / 'telegram.session').touch()
        self.app.close()
        self.root = tk.Tk()
        self.root.withdraw()
        self.worker = FakeWorker()
        self.app = AlarmApp(self.root, self.worker, folder / 'settings.json', self.sound)
        self.assertIn(('connect', (123, 'a' * 32, '')), self.worker.calls)
        self.worker.events.put(WorkerEvent('authorized', 0, True))
        self.app.drain_events()
        self.assertTrue(self.app.authorized)
        self.assertEqual(self.app.tabs.select(), str(self.app.alarm_tab))

    def test_first_launch_waits_for_user_login(self):
        self.assertFalse(any(name == 'connect' for name, _ in self.worker.calls))

    def test_selection_uses_ids_and_survives_search(self):
        self.app.chats = [ChatInfo(1, '같은 이름', '개인'), ChatInfo(2, '같은 이름', '그룹')]
        self.app.selected_ids = {2}
        self.app.search.set('없음')
        self.app.render_chats()
        self.app.search.set('같은')
        self.app.render_chats()
        self.assertEqual(self.app.selected_ids, {2})
        self.assertEqual(len(self.app.tree.get_children()), 2)

    def test_unsupported_chat_cannot_be_selected(self):
        self.app.chats = [ChatInfo(3, '포럼', '그룹', False, '미지원')]
        self.app.toggle_chat(3)
        self.assertNotIn(3, self.app.selected_ids)

    def test_pause_ignores_queued_ring(self):
        self.worker.events.put(self.status())
        self.worker.events.put(WorkerEvent('ring', 2, time.monotonic()))
        self.worker.events.put(self.status(paused=True))
        self.app.drain_events()
        self.assertEqual(self.sound.plays, 0)

    def test_read_ignores_queued_ring(self):
        self.worker.events.put(self.status())
        self.worker.events.put(WorkerEvent('ring', 2, time.monotonic()))
        self.worker.events.put(self.status(count=0))
        self.app.drain_events()
        self.assertEqual(self.sound.plays, 0)

    def test_current_ring_reaches_audio(self):
        self.worker.events.put(self.status())
        self.worker.events.put(WorkerEvent('ring', 2, time.monotonic()))
        self.app.drain_events()
        self.assertEqual(self.sound.plays, 1)

    def test_logout_clears_pending(self):
        self.worker.events.put(self.status())
        self.app.drain_events()
        self.app.logout()
        self.assertFalse(self.app.active)
        self.assertIn(('logout', ()), self.worker.calls)
        self.assertGreater(self.sound.stops, 0)

    def test_close_cancels_callbacks_and_sound(self):
        self.app.close()
        self.assertTrue(self.app.closed)
        self.assertIn(('close', ()), self.worker.calls)
        self.assertGreater(self.sound.stops, 0)

    def test_password_entry_cleared_after_submit(self):
        self.app.auth_stage = 'password'
        self.app.auth_value.set('not-a-real-password')
        self.app.submit_auth()
        self.assertEqual(self.app.auth_value.get(), '')
        self.assertFalse((Path(self.folder.name) / 'connection.json').exists())

    def test_missing_or_unsupported_saved_selections_are_removable(self):
        self.app.selected_ids = {1, 2, 3}
        self.worker.events.put(WorkerEvent('chats', 1, [
            ChatInfo(1, 'A', '개인'), ChatInfo(2, '포럼', '그룹', False, '미지원')]))
        self.app.drain_events()
        self.assertEqual(self.app.selected_ids, {1})
        self.assertTrue(self.app.selection_notice.get())

    def test_duplicate_titles_display_distinct_ids(self):
        self.app.chats = [ChatInfo(1, '같은 이름', '그룹'), ChatInfo(2, '같은 이름', '그룹')]
        self.app.render_chats()
        values1 = tuple(map(str, self.app.tree.item('1', 'values')))
        values2 = tuple(map(str, self.app.tree.item('2', 'values')))
        self.assertIn('1', values1)
        self.assertIn('2', values2)
        self.assertNotEqual(values1, values2)

    def test_old_service_state_cannot_reactivate_monitor(self):
        self.worker.events.put(WorkerEvent('pending', 8, {
            'active': False, 'paused': False, 'ready': False, 'count': 0, 'chats': []}))
        self.worker.events.put(self.status())
        self.app.drain_events()
        self.assertFalse(self.app.active)
        self.assertEqual(self.app.generation, 8)

    def test_sound_choice_is_saved_and_applied(self):
        from telegram_alarm.storage import load_settings
        self.app.sound_choice.set('알람시계')
        self.app.select_sound()
        self.assertEqual(self.sound.preset, 'clock')
        self.assertEqual(load_settings(self.app.settings_path).sound, 'clock')

    def test_custom_choice_without_file_keeps_previous_alarm(self):
        self.app.sound_choice.set('내 소리')
        self.app.select_sound()
        self.assertEqual(self.app.sound_choice.get(), '전화벨')
        self.app.test_sound()
        self.assertEqual(self.sound.plays, 1)
