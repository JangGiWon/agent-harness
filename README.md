# agent-harness

코딩 에이전트(Claude Code, Codex)에 공통으로 붙이는 기본 하네스. 문서에 적은 규칙은 에이전트가 잊을 수 있으니, 꼭 지켜야 하는 것은 hook으로 막는다.

## 들어 있는 것

| 구성 | 하는 일 | Claude | Codex |
|---|---|---|---|
| `guard/core.py` | 판단 로직. 에이전트를 모른다 | | |
| 위험 명령 차단 | `rm -rf /`, `git push --force`, `git reset --hard`, `git clean -f`, `DROP TABLE` 등. 막을 때 대안을 알려 준다 | hook | 다음 버전 |
| 비밀 파일 보호 | `.env`, `*.pem`, `*.key`, `id_rsa` 등 읽기·쓰기·명령 인자 | hook | 다음 버전 |
| 기억 위치 강제 | `block_local_memory`를 켜면 `~/.claude/projects/*/memory/` 쓰기 차단 → 사용자가 정한 곳(노트 볼트, 프로젝트 문서)으로 | hook | 해당 없음 |
| 프로젝트 규칙 | `.harness.json`의 금지 명령, 보호 경로, 인코딩 유지 | hook | 다음 버전 |
| 사용자 규칙 | `.harness.json`의 `rules`: 정규식이 맞으면 막거나(`block`) 사람에게 묻는다(`ask`). 코드 수정 없이 한 줄로 추가 | hook | 다음 버전 |
| 세션 시작 지시 | `session_start` 글을 세션 시작 때 에이전트 맥락에 넣는다(보통 사용자 층에 둔다) | hook | |
| 설정 검사 | `.harness.json`이 잘못되면 매번 사용자에게 알리고, 맞는 부분과 기본 차단은 계속 적용 | hook | |
| 완료 검사 | 끝내려 할 때 새로 넣은 테스트 건너뛰기(`skip`, `DISABLED_`, `GTEST_SKIP` 등)·stub(`NotImplementedError`, `todo!()`)·지운 테스트 파일을 찾아 한 번 되돌려 보낸다 | Stop hook | 다음 버전 |
| 검증 루프 | 끝내려 할 때 `.harness.json`의 `verify` 명령을 돌려 실패하면 계속 작업하게 한다(최대 3번) | Stop hook | 다음 버전 |
| 검증 상태 표시 | 사용자에게 `verified`(검증 명령 통과)와 `unverified`(3번 실패)를 구분해 보여 준다. `verify`가 없으면 빌드는 사람 몫으로 보고 아무것도 표시하지 않는다 | Stop hook | 다음 버전 |
| `cross-review` 스킬 | 구현한 대화와 맥락을 공유하지 않는 리뷰어에게 리뷰받기. Claude는 내장 `code-review`(없으면 새 하위 에이전트), 다른 에이전트는 `claude -p`. 코드는 Anthropic 외에 보내지 않는다 | 스킬 | 스킬 |
| `harness-init` 스킬 | `~/.agent-harness.json`이 없으면 사용자 설정을 볼트·dotfiles에서 가져오거나 세 가지를 물어 만들고, 저장소를 훑어 첫 `.harness.json` 초안(verify, 보호 경로, 인코딩, 규칙)을 만들고, 사용자 확인 뒤 쓰고 verify를 한 번 돌린다 | 스킬 | 스킬 |
| `templates/` | 새 프로젝트용 짧은 AGENTS.md, `.harness.json` | | |

## 설치

Claude Code:
```
/plugin marketplace add JangGiWon/agent-harness
/plugin install agent-harness@agent-harness
```

Codex:
```bash
codex plugin marketplace add JangGiWon/agent-harness
codex plugin add agent-harness@agent-harness
```

필요한 것: Python 3.6 이상(3.6·3.11·3.12에서 시험), `git`, `sh`.

### Windows

- Python을 설치한다(python.org 설치본 또는 `winget install Python.Python.3.12`). hook은 `python3` → `python` → `py` 순서로 쓸 수 있는 Python 3을 찾는다. Microsoft Store로 연결만 하는 가짜 `python3`는 건너뛴다. 하나도 없으면 매번 "guards are OFF"를 보인다.
- hook 명령은 `sh`로 실행된다. Windows용 Claude Code가 쓰는 Git for Windows에 들어 있다.
- 경로는 `\`와 `/`, `C:\`와 Git Bash의 `/c/`를 같게 보고, 보호 경로는 대소문자를 가리지 않는다.
- 설정 파일·입출력은 UTF-8로 읽는다(한국어 Windows 기본값 CP949와 무관).
- `verify`는 Git Bash로 실행한다(`CLAUDE_CODE_GIT_BASH_PATH` → git 옆 `bin/bash.exe` → 기본 설치 경로). WSL의 `System32\bash.exe`는 쓰지 않는다. 그래서 `.harness.json`의 `verify`는 bash 문법으로 쓴다.
- Windows 동작은 Linux에서 흉내 낸 시험으로만 확인했다. 실제 Windows에서 처음 쓸 때 `git commit`에 확인 창이 뜨는지, `.env` 읽기가 막히는지 확인한다.

## 설정 층

설정은 세 층이고 형식은 모두 `.harness.json`과 같다. 목록(`deny_commands`, `rules` 등)은 합쳐지고, 나머지 값은 아래 층이 이긴다. 아래 층이 위 층의 규칙을 뺄 수는 없다.

| 층 | 파일 | 무엇을 두나 |
|---|---|---|
| 플러그인 | 이 저장소의 `defaults.json` | 누구에게나 맞는 것만. 지금은 비어 있다(위험 명령·비밀 파일 차단은 코드에 들어 있다) |
| 사용자 | `~/.agent-harness.json` | 그 사람의 방침: 커밋 확인 규칙, 기억 위치, 세션 시작 지시. 없으면 세션 시작 때 알리고, `harness-init`이 볼트·dotfiles에서 가져오거나 물어서 만든다 |
| 프로젝트 | 저장소의 `.harness.json` | 그 저장소의 규칙, 보호 경로, 인코딩, verify |

사용자 층에서 주로 쓰는 키:
- `session_start`: 세션이 시작될 때(새 세션, 재개, /clear, 압축 뒤) 에이전트 맥락에 넣는 글. 예: 노트 볼트의 기억 목록을 먼저 읽게 한다. hook은 MCP를 부를 수 없어서, 읽는 것은 에이전트가 한다.
- `block_local_memory`: `true`면 `~/.claude/projects/*/memory/` 쓰기를 막는다. 기억을 다른 곳(노트 볼트 등)에 모으는 사람이 켠다.
- `rules`: 예를 들어 에이전트가 `git commit`·`git push`를 하려 하면 확인 창을 띄우는 규칙(`effect: ask`).

```json
{
  "block_local_memory": true,
  "session_start": "Before your first reply, read the memory list in my notes vault.",
  "rules": [
    {"name": "commit-push", "tools": "Bash", "pattern": "\\bgit\\b[^;&|\\n]*\\b(commit|push)\\b", "effect": "ask",
     "message": "The user commits and pushes. Do it only when they asked for it in this turn."}
  ]
}
```

## 프로젝트 설정

프로젝트 루트에 `.harness.json`을 둔다. 위 두 층에 더해진다. 설정이 하나도 없으면 위험 명령·비밀 파일 차단만 동작한다.

설정은 에이전트를 연 폴더가 아니라 다루는 파일 기준으로 찾는다(파일 도구는 그 파일, 셸 명령은 처음 쓰는 파일에서 위로 올라가며). 홈에서 열고 저장소 파일을 고쳐도 그 저장소의 규칙이 적용되고, 턴이 끝나면 에이전트가 고친 저장소마다 그 저장소의 `verify`가 돈다. 단, 셸 명령이 쓰는 파일로 알아보지 못하는 변경(스크립트가 고친 파일 등)은 연 폴더의 저장소에서만 점검된다.

```json
{
  "deny_commands": ["git commit", "git push"],
  "protected_paths": ["vendor/", "third_party/"],
  "keep_encoding": true,
  "allow_paths": ["tests/certs/*.pem"],
  "verify": "make && make test",
  "verify_timeout": 600,
  "verify_paths": ["src/", "tests/", "Makefile"],
  "rules": [
    {"name": "generated-header", "tools": "Edit|Write", "pattern": "include/generated\\.h$",
     "message": "생성 파일이다. gen/ 의 생성기를 고치고 다시 생성한다."},
    {"name": "ask-publish", "tools": "Bash", "pattern": "\\b(npm publish|twine upload|docker push)\\b", "effect": "ask",
     "message": "패키지나 이미지를 외부에 올린다. 사용자 확인이 필요하다."}
  ]
}
```

- `deny_commands`: 명령 앞부분이 같으면 막는다(`git commit`은 `git commit -m ...`도 막는다).
- `protected_paths`: 루트 기준 경로나 glob. 에이전트의 파일 편집을 막는다. 셸로 바꿔서 미리 못 막은 것(`patch`, `git apply`, 스크립트)은 Stop에서 되돌려 보낸다.
- `keep_encoding`: 편집 후 원래 UTF-8이 아니던 파일(EUC-KR 등)이 UTF-8로 바뀌었거나 U+FFFD가 생기면 알린다.
- `allow_paths`: 비밀 파일 패턴에 걸리지만 시험 데이터인 경로.
- `verify`: 프로젝트 루트에서 실행할 검증 명령. 이번 응답에서 에이전트가 파일을 바꿨고, 마지막 검사 뒤로 바뀐 게 있을 때만 돈다.
- `verify_timeout`: 초. 기본 600.
- `verify_paths`: 루트 기준 경로나 glob. 에이전트가 고친 파일이 하나도 여기에 없으면 verify를 건너뛴다(문서만 고친 경우 등). 생략하면 늘 돈다.
- `rules`: 위에서부터 처음 맞는 규칙 하나가 적용된다. 기본 차단(위험 명령, 비밀 파일 등)이 먼저다.
  - `tools`: 에이전트의 도구 이름에 맞출 정규식(전체 일치). 생략하면 모든 도구. Claude는 `Bash`, `Read`, `Edit`, `Write`, `mcp__서버__도구` 등.
  - `pattern`: 셸 명령은 명령 문자열에, 파일 도구는 파일 경로에, 그 밖의 도구는 입력 JSON에 맞춘다(search).
  - `effect`: `block`(기본) 또는 `ask`. `message`는 에이전트에게 그대로 보인다. 대안을 적는다.

설정 확인: `python3 <플러그인 경로>/guard/core.py <프로젝트 폴더>` (문제가 있으면 exit 1)

에이전트는 `.harness.json`과 `~/.agent-harness.json`을 고칠 수 없다. 사람이 고친다. 예외는 그 폴더에 적용되는 설정이 아직 하나도 없을 때 처음 만드는 것뿐이다(`harness-init` 스킬). 이미 설정이 있는 저장소 안에 하위 폴더 설정을 새로 만들어 규칙을 덮는 것은 막힌다.

## 한계

하네스는 실수를 막는 장치이지 보안 경계가 아니다. 작정하고 우회하는 것까지 막지는 않는다.

Claude Code 기본 권한 규칙(`permissions`의 `ask`·`deny`)으로 되는 것은 거기에도 둔다(`harness-init`이 제안한다). 훅이 꺼져도(Python 없음, 훅 오류) 유지되고 명령 해석은 Claude Code가 맡는다. 하네스는 기본 규칙이 못 하는 것을 맡는다: 하위 명령 앞 옵션(`git -c x=y push`)·`sudo`, 예외가 필요한 비밀 파일(`allow_paths`), 결과를 보는 Stop 검사(보호 경로·인코딩·완료), 기억 위치, 세션 시작 지시, Codex.

- 셸 명령은 직접 만든 작은 파서로 읽는다. 줄바꿈·`;`·`&&`·`|`·`$( )`·백틱으로 나누고, `sudo`·`env`·`xargs`·`timeout` 같은 감싸는 명령, `git -C`·`-c`, `bash -c "..."`·`eval`의 안쪽까지 본다. heredoc 본문은 데이터로 보고 검사하지 않는다.
- 못 잡는 것: `$VAR`나 스크립트 안에서 만든 경로, `python -c`·`node -e`·스크립트 파일이 쓰는 파일, `find -exec`·`awk` 안의 명령.
- `python -c`·`patch`처럼 미리 못 본 쓰기는 Stop에서 다시 본다. 대상 저장소는 세션 폴더, 파일 도구나 셸이 쓴 파일의 저장소, 셸 명령이 `cd`로 들어간 저장소다. `git -C 경로`나 스크립트 안의 절대 경로로만 건드린 저장소는 보지 않는다.
- 사용자 규칙은 셸 명령(heredoc 본문 제외)과, 감싸는 명령·git 전역 옵션을 뺀 명령(`git -c a=b push` → `git push`) 둘 다에 맞춰 본다. alias나 변수(`g=git; $g push`)로 부른 명령은 못 잡는다.
- 셸 인자 중 비밀 파일 이름은 실제로 있는 파일일 때만 막는다. `grep -rn cert.pem src`의 검색어는 막지 않는다.
- 셸이 쓰는 파일로 보는 것: `>`·`>>` 리디렉션, `tee`, `sed -i`·`perl -i`, `cp`·`mv`·`install`·`ln`·`rsync`의 대상, `rm`·`touch`·`truncate`, `dd of=`, `git rm`·`git mv`. 이 경로에도 보호 경로, 기억 위치, `.harness.json`, 비밀 파일, 파일 도구용 사용자 규칙이 똑같이 적용된다. `cd`는 따라간다.
- 에이전트 자신의 설정(`~/.claude/settings*.json`, `~/.claude/plugins/`, `~/.codex/config.toml`·`hooks.json`)을 바꾸면 막지 않고 사람에게 묻는다.
- 완료 검사·인코딩 검사·검증은 이번 응답에서 에이전트가 바꾼 파일만 본다. 기준은 메시지를 보낸 시점의 HEAD와 그때 이미 바뀌어 있던 파일이다. 응답 중에 에이전트가 커밋한 것도 포함한다. 질문에 답만 한 응답이나 사용자가 직접 고친 파일로는 돌지 않는다.
- 사용자가 이미 고쳐 둔 파일을 에이전트가 더 고치면, 그 파일에서 사용자가 넣은 줄도 같이 검사된다. 응답 중에 사용자가 파일을 고치면 에이전트 변경으로 본다.
- 빌드(`verify`)는 작업 트리 전체로 돈다. 에이전트가 바꾼 것만 빌드할 수는 없다.
- 완료 검사(stub·skip)는 같은 변경에 한 번만 되돌려 보낸다. 의도한 skip이면 에이전트가 이유를 말하고 끝낼 수 있다. 인코딩 손상과 검증 실패는 최대 3번까지 되돌려 보낸 뒤 `unverified`로 알린다.
- `verify_timeout`은 hook 한도(900초)보다 60초 짧게 잘린다.
- 에이전트가 현재 폴더의 저장소 밖에서 고친 파일은 완료 검사에 안 들어간다.
- hook 자체가 오류로 죽으면 막지 않고 통과시키되, 사용자에게 `internal error`를 보인다.
- Codex 쪽 차단 hook은 아직 연결하지 않았다.

## 시험

```bash
python3 -m unittest discover -s tests
```

규칙을 추가하면 막혀야 하는 예와 통과해야 하는 예를 `tests/test_guard.py`에 같이 넣는다.
