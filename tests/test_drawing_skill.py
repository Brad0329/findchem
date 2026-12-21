"""A-011 drawing-extract 스킬 스크립트 — 합성 도면(tests/fixtures/drawing_skill/)으로 돈다. 실제 사업장 자료는 쓰지 않는다.

픽스처 PDF는 make_fixtures.py가 만든 것을 커밋해 둔다(reportlab은 만들 때만 필요). 수용 기준 = docs/REQUIREMENTS_AGENT.md A-011.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "agent_skills" / "drawing-extract" / "scripts"
FIX = ROOT / "tests" / "fixtures" / "drawing_skill"
SITE = "가나화학 주식회사"
sys.path.insert(0, str(SCRIPTS))

import build_asset as ba  # noqa: E402
import review_sheet as rs  # noqa: E402
import scan_drawings as sd  # noqa: E402


@pytest.fixture(scope="session")
def scan_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("scan")
    sd.scan(FIX / "site", [FIX / "site"], out)
    return out


@pytest.fixture(scope="session")
def scan(scan_dir):
    return json.loads((scan_dir / "scan.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def extract():
    return json.loads((FIX / "extract.json").read_text(encoding="utf-8"))


def no_overrides():
    return {"schema_version": 1, "site": {"name": SITE}, "overrides": []}


@pytest.fixture
def asset(scan, extract):
    return ba.build_asset(copy.deepcopy(scan), extract, SITE, "2026-12-19", no_overrides())[0]


def page(scan, file, no):
    return next(p for p in scan["pages"] if p["file"].endswith(file) and p["page"] == no)


def eq(asset, key):
    return next(e for e in asset["equipment"] if e["key"] == key)


def stream(asset, dwg, no):
    did = next(d["id"] for d in asset["drawings"] if d["dwg_no"]["value"] == dwg)
    return next(s for s in asset["streams"] if s["drawing"] == did and s["no"] == no)


def codes(cell):
    return [r["code"] for r in cell.get("review", [])]


def run(*args):
    return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})


@pytest.fixture
def built(tmp_path, scan_dir):
    """검토표까지 만든 FindChem 폴더."""
    folder = tmp_path / "FindChem"
    ba.build_command(scan_dir / "scan.json", FIX / "extract.json", SITE, "2026-12-19", folder, True)
    return folder


def rebuild(folder, scan_dir, xlsx=True):
    return ba.build_command(scan_dir / "scan.json", FIX / "extract.json", SITE, "2026-12-19", folder, xlsx)


def read_asset(folder):
    return json.loads((folder / ba.ASSET).read_text(encoding="utf-8"))


def read_overrides(folder):
    return json.loads((folder / ba.OVERRIDES).read_text(encoding="utf-8"))["overrides"]


def judge(folder, target_part, label_part, value=None, reason=None, other_column=None):
    """검토표의 한 행에 판정을 적는다. 찾은 행의 칸 키를 돌려준다."""
    wb = load_workbook(folder / ba.REVIEW)
    ws = wb["확인필요"]
    for r in range(2, ws.max_row + 1):
        if target_part in str(ws.cell(r, rs.COL["대상"]).value) and label_part in str(ws.cell(r, rs.COL["도면 표기"]).value):
            if value is not None:
                ws.cell(r, rs.COL["사용자 확정 값"]).value = value
            if reason is not None:
                ws.cell(r, rs.COL["확정 이유(선택)"]).value = reason
            if other_column:
                ws.cell(r, rs.COL[other_column]).value = "999"
            keys = ws.cell(r, rs.COL["칸 키"]).value.split("\n")
            wb.save(folder / ba.REVIEW)
            return keys
    raise AssertionError(f"행이 없다: {target_part} {label_part}")


# ── scan ──

def test_text_layer_per_page(scan):
    assert [(p["file"], p["page"], p["text_layer"]) for p in scan["pages"]] == [
        ("PFD/pfd-100.pdf", 1, "full"), ("PFD/pfd-100.pdf", 2, "full"), ("PFD/pfd-100.pdf", 3, "full"), ("PID/pid-100.pdf", 1, "full"),
        ("PID/pid-200.pdf", 1, "partial"), ("PID/pid-200.pdf", 2, "none"), ("PID/pid-200.pdf", 3, "full")]


def test_spec_columns_by_position(scan):
    got = [(e["tag"]["raw"], e["name"]["raw"], {k: v["value"] for k, v in e["fields"].items()}) for e in page(scan, "pfd-100.pdf", 1)["equipment"]]
    trailer = {"size": "φ1800 x 5900H", "capa": "15m3", "material": "SS+STS316"}
    assert got == [("TR-101,102", "톨루엔 트레일러", trailer), ("TR-103", "톨루엔 트레일러", trailer),
                   ("SP- 104", "톨루엔 공급시설", {"size": "φ240 x 650H", "capa": "0.03m3", "material": "SS+STS316"}),
                   ("SP-105", "톨루엔 공급 용기", trailer),
                   ("AB- 101", "톨루엔 버퍼탱크", {"size": "φ350 x 600H", "capa": "50L", "material": "STS304"})]


def test_key_dialects_go_to_the_same_field(scan):
    specs = {e["tag"]["raw"]: e["fields"] for e in page(scan, "pid-100.pdf", 1)["equipment"]}
    label = {t: {k: v["label"] for k, v in f.items()} for t, f in specs.items()}
    assert label["AB-101"] == {"capa": "CAPACITY", "size": "SIZE(mm)", "op_dp": "OP/DP(Mpa)", "ot_dt": "OT/DT(℃)", "material": "MAT'L"}
    assert label["SP-104"]["capa"] == "CAPA ."
    assert {k: v["value"] for k, v in specs["CP-301 A/B"].items()} == {
        "type": "CENTRIFUGAL", "discharge_flow": "3.5m3/hr", "discharge_press": "0.25 MPa", "motor": "2.2 kw"}
    # 줄 있는 세로 표(콜론 없음, CAPA') / 자간을 벌린 글자ㆍDT/OT 역순ㆍ마지막 KEY 아래로 이어진 줄 / 옆 열과 붙은 KEY
    ruled = page(scan, "pfd-100.pdf", 3)["equipment"]
    assert [(e["tag"]["raw"], e["fields"]["type"]["value"], e["fields"]["capa"]["label"], e["fields"]["capa"]["value"]) for e in ruled] == [
        ("SP-601(A/B)", "염소 저장용기", "CAPA'", "50kg x 2ea")]
    last = {e["tag"]["raw"]: {k: v["value"] for k, v in e["fields"].items()} for e in page(scan, "pid-200.pdf", 3)["equipment"]}
    assert last["V-502"] == {"size": "1400x3000x1200H", "ot_dt": "85/60", "material": "IMPELLER(STS304) SHAFT(STS316)"}
    assert last["V-503"] == {"size": "1000x1000x1000H"}


def test_streams_from_text_and_grid_tables(scan):
    one = page(scan, "pfd-100.pdf", 1)["streams"]
    assert [s["no"] for s in one] == list("12345678")
    assert [s["cells"]["flow"]["raw"] for s in one] == ["12", "12", "9", "9", "5", "7", "4", "2"]
    assert {s["units"]["flow"] for s in one} == {"kg/min"}
    two = page(scan, "pfd-100.pdf", 2)["streams"]
    assert [[(x["name"], x["raw"]) for x in s["substances"]] for s in two] == [
        [("자일렌", "18.5"), ("부탄올", "-")], [("자일렌", "-"), ("부탄올", "4.2")], [("자일렌", "-"), ("부탄올", "2.5")]]
    assert [(s["cells"]["total"]["raw"], s["cells"]["temp"]["raw"], s["cells"]["press"]["raw"], s["units"]["total"]) for s in two] == [
        ("18.5", "30~65", "0.4 kgf/cm²", "kg/batch"), ("4.2", "25", "0.2MPa", "kg/batch"), ("~0.12", "AMB", "ATM", "kg/batch")]


def test_unrecognized_things_are_kept_in_unmapped(scan):
    got = {(p["file"][-11:], p["page"], u["why"], u["raw"]) for p in scan["pages"] for u in p["unmapped"]}
    assert got == {
        ("pfd-100.pdf", 2, "P-205 명세에서 모르는 항목", "LINING : PTFE"),
        ("pfd-100.pdf", 3, "태그 머리를 찾지 못한 명세", "사용시설\nTYPE 염소 반응시설\nCAPA' 0.5㎥\nSIZE\nMATERIAL STS316L+유리"),
        ("pid-200.pdf", 3, "태그 머리를 찾지 못한 명세", "드럼\nCAPA : 0.2㎥\nSIZE : φ570 x 900H"),
        ("pid-200.pdf", 3, "알아보지 못한 표", "공정명 | 투입 | 전해 | 세척\n황산 | 120 kg | - | -\n용수 | - | 2000 kg | 3000 kg\n온도 | 상온 | 85 ℃ | 상온")}


def test_title_block(scan):
    def title(*at):
        return {k: v and v["raw"] for k, v in page(scan, *at)["title"].items()}
    assert title("pfd-100.pdf", 1) == {"dwg_no": "PFD- 100", "title": "톨루엔 전체 도식도", "process": "톨루엔 사용공정", "company": "가나화학 주식회사",
                                       "date": "2025.03.02", "rev": "1"}
    assert title("pfd-100.pdf", 2)["date"] is None and title("pfd-100.pdf", 2)["rev"] is None


def test_pipe_sizes_keep_the_line_number(scan):
    assert [(x["size"], x.get("line_no"), x["raw"]) for x in page(scan, "pid-100.pdf", 1)["lines"]] == [
        ('1/2"', None, 'EP TUBE STS316L 1/2"'), ("25A", None, "TEFLON HOSE, 25A"), ("25A", "310-25A-TOL-A1B", "310-25A-TOL-A1B")]


def test_notes_and_stroke_drawn_text(scan, scan_dir):
    p = page(scan, "pfd-100.pdf", 1)
    assert [n["raw"] for n in p["notes"]] == ["SP-104 수위 70% 이하시 보충\n레벨 20% 시 공급 중단"]
    everything = json.dumps(p, ensure_ascii=False)
    assert "N2" not in everything  # 선으로 그린 글자는 글자 층에 없다 — 모델의 그림 확인이 필요한 이유
    for q in scan["pages"]:
        assert (scan_dir / q["image"]).stat().st_size > 1000


def test_overprinted_rotated_and_reversed_text(scan):
    p = page(scan, "pid-200.pdf", 3)
    assert p["equipment"][0]["name"]["raw"] == "세정 탱크"  # 두 번 찍혔지만 한 번
    notes = {n["raw"]: n.get("suspect") for n in p["notes"]}
    assert notes == {"세척조(W-901)": None, ")902-W(조기대": "reversed"}  # 세로 글자는 바로 읽고, 거꾸로 저장된 것은 원문 그대로 + 표시
    assert p["equipment"][0]["fields"]["material"]["suspect"] == "garbled"


def test_scan_counts_and_unreadable_files(scan):
    c = scan["counts"]
    assert c["pages"] == len(scan["pages"]) == sum(f.get("pages", 0) for f in scan["files"] if "error" not in f) == 7
    assert (c["files"], c["errors"], c["text_layer"]) == (5, 2, {"full": 5, "partial": 1, "none": 1})
    assert (c["equipment_columns"], c["streams"], c["unmapped"]) == (19, 12, 4)
    errors = {f["file"]: f["error"] for f in scan["files"] if "error" in f}
    assert set(errors) == {"PID/broken.pdf", "PID/locked.pdf"} and errors["PID/locked.pdf"] == "암호가 걸린 PDF" and errors["PID/broken.pdf"]


def test_scan_cli_succeeds_with_unreadable_files(tmp_path):
    r = run(SCRIPTS / "scan_drawings.py", FIX / "site", FIX / "site" / "PID", "--out", tmp_path)
    assert r.returncode == 0 and "읽지 못함 2" in r.stdout.splitlines()[0]
    assert run(SCRIPTS / "scan_drawings.py", FIX / "site", tmp_path / "없음", "--out", tmp_path).returncode == 1


def uploaded(tmp_path):
    """claude.ai가 올린 파일처럼 이름을 바꾼 사본 — 앞에 임의 글자, 한글ㆍ빈칸은 '_', '&'는 빠진다(2026-12-21 실측)."""
    up = tmp_path / "uploads"
    up.mkdir()
    names = {"468c3445-1._______PFD-100.pdf": ("PFD/pfd-100.pdf", "1. 촉매 반응 PFD-100.pdf"),
             "9da239c8-PID-200____.pdf": ("PID/pid-200.pdf", "P&ID-200 수정본.pdf")}
    for stored, (src, _) in names.items():
        shutil.copy(FIX / "site" / src, up / stored)
    return up, {k: v[1] for k, v in names.items()}


def test_original_names_replace_uploaded_names(tmp_path):
    up, names = uploaded(tmp_path)
    (tmp_path / "names.json").write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
    r = run(SCRIPTS / "scan_drawings.py", up, up, "--out", tmp_path / "w", "--names", tmp_path / "names.json")
    assert r.returncode == 0, r.stderr
    s = json.loads((tmp_path / "w" / "scan.json").read_text(encoding="utf-8"))
    assert sorted(f["file"] for f in s["files"]) == ["1. 촉매 반응 PFD-100.pdf", "P&ID-200 수정본.pdf"]
    assert {f["stored"] for f in s["files"]} == set(names)
    assert {p["file"] for p in s["pages"]} == set(names.values()) and {p["kind"] for p in s["pages"] if p["file"].startswith("P&ID")} == {"PID"}


@pytest.mark.parametrize("change, why", [
    (lambda n: dict(zip(n, reversed(list(n.values())))), "이름이 맞지 않는다"),  # 짝을 바꿔 지었다
    (lambda n: dict(list(n.items())[:1]), "원래 이름이 없는 파일"),
    (lambda n: {**n, "없는파일.pdf": "다른 도면.pdf"}, "읽을 파일에 없는 이름"),
    (lambda n: dict.fromkeys(n, "같은 이름.pdf"), "원래 이름이 겹친다"),
])
def test_wrong_name_table_is_refused(tmp_path, change, why):
    up, names = uploaded(tmp_path)
    with pytest.raises(sd.ScanError, match=why):
        sd.scan(up, [up], tmp_path / "w", change(names))
    assert not (tmp_path / "w" / "scan.json").exists()


def test_letter_spaced_text_is_joined_but_sentences_are_not():
    assert sd.compact("O T / D T ( ℃ ) : 8 5 / 11 0") == "OT/DT(℃):85/110" and sd.compact("M AT 'L : PP") == "MAT'L:PP"
    assert sd.compact("레벨 20% 시 공급 중단") == "레벨 20% 시 공급 중단" and sd.compact("SIZE : φ240 x 650H") == "SIZE : φ240 x 650H"


# ── 값 해석 ──

@pytest.mark.parametrize("raw", ["0.05m3", "0.05 m³", "0.05M3", "0.05 ㎥", "50L"])
def test_capacity_units(raw):
    kind, parts, why, charge, _ = ba.parse_capacity(raw)
    assert (kind, parts["value"], parts["unit"], why, charge) == ("부피", 0.05, "m3", [], None)
    assert parts.get("factor") == (0.001 if raw == "50L" else None)


def test_capacity_variants():
    kind, parts, _, charge, why = ba.parse_capacity("50kg x 2")
    assert (kind, parts["value"], charge["value"], why) == ("질량", None, {"each": 50, "count": 2, "total": 100}, [])
    assert ba.parse_capacity("1.5m³(튜브0.01m³)")[1:3] == ({"value": 1.5, "unit": "m3"}, ["two_values"])
    for raw, want in (("15HP", "동력"), ("0.5㎥/h", "유량")):
        kind, parts, why, charge, _ = ba.parse_capacity(raw)
        assert (kind, parts["value"], why, charge) == (want, None, [], None)


def test_temperature_and_pressure():
    assert ba.parse_temp("30~65") == ({"value": 30, "value_max": 65, "unit": "℃"}, [])  # 온도 범위는 두 값으로 확정
    assert ba.parse_temp("ATM") == ({"value": None, "unit": "℃"}, ["word"])
    parts, why = ba.parse_pressure("0.4 kgf/cm²")
    assert parts["value"] == pytest.approx(0.4 * 0.0980665) and parts["factor"] == 0.0980665 and why == ["gauge"]
    assert ba.parse_pressure("0.4 kgf/cm²G")[1] == []
    assert ba.parse_pressure("0.5", "압력(㎫)") == ({"value": 0.5, "unit": "MPa"}, [])
    assert ba.parse_pressure("0.5")[0]["value"] is None  # 단위를 모르면 MPa로 치지 않는다


def test_amounts():
    assert ba.parse_amount("~0.12", "kg/min") == ({"value": 0.12, "qualifier": "~", "unit": "kg/min"}, ["qualifier"])
    assert ba.parse_amount("2~4", "L/min") == ({"value": 2, "value_max": 4, "unit": "L/min"}, ["range"])
    assert ba.parse_amount("1,020") == ({"value": 1020}, [])
    assert ba.parse_amount("0.004/기", "kg/min") == ({"value": None, "unit": "kg/min"}, ["unparsed"])


@pytest.mark.parametrize("raw, want", [
    ("XX-01,02,03", ["XX-01", "XX-02", "XX-03"]), ("XX-10A/B", ["XX-10A", "XX-10B"]), ("CT - 01 , 02 , 03", ["CT-01", "CT-02", "CT-03"]),
    ("SP-601(A/B)", ["SP-601A", "SP-601B"]), ("XX-301~303", ["XX-301", "XX-302", "XX-303"]), ("AB- 101", ["AB-101"]), ("AbC-102", ["ABC-102"])])
def test_tags(raw, want):
    assert ba.expand_tag(raw) == want


# ── 자산 ──

def test_statuses_after_parsing(asset):
    s = stream(asset, "PFD-200", 1)
    assert (s["temp"]["value"], s["temp"]["value_max"], s["temp"]["status"]) == (30, 65, "확정")
    assert (s["press"]["status"], codes(s["press"])) == ("확인필요", ["gauge"])
    s = stream(asset, "PFD-200", 3)
    assert (s["flow"]["value"], s["flow"]["qualifier"], s["flow"]["status"]) == (0.12, "~", "확인필요")
    assert (s["temp"]["value"], s["temp"]["status"]) == (None, "확인필요")
    assert (eq(asset, "AG-203")["capa_kind"], eq(asset, "AG-203")["capacity_m3"]["status"]) == ("동력", "자료없음")
    assert (eq(asset, "P-205")["capa_kind"], eq(asset, "P-205")["capacity_m3"]["status"]) == ("유량", "자료없음")


def test_operating_and_design_values_follow_the_label_order(asset):
    e = eq(asset, "AB-101")
    assert (e["op_temp_c"]["value"], e["design_temp_c"]["value"]) == (60, 80)
    assert (e["op_press_mpa"]["raw"], e["design_press_mpa"]["raw"]) == ("ATM", "F.L")
    e = eq(asset, "V-502")  # DT/OT
    assert (e["op_temp_c"]["value"], e["design_temp_c"]["value"]) == (60, 85)


def test_no_invented_numbers(asset):
    assert ba.check_asset(asset) == []
    eq(asset, "TR-101")["capacity_m3"]["value"] = 16
    assert ba.check_asset(asset) == ["equipment|TR-101|capacity_m3: 숫자 16이(가) 원문 '15m3'에 없다"]


def test_invented_number_stops_the_build(scan_dir, tmp_path, monkeypatch, capsys):
    real = ba.parse_temp
    monkeypatch.setattr(ba, "parse_temp", lambda t: ({"value": 77, "unit": "℃"}, []) if t == "25" else real(t))
    code = ba.main(["build", str(scan_dir / "scan.json"), str(FIX / "extract.json"), "--site", SITE, "--date", "2026-12-19", "--dir", str(tmp_path / "F")])
    assert code == 1 and "숫자 77" in capsys.readouterr().err and not (tmp_path / "F").exists()


def test_every_cell_has_raw_source_status(asset):
    cells = list(ba.iter_cells(asset))
    assert len(cells) > 300
    for key, c, *_ in cells:
        assert c["status"] in ("확정", "확인필요", "자료없음") and "raw" in c and c["source"]["drawing"] and c["source"]["kind"] in ("text", "model"), key
    del cells[5][1]["raw"]
    assert ba.check_asset(asset) == [f"{cells[5][0]}: raw 없음"]


def test_range_tags_expand(asset):
    for key, raw in (("TR-101", "TR-101,102"), ("TR-102", "TR-101,102"), ("CY-202A", "CY-202A/B"), ("CY-202B", "CY-202A/B")):
        assert eq(asset, key)["expanded_from"] == raw and eq(asset, key)["tag_raw"] == [raw]
    assert "expanded_from" not in eq(asset, "TR-103")


def test_same_equipment_on_two_drawings_is_merged(asset):
    e = eq(asset, "AB-101")
    assert e["tag_raw"] == ["AB- 101", "AB-101"] and len(e["drawings"]) == 2
    c = e["capacity_m3"]
    assert (c["value"], c["status"], c["raw"], [o["raw"] for o in c["other_sources"]]) == (0.05, "확정", "50L", ["0.05 ㎥"])


def test_duplicate_tag_is_not_merged(asset):
    pumps = [e for e in asset["equipment"] if e["tag"] == "P-302"]
    assert [e["key"] for e in pumps] == ["P-302@투입 펌프", "P-302@배출 펌프"]
    assert all(e["flags"] == ["태그 중복"] and e["name"]["status"] == "확인필요" for e in pumps)
    c = [c for c in asset["conflicts"] if c["kind"] == "태그 중복"]
    assert len(c) == 1 and [v["raw"] for v in c[0]["values"]] == ["투입 펌프", "배출 펌프"]


def test_same_tag_twice_on_one_drawing_is_not_merged(scan, extract):
    """한 명세표에 같은 태그ㆍ같은 이름이 두 번이면 설비가 둘인데 번호를 잘못 적은 것일 수 있다 — 합쳐서 한 대로 줄이지 않는다."""
    s = copy.deepcopy(scan)
    pumps = [e for e in s["pages"][3]["equipment"] if e["tag"]["raw"] == "P-302"]
    pumps[1]["name"]["raw"] = pumps[0]["name"]["raw"]
    a = ba.build_asset(s, extract, SITE, "2026-12-19", no_overrides())[0]
    assert [e["key"] for e in a["equipment"] if e["tag"] == "P-302"] == ["P-302@투입 펌프", "P-302@투입 펌프@2"]


def test_conflicting_capacity_is_not_chosen(asset):
    c = eq(asset, "SP-104")["capacity_m3"]
    assert (c["value"], c["status"], codes(c)) == (None, "확인필요", ["conflict"])
    k = [c for c in asset["conflicts"] if c["kind"] == "값 불일치"]
    assert len(k) == 1 and [v["raw"] for v in k[0]["values"]] == ["0.03m3", "0.3m3"] and k[0]["keys"] == ["equipment|SP-104|capacity_m3"]
    assert len({v["source"]["drawing"] for v in k[0]["values"]}) == 2


def test_copied_spec_flags_the_vessel_and_one_trailer(asset):
    flagged = [e["key"] for e in asset["equipment"] if "복사 의심" in e["flags"]]
    assert flagged == ["TR-103", "SP-105"]  # 트레일러 3대 중 가장 가까운 한 대만
    assert all(codes(eq(asset, k)["capacity_m3"]) == ["copy"] for k in flagged)
    assert len([c for c in asset["conflicts"] if c["kind"] == "복사 의심"]) == 1


def test_identical_trailers_alone_are_not_copies(scan, extract):
    s = copy.deepcopy(scan)
    s["pages"][0]["equipment"] = [e for e in s["pages"][0]["equipment"] if e["tag"]["raw"] != "SP-105"]
    a = ba.build_asset(s, extract, SITE, "2026-12-19", no_overrides())[0]
    assert not [e["key"] for e in a["equipment"] if "복사 의심" in e["flags"]]


def test_names_that_differ_only_by_unit_number_are_not_copies():
    assert ba.kind_name("세척조 #1") == ba.kind_name("세척조 #2") and ba.kind_name("반응기 1호기") == ba.kind_name("반응기 2호기")
    assert ba.kind_name("세척조 #1") != ba.kind_name("착색조 #1")


def test_unit_numbers_in_the_type_are_not_a_different_kind(scan, extract):
    """형식 칸에 '(DSU#5 내부)'처럼 호기 번호가 든 같은 설비들이 복사 의심으로 걸렸다(사업장 A 2026-12-21, 6건 오탐)."""
    spec = {"capa": "0.025㎥", "size": "232ø x 1,450H", "material": "SUS316L"}
    same = [{"tag": "VX-805", "name": "기화설비 (DSU#5 내부)", "type": "기화설비 (DSU#5 내부)", **spec},
            {"tag": "VX-807", "name": "기화설비 (DSU#7 내부)", "type": "기화설비 (DSU#7 내부)", **spec}]
    a = with_model(scan, extract, 4, equipment=same)
    assert ["복사 의심" in eq(a, t)["flags"] for t in ("VX-805", "VX-807")] == [False, False]
    a = with_model(scan, extract, 4, equipment=[*same, {"tag": "RX-9", "name": "반응설비", "type": "반응설비", **spec}])
    assert "복사 의심" in eq(a, "RX-9")["flags"]  # 종류가 다른 설비는 그대로 잡는다(가장 가까운 한 대와 짝으로)
    assert ba.kind_name("기화설비 (DSU#5 내부)") == ba.kind_name("기화설비 (DSU#10 내부)")


def test_geometry_check(asset):
    assert eq(asset, "TR-101")["geometry_check"] == {"volume_m3": 15.01, "ratio": 1.0, "in_range": True}
    assert eq(asset, "TR-101")["capacity_m3"]["status"] == "확정"
    assert eq(asset, "RX-201")["geometry_check"] == {"volume_m3": 2.0, "ratio": 0.75, "in_range": True}  # 직육면체
    e = eq(asset, "VT-204")
    assert e["geometry_check"]["in_range"] is False and "3.82" in e["capacity_m3"]["note"] and codes(e["capacity_m3"]) == ["geometry"]


def test_model_values_always_need_review(asset):
    e = eq(asset, "사용시설")
    assert all(e[f]["status"] == "확인필요" for f in ("name", "capacity_m3", "material")) and e["size"]["status"] == "자료없음"
    note = [n for n in asset["notes"] if n["text"]["value"] == "N2 3"]
    assert len(note) == 1 and (note[0]["text"]["status"], note[0]["text"]["source"]["kind"]) == ("확인필요", "model")


def test_model_fills_a_missing_cell_and_disagreement_becomes_a_conflict(scan, extract):
    """선으로 그린 크기처럼 글자로 못 읽은 칸을 모델이 채우고, 글자와 다르게 읽은 칸은 충돌로 남는다."""
    x = copy.deepcopy(extract)
    x["pages"][1]["equipment"] = [{"tag": "AG-203", "size": "200φ x 1,500H"}, {"tag": "VT-204", "capa": "0.7m3", "material": "STS316"}]
    e = ba.build_asset(copy.deepcopy(scan), x, SITE, "2026-12-19", no_overrides())[0]
    size, cap, mat = eq(e, "AG-203")["size"], eq(e, "VT-204")["capacity_m3"], eq(e, "VT-204")["material"]
    assert (size["value"], size["status"], codes(size)) == ("200φ x 1,500H", "확인필요", ["model"])
    assert (cap["value"], codes(cap)) == (None, ["conflict"])
    assert (mat["value"], mat["status"], mat["source"]["kind"]) == ("STS316", "확정", "text")  # 같게 읽은 것은 의심을 더하지 않는다


def test_mass_and_volume_for_the_same_cylinder_are_both_kept(scan, extract):
    x = copy.deepcopy(extract)
    x["pages"][1]["equipment"] = [{"tag": "CY-202A", "capa": "0.047㎥"}]
    e = eq(ba.build_asset(copy.deepcopy(scan), x, SITE, "2026-12-19", no_overrides())[0], "CY-202A")
    assert (e["capa_kind"], e["capacity_m3"]["value"], e["charge_kg"]["value"]["total"]) == ("부피", 0.047, 100)
    assert "50kg x 2(질량)" in e["capacity_m3"]["note"] and codes(e["capacity_m3"]) == ["model"]


def test_garbled_text_is_kept_and_flagged(asset):
    c = eq(asset, "V-501")["material"]
    assert (c["value"], c["status"], codes(c)) == ("ST\ufffd304", "확인필요", ["garbled"])
    bad = {n["text"]["raw"]: n["text"]["status"] for n in asset["notes"]}
    assert bad[")902-W(조기대"] == "확인필요" and bad["세척조(W-901)"] == "확정"


def test_phase_mapping(asset):
    got = [(stream(asset, "PFD-200", n)["phase_operating"]["raw"], stream(asset, "PFD-200", n)["phase_a004"], stream(asset, "PFD-200", n)["phase_operating"]["status"])
           for n in (1, 2, 3)]
    assert got == [("L", "액체", "확정"), ("G", "기체", "확정"), ("겔", None, "확인필요")]


def test_substances(asset, scan, extract):
    assert (eq(asset, "TR-101")["substances"][0]["value"], eq(asset, "TR-101")["substances"][0]["status"]) == ("톨루엔", "확정")  # 하나 + 설비명에 있음
    c = eq(asset, "VT-204")["substances"][0]
    assert (c["value"], c["status"]) == ("자일렌", "확인필요")  # 흐름표 물질 둘
    c = eq(asset, "RX-201")["substances"][0]
    assert (c["value"], c["candidates"], c["status"]) == (None, ["자일렌", "부탄올"], "확인필요")  # 설비명에 없음
    s = copy.deepcopy(scan)
    for x in s["pages"][0]["streams"]:
        x["cells"]["substance"]["raw"] = "자일렌"  # 흐름표만 다른 물질(복사 실수)
    c = eq(ba.build_asset(s, extract, SITE, "2026-12-19", no_overrides())[0], "TR-101")["substances"][0]
    assert (c["value"], c["status"]) == ("자일렌", "확인필요")


def test_mixed_units_in_one_table_are_not_guessed(scan, extract):
    s = copy.deepcopy(scan)
    for x in s["pages"][1]["streams"]:
        x["unit_candidates"] = ["kg/batch", "㎥/batch"]
    a = ba.build_asset(s, extract, SITE, "2026-12-19", no_overrides())[0]
    c = stream(a, "PFD-200", 1)["substances"][0]["amount"]
    assert c["value"] == 18.5 and "unit" not in c and codes(c) == ["unit_ambiguous"]


def test_site_name_is_required(scan_dir, tmp_path):
    for site in (["--site", " "], []):
        r = run(SCRIPTS / "build_asset.py", "build", scan_dir / "scan.json", FIX / "extract.json", *site, "--date", "2026-12-19", "--dir", tmp_path / "F")
        assert r.returncode == 1 and "사업장" in r.stderr and not (tmp_path / "F").exists()


def test_same_input_same_bytes(tmp_path, scan_dir):
    rebuild(tmp_path / "a", scan_dir, False)
    rebuild(tmp_path / "b", scan_dir, False)
    first = (tmp_path / "a" / ba.ASSET).read_bytes()
    assert first == (tmp_path / "b" / ba.ASSET).read_bytes()
    rebuild(tmp_path / "a", scan_dir, False)
    assert first == (tmp_path / "a" / ba.ASSET).read_bytes()


def test_summary_lists_leftovers_and_unchecked_pages(tmp_path, scan_dir):
    out = rebuild(tmp_path / "F", scan_dir, False).splitlines()
    assert out[0].startswith("도면 7장(PFD 3 / P&ID 4 / 기타 0 · 글자 없음 1 / 부분 1) · 설비 23대(확정 ")
    assert "흐름 12 · 배관 표기 3" in out[0] and "충돌 3(값 불일치 1, 복사 의심 1, 태그 중복 1) · unmapped 남음 2" in out[0]
    assert out[1].startswith("그림 확인 6/7쪽")
    text = "\n".join(out)
    assert "pid-200.pdf 3쪽 u1" in text and "pid-200.pdf 3쪽 u2" in text
    assert "그림을 확인하지 않은 쪽 1쪽" in text and text.count("PID/pid-200.pdf 3쪽") == 3
    assert "PID/broken.pdf" in text and "PID/locked.pdf" in text


def test_extract_with_unknown_names_is_refused(scan, extract):
    for change, message in (({"equipmnt": []}, "equipmnt"), ({"equipment": [{"tag": "A-1", "capacity": "1m3"}]}, "capacity"), ({"equipment": [{"name": "x"}]}, "tag"),
                            ({"unmapped_done": ["u9"]}, "u9"), ({"page": 99}, "99")):
        bad = copy.deepcopy(extract)
        bad["pages"][3] = {**bad["pages"][3], **change}
        with pytest.raises(ba.BuildError, match=message):
            ba.build_asset(copy.deepcopy(scan), bad, SITE, "2026-12-19", no_overrides())


# ── 검토표 ──

def review_rows(folder):
    ws = load_workbook(folder / ba.REVIEW)["확인필요"]
    head = [c.value for c in ws[1]]
    return [dict(zip(head, r)) for r in ws.iter_rows(min_row=2, values_only=True)]


def test_review_rows_cover_every_cell_once(built):
    rows = review_rows(built)
    a = read_asset(built)
    todo = {k for k, c, *_ in ba.iter_cells(a) if c["status"] == "확인필요"}
    keys = [k for r in rows for k in r["칸 키"].split("\n")]
    assert sorted(keys) == sorted(todo) and sum(r["칸 수"] for r in rows) == len(todo) == a["counts"]["needs_review_cells"]
    atm = [r for r in rows if r["도면 원문"] == "ATM" and "온도" in r["도면 표기"]]
    assert [(r["대상"], r["칸 수"]) for r in atm] == [("흐름 1~8", 8)]
    assert [r["칸 수"] for r in rows if r["도면 원문"] == "AMB"] == [1]  # 이유가 같아도 원문이 다르면 다른 행
    guide = [r for r in load_workbook(built / ba.REVIEW)["안내"].iter_rows(values_only=True) if r[0] == "건수"][0][1]
    assert f"확인필요 {len(rows)}행 = {len(todo)}칸(자산의 확인필요 칸 {len(todo)})" in guide


def test_copy_suspects_get_their_own_rows(built):
    rows = [r for r in review_rows(built) if "복사 의심" in r["AI 판단의 이유 및 확인할 것"] and "용량" in r["도면 표기"]]
    assert [(r["대상"], r["칸 수"]) for r in rows] == [("TR-103\n(톨루엔 트레일러)", 1), ("SP-105\n(톨루엔 공급 용기)", 1)]
    assert rows[0]["도면 표기"] == "CAPA (용량)" and rows[0]["AI 판단"] == "15 m³" and "SP-105" in rows[0]["AI 판단의 이유 및 확인할 것"]


def test_review_row_reads_as_a_sentence(built):
    ws = load_workbook(built / ba.REVIEW)["확인필요"]
    assert [c.value for c in ws[1]][:12] == ["번호", "도면", "대상", "도면 표기", "도면 원문", "AI 판단", "사용자 확정 값", "확정 이유(선택)", "AI 판단의 이유 및 확인할 것",
                                           "칸 수", "원문 조각", "칸 키"]
    assert ws.column_dimensions["L"].hidden
    for r in review_rows(built):
        why = r["AI 판단의 이유 및 확인할 것"]
        assert why.endswith("?") and ("가정 G" in why or "고정 규칙" in why), why
        assert r["대상"] and r["도면"] and r["도면 표기"] and r["AI 판단"] and r["사용자 확정 값"] is None
    assert any("(설비명 없음)" in r["대상"] for r in review_rows(built))
    assert any(r["AI 판단"] == "(숫자로 정하지 않음)" for r in review_rows(built))


def test_guide_describes_every_sheet(built):
    wb = load_workbook(built / ba.REVIEW)
    assert wb.sheetnames == ["안내", "확인필요", "도면", "설비", "흐름", "배관", "충돌", "메모", *(f"도면_d{i}" for i in range(1, 8))]
    rows = dict((r[0], r[1]) for r in wb["안내"].iter_rows(values_only=True) if r[0])
    for name in wb.sheetnames:
        assert rows.get("도면_dN" if name.startswith("도면_d") else name), name
    ws = wb["안내"]
    assert ws["B1"].value == "'확인필요' 시트만 보고 '사용자 확정 값' 칸을 채우면 됩니다. 나머지 시트는 참고용입니다." and ws["B1"].font.bold
    assert "일반 규칙이 될 만한 이유는 검토를 거쳐 앞으로 비슷한 사례에 규칙으로 적용됩니다" in rows["확정 이유"]
    assert rows["사업장"] == SITE
    for name in wb.sheetnames[1:]:
        heads = [c.value for c in wb[name][1]]
        assert ("사용자 확정 값" in heads) == (name == "확인필요"), name


def test_sheets_have_all_rows_and_yellow_cells(built):
    wb, a = load_workbook(built / ba.REVIEW), read_asset(built)
    for name, key in (("도면", "drawings"), ("설비", "equipment"), ("흐름", "streams"), ("배관", "lines"), ("충돌", "conflicts"), ("메모", "notes")):
        assert wb[name].max_row - 1 == len(a[key]), name
    ws = wb["설비"]
    head = [c.value for c in ws[1]]
    fill = {ws.cell(r, 2).value: ws.cell(r, head.index("용량") + 1).fill.fgColor.rgb for r in range(2, ws.max_row + 1)}
    assert fill["SP-104"] == "00FFF2CC" and fill["TR-101"] != "00FFF2CC"


def test_evidence_pictures(built, asset, scan, scan_dir):
    """글자로 읽은 행마다 조각 그림 하나, 그림으로 읽은 행은 도면 시트 링크. 조각 범위 안에 그 글자가 있다."""
    wb = load_workbook(built / ba.REVIEW)
    def pictures(name):
        return {im.anchor._from.row + 1 for im in wb[name]._images}
    for name, items, has in (("설비", asset["equipment"], lambda e: e["_bbox"]), ("흐름", asset["streams"], lambda s: True),
                             ("배관", asset["lines"], lambda x: x["size"]["source"].get("bbox")), ("충돌", asset["conflicts"], lambda c: True)):
        want = {i for i, x in enumerate(items, 2) if has(x)}
        assert pictures(name) == want, name
        head = [c.value for c in wb[name][1]]
        for r in set(range(2, len(items) + 2)) - want:
            assert wb[name].cell(r, head.index("원문 조각") + 1).hyperlink, (name, r)
    pages = rs.Pages(asset, scan, scan_dir)
    checked = 0
    for group in rs.review_rows(asset)[0]:
        boxes = dict(rs.pieces_of(group, pages))
        for did, b in boxes.items():
            s = group[0]["cell"]["source"]
            if s["drawing"] == did:
                x0, y0, x1, y1 = pages.box(did, b)
                k = 150 / 72
                assert x0 <= s["bbox"][0] * k and y0 <= s["bbox"][1] * k and s["bbox"][2] * k <= x1 and s["bbox"][3] * k <= y1
                checked += 1
    assert checked >= 10
    # 자른 그림에 실제로 글자(검은 점)가 있다
    c = next(x["cell"] for g in rs.review_rows(asset)[0] for x in g if x["key"] == "equipment|SP-104|capacity_m3")
    assert min(pages.crop([(c["source"]["drawing"], c["source"]["bbox"])]).getdata()) < 100


def test_many_keys_do_not_overflow_a_cell(asset, scan, scan_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "KEY_CHUNK", 100)  # 엑셀 한 칸(32,767자)을 넘는 상황을 작은 값으로
    rs.write_review(asset, scan, scan_dir, tmp_path / "r.xlsx")
    keys = [k for r in rs.read_review(tmp_path / "r.xlsx")["rows"] for k in r["keys"]]
    assert sorted(keys) == sorted(k for k, c, *_ in ba.iter_cells(asset) if c["status"] == "확인필요")


# ── 사람 판정 ──

def test_apply_then_build(built, scan_dir):
    judge(built, "SP-104", "용량", "0.03", reason="명판 확인")
    judge(built, "VT-204", "용량", "맞음")
    out = ba.apply_command(built, None, "2026-12-20T09:00:00")
    assert out.splitlines()[0] == "반영 2건(값 변경 1 / 확인만 1) · 해석 불가 0건 · 값 없이 이유만 0건 · 키 없음 0건"
    assert "규칙 후보" in out and "0.03 ← 명판 확인 · equipment|SP-104|capacity_m3" in out
    o = read_overrides(built)
    assert o[0] == {"key": "equipment|SP-104|capacity_m3", "from": {"value": None, "unit": "m3", "raw": "0.03m3 ↔ 0.3m3"}, "to": {"value": 0.03, "unit": "m3"},
                    "raw": "0.03", "reason": "명판 확인", "via": "excel", "at": "2026-12-20T09:00:00"}
    assert "reason" not in o[1]
    before = read_asset(built)["counts"]["needs_review_cells"]
    rebuild(built, scan_dir)
    a = read_asset(built)
    c = eq(a, "SP-104")["capacity_m3"]  # 충돌 칸도 사람 값으로 채워진다
    assert (c["value"], c["status"], c["source"]["kind"], c["overridden_from"]["raw"]) == (0.03, "확정", "human", "0.03m3 ↔ 0.3m3")
    assert (eq(a, "VT-204")["capacity_m3"]["value"], eq(a, "VT-204")["capacity_m3"]["status"]) == (3, "확정")
    assert a["counts"]["needs_review_cells"] == before - 2 and a["counts"]["overrides_applied"] == 2
    done = [r for r in review_rows(built) if str(r["번호"]).startswith("반영")]
    assert [(r["사용자 확정 값"], r["확정 이유(선택)"]) for r in done] == [("0.03", "명판 확인"), ("맞음", None)]  # 현재 판정이 미리 적혀 있다
    assert ba.apply_command(built, None, "2026-12-21").startswith("반영 0건")  # 미리 적힌 값은 다시 반영하지 않는다


def test_only_the_blue_cells_are_read(built):
    judge(built, "SP-104", "용량", other_column="AI 판단")
    judge(built, "VT-204", "용량", other_column="도면 원문")
    assert ba.apply_command(built, None, "t").startswith("반영 0건")
    assert not (built / ba.OVERRIDES).exists()


def test_one_row_fills_all_cells_then_chat_changes_one(built, scan_dir, tmp_path):
    keys = judge(built, "흐름 1~8", "온도", 25, reason="ATM은 25℃로 쓴다")
    ba.apply_command(built, None, "t1")
    o = read_overrides(built)
    assert len(o) == 8 and [x["key"] for x in o] == keys and {x["to"]["value"] for x in o} == {25}
    chat = tmp_path / "chat.json"
    chat.write_text(json.dumps([{"key": keys[2], "value": "40℃"}]), encoding="utf-8")
    ba.apply_command(built, chat, "t2")
    o = read_overrides(built)
    assert len(o) == 9 and o[2]["superseded_by"] == 8 and o[8]["via"] == "chat" and [i for i, x in enumerate(o) if "superseded_by" in x] == [2]
    rebuild(built, scan_dir, False)
    a = read_asset(built)
    assert [stream(a, "PFD-100", n)["temp"]["value"] for n in range(1, 9)] == [25, 25, 40, 25, 25, 25, 25, 25]


def test_as_printed_keeps_the_word(built, scan_dir):
    judge(built, "흐름 1~8", "온도", "맞음")
    ba.apply_command(built, None, "t")
    rebuild(built, scan_dir, False)
    c = stream(read_asset(built), "PFD-100", 1)["temp"]
    assert (c["value"], c["status"]) == ("ATM", "확정")


def test_unreadable_and_reason_only_judgements_are_returned(built, scan_dir):
    judge(built, "SP-104", "용량", "작은 쪽이 맞을 듯")
    judge(built, "RX-201\n(혼합 반응기)", "흐름표 물질", "맞음")  # 후보가 여럿이라 무엇이 맞는지 모른다
    judge(built, "VT-204", "용량", reason="이유만")
    out = ba.apply_command(built, None, "t")
    assert out.splitlines()[0] == "반영 0건(값 변경 0 / 확인만 0) · 해석 불가 2건 · 값 없이 이유만 1건 · 키 없음 0건"
    assert "작은 쪽이 맞을 듯" in out and "VT-204 (자일렌 저장탱크): 이유만" in out


def test_human_units_are_converted():
    cap = {"value": None, "unit": "m3", "raw": "x"}
    assert ba.parse_human("30 L", "capacity_m3", cap) == {"value": 0.03, "unit": "m3"}
    assert ba.parse_human("0.03", "capacity_m3", cap) == {"value": 0.03, "unit": "m3"}
    assert ba.parse_human("15HP", "capacity_m3", cap) is None
    assert ba.parse_human("2 kgf/cm2", "press", {"value": None, "unit": "MPa", "raw": "x"})["value"] == pytest.approx(0.196133)
    assert ba.parse_human("30~65", "temp", {"value": None, "unit": "℃", "raw": "x"}) == {"value": 30, "value_max": 65, "unit": "℃"}
    assert ba.parse_human("100", "charge_kg", {"value": None, "unit": "kg", "raw": "x"})["value"]["total"] == 100
    assert ba.parse_human("톨루엔", "substances", {"value": None, "raw": "x"}) == {"value": "톨루엔"}


def test_wrong_site_or_key_is_refused(built, tmp_path):
    judge(built, "SP-104", "용량", "0.03")
    a = read_asset(built)
    (built / ba.ASSET).write_text(json.dumps({**a, "site": {"name": "다른 회사"}}, ensure_ascii=False), encoding="utf-8")
    r = run(SCRIPTS / "build_asset.py", "apply", "--dir", built)
    assert r.returncode == 1 and "다른 사업장" in r.stderr and not (built / ba.OVERRIDES).exists()
    (built / ba.ASSET).write_text(json.dumps(a, ensure_ascii=False), encoding="utf-8")
    chat = tmp_path / "chat.json"
    chat.write_text(json.dumps([{"key": "equipment|NOPE|size", "value": "1"}]), encoding="utf-8")
    out = ba.apply_command(built, chat, "t")
    assert "키 없음 1건" in out and "equipment|NOPE|size" in out


def test_pending_judgement_is_not_overwritten(built, scan_dir):
    judge(built, "SP-104", "용량", "0.03")
    before = (built / ba.REVIEW).read_bytes()
    r = run(SCRIPTS / "build_asset.py", "build", scan_dir / "scan.json", FIX / "extract.json", "--site", SITE, "--date", "2026-12-19", "--dir", built, "--xlsx")
    assert r.returncode == 1 and "먼저 apply" in r.stderr and (built / ba.REVIEW).read_bytes() == before
    ba.apply_command(built, None, "t")
    rebuild(built, scan_dir)
    assert (built / ba.REVIEW).read_bytes() != before


def test_stale_and_orphan_judgements(built, scan_dir, tmp_path):
    judge(built, "SP-104", "용량", "0.03")
    judge(built, "VT-204", "용량", "맞음")
    ba.apply_command(built, None, "t")
    s = json.loads((scan_dir / "scan.json").read_text(encoding="utf-8"))
    first, second = s["pages"][0], s["pages"][1]
    sp = next(e for e in first["equipment"] if e["tag"]["raw"] == "SP- 104")
    sp["fields"]["capa"]["value"] = "0.05m3"  # 도면이 개정됐다
    second["equipment"] = [e for e in second["equipment"] if e["tag"]["raw"] != "VT-204"]
    next(f for f in s["files"] if f["file"] == "PFD/pfd-100.pdf")["sha256"] = "changed"
    shutil.copytree(scan_dir / "img", tmp_path / "img")
    (tmp_path / "scan.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    out = ba.build_command(tmp_path / "scan.json", FIX / "extract.json", SITE, "2026-12-19", built, False)
    c = eq(read_asset(built), "SP-104")["capacity_m3"]
    assert (c["value"], c["status"]) == (None, "확인필요") and "stale" in codes(c) and "'0.03'" in c["note"]
    assert "도면 1장 바뀜 — 걸린 사람 판정 1건" in out and "PFD/pfd-100.pdf" in out
    assert "얹지 않은 판정 1건" in out
    assert "가리키는 칸이 없어진 판정 1건" in out and "equipment|VT-204|capacity_m3 = 맞음" in out
    assert len(read_overrides(built)) == 2  # 기록은 지우지 않는다


def test_keys_do_not_shift_when_a_drawing_is_added(scan, extract, asset):
    """순번 id를 키로 쓰면 앞에 도면이 하나 늘 때 판정이 다른 도면에 붙는다."""
    s = copy.deepcopy(scan)
    s["pages"].insert(0, {**copy.deepcopy(s["pages"][5]), "file": "PFD/new.pdf", "page": 1})
    s["files"].append({"file": "PFD/new.pdf", "sha256": "x", "pages": 1})
    b = ba.build_asset(s, extract, SITE, "2026-12-19", no_overrides())[0]
    assert b["drawings"][1]["file"] == asset["drawings"][0]["file"]
    old = {k: c["raw"] for k, c, *_ in ba.iter_cells(asset)}
    new = {k: c["raw"] for k, c, *_ in ba.iter_cells(b)}
    assert all(new[k] == v for k, v in old.items())


def test_broken_override_file_stops_everything(built, scan_dir):
    (built / ba.OVERRIDES).write_text("{", encoding="utf-8")
    with pytest.raises(ba.BuildError, match="보정 기록"):
        rebuild(built, scan_dir)
    assert (built / ba.OVERRIDES).read_text(encoding="utf-8") == "{"


# ── 수용 기준 대조(2026-12-19)에서 나온 결함의 재현 ──

def with_model(scan, extract, page_index, **cells):
    x = copy.deepcopy(extract)
    x["pages"][page_index].update(cells)
    return ba.build_asset(copy.deepcopy(scan), x, SITE, "2026-12-19", no_overrides())[0]


def test_chat_correction_survives_the_old_sheet(built, scan_dir, tmp_path):
    keys = judge(built, "흐름 1~8", "온도", 25)
    ba.apply_command(built, None, "t1")
    chat = tmp_path / "chat.json"
    chat.write_text(json.dumps([{"key": keys[2], "value": "40"}]), encoding="utf-8")
    ba.apply_command(built, chat, "t2")
    assert ba.apply_command(built, None, "t3").startswith("반영 0건")  # 검토표의 옛 25가 40을 덮지 않는다
    rebuild(built, scan_dir)
    assert stream(read_asset(built), "PFD-100", 3)["temp"]["value"] == 40
    # 새 검토표에서 일부러 25로 되돌리는 것은 새 판정이다
    wb = load_workbook(built / ba.REVIEW)
    ws = wb["확인필요"]
    row = next(r for r in range(2, ws.max_row + 1) if ws.cell(r, rs.COL["칸 키"]).value == keys[2])
    assert ws.cell(row, rs.COL["사용자 확정 값"]).value == "40"
    ws.cell(row, rs.COL["사용자 확정 값"]).value = "25"
    wb.save(built / ba.REVIEW)
    assert ba.apply_command(built, None, "t4").startswith("반영 1건")


def test_chat_correction_survives_a_prefilled_sheet(built, scan_dir, tmp_path):
    """검토표에 미리 적혀 있던 판정(0.03)을 대화로 바꿨으면, 그 검토표를 다시 반영해도 옛 값으로 되돌리지 않는다."""
    judge(built, "SP-104", "용량", "0.03")
    ba.apply_command(built, None, "t1")
    rebuild(built, scan_dir)
    chat = tmp_path / "chat.json"
    chat.write_text(json.dumps([{"key": "equipment|SP-104|capacity_m3", "value": "0.04"}]), encoding="utf-8")
    ba.apply_command(built, chat, "t2")
    assert ba.apply_command(built, None, "t3").startswith("반영 0건")
    rebuild(built, scan_dir)
    assert eq(read_asset(built), "SP-104")["capacity_m3"]["value"] == 0.04


def test_changing_back_on_the_same_sheet_is_recorded(built):
    for value, want in (("0.03", 1), ("0.3", 1), ("0.03", 1), ("0.03", 0)):
        judge(built, "SP-104", "용량", value)
        assert ba.apply_command(built, None, "t").startswith(f"반영 {want}건"), value
    assert [o["raw"] for o in read_overrides(built) if "superseded_by" not in o] == ["0.03"]


def test_same_answer_after_the_drawing_changed_is_recorded(built, scan_dir, tmp_path):
    judge(built, "VT-204", "용량", "맞음")
    ba.apply_command(built, None, "t1")
    s = json.loads((scan_dir / "scan.json").read_text(encoding="utf-8"))
    next(e for e in s["pages"][1]["equipment"] if e["tag"]["raw"] == "VT-204")["fields"]["capa"]["value"] = "4m3"
    shutil.copytree(scan_dir / "img", tmp_path / "img")
    (tmp_path / "scan.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")

    def build():
        return ba.build_command(tmp_path / "scan.json", FIX / "extract.json", SITE, "2026-12-19", built, True)
    build()
    judge(built, "VT-204", "용량", "맞음")
    with pytest.raises(ba.BuildError, match="apply"):
        build()
    assert ba.apply_command(built, None, "t2").startswith("반영 1건")
    build()
    c = eq(read_asset(built), "VT-204")["capacity_m3"]
    assert (c["value"], c["status"]) == (4, "확정")


def test_model_stream_cells_merge_with_the_text_stream(scan, extract):
    a = with_model(scan, extract, 1, streams=[{"no": 2, "conc": "99%", "temp": "30", "press": "0.2MPa"}])
    assert len([s for s in a["streams"] if s["drawing"] == "d2"]) == 3
    s = stream(a, "PFD-200", 2)
    assert (s["conc"]["value"], s["conc"]["status"]) == (99, "확인필요")  # 글자에 없던 칸을 채운다
    assert (s["temp"]["value"], codes(s["temp"])) == (None, ["conflict"]) and s["press"]["status"] == "확정"
    assert any(c["field"] == "temp" and [v["raw"] for v in c["values"]] == ["25", "30"] for c in a["conflicts"])


def test_decimal_points_are_not_ignored():
    def cell(raw):
        return ba.text_cell(raw, {"drawing": "d1", "page": 1, "kind": "text"})
    assert ba.merge_cells([cell("7.5 kW"), cell("75 kW")], loose=True)[0]["status"] == "확인필요"
    assert ba.merge_cells([cell("PVC + FRP(Lining)"), cell("PVC+FRP LINING")], loose=True)[0]["status"] == "확정"


def test_empty_operating_cells_are_no_data(scan, extract):
    for raw in ("", "-"):
        a = with_model(scan, extract, 4, equipment=[{"tag": "TK-9", "name": "탱크", "op_dp": {"value": raw or " ", "label": "OP/DP(MPa)"}}])
        assert eq(a, "TK-9")["op_press_mpa"]["status"] == "자료없음" == eq(a, "TK-9")["design_press_mpa"]["status"]


def phrase(text, x, y, w=20):
    return {"text": text, "x0": x, "x1": x + w, "top": y, "bottom": y + 8}


def test_lettered_stream_numbers_are_not_dropped():
    ph = [phrase("흐름번호", 0, 0, 40)] + [phrase(t, 60 + 40 * i, 0) for i, t in enumerate(["1", "2", "3A", "4"])] \
        + [phrase("온도", 0, 14, 40)] + [phrase(t, 60 + 40 * i, 14) for i, t in enumerate(["25", "30", "35", "40"])]
    got, _ = sd.find_streams(ph, set(), [])
    assert [(s["no"], s["cells"]["temp"]["raw"]) for s in got] == [("1", "25"), ("2", "30"), ("3A", "35"), ("4", "40")]


def test_model_reading_of_power_is_still_reviewed(scan, extract):
    e = eq(with_model(scan, extract, 4, equipment=[{"tag": "AG-9", "name": "교반기", "capa": "15HP"}]), "AG-9")
    assert (e["capa_kind"], e["capacity_m3"]["value"], e["capacity_m3"]["status"]) == ("동력", None, "확인필요")
    assert ba.parse_human("맞음", "capacity_m3", e["capacity_m3"]) == {"value": None}


def test_zero_from_chat_is_a_value(built, tmp_path):
    chat = tmp_path / "chat.json"
    chat.write_text(json.dumps([{"key": "equipment|AB-101|op_press_mpa", "value": 0}]), encoding="utf-8")
    assert ba.apply_command(built, chat, "t").startswith("반영 1건")


@pytest.mark.parametrize("name, substance, want", [
    ("톨루엔 트레일러", "톨루엔", True), ("질산공급펌프", "질산", True), ("SiCl4 기화설비", "SiCl4", True), ("염소 저장용기", "염소", True),
    ("혼합물 탱크", "물", False), ("황산알루미늄 탱크", "황산", False), ("폐황산 저장탱크", "황산", False)])
def test_substance_must_be_a_word_in_the_name(name, substance, want):
    assert ba.named_in(name, substance) is want


def test_ambiguous_unit_needs_a_unit():
    cell = {"value": 18.5, "raw": "18.5", "review": [{"code": "unit_ambiguous"}]}
    assert ba.parse_human("18.5", "amount", cell) is None and ba.parse_human("맞음", "amount", cell) is None
    assert ba.parse_human("18.5 kg", "amount", cell) == {"value": 18.5, "unit": "kg"}


def test_charge_range_keeps_both_numbers():
    *_, charge, why = ba.parse_capacity("40~50kg")
    assert charge["value"]["total"] == 40 and charge["value_max"] == 50 and why == ["range"]
    *_, charge, why = ba.parse_capacity("~50kg")
    assert charge["value"]["total"] == 50 and charge["qualifier"] == "~" and why == ["qualifier"]


def test_flow_and_total_rows_are_both_visible(scan, extract):
    s = copy.deepcopy(scan)
    s["pages"][1]["streams"][0]["cells"]["flow"] = {"raw": "7", "bbox": [0, 0, 1, 1], "label": "유량(kg/min)"}
    c = stream(ba.build_asset(s, extract, SITE, "2026-12-19", no_overrides())[0], "PFD-200", 1)["flow"]
    assert c["value"] == 7 and "TOTAL" in c["note"] and "18.5" in c["note"]


def test_control_characters_do_not_break_the_sheet():
    class Page:
        chars = []

        def filter(self, _):
            return self

        def extract_words(self, **_):
            return [phrase("A\x01B", 0, 0)]
    got = sd.phrases_of(Page())
    assert [(p["text"], p["suspect"]) for p in got] == [("A\ufffdB", "garbled")]


def test_same_name_but_different_type(scan, extract):
    spec = {"size": "φ600 x 1000H", "capa": "0.25m3", "material": "PE"}
    a = with_model(scan, extract, 4, equipment=[{"tag": "TK-7", "name": "탱크", "type": "수평형", **spec}, {"tag": "TK-8", "name": "탱크", "type": "수직형", **spec}])
    assert all("복사 의심" in eq(a, k)["flags"] for k in ("TK-7", "TK-8"))
    x = copy.deepcopy(extract)
    x["pages"][4]["equipment"] = [{"tag": "TK-7", "name": "탱크", "type": "수평형"}]
    x["pages"][5]["equipment"] = [{"tag": "TK-7", "name": "탱크", "type": "수직형"}]
    a = ba.build_asset(copy.deepcopy(scan), x, SITE, "2026-12-19", no_overrides())[0]
    assert [e["flags"] for e in a["equipment"] if e["tag"] == "TK-7"] == [["태그 중복"], ["태그 중복"]]


def test_unit_text_without_hangul_is_a_note():
    p = phrase("N2 5kgf/cm2", 0, 0, 60)
    notes, labels = sd.find_notes([p, phrase("V·P1", 300, 300)], set())
    assert [n["raw"] for n in notes] == ["N2 5kgf/cm2"] and [x["raw"] for x in labels] == ["V·P1"]


def test_cid_text_is_flagged():
    assert codes(ba.text_cell("(cid:12)탱크", {"drawing": "d1", "page": 1, "kind": "text"})) == ["garbled"]


def test_source_drawing_names_and_links(built):
    wb, a = load_workbook(built / ba.REVIEW), read_asset(built)
    assert wb["설비"]["A2"].value == "PFD-100 (1쪽)"
    assert "pid-200.pdf (2쪽)" in wb["설비"].cell(2 + [e["key"] for e in a["equipment"]].index("TK-401"), 1).value
    ws = wb["도면"]
    got = [(ws.cell(r, 1).value, ws.cell(r, 13).value, ws.cell(r, 15).hyperlink.location) for r in range(2, ws.max_row + 1)]
    assert got == [(d["id"], sum(d["id"] in e["drawings"] for e in a["equipment"]), f"'도면_{d['id']}'!A1") for d in a["drawings"]]
    assert sum(ws.cell(r, 14).value for r in range(2, ws.max_row + 1)) == a["counts"]["needs_review_cells"]
    ws = wb["확인필요"]
    linked = [r for r in range(2, ws.max_row + 1) if ws.cell(r, rs.COL["원문 조각"]).hyperlink]
    assert linked and all("글자로 뽑히지 않음" in ws.cell(r, rs.COL["도면 원문"]).value for r in linked)


# ── 요약본 ──

def test_summary(built, scan_dir, tmp_path):
    judge(built, "SP-104", "용량", "0.03")
    ba.apply_command(built, None, "t")
    rebuild(built, scan_dir)
    out = ba.summary_command(built, tmp_path / "summary.json")
    data = (tmp_path / "summary.json").read_bytes()
    assert f"{len(data):,}바이트" in out
    s, a = json.loads(data), read_asset(built)

    def keys(o):
        if isinstance(o, dict):
            yield from o
            for v in o.values():
                yield from keys(v)
        elif isinstance(o, list):
            for v in o:
                yield from keys(v)
    assert not {"raw", "bbox", "note", "source", "file", "sha256", "label_raw", "image", "site"} & set(keys(s))
    text = data.decode("utf-8")
    assert SITE not in text and ".pdf" not in text
    assert (len(s["equipment"]), len(s["streams"]), len(s["drawings"])) == (len(a["equipment"]), len(a["streams"]), len(a["drawings"]))
    got = {e["tag"]: e for e in s["equipment"]}
    assert got["SP-104"]["capacity_m3"] == {"value": 0.03, "unit": "m3", "status": "확정"}
    assert got["AB-101"]["op_press_mpa"] == {"value": None, "unit": "MPa", "status": "확인필요"} and got["AG-203"]["capacity_m3"]["status"] == "자료없음"
    assert got["CY-202A"]["charge_kg"]["value"]["total"] == 100
    assert (s["overrides_applied"], s["needs_review_cells"]) == (1, a["counts"]["needs_review_cells"])
    assert next(d for d in s["drawings"] if d["dwg_no"]["value"] == "PID-100")["line_sizes"] == ['1/2"', "25A"]
    with pytest.raises(ba.BuildError, match="작업 폴더"):
        ba.summary_command(built, built / "하위" / "summary.json")


# ── 사업장 C claude.ai 실측(2026-12-20)에서 나온 결함의 재현 ──

def page_of_extract(x, file, no):
    m = next((m for m in x["pages"] if (m["file"], m["page"]) == (file, no)), None)
    if m is None:
        m = {"file": file, "page": no, "image_checked": True}
        x["pages"].append(m)
    return m


def test_substance_candidates_are_asked_per_equipment(scan, extract):
    """후보만 있는 물질 칸을 원문이 같다고 묶으면 판정 하나가 다른 물질을 다루는 설비까지 확정한다."""
    a = ba.build_asset(copy.deepcopy(scan), extract, SITE, "2026-12-19", no_overrides())[0]
    did = eq(a, "RX-201")["drawings"][0]
    d = next(d for d in a["drawings"] if d["id"] == did)
    x = copy.deepcopy(extract)
    page_of_extract(x, d["file"], d["page"]).setdefault("equipment", []).extend([{"tag": "이송펌프"}, {"tag": "ZZ-01,02"}])

    def groups(doc, done):
        got = ba.build_asset(copy.deepcopy(scan), x, SITE, "2026-12-19", doc)[0]
        return [sorted(i["owner"]["key"] for i in g) for g in rs.review_rows(got)[done] if g[0]["field"] == "substances"], got

    rows, got = groups(no_overrides(), 0)
    assert ["RX-201"] in rows and ["이송펌프"] in rows
    assert ["ZZ-01", "ZZ-02"] in rows  # 태그 하나를 펼친 설비는 한 번만 묻는다
    doc = no_overrides()
    for tag in ("RX-201", "이송펌프"):
        doc["overrides"].append({"key": f"equipment|{tag}|substances|0", "from": ba.snapshot(eq(got, tag)["substances"][0]), "to": {"value": "자일렌"},
                                 "raw": "자일렌", "via": "excel", "at": "t"})
    rows, _ = groups(doc, 1)
    assert ["RX-201"] in rows and ["이송펌프"] in rows  # 판정이 같아도 다시 만든 검토표에서 한 행이 되지 않는다


def flow_table(label, values):
    xs = [60 + 40 * i for i in range(len(values))]
    ph = [phrase("흐름번호", 0, 0, 40)] + [phrase(str(i + 1), x, 0) for i, x in enumerate(xs)] \
        + [phrase("온도", 0, 14, 40)] + [phrase("25", x, 14) for x in xs] + [phrase(label, 0, 28, 40)] + [phrase(v, x, 28) for x, v in zip(xs, values)]
    unmapped = []
    return sd.find_streams(ph, set(), unmapped)[0], unmapped


def test_volume_row_belongs_to_each_stream():
    got, unmapped = flow_table("Volume(m³)", ["0.05", "-", "0.2"])
    assert not unmapped
    cells = [ba.stream_of(s, "d1", 1, "text")["volume"] for s in got]
    assert [(c["value"], c["raw"], c["status"]) for c in cells] == [(0.05, "0.05", "확정"), (None, "-", "자료없음"), (0.2, "0.2", "확정")]
    assert cells[0]["unit"] == "m3" and cells[0]["label_raw"] == "Volume(m³)"
    c = ba.stream_of(flow_table("부피(L)", ["50"])[0][0], "d1", 1, "text")["volume"]
    assert (c["value"], c["unit"], c["factor"]) == (0.05, "m3", 0.001)
    c = ba.stream_of(flow_table("체적", ["50"])[0][0], "d1", 1, "text")["volume"]
    assert (c["value"], c["status"]) == (None, "확인필요")  # 단위가 없으면 정하지 않는다
    for label in ("Volume flow(m³)", "Volume(m³/h)", "부피유량"):  # 유량은 부피가 아니다
        got, unmapped = flow_table(label, ["0.05"])
        assert "volume" not in got[0]["cells"], label
        assert unmapped or got[0]["cells"].get("flow"), label


@pytest.mark.parametrize("label", ["Volume(㎥)", "온도(℃)", "압력(MPa)"])
def test_one_value_across_all_streams_is_not_given_to_one_stream(label):
    """여러 흐름에 걸친 합친 칸(반응 설비 전체의 값)을 글자가 가까운 흐름 하나의 확정 값으로 만들지 않는다(사업장 A)."""
    def table(values):
        ph = [phrase("흐름번호", 0, 0, 40)] + [phrase(str(i + 1), 60 + 40 * i, 0) for i in range(4)] \
            + [phrase("농도", 0, 14, 40)] + [phrase("99", 60 + 40 * i, 14) for i in range(4)] \
            + [phrase(label, 0, 28, 40)] + [phrase(v, 60 + 40 * i, 28) for i, v in values]
        unmapped = []
        return [set(s["cells"]) - {"conc"} for s in sd.find_streams(ph, set(), unmapped)[0]], [u["raw"] for u in unmapped]

    assert table([(0, "0.48"), (3, "* 반응 특징")]) == ([set()] * 4, [f"{label} | 0.48 | * 반응 특징"])
    got, unmapped = table([(0, "0.2"), (1, "0.2"), (3, "-")])  # 흐름 하나의 칸만 빈 표는 그대로 흐름에
    assert [len(g) for g in got] == [1, 1, 0, 1] and not unmapped


def test_a_second_row_for_the_same_item_is_not_glued_on():
    """'DENSITY (%)' 아래 'Total DENSITY (%)' 행(합친 칸 '질산 5%')을 같은 칸에 이어 붙이면 '68 질산 5%'가 된다(사업장 B)."""
    ph = [phrase("NO.", 0, 0, 40)] + [phrase(str(i + 1), 60 + 40 * i, 0) for i in range(3)] \
        + [phrase("DENSITY (%)", 0, 14, 40)] + [phrase(v, 60 + 40 * i, 14) for i, v in enumerate(["100", "68", "5"])] \
        + [phrase("Total DENSITY (%)", 0, 28, 40), phrase("질산 5%", 90, 28)]
    unmapped = []
    got = sd.find_streams(ph, set(), unmapped)[0]
    assert [s["cells"]["conc"]["raw"] for s in got] == ["100", "68", "5"]
    assert [u["raw"] for u in unmapped] == ["Total DENSITY (%) | 질산 5%"]


def test_volume_goes_through_review_and_summary(scan, extract, scan_dir, tmp_path):
    x = copy.deepcopy(extract)
    d = next(p for p in scan["pages"] if p["file"].endswith("pfd-100.pdf") and p["page"] == 2)
    page_of_extract(x, d["file"], 2)["streams"] = [{"no": 2, "volume": "0.2㎥"}]
    path, folder = tmp_path / "extract.json", tmp_path / "FindChem"
    path.write_text(json.dumps(x, ensure_ascii=False), encoding="utf-8")

    def build():
        ba.build_command(scan_dir / "scan.json", path, SITE, "2026-12-19", folder, True)
        a = read_asset(folder)
        return a, stream(a, "PFD-200", 2)["volume"]

    a, c = build()
    assert (c["value"], c["status"]) == (0.2, "확인필요")  # 모델이 읽은 값
    assert stream(a, "PFD-200", 1)["volume"]["status"] == "자료없음"
    ws = load_workbook(folder / ba.REVIEW)["흐름"]
    col = [h.value for h in ws[1]].index("부피")
    assert [r[col] for r in ws.iter_rows(min_row=2, values_only=True) if r[col]] == ["0.2 m³"]
    assert len(judge(folder, "흐름 2", "부피", "180L", "명판 확인")) == 1
    ba.apply_command(folder, None, "t")
    assert (build()[1]["value"], build()[1]["status"]) == (0.18, "확정")
    ba.summary_command(folder, tmp_path / "s.json")
    got = [s.get("volume") for s in json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))["streams"]]
    assert [g for g in got if g] == [{"value": 0.18, "unit": "m3", "status": "확정"}]


def test_asset_made_before_the_volume_cell_still_works(built, scan_dir, tmp_path):
    a = read_asset(built)
    for s in a["streams"]:
        s.pop("volume", None)
    (built / ba.ASSET).write_text(json.dumps(a, ensure_ascii=False), encoding="utf-8")
    ba.summary_command(built, tmp_path / "s.json")
    judge(built, "흐름 1~8", "온도", 25)
    assert ba.apply_command(built, None, "t").startswith("반영 8건")
    rebuild(built, scan_dir)
    assert all(s["volume"]["status"] == "자료없음" for s in read_asset(built)["streams"])


def test_image_checks_from_several_chats_are_merged(scan_dir, tmp_path):
    """쪽이 많으면 대화를 나눠 본다 — 대화마다 만든 extract.json을 합쳐 한 자산으로(사업장 A 실측 2026-12-21: 한 대화에 119쪽 중 8쪽)."""
    pages = json.loads((FIX / "extract.json").read_text(encoding="utf-8"))["pages"]
    parts = [tmp_path / "extract_1.json", tmp_path / "extract_2.json"]
    parts[0].write_text(json.dumps({"pages": pages[:3]}, ensure_ascii=False), encoding="utf-8")
    parts[1].write_text(json.dumps({"pages": pages[3:]}, ensure_ascii=False), encoding="utf-8")
    one, two = tmp_path / "one", tmp_path / "two"
    ba.build_command(scan_dir / "scan.json", FIX / "extract.json", SITE, "2026-12-19", one, False)
    out = ba.build_command(scan_dir / "scan.json", parts, SITE, "2026-12-19", two, False)
    assert (two / ba.ASSET).read_bytes() == (one / ba.ASSET).read_bytes()
    assert "그림 확인 결과 파일 2개를 합쳤다" in out
    r = run(SCRIPTS / "build_asset.py", "build", scan_dir / "scan.json", *parts, "--site", SITE, "--date", "2026-12-19", "--dir", tmp_path / "cli")
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "cli" / ba.ASSET).read_text(encoding="utf-8")) == json.loads((one / ba.ASSET).read_text(encoding="utf-8"))
    parts[1].write_text(json.dumps({"pages": pages[2:]}, ensure_ascii=False), encoding="utf-8")  # 같은 쪽을 두 대화에서 봤다
    with pytest.raises(ba.BuildError, match="두 파일에 같은 쪽"):
        ba.build_command(scan_dir / "scan.json", parts, SITE, "2026-12-19", tmp_path / "three", False)
    assert not (tmp_path / "three").exists()


def bulk_folder(scan_dir, tmp_path):
    """모델이 그림에서 읽은 메모 3건ㆍ배관 2건(원문이 모두 다르다)이 든 FindChem 폴더."""
    x = json.loads((FIX / "extract.json").read_text(encoding="utf-8"))
    x["pages"][3]["notes"] = ["S.P= 0.1MPaG", "N2 공급압력 3kgf/cm2", "수동투입"]
    x["pages"][3]["lines"] = ["TEFRON HOSE, 10A", "15A"]
    path, folder = tmp_path / "extract.json", tmp_path / "FindChem"
    path.write_text(json.dumps(x, ensure_ascii=False), encoding="utf-8")
    ba.build_command(scan_dir / "scan.json", path, SITE, "2026-12-19", folder, True)
    return folder, path


def test_model_notes_and_lines_are_one_row_per_kind(scan_dir, tmp_path):
    """그림에서 읽은 메모ㆍ배관은 원문이 달라도 종류마다 한 행(사용자 2026-12-21 — 사업장 A 검토표 356행 중 153행)."""
    folder, _ = bulk_folder(scan_dir, tmp_path)
    rows = review_rows(folder)
    model = [r for r in rows if "그림에서 읽은" in str(r["도면 원문"])]
    got = sorted((r["도면 표기"], r["칸 수"]) for r in model)
    assert ("운전 메모", 4) in got and ("배관 크기", 2) in got  # 픽스처에 원래 있던 모델 메모 1건 + 3건
    assert all("'맞음'만" in r["AI 판단의 이유 및 확인할 것"] for r in model)
    assert sum(r["칸 수"] for r in rows) == read_asset(folder)["counts"]["needs_review_cells"]


def test_bulk_row_takes_only_as_printed(scan_dir, tmp_path):
    folder, path = bulk_folder(scan_dir, tmp_path)
    keys = judge(folder, "표 밖의 글", "운전 메모", "S.P= 0.2MPaG")  # 한 글로 4건을 덮으려 했다
    out = ba.apply_command(folder, None, "t1")
    assert out.splitlines()[0].startswith("반영 0건") and "해석 불가 1건" in out and "'맞음'만" in out
    assert not (folder / ba.OVERRIDES).exists() or read_overrides(folder) == []
    judge(folder, "표 밖의 글", "운전 메모", "맞음")
    assert ba.apply_command(folder, None, "t2").startswith(f"반영 {len(keys)}건")
    got = {o["key"]: o["to"]["value"] for o in read_overrides(folder)}
    assert sorted(got) == sorted(keys) and "S.P= 0.1MPaG" in got.values()  # 칸마다 자기 원문으로 확정
    ba.build_command(scan_dir / "scan.json", path, SITE, "2026-12-19", folder, True)  # 판정한 뒤 다시 만든 검토표에서도 한 행
    assert [r["칸 수"] for r in review_rows(folder) if "그림에서 읽은" in str(r["도면 원문"]) and "운전 메모" in r["도면 표기"]] == [len(keys)]


def test_model_notes_already_read_as_text(scan, extract, scan_dir, tmp_path):
    """글자로 이미 읽은 글을 모델이 다시 적으면 확인할 행만 는다. 똑같은 글은 건수를 남기고 빼고, 풀어 쓴 글은 남기되 알린다."""
    n, p, raw = next((n, p, x["raw"]) for n, p in enumerate(scan["pages"], 1) for x in p["notes"] if len(x["raw"].split()) >= 4)
    reworded = "요약: " + " / ".join(reversed(raw.split()))
    x = copy.deepcopy(extract)
    page_of_extract(x, p["file"], p["page"])["notes"] = [raw.replace(" ", "  "), reworded, "새로 본 글 S.P= 0.7MPaG"]
    a = ba.build_asset(copy.deepcopy(scan), x, SITE, "2026-12-19", no_overrides())[0]
    mine = [c["text"]["raw"] for c in a["notes"] if c["drawing"] == f"d{n}" and c["text"]["source"]["kind"] == "model"]
    assert mine == [reworded, "새로 본 글 S.P= 0.7MPaG"]
    path = tmp_path / "extract.json"
    path.write_text(json.dumps(x, ensure_ascii=False), encoding="utf-8")
    out = ba.build_command(scan_dir / "scan.json", path, SITE, "2026-12-19", tmp_path / "FindChem", False)
    assert "글자로 이미 읽은 메모 1건은 다시 넣지 않았다" in out
    assert "이미 읽은 글을 풀어 쓴 듯한 메모 1건" in out and reworded[:20] in out and "S.P=" not in out
