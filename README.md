# Telegram Repeat Alarm · 텔레그램 반복 알람

텔레그램의 새 메시지를 읽을 때까지 PC에서 알람을 반복하는 Windows 보조 프로그램입니다. 본인 계정으로 PC나 휴대폰에서 읽으면 알람을 멈춥니다. Telegram의 공식 프로그램은 아닙니다.

## 다운로드

[최신 릴리즈](https://github.com/deusexmachinaa/telegram-repeat-alarm/releases/latest)에서 `TelegramRepeatAlarm.zip`을 받아 압축을 풀고 `TelegramRepeatAlarm.exe`를 실행하세요.

- 대상: Windows 10/11 64비트
- Python이나 개발 도구를 별도로 설치할 필요가 없습니다.
- 최초 한 번 본인의 Telegram API ID·API hash와 전화번호로 연결합니다. 기존 Telegram Desktop 로그인과는 별도입니다.
- 다음 실행에는 저장된 세션으로 자동 연결합니다. **감시 시작 / 설정 적용**을 눌러 감시를 시작하세요.

자세한 연결 및 사용 순서는 [사용방법.md](사용방법.md)를 참고하세요.

## 기능

- 전체 채팅 또는 선택한 여러 채팅의 새 수신 메시지 감시
- 읽지 않은 메시지가 남아 있으면 반복 알람: 기본 10초, 3~3600초 설정
- PC·휴대폰의 본인 읽음 상태 반영, 삭제된 메시지 대조
- 전화벨·알람시계·낮은 경고음 3종과 사용자 WAV·MP3 불러오기
- 미리듣기, 소리 멈춤, 일시정지와 재개
- 한국어 화면, 채팅 검색, 같은 이름의 채팅을 구별하는 ID 표시
- 저장된 로그인 재사용과 연결 복구

## 동작 범위

감시를 시작한 뒤 도착한 새 메시지만 대상입니다. 기존 미확인 메시지와 프로그램 종료 중 도착한 메시지는 소급 알리지 않습니다. 전체 모드는 음소거·보관 채팅도 포함합니다.

개인 대화, 일반 그룹, 일반 채널을 지원합니다. 비밀 대화와 주제가 있는 포럼 그룹은 지원하지 않습니다. 현재 한 계정만 저장하며 계정 전환에는 로그아웃과 새 인증이 필요합니다. 최소화하면 계속 동작하고, 창을 닫으면 종료됩니다.

## 계정과 로컬 데이터

프로그램은 메시지를 보내거나 대신 읽음 처리하지 않습니다. 메시지 본문은 화면에 표시하거나 파일에 저장하지 않습니다. 인증번호와 2단계 비밀번호도 저장하지 않습니다.

로그인 세션, API 연결 정보, 설정, 가져온 음원은 `%LOCALAPPDATA%\TelegramRepeatAlarm`에 보관합니다. 사용자 API 세션은 읽음 조회만으로 권한이 제한된 세션이 아니므로 본인만 보관하세요. 공개 소스와 릴리즈에는 사용자 로그인 세션이나 개인 설정이 포함되지 않습니다.

## 개발 및 빌드

Windows와 Python 3.13 x64에서 실행합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m telegram_alarm
.\build.ps1 -Python .\.venv\Scripts\python.exe
```

빌드 결과는 `release/`에 생성됩니다. 중간 파일 위치는 `-BuildDirectory` 인자로 지정할 수 있습니다. 실행 파일은 코드 서명되지 않았습니다.

## 검증

자동 검사 55개 통과, Windows에서 WAV·MP3 재생 및 정지 확인, 저장된 실제 세션의 자동 연결과 채팅 목록 표시를 확인했습니다. 별도 PC 실행과 실제 새 메시지의 PC·휴대폰 읽음 연동은 아직 종단 간 검증하지 않았습니다. 상세 범위와 확인 절차는 [검증결과.md](검증결과.md)에 있습니다.

포함된 외부 소프트웨어의 라이선스 고지는 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)에 있습니다.
