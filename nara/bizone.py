# -*- coding: utf-8 -*-
"""
bizone 자동화 — 그날 올라온 입찰공고·사전규격·낙찰정보 '전체'를 한 번 받아 두고, 회원(업체)별 조건으로 걸러 엑셀(xlsx)로 저장

회원 목록: web/blog/bizone/members.xlsx  (첫 시트, 1행 = 열 이름, 2행부터 업체 한 줄씩)
  회원코드 | 업체명 | 포함 | 제외 | 구분 | 금액 | 사전규격 | 사용 | 메모
  - 회원코드: 비워 두면 6자리 일련번호(000001, 000002 …)를 자동 발급해 엑셀에 채워 넣음 (data/members.json 에 기록)
  - 포함: 공고명(사전규격은 품명)에 들어갈 단어, 쉼표로 구분 (* = 전부). 앞에 - 붙이면 제외 단어로도 씀
  - 제외: 공고명에 있으면 빼는 단어 (선택)
  - 구분: 용역/물품/공사/전체 (선택, 기본 용역)       - 금액: 5000만~10억 / 1억~ / ~3억 (선택)
  - 사전규격: Y/N (기본 Y)                          - 사용: Y/N (기본 Y, N 이면 건너뜀)
  처음 실행 때 members.xlsx 가 없으면 예전 *.txt 조건을 옮겨 만들고(없으면 빈 양식), 둘째 시트에 작성 방법을 넣는다.

결과 (폴더·파일 이름은 회원코드 → 한글 파일명 없음)
  bizone/<회원코드>/YYYYMMDD_<회원코드>.xlsx       입찰공고 (공고번호·공고명·입찰마감 …)
  bizone/<회원코드>/YYYYMMDD_<회원코드>_pre.xlsx   사전규격 (등록번호·품명·의견마감·규격문서 …, 열 구성이 다름)
  bizone/<회원코드>/YYYYMMDD_<회원코드>_award.xlsx 낙찰정보 (같은 기간에 '개찰'된 건 · 낙찰업체·낙찰금액·낙찰률 …)
  bizone/_all/YYYYMMDD_all.xlsx, YYYYMMDD_pre_all.xlsx, YYYYMMDD_award_all.xlsx   받은 전체
  원본 JSON: data/bids/, data/prespec/, data/award/ YYYYMMDD.json (비공개, 최근 RAW_PLAIN_DAYS 일은 그대로, 그 전은 .json.gz 로 압축해 영구 보관)
  저장 전에 각 폴더의 지난 날짜 파일을 backup/ 으로 옮김 → 폴더에는 오늘 파일만 (3종 모두)
  낙찰정보(AWARD_PK)가 API 목록에 없거나 조회에 실패하면 낙찰정보만 건너뜀(경고)

기간: 지난 '예약 실행' 끝 ~ 지금 (처음이면 최근 24시간, 최대 7일) — 평일 20:00 예약이면 전날 20시~오늘 20시, 월요일은 금요일 20시부터
예약 실행(main)만 마지막 실행 시각을 기록. 웹 '자동화' 버튼은 같은 기간으로 미리 돌려 보기(오늘 파일을 덮어씀)

웹서비스(nara_app 'automate')·예약 실행(python3 bizone.py)·dev/bizone_export.py 가 같이 쓴다.
"""
import datetime
import json
import os
import re
import stat
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import datadir  # noqa: F401  웹 밖 데이터 폴더(bizone-data) 우선 — 다른 import·FOLDER 계산보다 먼저
import core
import memberdb
import others

FOLDER = os.environ.get("NARA_PRESETS") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bizone")
MEMBERS_FILE = "members.xlsx"
PK = "15129394"      # 입찰공고정보서비스
PRE_PK = "15129437"  # 사전규격정보서비스
KINDS = {"용역": "getBidPblancListInfoServcPPSSrch02",
         "물품": "getBidPblancListInfoThngPPSSrch02",
         "공사": "getBidPblancListInfoCnstwkPPSSrch02"}
PRE_KINDS = {"용역": "getPublicPrcureThngInfoServcPPSSrch",
             "물품": "getPublicPrcureThngInfoThngPPSSrch",
             "공사": "getPublicPrcureThngInfoCnstwkPPSSrch"}
AWARD_PK = "15129397"  # 낙찰정보서비스 (report.py 도 이 값을 씀)
AWARD_KINDS = {"용역": "getScsbidListSttusServcPPSSrch", "물품": "getScsbidListSttusThngPPSSrch",
               "공사": "getScsbidListSttusCnstwkPPSSrch"}
AWARD_DIV = "2"  # 낙찰정보는 개찰일시 기준으로 기간 조회 (입찰공고·사전규격은 1 = 공고·등록일시)
DEFAULT_KINDS = ["용역"]
ALL_DIR, BACKUP_DIR = "_all", "backup"
CODE_RE = re.compile(r"^\d{6}$")
FILE_RE = re.compile(r"^\d{8}_[A-Za-z0-9_]+\.(xlsx|csv)$")
MAX_DAYS = 7  # 나라장터 조회 기간 한도
AMOUNT_KEYS = ("asignBdgtAmt", "presmptPrce", "bdgtAmt", "sucsfbidAmt")  # 낙찰정보는 낙찰금액으로 금액 조건 비교
PK_HOOK = None  # nara_app 이 사용량 카운트용 API 번호를 받으려고 연결 (fn(pk))

# 결과 열: (키, 제목, 너비, 형식)  형식 s 문자열 / n 금액 / u 링크
BID_COLS = [("_구분", "구분", 6, "s"), ("_출처", "출처", 9, "s"), ("_일치", "일치 단어", 14, "s"), ("bidNtceNo", "공고번호", 15, "s"),
            ("bidNtceOrd", "차수", 5, "s"), ("bidNtceNm", "공고명", 60, "s"), ("ntceInsttNm", "공고기관", 24, "s"),
            ("dminsttNm", "수요기관", 24, "s"), ("asignBdgtAmt", "배정예산", 15, "n"), ("presmptPrce", "추정가격", 15, "n"),
            ("bidNtceDt", "공고일시", 17, "s"), ("bidClseDt", "입찰마감일시", 17, "s"), ("opengDt", "개찰일시", 17, "s"),
            ("cntrctCnclsMthdNm", "계약방법", 16, "s"), ("bidNtceDtlUrl", "공고상세", 10, "u")]
PRE_COLS = [("_구분", "구분", 6, "s"), ("_출처", "출처", 9, "s"), ("_일치", "일치 단어", 14, "s"), ("bfSpecRgstNo", "사전규격등록번호", 16, "s"),
            ("prdctClsfcNoNm", "품명(사업명)", 60, "s"), ("orderInsttNm", "발주기관", 24, "s"), ("rlDminsttNm", "실수요기관", 24, "s"),
            ("asignBdgtAmt", "배정예산", 15, "n"), ("rcptDt", "접수일시", 17, "s"), ("opninRgstClseDt", "의견등록마감", 17, "s"),
            ("swBizObjYn", "SW사업", 7, "s"), ("ofclNm", "담당자", 10, "s"), ("ofclTelNo", "전화", 14, "s"),
            ("bidNtceNoList", "입찰공고번호", 16, "s"), ("specDocFileUrl1", "규격문서1", 10, "u"), ("specDocFileUrl2", "규격문서2", 10, "u"),
            ("specDocFileUrl3", "규격문서3", 10, "u")]
AWARD_COLS = [("_구분", "구분", 6, "s"), ("_출처", "출처", 9, "s"), ("_일치", "일치 단어", 14, "s"), ("bidNtceNo", "공고번호", 15, "s"),
              ("bidNtceOrd", "차수", 5, "s"), ("bidNtceNm", "공고명", 60, "s"), ("dminsttNm", "수요기관", 24, "s"),
              ("prtcptCnum", "참가업체수", 9, "n"), ("bidwinnrNm", "낙찰업체", 24, "s"), ("bidwinnrBizno", "낙찰업체 사업자번호", 15, "s"),
              ("bidwinnrCeoNm", "대표자", 10, "s"), ("sucsfbidAmt", "낙찰금액", 15, "n"), ("sucsfbidRate", "낙찰률(%)", 9, "s"),
              ("rlOpengDt", "개찰일시", 17, "s"), ("fnlSucsfDate", "최종낙찰일자", 12, "s")]
# 회원 목록 열 (제목에 이 글자가 들어 있으면 그 열로 인식)
MEMBER_COLS = [("code", "회원코드", 10, ("코드",)), ("joined", "입력일자", 17, ("입력일", "신청일", "등록일", "가입")),
               ("name", "사업명", 22, ("업체", "회사", "회원명", "사업명", "상호")),
               ("bizno", "사업자번호", 14, ("사업자",)), ("person", "이름", 10, ("이름", "성명", "담당")),
               ("phone", "연락처", 15, ("연락", "전화", "휴대")), ("email", "이메일", 26, ("메일",)),
               ("plan", "요금제", 8, ("요금제", "플랜")), ("until", "이용종료일", 12, ("이용종료", "종료일")),
               ("renewed", "갱신일자", 12, ("갱신",)),
               ("include", "포함", 40, ("포함", "검색어", "키워드")), ("exclude", "제외", 24, ("제외",)),
               ("kinds", "구분", 12, ("구분",)), ("amount", "금액", 14, ("금액",)), ("pre", "사전규격", 9, ("사전",)),
               ("active", "사용", 6, ("사용",)), ("cancelled", "해지여부", 9, ("해지여부",)),
               ("cancel_date", "해지일자", 17, ("해지일",)), ("memo", "메모", 30, ("메모", "비고"))]
# 해지 신청 목록 (bizone/cancels.xlsx) — 홈페이지 해지신청 → 관리자 승인
CANCELS_FILE = "cancels.xlsx"
CANCEL_COLS = [("no", "접수번호", 9), ("requested", "해지신청일시", 17), ("code", "회원코드", 10), ("name", "사업명", 22),
               ("bizno", "사업자번호", 14), ("person", "이름", 10), ("phone", "연락처", 15), ("email", "이메일", 26),
               ("status", "상태", 8), ("cancel_date", "해지일자", 17), ("handled_by", "처리자", 10), ("memo", "메모", 30)]
CANCEL_GUIDE = [
    "해지 신청 목록 — wonpick.kr 홈페이지 '해지신청'(사업자번호+연락처가 회원목록과 일치할 때만 접수)",
    "",
    "상태: 대기 → 관리자 페이지에서 승인(해지) 또는 반려",
    "해지일자: 승인한 날짜·시각. 승인하면 members.xlsx 의 그 회원 줄에 해지여부 Y·해지일자·사용 N 이 들어갑니다.",
    "이 파일은 관리자 페이지가 관리합니다. 직접 고칠 때는 1행 제목을 바꾸지 마세요.",
]
# 연장(유료 전환) 신청 목록 (bizone/renewals.xlsx) — 홈페이지 '연장신청' → 입금 확인 → 관리자 승인
RENEWALS_FILE = "renewals.xlsx"
RENEW_COLS = [("no", "접수번호", 9), ("requested", "연장신청일시", 17), ("code", "회원코드", 10), ("name", "사업명", 22),
              ("bizno", "사업자번호", 14), ("person", "이름", 10), ("phone", "연락처", 15), ("email", "이메일", 26),
              ("plan", "신청 요금제", 10), ("price", "금액", 10), ("status", "상태", 8), ("period", "이용기간", 24),
              ("handled_by", "처리자", 10), ("handled_at", "처리일시", 17), ("memo", "메모", 30)]
RENEW_GUIDE = [
    "연장(유료 전환) 신청 목록 — wonpick.kr 홈페이지 '연장신청'(사업자번호+연락처가 회원목록과 일치할 때만 접수)",
    "",
    "상태: 대기 → 입금 확인 후 관리자 페이지에서 승인 또는 반려",
    "승인하면 members.xlsx 의 그 회원 요금제·이용종료일이 바뀌고(남은 기간이 있으면 그 뒤로 이어 붙임) 사용 Y 가 됩니다.",
    "이 파일은 관리자 페이지가 관리합니다. 직접 고칠 때는 1행 제목을 바꾸지 마세요.",
]
PLAN_MONTHS = {"월간": 1, "연간": 12}
PLAN_PRICE = {"월간": 9900, "연간": 99000}
GUIDE = [
    "회원 목록 작성 방법 — 첫 시트(회원목록)에 업체 한 줄씩",
    "",
    "wonpick.kr 홈페이지에서 신청하면 이 파일 맨 아래에 한 줄이 자동으로 추가됩니다(같은 사업자번호는 그 줄을 고침).",
    "",
    "회원코드: 비워 두세요. 신청 즉시·평일 20시 자동 실행(또는 관리자 '⚙ 자동화') 때 000001 부터 순서대로 발급해 채워 넣습니다.",
    "          결과 폴더·파일 이름이 회원코드입니다 → bizone/000001/20261201_000001.xlsx (입찰공고), _pre.xlsx (사전규격), _award.xlsx (낙찰정보)",
    "입력일자: 홈페이지 신청 때 자동 기록 (직접 넣을 때는 비워 두거나 날짜 입력)",
    "사업명: 자유롭게 (한글 가능). 같은 사업명이면 같은 회원코드를 다시 씁니다.",
    "사업자번호·이름·연락처·이메일: 연락용 정보 (조회 조건에는 쓰이지 않음)",
    "요금제: 무료 / 월간 / 연간 (비우면 무료). 연간이면 매달 5일 이후 지난달 '낙찰 결과 통계 리포트'를 bizone/<회원코드>/reports/ 에 만듦",
    "이용종료일: 월간·연간 회원의 마지막 이용일 (연장신청 승인 때 자동 기록). 지나면 발송 중지. 무료는 입력일자 + 1개월에 중지",
    "갱신일자: 마지막으로 연장(유료 전환·기간 연장)을 승인한 날 (연장신청 승인 때 자동 기록). 입력일자는 처음 가입한 날 그대로",
    "해지여부·해지일자: 관리자 페이지에서 해지 승인하면 자동으로 Y·날짜가 들어감. 해지여부 Y 이면 사용과 관계없이 건너뜀",
    "포함: 공고명(사전규격은 품명)에 들어갈 단어, 쉼표로 구분. 하나라도 있으면 포함. * 이면 전부",
    "제외: 공고명에 있으면 빼는 단어, 쉼표로 구분 (선택)",
    "구분: 용역 / 물품 / 공사 / 전체 — 쉼표로 여러 개 (선택, 기본 용역)",
    "금액: 5000만~10억 / 1억~ / ~3억 (선택, 배정예산·추정가격 기준. 금액 정보 없는 공고는 포함)",
    "사전규격: Y / N (기본 Y)      사용: Y / N (기본 Y, N 이면 그 업체는 건너뜀)",
    "",
    "단어 비교는 대소문자·띄어쓰기를 무시합니다 (\"유지 보수\" = \"유지보수\").",
    "엑셀에서 이 파일을 열어 둔 채로 자동 실행되면 회원코드를 채워 넣지 못할 수 있습니다(다음 실행 때 다시 채움).",
    "지난 날짜 결과는 각 회원 폴더의 backup/ 으로 자동 이동 → 회원 폴더에는 오늘 파일만 남습니다.",
]


def _fs(p):
    """파일 경로를 UTF-8 바이트로 — NAS uWSGI 의 파이썬은 파일시스템 인코딩이 ASCII 라 한글 경로를 str 로 못 다룸"""
    return p.encode("utf-8") if isinstance(p, str) else p


def data_dir():
    return os.environ.get("NARA_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _norm(s):
    return re.sub(r"\s+", "", str(s or "")).lower()


def _words(s):
    out = []
    for w in re.split(r"[,，;\n]+|\s+", str(s or "")):
        w = w.strip()[:40]
        if w and w not in out:
            out.append(w)
    return out


def _jread(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _jwrite(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ======================================================================= 금액
def won(s):
    """'5000만' '1억5000만' '1.5억' '300,000,000' → 원 (int). 못 읽으면 None"""
    s = re.sub(r"[,\s원]", "", str(s or ""))
    if not s:
        return None
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)억)?(?:(\d+(?:\.\d+)?)만)?(\d+(?:\.\d+)?)?", s)
    if not m or not any(m.groups()):
        return None
    eok, man, rest = m.groups()
    return int(float(eok or 0) * 10 ** 8 + float(man or 0) * 10 ** 4 + float(rest or 0))


def parse_amount(s):
    """'5000만~10억' → (50000000, 1000000000), '1억~' → (1억, None). 형식 오류면 ValueError"""
    s = str(s or "").strip()
    if not s:
        return None
    lo, sep, hi = s.partition("~")
    lo, hi = won(lo), won(hi)
    if (not sep and lo is None) or (sep and lo is None and hi is None) or (lo is not None and hi is not None and lo > hi):
        raise ValueError("금액 형식을 읽을 수 없습니다 (예: 5000만~10억, 1억~, ~3억)")
    return (lo, hi if sep else None)


_LH_NO = re.compile(r"LH(\d+)-?(\d{3})?")
_LH_PRE = re.compile(r"LH[0-9A-F]{10}")
_D2B_NO = re.compile(r"D2B\d{4}(\w+?)(?:-0*(\d+))?")


def shown_no(no):
    """기록 DB 에 저장된 내부 번호('LH…'·'D2B…') → (보일 번호, 출처). 나라장터 번호는 그대로"""
    no = str(no or "")
    if _LH_PRE.fullmatch(no):
        return "", "LH"
    m = _LH_NO.fullmatch(no)
    if m:
        return m.group(1) + ("-" + m.group(2)[-2:] if m.group(2) else ""), "LH"
    m = _D2B_NO.fullmatch(no)
    if m:
        return m.group(1) + ("-" + m.group(2) if m.group(2) else ""), "방위사업청"
    return no, "나라장터"


def fix_url(u, no="", day=""):
    """12-07 이전에 모은 LH 사전규격은 LH 첫 화면 주소 → 사전규격공개 목록으로.
    방위사업청 입찰공고(no = 'D2B<연도><공고번호>', day = 공고일)는 업무별 목록 → 그 공고만 걸러진 목록으로"""
    u = str(u or "")
    if u.rstrip("/") == others.LH_URL.rstrip("/"):
        return others.LH_PRE_LIST
    no = str(no or "")
    kind = {v: k for k, v in others.DAPA_LIST.items()}.get(u)
    if kind and no.startswith("D2B") and len(no) > 7 and day:
        return others.d2b_link(kind, {"pblancNo": no[7:], "pblancDate": day})
    return u


def notice_no(it):
    """화면·메일에 보일 공고번호: LH·방위사업청은 기관 원번호(내부 구분용 LH·D2B 머리 없이)"""
    if it.get("_출처"):
        return str(it.get("_원번호") or "")
    if it.get("bfSpecRgstNo") and not it.get("bidNtceNo"):
        return str(it.get("bfSpecRgstNo"))
    no, ord_ = str(it.get("bidNtceNo") or ""), str(it.get("bidNtceOrd") or "")
    return "%s-%s" % (no, ord_) if no and ord_ else no


def item_amount(it):
    for k in AMOUNT_KEYS:
        try:
            v = int(float(str(it.get(k) or "0").replace(",", "")))
        except ValueError:
            continue
        if v > 0:
            return v
    return 0


# ======================================================================= xlsx 쓰기 (표준 라이브러리만)
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")
NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def _col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _x(v):
    return escape(_BAD_XML.sub("", str(v)), {'"': "&quot;"})


def _sheet_xml(sh):
    """sh = {name, cols:[(제목, 너비, 형식)], rows:[[값…]], title(선택), filter(기본 True)} → (xml, 링크목록)"""
    cols, rows, links, out = sh["cols"], sh.get("rows", []), [], []
    r = 1
    if sh.get("title"):
        out.append('<row r="1"><c r="A1" t="inlineStr" s="4"><is><t>%s</t></is></c></row>' % _x(sh["title"]))
        r = 2
    head = r
    if cols:
        out.append('<row r="%d">%s</row>' % (r, "".join(
            '<c r="%s%d" t="inlineStr" s="1"><is><t>%s</t></is></c>' % (_col(i), r, _x(c[0])) for i, c in enumerate(cols))))
        r += 1
    for vals in rows:
        cells = []
        for i, v in enumerate(vals):
            kind = cols[i][2] if i < len(cols) else "s"
            v = "" if v is None else str(v)
            if not v:
                continue
            ref = "%s%d" % (_col(i), r)
            if kind == "n" and re.fullmatch(r"\d+(\.\d+)?", v.replace(",", "")):
                cells.append('<c r="%s" s="3"><v>%s</v></c>' % (ref, v.replace(",", "")))
            elif kind == "u" and v.startswith(("http://", "https://")):
                links.append((ref, v))
                cells.append('<c r="%s" t="inlineStr" s="2"><is><t>%s</t></is></c>' % (ref, _x(sh.get("link_text", "열기"))))
            else:
                cells.append('<c r="%s" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, _x(v)))
        out.append('<row r="%d">%s</row>' % (r, "".join(cells)))
        r += 1
    last_row = max(head, r - 1)
    pane = ('<sheetViews><sheetView workbookViewId="0"><pane ySplit="%d" topLeftCell="A%d" activePane="bottomLeft" state="frozen"/>'
            '</sheetView></sheetViews>' % (head, head + 1)) if cols else ""
    widths = ("<cols>%s</cols>" % "".join('<col min="%d" max="%d" width="%d" customWidth="1"/>' % (i + 1, i + 1, c[1])
                                          for i, c in enumerate(cols))) if cols else '<cols><col min="1" max="1" width="120" customWidth="1"/></cols>'
    filt = '<autoFilter ref="A%d:%s%d"/>' % (head, _col(len(cols) - 1), last_row) if cols and sh.get("filter", True) else ""
    hl = ("<hyperlinks>%s</hyperlinks>" % "".join('<hyperlink ref="%s" r:id="rId%d"/>' % (ref, k + 1)
                                                  for k, (ref, _) in enumerate(links))) if links else ""
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="%s" xmlns:r="%s">%s%s<sheetData>%s</sheetData>%s%s</worksheet>'
           % (NS_MAIN, NS_REL, pane, widths, "".join(out), filt, hl))
    sh["_filter"] = (head, last_row) if filt else None
    return xml, links


def write_xlsx(path, sheets):
    """여러 시트 xlsx 저장 (틀 고정·자동필터·링크·천단위). tmp 에 쓰고 바꿔치기"""
    files, ctypes, wb_sheets, wb_rels, names = {}, [], [], [], []
    for n, sh in enumerate(sheets, start=1):
        xml, links = _sheet_xml(sh)
        files["xl/worksheets/sheet%d.xml" % n] = xml
        ctypes.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                      'spreadsheetml.worksheet+xml"/>' % n)
        wb_sheets.append('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (_x(sh["name"][:31]), n, n))
        wb_rels.append('<Relationship Id="rId%d" Type="%s/worksheet" Target="worksheets/sheet%d.xml"/>' % (n, NS_REL, n))
        if sh.get("_filter"):
            a, b = sh["_filter"]
            names.append('<definedName name="_xlnm._FilterDatabase" localSheetId="%d" hidden="1">\'%s\'!$A$%d:$%s$%d</definedName>'
                         % (n - 1, _x(sh["name"][:31]), a, _col(len(sh["cols"]) - 1), b))
        if links:
            files["xl/worksheets/_rels/sheet%d.xml.rels" % n] = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="%s">%s</Relationships>' % (NS_PKG, "".join(
                    '<Relationship Id="rId%d" Type="%s/hyperlink" Target="%s" TargetMode="External"/>' % (k + 1, NS_REL, _x(url))
                    for k, (_, url) in enumerate(links))))
    k = len(sheets) + 1
    wb_rels.append('<Relationship Id="rId%d" Type="%s/styles" Target="styles.xml"/>' % (k, NS_REL))
    files["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '%s</Types>' % "".join(ctypes))
    files["_rels/.rels"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="%s">'
                            '<Relationship Id="rId1" Type="%s/officeDocument" Target="xl/workbook.xml"/></Relationships>' % (NS_PKG, NS_REL))
    files["xl/workbook.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="%s" xmlns:r="%s"><sheets>%s</sheets>%s</workbook>'
                                % (NS_MAIN, NS_REL, "".join(wb_sheets), ("<definedNames>%s</definedNames>" % "".join(names)) if names else ""))
    files["xl/_rels/workbook.xml.rels"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="%s">%s</Relationships>'
                                           % (NS_PKG, "".join(wb_rels)))
    files["xl/styles.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="%s">'
        '<fonts count="4"><font><sz val="10"/><name val="맑은 고딕"/></font><font><b/><sz val="10"/><name val="맑은 고딕"/></font>'
        '<font><u/><sz val="10"/><color rgb="FF0563C1"/><name val="맑은 고딕"/></font><font><b/><sz val="11"/><name val="맑은 고딕"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFDDEBF7"/></patternFill></fill></fills>'
        '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
        '<cellXfs count="5"><xf/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/><xf fontId="2" applyFont="1"/>'
        '<xf numFmtId="3" applyNumberFormat="1"/><xf fontId="3" applyFont="1"/></cellXfs></styleSheet>' % NS_MAIN)
    path = _fs(path)
    tmp = path + b".tmp"
    with open(tmp, "wb") as fh, zipfile.ZipFile(fh, "w", zipfile.ZIP_DEFLATED) as z:  # zipfile 은 bytes 경로를 못 받음
        for name, body in files.items():
            z.writestr(name, body.encode("utf-8"))
    os.replace(tmp, path)


# ======================================================================= xlsx 읽기 (회원 목록)
def _ref_col(ref):
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path):
    """첫 시트의 행 목록 [[문자열…]] — 엑셀·구글시트·LibreOffice 로 저장한 파일 (공유 문자열·인라인·숫자·수식 결과)"""
    ns = {"m": NS_MAIN}
    with open(_fs(path), "rb") as fh, zipfile.ZipFile(fh) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS_MAIN)))
        target = "xl/worksheets/sheet1.xml"
        try:  # 첫 시트의 실제 파일 찾기
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            rid = wb.find("m:sheets/m:sheet", ns).get("{%s}id" % NS_REL)
            for rel in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
                if rel.get("Id") == rid:
                    t = rel.get("Target").lstrip("/")
                    target = t if t.startswith("xl/") else "xl/" + t
        except (KeyError, AttributeError, ET.ParseError):
            pass
        sheet = ET.fromstring(z.read(target))
    rows = []
    for row in sheet.iter("{%s}row" % NS_MAIN):
        cells = {}
        for c in row.findall("m:c", ns):
            idx = _ref_col(c.get("r")) if c.get("r") else (max(cells) + 1 if cells else 0)
            t, v = c.get("t"), c.find("m:v", ns)
            if t == "s" and v is not None:
                val = shared[int(v.text)] if v.text and int(v.text) < len(shared) else ""
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter("{%s}t" % NS_MAIN))
            elif v is not None and v.text is not None:
                val = v.text
                if t not in ("str", "e", "b") and re.fullmatch(r"-?\d+\.0+", val):
                    val = val.split(".")[0]  # 1.0 → 1
            else:
                val = ""
            cells[idx] = val.strip()
        rows.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
    return rows


# ======================================================================= 회원 목록
def _members_db_path():
    return os.path.join(data_dir(), "members.json")


def _yes(v, default=True):
    v = _norm(v)
    if not v:
        return default
    return v not in ("n", "no", "x", "아니오", "아니요", "미사용", "중지", "0", "false")


def _member(rec, row_no):
    """엑셀 한 줄(dict) → 회원 조건. 잘못된 곳은 m['error']"""
    errs = []
    inc, exc = [], list(_words(rec.get("exclude")))
    for w in _words(rec.get("include")):
        if w[0] in "-!":
            if len(w) > 1 and w[1:] not in exc:
                exc.append(w[1:])
        else:
            inc.append(w)
    m = {"row": row_no, "code": rec.get("code", ""), "name": rec.get("name", "").strip()[:60], "all": "*" in inc,
         "include": [w for w in inc if w != "*"][:30], "exclude": exc[:30], "pre": _yes(rec.get("pre")),
         "active": _yes(rec.get("active")) and not _yes(rec.get("cancelled"), False), "memo": rec.get("memo", ""),
         "plan": (rec.get("plan") or "").strip(), "joined": (rec.get("joined") or "").strip(),
         "until": (rec.get("until") or "").strip(), "bizno": re.sub(r"\D", "", str(rec.get("bizno") or ""))}
    if not m["name"]:
        errs.append("업체명이 없습니다")
    if not m["include"] and not m["all"]:
        errs.append("포함 단어가 없습니다 (전부 받으려면 *)")
    kinds = _words(rec.get("kinds")) or list(DEFAULT_KINDS)
    if "전체" in kinds:
        kinds = list(KINDS)
    bad = [k for k in kinds if k not in KINDS]
    if bad:
        errs.append("구분은 용역·물품·공사·전체 중에서: %s" % ", ".join(bad))
    m["kinds"] = [k for k in KINDS if k in kinds]
    try:
        m["amount"] = parse_amount(rec.get("amount"))
    except ValueError as e:
        m["amount"] = None
        errs.append(str(e))
    if errs:
        m["error"] = " / ".join(errs)
    return m


# ---- 무료 플랜 기간 (가입일부터 1개월, 홈페이지 요금제 안내와 같게)
FREE_MONTHS = 1


def is_free(plan):
    """요금제 칸이 비었거나 '무료'면 무료 플랜 (월간·연간은 기간 제한 없음)"""
    p = _norm(plan)
    return not p or "무료" in p or "free" in p


# ---- 무료 요금제 제한 (홈페이지 요금제 안내: 관심 키워드 3개, 사전규격·개찰결과 추적 없음)
FREE_KEYWORDS = 3


def free_keyword_error(include, plan=""):
    """무료 요금제 입력 제한 (2026-12-05) — 포함 키워드 3개까지, '*'(전부 받기) 안 됨. 문제 없으면 ''.
    include = 'a, b, c' 문자열 또는 목록. 유료면 항상 ''"""
    if not is_free(plan):
        return ""
    words = [w.strip() for w in (include if isinstance(include, list) else re.split(r"[,，\r\n]", str(include or ""))) if w.strip()]
    if "*" in words:
        return "무료 체험에서는 '전부 받기'를 쓸 수 없어요. 관심 키워드를 %d개까지 입력해 주세요." % FREE_KEYWORDS
    if len(words) > FREE_KEYWORDS:
        return "무료 체험은 관심 키워드를 %d개까지 입력할 수 있어요. (지금 %d개) 더 넣으려면 월간·연간으로 연장해 주세요." % (FREE_KEYWORDS, len(words))
    return ""


def plan_limit(m):
    """요금제에 맞춘 '보내는' 조건 — 무료는 포함 키워드 앞 3개만·사전규격·낙찰결과 없음.
    엑셀의 회원 조건(m)은 그대로 두고 사본을 돌려줌 → 월간·연간으로 바꾸면 적어 둔 조건이 바로 다 적용됨.
    사본에 results(낙찰결과 받음)·limited({'keywords': [빠진 단어], 'pre': True} 또는 None) 추가"""
    if m.get("limited", 0) != 0:                  # 이미 적용한 사본
        return m
    if not is_free(m.get("plan")):
        return dict(m, results=True, limited=None)
    inc, lim = list(m.get("include") or []), {}
    if len(inc) > FREE_KEYWORDS:
        lim["keywords"] = inc[FREE_KEYWORDS:]
    if m.get("pre"):
        lim["pre"] = True
    return dict(m, include=inc[:FREE_KEYWORDS], pre=False, results=False, limited=lim or None)


def parse_date(v):
    """'2026-12-02 10:00', '2026.12.02', 엑셀 날짜 일련번호 → date. 못 읽으면 None"""
    s = re.sub(r"[./]", "-", str(v or "").strip())[:10]
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        if re.match(r"^\d{5}(\.\d+)?$", s):  # 엑셀이 날짜를 일련번호로 저장한 경우
            return datetime.date(1899, 12, 30) + datetime.timedelta(days=int(float(s)))
        return None


def add_months(d, n):
    """같은 날짜로 n개월 뒤 (없는 날은 그 달 말일)"""
    y, mo = divmod(d.month - 1 + n, 12)
    y, mo = d.year + y, mo + 1
    last = (datetime.date(y + mo // 12, mo % 12 + 1, 1) - datetime.timedelta(days=1)).day
    return datetime.date(y, mo, min(d.day, last))


def free_until(joined):
    """무료 플랜 마지막 이용일 다음 날(이날부터 발송 중지) — 입력일자 + 1개월. 입력일자를 못 읽으면 None"""
    d = parse_date(joined)
    return add_months(d, FREE_MONTHS) if d else None


def stop_date(m):
    """발송이 멈추는 날 — 무료: 입력일자 + 1개월 / 월간·연간: 이용종료일 다음 날. 모르면 None(계속 발송)"""
    if is_free(m.get("plan")):
        return free_until(m.get("joined"))
    until = parse_date(m.get("until"))
    return until + datetime.timedelta(days=1) if until else None


def free_expired(m, today=None):
    """이용기간이 끝났으면 True — 무료는 가입 1개월, 월간·연간은 이용종료일이 지남.
    (입력일자·이용종료일이 비어 있으면 판단할 수 없어 계속 발송)"""
    stop = stop_date(m)
    return bool(stop) and (today or datetime.date.today()) >= stop


def renew_period(m, plan, today=None):
    """연장 승인 때 새 이용기간 (시작일, 종료일) — 유료 기간이 남아 있으면 그 다음 날부터 이어 붙임"""
    today = today or datetime.date.today()
    start = today
    if not is_free(m.get("plan")):
        until = parse_date(m.get("until"))
        if until and until >= today:
            start = until + datetime.timedelta(days=1)
    return start, add_months(start, PLAN_MONTHS[plan]) - datetime.timedelta(days=1)


# ---- 예전 txt 조건 (members.xlsx 를 처음 만들 때 옮겨 오기용)
_KV = {"회사": "name", "업체": "name", "업체명": "name", "회사명": "name", "포함": "include", "검색어": "include",
       "키워드": "include", "제외": "exclude", "구분": "kinds", "금액": "amount"}
_LINE_KV = re.compile(r"^\s*(%s)\s*[:：]\s*(.*)$" % "|".join(sorted(_KV, key=len, reverse=True)))


def parse_legacy_txt(text):
    out, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE_KV.match(line)
        if m:
            key, val = _KV[m.group(1)], m.group(2).strip()
            if key == "name":
                if cur:
                    out.append(cur)
                cur = {"name": val}
            else:
                cur = cur or {"name": ""}
                cur[key] = (cur.get(key, "") + ", " + val).strip(", ") if key in ("include", "exclude", "kinds") else val
            continue
        if cur:
            out.append(cur)
            cur = None
        parts = line.split(None, 1)
        if len(parts) == 2:
            out.append({"name": parts[0], "include": ", ".join(_words(parts[1]))})
    if cur:
        out.append(cur)
    return out


def _legacy_rows(folder):
    rows = []
    try:
        names = sorted(n for n in os.listdir(_fs(folder)) if n.lower().endswith(b".txt"))
    except OSError:
        return rows
    for b in names:
        p = os.path.join(_fs(folder), b)
        try:
            if os.path.isfile(p) and os.path.getsize(p) <= 65536:
                with open(p, encoding="utf-8-sig", errors="replace") as f:
                    rows += parse_legacy_txt(f.read())
        except OSError:
            continue
    return rows


def write_members(path, recs):
    cols = [(c[1], c[2], "s") for c in MEMBER_COLS]
    rows = [[r.get(c[0], "") for c in MEMBER_COLS] for r in recs]
    write_xlsx(path, [{"name": "회원목록", "cols": cols, "rows": rows},
                      {"name": "작성방법", "cols": [], "rows": [[g] for g in GUIDE], "filter": False}])


def _colmap(head):
    """1행 = 열 이름 → {키: 열 번호} (제목에 MEMBER_COLS 의 글자가 들어 있으면 그 열)"""
    colmap = {}
    for i, h in enumerate(head):
        for key, _, _, hints in MEMBER_COLS:
            if key not in colmap and any(x in h for x in hints):
                colmap[key] = i
                break
    if "name" not in colmap or "include" not in colmap:
        raise RuntimeError("members.xlsx 1행에 '사업명(업체명)'·'포함' 열이 있어야 합니다")
    return colmap


# ---- 회원 DB (memberdb, 2026-12-05) — 원본은 bizone.db, 엑셀은 관리자 내려받기용으로만 만듦
MEMBER_KEYS = [c[0] for c in MEMBER_COLS]
CANCEL_KEYS = [c[0] for c in CANCEL_COLS]
RENEW_KEYS = [c[0] for c in RENEW_COLS]
DB_TABLES = {"members": MEMBER_KEYS, "cancels": CANCEL_KEYS, "renewals": RENEW_KEYS}
BEFORE_DB_DIR = "before_db"      # 옮긴 뒤 예전 엑셀을 넣어 두는 폴더 (다시 읽지 않음)
_READY = set()


def _db(folder=None):
    """회원 DB 준비 → folder. 처음이면 예전 members.xlsx·cancels.xlsx·renewals.xlsx(없으면 예전 txt 조건)를 한 트랜잭션으로 옮기고
    엑셀은 before_db/ 로 치움 (여러 프로세스가 동시에 와도 BEGIN IMMEDIATE 로 한 번만)"""
    folder = folder or FOLDER
    key = os.path.abspath(folder)
    if key in _READY and memberdb.exists(folder):
        return folder
    moved = []
    with memberdb.connect(folder, DB_TABLES, write=True) as con:
        if not con.execute("SELECT v FROM meta WHERE k = 'migrated'").fetchone():
            note = []
            mpath = os.path.join(folder, MEMBERS_FILE)
            if os.path.isfile(_fs(mpath)):
                recs = _xlsx_member_rows(mpath)
                moved.append(MEMBERS_FILE)
            else:
                recs = _legacy_rows(folder)
            memberdb.insert_all(con, "members", MEMBER_KEYS, recs)
            note.append("members %d" % len(recs))
            for fname, table, cols in ((CANCELS_FILE, "cancels", CANCEL_COLS), (RENEWALS_FILE, "renewals", RENEW_COLS)):
                if os.path.isfile(_fs(os.path.join(folder, fname))):
                    got = _list_rows(fname, cols, folder)
                    memberdb.insert_all(con, table, [c[0] for c in cols], got)
                    moved.append(fname)
                    note.append("%s %d" % (table, len(got)))
            con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('migrated', ?)", (memberdb.now_str() + " " + ", ".join(note),))
    for fname in moved:                              # 옮긴 엑셀은 치움 → 누가 예전 파일을 고쳐도 헷갈리지 않게
        try:
            d = os.path.join(_fs(folder), _fs(BEFORE_DB_DIR))
            if not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
                memberdb._own(os.path.join(folder, BEFORE_DB_DIR), folder)    # uWSGI(root)가 만들면 회원 폴더 주인에게
            os.replace(os.path.join(_fs(folder), _fs(fname)),
                       os.path.join(d, _fs("%s_%s" % (datetime.date.today().strftime("%Y%m%d"), fname))))
        except OSError:
            pass
    _READY.add(key)
    return folder


def _save_members(folder, recs):
    memberdb.replace(_db(folder), "members", MEMBER_KEYS, recs)


def member_rows(folder=None):
    """회원 줄들 [{키: 값}] (빈 줄 제외) — DB 에서"""
    recs = memberdb.rows(_db(folder), "members", MEMBER_KEYS)
    return [r for r in recs if any(r.values())]


def _xlsx_member_rows(path):
    """예전 members.xlsx 의 줄들 (DB 로 옮길 때만 씀)"""
    rows = read_xlsx(path)
    if not rows:
        return []
    colmap = _colmap(rows[0])
    recs = [{k: (row[i] if i < len(row) else "") for k, i in colmap.items()} for row in rows[1:]]
    return [r for r in recs if any(r.values())]


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


PHONE_RE = re.compile(r"^0\d{8,10}$")   # 홈페이지 신청 폼·앱과 같은 규칙 (숫자만)


def valid_phone(d):
    return bool(PHONE_RE.match(str(d or "")))


def find_member(bizno, phone=None, folder=None):
    """members.xlsx 줄 — 사업자번호 일치(phone 을 주면 연락처도 일치) 또는 None. 홈페이지 신청·해지·연장, 앱 로그인 공통"""
    bizno = _digits(bizno)
    phone = None if phone is None else _digits(phone)
    for rec in member_rows(folder):
        if bizno and _digits(rec.get("bizno")) == bizno and (phone is None or _digits(rec.get("phone")) == phone):
            return rec
    return None


def member_block(rec, today=None):
    """회원이 서비스(메일·앱·푸시)를 못 쓰는 이유 — '' 사용 중 / cancelled 해지 / inactive 사용 중지 / expired 이용기간 끝"""
    if _yes(rec.get("cancelled"), False):
        return "cancelled"
    if not _yes(rec.get("active")):
        return "inactive"
    if free_expired(rec, today):
        return "expired"
    return ""


def add_member(data, folder=None):
    """홈페이지 신청 한 건 → members.xlsx. 같은 사업자번호 줄이 있으면 그 줄을 고침(입력일자·코드·사용·메모 유지).
    회원코드는 바로 발급. 돌려줌: (회원코드, 기존 줄을 고쳤는지)"""
    folder = _db(folder)
    recs = member_rows(folder)
    key = _digits(data.get("bizno"))
    updated = False
    for r in recs:
        if key and _digits(r.get("bizno")) == key:
            r.update({k: v for k, v in data.items() if k not in ("joined", "code")})
            if _yes(r.get("cancelled"), False):     # 해지한 회원이 다시 신청 → 재가입
                r.update(cancelled="", cancel_date="", active="Y",
                         memo=("%s 재가입(전 해지일 %s)" % (data.get("joined", "")[:10], r.get("cancel_date", "")) +
                               (" / " + r["memo"] if r.get("memo") else ""))[:200])
            updated = True
            break
    else:
        recs.append(dict({"pre": "Y", "active": "Y"}, **data))
    _save_members(folder, recs)
    load_members(folder)                           # 회원코드 발급
    code = next((r.get("code", "") for r in member_rows(folder) if key and _digits(r.get("bizno")) == key), "")
    return code, updated


def save_member_rows(recs, folder=None):
    """관리자 페이지에서 고친 줄 목록 저장 → 회원코드 발급까지. 돌려줌: 회원 목록(_member 결과, error 포함)"""
    folder = _db(folder)
    _save_members(folder, recs)
    return load_members(folder)[0]


EXPORT_DIR = "_export"           # 관리자 '엑셀 내려받기' 때마다 DB 에서 새로 만드는 곳 (원본 아님)
USER_COLS = [("code", "회원코드", 10), ("company", "사업명", 22), ("name", "이름", 10), ("phone", "연락처", 15),
             ("email", "이메일", 26), ("added", "등록일시", 17), ("state", "상태", 10), ("memo", "메모", 24)]


def export_xlsx(name, folder=None):
    """DB → 엑셀 (members.xlsx 는 회원목록 + 함께 쓰는 사람 시트). 돌려줌: 바이트 경로"""
    folder = _db(folder)
    d = os.path.join(folder, EXPORT_DIR)
    os.makedirs(_fs(d), exist_ok=True)
    path = os.path.join(d, name)
    if name == MEMBERS_FILE:
        recs = member_rows(folder)
        by_code = {r.get("code"): r for r in recs}
        urows = []
        for u in memberdb.users(folder):
            r = by_code.get(u["code"], {})
            act = {x["id"] for x in member_users(r, folder) if x.get("active") and not x.get("owner")} if r else set()
            urows.append([u["code"], r.get("name", ""), u["name"], u["phone"], u["email"], u["added"],
                          "사용" if u["id"] in act else "쉼(인원 초과)", u["memo"]])
        write_xlsx(path, [{"name": "회원목록", "cols": [(c[1], c[2], "s") for c in MEMBER_COLS],
                           "rows": [[r.get(c[0], "") for c in MEMBER_COLS] for r in recs]},
                          {"name": "함께쓰는사람", "cols": [(t, w, "s") for _, t, w in USER_COLS], "rows": urows},
                          {"name": "안내", "cols": [], "rows": [[g] for g in EXPORT_GUIDE], "filter": False}])
    elif name == CANCELS_FILE:
        _write_list(os.path.join(EXPORT_DIR, name), CANCEL_COLS, "해지신청", CANCEL_GUIDE, cancel_rows(folder), folder)
    elif name == RENEWALS_FILE:
        _write_list(os.path.join(EXPORT_DIR, name), RENEW_COLS, "연장신청", RENEW_GUIDE, renewal_rows(folder), folder)
    else:
        return None
    return _fs(path)


EXPORT_GUIDE = [
    "이 파일은 내려받은 시각의 회원 DB(bizone.db) 사본입니다. 여기서 고쳐도 서비스에는 반영되지 않습니다.",
    "회원 정보 수정·추가·삭제는 관리자 페이지 '회원 관리'에서 해 주세요.",
    "함께쓰는사람 시트: 연간 요금제는 대표 포함 최대 %d명이 앱 로그인·푸시·매일 메일을 받습니다(월간·무료는 대표 1명)." % 3,
]


# ---- 함께 쓰는 사람 (2026-12-05) — 연간은 대표 포함 최대 3명, 월간·무료는 대표 1명. 관심 조건은 회사 단위로 같이 씀
MAX_USERS = {"연간": 3}


def max_users(plan):
    return MAX_USERS.get(str(plan or "").strip(), 1)


def member_users(rec, folder=None):
    """회원(회사)의 사용자 [{id, name, phone, email, owner, active, added}] — 대표(members 줄)가 먼저(id 'owner').
    추가 사용자는 등록 순서대로 요금제 인원까지만 active (연간 → 월간으로 바뀌면 지우지 않고 쉼)"""
    if not rec:
        return []
    out = [{"id": "owner", "name": str(rec.get("person", "")).strip(), "phone": _digits(rec.get("phone")),
            "email": str(rec.get("email", "")).strip(), "owner": True, "active": True, "added": rec.get("joined", "")}]
    room = max_users(rec.get("plan")) - 1
    code = rec.get("code", "")
    for i, u in enumerate(memberdb.users(_db(folder), code) if code else []):
        out.append({"id": u["id"], "name": u["name"], "phone": _digits(u["phone"]), "email": u["email"],
                    "owner": False, "active": i < room, "added": u["added"]})
    return out


def users_by_code(recs, folder=None):
    """여러 회원의 추가 사용자 한 번에 {회원코드: [{id, name, phone, email, active, added}]} (관리자 회원 목록용 — 쿼리 한 번)"""
    plans = {r.get("code"): r.get("plan") for r in recs if r.get("code")}
    out = {}
    for u in memberdb.users(_db(folder)):
        if u["code"] not in plans:
            continue
        lst = out.setdefault(u["code"], [])
        lst.append({"id": u["id"], "name": u["name"], "phone": _digits(u["phone"]), "email": u["email"],
                    "active": len(lst) < max_users(plans[u["code"]]) - 1, "added": u["added"]})
    return out


def find_login(bizno, phone, folder=None):
    """앱 로그인: (회원 줄, 사용자) — 사업자번호 + 대표 또는 '쉬지 않는' 추가 사용자의 연락처. 없으면 (None, None).
    쉬는(인원 초과) 사용자는 (회원 줄, 사용자) 를 주되 user['active']=False — 부르는 쪽이 안내"""
    bizno, phone = _digits(bizno), _digits(phone)
    if not (bizno and phone):
        return None, None
    for rec in member_rows(folder):
        if _digits(rec.get("bizno")) != bizno:
            continue
        for u in member_users(rec, folder):
            if u["phone"] == phone:
                return rec, u
        return None, None
    return None, None


def add_user(rec, name, phone, email, folder=None, by=""):
    """추가 사용자 등록 → (사용자 dict, '') 또는 (None, 오류 문구). 이메일 형식은 부르는 쪽(mail.EMAIL_RE)에서 확인"""
    name, phone, email = str(name or "").strip()[:30], _digits(phone), str(email or "").strip()[:120]
    if not rec or not rec.get("code"):
        return None, "회원 정보를 찾을 수 없어요."
    if member_block(rec):
        return None, "지금은 이용할 수 없는 상태예요."
    limit = max_users(rec.get("plan"))
    if limit <= 1:
        return None, "함께 쓰기는 연간 요금제에서 대표 포함 최대 %d명까지 가능해요." % MAX_USERS["연간"]
    if not name:
        return None, "이름을 입력해 주세요."
    if not valid_phone(phone):
        return None, "연락처를 다시 확인해 주세요."
    have = member_users(rec, folder)
    if any(u["phone"] == phone for u in have):
        return None, "이미 등록된 연락처예요."
    if len(have) >= limit:
        return None, "연간 요금제는 대표 포함 최대 %d명까지 함께 쓸 수 있어요." % limit
    uid = memberdb.add_user(_db(folder), {"code": rec["code"], "name": name, "phone": phone, "email": email,
                                          "added": memberdb.now_str(), "memo": by[:60]})
    return next(u for u in member_users(rec, folder) if u["id"] == uid), ""


def remove_user(rec, uid, folder=None):
    """추가 사용자 삭제 → 지웠으면 그 사용자 dict, 없으면 None (대표는 못 지움)"""
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        return None
    u = next((x for x in member_users(rec, folder) if x["id"] == uid), None)
    if u and memberdb.remove_user(_db(folder), rec.get("code", ""), uid):
        return u
    return None


def user_emails(rec, folder=None):
    """매일 메일 받는 주소들 — 대표 + 쉬지 않는 추가 사용자 (형식 확인·중복 제거는 부르는 쪽)"""
    return [u["email"] for u in member_users(rec, folder) if u["active"] and u["email"]]


def check_member(rec):
    """한 줄이 자동화 조건으로 올바른지 — 오류 문구 또는 ''"""
    return _member(rec, 0).get("error", "")


# ---- 해지 신청 (cancels.xlsx)
def _list_rows(fname, cols, folder=None):
    path = os.path.join(folder or FOLDER, fname)
    if not os.path.isfile(_fs(path)):
        return []
    rows = read_xlsx(path)
    if not rows:
        return []
    idx = {h: i for i, h in enumerate(rows[0])}
    out = []
    for row in rows[1:]:
        rec = {k: (row[idx[t]] if t in idx and idx[t] < len(row) else "") for k, t, _ in cols}
        if any(rec.values()):
            out.append(rec)
    return out


def _write_list(fname, cols, sheet, guide, recs, folder=None):
    folder = folder or FOLDER
    os.makedirs(_fs(folder), exist_ok=True)
    write_xlsx(os.path.join(folder, fname),
               [{"name": sheet, "cols": [(t, w, "s") for _, t, w in cols],
                 "rows": [[r.get(k, "") for k, _, _ in cols] for r in recs]},
                {"name": "안내", "cols": [], "rows": [[g] for g in guide], "filter": False}])


def cancel_rows(folder=None):
    return memberdb.rows(_db(folder), "cancels", CANCEL_KEYS)


def write_cancels(recs, folder=None):
    memberdb.replace(_db(folder), "cancels", CANCEL_KEYS, recs)


# ---- 연장(유료 전환) 신청 (renewals.xlsx)
def renewal_rows(folder=None):
    return memberdb.rows(_db(folder), "renewals", RENEW_KEYS)


def write_renewals(recs, folder=None):
    memberdb.replace(_db(folder), "renewals", RENEW_KEYS, recs)


def load_members(folder=None, assign=True):
    """회원 DB → (회원 목록, 경고). 회원코드가 빈 줄은 6자리 일련번호를 발급해 DB 에 채워 넣음.
    m['row'] = 목록 순서 + 1 (예전 엑셀 줄 번호와 같은 뜻 — 관리자 화면 오류 표시용)"""
    folder = _db(folder)
    warns = []
    rows = memberdb.rows(folder, "members", MEMBER_KEYS)
    db = _jread(_members_db_path(), {"members": {}})
    known = db.setdefault("members", {})
    by_name = {}
    for code, v in sorted(known.items()):
        by_name.setdefault(_norm(v.get("name")), code)
    def clean_code(v):
        v = re.sub(r"\D", "", v or "")
        return v.zfill(6) if v and len(v) <= 6 else v

    # 적힌 코드를 먼저 모아 둠 → 새로 발급하는 번호가 아래 줄의 코드와 겹치지 않게
    written = [int(c) for c in (clean_code(r.get("code")) for r in rows) if CODE_RE.match(c)]
    recs, members, used, changed = [], [], set(), False
    for n, rec in enumerate(rows, start=2):
        if not any(rec.values()):
            continue
        code = clean_code(rec.get("code", ""))
        m = _member(rec, n)
        if code and not CODE_RE.match(code):
            m["error"] = "회원코드는 숫자 6자리여야 합니다"
        elif code in used:
            m["error"] = "회원코드 %s 가 다른 줄과 겹칩니다" % code
        elif not code and m["name"] and assign:
            code = by_name.get(_norm(m["name"]))
            if not code or code in used:
                nums = [int(c) for c in known if CODE_RE.match(c)] + [int(c) for c in used] + written
                code = "%06d" % (max(nums + [0]) + 1)
            changed = True
        if code and CODE_RE.match(code) and not m.get("error", "").startswith("회원코드"):
            used.add(code)
            m["code"] = code
            if rec.get("code") != code:
                rec["code"] = code
                changed = True
            if known.get(code, {}).get("name") != m["name"]:
                known[code] = dict(known.get(code, {}), name=m["name"],
                                   created=known.get(code, {}).get("created") or datetime.date.today().isoformat())
        recs.append(rec)
        members.append(m)
    if assign:
        _jwrite(_members_db_path(), db)
        if changed:
            _save_members(folder, recs)
    return members, warns


def member_names():
    return {c: v.get("name", "") for c, v in _jread(_members_db_path(), {"members": {}}).get("members", {}).items()}


# ======================================================================= 조건 비교
def match(m, it, name_key):
    """회원 조건에 맞으면 일치 단어 목록(전부 받기면 ['*']), 아니면 None"""
    if it.get("_구분") not in m["kinds"]:
        return None
    name = _norm(it.get(name_key))
    if any(_norm(w) in name for w in m["exclude"]):
        return None
    hits = ["*"] if m["all"] else [w for w in m["include"] if _norm(w) in name]
    if not hits:
        return None
    if m.get("amount"):
        lo, hi = m["amount"]
        amt = item_amount(it)
        if amt and ((lo is not None and amt < lo) or (hi is not None and amt > hi)):
            return None  # 금액이 없는 공고는 놓치지 않게 포함
    return hits


# ======================================================================= 기간·상태·정리
def _state_path():
    return os.path.join(data_dir(), "automate_state.json")


def load_state():
    return _jread(_state_path(), {})


def save_state(d):
    _jwrite(_state_path(), d)


def window(now, last=None):
    """조회 기간 (시작, 끝) — 지난 예약 실행 끝 ~ 지금, 처음이면 최근 24시간, 최대 7일"""
    start = None
    if last:
        try:
            start = datetime.datetime.strptime(last, "%Y%m%d%H%M")
        except ValueError:
            start = None
    if start is None or start >= now:
        start = now - datetime.timedelta(hours=24)
    start = max(start, now - datetime.timedelta(days=MAX_DAYS) + datetime.timedelta(minutes=1))
    return start, now


def move_old(folder, keep):
    """folder 안의 날짜 파일 중 keep(이름 집합)에 없는 것을 folder/backup/ 으로 옮김 → 옮긴 수"""
    n = 0
    try:
        names = os.listdir(_fs(folder))
    except OSError:
        return 0
    for b in names:
        name = b.decode("utf-8", "replace")
        if name in keep or not FILE_RE.match(name) or not os.path.isfile(os.path.join(_fs(folder), b)):
            continue
        dst = os.path.join(_fs(folder), _fs(BACKUP_DIR))
        os.makedirs(dst, exist_ok=True)
        os.replace(os.path.join(_fs(folder), b), os.path.join(dst, b))
        n += 1
    return n


RAW_PLAIN_DAYS = 90   # 원본 일 파일: 최근 이만큼은 .json 그대로, 그 전은 .json.gz 로 압축 (2026-12-06 — 지우지 않고 영구 보관, 과거 통계용)


def raw_path(sub, day):
    """data/<sub>/<day>.json 또는 압축본 .json.gz (없으면 .json 경로)"""
    p = os.path.join(data_dir(), sub, day + ".json")
    return p if os.path.exists(p) or not os.path.exists(p + ".gz") else p + ".gz"


def read_raw(sub, day, default=None):
    """원본 일 파일 읽기 (압축본도)"""
    p = raw_path(sub, day)
    if not p.endswith(".gz"):
        return _jread(p, default)
    import gzip
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def compress_old(d, keep=None):
    """폴더 d 의 YYYYMMDD.json 중 최근 keep 개를 뺀 나머지를 .json.gz 로 압축 (원본은 압축이 끝난 뒤 지움) → 압축한 수"""
    import gzip
    keep = RAW_PLAIN_DAYS if keep is None else keep
    try:
        names = sorted(n for n in os.listdir(d) if re.fullmatch(r"\d{8}\.json", n))
    except OSError:
        return 0
    n = 0
    for old in names[:-keep] if keep else names:
        src = os.path.join(d, old)
        tmp = src + ".gz.tmp"
        try:
            with open(src, "rb") as fi, gzip.open(tmp, "wb", compresslevel=6) as fo:
                fo.write(fi.read())
            os.replace(tmp, src + ".gz")
            os.remove(src)
            n += 1
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
    return n


def _save_raw(sub, day, items, meta):
    d = os.path.join(data_dir(), sub)
    os.makedirs(d, exist_ok=True)
    _jwrite(os.path.join(d, day + ".json"), dict(meta, items=items))
    compress_old(d)   # 예전엔 90일 지난 원본을 지웠음 → 이제 압축해서 영구 보관


# ======================================================================= 수집
def _mask(text):
    """오류 문구에서 인증키 가림 (core.mask 는 키를 직접 받아야 함)"""
    try:
        return core.mask(text, core.get_key()[0])
    except Exception:
        return text


def collect(pk, ops, kinds, bgn, end, key_fields, div="1"):
    """구분별 전체 페이지 조회 → (목록, 구분별 건수, 경고) / 실패 시 RuntimeError"""
    items, seen, counts, warns = [], set(), {}, []
    params = {"inqryDiv": div, "inqryBgnDt": bgn, "inqryEndDt": end}
    if PK_HOOK:
        PK_HOOK(pk)
    for kind in kinds:
        res = core.call_all(pk, ops[kind], params, 1, 999, True, None, None)
        if not res.get("ok"):
            raise RuntimeError("%s 조회 실패: %s" % (kind, _mask(str(res.get("error") or "알 수 없는 오류"))))
        got = 0
        for it in res["items"]:
            sig = (kind,) + tuple(str(it.get(k)) for k in key_fields)
            if sig in seen:
                continue
            seen.add(sig)
            it = dict(it, _구분=kind)
            if not str(it.get("asignBdgtAmt") or "").strip() and it.get("bdgtAmt"):
                it["asignBdgtAmt"] = it["bdgtAmt"]  # 공사는 예산 항목 이름이 bdgtAmt
            items.append(it)
            got += 1
        counts[kind] = got
        if res.get("totalCount", 0) > len(res["items"]):
            warns.append("%s: 전체 %d건 중 %d건만 받음 (페이지 한도)" % (kind, res["totalCount"], len(res["items"])))
    return items, counts, warns


BACKFILL_FROM = "20260601"   # 지난 공고 보충: 이 날까지 거슬러 올라가며 원본이 없는 날을 채움 (2026-12-07)
BACKFILL_DAYS = 4            # 저녁 실행 1회에 채우는 날 수 (하루 = 입찰공고 4구분·사전규격 4구분, 구분마다 999건씩 1~3페이지)


def backfill(now=None, apis=None, days=BACKFILL_DAYS, floor=BACKFILL_FROM):
    """원본 일 파일(data/bids)이 없는 지난날을 최근부터 days 일씩 채움 — 그날 0시~24시 '전체 구분' 공고·사전규격.
    이미 있는 날은 절대 덮어쓰지 않음(매일 수집분 보존). 회원 파일·메일·푸시는 안 만듦 — 통계(history.db)·과거 조회용.
    → {"days": [채운 날], "left": 남은 날 수, "error": …}"""
    now = now or datetime.datetime.now()
    if apis is not None and PK not in apis:
        return {"days": [], "left": None, "error": "입찰공고정보서비스(%s)가 API 목록에 없음" % PK}
    with_pre = apis is None or PRE_PK in apis
    lo = datetime.datetime.strptime(floor, "%Y%m%d").date()
    d = now.date() - datetime.timedelta(days=2)          # 어제는 매시간 수집이 아직 채우는 중일 수 있어 그제부터
    todo = []
    while d >= lo:
        s = d.strftime("%Y%m%d")
        if not os.path.exists(raw_path("bids", s)):
            todo.append(s)
        d -= datetime.timedelta(days=1)
    out = {"days": [], "left": len(todo)}
    for s in todo[:days]:
        bgn, end = s + "0000", s + "2359"
        try:
            bids, kc, _ = collect(PK, KINDS, list(KINDS), bgn, end, ("bidNtceNo", "bidNtceOrd"))
            pres, pc = [], {}
            if with_pre:
                pres, pc, _ = collect(PRE_PK, PRE_KINDS, list(PRE_KINDS), bgn, end, ("bfSpecRgstNo",))
        except RuntimeError as e:
            out["error"] = "%s 보충 실패: %s" % (s, e)
            break
        meta = {"period": [bgn, end], "backfill": now.strftime("%Y-%m-%d %H:%M")}
        _save_raw("bids", s, bids, dict(meta, kinds=kc))
        if with_pre and not os.path.exists(raw_path("prespec", s)):
            _save_raw("prespec", s, pres, dict(meta, kinds=pc))
        out["days"].append(s)
    out["left"] = len(todo) - len(out["days"])
    return out


def _cell(it, k):
    if k in ("bidNtceNo", "bfSpecRgstNo") and it.get("_출처"):     # LH·방위사업청은 기관 원번호 (내부 LH·D2B 머리 빼고)
        return it.get("_원번호") or ""
    if k == "bidNtceOrd" and it.get("_출처"):
        return ""
    if k == "specDocFileUrl1":
        return fix_url(it.get(k))
    if k == "_출처":
        return it.get("_출처") or "나라장터"
    return it.get(k)


def _rows(items, cols):
    return [[_cell(it, k) for k, _, _, _ in cols] for it in items]


def _xcols(cols):
    return [(t, w, f) for _, t, w, f in cols]


# ======================================================================= 실행
def _expired_info(m):
    stop = stop_date(m)
    return {"code": m.get("code", ""), "name": m["name"], "joined": m.get("joined", "")[:10],
            "plan": "무료" if is_free(m.get("plan")) else m.get("plan", ""), "until": stop.strftime("%Y-%m-%d") if stop else ""}


FREE_NOTICE = "free_expired.json"  # data/ — 이용기간 만료를 관리자에게 이미 알린 회원 (코드|중지일)


def notify_expired(expired):
    """이용기간(무료 1개월·유료 이용종료일)이 끝나 발송을 멈춘 회원을 관리자 텔레그램으로 한 번만 알림. 새로 알린 회원 수"""
    if not expired:
        return 0
    path = os.path.join(data_dir(), FREE_NOTICE)
    done = _jread(path, {"sent": []})
    key = lambda e: "%s|%s" % (e["code"], e["until"])  # noqa: E731 — 연장 후 다시 끝나면 또 알림
    new = [e for e in expired if key(e) not in done["sent"]]
    if not new:
        return 0
    import telegram
    lines = ["• %s (%s · %s부터 중지)" % (e["name"], e.get("plan") or "무료", e["until"]) for e in new]
    telegram.notify("[원픽] 이용기간 종료로 알림 발송 중지 ⏸\n\n%s\n\n연장신청이 들어오면 입금 확인 후 관리자 페이지에서 승인하세요."
                    % "\n".join(lines))
    done["sent"] = sorted(set(done["sent"]) | {key(e) for e in new})
    _jwrite(path, done)
    return len(new)


def run(folder=None, now=None, scheduled=False, apis=None):
    """전체 수집 → 지난 파일 backup → 회원별 xlsx(입찰공고·사전규격·낙찰정보). 결과 요약 dict
    apis = 등록된 API 번호 목록 (사전규격·낙찰정보가 없으면 건너뛰고 경고)"""
    folder = folder or FOLDER
    now = (now or datetime.datetime.now()).replace(second=0, microsecond=0)
    day = now.strftime("%Y%m%d")
    try:
        members, warns = load_members(folder)
    except (RuntimeError, OSError) as e:
        return {"ok": False, "error": str(e)}
    expired = [m for m in members if m["active"] and free_expired(m, now.date())]
    if expired:
        warns.append("이용기간(무료 %d개월·유료 이용종료일)이 끝나 발송 중지: %s" % (FREE_MONTHS, ", ".join(m["name"] for m in expired)))
    active = [plan_limit(m) for m in members if m["active"] and m not in expired]   # 무료 요금제 제한
    if not active:
        return {"ok": False, "error": "members.xlsx 에 사용 중인 업체가 없습니다.", "warnings": warns,
                "expired": [_expired_info(m) for m in expired]}
    good = [m for m in active if not m.get("error")]
    kinds = [k for k in KINDS if any(k in m["kinds"] for m in good)]
    pre_kinds = [k for k in KINDS if any(k in m["kinds"] and m["pre"] for m in good)]
    if pre_kinds and apis is not None and PRE_PK not in apis:
        warns.append("사전규격정보서비스(%s)가 API 목록에 없어 사전규격은 건너뜀" % PRE_PK)
        pre_kinds = []
    st = load_state()
    # 오늘 이미 예약 실행이 됐으면 오늘 파일의 시작 시각을 그대로 (다시 돌려도 오늘 파일이 줄어들지 않게)
    start, end = window(now, st.get("start") if st.get("day") == day else st.get("last"))
    bgn_s, end_s = start.strftime("%Y%m%d%H%M"), end.strftime("%Y%m%d%H%M")
    award_kinds = list(kinds)
    if award_kinds and apis is not None and AWARD_PK not in apis:
        warns.append("낙찰정보서비스(%s)가 API 목록에 없어 낙찰정보는 건너뜀" % AWARD_PK)
        award_kinds = []
    out = {"ok": True, "date": day, "period": [bgn_s, end_s], "kinds": {}, "preKinds": {}, "awardKinds": {}, "otherKinds": {},
           "warnings": warns, "results": [], "moved": 0, "expired": [_expired_info(m) for m in expired]}
    bids, pres, awards = [], [], []
    try:
        if kinds:
            bids, out["kinds"], w = collect(PK, KINDS, kinds, bgn_s, end_s, ("bidNtceNo", "bidNtceOrd"))
            warns += w
        if pre_kinds:
            pres, out["preKinds"], w = collect(PRE_PK, PRE_KINDS, pre_kinds, bgn_s, end_s, ("bfSpecRgstNo",))
            warns += ["사전규격 " + x for x in w]
    except RuntimeError as e:
        return dict(out, ok=False, error=str(e))
    if award_kinds:  # 낙찰정보는 실패해도 입찰공고·사전규격 파일은 만듦 (경고만)
        try:
            awards, out["awardKinds"], w = collect(AWARD_PK, AWARD_KINDS, award_kinds, bgn_s, end_s,
                                                   ("bidNtceNo", "bidNtceOrd", "bidClsfcNo", "rbidNo"), AWARD_DIV)
            warns += ["낙찰정보 " + x for x in w]
        except RuntimeError as e:
            warns.append("낙찰정보 수집 실패 (건너뜀): %s" % e)
            award_kinds = []
    # 조달청 밖 공고(LH·방위사업청) — 나라장터와 같은 칸으로 바꿔 더함, 실패해도 경고만 (2026-12-06)
    try:
        others.PK_HOOK = PK_HOOK
        o_bids, o_pres, out["otherKinds"], w = others.collect(start, end, kinds, pre_kinds, apis, data_dir(), _jread, _jwrite, _mask, now,
                                                              {str(it.get("bidNtceNo") or "") for it in bids}, record=scheduled)
        bids += o_bids
        pres += o_pres
        warns += w
    except Exception as e:      # 예상 못 한 오류여도 나라장터 수집은 살림
        warns.append("LH·방위사업청 공고 수집 실패 (건너뜀): %s" % _mask(str(e)))
    if award_kinds:             # LH 개찰 1순위·방위사업청 낙찰(1순위) → 낙찰정보에 더함 (2026-12-07)
        try:
            o_aw, oc, w = others.collect_awards(start, end, award_kinds, apis, data_dir(), _jread, _jwrite, _mask, now, record=scheduled)
            awards += o_aw
            out["otherKinds"].update(oc)
            warns += w
        except Exception as e:
            warns.append("LH·방위사업청 개찰결과 수집 실패 (건너뜀): %s" % _mask(str(e)))
    bids.sort(key=lambda it: (str(it.get("bidClseDt") or "9999"), str(it.get("bidNtceNo") or "")))
    pres.sort(key=lambda it: (str(it.get("opninRgstClseDt") or "9999"), str(it.get("bfSpecRgstNo") or "")))
    awards.sort(key=lambda it: (str(it.get("rlOpengDt") or ""), str(it.get("bidNtceNo") or "")), reverse=True)  # 최근 개찰 먼저
    period = "%s ~ %s" % (start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M"))
    # (종류 키, 목록, 열, 이름 칸, 전체 파일 꼬리, 회원 파일 꼬리, 제목, 링크 글자, 기간 기준)
    sets = [("bid", bids, BID_COLS, "bidNtceNm", "all", "", "입찰공고", "공고 보기", "공고일시", kinds)]
    if pre_kinds:
        sets.append(("pre", pres, PRE_COLS, "prdctClsfcNoNm", "pre_all", "_pre", "사전규격", "규격서", "접수일시", pre_kinds))
    if award_kinds:
        sets.append(("award", awards, AWARD_COLS, "bidNtceNm", "award_all", "_award", "낙찰정보", "", "개찰일시", award_kinds))
    try:
        _save_raw("bids", day, bids, {"period": [bgn_s, end_s], "kinds": out["kinds"]})
        if pre_kinds:
            _save_raw("prespec", day, pres, {"period": [bgn_s, end_s], "kinds": out["preKinds"]})
        if award_kinds:
            _save_raw("award", day, awards, {"period": [bgn_s, end_s], "kinds": out["awardKinds"]})
        all_dir = os.path.join(folder, ALL_DIR)
        os.makedirs(_fs(all_dir), exist_ok=True)
        keep = {"%s_%s.xlsx" % (day, s[4]) for s in sets}
        out["moved"] += move_old(all_dir, keep)   # 새로 저장하기 전에 지난 파일을 backup 으로 → 오늘 파일만 남음
        for key, src, cols, _, tail, _, label, link, basis, ks in sets:
            write_xlsx(os.path.join(all_dir, "%s_%s.xlsx" % (day, tail)), [{
                "name": label, "cols": _xcols(cols), "rows": _rows(src, cols), "link_text": link,
                "title": "%s 전체 (%s) · %s %s · %d건" % (label, "·".join(ks), basis, period, len(src))}])
        out["all"] = {"bid": len(bids), "pre": len(pres) if pre_kinds else None,
                      "award": len(awards) if award_kinds else None, "files": sorted(keep)}
    except OSError as e:
        return dict(out, ok=False, error="파일 저장 실패 (NAS 폴더 쓰기 권한 확인): %s" % e.strerror)
    for m in active:
        r = {"code": m.get("code", ""), "name": m["name"], "row": m["row"]}
        out["results"].append(r)
        if m.get("error"):
            r["error"] = m["error"]
            continue
        if not m.get("code"):
            r["error"] = "회원코드가 없습니다"
            continue
        code, cond = m["code"], "포함 %s" % ("전부" if m["all"] else ", ".join(m["include"]))
        if m["exclude"]:
            cond += " / 제외 " + ", ".join(m["exclude"])
        cond += " / " + "·".join(m["kinds"])
        cdir = os.path.join(folder, code)
        mine = [s for s in sets if (s[0] != "pre" or m["pre"]) and (s[0] != "award" or m.get("results", True))]
        mail_name = "%s_%s_mail.xlsx" % (day, code)
        keep = {"%s_%s%s.xlsx" % (day, code, s[5]) for s in mine} | {mail_name}
        got = {}
        try:
            os.makedirs(_fs(cdir), exist_ok=True)
            out["moved"] += move_old(cdir, keep)   # 새로 저장하기 전에 지난 파일을 backup 으로 → 오늘 파일만 남음
            for kind_key, src, cols, name_key, _, suffix, label, link, basis, _ in mine:
                rows, per = [], {}
                for it in src:
                    hits = match(m, it, name_key)
                    if hits is None:
                        continue
                    for h in hits:
                        per[h] = per.get(h, 0) + 1
                    rows.append(dict(it, _일치=", ".join(hits)))
                fname = "%s_%s%s.xlsx" % (day, code, suffix)
                write_xlsx(os.path.join(cdir, fname), [{
                    "name": label, "cols": _xcols(cols), "rows": _rows(rows, cols), "link_text": link,
                    "title": "[%s] %s %s · %s %s · %s · %d건" % (code, m["name"], label, basis, period, cond, len(rows))}])
                r[kind_key] = {"file": fname, "count": len(rows), "perKeyword": per}
                got[kind_key] = rows
            # 회원 메일 첨부용: 입찰공고·사전규격·낙찰결과를 한 파일에 꾸며서 (요약 시트 포함)
            import daily_mail
            if m.get("results") is not False and m.get("bizno"):     # 경쟁사 낙찰 최근 7일 (rivals.py) → '경쟁사 낙찰' 시트
                try:
                    import rivals
                    rv = rivals.sheet_items(m["bizno"], now.date())
                    if rv:
                        got["rival"] = rv
                except Exception:
                    pass
            daily_mail.write_member_book(os.path.join(cdir, mail_name), m, got, now.date(), period, cond)
            r["mail"] = {"file": mail_name}
        except OSError as e:
            r["error"] = "파일 저장 실패 (NAS 폴더 쓰기 권한 확인): %s" % e.strerror
    if scheduled:
        save_state({"last": end_s, "start": bgn_s, "day": day})
    return out


# ======================================================================= 결과 파일 (웹 다운로드용)
def list_files(folder=None):
    """회원 폴더별 현재(오늘) 파일과 backup 개수"""
    folder = folder or FOLDER
    names = member_names()
    out = []
    try:
        dirs = sorted(os.listdir(_fs(folder)))
    except OSError:
        return out
    for b in dirs:
        c = b.decode("utf-8", "replace")
        d = os.path.join(_fs(folder), b)
        if not os.path.isdir(d) or not (c == ALL_DIR or CODE_RE.match(c)):
            continue
        files = []
        for f in sorted(os.listdir(d)):
            fn = f.decode("utf-8", "replace")
            if FILE_RE.match(fn) and os.path.isfile(os.path.join(d, f)):
                st = os.stat(os.path.join(d, f))
                files.append({"name": fn, "size": st.st_size,
                              "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")})
        bdir = os.path.join(d, _fs(BACKUP_DIR))
        nb = len([f for f in os.listdir(bdir) if FILE_RE.match(f.decode("utf-8", "replace"))]) if os.path.isdir(bdir) else 0
        out.append({"code": c, "name": "전체 공고" if c == ALL_DIR else names.get(c, ""), "files": files, "backup": nb})
    out.sort(key=lambda x: (x["code"] != ALL_DIR, x["code"]))
    return out


def file_path(code, name, backup=False, folder=None):
    """다운로드할 파일의 바이트 경로 (이름 검사 통과 + 실제 파일일 때만), 아니면 None. code='' 이면 members.xlsx"""
    folder = folder or FOLDER
    if code == "" and name in (MEMBERS_FILE, CANCELS_FILE, RENEWALS_FILE) and not backup:
        return export_xlsx(name, folder)
    if not (code == ALL_DIR or CODE_RE.match(code or "")) or not FILE_RE.match(name or ""):
        return None
    parts = [folder, code] + ([BACKUP_DIR] if backup else []) + [name]
    p = os.path.join(*[_fs(x) for x in parts])
    return p if os.path.isfile(p) else None


# ======================================================================= 예약 실행 (DSM 작업 스케줄러)
def _give_root_files(path, uid, gid):
    """웹서비스(uWSGI, root)가 저장한 data/ 설정 파일(mail.json·fcm.json·telegram.json 등, 600)을 data 폴더 주인에게 넘김.
    안 넘기면 권한을 내린 예약 실행이 못 읽어 '메일 발송 미설정'·'앱 푸시 미설정'이 됨 (2026-12-03 실제 발생).
    root 인 동안(권한 내리기 전)만 부름. 맨 위 파일만, 실패는 무시"""
    try:
        names = os.listdir(path)
    except OSError:
        return []
    done = []
    for n in names:
        p = os.path.join(path, n)
        try:
            st = os.lstat(p)
            if stat.S_ISREG(st.st_mode) and st.st_uid == 0:
                os.chown(p, uid, gid)
                done.append(n)
        except OSError:
            pass
    return done


def _drop_root(path):
    """root(작업 스케줄러)로 실행되면 data 폴더 주인 권한으로 바꿔 실행 — root 소유 파일이 생겨 웹서비스가 못 쓰는 일 방지"""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    st = os.stat(path)
    if st.st_uid != 0:
        _give_root_files(path, st.st_uid, st.st_gid)
        import pwd
        os.initgroups(pwd.getpwuid(st.st_uid).pw_name, st.st_gid)  # 보조 그룹까지 (웹서비스와 같은 읽기 권한)
        os.setgid(st.st_gid)
        os.setuid(st.st_uid)


def run_summary(line, test=False):
    """automate.log 한 줄 → 관리자 텔레그램용 짧은 결과 문구"""
    def total(k):
        return sum((line.get(k) or {}).values())
    results = line.get("results") or []
    member_errs = [r for r in results if r.get("error")]
    mail_ = line.get("mail") or {}
    push = line.get("push") or {}
    bad = (not line.get("ok")) or member_errs or mail_.get("errors") or push.get("errors") \
        or (mail_.get("error") and "꺼짐" not in mail_["error"]) or push.get("error")
    out = ["[원픽] %s자동 실행 %s" % ("시험 " if test else "", "⚠️ 확인 필요" if bad else "✅ 정상"),
           "%s · %s초" % (line.get("at", ""), line.get("sec", ""))]
    if not line.get("ok"):
        out.append("수집 실패: %s" % (line.get("error") or "알 수 없음"))
    else:
        out.append("수집: 입찰공고 %d · 사전규격 %d · 낙찰 %d" % (total("kinds"), total("preKinds"), total("awardKinds")))
        if line.get("otherKinds"):
            out.append("LH·방위사업청: " + " · ".join("%s %d" % (k, v) for k, v in line["otherKinds"].items()))
        out.append("회원 %d명%s" % (len(results), " · 오류 %d명 (%s)" % (len(member_errs), ", ".join(r.get("code") or "?" for r in member_errs[:5]))
                                    if member_errs else ""))
    if test:
        out.append("메일·푸시: 시험 실행이라 보내지 않음")
        return "\n".join(out)
    if mail_.get("error"):
        out.append("메일: 못 보냄 — %s" % mail_["error"])
    elif mail_:
        out.append("메일: 보냄 %d · 공고 없음 %d · 이메일 없음 %d · 건너뜀 %d" % (mail_.get("sent", 0), mail_.get("noItems", 0),
                                                                 mail_.get("noEmail", 0), mail_.get("skipped", 0)))
    for e in (mail_.get("errors") or [])[:3]:
        out.append("  메일 오류: %s" % e)
    if push.get("error"):
        out.append("앱 푸시: 못 보냄 — %s" % push["error"])
    elif push:
        out.append("앱 푸시: 보냄 %d (기기 %d%s)" % (push.get("sent", 0), push.get("devices", 0),
                                                ", 새 공고 %d건" % push["new"] if push.get("new") else ""))
    for e in (push.get("errors") or [])[:3]:
        out.append("  푸시 오류: %s" % e)
    return "\n".join(out)


def _run_lock(data, wait=True):
    """예약 수집이 겹치지 않게 data/automate.lock 잠금. 잡은 파일(닫지 말 것) 또는 None(다른 실행 중, wait=False 일 때)"""
    try:
        import fcntl
    except ImportError:  # Windows (로컬 개발) — 잠금 없이
        return True
    f = open(os.path.join(data, "automate.lock"), "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except OSError:
        f.close()
        return None
    return f


def _log_line(res, started, **extra):
    """automate.log 한 줄"""
    line = {"at": started.strftime("%Y-%m-%d %H:%M:%S"), "sec": round((datetime.datetime.now() - started).total_seconds(), 1),
            "ok": res.get("ok"), "error": res.get("error", ""), "period": res.get("period"), "kinds": res.get("kinds"),
            "preKinds": res.get("preKinds"), "awardKinds": res.get("awardKinds"), "otherKinds": res.get("otherKinds"), "moved": res.get("moved"), "warnings": res.get("warnings"),
            "results": [{"code": r.get("code"), "bid": (r.get("bid") or {}).get("count"), "pre": (r.get("pre") or {}).get("count"),
                         "award": (r.get("award") or {}).get("count"), "error": r.get("error")} for r in res.get("results", [])]}
    line.update(extra)
    return line


def _append_log(data, line):
    try:
        with open(os.path.join(data, "automate.log"), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


HOURLY_ALERT = "hourly_alert.json"  # data/ — 매시간 수집 문제를 텔레그램으로 알린 날 (하루 한 번만)


def _main_hourly(nara_app, data, started, no_state=False):
    """매시간 수집: 저녁 실행과 같은 run()(같은 날은 전날 저녁부터 누적으로 다시 받음 → 오늘 파일이 계속 채워짐)
    + 아직 안 알린 맞춤 공고 앱 푸시 + 주간 글(주마다 한 번 — 월요일 08:00 첫 실행에서 만들어 PC 로그인 때 블로그 자동 임시저장, 2026-12-05).
    메일·낙찰 리포트·결과 요약은 저녁 실행에서. 문제 있을 때만 텔레그램(하루 한 번)"""
    try:
        apis = core.load_apis()
        res = (nara_app.bizone.run(scheduled=not no_state, apis=apis) if PK in apis
               else {"ok": False, "error": "API %s not registered" % PK})
    except Exception as e:
        res = {"ok": False, "error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    push = None
    if res.get("ok") and not no_state:
        try:
            import app_api
            push = app_api.push_new(nara_app)
            push["errors"] = push["errors"][:3]
        except Exception as e:
            push = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    hist = None
    if res.get("ok"):
        try:  # 수집 이력 DB 에 오늘 원본 반영 (바뀐 파일만)
            import history
            hist = history.sync()
        except Exception as e:
            hist = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    wk = None
    if not no_state:
        try:  # 주간 글: 지난주 원본만 씀 → 오늘 수집이 실패해도 만듦. 이미 만든 주면 바로 끝(weekly_state.json)
            import weekly
            wk = weekly.scheduled()
        except Exception as e:
            wk = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
        try:  # 홍보 점검표: 월요일 12시 지나면 그 주 한 번 텔레그램 (PC 보고 없으면 경고) — 실패해도 수집 결과와 무관
            import promo
            promo.watchdog()
        except Exception:
            pass
        try:  # 원문 사이트(나라장터·국방전자조달·LH) 응답 점검 — 앱 안내·관리자 텔레그램 (notice.py)
            import notice
            notice.check(nara_app)
        except Exception:
            pass
        try:  # wonpick.kr(A 레코드)이 DDNS 와 같은 IP 인지 — 집 IP 바뀌면 텔레그램 (domaincheck.py)
            import domaincheck
            domaincheck.check(data)
        except Exception:
            pass
    line = _log_line(res, started, mode="hourly", push=push, history=hist, **({"weekly": wk} if wk else {}))
    _append_log(data, line)
    bad = (not res.get("ok")) or any(r.get("error") for r in line["results"]) or (push or {}).get("errors") \
        or ((push or {}).get("error") and (push or {}).get("error") != "앱 푸시 미설정") or (wk or {}).get("error")
    if bad and not no_state:
        try:
            path = os.path.join(data, HOURLY_ALERT)
            day = started.strftime("%Y%m%d")
            if _jread(path, {}).get("day") != day:
                import telegram
                telegram.notify(run_summary(line).replace("자동 실행", "매시간 수집", 1) + "\n(오늘은 이 알림을 다시 보내지 않아요)")
                _jwrite(path, {"day": day})
        except Exception:
            pass
    print(json.dumps(line))
    return 0 if res.get("ok") else 1


def main(argv=None):
    """예약 실행용: python3 nara/bizone.py [--no-state] — 웹 '자동화' 버튼과 같은 일 + 마지막 실행 시각 기록.
    사용량은 사용자 'scheduler' 로 카운트, 결과는 data/automate.log 에 한 줄씩"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-state", action="store_true", help="마지막 실행 시각을 기록하지 않음 (시험용)")
    ap.add_argument("--hourly", action="store_true", help="매시간 수집: 수집 + 새 공고 앱 푸시 + 주간 글(주마다 한 번) (메일·리포트는 저녁 실행에서)")
    args = ap.parse_args(argv)
    here = os.path.dirname(os.path.abspath(__file__))
    data = os.environ.get("NARA_DATA") or os.path.join(here, "data")
    import nara_app  # data 폴더 지정 + core.call_api 를 사용량 카운트 버전으로 바꿈 (권한 내리기 전에 읽어 둠)
    _drop_root(data)
    nara_app._CTX.user = "scheduler"
    started = datetime.datetime.now()
    lock = _run_lock(data, wait=not args.hourly)
    if lock is None:  # 다른 수집이 도는 중 (매시간 실행은 기다리지 않고 건너뜀)
        print(json.dumps({"at": started.strftime("%Y-%m-%d %H:%M:%S"), "mode": "hourly", "skipped": "busy"}))
        return 0
    if args.hourly:
        return _main_hourly(nara_app, data, started, args.no_state)
    try:
        apis = core.load_apis()
        if PK not in apis:
            res = {"ok": False, "error": "API %s not registered" % PK}
        else:
            res = nara_app.bizone.run(scheduled=not args.no_state, apis=apis)
    except Exception as e:  # 예약 실행이라 어디서 죽었는지 로그로 남김
        res = {"ok": False, "error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    try:  # 무료 기간이 끝난 회원 → 관리자 텔레그램 (한 번만)
        notify_expired(res.get("expired"))
    except Exception:
        pass
    rep = None
    try:  # 낙찰 결과 통계 리포트: 원본 보충 + 매달 연간 회원 리포트 (실패해도 입찰공고 자동화 결과에는 영향 없음)
        import report
        if report.AWARD_PK in core.load_apis():
            rep = report.daily()
            rep = {"calls": rep["calls"], "missing": rep["missing"], "warnings": rep["warnings"],
                   "reports": [{"code": x.get("code"), "count": x.get("count"), "error": x.get("error")} for x in rep["reports"]]}
        else:
            rep = {"error": "낙찰정보서비스(%s)가 API 목록에 없음" % report.AWARD_PK}
    except Exception as e:
        rep = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    fill = None
    if not args.no_state:
        try:  # 지난 공고 보충(12-01 이전 등 원본 없는 날) — 하루 몇 날씩, 실패해도 다른 일에 영향 없음 (2026-12-07)
            fill = backfill(apis=core.load_apis(), floor=BACKFILL_FROM)
        except Exception as e:
            fill = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    hist = None
    try:  # 수집 이력 DB(history.db)에 바뀐 원본만 반영 — 입찰공고·사전규격·낙찰 (앱 통계 첫 요청이 느리지 않게)
        import agency
        hist = agency.load()
    except Exception as e:
        hist = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    sent = None
    if res.get("ok") and not args.no_state:
        try:  # 회원 메일: 오늘 맞춤 공고가 있는 회원에게 본문 + 합친 엑셀 첨부 (실패해도 자동화 결과에는 영향 없음)
            import daily_mail
            sent = daily_mail.send_daily(res)
            sent["errors"] = sent["errors"][:3]
        except Exception as e:
            sent = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    push = None
    if res.get("ok") and not args.no_state:
        try:  # 안드로이드 앱 푸시: 오늘 수집분 중 아직 안 알린 맞춤 공고 (매시간 실행과 같은 기록, 실패해도 자동화 결과에는 영향 없음)
            import app_api
            push = app_api.push_new(nara_app)
            push["errors"] = push["errors"][:3]
        except Exception as e:
            push = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    wk = None
    if res.get("ok") and not args.no_state:
        try:  # 주간 업종별 공고 글: 주마다 한 번 지난주 글 + 홈페이지 페이지 (원본만 씀, 실패해도 자동화 결과에는 영향 없음)
            import weekly
            wk = weekly.scheduled()
        except Exception as e:
            wk = {"error": "%s: %s" % (type(e).__name__, _mask(str(e)))}
    line = _log_line(res, started, report=rep, mail=sent, push=push, weekly=wk, history=hist, backfill=fill)
    _append_log(data, line)
    try:  # 실행 결과를 관리자 텔레그램으로 (PC 없이도 매일 확인 — 2026-12-03 메일이 조용히 안 나간 일 이후)
        import telegram
        telegram.notify(run_summary(line, test=args.no_state))
    except Exception:
        pass
    print(json.dumps(line))  # ensure_ascii → NAS 콘솔(ASCII)에서도 안전
    return 0 if res.get("ok") and not any(r.get("error") for r in res.get("results", [])) else 1


if __name__ == "__main__":
    raise SystemExit(main())
