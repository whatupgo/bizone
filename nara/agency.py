# -*- coding: utf-8 -*-
"""
발주기관(수요기관)·낙찰업체 통계 — 앱 '기관 통계'(GET api/app/agency?name=)·'업체 통계'(GET api/app/company?bizno=|name=|mine=1)
+ 연간 리포트 '주요 발주기관' 시트(report_rows)

- 원본: report.py 가 모아 둔 낙찰 원본 data/awards/<구분>/YYYYMM.json.gz (최대 13개월, 최종 낙찰 목록)
  → 필요한 칸만 data/award_stats.db (SQLite, 수요기관·사업자번호 색인) 에 한 줄씩 넣어 둠.
  원본 파일 이름·수정 시각·크기(sig)가 바뀌면 통째로 다시 만듦 (임시 파일에 만든 뒤 바꿔치기).
  요청마다 그 기관·업체 줄만 읽어 바로 계산 — 전체를 메모리에 들고 있지 않음
  (2026-12-06 실측 규모: 7만4천 건, 기관 9,756곳, 업체 3만2천 곳 → 메모리 집계는 프로세스당 100MB 넘어서 버림)
- 최근 입찰공고(기관 통계): 앱 공고 사본(app_api._day_index, 최근 MAX_DAYS 일)에서 수요기관·공고기관 이름이 같은 공고
- 기관 이름은 공백만 정리해서 정확히 같은 이름끼리. 업체는 사업자번호 기준 (없으면 이름)
- 업체 통계는 월간·연간 전용. 떨어진 입찰은 데이터에 없어서 참가 횟수·승률은 없음
"""
import datetime
import gzip
import json
import os
import re
import secrets
import sqlite3

import bizone
import report

KIND_DIRS = (("용역", "servc"), ("물품", "thng"), ("공사", "cnstwk"))
TOP_N = 10                        # 주요 낙찰업체 / 주요 발주기관
RECENT_AWARDS = 5
RECENT_BIDS = 20
SOLO_MAX = 1                      # 참가업체 1곳 이하 = 단독 응찰
VERSION = 4                       # 표 구조가 바뀌면 올림 → 다시 만듦
_CHECKED = {}


def norm(name):
    return " ".join(str(name or "").split())


def _path():
    return os.path.join(bizone.data_dir(), "award_stats.db")


def _sources():
    """[(구분, 경로)] 낙찰 원본 월 파일 전부"""
    out = []
    for kind, sub in KIND_DIRS:
        d = os.path.join(bizone.data_dir(), "awards", sub)
        try:
            names = sorted(n for n in os.listdir(d) if re.fullmatch(r"\d{6}\.json\.gz", n))
        except OSError:
            continue
        out += [(kind, os.path.join(d, n)) for n in names]
    return out


def _sig(srcs):
    return json.dumps([VERSION] + [[os.path.basename(p), k, int(os.path.getmtime(p)), os.path.getsize(p)] for k, p in srcs])


def _f(v):
    try:
        x = float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return x if x > 0 else None


def _biz(v):
    return re.sub(r"\D", "", str(v or ""))


def build(srcs, sig, path):
    """원본 → SQLite (path 에 새로 만듦)"""
    tmp = "%s.%s.tmp" % (path, secrets.token_hex(4))
    con = sqlite3.connect(tmp)
    try:
        con.executescript("""
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE aw (kind TEXT, ym TEXT, opened TEXT, title TEXT, agency TEXT, bizno TEXT, winner TEXT,
                             amt INTEGER, rate REAL, bidders INTEGER);""")
        months = set()
        for kind, p in srcs:
            try:
                with gzip.open(bizone._fs(p), "rt", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            ym = os.path.basename(p)[:6]
            months.add(ym)
            rows = []
            for day, items in (data.get("days") or {}).items():
                for it in items:
                    opened = str(it.get("rlOpengDt", ""))[:16]
                    winner = norm(it.get("bidwinnrNm"))[:60]
                    bidders = _f(it.get("prtcptCnum"))
                    rows.append((kind, (_biz(opened) or day)[:6] or ym, opened, norm(it.get("bidNtceNm"))[:120],
                                 norm(it.get("dminsttNm"))[:80], _biz(it.get("bidwinnrBizno"))[:13] or ("~" + winner),
                                 winner, int(_f(it.get("sucsfbidAmt")) or 0), _f(it.get("sucsfbidRate")),
                                 int(bidders) if bidders else None))
            con.executemany("INSERT INTO aw VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        con.executescript("CREATE INDEX aw_agency ON aw(agency); CREATE INDEX aw_bizno ON aw(bizno); CREATE INDEX aw_winner ON aw(winner);")
        con.executemany("INSERT INTO meta VALUES (?,?)", [("sig", sig), ("months", json.dumps(sorted(months))),
                                                          ("built", datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))])
        con.commit()
    finally:
        con.close()
    os.replace(tmp, path)
    report._own(path, bizone.data_dir())


def _connect():
    """최신 DB 연결 (원본이 바뀌었으면 먼저 다시 만듦)"""
    srcs = _sources()
    sig = _sig(srcs)
    path = _path()
    if _CHECKED.get(path) != sig:
        cur = None
        try:
            c = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
            try:
                cur = c.execute("SELECT v FROM meta WHERE k='sig'").fetchone()[0]
            finally:
                c.close()
        except (sqlite3.Error, TypeError):
            pass
        if cur != sig:
            build(srcs, sig, path)
        _CHECKED[path] = sig
    return sqlite3.connect("file:%s?mode=ro" % path, uri=True)


def load():
    """예약 실행에서 미리 만들어 두기 (bizone.main)"""
    _connect().close()


def _meta(con):
    m = dict(con.execute("SELECT k, v FROM meta").fetchall())
    months = json.loads(m.get("months") or "[]")
    return months[-report.TREND_MONTHS - 1:], m.get("built", "")


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _r(x, nd=2):
    return None if x is None else round(x, nd)


COLS = "kind, ym, opened, title, agency, bizno, winner, amt, rate, bidders"


def summary(rows, months, other):
    """낙찰 줄들 → 화면용 숫자. other = 'winner'(기관 통계: 상대 = 낙찰업체) / 'agency'(업체 통계: 상대 = 발주기관)"""
    n, amt, mon, kinds, rates, bsum, bn, solo, top = 0, 0, {}, {}, [], 0, 0, 0, {}
    for kind, ym, opened, title, agency, bizno, winner, a, rate, bidders in rows:
        n += 1
        amt += a
        mm = mon.setdefault(ym, [0, 0])
        mm[0] += 1
        mm[1] += a
        kk = kinds.setdefault(kind, [0, 0])
        kk[0] += 1
        kk[1] += a
        if rate:
            rates.append(rate)
        if bidders:
            bsum += bidders
            bn += 1
            solo += 1 if bidders <= SOLO_MAX else 0
        okey, oname = (bizno, winner) if other == "winner" else (agency, agency)
        if okey:
            w = top.setdefault(okey, [oname, 0, 0, 0.0, 0])
            w[1] += 1
            w[2] += a
            if rate:
                w[3] += rate
                w[4] += 1
    recent = sorted(rows, key=lambda x: x[2], reverse=True)[:RECENT_AWARDS]
    best = sorted(top.items(), key=lambda kv: (-kv[1][1], -kv[1][2]))[:TOP_N]
    return {
        "scale": {"count": n, "amount": amt,
                  "months": [{"ym": m, "n": mon.get(m, [0, 0])[0], "amount": mon.get(m, [0, 0])[1]} for m in months],
                  "kinds": [{"cat": k, "n": kinds[k][0], "amount": kinds[k][1]} for k, _ in KIND_DIRS if k in kinds],
                  "from": months[0] if months else "", "to": months[-1] if months else ""},
        "award": {"rateAvg": _r(sum(rates) / len(rates) if rates else None, 3), "rateMed": _r(_median(rates), 3),
                  "rateBins": [{"label": lbl, "n": sum(1 for x in rates if lo <= x < hi)} for lo, hi, lbl in report.RATE_BINS],
                  "biddersAvg": _r(bsum / bn if bn else None, 1), "solo": solo, "soloPct": _r(solo * 100.0 / bn if bn else None, 1)},
        "top": [{"key": k, "name": w[0], "n": w[1], "amount": w[2], "rate": _r(w[3] / w[4] if w[4] else None, 3)} for k, w in best],
        "recent": [{"opening": r[2], "cat": r[0], "title": r[3], "agency": r[4], "winner": r[6], "amount": r[7] or None,
                    "rate": _r(r[8], 3), "bidders": r[9]} for r in recent],
    }


def recent_bids(name, days=None, today=None):
    """최근 days 일 앱 공고 사본에서 이 기관(수요기관 또는 공고기관) 입찰공고 → (목록, 건수, 금액 합, 날 수)"""
    import app_api
    days = days or app_api.MAX_DAYS
    out, seen, nd = [], set(), 0
    for day in app_api._days(days, today):
        idx = app_api._day_index(day)
        if not idx:
            continue
        nd += 1
        for it in idx.get("bids", []):
            if name not in (norm(it.get("dminsttNm")), norm(it.get("ntceInsttNm"))):
                continue
            nid = "b:%s-%s" % (it.get("bidNtceNo", ""), it.get("bidNtceOrd", "000"))
            if nid in seen:
                continue
            seen.add(nid)
            url = str(it.get("bidNtceDtlUrl", ""))
            out.append({"id": nid, "cat": it.get("_구분", ""), "title": norm(it.get("bidNtceNm"))[:120],
                        "amount": bizone.item_amount(it) or None, "posted": app_api._t(it.get("bidNtceDt")),
                        "deadline": app_api._t(it.get("bidClseDt")),
                        "url": url if url.startswith("https://") else app_api.G2B})
    out.sort(key=lambda x: x["posted"], reverse=True)
    return out[:RECENT_BIDS], len(out), sum(x["amount"] or 0 for x in out), nd


def stats(name, results=True, today=None):
    """기관 통계 앱 응답. results=False(무료 요금제) 면 낙찰 경향·낙찰업체·최근 낙찰은 빼고 locked=True"""
    name = norm(name)[:80]
    con = _connect()
    try:
        months, built = _meta(con)
        rows = con.execute("SELECT %s FROM aw WHERE agency=?" % COLS, (name,)).fetchall()
    finally:
        con.close()
    bids, bn, bamt, bdays = recent_bids(name, today=today)
    out = {"ok": True, "name": name, "found": bool(rows or bn), "months": months, "built": built,
           "bids": {"days": bdays, "count": bn, "amount": bamt, "items": bids}, "locked": not results}
    if rows:
        s = summary(rows, months, "winner")
        out["scale"] = s["scale"]
        if results:
            out["award"] = s["award"]
            out["winners"] = [dict(w, bizno=w["key"] if w["key"].isdigit() else "") for w in s["top"]]
            out["recentAwards"] = s["recent"]
    return out


def company_stats(bizno="", name="", results=True):
    """업체 통계 앱 응답 (월간·연간 전용 — results=False 면 숫자 없이 locked).
    사업자번호가 있으면 그것으로, 없으면 이름이 같은 업체 중 낙찰이 가장 많은 사업자번호"""
    bizno = _biz(bizno)[:13]
    name = norm(name)[:60]
    if not results:
        return {"ok": True, "locked": True, "found": False, "bizno": bizno, "name": name}
    con = _connect()
    try:
        months, built = _meta(con)
        key = bizno
        if not key and name:
            hit = con.execute("SELECT bizno FROM aw WHERE winner=? GROUP BY bizno ORDER BY COUNT(*) DESC LIMIT 1", (name,)).fetchone()
            key = hit[0] if hit else ""
        rows = con.execute("SELECT %s FROM aw WHERE bizno=?" % COLS, (key,)).fetchall() if key else []
    finally:
        con.close()
    latest = max(rows, key=lambda r: r[2])[6] if rows else ""
    out = {"ok": True, "locked": False, "found": bool(rows), "bizno": key if key.isdigit() else "",
           "name": latest or name, "months": months, "built": built}
    if rows:
        s = summary(rows, months, "agency")
        out.update(scale=s["scale"], award=s["award"], agencies=s["top"], recentAwards=s["recent"])
    return out


def report_rows(rows, top=15):
    """연간 리포트 '주요 발주기관' 시트 — 회원 조건에 맞는 낙찰 rows(report._matched) 로 기관별 묶음 → 시트 줄"""
    g = {}
    for r in rows:
        name = norm(r.get("dminsttNm"))
        if not name:
            continue
        x = g.setdefault(name, {"n": 0, "amt": 0, "rates": [], "bsum": 0, "bn": 0, "solo": 0, "win": {}})
        amt = int(_f(r.get("sucsfbidAmt")) or 0)
        x["n"] += 1
        x["amt"] += amt
        rate = _f(r.get("sucsfbidRate"))
        if rate is not None:
            x["rates"].append(rate)
        b = _f(r.get("prtcptCnum"))
        if b is not None:
            x["bsum"] += b
            x["bn"] += 1
            x["solo"] += 1 if b <= SOLO_MAX else 0
        w = norm(r.get("bidwinnrNm"))
        if w:
            x["win"][w] = x["win"].get(w, 0) + 1
    out = []
    for i, (name, x) in enumerate(sorted(g.items(), key=lambda kv: (-kv[1]["n"], -kv[1]["amt"]))[:top]):
        topw = max(x["win"].items(), key=lambda kv: kv[1]) if x["win"] else ("", 0)
        out.append([i + 1, name, x["n"], x["amt"],
                    report._f(sum(x["rates"]) / len(x["rates"]) if x["rates"] else None),
                    report._f(_median(x["rates"])),
                    report._f(x["bsum"] / x["bn"] if x["bn"] else None, 1),
                    report._f(x["solo"] * 100.0 / x["bn"] if x["bn"] else None, 1),
                    ("%s (%d건)" % topw) if topw[0] else ""])
    return out


# ======================================================================= 관리자 '🗄 데이터 현황'
SOURCES = (   # (이름, data/ 아래 폴더, 파일 이름 규칙, 보관)
    ("입찰공고 원본", "bids", r"(\d{8})\.json", "90일"),
    ("사전규격 원본", "prespec", r"(\d{8})\.json", "90일"),
    ("개찰결과 원본(매일)", "award", r"(\d{8})\.json", "90일"),
    ("낙찰 원본 · 용역(월별)", "awards/servc", r"(\d{6})\.json\.gz", "13개월"),
    ("낙찰 원본 · 물품(월별)", "awards/thng", r"(\d{6})\.json\.gz", "13개월"),
    ("낙찰 원본 · 공사(월별)", "awards/cnstwk", r"(\d{6})\.json\.gz", "13개월"),
    ("앱 공고 사본", "app_index", r"(\d{8})\.json", "14일"),
)


def data_status():
    """API 로 받아 저장해 둔 데이터 현황 + 통계 DB"""
    out = []
    for label, sub, pat, keep in SOURCES:
        d = os.path.join(bizone.data_dir(), sub)
        try:
            names = sorted(n for n in os.listdir(d) if re.fullmatch(pat, n))
        except OSError:
            names = []
        size = sum(os.path.getsize(os.path.join(d, n)) for n in names)
        last = max((os.path.getmtime(os.path.join(d, n)) for n in names), default=0)
        out.append({"label": label, "path": "data/" + sub, "keep": keep, "files": len(names),
                    "first": re.match(pat, names[0]).group(1) if names else "",
                    "last": re.match(pat, names[-1]).group(1) if names else "", "size": size,
                    "updated": datetime.datetime.fromtimestamp(last).strftime("%Y-%m-%d %H:%M") if last else ""})
    db = {"path": "data/award_stats.db", "ok": False}
    try:
        con = _connect()
        try:
            months, built = _meta(con)
            n, na, nc, amt = con.execute("SELECT COUNT(*), COUNT(DISTINCT agency), COUNT(DISTINCT bizno), SUM(amt) FROM aw").fetchone()
            kinds = con.execute("SELECT kind, COUNT(*) FROM aw GROUP BY kind").fetchall()
            allm = json.loads(dict(con.execute("SELECT k, v FROM meta").fetchall()).get("months") or "[]")
        finally:
            con.close()
        db.update(ok=True, rows=n, agencies=na, companies=nc, amount=amt or 0, built=built, months=allm,
                  kinds=dict(kinds), size=os.path.getsize(_path()))
    except (sqlite3.Error, OSError) as e:
        db["error"] = "%s: %s" % (type(e).__name__, e)
    return {"ok": True, "sources": out, "db": db}


def _like(q):
    """LIKE 패턴 (! 로 %·_ 그대로 찾기)"""
    return "%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def search(q, kind, limit=30):
    """관리자 검색 — kind: agency(기관 이름 일부) / company(업체 이름 일부·사업자번호) / title(공고명 일부 → 낙찰 목록)"""
    q = norm(q)[:60]
    if len(q) < 2:
        return {"ok": False, "error": "두 글자 이상 입력하세요."}
    con = _connect()
    try:
        if kind == "agency":
            rows = con.execute("SELECT agency, COUNT(*), SUM(amt) FROM aw WHERE agency LIKE ? ESCAPE '!' "
                               "GROUP BY agency ORDER BY 2 DESC LIMIT ?", (_like(q), limit)).fetchall()
            items = [{"key": a, "name": a, "n": n, "amount": s or 0} for a, n, s in rows]
        elif kind == "company":
            digits = _biz(q)
            rows = con.execute("SELECT bizno, MAX(winner), COUNT(*), SUM(amt) FROM aw WHERE winner LIKE ? ESCAPE '!' OR bizno = ? "
                               "GROUP BY bizno ORDER BY 3 DESC LIMIT ?", (_like(q), digits or "-", limit)).fetchall()
            items = [{"key": b, "bizno": b if b.isdigit() else "", "name": w, "n": n, "amount": s or 0} for b, w, n, s in rows]
        else:
            rows = con.execute("SELECT %s FROM aw WHERE title LIKE ? ESCAPE '!' ORDER BY opened DESC LIMIT ?" % COLS,
                               (_like(q), limit * 3)).fetchall()
            items = [{"opening": r[2], "cat": r[0], "title": r[3], "agency": r[4], "bizno": r[5] if r[5].isdigit() else "",
                      "winner": r[6], "amount": r[7] or None, "rate": _r(r[8], 3), "bidders": r[9]} for r in rows]
    finally:
        con.close()
    return {"ok": True, "kind": kind, "q": q, "items": items}
