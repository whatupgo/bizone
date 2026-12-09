# -*- coding: utf-8 -*-
"""
앱 즐겨찾기 알림 (2026-12-09)

- 앱에서 즐겨찾기할 때 '알림 받기'를 고른 공고만 서버에 둠 — 사람(사업자번호 + 그 사람 연락처)마다 따로.
  data/app_favorites.json {사람키: {"bizno", "phone", "items": {공고 id: {title, kind, deadline, amount, added}},
                                   "moved": {예전 id: 새 id}, "notices": {새 id: 앱 공고 모양}}}
- 매시간·저녁 수집 뒤 check(): 그 공고들의 소식을 원본(data/bids|award, 오늘·어제)에서 찾음
    정정·취소 공고(같은 공고번호의 더 큰 차수) · 사전규격 → 본공고(입찰공고의 bfSpecRgstNo) · 개찰결과(낙찰정보)
  → 그 사람의 앱 기기로 바로 푸시 + data/app_fav_events.json 에 기록(같은 소식 한 번, 14일 보관)
    개찰결과 즐겨찾기는 '같은 기관 + 공고명이 비슷한' 새 입찰공고·사전규격(SIMILAR_DAYS 동안 지켜봄) — 즐겨찾기는 그대로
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
SIMILAR_DAYS = 365              # 개찰결과 즐겨찾기: 찜한 날부터 이만큼 비슷한 새 공고를 지켜봄
SIMILAR_MIN = 0.5               # 공고명 글자쌍 겹침 비율 (메일 '지난번 비슷한 사업'과 같은 기준)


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
    v = {"title": re.sub(r"[\x00-\x1f\x7f]", "", str(x.get("title") or ""))[:200],
         "kind": {"b": "bid", "p": "pre", "r": "result"}[nid[0]], "deadline": dl.replace("T", " "), "amount": amt}
    for k in ("agency", "demand"):                               # 개찰결과 '비슷한 공고' 찾기용 기관 이름
        a = _norm(re.sub(r"[\x00-\x1f\x7f]", "", str(x.get(k) or "")))[:100]
        if a:
            v[k] = a
    return nid, v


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
                v = dict(v, **{k: x for k, x in prev.items() if x or k not in v})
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


def _fresh(today):
    """오늘·어제 원본의 새 입찰공고(취소 빼고 공고번호마다 최신 차수)·사전규격 → [(id, 이름들, 공고명, 앱 공고 모양 만들기)]"""
    import app_api
    days = [today - datetime.timedelta(days=1), today]
    out, seen = {}, set()
    for it in _raw("bids", days):
        no = str(it.get("bidNtceNo") or "")
        if not no or "취소" in str(it.get("ntceKindNm") or ""):
            continue
        if no not in out or _ord(it.get("bidNtceOrd")) >= _ord(out[no][4].get("bidNtceOrd")):
            out[no] = (_bid_id(it), {_norm(it.get("ntceInsttNm")), _norm(it.get("dminsttNm"))} - {""},
                       _norm(it.get("bidNtceNm")), "bid", it)
    res = [(i, names, t, (lambda it=it: app_api.bid_item(it, [], "")), no) for no, (i, names, t, _, it) in out.items()]
    for it in _raw("prespec", days):
        no = str(it.get("bfSpecRgstNo") or "")
        if not no or no in seen:
            continue
        seen.add(no)
        res.append(("p:" + no, {_norm(it.get("orderInsttNm")), _norm(it.get("rlDminsttNm"))} - {""},
                    _norm(it.get("prdctClsfcNoNm")), (lambda it=it: app_api.pre_item(it, [], "")), no))
    return res


def _similar(nid, v, fresh, today):
    """개찰결과 즐겨찾기 하나 → 같은 기관·비슷한 이름의 새 공고 [(id, 공고명, 앱 모양 만들기)]"""
    try:
        added = datetime.datetime.strptime(str(v.get("added") or "")[:10], "%Y-%m-%d").date()
        if (today - added).days > SIMILAR_DAYS:
            return []
    except ValueError:
        pass
    names = {v.get("agency", ""), v.get("demand", "")} - {""}
    mine = _bigrams(v.get("title"))
    own = nid[2:].split("-")[0]
    out = []
    if not names or not mine:
        return out
    for cid, cnames, title, make, no in fresh:
        if no == own or not (names & cnames):
            continue
        other = _bigrams(title)
        if other and len(mine & other) / float(len(mine | other)) >= SIMILAR_MIN:
            out.append((cid, title, make))
    return out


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


def _events_for(rec, by_no, by_pre, aw, fresh=(), today=None):
    """[(소식 키, 소식 dict, 옮김(old, new, notice) 또는 None)]. '비슷한 공고' 소식은 dict 의 _notice 에 앱 공고 모양"""
    out = []
    for nid, v in list((rec.get("items") or {}).items()):
        if nid.startswith("r:"):
            for cid, title, make in _similar(nid, v, fresh, today or datetime.date.today()):
                n = make()
                bits = [x for x in ((("의견 마감 " if cid.startswith("p:") else "마감 ") + short_dt(n.get("deadline")))
                                    if short_dt(n.get("deadline")) else "", won(n.get("amount"))) if x]
                ev = {"type": "similar", "id": cid, "title": title, "from": v.get("title", ""),
                      "head": "찜한 개찰결과와 비슷한 %s 올라왔어요" % ("사전규격이" if cid.startswith("p:") else "공고가"),
                      "text": " · ".join(bits), "_notice": n}
                out.append(("sim:%s:%s" % (nid, cid), ev, None))
        elif nid.startswith("b:"):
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
    allf0 = na.jread(_p(FILE), {})
    fresh_items = _fresh(today) if any(k.startswith("r:") for r in allf0.values() for k in (r.get("items") or {})) else []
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
            for k, ev, mv in _events_for(rec, by_no, by_pre, aw, fresh_items, today):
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
                n = e.pop("_notice", None)
                evs.setdefault(key, []).append(e)
                have.add(k)
                fresh.append((key, dict(e, _notice=n) if n else e))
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
            n = e.get("_notice") or ((allf.get(key) or {}).get("notices") or {}).get(e["id"])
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
    tags = {"change": "정정", "cancel": "취소", "main": "본공고", "result": "개찰결과", "similar": "비슷한 공고"}
    for e in na.jread(_p(EV_FILE), {}).get(key, []):
        if e.get("mailed") or e.get("day", "") < cut:
            continue
        text = e.get("text", "")
        if e["type"] == "main" and e.get("from"):
            text = "사전규격 「%s」 → 본공고%s" % (e["from"], (" · " + text) if text else "")
        elif e["type"] == "similar" and e.get("from"):
            text = "찜한 「%s」와 비슷해요%s" % (e["from"], (" · " + text) if text else "")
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


# ======================================================================= 매일 메일 '입찰 준비 자료' (2026-12-09)
BRIEF_MAX = 3                    # 메일에 자세히 쓰는 즐겨찾기 (마감 빠른 순), 나머지는 한 줄
STATS_MONTHS = 12                # 기관 낙찰 경향: 최근 12개월
STATS_MIN = 3                    # 낙찰 이만큼 있어야 경향을 보여 줌
SIM_MIN = 0.5                    # '작년 같은 사업': 공고명 글자쌍 겹침 비율


def _norm(s):
    return " ".join(str(s or "").split())


def _raw_item(nid, today):
    """즐겨찾기 id → 원본 한 줄 (수집 이력 DB 로 원본 날짜를 찾고, 없으면 최근 14일 원본에서)"""
    import sqlite3
    import history
    kind = "bid" if nid.startswith("b:") else "pre"
    if kind == "bid":
        no, _, o = nid[2:].rpartition("-")
    else:
        no, o = nid[2:], ""
    days = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % history.path(), uri=True, timeout=10)
        try:
            q = "SELECT day FROM notice WHERE kind=? AND no=?" + (" AND ord=?" if o else "")
            days = [r[0] for r in con.execute(q, (kind, no, o) if o else (kind, no)).fetchall()]
        finally:
            con.close()
    except sqlite3.Error:
        pass
    days += [(today - datetime.timedelta(days=i)).strftime("%Y%m%d") for i in range(14)]
    sub, key = ("bids", "bidNtceNo") if kind == "bid" else ("prespec", "bfSpecRgstNo")
    for d in dict.fromkeys(days):
        for it in (bizone.read_raw(sub, d, None) or {}).get("items") or []:
            if str(it.get(key) or "") == no and (not o or str(it.get("bidNtceOrd") or "000") == o):
                return it
    return None


def _bigrams(s):
    s = re.sub(r"\(재공고\)|\[긴급\]|긴급|재공고|20\d\d년?|\d+차|[^\w가-힣]", "", str(s or ""))
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo = int(k)
    return xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (k - lo)


def _agency_trend(names, cat, title, no, today):
    """기관 낙찰 경향 + 작년 같은 사업 — 수집 이력 DB aw 표"""
    import sqlite3
    import history
    names = [n for n in dict.fromkeys(_norm(x) for x in names) if n]
    if not names:
        return None, None
    since = "%04d%02d" % ((today.year - 1, today.month) if today.month > 1 else (today.year - 1, 12))
    try:
        con = history.connect(("aw",))
        try:
            q = "SELECT kind, ym, opened, title, winner, amt, rate, bidders, no FROM aw WHERE agency IN (%s)" % ",".join("?" * len(names))
            rows = con.execute(q, names).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return None, None
    recent = [r for r in rows if r[1] >= since and (not cat or r[0] == cat)]
    stats = None
    rates = [r[6] for r in recent if r[6] and 50 < r[6] <= 110]
    if len(recent) >= STATS_MIN:
        bids = [r[7] for r in recent if r[7]]
        top = {}
        for r in recent:
            if r[4]:
                top[r[4]] = top.get(r[4], 0) + 1
        stats = {"n": len(recent), "cat": cat, "rateAvg": sum(rates) / len(rates) if rates else None,
                 "rateMed": _pct(rates, 0.5), "rateLo": _pct(rates, 0.25), "rateHi": _pct(rates, 0.75),
                 "bidders": _pct(bids, 0.5) if bids else None,
                 "solo": sum(1 for b in bids if b <= 1) * 100.0 / len(bids) if bids else None,
                 "top": [kv for kv in sorted(top.items(), key=lambda kv: -kv[1]) if kv[1] >= 2][:3]}
    mine, best = _bigrams(title), (0, None)
    for r in rows:
        if not r[8] or str(r[8]).startswith(no):
            continue
        other = _bigrams(r[3])
        if mine and other:
            s = len(mine & other) / float(len(mine | other))
            if s > best[0] or (s == best[0] and best[1] and r[2] > best[1][2]):
                best = (s, r)
    past = None
    if best[0] >= SIM_MIN:
        r = best[1]
        past = {"title": r[3], "winner": r[4], "amount": r[5], "rate": r[6], "bidders": r[7], "opened": r[2]}
    return stats, past


def _dt(s):
    s = str(s or "").strip()[:16]
    return "%s %s" % (short_dt(s), s[11:16]) if len(s) >= 16 and short_dt(s) else short_dt(s)


def brief(nid, saved=None, today=None, results=True):
    """즐겨찾기 한 건의 입찰 준비 자료 dict (메일 카드). 원본을 못 찾으면 저장된 제목·마감만"""
    today = today or datetime.date.today()
    saved = saved or {}
    it = _raw_item(nid, today)
    pre = nid.startswith("p:")
    out = {"id": nid, "pre": pre, "title": saved.get("title", ""), "deadline": saved.get("deadline", ""),
           "schedule": [], "conds": [], "files": [], "nfiles": 0, "contact": "", "url": "", "locked": not results}
    if not it:
        return out
    if pre:
        out.update(title=_norm(it.get("prdctClsfcNoNm")) or out["title"], agency=_norm(it.get("rlDminsttNm") or it.get("orderInsttNm")),
                   amount=bizone.item_amount(it), amount_label="배정예산", deadline=_norm(it.get("opninRgstClseDt"))[:16],
                   no=bizone.notice_no(it), url=bizone.fix_url(it.get("specDocFileUrl1", "")))
        out["schedule"] = [("의견 등록 마감", _dt(it.get("opninRgstClseDt")))]
        if it.get("bidNtceNoList"):
            out["conds"].append("본공고가 이미 올라왔어요 (공고번호 %s)" % _norm(it.get("bidNtceNoList"))[:40])
        else:
            out["conds"].append("본공고는 아직 안 올라왔어요 — 올라오면 바로 앱 푸시로 알려 드려요")
        files = [bizone.fix_url(it.get("specDocFileUrl%d" % i, "")) for i in range(1, 6)]
        out["files"] = [("규격서 %d" % (i + 1), u) for i, u in enumerate(f for f in files if f.startswith("https://"))][:3]
        out["nfiles"] = len(out["files"])
        if it.get("ofclNm") or it.get("ofclTelNo"):
            out["contact"] = " ".join(x for x in (_norm(it.get("ofclNm")), _norm(it.get("ofclTelNo"))) if x)
        names, cat = (it.get("rlDminsttNm"), it.get("orderInsttNm")), it.get("_구분", "")
    else:
        url = str(it.get("bidNtceDtlUrl") or "")
        out.update(title=_norm(it.get("bidNtceNm")) or out["title"], agency=_norm(it.get("dminsttNm") or it.get("ntceInsttNm")),
                   amount=bizone.item_amount(it), amount_label="추정가격" if it.get("presmptPrce") else "배정예산",
                   deadline=_norm(it.get("bidClseDt"))[:16], no=bizone.notice_no(it), url=url if url.startswith("https://") else "",
                   method=_norm(it.get("cntrctCnclsMthdNm")), kind_nm=_norm(it.get("ntceKindNm")))
        for lbl, k in (("참가자격 등록 마감", "bidQlfctRgstDt"), ("입찰 마감", "bidClseDt"), ("개찰", "opengDt")):
            if _dt(it.get(k)):
                out["schedule"].append((lbl, _dt(it.get(k))))
        m = _norm(it.get("sucsfbidMthdNm")).split("-")[0]
        if m:
            low = _norm(it.get("sucsfbidLwltRate"))
            out["conds"].append("낙찰방법 %s%s" % (m, (" · 낙찰하한율 %s%%" % low) if low else ""))
            out.update(sucs=m, low=low)
        if it.get("techAbltEvlRt") and it.get("bidPrceEvlRt"):
            out["conds"].append("평가 비중 기술 %s · 가격 %s" % (it["techAbltEvlRt"], it["bidPrceEvlRt"]))
            out["weights"] = "기술 %s : 가격 %s" % (it["techAbltEvlRt"], it["bidPrceEvlRt"])
        c = [x for x in (_norm(it.get("cntrctCnclsMthdNm")), "업종 제한" if it.get("indstrytyLmtYn") == "Y" else "",
                         "공동수급 %s" % _norm(it.get("cmmnSpldmdMethdNm")) if it.get("cmmnSpldmdMethdNm") else "",
                         "지역의무 %s %s%%" % (_norm(it.get("jntcontrctDutyRgnNm1")), _norm(it.get("rgnDutyJntcontrctRt")))
                         if it.get("jntcontrctDutyRgnNm1") else "",
                         "예정가격 %s" % _norm(it.get("prearngPrceDcsnMthdNm")) if it.get("prearngPrceDcsnMthdNm") else "") if x]
        if c:
            out["conds"].append(" · ".join(c))
        out["terms"] = c
        if it.get("dcmtgOprtnDt"):
            out["schedule"].insert(0, ("현장설명", _dt(it.get("dcmtgOprtnDt"))))
        files = [(_norm(it.get("ntceSpecFileNm%d" % i)), str(it.get("ntceSpecDocUrl%d" % i) or "")) for i in range(1, 11)]
        files = [(n or "첨부 %d" % (i + 1), u) for i, (n, u) in enumerate(files) if u.startswith("https://")]
        out["files"], out["nfiles"] = files[:3], len(files)
        out["contact"] = " ".join(x for x in (_norm(it.get("ntceInsttOfclNm")), _norm(it.get("ntceInsttOfclTelNo"))) if x)
        names, cat = (it.get("dminsttNm"), it.get("ntceInsttNm")), it.get("_구분", "")
        try:                     # 투찰 범위 기준: 추정가격+부가세 (없으면 배정예산)
            base = int(float(it.get("presmptPrce") or 0)) + int(float(it.get("VAT") or 0)) or int(float(it.get("asignBdgtAmt") or 0))
        except ValueError:
            base = 0
        out["base"] = base
        out["price_weight"] = _norm(it.get("bidPrceEvlRt"))
    if results:
        out["stats"], out["past"] = _agency_trend(names, cat, out["title"], (out.get("no") or "").split("-")[0], today)
        st = out.get("stats")
        if not pre and st and st.get("rateLo") and out.get("base") and "적격" in _norm(it.get("sucsfbidMthdNm")):
            out["band"] = (int(out["base"] * st["rateLo"] / 100), int(out["base"] * st["rateHi"] / 100))
    return out


def briefs(na, bizno, phone, today=None, results=True):
    """메일용: 알림 받는 즐겨찾기 중 마감 전(또는 오늘)인 것을 마감 빠른 순 → (자세히 [brief], 나머지 [(제목, 마감)])"""
    today = today or datetime.date.today()
    rec = na.jread(_p(FILE), {}).get(person_key(bizno, phone)) or {}
    live = []
    for nid, v in (rec.get("items") or {}).items():
        if v.get("kind") == "result":
            continue
        d = _dleft(v.get("deadline"), today)
        if d is not None and d < 0:
            continue
        live.append((d if d is not None else 9999, nid, v))
    live.sort(key=lambda x: (x[0], x[1]))
    full = [brief(nid, v, today, results) for _, nid, v in live[:BRIEF_MAX]]
    rest = [(v.get("title", ""), v.get("deadline", "")) for _, nid, v in live[BRIEF_MAX:]]
    return full, rest
