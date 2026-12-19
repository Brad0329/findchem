"""A-011 합성 도면 픽스처 생성기 — reportlab은 여기서만 쓴다(만든 PDF는 커밋한다).

  python tests/fixtures/drawing_skill/make_fixtures.py

회사ㆍ설비ㆍ수치는 전부 지어낸 것이다(실제 사업장 자료 아님). 글자 배치(태그 머리 아래 KEY 줄, 행이 항목인 흐름표)만
실제 도면에서 본 모양을 따른다. 좌표는 왼쪽 위 원점(pdfplumber와 같음)으로 적고 그릴 때 뒤집는다.
"""

import io
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

SITE = Path(__file__).parent / "site"
FONT = "C:/Windows/Fonts/malgun.ttf"  # PDF에는 쓴 글자만 들어간다(부분 포함)
W, H = 1190, 842


class Sheet:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.c = Canvas(str(path), pagesize=(W, H), invariant=1)  # invariant: 다시 만들어도 같은 바이트

    def text(self, x, y, s, size=8):
        self.c.setFont("KR", size)
        self.c.drawString(x, H - y - size, s)

    def center(self, x, y, s, size=8):
        self.c.setFont("KR", size)
        self.c.drawCentredString(x, H - y - size, s)

    def rotated(self, x, y, s, size=8):
        """아래에서 위로 읽는 글자 — 그냥 뽑으면 거꾸로 나온다."""
        self.c.saveState()
        self.c.translate(x, H - y)
        self.c.rotate(90)
        self.c.setFont("KR", size)
        self.c.drawString(0, 0, s)
        self.c.restoreState()

    def line(self, x0, y0, x1, y1):
        self.c.line(x0, H - y0, x1, H - y1)

    def image(self, im, x, y, w, h):
        buf = io.BytesIO()
        im.save(buf, "PNG")
        buf.seek(0)
        self.c.drawImage(ImageReader(buf), x, H - y - h, w, h)

    def spec(self, cx, y, lines, size=8, pitch=14):
        """명세표 열 하나 — 격자 없이 가운데 맞춤 줄."""
        for i, s in enumerate(lines):
            self.center(cx, y + i * pitch, s, size)

    def spec_left(self, x, y, lines, size=8, pitch=14):
        for i, s in enumerate(lines):
            self.text(x, y + i * pitch, s, size)

    def flow(self, x, y, rows, label_w=80, col_w=44, pitch=15, grid=False):
        for r, (label, cells) in enumerate(rows):
            self.center(x + label_w / 2, y + r * pitch + 3, label)
            for i, v in enumerate(cells):
                self.center(x + label_w + col_w * (i + 0.5), y + r * pitch + 3, v)
        if grid:
            right = x + label_w + col_w * len(rows[0][1])
            bottom = y + pitch * len(rows)
            for r in range(len(rows) + 1):
                self.line(x, y + r * pitch, right, y + r * pitch)
            for cx in [x] + [x + label_w + col_w * i for i in range(len(rows[0][1]) + 1)]:
                self.line(cx, y, cx, bottom)

    def title(self, process, title, dwg_no, date="", rev=""):
        x = 1065
        self.line(1060, 0, 1060, H)
        self.text(x + 15, 676, "가나화학 주식회사", 10)
        self.text(x, 724, "NAME OF PROCESS 공정명", 5)
        self.text(x + 15, 735, process, 9)
        self.text(x, 755, "NAME OF DRAWING 도면명", 5)
        self.text(x + 15, 765, title, 8)
        self.text(x, 785, "DRAWING NO. 도면번호", 5)
        self.text(x + 15, 795, dwg_no, 8)
        self.text(x, 815, "DATE", 5)
        self.text(x + 15, 822, date, 7)
        self.text(x + 65, 815, "REV.", 5)
        self.text(x + 75, 822, rev, 7)
        self.text(x + 65, 640, "SIZE", 5)  # 표제란의 용지 크기 칸 — 명세표 KEY가 아니다
        self.text(x + 75, 648, "A3", 5)

    def stroke_text(self, x, y):
        """글자를 선으로 그린 덩어리('N2 3') — 글자 층에 없다."""
        glyphs = [[(0, 12), (0, 0), (8, 12), (8, 0)],
                  [(12, 2), (18, 0), (20, 4), (12, 12), (20, 12)],
                  [(30, 0), (38, 0), (34, 5), (38, 9), (34, 12), (30, 11)]]
        for g in glyphs:
            for (x0, y0), (x1, y1) in zip(g, g[1:]):
                self.line(x + x0, y + y0, x + x1, y + y1)

    def next(self):
        self.c.showPage()

    def save(self):
        self.c.showPage()
        self.c.save()


def pfd():
    s = Sheet(SITE / "PFD" / "pfd-100.pdf")
    # 1쪽: 방언 1(이름이 태그 아래 줄, KEY에 공백 없음), 글자만 있는 흐름표 두 단, 범위 태그, 복사 의심
    trailer = ["SIZE:φ1800 x 5900H", "CAPA:15m3", "MAT'L:SS+STS316"]
    s.spec(90, 42, ["TR-101,102", "톨루엔 트레일러", *trailer])
    s.spec(235, 42, ["TR-103", "톨루엔 트레일러", *trailer])
    s.spec(380, 42, ["SP- 104", "톨루엔 공급시설", "SIZE:φ240 x 650H", "CAPA:0.03m3", "MAT'L:SS+STS316"])
    s.spec(525, 42, ["SP-105", "톨루엔 공급 용기", *trailer])
    s.spec(670, 42, ["AB- 101", "톨루엔 버퍼탱크", "SIZE:φ350 x 600H", "CAPA:50L", "MAT'L:STS304"])
    for block, (nos, flows) in enumerate([("1234", ["12", "12", "9", "9"]), ("5678", ["5", "7", "4", "2"])]):
        s.flow(800, 36 + block * 120, [
            ("흐름번호", list(nos)), ("상(phase)", ["액체"] * 4), ("물질", ["톨루엔"] * 4), ("농도", ["100%"] * 4),
            ("유량(kg/min)", flows), ("온도", ["ATM"] * 4), ("압력", ["0.1Mpa"] * 4)])
    s.text(120, 420, "TR-101", 9)
    s.text(300, 420, "TR-103", 9)
    s.text(400, 500, "SP-104 수위 70% 이하시 보충")
    s.text(400, 512, "레벨 20% 시 공급 중단")
    s.stroke_text(150, 600)
    s.title("톨루엔 사용공정", "톨루엔 전체 도식도", "PFD- 100", "2025.03.02", "1")
    s.next()
    # 2쪽: 격자 흐름표(물질 행 여럿, kg/batch), 값 표기 변형들
    s.spec(90, 42, ["RX-201", "혼합 반응기", "SIZE:1000 x 1000 x 2000H", "CAPA:1.5m³(튜브0.01m³)", "MAT'L:STS304"])
    s.spec(235, 42, ["CY-202A/B", "자일렌 실린더", "CAPA:50kg x 2"])
    s.spec(380, 42, ["AG-203", "교반기", "CAPA:15HP", "MAT'L:STS304"])
    s.spec(525, 42, ["VT-204", "자일렌 저장탱크", "SIZE:φ1000 x 1000H", "CAPA:3m3", "MAT'L:STS316"])
    s.spec(670, 42, ["P-205", "부탄올 펌프", "CAPA:0.5㎥/h", "LINING : PTFE"])
    s.flow(800, 36, [
        ("NO.", ["1", "2", "3"]), ("PHASE", ["L", "G", "겔"]), ("자일렌", ["18.5", "-", "-"]), ("부탄올", ["-", "4.2", "2.5"]),
        ("TOTAL(kg/batch)", ["18.5", "4.2", "~0.12"]), ("TEMPERATURE ℃", ["30~65", "25", "AMB"]),
        ("PRESSURE", ["0.4 kgf/cm²", "0.2MPa", "ATM"])], col_w=58, grid=True)
    s.title("혼합 공정", "혼합 공정 흐름도", "PFD-200")
    s.next()
    # 3쪽: 방언 3 — 줄이 있는 세로 표(왼쪽 칸에 KEY, 콜론 없음, TYPE 칸에 설비명). 오른쪽 표는 태그가 없다
    for x, head, rows in ((60, "SP-601(A/B)", ["염소 저장용기", "50kg x 2ea", "", "STS316L"]), (250, "사용시설", ["염소 반응시설", "0.5㎥", "", "STS316L+유리"])):
        s.center(x + 90, 45, head)
        for i, (k, v) in enumerate(zip(["TYPE", "CAPA'", "SIZE", "MATERIAL"], rows)):
            s.center(x + 30, 63 + i * 18, k)
            s.center(x + 120, 63 + i * 18, v)
        for i in range(6):
            s.line(x, 40 + i * 18, x + 180, 40 + i * 18)
        for lx in (x, x + 60, x + 180):
            s.line(lx, 40, lx, 130)
    s.flow(800, 36, [("흐름번호", ["1"]), ("상(phase)", ["기체"]), ("물질", ["염소"]), ("농도", ["100%"]), ("유량(kg/min)", ["0.05"]), ("온도", ["25"]), ("압력", ["0.1Mpa"])])
    s.title("염소 공정", "염소 공급 흐름도", "PFD-300")
    s.save()


def pid100():
    s = Sheet(SITE / "PID" / "pid-100.pdf")
    # 방언 2(왼쪽 맞춤, KEY와 값 사이 ' : ', 운전/설계 값)
    s.spec_left(40, 42, ["AB-101", "톨루엔 버퍼탱크", "CAPACITY : 0.05 ㎥", "SIZE(mm) : φ350 x 600H", "OP/DP(Mpa) : ATM / F.L",
                         "OT/DT(℃): 60 / 80", "MAT'L : STS304"])
    s.spec_left(190, 42, ["SP-104", "톨루엔 공급시설", "CAPA . : 0.3m3", "SIZE(mm) : φ240 x 650H", "OP/DP(Mpa) : 0.2 / 0.5", "MAT'L : SS+STS316"])
    s.spec_left(340, 42, ["CP-301 A/B", "정비용 이송펌프", "TYPE : CENTRIFUGAL", "토출용량 : 3.5m3/hr", "토출압력 : 0.25 MPa", "MOTOR : 2.2 kw"])
    s.spec_left(490, 42, ["P-302", "투입 펌프", "TYPE : GEAR", "MOTOR : 1.5 kw"])
    s.spec_left(640, 42, ["P-302", "배출 펌프", "TYPE : GEAR", "MOTOR : 1.5 kw"])
    s.text(200, 400, 'EP TUBE STS316L 1/2"')
    s.text(400, 400, "TEFLON HOSE, 25A")
    s.text(600, 400, "310-25A-TOL-A1B")
    s.text(300, 600, "정전시 비상 차단")
    s.title("톨루엔 사용공정", "톨루엔 배관 계장도", "PID-100", "2025.03.05", "2")
    s.save()


def drawing_image():
    im = Image.new("RGB", (900, 600), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((200, 150, 420, 430), outline="black", width=4)
    d.line((420, 300, 760, 300), fill="black", width=4)
    d.text((240, 200), "TK-401  CAPA 2m3", fill="black")
    return im


def pid200():
    s = Sheet(SITE / "PID" / "pid-200.pdf")
    # 1쪽: 글자는 조금, 나머지는 그림(쪽 면적 50% 이상) → partial
    s.image(drawing_image(), 40, 60, 1000, 700)
    s.title("저장 공정", "저장 배관 계장도", "PID-200")
    s.next()
    # 2쪽: 그림뿐 → none
    s.image(drawing_image(), 20, 20, 1150, 800)
    s.next()
    # 3쪽: 겹쳐 찍은 글자ㆍ세로(뒤집혀 나오는) 글자ㆍ깨진 글자, 알아보지 못하는 표
    s.spec(90, 42, ["V-501", "", "CAPA:2m3", "SIZE:φ1200 x 2000H", "MAT'L:ST\ufffd304"])
    s.center(90, 56, "세정 탱크")
    s.center(90.3, 56, "세정 탱크")  # 굵게 보이려고 같은 글자를 두 번
    s.rotated(300, 500, "세척조(W-901)", 9)
    s.text(300, 560, ")902-W(조기대")  # 글자 순서가 거꾸로 저장된 것
    # 자간을 벌린 글자, DT/OT 역순, 마지막 KEY 아래로 이어진 줄, 옆 열과 붙은 KEY, 태그 없는 명세
    s.spec_left(200, 42, ["V-502", "희석조", "SIZE(mm) : 1400x3000x1200H", "D T / O T ( ℃ ) : 8 5 / 6 0", "M A T ' L : IMPELLER(STS304)", "SHAFT(STS316)"])
    s.spec_left(200 + pdfmetrics.stringWidth("SIZE(mm) : 1400x3000x1200H", "KR", 8), 42, ["V-503", "희석조 2", "SIZE(mm) : 1000x1000x1000H"])
    s.spec_left(450, 300, ["드럼", "CAPA : 0.2㎥", "SIZE : φ570 x 900H"])
    s.flow(600, 60, [("공정명", ["투입", "전해", "세척"]), ("황산", ["120 kg", "-", "-"]), ("용수", ["-", "2000 kg", "3000 kg"]),
                     ("온도", ["상온", "85 ℃", "상온"])], col_w=70, grid=True)
    s.title("세정 공정", "세정 배관 계장도", "PID-300")
    s.save()


def main():
    pdfmetrics.registerFont(TTFont("KR", FONT))
    pfd()
    pid100()
    pid200()
    (SITE / "PID" / "broken.pdf").write_bytes(b"%PDF-1.4\nnot a real pdf\n")
    c = Canvas(str(SITE / "PID" / "locked.pdf"), pagesize=(W, H), encrypt="synthetic-fixture", invariant=1)
    c.drawString(100, 100, "locked")
    c.save()
    for p in sorted(SITE.rglob("*.pdf")):
        print(p.relative_to(SITE).as_posix(), p.stat().st_size)


if __name__ == "__main__":
    main()
