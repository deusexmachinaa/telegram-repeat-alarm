from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal


@dataclass(frozen=True)
class Settings:
    mode: Literal['all', 'selected'] = 'all'
    selected_ids: frozenset[int] = field(default_factory=frozenset)
    interval_seconds: int = 10
    sound: str = 'bell'
    custom_sound: str = ''

    def validate(self) -> None:
        if self.mode not in ('all', 'selected'):
            raise ValueError('알림 대상을 선택해 주세요.')
        if type(self.interval_seconds) is not int or not 3 <= self.interval_seconds <= 3600:
            raise ValueError('반복 간격은 3~3600초 사이의 정수로 입력해 주세요.')
        if any(type(value) is not int for value in self.selected_ids):
            raise ValueError('채팅 선택 정보가 올바르지 않습니다.')
        if self.sound not in ('bell', 'clock', 'low', 'custom'):
            raise ValueError('알람음을 선택해 주세요.')
        if self.custom_sound not in ('', 'custom-alarm.wav', 'custom-alarm.mp3'):
            raise ValueError('내 소리 파일 정보가 올바르지 않습니다.')


class AlarmState:
    def __init__(self):
        self.settings = Settings()
        self.generation = 0
        self.active = False
        self.paused = False
        self.started_at = None
        self._pending = {}
        self._read = {}
        self._next_ring = None

    def start(self, settings: Settings, started_at: datetime) -> int:
        settings.validate()
        if settings.mode == 'selected' and not settings.selected_ids:
            raise ValueError('알림을 받을 채팅을 하나 이상 선택해 주세요.')
        self.stop()
        self.settings = settings
        self.started_at = started_at
        self.active = True
        return self.generation

    def stop(self) -> None:
        self.generation += 1
        self.active = False
        self.paused = False
        self._pending.clear()
        self._read.clear()
        self._next_ring = None

    def set_paused(self, paused: bool) -> None:
        self.paused = paused

    def receive(self, chat_id: int, message_id: int, sent_at: datetime,
                now: float, generation: int) -> None:
        if not self.active or generation != self.generation or sent_at < self.started_at:
            return
        if self.settings.mode == 'selected' and chat_id not in self.settings.selected_ids:
            return
        if message_id <= self._read.get(chat_id, 0):
            return
        if not self._pending:
            self._next_ring = now + 3.0
        self._pending.setdefault(chat_id, set()).add(message_id)

    def read(self, chat_id: int, max_id: int) -> None:
        self._read[chat_id] = max(max_id, self._read.get(chat_id, 0))
        if chat_id in self._pending:
            self._pending[chat_id] = {i for i in self._pending[chat_id]
                                      if i > self._read[chat_id]}
        self._prune()

    def delete(self, chat_id: int, message_ids: set[int]) -> None:
        if chat_id in self._pending:
            self._pending[chat_id].difference_update(message_ids)
        self._prune()

    def reconcile(self, chat_id: int, checked_ids: set[int], existing_ids: set[int],
                  read_max_id: int, generation: int) -> None:
        if generation != self.generation:
            return
        self.read(chat_id, read_max_id)
        self.delete(chat_id, checked_ids - existing_ids)

    def _prune(self):
        self._pending = {key: ids for key, ids in self._pending.items() if ids}
        if not self._pending:
            self._next_ring = None

    def pending(self) -> dict[int, frozenset[int]]:
        return {key: frozenset(ids) for key, ids in self._pending.items()}

    def due(self, now: float) -> bool:
        return (self.active and not self.paused and bool(self._pending)
                and self._next_ring is not None and now >= self._next_ring)

    def mark_rang(self, now: float) -> None:
        self._next_ring = now + self.settings.interval_seconds
