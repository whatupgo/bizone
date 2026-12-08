"""주간 업종별 공고 정리 글 — 블로그 초안 + 홈페이지 공개 페이지 (홍보용 콘텐츠)

- 데이터: bizone 자동화가 모아 둔 원본 data/bids|prespec/YYYYMMDD.json (추가 API 호출 없음)
- 한 주 = 월~일 (입찰공고는 공고일시, 사전규격은 접수일시 기준). 업종(SECTORS)마다 글 하나
- 결과: data/weekly/<월요일 YYYYMMDD>.json  (관리자 페이지 📝 주간 글 탭에서 미리보기·복사·블로그 게시 표시)
        홈페이지 정적 페이지 <web>/weekly/index.html, <web>/weekly/<YYYYMMDD>-<업종>.html
- 예약 실행(bizone.main, 매시간·저녁)이 주마다 한 번 지난주 글을 만듦 (data/weekly_state.json) — 보통 월요일 08:00
표준 라이브러리만, Python 3.9.
"""
import datetime
import hashlib
import hmac
import html
import json
import os
import re
import secrets

import bizone

SITE_URL = "https://wonpick.kr"
# 홈페이지(wonpick.kr, 예전 wonpick.dscloud.biz) 문서 루트 = web/home (2026-12-04, web 전체를 공개하던 것을 분리) → web/home/weekly
SITE_DIR = os.environ.get("NARA_SITE") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "home", "weekly")
TOP_BIDS = 10
TOP_PRE = 5
TOP_AGENCY = 5
KEEP_WEEKS = 104  # data/weekly 보관 주 수 (2년)

# 업종 — 순서 = 블로그에 올릴 순서. 포함/제외는 공고명(사전규격은 품명)에서 대소문자·띄어쓰기 무시하고 비교
SECTORS = [
    {"slug": "it", "name": "정보화·SW",
     "include": ["정보화", "정보시스템", "소프트웨어", "SW", "ISP", "ISMP", "홈페이지", "누리집", "전산", "플랫폼",
                 "시스템구축", "시스템고도화", "시스템유지", "데이터베이스", "DB구축", "클라우드", "인공지능", "AI", "빅데이터", "정보보호"],
     "exclude": ["청소", "경비", "시설물", "조경"],
     "tip": "정보화 사업은 사전규격 공개 단계에서 제안요청서(RFP) 초안을 볼 수 있습니다. 의견 등록 기간에 요구사항을 미리 검토해 두면 본 공고 뒤 제안서 준비 시간을 크게 줄일 수 있습니다.",
     "tags": ["정보화사업", "SI입찰", "SW유지보수", "ISP", "정보시스템"]},
    {"slug": "clean", "name": "청소·미화",
     "include": ["청소", "미화", "환경미화", "방역", "소독", "위생관리", "저수조"],
     "exclude": ["청소년", "청소차", "하수"],
     "tip": "청소·미화 용역은 인건비 비중이 커서 최저임금·노임단가 반영 여부를 꼭 확인해야 합니다. 과업지시서의 인원·근무시간과 산출내역서를 비교해 보세요.",
     "tags": ["청소용역", "미화용역", "건물청소", "방역소독"]},
    {"slug": "security", "name": "경비·보안",
     "include": ["경비", "경호", "보안요원", "보안근무", "안전요원", "안전관리요원", "주차관리", "당직"],
     "exclude": ["경비행기", "정보보안", "경비지출"],
     "tip": "경비 용역은 경비업 허가와 지역 제한 여부가 참가 자격을 가릅니다. 공고문의 지역제한·업종제한 항목부터 확인하세요.",
     "tags": ["경비용역", "시설경비", "보안용역", "주차관리"]},
    {"slug": "facility", "name": "시설관리",
     "include": ["시설관리", "시설물관리", "시설물유지", "건물관리", "종합관리", "위탁관리", "승강기", "소방시설", "전기안전", "기계설비", "냉난방"],
     "exclude": ["정보시스템", "전산"],
     "tip": "시설관리 용역은 기술인력 자격(전기·기계·소방) 배치 기준이 핵심입니다. 과업지시서의 상주 인력 요건을 먼저 확인하세요.",
     "tags": ["시설관리용역", "건물관리", "소방시설관리", "승강기유지보수"]},
    {"slug": "edu", "name": "교육·연수",
     "include": ["교육", "연수", "강의", "아카데미", "역량강화", "직무교육", "교육프로그램"],
     "exclude": ["교육청", "교육지원청", "교육시설", "청사관리", "청소", "경비", "시설관리", "교육관건립"],
     "tip": "교육·연수 용역은 협상에 의한 계약이 많아 강사진 구성과 커리큘럼이 평가를 좌우합니다. 비슷한 기관의 이전 과업을 참고하면 제안 방향을 잡기 쉽습니다.",
     "tags": ["교육용역", "연수용역", "위탁교육", "교육운영"]},
    {"slug": "research", "name": "연구·컨설팅",
     "include": ["연구", "학술", "컨설팅", "타당성", "기본계획", "실태조사", "수요조사", "만족도조사", "성과평가", "진단"],
     "exclude": ["청소", "경비", "시설관리", "건설사업관리", "연구시설", "연구동"],
     "tip": "연구·컨설팅 용역은 사전규격 단계에서 과업 범위가 바뀌는 경우가 많습니다. 의견 등록으로 과업 범위나 기간이 현실적인지 짚어 두면 좋습니다.",
     "tags": ["연구용역", "학술용역", "컨설팅용역", "타당성조사"]},
    {"slug": "pr", "name": "홍보·디자인·영상",
     "include": ["홍보", "디자인", "영상", "콘텐츠", "광고", "인쇄", "책자", "SNS", "유튜브", "브랜드"],
     "exclude": ["의료영상", "영상판독", "영상장비", "영상진단", "청소", "경비", "시설관리", "홍보관건립", "홍보관공사"],
     "tip": "홍보·영상 용역은 포트폴리오 평가 비중이 높습니다. 공고기관과 비슷한 성격의 기관 작업물을 앞에 두면 유리합니다.",
     "tags": ["홍보용역", "영상제작", "디자인용역", "SNS홍보"]},
    {"slug": "event", "name": "행사·축제",
     "include": ["행사", "축제", "박람회", "기념식", "포럼", "세미나", "심포지엄", "전시", "페스티벌"],
     "exclude": ["시설관리", "청소", "경비", "전시관건립", "전시관공사", "전시물제작설치"],
     "tip": "행사 대행 용역은 일정이 촉박한 경우가 많아 공고부터 마감까지 기간이 짧습니다. 비슷한 행사를 해마다 여는 기관은 지난해 공고를 미리 살펴 두세요.",
     "tags": ["행사대행", "축제용역", "행사기획", "박람회"]},
    {"slug": "engineering", "name": "설계·감리·측량",
     "include": ["설계", "감리", "측량", "지반조사", "안전진단", "정밀점검", "감정평가", "건설사업관리"],
     "exclude": ["시스템설계", "교육과정설계"],
     "tip": "엔지니어링 용역은 PQ(사업수행능력평가) 기준이 공고마다 다릅니다. 실적 인정 범위와 기술인 등급 요건을 먼저 비교해 보세요.",
     "tags": ["설계용역", "감리용역", "측량용역", "엔지니어링"]},
]
SECTOR_BY = {s["slug"]: s for s in SECTORS}
INTROS = [
    "지난주({period}) 나라장터에 올라온 {name} 분야 공고를 정리했습니다. 입찰공고 {bids}건, 사전규격 {pres}건이 새로 나왔습니다.",
    "{name} 분야 입찰을 준비하는 분들을 위해 {period} 나라장터 신규 공고를 모았습니다. 이번 주는 입찰공고 {bids}건, 사전규격 {pres}건입니다.",
    "{period} 한 주 동안 나라장터에 등록된 {name} 관련 입찰공고는 {bids}건, 사전규격은 {pres}건이었습니다. 금액이 큰 순서로 정리했습니다.",
]


# ----------------------------------------------------------------------- 날짜·금액
def monday(d):
    return d - datetime.timedelta(days=d.weekday())


def default_week(today=None):
    """지난주 월요일 (오늘이 속한 주는 아직 안 끝남)"""
    return monday(today or datetime.date.today()) - datetime.timedelta(days=7)


def week_label(mon):
    """ISO 방식 — 그 주 목요일이 속한 달의 몇째 주. 예) 12월 1주차"""
    thu = mon + datetime.timedelta(days=3)
    return "%d월 %d주차" % (thu.month, (thu.day - 1) // 7 + 1), thu.year


def period_text(mon):
    sun = mon + datetime.timedelta(days=6)
    return "%d.%d~%d.%d" % (mon.month, mon.day, sun.month, sun.day)


def krw(n):
    """1660000000 → '16억 6,000만원', 8000000 → '800만원'"""
    n = int(n or 0)
    if n <= 0:
        return "-"
    eok, man = divmod(n // 10000, 10000)
    if eok and man:
        return "%s억 %s만원" % (format(eok, ","), format(man, ","))
    if eok:
        return "%s억원" % format(eok, ",")
    if man:
        return "%s만원" % format(man, ",")
    return "%s원" % format(n, ",")


def _date(s):
    m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})", str(s or ""))
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


LONG_DAYS = 90       # 그 주 월요일보다 마감이 이만큼 넘게 멀면(조달청 단가계약 등) '상시접수(~연.월.일)' — 연도 없는 '10/1' 오해 방지


def _short_dt(s, week=None):
    m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})[ T]?(\d{2})?:?(\d{2})?", str(s or ""))
    if not m:
        return "-"
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        far = week and (datetime.date(y, mo, d) - datetime.datetime.strptime(str(week), "%Y%m%d").date()).days > LONG_DAYS
    except ValueError:
        far = False
    if far:
        return "상시접수(~%d.%02d.%02d)" % (y, mo, d)
    m = re.match(r"\d{4}-?(\d{2})-?(\d{2})[ T]?(\d{2})?:?(\d{2})?", str(s or ""))
    out = "%d/%d" % (int(m.group(1)), int(m.group(2)))
    return out + (" %s:%s" % (m.group(3), m.group(4)) if m.group(3) else "")


# ----------------------------------------------------------------------- 데이터
def load_week(mon):
    """그 주(월~일)에 공고·등록된 입찰공고·사전규격 (원본 파일은 수집한 날 기준이라 다음 주 화요일 파일까지 봄)"""
    sun = mon + datetime.timedelta(days=6)
    days = [(mon + datetime.timedelta(days=i)).strftime("%Y%m%d") for i in range(9)]
    out = {}
    for sub, date_key, id_key in (("bids", "bidNtceDt", "bidNtceNo"), ("prespec", "rcptDt", "bfSpecRgstNo")):
        best = {}
        for day in days:
            d = bizone.read_raw(sub, day, {})
            for it in d.get("items") or []:
                dt = _date(it.get(date_key))
                if not dt or not (mon <= dt <= sun):
                    continue
                if "취소" in str(it.get("ntceKindNm") or ""):
                    continue
                if it.get("_출처"):        # LH·방위사업청 공고(others.py)는 빼고 — 글의 출처 문구가 '조달청 나라장터'
                    continue
                key = (it.get("_구분"), it.get(id_key))
                old = best.get(key)
                if old is None or str(it.get("bidNtceOrd") or "") >= str(old.get("bidNtceOrd") or ""):
                    best[key] = it
        out[sub] = list(best.values())
    return out["bids"], out["prespec"]


def _pseudo(sector, kinds):
    return {"kinds": kinds, "include": sector["include"], "exclude": sector["exclude"], "all": False, "amount": None}


def build_post(mon, sector, bids, pres):
    kinds = sorted({it.get("_구분") for it in bids + pres if it.get("_구분")}) or ["용역"]
    m = _pseudo(sector, kinds)
    b = [it for it in bids if bizone.match(m, it, "bidNtceNm")]
    p = [it for it in pres if bizone.match(m, it, "prdctClsfcNoNm")]
    b.sort(key=bizone.item_amount, reverse=True)
    p.sort(key=bizone.item_amount, reverse=True)
    agencies = {}
    for it in b:
        a = str(it.get("dminsttNm") or it.get("ntceInsttNm") or "").strip()
        if a:
            agencies[a] = agencies.get(a, 0) + 1
    label, year = week_label(mon)
    period = period_text(mon)
    total = sum(bizone.item_amount(it) for it in b)
    top_amt = bizone.item_amount(b[0]) if b else 0
    title = "[%s] %d년 %s 나라장터 입찰공고 정리 — 신규 %d건%s" % (
        sector["name"], year, label, len(b), (", 최대 " + krw(top_amt)) if top_amt else "")
    intro = INTROS[(mon.toordinal() // 7) % len(INTROS)].format(period=period, name=sector["name"], bids=len(b), pres=len(p))
    return {
        "week": mon.strftime("%Y%m%d"), "slug": sector["slug"], "sector": sector["name"], "label": label, "year": year,
        "period": period, "title": title, "intro": intro, "tip": sector["tip"],
        "counts": {"bids": len(b), "pre": len(p), "total": total},
        "bids": [{"title": str(it.get("bidNtceNm") or "").strip(), "agency": str(it.get("dminsttNm") or it.get("ntceInsttNm") or "").strip(),
                  "amount": bizone.item_amount(it), "deadline": str(it.get("bidClseDt") or ""), "posted": str(it.get("bidNtceDt") or ""),
                  "method": str(it.get("cntrctCnclsMthdNm") or ""), "kind": it.get("_구분", ""),
                  "url": str(it.get("bidNtceDtlUrl") or it.get("bidNtceUrl") or "")} for it in b[:TOP_BIDS]],
        "pre": [{"title": str(it.get("prdctClsfcNoNm") or "").strip(), "agency": str(it.get("rlDminsttNm") or it.get("orderInsttNm") or "").strip(),
                 "amount": bizone.item_amount(it), "deadline": str(it.get("opninRgstClseDt") or ""), "kind": it.get("_구분", "")} for it in p[:TOP_PRE]],
        "agencies": sorted(agencies.items(), key=lambda x: (-x[1], x[0]))[:TOP_AGENCY],
        "tags": ["나라장터", "입찰공고", "조달정보", sector["name"].split("·")[0] + "입찰", "사전규격"] + sector["tags"],
        "url": "%s/weekly/%s-%s.html" % (SITE_URL, mon.strftime("%Y%m%d"), sector["slug"]),
    }


# ----------------------------------------------------------------------- 블로그 본문 (네이버 블로그에 붙여넣기 — 인라인 스타일만)
_E = html.escape
_N_SERIF = "'Noto Serif KR','Nanum Myeongjo','Batang',serif"
_N_SANS = "'Pretendard','Malgun Gothic',sans-serif"
_N_INK = "#1a1a1a"
_N_RED = "#b3261e"
_N_FIRST_WEEK = datetime.date(2026, 11, 30)   # 창간호


def issue_no(week):
    mon = datetime.datetime.strptime(week, "%Y%m%d").date()
    return (mon - _N_FIRST_WEEK).days // 7 + 1


def headline(post):
    c = post["counts"]
    h = "%s 입찰 %d건, 예산 %s" % (post["sector"], c["bids"], krw(c["total"])) if c["total"] else "%s 입찰 %d건" % (post["sector"], c["bids"])
    sub = ""
    if post["bids"]:
        t = post["bids"][0]
        sub = "최대어는 %s ‘%s’(%s)" % (t["agency"], t["title"][:40] + ("…" if len(t["title"]) > 40 else ""), krw(t["amount"]))
    return h, sub


def blog_html(post, web=False):
    """주간 글 본문 — 신문 지면 모양(제호·헤드라인·숫자 박스·섹션 줄). 인라인 스타일만(네이버 블로그 붙여넣기).
    web=True 면 홈페이지 페이지용: 헤드라인을 h1 로, 가입 링크는 /#signup"""
    c = post["counts"]
    no = issue_no(post["week"])
    h, sub = headline(post)
    p = lambda s, extra="": '<p style="font-family:%s;font-size:16px;line-height:1.85;color:%s;margin:0 0 14px;%s">%s</p>' % (_N_SANS, _N_INK, extra, s)
    sec = lambda t: ('<p style="font-family:%s;font-size:13px;font-weight:700;letter-spacing:2px;color:%s;border-top:2px solid %s;'
                     'border-bottom:1px solid %s;padding:6px 0;margin:34px 0 14px">%s</p>' % (_N_SANS, _N_INK, _N_INK, _N_INK, t))
    th = 'style="font-family:%s;font-size:12.5px;font-weight:700;color:#555;text-align:left;white-space:nowrap;padding:8px 6px;border-bottom:1.5px solid %s"' % (_N_SANS, _N_INK)
    td = 'style="font-family:%s;font-size:14.5px;color:%s;padding:9px 6px;border-bottom:1px solid #ddd;vertical-align:top"' % (_N_SANS, _N_INK)
    tdn = td[:-1] + ';white-space:nowrap"'
    out = []
    # 제호
    out.append('<p style="text-align:center;font-family:%s;font-size:12px;letter-spacing:3px;color:#666;margin:0">WONPICK PROCUREMENT WEEKLY</p>' % _N_SANS)
    out.append('<p style="text-align:center;font-family:%s;font-size:34px;font-weight:900;letter-spacing:-1px;color:%s;margin:2px 0 6px">조달 위클리</p>' % (_N_SERIF, _N_INK))
    out.append('<p style="font-family:%s;font-size:12.5px;color:#444;border-top:3px double %s;border-bottom:1px solid %s;padding:6px 2px;margin:0 0 22px">'
               '<span>제%d호 · %d년 %s</span><span style="float:right">%s 편 · %s</span></p>'
               % (_N_SANS, _N_INK, _N_INK, no, post["year"], _E(post["label"]), _E(post["sector"]), _E(post["period"])))
    # 헤드라인
    tag = "h1" if web else "p"
    out.append('<%s style="font-family:%s;font-size:28px;font-weight:800;line-height:1.35;letter-spacing:-0.5px;color:%s;margin:0 0 8px">%s</%s>' % (tag, _N_SERIF, _N_INK, _E(h), tag))
    if sub:
        out.append('<p style="font-family:%s;font-size:17px;font-weight:600;line-height:1.5;color:#444;margin:0 0 18px;padding-left:10px;border-left:3px solid %s">%s</p>' % (_N_SERIF, _N_RED, _E(sub)))
    out.append(p(_E(post["intro"])))
    # 숫자 박스
    out.append('<table style="border-collapse:collapse;width:100%%;margin:20px 0 6px;border-top:1px solid %s;border-bottom:1px solid %s"><tr>' % (_N_INK, _N_INK))
    for i, (lab, val) in enumerate([("입찰공고", "%d건" % c["bids"]), ("사전규격", "%d건" % c["pre"]), ("배정예산 합계", krw(c["total"]) if c["total"] else "-")]):
        bl = "border-left:1px solid #ccc;" if i else ""
        out.append('<td style="%stext-align:center;padding:12px 4px;border-bottom:0"><span style="font-family:%s;font-size:12px;color:#666">%s</span><br>'
                   '<span style="font-family:%s;font-size:24px;font-weight:800;color:%s">%s</span></td>' % (bl, _N_SANS, lab, _N_SERIF, _N_INK, _E(val)))
    out.append("</tr></table>")
    # 주요 공고
    if post["bids"]:
        out.append(sec("주요 입찰공고 TOP %d · 금액순" % len(post["bids"])))
        out.append('<table style="border-collapse:collapse;width:100%%"><tr><th %s>순위</th><th %s>공고명 · 수요기관</th><th %s>금액</th><th %s>마감</th></tr>' % (th, th, th, th))
        for i, x in enumerate(post["bids"], 1):
            t = _E(x["title"])
            if x["url"].startswith("http"):
                t = '<a href="%s" style="color:%s;text-decoration:none;font-weight:700">%s</a>' % (_E(x["url"]), _N_INK, t)
            else:
                t = "<b>%s</b>" % t
            rank = '<span style="font-family:%s;font-size:20px;font-weight:800;color:%s">%d</span>' % (_N_SERIF, _N_RED if i <= 3 else "#999", i)
            out.append('<tr><td %s>%s</td><td %s>%s<br><span style="font-size:12.5px;color:#666">%s</span></td><td %s>%s</td><td %s>%s</td></tr>'
                       % (tdn, rank, td, t, _E(x["agency"]), tdn, _E(krw(x["amount"])), tdn, _E(_short_dt(x["deadline"], post["week"]))))
        out.append("</table>")
    else:
        out.append(p("이번 주에는 새 입찰공고가 없었습니다."))
    # 사전규격
    if post["pre"]:
        out.append(sec("사전규격 미리보기 · 본 공고 전 단계"))
        out.append(p("사전규격은 본 공고에 앞서 공개되는 규격서입니다. 의견 마감 전에 검토하면 준비 기간을 벌 수 있습니다.", "font-size:14.5px;color:#555"))
        for x in post["pre"]:
            out.append('<p style="font-family:%s;font-size:15px;line-height:1.6;color:%s;margin:0;padding:9px 0;border-bottom:1px dotted #bbb">'
                       '■ <b>%s</b><br><span style="font-size:13px;color:#666">%s · %s · 의견마감 %s</span></p>'
                       % (_N_SANS, _N_INK, _E(x["title"]), _E(x["agency"]), _E(krw(x["amount"])), _E(_short_dt(x["deadline"], post["week"]))))
    # 기관 동향
    if post["agencies"]:
        out.append(sec("발주 기관 동향"))
        out.append(p("이번 주 공고가 많았던 기관은 " + ", ".join("<b>%s</b>(%d건)" % (_E(a), n) for a, n in post["agencies"]) + "입니다."))
    # 입찰 포인트 (칼럼)
    out.append('<div style="margin:30px 0 0;padding:16px 18px;background:#f6f4ee;border-left:4px solid %s">'
               '<p style="font-family:%s;font-size:13px;font-weight:700;letter-spacing:2px;color:%s;margin:0 0 6px">입찰 포인트</p>'
               '<p style="font-family:%s;font-size:16px;line-height:1.8;color:%s;margin:0">%s</p></div>' % (_N_INK, _N_SANS, _N_RED, _N_SERIF, _N_INK, _E(post["tip"])))
    # 구독 안내
    out.append('<p style="font-family:%s;font-size:14.5px;line-height:1.75;color:%s;margin:28px 0 0;padding:14px 16px;border:1px solid %s">'
               '<b>📮 우리 회사 업종 공고만 매일 받아보세요.</b> 원픽은 키워드만 정하면 나라장터 입찰공고·사전규격·개찰결과를 골라 '
               '메일과 앱으로 알려드립니다. 1개월 무료 → <a href="%s" style="color:%s">%s</a></p>'
               % (_N_SANS, _N_INK, _N_INK, "/#signup" if web else SITE_URL + "/", _N_RED,
                  "무료로 시작하기" if web else SITE_URL.replace("https://", "")))
    out.append('<p style="font-family:%s;font-size:12px;line-height:1.6;color:#888;margin:14px 0 0;border-top:1px solid #ddd;padding-top:8px">'
               '자료: 조달청 나라장터 공개 데이터(공공데이터포털 OpenAPI) · 정리: 원픽 데이터룸. 정확한 내용은 나라장터 원문 공고를 확인하세요. '
               '원픽은 조달청·나라장터와 무관한 민간 서비스입니다.</p>' % _N_SANS)
    return "\n".join(out)


def blog_text(post):
    c = post["counts"]
    out = [post["title"], "", post["intro"], "", "입찰공고 %d건 · 사전규격 %d건" % (c["bids"], c["pre"]), ""]
    if post["bids"]:
        out.append("[금액 큰 입찰공고 TOP %d]" % len(post["bids"]))
        for i, x in enumerate(post["bids"], 1):
            out.append("%d. %s — %s · %s · 마감 %s" % (i, x["title"], x["agency"], krw(x["amount"]), _short_dt(x["deadline"], post["week"])))
        out.append("")
    if post["pre"]:
        out.append("[사전규격 TOP %d]" % len(post["pre"]))
        for x in post["pre"]:
            out.append("- %s — %s · %s · 의견마감 %s" % (x["title"], x["agency"], krw(x["amount"]), _short_dt(x["deadline"], post["week"])))
        out.append("")
    out += ["[입찰 팁] " + post["tip"], "", "우리 회사 업종 공고만 매일 받아보세요 → " + SITE_URL + "/",
            "※ 출처: 조달청 나라장터 공개 데이터. 원픽은 조달청·나라장터와 무관한 민간 서비스입니다."]
    return "\n".join(out)


# ----------------------------------------------------------------------- 홈페이지 정적 페이지
_CSS = """:root{--ink:#140F3D;--ink2:#2A2560;--muted:#6B6890;--line:#E6E4F2;--bg:#FAF9FF;--brand:#5B47F0;--soft:#F1EFFF;--mint:#00A57A}
*{box-sizing:border-box;margin:0;padding:0}body{font-family:"Pretendard Variable",Pretendard,"Malgun Gothic",system-ui,sans-serif;background:var(--bg);color:var(--ink);line-height:1.7;word-break:keep-all}
a{color:var(--brand);text-decoration:none}a:hover{text-decoration:underline}
.top{background:#fff;border-bottom:1px solid var(--line)}.top .w{display:flex;align-items:center;gap:16px;height:64px}
.logo{display:flex;align-items:center;gap:8px;font-weight:800;font-size:20px;color:var(--ink)}.logo svg{width:30px;height:30px}
.sp{flex:1}.cta{background:var(--brand);color:#fff!important;padding:9px 16px;border-radius:99px;font-weight:700;font-size:14px;text-decoration:none!important}
.w{max-width:960px;margin:0 auto;padding:0 20px}main{padding:36px 0 60px}
h1{font-size:28px;line-height:1.35;letter-spacing:-.5px;margin-bottom:12px}h2{font-size:20px;margin:36px 0 12px}
.lead{color:var(--ink2);font-size:16.5px}.crumb{font-size:13.5px;color:var(--muted);margin-bottom:10px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:22px 0}
.tile{background:#fff;border:1px solid var(--line);border-radius:16px;padding:16px 18px}.tile span{font-size:13px;color:var(--muted);font-weight:600}.tile b{display:block;font-size:22px}
.tw{overflow-x:auto;background:#fff;border:1px solid var(--line);border-radius:16px}
table{border-collapse:collapse;width:100%;min-width:640px;font-size:14.5px}th,td{padding:10px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{background:#FAFAFE;color:var(--muted);font-size:13px;white-space:nowrap}td.n{white-space:nowrap}
.box{background:var(--soft);border-radius:16px;padding:20px 22px;margin-top:28px}.box b{color:var(--ink)}
.note{font-size:13px;color:var(--muted);margin-top:28px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px;margin-top:12px}
.card{display:block;background:#fff;border:1px solid var(--line);border-radius:16px;padding:16px 18px;color:var(--ink)}.card:hover{border-color:var(--brand);text-decoration:none}
.card b{display:block;font-size:16px}.card span{font-size:13.5px;color:var(--muted)}
footer{border-top:1px solid var(--line);padding:24px 0;font-size:13px;color:var(--muted)}
body.news{background:#ECEAE3}.news main{padding:28px 0 56px}.news .crumb{max-width:820px;margin:0 auto 10px}
.paper{background:#fff;max-width:820px;margin:0 auto;padding:44px 48px;box-shadow:0 2px 14px rgba(20,15,61,.10);color:#1a1a1a}
.paper a{color:#1a1a1a}.paper table{min-width:0}.paper th,.paper td{border-bottom:none}.paper th{background:none}
.serif{font-family:'Noto Serif KR','Nanum Myeongjo',Batang,serif}
.mast{text-align:center}.mast small{display:block;font-size:12px;letter-spacing:3px;color:#666}
.mast h1{font-size:40px;font-weight:900;letter-spacing:-1px;margin:2px 0 6px;color:#1a1a1a}
.dateline{font-size:12.5px;color:#444;border-top:3px double #1a1a1a;border-bottom:1px solid #1a1a1a;padding:6px 2px;margin-bottom:8px;display:flex;justify-content:space-between}
.issue{font-size:13px;font-weight:700;letter-spacing:2px;border-top:2px solid #1a1a1a;border-bottom:1px solid #1a1a1a;padding:6px 0;margin:30px 0 4px;display:flex;justify-content:space-between}
.issue span{font-weight:500;letter-spacing:0;color:#666}
.row{display:block;padding:14px 0;border-bottom:1px solid #ddd;color:#1a1a1a!important;text-decoration:none!important}
.row em{font-style:normal;font-size:12.5px;font-weight:700;color:#b3261e;letter-spacing:1px}
.row b{display:block;font-size:20px;line-height:1.4;margin:2px 0}.row:hover b{text-decoration:underline}
.row span{font-size:13.5px;color:#666}
.sub{font-size:14.5px;line-height:1.75;margin-top:28px;padding:14px 16px;border:1px solid #1a1a1a}.sub a{color:#b3261e!important}
@media(max-width:640px){h1{font-size:23px}.tiles{grid-template-columns:1fr 1fr}.paper{padding:26px 18px}.mast h1{font-size:30px}.dateline{display:block}}"""
_LOGO = '<img src="/wonpick-logo.svg" alt="원픽 WONPICK 입찰 레이더" style="height:44px;width:auto;display:block">'


def _ld(obj):
    """JSON-LD 스크립트 태그 (</script> 끼어들기 방지)"""
    return '<script type="application/ld+json">%s</script>\n' % json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


_PUBLISHER = {"@type": "Organization", "name": "원픽", "url": SITE_URL + "/",
              "logo": {"@type": "ImageObject", "url": SITE_URL + "/icon-512.png"}}


# 대표 주소로: http·www.wonpick.kr·옛 wonpick.dscloud.biz → https://wonpick.kr (홈페이지 index.html 과 같은 코드, 정적 nginx 라 서버 리다이렉트 대신)
_CANON_JS = ('<script>(function(l){var h=l.hostname;if(/^(www\\.)?wonpick\\.kr$|^wonpick\\.dscloud\\.biz$/.test(h)'
             '&&(l.protocol==="http:"||h!=="wonpick.kr"))l.replace("https://wonpick.kr"+l.pathname+l.search+l.hash);'
             # 방문 통계 (visits.py) — 운영 주소에서만
             'else if(h==="wonpick.kr"){var q=/[?&]utm_source=([^&#]*)/.exec(l.search);(new Image()).src="https://blog.wonpick.kr/nara/api/public/hit?p="'
             '+encodeURIComponent(l.pathname)+"&r="+encodeURIComponent((document.referrer||"").slice(0,200))+"&u="+(q?q[1].slice(0,40):"");}'
             '})(location);</script>\n')


def _page(title, desc, canonical, body, cls="news", og_type="website", ld=""):
    return ('<!DOCTYPE html>\n<html lang="ko">\n<head>\n<meta charset="UTF-8">\n'
            + _CANON_JS +
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<title>%(t)s</title>\n<meta name="description" content="%(d)s">\n<link rel="canonical" href="%(c)s">\n'
            '<meta name="robots" content="index,follow,max-image-preview:large">\n'
            '<meta property="og:type" content="%(ot)s">\n<meta property="og:site_name" content="원픽 WONPICK">\n'
            '<meta property="og:locale" content="ko_KR">\n<meta property="og:title" content="%(t)s">\n'
            '<meta property="og:description" content="%(d)s">\n<meta property="og:url" content="%(c)s">\n'
            '<meta property="og:image" content="%(site)s/og-image.png">\n'
            '<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n'
            '<meta name="twitter:card" content="summary_large_image">\n<meta name="twitter:title" content="%(t)s">\n'
            '<meta name="twitter:description" content="%(d)s">\n<meta name="twitter:image" content="%(site)s/og-image.png">\n'
            '<link rel="icon" href="/favicon.ico" sizes="any">\n<link rel="icon" href="/favicon.svg" type="image/svg+xml">\n'
            '<link rel="apple-touch-icon" href="/apple-touch-icon.png">\n%(ld)s'
            '<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css">\n'
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Serif+KR:wght@600;800;900&display=swap">\n'
            '<style>%(css)s</style>\n</head>\n<body class="%(cls)s">\n'
            '<div class="top"><div class="w"><a class="logo" href="/">%(logo)s</a><span class="sp"></span>'
            '<a href="/weekly/">주간 공고</a><a class="cta" href="/#signup">무료로 시작하기</a></div></div>\n'
            '<main><div class="w">\n%(body)s\n</div></main>\n'
            '<footer><div class="w">© 주식회사 원픽 · 조달청·나라장터와 무관한 민간 서비스입니다. 공고 정보 출처: 조달청 나라장터 공개 데이터(공공데이터포털).'
            ' · <a href="/privacy.html">개인정보처리방침</a></div></footer>\n</body>\n</html>\n') % {
        "t": _E(title), "d": _E(desc), "c": _E(canonical), "css": _CSS, "logo": _LOGO, "body": body, "cls": cls,
        "ot": og_type, "site": SITE_URL, "ld": ld}


def page_html(post):
    """홈페이지 주간 글 페이지 — 블로그 본문과 같은 신문 지면(web=True)"""
    c = post["counts"]
    body = ('<p class="crumb"><a href="/weekly/">조달 위클리</a> › 제%d호 · %d년 %s (%s)</p>'
            % (issue_no(post["week"]), post["year"], _E(post["label"]), _E(post["period"])))
    body += '\n<article class="paper">\n%s\n</article>' % blog_html(post, web=True)
    desc = "%s %s 나라장터 %s 분야 입찰공고 %d건·사전규격 %d건 정리. 금액 큰 공고 TOP %d와 마감일." % (
        post["year"], post["label"], post["sector"], c["bids"], c["pre"], len(post["bids"]))
    mon = datetime.datetime.strptime(post["week"], "%Y%m%d").date()
    pub = (mon + datetime.timedelta(days=7)).isoformat()   # 그 주가 끝난 다음 월요일 발행
    h, _ = headline(post)
    ld = _ld({"@context": "https://schema.org", "@type": "NewsArticle", "headline": post["title"][:110],
              "alternativeHeadline": h, "description": desc, "datePublished": pub, "dateModified": pub,
              "inLanguage": "ko-KR", "articleSection": post["sector"], "url": post["url"],
              "mainEntityOfPage": post["url"], "image": [SITE_URL + "/og-image.png"],
              "author": {"@type": "Organization", "name": "원픽 데이터룸", "url": SITE_URL + "/"},
              "publisher": _PUBLISHER,
              "isPartOf": {"@type": "Periodical", "name": "조달 위클리", "url": SITE_URL + "/weekly/"}})
    return _page(post["title"] + " | 원픽", desc, post["url"], body, og_type="article", ld=ld)


def index_html(weeks):
    """주간 글 목록 — 신문 제호 + 호수별 기사 목록"""
    b = ['<div class="paper">',
         '<div class="mast"><small>WONPICK PROCUREMENT WEEKLY</small><h1 class="serif">조달 위클리</h1></div>',
         '<p class="dateline"><span>매주 월요일 발행 · 업종별 나라장터 입찰공고·사전규격 정리</span><span>원픽 데이터룸</span></p>']
    n = 0
    for w in weeks:
        posts = w.get("posts") or []
        if not posts:
            continue
        n += 1
        mon = datetime.datetime.strptime(w["week"], "%Y%m%d").date()
        label, year = week_label(mon)
        b.append('<h2 class="issue">제%d호 · %d년 %s<span>%s</span></h2>' % (issue_no(w["week"]), year, _E(label), _E(period_text(mon))))
        for p in posts:
            h, _ = headline(p)
            b.append('<a class="row" href="%s-%s.html"><em>%s</em><b class="serif">%s</b><span>입찰공고 %d건 · 사전규격 %d건%s</span></a>' % (
                w["week"], _E(p["slug"]), _E(p["sector"]), _E(h), p["counts"]["bids"], p["counts"]["pre"],
                (" · 최대 " + _E(krw(p["bids"][0]["amount"]))) if p["bids"] and p["bids"][0]["amount"] else ""))
    if not n:
        b.append("<p style=\"padding:20px 0\">아직 정리된 주가 없습니다.</p>")
    b.append('<p class="sub"><b>📮 우리 회사 업종 공고만 골라 받고 싶다면?</b> 원픽에 키워드를 등록하면 매일 맞춤 공고를 보내 드립니다. '
             '<a href="/#signup"><b>1개월 무료로 시작하기 →</b></a></p>')
    b.append("</div>")
    return _page("조달 위클리 — 주간 업종별 나라장터 입찰공고 정리 | 원픽",
                 "정보화·청소·경비·시설관리·교육·연구·홍보·행사·설계 등 업종별로 매주 나라장터 입찰공고와 사전규격을 정리합니다.",
                 SITE_URL + "/weekly/", "\n".join(b),
                 ld=_ld({"@context": "https://schema.org", "@type": "CollectionPage", "name": "조달 위클리",
                         "url": SITE_URL + "/weekly/", "inLanguage": "ko-KR", "publisher": _PUBLISHER}))


def sitemap_xml(weeks):
    """/weekly/sitemap.xml — 목록 + 글 페이지 (홈페이지 /sitemap.xml 색인이 가리킴)"""
    def url(loc, mod):
        return "  <url><loc>%s</loc>%s</url>" % (_E(loc), "<lastmod>%s</lastmod>" % mod if mod else "")
    rows, newest = [], ""
    for w in weeks:
        mod = (w.get("made") or "")[:10]
        newest = max(newest, mod)
        for p in w.get("posts") or []:
            rows.append(url("%s/weekly/%s-%s.html" % (SITE_URL, w["week"], p["slug"]), mod))
    rows.insert(0, url(SITE_URL + "/weekly/", newest))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(rows) + "\n</urlset>\n")


# ----------------------------------------------------------------------- 저장·목록
SUMMARY_TOP = 10   # 카드뉴스 '조달 위클리'(PC dev/cardnews)용 그 주 전체 TOP·마감 임박 목록 길이
SUMMARY_MAX_AMOUNT = 1e12   # 1조 이상은 금액 입력 오류일 가능성이 커서 TOP·마감 목록에서 뺌(건수에는 포함)


def _bid_row(it, week):
    sec = next((s["name"] for s in SECTORS if bizone.match(_pseudo(s, [it.get("_구분") or "용역"]), it, "bidNtceNm")), "")
    return {"title": str(it.get("bidNtceNm") or "").strip(), "agency": str(it.get("dminsttNm") or it.get("ntceInsttNm") or "").strip(),
            "amount": bizone.item_amount(it), "deadline": str(it.get("bidClseDt") or ""), "kind": it.get("_구분", ""), "sector": sec}


def week_summary(mon, bids, pres):
    """그 주 전체(업종 구분 없이) 숫자·최대 공고·발행 주(다음 월~금) 마감 공고·최대 사전규격 (2026-12-07 카드뉴스)
    단가계약·마감이 LONG_DAYS 넘게 먼 공고는 TOP 에서 뺌(수년치 추정액이라 '이번 주 최대'로 보기 어려움)"""
    week = mon.strftime("%Y%m%d")

    def normal(it):
        if "단가" in str(it.get("cntrctCnclsMthdNm") or "") or "단가계약" in str(it.get("bidNtceNm") or ""):
            return False
        if bizone.item_amount(it) >= SUMMARY_MAX_AMOUNT:   # 2026-12-07 실제: 간병 용역 1조 7,800억(입력 오류로 보임)
            return False
        dl = _date(it.get("bidClseDt"))
        return not dl or (dl - mon).days <= LONG_DAYS

    b = sorted((it for it in bids if normal(it)), key=bizone.item_amount, reverse=True)
    nmon, nfri = mon + datetime.timedelta(days=7), mon + datetime.timedelta(days=11)
    due = [it for it in b if _date(it.get("bidClseDt")) and nmon <= _date(it.get("bidClseDt")) <= nfri]
    p = sorted(pres, key=bizone.item_amount, reverse=True)
    sec_pre = lambda it: next((s["name"] for s in SECTORS if bizone.match(_pseudo(s, [it.get("_구분") or "용역"]), it, "prdctClsfcNoNm")), "")
    return {
        "kinds": sorted({it.get("_구분") for it in bids + pres if it.get("_구분")}),
        "bids": len(bids), "pre": len(pres),
        "top": [_bid_row(it, week) for it in b[:SUMMARY_TOP]],
        "due": [_bid_row(it, week) for it in due[:SUMMARY_TOP]],
        "dueFrom": nmon.strftime("%Y-%m-%d"), "dueTo": nfri.strftime("%Y-%m-%d"),
        "preTop": [{"title": str(it.get("prdctClsfcNoNm") or "").strip(), "agency": str(it.get("rlDminsttNm") or it.get("orderInsttNm") or "").strip(),
                    "amount": bizone.item_amount(it), "deadline": str(it.get("opninRgstClseDt") or ""), "sector": sec_pre(it)} for it in p[:SUMMARY_TOP]],
    }


def _dir():
    return os.path.join(bizone.data_dir(), "weekly")


def _week_path(week):
    return os.path.join(_dir(), week + ".json")


def load_week_posts(week):
    return bizone._jread(_week_path(week), {})


def list_weeks():
    try:
        names = sorted((n[:8] for n in os.listdir(_dir()) if re.match(r"^\d{8}\.json$", n)), reverse=True)
    except OSError:
        return []
    return [load_week_posts(n) for n in names]


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def write_site(weeks=None):
    """홈페이지 정적 페이지 다시 쓰기 → (쓴 파일 수, 경고 또는 '')"""
    weeks = list_weeks() if weeks is None else weeks
    try:
        os.makedirs(SITE_DIR, exist_ok=True)
        import report
        report._own(SITE_DIR, bizone.data_dir())
        n = 0
        keep = {"index.html"}
        for w in weeks:
            for p in w.get("posts") or []:
                name = "%s-%s.html" % (w["week"], p["slug"])
                keep.add(name)
                _write(os.path.join(SITE_DIR, name), page_html(p))
                n += 1
        _write(os.path.join(SITE_DIR, "index.html"), index_html(weeks))
        _write(os.path.join(SITE_DIR, "sitemap.xml"), sitemap_xml(weeks))
        for name in os.listdir(SITE_DIR):  # 보관 기간 지난 주 페이지 정리
            if re.match(r"^\d{8}-[a-z]+\.html$", name) and name not in keep:
                os.remove(os.path.join(SITE_DIR, name))
        for name in os.listdir(SITE_DIR):
            report._own(os.path.join(SITE_DIR, name), bizone.data_dir())
        return n + 1, ""
    except OSError as e:
        return 0, "홈페이지 폴더에 쓰지 못함: %s" % type(e).__name__


def generate(week=None, today=None, site=True):
    """한 주 업종별 글 만들기 (같은 주 다시 만들면 덮어씀, 블로그 게시 표시는 유지) → 결과 dict"""
    mon = datetime.datetime.strptime(week, "%Y%m%d").date() if week else default_week(today)
    mon = monday(mon)
    if mon > default_week(today) + datetime.timedelta(days=7):
        raise ValueError("아직 오지 않은 주입니다")
    bids, pres = load_week(mon)
    wk = mon.strftime("%Y%m%d")
    old = {p["slug"]: p for p in load_week_posts(wk).get("posts") or []}
    posts = []
    for s in SECTORS:
        p = build_post(mon, s, bids, pres)
        prev = old.get(s["slug"]) or {}
        p["blogPosted"] = prev.get("blogPosted", "")
        p["blogUrl"] = prev.get("blogUrl", "")
        posts.append(p)
    os.makedirs(_dir(), exist_ok=True)
    import report
    report._own(_dir(), bizone.data_dir())
    obj = {"week": wk, "made": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
           "source": {"bids": len(bids), "pre": len(pres)}, "summary": week_summary(mon, bids, pres), "posts": posts}
    bizone._jwrite(_week_path(wk), obj)
    report._own(_week_path(wk), bizone.data_dir())
    for old_name in sorted(n for n in os.listdir(_dir()) if re.match(r"^\d{8}\.json$", n))[:-KEEP_WEEKS]:
        os.remove(os.path.join(_dir(), old_name))
    files, warn = write_site() if site else (0, "")
    label, year = week_label(mon)
    return {"ok": True, "week": wk, "label": "%d년 %s" % (year, label),
            "source": obj["source"], "posts": len(posts), "files": files, "warning": warn,
            "empty": not bids and not pres}


def mark_posted(week, slug, posted, url=""):
    path = _week_path(week)
    d = bizone._jread(path, {})
    for p in d.get("posts") or []:
        if p["slug"] == slug:
            p["blogPosted"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M") if posted else ""
            p["blogUrl"] = str(url or "")[:300] if posted else ""
            bizone._jwrite(path, d)
            return p
    return None


def finished(week, today=None):
    """그 주(월~일)가 다 지났는지 — 진행 중인 주는 숫자가 덜 모여 블로그·쇼츠에 쓰지 않음 (2026-12-07)"""
    try:
        mon = datetime.datetime.strptime(str(week), "%Y%m%d").date()
    except ValueError:
        return False
    return mon + datetime.timedelta(days=6) < (today or datetime.date.today())


def next_to_post(weeks=None, skip=(), done_only=False):
    """블로그에 아직 안 올린 글 중 다음 차례 (최근 주부터, 업종 순서대로). skip: 건너뛸 "주/업종" (이미 임시저장한 글)
    done_only: 다 지난 주만 (PC 자동 임시저장)"""
    for w in (list_weeks() if weeks is None else weeks):
        if done_only and not finished(w.get("week")):
            continue
        for p in w.get("posts") or []:
            if not p.get("blogPosted") and p["counts"]["bids"] and "%s/%s" % (w["week"], p["slug"]) not in skip:
                return {"week": w["week"], "slug": p["slug"]}
    return None


# ----------------------------------------------------------------------- 예약 실행
def _state_path():
    return os.path.join(bizone.data_dir(), "weekly_state.json")


def weekly_due(today=None):
    """지난주 글을 아직 안 만들었으면 그 주(YYYYMMDD), 아니면 None — 월요일 휴무·실패여도 그 주 안에 한 번"""
    wk = default_week(today).strftime("%Y%m%d")
    return None if bizone._jread(_state_path(), {}).get("week") == wk else wk


def scheduled(today=None):
    wk = weekly_due(today)
    if not wk:
        return None
    bids, pres = load_week(datetime.datetime.strptime(wk, "%Y%m%d").date())
    bizone._jwrite(_state_path(), {"week": wk, "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")})
    if not bids and not pres:  # 원본이 없는 주(수집 시작 전 등)는 빈 글을 만들지 않음
        return {"ok": True, "week": wk, "empty": True, "skipped": True}
    res = generate(wk, today)
    try:
        import telegram
        n = sum(1 for p in load_week_posts(wk).get("posts") or [] if p["counts"]["bids"])
        telegram.notify("[원픽] 주간 공고 글 준비 📝\n%s · 업종 %d개 초안\nPC에 로그인하면 네이버 블로그에 자동으로 임시저장돼요 (관리자 '📝 주간 글'에서 복사도 가능).%s"
                        % (res["label"], n, ("\n⚠️ " + res["warning"]) if res["warning"] else ""))
    except Exception:
        pass
    return res


# ----------------------------------------------------------------------- 블로그 자동 입력 도구용 토큰 (PC 의 dev/naver_blog/post.ps1)
def _bot_path():
    return os.path.join(bizone.data_dir(), "blogbot.json")


def new_bot_token():
    """새 토큰 발급(이전 토큰은 무효) — 서버엔 sha256 만 저장, 원문은 이때 한 번만 보여 줌"""
    tok = "bzb_" + secrets.token_urlsafe(32)
    bizone._jwrite(_bot_path(), {"hash": hashlib.sha256(tok.encode()).hexdigest(),
                                 "made": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")})
    try:
        os.chmod(_bot_path(), 0o600)
    except OSError:
        pass
    return tok


def bot_status():
    d = bizone._jread(_bot_path(), {})
    return {"has": bool(d.get("hash")), "made": d.get("made", ""), "used": d.get("used", "")}


def bot_ok(tok):
    d = bizone._jread(_bot_path(), {})
    if not d.get("hash") or not tok:
        return False
    ok = hmac.compare_digest(d["hash"], hashlib.sha256(str(tok).encode()).hexdigest())
    if ok:
        d["used"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        bizone._jwrite(_bot_path(), d)
    return ok


def bot_next(skip=()):
    """다음에 올릴 글 전체 (블로그 붙여넣기용 html·text·tags 포함) 또는 None"""
    nx = next_to_post(skip=skip, done_only=True)
    if not nx:
        return None
    p = next(x for x in load_week_posts(nx["week"])["posts"] if x["slug"] == nx["slug"])
    return {"week": nx["week"], "slug": p["slug"], "sector": p["sector"], "title": p["title"], "tags": p["tags"],
            "html": blog_html(p), "text": blog_text(p), "url": p["url"], "counts": p["counts"]}


def bot_week(week=""):
    """쇼츠 영상 만들기용 (PC dev/shorts) — 한 주의 업종 글 숫자·상위 공고만. week 없으면 가장 최근 주. 없으면 None (2026-12-05)"""
    if week and not re.match(r"^\d{8}$", week):
        return None
    w = load_week_posts(week) if week else next((x for x in list_weeks() if finished(x.get("week"))), {})   # 기본: 다 지난 주
    if not w or not w.get("posts"):
        return None
    keep = ("week", "slug", "sector", "label", "year", "period", "counts", "agencies", "tags", "url")
    posts = []
    for p in w["posts"]:
        x = {k: p.get(k) for k in keep}
        x["bids"] = [{k: b.get(k) for k in ("title", "agency", "amount", "deadline", "kind")} for b in (p.get("bids") or [])[:5]]
        x["pre"] = [{k: b.get(k) for k in ("title", "agency", "amount", "deadline")} for b in (p.get("pre") or [])[:3]]
        posts.append(x)
    summary = w.get("summary")
    if not summary:   # 2026-12-07 이전에 만든 주 — 원본에서 바로 계산
        mon = datetime.datetime.strptime(posts[0]["week"], "%Y%m%d").date()
        summary = week_summary(mon, *load_week(mon))
    return {"week": posts[0]["week"], "label": posts[0]["label"], "year": posts[0]["year"], "period": posts[0]["period"],
            "summary": summary, "posts": posts}


if __name__ == "__main__":  # 로컬 시험: python weekly.py [YYYYMMDD]
    import sys
    print(json.dumps(generate(sys.argv[1] if len(sys.argv) > 1 else None), ensure_ascii=False, indent=1))
