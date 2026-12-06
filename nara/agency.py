# -*- coding: utf-8 -*-
"""
발주기관(수요기관) 통계 — 앱 '기관 통계' 화면(GET api/app/agency?name=) + 연간 리포트 '주요 발주기관' 시트

- 낙찰 경향·주요 낙찰업체·월별 발주 규모: report.py 가 모아 둔 낙찰 원본 data/awards/<구분>/YYYYMM.json.gz (최대 13개월)
  → 기관별로 줄인 집계를 data/agency_stats.json.gz 에 저장 (원본 파일의 수정 시각·크기가 바뀌면 다시 만듦)
  + 프로세스 메모리에도 들고 있음 (요청마다 다시 읽지 않게)
- 최근 입찰공고: 앱 공고 사본(app_api._day_index, 최근 MAX_DAYS 일)에서 수요기관·공고기관 이름이 같은 공고
- 기관 이름은 공백만 정리해서 정확히 같은 이름끼리 (나라장터 수요기관명 그대로)
"""
import datetime
import gzip
import json
import os
import re
import secrets

import bizone
import report

KIND_DIRS = (("용역", "servc"), ("물품", "thng"), ("공사", "cnstwk"))
TOP_WINNERS = 10
RECENT_AWARDS = 5                 # 기관 9천여 곳 × 이만큼 저장 → 작게
RECENT_BIDS = 20
SOLO_MAX = 1                      # 참가업체 1곳 이하 = 단독 응찰
VERSION = 2
_CACHE = {}


def norm(name):
    return " ".join(str(name or "").split())


def _path():
    return os.path.join(bizone.data_dir(), "agency_stats.json.gz")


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
    return [VERSION] + [[os.path.basename(p), k, int(os.path.getmtime(p)), os.path.getsize(p)] for k, p in srcs]


def _f(v):
    try:
        x = float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return x if x > 0 else None


def _ymd(s):
    return re.sub(r"\D", "", str(s or ""))[:8]


def build(srcs=None):
    """낙찰 원본 → {sig, built, months:[YYYYMM], agencies:{이름: 집계}}
    집계 = {n, amt, months:{YYYYMM:[건수, 금액]}, kinds:{구분:[건수, 금액]}, rates:[...], bsum, bn, solo,
            win:{사업자번호 또는 이름: [이름, 건수, 금액, 낙찰률 합, 낙찰률 수]}, recent:[최근 낙찰 RECENT_AWARDS 건]}"""
    srcs = _sources() if srcs is None else srcs
    ag, months = {}, set()
    for kind, p in srcs:
        try:
            with gzip.open(bizone._fs(p), "rt", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        ym = os.path.basename(p)[:6]
        months.add(ym)
        for day, items in (data.get("days") or {}).items():
            for it in items:
                name = norm(it.get("dminsttNm"))
                if not name:
                    continue
                a = ag.get(name)
                if a is None:
                    a = ag[name] = {"n": 0, "amt": 0, "months": {}, "kinds": {}, "rates": [], "bsum": 0, "bn": 0,
                                    "solo": 0, "win": {}, "recent": []}
                amt = int(_f(it.get("sucsfbidAmt")) or 0)
                rate = _f(it.get("sucsfbidRate"))
                bidders = _f(it.get("prtcptCnum"))
                m = (_ymd(it.get("rlOpengDt")) or day)[:6] or ym
                a["n"] += 1
                a["amt"] += amt
                mm = a["months"].setdefault(m, [0, 0])
                mm[0] += 1
                mm[1] += amt
                kk = a["kinds"].setdefault(kind, [0, 0])
                kk[0] += 1
                kk[1] += amt
                if rate is not None:
                    a["rates"].append(round(rate, 3))
                if bidders is not None:
                    a["bsum"] += int(bidders)
                    a["bn"] += 1
                    if bidders <= SOLO_MAX:
                        a["solo"] += 1
                wname = norm(it.get("bidwinnrNm"))
                wkey = re.sub(r"\D", "", str(it.get("bidwinnrBizno", ""))) or wname
                if wkey:
                    w = a["win"].setdefault(wkey, [wname, 0, 0, 0.0, 0])
                    w[1] += 1
                    w[2] += amt
                    if rate is not None:
                        w[3] += rate
                        w[4] += 1
                # 최근 낙찰 = [개찰일시, 구분, 공고명, 낙찰업체, 금액, 낙찰률, 참가업체] (저장 크기 줄이려 목록으로)
                a["recent"].append([str(it.get("rlOpengDt", ""))[:16], kind, norm(it.get("bidNtceNm"))[:80], wname[:40],
                                    amt or None, round(rate, 3) if rate else None, int(bidders) if bidders else None])
                if len(a["recent"]) > RECENT_AWARDS * 3:          # 메모리 아끼기: 가끔 잘라 둠
                    a["recent"].sort(key=lambda x: x[0], reverse=True)
                    del a["recent"][RECENT_AWARDS:]
    for a in ag.values():
        a["recent"].sort(key=lambda x: x[0], reverse=True)
        del a["recent"][RECENT_AWARDS:]
        if len(a["win"]) > TOP_WINNERS:                           # 상위 업체만 남김
            keep = sorted(a["win"].items(), key=lambda kv: (-kv[1][1], -kv[1][2]))[:TOP_WINNERS]
            a["win"] = dict(keep)
    return {"sig": _sig(srcs), "built": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "months": sorted(months), "agencies": ag}


def load():
    """집계 (원본이 바뀌었으면 다시 만들어 저장). 원본이 없으면 빈 집계"""
    srcs = _sources()
    sig = _sig(srcs)
    c = _CACHE.get("idx")
    if c and c["sig"] == sig:
        return c
    p = _path()
    try:
        with gzip.open(bizone._fs(p), "rt", encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = None
    if not c or c.get("sig") != sig:
        c = build(srcs)
        c["sig"] = sig                                             # json 저장 뒤 list 비교가 맞게
        tmp = "%s.%s.tmp" % (p, secrets.token_hex(4))
        try:
            with gzip.open(bizone._fs(tmp), "wt", encoding="utf-8") as f:
                json.dump(c, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(bizone._fs(tmp), bizone._fs(p))
            report._own(p, bizone.data_dir())
        except OSError:
            try:
                os.remove(bizone._fs(tmp))
            except OSError:
                pass
        c = json.loads(json.dumps(c, ensure_ascii=False))          # 저장본과 같은 모양(튜플→리스트)
    _CACHE["idx"] = c
    return c


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _r(x, nd=2):
    return None if x is None else round(x, nd)


def summary(a, months):
    """기관 집계 하나 → 화면용 숫자"""
    rates = a.get("rates") or []
    bins = []
    for lo, hi, label in report.RATE_BINS:
        bins.append({"label": label, "n": sum(1 for x in rates if lo <= x < hi)})
    winners = sorted(a.get("win", {}).values(), key=lambda w: (-w[1], -w[2]))[:TOP_WINNERS]
    return {
        "count": a["n"], "amount": a["amt"],
        "months": [{"ym": m, "n": a["months"].get(m, [0, 0])[0], "amount": a["months"].get(m, [0, 0])[1]} for m in months],
        "kinds": [{"cat": k, "n": a["kinds"][k][0], "amount": a["kinds"][k][1]} for k, _ in KIND_DIRS if k in a["kinds"]],
        "rateAvg": _r(sum(rates) / len(rates) if rates else None, 3), "rateMed": _r(_median(rates), 3), "rateBins": bins,
        "biddersAvg": _r(a["bsum"] / a["bn"] if a.get("bn") else None, 1),
        "solo": a.get("solo", 0), "soloPct": _r(a["solo"] * 100.0 / a["bn"] if a.get("bn") else None, 1),
        "winners": [{"name": w[0], "n": w[1], "amount": w[2], "rate": _r(w[3] / w[4] if w[4] else None, 3)} for w in winners],
        "recent": [{"opening": x[0], "cat": x[1], "title": x[2], "winner": x[3], "amount": x[4], "rate": x[5], "bidders": x[6]}
                   for x in a.get("recent", [])],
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
    """앱 응답. results=False(무료 요금제) 면 낙찰 경향·낙찰업체·최근 낙찰은 빼고 locked=True"""
    name = norm(name)[:80]
    idx = load()
    a = idx["agencies"].get(name)
    months = idx["months"][-report.TREND_MONTHS - 1:] if idx["months"] else []
    bids, bn, bamt, bdays = recent_bids(name, today=today)
    out = {"ok": True, "name": name, "found": bool(a or bn), "months": months, "built": idx.get("built", ""),
           "bids": {"days": bdays, "count": bn, "amount": bamt, "items": bids}, "locked": not results}
    if a:
        s = summary(a, months)
        out["scale"] = {"count": s["count"], "amount": s["amount"], "months": s["months"], "kinds": s["kinds"],
                        "from": months[0] if months else "", "to": months[-1] if months else ""}
        if results:
            out["award"] = {k: s[k] for k in ("rateAvg", "rateMed", "rateBins", "biddersAvg", "solo", "soloPct")}
            out["winners"] = s["winners"]
            out["recentAwards"] = s["recent"]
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
