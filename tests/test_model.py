import unittest
from datetime import datetime, timedelta, timezone

from telegram_alarm.model import AlarmState, Settings


class AlarmStateTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 10, 2, tzinfo=timezone.utc)
        self.state = AlarmState()
        self.gen = self.state.start(Settings(), self.start)

    def receive(self, chat=1, msg=7, now=100.0, sent_at=None, generation=None):
        self.state.receive(chat, msg, sent_at or self.start + timedelta(seconds=1),
                           now, self.gen if generation is None else generation)

    def test_defaults_and_interval_validation(self):
        for value in (2, 3601, 4.5, True, '10'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Settings(interval_seconds=value).validate()
        for value in (3, 10, 3600):
            Settings(interval_seconds=value).validate()
        with self.assertRaises(ValueError):
            Settings(mode='bad').validate()

    def test_empty_selection_rejected_on_start(self):
        with self.assertRaises(ValueError):
            self.state.start(Settings(mode='selected'), self.start)

    def test_all_and_selected(self):
        self.receive(1)
        self.receive(-10020)
        self.assertEqual(set(self.state.pending()), {1, -10020})
        self.gen = self.state.start(Settings('selected', frozenset({1})), self.start)
        self.receive(1)
        self.receive(2)
        self.assertEqual(self.state.pending(), {1: frozenset({7})})

    def test_old_messages_ignored(self):
        self.receive(sent_at=self.start - timedelta(seconds=1))
        self.assertEqual(self.state.pending(), {})

    def test_read_before_receive(self):
        self.state.read(1, 8)
        self.state.read(1, 3)
        self.receive(msg=7)
        self.assertEqual(self.state.pending(), {})

    def test_partial_read_two_chats(self):
        self.receive(1, 7)
        self.receive(1, 8)
        self.receive(2, 3)
        self.state.read(1, 7)
        self.assertEqual(self.state.pending(), {1: frozenset({8}), 2: frozenset({3})})
        self.state.read(1, 8)
        self.assertTrue(self.state.due(103))
        self.state.read(2, 3)
        self.assertFalse(self.state.due(200))

    def test_delete_and_reconcile(self):
        self.receive(msg=7)
        self.receive(msg=8)
        self.receive(msg=9)
        self.state.reconcile(1, {7, 8}, {8}, 0, self.gen)
        self.assertEqual(self.state.pending(), {1: frozenset({8, 9})})
        self.state.delete(1, {8, 9})
        self.assertEqual(self.state.pending(), {})

    def test_first_alarm_and_repeat(self):
        self.receive()
        self.assertFalse(self.state.due(102.9))
        self.assertTrue(self.state.due(103))
        self.state.mark_rang(103)
        self.assertFalse(self.state.due(112.9))
        self.assertTrue(self.state.due(113))
        self.state.read(1, 7)
        self.assertFalse(self.state.due(200))

    def test_burst_does_not_postpone_alarm(self):
        self.receive()
        self.receive(msg=8, now=102)
        self.assertTrue(self.state.due(103))

    def test_pause_and_new_generation(self):
        self.receive()
        self.state.set_paused(True)
        self.assertFalse(self.state.due(200))
        self.state.set_paused(False)
        self.assertTrue(self.state.due(200))
        old = self.gen
        self.gen = self.state.start(Settings(), self.start)
        self.receive(generation=old)
        self.assertEqual(self.state.pending(), {})
        self.receive()
        self.state.reconcile(1, {7}, set(), 100, old)
        self.assertEqual(self.state.pending(), {1: frozenset({7})})
        self.state.stop()
        self.receive()
        self.assertFalse(self.state.due(300))


if __name__ == '__main__':
    unittest.main()
