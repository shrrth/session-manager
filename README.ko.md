# Claude Code 세션 매니저

[English](./README.md)

Claude Code 세션 파일(`~/.claude/projects/<인코딩된-cwd>/<uuid>.jsonl`)을 관리하는 작은 CLI입니다.

세션을 표 형태로 보고, 메모/별칭을 붙이고, 외부 디렉토리로 백업하고, 더 이상 필요 없는 세션을 삭제할 수 있습니다. 동봉된 서브에이전트(`session-manager`)가 CLI를 감싸서, 어떤 Claude Code 대화에서든 자연어로 호출할 수 있습니다.

## 주요 기능

- **목록**: 모든 세션을 프로젝트 경로, 크기, 수정 시각, 메시지 수, 첫 프롬프트 미리보기와 함께 정렬된 표로 표시
- **인터랙티브 TUI**: 풀스크린 curses 표에서 화살표 키로 행 이동, 단축키로 메모/별칭/백업/삭제/필터 (`tui` 서브커맨드)
- **메모/별칭**: 세션마다 메모와 별칭 부여 (`~/.claude/session-manager-meta.json`에 저장 — 원본 JSONL은 손대지 않음)
- **Claude Code `/rename` 이름 표시**: 실행 중인 세션이 Claude Code의 `/rename` 명령으로 이름을 받았다면, `~/.claude/sessions/<pid>.json`에서 읽어 `CC NAME` 컬럼에 표시 (해당 컬럼은 이름이 있는 세션이 하나도 없을 때 자동으로 숨김). 단 이 사이드카는 일반적으로 활성 프로세스에만 존재하므로, 종료된 세션은 우리 도구의 별칭/메모로 식별합니다.
- **조회**: UUID 전체, 모호하지 않은 짧은 prefix, 또는 별칭으로 세션 찾기
- **백업**: 단일/전체/프로젝트 필터 단위로 임의 디렉토리에 복사. 각 백업에 `<sid>.info.json` 사이드카(cwd, mtime, 별칭, 메모, 첫 프롬프트 스냅샷)가 함께 저장되어 자체 식별 가능
- **삭제**: 세션 jsonl 파일 삭제 (`--dry-run` 미리보기, 명시적 `--yes` 필수로 사고 방지)

## 구성

```
session-manager/
├── session_manager.py            # CLI
├── agents/session-manager.md     # 서브에이전트 정의 (~/.claude/agents/에 설치)
├── README.md / README.ko.md
├── .gitignore
└── .claude/settings.json         # 프로젝트 권한 allowlist
```

CLI가 다루는 외부 경로:

| 경로 | 역할 |
|---|---|
| `~/.claude/projects/<enc-cwd>/<uuid>.jsonl` | 원본 세션 파일 (읽기/삭제 대상) |
| `~/.claude/sessions/<pid>.json` | Claude Code의 프로세스별 사이드카 — `CC NAME`(`/rename` 결과) 값을 읽기 전용으로 가져옴 |
| `~/.claude/session-manager-meta.json` | 별칭/메모 (자동 생성) |
| `~/.claude/session-backups/<timestamp>/` | 기본 백업 위치 |
| `~/.claude/agents/session-manager.md` | 서브에이전트 정의 |

## 설치

Python 3.9+ 필요. 표준 라이브러리만 사용합니다.

```sh
python3 /path/to/session_manager.py --help
```

자연어 호출용 서브에이전트는 동봉된 정의 파일을 Claude Code의 agents 디렉토리에 설치하면 사용할 수 있습니다:

```sh
mkdir -p ~/.claude/agents
cp agents/session-manager.md ~/.claude/agents/
# 또는 레포의 변경을 그대로 따라가게 하려면 심볼릭 링크
ln -s "$PWD/agents/session-manager.md" ~/.claude/agents/session-manager.md
```

설치 후 새로 시작하는 Claude Code 대화에서 자동으로 사용할 수 있습니다.

## 명령어

```sh
# 목록
python3 session_manager.py list                 # 전체 표
python3 session_manager.py list --wide          # 컬럼 폭 확대
python3 session_manager.py list --fast          # jsonl 파싱 생략 (첫 프롬프트/메시지 수 미표시)
python3 session_manager.py list --json          # 기계 판독용
python3 session_manager.py list --project speed # cwd / project-dir 부분 일치 필터

# 단일 세션 상세
python3 session_manager.py show <session_id|prefix|alias>

# 메모/별칭
python3 session_manager.py memo   <id> "<text>"     # 설정 또는 덮어쓰기
python3 session_manager.py memo   <id> --clear      # 삭제
python3 session_manager.py rename <id> "<alias>"    # 별칭 설정 또는 덮어쓰기
python3 session_manager.py rename <id> --clear      # 별칭 삭제

# 백업
python3 session_manager.py backup <id>                                  # 단일, 기본 위치
python3 session_manager.py backup --all       --dest ~/Desktop/bk       # 전체
python3 session_manager.py backup --project speed-kino --dest /tmp/bk
python3 session_manager.py backup --all --dry-run                       # 미리보기
python3 session_manager.py backup --all --force                         # 기존 파일 덮어쓰기

# 삭제 (반드시 dry-run 먼저)
python3 session_manager.py delete <id> --dry-run
python3 session_manager.py delete <id> --yes

# 인터랙티브 TUI (Claude Code 채팅창이 아닌 실제 터미널에서 실행)
python3 session_manager.py tui
python3 session_manager.py tui --filter speed-kino   # 시작 시 필터 적용
```

## 인터랙티브 TUI

`tui` 서브커맨드는 키보드로 조작하는 풀스크린 curses 표를 띄웁니다. **실제 터미널**에서 실행하세요 — Claude Code 채팅창 안에서는 curses가 정상적으로 렌더되지 않습니다. stdin/stdout이 TTY가 아니면 시작 자체를 거부합니다.

### 단축키

| 키 | 동작 |
|---|---|
| `↑` `↓` / `j` `k` | 행 이동 |
| `PgUp` `PgDn` / Space | 페이지 위/아래 |
| `Home` / `g` | 첫 행으로 (`g`는 재스캔도 겸함) |
| `End` / `G` | 마지막 행으로 |
| `Enter` / `v` | 선택한 세션의 상세 모달 열기 |
| `m` | 메모 입력/수정 (빈 값 저장 = 메모 삭제) |
| `r` | 별칭 입력/수정 (빈 값 저장 = 별칭 삭제) |
| `M` | 메모 삭제 (y/N 확인) |
| `R` | 별칭 삭제 (y/N 확인) |
| `b` | 선택한 세션 백업 (대상 디렉토리 입력) |
| `d` | 선택한 세션 jsonl 삭제 (y/N 확인) |
| `/` | 필터 입력 (id/별칭/메모/cwd/첫프롬프트 전체 텍스트 검색) |
| `q` / `Esc` | 종료 |

### 메모

- 표준 라이브러리만 사용 — `curses`와 `unicodedata` (후자는 East-Asian-Wide 폭 정확 처리, 한글 메모/프롬프트가 컬럼 안에서 정렬됨).
- 컬럼 레이아웃은 터미널 폭에 맞춰 자동 축소되며, 좁아질 때 `PROJECT` → `ALIAS` → `MEMO` 순으로 먼저 드롭됩니다.
- 변경(메모/별칭/삭제/백업)은 메모리상의 표에 즉시 반영됩니다. 디스크에서 다시 읽고 싶으면 `g`를 누르세요.

## 자연어 사용 (서브에이전트)

Claude Code 대화 안에서:

- "세션 목록 보여줘" → `list`
- "speed-kino 세션만" → `list --project speed-kino`
- "a4d754ea에 메모 '리팩토링 진행중' 추가" → `memo a4d754ea "리팩토링 진행중"`
- "a4d754ea를 로또-분석으로 별칭" → `rename a4d754ea "로또-분석"`
- "speed-kino 세션 전부 ~/Desktop/bk에 백업" → `backup --project speed-kino --dest ~/Desktop/bk`
- "8034f51e 세션 삭제" → dry-run → 사용자 확인 → `--yes`

서브에이전트는 파괴적인 `delete --yes`를 같은 턴에 사용자가 명시적으로 동의한 경우에만 실행합니다.

## 설계 결정

- **UUID 파일명은 변경하지 않습니다.** Claude Code가 세션 재개에 사용하므로, `rename`은 파일을 건드리지 않고 메타 파일에 별칭을 저장합니다.
- **백업은 export가 아닌 단순 파일 복사입니다.** 원본 `.jsonl`을 바이트 단위로 보존(`shutil.copy2`로 mtime 유지)하고, 사이드카 `info.json`에 출처와 어노테이션을 남겨 자가 기술적입니다.
- **첫 프롬프트 추출은 노이즈를 걸러냅니다.** `/clear`, `/model`, `<local-command-stdout>` 같은 슬래시 명령 가짜 프롬프트는 필터링되어 실제 사용자 첫 메시지가 표에 보입니다.
- **모호한 prefix는 충돌하지 않고 친절히 알립니다.** 여러 세션과 일치하는 prefix를 넘기면 후보 short id를 나열한 에러를 출력하고 exit 2로 종료합니다.

## Exit code

| 코드 | 의미 |
|---|---|
| 0 | 성공 |
| 1 | 세션 없음 / IO 실패 |
| 2 | 사용법 오류 또는 모호한 입력 (예: `--yes` 누락, 모호한 prefix) |
