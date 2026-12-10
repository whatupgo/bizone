# -*- coding: utf-8 -*-
"""
회원 메일 (매일 예약 수집 뒤) — 표준 라이브러리만

1. bizone.run() 이 회원별로 입찰공고·사전규격·낙찰결과를 한 파일에 모은 '보기 좋은' 엑셀을 만듦
     bizone/<회원코드>/YYYYMMDD_<코드>_mail.xlsx  (시트: 요약 · 입찰공고 · 사전규격 · 낙찰결과)
2. bizone.main() 이 예약 실행 뒤 send_daily() → 회원 이메일로 HTML 본문 + 그 엑셀 첨부
     - 사용 중(해지·중지·이용기간 끝 아님) + 이메일 있음 + 오늘 맞춤 공고가 1건 이상인 회원만
     - 같은 날 두 번 안 보냄 (data/mail_daily.json), 메일 오류 3번이면 그날 중단(설정 문제)
"""
import datetime
import html
import os
import re
import zipfile

import bizone

BRAND, INK, MUTED, LINE, SOFT, ZEBRA, HOT = "5B47F0", "140F3D", "6B6890", "E6E4F2", "F1EFFF", "FAF9FF", "FF5A5F"
HOME = "https://wonpick.kr/"
LOGO = HOME + "mail-logo.png"   # 홈페이지에 올린 로고(360x88, 원본 bizone-home/mail-logo-src.html) — 누르면 홈페이지
STATE_FILE = "mail_daily.json"
URGENT_DAYS = 3
WEEK = "월화수목금토일"
SHEET_LABEL = {"bid": "입찰공고", "pre": "사전규격", "award": "낙찰결과"}


# ======================================================================= 값 다듬기
def _dt(s):
    """'2026-12-05 10:00:00' / '202612051000' → datetime 또는 None"""
    d = re.sub(r"\D", "", str(s or ""))
    try:
        return datetime.datetime.strptime(d[:12], "%Y%m%d%H%M") if len(d) >= 12 else \
            datetime.datetime.strptime(d[:8], "%Y%m%d") if len(d) >= 8 else None
    except ValueError:
        return None


def _short(s):
    """'2026-12-05 10:00:00' → '12-05(금) 10:00'"""
    t = _dt(s)
    if not t:
        return str(s or "")
    return "%s(%s) %s" % (t.strftime("%m-%d"), WEEK[t.weekday()], t.strftime("%H:%M"))


LONG_DAYS = 90                              # 마감이 이보다 멀면 '상시접수'로 표시 (앱 Format.kt 와 같은 값)


def dday(s, today):
    """(표시 글자, 남은 날 수 또는 None)"""
    t = _dt(s)
    if not t:
        return "", None
    n = (t.date() - today).days
    if n == 0 and today == datetime.date.today() and len(re.sub(r"\D", "", str(s))) >= 12 and t < datetime.datetime.now():
        n = -1                              # 오늘 마감인데 시각이 이미 지남 (저녁 메일에 오전 마감 공고가 '오늘'로 맨 위에 오던 문제, 12-10)
    if n < 0:
        return "마감", n
    if n > LONG_DAYS:                       # 조달청 단가계약 등 수년짜리 공고 — D-3000 대신
        return "상시접수", n
    return ("오늘" if n == 0 else "D-%d" % n), n


def _src(it):
    return it.get("_출처") or "나라장터"


def _bid_no(it):
    return bizone.notice_no(it)


def _url(u):
    u = str(u or "")
    return u if u.startswith("https://") or u.startswith("http://") else ""


def _rate(v):
    try:
        return "%.3f%%" % float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return str(v or "")


# ======================================================================= 엑셀 (꾸민 양식)
# 2026-12-10 다시 꾸밈(사용자 '성의 없어 보임'): 위에 로고·발행일, 보라 줄, 제목, 표는 가로줄만·줄 높이 넉넉·긴 공고명 줄바꿈,
# 마감 색(3일 안 빨강·7일 안 주황·지남 회색), 요약 시트 = 숫자 타일 + 마감 가까운 공고 5 + 조건 + 단어별 건수, 인쇄 머리줄 반복·쪽 번호
AMBER, AMBER_BG, HOT_BG, GRAY_BG = "B26A00", "FFF4DE", "FFE9EA", "F4F4F8"
LOGO_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "excel-logo.png")   # 홈페이지 mail-logo.png 와 같은 그림
LOGO_PX = (140, 34)                                                                     # 엑셀에 보이는 크기(픽셀)
EMU = 9525

_FONT = '<font>%s<sz val="%s"/><color rgb="FF%s"/><name val="맑은 고딕"/></font>'
# 0 기본 / 1 흰 굵게 / 2 회색 작게 / 3 링크 / 4 굵게 / 5 큰 제목 / 6 빨강 굵게 / 7 소제목 / 8 큰 숫자 / 9 큰 숫자 빨강 / 10 주황 굵게 / 11 회색 작게 굵게
_FONTS = [_FONT % ("", 10, INK), _FONT % ("<b/>", 10, "FFFFFF"), _FONT % ("", 9, MUTED), _FONT % ("<u/>", 10, BRAND),
          _FONT % ("<b/>", 10, INK), _FONT % ("<b/>", 18, INK), _FONT % ("<b/>", 10, HOT), _FONT % ("<b/>", 12, INK),
          _FONT % ("<b/>", 24, BRAND), _FONT % ("<b/>", 24, HOT), _FONT % ("<b/>", 10, AMBER), _FONT % ("<b/>", 9, MUTED)]
# 채움: 0·1 기본 / 2 브랜드 / 3 연보라 / 4 줄무늬 / 5 연빨강 / 6 연주황 / 7 연회색
_FILLS = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>'] + [
    '<fill><patternFill patternType="solid"><fgColor rgb="FF%s"/></patternFill></fill>' % c
    for c in (BRAND, SOFT, ZEBRA, HOT_BG, AMBER_BG, GRAY_BG)]


def _side(name, style, color):
    return '<%s style="%s"><color rgb="FF%s"/></%s>' % (name, style, color, name) if style else "<%s/>" % name


def _border(l=None, r=None, t=None, b=None):
    return "<border>%s%s%s%s<diagonal/></border>" % (_side("left", *(l or (None, None))), _side("right", *(r or (None, None))),
                                                    _side("top", *(t or (None, None))), _side("bottom", *(b or (None, None))))


_THIN = ("thin", LINE)
# 0 없음 / 1 사방 얇게 / 2 아래만(표 줄) / 3 타일 위(굵은 보라) / 4 타일 아래 / 5 보라 강조 줄(아래 굵게)
_BORDERS = [_border(), _border(_THIN, _THIN, _THIN, _THIN), _border(b=_THIN), _border(_THIN, _THIN, ("thick", BRAND), None),
            _border(_THIN, _THIN, None, _THIN), _border(b=("thick", BRAND))]
# 이름 → (글꼴, 채움, 테두리, 숫자형식, 가로정렬, 줄바꿈, 들여쓰기)
_STYLE_DEFS = [
    ("default", 0, 0, 0, 0, None, False, 0),
    ("head", 1, 2, 0, 0, "center", True, 0),
    ("title", 5, 0, 0, 0, None, False, 0), ("muted", 2, 0, 0, 0, None, False, 0), ("section", 7, 0, 0, 0, None, False, 0),
    ("date", 11, 0, 0, 0, "right", False, 0), ("accent", 0, 0, 5, 0, None, False, 0),
    ("label", 4, 3, 1, 0, "left", False, 1), ("value", 0, 0, 1, 0, "left", True, 1),
    ("tile_label", 11, 3, 3, 0, "center", False, 0), ("tile", 8, 3, 4, 3, "center", False, 0), ("tile_hot", 9, 3, 4, 3, "center", False, 0),
]
for _z, _fill in (("", 0), ("_z", 4)):          # 표 칸: 가로줄만, 홀수 줄 줄무늬
    _STYLE_DEFS += [
        ("text" + _z, 0, _fill, 2, 0, "left", True, 1), ("num" + _z, 4, _fill, 2, 3, "right", False, 1),
        ("link" + _z, 3, _fill, 2, 0, "left", True, 1), ("center" + _z, 0, _fill, 2, 0, "center", False, 0),
        ("dday" + _z, 4, _fill, 2, 0, "center", False, 0), ("closed" + _z, 2, _fill, 2, 0, "center", False, 0),
        ("small" + _z, 2, _fill, 2, 0, "left", True, 1)]
_STYLE_DEFS += [("hot", 6, 5, 2, 0, "center", False, 0), ("warm", 10, 6, 2, 0, "center", False, 0)]
S = {d[0]: i for i, d in enumerate(_STYLE_DEFS)}
_NUM_STYLES = {S["num"], S["num_z"], S["tile"], S["tile_hot"]}


def _styles_xml():
    xfs = []
    for _, font, fill, border, numfmt, align, wrap, indent in _STYLE_DEFS:
        al = '<alignment vertical="center"%s%s%s/>' % (' horizontal="%s"' % align if align else "", ' wrapText="1"' if wrap else "",
                                                       ' indent="%d"' % indent if indent else "")
        xfs.append('<xf numFmtId="%d" fontId="%d" fillId="%d" borderId="%d" xfId="0" applyFont="1" applyFill="1" applyBorder="1"'
                   ' applyNumberFormat="1" applyAlignment="1">%s</xf>' % (numfmt, font, fill, border, al))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="%s">'
            '<fonts count="%d">%s</fonts><fills count="%d">%s</fills><borders count="%d">%s</borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="%d">%s</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
            % (bizone.NS_MAIN, len(_FONTS), "".join(_FONTS), len(_FILLS), "".join(_FILLS), len(_BORDERS), "".join(_BORDERS),
               len(xfs), "".join(xfs)))


def _sheet_xml(sh, drawing_rid=None):
    """sh = {name, widths, rows:[[셀…]], merges, freeze(머리줄 번호), filter(머리줄, 열 수, 마지막 줄), heights{줄: 높이}, tab, print_rows}
    셀 = None | (값, 스타일 이름[, 링크])  → (xml, 링크 목록)"""
    out, links = [], []
    heights = sh.get("heights", {})
    for r, cells in enumerate(sh["rows"], start=1):
        cs = []
        for c, cell in enumerate(cells):
            if cell is None:
                continue
            v, style = cell[0], S[cell[1]]
            ref = "%s%d" % (bizone._col(c), r)
            if len(cell) > 2 and cell[2]:
                links.append((ref, cell[2]))
            v = "" if v is None else str(v)
            if style in _NUM_STYLES and re.fullmatch(r"-?\d+(\.\d+)?", v.replace(",", "")):
                cs.append('<c r="%s" s="%d"><v>%s</v></c>' % (ref, style, v.replace(",", "")))
            elif v:
                cs.append('<c r="%s" s="%d" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, style, bizone._x(v)))
            else:
                cs.append('<c r="%s" s="%d"/>' % (ref, style))
        ht = ' ht="%s" customHeight="1"' % heights[r] if r in heights else ""
        out.append('<row r="%d"%s>%s</row>' % (r, ht, "".join(cs)))
    fz = sh.get("freeze")
    view = ('<sheetViews><sheetView workbookViewId="0" showGridLines="0" zoomScale="100"%s>%s</sheetView></sheetViews>'
            % (' tabSelected="1"' if sh.get("selected") else "",
               '<pane ySplit="%d" topLeftCell="A%d" activePane="bottomLeft" state="frozen"/>' % (fz, fz + 1) if fz else ""))
    cols = "<cols>%s</cols>" % "".join('<col min="%d" max="%d" width="%s" customWidth="1"/>' % (i + 1, i + 1, w)
                                       for i, w in enumerate(sh["widths"]))
    filt = ""
    if sh.get("filter"):
        head, n, last = sh["filter"]
        filt = '<autoFilter ref="A%d:%s%d"/>' % (head, bizone._col(n - 1), last)
    merges = ('<mergeCells count="%d">%s</mergeCells>' % (len(sh["merges"]), "".join('<mergeCell ref="%s"/>' % m for m in sh["merges"]))
              if sh.get("merges") else "")
    hl = ("<hyperlinks>%s</hyperlinks>" % "".join('<hyperlink ref="%s" r:id="rId%d"/>' % (ref, k + 1)
                                                  for k, (ref, _) in enumerate(links))) if links else ""
    tab = '<sheetPr>%s<pageSetUpPr fitToPage="1"/></sheetPr>' % ('<tabColor rgb="FF%s"/>' % sh["tab"] if sh.get("tab") else "")
    foot = '<headerFooter><oddFooter>%s</oddFooter></headerFooter>' % bizone._x("&L&8원픽 WONPICK · wonpick.kr&R&8&P / &N")
    draw = '<drawing r:id="%s"/>' % drawing_rid if drawing_rid else ""
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="%s" xmlns:r="%s">%s%s'
           '<sheetFormatPr defaultRowHeight="18" customHeight="1"/>%s<sheetData>%s</sheetData>%s%s%s'   # 요소 순서는 OOXML 규칙대로
           '<printOptions horizontalCentered="1"/>'
           '<pageMargins left="0.4" right="0.4" top="0.5" bottom="0.6" header="0.3" footer="0.3"/>'
           '<pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="0"/>%s%s</worksheet>'
           % (bizone.NS_MAIN, bizone.NS_REL, tab, view, cols, "".join(out), filt, merges, hl, foot, draw))
    return xml, links


def _drawing_xml():
    cx, cy = LOGO_PX[0] * EMU, LOGO_PX[1] * EMU
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"'
            ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<xdr:oneCellAnchor editAs="absolute"><xdr:from><xdr:col>0</xdr:col><xdr:colOff>%d</xdr:colOff><xdr:row>0</xdr:row>'
            '<xdr:rowOff>%d</xdr:rowOff></xdr:from><xdr:ext cx="%d" cy="%d"/>'
            '<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="2" name="WONPICK" descr="원픽 WONPICK"/><xdr:cNvPicPr><a:picLocks noChangeAspect="1"/>'
            '</xdr:cNvPicPr></xdr:nvPicPr><xdr:blipFill><a:blip xmlns:r="%s" r:embed="rId1"/><a:stretch><a:fillRect/></a:stretch>'
            '</xdr:blipFill><xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/>'
            '</a:prstGeom></xdr:spPr></xdr:pic><xdr:clientData/></xdr:oneCellAnchor></xdr:wsDr>'
            % (6 * EMU, 12 * EMU, cx, cy, bizone.NS_REL, cx, cy))


def _logo():
    try:
        with open(LOGO_FILE, "rb") as fh:
            return fh.read()
    except OSError:
        return None                                    # 그림이 없으면 로고 없이 (글자 제목은 그대로)


def write_pretty(path, sheets):
    """꾸민 엑셀 저장 (여러 시트, 틀 고정·필터·링크·병합·탭 색·로고). tmp 에 쓰고 바꿔치기"""
    files, ctypes, wb_sheets, wb_rels, names = {}, [], [], [], []
    logo = _logo()
    for n, sh in enumerate(sheets, start=1):
        rid = None
        if logo and sh.get("logo"):
            rid = "rIdD1"
        xml, links = _sheet_xml(sh, rid)
        files["xl/worksheets/sheet%d.xml" % n] = xml
        ctypes.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                      'spreadsheetml.worksheet+xml"/>' % n)
        sname = bizone._x(sh["name"][:31])
        wb_sheets.append('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (sname, n, n))
        wb_rels.append('<Relationship Id="rId%d" Type="%s/worksheet" Target="worksheets/sheet%d.xml"/>' % (n, bizone.NS_REL, n))
        if sh.get("filter"):
            head, cnt, last = sh["filter"]
            names.append('<definedName name="_xlnm._FilterDatabase" localSheetId="%d" hidden="1">\'%s\'!$A$%d:$%s$%d</definedName>'
                         % (n - 1, sname, head, bizone._col(cnt - 1), last))
        if sh.get("print_rows"):                       # 인쇄할 때 쪽마다 머리줄
            names.append('<definedName name="_xlnm.Print_Titles" localSheetId="%d">\'%s\'!$%d:$%d</definedName>'
                         % (n - 1, sname, sh["print_rows"], sh["print_rows"]))
        rels = ['<Relationship Id="rId%d" Type="%s/hyperlink" Target="%s" TargetMode="External"/>' % (k + 1, bizone.NS_REL, bizone._x(url))
                for k, (_, url) in enumerate(links)]
        if rid:
            rels.append('<Relationship Id="%s" Type="%s/drawing" Target="../drawings/drawing%d.xml"/>' % (rid, bizone.NS_REL, n))
            files["xl/drawings/drawing%d.xml" % n] = _drawing_xml()
            files["xl/drawings/_rels/drawing%d.xml.rels" % n] = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="%s">'
                '<Relationship Id="rId1" Type="%s/image" Target="../media/logo.png"/></Relationships>' % (bizone.NS_PKG, bizone.NS_REL))
            ctypes.append('<Override PartName="/xl/drawings/drawing%d.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                          'drawing+xml"/>' % n)
        if rels:
            files["xl/worksheets/_rels/sheet%d.xml.rels" % n] = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="%s">%s</Relationships>'
                % (bizone.NS_PKG, "".join(rels)))
    k = len(sheets) + 1
    wb_rels.append('<Relationship Id="rId%d" Type="%s/styles" Target="styles.xml"/>' % (k, bizone.NS_REL))
    files["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '%s</Types>' % "".join(ctypes))
    files["_rels/.rels"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="%s">'
                            '<Relationship Id="rId1" Type="%s/officeDocument" Target="xl/workbook.xml"/></Relationships>'
                            % (bizone.NS_PKG, bizone.NS_REL))
    files["xl/workbook.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="%s" xmlns:r="%s">'
                                '<sheets>%s</sheets>%s</workbook>'
                                % (bizone.NS_MAIN, bizone.NS_REL, "".join(wb_sheets),
                                   ("<definedNames>%s</definedNames>" % "".join(names)) if names else ""))
    files["xl/_rels/workbook.xml.rels"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="%s">%s'
                                           '</Relationships>' % (bizone.NS_PKG, "".join(wb_rels)))
    files["xl/styles.xml"] = _styles_xml()
    p = bizone._fs(path)
    tmp = p + b".tmp"
    with open(tmp, "wb") as fh, zipfile.ZipFile(fh, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name, body.encode("utf-8"))
        if any(n.startswith("xl/drawings/drawing") for n in files):
            z.writestr("xl/media/logo.png", logo)
    os.replace(tmp, p)


# ---- 시트 내용
def _wlen(s):
    """엑셀 열 너비 단위로 본 글자 길이 (한글·한자 등 넓은 글자 ≈ 1.8)"""
    return sum(2.0 if ord(ch) > 0x2E80 else 1.1 for ch in str(s or ""))


def _lines(v, width):
    return max(1, -(-int(_wlen(v)) // max(1, int(width - 4))))


def _top(rows, merges, ncol, when, title, sub):
    """시트 머리: 1 로고 + 발행일 / 2 보라 줄 / 3 제목 / 4 설명 → 머리 높이"""
    last = bizone._col(ncol - 1)
    first = bizone._col(max(0, ncol - 4))
    rows.append([("", "default")] * (ncol - 4) + [("%s 발행 · 원픽 맞춤 조달정보" % when, "date")] + [("", "date")] * 3)
    rows.append([("", "accent")] * ncol)
    rows.append([(title, "title")])
    rows.append([(sub, "muted")])
    merges += ["%s1:%s1" % (first, last), "A3:%s3" % last, "A4:%s4" % last]
    return {1: 40, 2: 6, 3: 34, 4: 18}


def _foot(rows, merges, ncol):
    rows.append([])
    rows.append([("원픽 WONPICK · %s · 조달청·나라장터와 무관한 민간 서비스예요. 공고 내용은 꼭 원문에서 확인하세요." % HOME, "muted")])
    merges.append("A%d:%s%d" % (len(rows), bizone._col(ncol - 1), len(rows)))


# (제목, 너비, 종류)  종류: dday / center / text / num / link / small
BID_SHEET = [("마감", 8, "dday"), ("구분", 6, "center"), ("공고명 (누르면 원문)", 50, "link"), ("금액(원)", 17, "num"),
             ("수요기관", 20, "text"), ("공고기관", 20, "small"), ("입찰마감", 15, "center"), ("개찰", 15, "center"),
             ("계약방법", 10, "center"), ("출처", 9, "center"), ("공고번호", 19, "small"), ("일치 단어", 12, "small")]
PRE_SHEET = [("의견마감", 9, "dday"), ("구분", 6, "center"), ("품명·사업명 (누르면 규격서·원문)", 50, "link"), ("배정예산(원)", 17, "num"),
             ("실수요기관", 20, "text"), ("발주기관", 20, "small"), ("접수일시", 15, "center"), ("의견등록마감", 15, "center"),
             ("담당자", 9, "center"), ("전화", 14, "center"), ("출처", 9, "center"), ("등록번호", 17, "small"), ("일치 단어", 12, "small")]
AWARD_SHEET = [("개찰일시", 15, "center"), ("구분", 6, "center"), ("공고명", 50, "text"), ("낙찰업체", 20, "text"),
               ("낙찰금액(원)", 17, "num"), ("낙찰률", 9, "center"), ("참가업체", 9, "num"), ("수요기관", 20, "small"),
               ("출처", 9, "center"), ("공고번호", 19, "small"), ("일치 단어", 12, "small")]


RIVAL_SHEET = [("개찰일시", 15, "center"), ("경쟁사", 20, "text"), ("공고명", 50, "text"), ("수요기관", 20, "text"),
               ("낙찰금액(원)", 17, "num"), ("낙찰률", 9, "center"), ("참가업체", 9, "num"), ("비고", 18, "small")]


def _rival_vals(e, today):
    note = " · ".join(x for x in ("처음 낙찰한 기관" if e.get("first") else "", "개찰 1순위·심사 전" if e.get("rank1") else "") if x)
    return [_short(e.get("opened")), e.get("rival", ""), e.get("title", ""), e.get("agency", ""), e.get("amount") or "",
            _rate(e.get("rate")) if e.get("rate") else "", e.get("bidders") or "", note]


def _bid_vals(it, today):
    return [dday(it.get("bidClseDt"), today), it.get("_구분", ""), (str(it.get("bidNtceNm", "")).strip(), _url(it.get("bidNtceDtlUrl"))),
            bizone.item_amount(it) or "", it.get("dminsttNm", ""), it.get("ntceInsttNm", ""), _short(it.get("bidClseDt")),
            _short(it.get("opengDt")), it.get("cntrctCnclsMthdNm", ""), _src(it), _bid_no(it), it.get("_일치", "")]


def _pre_vals(it, today):
    return [dday(it.get("opninRgstClseDt"), today), it.get("_구분", ""),
            (str(it.get("prdctClsfcNoNm", "")).strip(), _url(bizone.fix_url(it.get("specDocFileUrl1")))), bizone.item_amount(it) or "",
            it.get("rlDminsttNm", ""), it.get("orderInsttNm", ""), _short(it.get("rcptDt")), _short(it.get("opninRgstClseDt")),
            it.get("ofclNm", ""), it.get("ofclTelNo", ""), _src(it), bizone.notice_no(it), it.get("_일치", "")]


def _award_vals(it, today):
    return [_short(it.get("rlOpengDt")), it.get("_구분", ""), str(it.get("bidNtceNm", "")).strip(), it.get("bidwinnrNm", ""),
            it.get("sucsfbidAmt", ""), _rate(it.get("sucsfbidRate")), it.get("prtcptCnum", ""), it.get("dminsttNm", ""),
            _src(it), _bid_no(it), it.get("_일치", "")]


def _dday_style(left, z):
    if left is None:
        return "dday" + z
    if left < 0:
        return "closed" + z
    if left <= URGENT_DAYS:
        return "hot"
    if left <= 7:
        return "warm"
    return "dday" + z


def _data_sheet(name, spec, items, vals, today, when, sub, tab):
    n = len(spec)
    rows, merges = [], []
    heights = _top(rows, merges, n, when, "%s %d건" % (name, len(items)), sub)
    rows.append([(t, "head") for t, _, _ in spec])
    head = len(rows)
    heights[head] = 28
    for i, it in enumerate(items):
        z = "_z" if i % 2 else ""
        row, lines = [], 1
        for (t, w, kind), v in zip(spec, vals(it, today)):
            if kind == "dday":
                label, left = v
                row.append((label, _dday_style(left, z)))
            elif kind == "link":
                text, url = v
                row.append((text, ("link" if url else "text") + z, url))
                lines = max(lines, _lines(text, w))
            else:
                row.append((v, kind + z))
                if kind in ("text", "small"):
                    lines = max(lines, _lines(v, w))
        rows.append(row)
        heights[len(rows)] = max(24, min(3, lines) * 14 + 8)
    if not items:
        rows.append([("오늘은 조건에 맞는 %s가 없어요." % name, "text")] + [("", "text")] * (n - 1))
        merges.append("A%d:%s%d" % (len(rows), bizone._col(n - 1), len(rows)))
        heights[len(rows)] = 28
    last = len(rows)
    _foot(rows, merges, n)
    return {"name": name, "widths": [w for _, w, _ in spec], "rows": rows, "freeze": head, "print_rows": head, "logo": True,
            "filter": (head, n, last) if items else None, "merges": merges, "heights": heights, "tab": tab}


def summary(m, got, today):
    """메일·요약 시트 공통 숫자"""
    bids = got.get("bid") or []
    urgent = [it for it in bids if (lambda d: d is not None and 0 <= d <= URGENT_DAYS)(dday(it.get("bidClseDt"), today)[1])]
    per = {}
    for key in ("bid", "pre", "award"):
        for it in got.get(key) or []:
            for w in str(it.get("_일치", "")).split(", "):
                if w and w != "*":
                    per.setdefault(w, {"bid": 0, "pre": 0, "award": 0})[key] += 1
    return {"bid": len(bids), "pre": len(got.get("pre") or []) if "pre" in got else None,
            "award": len(got.get("award") or []) if "award" in got else None, "urgent": urgent, "per": per}


SUM_WIDTHS = [11, 14, 14, 14, 14, 14, 14, 16]


def _spans(rows, merges, cells):
    """[(값, 스타일, 칸 수[, 링크])…] 을 한 줄로 — 여러 칸 차지하면 병합(병합 칸에도 같은 스타일 = 테두리)"""
    row, col, r = [], 0, len(rows) + 1
    for cell in cells:
        v, st, span = cell[0], cell[1], cell[2]
        row.append((v, st, cell[3]) if len(cell) > 3 else (v, st))
        row += [("", st)] * (span - 1)
        if span > 1:
            merges.append("%s%d:%s%d" % (bizone._col(col), r, bizone._col(col + span - 1), r))
        col += span
    rows.append(row)


def write_member_book(path, m, got, today, period, cond):
    """회원 한 명의 합친 엑셀. got = {'bid': [...], 'pre': [...](받는 회원만), 'award': [...](있을 때만)}"""
    sm = summary(m, got, today)
    when = "%s(%s)" % (today.strftime("%Y-%m-%d"), WEEK[today.weekday()])
    keys = [k for k in ("bid", "pre", "award") if k in got]
    ncol = len(SUM_WIDTHS)
    rows, merges = [], []
    name = m.get("name", "")
    heights = _top(rows, merges, ncol, when, "%s 맞춤 조달정보" % (name + "님의" if name else "오늘의"),
                   "원픽 맞춤 조달정보 · %s · 수집 %s" % (when, period))
    rows.append([])
    heights[len(rows)] = 10
    # 숫자 타일
    tiles = [(SHEET_LABEL[k], sm[k], "tile") for k in keys] + [("마감 %d일 이내" % URGENT_DAYS, len(sm["urgent"]),
                                                                 "tile_hot" if sm["urgent"] else "tile")]
    spans = {1: [8], 2: [4, 4], 3: [3, 3, 2], 4: [2, 2, 2, 2]}[len(tiles)]
    _spans(rows, merges, [(t, "tile_label", s) for (t, _, _), s in zip(tiles, spans)])
    heights[len(rows)] = 22
    _spans(rows, merges, [(v, st, s) for (_, v, st), s in zip(tiles, spans)])
    heights[len(rows)] = 46
    rows.append([])
    # 마감 가까운 입찰공고
    soon = sorted([it for it in got.get("bid") or [] if (lambda d: d is not None and d >= 0)(dday(it.get("bidClseDt"), today)[1])],
                  key=lambda it: str(it.get("bidClseDt") or "9"))[:5]
    rows.append([("마감이 가까운 입찰공고", "section")])
    heights[len(rows)] = 26
    _spans(rows, merges, [("마감", "head", 1), ("공고명 (누르면 원문)", "head", 4), ("수요기관", "head", 2), ("금액(원)", "head", 1)])
    heights[len(rows)] = 24
    for i, it in enumerate(soon):
        z = "_z" if i % 2 else ""
        label, left = dday(it.get("bidClseDt"), today)
        title, url = str(it.get("bidNtceNm", "")).strip(), _url(it.get("bidNtceDtlUrl"))
        _spans(rows, merges, [(label, _dday_style(left, z), 1), (title, ("link" if url else "text") + z, 4, url),
                              (it.get("dminsttNm", ""), "text" + z, 2), (bizone.item_amount(it) or "", "num" + z, 1)])
        heights[len(rows)] = max(24, min(3, max(_lines(title, 54), _lines(it.get("dminsttNm", ""), 26))) * 14 + 8)
    if not soon:
        _spans(rows, merges, [("오늘은 마감 전인 입찰공고가 없어요.", "text", ncol)])
        heights[len(rows)] = 26
    rows.append([])
    # 받은 조건
    rows.append([("받은 조건", "section")])
    heights[len(rows)] = 26
    for label, value in (("회원", "%s (%s)" % (name, m.get("code", ""))), ("수집 기간", period),
                         ("포함 단어", "전부" if m.get("all") else ", ".join(m.get("include") or [])),
                         ("제외 단어", ", ".join(m.get("exclude") or []) or "없음"),
                         ("공고 구분", "·".join(m.get("kinds") or []) + (" (사전규격 포함)" if "pre" in got else ""))):
        _spans(rows, merges, [(label, "label", 1), (value, "value", ncol - 1)])
        heights[len(rows)] = max(22, min(3, _lines(value, 100)) * 14 + 6)
    # 일치 단어별 건수
    if sm["per"]:
        rows.append([])
        rows.append([("일치 단어별 건수", "section")])
        heights[len(rows)] = 26
        w = 2
        _spans(rows, merges, [("단어", "head", 2)] + [(SHEET_LABEL[k], "head", w) for k in keys])
        heights[len(rows)] = 24
        for i, (word, c) in enumerate(sorted(sm["per"].items(), key=lambda x: (-sum(x[1].values()), x[0]))):
            z = "_z" if i % 2 else ""
            _spans(rows, merges, [(word, "text" + z, 2)] + [(c[k], "num" + z, w) for k in keys])
            heights[len(rows)] = 22
    rows.append([])
    rows.append([("아래 시트 탭(%s)에 전체 목록이 있어요 · 공고명을 누르면 원문(나라장터·LH·국방전자조달)이 열려요"
                  % "·".join([SHEET_LABEL[k] for k in keys] + (["경쟁사 낙찰"] if got.get("rival") else [])), "muted")])
    merges.append("A%d:%s%d" % (len(rows), bizone._col(ncol - 1), len(rows)))
    _foot(rows, merges, ncol)
    sheets = [{"name": "요약", "widths": SUM_WIDTHS, "rows": rows, "merges": merges, "selected": True, "tab": BRAND,
               "heights": heights, "logo": True}]
    sub = "수집 %s · 포함 %s" % (period, "전부" if m.get("all") else ", ".join(m.get("include") or []))
    sheets.append(_data_sheet("입찰공고", BID_SHEET, got.get("bid") or [], _bid_vals, today, when,
                              sub + " · 입찰마감 빠른 순 · 빨강 = 마감 %d일 이내, 주황 = 7일 이내" % URGENT_DAYS, BRAND))
    if "pre" in got:
        sheets.append(_data_sheet("사전규격", PRE_SHEET, got["pre"], _pre_vals, today, when, sub + " · 의견마감 빠른 순", "00A57A"))
    if "award" in got:
        sheets.append(_data_sheet("낙찰결과", AWARD_SHEET, got["award"], _award_vals, today, when, sub + " · 최근 개찰 먼저", "FFB020"))
    if got.get("rival"):                            # 경쟁사 낙찰 최근 7일 (rivals.sheet_items)
        sheets.append(_data_sheet("경쟁사 낙찰", RIVAL_SHEET, got["rival"], _rival_vals, today, when,
                                  "앱에서 등록한 경쟁사의 최근 7일 낙찰 · 최근 개찰 먼저 · LH 는 개찰 1순위(심사 전)", "0B8F72"))
    write_pretty(path, sheets)
    return sm


# ======================================================================= 메일 본문
def _e(s):
    return html.escape(str(s or ""), quote=True)


def _won(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return ""
    if v >= 100000000:
        eok, man = divmod(v, 100000000)
        man //= 10000
        return "%s억%s원" % ("{:,}".format(eok), " %s만" % "{:,}".format(man) if man else "")
    if v >= 10000:
        return "%s만원" % "{:,}".format(v // 10000)
    return "{:,}원".format(v)


def _item_rows(items, kind, today, limit):
    out = []
    for it in items[:limit]:
        if kind == "bid":
            label, left = dday(it.get("bidClseDt"), today)
            title, url = str(it.get("bidNtceNm", "")).strip(), _url(it.get("bidNtceDtlUrl"))
            meta = " · ".join(x for x in (it.get("dminsttNm") or it.get("ntceInsttNm"), _won(bizone.item_amount(it)),
                                          "마감 " + _short(it.get("bidClseDt"))) if x)
        else:
            label, left = dday(it.get("opninRgstClseDt"), today)
            title, url = str(it.get("prdctClsfcNoNm", "")).strip(), _url(bizone.fix_url(it.get("specDocFileUrl1")))
            meta = " · ".join(x for x in (it.get("rlDminsttNm") or it.get("orderInsttNm"), _won(bizone.item_amount(it)),
                                          "의견마감 " + _short(it.get("opninRgstClseDt"))) if x)
        hot = left is not None and 0 <= left <= URGENT_DAYS
        badge = ('<span style="display:inline-block;min-width:44px;text-align:center;padding:3px 6px;border-radius:6px;font-size:12px;'
                 'font-weight:700;background-color:%s;color:%s">%s</span>' % ("#FFE9EA" if hot else "#F1EFFF", "#E5484D" if hot else "#5B47F0",
                                                                        _e(label or "-")))
        t = ('<a href="%s" style="color:#140F3D;text-decoration:none;font-weight:600">%s</a>' % (_e(url), _e(title))) if url else _e(title)
        out.append('<tr><td style="padding:10px 8px 10px 0;vertical-align:top;width:56px">%s</td>'
                   '<td style="padding:10px 0;border-bottom:1px solid #E6E4F2"><div style="font-size:14px;line-height:1.45">%s</div>'
                   '<div style="font-size:12px;color:#55516E;margin-top:3px">%s</div></td></tr>' % (badge, t, _e(meta)))
    return "".join(out)


def _fav_html(fav):
    """'★ 내 즐겨찾기 소식' 칸 (favorites.mail_news 줄)"""
    if not fav:
        return ""
    colors = {"정정": "#B07600", "취소": "#E5484D", "본공고": "#5B47F0", "개찰결과": "#00A57A", "비슷한 공고": "#0B8F72"}
    rows = "".join(
        '<tr><td style="padding:9px 0;border-top:1px solid #EFE3B8;vertical-align:top;width:64px">'
        '<span style="display:inline-block;padding:2px 8px;border-radius:999px;background-color:%s;color:#FFFFFF;font-size:11px;font-weight:700;white-space:nowrap">%s</span></td>'
        '<td style="padding:9px 0 9px 8px;border-top:1px solid #EFE3B8;font-size:14px;line-height:1.5">'
        '<b>%s</b><div style="font-size:12px;color:#55516E">%s</div></td></tr>'
        % (colors.get(x["tag"], "#E5484D"), _e(x["tag"]), _e(x["title"]), _e(x.get("text", ""))) for x in fav)
    return ('<div style="margin:22px 0 0;padding:14px 16px 6px;border-radius:12px;background-color:#FFF9E6;border:1px solid #F2E2A6">'
            '<div style="font-size:15px;font-weight:800;color:#140F3D">★ 내 즐겨찾기 소식</div>'
            '<div style="font-size:12px;color:#55516E;margin:2px 0 6px">앱에서 알림 받기로 찜한 공고예요. 급한 소식은 앱 푸시로도 바로 알려 드려요.</div>'
            '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0">%s</table></div>' % rows)


def _brief_card(b, today):
    """즐겨찾기 한 건의 입찰 준비 자료 카드 (favorites.brief) — 위 핵심 숫자 칸 3개, 아래 표(이름 | 값)"""
    import favorites
    won = favorites.won
    INK, SUB, LINE, SOFT, BRAND = "#140F3D", "#4A4668", "#ECEAF5", "#F6F4FF", "#5B47F0"
    dd, left = dday(b.get("deadline"), today)
    urgent = left is not None and 0 <= left <= URGENT_DAYS
    badge = ("의견 " if b["pre"] else "") + (dd or "-")

    def tiles(cells, accent=BRAND):
        tds = "".join('<td width="%d%%" style="padding:3px;vertical-align:top"><div style="background-color:%s;border-radius:10px;padding:10px 8px;text-align:center">'
                      '<div style="font-size:12px;color:%s">%s</div><div style="font-size:16px;font-weight:800;color:%s;margin-top:3px;line-height:1.3">%s</div></div></td>'
                      % (100 // len(cells), SOFT, SUB, _e(l), c or accent, _e(v)) for l, v, c in cells)
        return '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0" style="margin-top:12px"><tr>%s</tr></table>' % tds

    def head(t):
        return '<div style="margin-top:16px;padding-bottom:6px;border-bottom:2px solid %s;font-size:14px;font-weight:800;color:%s">%s</div>' % (BRAND, INK, t)

    def rows(pairs):
        trs = "".join('<tr><td style="padding:8px 10px 8px 0;border-bottom:1px solid %s;font-size:13px;color:%s;width:96px;vertical-align:top;white-space:nowrap">%s</td>'
                      '<td style="padding:8px 0;border-bottom:1px solid %s;font-size:14px;color:%s;line-height:1.5">%s</td></tr>'
                      % (LINE, SUB, _e(l), LINE, INK, v) for l, v in pairs if v)
        return '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0">%s</table>' % trs if trs else ""

    sec = []
    amt = won(b.get("amount")) if b.get("amount") else ""
    sched = dict(b["schedule"])
    # 핵심 숫자 칸
    if b["pre"]:
        cells = [("의견 등록 마감", sched.get("의견 등록 마감", "-"), "#E5484D" if urgent else None),
                 (b.get("amount_label") or "배정예산", amt or "-", None),
                 ("본공고", "올라옴" if any("이미" in x for x in b["conds"]) else "대기 중", "#0B8F72")]
    else:
        third = ("낙찰하한율", b["low"] + "%", None) if b.get("low") else \
                ("평가 비중", b["weights"], None) if b.get("weights") else ("계약방법", b.get("method") or "-", None)
        cells = [("입찰 마감", sched.get("입찰 마감", "-"), "#E5484D" if urgent else None),
                 (b.get("amount_label") or "금액", amt or "-", None), third]
    sec.append(tiles(cells))
    # 일정·조건 표
    pairs = [(l, "<b>%s</b>" % _e(v)) for l, v in b["schedule"] if l not in ("입찰 마감", "의견 등록 마감")]
    if b["pre"]:
        pairs += [("본공고", _e(x)) for x in b["conds"]]
    else:
        pairs += [("낙찰방법", _e(b.get("sucs", ""))), ("평가 비중", _e(b.get("weights", "")) if b.get("low") else ""),
                  ("참가 조건", _e(" · ".join(b.get("terms") or [])))]
    pairs.append(("담당자", _e(b.get("contact", ""))))
    if b["nfiles"]:
        first = b["files"][0]
        pairs.append(("첨부", '<a href="%s" style="color:%s;font-weight:700">%s 내려받기</a>%s'
                      % (_e(first[1]), BRAND, "규격서" if b["pre"] else "공고문",
                         (' <span style="color:%s">외 %d개는 원문에서</span>' % (SUB, b["nfiles"] - 1)) if b["nfiles"] > 1 else "")))
    t = rows(pairs)
    if t:
        sec.append(head("일정 · 조건") + t)
    # 통계
    if b.get("locked"):
        sec.append(head("이 기관 낙찰 경향 · 참고 투찰 범위") +
                   '<div style="margin-top:8px;font-size:14px;color:%s">🔒 월간·연간 요금제에서 보여 드려요. <a href="%s#renew" style="color:%s;font-weight:700">연장신청 ›</a></div>' % (SUB, HOME, BRAND))
    else:
        st = b.get("stats")
        if st:
            sec.append(head("이 기관은 보통 어떻게 낙찰됐나 <span style=\"font-weight:400;font-size:12px;color:%s\">%s 낙찰 %d건 기준</span>"
                            % (SUB, _e(st["cat"] or ""), st["n"])))
            sec.append(tiles([("낙찰률 (가운데 값)", ("%.2f%%" % st["rateMed"]) if st.get("rateMed") else "-", None),
                              ("참가업체 (보통)", ("%.0f곳" % st["bidders"]) if st.get("bidders") else "-", None),
                              ("1곳만 입찰", ("%.0f%%" % st["solo"]) if st.get("solo") is not None else "-", None)], accent=INK))
            if st["top"]:
                sec.append('<div style="margin-top:8px;font-size:13px;color:%s">자주 낙찰된 곳 · <b style="color:%s">%s</b></div>'
                           % (SUB, INK, _e(", ".join("%s %d건" % (n, c) for n, c in st["top"]))))
        p = b.get("past")
        if p:
            bits = [x for x in (p.get("winner"), won(p.get("amount")), ("낙찰률 %.2f%%" % p["rate"]) if p.get("rate") else "",
                                ("%d곳 참가" % p["bidders"]) if p.get("bidders") else "") if x]
            sec.append(head("지난번 비슷한 사업") +
                       '<div style="margin-top:8px;font-size:14px;line-height:1.6;color:%s">%s <span style="color:%s;font-size:12px">(%s 개찰)</span><br><b>→ %s</b></div>'
                       % (INK, _e(p["title"]), SUB, _e(str(p.get("opened", ""))[:10]), _e(" · ".join(bits))))
        if b.get("band"):
            lo, hi = b["band"]
            sec.append('<div style="margin-top:16px;padding:14px 16px;border-radius:12px;background-color:#E3F8F1;border:1px solid #A8E6D2">'
                       '<div style="font-size:13px;font-weight:800;color:#0B8F72">💡 참고 투찰 범위</div>'
                       '<div style="font-size:19px;font-weight:800;color:%s;margin-top:4px">%s ~ %s</div>'
                       '<div style="font-size:12px;line-height:1.55;color:%s;margin-top:4px">추정가격+부가세 %s × 이 기관 낙찰률 가운데 절반(%.2f~%.2f%%). '
                       '지난 통계로 본 참고값이에요 — 실제 금액은 기초금액·복수예비가격·하한율로 정해지니 꼭 원문을 확인하세요.</div></div>'
                       % (INK, _e(won(lo)), _e(won(hi)), SUB, _e(won(b["base"])), b["stats"]["rateLo"], b["stats"]["rateHi"]))
        elif not b["pre"] and b.get("price_weight") and b.get("stats") and not b.get("low"):
            sec.append('<div style="margin-top:16px;padding:12px 16px;border-radius:12px;background-color:#E3F8F1;font-size:14px;color:%s">'
                       '💡 가격 비중이 %s%%인 협상 계약이에요 — 금액보다 <b>제안서·기술평가</b>가 당락을 가려요.</div>' % (INK, _e(b["price_weight"])))
    link = ('<a href="%s" style="display:block;margin-top:16px;padding:12px 0;border-radius:10px;background-color:%s;color:#FFFFFF;'
            'font-size:15px;font-weight:700;text-decoration:none;text-align:center">%s ›</a>'
            % (_e(b["url"]), BRAND, "규격서·원문 보기" if b["pre"] else "원문 보기") if b.get("url") else "")
    return ('<div style="margin-top:16px;padding:18px 18px 20px;border-radius:14px;background-color:#FFFFFF;border:1px solid #DCD8EE">'
            '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr>'
            '<td style="vertical-align:top"><span style="display:inline-block;padding:2px 8px;border-radius:6px;background-color:%s;color:%s;font-size:12px;font-weight:700">%s</span>'
            '<div style="font-size:17px;font-weight:800;line-height:1.45;color:%s;margin-top:6px">%s</div>'
            '<div style="font-size:13px;color:%s;margin-top:4px">%s</div></td>'
            '<td style="vertical-align:top;text-align:right;width:76px"><span style="display:inline-block;padding:5px 10px;border-radius:999px;'
            'background-color:%s;color:#FFFFFF;font-size:14px;font-weight:800;white-space:nowrap">%s</span></td></tr></table>'
            '%s%s</div>'
            % ("#E3F8F1" if b["pre"] else "#F1EFFF", "#0B8F72" if b["pre"] else BRAND, "사전규격" if b["pre"] else "입찰공고",
               INK, _e(b["title"]), SUB, _e(" · ".join(x for x in (b.get("agency", ""), ("공고번호 " + b["no"]) if b.get("no") else "") if x)),
               "#E5484D" if urgent else BRAND, _e(badge), "".join(sec), link))


def _brief_html(full, rest, today):
    """'★ 내 즐겨찾기 공고 — 입찰 준비 자료' 칸"""
    if not full:
        return ""
    more = ""
    if rest:
        more = ('<div style="margin-top:14px;font-size:14px;line-height:1.8;color:#140F3D"><b>그 밖의 찜한 공고</b><br>'
                + "<br>".join("· [%s] %s" % (_e(dday(d, today)[0] or "-"), _e(t)) for t, d in rest[:7])
                + ("<br>· 외 %d건은 앱 ★즐겨찾기에서 볼 수 있어요." % (len(rest) - 7) if len(rest) > 7 else "") + "</div>")
    return ('<div style="margin:26px 0 0;padding:16px 16px 18px;border-radius:14px;background-color:#F6F4FF">'
            '<div style="font-size:18px;font-weight:800;color:#140F3D">📋 찜한 공고 입찰 준비 자료</div>'
            '<div style="font-size:13px;color:#4A4668;margin-top:4px">🔔 알림 받기로 찜한 공고 중 마감이 가까운 %d건을 정리했어요.</div>'
            '%s%s</div>' % (len(full), "".join(_brief_card(b, today) for b in full), more))


def _rival_html(rv):
    """'🏆 경쟁사 낙찰' 칸 (rivals.mail_news 줄)"""
    if not rv:
        return ""
    rows = "".join(
        '<tr><td style="padding:9px 0;border-top:1px solid #CDEEE2;font-size:14px;line-height:1.5">'
        '<span style="display:inline-block;padding:2px 8px;border-radius:999px;background-color:#0B8F72;color:#FFFFFF;font-size:11px;'
        'font-weight:700;white-space:nowrap">%s</span> <b>%s</b>'
        '<div style="font-size:12px;color:#55516E">%s · %s</div></td></tr>'
        % (_e(x.get("rival", "")), _e(x.get("title", "")), _e(x.get("agency", "")), _e(x.get("text", ""))) for x in rv[:10])
    more = ('<div style="font-size:12px;color:#55516E;padding:4px 0 8px">외 %d건은 앱 \'🏆 경쟁사\'에서 볼 수 있어요.</div>' % (len(rv) - 10)
            if len(rv) > 10 else "")
    return ('<div style="margin:22px 0 0;padding:14px 16px 6px;border-radius:12px;background-color:#E3F8F1;border:1px solid #B7E8D6">'
            '<div style="font-size:15px;font-weight:800;color:#140F3D">🏆 경쟁사 낙찰</div>'
            '<div style="font-size:12px;color:#55516E;margin:2px 0 6px">앱에서 등록한 경쟁사가 새로 낙찰받은 사업이에요.</div>'
            '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0">%s</table>%s</div>' % (rows, more))


def build_mail(rec, m, got, today, stop=None, fav=None, brief=None, rival=None):
    """(제목, 텍스트 본문, HTML 본문). fav = 즐겨찾기 소식(favorites.mail_news), rival = 경쟁사 낙찰(rivals.mail_news).
    맞춤 공고 없이 소식만이면 짧은 메일"""
    sm = summary(m, got, today)
    only_fav = bool(fav or rival) and not any(got.get(k) for k in ("bid", "pre", "award"))
    when = "%d월 %d일(%s)" % (today.month, today.day, WEEK[today.weekday()])
    parts = ["입찰공고 %d건" % sm["bid"]]
    if sm["pre"] is not None:
        parts.append("사전규격 %d건" % sm["pre"])
    if sm["award"] is not None:
        parts.append("낙찰결과 %d건" % sm["award"])
    subject = "[원픽] %s 맞춤 조달정보 — %s" % (when, " · ".join(parts))
    if fav:
        subject += " · ★즐겨찾기 소식 %d건" % len(fav)
    if rival:
        subject += " · 🏆경쟁사 낙찰 %d건" % len(rival)
    if only_fav:
        subject = "[원픽] %s %s" % (when, " · ".join(x for x in ("즐겨찾기 소식 %d건" % len(fav) if fav else "",
                                                                 "경쟁사 낙찰 %d건" % len(rival) if rival else "") if x))
    name = rec.get("name", "") or m.get("name", "")
    person = rec.get("person", "")
    hello = "%s %s님" % (name, person) if person else "%s 담당자님" % name
    # 마감 빠른 순 (이미 마감 지난 건 뒤로)
    bids = sorted(got.get("bid") or [], key=lambda it: (dday(it.get("bidClseDt"), today)[1] is None or
                                                        dday(it.get("bidClseDt"), today)[1] < 0, str(it.get("bidClseDt") or "9")))
    pres = sorted(got.get("pre") or [], key=lambda it: (dday(it.get("opninRgstClseDt"), today)[1] is None or
                                                        dday(it.get("opninRgstClseDt"), today)[1] < 0, str(it.get("opninRgstClseDt") or "9")))
    renew = ""
    if stop and 0 <= (stop - today).days <= 7:
        renew = ('<div style="margin:18px 0 0;padding:14px 16px;border-radius:12px;background-color:#FFF6E5;color:#7A5200;font-size:13px">'
                 '이용기간이 <b>%s</b>에 끝나요. 계속 받아보시려면 <a href="%s#renew" style="color:#5B47F0;font-weight:700">연장신청</a>을 해 주세요.'
                 '</div>' % (_e((stop - datetime.timedelta(days=1)).strftime("%Y-%m-%d")), HOME))
    if m.get("results") is False:                  # 무료 요금제 안내 (bizone.plan_limit)
        cut = (m.get("limited") or {}).get("keywords") or []
        renew += ('<div style="margin:12px 0 0;padding:14px 16px;border-radius:12px;background-color:#F1EFFF;color:#2A2560;font-size:13px">'
                  '무료 체험은 관심 키워드 %d개와 입찰공고만 보내 드려요%s. 사전규격·낙찰결과까지 받으시려면 '
                  '<a href="%s#renew" style="color:#5B47F0;font-weight:700">월간·연간으로 연장</a>해 주세요.</div>'
                  % (bizone.FREE_KEYWORDS, _e(" (적용 안 된 키워드: %s)" % ", ".join(cut)) if cut else "", HOME))
    tiles = "".join(
        '<td style="padding:4px"><div style="background-color:#F1EFFF;border-radius:12px;padding:14px 6px;text-align:center">'
        '<div style="font-size:12px;color:#55516E">%s</div><div style="font-size:26px;font-weight:800;color:%s;margin-top:2px">%s</div>'
        '</div></td>' % (lbl, color, _e(v))
        for lbl, v, color in [("입찰공고", sm["bid"], "#5B47F0"), ("사전규격", sm["pre"], "#00A57A"),
                              ("낙찰결과", sm["award"], "#B07600"), ("마감 %d일 이내" % URGENT_DAYS, len(sm["urgent"]), "#E5484D")]
        if v is not None)
    sec = ""
    if bids:
        sec += ('<h3 style="font-size:15px;margin:26px 0 4px;color:#140F3D">마감 빠른 입찰공고</h3><table role="presentation" '
                'width="100%%" cellspacing="0" cellpadding="0">%s</table>' % _item_rows(bids, "bid", today, 7))
        if len(bids) > 7:
            sec += '<div style="font-size:12px;color:#55516E;margin-top:6px">외 %d건은 첨부한 엑셀에 있어요.</div>' % (len(bids) - 7)
    if pres:
        sec += ('<h3 style="font-size:15px;margin:26px 0 4px;color:#140F3D">새 사전규격</h3><table role="presentation" '
                'width="100%%" cellspacing="0" cellpadding="0">%s</table>' % _item_rows(pres, "pre", today, 5))
        if len(pres) > 5:
            sec += '<div style="font-size:12px;color:#55516E;margin-top:6px">외 %d건은 첨부한 엑셀에 있어요.</div>' % (len(pres) - 5)
    cond = "포함: %s" % ("전부" if m.get("all") else ", ".join(m.get("include") or []))
    if m.get("exclude"):
        cond += " / 제외: " + ", ".join(m["exclude"])
    cond += " / " + "·".join(m.get("kinds") or [])
    sec = _fav_html(fav) + _rival_html(rival) + (_brief_html(brief[0], brief[1], today) if brief else "") + sec
    intro = "찜해 두신 공고와 경쟁사 소식을 알려 드려요." if only_fav else "오늘 조건에 맞는 공고를 정리해 드려요."
    box = ('<span style="color:#55516E">오늘은 조건에 맞는 새 공고가 없어 소식만 보내 드려요. 받는 조건 · %s</span>' % _e(cond)
           if only_fav else
           '📎 <b>전체 목록은 첨부한 엑셀</b>에 있어요 — 요약 · 입찰공고 · 사전규격 · 낙찰결과 시트.<br>'
           '<span style="color:#55516E">받는 조건 · %s</span>' % _e(cond))
    if only_fav:
        tiles = ""
    body = (
        '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>%s</title></head>'
        '<body style="margin:0;padding:0;background-color:#FAF9FF;font-family:\'Apple SD Gothic Neo\',\'Malgun Gothic\',\'맑은 고딕\',sans-serif;color:#140F3D">'
        '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0" style="background-color:#FAF9FF"><tr><td align="center" style="padding:24px 12px">'
        '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0" style="max-width:640px;background-color:#FFFFFF;border-radius:16px;'
        'border:1px solid #E6E4F2;overflow:hidden">'
        '<tr><td style="padding:18px 28px 16px;background-color:#FFFFFF">'
        '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr><td style="vertical-align:middle">'
        '<a href="%s" target="_blank" rel="noopener" style="display:inline-block;text-decoration:none;color:#140F3D;font-size:22px;font-weight:800">'
        '<img src="%s" width="180" height="44" alt="원픽" border="0" style="display:block;border:0;outline:none;width:180px;height:44px"></a></td>'
        # 메일 앱 중에는 그림을 누르면 링크 대신 그림 보기로 여는 곳(네이버 등)이 있어 글자 링크도 둠
        '<td style="vertical-align:middle;text-align:right"><a href="%s" target="_blank" rel="noopener" '
        'style="display:inline-block;padding:7px 12px;border-radius:999px;border:1px solid #DCD8EE;color:#5B47F0;font-size:13px;font-weight:700;'
        'text-decoration:none;white-space:nowrap">홈페이지 ›</a></td></tr></table>'
        '</td></tr>'
        '<tr><td bgcolor="#5B47F0" style="background-color:#5B47F0;padding:24px 28px;color:#FFFFFF">'
        '<div style="font-size:13px;color:#E4DFFF">원픽 조달정보 알림</div>'
        '<div style="font-size:22px;font-weight:800;margin-top:4px">%s 맞춤 조달정보</div></td></tr>'
        '<tr><td style="padding:24px 28px">'
        '<p style="margin:0 0 16px;font-size:15px">%s, %s</p>'
        '<table role="presentation" width="100%%" cellspacing="0" cellpadding="0"><tr>%s</tr></table>'
        '%s%s'
        '<div style="margin-top:24px;padding:14px 16px;border-radius:12px;background-color:#F1EFFF;font-size:13px;line-height:1.6">'
        '%s</div>'
        '</td></tr>'
        '<tr><td style="padding:18px 28px;border-top:1px solid #E6E4F2;font-size:11px;line-height:1.6;color:#55516E">'
        '조건 변경·해지는 <a href="%s" style="color:#5B47F0">wonpick.kr</a> 에서 할 수 있어요. '
        '이 메일은 원픽 서비스 신청 회원에게 매일 저녁 발송됩니다.<br>'
        '원픽 조달정보 알림은 조달청·나라장터와 무관한 민간 서비스이며, 공고 내용은 반드시 원문(나라장터·LH·국방전자조달)으로 확인하세요.'
        '</td></tr></table></td></tr></table></body></html>'
        % (_e(subject), HOME, LOGO, HOME, _e(when), _e(hello), _e(intro), tiles, renew, sec, box, HOME))
    lines = ["%s, %s 맞춤 조달정보입니다." % (hello, when), "", " · ".join(parts), ""]
    if only_fav:
        lines = ["%s, %s 소식입니다." % (hello, when), ""]
    if fav:
        lines.append("★ 내 즐겨찾기 소식")
        for x in fav:
            lines.append("[%s] %s — %s" % (x["tag"], x["title"], x.get("text", "")))
        lines.append("")
    if rival:
        lines.append("🏆 경쟁사 낙찰")
        for x in rival[:10]:
            lines.append("[%s] %s — %s · %s" % (x.get("rival", ""), x.get("title", ""), x.get("agency", ""), x.get("text", "")))
        lines.append("")
    for it in bids[:7]:
        lines.append("[%s] %s — %s" % (dday(it.get("bidClseDt"), today)[0] or "-", str(it.get("bidNtceNm", "")).strip(),
                                      _url(it.get("bidNtceDtlUrl"))))
    for it in pres[:5]:
        lines.append("[사전 %s] %s" % (dday(it.get("opninRgstClseDt"), today)[0] or "-", str(it.get("prdctClsfcNoNm", "")).strip()))
    lines += ["", "받는 조건: " + cond if only_fav else "전체 목록은 첨부한 엑셀 파일에 있어요.\n받는 조건: " + cond, "",
              "— 원픽 조달정보 알림 (조달청·나라장터와 무관한 민간 서비스)", HOME]
    return subject, "\n".join(lines), body


def attach_name(today):
    return "원픽_맞춤조달정보_%s.xlsx" % today.strftime("%Y%m%d")


# ======================================================================= 발송
def _read_back(path):
    """첨부할 합친 엑셀 바이트 (본문에 쓸 공고 목록은 member_items 가 data/ 원본 + 회원 조건으로 다시 계산)"""
    with open(bizone._fs(path), "rb") as f:
        return f.read()


def member_items(m, day, pre=True):
    """오늘 원본(data/bids|prespec|award/YYYYMMDD.json)에서 회원 조건에 맞는 것 — {'bid': [...], 'pre': [...], 'award': [...]}"""
    got = {}
    for key, sub, name_key in (("bid", "bids", "bidNtceNm"), ("pre", "prespec", "prdctClsfcNoNm"), ("award", "award", "bidNtceNm")):
        if key == "pre" and not (pre and m.get("pre")):
            continue
        if key == "award" and m.get("results") is False:          # 무료 요금제는 낙찰결과 없음 (bizone.plan_limit)
            continue
        raw = bizone._jread(os.path.join(bizone.data_dir(), sub, day + ".json"), None)
        if raw is None:
            if key == "bid":
                got[key] = []
            continue
        rows = []
        for it in raw.get("items", []):
            hits = bizone.match(m, it, name_key)
            if hits is not None:
                rows.append(dict(it, _일치=", ".join(hits)))
        got[key] = rows
    return got


def send_one(rec, m, today, path, to=None, fav=None, attach=True, brief=None, rival=None):
    """회원 한 명에게 (또는 to 로 시험) 메일. fav = 그 사람 즐겨찾기 소식, attach=False 면 엑셀 없이(즐겨찾기 소식만). 오류는 mail.MailError"""
    import mail
    day = today.strftime("%Y%m%d")
    m = bizone.plan_limit(m)
    got = member_items(m, day) if attach else {}
    subject, text, body = build_mail(rec, m, got, today, bizone.stop_date(rec), fav=fav, brief=brief, rival=rival)
    files = [(attach_name(today), _read_back(path), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")] if attach else []
    mail.send(to or str(rec.get("email", "")).strip(), subject, text, html=body, attachments=files)
    return subject


def _fav_for(na, rec, to, folder, today=None):
    """받는 주소의 사람(대표·함께 쓰는 사람) 즐겨찾기 소식 — (연락처, 줄들)"""
    import favorites
    u = next((x for x in bizone.member_users(rec, folder) if x["active"] and x["email"].lower() == to.lower()), None)
    if not u or not u["phone"]:
        return "", []
    try:
        return u["phone"], favorites.mail_news(na, rec.get("bizno"), u["phone"], today)
    except Exception:                               # 즐겨찾기 기록 문제로 매일 메일이 멈추면 안 됨
        return "", []


def _rival_for(na, rec, m, today):
    """그 회사의 아직 메일로 안 알린 경쟁사 낙찰 (월간·연간만). 오류면 []"""
    try:
        import rivals
        if not rivals.max_for(rec):
            return []
        return rivals.mail_news(na, rec.get("bizno"), today)
    except Exception:                               # 경쟁사 기록 문제로 매일 메일이 멈추면 안 됨
        return []


def _brief_for(na, rec, m, phone, today):
    """그 사람의 알림 받는 즐겨찾기 '입찰 준비 자료' (자세히 3건, 나머지) — 무료는 통계 잠금. 오류면 None"""
    if not phone:
        return None
    try:
        import favorites
        full, rest = favorites.briefs(na, rec.get("bizno"), phone, today, results=bizone.plan_limit(m).get("results", True))
        return (full, rest) if full else None
    except Exception:                               # 자료 만들기 문제로 매일 메일이 멈추면 안 됨
        return None


def send_daily(res, folder=None, today=None):
    """예약 실행 결과(res = bizone.run 결과) → 회원별 메일. 결과 요약 dict"""
    import mail
    folder = folder or bizone.FOLDER
    today = today or datetime.date.today()
    day = today.strftime("%Y%m%d")
    out = {"sent": 0, "skipped": 0, "noItems": 0, "noEmail": 0, "errors": []}
    import nara_app as na                           # 즐겨찾기 기록(data/app_fav*.json) 읽기·잠금
    if not mail.configured():
        out["error"] = "메일 발송 미설정"
        return out
    if not mail.load().get("daily_on"):
        out["error"] = "회원 메일 꺼짐 (관리자 페이지 ✉️ 메일 발송에서 켜기)"
        return out
    state_path = os.path.join(bizone.data_dir(), STATE_FILE)
    state = bizone._jread(state_path, {})
    state = {k: v for k, v in state.items() if v >= (today - datetime.timedelta(days=7)).strftime("%Y%m%d")}
    recs = {r.get("code"): r for r in bizone.member_rows(folder)}
    members = {m.get("code"): m for m in bizone.load_members(folder, assign=False)[0]}
    for r in res.get("results", []):
        code = r.get("code")
        if r.get("error") or not r.get("mail"):
            continue
        rec, m = recs.get(code), members.get(code)
        if not rec or not m or bizone.member_block(rec, today):
            out["skipped"] += 1
            continue
        if state.get(code) == day:
            out["skipped"] += 1
            continue
        has_items = bool(sum((r.get(k) or {}).get("count", 0) for k in ("bid", "pre", "award")))
        tos = recipients(rec, folder)               # 대표 + 함께 쓰는 사람(연간 요금제, 쉬지 않는 사람)
        favs = {to: _fav_for(na, rec, to, folder, today) for to in tos}
        rival = _rival_for(na, rec, m, today)
        if not has_items and not rival and not any(f for _, f in favs.values()):
            out["noItems"] += 1                     # 오늘 맞춤 공고 0건 + 즐겨찾기 소식 없음 → 메일 안 보냄
            continue
        if not tos:
            out["noEmail"] += 1
            continue
        path = os.path.join(folder, code, r["mail"]["file"])
        ok = 0
        for to in tos:
            phone, fav = favs[to]
            if not has_items and not fav and not rival:   # 공고 없는 날은 즐겨찾기·경쟁사 소식 있는 사람에게만
                continue
            try:
                send_one(rec, m, today, path, to=to, fav=fav, attach=has_items,
                         brief=_brief_for(na, rec, m, phone, today), rival=rival)
            except (mail.MailError, OSError) as e:
                out["errors"].append("%s: %s" % (code, str(e)[:120]))
                if len(out["errors"]) >= 3:         # 설정 문제면 계속 해도 다 실패
                    break
                continue
            ok += 1
            out["sent"] += 1
            if fav:
                out["fav"] = out.get("fav", 0) + 1
                import favorites
                favorites.mark_mailed(na, rec.get("bizno"), phone, {x["k"] for x in fav if x.get("k")})
        if ok:
            state[code] = day
            bizone._jwrite(state_path, state)
            if rival:
                out["rival"] = out.get("rival", 0) + 1
                import rivals
                rivals.mark_mailed(na, rec.get("bizno"), {x["k"] for x in rival if x.get("k")})
        if len(out["errors"]) >= 3:
            break
    return out


def recipients(rec, folder=None):
    """매일 메일 받을 주소 — 대표 먼저, 형식 맞는 것만, 같은 주소 한 번"""
    import mail
    out = []
    for e in bizone.user_emails(rec, folder):
        e = str(e or "").strip()
        if mail.EMAIL_RE.match(e) and e.lower() not in [x.lower() for x in out]:
            out.append(e)
    return out
