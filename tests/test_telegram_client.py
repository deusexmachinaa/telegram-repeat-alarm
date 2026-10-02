import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from queue import Queue
from unittest.mock import patch

from telethon import errors, functions, types
from telegram_alarm.model import Settings
from telegram_alarm.telegram_client import TelegramService, TelegramWorker, WorkerEvent


class FakeClient:
    def __init__(self):
        self.connected = True
        self.authorized = True
        self.read_max = 0
        self.existing = {7, 8, 9}
        self.dialogs = []
        self.error = None
        self.on_request = None
        self.catchups = 0
        self.handlers = []
        self.signin_error = None
        self.logout_ok = True

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False

    async def is_user_authorized(self):
        return self.authorized

    async def send_code_request(self, phone):
        return NS(phone_code_hash='test-hash')

    async def sign_in(self, **kwargs):
        if self.signin_error:
            raise self.signin_error
        self.authorized = True

    async def log_out(self):
        if self.logout_ok:
            self.authorized = False
        return self.logout_ok

    def add_event_handler(self, callback, builder):
        self.handlers.append((callback, builder))

    async def get_input_entity(self, peer):
        return types.InputPeerUser(peer, 123)

    async def iter_dialogs(self):
        for item in self.dialogs:
            yield item

    async def catch_up(self):
        self.catchups += 1

    async def __call__(self, request):
        if not isinstance(request, functions.messages.GetPeerDialogsRequest):
            raise AssertionError('Unexpected RPC, including sending or marking read')
        if self.error:
            raise self.error
        if self.on_request:
            self.on_request()
        return NS(dialogs=[NS(read_inbox_max_id=self.read_max)])

    async def get_messages(self, entity, *, ids):
        return [NS(id=i) if i in self.existing else None for i in ids]


class TelegramTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = FakeClient()
        self.events = []
        self.service = TelegramService(self.client, self.events.append)
        self.start = datetime.now(timezone.utc) - timedelta(seconds=10)
        self.gen = self.service.state.start(Settings(), self.start)
        self.service.authorized = True
        self.service.ready = True
        self.service.peers[1] = types.InputPeerUser(1, 123)

    def incoming(self, msg=7, chat=1, outgoing=False):
        return NS(chat_id=chat, id=msg, date=self.start + timedelta(seconds=1),
                  out=outgoing, message=NS(action=None))

    def pending(self, msg=7):
        self.service.state.receive(1, msg, self.start + timedelta(seconds=1), 0, self.gen)

    async def test_new_incoming_only(self):
        await self.service.on_new(self.incoming(outgoing=True))
        self.assertEqual(self.service.state.pending(), {})
        await self.service.on_new(self.incoming())
        self.assertEqual(self.service.state.pending(), {1: frozenset({7})})

    async def test_own_inbox_read_stops_alarm(self):
        self.pending()
        await self.service.on_read(NS(chat_id=1, max_id=7, inbox=True, contents=False))
        self.assertEqual(self.service.state.pending(), {})

    async def test_other_person_read_does_not_stop(self):
        self.pending()
        await self.service.on_read(NS(chat_id=1, max_id=7, inbox=False, contents=False))
        await self.service.on_read(NS(chat_id=1, max_id=7, inbox=True, contents=True))
        self.assertEqual(self.service.state.pending(), {1: frozenset({7})})

    async def test_confirm_before_ring(self):
        self.pending()
        self.client.read_max = 7
        await self.service.tick(10)
        self.assertFalse(any(e.kind == 'ring' for e in self.events))
        self.pending(8)
        await self.service.tick(20)
        self.assertTrue(any(e.kind == 'ring' for e in self.events))

    async def test_late_snapshot_preserves_new_message(self):
        self.pending()
        self.client.existing = set()
        self.client.on_request = lambda: self.pending(8)
        self.assertTrue(await self.service.sync_pending(self.gen))
        self.assertEqual(self.service.state.pending(), {1: frozenset({8})})

    async def test_mode_change_discards_inflight_result(self):
        self.pending()
        self.client.on_request = lambda: self.service.state.start(Settings(), self.start)
        self.assertFalse(await self.service.sync_pending(self.gen))
        self.assertEqual(self.service.state.pending(), {})

    async def test_disconnect_and_floodwait_suspend_sound(self):
        self.pending()
        self.client.connected = False
        await self.service.tick(10)
        self.assertFalse(any(e.kind == 'ring' for e in self.events))
        self.client.connected = True
        self.client.error = errors.FloodWaitError(None, 30)
        await self.service.tick(20)
        self.assertFalse(any(e.kind == 'ring' for e in self.events))
        self.assertFalse(self.service.ready)

    async def test_resume_reconciles_first(self):
        self.pending()
        await self.service.pause(True)
        self.client.read_max = 7
        await self.service.pause(False)
        await self.service.tick(20)
        self.assertEqual(self.service.state.pending(), {})
        self.assertFalse(any(e.kind == 'ring' for e in self.events))

    async def test_deleted_message_without_chat_id(self):
        self.pending()
        self.service.state.receive(-10099, 7, self.start + timedelta(seconds=1), 0, self.gen)
        await self.service.on_deleted(NS(chat_id=None, deleted_ids=[7]))
        self.assertIn(-10099, self.service.state.pending())
        self.client.existing = set()
        await self.service.sync_pending(self.gen)
        self.assertNotIn(1, self.service.state.pending())

    async def test_chat_pagination_and_forum_exclusion(self):
        for i in range(120):
            entity = NS(forum=(i == 5), broadcast=(i == 6), megagroup=True)
            self.client.dialogs.append(NS(id=-(10000+i), name='같은 이름', entity=entity,
                input_entity=types.InputPeerChannel(i+1, 123), is_user=False, is_group=True,
                dialog=NS(top_message=10, read_inbox_max_id=5)))
        chats = await self.service.load_chats()
        self.assertEqual(len(chats), 120)
        self.assertFalse(chats[5].supported)
        self.assertTrue(chats[6].supported)

    async def test_existing_messages_ignored_after_start(self):
        self.client.dialogs = [NS(id=1, name='A', entity=NS(forum=False),
            input_entity=types.InputPeerUser(1, 1), is_user=True, is_group=False,
            dialog=NS(top_message=7, read_inbox_max_id=0))]
        await self.service.start_monitor(Settings())
        event = self.incoming()
        event.date = datetime.now(timezone.utc)
        await self.service.on_new(event)
        self.assertEqual(self.service.state.pending(), {})

    async def test_auth_code_password_and_retry(self):
        self.client.authorized = False
        await self.service.connect('+8200000000')
        self.assertEqual(self.events[-1].kind, 'auth_code')
        self.client.signin_error = errors.SessionPasswordNeededError(None)
        await self.service.submit_code('12345')
        self.assertEqual(self.events[-1].kind, 'auth_password')
        self.client.signin_error = errors.PasswordHashInvalidError(None)
        await self.service.submit_password('fake')
        self.assertEqual(self.events[-1].kind, 'error')
        self.client.signin_error = None
        await self.service.submit_password('fake')
        self.assertTrue(self.service.authorized)
        self.assertTrue(any(e.kind == 'authorized' for e in self.events))

    async def test_expired_saved_session_requests_phone_before_sending_code(self):
        self.client.authorized = False
        self.service.authorized = False
        await self.service.connect('')
        self.assertFalse(any(e.kind == 'auth_code' for e in self.events))
        self.assertTrue(any(e.kind == 'error' and '전화번호' in e.payload for e in self.events))

    async def test_invalid_code_does_not_leak_code(self):
        self.client.authorized = False
        await self.service.connect('+8200000000')
        for error in (errors.PhoneCodeInvalidError(None), errors.PhoneCodeExpiredError(None)):
            self.client.signin_error = error
            await self.service.submit_code('private-code')
            self.assertEqual(self.events[-1].kind, 'error')
        self.assertNotIn('private-code', repr(self.events))

    async def test_logout_clears_pending(self):
        self.pending()
        await self.service.logout()
        self.assertEqual(self.service.state.pending(), {})
        self.assertFalse(self.service.authorized)

    async def test_terminal_disconnect_reconnects_and_rechecks_reads(self):
        self.pending()
        self.client.connected = False
        self.client.read_max = 7
        await self.service.tick(10)
        self.assertTrue(self.client.connected)
        await self.service.tick(20)
        self.assertEqual(self.service.state.pending(), {})
        self.assertFalse(any(e.kind == 'ring' for e in self.events))

    async def test_service_replacement_keeps_generation_monotonic(self):
        worker = TelegramWorker.__new__(TelegramWorker)
        worker.events = Queue()
        worker.session_path = Path('unused-test-session')
        worker.service = self.service
        self.service.state.generation = 9
        replacement = FakeClient()
        actions = []
        worker._submit = actions.append
        with patch('telegram_alarm.telegram_client.TelegramClient', return_value=replacement):
            worker.connect(1, 'a'*32, '+8200000000')
            await actions[0]()
        await worker.service.start_monitor(Settings())
        self.assertGreater(worker.service.state.generation, 9)

    async def test_unchecked_message_cannot_inherit_confirmation(self):
        self.pending()
        self.client.read_max = 7
        self.client.on_request = lambda: self.service.state.receive(
            2, 8, self.start + timedelta(seconds=1), 1, self.gen)
        await self.service.tick(20)
        self.assertEqual(self.service.state.pending(), {2: frozenset({8})})
        self.assertFalse(any(e.kind == 'ring' for e in self.events))
        self.client.on_request = None
        self.client.read_max = 8
        await self.service.tick(30)
        self.assertFalse(any(e.kind == 'ring' for e in self.events))

    async def test_failed_logout_preserves_retryable_authorized_state(self):
        self.client.logout_ok = False
        await self.service.logout()
        self.assertTrue(self.service.authorized)
        self.assertFalse(any(e.kind == 'authorized' and e.payload is False for e in self.events))
        self.assertTrue(any(e.kind == 'error' and '로그아웃' in e.payload for e in self.events))
