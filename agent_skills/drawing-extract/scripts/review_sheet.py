"""검토표(drawings_review.xlsx)를 쓰고 읽는다 — build_asset.py가 부른다.

사람이 적는 곳은 '확인필요' 시트의 파란 칸 둘(사용자 확정 값ㆍ확정 이유)뿐이고, 읽을 때도 그 둘과 숨은 칸 키만 읽는다.
"""

from __future__ import annotations

import io
from pathlib import Path

from build_asset import CHECK, EQUIPMENT_FIELDS, RULES, STREAM_FIELDS, codes, iter_cells

HEADERS = ["번호", "도면", "대상", "도면 표기", "도면 원문", "AI 판단", "사용자 확정 값", "확정 이유(선택)", "AI 판단의 이유 및 확인할 것", "칸 수", "원문 조각", "칸 키"]
WIDTHS = [7, 12, 20, 18, 20, 22, 18, 28, 60, 6, 50, 10]
COL = {h: i for i, h in enumerate(HEADERS, 1)}
KEY_CHUNK = 30000  # 엑셀 한 칸은 32,767자 — 넘으면 조용히 잘리므로 여러 칸에 나눈다
MAX_PIECES = 3     # 원문 조각은 도면 3장까지 이어 붙인다(넘으면 몇 장 중 몇 장인지 적는다)

KOR = {"name": "설비명", "type": "형식", "capacity_m3": "용량", "charge_kg": "충전량", "size": "크기", "material": "재질", "op_press_mpa": "운전 압력",
       "design_press_mpa": "설계 압력", "op_temp_c": "운전 온도", "design_temp_c": "설계 온도", "motor": "동력", "discharge_flow": "토출 유량",
       "discharge_press": "토출 압력", "substances": "물질", "phase_operating": "상", "conc": "농도", "flow": "유량", "temp": "온도", "press": "압력", "volume": "부피",
       "substance_name": "물질 이름", "amount": "물질별 양", "dwg_no": "도면번호", "title": "도면명", "process": "공정명", "company": "회사명", "date": "날짜",
       "rev": "개정", "text": "운전 메모"}
LINE_KOR = "배관 크기"

# 이유 코드 → (왜 의심하나, 무엇을 묻나)
EXPLAIN = {
    "word": ("숫자 대신 '{raw}'(이)라고 적혀 있어 숫자로 정하지 않았습니다.", "숫자로 쓴다면 얼마입니까(적힌 그대로 두려면 '맞음')?"),
    "qualifier": ("'{raw}'의 '~'가 '약'인지 '까지'인지 도면만으로는 모릅니다.", "쓸 값은 얼마입니까(이 숫자 그대로면 '맞음')?"),
    "range": ("값이 범위로 적혀 있습니다.", "쓸 값은 얼마입니까(범위 그대로면 '맞음')?"),
    "two_values": ("한 칸에 값이 둘 이상 적혀 있어 앞의 값만 읽었습니다.", "이 칸에 쓸 값은 얼마입니까(앞의 값이면 '맞음')?"),
    "gauge": ("MPa로 환산했습니다. 게이지압인지 절대압인지 도면에 없습니다.", "이 값을 그대로 씁니까(그러면 '맞음', 아니면 쓸 MPa 값)?"),
    "unit_unknown": ("이 단위를 MPa로 바꾸는 규칙이 없거나 단위가 없습니다.", "MPa로는 얼마입니까?"),
    "unit_ambiguous": ("한 표에 단위가 둘 이상이라 이 값의 단위를 정하지 않았습니다.", "단위까지 적으면 얼마입니까?"),
    "unparsed": ("숫자로 읽을 수 없는 표기입니다.", "쓸 값은 얼마입니까?"),
    "conflict": ("도면마다 값이 다르게 적혀 있어 어느 쪽도 고르지 않았습니다.", "실제 값은 무엇입니까?"),
    "copy": ("설비명이나 형식이 다른 설비와 명세가 똑같아 도면 복사 실수로 보입니다.", "이 설비의 실제 값은 무엇입니까(도면 값이 맞으면 '맞음')?"),
    "tag_dup": ("같은 태그가 설비 둘 이상에 붙어 있습니다(이름ㆍ형식이 다르거나, 한 도면의 명세표에 두 번).", "이 설비의 이름이 맞습니까(맞으면 '맞음', 아니면 실제 이름)?"),
    "geometry": ("적힌 용량이 크기로 계산한 부피와 많이 다릅니다.", "실제 용량은 얼마입니까(도면 값이 맞으면 '맞음')?"),
    "model": ("도면에서 글자로 뽑히지 않아 AI가 그림을 보고 읽었습니다.", "도면과 같습니까(같으면 '맞음', 다르면 고친 값)?"),
    "garbled": ("글자가 깨졌거나 뒤집혀 뽑혔을 수 있습니다.", "도면에 적힌 것은 무엇입니까(이대로면 '맞음')?"),
    "phase": ("고체ㆍ액체ㆍ기체ㆍ액화가스 중 어느 것인지 정하지 못했습니다.", "어느 상태입니까(적힌 그대로 두려면 '맞음')?"),
    "substance": ("흐름표의 물질과 설비명이 하나로 맞아떨어지지 않습니다.", "이 설비가 취급하는 물질은 무엇입니까?"),
    "stale": ("전에 판정한 뒤 도면 값이 바뀌었습니다.", "지금 도면 기준으로 쓸 값은 무엇입니까?"),
}
ASK_FIRST = ["stale", "conflict", "copy", "tag_dup", "geometry"]  # 이유가 여럿이면 이 순서로 묻는다

SHEETS = {
    "안내": "지금 보는 시트. 쓰는 법과 시트 설명.",
    "확인필요": "★ 사람이 봐야 할 칸만 모은 작업 목록(모든 도면을 합쳐서). 왼쪽부터 읽으면 '도면 X의 대상 Y에 적힌 항목을 AI는 이렇게 읽었다 — 사용자 확정 값은?'이 된다. 판정을 적는 유일한 시트.",
    "도면": "참고용. 처리한 도면 목록(한 행 = 도면 한 장). 판정 칸 없음.",
    "설비": "참고용. 명세표에서 뽑은 설비 목록(한 행 = 설비 한 대). 노란 칸은 확인필요에 올라가 있다. 판정 칸 없음.",
    "흐름": "참고용. 흐름표에서 뽑은 흐름 목록. 흐름번호는 도면마다 1부터라 '출처 도면'과 함께 본다. 판정 칸 없음.",
    "배관": "참고용. 배관 크기 표기 목록. 어느 설비에 붙는 배관인지는 판정하지 않는다. 판정 칸 없음.",
    "충돌": "참고용. 도면끼리 값이 다르거나 복사ㆍ중복이 의심되는 경우. 어느 쪽이 맞는지 정하지 않고 모든 값과 출처를 보인다. 판정 칸 없음.",
    "메모": "참고용. 표 밖에 적힌 글을 해석하지 않고 옮긴 것. 판정 칸 없음.",
}
DRAWING_SHEET = "도면_"
DRAWING_RULE = "도면_d1, 도면_d2 … = 도면 한 장의 전체 그림(d1은 '도면' 시트의 id). 원문 조각만으로 앞뒤가 부족할 때 본다. 판정 칸 없음."


def fmt(cell, value=None):
    """단위를 붙인 값. 숫자를 못 정했으면 그렇다고 적는다."""
    c = value if value is not None else cell
    v, unit = c.get("value"), {"m3": "m³"}.get(c.get("unit"), c.get("unit") or "")
    if v is None:
        return "후보: " + ", ".join(cell["candidates"]) if cell.get("candidates") else "(숫자로 정하지 않음)" if "unit" in cell else "(정하지 않음)"
    if isinstance(v, dict):
        tail = f"~{c['value_max']:.10g}" if c.get("value_max") is not None else ""
        return f"{v['each']:g} {unit} × {v['count']} = {v['total']:g} {unit}" if v["count"] else f"{c.get('qualifier', '')}{v['total']:g}{tail} {unit}"
    if isinstance(v, str):
        return v
    tail = f"~{c['value_max']:.10g}" if c.get("value_max") is not None else ""
    return f"{c.get('qualifier', '')}{v:.10g}{tail} {unit}".strip()


def label_of(kind, field, cell):
    kor = LINE_KOR if kind == "line" else KOR[field]
    raw = cell.get("label_raw")
    return kor if not raw else raw if kor in raw else f"{raw} ({kor})"


def target_of(kind, owner):
    if kind == "equipment":
        return f"{owner['tag']}\n({owner['name']['value'] or '설비명 없음'})"
    if kind == "stream":
        return f"흐름 {owner['key']}"
    return {"drawing": "표제란", "line": "배관 표기", "note": "표 밖의 글"}[kind]


def question(cell, n):
    cs = codes(cell)
    why = " ".join(EXPLAIN[c][0].format(raw=cell["raw"]) for c in cs)
    rules = " / ".join(dict.fromkeys(RULES[c] for c in cs))
    note = f" [{cell['note']}]" if cell.get("note") else ""
    many = f" 이 행에 적으면 {n}칸 모두에 들어갑니다." if n > 1 else ""
    first = next((c for c in ASK_FIRST if c in cs), cs[0])
    return f"{why}{note} ({rules}){many} {EXPLAIN[first][1]}"


def asked_alone(item, proposed):
    """후보만 있고 하나로 정하지 못한 물질 칸은 설비마다 묻는다 — 같은 도면의 설비라도 다루는 물질은 다르다. 태그 하나를 펼친 설비끼리는 함께."""
    if item["field"] == "substances" and proposed is None:
        return item["owner"].get("expanded_from") or item["owner"]["key"]
    return None


BULK_SHEET = {"note": "메모", "line": "배관"}  # 그림에서 읽은 메모ㆍ배관 → 종류마다 한 행(사용자 2026-12-21)


def in_bulk(item):
    """다른 이유가 함께 있는 칸(깨진 글자 등)은 따로 묻는다."""
    cell = item["cell"]
    return item["kind"] in BULK_SHEET and (cell["source"]["kind"] == "model" and codes(cell) == ["model"] or bool(cell.get("_was_model_only")))


def is_bulk(items):
    return len(items) > 1 and in_bulk(items[0]) and len({(i["cell"].get("overridden_from") or i["cell"])["raw"] for i in items}) > 1


def review_rows(asset):
    """확인필요 칸을 이유와 원문이 같은 것끼리 한 행으로. 이미 판정한 칸은 뒤에 따로(현재 값을 미리 적어 둔다)."""
    todo, done = {}, {}
    for key, cell, kind, owner, field in iter_cells(asset):
        item = {"key": key, "cell": cell, "kind": kind, "owner": owner, "field": field}
        if cell["status"] == CHECK:
            # note까지 같아야 같은 이유다 — 복사 의심의 두 설비(서로를 가리킨다)를 묶으면 판정 하나가 둘 다 덮는다
            # 물질별 양은 물질이 다르면 따로 묻는다
            what = cell.get("label_raw") if field == "amount" else None
            if in_bulk(item):
                todo.setdefault((kind, field, "그림에서 읽음"), []).append(item)
                continue
            todo.setdefault((kind, field, what, cell["raw"], tuple(codes(cell)), cell.get("note"), fmt(cell),
                             asked_alone(item, cell["value"])), []).append(item)
        elif o := cell.get("_override"):
            if in_bulk(item):
                done.setdefault((kind, field, "그림에서 읽음", o["raw"], o.get("reason", "")), []).append(item)
                continue
            done.setdefault((kind, field, cell["raw"], o["raw"], o.get("reason", ""), asked_alone(item, o["from"].get("value"))), []).append(item)
    return list(todo.values()), list(done.values())


def targets_text(items, names):
    """도면 열과 대상 열 — 도면마다 한 줄. 이어지는 흐름번호는 '흐름 1~8'로 줄인다."""
    by = {}
    for i in items:
        by.setdefault(i["cell"]["source"]["drawing"], []).append(i)
    left, right = [], []
    for did, group in by.items():
        ts = list(dict.fromkeys(target_of(i["kind"], i["owner"]) for i in group))
        nos = [i["owner"].get("no") for i in group]
        if group[0]["kind"] == "stream" and len(ts) > 1 and all(isinstance(n, int) for n in nos) and sorted(set(nos)) == list(range(min(nos), max(nos) + 1)) \
                and len(ts) == len(set(nos)):
            ts = [f"흐름 {min(nos)}~{max(nos)}"]
        left.append(names[did])
        right.append(", ".join(t if len(by) == 1 and len(ts) == 1 else t.replace("\n", " ") for t in ts))
    return "\n".join(left), "\n".join(right)


class Pages:
    """쪽 그림에서 조각을 잘라 낸다."""

    def __init__(self, asset, scan, base):
        self.info = {d["id"]: p for d, p in zip(asset["drawings"], scan["pages"])}
        self.base = Path(base)
        self.cache = (None, None)

    def image(self, did):
        from PIL import Image

        if self.cache[0] != did:
            self.cache = (did, Image.open(self.base / self.info[did]["image"]).convert("L"))
        return self.cache[1]

    def box(self, did, bbox, pad=(6, 4)):
        """bbox(점) → 그림 안의 자를 범위(픽셀). 여백을 더하고 쪽 밖은 자른다."""
        p = self.info[did]
        k, (ox, oy) = p["dpi"] / 72, p.get("origin", [0, 0])
        w, h = self.image(did).size
        return (max(0, int((bbox[0] - ox - pad[0]) * k)), max(0, int((bbox[1] - oy - pad[1]) * k)),
                min(w, int((bbox[2] - ox + pad[0]) * k) + 1), min(h, int((bbox[3] - oy + pad[1]) * k) + 1))

    def crop(self, pieces):
        """[(도면, bbox)] → 위아래로 이어 붙인 그림. 조각이 없으면 None."""
        from PIL import Image

        ims = [self.image(d).crop(self.box(d, b)) for d, b in pieces[:MAX_PIECES]]
        if not ims:
            return None
        out = Image.new("L", (max(i.width for i in ims), sum(i.height for i in ims) + 10 * (len(ims) - 1)), 255)
        y = 0
        for i in ims:
            out.paste(i, (0, y))
            y += i.height + 10
        return out


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def pieces_of(items, pages):
    """칸들의 출처를 도면마다 한 조각으로. 멀리 떨어진 칸까지 합쳐 쪽 전체가 되면 첫 칸만."""
    by = {}
    for i in items:
        for s in [i["cell"]["source"], *i["cell"].get("other_sources", [])]:
            if s.get("bbox"):
                b = list(s["bbox"])
                if i["kind"] == "stream" and i["owner"].get("_label_x0") is not None:
                    b[0] = min(b[0], i["owner"]["_label_x0"])  # 행 머리까지 보여야 무슨 값인지 안다
                if i["kind"] == "equipment" and i["owner"].get("_bbox") and s["drawing"] == i["owner"]["_bbox_drawing"]:
                    b = union([b, i["owner"]["_bbox"]])
                by.setdefault(s["drawing"], []).append(b)
    out = []
    for did, boxes in by.items():
        u, p = union(boxes), pages.info[did]
        out.append((did, u if (u[2] - u[0]) * (u[3] - u[1]) <= 0.25 * p["width"] * p["height"] else boxes[0]))
    return out


def write_review(asset, scan, base, path, seen=0):
    """검토표를 쓰고 확인필요 행 수를 돌려준다. seen = 지금까지 보정 기록 건수(검토표가 어느 시점 것인지 알아야 옛 값과 새 판정을 가린다)."""
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.hyperlink import Hyperlink

    yellow, blue, grey = (PatternFill("solid", fgColor=c) for c in ("FFF2CC", "DDEBF7", "D9D9D9"))
    bold, wrap = Font(bold=True), Alignment(wrap_text=True, vertical="top")
    pages = Pages(asset, scan, base)
    short = {d["id"]: d["dwg_no"]["value"] or Path(d["file"]).name for d in asset["drawings"]}
    source_name = {d["id"]: f"{short[d['id']]} ({d['page']}쪽)" for d in asset["drawings"]}
    wb = Workbook()

    def sheet(title, headers, widths):
        ws = wb.create_sheet(title)
        ws.append(headers)
        for i, w in enumerate(widths, 1):
            ws.cell(1, i).font, ws.cell(1, i).fill = bold, grey
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"
        return ws

    def picture(ws, row, col, im, max_w=340):
        buf = io.BytesIO()
        im.quantize(16).save(buf, "PNG", optimize=True)
        buf.seek(0)
        x = XLImage(buf)
        if x.width > max_w:
            x.width, x.height = max_w, int(x.height * max_w / x.width)
        ws.add_image(x, f"{get_column_letter(col)}{row}")
        ws.row_dimensions[row].height = min(400, max(ws.row_dimensions[row].height or 15, x.height * 0.75 + 4))

    def link(ws, row, col, text, did):
        c = ws.cell(row, col, text)
        c.hyperlink = Hyperlink(ref=c.coordinate, location=f"'{DRAWING_SHEET}{did}'!A1")
        c.font = Font(color="0563C1", underline="single")

    def evidence(ws, row, col, pieces, did):
        im = pages.crop(pieces)
        if im is None:
            link(ws, row, col, "그림에서 읽은 값 — 도면 그림 보기", did)
            return
        if len(pieces) > MAX_PIECES:
            ws.cell(row, col, f"(도면 {len(pieces)}장 중 {MAX_PIECES}장의 조각)").alignment = Alignment(vertical="bottom")
        picture(ws, row, col, im)

    def finish(ws, row, cells=()):
        for c in ws[row]:
            c.alignment = wrap
        for col, cell in cells:
            if cell["status"] == CHECK:
                ws.cell(row, col).fill = yellow

    # 확인필요
    todo, done = review_rows(asset)
    n_cells = sum(len(g) for g in todo)
    ws = sheet("확인필요", HEADERS, WIDTHS)
    for n, items in enumerate([*todo, *done], 1):
        cell = items[0]["cell"]
        judged = cell.get("_override") if n > len(todo) else None
        dwg, target = targets_text(items, short)
        labels = " / ".join(dict.fromkeys(label_of(i["kind"], i["field"], i["cell"]) for i in items))
        pieces = pieces_of(items, pages)
        raw = cell["raw"] if cell["source"]["kind"] != "model" else "(글자로 뽑히지 않음 — 오른쪽 링크로 도면 그림을 본다)"
        ask = f"이미 반영된 판정입니다({judged['at']}). 바꾸려면 고쳐 적습니다." if judged else question(cell, len(items))
        ai = fmt(cell, cell["overridden_from"] if judged else None)
        if is_bulk(items):
            where = BULK_SHEET[items[0]["kind"]]
            raw, ai = f"(그림에서 읽은 {labels} {len(items)}건 — '{where}' 시트에서 본다)", f"{len(items)}건(원문은 '{where}' 시트)"
            ask = (f"그림에서 읽은 {labels} {len(items)}건을 한 행으로 묶었습니다(결정 ⑨). '{where}' 시트에서 훑어보고 맞으면 '맞음'만 적습니다 — "
                   "다른 글은 반영되지 않습니다. 틀린 건은 Claude에게 대화로 알려 주세요." + (f" (이미 반영됨 {judged['at']})" if judged else ""))
        ws.append([f"반영 {n - len(todo)}" if judged else n, dwg, target, labels, raw, ai,
                   judged["raw"] if judged else None, judged.get("reason") if judged else None, ask, len(items)])
        row = ws.max_row
        finish(ws, row)
        ws.cell(row, COL["AI 판단"]).font = bold
        if not judged:
            ws.cell(row, COL["AI 판단"]).fill = yellow
        for h in ("사용자 확정 값", "확정 이유(선택)"):
            ws.cell(row, COL[h]).fill = blue
            ws.cell(row, COL[h]).number_format = "@"  # '10-20' 같은 글을 엑셀이 날짜로 바꾸지 않게
        ws.row_dimensions[row].height = 75
        evidence(ws, row, COL["원문 조각"], pieces, cell["source"]["drawing"])
        chunk, col = "", COL["칸 키"]
        for key in (i["key"] for i in items):
            if chunk and len(chunk) + len(key) + 1 > KEY_CHUNK:
                ws.cell(row, col, chunk)
                chunk, col = "", col + 1
            chunk = f"{chunk}\n{key}" if chunk else key
        ws.cell(row, col, chunk)
    for col in range(COL["칸 키"], ws.max_column + 1):
        ws.column_dimensions[get_column_letter(col)].hidden = True

    # 도면
    per = {}
    for _, c, *_ in iter_cells(asset):
        if c["status"] == CHECK:
            per[c["source"]["drawing"]] = per.get(c["source"]["drawing"], 0) + 1
    ws = sheet("도면", ["id", "경로(사업장 폴더 기준)", "쪽", "종류", "도면번호", "도면명", "공정명", "회사명", "날짜", "개정", "글자 층", "그림 확인", "설비 수", "확인필요 칸 수", "그림"],
               [6, 60, 5, 7, 16, 24, 20, 22, 12, 7, 8, 9, 8, 12, 12])
    for d in asset["drawings"]:
        ws.append([d["id"], d["file"], d["page"], d["kind"], *(d[f]["value"] for f in ("dwg_no", "title", "process", "company", "date", "rev")), d["text_layer"],
                   "예" if d["image_checked"] else "아니오", sum(d["id"] in e["drawings"] for e in asset["equipment"]), per.get(d["id"], 0)])
        finish(ws, ws.max_row, zip(range(5, 11), (d[f] for f in ("dwg_no", "title", "process", "company", "date", "rev"))))
        link(ws, ws.max_row, 15, "그림 시트", d["id"])

    def show(c):
        return fmt(c) if c["value"] is not None or c.get("candidates") else c["raw"] or None

    # 설비
    ws = sheet("설비", ["출처 도면", "태그", "원문 태그", *(KOR[f] for f in EQUIPMENT_FIELDS), "물질", "크기 계산(m³)", "정격/계산", "표시", "원문 조각"],
               [18, 14, 16, 24, 18, 12, 18, 22, 18, 10, 10, 10, 10, 14, 14, 12, 16, 12, 10, 16, 50])
    for e in asset["equipment"]:
        g = e.get("geometry_check", {})
        cs = [*(e[f] for f in EQUIPMENT_FIELDS), e["substances"][0]]
        ws.append(["\n".join(source_name[d] for d in e["drawings"]), e["tag"], "\n".join(e["tag_raw"]), *(show(c) for c in cs), g.get("volume_m3"), g.get("ratio"), ", ".join(e["flags"])])
        finish(ws, ws.max_row, zip(range(4, 4 + len(cs)), cs))
        evidence(ws, ws.max_row, 21, [(e["_bbox_drawing"], e["_bbox"])] if e["_bbox"] else [], e["_bbox_drawing"])

    # 흐름
    ws = sheet("흐름", ["출처 도면", "흐름번호", "상(운전)", "물질", "농도", "유량", "온도", "압력", "부피", "원문 조각"], [18, 9, 10, 40, 10, 16, 14, 14, 12, 50])
    for s in asset["streams"]:
        subs = "\n".join(x["name"]["value"] + (f" {show(x['amount'])}" if x["amount"]["raw"] else "") for x in s["substances"])
        ws.append([source_name[s["drawing"]], s["key"], show(s["phase_operating"]), subs, *(show(s[f]) for f in STREAM_FIELDS[1:])])
        row = ws.max_row
        finish(ws, row, [(3, s["phase_operating"]), *zip(range(5, 10), (s[f] for f in STREAM_FIELDS[1:])), *((4, x["amount"]) for x in s["substances"])])
        every = [s[f] for f in STREAM_FIELDS] + [x[k] for x in s["substances"] for k in ("name", "amount")]
        boxes = [c["source"]["bbox"] for c in every if c["source"].get("bbox")]
        u = union(boxes) if boxes else None
        if u and s["_label_x0"] is not None:
            u[0] = min(u[0], s["_label_x0"])
        evidence(ws, row, 10, [(s["drawing"], u)] if u else [], s["drawing"])

    # 배관
    ws = sheet("배관", ["출처 도면", "크기", "배관 번호", "원문", "원문 조각"], [18, 12, 30, 50, 50])
    for x in asset["lines"]:
        ws.append([source_name[x["drawing"]], x["size"]["value"], x.get("line_no_raw"), x["size"]["raw"]])
        finish(ws, ws.max_row, [(2, x["size"])])
        b = x["size"]["source"].get("bbox")
        evidence(ws, ws.max_row, 5, [(x["drawing"], b)] if b else [], x["drawing"])

    # 충돌
    ws = sheet("충돌", ["종류", "대상", "칸", "값과 출처", "출처 도면", "원문 조각"], [12, 30, 22, 80, 20, 50])
    for c in asset["conflicts"]:
        ws.append([c["kind"], c["subject"], c["field"], "\n".join(f"{v['raw']} — {source_name[v['source']['drawing']]}" for v in c["values"]),
                   "\n".join(dict.fromkeys(source_name[v["source"]["drawing"]] for v in c["values"]))])
        finish(ws, ws.max_row)
        evidence(ws, ws.max_row, 6, [(v["source"]["drawing"], v["source"]["bbox"]) for v in c["values"] if v["source"].get("bbox")], c["values"][0]["source"]["drawing"])

    # 메모
    ws = sheet("메모", ["출처 도면", "원문", "읽은 방법", "상태", "그림"], [18, 90, 14, 10, 14])
    for x in asset["notes"]:
        t = x["text"]
        ws.append([source_name[x["drawing"]], t["value"], "그림" if t["source"]["kind"] == "model" else "사람" if t["source"]["kind"] == "human" else "글자", t["status"]])
        finish(ws, ws.max_row, [(4, t)])
        link(ws, ws.max_row, 5, "도면 그림 보기", x["drawing"])

    # 도면 그림
    for d in asset["drawings"]:
        ws = wb.create_sheet(DRAWING_SHEET + d["id"])
        ws["A1"] = f"{source_name[d['id']]} — {d['file']}"
        im = pages.image(d["id"])
        k = 110 / pages.info[d["id"]]["dpi"]
        buf = io.BytesIO()
        im.resize((int(im.width * k), int(im.height * k))).quantize(16).save(buf, "PNG", optimize=True)
        buf.seek(0)
        ws.add_image(XLImage(buf), "A2")

    # 안내
    ws = wb["Sheet"]
    ws.title = "안내"
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 16, 120
    c = asset["counts"]
    lines = [
        ("★", "'확인필요' 시트만 보고 '사용자 확정 값' 칸을 채우면 됩니다. 나머지 시트는 참고용입니다."),
        ("", ""),
        ("적는 법", "숫자(단위를 함께 적어도 됨) = 그 값으로 고침 / 맞음 = AI 판단이 맞다고 확정 / 빈칸 = 그대로 둠. 이름ㆍ물질ㆍ메모 칸에는 글을 적습니다."),
        ("", "'칸 수'가 2 이상인 행은 판정 하나가 묶인 칸 모두에 들어갑니다. 그중 한 칸만 다르면 Claude에게 대화로 알려 주세요."),
        ("", "파란 칸(사용자 확정 값ㆍ확정 이유)만 읽습니다. 다른 칸은 고쳐도 반영되지 않습니다."),
        ("확정 이유", "확정 이유를 적으면 기록되고, 일반 규칙이 될 만한 이유는 검토를 거쳐 앞으로 비슷한 사례에 규칙으로 적용됩니다(선택)."),
        ("다 적은 뒤", "저장하고 엑셀을 닫은 다음 Claude에게 '판정 적었어, 반영해 줘'라고 말합니다. 도면을 다시 뽑아도 판정은 남습니다."),
        ("", ""),
        ("시트 설명", ""),
        *SHEETS.items(),
        (DRAWING_SHEET + "dN", DRAWING_RULE),
        ("", ""),
        ("사업장", asset["site"]["name"]),
        ("만든 날짜", asset["generated_at"]),
        ("보정 기록 건수", seen),
        ("건수", f"도면 {c['drawings']['total']}장 / 설비 {c['equipment']['total']}대 / 흐름 {c['streams']}개 / 충돌 {sum(c['conflicts'].values())}건 / "
                 f"확인필요 {len(todo)}행 = {n_cells}칸(자산의 확인필요 칸 {c['needs_review_cells']}) / 반영된 판정 {len(done)}행"),
    ]
    for a, b in lines:
        ws.append([a, b])
        ws.cell(ws.max_row, 1).font = bold
        ws.cell(ws.max_row, 2).alignment = wrap
    ws["B1"].font, ws["B1"].fill = Font(bold=True, size=14, color="C00000"), yellow
    wb.save(path)
    return len(todo)


def read_review(path):
    """{"site", "seen", "rows": [{"row", "target", "keys", "value", "reason"}]} — 파란 칸 둘과 숨은 키만 읽는다."""
    from openpyxl import load_workbook

    from build_asset import BuildError

    try:
        wb = load_workbook(path, read_only=True)
    except (OSError, KeyError, ValueError) as e:
        raise BuildError(f"검토표를 읽지 못했다: {path} — {e}") from e
    if "확인필요" not in wb.sheetnames or "안내" not in wb.sheetnames:
        raise BuildError(f"검토표 모양이 아니다('안내'ㆍ'확인필요' 시트가 없다): {path}")
    guide = {r[0]: r[1] for r in wb["안내"].iter_rows(max_col=2, values_only=True) if r and r[0]}
    if not isinstance(guide.get("보정 기록 건수"), (int, float)):
        raise BuildError("'안내' 시트의 '보정 기록 건수'가 없다 — 이 검토표가 언제 것인지 알 수 없다")

    def text(v):
        return str(int(v)) if isinstance(v, float) and v == int(v) else "" if v is None else str(v).strip()

    it = wb["확인필요"].iter_rows(values_only=True)
    if list(next(it))[: len(HEADERS)] != HEADERS:
        raise BuildError("'확인필요' 시트의 열 머리가 바뀌었다 — 열을 지우거나 옮기지 않은 검토표가 필요하다")
    rows = []
    for n, r in enumerate(it, 2):
        keys = [k for v in r[COL["칸 키"] - 1:] if v for k in str(v).split("\n")]
        value, reason = text(r[COL["사용자 확정 값"] - 1]), text(r[COL["확정 이유(선택)"] - 1])
        if keys or value or reason:
            rows.append({"row": n, "target": text(r[COL["대상"] - 1]), "keys": keys, "value": value, "reason": reason})
    wb.close()
    return {"site": guide.get("사업장"), "seen": int(guide["보정 기록 건수"]), "rows": rows}
