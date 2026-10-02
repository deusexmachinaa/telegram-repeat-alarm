import json
import os
import ctypes
import hashlib
from pathlib import Path

from .model import Settings


def data_directory() -> Path:
    folder = Path(os.environ['LOCALAPPDATA']) / 'TelegramRepeatAlarm'
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def load_settings(path: Path) -> Settings:
    if not path.exists():
        return Settings()
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        result = Settings(raw.get('mode', 'all'), frozenset(raw.get('selected_ids', [])),
                          raw.get('interval_seconds', 10), raw.get('sound', 'bell'),
                          raw.get('custom_sound', ''))
        result.validate()
        return result
    except (TypeError, AttributeError, ValueError) as exc:
        raise ValueError('저장된 설정을 읽을 수 없어 기본값을 사용합니다.') from exc


def save_settings(path: Path, settings: Settings) -> None:
    settings.validate()
    _write(path, {'mode': settings.mode, 'selected_ids': sorted(settings.selected_ids),
                  'interval_seconds': settings.interval_seconds,
                  'sound': settings.sound, 'custom_sound': settings.custom_sound})


def load_connection(path: Path) -> tuple[int | str, str]:
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        return int(raw['api_id']), str(raw['api_hash'])
    except (OSError, ValueError, KeyError, TypeError):
        return '', ''


def save_connection(path: Path, api_id: int, api_hash: str) -> None:
    _write(path, {'api_id': api_id, 'api_hash': api_hash})


def acquire_instance_lock(identity: Path | None = None):
    identity = identity or data_directory()
    suffix = hashlib.sha256(str(identity.resolve()).casefold().encode()).hexdigest()[:24]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, 'Local\\TelegramRepeatAlarm-' + suffix)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        release_instance_lock(handle)
        return None
    return handle


def release_instance_lock(handle):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.restype = ctypes.c_bool
    if handle:
        kernel.CloseHandle(handle)
