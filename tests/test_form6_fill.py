"""A-010 3단계 (c) form6-fill 스킬 스크립트 — 고정 입력(성분표) + 실제 build_form6_rows 코드로 만든 고정 응답으로 돈다.

고정 응답 tests/fixtures/form6_fill/rows.json은 lib/form6/form6_rows.dart의 buildForm6Rows를 실제 번들ㆍ생성물로 돌린 결과다
(손으로 쓰지 않았다 — 도구가 바뀌면 같은 방법으로 다시 만든다). 성분표는 A-009 10msds 추출본 + 성상 + 경우 맞추기용 제품 하나.
"""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "agent_skills" / "form6-fill" / "scripts" / "form6_fill.py"
FIX = ROOT / "tests" / "fixtures" / "form6_fill"
sys.path.insert(0, str(SCRIPT.parent))

import form6_fill as ff  # noqa: E402


@pytest.fixture
def extract():
    return json.loads((FIX / "extract.json").read_text(encoding="utf-8"))


@pytest.fixture
def resp():
    return json.loads((FIX / "rows.json").read_text(encoding="utf-8"))


def run_cli(*args):
    # Windows 자식 프로세스의 stderr 기본 인코딩 cp949 — utf-8로 읽는다
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def review_of(review, kind):
    return [r for r in review if r["구분"] == kind]


# ── components 펼치기 ──

def test_items_key_is_product_and_component_order(extract):
    items = ff.items_of(extract)["items"]
    assert [i["key"] for i in items[:4]] == ["1-1", "1-2", "1-3", "2-1"]
    assert "3-1" not in {i["key"] for i in items}  # CAS 없는 성분은 보내지 않는다
    assert next(i for i in items if i["key"] == "3-2") == {"key": "3-2", "cas": "101-68-8", "content": "30~40", "state": "액체"}
    assert next(i for i in items if i["key"] == "1-3")["decision"] == "함량미만"
    assert len(items) == 20
    assert all("product" not in i and "name" not in i for i in items)  # 제품명ㆍ성분명은 서버로 안 간다


def test_no_cas_component_is_reviewed_not_dropped(extract, resp):
    _, review, s = ff.build(extract, resp)
    no_cas = [r for r in review_of(review, "제외") if r["내용"] == "CAS 미기재 — 공급사 확인"]
    assert [(r["key"], r["제품"], r["성분"]) for r in no_cas] == [
        ("3-1", "MDI(CRUDE)LVPRANATE M-20S", "영업비밀"), ("6-2", "염화벤죠일(Benezoyl Chloride)", "물")]
    assert s["excluded"]["CAS 미기재"] == 2


def test_over_cap_is_refused(extract):
    one = {"products": [{"product": "p", "state": "액체", "components": [{"name": "x", "cas": "108-88-3", "content": "1"}] * 200}]}
    assert len(ff.items_of(one)["items"]) == 200
    one["products"][0]["components"].append({"name": "x", "cas": "108-88-3", "content": "1"})
    with pytest.raises(ff.FillError, match="201개"):
        ff.items_of(one)


# ── 응답 대조 ──

def test_mismatched_response_is_refused(extract, resp, tmp_path):
    short = copy.deepcopy(resp)
    short["components"].pop()
    with pytest.raises(ff.FillError, match="개수"):
        ff.build(extract, short)
    swapped = copy.deepcopy(resp)
    swapped["components"][1], swapped["components"][2] = swapped["components"][2], swapped["components"][1]
    with pytest.raises(ff.FillError, match="2번째 성분의 key가 다르다: 보낸 '1-2', 응답 '1-3'"):
        ff.build(extract, swapped)

    bad = tmp_path / "rows.json"
    bad.write_text(json.dumps(short, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out.xlsx"
    r = run_cli("fill", FIX / "extract.json", bad, "--xlsx", out)
    assert r.returncode == 1 and "개수" in r.stderr
    assert not out.exists()


def test_tool_error_text_is_refused(extract):
    with pytest.raises(ff.FillError, match="그대로 저장"):
        ff.build(extract, {"error": "x"})


# ── 칸 값 ──

def row_values(extract, resp, no):
    forms, _, _ = ff.build(extract, resp)
    return forms[no - 1]


def test_number_cells(extract, resp):
    v, _, _ = row_values(extract, resp, 3)  # 사이클로헥사논: 비중ㆍ폭발한계ㆍ증기압(20℃) 모두 순수 숫자
    assert (v[7], v[8], v[9], v[14]) == (0.95, 1.1, 9.4, 3.75)
    v, _, _ = row_values(extract, resp, 2)  # MDI: 폭발한계 '해당없음', 증기압 25℃ 병기 — 지수 표기 없이
    assert (v[8], v[14]) == ("해당없음", "0.000005 (25℃)")
    v, _, _ = row_values(extract, resp, 1)
    assert (v[7], v[8], v[14]) == (1.18, "", "0.006076 (25℃)")


def test_cells_copied_from_tool(extract, resp):
    v, _, _ = row_values(extract, resp, 7)  # 아크릴로니트릴
    assert v[:7] == [7, "아크릴로니트릴(아크릴로나이트릴)", "사고대비, 급성, 만성", "107-13-1", "사고대비물질 24번", "액체", "99.5"]
    assert (v[12], v[13], v[15]) == ("ERPG-2 35 ppm", "2 ppm", "무")
    assert v[10].split("\n")[0] == "피부 과민성" and v[11].split("\n")[0] == "1 (H317)"
    v, _, _ = row_values(extract, resp, 9)  # TDI 0.2~1.5: 충족 = 급성, 전체도 급성
    assert (v[2], v[6]) == ("급성", "0.2~1.5")


def test_material_class_shows_all_when_differs():
    row = {"no": 1, "cas": "x", "fields": {k: {"value": "", "status": "확정"} for k in ff.FIELD_LABEL}}
    row["fields"]["material_class"] = {"value": None, "status": "확인필요", "met": ["사고대비", "만성"], "all": ["사고대비", "급성", "만성"]}
    row["fields"]["toxicity"] = {"value": None, "status": "확인필요", "candidates": []}
    values, yellow, _ = ff.form_row(row)
    assert values[2] == "사고대비, 만성 (전체 분류: 사고대비, 급성, 만성)"
    assert 2 in yellow


def test_yellow_cells(extract, resp):
    _, yellow, notes = row_values(extract, resp, 2)  # MDI: 물질구분ㆍ물질상태(상수 고체)ㆍ함량(pending 11-1)ㆍ독성 항목ㆍ구분
    assert yellow == {2, 5, 6, 10, 11}
    assert "11-1" in notes[6]
    _, yellow, _ = row_values(extract, resp, 3)  # 사이클로헥사논: 고르지 않은 두 칸만
    assert yellow == {2, 10, 11}
    _, yellow, _ = row_values(extract, resp, 1)  # 폭발한계 자료없음ㆍ위험노출수준 확인필요
    assert {8, 9, 12} <= yellow


# ── 검토사항ㆍ요약 ──

def test_review_sheet_items(extract, resp):
    _, review, _ = ff.build(extract, resp)
    mid = review_of(review, "판정 메모(대상)")
    assert [(r["key"], r["연번"]) for r in mid] == [("11-3", 9)] and mid[0]["내용"].startswith("중간값 0.85%")
    unknown = review_of(review, "불명")
    assert [(r["key"], r["연번"]) for r in unknown] == [("11-1", 2), ("11-4", "")]
    assert "pending_rows" in unknown[1]["내용"]
    assert len(review_of(review, "행 보류(pending_rows)")) == 1
    user = review_of(review, "사용자 판정")
    assert user[0]["key"] == "1-3" and "공급사 회신" in user[0]["내용"] and "자동 판정은 불명" in user[0]["내용"]
    ex = {(r["key"], r["제품"], r["내용"]) for r in review_of(review, "제외")}
    assert ("9-1", "TEA(TRIETHANOLAMINE)", "별표 2ㆍ3 미해당") in ex
    assert ("11-2", "시험용 혼합물(실물 아님 — 경우 맞추기용)", "함량미만") in ex
    assert any(k == "11-5" and c.startswith("CAS 오류: CAS 형식") for k, _, c in ex)
    notice = review_of(review, "출처 고지")
    assert notice[0]["내용"].startswith(resp["aiha_notice"]) and "AIHA ERPG®" in notice[0]["내용"]


def test_summary_line_first(extract, resp):
    forms, review, s = ff.build(extract, resp)
    first = ff.markdown(forms, review, s).splitlines()[0]
    assert first == ("행 9 · 제외 11(별표 2ㆍ3 미해당 6, 함량미만 2, CAS 오류 1, CAS 미기재 2)"
                     " · 중간값 메모 1 · 불명 2 · 확인필요 칸 40")


# ── 엑셀 ──

def test_xlsx(extract, resp, tmp_path):
    from openpyxl import load_workbook

    out = tmp_path / "out.xlsx"
    r = run_cli("fill", FIX / "extract.json", FIX / "rows.json", "--xlsx", out)
    assert r.returncode == 0, r.stderr
    wb = load_workbook(out)
    ws = wb["별지6"]
    assert ws.max_column == 16
    assert [ws.cell(1, c).value for c in (1, 9, 11, 16)] == ["연번", "폭발한계(%)", "독성구분", "부식성\n(유, 무)"]
    assert [ws.cell(2, c).value for c in (9, 10, 11, 12)] == ["하한", "상한", "항목", "구분"]
    merged = {str(m) for m in ws.merged_cells.ranges}
    assert {"I1:J1", "K1:L1", "A1:A2", "P1:P2"} <= merged and len(merged) == 14
    assert ws.max_row == 2 + 9
    assert ws.cell(4, 8).value == 1.32 and isinstance(ws.cell(4, 8).value, float)  # MDI 비중 = 숫자 칸

    def yellow(row, col):
        return ws.cell(row, col).fill.fgColor.rgb.endswith(ff.YELLOW)

    assert yellow(4, 7) and ws.cell(4, 7).comment is not None  # MDI 함량: pending
    assert yellow(4, 6)  # 물질상태 확인필요
    assert not yellow(4, 8) and not yellow(4, 1)
    total_yellow = sum(yellow(r, c) for r in range(3, ws.max_row + 1) for c in range(1, 17))
    assert total_yellow == 40

    rs = wb["검토사항"]
    kinds = {rs.cell(r, 1).value for r in range(2, rs.max_row + 1)}
    assert {"판정 메모(대상)", "불명", "행 보류(pending_rows)", "사용자 판정", "제외", "확인 칸", "칸 공통", "출처 고지"} <= kinds
