import re
import time
import tkinter as tk
import webbrowser
from dataclasses import replace
from pathlib import Path
from queue import Empty, Queue
from tkinter import filedialog, messagebox, ttk

from .model import Settings
from .sound import AlarmSound, SOUND_LABELS
from .storage import (data_directory, load_connection, load_settings, save_connection,
                      save_settings, acquire_instance_lock, release_instance_lock)
from .telegram_client import TelegramWorker


class AlarmApp:
    def __init__(self, root, worker, settings_path: Path, sound):
        self.root, self.worker, self.settings_path, self.sound = root, worker, settings_path, sound
        self.closed = False
        self.authorized = False
        self.active = False
        self.paused = False
        self.ready = False
        self.count = 0
        self.generation = 0
        self.expected = None
        self.chats = []
        self.auth_stage = 'code'
        self.pending_connection = None
        initial_status = '계정 연결 후 감시를 시작하세요.'
        try:
            settings = load_settings(settings_path)
        except (ValueError, OSError) as exc:
            settings = Settings()
            initial_status = str(exc)
        self.selected_ids = set(settings.selected_ids)
        self.saved_settings = settings
        self.custom_sound = settings.custom_sound
        self.sound_choice = tk.StringVar(value=SOUND_LABELS[settings.sound])
        self.sound_file_label = tk.StringVar(value='저장된 사용자 음원' if self.custom_sound else 'WAV·MP3 파일을 선택할 수 있습니다.')
        try:
            self.sound.configure(settings.sound, settings.custom_sound)
        except ValueError as exc:
            initial_status = str(exc)
        self.mode = tk.StringVar(value=settings.mode)
        self.interval = tk.StringVar(value=str(settings.interval_seconds))
        self.search = tk.StringVar()
        self.selection_notice = tk.StringVar()
        self.status = tk.StringVar(value=initial_status)
        self.summary = tk.StringVar(value='감시 대기')
        self.detail = tk.StringVar(value='새 메시지가 도착하면 이곳에 표시됩니다.')
        api_id, api_hash = load_connection(settings_path.with_name('connection.json'))
        self.api_id = tk.StringVar(value=str(api_id))
        self.api_hash = tk.StringVar(value=api_hash)
        self.phone = tk.StringVar()
        self.auth_value = tk.StringVar()
        self._build()
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.poll_id = self.root.after(100, self._poll)
        if api_id and api_hash and settings_path.with_name('telegram.session').exists():
            self.connect()

    def _build(self):
        self.root.title('텔레그램 반복 알람')
        self.root.geometry('820x810')
        self.root.minsize(750, 740)
        self.root.option_add('*Font', ('맑은 고딕', 10))
        style = ttk.Style(self.root)
        if 'vista' in style.theme_names():
            style.theme_use('vista')
        style.configure('Title.TLabel', font=('맑은 고딕', 21, 'bold'))
        style.configure('Summary.TLabel', font=('맑은 고딕', 15, 'bold'), foreground='#12665c')
        style.configure('Muted.TLabel', foreground='#59666b')
        style.configure('Treeview', rowheight=29)
        outer = ttk.Frame(self.root, padding=22)
        outer.pack(fill='both', expand=True)
        ttk.Label(outer, text='텔레그램 반복 알람', style='Title.TLabel').pack(anchor='w')
        ttk.Label(outer, text='PC나 휴대폰에서 읽으면 알람이 멈춥니다.',
                  style='Muted.TLabel').pack(anchor='w', pady=(4, 16))
        self.tabs = ttk.Notebook(outer)
        self.tabs.pack(fill='both', expand=True)
        alarm_tab = ttk.Frame(self.tabs, padding=16)
        account_tab = ttk.Frame(self.tabs, padding=18)
        self.tabs.add(alarm_tab, text='  알림 설정  ')
        self.tabs.add(account_tab, text='  계정 연결  ')
        self.tabs.select(account_tab)
        self.account_tab, self.alarm_tab = account_tab, alarm_tab
        target = ttk.Frame(alarm_tab)
        target.pack(fill='x')
        ttk.Label(target, text='알림 대상').pack(side='left', padx=(0, 16))
        ttk.Radiobutton(target, text='전체 채팅', variable=self.mode, value='all').pack(side='left')
        ttk.Radiobutton(target, text='선택한 채팅만', variable=self.mode, value='selected').pack(side='left', padx=18)
        ttk.Label(alarm_tab, text='전체 모드는 음소거·보관 채팅도 포함합니다. 주제가 있는 그룹은 제외됩니다.',
                  style='Muted.TLabel', wraplength=620).pack(anchor='w', pady=(8, 12))
        searchbar = ttk.Frame(alarm_tab)
        searchbar.pack(fill='x', pady=(0, 8))
        ttk.Label(searchbar, text='채팅 검색').pack(side='left', padx=(0, 10))
        ttk.Entry(searchbar, textvariable=self.search).pack(side='left', fill='x', expand=True)
        self.refresh_btn = ttk.Button(searchbar, text='목록 새로고침', command=self.worker.refresh_chats, state='disabled')
        self.refresh_btn.pack(side='left', padx=(8, 0))
        self.search.trace_add('write', lambda *_: self.render_chats())
        listing = ttk.Frame(alarm_tab)
        listing.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(listing, columns=('selected', 'title', 'kind', 'id'), show='headings', selectmode='browse', height=7)
        for column, label, width in [('selected', '선택', 45), ('title', '채팅 이름', 280), ('kind', '종류', 105), ('id', '채팅 ID', 145)]:
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, minwidth=width if column != 'title' else 150,
                             stretch=(column == 'title'), anchor='w' if column == 'title' else 'center')
        self.tree.tag_configure('unsupported', foreground='#8b9296')
        scroll = ttk.Scrollbar(listing, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.tree.bind('<ButtonRelease-1>', self._tree_click)
        self.tree.bind('<space>', self._tree_space)
        ttk.Label(alarm_tab, textvariable=self.selection_notice, style='Muted.TLabel',
                  wraplength=620).pack(anchor='w', pady=(4, 0))
        settings_row = ttk.Frame(alarm_tab)
        settings_row.pack(fill='x', pady=(13, 10))
        ttk.Label(settings_row, text='반복 간격').pack(side='left')
        ttk.Spinbox(settings_row, from_=3, to=3600, textvariable=self.interval, width=7).pack(side='left', padx=10)
        ttk.Label(settings_row, text='초').pack(side='left')
        sounds = ttk.Frame(alarm_tab)
        sounds.pack(fill='x', pady=(0, 7))
        ttk.Label(sounds, text='알람음').pack(side='left', padx=(0, 12))
        self.sound_combo = ttk.Combobox(sounds, textvariable=self.sound_choice,
                                       values=list(SOUND_LABELS.values()), state='readonly', width=15)
        self.sound_combo.pack(side='left')
        self.sound_combo.bind('<<ComboboxSelected>>', lambda _: self.select_sound())
        ttk.Button(sounds, text='내 소리 불러오기…', command=self.import_sound).pack(side='left', padx=8)
        ttk.Button(sounds, text='미리 듣기', command=self.test_sound).pack(side='left')
        ttk.Button(sounds, text='소리 멈춤', command=self.sound.stop).pack(side='left', padx=(8, 0))
        ttk.Label(alarm_tab, textvariable=self.sound_file_label, style='Muted.TLabel',
                  wraplength=640).pack(anchor='w', pady=(0, 10))
        controls = ttk.Frame(alarm_tab)
        controls.pack(fill='x')
        self.start_btn = ttk.Button(controls, text='감시 시작 / 설정 적용', command=self.start, state='disabled')
        self.start_btn.pack(side='left')
        self.pause_btn = ttk.Button(controls, text='일시정지', command=self.toggle_pause, state='disabled')
        self.pause_btn.pack(side='left', padx=8)
        self.stop_btn = ttk.Button(controls, text='감시 종료', command=self.stop, state='disabled')
        self.stop_btn.pack(side='left')
        ttk.Label(alarm_tab, text='설정 적용 시 새로 감시합니다. 최소화하면 계속 동작하고, 창을 닫으면 종료됩니다.',
                  style='Muted.TLabel', wraplength=620).pack(anchor='w', pady=(9, 0))

        ttk.Label(account_tab, text='이 PC에서 처음 한 번 연결하세요.', font=('맑은 고딕', 13, 'bold')).grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
        ttk.Label(account_tab, text='API ID와 API hash는 본인 계정의 Telegram API 설정에서 발급받습니다.',
                  wraplength=590, style='Muted.TLabel').grid(row=1, column=0, columnspan=2, sticky='w')
        ttk.Button(account_tab, text='Telegram API 발급 페이지 열기',
                   command=lambda: webbrowser.open('https://my.telegram.org/apps')).grid(row=2, column=0, columnspan=2, sticky='w', pady=(8, 18))
        for row, label, variable, hidden in [(3, 'API ID', self.api_id, False),
                                             (4, 'API hash', self.api_hash, True),
                                             (5, '전화번호', self.phone, False)]:
            ttk.Label(account_tab, text=label).grid(row=row, column=0, sticky='w', pady=7, padx=(0, 20))
            ttk.Entry(account_tab, textvariable=variable, show='•' if hidden else '').grid(row=row, column=1, sticky='ew')
        account_tab.columnconfigure(1, weight=1)
        ttk.Label(account_tab, text='국가번호를 포함해 입력하세요. 예: +821012345678\n이 PC에 저장된 로그인 세션이 있으면 전화번호를 비워도 됩니다.',
                  style='Muted.TLabel', wraplength=550).grid(row=6, column=1, sticky='w', pady=(2, 10))
        self.connect_btn = ttk.Button(account_tab, text='연결 / 인증번호 다시 받기', command=self.connect)
        self.connect_btn.grid(row=7, column=1, sticky='w')
        self.auth_label = ttk.Label(account_tab, text='인증번호')
        self.auth_label.grid(row=8, column=0, sticky='w', pady=(22, 8))
        self.auth_entry = ttk.Entry(account_tab, textvariable=self.auth_value)
        self.auth_entry.grid(row=8, column=1, sticky='ew', pady=(22, 8))
        self.auth_btn = ttk.Button(account_tab, text='인증 확인', command=self.submit_auth, state='disabled')
        self.auth_btn.grid(row=9, column=1, sticky='w')
        self.logout_btn = ttk.Button(account_tab, text='이 PC에서 로그아웃', command=self.logout, state='disabled')
        self.logout_btn.grid(row=10, column=1, sticky='w', pady=(18, 0))
        ttk.Label(account_tab, text='인증번호와 비밀번호는 저장하지 않습니다.\n메시지를 보내거나 대신 읽음 처리하지 않습니다.',
                  style='Muted.TLabel').grid(row=11, column=0, columnspan=2, sticky='w', pady=(20, 0))
        ttk.Separator(outer).pack(fill='x', pady=(16, 12))
        ttk.Label(outer, textvariable=self.summary, style='Summary.TLabel').pack(anchor='w')
        ttk.Label(outer, textvariable=self.detail, wraplength=730).pack(anchor='w', pady=4)
        ttk.Label(outer, textvariable=self.status, style='Muted.TLabel', wraplength=730).pack(anchor='w')

    def render_chats(self):
        children = self.tree.get_children()
        if children:
            self.tree.delete(*children)
        query = self.search.get().casefold()
        for chat in self.chats:
            if query and query not in chat.title.casefold() and query not in str(chat.id):
                continue
            mark = '☑' if chat.id in self.selected_ids else '☐'
            self.tree.insert('', 'end', iid=str(chat.id),
                             values=(mark if chat.supported else '—', chat.title,
                                     chat.kind if chat.supported else '주제 그룹 제외', str(chat.id)),
                             tags=() if chat.supported else ('unsupported',))

    def toggle_chat(self, cid):
        chat = next((c for c in self.chats if c.id == cid), None)
        if not chat or not chat.supported:
            return
        if cid in self.selected_ids:
            self.selected_ids.remove(cid)
        else:
            self.selected_ids.add(cid)
        self.render_chats()

    def _tree_click(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            self.toggle_chat(int(row))

    def _tree_space(self, event):
        selected = self.tree.selection()
        if selected:
            self.toggle_chat(int(selected[0]))
        return 'break'

    def connect(self):
        try:
            api_id = int(self.api_id.get().strip())
            api_hash = self.api_hash.get().strip()
            phone = self.phone.get().strip().replace(' ', '').replace('-', '')
            if api_id <= 0 or not re.fullmatch(r'[a-fA-F0-9]{32}', api_hash):
                raise ValueError('API ID와 32자리 API hash를 확인해 주세요.')
            if not phone and not self.settings_path.with_name('telegram.session').exists():
                raise ValueError('첫 연결에는 국가번호를 포함한 전화번호가 필요합니다.')
            if phone and not re.fullmatch(r'\+\d{7,15}', phone):
                raise ValueError('전화번호는 +82처럼 국가번호를 포함해 입력해 주세요.')
            self.pending_connection = (api_id, api_hash)
            self.connect_btn.configure(state='disabled')
            self.auth_btn.configure(state='disabled')
            self.auth_value.set('')
            self.status.set('연결하는 중…')
            self.worker.connect(api_id, api_hash, phone)
        except (ValueError, OSError) as exc:
            self.status.set(str(exc) if not isinstance(exc, ValueError) or str(exc).startswith('API') else 'API ID와 전화번호 형식을 확인해 주세요.')

    def submit_auth(self):
        value = self.auth_value.get()
        self.auth_value.set('')
        if not value:
            self.status.set('인증번호 또는 비밀번호를 입력해 주세요.')
            return
        self.auth_btn.configure(state='disabled')
        if self.auth_stage == 'password':
            self.worker.submit_password(value)
        else:
            self.worker.submit_code(value.strip())

    def start(self):
        if not self.authorized:
            self.tabs.select(self.account_tab)
            return
        try:
            preset = next(key for key, label in SOUND_LABELS.items() if label == self.sound_choice.get())
            settings = Settings(self.mode.get(), frozenset(self.selected_ids), int(self.interval.get()),
                                preset, self.custom_sound)
            settings.validate()
            self.sound.configure(preset, self.custom_sound)
            if settings.mode == 'selected' and not settings.selected_ids:
                raise ValueError('채팅을 하나 이상 선택해 주세요.')
            save_settings(self.settings_path, settings)
            self.saved_settings = settings
        except (ValueError, OSError) as exc:
            self.status.set(str(exc) if not str(exc).startswith('invalid literal') else '반복 간격은 3~3600초 정수로 입력해 주세요.')
            return
        self.sound.stop()
        self.expected = {'active': True, 'after': self.generation}
        self.active = False
        self.worker.start_monitor(settings)

    def toggle_pause(self):
        self.paused = not self.paused
        self.sound.stop()
        self.expected = {'paused': self.paused}
        self.worker.pause(self.paused)
        self.pause_btn.configure(text='다시 울리기' if self.paused else '일시정지')

    def stop(self):
        self.active = False
        self.expected = {'active': False}
        self.sound.stop()
        self.worker.stop_monitor()

    def logout(self):
        self.stop()
        self.worker.logout()

    def test_sound(self):
        try:
            preset = next(key for key, label in SOUND_LABELS.items() if label == self.sound_choice.get())
            self.sound.configure(preset, self.custom_sound)
            self.sound.play()
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.set(str(exc) if isinstance(exc, (ValueError, RuntimeError)) else '소리 파일을 열 수 없습니다. 파일과 출력 장치를 확인해 주세요.')

    def select_sound(self):
        try:
            preset = next(key for key, label in SOUND_LABELS.items() if label == self.sound_choice.get())
            self.sound.configure(preset, self.custom_sound)
            updated = replace(self.saved_settings, sound=preset, custom_sound=self.custom_sound)
            save_settings(self.settings_path, updated)
            self.saved_settings = updated
            self.sound.stop()
            self.status.set('알람음을 저장했습니다. 미리 듣기로 확인하세요.')
        except (ValueError, OSError, RuntimeError) as exc:
            self.sound_choice.set(SOUND_LABELS[self.saved_settings.sound])
            self.status.set(str(exc))

    def import_sound(self):
        path = filedialog.askopenfilename(parent=self.root, title='내 알람음 선택',
                                         filetypes=[('오디오 파일', '*.wav *.mp3'), ('WAV', '*.wav'), ('MP3', '*.mp3')])
        if not path:
            return
        try:
            self.custom_sound = self.sound.import_file(Path(path))
            self.sound_choice.set(SOUND_LABELS['custom'])
            self.sound_file_label.set('내 소리: ' + Path(path).name + ' · 이 PC에 복사해 보관합니다.')
            self.select_sound()
        except (ValueError, OSError, RuntimeError) as exc:
            self.status.set(str(exc))

    def drain_events(self):
        rings = []
        while True:
            try:
                event = self.worker.events.get_nowait()
            except Empty:
                break
            kind, payload = event.kind, event.payload
            if kind in ('status', 'error'):
                self.status.set(payload)
                if kind == 'error':
                    self.connect_btn.configure(state='normal' if not self.authorized else 'disabled')
                    self.auth_btn.configure(state='normal' if not self.authorized else 'disabled')
            elif kind in ('auth_code', 'auth_password'):
                self.auth_stage = 'password' if kind == 'auth_password' else 'code'
                self.auth_label.configure(text='2단계 비밀번호' if self.auth_stage == 'password' else '인증번호')
                self.auth_entry.configure(show='•' if self.auth_stage == 'password' else '')
                self.auth_btn.configure(state='normal')
                self.connect_btn.configure(state='normal')
                self.status.set('2단계 인증 비밀번호를 입력하세요.' if self.auth_stage == 'password' else '텔레그램 앱에 도착한 인증번호를 입력하세요.')
            elif kind == 'authorized':
                self.authorized = bool(payload)
                state = 'normal' if self.authorized else 'disabled'
                for button in (self.start_btn, self.refresh_btn, self.logout_btn):
                    button.configure(state=state)
                self.connect_btn.configure(state='disabled' if self.authorized else 'normal')
                self.auth_btn.configure(state='disabled')
                self.auth_value.set('')
                self.phone.set('')
                if self.authorized:
                    if self.pending_connection:
                        try:
                            save_connection(self.settings_path.with_name('connection.json'), *self.pending_connection)
                        except OSError:
                            self.status.set('로그인했지만 연결 설정을 저장하지 못했습니다.')
                    self.tabs.select(self.alarm_tab)
                else:
                    self.active = False
                    self.count = 0
                    self.sound.stop()
            elif kind == 'chats':
                self.chats = payload
                available = {c.id for c in self.chats if c.supported}
                removed = self.selected_ids - available
                if removed:
                    self.selected_ids.intersection_update(available)
                    self.selection_notice.set(f'사용할 수 없는 채팅 {len(removed)}개를 선택 목록에서 제외했습니다.')
                self.render_chats()
            elif kind == 'pending':
                if event.generation < self.generation:
                    continue
                if self.expected:
                    after = self.expected.get('after', -1)
                    if event.generation <= after or any(payload.get(k) != v for k, v in self.expected.items() if k != 'after'):
                        continue
                    self.expected = None
                self.generation = event.generation
                self.active, self.paused, self.ready = payload['active'], payload['paused'], payload['ready']
                self.count = payload['count']
                self.summary.set(f'읽지 않은 새 메시지 {self.count}개' if self.active else '감시 대기')
                names = payload['chats']
                self.detail.set(' · '.join(names[:4]) + (f' 외 {len(names)-4}개 채팅' if len(names) > 4 else '') if names else '알람 대상 메시지가 없습니다.')
                self.pause_btn.configure(state='normal' if self.active else 'disabled', text='다시 울리기' if self.paused else '일시정지')
                self.stop_btn.configure(state='normal' if self.active else 'disabled')
                if not self.active or self.paused or not self.ready or not self.count:
                    self.sound.stop()
            elif kind == 'ring':
                rings.append(event)
        if (not self.expected and self.active and not self.paused and self.ready and self.count
                and any(e.generation == self.generation and time.monotonic() - e.payload < 2 for e in rings)):
            self.test_sound()

    def _poll(self):
        if not self.closed:
            self.drain_events()
            self.poll_id = self.root.after(100, self._poll)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.root.after_cancel(self.poll_id)
        self.sound.stop()
        self.worker.close()
        self.root.destroy()


def main():
    root = tk.Tk()
    root.withdraw()
    folder = data_directory()
    handle = acquire_instance_lock(folder)
    if handle is None:
        messagebox.showinfo('텔레그램 반복 알람', '이미 실행 중입니다. 작업 표시줄에서 기존 창을 열어 주세요.', parent=root)
        root.destroy()
        return
    try:
        worker = TelegramWorker(Queue(), folder / 'telegram.session')
        AlarmApp(root, worker, folder / 'settings.json', AlarmSound(folder))
        root.deiconify()
        root.mainloop()
    finally:
        release_instance_lock(handle)
