import asyncio
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue

from telethon import TelegramClient, errors, events, functions, types

from .model import AlarmState, Settings


@dataclass(frozen=True)
class ChatInfo:
    id: int
    title: str
    kind: str
    supported: bool = True
    reason: str = ''


@dataclass(frozen=True)
class WorkerEvent:
    kind: str
    generation: int
    payload: object = None


class TelegramService:
    """All state and Telegram operations belong to one asyncio loop."""

    def __init__(self, client, emit):
        self.client = client
        self.emit = emit
        self.state = AlarmState()
        self.chats = {}
        self.peers = {}
        self.baselines = {}
        self.authorized = False
        self.ready = False
        self.phone = ''
        self.phone_code_hash = None
        self.retry_until = 0.0
        self.last_sync = 0.0
        self.needs_recovery = False
        self.reconnect_delay = 5
        self.confirmed = {}
        self._sync_lock = asyncio.Lock()
        client.add_event_handler(self.on_new, events.NewMessage(incoming=True))
        client.add_event_handler(self.on_read, events.MessageRead(inbox=True))
        client.add_event_handler(self.on_deleted, events.MessageDeleted())

    def event(self, kind, payload=None):
        self.emit(WorkerEvent(kind, self.state.generation, payload))

    def publish(self):
        pending = self.state.pending()
        self.event('pending', {
            'active': self.state.active, 'paused': self.state.paused, 'ready': self.ready,
            'count': sum(map(len, pending.values())),
            'chats': [self.chats[c].title if c in self.chats else str(c) for c in pending],
        })

    def report_error(self, exc):
        if isinstance(exc, errors.FloodWaitError):
            self.retry_until = time.monotonic() + exc.seconds
            message = f'텔레그램 요청 대기: {exc.seconds}초 뒤 다시 시도해 주세요.'
        elif isinstance(exc, errors.PhoneCodeInvalidError):
            message = '인증번호가 올바르지 않습니다. 다시 입력해 주세요.'
        elif isinstance(exc, errors.PhoneCodeExpiredError):
            message = '인증번호가 만료되었습니다. 연결 버튼으로 다시 요청해 주세요.'
        elif isinstance(exc, errors.PasswordHashInvalidError):
            message = '2단계 인증 비밀번호가 올바르지 않습니다.'
        elif isinstance(exc, (errors.AuthKeyUnregisteredError, errors.SessionRevokedError)):
            self.authorized = False
            self.state.stop()
            self.event('authorized', False)
            message = '세션이 해제되었습니다. 다시 로그인해 주세요.'
        elif isinstance(exc, (TimeoutError, OSError, ConnectionError)):
            message = '연결을 확인할 수 없습니다. 네트워크 복구 후 다시 확인합니다.'
        else:
            # Exception values can contain phone numbers or authorization inputs.
            message = f'요청을 처리하지 못했습니다 ({type(exc).__name__}). 다시 시도해 주세요.'
        self.event('error', message)

    async def connect(self, phone):
        self.phone = phone
        self.event('status', '텔레그램에 연결하는 중…')
        try:
            await asyncio.wait_for(self.client.connect(), 20)
            if await self.client.is_user_authorized():
                await self.authenticated()
            elif not phone:
                self.event('error', '저장된 세션이 만료되었습니다. 전화번호를 입력하고 다시 연결해 주세요.')
            else:
                result = await self.client.send_code_request(phone)
                self.phone_code_hash = result.phone_code_hash
                self.event('auth_code')
        except Exception as exc:
            self.report_error(exc)

    async def submit_code(self, code):
        try:
            await self.client.sign_in(phone=self.phone, code=code,
                                      phone_code_hash=self.phone_code_hash)
            await self.authenticated()
        except errors.SessionPasswordNeededError:
            self.event('auth_password')
        except Exception as exc:
            self.report_error(exc)

    async def submit_password(self, password):
        try:
            await self.client.sign_in(password=password)
            await self.authenticated()
        except Exception as exc:
            self.report_error(exc)

    async def authenticated(self):
        self.authorized = True
        self.phone_code_hash = None
        self.event('authorized', True)
        await self.load_chats()
        self.event('status', '연결됨 · 대상을 설정하고 감시 시작을 누르세요.')

    async def load_chats(self):
        chats = {}
        peers = {}
        baselines = {}
        async for dialog in self.client.iter_dialogs():
            entity = dialog.entity
            forum = bool(getattr(entity, 'forum', False))
            supported = not forum
            kind = '개인' if dialog.is_user else ('채널' if getattr(entity, 'broadcast', False) else '그룹')
            info = ChatInfo(dialog.id, dialog.name or str(dialog.id), kind, supported,
                            '주제가 있는 그룹은 지원하지 않음' if forum else '')
            chats[dialog.id] = info
            peers[dialog.id] = dialog.input_entity
            baselines[dialog.id] = getattr(dialog.dialog, 'top_message', 0)
        self.chats = chats
        self.peers.update(peers)
        self._loaded_baselines = baselines
        result = list(chats.values())
        self.event('chats', result)
        return result

    async def start_monitor(self, settings):
        settings.validate()
        if settings.mode == 'selected' and not settings.selected_ids:
            raise ValueError('채팅을 하나 이상 선택해 주세요.')
        self.state.stop()
        token = self.state.generation
        self.ready = False
        self.publish()
        self.event('status', '감시 준비 중 · 현재 채팅 상태를 확인합니다…')
        await self.load_chats()
        if token != self.state.generation:
            return
        selected = settings.selected_ids
        if settings.mode == 'selected' and any(
            key not in self.chats or not self.chats[key].supported for key in selected
        ):
            raise ValueError('선택한 채팅 중 사용할 수 없는 채팅이 있습니다. 선택을 확인해 주세요.')
        self.baselines = self._loaded_baselines.copy()
        self.state.start(settings, datetime.now(timezone.utc).replace(microsecond=0))
        self.ready = True
        self.last_sync = 0.0
        self.needs_recovery = False
        self.event('status', '감시 중 · 지금부터 도착하는 메시지를 확인합니다.')
        self.publish()

    async def on_new(self, event):
        generation = self.state.generation
        if not self.state.active or event.out or getattr(event.message, 'action', None):
            return
        cid = event.chat_id
        if cid is None or event.id <= self.baselines.get(cid, 0):
            return
        if self.state.settings.mode == 'selected' and cid not in self.state.settings.selected_ids:
            return
        if cid not in self.chats and cid not in self.peers:
            try:
                entity = await event.get_chat()
                if getattr(entity, 'forum', False):
                    return
                self.peers[cid] = await event.get_input_chat()
                title = getattr(entity, 'title', None) or getattr(entity, 'first_name', None) or str(cid)
                self.chats[cid] = ChatInfo(cid, title, '채팅')
            except Exception as exc:
                self.report_error(exc)
                return
        if cid in self.chats and not self.chats[cid].supported:
            return
        self.state.receive(cid, event.id, event.date, time.monotonic(), generation)
        self.publish()

    async def on_read(self, event):
        if event.inbox and not event.contents and event.chat_id is not None:
            self.state.read(event.chat_id, event.max_id)
            self.publish()

    async def on_deleted(self, event):
        if event.chat_id is not None:
            self.state.delete(event.chat_id, set(event.deleted_ids))
            self.publish()
        # Some deletion updates have no chat ID: refresh, never guess a channel.
        self.last_sync = 0.0

    async def sync_pending(self, generation):
        async with self._sync_lock:
            self.confirmed = {}
            if generation != self.state.generation or not self.client.is_connected():
                self.ready = False
                return False
            snapshot = self.state.pending()
            try:
                async with asyncio.timeout(20):
                    for cid, ids in snapshot.items():
                        peer = self.peers.get(cid)
                        if peer is None:
                            peer = await self.client.get_input_entity(cid)
                            self.peers[cid] = peer
                        result = await self.client(functions.messages.GetPeerDialogsRequest(
                            [types.InputDialogPeer(peer)]))
                        if not result.dialogs:
                            raise ConnectionError('Chat state unavailable')
                        read_max = result.dialogs[0].read_inbox_max_id
                        existing = set()
                        remaining = sorted(i for i in ids if i > read_max)
                        for offset in range(0, len(remaining), 100):
                            messages = await self.client.get_messages(peer, ids=remaining[offset:offset+100])
                            existing.update(m.id for m in messages
                                            if m is not None and not isinstance(m, types.MessageEmpty))
                        self.state.reconcile(cid, set(ids), existing, read_max, generation)
                        if generation == self.state.generation:
                            self.confirmed[cid] = existing
                if generation != self.state.generation:
                    return False
                self.ready = True
                self.last_sync = time.monotonic()
                self.publish()
                return True
            except Exception as exc:
                self.ready = False
                self.retry_until = max(self.retry_until, time.monotonic() + 5)
                self.report_error(exc)
                self.publish()
                return False

    async def tick(self, now=None):
        now = time.monotonic() if now is None else now
        if not self.authorized or not self.state.active:
            return
        if not self.client.is_connected():
            self.ready = False
            self.needs_recovery = True
            self.event('status', '연결 복구를 기다리는 중 · 알람 보류')
            self.publish()
            if now >= self.retry_until:
                try:
                    async with asyncio.timeout(20):
                        await self.client.connect()
                        if not await self.client.is_user_authorized():
                            self.authorized = False
                            self.state.stop()
                            self.event('authorized', False)
                            self.event('error', '세션이 해제되었습니다. 다시 로그인해 주세요.')
                            self.publish()
                            return
                    self.reconnect_delay = 5
                    self.event('status', '다시 연결됨 · 읽음 상태를 확인하는 중…')
                except Exception as exc:
                    self.retry_until = time.monotonic() + self.reconnect_delay
                    self.reconnect_delay = min(60, self.reconnect_delay * 2)
                    self.report_error(exc)
            return
        if now < self.retry_until:
            return
        generation = self.state.generation
        if self.needs_recovery:
            self.ready = False
            try:
                await asyncio.wait_for(self.client.catch_up(), 20)
                if not await self.sync_pending(generation):
                    return
                self.needs_recovery = False
                self.event('status', '연결 복구됨 · 일시정지 중' if self.state.paused else '연결 복구됨 · 감시 중')
            except Exception as exc:
                self.report_error(exc)
                self.retry_until = time.monotonic() + 5
                return
        due = self.state.due(now)
        if self.state.pending() and (due or not self.ready or now - self.last_sync >= 5):
            if not await self.sync_pending(generation):
                return
        if (due and generation == self.state.generation and self.ready
                and self.client.is_connected() and self.state.due(now)
                and any(ids & self.confirmed.get(cid, set())
                        for cid, ids in self.state.pending().items())):
            self.state.mark_rang(now)
            self.event('ring', time.monotonic())

    async def pause(self, paused):
        self.state.set_paused(True)
        self.publish()
        if not paused and await self.sync_pending(self.state.generation):
            self.state.set_paused(False)
        self.event('status', '일시정지됨' if self.state.paused else '감시 중')
        self.publish()

    async def stop_monitor(self):
        self.state.stop()
        self.ready = False
        self.event('status', '감시 종료 · 다시 시작하면 이후의 새 메시지만 알립니다.')
        self.publish()

    async def logout(self):
        await self.stop_monitor()
        if not await self.client.log_out():
            self.event('error', '로그아웃에 실패했습니다. 세션이 유지되어 있습니다. 연결을 확인하고 다시 시도해 주세요.')
            return
        self.authorized = False
        self.event('authorized', False)
        self.event('chats', [])
        self.event('status', '로그아웃됨')

    async def close(self):
        self.state.stop()
        self.ready = False
        self.publish()
        await self.client.disconnect()


class TelegramWorker:
    """Thread boundary: public methods schedule work and never block Tk."""

    def __init__(self, events: Queue, session_path: Path):
        self.events = events
        self.session_path = session_path
        self.service = None
        self._closed = False
        self._loop_ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name='telegram', daemon=True)
        self._thread.start()
        self._loop_ready.wait(5)

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._command_lock = asyncio.Lock()
        self._loop_ready.set()
        self.loop.create_task(self._ticker())
        self.loop.run_forever()
        tasks = asyncio.all_tasks(self.loop)
        for task in tasks:
            task.cancel()
        self.loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
        self.loop.close()

    async def _ticker(self):
        last = time.monotonic()
        while not self._closed:
            await asyncio.sleep(0.5)
            service = self.service
            now = time.monotonic()
            if service:
                if now - last > 10:
                    service.needs_recovery = True
                    service.ready = False
                try:
                    await service.tick()
                except Exception as exc:
                    service.ready = False
                    service.report_error(exc)
            last = now

    def _submit(self, action):
        if self._closed:
            return

        async def guarded():
            async with self._command_lock:
                try:
                    await action()
                except Exception as exc:
                    if self.service:
                        if isinstance(exc, ValueError):
                            self.service.event('error', str(exc))
                        else:
                            self.service.report_error(exc)
                    else:
                        self.events.put(WorkerEvent('error', 0, '연결 준비에 실패했습니다. 다시 시도해 주세요.'))
        asyncio.run_coroutine_threadsafe(guarded(), self.loop)

    def connect(self, api_id, api_hash, phone):
        async def action():
            generation = 0
            if self.service:
                await self.service.close()
                generation = self.service.state.generation
            client = TelegramClient(str(self.session_path), api_id, api_hash,
                                    auto_reconnect=True, connection_retries=5,
                                    request_retries=1, flood_sleep_threshold=0,
                                    device_model='Telegram Repeat Alarm', system_version='Windows',
                                    app_version='1.0.0', receive_updates=True)
            self.service = TelegramService(client, self.events.put)
            self.service.state.generation = generation
            await self.service.connect(phone)
        self._submit(action)

    def _call(self, name, *args):
        async def action():
            if self.service:
                await getattr(self.service, name)(*args)
        self._submit(action)

    def submit_code(self, code):
        self._call('submit_code', code)

    def submit_password(self, password):
        self._call('submit_password', password)

    def refresh_chats(self):
        self._call('load_chats')

    def start_monitor(self, settings):
        self._call('start_monitor', settings)

    def pause(self, paused):
        self._call('pause', paused)

    def stop_monitor(self):
        self._call('stop_monitor')

    def logout(self):
        self._call('logout')

    def close(self):
        if self._closed:
            return
        self._closed = True

        async def shutdown():
            try:
                if self.service:
                    await asyncio.wait_for(self.service.close(), 3)
            finally:
                self.loop.stop()
        asyncio.run_coroutine_threadsafe(shutdown(), self.loop)
