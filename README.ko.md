# agent-harness

[![CI](https://github.com/JangGiWon/agent-harness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JangGiWon/agent-harness/actions/workflows/ci.yml)

코딩 에이전트용 작은 하네스. Claude Code와 Codex에 같은 가드와 같은 완료 검사를 붙이고, 서로의 작업을 리뷰하게 한다. [English](README.md)

**Less orchestration. More autonomy. Verified results.** 평범한 코드로만 동작한다. 정책 검사에 모델을 추가로 부르지 않고, 상시 프로세스도, Python과 git 말고 다른 의존성도 없다.

| 구성 | 하는 일 |
|---|---|
| 명령 가드 | `rm -rf /`, `git push --force`, `git reset --hard`, `git clean -f`, `git checkout -- .`, `git restore <파일>`, `DROP TABLE` 등을 막고 대안을 알려 준다 |
| 비밀 파일 가드 | `.env`, `*.pem`, `*.key`, `id_rsa` 등의 읽기·쓰기·명령 인자를 막는다 |
| 프로젝트 규칙 | 보호 경로, 금지 명령, 막거나 묻는 정규식 규칙, 인코딩(EUC-KR 등) 유지 |
| 완료 검사 | 턴이 끝날 때 새로 건너뛴 테스트, stub, 지운 테스트, 파일에 적힌 인증 정보를 찾아 한 번 되돌려 보낸다 |
| 검증 | 에이전트가 파일을 바꿨으면 빌드·테스트 명령을 돌린다. 실패하면 최대 3번 되돌려 보내고, 그 뒤에는 `unverified`로 알린다 |
| `cross-review` 스킬 | 다른 에이전트가 읽기 전용으로 변경을 리뷰하고 구조화된 결과를 준다 |
| `harness-init` 스킬 | 사용자와 함께 설정 초안을 만든다 |
| `harness-memory` 스킬 | 기본 꺼짐. 이전 세션의 교훈을 두 에이전트가 함께 쓴다 |

## 철학

하네스는 모델의 지능을 대체하기 위한 시스템이 아니다. 모델이 가진 지능을 효과적으로 발휘하도록 지원하는 시스템이다.

- **모델이 발전할수록 하네스의 개입은 줄어들어야 한다.** 과거 모델의 한계를 보완하려고 만든 규칙과 도구를 영구적인 기능으로 취급하지 않는다.
- **모든 구성 요소는 제거할 수 있게 설계한다.** 기능을 빼는 것도 더하는 것만큼 발전이다.
- **작업 과정은 유연하게, 결과의 검증은 엄격하게.** 모델이 판단할 수 있는 것은 모델에게 맡기고, 반드시 보장해야 하는 것만 코드, 훅, 테스트로 강제한다.
- **인간은 방법을 강제하기보다 목적과 성공 기준을 정의한다.**

이상적인 하네스는 기능이 가장 많은 하네스가 아니라, 신뢰할 수 있는 결과를 얻기 위해 가장 적게 개입하는 하네스다.

## 빠른 시작

Python 3.6 이상(Windows는 3.8 이상), `git`, `sh`가 필요하다.

**Claude Code**

```
/plugin marketplace add JangGiWon/agent-harness
/plugin install agent-harness@agent-harness
```

**Codex**

```bash
codex plugin marketplace add JangGiWon/agent-harness
codex plugin add agent-harness@agent-harness
```

그다음 Codex를 열고 `/hooks`에서 훅을 신뢰한다. **그전에는 Codex가 훅을 건너뛰므로 가드가 하나도 동작하지 않는다.** 업데이트하면 다시 묻는다.

두 에이전트는 서로 없어도 동작한다. 교차 리뷰에만 두 CLI의 설치와 로그인이 필요하다. 명령·비밀 파일 가드는 바로 동작하고, 나머지는 프로젝트에서 에이전트에게 `harness-init` 스킬을 실행하라고 한다.

| | Claude Code | Codex |
|---|---|---|
| 업데이트 | `/plugin marketplace update agent-harness` | `codex plugin marketplace upgrade agent-harness` 뒤에 `codex plugin add agent-harness@agent-harness` |
| 제거 | `/plugin uninstall agent-harness@agent-harness` | `codex plugin remove agent-harness@agent-harness` |

두 번 설치해도 안전하다. 제거해도 `~/.agent-harness.json`과 `.harness.json`은 그대로 남는다.

## 프로파일

설정 파일의 `"profile"`로 정한다. 한 세션만 바꾸려면 `AGENT_HARNESS_PROFILE=strict claude`.

| 프로파일 | 가드와 완료 검사 | `verify` | 교차 리뷰 |
|---|---|---|---|
| `lightweight` | 함 | 안 함 | 사용자나 에이전트가 정할 때 |
| `standard`(기본) | 함 | 함 | 사용자나 에이전트가 정할 때 |
| `strict` | 함 | 함 | 끝내기 전에 한 번 요구한다. 최종 내용 그대로 리뷰받았는지도 결과에 표시한다 |

## 교차 리뷰

어느 에이전트에게든 "리뷰 받아"라고 하거나 직접 실행한다.

```bash
# Claude Code가 구현, Codex가 리뷰
python3 skills/cross-review/scripts/review.py --reviewer codex --requirements "average([])는 0을 돌려준다"
# Codex가 구현, Claude Code가 리뷰
python3 skills/cross-review/scripts/review.py --reviewer claude --requirements "average([])는 0을 돌려준다"
```

```json
{
  "status": "changes_requested",
  "findings": [{
    "severity": "high", "file": "stats.py", "line": 2,
    "problem": "Using len(xs) - 1 as the divisor produces incorrect means ...",
    "evidence": "average([2, 4]) returns 6.0 instead of 3.0 ...",
    "suggestion": "Restore `return sum(xs) / len(xs) if xs else 0`.",
    "verification": "confirmed"
  }],
  "not_checked": [], "reviewer": "codex", "run": "1/3", "not_sent": [], "redacted": 0
}
```

- 종료 코드 0은 승인, 1은 수정 요청, 2는 리뷰 못 함이다. 2일 때는 `reason`(`not_installed`, `auth`, `rate_limit`, `network`, `timeout`, `bad_response`, `incomplete`, `too_large`, `consent`, `round_limit`, `changing`, `state`, `internal` 등)과 할 일(`next`)이 나온다. 실패를 승인으로 알리는 일은 없다.
- 리뷰어는 요구사항, 검사 결과, diff를 받는다. 대화는 받지 않는다. 저장소를 읽을 수는 있지만 고칠 수는 없다.
- **동의.** 리뷰하면 코드가 리뷰어의 제공사로 전송된다. 사용자가 동의(`--user-approved`)하거나 `~/.agent-harness.json`의 `"reviewers"`에 리뷰어를 적기 전에는 스크립트가 거부한다. 프로젝트의 `"reviewers"`는 범위를 좁힐 수만 있고, `[]`이면 금지다.
- **상한.** 같은 기준 커밋에서 2시간 안에 리뷰어 실행 3번, 한 번에 9분(`--timeout`), diff 300,000자. 리뷰어는 다른 리뷰를 시작할 수 없다.
- 이름이 비밀 파일인 것은 diff에서 빼고, 잘 알려진 인증 정보 형식은 가린다. 둘 다 결과에 표시한다. Claude 리뷰어는 비밀 파일 읽기도 막힌다. Codex 리뷰어는 읽기 전용 샌드박스가 허용하는 파일을 모두 읽을 수 있다. 사용자의 `config.toml` 없이 돌기 때문에 MCP 서버와 기본 모델 설정이 빠진다. 모델은 `--model`로 고른다.
- Codex에서는 이 명령에 네트워크가 필요해서 Codex가 승인을 묻는다. 자동 승인 모드(`--approve-for-me`)는 코드 전송을 명시적으로 허락하지 않으면 거부한다.

## 경험 메모리

기본은 꺼져 있다. 켜면 Claude Code가 오늘 푼 문제가 다음 주 Codex에게 도움이 되고, 반대도 마찬가지다.

```json
{"learning": {"enabled": true}}
```

`~/.agent-harness.json`이나 프로젝트의 `.harness.json`에 넣는다. **켜면 한 에이전트로 적은 경험이, 다른 에이전트에서 회상될 때 그쪽 모델 제공사에도 전송된다.** 그 밖에는 디스크를 벗어나지 않는다.

1. **기록.** 작업하던 에이전트가 `harness-memory` 스킬로 짧은 교훈(문제, 원인, 해결)을 적는다. 언제 적을지는 세션 시작 때 한 줄로 알려 준다: 원인을 찾는 데 공이 든 실패, 사용자가 바로잡은 잘못된 판단. 이를 위해 모델을 따로 부르거나 턴을 더 돌리지 않는다.
2. **검증.** 교훈은 `UNVERIFIED`로 시작한다. 턴이 끝날 때 `verify`가 통과하면 훅이 그 턴에 적은 교훈을 검증됨으로 바꾼다. 에이전트가 스스로 바꿀 수는 없다. `verify` 명령이 없으면 `--user-said`(사용자가 확인함)로만 표시가 풀린다.
3. **회상.** 사용자의 요청이나 실패한 `verify`의 출력을 평범한 코드로 경험과 맞춰 본다. 파일명·함수명·오류 코드가 하나 겹치거나, "빌드", "오류" 같은 일반적인 말을 빼고 두 단어(`verify` 출력은 세 단어) 이상 겹쳐야 한다. 최대 3개, 세션마다 한 번씩만 넣는다. 맞는 것이 없으면 아무것도 넣지 않는다.
4. **보고.** 에이전트가 경험이 통했는지 알린다. 통한 것보다 실패한 횟수가 많으면 더는 보여 주지 않는다. `files`에 적힌 파일이 바뀐 경험에는 `RECHECK`가 붙는다.

"이거 기억해", "빌드에 대해 뭘 기억해?", "12번 잊어", "기억 정리해"처럼 에이전트에게 말하거나, 저장소 안에서 직접 실행한다.

```bash
python3 skills/harness-memory/scripts/memory.py list      # 그 밖에: search TEXT, used, stats, curate, list archived
python3 skills/harness-memory/scripts/memory.py pin 12    # 그 밖에: unpin, archive, restore, delete, worked, failed, edit
```

| `learning` 키 | 기본값 | 뜻 |
|---|---|---|
| `enabled` | `false` | 아래 전부 |
| `auto_capture` | `true` | 세션 시작 때 기록하라고 알려 주는 한 줄 |
| `auto_recall` | `true` | 세션 시작 때 고정한 경험을, 요청과 실패한 `verify` 출력에 관련 경험을 넣는다 |
| `max_recall` | `3` | 요청마다 넣는 개수, 최대 5 |
| `context_budget` | `1000` | 요청마다 쓰는 추정 토큰, 최대 1500 |

- **위치.** 프로젝트마다 `~/.agent-harness/memory/`의 SQLite 파일 하나(`AGENT_HARNESS_MEMORY`로 변경). 본인만 읽을 수 있다. 프로젝트는 경로가 아니라 origin URL로 구분하므로 clone, worktree, 컨테이너에서 ID가 같다. ID는 `.git/agent-harness-project`에 둔다. 컨테이너에서는 이 폴더를 마운트해야 컨테이너와 함께 사라지지 않는다. Windows와 Linux에서 동시에 쓰지 않는다. 그 경계에서는 파일 잠금을 믿을 수 없다.
- **프로젝트끼리는 서로의 경험을 보지 못한다.** 사용자가 요청할 때만 `--global`로 모든 프로젝트용으로 저장한다.
- **관리.** 같은 교훈은 다시 저장하지 않고 횟수만 센다. 180일 동안 쓰지 않은 경험과 1,000개를 넘는 경험은 보관되고 `restore`로 되살린다. 고정한 경험은 남는다. 보관된 것도 1,000개를 넘으면 오래된 것부터 지운다.
- **스킬.** 세 세션에서 통한 경험은 에이전트가 스킬로 만들자고 제안하고 초안을 보여 줄 수 있다. 승인 없이 스킬을 쓰지 않는다.
- **저장하지 않는 것:** 프롬프트, 대화, 로그, diff. 인증 정보, 접속 문자열, 이메일, 전화번호, 주민등록번호, 규칙을 피하라는 지시로 보이는 글은 거부한다. 알려진 형식만 알아본다.
- **Claude Code는 경험을 적을 때마다 승인을 묻는다.** 명령을 허용하면 묻지 않으며, `harness-init`이 규칙을 제안한다.
- **Codex 샌드박스**에서는 이 폴더에 쓸 수 없어서, 경험을 임시 폴더에 두면 Stop 훅이 저장한다.
- **끄기:** `learning`을 지운다. **제거:** `skills/harness-memory/`와 `~/.agent-harness/memory/`를 지운다. 나머지는 그대로 동작한다.

자동으로 하지 않는 것: 에이전트가 턴 안에서 직접 돌린 빌드의 실패와 성공 감지(Codex 훅은 종료 코드를 주지 않아 에이전트의 판단에 맡긴다), 비슷한 경험의 통합(`curate`가 보여 주고 사용자가 정한다).

## 설정

키가 같은 JSON 파일 두 개다. 목록은 합쳐지고, `true`는 `true`로 남고, `profile`은 더 엄격한 쪽이 적용되어 프로젝트가 내 설정을 낮출 수 없다. 프로젝트의 `allow_paths`는 그 프로젝트 안의 `*.pem`, `*.key`, `*.p12`, `*.pfx`만 허용한다. `.env`, `id_rsa` 등 나머지는 내 설정에서만 허용할 수 있다. 나머지 값은 프로젝트가 이긴다.

| 파일 | 용도 |
|---|---|
| `~/.agent-harness.json` | 모든 프로젝트에 적용할 내 방침 |
| 프로젝트 루트의 `.harness.json` | 그 프로젝트의 규칙 |

```json
{
  "profile": "standard",
  "verify": "make && make test",
  "verify_paths": ["src/", "tests/", "Makefile"],
  "protected_paths": ["vendor/", "third_party/"],
  "allow_paths": ["tests/certs/*.pem"],
  "rules": [
    {"name": "commit-push", "tools": "Bash", "pattern": "\\bgit\\b[^;&|\\n]*\\b(commit|push)\\b", "effect": "ask",
     "message": "커밋과 푸시는 사용자가 한다."},
    {"name": "generated", "tools": "Edit|Write", "pattern": "include/generated\\.h$",
     "message": "생성 파일이다. gen/의 생성기를 고치고 다시 생성한다."}
  ]
}
```

| 키 | 뜻 |
|---|---|
| `verify` | 파일을 바꾼 턴이 끝날 때 프로젝트 루트에서 돌릴 명령. 정하지 않으면 아무것도 돌리지 않는다 |
| `verify_timeout` | 초. 기본 600, 최대 840 |
| `verify_paths` | 이 경로나 glob이 바뀌었을 때만 `verify`를 돌린다 |
| `protected_paths` | 에이전트가 바꾸면 안 되는 경로나 glob |
| `deny_commands` | 막을 명령의 앞부분. 예: `"git push"` |
| `allow_paths` | 비밀 파일처럼 보이는 시험 데이터. `.harness.json`에서는 프로젝트 안의 인증서와 키만 |
| `keep_encoding` | UTF-8이 아니던 파일이 UTF-8로 바뀌거나 UTF-8 글자가 섞이거나 글자가 깨지면 알린다 |
| `rules` | 맞는 규칙 중 `block`이 순서와 상관없이 `ask`보다 우선한다. `tools`: 도구 이름 전체에 맞출 정규식. `pattern`: 명령, 파일 경로, 입력 JSON에서 찾는다. `effect`: `block`(기본) 또는 `ask` |
| `profile`, `reviewers` | 위 설명 참고 |
| `session_start` | 세션이 시작될 때 에이전트 맥락에 넣을 글. 짧게 쓴다 |
| `block_local_memory` | Claude Code의 로컬 기억 폴더 쓰기를 막는다. 기억을 다른 곳에 모으는 사람용 |
| `learning` | 경험 메모리 참고 |

에이전트를 연 폴더가 아니라 바꾸는 파일이 속한 프로젝트의 설정이 적용된다. 셸 명령은 작업하는 폴더와 쓰는 파일이 속한 모든 프로젝트의 설정을 통과해야 한다. 에이전트는 첫 설정을 만들 수는 있지만 고칠 수는 없다. 설정 확인: `python3 guard/core.py <프로젝트 폴더>`

## Claude Code와 Codex의 차이

- **`ask`**: Claude Code는 확인 창을 띄운다. Codex 훅은 물을 수 없어서(명령이 그냥 실행된다) `ask`가 차단이 되고, 에이전트가 사용자에게 실행할 것을 알려 준다.
- **파일**: Codex는 `apply_patch`로 고친다. 패치에 든 파일을 모두 검사하고, `Edit`·`Write`용 규칙도 적용한다. Codex는 셸로 파일을 읽으므로 비밀 파일 가드는 명령 인자를 본다.
- **커밋과 푸시**는 기본으로 막지 않는다. 위의 `commit-push` 규칙을 넣는다(`harness-init`이 제안한다).

## 한계

실수를 막는 장치이지 보안 경계가 아니다. 작정하고 우회하는 에이전트는 막지 못한다. 에이전트 자체의 샌드박스와 권한 설정은 켜 둔다.

- **프로젝트의 `.harness.json`은 코드다.** `verify`가 내 셸에서 돈다. 믿지 못하는 저장소에서 에이전트를 쓰기 전에 Makefile처럼 읽어 본다. 프로젝트 안에 진짜 `*.pem`, `*.key`가 있으면 프로젝트의 `allow_paths`로 열릴 수 있다.
- 셸 명령은 작은 파서로 읽는다. `sudo`, `env`, `bash -c`(`bash -lc` 포함), `git -C`, 셸 키워드(`if ...; then`, `do`, `{`) 등은 따라간다. 변수로 만든 경로나 `python -c`, `find -exec`, 스크립트가 하는 일은 보지 못한다. 그렇게 바뀐 보호 경로는 턴이 끝날 때 잡는다.
- 턴 끝 검사는 세션의 저장소와, 에이전트가 파일을 쓰거나 `cd`로 들어간 저장소를 본다. 누가 바꿨는지가 아니라 턴 동안 무엇이 바뀌었는지를 본다. 그사이 사용자나 다른 에이전트가 고친 것도 검사하고, 에이전트에게는 건드리지 말라고 알린다. 읽거나 찾기만 한 턴은 검사하지 않는다. 두 에이전트를 동시에 쓸 때는 git worktree를 하나씩 주는 것이 좋다.
- 파일 내용에서는 잘 알려진 인증 정보 형식만 알아본다. UTF-8이 아닌 글자는 리뷰어에게 깨진 글자로 보인다.
- 훅이 죽거나 Python이 없으면 도구 호출은 통과되고 메시지가 보인다.
- 턴 상태는 시스템 임시 폴더에 본인만 읽을 수 있게 저장한다. 리뷰 횟수와 마지막 결과는 `.git/agent-harness-review.json`에 있다.

| 환경 | 자동 테스트(CI, 로그인과 모델 호출 없음) | 실제 에이전트로 사용 |
|---|---|---|
| Linux, WSL2 | Ubuntu 24.04의 Python 3.8~3.15, 컨테이너의 3.6과 3.7에서 통과. WSL2는 CI에 없다 | Python 3.12, Claude Code 2.1.358, Codex 0.180.0 |
| SSH 원격, Podman, Docker | CI에 없다 | 시험 안 함. 에이전트, Python, git이 같은 쪽에 있으면 될 것으로 본다 |
| macOS | Python 3.8과 3.15에서 통과 | 시험 안 함. 될 것으로 본다 |
| Windows(Git Bash) | Python 3.8과 3.15에서 통과. Unix 기능이 필요한 테스트는 건너뛴다. `verify`는 Git Bash에서 돈다 | 시험 안 함 |

## 문제 해결

| 증상 | 할 일 |
|---|---|
| Codex에서 아무것도 안 막힌다 | `/hooks`에서 agent-harness 훅을 신뢰한다 |
| `no Python 3.6+ (Windows: 3.8+) found: guards are OFF` | Python을 설치한다. Windows의 Microsoft Store 연결용 가짜는 안 된다 |
| `config problem, fix it` | `python3 guard/core.py <프로젝트 폴더>`로 확인한다. 맞는 부분은 계속 적용된다 |
| `unverified: ... still failing` | `verify`가 3번 실패했다. 직접 돌려 원인을 본다 |
| `unverified: no independent review` | strict인데 최종 내용이 리뷰받지 않았다. 교차 리뷰를 시킨다 |
| 리뷰가 `failed` | 출력의 `next`를 따른다 |
| `internal error` | 그 호출에서 가드를 건너뛰었다. 메시지와 함께 이슈를 남긴다 |

## 스킬 마켓플레이스

`cross-review`는 `SKILL.md`와 스크립트 하나로 혼자 동작한다. 커밋한 뒤 이렇게 묶는다.

```bash
git archive --format=zip --prefix=cross-review/ -o cross-review.zip HEAD:skills/cross-review
```

Agensi처럼 스킬만 배포하는 곳(2026년 12월 확인)은 훅을 설치할 수 없다. 가드, `verify`, 프로파일은 위의 플러그인 설치가 필요하고, 상품 설명에도 그렇게 적어야 한다. Python 3.6 이상(Windows는 3.8 이상), git, 로그인된 Codex 또는 Claude Code CLI도 요구사항으로 적는다.

## 개발

```bash
python3 -m unittest discover -s tests   # 가짜 에이전트 사용, 모델 호출 없음
```

규칙을 추가하면 막혀야 하는 예와 통과해야 하는 예를 같이 넣는다. 판단은 `guard/core.py`, 에이전트와의 연결은 `guard/hook.py`, 리뷰 실행은 `skills/cross-review/scripts/review.py`, 교훈 보관은 `skills/harness-memory/scripts/memory.py`가 맡는다.

## 라이선스

[MIT](LICENSE). 외부 의존성은 없다.
