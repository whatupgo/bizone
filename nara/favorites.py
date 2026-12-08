# -*- coding: utf-8 -*-
"""
앱 즐겨찾기 알림 (2026-12-09)

- 앱에서 즐겨찾기할 때 '알림 받기'를 고른 공고만 서버에 둠 — 사람(사업자번호 + 그 사람 연락처)마다 따로.
  data/app_favorites.json {사람키: {"bizno", "phone", "items": {공고 id: {title, kind, deadline, amount, added}},
                                   "moved": {예전 id: 새 id}, "notices": {새 id: 앱 공고 모양}}}
- 매시간·저녁 수집 뒤 check(): 그 공고들의 소식을 원본(data/bids|award, 오늘·어제)에서 찾음
    정정·취소 공고(같은 공고번호의 더 큰 차수) · 사전규격 → 본공고(입찰공고의 bfSpecRgstNo) · 개찰결과(낙찰정보)
  → 그 사람의 앱 기기로 바로 푸시 + data/app_fav_events.json 에 기록(같은 소식 한 번, 14일 보관)
- 정정·본공고는 즐겨찾기를 새 공고로 옮김(moved) — 앱은 다음 동기화 때 새 공고를 받아 즐겨찾기에 넣음
- 매일 메일(daily_mail)의 '★ 내 즐겨찾기 소식' 칸 = 아직 메일로 안 알린 소식 + 마감·의견마감 3일 이내 (mail_news)
- 마감 하루 전 알림은 앱이 직접(DeadlineReminders, 알림 켠 즐겨찾기만)
"""
import datetime
import json
import os
import re

import bizone

FILE = "app_favorites.json"
EV_FILE = "app_fav_events.json"
MAX_ITEMS = 200                 # 사람당 알림 받는 즐겨찾기
KEEP_DAYS = 14                  # 소식 기록 보관
MAIL_DAYS = 3                   # 메일에 넣는 소식: 아직 메일로 안 알린 것 중 최근 며칠
SOON_DAYS = 3                   # 메일 '곧 마감' — 남은 날 0~3
ID_RE = re.compile(r"^(b:[A-Za-z0-9]{1,40}-\d{1,3}|p:[A-Za-z0-9]{1,40}|r:[A-Za-z0-9\-]{1,80})$")
WEEK = "월화수목금토일"


def _p(name):
    return os.path.join(bizone.data_dir(), name)


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


def person_key(bizno, phone):
    return "%s-%s" % (_digits(bizno), _digits(phone))


def won(v):
    """3억 2천만원 · 4,500만원 · 950만원 · 30만원"""
    try:
        v = int(float(v or 0))
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    eok, man = divmod(v // 10000, 10000)
    if eok and man:
        return "%d억 %s만원" % (eok, ("%d천" % (man // 1000)) if man % 1000 == 0 else format(man, ","))
    if eok:
        return "%d억원" % eok
    return "%s만원" % format(man, ",") if man else "%s원" % format(v, ",")


def short_dt(s):
    """'2026-12-18 10:00' → '12.18(목)'"""
    try:
        d = datetime.datetime.strptime(str(s or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return ""
    return "%d.%d(%s)" % (d.month, d.day, WEEK[d.weekday()])


def _t(s):
    return str(s or "").strip()[:16]


# ======================================================================= 저장 (앱 API)
def _clean(x):
    """앱이 보낸 한 공고 → 저장 모양 또는 None"""
    if not isinstance(x, dict):
        return None
    nid = str(x.get("id") or "").strip()
    if not ID_RE.match(nid):
        return None
    dl = str(x.get("deadline") or "").strip()[:16]
    if dl and not re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}$", dl):
        dl = ""
    try:
        amt = max(0, int(x.get("amount") or 0))
    except (TypeError, ValueError):
        amt = 0
    return nid, {"title": re.sub(r"[\x00-\x1f\x7f]", "", str(x.get("title") or ""))[:200],
                 "kind": {"b": "bid", "p": "pre", "r": "result"}[nid[0]], "deadline": dl.replace("T", " "), "amount": amt}


def state(na, bizno, phone):
    """앱에 돌려줄 {ok, items: [id…], moved, notices}"""
    rec = na.jread(_p(FILE), {}).get(person_key(bizno, phone)) or {}
    return {"ok": True, "items": sorted((rec.get("items") or {}).keys()), "moved": rec.get("moved") or {},
            "notices": rec.get("notices") or {}}


def save(na, bizno, phone, items):
    """앱의 '알림 받는 즐겨찾기' 전체로 바꿈. 이미 옮긴(정정·본공고) 예전 id 는 새 id 로. (상태, 응답)"""
    if not isinstance(items, list) or len(items) > MAX_ITEMS * 2:
        return "400 Bad Request", {"ok": False, "error": "즐겨찾기 목록이 올바르지 않습니다."}
    key = person_key(bizno, phone)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    with na.locked():
        allf = na.jread(_p(FILE), {})
        rec = allf.get(key) or {"bizno": _digits(bizno), "phone": _digits(phone), "items": {}, "moved": {}, "notices": {}}
        old, moved = rec.get("items") or {}, rec.get("moved") or {}
        new = {}
        for x in items:
            c = _clean(x)
            if not c:
                continue
            nid, v = c
            while nid in moved and moved[nid] != nid:            # 정정이 여러 번이면 마지막 공고까지
                nid = moved[nid]
            if nid in new:
                continue
            prev = old.get(nid)
            if prev:                                             # 서버가 아는 내용(정정 뒤 마감·금액)이 더 새로움
                v = dict(prev, title=prev.get("title") or v["title"])
            else:
                v["added"] = now
            new[nid] = v
            if len(new) >= MAX_ITEMS:
                break
        rec["items"] = new
        live = set(new) | set(moved)
        rec["moved"] = {k: m for k, m in moved.items() if m in new or k in live}
        rec["notices"] = {k: n for k, n in (rec.get("notices") or {}).items() if k in new}
        rec["updated"] = now
        if new or rec["moved"]:
            allf[key] = rec
        else:
            allf.pop(key, None)
        na.jwrite(_p(FILE), allf)
    return "200 OK", state(na, bizno, phone)


def drop_person(na, bizno, phone=None):
    """회원 삭제·함께 쓰는 사람 뺄 때 (phone 없으면 그 회사 모두)"""
    with na.locked():
        allf = na.jread(_p(FILE), {})
        b = _digits(bizno)
        keys = [k for k in allf if k.split("-")[0] == b and (phone is None or k == person_key(b, phone))]
        for k in keys:
            allf.pop(k)
        if keys:
            na.jwrite(_p(FILE), allf)


# ======================================================================= 소식 찾기
def _raw(sub, days):
    out = []
    for d in days:
        raw = bizone.read_raw(sub, d.strftime("%Y%m%d"), None) or {}
        out += raw.get("items") or []
    return out


def _ord(s):
    try:
        return int(str(s or "0"))
    except ValueError:
        return 0


def _indexes(today):
    days = [today - datetime.timedelta(days=1), today]
    by_no, by_pre = {}, {}
    for it in _raw("bids", days):
        no = str(it.get("bidNtceNo") or "")
        if not no:
            continue
        if no not in by_no or _ord(it.get("bidNtceOrd")) >= _ord(by_no[no].get("bidNtceOrd")):
            by_no[no] = it
        pre = str(it.get("bfSpecRgstNo") or "").strip()
        if pre and "취소" not in str(it.get("ntceKindNm") or ""):
            if pre not in by_pre or str(it.get("bidNtceDt") or "") >= str(by_pre[pre].get("bidNtceDt") or ""):
                by_pre[pre] = it
    aw = {}
    for it in _raw("award", days):
        no = str(it.get("bidNtceNo") or "")
        if no and (str(it.get("bidwinnrNm") or "").strip() or no not in aw):
            aw[no] = it
    return by_no, by_pre, aw


def _bid_id(it):
    return "b:%s-%s" % (it.get("bidNtceNo", ""), it.get("bidNtceOrd") or "000")


def _bid_notice(it):
    """앱 공고 모양 (app_api.notices 와 같은 칸)"""
    import app_api
    return app_api.bid_item(it, [], "")


def _changes(old, it):
    """정정 전→후 문구 목록"""
    out = []
    dl = _t(it.get("bidClseDt"))
    if old.get("deadline") and dl and old["deadline"] != dl:
        out.append("마감 %s → %s" % (old["deadline"][5:].replace("-", "."), dl[5:].replace("-", ".")))
    amt = bizone.item_amount(it) or 0
    if old.get("amount") and amt and int(old["amount"]) != int(amt):
        out.append("금액 %s → %s" % (won(old["amount"]), won(amt)))
    return out


def _events_for(rec, by_no, by_pre, aw):
    """[(소식 키, 소식 dict, 옮김(old, new, notice) 또는 None)]"""
    out = []
    for nid, v in list((rec.get("items") or {}).items()):
        if nid.startswith("b:"):
            no, _, o = nid[2:].rpartition("-")
            it = by_no.get(no)
            if it and _ord(it.get("bidNtceOrd")) > _ord(o):
                new_id = _bid_id(it)
                cancel = "취소" in str(it.get("ntceKindNm") or "")
                diff = [] if cancel else _changes(v, it)
                title = str(it.get("bidNtceNm") or v.get("title") or "").strip()
                ev = {"type": "cancel" if cancel else "change", "id": new_id, "title": title,
                      "head": "찜한 공고가 취소됐어요" if cancel else "찜한 공고가 정정됐어요",
                      "text": " · ".join(diff) if diff else ("취소 공고가 올라왔어요" if cancel else "정정 공고가 올라왔어요 — 바뀐 내용을 원문에서 확인하세요"),
                      "reason": str(it.get("chgNtceRsn") or "").strip()[:120]}
                out.append(("chg:%s" % new_id, ev, (nid, new_id, _bid_notice(it))))
                continue
            a = aw.get(no)
            if a:
                win = str(a.get("bidwinnrNm") or "").strip()
                parts = []
                if win:
                    parts.append("낙찰 " + win)
                if won(a.get("sucsfbidAmt")):
                    parts.append(won(a.get("sucsfbidAmt")))
                try:
                    if float(a.get("sucsfbidRate") or 0):
                        parts.append("낙찰률 %.3f%%" % float(a.get("sucsfbidRate")))
                except ValueError:
                    pass
                if str(a.get("prtcptCnum") or "").strip().isdigit():
                    parts.append("%s곳 참가" % int(a.get("prtcptCnum")))
                ev = {"type": "result", "id": nid, "title": v.get("title") or str(a.get("bidNtceNm") or "").strip(),
                      "head": "찜한 공고의 개찰 결과가 나왔어요", "text": " · ".join(parts) or "개찰 결과를 확인하세요"}
                out.append(("res:%s" % no, ev, None))
        elif nid.startswith("p:"):
            it = by_pre.get(nid[2:])
            if it:
                new_id = _bid_id(it)
                bits = [x for x in ("마감 " + short_dt(it.get("bidClseDt")) if short_dt(it.get("bidClseDt")) else "",
                                    won(bizone.item_amount(it))) if x]
                ev = {"type": "main", "id": new_id, "title": str(it.get("bidNtceNm") or "").strip(),
                      "head": "찜한 사전규격이 본공고로 올라왔어요", "text": " · ".join(bits), "from": v.get("title", "")}
                out.append(("main:%s" % nid[2:], ev, (nid, new_id, _bid_notice(it))))
    return out


def check(na, today=None, now=None):
    """매시간·저녁 수집 뒤. 새 소식 기록 + 앱 푸시 → 결과 요약 dict"""
    today = today or datetime.date.today()
    now = now or datetime.datetime.now()
    res = {"people": 0, "events": 0, "sent": 0, "errors": []}
    if not na.jread(_p(FILE), {}):
        return res
    by_no, by_pre, aw = _indexes(today)
    stamp, day = now.strftime("%Y-%m-%d %H:%M"), today.strftime("%Y%m%d")
    fresh = []                                                   # [(사람키, 소식)]
    with na.locked():
        allf = na.jread(_p(FILE), {})
        evs = na.jread(_p(EV_FILE), {})
        cut = (today - datetime.timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
        evs = {k: [e for e in v if e.get("day", "") >= cut] for k, v in evs.items()}
        evs = {k: v for k, v in evs.items() if v}
        res["people"] = len(allf)
        for key, rec in allf.items():
            have = {e["k"] for e in evs.get(key, [])}
            for k, ev, mv in _events_for(rec, by_no, by_pre, aw):
                if mv:                                           # 즐겨찾기를 새 공고로 옮김 (알림 그대로)
                    old, new_id, notice = mv
                    v = rec["items"].pop(old, {})
                    it = notice
                    rec["items"][new_id] = dict(v, title=it.get("title") or v.get("title", ""), kind="bid",
                                                deadline=it.get("deadline") or "", amount=it.get("amount") or 0)
                    rec.setdefault("moved", {})[old] = new_id
                    for o, n in list(rec["moved"].items()):      # 예전 → 예전 → 새 를 바로 새로
                        if n == old:
                            rec["moved"][o] = new_id
                    rec.setdefault("notices", {}).pop(old, None)
                    rec["notices"][new_id] = notice
                if k in have:
                    continue
                e = dict(ev, k=k, day=day, at=stamp, mailed=False)
                evs.setdefault(key, []).append(e)
                have.add(k)
                fresh.append((key, e))
        na.jwrite(_p(FILE), allf)
        na.jwrite(_p(EV_FILE), evs)
    res["events"] = len(fresh)
    if fresh:
        _push(na, fresh, today, res)
    return res


def push_text(e):
    """(제목, 본문) — '🔔 찜한 사전규격이 본공고로 올라왔어요' / '○○ 용역 · 마감 12.18(목) · 3억 2천만원'"""
    body = e.get("title", "")
    if e.get("text"):
        body += " · " + e["text"]
    return "🔔 " + e.get("head", "즐겨찾기 소식"), body


def _push(na, fresh, today, res):
    import app_api
    import fcm
    if not fcm.configured():
        res["error"] = "앱 푸시 미설정"
        return
    by_key = {}
    for th, dev, rec in app_api._push_targets(na, today=today):
        u = app_api._user_of(rec, dev)
        if u:
            by_key.setdefault(person_key(rec.get("bizno"), u["phone"]), []).append((th, dev))
    allf = na.jread(_p(FILE), {})
    gone = []
    for key, e in fresh:
        for th, dev in by_key.get(key, []):
            title, body = push_text(e)
            data = {"type": "fav", "event": e["type"], "notice_id": e["id"]}
            n = ((allf.get(key) or {}).get("notices") or {}).get(e["id"])
            if n and len(json.dumps(n, ensure_ascii=False)) < 2500:   # 앱이 목록에 없는 새 공고도 바로 열도록
                data["notice"] = json.dumps(n, ensure_ascii=False)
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


# ======================================================================= 매일 메일
def _dleft(s, today):
    try:
        return (datetime.datetime.strptime(str(s or "")[:10], "%Y-%m-%d").date() - today).days
    except ValueError:
        return None


def mail_news(na, bizno, phone, today=None):
    """메일 '★ 내 즐겨찾기 소식' 줄 [{tag, title, text}] — 아직 메일로 안 알린 소식 + 마감 3일 이내"""
    today = today or datetime.date.today()
    key = person_key(bizno, phone)
    rec = na.jread(_p(FILE), {}).get(key) or {}
    cut = (today - datetime.timedelta(days=MAIL_DAYS)).strftime("%Y%m%d")
    out, seen = [], set()
    tags = {"change": "정정", "cancel": "취소", "main": "본공고", "result": "개찰결과"}
    for e in na.jread(_p(EV_FILE), {}).get(key, []):
        if e.get("mailed") or e.get("day", "") < cut:
            continue
        text = e.get("text", "")
        if e["type"] == "main" and e.get("from"):
            text = "사전규격 「%s」 → 본공고%s" % (e["from"], (" · " + text) if text else "")
        out.append({"tag": tags.get(e["type"], "소식"), "title": e.get("title", ""), "text": text, "k": e["k"]})
        seen.add(e.get("id"))
    soon = []
    for nid, v in (rec.get("items") or {}).items():
        if nid in seen or v.get("kind") == "result":
            continue
        d = _dleft(v.get("deadline"), today)
        if d is None or not 0 <= d <= SOON_DAYS:
            continue
        what = "의견 등록 마감" if v.get("kind") == "pre" else "입찰 마감"
        soon.append((d, {"tag": "D-DAY" if d == 0 else "D-%d" % d, "title": v.get("title", ""),
                         "text": "%s %s %s" % (what, short_dt(v["deadline"]), v["deadline"][11:16])}))
    out += [x for _, x in sorted(soon, key=lambda s: s[0])]
    return out


def mark_mailed(na, bizno, phone, keys):
    if not keys:
        return
    key = person_key(bizno, phone)
    with na.locked():
        evs = na.jread(_p(EV_FILE), {})
        for e in evs.get(key, []):
            if e.get("k") in keys:
                e["mailed"] = True
        na.jwrite(_p(EV_FILE), evs)


# ======================================================================= 관리자
def stats(na, today=None):
    """관리자 '📱 앱 푸시' — 즐겨찾기 알림 현황"""
    today = today or datetime.date.today()
    allf = na.jread(_p(FILE), {})
    evs = na.jread(_p(EV_FILE), {})
    cut = (today - datetime.timedelta(days=7)).strftime("%Y%m%d")
    kinds, types, comp = {"bid": 0, "pre": 0, "result": 0}, {}, {}
    for key, rec in allf.items():
        items = rec.get("items") or {}
        for v in items.values():
            kinds[v.get("kind", "bid")] = kinds.get(v.get("kind", "bid"), 0) + 1
        c = comp.setdefault(rec.get("bizno") or key.split("-")[0], {"people": 0, "items": 0})
        c["people"] += 1
        c["items"] += len(items)
    for v in evs.values():
        for e in v:
            if e.get("day", "") >= cut:
                types[e["type"]] = types.get(e["type"], 0) + 1
    names = {}
    for bz in comp:
        m = bizone.find_member(bz)
        names[bz] = (m or {}).get("name", "") if m else ""
        comp[bz]["code"] = (m or {}).get("code", "")
    top = sorted(({"bizno": bz, "name": names.get(bz, ""), **c} for bz, c in comp.items()),
                 key=lambda x: -x["items"])[:20]
    return {"people": len(allf), "companies": len(comp), "items": sum(kinds.values()), "kinds": kinds,
            "week": types, "top": top}
