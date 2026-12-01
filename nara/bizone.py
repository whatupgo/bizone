# -*- coding: utf-8 -*-
"""
bizone 자동화 — 그날 올라온 입찰공고 '전체'를 한 번 받아 두고, 업체별 조건으로 걸러 업체마다 엑셀(xlsx)로 저장

검색조건 파일: web/blog/bizone/*.txt  (업체 하나에 파일 하나 권장, 여러 업체를 한 파일에 써도 됨)

  ① 한 줄 형식      bizone 정보화, 유지보수, ISMP, ISP -청소 -경비
                    (첫 단어 = 업체명, 나머지 = 포함 단어, '-' 로 시작하면 제외 단어)
  ② 항목 형식      회사: bizone
                    포함: 정보화, 유지보수, ISMP, ISP      (* 이면 전부)
                    제외: 청소, 경비                       (선택)
                    구분: 용역, 물품, 공사                 (선택, 기본 용역. '전체' = 셋 다)
                    금액: 5000만~10억                      (선택, 배정예산·추정가격 기준. 예: 1억~ / ~3억)
  # 로 시작하는 줄은 무시. 단어 비교는 공고명에서, 대소문자·띄어쓰기 무시

동작 (run)
  1. 기간: 지난 '예약 실행' 이 끝난 시각 ~ 지금 (처음이면 최근 24시간, 최대 7일)
     → 평일 20:00 예약이면 '전날 20시~오늘 20시', 월요일은 금요일 20시부터
  2. 업체들이 원하는 구분(용역/물품/공사)만 전체 페이지 조회 (API 호출 수는 업체 수와 무관)
  3. 원본: data/bids/YYYYMMDD.json (비공개) + bizone/_all/YYYYMMDD_all.xlsx
  4. 업체별: bizone/<업체명>/YYYYMMDD_bid.xlsx
  5. 각 폴더의 지난 파일은 backup/ 로 옮김 → 폴더에는 오늘 파일만 남음
  예약 실행(main)만 '마지막 실행 시각' 을 기록. 웹 '자동화' 버튼은 같은 기간으로 미리 돌려 보는 것(오늘 파일을 덮어씀)

웹서비스(nara_app 'automate')·예약 실행(python3 bizone.py)·dev/bizone_export.py 가 같이 쓴다.
"""
import datetime
import json
import os
import re
import zipfile
from xml.sax.saxutils import escape

import core

FOLDER = os.environ.get("NARA_PRESETS") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bizone")
PK = "15129394"  # 입찰공고정보서비스
KINDS = {"용역": "getBidPblancListInfoServcPPSSrch02",
         "물품": "getBidPblancListInfoThngPPSSrch02",
         "공사": "getBidPblancListInfoCnstwkPPSSrch02"}
DEFAULT_KINDS = ["용역"]
ALL_DIR, BACKUP_DIR = "_all", "backup"
COMPANY_RE = re.compile(r"^[\w.\-가-힣]{1,40}$")
FILE_RE = re.compile(r"^\d{8}_[a-z]+\.(xlsx|csv)$")
MAX_DAYS = 7  # 나라장터 입찰공고 조회 기간 한도
AMOUNT_KEYS = ("asignBdgtAmt", "presmptPrce", "bdgtAmt")
# (키, 제목, 열 너비, 형식)  형식: s 문자열, n 금액, u 링크
COLS = [("_구분", "구분", 6, "s"), ("_일치", "일치 단어", 14, "s"), ("bidNtceNo", "공고번호", 15, "s"),
        ("bidNtceOrd", "차수", 5, "s"), ("bidNtceNm", "공고명", 60, "s"), ("ntceInsttNm", "공고기관", 24, "s"),
        ("dminsttNm", "수요기관", 24, "s"), ("asignBdgtAmt", "배정예산", 15, "n"), ("presmptPrce", "추정가격", 15, "n"),
        ("bidNtceDt", "공고일시", 17, "s"), ("bidClseDt", "입찰마감일시", 17, "s"), ("opengDt", "개찰일시", 17, "s"),
        ("cntrctCnclsMthdNm", "계약방법", 16, "s"), ("bidNtceDtlUrl", "공고상세", 10, "u")]


def _fs(p):
    """파일 경로를 UTF-8 바이트로 — NAS uWSGI 의 파이썬은 파일시스템 인코딩이 ASCII 라 한글 경로를 str 로 못 다룸"""
    return p.encode("utf-8") if isinstance(p, str) else p


def data_dir():
    return os.environ.get("NARA_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _norm(s):
    return re.sub(r"\s+", "", str(s or "")).lower()


def _words(s):
    out = []
    for w in re.split(r"[,，]+|\s+", s or ""):
        w = w.strip()[:40]
        if w and w not in out:
            out.append(w)
    return out


# ======================================================================= 금액
def won(s):
    """'5000만' '1억5000만' '1.5억' '300,000,000' → 원 (int). 못 읽으면 None"""
    s = re.sub(r"[,\s원]", "", s or "")
    if not s:
        return None
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)억)?(?:(\d+(?:\.\d+)?)만)?(\d+)?", s)
    if not m or not any(m.groups()):
        return None
    eok, man, rest = m.groups()
    return int(float(eok or 0) * 10 ** 8 + float(man or 0) * 10 ** 4 + int(rest or 0))


def parse_amount(s):
    """'5000만~10억' → (50000000, 1000000000), '1억~' → (1억, None). 형식 오류면 ValueError"""
    s = (s or "").strip()
    if not s:
        return None
    lo, sep, hi = s.partition("~")
    lo, hi = won(lo), won(hi)
    if (not sep and lo is None) or (sep and lo is None and hi is None) or (lo is not None and hi is not None and lo > hi):
        raise ValueError("금액 형식을 읽을 수 없습니다 (예: 5000만~10억, 1억~, ~3억)")
    return (lo, hi if sep else None)


def item_amount(it):
    for k in AMOUNT_KEYS:
        try:
            v = int(float(str(it.get(k) or "0").replace(",", "")))
        except ValueError:
            continue
        if v > 0:
            return v
    return 0


# ======================================================================= 검색조건 파일
KEYMAP = {"회사": "company", "업체": "company", "업체명": "company", "회사명": "company",
          "포함": "include", "검색어": "include", "키워드": "include",
          "제외": "exclude", "구분": "kinds", "금액": "amount"}
LINE_KV = re.compile(r"^\s*(%s)\s*[:：]\s*(.*)$" % "|".join(sorted(KEYMAP, key=len, reverse=True)))


def _finish(p):
    """항목을 정리하고 잘못된 곳은 p['error'] 에"""
    errs = []
    c = p.get("company", "")
    if not COMPANY_RE.match(c) or c.strip(".") == "" or c in (ALL_DIR, BACKUP_DIR):
        errs.append("업체명에 쓸 수 없는 이름입니다 (글자·숫자·._- 만, _all·backup 제외)")
    inc = p.get("include", [])
    p["all"] = "*" in inc
    p["include"] = [w for w in inc if w != "*"][:30]
    p["exclude"] = p.get("exclude", [])[:30]
    if not p["include"] and not p["all"]:
        errs.append("포함 단어가 없습니다 (전부 받으려면 '포함: *')")
    kinds = p.get("kinds") or list(DEFAULT_KINDS)
    if "전체" in kinds:
        kinds = list(KINDS)
    bad = [k for k in kinds if k not in KINDS]
    if bad:
        errs.append("구분은 용역·물품·공사·전체 중에서: %s" % ", ".join(bad))
    p["kinds"] = [k for k in KINDS if k in kinds]
    try:
        p["amount"] = parse_amount(p.get("amount_text", ""))
    except ValueError as e:
        p["amount"] = None
        errs.append(str(e))
    p.pop("amount_text", None)
    if errs:
        p["error"] = " / ".join(errs)
    return p


def parse_presets(text, fname=""):
    out, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = LINE_KV.match(line)
        if m:
            key, val = KEYMAP[m.group(1)], m.group(2).strip()
            if key == "company":
                if cur:
                    out.append(_finish(cur))
                cur = {"file": fname, "company": val.split()[0] if val else ""}
                continue
            if cur is None:
                cur = {"file": fname, "company": ""}
            if key == "amount":
                cur["amount_text"] = val
            else:
                cur.setdefault(key, [])
                cur[key] += [w for w in _words(val) if w not in cur[key]]
            continue
        # 한 줄 형식: 업체명 단어... -제외단어...
        if cur:
            out.append(_finish(cur))
            cur = None
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        inc, exc = [], []
        for w in _words(parts[1]):
            if w[0] in "-!":
                if len(w) > 1:
                    exc.append(w[1:])
            else:
                inc.append(w)
        out.append(_finish({"file": fname, "company": parts[0], "include": inc, "exclude": exc}))
    if cur:
        out.append(_finish(cur))
    return out


def load_presets(folder=None):
    """bizone/*.txt 의 업체 조건 목록 (최대 100개)"""
    folder = folder or FOLDER
    out = []
    try:
        names = sorted(n for n in os.listdir(_fs(folder)) if n.lower().endswith(b".txt"))
    except OSError:
        return out
    for bname in names:
        path = os.path.join(_fs(folder), bname)
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > 65536:
                continue
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        out += parse_presets(text, bname.decode("utf-8", "replace"))
    return out[:100]


def match(p, it):
    """업체 조건에 맞으면 일치 단어 목록(전부 받기면 ['*']), 아니면 None"""
    if it.get("_구분") not in p["kinds"]:
        return None
    name = _norm(it.get("bidNtceNm"))
    if any(_norm(w) in name for w in p["exclude"]):
        return None
    hits = ["*"] if p["all"] else [w for w in p["include"] if _norm(w) in name]
    if not hits:
        return None
    if p.get("amount"):
        lo, hi = p["amount"]
        amt = item_amount(it)
        if amt and ((lo is not None and amt < lo) or (hi is not None and amt > hi)):
            return None  # 금액이 없는 공고는 놓치지 않게 포함
    return hits


# ======================================================================= xlsx (표준 라이브러리만)
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _x(v):
    return escape(_BAD_XML.sub("", str(v)), {'"': "&quot;"})


def write_xlsx(path, title, items):
    """1행 = 제목(조회 정보), 2행 = 열 이름(필터·틀 고정), 3행부터 공고. 상세URL 은 클릭되는 링크"""
    rows, links = [], []
    rows.append('<row r="1"><c r="A1" t="inlineStr" s="4"><is><t>%s</t></is></c></row>' % _x(title))
    rows.append('<row r="2">%s</row>' % "".join(
        '<c r="%s2" t="inlineStr" s="1"><is><t>%s</t></is></c>' % (_col(i), _x(c[1])) for i, c in enumerate(COLS)))
    for n, it in enumerate(items, start=3):
        cells = []
        for i, (key, _, _, kind) in enumerate(COLS):
            ref = "%s%d" % (_col(i), n)
            v = it.get(key)
            v = "" if v is None else str(v)
            if not v:
                continue
            if kind == "n" and re.fullmatch(r"\d+(\.\d+)?", v.replace(",", "")):
                cells.append('<c r="%s" s="3"><v>%s</v></c>' % (ref, v.replace(",", "")))
            elif kind == "u" and v.startswith(("http://", "https://")):
                links.append((ref, v))
                cells.append('<c r="%s" t="inlineStr" s="2"><is><t>공고 보기</t></is></c>' % ref)
            else:
                cells.append('<c r="%s" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, _x(v)))
        rows.append('<row r="%d">%s</row>' % (n, "".join(cells)))
    last = "%s%d" % (_col(len(COLS) - 1), max(2, len(items) + 2))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
             'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="2" topLeftCell="A3" activePane="bottomLeft" state="frozen"/>'
             '</sheetView></sheetViews><cols>%s</cols><sheetData>%s</sheetData><autoFilter ref="A2:%s"/>%s</worksheet>') % (
        "".join('<col min="%d" max="%d" width="%d" customWidth="1"/>' % (i + 1, i + 1, c[2]) for i, c in enumerate(COLS)),
        "".join(rows), last,
        ("<hyperlinks>%s</hyperlinks>" % "".join('<hyperlink ref="%s" r:id="rId%d"/>' % (ref, k + 1)
                                                  for k, (ref, _) in enumerate(links))) if links else "")
    sheet_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>') % "".join(
        '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        'Target="%s" TargetMode="External"/>' % (k + 1, _x(url)) for k, (_, url) in enumerate(links))
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="4"><font><sz val="10"/><name val="맑은 고딕"/></font>'
              '<font><b/><sz val="10"/><name val="맑은 고딕"/></font>'
              '<font><u/><sz val="10"/><color rgb="FF0563C1"/><name val="맑은 고딕"/></font>'
              '<font><b/><sz val="11"/><name val="맑은 고딕"/></font></fonts>'
              '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
              '<fill><patternFill patternType="solid"><fgColor rgb="FFDDEBF7"/></patternFill></fill></fills>'
              '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
              '<cellXfs count="5"><xf/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/>'
              '<xf fontId="2" applyFont="1"/><xf numFmtId="3" applyNumberFormat="1"/><xf fontId="3" applyFont="1"/></cellXfs>'
              '</styleSheet>')
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        '<sheet name="입찰공고" sheetId="1" r:id="rId1"/></sheets>'
        '<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">\'입찰공고\'!$A$2:$%s$%d</definedName></definedNames>'
        '</workbook>' % (_col(len(COLS) - 1), max(2, len(items) + 2)),
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>',
        "xl/styles.xml": styles,
        "xl/worksheets/sheet1.xml": sheet,
    }
    if links:
        files["xl/worksheets/_rels/sheet1.xml.rels"] = sheet_rels
    path = _fs(path)
    tmp = path + b".tmp"
    with open(tmp, "wb") as fh, zipfile.ZipFile(fh, "w", zipfile.ZIP_DEFLATED) as z:  # zipfile 은 bytes 경로를 못 받음
        for name, body in files.items():
            z.writestr(name, body.encode("utf-8"))
    os.replace(tmp, path)


# ======================================================================= 기간·상태·정리
def _state_path():
    return os.path.join(data_dir(), "automate_state.json")


def load_state():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(d):
    tmp = _state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, _state_path())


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
    """folder 안의 날짜 파일(YYYYMMDD_*.xlsx/csv) 중 keep 이 아닌 것을 folder/backup/ 으로 옮김 → 옮긴 수"""
    n = 0
    try:
        names = os.listdir(_fs(folder))
    except OSError:
        return 0
    for b in names:
        name = b.decode("utf-8", "replace")
        if name == keep or not FILE_RE.match(name) or not os.path.isfile(os.path.join(_fs(folder), b)):
            continue
        dst = os.path.join(_fs(folder), _fs(BACKUP_DIR))
        os.makedirs(dst, exist_ok=True)
        os.replace(os.path.join(_fs(folder), b), os.path.join(dst, b))
        n += 1
    return n


def _save_raw(day, items, meta):
    d = os.path.join(data_dir(), "bids")
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, day + ".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dict(meta, items=items), f, ensure_ascii=False)
    os.replace(tmp, os.path.join(d, day + ".json"))
    for old in sorted(n for n in os.listdir(d) if n.endswith(".json"))[:-90]:  # 원본은 90일치만 보관
        os.remove(os.path.join(d, old))


# ======================================================================= 실행
def collect(kinds, bgn, end):
    """구분별 전체 페이지 조회 → (공고 목록, 구분별 건수, 경고) / 실패 시 RuntimeError"""
    items, seen, counts, warns = [], set(), {}, []
    params = {"inqryDiv": "1", "inqryBgnDt": bgn, "inqryEndDt": end}
    for kind in kinds:
        res = core.call_all(PK, KINDS[kind], params, 1, 999, True, None, None)
        if not res.get("ok"):
            raise RuntimeError("%s 조회 실패: %s" % (kind, core.mask(str(res.get("error") or "알 수 없는 오류"))))
        got = 0
        for it in res["items"]:
            sig = (kind, it.get("bidNtceNo"), it.get("bidNtceOrd"))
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


def run(folder=None, now=None, scheduled=False):
    """전체 수집 → 업체별 xlsx → 지난 파일 backup. 결과 요약 dict"""
    folder = folder or FOLDER
    now = (now or datetime.datetime.now()).replace(second=0, microsecond=0)
    day = now.strftime("%Y%m%d")
    presets = load_presets(folder)
    if not presets:
        return {"ok": False, "error": "bizone 폴더에 검색조건 txt 파일이 없습니다."}
    good = [p for p in presets if not p.get("error")]
    kinds = [k for k in KINDS if any(k in p["kinds"] for p in good)]
    st = load_state()
    # 오늘 이미 예약 실행이 됐으면 오늘 파일의 시작 시각을 그대로 (다시 돌려도 오늘 파일이 줄어들지 않게)
    start, end = window(now, st.get("start") if st.get("day") == day else st.get("last"))
    bgn_s, end_s = start.strftime("%Y%m%d%H%M"), end.strftime("%Y%m%d%H%M")
    out = {"ok": True, "date": day, "period": [bgn_s, end_s], "kinds": {}, "warnings": [], "results": [], "moved": 0}
    items = []
    if kinds:
        try:
            items, out["kinds"], out["warnings"] = collect(kinds, bgn_s, end_s)
        except RuntimeError as e:
            return dict(out, ok=False, error=str(e))
    items.sort(key=lambda it: (str(it.get("bidClseDt") or "9999"), str(it.get("bidNtceNo") or "")))
    period = "%s ~ %s" % (start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M"))
    try:
        _save_raw(day, items, {"period": [bgn_s, end_s], "kinds": out["kinds"]})
        all_dir = os.path.join(folder, ALL_DIR)
        os.makedirs(_fs(all_dir), exist_ok=True)
        name = "%s_all.xlsx" % day
        write_xlsx(os.path.join(all_dir, name), "입찰공고 전체 (%s) · 공고일시 %s · %d건" % ("·".join(kinds), period, len(items)), items)
        out["moved"] += move_old(all_dir, name)
        out["all"] = {"file": name, "count": len(items)}
    except OSError as e:
        return dict(out, ok=False, error="파일 저장 실패 (NAS 폴더 쓰기 권한 확인): %s" % e.strerror)
    for p in presets:
        r = {"company": p["company"], "file": p["file"]}
        out["results"].append(r)
        if p.get("error"):
            r["error"] = p["error"]
            continue
        rows, per = [], {}
        for it in items:
            hits = match(p, it)
            if hits is None:
                continue
            for h in hits:
                per[h] = per.get(h, 0) + 1
            rows.append(dict(it, _일치=", ".join(hits)))
        cond = "포함 %s" % ("전부" if p["all"] else ", ".join(p["include"]))
        if p["exclude"]:
            cond += " / 제외 " + ", ".join(p["exclude"])
        cond += " / " + "·".join(p["kinds"])
        name = "%s_bid.xlsx" % day
        try:
            cdir = os.path.join(folder, p["company"])
            os.makedirs(_fs(cdir), exist_ok=True)
            write_xlsx(os.path.join(cdir, name), "%s 입찰공고 · 공고일시 %s · %s · %d건" % (p["company"], period, cond, len(rows)), rows)
            out["moved"] += move_old(cdir, name)
        except OSError as e:
            r["error"] = "파일 저장 실패 (NAS 폴더 쓰기 권한 확인): %s" % e.strerror
            continue
        r.update(count=len(rows), name=name, perKeyword=per)
    if scheduled:
        save_state({"last": end_s, "start": bgn_s, "day": day})
    return out


# ======================================================================= 결과 파일 (웹 다운로드용)
def list_files(folder=None):
    """업체별 현재(오늘) 파일과 backup 개수"""
    folder = folder or FOLDER
    out = []
    try:
        names = sorted(os.listdir(_fs(folder)))
    except OSError:
        return out
    for b in names:
        c = b.decode("utf-8", "replace")
        d = os.path.join(_fs(folder), b)
        if not os.path.isdir(d) or not (c == ALL_DIR or COMPANY_RE.match(c)) or c == BACKUP_DIR:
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
        out.append({"company": c, "files": files, "backup": nb})
    out.sort(key=lambda x: (x["company"] != ALL_DIR, x["company"]))
    return out


def file_path(company, name, backup=False, folder=None):
    """다운로드할 파일의 바이트 경로 (이름 검사 통과 + 실제 파일일 때만), 아니면 None"""
    folder = folder or FOLDER
    if not (company == ALL_DIR or (COMPANY_RE.match(company or "") and company.strip(".") and company != BACKUP_DIR)):
        return None
    if not FILE_RE.match(name or ""):
        return None
    parts = [folder, company] + ([BACKUP_DIR] if backup else []) + [name]
    p = os.path.join(*[_fs(x) for x in parts])
    return p if os.path.isfile(p) else None


# ======================================================================= 예약 실행 (DSM 작업 스케줄러)
def _drop_root(path):
    """root(작업 스케줄러)로 실행되면 data 폴더 주인 권한으로 바꿔 실행 — root 소유 파일이 생겨 웹서비스가 못 쓰는 일 방지"""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    st = os.stat(path)
    if st.st_uid != 0:
        import pwd
        os.initgroups(pwd.getpwuid(st.st_uid).pw_name, st.st_gid)  # 보조 그룹까지 (웹서비스와 같은 읽기 권한)
        os.setgid(st.st_gid)
        os.setuid(st.st_uid)


def main(argv=None):
    """예약 실행용: python3 nara/bizone.py [--no-state] — 웹 '자동화' 버튼과 같은 일 + 마지막 실행 시각 기록.
    사용량은 사용자 'scheduler' 로 카운트, 결과는 data/automate.log 에 한 줄씩"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-state", action="store_true", help="마지막 실행 시각을 기록하지 않음 (시험용)")
    args = ap.parse_args(argv)
    here = os.path.dirname(os.path.abspath(__file__))
    data = os.environ.get("NARA_DATA") or os.path.join(here, "data")
    import nara_app  # data 폴더 지정 + core.call_api 를 사용량 카운트 버전으로 바꿈 (권한 내리기 전에 읽어 둠)
    _drop_root(data)
    nara_app._CTX.pk, nara_app._CTX.user = PK, "scheduler"
    started = datetime.datetime.now()
    try:
        if PK not in core.load_apis():
            res = {"ok": False, "error": "API %s not registered" % PK}
        else:
            res = nara_app.bizone.run(scheduled=not args.no_state)
    except Exception as e:  # 예약 실행이라 어디서 죽었는지 로그로 남김
        res = {"ok": False, "error": "%s: %s" % (type(e).__name__, core.mask(str(e)))}
    line = {"at": started.strftime("%Y-%m-%d %H:%M:%S"), "sec": round((datetime.datetime.now() - started).total_seconds(), 1),
            "ok": res.get("ok"), "error": res.get("error", ""), "period": res.get("period"), "kinds": res.get("kinds"),
            "moved": res.get("moved"), "warnings": res.get("warnings"),
            "results": [{k: r.get(k) for k in ("company", "count", "error")} for r in res.get("results", [])]}
    try:
        with open(os.path.join(data, "automate.log"), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass
    print(json.dumps(line))  # ensure_ascii → NAS 콘솔(ASCII)에서도 안전
    return 0 if res.get("ok") and not any(r.get("error") for r in res.get("results", [])) else 1


if __name__ == "__main__":
    raise SystemExit(main())
