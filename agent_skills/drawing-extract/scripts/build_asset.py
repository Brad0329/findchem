"""scan.json(글자 추출) + extract.json(모델이 그림에서 읽은 것) → 사업장 도면 자산 JSON과 검토표.

  python build_asset.py build scan.json extract.json [extract_2.json ...] --site "회사 이름" --date YYYY-MM-DD --dir <사업장 폴더>/FindChem [--xlsx]
  python build_asset.py apply --dir <FindChem 폴더> [--at 시각]                     검토표의 '사용자 확정 값'을 보정 기록에 옮긴다
  python build_asset.py apply --dir <FindChem 폴더> --chat chat.json [--at 시각]    대화로 받은 판정 [{"key","value","reason"?}]
  python build_asset.py summary --dir <FindChem 폴더> --out summary.json           MCP 서식 도구에 넘길 요약본(작업 폴더에만)

--dir에 이름이 고정된 파일 3개를 둔다: drawings_asset.json(다시 만들면 덮어씀) · drawings_review.xlsx(덮어씀, 반영 안 된 판정이 있으면 거부) ·
drawings_overrides.json(사람 판정 — 건을 더하기만 한다). 어긋나면 아무것도 쓰지 않고 stderr에 이유를 쓰고 종료 코드 1.

extract.json을 여럿 주면 합친다 — 쪽이 많아 대화를 나눠 그림을 본 경우. 같은 쪽이 두 파일에 있으면 거부한다.

단위 해석ㆍ병합ㆍ의심 표시는 전부 여기서 한다. 숫자는 원문 문자열 안에 있는 것만 쓴다(지어낸 숫자 금지).
출처끼리 어긋나면 고르지 않는다 — value는 null, 상태는 확인필요, conflicts에 모든 값. 규칙 번호(G…)는 docs/REQUIREMENTS_AGENT.md A-011.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
import sys
from collections import Counter
from pathlib import Path

ASSET, REVIEW, OVERRIDES = "drawings_asset.json", "drawings_review.xlsx", "drawings_overrides.json"
OK, CHECK, NONE = "확정", "확인필요", "자료없음"
KGF_CM2_TO_MPA = 0.0980665

# 확인필요인 이유 → 근거 규칙. 검토표는 이 코드와 원문이 같은 칸을 한 행으로 묶는다
RULES = {
    "word": "가정 G4", "qualifier": "가정 G4", "range": "가정 G4", "two_values": "가정 G4", "gauge": "가정 G4", "unit_unknown": "가정 G4",
    "unit_ambiguous": "가정 G4", "unparsed": "고정 규칙: 숫자는 원문 안에서만 해석", "conflict": "고정 규칙: 출처끼리 어긋나면 고르지 않는다",
    "copy": "고정 규칙: 명세가 같은데 설비명이 다르면 복사 의심", "tag_dup": "고정 규칙: 같은 태그에 설비명이 다르면 합치지 않는다",
    "geometry": "가정 G8", "model": "가정 G2: 그림에서 읽은 값은 모두 확인필요", "garbled": "고정 규칙: 깨진ㆍ뒤집힌 글자는 확인필요",
    "phase": "고정 규칙: A-004 값에 대응될 때만 대응값", "substance": "가정 G9", "stale": "고정 규칙: 도면이 바뀌었으면 판정을 다시 확인",
}
EQUIPMENT_FIELDS = ["name", "type", "capacity_m3", "charge_kg", "size", "material", "op_press_mpa", "design_press_mpa", "op_temp_c", "design_temp_c",
                    "motor", "discharge_flow", "discharge_press"]
STREAM_FIELDS = ["phase_operating", "conc", "flow", "temp", "press", "volume"]
TITLE_FIELDS = ["dwg_no", "title", "process", "company", "date", "rev"]
MODEL_EQUIPMENT_KEYS = ["type", "capa", "size", "material", "op_dp", "ot_dt", "motor", "discharge_flow", "discharge_press"]


class BuildError(Exception):
    """입력이 어긋나 만들 수 없다."""


# ── 값 해석 ──

_N = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_RANGE_RE = re.compile(rf"^(-?(?:{_N}))\s*[~～]\s*(-?(?:{_N}))\s*(.*)$")
_APPROX_RE = re.compile(rf"^[~～]\s*({_N})\s*(.*)$")
_SINGLE_RE = re.compile(rf"^(-?(?:{_N}))\s*(.*)$")
WORD_RE = re.compile(r"^(?:ATM|AMB|AMBIENT|상온|상압|대기압|F\.?\s*L\.?|FULL\s*LIQUID)\.?$", re.I)
EMPTY_RE = re.compile(r"^[-–—\s]*$")
VOLUME = {"m3": 1, "m³": 1, "㎥": 1, "l": 0.001, "ℓ": 0.001}


def _num(s):
    return float(s.replace(",", ""))


def _tidy(x):
    """0.05000000000000001 같은 꼬리를 없앤다(유효숫자 12자리)."""
    x = float(f"{x:.12g}")
    return int(x) if x == int(x) and abs(x) < 1e15 else x


def parse_number(text):
    """(값 조각, 남은 글자, 이유 코드) — 숫자로 시작하지 않으면 None."""
    text = text.strip()
    if m := _RANGE_RE.match(text):
        return {"value": _num(m[1]), "value_max": _num(m[2])}, m[3].strip(), ["range"]
    if m := _APPROX_RE.match(text):
        return {"value": _num(m[1]), "qualifier": "~"}, m[2].strip(), ["qualifier"]
    if m := _SINGLE_RE.match(text):
        return {"value": _num(m[1])}, m[2].strip(), []
    return None


def scaled(parts, factor):
    out = {k: _tidy(v * factor) if k in ("value", "value_max") else v for k, v in parts.items()}
    return {**out, "factor": factor} if factor != 1 else out


def blank_or_word(text):
    """숫자가 아닌 흔한 경우. 해당 없으면 None."""
    if EMPTY_RE.match(text):
        return {"value": None}, []
    if WORD_RE.match(text.strip()):
        return {"value": None}, ["word"]
    return None


def parse_capacity(text):
    """(종류, 용량 조각, 용량 이유, 충전량 조각 또는 None, 충전량 이유)"""
    if EMPTY_RE.match(text):
        return "없음", {"value": None}, [], None, []
    got = parse_number(text)
    if not got:
        return "없음", {"value": None}, ["unparsed"], None, []
    parts, rest, why = got
    if re.match(r"(?:m3|m³|㎥|[lℓ]|kg)\s*/\s*[a-z]+", rest, re.I):
        return "유량", {"value": None, "note": "용량 칸에 유량이 적혀 있다"}, [], None, []
    if re.match(r"(?:HP|k\s?W)(?![a-z])", rest, re.I):
        return "동력", {"value": None, "note": "용량 칸에 동력이 적혀 있다"}, [], None, []
    if m := re.match(r"(m3|m³|㎥|[lℓ])(?![a-z0-9])\s*(.*)$", rest, re.I):
        if m[2]:
            why = [*why, "two_values"]
        return "부피", {**scaled(parts, VOLUME[m[1].lower()]), "unit": "m3"}, why, None, []
    if m := re.match(r"kg(?![a-z])\s*(.*)$", rest, re.I):
        none = {"value": None, "note": "kg은 m³로 바꾸지 않는다 — 충전량(charge_kg)에 둔다"}
        each = _tidy(parts["value"])
        if "value_max" in parts or "qualifier" in parts:
            extra = {k: _tidy(v) if k == "value_max" else v for k, v in parts.items() if k != "value"}
            return "질량", none, [], {"value": {"each": each, "count": None, "total": each}, **extra, "unit": "kg"}, [*why, *(["two_values"] if m[1] else [])]
        if not m[1]:
            return "질량", none, [], {"value": {"each": each, "count": None, "total": each}, "unit": "kg"}, why
        if c := re.match(r"[x×*]\s*(\d+)\s*(?:ea|개|대|병)?\.?$", m[1], re.I):
            return "질량", none, [], {"value": {"each": each, "count": int(c[1]), "total": _tidy(each * int(c[1]))}, "unit": "kg"}, why
        return "질량", none, [], {"value": {"each": each, "count": None, "total": each}, "unit": "kg"}, [*why, "two_values"]
    return "없음", {"value": None}, ["unparsed"], None, []


def parse_pressure(text, label=""):
    if (b := blank_or_word(text)) is not None:
        return {**b[0], "unit": "MPa"}, b[1]
    got = parse_number(text)
    if not got:
        return {"value": None, "unit": "MPa"}, ["unparsed"]
    parts, rest, why = got
    unit = rest or (m[1] if (m := re.search(r"\(([^)]*)\)", label)) else "")
    if re.fullmatch(r"m\s?pa|㎫", unit, re.I):
        return {**parts, "value": _tidy(parts["value"]), "unit": "MPa"}, why
    if m := re.fullmatch(r"kgf?\s*/\s*(?:cm2|cm²|㎠)\s*[.(]?\s*(g|a|abs|gauge)?\)?", unit, re.I):
        return {**scaled(parts, KGF_CM2_TO_MPA), "unit": "MPa"}, why if m[1] else [*why, "gauge"]
    return {"value": None, "unit": "MPa"}, ["unit_unknown"]


def parse_temp(text):
    if (b := blank_or_word(text)) is not None:
        return {**b[0], "unit": "℃"}, b[1]
    got = parse_number(text)
    if not got or not re.fullmatch(r"(?:℃|°\s?C|C)?", got[1]):
        return {"value": None, "unit": "℃"}, ["unparsed"]
    parts = {k: _tidy(v) if k != "qualifier" else v for k, v in got[0].items()}
    return {**parts, "unit": "℃"}, [w for w in got[2] if w != "range"]  # 온도 범위는 두 값 그대로 확정(사용자 2026-12-19)


def parse_amount(text, unit=None):
    """유량ㆍ배치량 — 환산하지 않는다."""
    if (b := blank_or_word(text)) is not None:
        return {**b[0], **({"unit": unit} if unit else {})}, b[1]
    got = parse_number(text)
    if not got or got[1] and not re.fullmatch(r"(?:kg|g|ton|m3|m³|㎥|[lℓ])(?:\s*/\s*[a-z]+)?", got[1], re.I):
        return {"value": None, **({"unit": unit} if unit else {})}, ["unparsed"]
    parts = {k: _tidy(v) if k != "qualifier" else v for k, v in got[0].items()}
    unit = got[1] or unit
    return {**parts, **({"unit": unit} if unit else {})}, got[2]


def parse_volume(text, label=""):
    """흐름표의 부피 — 용량과 같은 단위 규칙(G4). 단위는 값에 없으면 항목 이름의 괄호에서. 어디에도 없으면 정하지 않는다."""
    if (b := blank_or_word(text)) is not None:
        return {**b[0], "unit": "m3"}, b[1]
    got = parse_number(text)
    unit = (got[1] or (m[1].strip() if (m := re.search(r"\(([^)]*)\)", label)) else "")).lower() if got else ""
    if unit not in VOLUME:
        return {"value": None, "unit": "m3"}, ["unparsed"]
    return {**scaled(got[0], VOLUME[unit]), "unit": "m3"}, got[2]


def parse_conc(text):
    if (b := blank_or_word(text)) is not None:
        return {**b[0], "unit": "%"}, b[1]
    got = parse_number(text)
    if not got or got[1] not in ("", "%"):
        return {"value": None, "unit": "%"}, ["unparsed"]
    return {**{k: _tidy(v) if k != "qualifier" else v for k, v in got[0].items()}, "unit": "%"}, got[2]


PHASES = {"고체": "고체", "S": "고체", "SOLID": "고체", "액체": "액체", "L": "액체", "LIQUID": "액체",
          "기체": "기체", "가스": "기체", "G": "기체", "GAS": "기체", "V": "기체", "VAPOR": "기체", "액화가스": "액화가스"}


def parse_geometry(size, label=""):
    """크기 문자열 → 부피(m³). 원통 φD x H, 직육면체 W x L x H만. 단위가 없으면 mm로 본다(검증용이라 값에는 쓰지 않는다)."""
    unit = m[1].lower() if (m := re.search(r"\(\s*(mm|cm|m)\s*\)", label, re.I)) else "mm"
    k = {"mm": 0.001, "cm": 0.01, "m": 1}[unit]
    s = size.strip()
    if m := re.fullmatch(rf"[φΦØø⌀]\s*({_N})\s*[xX×*]\s*({_N})\s*[HL]?", s):
        return math.pi / 4 * (_num(m[1]) * k) ** 2 * _num(m[2]) * k
    if m := re.fullmatch(rf"({_N})\s*[φΦØø⌀]\s*[xX×*]\s*({_N})\s*[HL]?", s):  # 200φ x 1,500H
        return math.pi / 4 * (_num(m[1]) * k) ** 2 * _num(m[2]) * k
    if m := re.fullmatch(rf"({_N})\s*[xX×*]\s*({_N})\s*[xX×*]\s*({_N})\s*H?", s):
        return _num(m[1]) * _num(m[2]) * _num(m[3]) * k ** 3
    return None


# ── 태그 ──

def norm_tag(raw):
    t = re.sub(r"\s*([-,/~])\s*", r"\1", raw.strip().upper())
    t = re.sub(r"\(([A-Z](?:/[A-Z])*)\)$", r"\1", t)
    return re.sub(r"(?<=\d)\s+(?=[A-Z])|(?<=[A-Z])\s+(?=\d)", "", re.sub(r"\s+", " ", t))


def expand_tag(raw):
    """범위 태그를 대마다 펼친다(G6): XX-01,02,03 / XX-10A/B / XX-301~303. 펼칠 것이 없으면 한 개."""
    t = norm_tag(raw)
    if m := re.fullmatch(r"(.*\d)([A-Z](?:/[A-Z])+)", t):
        return [m[1] + s for s in m[2].split("/")]
    if m := re.fullmatch(r"(.*?)(\d+)~(\d+)", t):
        a, b = int(m[2]), int(m[3])
        if 0 < b - a <= 50 and len(m[2]) == len(m[3]):
            return [f"{m[1]}{n:0{len(m[2])}d}" for n in range(a, b + 1)]
    if "," in t:
        first, *rest = t.split(",")
        if (m := re.fullmatch(r"(.*?)(\d+[A-Z]?)", first)) and all(re.fullmatch(r"\d+[A-Z]?", r) for r in rest):
            return [first] + [m[1] + r for r in rest]
    return [t]


def squash(s):
    return re.sub(r"\s+", "", str(s or "")).lower()


def letters(s):
    """글자ㆍ숫자만. 소수점은 남긴다 — 지우면 7.5 kW와 75 kW가 같아진다."""
    return re.sub(r"(?<!\d)\.|\.(?!\d)|[^0-9a-z가-힣.]", "", squash(s))


# 설비명에서 물질 이름 바로 뒤에 붙어도 되는 말('질산공급펌프'). 이 밖의 글자가 이어지면 다른 물질로 본다('황산알루미늄')
_AFTER_SUBSTANCE = r"(?:저장|공급|이송|사용|반응|혼합|희석|회수|순환|투입|계량|기화|버퍼|소결|보관|취급|전용|탱크|펌프|용기|용액|실린더|트레일러|드럼|설비|시설|조(?![가-힣]))"


def named_in(name, substance):
    """설비명에 그 물질이 낱말로 있는가. 부분 문자열로 찾으면 '혼합물 탱크'에서 '물'이 잡힌다."""
    if not name or not substance:
        return False
    s = r"\s*".join(re.escape(w) for w in substance.split())
    return re.search(rf"(?<![0-9A-Za-z가-힣]){s}(?=$|[^0-9A-Za-z가-힣]|{_AFTER_SUBSTANCE})", name, re.I) is not None


def kind_name(s):
    """복사 의심을 볼 때의 설비명 — 호기 번호(#1, 1호기)만 다른 것은 같은 설비로 본다."""
    return re.sub(r"#\d+|no\.?\d+|\d+호기?|\d+$", "", squash(s))


# ── 칸 ──

def make_cell(parts, why, raw, source, label=None, suspect=None):
    note = parts.pop("note", None)
    cell = {"value": parts.pop("value"), **parts, "raw": raw, **({"label_raw": label} if label else {}), "source": source}
    cell["status"] = NONE if cell["value"] is None and not why else OK
    if note:
        cell["note"] = note
    for code in why:
        flag(cell, code)
    if source["kind"] == "model" and raw:
        flag(cell, "model")
    if suspect or re.search(r"\(cid:\d+\)|\ufffd", raw):
        flag(cell, "garbled")
    return cell


def flag(cell, code, note=None):
    cell["status"] = CHECK
    review = cell.setdefault("review", [])
    if code not in [r["code"] for r in review]:
        review.append({"code": code, "rule": RULES[code]})
    if note:
        cell["note"] = f"{cell['note']}. {note}" if cell.get("note") else note


def empty_cell(source):
    return {"value": None, "raw": "", "source": source, "status": NONE}


def text_cell(raw, source, label=None, suspect=None):
    return make_cell({"value": None if EMPTY_RE.match(raw) else raw.strip()}, [], raw, source, label, suspect)


def is_empty(cell):
    return cell["status"] == NONE


def codes(cell):
    return [r["code"] for r in cell.get("review", [])]


def same_value(a, b, loose=False):
    if isinstance(a["value"], (int, float)) and isinstance(b["value"], (int, float)):
        return math.isclose(a["value"], b["value"], rel_tol=1e-9) and a.get("value_max") == b.get("value_max") and a.get("qualifier") == b.get("qualifier")
    if isinstance(a["value"], dict) and isinstance(b["value"], dict):
        return a["value"] == b["value"] and a.get("value_max") == b.get("value_max") and a.get("qualifier") == b.get("qualifier")
    if loose:  # 재질ㆍ형식은 띄어쓰기ㆍ괄호만 다르면 같은 값이다('PVC + FRP(Lining)' = 'PVC+FRP LINING')
        return letters(a["raw"]) == letters(b["raw"])
    return squash(a["raw"]) == squash(b["raw"])


def origin_of(cell):
    return {**cell["source"], "raw": cell["raw"]}


def merge_cells(cells, loose=False):
    """같은 칸의 여러 출처 → (칸, 어긋난 원본들). 글자로 읽은 것을 대표로 둔다."""
    cells = [c for c in cells if c]
    filled = [c for c in cells if not is_empty(c)]
    if not filled:
        return next((c for c in cells if c["raw"]), cells[0]), []
    filled.sort(key=lambda c: c["source"]["kind"] == "model")
    first = filled[0]
    if all(same_value(first, c, loose) for c in filled[1:]):
        merged = {**first}
        if len(filled) > 1:
            merged["other_sources"] = [origin_of(c) for c in filled[1:]]
            for c in filled[1:]:
                for r in c.get("review", []):
                    if r["code"] != "model":  # 글자로 읽은 값을 그림이 다시 확인해 준 것은 의심이 아니다
                        flag(merged, r["code"])
        return merged, []
    merged = {"value": None, "raw": " ↔ ".join(dict.fromkeys(c["raw"] for c in filled)), "source": first["source"],
              **({"unit": first["unit"]} if "unit" in first else {}), **({"label_raw": first["label_raw"]} if "label_raw" in first else {}),
              "other_sources": [origin_of(c) for c in filled[1:]], "status": CHECK}
    flag(merged, "conflict")
    return merged, filled


# ── 쪽 → 설비ㆍ흐름 ──

def spec_to_instance(spec, did, page_no, kind):
    """명세표 열 하나(글자) 또는 모델이 적은 설비 하나 → 칸들."""
    def src(x):
        return {"drawing": did, "page": page_no, **({"bbox": x["bbox"]} if x and x.get("bbox") else {}), "kind": kind}

    here = {"drawing": did, "page": page_no, **({"bbox": spec["bbox"]} if spec.get("bbox") else {}), "kind": kind}
    f = spec["fields"]
    cells = {k: empty_cell(here) for k in EQUIPMENT_FIELDS}

    def put(target, key, parse=None):
        x = f.get(key)
        if x:
            cells[target] = make_cell(*parse(x["value"]), x["value"], src(x), x.get("label"), x.get("suspect")) if parse \
                else text_cell(x["value"], src(x), x.get("label"), x.get("suspect"))

    for key in ("type", "size", "material", "motor", "discharge_flow", "discharge_press"):
        put(key, key)
    if spec.get("name"):
        cells["name"] = text_cell(spec["name"]["raw"], src(spec["name"]), None, spec["name"].get("suspect"))
    elif not is_empty(cells["type"]):  # 설비명 줄이 없고 TYPE 칸에 설비명을 적는 양식
        cells["name"] = {**cells["type"]}
    capa_kind = "없음"
    if x := f.get("capa"):
        capa_kind, parts, why, charge, charge_why = parse_capacity(x["value"])
        cells["capacity_m3"] = make_cell(parts, why, x["value"], src(x), x.get("label"), x.get("suspect"))
        if charge:  # kg은 충전량 칸에서 확인한다 — 같은 글자를 두 칸에서 묻지 않는다
            cells["capacity_m3"].pop("review", None)
            cells["capacity_m3"]["status"] = NONE
        if charge:
            cells["charge_kg"] = make_cell(charge, charge_why, x["value"], src(x), x.get("label"), x.get("suspect"))
    for key, pair, parse in (("op_dp", ("op_press_mpa", "design_press_mpa"), parse_pressure), ("ot_dt", ("op_temp_c", "design_temp_c"), parse_temp)):
        if not (x := f.get(key)):
            continue
        label = x.get("label") or ""
        guarded = re.sub(r"(kgf?)\s*/\s*(?=cm|㎠)", "\\1\0", x["value"])  # 단위 속의 / 는 운전ㆍ설계를 가르는 것이 아니다
        halves = [h.replace("\0", "/").strip() for h in guarded.split("/")]
        if re.match(r"D", label.strip(), re.I):  # DP/OPㆍDT/OT — 설계가 먼저
            pair = pair[::-1]
        if EMPTY_RE.match(x["value"]):
            for t in pair:
                cells[t] = {**empty_cell(src(x)), "raw": x["value"].strip(), "label_raw": label}
            continue
        if len(halves) != 2:
            halves, why = [x["value"]] * 2, ["unparsed"]
            for t in pair:
                cells[t] = make_cell({"value": None, "unit": "MPa" if key == "op_dp" else "℃"}, why, x["value"], src(x), label, x.get("suspect"))
            continue
        for t, h in zip(pair, halves):
            parts, why = parse(h, label) if parse is parse_pressure else parse(h)
            cells[t] = make_cell(parts, why, h, src(x), label, x.get("suspect"))
    raw_tag = spec["tag"]["raw"]
    tags = expand_tag(raw_tag)
    return [{"tag": t, "tag_raw": raw_tag, "expanded_from": raw_tag if len(tags) > 1 else None, "drawing": did, "kind": kind, "capa_kind": capa_kind,
             "column": (did, kind, id(spec)), "cells": {k: json.loads(json.dumps(c)) for k, c in cells.items()}, "bbox": spec.get("bbox")} for t in tags]


CIRCLED = {chr(0x2460 + i): i + 1 for i in range(20)} | {chr(0x3251 + i): i + 21 for i in range(15)}


def stream_of(s, did, page_no, kind):
    def src(x):
        return {"drawing": did, "page": page_no, **({"bbox": x["bbox"]} if x and x.get("bbox") else {}), "kind": kind}

    c, units, here = s["cells"], s.get("units", {}), src(s)

    def cell(key, parse, *args):
        x = c.get(key)
        return make_cell(*parse(x["raw"], *args), x["raw"], src(x), x.get("label"), x.get("suspect")) if x else empty_cell(here)

    out = {"drawing": did, "no": CIRCLED.get(s["no"], int(s["no"]) if str(s["no"]).isdigit() else s["no"])}
    ph = c.get("phase")
    phase = text_cell(ph["raw"], src(ph), ph.get("label"), ph.get("suspect")) if ph else empty_cell(here)
    mapped = PHASES.get(phase["raw"].strip().upper()) if phase["raw"] else None
    if phase["value"] is not None and mapped is None:
        flag(phase, "phase")
    out["phase_operating"], out["phase_a004"] = phase, mapped
    subs = []
    if x := c.get("substance"):
        subs.append({"name": text_cell(x["raw"], src(x), x.get("label"), x.get("suspect")), "amount": empty_cell(here)})
    for x in s.get("substances", []):
        if EMPTY_RE.match(x["raw"]):
            continue  # '-' = 이 흐름에 없는 물질
        m = re.fullmatch(r"(.*?)\s*\((kg|g|ton|L|㎥|m3)\)", x["name"])
        name = text_cell(x["name"], {**src(x), **({"bbox": x["name_bbox"]} if x.get("name_bbox") else {})})
        # 표의 단위 묶음 글자가 물질 이름에 붙어 나온 것을 뗀다(원문은 raw에 남는다)
        name["value"] = re.sub(r"^(?:kg|g|[Ll]|m3|m³|㎥)\s*/\s*(?:batch|min|hr?)(?:batch)?\s+", "", m[1] if m else name["value"])
        amount = make_cell(*parse_amount(x["raw"], m[2] if m else units.get("flow") or units.get("total")), x["raw"], src(x), x.get("label"), x.get("suspect"))
        subs.append({"name": name, "amount": amount})
    out["substances"] = subs
    out["conc"] = cell("conc", parse_conc)
    key = "flow" if "flow" in c else "total"
    out["flow"] = cell(key, parse_amount, units.get(key))
    if key == "flow" and "total" in c and squash(c["total"]["raw"]) != squash(c["flow"]["raw"]):
        out["flow"]["note"] = f"같은 표의 {c['total'].get('label') or 'TOTAL'} 행에는 '{c['total']['raw']}'"
    if s.get("unit_candidates"):
        for x in [out["flow"], *(x["amount"] for x in subs)]:
            if x["value"] is not None:
                x.pop("unit", None)
                flag(x, "unit_ambiguous", "표에 단위가 여럿: " + ", ".join(s["unit_candidates"]))
    out["basis"] = out["flow"].get("unit") or next((x["amount"]["unit"] for x in subs if x["amount"].get("unit")), None)
    out["temp"], out["press"] = cell("temp", parse_temp), cell("press", lambda t: parse_pressure(t, (c["press"].get("label") or "")))
    out["volume"] = cell("volume", lambda t: parse_volume(t, (c["volume"].get("label") or "")))
    return out


def merge_stream(base, other, subject, conflicts):
    def merge(a, b, field):
        cell, clash = merge_cells([a, b])
        if clash:
            conflicts.append({"kind": "값 불일치", "subject": subject, "field": field, "values": [{"raw": c["raw"], "source": c["source"]} for c in clash], "_cells": [cell]})
        return cell

    for f in STREAM_FIELDS:
        base[f] = merge(base[f], other[f], f)
    base["phase_a004"] = PHASES.get(base["phase_operating"]["raw"].strip().upper()) if base["phase_operating"]["value"] is not None else None
    base["basis"] = base["basis"] or other["basis"]
    for x in other["substances"]:
        mine = next((y for y in base["substances"] if squash(y["name"]["value"]) == squash(x["name"]["value"])), None)
        if mine:
            mine["amount"] = merge(mine["amount"], x["amount"], f"{mine['name']['value']} 양")
        else:
            base["substances"].append(x)


def model_page(m, where):
    """extract.json의 쪽 하나를 scan.json과 같은 모양으로 바꾼다. 모르는 칸 이름은 조용히 버리지 않고 거부한다."""
    def check(d, allowed, what):
        if bad := set(d) - set(allowed):
            raise BuildError(f"extract.json {where}의 {what}에 모르는 칸: {', '.join(sorted(bad))}")

    def val(x):
        return {"value": str(x["value"]), "label": x.get("label")} if isinstance(x, dict) else {"value": str(x), "label": None}

    check(m, ["file", "page", "image_checked", "title", "equipment", "streams", "lines", "notes", "unmapped_done"], "쪽")
    check(m.get("title", {}), TITLE_FIELDS, "title")
    specs, streams = [], []
    for e in m.get("equipment", []):
        check(e, ["tag", "name", *MODEL_EQUIPMENT_KEYS], "equipment")
        if not str(e.get("tag") or "").strip():
            raise BuildError(f"extract.json {where}의 설비에 tag가 없다 — 도면에 태그가 없으면 도면에 적힌 이름을 tag로 쓴다")
        specs.append({"tag": {"raw": str(e["tag"])}, "name": {"raw": str(e["name"])} if e.get("name") else None,
                      "fields": {k: val(e[k]) for k in MODEL_EQUIPMENT_KEYS if e.get(k)}})
    for s in m.get("streams", []):
        check(s, ["no", "phase", "substance", "substances", "conc", "flow", "flow_unit", "temp", "press", "volume"], "streams")
        if s.get("no") in (None, ""):
            raise BuildError(f"extract.json {where}의 흐름에 no가 없다")
        streams.append({"no": str(s["no"]), "cells": {k: {"raw": str(s[k])} for k in ("phase", "substance", "conc", "flow", "temp", "press", "volume") if s.get(k) not in (None, "")},
                        "units": {"flow": s["flow_unit"]} if s.get("flow_unit") else {},
                        "substances": [{"name": str(x["name"]), "raw": str(x.get("amount") or "?")} for x in s.get("substances", [])]})
    return specs, streams


WORD_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣.%]{2,}")
REWORDED_RATIO, REWORDED_MIN = 0.8, 3  # 메모의 낱말 3개 이상 중 80%가 이미 읽은 글에 있으면 풀어 쓴 것으로 보고 알린다(빼지는 않는다)


def page_texts(o):
    """scan.json 한 쪽에서 글자로 읽은 글 전부."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k not in ("file", "image", "why", "kind", "text_layer"):
                yield from page_texts(v)
    elif isinstance(o, list):
        for v in o:
            yield from page_texts(v)
    elif isinstance(o, str):
        yield o


def sort_model_notes(page, notes):
    """모델이 적은 메모 → (넣을 것, 글자로 읽은 메모와 똑같아 뺀 것, 이미 읽은 글을 풀어 쓴 듯한 것 — 넣되 알린다)."""
    same = {squash(x["raw"]) for x in page["notes"]}
    seen = squash(" ".join(page_texts(page)))
    keep, dropped, reworded = [], [], []
    for t in map(str, notes):
        if squash(t) in same:
            dropped.append(t)
            continue
        keep.append(t)
        words = [squash(w) for w in WORD_TOKEN_RE.findall(t)]
        if len(words) >= REWORDED_MIN and sum(w in seen for w in words) >= REWORDED_RATIO * len(words):
            reworded.append(t)
    return keep, dropped, reworded


# ── 자산 ──

def merge_equipment(instances, conflicts):
    by_tag = {}
    for i in instances:
        by_tag.setdefault(i["tag"], []).append(i)
    out = []
    for tag, items in by_tag.items():
        groups = []
        for i in items:
            name, typ = (squash(i["cells"]["name"]["value"]), letters(i["cells"]["type"]["value"]))
            for g in groups:
                names = {squash(j["cells"]["name"]["value"]) for j in g} - {""}
                types = {letters(j["cells"]["type"]["value"]) for j in g} - {""}
                twice = any(j["drawing"] == i["drawing"] and j["kind"] == i["kind"] == "text" for j in g)  # 한 도면에 같은 태그 열이 둘
                if not twice and (not name or not names or name in names) and (not typ or not types or typ in types):
                    g.append(i)
                    break
            else:
                groups.append([i])
        entities = []
        for g in groups:
            e = {"tag": tag, "tag_raw": list(dict.fromkeys(i["tag_raw"] for i in g)), "capa_kind": "없음", "flags": [],
                 "drawings": list(dict.fromkeys(i["drawing"] for i in g))}
            if ex := next((i["expanded_from"] for i in g if i["expanded_from"]), None):
                e["expanded_from"] = ex
            for f in EQUIPMENT_FIELDS:
                e[f], clash = merge_cells([i["cells"][f] for i in g], loose=f in ("material", "type", "motor", "name"))
                if clash:
                    conflicts.append({"kind": "값 불일치", "subject": tag, "field": f, "values": [{"raw": c["raw"], "source": c["source"]} for c in clash], "_cells": [e[f]]})
            # 한 도면은 50kg, 다른 도면은 0.047㎥처럼 종류가 다른 것은 어긋남이 아니라 다른 성질이다 — 둘 다 두고 메모로 알린다
            kinds = {i["capa_kind"]: i["cells"]["capacity_m3"]["raw"] for i in g if i["capa_kind"] != "없음"}
            e["capa_kind"] = next((k for k in ("부피", "질량", "유량", "동력") if k in kinds), "없음")
            if len(kinds) > 1:
                extra = "용량 칸이 도면마다 다른 종류: " + ", ".join(f"{r}({k})" for k, r in kinds.items())
                e["capacity_m3"]["note"] = f"{e['capacity_m3']['note']}. {extra}" if e["capacity_m3"].get("note") else extra
            e["_columns"] = [i["column"] for i in g]
            e["_bbox"] = next((i["bbox"] for i in g if i["bbox"]), None)
            e["_bbox_drawing"] = next((i["drawing"] for i in g if i["bbox"]), e["drawings"][0])
            entities.append(e)
        if len(entities) > 1:
            for e in entities:
                e["flags"].append("태그 중복")
                flag(e["name"], "tag_dup")
            conflicts.append({"kind": "태그 중복", "subject": tag, "field": "name", "_cells": [e["name"] for e in entities],
                              "values": [{"raw": e["name"]["raw"] or "(설비명 없음)", "source": e["name"]["source"]} for e in entities]})
        seen = Counter()
        for e in entities:
            k = tag if len(entities) == 1 else f"{tag}@{e['name']['raw'].strip()}"
            seen[k] += 1
            e["_key"] = k if seen[k] == 1 else f"{k}@{seen[k]}"
        out += entities
    return out


def check_geometry(equipment):
    for e in equipment:
        cap, size = e["capacity_m3"], e["size"]
        if isinstance(cap["value"], (int, float)) and cap["value"] > 0 and isinstance(size["value"], str):
            vol = parse_geometry(size["value"], size.get("label_raw") or "")
            if vol:
                ratio = cap["value"] / vol
                e["geometry_check"] = {"volume_m3": float(f"{vol:.4g}"), "ratio": round(ratio, 2), "in_range": 0.5 <= ratio <= 1.05}
                if not e["geometry_check"]["in_range"]:
                    e["flags"].append("크기 계산 범위 밖")
                    flag(cap, "geometry", f"크기로 계산한 부피 {vol:.4g} m³, 정격/계산 = {ratio:.2f}")


def check_copies(equipment, conflicts):
    """다른 설비의 명세를 복사한 듯한 것: CAPAㆍSIZEㆍMAT'L이 같은데 설비명이 다르다. 많은 쪽 이름은 정상으로 보고, 가장 가까운 한 대만 짝으로 건다."""
    groups = {}
    for e in equipment:
        cap = e["capacity_m3"]["value"] if e["capacity_m3"]["value"] is not None else e["charge_kg"]["value"]
        if cap is not None and e["size"]["value"] and e["name"]["value"]:
            groups.setdefault((json.dumps(cap), squash(e["size"]["value"]), squash(e["material"]["value"])), []).append(e)
    for es in groups.values():
        names = {}
        for e in es:
            # 이름이 같아도 형식(TYPE)이 다르면 다른 종류다. 형식이 안 적힌 것은 이름만 본다
            # 형식 칸에도 호기 번호가 든다('기화설비 (DSU#5 내부)') — 이름과 같은 규칙으로 번호를 빼고 비교한다
            name, typ = kind_name(e["name"]["value"]), kind_name(e["type"]["value"] or "")
            k = next((k for k in names if k[0] == name and (not typ or not k[1] or k[1] == typ)), (name, typ))
            names.setdefault(k, []).append(e)
        if len(names) < 2:
            continue
        ranked = sorted(names.values(), key=len, reverse=True)
        main = ranked[0]
        for others in ranked[1:]:
            cols = {}
            for e in (e for e in others if e["tag"] not in {m["tag"] for m in main}):  # 같은 태그끼리는 복사가 아니라 태그 중복이다  # 범위 태그를 펼친 것은 명세 열 하나다
                cols.setdefault(str(e["_columns"][0]), []).append(e)
            for group in cols.values():
                a = group[0]

                def far(m, a=a):
                    if m["_bbox_drawing"] != a["_bbox_drawing"] or not m["_bbox"] or not a["_bbox"]:
                        return (1, 0)
                    return (0, abs(m["_bbox"][0] - a["_bbox"][0]) + abs(m["_bbox"][1] - a["_bbox"][1]))
                partner = min(main, key=far)
                pair = [*group, partner]
                for e in pair:
                    other = partner if e is not partner else a
                    if "복사 의심" not in e["flags"]:
                        e["flags"].append("복사 의심")
                    for f in ("capacity_m3", "charge_kg", "size"):
                        if not is_empty(e[f]):
                            flag(e[f], "copy", f"설비명ㆍ형식이 다른 {other['tag']}({other['name']['value']})와 명세가 같다")
                conflicts.append({"kind": "복사 의심", "subject": ", ".join(e["tag"] for e in pair), "field": "capacity_m3ㆍsizeㆍmaterial",
                                  "values": [{"raw": f"{e['tag']} {e['name']['value']}: {e['size']['raw']} / {e['capacity_m3']['raw'] or e['charge_kg']['raw']} / {e['material']['raw']}",
                                              "source": e["size"]["source"]} for e in pair],
                                  "_cells": [e[f] for e in pair for f in ("capacity_m3", "charge_kg", "size") if not is_empty(e[f])]})


def fill_substances(equipment, streams):
    """G9: 같은 도면 흐름표의 물질과 설비명을 맞춰 본다."""
    for e in equipment:
        names = {}
        for s in streams:
            if s["drawing"] in e["drawings"]:
                for x in s["substances"]:
                    if x["name"]["value"]:
                        names.setdefault(squash(x["name"]["value"]), x["name"])
        if not names:
            e["substances"] = [empty_cell({"drawing": e["drawings"][0], "kind": "text"})]
            continue
        hits = [c for c in names.values() if named_in(e["name"]["value"], c["value"])]
        listed = ", ".join(c["value"] for c in names.values())
        src = {**(hits or list(names.values()))[0]["source"]}
        base = {"source": src, "label_raw": "흐름표 물질"}
        if len(names) == 1 or hits:
            pick = (hits or list(names.values()))[0]
            cell = {"value": pick["value"], "raw": listed, **base, "status": OK}
            if len(names) > 1 or not hits:
                flag(cell, "substance", "흐름표 물질이 여럿이다" if len(names) > 1 else "설비명에 이 물질이 없다")
            if "model" in codes(pick) or e["name"]["source"]["kind"] == "model":
                flag(cell, "model")
        else:
            cell = {"value": None, "candidates": [c["value"] for c in names.values()], "raw": listed, **base, "status": CHECK}
            flag(cell, "substance", "흐름표 물질이 여럿이고 설비명에는 없다")
        e["substances"] = [cell]


def iter_cells(asset):
    """(칸 키, 칸, 종류, 주인, 칸 이름)을 자산 순서대로. 도면은 순번 id가 아니라 '경로#쪽'으로 가리킨다 — 도면이 늘어도 키가 밀리지 않는다."""
    where = {d["id"]: f"{d['file']}#{d['page']}" for d in asset["drawings"]}
    for d in asset["drawings"]:
        for f in TITLE_FIELDS:
            yield f"drawings|{where[d['id']]}|{f}", d[f], "drawing", d, f
    for e in asset["equipment"]:
        for f in EQUIPMENT_FIELDS:
            yield f"equipment|{e['key']}|{f}", e[f], "equipment", e, f
        for i, c in enumerate(e["substances"]):
            yield f"equipment|{e['key']}|substances|{i}", c, "equipment", e, "substances"
    for s in asset["streams"]:
        head = f"streams|{where[s['drawing']]}|{s['key']}"
        for f in STREAM_FIELDS:
            if f in s:  # volume 칸이 생기기 전(2026-12-20)에 만든 자산에는 없다
                yield f"{head}|{f}", s[f], "stream", s, f
        for i, x in enumerate(s["substances"]):
            yield f"{head}|substances|{i}|name", x["name"], "stream", s, "substance_name"
            yield f"{head}|substances|{i}|amount", x["amount"], "stream", s, "amount"
    count = Counter()
    for name, f in (("lines", "size"), ("notes", "text")):
        for x in asset[name]:
            count[name, x["drawing"]] += 1
            yield f"{name}|{where[x['drawing']]}|{count[name, x['drawing']]}", x[f], name[:-1], x, f


def snapshot(cell):
    """보정 기록의 from — 충돌ㆍATM 칸은 value가 null이라 원문까지 있어야 도면이 바뀐 것을 안다."""
    return {k: cell[k] for k in ("value", "value_max", "qualifier", "unit", "raw") if cell.get(k) is not None or k in ("value", "raw")}


def active_overrides(doc):
    return {o["key"]: o for o in doc["overrides"] if "superseded_by" not in o}


def apply_overrides(asset, doc):
    cells = {k: c for k, c, *_ in iter_cells(asset)}
    applied, stale, orphan = [], [], []
    for key, o in active_overrides(doc).items():
        cell = cells.get(key)
        if cell is None:
            orphan.append(o)
            continue
        now = snapshot(cell)
        if now != o["from"]:
            stale.append(o)
            flag(cell, "stale", f"전에 '{o['raw']}'(으)로 판정했는데 그때 도면 값은 '{o['from'].get('raw', '')}'였다")
            continue
        if cell["source"]["kind"] == "model" and codes(cell) == ["model"]:
            cell["_was_model_only"] = True  # 검토표가 그림에서 읽은 메모ㆍ배관을 판정한 뒤에도 한 행으로 묶는 데 쓴다(파일에는 안 간다)
        for k in ("value_max", "qualifier", "unit", "factor", "review", "candidates"):
            cell.pop(k, None)
        cell.update(o["to"])
        cell.update(status=OK if cell["value"] is not None else NONE, overridden_from=now, source={**cell["source"], "kind": "human"})
        cell["_override"] = o  # 검토표에 현재 판정을 미리 적는 데 쓴다(파일에는 안 간다)
        cell["note"] = f"사람 판정 '{o['raw']}'" + (f" — {o['reason']}" if o.get("reason") else "")
        applied.append(o)
    return applied, stale, orphan


def check_asset(asset):
    """형식 검사와 지어낸 숫자 검사. 문제 목록을 돌려준다."""
    problems, seen = [], set()
    for key, c, *_ in iter_cells(asset):
        if key in seen:
            problems.append(f"{key}: 같은 칸 키가 둘")
        seen.add(key)
        if missing := {"value", "raw", "source", "status"} - set(c):
            problems.append(f"{key}: {', '.join(sorted(missing))} 없음")
            continue
        if c["status"] not in (OK, CHECK, NONE):
            problems.append(f"{key}: 모르는 상태 {c['status']!r}")
        if not {"drawing", "kind"} <= set(c["source"]) or c["source"]["kind"] not in ("text", "model", "human"):
            problems.append(f"{key}: 출처가 없거나 종류가 다르다")
            continue
        if c["source"]["kind"] == "model" and c["status"] == OK:
            problems.append(f"{key}: 그림에서 읽은 값이 확정으로 돼 있다")
        if c["source"]["kind"] == "human":
            continue
        raws = [c["raw"], *(o["raw"] for o in c.get("other_sources", []))]
        have = [_num(n) for r in raws for n in re.findall(_N, r)]
        v = c["value"]
        numbers = [v["each"], *([v["count"]] if v["count"] is not None else [])] if isinstance(v, dict) else [v] if isinstance(v, (int, float)) else []
        if c.get("value_max") is not None:
            numbers.append(c["value_max"])
        for n in numbers:
            if not any(math.isclose(abs(n), h * c.get("factor", 1), rel_tol=1e-9) for h in have):
                problems.append(f"{key}: 숫자 {n}이(가) 원문 {c['raw']!r}에 없다")
    return problems


def count_up(asset, pages):
    cells = [c for _, c, *_ in iter_cells(asset)]
    def eq_state(e):
        cs = [e[f] for f in EQUIPMENT_FIELDS] + e["substances"]
        return CHECK if any(c["status"] == CHECK for c in cs) else OK if not (is_empty(e["capacity_m3"]) and is_empty(e["charge_kg"])) else NONE
    states = Counter(eq_state(e) for e in asset["equipment"])
    kinds = Counter(d["kind"] for d in asset["drawings"])
    layers = Counter(d["text_layer"] for d in asset["drawings"])
    return {
        "drawings": {"total": len(asset["drawings"]), "PFD": kinds["PFD"], "PID": kinds["PID"], "기타": kinds["기타"], "text_layer_none": layers["none"],
                     "text_layer_partial": layers["partial"], "image_checked": sum(d["image_checked"] for d in asset["drawings"])},
        "equipment": {"total": len(asset["equipment"]), OK: states[OK], CHECK: states[CHECK], NONE: states[NONE]},
        "streams": len(asset["streams"]), "lines": len(asset["lines"]), "notes": len(asset["notes"]),
        "labels_not_listed": sum(len(p["labels"]) for p in pages),  # 메모로 올리지 않은 계기 이름표ㆍ번호
        "conflicts": dict(sorted(Counter(c["kind"] for c in asset["conflicts"]).items())), "unmapped": len(asset["unmapped"]),
        "needs_review_cells": sum(c["status"] == CHECK for c in cells)}


def build_asset(scan, extract, site, date, doc):
    if not (site or "").strip():
        raise BuildError("사업장(회사) 이름이 없다 — --site로 준다(이름 없는 자산은 어느 사업장 것인지 모른다)")
    pages = scan["pages"]
    if not pages:
        raise BuildError("scan.json에 읽은 쪽이 없다")
    known = {(p["file"], p["page"]) for p in pages}
    model = {}
    for m in extract.get("pages", []):
        at = (m.get("file"), m.get("page"))
        if at not in known:
            raise BuildError(f"extract.json의 쪽이 scan.json에 없다: {at}")
        if at in model:
            raise BuildError(f"extract.json에 같은 쪽이 두 번: {at}")
        model[at] = m
    sha = {f["file"]: f["sha256"] for f in scan["files"]}
    asset = {"schema_version": 1, "generated_at": date, "site": {"name": site.strip(), "source_folder": scan["site_root"]}, "counts": {},
             "drawings": [], "equipment": [], "streams": [], "lines": [], "notes": [], "conflicts": [], "unmapped": [], "_notes_dropped": [], "_notes_reworded": []}
    instances = []
    for n, p in enumerate(pages, 1):
        did, m = f"d{n}", model.get((p["file"], p["page"]), {})
        where = f"{p['file']} {p['page']}쪽"
        specs, streams = model_page(m, where)
        here = {"drawing": did, "page": p["page"], "kind": "text"}
        d = {"id": did, "file": p["file"], "page": p["page"], "sha256": sha[p["file"]], "kind": p["kind"], "text_layer": p["text_layer"],
             "image_checked": m.get("image_checked") is True}
        for f in TITLE_FIELDS:
            x, y = p["title"].get(f), m.get("title", {}).get(f)
            cell = text_cell(x["raw"], {**here, "bbox": x["bbox"]}, None, x.get("suspect")) if x else empty_cell(here)
            if f == "dwg_no" and cell["value"]:
                cell["value"] = re.sub(r"\s*-\s*", "-", cell["value"])
            if y and is_empty(cell):
                cell = text_cell(str(y), {**here, "kind": "model"})
            elif y and squash(y) != squash(cell["raw"]):
                cell, clash = merge_cells([cell, text_cell(str(y), {**here, "kind": "model"})])
                asset["conflicts"].append({"kind": "값 불일치", "subject": where, "field": f, "_cells": [cell],
                                           "values": [{"raw": c["raw"], "source": c["source"]} for c in clash]})
            d[f] = cell
        if d["company"]["value"] and squash(d["company"]["value"]) != squash(site):
            d["company"]["note"] = "사업장 이름과 다르다(제작사ㆍ고객사일 수 있다)"
        asset["drawings"].append(d)
        for spec in p["equipment"]:
            instances += spec_to_instance(spec, did, p["page"], "text")
        for spec in specs:
            instances += spec_to_instance(spec, did, p["page"], "model")
        numbers, texts = Counter(), {}
        for s, kind in [*((s, "text") for s in p["streams"]), *((s, "model") for s in streams)]:
            one = stream_of(s, did, p["page"], kind)
            if kind == "model" and one["no"] in texts:  # 글자로 읽은 흐름의 빈칸을 채우거나, 다르게 읽었으면 충돌로
                merge_stream(texts[one["no"]], one, f"{where} 흐름 {one['no']}", asset["conflicts"])
                continue
            if kind == "text":
                texts.setdefault(one["no"], one)
            numbers[one["no"]] += 1
            one["key"] = str(one["no"]) if numbers[one["no"]] == 1 else f"{one['no']}@{numbers[one['no']]}"
            one["_label_x0"] = s.get("label_x0")
            asset["streams"].append(one)
        for x in p["lines"]:
            cell = text_cell(x["raw"], {**here, "bbox": x["bbox"]}, None, x.get("suspect"))
            cell["value"] = re.sub(r"\s", "", x["size"]) if "/" not in x["size"] else x["size"]
            asset["lines"].append({"drawing": did, "size_raw": x["size"], **({"line_no_raw": x["line_no"]} if x.get("line_no") else {}), "size": cell})
        for t in m.get("lines", []):
            asset["lines"].append({"drawing": did, "size_raw": str(t), "size": text_cell(str(t), {**here, "kind": "model"})})
        for x in p["notes"]:
            asset["notes"].append({"drawing": did, "text": text_cell(x["raw"], {**here, "bbox": x["bbox"]}, None, x.get("suspect"))})
        keep, dropped, reworded = sort_model_notes(p, m.get("notes", []))
        asset["_notes_dropped"] += [f"{where}: {t}" for t in dropped]
        asset["_notes_reworded"] += [f"{where}: {t}" for t in reworded]
        for t in keep:
            asset["notes"].append({"drawing": did, "text": text_cell(t, {**here, "kind": "model"})})
        done = set(m.get("unmapped_done", []))
        if bad := done - {u["id"] for u in p["unmapped"]}:
            raise BuildError(f"extract.json {where}의 unmapped_done에 없는 번호: {', '.join(sorted(bad))}")
        asset["unmapped"] += [{"drawing": did, "id": u["id"], "why": u["why"], "raw": u["raw"]} for u in p["unmapped"] if u["id"] not in done]
    asset["equipment"] = merge_equipment(instances, asset["conflicts"])
    for e in asset["equipment"]:
        e["key"] = e.pop("_key")
    check_geometry(asset["equipment"])
    check_copies(asset["equipment"], asset["conflicts"])
    fill_substances(asset["equipment"], asset["streams"])
    key_of = {id(c): k for k, c, *_ in iter_cells(asset)}
    for c in asset["conflicts"]:
        c["keys"] = [key_of[id(x)] for x in c.pop("_cells")]
    result = apply_overrides(asset, doc)
    if problems := check_asset(asset):
        raise BuildError("자산 검사 실패:\n  " + "\n  ".join(problems))
    asset["counts"] = {**count_up(asset, pages), "overrides_applied": len(result[0])}
    return asset, result


def strip_private(o):
    if isinstance(o, dict):
        return {k: strip_private(v) for k, v in o.items() if not k.startswith("_")}
    return [strip_private(v) for v in o] if isinstance(o, list) else o


# ── 파일 ──

def load_json(path, what):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BuildError(f"{what}을(를) 읽지 못했다: {path} — {e}") from e


def write_atomic(path, text):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def load_overrides(folder, site):
    path = Path(folder) / OVERRIDES
    if not path.exists():
        return {"schema_version": 1, "site": {"name": site}, "overrides": []}
    doc = load_json(path, "보정 기록")
    if doc.get("site", {}).get("name") != site:
        raise BuildError(f"보정 기록의 사업장이 다르다: {doc.get('site', {}).get('name')!r} ↔ {site!r}")
    return doc


def origin_cell(cell):
    """보정이 얹히기 전의 추출값."""
    return cell.get("overridden_from") or snapshot(cell)


def already_applied(doc, key, value, reason, seen, cells):
    """검토표의 이 판정이 이미 기록된 것인가. seen = 검토표를 만들 때 기록돼 있던 건수.

    - 검토표를 만든 뒤에 같은 판정이 기록됐으면 반영된 것이다. 그 뒤 대화로 바뀌었어도 검토표의 옛 값으로 되돌리지 않는다
    - 검토표를 만들기 전의 판정은 그때 유효했고(검토표에 미리 적혀 있다) 지금 도면 값에도 맞을 때만 — 도면이 바뀌어 다시 물은 칸에
      같은 답을 적은 것은 새 판정이다
    """
    mine = [(i, o) for i, o in enumerate(doc["overrides"]) if o["key"] == key]
    later = [o for i, o in mine if i >= seen and o["via"] == "excel"]
    if later:
        return later[-1]["raw"] == value and (later[-1].get("reason") or "") == reason
    before = [o for i, o in mine if i < seen]
    if not before or key not in cells:
        return False
    last = before[-1]
    return last["raw"] == value and (last.get("reason") or "") == reason and last["from"] == origin_cell(cells[key])


def unapplied_rows(folder, doc):
    """검토표에 적혀 있는데 보정 기록에 없는 판정(이유만 적힌 것 포함)."""
    from review_sheet import read_review

    path = Path(folder) / REVIEW
    if not path.exists():
        return []
    sheet = read_review(path)
    old = Path(folder) / ASSET
    cells = {k: c for k, c, *_ in iter_cells(load_json(old, "이전 자산"))} if old.exists() else {}
    out = []
    for r in sheet["rows"]:
        if not r["value"] and not r["reason"]:
            continue
        if not all(already_applied(doc, k, r["value"], r["reason"], sheet["seen"], cells) for k in r["keys"]):
            out.append(r)
    return out


def changed_drawings(folder, asset, doc):
    path = Path(folder) / ASSET
    if not path.exists():
        return [], []
    old = {d["file"]: d["sha256"] for d in load_json(path, "이전 자산")["drawings"]}
    changed = list(dict.fromkeys(d["file"] for d in asset["drawings"] if d["file"] in old and old[d["file"]] != d["sha256"]))
    ids = {d["id"] for d in asset["drawings"] if d["file"] in changed}
    cells = {k: c for k, c, *_ in iter_cells(asset)}
    hit = [k for k in active_overrides(doc) if any(f"|{f}#" in k for f in changed)
           or k in cells and ({cells[k]["source"]["drawing"], *(o["drawing"] for o in cells[k].get("other_sources", []))} & ids)]
    return changed, hit


def listing(title, items, limit=20):
    out = [title] + [f"  - {x}" for x in items[:limit]]
    return out + ([f"  … 전체 {len(items)}건 중 {limit}건만 보였다"] if len(items) > limit else [])


def load_extracts(paths):
    """extract.json 여럿 → 하나. 같은 쪽이 두 파일에 있으면 어느 쪽을 쓸지 고르지 않고 거부한다."""
    pages, seen, dup = [], {}, []
    for path in paths:
        for m in load_json(path, "extract.json").get("pages", []):
            at = (m.get("file"), m.get("page"))
            if at in seen and seen[at] != path:
                dup.append(f"{at[0]} {at[1]}쪽 — {Path(seen[at]).name}, {Path(path).name}")
            seen.setdefault(at, path)
            pages.append(m)
    if dup:
        raise BuildError("\n".join(listing(f"그림 확인 결과의 두 파일에 같은 쪽이 {len(dup)}개 있다 — 한쪽에서 지운다(아무것도 만들지 않았다)", dup)))
    return {"pages": pages}


def build_command(scan_path, extract_path, site, date, folder, xlsx):
    paths = list(extract_path) if isinstance(extract_path, (list, tuple)) else [extract_path]
    scan, extract = load_json(scan_path, "scan.json"), load_extracts(paths)
    if not (site or "").strip():
        raise BuildError("사업장(회사) 이름이 없다 — --site로 준다")
    doc = load_overrides(folder, site.strip())
    pending = unapplied_rows(folder, doc)
    if pending and xlsx:
        raise BuildError("\n".join(listing(f"검토표에 아직 반영하지 않은 판정이 {len(pending)}행 있다 — 먼저 apply로 반영한다(검토표를 덮어쓰지 않았다). "
                                           "apply 뒤에도 남는 행은 해석하지 못했거나 이유만 적혔거나 없어진 칸이다 — 고쳐 적거나 지운다",
                                           [f"{r['row']}행 {r['target']}: {r['value'] or '(값 없이 이유만)'}" for r in pending])))
    asset, (applied, stale, orphan) = build_asset(scan, extract, site, date, doc)
    changed, hit = changed_drawings(folder, asset, doc)
    Path(folder).mkdir(parents=True, exist_ok=True)
    if xlsx:
        from review_sheet import write_review

        tmp = Path(folder) / (REVIEW + ".tmp.xlsx")
        rows = write_review(asset, scan, Path(scan_path).parent, tmp, len(doc["overrides"]))
        try:
            os.replace(tmp, Path(folder) / REVIEW)
        except PermissionError as e:
            tmp.unlink()
            raise BuildError(f"검토표가 열려 있어 바꿀 수 없다 — 엑셀을 닫고 다시 한다({REVIEW})") from e
    write_atomic(Path(folder) / ASSET, json.dumps(strip_private(asset), ensure_ascii=False, indent=1) + "\n")

    c = asset["counts"]
    d, e = c["drawings"], c["equipment"]
    out = [f"도면 {d['total']}장(PFD {d['PFD']} / P&ID {d['PID']} / 기타 {d['기타']} · 글자 없음 {d['text_layer_none']} / 부분 {d['text_layer_partial']})"
           f" · 설비 {e['total']}대(확정 {e[OK]} / 확인필요 {e[CHECK]} / 자료없음 {e[NONE]}) · 흐름 {c['streams']} · 배관 표기 {c['lines']} · 메모 {c['notes']}"
           f" · 충돌 {sum(c['conflicts'].values())}({', '.join(f'{k} {v}' for k, v in c['conflicts'].items()) or '없음'}) · unmapped 남음 {c['unmapped']}",
           f"그림 확인 {d['image_checked']}/{d['total']}쪽 · 확인필요 {c['needs_review_cells']}칸" + (f" = 검토표 {rows}행" if xlsx else "")
           + f" · 사람 판정 반영 {len(applied)}건 · 메모로 올리지 않은 이름표ㆍ번호 {c['labels_not_listed']}개(원문은 scan.json)"]
    name = {x["id"]: f"{x['file']} {x['page']}쪽" for x in asset["drawings"]}
    if len(paths) > 1:
        out.append(f"그림 확인 결과 파일 {len(paths)}개를 합쳤다")
    if errors := [f"{f['file']} — {f['error']}" for f in scan["files"] if "error" in f]:
        out += listing(f"⚠ 읽지 못한 PDF {len(errors)}개(자산에 없다)", errors)
    if asset["unmapped"]:
        out += listing(f"⚠ 알아보지 못하고 남은 것 {len(asset['unmapped'])}건", [f"{name[u['drawing']]} {u['id']}: {u['why']}" for u in asset["unmapped"]], 1000)
    if asset["_notes_dropped"]:
        out.append(f"글자로 이미 읽은 메모 {len(asset['_notes_dropped'])}건은 다시 넣지 않았다")
    if asset["_notes_reworded"]:
        out += listing(f"⚠ 이미 읽은 글을 풀어 쓴 듯한 메모 {len(asset['_notes_reworded'])}건 — 새로 본 글이 없으면 extract.json에서 지우고 다시 build한다",
                       asset["_notes_reworded"])
    if unseen := [name[x["id"]] for x in asset["drawings"] if not x["image_checked"]]:
        out += listing(f"⚠ 그림을 확인하지 않은 쪽 {len(unseen)}쪽(선으로 그린 글자를 놓쳤을 수 있다)", unseen, 1000)
    if changed:
        out += listing(f"⚠ 도면 {len(changed)}장 바뀜 — 걸린 사람 판정 {len(hit)}건", [*changed, *hit])
    if stale:
        out += listing(f"⚠ 도면 값이 달라져 얹지 않은 판정 {len(stale)}건(다시 확인)", [o["key"] for o in stale])
    if orphan:
        out += listing(f"⚠ 가리키는 칸이 없어진 판정 {len(orphan)}건(기록에는 남아 있다)", [f"{o['key']} = {o['raw']}" for o in orphan])
    if pending:
        out.append(f"⚠ 검토표에 반영하지 않은 판정 {len(pending)}행 — apply를 먼저 돌린다")
    return "\n".join(out)


# ── 사람 판정 ──

NUMERIC = {"capacity_m3", "charge_kg", "op_press_mpa", "design_press_mpa", "op_temp_c", "design_temp_c", "conc", "flow", "temp", "press", "volume", "amount"}


def parse_human(text, field, cell):
    """사람이 적은 글 → 보정 기록의 to. 해석하지 못하면 None(반영하지 않고 돌려준다)."""
    text = text.strip()
    no_unit = field in ("flow", "amount") and "unit_ambiguous" in codes(cell)
    if squash(text) in ("맞음", "도면값맞음"):
        if no_unit:
            return None  # 단위를 몰라서 묻는 칸이다
        if cell["value"] is not None:
            return {k: cell[k] for k in ("value", "value_max", "qualifier", "unit") if cell.get(k) is not None}
        if "word" in codes(cell):  # 'ATM 그대로 둔다' — 원문이 곧 값이다
            return {"value": cell["raw"]}
        if codes(cell) and set(codes(cell)) <= {"model", "garbled"}:  # 동력ㆍ유량이 적힌 용량 칸을 제대로 읽었다는 확인
            return {"value": None}
        return None  # 충돌ㆍ후보처럼 무엇이 맞는지 모르는 칸
    if field not in NUMERIC:
        return {"value": text}
    if WORD_RE.match(text):
        return {"value": text}
    unit = cell.get("unit")
    if field == "capacity_m3":
        kind, parts, why, *_ = parse_capacity(text if re.search(r"[A-Za-z³㎥ℓ]", text) else text + "m3")
        ok = kind == "부피"
    elif field == "charge_kg":
        *_, parts, why = parse_capacity(text if "kg" in text.lower() else re.sub(rf"^({_N})", r"\1kg", text))
        ok = parts is not None
    elif field in ("op_press_mpa", "design_press_mpa", "press"):
        parts, why = parse_pressure(text, "(MPa)")
        why = [w for w in why if w != "gauge"]
        ok = True
    elif field == "volume":
        parts, why = parse_volume(text, "(m3)")
        ok = True
    elif field in ("op_temp_c", "design_temp_c", "temp"):
        parts, why = parse_temp(text)
        ok = True
    elif field == "conc":
        parts, why = parse_conc(text)
        ok = True
    else:
        parts, why = parse_amount(text, unit)
        ok = True
    if not ok or parts["value"] is None or set(why) - {"range"} or no_unit and "unit" not in parts:
        return None
    return {k: v for k, v in parts.items() if k in ("value", "value_max", "unit")}


def apply_command(folder, chat_path, at):
    folder = Path(folder)
    asset = load_json(folder / ASSET, "자산")
    site = asset["site"]["name"]
    doc = load_overrides(folder, site)
    if chat_path:
        via, rows = "chat", [{"row": None, "target": r.get("key", "?"), "keys": [r.get("key")], "value": "" if r.get("value") is None else str(r["value"]).strip(),
                              "reason": str(r.get("reason") or "").strip()} for r in load_json(chat_path, "대화 판정")]
    else:
        from review_sheet import read_review

        sheet = read_review(folder / REVIEW)
        if sheet["site"] != site:
            raise BuildError(f"다른 사업장의 검토표다: {sheet['site']!r} ↔ 자산 {site!r} — 하나도 반영하지 않았다")
        via, rows, seen = "excel", sheet["rows"], sheet["seen"]
    info = {k: (c, f) for k, c, _, _, f in iter_cells(asset)}
    cells = {k: c for k, (c, _) in info.items()}
    new, unread, only_reason, missing = [], [], [], []
    for r in rows:
        who = (f"{r['row']}행 " if r["row"] else "") + r["target"].replace("\n", " ")
        if not r["value"]:
            if r["reason"]:
                only_reason.append(f"{who}: {r['reason']}")
            continue
        found = [k for k in r["keys"] if k in info]
        missing += [f"{who}: {k}" for k in r["keys"] if k not in info]
        raws = {(info[k][0].get("overridden_from") or info[k][0])["raw"] for k in found}
        if len(raws) > 1 and squash(r["value"]) not in ("맞음", "도면값맞음"):
            unread.append(f"{who}: '{r['value']}' — 원문이 서로 다른 칸을 묶은 행에는 '맞음'만 적는다(한 칸만 고치려면 대화로)")
            continue
        row_new = []
        for key in found:
            cell, field = info[key]
            if via == "excel" and already_applied(doc, key, r["value"], r["reason"], seen, cells):
                continue
            # 보정이 얹힌 칸이면 원래 추출값을 from으로 둔다
            origin = cell.get("overridden_from")
            base = {**origin, "review": [{"code": "word"}] if origin["value"] is None and WORD_RE.match(origin["raw"]) else []} if origin else cell
            to = parse_human(r["value"], field, base)
            if to is None:  # 한 칸이라도 못 읽으면 그 행은 하나도 반영하지 않는다(일부만 반영된 채 남지 않게)
                unread.append(f"{who}: '{r['value']}'")
                row_new = []
                break
            row_new.append({"key": key, "from": origin or snapshot(cell), "to": to, "raw": r["value"], **({"reason": r["reason"]} if r["reason"] else {}),
                            "via": via, "at": at})
        new += row_new
    start = len(doc["overrides"])
    for i, o in enumerate(new):
        for old in doc["overrides"]:
            if old["key"] == o["key"] and "superseded_by" not in old:
                old["superseded_by"] = start + i  # overrides 목록 안 위치
        doc["overrides"].append(o)
    if new:
        write_atomic(folder / OVERRIDES, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    same = sum(all(o["to"].get(k) == o["from"].get(k) for k in ("value", "value_max")) or o["to"]["value"] == o["from"]["raw"] for o in new)
    out = [f"반영 {len(new)}건(값 변경 {len(new) - same} / 확인만 {same}) · 해석 불가 {len(unread)}건 · 값 없이 이유만 {len(only_reason)}건 · 키 없음 {len(missing)}건"]
    if unread:
        out += listing("해석하지 못해 반영하지 않은 판정(숫자 또는 '맞음'으로 고쳐 적는다)", unread, 1000)
    if only_reason:
        out += listing("값 없이 이유만 적힌 행(값을 적으면 반영한다)", only_reason, 1000)
    if missing:
        out += listing("자산에 없는 칸(다른 판의 검토표)", missing, 1000)
    reasons = {}
    for o in new:
        if o.get("reason"):
            reasons.setdefault((o["raw"], o["reason"]), []).append(o["key"])
    if reasons:
        out += listing("규칙 후보(이유가 적힌 판정) — 일반 규칙으로 삼을지는 사용자가 정한다",
                       [f"{value} ← {why} · {', '.join(keys)}" for (value, why), keys in reasons.items()], 1000)
    return "\n".join(out)


# ── 요약본 ──

def summary_command(folder, out_path):
    folder, out_path = Path(folder), Path(out_path)
    if folder.resolve() in out_path.resolve().parents:
        raise BuildError("요약본은 작업 폴더에 쓴다 — FindChem 폴더에 두지 않는다(자산과 원본이 둘이 된다)")
    asset = load_json(folder / ASSET, "자산")

    def v(c):
        return {"value": c["value"], **{k: c[k] for k in ("value_max", "qualifier", "unit", "candidates") if c.get(k) is not None}, "status": c["status"]}

    sizes = {}
    for x in asset["lines"]:
        sizes.setdefault(x["drawing"], []).append(x["size"]["value"])
    result = {
        "schema_version": 1, "asset_generated_at": asset["generated_at"], "overrides_applied": asset["counts"]["overrides_applied"],
        "needs_review_cells": asset["counts"]["needs_review_cells"],
        "drawings": [{"id": d["id"], "kind": d["kind"], "dwg_no": v(d["dwg_no"]), "process": v(d["process"]), "line_sizes": sorted(set(sizes.get(d["id"], [])))}
                     for d in asset["drawings"]],
        "equipment": [{"tag": e["tag"], "name": v(e["name"]), "type": v(e["type"]), "capa_kind": e["capa_kind"], "capacity_m3": v(e["capacity_m3"]),
                       **({"charge_kg": v(e["charge_kg"])} if not is_empty(e["charge_kg"]) else {}),
                       **{f: v(e[f]) for f in ("op_press_mpa", "design_press_mpa", "op_temp_c", "design_temp_c")},
                       "substances": [v(c) for c in e["substances"]], "flags": e["flags"], "drawings": e["drawings"]} for e in asset["equipment"]],
        "streams": [{"drawing": s["drawing"], "no": s["no"], "phase_operating": v(s["phase_operating"]), "phase_a004": s["phase_a004"],
                     "substances": [{"name": v(x["name"]), "amount": v(x["amount"])} for x in s["substances"]],
                     **{f: v(s[f]) for f in ("conc", "flow", "temp", "press")},
                     **({"volume": v(s["volume"])} if "volume" in s and not is_empty(s["volume"]) else {})} for s in asset["streams"]]}
    data = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    out_path.write_text(data, encoding="utf-8")
    return (f"요약본 {len(data.encode('utf-8')):,}바이트 · 도면 {len(result['drawings'])} · 설비 {len(result['equipment'])} · 흐름 {len(result['streams'])}"
            f" · 반영된 사람 판정 {result['overrides_applied']}건 · 남은 확인필요 {result['needs_review_cells']}칸 → {out_path}")


def main(argv):
    opts, rest, i = {}, [], 1
    while i < len(argv):
        if argv[i] == "--xlsx":
            opts["xlsx"] = True
        elif argv[i].startswith("--"):
            if i + 1 >= len(argv):
                print(__doc__, file=sys.stderr)
                return 2
            opts[argv[i][2:]] = argv[i + 1]
            i += 1
        else:
            rest.append(argv[i])
        i += 1
    cmd = argv[0] if argv else ""
    try:
        if cmd == "build" and len(rest) >= 2 and "dir" in opts and "date" in opts and set(opts) <= {"site", "date", "dir", "xlsx"}:
            print(build_command(rest[0], rest[1:], opts.get("site", ""), opts["date"], opts["dir"], opts.get("xlsx", False)))
            return 0
        if cmd == "apply" and not rest and "dir" in opts and set(opts) <= {"dir", "chat", "at"}:
            print(apply_command(opts["dir"], opts.get("chat"), opts.get("at") or datetime.datetime.now().isoformat(timespec="seconds")))
            return 0
        if cmd == "summary" and not rest and set(opts) == {"dir", "out"}:
            print(summary_command(opts["dir"], opts["out"]))
            return 0
    except BuildError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.modules["build_asset"] = sys.modules["__main__"]  # review_sheet가 같은 BuildError를 쓰게(따로 불러오면 오류를 못 잡는다)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
