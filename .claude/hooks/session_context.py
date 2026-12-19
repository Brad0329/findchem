r"""세션이 시작될 때 plan.md의 현재 Phase와 이어 읽을 파일을 컨텍스트에 주입한다 (SessionStart 훅).

**왜 훅인가**: 종전 CLAUDE.md '새 세션 시작 시'는 "plan.md를 읽는다 / 진행 중 Phase 로그를 읽는다"
두 규칙이었다. 기억에 의존하는 규칙이고, 어겨도 아무 증상이 없다(구버전 이해로 그냥 구현한다).
주입은 기계적으로 할 수 있으므로 구조로 옮기고 CLAUDE.md에서는 한 줄로 줄였다.

**무엇을 주입하나**:
  - plan.md 'Phase 체크리스트'의 최상위 항목 줄 전부(완료/전체 건수와 함께 — 자르지 않는다)
  - 첫 미완료 항목 = 현재 위치, Phase면 그 번호의 `work_log/Phase_NNN.md`가 있으면 그 경로
  - 완료했는데 상세가 남은 항목(딸린 줄이 있거나 한 줄이 너무 길다) — 한 줄로 접으라고 알린다(2026-12-19, 템플릿 a9771c1).
    접는 일은 기억에 기대면 빠진다 — plan_agent.md가 2만 자를 넘었고 절반이 체크리스트였다
  - '인계' 절의 건수 — 내용은 싣지 않고 읽으라고만 한다
  - '사용자 실테스트 대기' 절의 항목(플레이스홀더 `<...>`·취소선으로 닫은 통과 항목 제외). 여러 줄 항목은 이어지는 줄까지 싣는다
  - 원격이 있는데 어느 원격에도 안 올라간 커밋이 있으면 그 개수(템플릿 9973e4b). 원격이 없으면 말하지 않는다
  plan.md 전문을 싣지는 않는다 — 길어지면 매 세션 컨텍스트를 먹는다. 읽으라고 지시만 한다.

**findchem 형식(2026-09-29, 템플릿 0467d6f 이식 때 넓힘)** — 템플릿판은 `- [ ] Phase NNN…` 줄만 보고,
대기 절의 `-` 줄을 전부 셌다. findchem plan.md에 그대로 돌리면 둘 다 틀렸다:
  ① Phase 사이에 **끼워 넣은 기능**(`- [ ] (Phase 007 전 끼워 넣은 기능) **F-006 …**`, `- [ ] **F-009 …**`)을
     못 잡아 "현재 Phase: Phase 007"이라고 말했다 — 진행 중인 F-006~F-008을 건너뛴다
  ② 통과한 실테스트를 `~~…~~ **통과 날짜**`로 남기는 관례라 실제 대기 1건이 "11건"으로 부풀었다
  → 항목 줄은 `(…)` 머리말·`**` 강조를 건너뛰고 `Phase NNN`·`F-NNN`을 받는다. 대기 항목은 `~~`로 시작하면 뺀다.
  끼워 넣은 기능은 여럿이 동시에 진행 중일 수 있다 — 미완료가 둘 이상이면 그 사실과 "목록 순서를 따른다"는 말을 붙인다.
  그래서 **지금 하는 항목을 미완료 중 맨 앞에 둔다**(2026-12-19 — 종전에는 CLAUDE.md '현재 단계'와 대조하라고 했으나
  그 절이 낡아 있었고, 진행 상황은 이제 계획 문서에만 쓴다).

**agent 브랜치(2026-10-02~)** — 에이전트 트랙(MCP 서버 + 스킬)은 master와 따로 `agent` 브랜치에서
`work_log/plan_agent.md`로 계획하고 요구사항은 `A-NNN`으로 센다. 그 파일이 있으면 plan.md 대신 그것을
주입한다 — plan.md를 주입하면 master 트랙의 F-006을 현재라고 말한다.

**주입하지 않는 경우에도 한 줄은 낸다** — 이 훅의 출력이 세션 첫머리에 안 보이면 훅이 죽은 것이다
(2026-08-22 훅 4종이 cp949로 조용히 죽어 있던 실사례. 죽은 훅과 "할 말이 없는 훅"을 구분한다).
  - 미초기화 템플릿(CLAUDE.md에 초기화 블록이 남아 있음): 초기화가 먼저라고만 알린다
  - plan.md 없음: 없다는 사실을 알린다

**훅이 고장 나면 세션을 막지 않는다** — 이유를 stderr에 남기고 exit 0.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from hook_io import add_context

ROOT = Path(__file__).resolve().parents[2]

INIT_MARKER = "템플릿 초기화 모드"
# `- [ ] Phase 003: …` / `- [ ] (Phase 007 전 끼워 넣은 기능) **F-006 …** — …` / `- [ ] **F-009 …**`
PHASE_LINE = re.compile(
    r"^- \[( |x|X)\] (?:\([^)]*\) )?(?:\*\*)?((?:Phase |F-|A-)[^\s:*]+)(.*)$")
PHASE_NUMBER = re.compile(r"Phase (\d{3})$")
DONE_LINE = re.compile(r"^- \[[xX]\] \**([^:—*]{1,20})")
HEADING = re.compile(r"^## +(.*)$")
# 완료 항목 한 줄의 길이 상한 — 상세를 한 줄에 몰아 쓰는 것을 잡는다(템플릿과 같은 수)
DONE_LINE_MAX = 250


def _section(lines: list[str], title_part: str) -> list[str]:
    """`## …title_part…` 절의 본문 줄들. 절이 없으면 빈 목록."""
    body: list[str] = []
    inside = False
    for line in lines:
        m = HEADING.match(line)
        if m:
            if inside:
                break
            inside = title_part in m.group(1)
            continue
        if inside:
            body.append(line)
    return body


def _items(lines: list[str], title_part: str) -> list[str]:
    """그 절의 글머리 항목. 글머리 없이 이어지는 줄은 앞 항목에 붙인다.

    안 채운 플레이스홀더(`- <...>`)와 취소선으로 닫은 통과 항목(`- ~~`)은 이어지는 줄까지 뺀다.
    """
    items: list[list[str]] = []
    for line in _section(lines, title_part):
        text = line.strip()
        if text.startswith("-"):
            items.append([text])
        elif items and text and not text.startswith(">"):
            items[-1].append(text)
    return [" ".join(parts) for parts in items if not parts[0].startswith(("- <", "- ~~"))]


def _unfolded(checklist: list[str]) -> list[str]:
    """상세가 남은 완료 항목들 — `A-001 … 3줄`처럼 이름과 남은 양. 진행 중 항목의 상세는 정상이라 뺀다."""
    done: list[tuple[str, int, int]] = []  # (이름, 줄 길이, 딸린 줄 수)
    inside = False
    for line in checklist:
        if line.startswith("- "):
            m = DONE_LINE.match(line)
            inside = m is not None
            if m is not None:
                done.append((m.group(1).strip(), len(line), 0))
        elif inside and line.strip() and not line.startswith(">"):
            name, length, extra = done[-1]
            done[-1] = (name, length, extra + 1)
    out = []
    for name, length, extra in done:
        if extra:
            out.append(f"{name} {extra}줄")
        elif length > DONE_LINE_MAX:
            out.append(f"{name} 한 줄이 {length}자")
    return out


def _git(root: Path, *args: str) -> str | None:
    """git 출력. 실패하면 이유를 stderr에 남기고 None — 알림 하나 때문에 주입 전체를 버리지 않는다."""
    try:
        p = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"session_context: git {args[0]} 실행 실패 ({e})", file=sys.stderr)
        return None
    if p.returncode != 0:
        print(f"session_context: git {args[0]} 실패 (exit {p.returncode}) {p.stderr.strip()}", file=sys.stderr)
        return None
    return p.stdout.strip()


def _unpushed_notice(root: Path) -> str | None:
    """원격이 있는데 어느 원격에도 없는 커밋이 있으면 알림 한 줄. 그 외에는 None(fetch는 하지 않는다)."""
    if not (root / ".git").exists() or not _git(root, "remote"):
        return None
    count = _git(root, "rev-list", "--count", "HEAD", "--not", "--remotes")
    if not count or count == "0":
        return None
    return f"★ 원격에 안 올라간 커밋 {count}개 — 이 PC에만 있다(고장·분실 시 사라진다). 사용자에게 알릴 것."


def build_context(root: Path) -> str:
    """주입할 문장을 만든다. 테스트가 이 함수를 직접 부른다."""
    claude_md = root / "CLAUDE.md"
    if claude_md.exists() and INIT_MARKER in claude_md.read_text(encoding="utf-8"):
        return "[session_context] 미초기화 템플릿이다 — CLAUDE.md 초기화 체크리스트가 먼저다. plan.md 주입은 생략한다."

    plan = root / "work_log" / "plan_agent.md"
    if not plan.exists():
        plan = root / "work_log" / "plan.md"
    if not plan.exists():
        return "[session_context] work_log/plan.md가 없다 — 현재 Phase를 알 수 없다. 사용자에게 확인할 것."

    lines = plan.read_text(encoding="utf-8").splitlines()

    checklist = _section(lines, "Phase 체크리스트")
    phases = [m for m in (PHASE_LINE.match(l) for l in checklist) if m]
    done = sum(1 for m in phases if m.group(1).lower() == "x")
    open_items = [m for m in phases if m.group(1) == " "]
    current = open_items[0] if open_items else None

    out = [f"[session_context] work_log/{plan.name} 요약 — 작업 전에 {plan.name} 전문을 Read로 읽을 것."]
    out.append(f"Phase {done}/{len(phases)} 완료:")
    out += [f"  {m.group(0)}" for m in phases]

    if current is None:
        out.append("현재 Phase: 미완료 Phase가 없다 — 다음 단계를 사용자에게 확인할 것.")
    else:
        out.append(f"현재 Phase: {current.group(2)}{current.group(3).replace('**', '')}")
        if len(open_items) > 1:
            out.append(f"  (미완료 {len(open_items)}건 — 끼워 넣은 기능이 여럿 진행 중일 수 있다. "
                       f"지금 차례는 {plan.name}의 목록 순서를 따른다)")
        num = PHASE_NUMBER.search(current.group(2))
        log = root / "work_log" / f"Phase_{num.group(1)}.md" if num else None
        if log is not None and log.exists():
            out.append(f"★ 이 Phase의 로그가 있다 — work_log/{log.name}도 읽을 것(이전 결정과 실패한 접근).")
        elif num:   # F-NNN·A-NNN에는 Phase 로그가 없다 — 교훈은 계획 문서의 '인계' 절에 있다
            out.append("이 Phase의 로그 파일은 없다(실패한 접근·버린 대안이 아직 없다는 뜻).")

    unfolded = _unfolded(checklist)
    if unfolded:
        out.append(f"★ 접지 않은 완료 항목 {len(unfolded)}개({' · '.join(unfolded)}) — 미확인 실테스트는 "
                   "'사용자 실테스트 대기', 남은 일은 '보류 항목', 실패한 접근·버린 대안·운영 함정은 '인계', "
                   "되돌리면 비싼 결정과 근거는 '확정'으로 옮긴 뒤 한 줄(제목·완료일)만 남길 것.")

    handover = _items(lines, "인계")
    if handover:
        out.append(f"★ 인계 {len(handover)}건 — {plan.name} '인계' 절을 읽을 것(실패한 접근·버린 대안. 다시 밟지 않는다).")

    waiting = _items(lines, "사용자 실테스트 대기")
    if waiting:
        out.append(f"사용자 실테스트 대기 {len(waiting)}건 — 확인 전 완료 선언 금지:")
        out += [f"  {item}" for item in waiting]

    unpushed = _unpushed_notice(root)
    if unpushed:
        out.append(unpushed)

    return "\n".join(out)


def main() -> int:
    try:
        text = build_context(ROOT)
    except Exception as e:
        # 주입 실패로 세션을 막지 않는다. 조용히 넘기지 않고 이유를 남긴다.
        print(f"session_context: plan.md 요약을 만들지 못했다 ({e})", file=sys.stderr)
        return 0
    add_context("SessionStart", text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
