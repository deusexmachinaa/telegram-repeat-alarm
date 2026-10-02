import ctypes
import math
import shutil
import struct
import wave
import winsound
from pathlib import Path


SOUND_LABELS = {'bell': '전화벨', 'clock': '알람시계', 'low': '낮은 경고음', 'custom': '내 소리'}


class AlarmSound:
    def __init__(self, folder: Path):
        self.folder = folder
        self.preset = 'bell'
        self.custom_file = ''
        self.alias = f'tgalarm{id(self):x}'
        self.custom_open = False

    def configure(self, preset: str, custom_file: str = '') -> None:
        if preset not in SOUND_LABELS:
            raise ValueError('알람음을 선택해 주세요.')
        if custom_file not in ('', 'custom-alarm.wav', 'custom-alarm.mp3'):
            raise ValueError('소리 파일을 다시 불러와 주세요.')
        if preset == 'custom' and (not custom_file or not (self.folder / custom_file).is_file()):
            raise ValueError('먼저 WAV 또는 MP3 파일을 불러와 주세요.')
        self.preset, self.custom_file = preset, custom_file

    def current_path(self) -> Path:
        return self.folder / (self.custom_file if self.preset == 'custom' else f'preset-{self.preset}-v2.wav')

    def mci(self, command: str) -> str:
        winmm = ctypes.WinDLL('winmm')
        winmm.mciSendStringW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        winmm.mciSendStringW.restype = ctypes.c_uint
        buffer = ctypes.create_unicode_buffer(512)
        error = winmm.mciSendStringW(command, buffer, len(buffer), None)
        if error:
            raise RuntimeError(f'이 음원을 재생할 수 없습니다 (Windows 오류 {error}). 다른 WAV·MP3 파일을 선택해 주세요.')
        return buffer.value

    def import_file(self, source: Path) -> str:
        suffix = source.suffix.lower()
        if suffix not in ('.wav', '.mp3') or not source.is_file():
            raise ValueError('WAV 또는 MP3 파일을 선택해 주세요.')
        check_alias = self.alias + 'check'
        self.mci(f'open "{source.resolve()}" alias {check_alias}')
        try:
            self.mci(f'status {check_alias} length')
        finally:
            self.mci(f'close {check_alias}')
        self.stop()
        self.folder.mkdir(parents=True, exist_ok=True)
        name = 'custom-alarm' + suffix
        destination = self.folder / name
        if source.resolve() != destination.resolve():
            shutil.copy2(source, destination)
        return name

    def _generate(self, path: Path):
        rate = 22050
        frames = bytearray()
        for i in range(int(rate * 2.1)):
            t = i / rate
            if self.preset == 'bell':
                local = t % 0.42
                duration = 0.32
                f = 740 if int(t / 0.42) % 2 == 0 else 990
                tone = (0.7 * math.sin(2*math.pi*f*t) + 0.2 * math.sin(2*math.pi*1.5*f*t)
                        + 0.1 * math.sin(2*math.pi*2*f*t))
                tone *= (0.7 + 0.3 * math.sin(2*math.pi*22*t))
            elif self.preset == 'clock':
                local = t % 0.18
                duration = 0.11
                tone = 0.8 * math.sin(2*math.pi*1200*t) + 0.2 * math.sin(2*math.pi*2400*t)
            else:
                local = t % 0.7
                duration = 0.48
                tone = 0.7 * math.sin(2*math.pi*220*t) + 0.3 * math.sin(2*math.pi*330*t)
            envelope = max(0.0, min(1.0, local / 0.012, (duration-local) / 0.025))
            frames.extend(struct.pack('<h', int(21000 * envelope * tone)))
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), 'wb') as wav:
            wav.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
            wav.writeframes(frames)

    def open_custom(self):
        path = self.current_path()
        self.mci(f'open "{path.resolve()}" alias {self.alias}')
        self.custom_open = True

    def play(self) -> None:
        self.stop()
        if self.preset == 'custom':
            self.open_custom()
            self.mci(f'play {self.alias} from 0')
        else:
            path = self.current_path()
            if not path.exists():
                self._generate(path)
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)

    def stop(self) -> None:
        winsound.PlaySound(None, 0)
        if self.custom_open:
            for action in ('stop', 'close'):
                try:
                    self.mci(f'{action} {self.alias}')
                except RuntimeError:
                    pass
            self.custom_open = False
