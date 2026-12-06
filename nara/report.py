# -*- coding: utf-8 -*-
"""
낙찰 결과 통계 리포트 (연간 회원 전용 서비스)

- 데이터: 조달청 낙찰정보서비스(15129397) '낙찰된 목록 현황' — 조회구분 2 = 개찰일시 기준, 한 번에 7일까지
  · 개찰 뒤 며칠 지나 낙찰이 확정되는 건이 있어, 개찰일로부터 SETTLE_DAYS 가 지나기 전에 받은 날은 다시 받는다
  · 원본은 필요한 칸만 줄여서 data/awards/<구분>/YYYYMM.json.gz 에 날짜별로 보관 (영구 보관, KEEP_MONTHS)
  · 한 번에 너무 많이 부르지 않게 호출 수 한도(budget) — 예약 실행이 매일 조금씩 모으고, 웹 요청은 조금만 보충
- 리포트: 회원 조건(포함/제외/구분)에 맞는 낙찰 건으로 월간 통계 → bizone/<회원코드>/reports/YYYYMM_<코드>_report.xlsx
  요약·낙찰률 분포·월별 추이(TREND_MONTHS)·낙찰업체 TOP·수요기관 TOP·주요 발주기관(agency.report_rows)·낙찰 목록
- 예약 실행(bizone.main) 이 매일 daily() 호출: 데이터 보충 + 매달 REPORT_DAY 일 이후 지난달 리포트를 '요금제=연간' 회원에게 생성
"""
import calendar
import datetime
import gzip
import json
import os
import re

import core
import bizone

AWARD_PK = bizone.AWARD_PK          # 낙찰정보서비스 (bizone 매일 수집과 같은 API)
AWARD_OPS = bizone.AWARD_KINDS
KEEP = ("bidNtceNo", "bidNtceOrd", "bidClsfcNo", "rbidNo", "bidNtceNm", "prtcptCnum", "bidwinnrNm", "bidwinnrBizno",
        "sucsfbidAmt", "sucsfbidRate", "rlOpengDt", "dminsttNm", "fnlSucsfDate")
SETTLE_DAYS = 14        # 개찰 후 이만큼 지나서 받은 날만 '확정'으로 보고 다시 받지 않음
CHUNK_DAYS = 7          # API 한 번 조회 기간 한도
TREND_MONTHS = 6        # 월별 추이에 넣을 개월 수 (리포트 달 포함)
KEEP_MONTHS = 0         # 원본 보관 개월 (0 = 지우지 않음, 2026-12-06 — 과거 통계용 영구 보관. 예전 13)
REPORT_DAY = 5          # 매달 이 날 이후 첫 예약 실행에서 지난달 리포트 생성
DAILY_BUDGET = 100      # 예약 실행 1회 데이터 보충 호출 한도 (낙찰정보서비스 하루 1,000건, 실측 페이지당 ~5초)
WEB_BUDGET = 5          # 관리자 '리포트 만들기' 때 보충 한도 — 7일 구간 하나(용역 ~5페이지, ~30초)만. 나머지는 예약 실행이 모음
REPORT_DIR = "reports"
REPORT_RE = re.compile(r"^(\d{6})_(\d{6})_report\.xlsx$")
PLAN_ANNUAL = "연간"
RATE_BINS = [(0, 80, "80% 미만"), (80, 85, "80~85%"), (85, 86, "85~86%"), (86, 87, "86~87%"), (87, 88, "87~88%"),
             (88, 89, "88~89%"), (89, 90, "89~90%"), (90, 95, "90~95%"), (95, 1e9, "95% 이상")]
LIST_COLS = [("_구분", "구분", 6, "s"), ("_일치", "일치 단어", 14, "s"), ("bidNtceNo", "공고번호", 15, "s"),
             ("bidNtceNm", "공고명", 56, "s"), ("dminsttNm", "수요기관", 24, "s"), ("prtcptCnum", "참가업체수", 9, "n"),
             ("bidwinnrNm", "낙찰업체", 24, "s"), ("bidwinnrBizno", "낙찰업체 사업자번호", 15, "s"),
             ("sucsfbidAmt", "낙찰금액", 15, "n"), ("sucsfbidRate", "낙찰률(%)", 9, "n"), ("rlOpengDt", "개찰일시", 17, "s")]


# ======================================================================= 원본 보관
def _own(path, like):
    """웹서비스(uWSGI)는 root 로 돈다 → 만든 폴더·파일 주인을 like(데이터·회원 폴더) 주인으로 맞춤
    (그래야 권한을 내려 도는 예약 실행이 나중에 그 안에 쓸 수 있음)"""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    try:
        st = os.stat(bizone._fs(like))
        if st.st_uid != 0:
            os.chown(bizone._fs(path), st.st_uid, st.st_gid)
    except OSError:
        pass


def _makedirs(path, like):
    """path 까지 만들고, 새로 만든 폴더마다 주인 맞춤"""
    parts, p = [], bizone._fs(path)
    while p and not os.path.isdir(p):
        parts.append(p)
        p = os.path.dirname(p)
    os.makedirs(bizone._fs(path), exist_ok=True)
    for x in reversed(parts):
        _own(x, like)


def _dir(kind):
    return os.path.join(bizone.data_dir(), "awards", {"용역": "servc", "물품": "thng", "공사": "cnstwk"}[kind])


def _load_month(kind, ym):
    p = os.path.join(_dir(kind), ym + ".json.gz")
    try:
        with gzip.open(bizone._fs(p), "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"fetched": {}, "days": {}}


def _save_month(kind, ym, data):
    d = _dir(kind)
    _makedirs(d, bizone.data_dir())
    p = bizone._fs(os.path.join(d, ym + ".json.gz"))
    tmp = p + b".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)
    _own(p, bizone.data_dir())
    if KEEP_MONTHS:
        for old in sorted(n for n in os.listdir(bizone._fs(d)) if n.endswith(b".json.gz"))[:-KEEP_MONTHS]:
            os.remove(os.path.join(bizone._fs(d), old))


def _ymd(d):
    return d.strftime("%Y%m%d")


def _settled(fetched_at, day):
    """day(날짜)를 fetched_at(YYYYMMDD)에 받았으면 확정인지"""
    try:
        f = datetime.datetime.strptime(fetched_at, "%Y%m%d").date()
    except (TypeError, ValueError):
        return False
    return (f - day).days >= SETTLE_DAYS


def missing_days(kind, days, today):
    """아직 안 받았거나 확정 전에 받은 날 목록 (오늘·미래 제외)"""
    out, cache = [], {}
    for d in days:
        if d >= today:
            continue
        ym = d.strftime("%Y%m")
        if ym not in cache:
            cache[ym] = _load_month(kind, ym)
        fetched = cache[ym]["fetched"].get(_ymd(d))
        if not fetched or not _settled(fetched, d):
            out.append(d)
    return out


def _chunks(days):
    """연속된 날짜를 CHUNK_DAYS 이하 구간으로 [(시작, 끝)]"""
    out = []
    for d in sorted(days):
        if out and (d - out[-1][1]).days == 1 and (d - out[-1][0]).days < CHUNK_DAYS:
            out[-1][1] = d
        else:
            out.append([d, d])
    return [tuple(c) for c in out]


def _slim(it):
    return {k: str(it.get(k) or "").strip() for k in KEEP if str(it.get(k) or "").strip()}


def ensure(kinds, days, today=None, budget=None):
    """kinds 의 days 날짜 원본을 채움 (새것부터). 돌려줌: {"calls": 호출 수, "missing": {구분: 남은 날 수}, "warnings": []}
    budget = API 호출 한도 (페이지 하나 = 1회). 실패하면 RuntimeError"""
    today = today or datetime.date.today()
    calls, warns, missing = 0, [], {}
    if bizone.PK_HOOK:
        bizone.PK_HOOK(AWARD_PK)
    for kind in kinds:
        todo = sorted(_chunks(missing_days(kind, days, today)), reverse=True)    # 최근 구간부터
        left = len(missing_days(kind, days, today))
        for a, b in todo:
            if budget is not None and calls >= budget:
                break
            params = {"inqryDiv": "2", "inqryBgnDt": _ymd(a) + "0000", "inqryEndDt": _ymd(b) + "2359"}
            res = core.call_all(AWARD_PK, AWARD_OPS[kind], params, 1, 999, True, None, None)
            calls += max(1, -(-len(res.get("items") or []) // 999))
            if not res.get("ok"):
                raise RuntimeError("낙찰정보 %s 조회 실패: %s" % (kind, bizone._mask(str(res.get("error") or "알 수 없는 오류"))))
            if res.get("totalCount", 0) > len(res["items"]):
                warns.append("낙찰정보 %s %s~%s: 전체 %d건 중 %d건만 받음" % (kind, _ymd(a), _ymd(b), res["totalCount"], len(res["items"])))
            bucket, seen = {}, set()
            for it in res["items"]:
                s = _slim(it)
                key = (s.get("bidNtceNo"), s.get("bidNtceOrd"), s.get("bidClsfcNo"), s.get("rbidNo"))
                day = re.sub(r"\D", "", s.get("rlOpengDt", ""))[:8]
                if key in seen or not day:
                    continue
                seen.add(key)
                bucket.setdefault(day, []).append(s)
            d, months = a, {}
            while d <= b:
                ym = d.strftime("%Y%m")
                if ym not in months:
                    months[ym] = _load_month(kind, ym)
                months[ym]["days"][_ymd(d)] = bucket.get(_ymd(d), [])
                months[ym]["fetched"][_ymd(d)] = _ymd(today)
                d += datetime.timedelta(days=1)
            for ym, data in months.items():
                _save_month(kind, ym, data)
            left -= (b - a).days + 1
        missing[kind] = max(0, left)
    return {"calls": calls, "missing": missing, "warnings": warns}


def load_items(kinds, d0, d1):
    """d0~d1(포함) 개찰분 원본 목록 (각 항목에 _구분)"""
    out = []
    for kind in kinds:
        ym, last = datetime.date(d0.year, d0.month, 1), d1.strftime("%Y%m")
        while ym.strftime("%Y%m") <= last:
            data = _load_month(kind, ym.strftime("%Y%m"))
            for day, items in data["days"].items():
                if _ymd(d0) <= day <= _ymd(d1):
                    out.extend(dict(it, _구분=kind) for it in items)
            ym = _add_month(ym, 1)
    return out


def coverage(kinds, d0, d1, today=None):
    """{구분: (받아 둔 날, 전체 날)} — 오늘·미래는 전체에서 뺌"""
    today = today or datetime.date.today()
    days = _days(d0, min(d1, today - datetime.timedelta(days=1)))
    out = {}
    for k in kinds:
        cache, got = {}, 0
        for d in days:
            ym = d.strftime("%Y%m")
            if ym not in cache:
                cache[ym] = _load_month(k, ym)
            got += 1 if cache[ym]["fetched"].get(_ymd(d)) else 0
        out[k] = (got, len(days))
    return out


# ======================================================================= 날짜 도우미
def _add_month(d, n):
    m = d.month - 1 + n
    return datetime.date(d.year + m // 12, m % 12 + 1, 1)


def month_range(ym):
    y, m = int(ym[:4]), int(ym[4:])
    return datetime.date(y, m, 1), datetime.date(y, m, calendar.monthrange(y, m)[1])


def prev_month(today):
    return _add_month(datetime.date(today.year, today.month, 1), -1).strftime("%Y%m")


def _days(d0, d1):
    out, d = [], d0
    while d <= d1:
        out.append(d)
        d += datetime.timedelta(days=1)
    return out


def trend_range(ym):
    a, b = month_range(ym)
    return _add_month(a, -(TREND_MONTHS - 1)), b


# ======================================================================= 통계
def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _f(x, nd=3):
    return "" if x is None else ("%.*f" % (nd, x)).rstrip("0").rstrip(".")


def _won(x):
    return "" if x is None else "{:,}원".format(int(round(x)))


def stats(rows):
    rates = [_num(r.get("sucsfbidRate")) for r in rows]
    amts = [_num(r.get("sucsfbidAmt")) for r in rows]
    cnts = [_num(r.get("prtcptCnum")) for r in rows]
    return {"count": len(rows), "amount": sum(a for a in amts if a), "rate_avg": _avg(rates), "rate_med": _median(rates),
            "bidders_avg": _avg(cnts), "solo": sum(1 for c in cnts if c is not None and c <= 1)}


def _rank(rows, key, label_key=None, top=30):
    g = {}
    for r in rows:
        k = (r.get(key) or "").strip()
        if not k:
            continue
        x = g.setdefault(k, {"label": r.get(label_key or key, k), "n": 0, "amt": 0.0, "rates": []})
        x["n"] += 1
        x["amt"] += _num(r.get("sucsfbidAmt")) or 0
        x["rates"].append(_num(r.get("sucsfbidRate")))
    out = sorted(g.items(), key=lambda kv: (-kv[1]["n"], -kv[1]["amt"]))[:top]
    return [(k, v["label"], v["n"], v["amt"], _avg(v["rates"])) for k, v in out]


def _matched(member, items):
    out = []
    for it in items:
        hits = bizone.match(member, it, "bidNtceNm")
        if hits is not None:
            out.append(dict(it, _일치=", ".join(hits)))
    out.sort(key=lambda r: r.get("rlOpengDt", ""), reverse=True)
    return out


# ======================================================================= 리포트 만들기
def report_dir(code, folder=None):
    return os.path.join(folder or bizone.FOLDER, code, REPORT_DIR)


def build(member, rec, ym, folder=None, today=None, budget=WEB_BUDGET):
    """회원 한 명의 ym(YYYYMM) 리포트 → (파일 이름, 요약 dict). member = bizone.load_members() 의 항목, rec = 엑셀 줄"""
    today = today or datetime.date.today()
    code = member.get("code")
    if not code:
        raise RuntimeError("회원코드가 없습니다")
    if member.get("error"):
        raise RuntimeError("조건 오류: " + member["error"])
    a, b = month_range(ym)
    if a > today:
        raise RuntimeError("아직 오지 않은 달입니다")
    t0, t1 = trend_range(ym)
    warns = []
    if budget != 0:                                # None = 한도 없음, 0 = 받지 않고 모아 둔 데이터만
        r = ensure(member["kinds"], _days(t0, min(b, today - datetime.timedelta(days=1))), today, budget)
        warns += r["warnings"]
    items = load_items(member["kinds"], t0, b)
    rows = _matched(member, items)
    cur = [r for r in rows if _ymd(a) <= re.sub(r"\D", "", r.get("rlOpengDt", ""))[:8] <= _ymd(b)]
    cov = coverage(member["kinds"], a, b, today)
    st = stats(cur)
    my_bizno = re.sub(r"\D", "", rec.get("bizno", ""))
    mine = [r for r in cur if my_bizno and re.sub(r"\D", "", r.get("bidwinnrBizno", "")) == my_bizno]

    cond = "포함 %s" % ("전부" if member["all"] else ", ".join(member["include"]))
    if member["exclude"]:
        cond += " / 제외 " + ", ".join(member["exclude"])
    cond += " / " + "·".join(member["kinds"])
    cov_txt = ", ".join("%s %d/%d일" % (k, got, tot) for k, (got, tot) in cov.items())
    incomplete = any(got < tot for got, tot in cov.values())
    title = "[%s] %s · 낙찰 결과 통계 리포트 · %s년 %d월" % (code, member["name"], ym[:4], int(ym[4:]))

    summary = [
        ["회원", "%s (%s)" % (member["name"], code)],
        ["기간", "%s ~ %s (개찰일 기준)" % (a.isoformat(), b.isoformat())],
        ["조건", cond],
        ["낙찰 건수", "{:,}건".format(st["count"])],
        ["낙찰금액 합계", _won(st["amount"])],
        ["평균 낙찰률", _f(st["rate_avg"]) + ("%" if st["rate_avg"] is not None else "")],
        ["중앙 낙찰률", _f(st["rate_med"]) + ("%" if st["rate_med"] is not None else "")],
        ["평균 참가업체 수", _f(st["bidders_avg"], 1) + ("곳" if st["bidders_avg"] is not None else "")],
        ["단독 응찰(1곳) 건수", "{:,}건".format(st["solo"])],
        ["우리 회사 낙찰", ("{:,}건 · {}".format(len(mine), _won(stats(mine)["amount"])) if my_bizno else "사업자번호 없음")],
        ["", ""],
        ["데이터 출처", "조달청 나라장터 낙찰정보서비스(공공데이터포털) — 최종낙찰자 목록"],
        ["데이터 범위", cov_txt + (" ※ 일부 날짜 수집 전 — 다음 리포트에서 보완" if incomplete else "")],
        ["만든 날", today.isoformat()],
    ]
    bins = []
    rates = [_num(r.get("sucsfbidRate")) for r in cur]
    rates = [x for x in rates if x is not None]
    for lo, hi, label in RATE_BINS:
        n = sum(1 for x in rates if lo <= x < hi)
        bins.append([label, n, _f(n * 100.0 / len(rates), 1) if rates else ""])
    trend = []
    m = datetime.date(t0.year, t0.month, 1)
    while m <= b:
        ma, mb = month_range(m.strftime("%Y%m"))
        mr = [r for r in rows if _ymd(ma) <= re.sub(r"\D", "", r.get("rlOpengDt", ""))[:8] <= _ymd(mb)]
        s = stats(mr)
        got, tot = 0, 0
        for k, (g, t) in coverage(member["kinds"], ma, mb, today).items():
            got, tot = got + g, tot + t
        trend.append([m.strftime("%Y-%m"), s["count"], int(s["amount"]), _f(s["rate_avg"]), _f(s["bidders_avg"], 1),
                      "" if got >= tot else "수집 %d/%d일" % (got, tot)])
        m = _add_month(m, 1)
    winners = [[i + 1, lbl, k, n, int(amt), _f(rt)] for i, (k, lbl, n, amt, rt) in enumerate(_rank(cur, "bidwinnrBizno", "bidwinnrNm"))]
    agencies = [[i + 1, k, n, int(amt), _f(rt)] for i, (k, _, n, amt, rt) in enumerate(_rank(cur, "dminsttNm"))]
    import agency
    agency_rows = agency.report_rows(rows)            # 최근 TREND_MONTHS 개월, 같은 조건

    sheets = [
        {"name": "요약", "title": title, "cols": [("항목", 22, "s"), ("내용", 70, "s")], "rows": summary, "filter": False},
        {"name": "낙찰률 분포", "title": "낙찰률 구간별 건수 · %d건" % len(rates),
         "cols": [("낙찰률 구간", 14, "s"), ("건수", 10, "n"), ("비율(%)", 10, "n")], "rows": bins, "filter": False},
        {"name": "월별 추이", "title": "최근 %d개월 추이 (같은 조건)" % TREND_MONTHS,
         "cols": [("월", 10, "s"), ("낙찰 건수", 11, "n"), ("낙찰금액 합계", 18, "n"), ("평균 낙찰률(%)", 14, "n"),
                  ("평균 참가업체 수", 15, "n"), ("비고", 18, "s")], "rows": trend, "filter": False},
        {"name": "낙찰업체 TOP", "title": "이번 달 많이 낙찰받은 업체 (건수순, 최대 30곳)",
         "cols": [("순위", 6, "n"), ("업체명", 28, "s"), ("사업자번호", 14, "s"), ("낙찰 건수", 10, "n"),
                  ("낙찰금액 합계", 18, "n"), ("평균 낙찰률(%)", 14, "n")], "rows": winners},
        {"name": "수요기관 TOP", "title": "이번 달 발주가 많은 수요기관 (건수순, 최대 30곳)",
         "cols": [("순위", 6, "n"), ("수요기관", 32, "s"), ("건수", 8, "n"), ("낙찰금액 합계", 18, "n"),
                  ("평균 낙찰률(%)", 14, "n")], "rows": agencies},
        {"name": "주요 발주기관", "title": "우리 조건 주요 발주기관 — 최근 %d개월 낙찰 기준 (건수순, 최대 15곳)" % TREND_MONTHS,
         "cols": [("순위", 6, "n"), ("발주기관(수요기관)", 32, "s"), ("낙찰 건수", 10, "n"), ("낙찰금액 합계", 18, "n"),
                  ("평균 낙찰률(%)", 14, "n"), ("중앙 낙찰률(%)", 14, "n"), ("평균 참가업체", 12, "n"),
                  ("단독응찰 비율(%)", 15, "n"), ("최다 낙찰업체", 30, "s")], "rows": agency_rows},
        {"name": "낙찰 목록", "title": "이번 달 조건에 맞는 낙찰 %d건 (개찰일시 최신순)" % len(cur),
         "cols": [(t, w, f) for _, t, w, f in LIST_COLS], "rows": [[r.get(k, "") for k, _, _, _ in LIST_COLS] for r in cur]},
    ]
    d = report_dir(code, folder)
    _makedirs(d, folder or bizone.FOLDER)
    fname = "%s_%s_report.xlsx" % (ym, code)
    bizone.write_xlsx(os.path.join(d, fname), sheets)
    _own(os.path.join(d, fname), folder or bizone.FOLDER)
    return fname, {"code": code, "name": member["name"], "month": ym, "file": fname, "count": st["count"],
                   "rateAvg": _f(st["rate_avg"]), "mine": len(mine), "coverage": cov_txt, "incomplete": incomplete,
                   "warnings": warns}


def annual_members(folder=None):
    """[(member, rec)] — 요금제=연간, 사용 중, 조건 오류 없음"""
    members, _ = bizone.load_members(folder)
    recs = {r.get("code"): r for r in bizone.member_rows(folder)}
    return [(m, recs.get(m.get("code"), {})) for m in members
            if m["active"] and not m.get("error") and m.get("code") and not bizone.free_expired(m)
            and (recs.get(m.get("code"), {}).get("plan") or "").strip() == PLAN_ANNUAL]


def _state_path():
    return os.path.join(bizone.data_dir(), "report_state.json")


def daily(now=None, folder=None, budget=DAILY_BUDGET):
    """예약 실행에서 매일: ① 사용 중 회원들 구분의 낙찰 원본 보충(최근 TREND_MONTHS 개월, 새것부터)
    ② REPORT_DAY 이후 지난달 연간 회원 리포트 (그달 데이터가 다 모였거나 15일이 지났으면)"""
    now = now or datetime.datetime.now()
    today = now.date()
    out = {"ok": True, "calls": 0, "missing": {}, "reports": [], "warnings": []}
    members, _ = bizone.load_members(folder)
    kinds = [k for k in AWARD_OPS if any(k in m["kinds"] for m in members if m["active"] and not m.get("error"))]
    if not kinds:
        return out
    pm = prev_month(today)
    t0, _ = trend_range(pm)
    r = ensure(kinds, _days(t0, today - datetime.timedelta(days=1)), today, budget)
    out.update(calls=r["calls"], missing=r["missing"])
    out["warnings"] += r["warnings"]
    st = bizone._jread(_state_path(), {})
    if today.day < REPORT_DAY or st.get("month") == pm:
        return out
    a, b = month_range(pm)
    ready = all(got >= tot for got, tot in coverage(kinds, a, b, today).values())
    if not ready and today.day < 15:
        out["warnings"].append("%s 리포트: 지난달 낙찰 데이터를 모으는 중이라 다음 실행 때 만듦" % pm)
        return out
    for m, rec in annual_members(folder):
        try:
            _, s = build(m, rec, pm, folder, today, budget=0)
            out["reports"].append(s)
        except (RuntimeError, OSError) as e:
            out["reports"].append({"code": m.get("code"), "name": m["name"], "error": str(e)})
    bizone._jwrite(_state_path(), {"month": pm, "at": now.strftime("%Y-%m-%d %H:%M"), "count": len(out["reports"])})
    _own(_state_path(), bizone.data_dir())
    return out


def list_reports(folder=None):
    """[{code, name, plan, files:[{name, month, size, mtime}]}] — 회원목록 순서"""
    folder = folder or bizone.FOLDER
    out = []
    for r in bizone.member_rows(folder):
        code = r.get("code", "")
        if not bizone.CODE_RE.match(code):
            continue
        files = []
        d = bizone._fs(report_dir(code, folder))
        if os.path.isdir(d):
            for b in sorted(os.listdir(d), reverse=True):
                n = b.decode("utf-8", "replace")
                mm = REPORT_RE.match(n)
                if mm and mm.group(2) == code:
                    st = os.stat(os.path.join(d, b))
                    files.append({"name": n, "month": mm.group(1), "size": st.st_size,
                                  "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")})
        out.append({"code": code, "name": r.get("name", ""), "plan": r.get("plan", ""), "files": files,
                    "cancelled": bizone._yes(r.get("cancelled"), False)})
    return out


def report_path(code, name, folder=None):
    """내려받을 리포트 경로(바이트) 또는 None"""
    if not bizone.CODE_RE.match(code or ""):
        return None
    mm = REPORT_RE.match(name or "")
    if not mm or mm.group(2) != code:
        return None
    p = bizone._fs(os.path.join(report_dir(code, folder), name))
    return p if os.path.isfile(p) else None
