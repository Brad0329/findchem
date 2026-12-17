"""별지 6호서식(유해화학물질 목록 및 명세) 작성 — 성분표(extract.json)와 build_form6_rows 응답을 서식 파일로 옮긴다.

  python form6_fill.py items extract.json                        → build_form6_rows에 넣을 {"items": [...]} JSON
  python form6_fill.py fill  extract.json rows.json               → 화면용 요약 줄 + 마크다운 표 + 검토사항
  python form6_fill.py fill  extract.json rows.json --xlsx out.xlsx   → 위 + 엑셀(별지6 시트 + 검토사항 시트)

extract.json = A-009 msds-composition 형식 + 제품마다 "state"(제품 MSDS 9절 성상: 고체ㆍ액체ㆍ기체),
  성분마다 선택 "decision"("대상"|"함량미만")ㆍ"reason"(사용자 판정과 근거):
  {"products": [{"product": "제품명", "file": "원본.pdf", "state": "액체",
                 "components": [{"name": "성분", "cas": "CAS 또는 빈 문자열", "content": "함유량 원문",
                                 "decision": "선택", "reason": "선택", "note": "선택"}]}]}

판정은 하지 않는다 — 함량 판정ㆍ행 정리는 MCP 도구 build_form6_rows가 했다(두 번째 구현 금지). 여기서는 옮기기ㆍ색칠ㆍ검토 목록만.
어긋나면 파일을 만들지 않고 stderr에 이유를 쓰고 종료 코드 1.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal

ITEM_CAP = 200  # build_form6_rows 상한(lib/form6/form6_rows.dart form6RowsCap)

# 현행 별지 6(제2026-19호) 16칸. (머리글 1행, 머리글 2행 — None이면 1행과 세로 병합)
HEADER = [
    ("연번", None), ("유해화학\n물질명", None), ("물질\n구분", None), ("화학물질\n식별번호", None), ("고유\n번호", None),
    ("물질\n상태", None), ("함량\n(%)", None), ("비중", None),
    ("폭발한계(%)", "하한"), ("폭발한계(%)", "상한"), ("독성구분", "항목"), ("독성구분", "구분"),
    ("위험노출수준", None), ("허용농도값", None), ("증기압\n(20 ℃,\nmmHg)", None), ("부식성\n(유, 무)", None),
]
FLAT = ["연번", "유해화학물질명", "물질구분", "CAS", "고유번호", "물질상태", "함량(%)", "비중",
        "폭발한계 하한", "폭발한계 상한", "독성 항목", "독성 구분", "위험노출수준", "허용농도값", "증기압", "부식성"]
# 응답 fields 키 → 칸 이름(검토사항에 쓴다)
FIELD_LABEL = {
    "name": "유해화학물질명", "material_class": "물질구분", "unique_number": "고유번호", "content": "함량(%)",
    "state": "물질상태", "specificGravity": "비중", "lel": "폭발한계 하한", "uel": "폭발한계 상한",
    "toxicity": "독성구분", "exposure": "위험노출수준", "twa": "허용농도값", "vaporPressure": "증기압", "corrosive": "부식성",
}
REVIEW_STATUS = {"확인필요", "자료없음"}
NO_CAS = "CAS 미기재 — 공급사 확인"
YELLOW = "FFF2CC"


class FillError(Exception):
    """입력이 어긋나 서식을 만들 수 없다."""


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ── 성분표 펼치기 ──

def flatten(extract: dict) -> list[dict]:
    """제품ㆍ성분을 key = '제품순번-성분순번'(1부터)으로 펼친다. CAS 없는 성분도 남긴다(cas 빈 문자열)."""
    products = extract.get("products")
    if not isinstance(products, list) or not products:
        raise FillError("extract.json의 products가 비어 있다")
    out = []
    for pi, p in enumerate(products, 1):
        comps = p.get("components")
        if not isinstance(comps, list) or not comps:
            raise FillError(f"{pi}번째 제품({p.get('product', '?')})에 components가 없다 — 3번 항목을 다시 읽는다")
        for ci, c in enumerate(comps, 1):
            out.append({
                "key": f"{pi}-{ci}",
                "product": p.get("product", ""),
                "file": p.get("file", ""),
                "state": (p.get("state") or "").strip(),
                "name": c.get("name", ""),
                "cas": (c.get("cas") or "").strip(),
                "content": c.get("content", ""),
                "decision": c.get("decision"),
                "reason": c.get("reason"),
            })
    return out


def items_of(extract: dict) -> dict:
    """build_form6_rows 입력. 제품명ㆍ파일명은 보내지 않는다(F 결정 — 서버에 사업장 정보를 보내지 않음)."""
    items = []
    for c in flatten(extract):
        if not c["cas"]:
            continue
        it = {"key": c["key"], "cas": c["cas"], "content": c["content"], "state": c["state"]}
        if c["decision"] is not None:
            it["decision"] = c["decision"]
            it["reason"] = c["reason"] or ""
        items.append(it)
    if not items:
        raise FillError("CAS가 있는 성분이 하나도 없다 — 도구를 부를 것이 없다")
    if len(items) > ITEM_CAP:
        raise FillError(f"CAS 있는 성분 {len(items)}개 — build_form6_rows 상한 {ITEM_CAP}개를 넘는다. 제품을 나눠 extract.json 여러 개로 돌린다")
    return {"items": items}


def check_response(extract: dict, resp: dict) -> list[dict]:
    """응답 components가 보낸 items와 개수ㆍkeyㆍ순서가 같은지. 같으면 펼친 성분 목록을 돌려준다."""
    if "components" not in resp or "rows" not in resp:
        raise FillError("rows.json에 components/rows가 없다 — build_form6_rows 응답 전체를 고치지 말고 그대로 저장한다")
    sent = items_of(extract)["items"]
    got = resp["components"]
    if len(got) != len(sent):
        raise FillError(f"성분 개수가 다르다: 보낸 {len(sent)}개, 응답 {len(got)}개")
    for i, (s, g) in enumerate(zip(sent, got), 1):
        if g.get("key") != s["key"]:
            raise FillError(f"{i}번째 성분의 key가 다르다: 보낸 {s['key']!r}, 응답 {g.get('key')!r}")
    return flatten(extract)


# ── 칸 값 ──

def _num_text(v) -> str:
    """숫자 → 글자. 지수 표기(5e-06)를 쓰지 않는다 — 서식에 그대로 옮겨 적는 값이다."""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, float):
        return format(Decimal(repr(v)), "f")
    return str(v)


def number_or_text(v, condition: str | None = None):
    """숫자 칸(비중ㆍ폭발한계ㆍ증기압): 순수 숫자면 숫자, 범위ㆍ온도 병기는 문자열."""
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        num = v
    else:
        try:
            num = float(str(v).strip())
        except ValueError:
            return str(v)
    if condition and condition.replace(" ", "") not in ("20℃", "20°C"):
        return f"{_num_text(num)} ({condition})"
    return int(num) if isinstance(num, float) and num.is_integer() else num


def split_candidate(c: str) -> tuple[str, str]:
    """'급성 독성(경구) 구분 3 (H301)' → ('급성 독성(경구)', '3 (H301)')."""
    head, sep, tail = c.rpartition(" 구분 ")
    return (head, tail) if sep else (c, "")


def text(v) -> str:
    return "" if v is None else _num_text(v) if isinstance(v, (int, float)) else str(v)


def form_row(row: dict) -> tuple[list, set[int], dict[int, str]]:
    """서식 16칸 값, 노란색 칸 번호(0부터), 칸 메모."""
    f = row["fields"]
    yellow: set[int] = set()
    notes: dict[int, str] = {}

    def mark(i: int, cell: dict):
        if cell.get("status") in REVIEW_STATUS:
            yellow.add(i)
        if cell.get("note"):
            notes[i] = cell["note"]

    cls = f["material_class"]
    met, every = cls.get("met", []), cls.get("all", [])
    cls_text = ", ".join(met) + (f" (전체 분류: {', '.join(every)})" if every != met else "")
    tox = f["toxicity"]
    cands = tox.get("candidates") or []
    tox_items = "\n".join(split_candidate(c)[0] for c in cands)
    tox_grades = "\n".join(split_candidate(c)[1] for c in cands)
    twa = f["twa"]
    twa_text = text(twa.get("value"))
    if twa_text and twa.get("unit"):
        twa_text = f"{twa_text} {twa['unit']}"
    vp = f["vaporPressure"]

    values = [
        row["no"], text(f["name"].get("value")), cls_text, row["cas"], text(f["unique_number"].get("value")),
        text(f["state"].get("value")), text(f["content"].get("value")),
        number_or_text(f["specificGravity"].get("value")),
        number_or_text(f["lel"].get("value")), number_or_text(f["uel"].get("value")),
        tox_items, tox_grades, text(f["exposure"].get("value")), twa_text,
        number_or_text(vp.get("value"), vp.get("condition")), text(f["corrosive"].get("value")),
    ]
    for i, k in [(1, "name"), (2, "material_class"), (4, "unique_number"), (5, "state"), (6, "content"),
                 (7, "specificGravity"), (8, "lel"), (9, "uel"), (12, "exposure"), (13, "twa"),
                 (14, "vaporPressure"), (15, "corrosive")]:
        mark(i, f[k])
    for i in (10, 11):
        mark(i, tox)
    if row.get("pending"):
        yellow.add(6)
        notes[6] = (notes[6] + " / " if 6 in notes else "") + f"함량 불명 성분 {', '.join(row['pending'])} — 이 행에 넣을지 사용자 확인"
    return values, yellow, notes


# ── 검토사항 ──

def review_items(comps: list[dict], resp: dict) -> list[dict]:
    """검토사항 행: {구분, 연번, key, 제품, 성분, CAS, 함유량, 내용}."""
    by_key = {c["key"]: c for c in comps}
    row_of = {k: r["no"] for r in resp["rows"] for k in r.get("components", []) + r.get("pending", [])}
    out: list[dict] = []

    def add(kind: str, key: str | None, content: str, no=None):
        c = by_key.get(key, {}) if key else {}
        out.append({"구분": kind, "연번": no if no is not None else row_of.get(key, ""), "key": key or "",
                    "제품": c.get("product", ""), "성분": c.get("name", ""), "CAS": c.get("cas", ""),
                    "함유량": c.get("content", ""), "내용": content})

    for g in resp["components"]:
        if g.get("judgement") == "대상" and g.get("notes"):
            add("판정 메모(대상)", g["key"], " / ".join(g["notes"]))
    for g in resp["components"]:
        if g.get("judgement") == "불명":
            where = "같은 행의 pending" if g["key"] in row_of else "행 없음(pending_rows)"
            add("불명", g["key"], " / ".join(g.get("notes", [])) + f" — {where}. decision과 reason을 넣어 다시 돌린다")
    for p in resp.get("pending_rows", []):
        add("행 보류(pending_rows)", None, f"{p.get('name') or ''} {p['cas']} {p.get('state', '')} — 성분 {', '.join(p['keys'])}이 모두 불명이라 행을 만들지 않았다")
    for g in resp["components"]:
        if g.get("user_decided"):
            auto = f", 자동 판정은 {g['auto_judgement']}" if g.get("auto_judgement") else ""
            add("사용자 판정", g["key"], f"{g['judgement']} — 근거: {g.get('decision_reason', '')}{auto}")
    by_resp = {g["key"]: g for g in resp["components"]}
    for e in resp.get("excluded", []):
        why = e["reason"]
        g = by_resp.get(e["key"], {})
        if why in ("CAS 오류", "입력 오류") and g.get("reason"):
            why = f"{why}: {g['reason']}"
        add("제외", e["key"], why)
    for c in comps:
        if not c["cas"]:
            add("제외", c["key"], NO_CAS)
    for r in resp["rows"]:
        for k, cell in r["fields"].items():
            if cell.get("status") in REVIEW_STATUS:
                add("확인 칸", None, f"{FIELD_LABEL.get(k, k)}: {cell['status']}" + (f" — {cell['note']}" if cell.get("note") else ""), no=r["no"])
    for k, v in (resp.get("field_notes") or {}).items():
        add("칸 공통", None, f"{FIELD_LABEL.get(k, k)}: {v}", no="")
    if resp.get("aiha_notice"):
        add("출처 고지", None, f"{resp['aiha_notice']} (위험노출수준 칸의 ERPG 값 — 출처 AIHA ERPG®)", no="")
    return out


def summary(comps: list[dict], resp: dict, forms: list[tuple]) -> dict:
    ex = dict(resp.get("excluded_counts") or {})
    no_cas = sum(1 for c in comps if not c["cas"])
    if no_cas:
        ex["CAS 미기재"] = no_cas
    mid = sum(1 for g in resp["components"]
              if g.get("judgement") == "대상" and any(n.startswith("중간값") for n in g.get("notes", [])))
    return {"rows": len(resp["rows"]), "excluded": ex, "midpoint": mid,
            "unknown": (resp.get("counts") or {}).get("불명", 0), "review_cells": sum(len(y) for _, y, _ in forms)}


def summary_line(s: dict) -> str:
    ex = s["excluded"]
    ex_text = f"제외 {sum(ex.values())}" + (f"({', '.join(f'{k} {v}' for k, v in ex.items())})" if ex else "")
    return (f"행 {s['rows']} · {ex_text} · 중간값 메모 {s['midpoint']} · 불명 {s['unknown']}"
            f" · 확인필요 칸 {s['review_cells']}")


def _md(v) -> str:
    return str(v).replace("|", "\\|").replace("\n", "<br>")


def markdown(forms: list[tuple], review: list[dict], s: dict) -> str:
    out = [summary_line(s), "", "| " + " | ".join(FLAT) + " |", "|" + "---|" * len(FLAT)]
    for values, yellow, _ in forms:
        out.append("| " + " | ".join(_md(v) + (" ⚠" if i in yellow else "") for i, v in enumerate(values)) + " |")
    out += ["", "⚠ = 확인필요ㆍ자료없음ㆍ불명 성분이 걸린 칸(엑셀에서는 노란색)", "", "검토사항:"]
    for r in review:
        who = " ".join(x for x in (f"[{r['연번']}]" if r["연번"] != "" else "", r["key"], r["제품"], r["성분"], r["CAS"]) if x)
        out.append(f"- {r['구분']}: {who} — {r['내용']}" if who else f"- {r['구분']}: {r['내용']}")
    return "\n".join(out)


def write_xlsx(forms: list[tuple], review: list[dict], path: str) -> None:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "별지6"
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for col, (top, sub) in enumerate(HEADER, 1):
        ws.cell(1, col, top)
        if sub is not None:
            ws.cell(2, col, sub)
    for col, (top, sub) in enumerate(HEADER, 1):
        if sub is None:
            ws.merge_cells(start_row=1, start_column=col, end_row=2, end_column=col)
    ws.merge_cells("I1:J1")
    ws.merge_cells("K1:L1")
    for row in ws.iter_rows(min_row=1, max_row=2, max_col=len(HEADER)):
        for cell in row:
            cell.font = Font(bold=True)
            cell.alignment = center
            cell.border = box

    fill = PatternFill("solid", fgColor=YELLOW)
    for values, yellow, notes in forms:
        ws.append(values)
        r = ws.max_row
        for i in range(len(values)):
            cell = ws.cell(r, i + 1)
            cell.border = box
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if i in yellow:
                cell.fill = fill
            if i in notes:
                cell.comment = Comment(notes[i], "form6-fill")
    for col, w in zip("ABCDEFGHIJKLMNOP", [6, 22, 16, 13, 18, 8, 10, 9, 8, 8, 26, 12, 18, 14, 14, 9]):
        ws.column_dimensions[col].width = w

    rs = wb.create_sheet("검토사항")
    cols = ["구분", "연번", "key", "제품", "성분", "CAS", "함유량", "내용"]
    rs.append(cols)
    for cell in rs[1]:
        cell.font = Font(bold=True)
    for r in review:
        rs.append([r[c] for c in cols])
    for col, w in zip("ABCDEFGH", [18, 6, 7, 26, 26, 13, 12, 90]):
        rs.column_dimensions[col].width = w
    for row in rs.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    wb.save(path)


def build(extract: dict, resp: dict) -> tuple[list[tuple], list[dict], dict]:
    comps = check_response(extract, resp)
    forms = [form_row(r) for r in resp["rows"]]
    review = review_items(comps, resp)
    return forms, review, summary(comps, resp, forms)


def main(argv: list[str]) -> int:
    # Windows 콘솔 기본 cp949는 '—'ㆍ'ㆍ'를 못 쓴다 — 출력은 늘 utf-8
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        if len(argv) >= 2 and argv[0] == "items":
            print(json.dumps(items_of(load_json(argv[1])), ensure_ascii=False))
            return 0
        if len(argv) >= 3 and argv[0] == "fill":
            out_path = None
            if "--xlsx" in argv:
                i = argv.index("--xlsx")
                if i + 1 >= len(argv):
                    raise FillError("--xlsx 뒤에 파일 경로가 없다")
                out_path = argv[i + 1]
            forms, review, s = build(load_json(argv[1]), load_json(argv[2]))
            print(markdown(forms, review, s))
            if out_path:
                write_xlsx(forms, review, out_path)
                print(f"\n엑셀 저장: {out_path}")
            return 0
    except FillError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    except (OSError, json.JSONDecodeError) as e:
        print(f"오류: 입력 파일을 읽지 못했다 — {e}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
