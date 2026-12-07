# -*- coding: utf-8 -*-
"""
홍보용 데이터 (2026-12-07) — 원픽만 가진 낙찰 데이터를 미끼로 쓰는 홍보 세 가지

1) scorecard(q)  : 홈페이지 '우리 회사 낙찰 성적표' (GET api/public/company?q=, 로그인 없이·IP당 횟수 제한)
                   회사 이름 일부 또는 사업자번호 → 최근 12달 낙찰 건수·금액·순위·주요 발주기관·같은 기관 다른 낙찰업체·
                   지금 그 기관들에서 진행 중인 입찰공고 수(→ 무료 체험 유도)
2) congrats(week): '이번 주 낙찰 축하' 카드 (GET api/blogbot/congrats?week=, PC dev/congrats 가 PNG 로)
3) monthly(ym)   : '월간 조달시장 동향' 리포트·보도자료 (GET api/blogbot/monthly?ym=, PC dev/monthly 가 PNG·글로)

데이터는 모두 공개된 개찰결과(history.db aw 표)와 앱 공고 사본뿐. 떨어진 입찰은 데이터에 없어 승률은 없음.
"""
import datetime

import agency
import bizone
import history

MONTHS = 12          # 성적표 기간
TOP = 5
CHOICES = 8          # 이름이 여러 회사에 걸리면 고르게 보여 줄 수
CARD_TOP = 5         # 축하 카드 업종별 업체 수


def _connect():
    return history.connect(("aw",))


def _months(con, n):
    return history.months(con)[-n:]


def _fmt_biz(b):
    return "%s-%s-%s" % (b[:3], b[3:5], b[5:]) if len(b) == 10 and b.isdigit() else ""


def _open_bids(agencies, today=None):
    """앱 공고 사본(최근 며칠)에서 이 기관들(수요기관·공고기관)의 아직 마감 안 된 입찰공고 → (건수, 금액 합, 앞쪽 3건)"""
    import app_api
    want = set(agencies)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    out, seen = [], set()
    for day in app_api._days(app_api.MAX_DAYS, today):
        idx = app_api._day_index(day)
        for it in (idx or {}).get("bids", []):
            dm, nt = agency.norm(it.get("dminsttNm")), agency.norm(it.get("ntceInsttNm"))
            if dm not in want and nt not in want:
                continue
            ag = dm if dm in want else nt
            nid = "%s-%s" % (it.get("bidNtceNo", ""), it.get("bidNtceOrd", ""))
            dl = app_api._t(it.get("bidClseDt"))
            if nid in seen or (dl and dl < now):
                continue
            seen.add(nid)
            out.append({"title": agency.norm(it.get("bidNtceNm"))[:80], "agency": ag, "deadline": dl,
                        "amount": bizone.item_amount(it) or None})
    out.sort(key=lambda x: -(x["amount"] or 0))
    return len(out), sum(x["amount"] or 0 for x in out), out[:3]


def scorecard(q, today=None):
    """공개 낙찰 성적표. q = 사업자번호(10자리) 또는 회사 이름 일부(2자 이상)"""
    q = agency.norm(q)[:60]
    digits = history._biz(q)
    if len(q) < 2:
        return {"ok": False, "error": "회사 이름(두 글자 이상)이나 사업자등록번호를 넣어 주세요."}
    con = _connect()
    try:
        months = _months(con, MONTHS)
        since = months[0] if months else ""
        key = digits if len(digits) == 10 else ""
        if not key:
            rows = con.execute("SELECT bizno, MAX(winner), COUNT(*), SUM(amt) FROM aw WHERE winner LIKE ? ESCAPE '!' AND ym>=? "
                               "GROUP BY bizno ORDER BY 3 DESC LIMIT ?", (agency._like(q), since, CHOICES + 1)).fetchall()
            exact = [r for r in rows if agency.norm(r[1]) == q]
            if len(exact) == 1 or len(rows) == 1:
                key = (exact or rows)[0][0]
            elif rows:
                return {"ok": True, "found": False,
                        "choices": [{"bizno": _fmt_biz(b), "key": b, "name": w, "n": n, "amount": s or 0} for b, w, n, s in rows[:CHOICES]]}
            else:
                return {"ok": True, "found": False, "choices": [], "q": q}
        rows = con.execute("SELECT %s FROM aw WHERE bizno=? AND ym>=?" % agency.COLS, (key, since)).fetchall()
        if not rows:
            return {"ok": True, "found": False, "choices": [], "q": q, "bizno": _fmt_biz(key)}
        s = agency.summary(rows, months, "agency")
        n = s["scale"]["count"]
        # 같은 기간 낙찰 건수 순위 (상위 몇 %)
        total, above = con.execute("SELECT COUNT(*), SUM(c > ?) FROM (SELECT COUNT(*) c FROM aw WHERE ym>=? GROUP BY bizno)",
                                   (n, since)).fetchone()
        ags = [a["name"] for a in s["top"][:TOP]]
        rivals = []
        if ags:
            rivals = con.execute("SELECT bizno, MAX(winner), COUNT(*), SUM(amt) FROM aw WHERE agency IN (%s) AND ym>=? AND bizno!=? "
                                 "GROUP BY bizno ORDER BY 3 DESC, 4 DESC LIMIT ?" % ",".join("?" * len(ags)),
                                 ags + [since, key, TOP]).fetchall()
    finally:
        con.close()
    on, oamt, oitems = _open_bids(ags, today)
    latest = max(rows, key=lambda r: r[2])[6]
    return {
        "ok": True, "found": True, "name": latest, "bizno": _fmt_biz(key),
        "from": s["scale"]["from"], "to": s["scale"]["to"], "count": n, "amount": s["scale"]["amount"],
        "rank": {"companies": total or 0, "pct": max(0.1, round(((above or 0) + 1) * 100.0 / total, 1)) if total else None},
        "months": s["scale"]["months"], "kinds": s["scale"]["kinds"],
        "rateAvg": s["award"]["rateAvg"], "biddersAvg": s["award"]["biddersAvg"], "soloPct": s["award"]["soloPct"],
        "agencies": [{"name": a["name"], "n": a["n"], "amount": a["amount"]} for a in s["top"][:TOP]],
        "rivals": [{"name": w, "n": c, "amount": a or 0} for b, w, c, a in rivals],
        "recent": [{"opened": r["opening"][:10], "title": r["title"], "agency": r["agency"], "amount": r["amount"]}
                   for r in s["recent"]],
        "open": {"count": on, "amount": oamt, "items": oitems},
    }


# ----------------------------------------------------------------------- 축하 카드
def _week(week):
    """'20261130' 또는 '' → (그 주 월요일, 일요일). 빈 값이면 지난주"""
    if week:
        d = datetime.datetime.strptime(week, "%Y%m%d").date()
    else:
        d = datetime.date.today() - datetime.timedelta(days=7)
    mon = d - datetime.timedelta(days=d.weekday())
    return mon, mon + datetime.timedelta(days=6)


def congrats(week=""):
    """그 주(월~일 개찰) 업종별 낙찰금액 큰 업체 TOP 5 — 같은 업체는 업종마다 한 번(가장 큰 건)"""
    mon, sun = _week(week)
    con = _connect()
    try:
        rows = con.execute("SELECT kind, opened, title, agency, bizno, winner, amt FROM aw WHERE opened>=? AND opened<? AND amt>0 "
                           "AND winner!='' ORDER BY amt DESC",
                           (mon.isoformat(), (sun + datetime.timedelta(days=1)).isoformat())).fetchall()
    finally:
        con.close()
    kinds = []
    for cat, _ in agency.KIND_DIRS:
        mine = [r for r in rows if r[0] == cat]
        top, seen = [], set()
        for r in mine:
            k = r[4] or r[5]
            if k in seen:
                continue
            seen.add(k)
            top.append({"winner": r[5], "agency": r[3], "title": r[2][:70], "amount": r[6], "opened": r[1][:10]})
            if len(top) >= CARD_TOP:
                break
        kinds.append({"cat": cat, "n": len(mine), "amount": sum(r[6] for r in mine), "top": top})
    return {"ok": True, "week": mon.strftime("%Y%m%d"), "from": mon.isoformat(), "to": sun.isoformat(),
            "count": len(rows), "amount": sum(r[6] for r in rows), "companies": len({r[4] or r[5] for r in rows}),
            "kinds": kinds}


# ----------------------------------------------------------------------- 월간 동향
def _prev_ym(ym):
    y, m = int(ym[:4]), int(ym[4:])
    return "%04d%02d" % (y - 1, 12) if m == 1 else "%04d%02d" % (y, m - 1)


def _src(no):
    return bizone.shown_no(no)[1] or "나라장터"


def _pct(a, b):
    return round((a - b) * 100.0 / b, 1) if b else None


def monthly(ym=""):
    """그 달 개찰 낙찰 동향 + 지난달 대비. ym 빈 값이면 지난달(데이터가 없으면 데이터 있는 마지막 달)"""
    con = _connect()
    try:
        ms = history.months(con)
        if not ym:
            last = (datetime.date.today().replace(day=1) - datetime.timedelta(days=1)).strftime("%Y%m")
            ym = last if last in ms else (ms[-1] if ms else last)
        q = "SELECT kind, agency, bizno, winner, amt, rate, bidders, no, title FROM aw WHERE ym=?"
        cur, prev = con.execute(q, (ym,)).fetchall(), con.execute(q, (_prev_ym(ym),)).fetchall()
    finally:
        con.close()

    def agg(rows):
        kinds, srcs, ags, cos = {}, {}, {}, {}
        rates, bs, solo = [], [], 0
        for kind, ag, biz, win, amt, rate, bidders, no, title in rows:
            for d, k in ((kinds, kind), (srcs, _src(no)), (ags, ag)):
                x = d.setdefault(k, [0, 0])
                x[0] += 1
                x[1] += amt
            c = cos.setdefault(biz or win, [win, 0, 0])
            c[1] += 1
            c[2] += amt
            if rate:
                rates.append(rate)
            if bidders:
                bs.append(bidders)
                solo += 1 if bidders <= agency.SOLO_MAX else 0
        return {"n": len(rows), "amount": sum(r[4] for r in rows), "kinds": kinds, "srcs": srcs, "ags": ags, "cos": cos,
                "rate": round(sum(rates) / len(rates), 2) if rates else None,
                "bidders": round(sum(bs) / len(bs), 1) if bs else None,
                "soloPct": round(solo * 100.0 / len(bs), 1) if bs else None}

    a, b = agg(cur), agg(prev)
    big = max(cur, key=lambda r: r[4]) if cur else None
    grow = sorted(((k, v[1], b["ags"].get(k, [0, 0])[1]) for k, v in a["ags"].items() if not k.startswith("각 ") and b["ags"].get(k, [0, 0])[1] > 0),
                  key=lambda x: -(x[1] - x[2]))[:3]
    return {
        "ok": True, "ym": ym, "prevYm": _prev_ym(ym), "hasPrev": bool(prev),
        "count": a["n"], "amount": a["amount"], "countPct": _pct(a["n"], b["n"]), "amountPct": _pct(a["amount"], b["amount"]),
        "companies": len(a["cos"]), "agencies": len(a["ags"]),
        "rate": a["rate"], "bidders": a["bidders"], "soloPct": a["soloPct"],
        "prev": {"count": b["n"], "amount": b["amount"], "rate": b["rate"], "bidders": b["bidders"], "soloPct": b["soloPct"]},
        "kinds": [{"cat": k, "n": a["kinds"].get(k, [0, 0])[0], "amount": a["kinds"].get(k, [0, 0])[1],
                   "amountPct": _pct(a["kinds"].get(k, [0, 0])[1], b["kinds"].get(k, [0, 0])[1])} for k, _ in agency.KIND_DIRS],
        "sources": [{"name": k, "n": v[0], "amount": v[1]} for k, v in sorted(a["srcs"].items(), key=lambda kv: -kv[1][1])],
        "topAgencies": [{"name": k, "n": v[0], "amount": v[1]} for k, v in sorted(a["ags"].items(), key=lambda kv: -kv[1][1])
                        if not k.startswith("각 ")][:10],         # '각 수요기관'(다수공급자 계약)은 기관이 아니라 뺌
        "growAgencies": [{"name": k, "amount": x, "prev": y, "pct": _pct(x, y)} for k, x, y in grow],
        "topCompanies": [{"name": v[0], "n": v[1], "amount": v[2]} for k, v in sorted(a["cos"].items(), key=lambda kv: -kv[1][2])[:5]],
        "biggest": {"title": big[8], "agency": big[1], "winner": big[3], "amount": big[4], "cat": big[0]} if big else None,
    }
