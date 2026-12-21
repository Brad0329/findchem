"""도면 PDF(PFDㆍP&ID)에서 글자 층을 읽어 scan.json을 만든다 — 해석(단위ㆍ병합ㆍ판정)은 하지 않는다.

  python scan_drawings.py <사업장 폴더> <PDF 또는 폴더>... --out <작업 폴더> [--names <이름 대응표.json>]

--names: 올리며 이름이 바뀐 파일의 원래 이름 {"바뀐 이름(사업장 폴더 기준)": "원래 이름"} — 읽을 파일 전부를 적는다.
글자ㆍ숫자의 순서가 서로 맞지 않는 짝은 거부한다(claude.ai는 앞에 임의 글자를 붙이고 한글ㆍ빈칸을 '_'로 바꾼다).

작업 폴더에 scan.json과 쪽마다 그림(img/pNNN.png)을 쓴다. 도면 경로는 사업장 폴더 기준 상대 경로로 적는다.
읽지 못한 PDF는 그 파일만 error로 남기고 나머지를 처리한다(종료 코드 0). 입력이 잘못됐으면 종료 코드 1.

도면의 설비 명세표는 격자 표가 아니라 "태그 머리 아래 KEY : 값 줄"이 가로로 늘어선 모양이라 글자 좌표로 열을 묶는다.
흐름표는 행이 항목, 열이 흐름이다. 알아보지 못한 것은 버리지 않고 unmapped에 원문과 함께 남긴다.
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import sys
from pathlib import Path

DPI = 150
PARTIAL_IMAGE_RATIO = 0.5  # 그림이 쪽 면적의 이만큼이면 partial (문턱은 가정)
MAX_TABLE_EDGES = 20000    # 선이 이보다 많으면 격자 표 찾기를 건너뛰고 warnings에 적는다

TAG_RE = re.compile(
    r"^(?:[A-Za-z]{2,5}\s+)?[A-Za-z]{1,5}\s*-\s*(?:[A-Za-z]{1,5}\s*)?\d{1,4}\s*"
    r"(?:[A-Za-z](?:\s*/\s*[A-Za-z])*|\([A-Za-z](?:\s*/\s*[A-Za-z])*\))?(?:\s*[,~]\s*\d{1,4}[A-Za-z]?)*$")
TAG_START_RE = re.compile(r"^[A-Za-z]{1,5}-(?:[A-Za-z]{1,5})?\d")
DWG_NO_RE = re.compile(r"\b(?:[A-Z0-9]+-)*(?:PFD|P&ID|PID)\s*-\s*(?:[A-Z0-9]+-)*[A-Z]?\d+[A-Z]?\b", re.I)

# KEY 방언 → 필드. 콜론이 없어도 되는 것은 실제 도면에서 그렇게 나온 것뿐이다
_UNIT = r"(?:\s*\([^)]*\))?"
KEYS = [
    ("capa", re.compile(rf"^CAPA(?:CITY)?\s*[.']?{_UNIT}\s*:?", re.I)),
    ("size", re.compile(rf"^SIZE\s*[.']?{_UNIT}\s*:?", re.I)),
    ("material", re.compile(rf"^(?:MAT\s*['’`]\s*L|MATERIAL){_UNIT}\s*:?", re.I)),
    ("type", re.compile(r"^TYPE\s*(?::|$)", re.I)),
    ("op_dp", re.compile(rf"^(?:OP\s*/\s*DP|DP\s*/\s*OP){_UNIT}\s*:?", re.I)),  # 순서는 label로 build가 가린다
    ("ot_dt", re.compile(rf"^(?:OT\s*/\s*DT|DT\s*/\s*OT){_UNIT}\s*:?", re.I)),
    ("motor", re.compile(rf"^(?:MOTOR|POWER){_UNIT}\s*:", re.I)),
    ("discharge_flow", re.compile(rf"^토출\s*(?:용량|유량){_UNIT}\s*:?")),
    ("discharge_press", re.compile(rf"^토출\s*압력{_UNIT}\s*:?")),
]
KEY_WORD_RE = re.compile(r"^(?:CAPA|SIZE|MAT['’`]L|MATERIAL|TYPE|OP/DP|DP/OP|OT/DT|DT/OT|MOTOR|POWER|토출용량|토출유량|토출압력)(?![A-Za-z]{2})", re.I)
# 옆 열과 붙어 한 단어로 나온 KEY('…900HSIZE(mm)') — 이 자리에서 가른다
GLUED_KEY_RE = re.compile(r"(?<=[^\s/])(?:SIZE\(|CAPACITY\b|CAPA[:.]|MAT'L|OP/DP\(|OT/DT\()")
UNKNOWN_KEY_RE = re.compile(r"^[A-Za-z가-힣][A-Za-z가-힣/'. ()]{1,20}:\s*\S")

FLOW_NO_RE = re.compile(r"^(?:흐름\s*번호|STREAM\s*(?:NO\.?|NUMBER)|NO\.?)$", re.I)
FLOW_ROWS = [
    ("phase", re.compile(r"^(?:상\s*(?:\(|$)|PHASE)", re.I)),
    ("substance", re.compile(r"^물질(?:명)?\s*$|^SUBSTANCE", re.I)),
    ("conc", re.compile(r"농도|DENSITY\s*\(\s*%|CONC", re.I)),
    ("flow", re.compile(r"유량|^FLOW", re.I)),
    ("total", re.compile(r"^TOTAL|^합\s*계", re.I)),
    ("temp", re.compile(r"온\s*도|TEMP", re.I)),
    ("press", re.compile(r"압\s*력|^PRESS", re.I)),
    ("volume", re.compile(r"^(?:VOLUME|부\s*피|체\s*적)\s*(?:\([^()/]*\))?$", re.I)),  # 'Volume flow'ㆍ'(m³/h)'는 유량이라 여기서 읽지 않는다
]
ONE_FOR_ALL = ("temp", "press", "volume")  # 흐름마다가 아니라 설비 전체의 값 하나를 합친 칸에 적기도 하는 항목
FLOW_VALUE_RE = re.compile(r"^(?:[-–—]$|[~～-]?\s*\d|(?:ATM|AMB|AMBIENT|상온|상압|대기압)\b)", re.I)
FLOW_UNIT_RE = re.compile(r"(?:kg|g|L|ℓ|m3|m³|㎥|ton)\s*/\s*(?:batch|min|hr|h|sec|s|day)\b", re.I)
# 물질 행이 아닌 것이 분명한 알 수 없는 항목(단위가 붙어 있다) — 물질 이름으로 착각하지 않게
OTHER_ROW_RE = re.compile(r"\((?:m3|m³|㎥|L|ℓ|cP|kJ|kcal|hr|min|g/cm3|g/cm³)\)|^(?:VOLUME|부피|비중|밀도|점도|반응\s*시간|비고|REMARK)", re.I)

TITLE_LABELS = [
    ("process", re.compile(r"NAME\s*OF\s*PROCESS|^공\s*정\s*명\s*:?$", re.I)),
    ("title", re.compile(r"NAME\s*OF\s*DRAWING|(?:DRAWING|DWG\.?)\s*(?:NAME|TITLE)|^TITLE\b|^도\s*면\s*명\s*:?$", re.I)),
    ("dwg_no", re.compile(r"(?:DRAWING|DWG)\.?\s*NO|^도\s*면\s*번\s*호\s*:?$", re.I)),
    ("date", re.compile(r"^DATE\b|^(?:일\s*자|날\s*짜|작성일)\s*:?$", re.I)),
    ("rev", re.compile(r"^REV(?:ISION)?\b\.?|^개\s*정\s*(?:번호|차수)\s*:?$", re.I)),
    ("company", re.compile(r"^(?:COMPANY|회\s*사\s*명|사\s*업\s*장\s*명)\s*:?", re.I)),
]
TITLE_FIELDS = ["dwg_no", "title", "process", "company", "date", "rev"]
COMPANY_RE = re.compile(r"주식회사|㈜|\(주\)|CO\.\s*,?\s*LTD|Inc\.", re.I)
DATE_RE = re.compile(r"\b(?:19|20)\d\d\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2}\b")

LINE_NO_RE = re.compile(r"(?<![\w-])\d{1,5}-(?:[A-Za-z][A-Za-z0-9]*-)?(\d{1,4}A|\d+(?:-\d/\d|/\d+)?\")-[A-Za-z0-9()\-]+")
SIZE_RES = [re.compile(r"(?<![\w/.-])(?:\d+[ -])?\d+/\d+\s*[\"”″]"), re.compile(r"(?<![\w/.-])\d+(?:\.\d+)?\s*[\"”″]"),
            re.compile(r"(?<![\w/.-])[1-9]\d{0,3}A(?![\w/])")]

GARBLED_RE = re.compile(r"\(cid:\d+\)|\ufffd")


class ScanError(Exception):
    """입력이 잘못돼 시작할 수 없다."""


# ── 글자 → 구 ──

def _cx(p):
    return (p["x0"] + p["x1"]) / 2


def _cy(p):
    return (p["top"] + p["bottom"]) / 2


def _h(p):
    return p["bottom"] - p["top"]


def bbox_of(items):
    return [round(min(i["x0"] for i in items), 1), round(min(i["top"] for i in items), 1),
            round(max(i["x1"] for i in items), 1), round(max(i["bottom"] for i in items), 1)]


def rows_of(items, tol=0.4):
    """세로 가운데가 비슷한 것끼리 줄로 묶는다(위에서 아래, 줄 안은 왼쪽부터)."""
    rows = []
    for p in sorted(items, key=_cy):
        if rows and _cy(p) - rows[-1]["cy"] <= tol * min(_h(p), rows[-1]["h"]):
            rows[-1]["items"].append(p)
        else:
            rows.append({"cy": _cy(p), "h": _h(p), "items": [p]})
    return [sorted(r["items"], key=lambda p: p["x0"]) for r in rows]


def clean(text):
    """엑셀ㆍJSON에 못 쓰는 제어 문자를 깨진 글자 표시로 바꾼다(조용히 지우지 않는다)."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "\ufffd", text)


def is_reversed(text):
    """')조색발(' 처럼 닫는 괄호가 먼저 나오면 거꾸로 뽑힌 글자로 의심한다."""
    close, open_ = text.find(")"), text.find("(")
    return close != -1 and open_ != -1 and close < open_


def compact(text):
    """자간을 벌려 쓴 글자('O T / D T')는 글자마다 단어로 나온다 — 붙인다. 보통 문장은 건드리지 않는다."""
    parts = text.split()
    # 한 글자 낱말이 절반 이상일 때만 — '레벨 20% 시 공급 중단' 같은 짧은 낱말의 문장은 그대로 둔다
    if len(parts) >= 4 and sum(len(t) == 1 for t in parts) >= 0.5 * len(parts) and sum(len(t) <= 2 for t in parts) >= 0.7 * len(parts):
        return "".join(parts)
    joined = "".join(parts)
    if not match_key(text) and (m := match_key(joined)) and ":" in m[1].group(0):  # "M AT 'L : PP" — 붙이면 KEY가 된다
        return joined
    return text


def split_glued(words):
    for w in words:
        w = {k: w[k] for k in ("text", "x0", "x1", "top", "bottom")}
        while m := GLUED_KEY_RE.search(w["text"], 1):
            x = w["x0"] + (w["x1"] - w["x0"]) * m.start() / len(w["text"])  # 글자 폭이 비슷하다고 본 어림
            yield {**w, "text": w["text"][: m.start()], "x1": x}
            w = {**w, "text": w["text"][m.start():], "x0": x}
        yield w


def join_open_parens(ph):
    """괄호 안의 글자(℃)만 크기가 달라 갈라진 구를 잇는다: 'OT/DT(' + '℃' + '): 60 / 80'."""
    ph = sorted(ph, key=lambda p: p["x0"])
    gone = set()
    for p in ph:
        if id(p) in gone:
            continue
        while p["text"].count("(") > p["text"].count(")"):
            right = [q for q in ph if q is not p and id(q) not in gone and -3 <= q["x0"] - p["x1"] <= 1.5 * _h(p)
                     and min(p["bottom"], q["bottom"]) - max(p["top"], q["top"]) > 0.4 * min(_h(p), _h(q))]
            if not right:
                break
            q = min(right, key=lambda q: q["x0"])
            gone.add(id(q))
            p["text"] += q["text"]
            p["x1"] = max(p["x1"], q["x1"])
            p["top"], p["bottom"] = min(p["top"], q["top"]), max(p["bottom"], q["bottom"])
    return [p for p in ph if id(p) not in gone]


def phrases_of(page):
    """가까운 단어를 구 하나로 잇는다. 세로 글자는 글자의 회전 방향으로 읽는 순서를 정한다(표에는 쓰지 않고 메모ㆍ배관 표기로만)."""
    out = []
    upright = page.filter(lambda o: o.get("object_type") != "char" or o.get("upright", True))
    for row in rows_of(list(split_glued(upright.extract_words(x_tolerance=2, y_tolerance=3)))):
        last = None
        for w in row:
            near = last is not None and -2 <= w["x0"] - last["x1"] <= 0.8 * min(_h(w), _h(last))
            if near and max(_h(w), _h(last)) <= 1.7 * min(_h(w), _h(last)) and not KEY_WORD_RE.match(w["text"]) \
                    and not (TAG_RE.match(last["text"]) and TAG_START_RE.match(w["text"])):
                last["text"] += " " + w["text"]
                last["x1"] = max(last["x1"], w["x1"])
                last["top"], last["bottom"] = min(last["top"], w["top"]), max(last["bottom"], w["bottom"])
            else:
                last = w
                out.append(w)
    for p in out:
        p["text"] = compact(p["text"])
    out = join_open_parens(out)
    for p in out:
        if is_reversed(p["text"]):
            p["suspect"] = "reversed"
    for up, direction in ((True, "btt"), (False, "ttb")):
        part = page.filter(lambda o, up=up: o.get("object_type") == "char" and not o.get("upright", True)
                           and (o["matrix"][1] > 0) == up)
        if part.chars:
            for w in part.extract_words(x_tolerance=3, y_tolerance=4, keep_blank_chars=True, char_dir_rotated=direction):
                if w["text"].strip():
                    out.append({"text": w["text"].strip(), "x0": w["x0"], "x1": w["x1"], "top": w["top"], "bottom": w["bottom"],
                                "rotated": True})
    for p in out:
        p["text"] = clean(p["text"])
        if GARBLED_RE.search(p["text"]):
            p["suspect"] = "garbled"
    return out


def match_key(text):
    for field, rx in KEYS:
        m = rx.match(text)
        if m:
            return field, m
    return None


def cell_raw(items, text=None):
    d = {"raw": text if text is not None else " ".join(p["text"] for p in items), "bbox": bbox_of(items)}
    suspect = next((p["suspect"] for p in items if p.get("suspect")), None)
    if suspect:
        d["suspect"] = suspect
    return d


# ── 표제란 ──

def find_title(ph, used, width, height):
    found = {}
    flat = [p for p in ph if not p.get("rotated")]
    labels = []
    for field, rx in TITLE_LABELS:
        cands = [p for p in flat if rx.search(p["text"]) and _cx(p) > width * 0.5 and _cy(p) > height * 0.5]
        if cands:
            labels.append((field, max(cands, key=lambda p: (p["x0"], p["top"]))))
    label_ids = {id(p) for _, p in labels}
    for field, lab in labels:
        used.add(id(lab))
        stops = [q["top"] for _, q in labels if q["top"] > lab["bottom"] - 1 and q is not lab]
        rights = [q["x0"] for _, q in labels if q is not lab and abs(_cy(q) - _cy(lab)) < _h(lab) and q["x0"] > lab["x1"]]
        stop, right = min(stops, default=height), min(rights, default=width)
        below = [p for p in flat if id(p) not in label_ids and lab["top"] < _cy(p) < min(stop, lab["bottom"] + 6 * _h(lab))
                 and lab["x0"] - 5 <= p["x0"] < right and p["top"] > lab["top"] + 0.5 * _h(lab)]
        beside = [p for p in flat if id(p) not in label_ids and abs(_cy(p) - _cy(lab)) < 0.6 * _h(lab) and lab["x1"] < p["x0"] < right]
        below, beside = ([p for p in ps if not any(rx.search(p["text"]) for _, rx in TITLE_LABELS)] for ps in (below, beside))
        vals = sorted(beside, key=lambda p: p["x0"])[:1] or sorted(below, key=lambda p: (p["top"], p["x0"]))
        if field in ("title", "process"):
            vals = [p for p in vals if not DWG_NO_RE.fullmatch(p["text"])]
        if field in ("dwg_no", "date"):  # 숫자 없는 것은 값이 아니라 옆 칸의 이름표다
            vals = [p for p in vals if re.search(r"\d", p["text"])]
        if field in ("dwg_no", "date", "rev"):
            vals = vals[:1]
        if vals:
            found[field] = cell_raw(vals)
            used.update(id(p) for p in vals)
    if "company" not in found:
        corner = [p for p in flat if COMPANY_RE.search(p["text"]) and _cx(p) > width * 0.6 and _cy(p) > height * 0.5 and id(p) not in used]
        if corner:
            c = max(corner, key=lambda p: p["top"])
            items = [c]
            if re.fullmatch(r"주식회사|㈜|\(주\)", c["text"].strip()):  # 이름이 윗줄에 따로 있는 경우
                above = [p for p in flat if 0 < c["top"] - p["top"] < 2.2 * _h(c) and abs(_cx(p) - _cx(c)) < 4 * _h(c)]
                items = sorted(above, key=lambda p: p["top"])[-1:] + [c]
            found["company"] = cell_raw(items)
            used.update(id(p) for p in items)
    if "dwg_no" not in found:  # 이름표 없는 표제란: 아래쪽의 'XXX-PID-201 도면명'. 'To …'는 다른 도면을 가리키는 글이다
        cands = [(p, DWG_NO_RE.search(p["text"])) for p in flat if not re.match(r"(?:TO|FROM)\b", p["text"], re.I) and id(p) not in used]
        cands = [(p, m) for p, m in cands if m and _cy(p) > height * 0.75]
        if cands:
            p, m = max(cands, key=lambda c: (c[0]["bottom"], c[0]["x0"]))
            found["dwg_no"] = cell_raw([p], m.group(0))
            used.add(id(p))
            rest = p["text"][m.end():].strip(" -:")
            if not rest:
                side = [q for q in flat if abs(_cy(q) - _cy(p)) < 0.6 * _h(p) and q["x0"] > p["x1"] and id(q) not in used]
                if side:
                    q = min(side, key=lambda q: q["x0"])
                    found.setdefault("title", cell_raw([q]))
                    used.add(id(q))
            elif "title" not in found:
                found["title"] = cell_raw([p], rest)
            if "date" not in found:
                dates = [q for q in flat if abs(_cy(q) - _cy(p)) < 2 * _h(p) and DATE_RE.search(q["text"])]
                if len(dates) == 1:  # 날짜가 여럿이면 어느 것이 이 판인지 모른다
                    found["date"] = cell_raw(dates)
                    used.add(id(dates[0]))
    return found


def kind_of(title, ph, filename):
    texts = [title.get("dwg_no", {}).get("raw", ""), title.get("title", {}).get("raw", ""), filename, *(p["text"] for p in ph)]
    for t in texts:
        t = t.upper()
        if re.search(r"P\s*&\s*ID|PID|계장도", t):
            return "PID"
        if re.search(r"PFD|흐름도|FLOW DIAGRAM", t):
            return "PFD"
    return "기타"


# ── 흐름표 ──

def find_streams(ph, used, unmapped):
    flat = [p for p in ph if not p.get("rotated") and id(p) not in used]
    anchors = [p for p in flat if FLOW_NO_RE.match(p["text"])]
    streams = []
    tables = 0
    for a in sorted(anchors, key=lambda p: (p["top"], p["x0"])):
        nos = []
        for p in sorted((p for p in flat if abs(_cy(p) - _cy(a)) < 0.5 * _h(a) and p["x0"] > a["x1"]), key=lambda p: p["x0"]):
            # 첫 칸은 숫자여야 흐름표다(제조지시서의 'NO 원료명…'을 거른다). 뒤 칸은 '3A'ㆍ'5-1'도 흐름번호다
            if not re.fullmatch(r"\d{1,3}|[①-⑳㉑-㉟]", p["text"]) and not (nos and len(p["text"]) <= 6 and re.search(r"\d", p["text"])):
                if nos and p["x0"] - nos[-1]["x1"] < 8 * _h(a):
                    unmapped.append({"why": "흐름번호로 읽지 못한 열 머리(그 열의 값도 빠졌다)", "raw": p["text"], "bbox": bbox_of([p])})
                break
            nos.append(p)
        if not nos:
            continue
        xs = [_cx(p) for p in nos]
        sp = statistics.median([b - c for b, c in zip(xs[1:], xs)]) if len(xs) > 1 else max(30, xs[0] - _cx(a))
        left, right = xs[0] - 0.5 * sp, xs[-1] + 0.6 * sp
        stop = min((b["top"] for b in anchors if b["top"] > a["bottom"] and abs(b["x0"] - a["x0"]) < 1.5 * sp), default=1e9)
        body = [p for p in flat if a["bottom"] - 1 < _cy(p) < stop and id(p) not in used]
        rows, prev, pitch = [], _cy(a), None
        for r in rows_of([p for p in body if left <= _cx(p) <= right]):
            gap = _cy(r[0]) - prev
            if gap > (2.6 * pitch if pitch else 4 * _h(a)):
                break
            pitch = pitch or gap
            prev = _cy(r[0])
            rows.append(r)
        if not rows:
            continue
        tables += 1
        margin = a["x0"] - 2.5 * (a["x1"] - a["x0"]) - 20
        lefts = [p for p in body if margin <= p["x0"] and _cx(p) < left and _cy(p) < prev + _h(a)]
        cols = [{"no": n["text"], "bbox": bbox_of([n]), "label_x0": round(a["x0"], 1), "cells": {}, "substances": [], "units": {}} for n in nos]
        used.update(id(p) for p in (a, *nos))
        labels = []
        for r in rows:
            same = [p for p in lefts if abs(_cy(p) - _cy(r[0])) < 0.7 * max(_h(p), _h(r[0]))]
            labels.append(max(same, key=lambda p: p["x0"]) if same else None)
        label_ids = {id(p) for p in labels if p}
        groups = [p for p in lefts if id(p) not in label_ids]  # 왼쪽의 묶음 제목('성분량 (kg/batch)')
        group_units = {re.sub(r"\s", "", m.group(0)) for p in [*groups, *(p for p in labels if p)] for m in FLOW_UNIT_RE.finditer(p["text"])}
        group_unit = next((m.group(0) for p in groups if (m := FLOW_UNIT_RE.search(p["text"]))), None) if len(group_units) == 1 else None
        seen_fields = set()  # 앞 행에서 이미 나온 항목
        for r, lab in zip(rows, labels):
            text = lab["text"] if lab else ""
            used.update(id(p) for p in (*r, *([lab] if lab else [])))
            field = next((f for f, rx in FLOW_ROWS if rx.search(text)), None)
            if not lab or (field is None and OTHER_ROW_RE.search(text)):
                items = [*([lab] if lab else []), *r]
                unmapped.append({"why": "흐름표에서 알아보지 못한 행", "raw": " | ".join(p["text"] for p in items), "bbox": bbox_of(items)})
                continue
            if field and field in seen_fields:  # 'DENSITY (%)' 아래 'Total DENSITY (%)' — 같은 칸에 이어 붙이지 않는다
                items = [lab, *r]
                unmapped.append({"why": "앞 행과 같은 항목으로 읽히는 행", "raw": " | ".join(p["text"] for p in items), "bbox": bbox_of(items)})
                continue
            if field:
                seen_fields.add(field)
            if field in ONE_FOR_ALL and len(nos) > 1 and sum(bool(FLOW_VALUE_RE.match(p["text"])) for p in r) < 2:
                items = [lab, *r]  # 글자가 가까운 흐름에 붙이면 틀린 확정 값이 된다
                unmapped.append({"why": "흐름이 여럿인데 값이 하나뿐인 행(여러 흐름에 걸친 칸일 수 있다)", "raw": " | ".join(p["text"] for p in items), "bbox": bbox_of(items)})
                continue
            unit = FLOW_UNIT_RE.search(text)
            for p in r:
                i = min(range(len(xs)), key=lambda i: abs(xs[i] - _cx(p)))
                c = {**cell_raw([p]), "label": text}
                if field is None:  # 이름이 항목이 아니면 물질 행
                    cols[i]["substances"].append({"name": text, "name_bbox": bbox_of([lab]), **c})
                elif field in cols[i]["cells"]:  # 한 칸에 글자 덩어리가 둘이면 잇는다
                    old = cols[i]["cells"][field]
                    old["raw"] += " " + p["text"]
                    old["bbox"] = bbox_of([dict(zip(("x0", "top", "x1", "bottom"), b)) for b in (old["bbox"], c["bbox"])])
                else:
                    cols[i]["cells"][field] = c
                if unit and field:
                    cols[i]["units"][field] = unit.group(0)
        for c in cols:
            if len(group_units) > 1:  # 한 표에 단위가 둘(예: ㎥/batch 단과 kg/batch 단) — 어느 행이 어느 단위인지 좌표로 단정하지 않는다
                c["unit_candidates"] = sorted(group_units)
            if group_unit:
                c["units"].setdefault("flow", group_unit)
                c["units"].setdefault("total", group_unit)
        used.update(id(p) for p in groups)
        streams.extend(cols)
    return streams, tables


# ── 설비 명세표 ──

def find_specs(ph, used, unmapped):
    flat = [p for p in ph if not p.get("rotated") and id(p) not in used]
    keys = {id(p): m for p in flat if (m := match_key(p["text"]))}
    # KEY만 홀로 있는 칸(줄 있는 세로 표)은 위아래에 다른 KEY가 있어야 명세다 — 표제란의 'SIZE' 칸을 거른다
    cand = [p for p in flat if id(p) in keys]
    for p in cand:
        bare = keys[id(p)][1].end() == len(p["text"]) and ":" not in p["text"]
        if bare and not any(q is not p and keys.get(id(q), keys[id(p)])[0] != keys[id(p)][0] and abs(_cx(q) - _cx(p)) < 3 * _h(p)
                            and abs(_cy(q) - _cy(p)) < 8 * _h(p) for q in cand):
            del keys[id(p)]
    tags = [p for p in flat if TAG_RE.match(p["text"]) and not DWG_NO_RE.fullmatch(p["text"])]

    def dist(p, h):
        return min(abs(_cx(p) - _cx(h)), abs(p["x0"] - h["x0"]))

    def limit(h):
        near = [abs(_cx(t) - _cx(h)) for t in tags if t is not h and abs(_cy(t) - _cy(h)) < _h(h)]
        return min([13 * _h(h), *(0.6 * n for n in near)])

    limits = {id(t): limit(t) for t in tags}

    def head_for(p, heads):
        above = [h for h in heads if 0 < _cy(p) - _cy(h) < 13 * _h(h) and dist(p, h) <= limits[id(h)]]
        if not above:
            return None
        lowest = max(_cy(h) for h in above)  # 위아래로 표가 둘이면 바로 위 머리
        return min((h for h in above if lowest - _cy(h) < _h(h)), key=lambda h: dist(p, h))

    heads, orphans, owner = {}, [], {}  # owner: KEY 구 → 그 열의 머리(없으면 None)
    key_ph = [p for p in flat if id(p) in keys]
    for p in key_ph:
        owner[id(p)] = head_for(p, tags)
    for p in key_ph:  # 같은 줄에 같은 KEY가 둘이면 하나는 태그 없는 옆 표의 것이다 — 머리 오른쪽 밖의 것을 뗀다
        h = owner[id(p)]
        twins = [q for q in key_ph if q is not p and owner[id(q)] is h and keys[id(q)][0] == keys[id(p)][0] and abs(_cy(q) - _cy(p)) < 0.6 * _h(p)]
        if h is not None and twins and (p["x0"] > h["x1"], dist(p, h)) > min((q["x0"] > h["x1"], dist(q, h)) for q in twins):
            owner[id(p)] = None
    for p in flat:
        if id(p) in keys:
            h = owner[id(p)]
            if h is None:
                orphans.append(p)
                used.add(id(p))
            else:
                heads.setdefault(id(h), {"head": h, "items": []})["items"].append(p)
    groups = []  # 태그 없는 명세(드럼 등)는 줄마다가 아니라 묶음 하나로 남긴다
    for p in sorted(orphans, key=lambda p: p["top"]):
        g = next((g for g in groups if 0 < _cy(p) - _cy(g[-1]) < 3.5 * _h(p) and dist(p, g[-1]) < 4 * _h(p)), None)
        if g:
            g.append(p)
        else:
            groups.append([p])
    head_list = [c["head"] for c in heads.values()]
    for p in flat:
        if id(p) in keys or id(p) in used or any(p is h for h in head_list):
            continue
        # 값은 같은 줄 왼쪽의 가장 가까운 KEY를 따른다. 태그 없는 옆 표의 값ㆍ이름이 이 설비로 새지 않게
        same = [k for k in key_ph if abs(_cy(k) - _cy(p)) < 0.6 * _h(p) and 0 <= p["x0"] - k["x1"] < 15 * _h(p)]
        near = same or [k for k in orphans if -5 * _h(p) < _cy(k) - _cy(p) < 5 * _h(p) and k["x0"] - _h(p) < p["x0"] < k["x0"] + 14 * _h(p)
                        and not any(k["x0"] < q["x0"] <= p["x1"] for q in key_ph if owner[id(q)] is not None and abs(_cy(q) - _cy(k)) < _h(k))]
        k = max(near, key=lambda k: k["x0"], default=None)
        if k is not None and owner[id(k)] is None:
            next(g for g in groups if any(k is q for q in g)).append(p)
            used.add(id(p))
            continue
        h = head_for(p, head_list) or (owner[id(k)] if k is not None else None)
        if h is not None:
            heads[id(h)]["items"].append(p)

    unmapped += [{"why": "태그 머리를 찾지 못한 명세", "raw": "\n".join(" ".join(p["text"] for p in r) for r in rows_of(g)), "bbox": bbox_of(g)}
                 for g in groups]

    cols = []
    for c in sorted(heads.values(), key=lambda c: (round(c["head"]["top"] / 20), c["head"]["x0"])):
        h = c["head"]
        rows = rows_of(c["items"])
        last_key = max(i for i, r in enumerate(rows) if any(id(p) in keys for p in r))
        fields, name, last, taken = {}, [], None, [h]
        for r in rows[: last_key + 1]:
            taken += r
            first = next((p for p in r if id(p) in keys), None)
            if first is None:
                if UNKNOWN_KEY_RE.match(r[0]["text"]):
                    unmapped.append({"why": f"{h['text']} 명세에서 모르는 항목", "raw": " ".join(p["text"] for p in r), "bbox": bbox_of(r)})
                elif last:
                    fields[last]["items"] += r
                    fields[last]["value"] += " " + " ".join(p["text"] for p in r)
                else:
                    name += r
                continue
            field, m = keys[id(first)]
            label = first["text"][: m.end()].strip().rstrip(":").strip()
            value = " ".join([first["text"][m.end():].strip(), *(p["text"] for p in r if p is not first)]).strip()
            if field in fields:
                unmapped.append({"why": f"{h['text']} 명세에 같은 항목이 두 번", "raw": " ".join(p["text"] for p in r), "bbox": bbox_of(r)})
                continue
            fields[field] = {"label": label, "value": value, "items": r}
            last = field
        # 마지막 KEY 아래로 같은 간격으로 이어진 줄: 모르는 'KEY : 값'은 unmapped로, 나머지는 마지막 값의 다음 줄(예: 재질의 'SHAFT(STS304)')
        cys = [_cy(r[0]) for r in rows[: last_key + 1]]
        pitch = min([b - a for a, b in zip([_cy(h), *cys], cys)])
        for r in rows[last_key + 1:]:
            ref = fields[last]["items"][-1]
            aligned = min(abs(_cx(r[0]) - _cx(ref)), abs(r[0]["x0"] - ref["x0"])) < 2 * _h(ref)
            if _cy(r[0]) - cys[-1] > 1.3 * pitch or len(r) > 1 or not aligned or TAG_RE.match(r[0]["text"]):
                break
            if UNKNOWN_KEY_RE.match(r[0]["text"]):
                unmapped.append({"why": f"{h['text']} 명세에서 모르는 항목", "raw": " ".join(p["text"] for p in r), "bbox": bbox_of(r)})
            else:
                fields[last]["items"] += r
                fields[last]["value"] += " " + " ".join(p["text"] for p in r)
            cys.append(_cy(r[0]))
            taken += r
        used.update(id(p) for p in taken)
        cols.append({
            "tag": {"raw": h["text"], "bbox": bbox_of([h])}, "bbox": bbox_of(taken), "name": cell_raw(name) if name else None,
            "fields": {f: {**cell_raw(v["items"]), "label": v["label"], "value": v["value"]} for f, v in fields.items()}})
    return cols


# ── 배관 표기ㆍ메모 ──

def find_lines(ph, used):
    out = []
    for p in ph:
        if id(p) in used:
            continue
        hits = [(m.group(1), m.group(0)) for m in LINE_NO_RE.finditer(p["text"])]
        if not hits:
            rest = p["text"]
            for rx in SIZE_RES:
                for m in rx.finditer(rest):
                    hits.append((m.group(0).strip(), None))
                rest = rx.sub(lambda m: " " * len(m.group(0)), rest)
        for size, line_no in hits:
            out.append({**cell_raw([p]), "size": size, **({"line_no": line_no} if line_no else {})})
        if hits:
            used.add(id(p))
    return out


def find_notes(ph, used):
    """표ㆍ표제란에 들지 않은 글자 덩어리. 태그ㆍ번호뿐인 것은 labels로 따로(메모가 묻히지 않게)."""
    blocks = []
    for p in sorted((p for p in ph if id(p) not in used), key=lambda p: (p["top"], p["x0"])):
        for b in blocks:
            q = b[-1]
            if not p.get("rotated") and not q.get("rotated") and -0.5 * _h(p) < p["top"] - q["bottom"] < 0.9 * _h(p) \
                    and abs(p["x0"] - q["x0"]) < 3 * min(_h(p), _h(q)):
                b.append(p)
                break
        else:
            blocks.append([p])
    notes, labels = [], []
    for b in blocks:
        # 한글 없는 짧은 글자(계기 이름표 'V·P1' 등)는 도면 한 장에 수십 개라 메모가 묻힌다
        # 단, 단위가 붙은 값(N2 5kgf/cm2)은 운전 메모다
        trivial = all(len(p["text"]) <= 1 or not re.search(r"[가-힣]|\d\s*(?:kgf|kg|psi|bar|[MmKk][Pp]a|℃|%|L/|㎥|m3)", p["text"]) and (len(p["text"]) <= 12 or TAG_RE.match(p["text"])) for p in b)
        (labels if trivial else notes).append(cell_raw(b, "\n".join(p["text"] for p in b)))
    return notes, labels


def find_unknown_tables(page, ph, used, unmapped, warnings):
    """아무도 가져가지 않은 격자 표 — 가로ㆍ세로가 있고 글자가 든 것만."""
    edges = len(page.lines) + len(page.rects) + len(page.curves)
    if edges > MAX_TABLE_EDGES:
        warnings.append(f"선이 {edges}개라 격자 표 찾기를 건너뛰었다 — 그림으로 확인")
        return
    for t in page.find_tables():
        x0, top, x1, bottom = t.bbox
        if (x1 - x0) * (bottom - top) > 0.6 * page.width * page.height:
            continue
        inside = [p for p in ph if x0 <= _cx(p) <= x1 and top <= _cy(p) <= bottom]
        free = [p for p in inside if id(p) not in used]
        rows = rows_of(free)
        if len(free) < 6 or len(free) < 0.5 * len(inside) or sum(len(r) >= 2 for r in rows) < 2:
            continue
        unmapped.append({"why": "알아보지 못한 표", "raw": "\n".join(" | ".join(p["text"] for p in r) for r in rows), "bbox": bbox_of(free)})
        used.update(id(p) for p in free)


def find_headless_flow(ph, used, unmapped):
    """흐름번호 행이 없어 흐름표로 읽지 못한 온도ㆍ압력ㆍ상 행 — 격자가 없어도 조용히 메모로 흘리지 않는다."""
    free = [p for p in ph if id(p) not in used and not p.get("rotated")]
    for r in rows_of(free):
        for i, p in enumerate(r):
            if len(p["text"]) <= 16 and any(rx.search(p["text"]) for f, rx in FLOW_ROWS if f in ("phase", "temp", "press", "conc")) and len(r) - i >= 3:
                items = r[i:]
                unmapped.append({"why": "흐름번호가 없는 표의 행으로 보임", "raw": " | ".join(q["text"] for q in items), "bbox": bbox_of(items)})
                used.update(id(q) for q in items)
                break


# ── 쪽ㆍ파일 ──

def text_layer_of(page):
    if not page.chars:
        return "none"
    area = sum(max(0, min(i["x1"], page.width) - max(i["x0"], 0)) * max(0, min(i["bottom"], page.height) - max(i["top"], 0)) for i in page.images)
    return "partial" if area >= PARTIAL_IMAGE_RATIO * page.width * page.height else "full"


def scan_page(page, filename):
    warnings, unmapped, used = [], [], set()
    page = page.dedupe_chars(tolerance=1)  # 굵게 보이려고 겹쳐 찍은 글자
    ph = phrases_of(page)
    title = find_title(ph, used, float(page.width), float(page.height))
    streams, tables = find_streams(ph, used, unmapped)
    equipment = find_specs(ph, used, unmapped)
    find_unknown_tables(page, ph, used, unmapped, warnings)
    find_headless_flow(ph, used, unmapped)
    lines = find_lines(ph, used)
    notes, labels = find_notes(ph, used)
    for i, u in enumerate(unmapped, 1):
        u["id"] = f"u{i}"
    return {
        "width": float(page.width), "height": float(page.height), "origin": [float(page.bbox[0]), float(page.bbox[1])],  # 그림의 왼쪽 위
"text_layer": text_layer_of(page), "kind": kind_of(title, ph, filename),
        "title": {f: title.get(f) for f in TITLE_FIELDS},  # null = 못 찾음(자료없음)
        "equipment": equipment, "flow_tables": tables, "streams": streams, "lines": lines, "notes": notes,  # labels = 메모로 올리지 않은 이름표ㆍ번호(건수와 원문은 남긴다)
        "labels": [x["raw"] for x in labels], "unmapped": unmapped, "warnings": warnings}


def expand_inputs(inputs):
    files = []
    for s in inputs:
        p = Path(s)
        if p.is_dir():
            files += sorted(q for q in p.rglob("*") if q.suffix.lower() == ".pdf")
        elif p.is_file():
            files.append(p)
        else:
            raise ScanError(f"없는 경로: {s}")
    files = list(dict.fromkeys(f.resolve() for f in files))
    if not files:
        raise ScanError("PDF가 하나도 없다")
    return files


UPLOAD_PREFIX_RE = re.compile(r"^[0-9a-f]{8}-")


def name_core(name):
    """이름 바뀜에도 남는 것 — 영문ㆍ숫자의 순서(대소문자 무시)."""
    return re.sub(r"[^0-9a-z]", "", name.lower())


def original_names(root, files, names):
    """{바뀐 상대 경로: 원래 상대 경로}. 대응표가 틀리면 아무것도 쓰기 전에 거부한다."""
    rels = [f.relative_to(root).as_posix() for f in files]
    problems = [f"읽을 파일에 없는 이름: {k}" for k in names if k not in rels]
    problems += [f"원래 이름이 없는 파일: {r}" for r in rels if r not in names]
    out = {}
    for r in rels:
        if r not in names:
            continue
        stored, orig = Path(r), str(names[r]).strip()
        if not orig or "/" in orig or "\\" in orig:
            problems.append(f"원래 이름은 파일 이름 하나여야 한다: {r} → {orig!r}")
            continue
        if name_core(UPLOAD_PREFIX_RE.sub("", stored.name)) != name_core(orig):
            problems.append(f"이름이 맞지 않는다(영문ㆍ숫자가 다르다): {r} → {orig}")
        out[r] = (stored.parent / orig).as_posix()
    if dup := sorted(v for v in set(out.values()) if list(out.values()).count(v) > 1):
        problems.append("원래 이름이 겹친다: " + ", ".join(dup))
    if problems:
        raise ScanError("이름 대응표를 쓸 수 없다 — 아무것도 만들지 않았다:\n  " + "\n  ".join(problems))
    return out


def scan(site_root, inputs, out, names=None):
    import pdfplumber

    root, out = Path(site_root).resolve(), Path(out)
    if not root.is_dir():
        raise ScanError(f"사업장 폴더가 없다: {site_root}")
    files = expand_inputs(inputs)
    outside = [f for f in files if not f.is_relative_to(root)]
    if outside:
        raise ScanError("사업장 폴더 밖의 파일: " + ", ".join(str(f) for f in outside))
    renamed = original_names(root, files, names) if names is not None else {}
    (out / "img").mkdir(parents=True, exist_ok=True)
    file_rows, pages = [], []
    for f in files:
        stored = f.relative_to(root).as_posix()
        rel = renamed.get(stored, stored)
        row = {"file": rel, **({"stored": stored} if rel != stored else {}), "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
        mark = len(pages)
        try:
            with pdfplumber.open(f) as pdf:
                row["pages"] = len(pdf.pages)
                for no, page in enumerate(pdf.pages, 1):
                    data = scan_page(page, Path(rel).name)
                    img = f"img/p{len(pages) + 1:03d}.png"
                    page.to_image(resolution=DPI, antialias=True).original.convert("RGB").save(out / img)
                    pages.append({"file": rel, "page": no, "image": img, "dpi": DPI, **data})
                    page.close()
        except Exception as e:  # noqa: BLE001 — pdfminerㆍpdfium의 예외 종류가 제각각이다. 사유를 남기고 그 파일만 뺀다
            del pages[mark:]
            row["error"] = "암호가 걸린 PDF" if "Password" in repr(e) else repr(e)  # 암호 오류는 str(e)가 비어 있다
            print(f"읽지 못함: {rel} — {row['error']}", file=sys.stderr)
        file_rows.append(row)
    layers = [p["text_layer"] for p in pages]
    counts = {
        "files": len(files), "errors": sum("error" in r for r in file_rows), "pages": len(pages),
        "text_layer": {k: layers.count(k) for k in ("full", "partial", "none")},
        "equipment_columns": sum(len(p["equipment"]) for p in pages), "streams": sum(len(p["streams"]) for p in pages),
        "lines": sum(len(p["lines"]) for p in pages), "notes": sum(len(p["notes"]) for p in pages),
        "unmapped": sum(len(p["unmapped"]) for p in pages)}
    result = {"schema_version": 1, "site_root": root.as_posix(), "counts": counts, "files": file_rows, "pages": pages}
    (out / "scan.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def summary(r):
    c = r["counts"]
    t = c["text_layer"]
    lines = [f"파일 {c['files']}개(읽지 못함 {c['errors']}) · 쪽 {c['pages']} · 글자 층 full {t['full']} / partial {t['partial']} / none {t['none']}"
             f" · 명세표 설비 열 {c['equipment_columns']} · 흐름 {c['streams']} · 배관 표기 {c['lines']} · 메모 {c['notes']} · unmapped {c['unmapped']}"]
    for f in r["files"]:
        if "error" in f:
            lines.append(f"  읽지 못함: {f['file']} — {f['error']}")
    for p in r["pages"]:
        lines.append(f"  {p['image']} = {p['file']} {p['page']}쪽 [{p['kind']}·{p['text_layer']}] 설비 {len(p['equipment'])}"
                     f" 흐름 {len(p['streams'])} 배관 {len(p['lines'])} 메모 {len(p['notes'])} unmapped {len(p['unmapped'])}"
                     + "".join(f" ※{w}" for w in p["warnings"]))
    return "\n".join(lines)


def main(argv):
    if "--out" not in argv or argv.index("--out") + 1 >= len(argv):
        print(__doc__, file=sys.stderr)
        return 2
    i = argv.index("--out")
    out, rest = argv[i + 1], argv[:i] + argv[i + 2:]
    names = None
    if "--names" in rest:
        j = rest.index("--names")
        if j + 1 >= len(rest):
            print(__doc__, file=sys.stderr)
            return 2
        try:
            names = json.loads(Path(rest[j + 1]).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"오류: 이름 대응표를 읽지 못했다 — {e}", file=sys.stderr)
            return 1
        rest = rest[:j] + rest[j + 2:]
    if len(rest) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        print(summary(scan(rest[0], rest[1:], out, names)))
        return 0
    except ScanError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # Windows 기본 cp949는 ㎥ㆍφ를 못 쓴다
    sys.exit(main(sys.argv[1:]))
