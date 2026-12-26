"""MSDS 성분 정리표 — 모델이 뽑은 성분(extract.json)과 classify_cas 응답을 합쳐 표를 만든다.

  python build_table.py cas   extract.json                        → classify_cas에 넣을 CAS 배열(JSON)
  python build_table.py table extract.json classify.json          → 화면용 마크다운 표
  python build_table.py table extract.json classify.json --xlsx out.xlsx   → 위 + 엑셀 파일

extract.json 형식:
  {"products": [{"product": "제품명", "file": "원본.pdf",
                 "components": [{"name": "성분", "cas": "CAS 또는 빈 문자열", "content": "함유량 원문", "note": "선택"}]}]}

분류 문구ㆍ비고는 classify_cas 응답의 class_labelㆍremarks를 그대로 옮긴다 — 여기서도 모델도 만들지 않는다.
어긋나면 표를 만들지 않고 stderr에 이유를 쓰고 종료 코드 1.
"""

from __future__ import annotations

import datetime
import json
import sys

COLUMNS = ["제품", "구분", "성분", "CAS", "함유량", "물질 분류", "비고", "원본 파일"]

NO_CAS = "확인 불가(CAS 없음)"


class TableError(Exception):
    """입력이 어긋나 표를 만들 수 없다."""


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def products_of(extract: dict) -> list[dict]:
    products = extract.get("products")
    if not isinstance(products, list) or not products:
        raise TableError("extract.json의 products가 비어 있다")
    for i, p in enumerate(products, 1):
        comps = p.get("components")
        if not isinstance(comps, list) or not comps:
            raise TableError(f"{i}번째 제품({p.get('product', '?')})에 components가 없다 — 3번 항목을 다시 읽는다")
    return products


def cas_list(extract: dict) -> list[str]:
    """CAS가 있는 성분만, 표 순서대로, 원문 표기 그대로."""
    return [
        c["cas"].strip()
        for p in products_of(extract)
        for c in p["components"]
        if (c.get("cas") or "").strip()
    ]


def table_text(item: dict, i: int) -> tuple[str, list[str]]:
    """i번째 응답 항목의 (물질 분류, 비고 조각들). 없거나 형식이 다르면 만들어 채우지 않고 멈춘다."""
    label, remarks = item.get("class_label"), item.get("remarks")
    if not (isinstance(label, str) and label
            and isinstance(remarks, list) and all(isinstance(r, str) for r in remarks)):
        raise TableError(f"{i}번째 응답({item.get('input')!r})에 표 문구(class_label, remarks)가 없다 — "
                         "classify.json이 응답 그대로가 아니거나 서버가 옛 판이다. 문구를 만들어 채우지 말고 "
                         "응답을 다시 통째로 저장한다. 그래도 같으면 표를 만들지 않고 사용자에게 알린다")
    return label, remarks


def build_rows(extract: dict, classify: dict) -> tuple[list[dict], dict]:
    """성분 행 목록과 요약. 행마다 COLUMNS 키 + 'classified'(제품 색칠용)."""
    products = products_of(extract)
    wanted = cas_list(extract)
    items = classify.get("items")
    if not isinstance(items, list):
        raise TableError("classify.json에 items가 없다 — classify_cas 응답 전체를 그대로 저장한다")
    if len(items) != len(wanted):
        raise TableError(f"CAS 개수가 다르다: 추출 {len(wanted)}개, classify_cas 응답 {len(items)}개")
    for i, (cas, item) in enumerate(zip(wanted, items), 1):
        if (item.get("input") or "").strip() != cas:
            raise TableError(f"{i}번째 CAS가 다르다: 추출 {cas!r}, 응답 input {item.get('input')!r}")
    texts = [table_text(item, i) for i, item in enumerate(items, 1)]

    it = iter(zip(items, texts))
    rows: list[dict] = []
    classified_products = 0
    no_cas = 0
    for p in products:
        comps = p["components"]
        product_rows = []
        for c in comps:
            has_cas = bool((c.get("cas") or "").strip())
            if has_cas:
                item, (cls, remarks) = next(it)
            else:
                item, cls, remarks = None, NO_CAS, ["MSDS에 CAS 미기재"]
                no_cas += 1
            note = (c.get("note") or "").strip()
            product_rows.append({
                "제품": "", "구분": "", "원본 파일": "",
                "성분": c.get("name", ""),
                "CAS": (c.get("cas") or "").strip(),
                "함유량": c.get("content", ""),
                "물질 분류": cls,
                "비고": ". ".join([*remarks, note] if note else remarks),
                "listed": item is not None and item.get("status") == "listed",
            })
        product_rows[0]["제품"] = p.get("product", "")
        product_rows[0]["구분"] = "혼합물" if len(comps) >= 2 else "단일성분"
        product_rows[0]["원본 파일"] = p.get("file", "")
        classified = any(r["listed"] for r in product_rows)
        classified_products += classified
        for r in product_rows:
            r["classified"] = classified
        rows.extend(product_rows)

    summary = {
        "products": len(products),
        "components": len(rows),
        "classified_products": classified_products,
        "no_cas": no_cas,
        "notice": (classify.get("source") or {}).get("notice", ""),
    }
    return rows, summary


def summary_line(s: dict) -> str:
    return (f"제품 {s['products']}건 · 성분 {s['components']}행 · 분류 해당 제품 {s['classified_products']}건"
            f" · CAS 없는 성분 {s['no_cas']}행")


def footnotes(s: dict, today: str) -> list[str]:
    return [
        "노란색 = 물질 분류에 해당하는 성분이 하나라도 있는 제품.",
        "성분·함유량은 MSDS 3번 항목 원문 표기 그대로다(부등호·범위 포함, 숫자로 바꾸지 않음).",
        f"물질 분류는 {s['notice'] or '「유해화학물질의 규정수량에 관한 규정」'} 별표 2·3을 CAS로 조회한 결과다"
        f"(FindChem classify_cas, {today}).",
        "함유량이 함량기준에 미달하는지는 판정하지 않았다 — 비고의 함량기준과 직접 비교해야 한다.",
        "구분(혼합물/단일성분)은 3번 항목의 성분 수로만 정했다(2개 이상 = 혼합물).",
    ]


def _md(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def markdown(rows: list[dict], s: dict) -> str:
    out = [summary_line(s), "", "| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    for r in rows:
        out.append("| " + " | ".join(_md(r[c]) for c in COLUMNS) + " |")
    return "\n".join(out)


def write_xlsx(rows: list[dict], s: dict, path: str, today: str) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "MSDS 성분"
    ws.append(COLUMNS)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    yellow = PatternFill("solid", fgColor="FFF2CC")
    for r in rows:
        ws.append([r[c] for c in COLUMNS])
        if r["classified"]:
            for cell in ws[ws.max_row]:
                cell.fill = yellow
    ws.append([])
    for line in footnotes(s, today):
        ws.append([line])
    widths = {"A": 28, "B": 10, "C": 40, "D": 13, "E": 12, "F": 30, "G": 50, "H": 40}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2, max_row=len(rows) + 1):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(path)


def main(argv: list[str]) -> int:
    try:
        if len(argv) >= 2 and argv[0] == "cas":
            print(json.dumps(cas_list(load_json(argv[1])), ensure_ascii=False))
            return 0
        if len(argv) >= 3 and argv[0] == "table":
            rows, s = build_rows(load_json(argv[1]), load_json(argv[2]))
            today = datetime.date.today().isoformat()
            print(markdown(rows, s))
            if "--xlsx" in argv:
                i = argv.index("--xlsx")
                if i + 1 >= len(argv):
                    raise TableError("--xlsx 뒤에 파일 경로가 없다")
                write_xlsx(rows, s, argv[i + 1], today)
                print(f"\n엑셀 저장: {argv[i + 1]}")
            return 0
    except TableError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    except (OSError, json.JSONDecodeError) as e:
        print(f"오류: 입력 파일을 읽지 못했다 — {e}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
