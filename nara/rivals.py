# -*- coding: utf-8 -*-
"""
경쟁사 낙찰 알림 (2026-12-10) — 월간·연간 요금제

- 회사(사업자번호)마다 경쟁사 목록 — 함께 쓰는 사람도 같은 목록. 월간 5곳·연간 20곳(MAX), 무료는 잠금(소개만)
  data/app_rivals.json {회원 사업자번호: {"items": {경쟁사키: {name, bizno, added, by}}, "updated"}}
  경쟁사키 = 사업자번호(숫자) — 사업자번호 없는 낙찰(일부 LH·국방)은 "~" + 업체 이름(history.aw 와 같은 규칙)
- 매시간·저녁 수집 뒤 check(): 오늘·어제 낙찰(앱 사본 app_index 의 awards, LH·방위사업청 포함)에서 경쟁사 낙찰을 찾아
  data/app_rival_events.json {회원 사업자번호: [소식]} 에 기록(같은 낙찰 한 번, 30일 보관) + 그 회사 앱 기기로 푸시(data type=rival)
  그 경쟁사가 그 기관에서 처음 딴 낙찰이면 first=True ('처음 낙찰한 기관')
- 앱 '🏆 경쟁사' 목록(state): 수집 이력 DB(aw, 최근 30일) + 앱 사본(최근 며칠, DB 에 아직 없는 오늘 낙찰·LH·국방)
- 매일 메일 '🏆 경쟁사 낙찰' 칸(mail_news: 아직 메일로 안 알린 소식) · 엑셀 '경쟁사 낙찰' 시트(sheet_items: 최근 7일)
- 한계: 낙찰 결과에는 최종 낙찰자만 있어 '참가했다가 떨어진 것'은 모름. LH 는 '개찰 1순위·심사 전'
"""
import datetime
import json
import os
import re

import bizone

FILE = "app_rivals.json"
EV_FILE = "app_rival_events.json"
MAX = {"월간": 5, "연간": 20}           # 요금제별 경쟁사 수 (무료 0 = 잠금)
KEEP_DAYS = 30                          # 소식 기록 보관
LIST_DAYS = 30                          # 앱 목록 기간
LIST_MAX = 150
MAIL_DAYS = 3                           # 메일: 아직 안 알린 소식 중 최근 며칠
SHEET_DAYS = 7                          # 엑셀 시트: 최근 7일
STATS_MONTHS = 12                       # 경쟁사 카드·검색·추천의 실적 기간
SUGGEST_N = 5
RANK1 = " (개찰 1순위·심사 전)"        # others.RANK1 — LH·방위사업청 확정 전 1순위


def _p(name):
    return os.path.join(bizone.data_dir(), name)


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


def clean_name(n):
    return " ".join(str(n or "").replace(RANK1, "").split())[:60]


def rival_key(bizno, name):
    """사업자번호(10자리 이상) 또는 '~이름' — 없으면 ''"""
    b = _digits(bizno)
    if len(b) >= 10:
        return b[:13]
    n = clean_name(name)
    return "~" + n if n else ""


def max_for(rec):
    """이 회원이 등록할 수 있는 경쟁사 수 (무료·체험 = 0)"""
    m = bizone.plan_limit(bizone._member(rec, 0))
    if not m.get("results"):
        return 0
    return MAX.get(str(rec.get("plan") or "").strip(), MAX["월간"])


def _fmt_biz(b):
    return "%s-%s-%s" % (b[:3], b[3:5], b[5:]) if len(b) == 10 and b.isdigit() else ""


# ======================================================================= 수집 이력 DB (history.aw)
def _connect():
    import history
    return history.connect(("aw",))


def _since(con, months):
    import history
    ms = history.months(con)
    return ms[-months:][0] if ms else ""


def _like(q):
    import agency
    return agency._like(q)


def _company_cards(con, keys, since):
    """{키: {n, amount, last, agencies[2]}} — 최근 STATS_MONTHS 실적"""
    out = {}
    for k in keys:
        n, amt, last = con.execute("SELECT COUNT(*), SUM(amt), MAX(opened) FROM aw WHERE bizno=? AND ym>=?", (k, since)).fetchone()
        ags = con.execute("SELECT agency, COUNT(*) FROM aw WHERE bizno=? AND ym>=? AND agency!='' GROUP BY agency ORDER BY 2 DESC, SUM(amt) DESC LIMIT 2",
                          (k, since)).fetchall()
        out[k] = {"n": n or 0, "amount": amt or 0, "last": (last or "")[:10], "agencies": [a for a, _ in ags]}
    return out


def search(q, mine="", limit=12):
    """업체 이름 일부·사업자번호 → 낙찰 실적 있는 업체 (실적 많은 순)"""
    import agency
    q = agency.norm(q)[:60]
    if len(q) < 2:
        return {"ok": False, "error": "회사 이름 두 글자 이상이나 사업자등록번호를 넣어 주세요."}
    digits = _digits(q)
    con = _connect()
    try:
        since = _since(con, STATS_MONTHS)
        rows = con.execute("SELECT bizno, MAX(winner), COUNT(*), SUM(amt) FROM aw WHERE (winner LIKE ? ESCAPE '!' OR bizno = ?) "
                           "GROUP BY bizno ORDER BY 3 DESC LIMIT ?", (_like(q), digits or "-", limit + 1)).fetchall()
        rows = [r for r in rows if r[0] != mine][:limit]
        cards = _company_cards(con, [r[0] for r in rows], since)
    finally:
        con.close()
    return {"ok": True, "q": q, "items": [dict(cards[b], key=b, bizno=_fmt_biz(b), name=clean_name(w), total=n) for b, w, n, s in rows]}


def suggest(rec, have=(), n=SUGGEST_N):
    """'내 관심 키워드 공고를 자주 따는 회사' — 최근 12개월 낙찰 중 회원 조건(구분·포함·제외)에 맞는 공고의 낙찰업체"""
    m = bizone._member(rec, 0)
    if m.get("error"):
        return []
    mine = _digits(rec.get("bizno"))
    kinds = [k for k in (m.get("kinds") or []) if k]
    con = _connect()
    try:
        since = _since(con, STATS_MONTHS)
        sql = "SELECT bizno, winner, title, amt, kind FROM aw WHERE ym>=? AND bizno!=? AND bizno!=''"
        args = [since, mine]
        if kinds:
            sql += " AND kind IN (%s)" % ",".join("?" * len(kinds))
            args += kinds
        words = [] if m.get("all") else [w for w in (m.get("include") or []) if w and w != "*"][:30]
        if words:
            sql += " AND (%s)" % " OR ".join(["REPLACE(title,' ','') LIKE ? ESCAPE '!'"] * len(words))
            args += [_like(re.sub(r"\s+", "", w)) for w in words]
        agg = {}
        for b, w, title, amt, kind in con.execute(sql, args):
            if b in have or bizone.match(dict(m, amount=None), {"bidNtceNm": title, "_구분": kind}, "bidNtceNm") is None:
                continue
            a = agg.setdefault(b, {"key": b, "name": clean_name(w), "hits": 0, "hitAmount": 0})
            a["hits"] += 1
            a["hitAmount"] += amt or 0
        top = sorted(agg.values(), key=lambda a: (-a["hits"], -a["hitAmount"]))[:n]
        cards = _company_cards(con, [a["key"] for a in top], since)
    finally:
        con.close()
    return [dict(cards[a["key"]], bizno=_fmt_biz(a["key"]), **a) for a in top]


def _first_at(con, key, agency_name, opened):
    """이 경쟁사가 이 기관에서 이번보다 먼저 딴 낙찰이 없으면 True"""
    if not agency_name:
        return False
    n = con.execute("SELECT COUNT(*) FROM aw WHERE bizno=? AND agency=? AND opened<?", (key, agency_name, opened or "9")).fetchone()[0]
    return n == 0


# ======================================================================= 저장 (앱 API)
def _rec_of(na, bizno):
    return (na.jread(_p(FILE), {}).get(_digits(bizno)) or {}).get("items") or {}


def state(na, rec, today=None):
    """앱 '경쟁사 알림' 화면 + '🏆 경쟁사' 목록"""
    mx = max_for(rec)
    out = {"ok": True, "max": mx, "locked": mx == 0, "items": [], "wins": [], "annualMax": MAX["연간"], "monthlyMax": MAX["월간"]}
    if not mx:
        import app_api
        out["renew"] = app_api.RENEW_URL
        return out
    items = _rec_of(na, rec.get("bizno"))
    if items:
        con = _connect()
        try:
            cards = _company_cards(con, [k for k in items if not k.startswith("~")], _since(con, STATS_MONTHS))
        finally:
            con.close()
        out["items"] = sorted([dict(cards.get(k) or {"n": 0, "amount": 0, "last": "", "agencies": []}, key=k,
                                    name=v.get("name", ""), bizno=_fmt_biz(k), added=v.get("added", ""))
                               for k, v in items.items()], key=lambda x: x.get("added", ""))
        out["wins"] = wins(set(items), today)
    return out


def add(na, rec, key, name, by=""):
    """(상태, 응답)"""
    mx = max_for(rec)
    if not mx:
        import app_api
        return "403 Forbidden", {"ok": False, "locked": True, "renew": app_api.RENEW_URL,
                                 "error": "경쟁사 낙찰 알림은 월간·연간 요금제에서 쓸 수 있어요."}
    key = str(key or "").strip()
    if key.startswith("~"):
        key = rival_key("", key[1:])
    else:
        key = rival_key(key, name)
    if not key:
        return "400 Bad Request", {"ok": False, "error": "업체를 골라 주세요."}
    if key == _digits(rec.get("bizno")):
        return "400 Bad Request", {"ok": False, "error": "우리 회사는 경쟁사로 넣을 수 없어요. 설정 '우리 회사 낙찰 현황'에서 볼 수 있어요."}
    name = clean_name(name) or key.lstrip("~")
    if not key.startswith("~"):                     # 낙찰 실적에 있는 이름을 씀
        con = _connect()
        try:
            row = con.execute("SELECT winner FROM aw WHERE bizno=? ORDER BY opened DESC LIMIT 1", (key,)).fetchone()
        finally:
            con.close()
        if row:
            name = clean_name(row[0]) or name
    b = _digits(rec.get("bizno"))
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    with na.locked():
        allr = na.jread(_p(FILE), {})
        r = allr.get(b) or {"items": {}}
        items = r.get("items") or {}
        if key not in items:
            if len(items) >= mx:
                return "400 Bad Request", {"ok": False, "error": "경쟁사는 %d곳까지 등록할 수 있어요%s." % (
                    mx, " (연간 요금제는 %d곳)" % MAX["연간"] if mx < MAX["연간"] else "")}
            items[key] = {"name": name, "added": now, "by": by}
        r["items"], r["updated"] = items, now
        allr[b] = r
        na.jwrite(_p(FILE), allr)
    return "200 OK", state(na, rec)


def remove(na, rec, key):
    b = _digits(rec.get("bizno"))
    with na.locked():
        allr = na.jread(_p(FILE), {})
        r = allr.get(b) or {}
        if (r.get("items") or {}).pop(str(key or ""), None) is not None:
            if r["items"]:
                allr[b] = r
            else:
                allr.pop(b, None)
            na.jwrite(_p(FILE), allr)
    return "200 OK", state(na, rec)


def drop_company(na, bizno):
    """회원 삭제 때"""
    b = _digits(bizno)
    with na.locked():
        for f in (FILE, EV_FILE):
            d = na.jread(_p(f), {})
            if d.pop(b, None) is not None:
                na.jwrite(_p(f), d)


# ======================================================================= 낙찰 찾기
def _fresh(days, today):
    """앱 사본(app_index)의 최근 days 일 낙찰 원본 줄 [(it, 받은 시각)]"""
    import app_api
    out = []
    for day in app_api._days(days, today):
        idx = app_api._day_index(day)
        for it in (idx or {}).get("awards", []):
            out.append((it, it.get("_got") or idx.get("received", "")))
    return out


def _item_key(it):
    return rival_key(it.get("bidwinnrBizno"), it.get("bidwinnrNm"))


def wins(keys, today=None, days=LIST_DAYS):
    """경쟁사들의 최근 낙찰 → 앱 개찰결과 모양 [최근 개찰 먼저]"""
    import app_api
    if not keys:
        return []
    today = today or datetime.date.today()
    out, seen = [], set()
    for it, got in _fresh(app_api.MAX_DAYS, today):
        if _item_key(it) in keys:
            n = app_api.result_item(it, [], got)
            no = "%s-%s" % (it.get("bidNtceNo", ""), it.get("bidNtceOrd", ""))
            if n["id"] in seen or no in seen:
                continue
            seen.update((n["id"], no))
            out.append(n)
    since = (today - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
    con = _connect()
    try:
        ks = sorted(k for k in keys if not k.startswith("~"))
        rows = con.execute("SELECT kind, opened, title, agency, bizno, winner, amt, rate, bidders, no FROM aw WHERE bizno IN (%s) AND opened>=? "
                           "ORDER BY opened DESC LIMIT ?" % ",".join("?" * len(ks)), ks + [since, LIST_MAX]).fetchall() if ks else []
    finally:
        con.close()
    for kind, opened, title, ag, b, w, amt, rate, bidders, no in rows:
        if no in seen:
            continue
        seen.add(no)
        num, src = bizone.shown_no(no)
        pno, _, pord = no.partition("-")
        out.append({"id": "r:%s-db" % no, "kind": "result", "cat": kind, "title": title, "agency": ag, "demand": ag,
                    "no": num, "source": src or "나라장터", "amount": amt or None, "rate": rate, "winner": w,
                    "winnerBizno": b if b.isdigit() else "", "bidders": bidders, "method": "", "deadline": "",
                    "opening": opened, "posted": opened, "keywords": [], "received": opened,
                    "url": app_api.bid_link(pno, pord) if (src or "나라장터") == "나라장터" else app_api.G2B})
    out.sort(key=lambda x: (x.get("opening") or "", x["id"]), reverse=True)
    return out[:LIST_MAX]


def check(na, today=None, now=None):
    """매시간·저녁 수집 뒤: 새 경쟁사 낙찰 기록 + 앱 푸시 → 결과 요약"""
    import app_api
    today = today or datetime.date.today()
    now = now or datetime.datetime.now()
    res = {"companies": 0, "events": 0, "sent": 0, "errors": []}
    allr = na.jread(_p(FILE), {})
    if not allr:
        return res
    fresh_items = _fresh(2, today)
    if not fresh_items:
        return res
    stamp, day = now.strftime("%Y-%m-%d %H:%M"), today.strftime("%Y%m%d")
    new = []                                                    # [(회원 사업자번호, 소식)]
    con = _connect()
    try:
        with na.locked():
            evs = na.jread(_p(EV_FILE), {})
            cut = (today - datetime.timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
            evs = {k: [e for e in v if e.get("day", "") >= cut] for k, v in evs.items()}
            evs = {k: v for k, v in evs.items() if v}
            for b, r in allr.items():
                items = r.get("items") or {}
                rec = bizone.find_member(b)
                if not items or not rec or bizone.member_block(rec, today) or not max_for(rec):
                    continue
                res["companies"] += 1
                have = {e["k"] for e in evs.get(b, [])}
                for it, got in fresh_items:
                    key = _item_key(it)
                    if key not in items:
                        continue
                    n = app_api.result_item(it, [], got)
                    k = "rv:" + n["id"]
                    if k in have:
                        continue
                    have.add(k)
                    e = {"k": k, "day": day, "at": stamp, "key": key, "rival": items[key].get("name") or clean_name(it.get("bidwinnrNm")),
                         "title": n["title"], "agency": n["demand"] or n["agency"], "amount": n["amount"], "rate": n["rate"],
                         "bidders": n["bidders"], "opened": n["opening"], "id": n["id"], "rank1": RANK1 in str(it.get("bidwinnrNm") or ""),
                         "first": not key.startswith("~") and _first_at(con, key, n["demand"] or n["agency"], n["opening"]),
                         "mailed": False}
                    evs.setdefault(b, []).append(e)
                    new.append((b, dict(e, _notice=n)))
            na.jwrite(_p(EV_FILE), evs)
    finally:
        con.close()
    res["events"] = len(new)
    if new:
        _push(na, new, today, res)
    return res


def _pct(v):
    try:
        return ("%.3f" % float(v)).rstrip("0").rstrip(".") + "%"
    except (TypeError, ValueError):
        return ""


def describe(e):
    """'3억 2,400만원 · 낙찰률 87.9% · 8개사 참가 · 처음 낙찰한 기관'"""
    import favorites
    parts = [favorites.won(e.get("amount"))]
    if e.get("rate"):
        parts.append("낙찰률 " + _pct(e["rate"]))
    if e.get("bidders"):
        parts.append("%s개사 참가" % e["bidders"])
    if e.get("rank1"):
        parts.append("개찰 1순위·심사 전")
    if e.get("first"):
        parts.append("처음 낙찰한 기관")
    return " · ".join(p for p in parts if p)


def push_text(e):
    return "🏆 경쟁사 낙찰 · %s" % e.get("rival", ""), "%s — %s" % (e.get("title", ""), describe(e))


def _push(na, new, today, res):
    import app_api
    import fcm
    if not fcm.configured():
        res["error"] = "앱 푸시 미설정"
        return
    by_b = {}
    for th, dev, rec in app_api._push_targets(na, today=today):
        by_b.setdefault(_digits(rec.get("bizno")), []).append((th, dev))
    gone = []
    for b, e in new:
        title, body = push_text(e)
        data = {"type": "rival", "notice_id": e["id"]}
        n = e.get("_notice")
        if n and len(json.dumps(n, ensure_ascii=False)) < 2500:
            data["notice"] = json.dumps(n, ensure_ascii=False)
        for th, dev in by_b.get(b, []):
            try:
                r = fcm.send(dev["fcm"], title, body, data)
            except fcm.FcmError as ex:
                res["errors"].append(str(ex)[:120])
                if len(res["errors"]) >= 3:
                    break
                continue
            if r == "gone":
                gone.append(th)
            else:
                res["sent"] += 1
        if len(res["errors"]) >= 3:
            break
    app_api._drop_tokens(na, gone)


# ======================================================================= 매일 메일 · 엑셀
def mail_news(na, bizno, today=None):
    """메일 '🏆 경쟁사 낙찰' 줄 — 아직 메일로 안 알린 소식 (최근 MAIL_DAYS 일, 최근 개찰 먼저)"""
    today = today or datetime.date.today()
    cut = (today - datetime.timedelta(days=MAIL_DAYS)).strftime("%Y%m%d")
    evs = na.jread(_p(EV_FILE), {}).get(_digits(bizno), [])
    out = [dict(e, text=describe(e)) for e in evs if not e.get("mailed") and e.get("day", "") >= cut]
    return sorted(out, key=lambda e: e.get("opened") or "", reverse=True)


def mark_mailed(na, bizno, keys):
    if not keys:
        return
    with na.locked():
        evs = na.jread(_p(EV_FILE), {})
        for e in evs.get(_digits(bizno), []):
            if e.get("k") in keys:
                e["mailed"] = True
        na.jwrite(_p(EV_FILE), evs)


def sheet_items(bizno, today=None):
    """엑셀 '경쟁사 낙찰' 시트 — 최근 SHEET_DAYS 일 소식 (잠금 없이 읽기만)"""
    today = today or datetime.date.today()
    cut = (today - datetime.timedelta(days=SHEET_DAYS)).strftime("%Y%m%d")
    evs = bizone._jread(_p(EV_FILE), {}).get(_digits(bizno), [])
    return sorted([e for e in evs if e.get("day", "") >= cut], key=lambda e: e.get("opened") or "", reverse=True)


# ======================================================================= 관리자
def stats(na):
    allr = na.jread(_p(FILE), {})
    evs = na.jread(_p(EV_FILE), {})
    return {"companies": len(allr), "rivals": sum(len(r.get("items") or {}) for r in allr.values()),
            "events": sum(len(v) for v in evs.values())}
