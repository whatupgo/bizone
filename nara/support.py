# -*- coding: utf-8 -*-
"""
고객센터 (2026-12-10) — 앱 '1:1 문의' + 관리자가 고치는 'FAQ'.

문의(Q&A)
- 사람(사업자번호 + 그 사람 연락처)마다 따로 — 함께 쓰는 사람끼리도 서로 못 봄(사용자 결정 12-10).
- data/support_qna.json {seq, items:[{id, bizno, phone, code, company, name, cat, status wait|answered|closed,
  msgs:[{who user|admin, text, at, by}], created, updated, unread(앱이 아직 안 본 답변 수)}]}
- 새 문의·추가 질문 → 관리자 텔레그램. 관리자 답변 → 그 사람 기기 푸시(data type=support, qna_id).
- 하루 한 사람 ASK_PER_DAY 건, 글 MAX_TEXT 자. 끝난(답변·닫힘) 문의는 KEEP_DAYS 지나면 지움(개인정보처리방침과 같게).
FAQ
- data/support_faq.json {seq, items:[{id, cat, q, a, order, on, updated, by}]} — 앱은 on 만, 분류·순서대로.
"""
import datetime
import json
import os
import re

import bizone

QNA_FILE = "support_qna.json"
FAQ_FILE = "support_faq.json"
CATS = ["이용 방법", "요금·연장", "알림·메일", "공고·데이터", "기타"]
MAX_TEXT = 1000
MAX_FAQ_Q, MAX_FAQ_A = 120, 2000
ASK_PER_DAY = 10
REPLY_PER_DAY = 30
KEEP_DAYS = 365
APP_MAX = 50                      # 앱에 보내는 내 문의 수(최근)


def _p(name):
    return os.path.join(bizone.data_dir(), name)


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


def _now(na):
    return na.now_str()[:16]


def _clean(s, n):
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(s or "")).replace("\r\n", "\n").strip()
    return s[:n]


def _mine(it, bizno, phone):
    return it.get("bizno") == _digits(bizno) and it.get("phone") == _digits(phone)


def _purge(items, today=None):
    today = today or datetime.date.today()
    keep = []
    for it in items:
        if it.get("status") != "wait":
            try:
                d = datetime.datetime.strptime(it.get("updated", "")[:10], "%Y-%m-%d").date()
                if (today - d).days > KEEP_DAYS:
                    continue
            except ValueError:
                pass
        keep.append(it)
    return keep


# ======================================================================= 앱 모양
def _app_item(it):
    return {"id": it["id"], "cat": it.get("cat", ""), "status": it.get("status", "wait"), "created": it.get("created", ""),
            "updated": it.get("updated", ""), "unread": int(it.get("unread") or 0),
            "msgs": [{"who": m["who"], "text": m["text"], "at": m["at"]} for m in it.get("msgs", [])]}


def faq_items(only_on=True):
    items = bizone._jread(_p(FAQ_FILE), {}).get("items", [])
    if only_on:
        items = [x for x in items if x.get("on", True)]
    order = {c: i for i, c in enumerate(CATS)}
    return sorted(items, key=lambda x: (order.get(x.get("cat"), 99), int(x.get("order") or 0), x.get("id", 0)))


def app_state(na, bizno, phone):
    """GET app/support — FAQ(공개) + 내 문의(최근 APP_MAX) + 새 답변 수"""
    mine = [it for it in na.jread(_p(QNA_FILE), {}).get("items", []) if _mine(it, bizno, phone)]
    mine.sort(key=lambda x: x.get("updated", ""), reverse=True)
    mine = mine[:APP_MAX]
    return {"ok": True, "cats": CATS, "maxText": MAX_TEXT,
            "faq": [{"id": x["id"], "cat": x.get("cat", ""), "q": x["q"], "a": x["a"]} for x in faq_items()],
            "qna": [_app_item(it) for it in mine], "unread": sum(int(it.get("unread") or 0) for it in mine)}


# ======================================================================= 앱: 묻기·이어 묻기·읽음·닫기
def _count_today(items, bizno, phone, who, today):
    n = 0
    for it in items:
        if _mine(it, bizno, phone):
            n += sum(1 for m in it.get("msgs", []) if m["who"] == who and m["at"].startswith(today))
    return n


def ask(na, rec, user, cat, text):
    """새 문의 → (상태, 응답, 텔레그램 문구)"""
    text = _clean(text, MAX_TEXT + 1)
    if len(text) < 5:
        return "400 Bad Request", {"ok": False, "error": "문의 내용을 5자 이상 적어 주세요."}, None
    if len(text) > MAX_TEXT:
        return "400 Bad Request", {"ok": False, "error": "문의 내용은 %d자까지 적을 수 있어요." % MAX_TEXT}, None
    cat = cat if cat in CATS else "기타"
    bizno, phone = _digits(rec.get("bizno")), _digits((user or {}).get("phone") or rec.get("phone"))
    now = _now(na)
    with na.locked():
        d = na.jread(_p(QNA_FILE), {})
        items = _purge(d.get("items", []))
        asked = sum(1 for it in items if _mine(it, bizno, phone) and it.get("created", "").startswith(now[:10]))
        if asked >= ASK_PER_DAY:
            return "429 Too Many Requests", {"ok": False, "error": "오늘은 문의를 %d건까지 남길 수 있어요. 내일 다시 남겨 주세요." % ASK_PER_DAY}, None
        d["seq"] = int(d.get("seq") or 0) + 1
        it = {"id": d["seq"], "bizno": bizno, "phone": phone, "code": rec.get("code", ""), "company": rec.get("name", ""),
              "name": (user or {}).get("name") or rec.get("person", ""), "plan": rec.get("plan") or "무료",
              "cat": cat, "status": "wait", "created": now, "updated": now, "unread": 0,
              "msgs": [{"who": "user", "text": text, "at": now, "by": ""}]}
        items.append(it)
        d["items"] = items
        na.jwrite(_p(QNA_FILE), d)
    msg = "[원픽] 💬 새 문의 #%d · %s\n%s (%s) · %s\n\n%s" % (it["id"], cat, it["company"], it["code"], it["name"], text[:300])
    return "200 OK", dict(app_state(na, bizno, phone), asked=it["id"]), msg


def reply(na, rec, user, qid, text):
    """내 문의에 이어서 묻기"""
    text = _clean(text, MAX_TEXT + 1)
    if not text:
        return "400 Bad Request", {"ok": False, "error": "내용을 적어 주세요."}, None
    if len(text) > MAX_TEXT:
        return "400 Bad Request", {"ok": False, "error": "%d자까지 적을 수 있어요." % MAX_TEXT}, None
    bizno, phone = _digits(rec.get("bizno")), _digits((user or {}).get("phone") or rec.get("phone"))
    now = _now(na)
    with na.locked():
        d = na.jread(_p(QNA_FILE), {})
        items = d.get("items", [])
        it = next((x for x in items if str(x["id"]) == str(qid) and _mine(x, bizno, phone)), None)
        if not it:
            return "404 Not Found", {"ok": False, "error": "문의를 찾을 수 없어요."}, None
        if _count_today(items, bizno, phone, "user", now[:10]) >= REPLY_PER_DAY:
            return "429 Too Many Requests", {"ok": False, "error": "오늘은 더 남길 수 없어요. 내일 다시 남겨 주세요."}, None
        it["msgs"].append({"who": "user", "text": text, "at": now, "by": ""})
        it["status"], it["updated"], it["unread"] = "wait", now, 0
        na.jwrite(_p(QNA_FILE), d)
    msg = "[원픽] 💬 추가 문의 #%s · %s\n%s (%s)\n\n%s" % (it["id"], it.get("cat", ""), it.get("company", ""), it.get("code", ""), text[:300])
    return "200 OK", app_state(na, bizno, phone), msg


def mark(na, rec, user, qid, close=False):
    """읽음(새 답변 표시 지움) / 해결됨으로 닫기"""
    bizno, phone = _digits(rec.get("bizno")), _digits((user or {}).get("phone") or rec.get("phone"))
    with na.locked():
        d = na.jread(_p(QNA_FILE), {})
        it = next((x for x in d.get("items", []) if str(x["id"]) == str(qid) and _mine(x, bizno, phone)), None)
        if not it:
            return "404 Not Found", {"ok": False, "error": "문의를 찾을 수 없어요."}
        it["unread"] = 0
        if close:
            it["status"], it["updated"] = "closed", _now(na)
        na.jwrite(_p(QNA_FILE), d)
    return "200 OK", app_state(na, bizno, phone)


def drop_person(na, bizno, phone=None):
    """회원 삭제·함께 쓰는 사람 뺄 때 (phone 없으면 그 회사 모두)"""
    b = _digits(bizno)
    with na.locked():
        d = na.jread(_p(QNA_FILE), {})
        items = d.get("items", [])
        keep = [x for x in items if not (x.get("bizno") == b and (phone is None or x.get("phone") == _digits(phone)))]
        if len(keep) != len(items):
            d["items"] = keep
            na.jwrite(_p(QNA_FILE), d)


# ======================================================================= 관리자
def overview(na):
    d = na.jread(_p(QNA_FILE), {})
    items = sorted(d.get("items", []), key=lambda x: (x.get("status") != "wait", x.get("updated", "")), reverse=False)
    wait = [x for x in items if x.get("status") == "wait"]
    rest = sorted([x for x in items if x.get("status") != "wait"], key=lambda x: x.get("updated", ""), reverse=True)
    wait.sort(key=lambda x: x.get("updated", ""))                     # 오래 기다린 것 먼저
    show = []
    for it in wait + rest[:300]:
        x = dict(it)
        x["phone"] = bizone_mask(it.get("phone", ""))
        show.append(x)
    return {"ok": True, "cats": CATS, "qna": show, "waiting": len(wait), "faq": faq_items(only_on=False),
            "keepDays": KEEP_DAYS, "maxText": MAX_TEXT}


def bizone_mask(phone):
    p = _digits(phone)
    return p[:3] + "-****-" + p[-4:] if len(p) >= 10 else p


def answer(na, qid, text, by):
    """관리자 답변 → (그 문의, 푸시 결과)"""
    text = _clean(text, MAX_FAQ_A + 1)
    if not text:
        raise ValueError("답변을 적어 주세요.")
    if len(text) > MAX_FAQ_A:
        raise ValueError("답변은 %d자까지예요." % MAX_FAQ_A)
    now = _now(na)
    with na.locked():
        d = na.jread(_p(QNA_FILE), {})
        it = next((x for x in d.get("items", []) if str(x["id"]) == str(qid)), None)
        if not it:
            raise ValueError("문의를 찾을 수 없어요.")
        it["msgs"].append({"who": "admin", "text": text, "at": now, "by": by})
        it["status"], it["updated"] = "answered", now
        it["unread"] = int(it.get("unread") or 0) + 1
        na.jwrite(_p(QNA_FILE), d)
    return it, push_answer(na, it, text)


def admin_close(na, qid, delete=False):
    with na.locked():
        d = na.jread(_p(QNA_FILE), {})
        items = d.get("items", [])
        it = next((x for x in items if str(x["id"]) == str(qid)), None)
        if not it:
            raise ValueError("문의를 찾을 수 없어요.")
        if delete:
            items.remove(it)
        else:
            it["status"], it["updated"] = "closed", _now(na)
        na.jwrite(_p(QNA_FILE), d)


def faq_save(na, body, by):
    q, a = _clean(body.get("q"), MAX_FAQ_Q + 1), _clean(body.get("a"), MAX_FAQ_A + 1)
    if not q or not a:
        raise ValueError("질문과 답변을 모두 적어 주세요.")
    if len(q) > MAX_FAQ_Q or len(a) > MAX_FAQ_A:
        raise ValueError("질문은 %d자, 답변은 %d자까지예요." % (MAX_FAQ_Q, MAX_FAQ_A))
    cat = body.get("cat") if body.get("cat") in CATS else "기타"
    try:
        order = max(-999, min(999, int(body.get("order") or 0)))
    except (TypeError, ValueError):
        order = 0
    with na.locked():
        d = na.jread(_p(FAQ_FILE), {})
        items = d.get("items", [])
        fid = body.get("id")
        it = next((x for x in items if str(x["id"]) == str(fid)), None) if fid not in (None, "") else None
        if fid not in (None, "") and not it:
            raise ValueError("FAQ 를 찾을 수 없어요.")
        if not it:
            d["seq"] = int(d.get("seq") or 0) + 1
            it = {"id": d["seq"]}
            items.append(it)
        it.update({"cat": cat, "q": q, "a": a, "order": order, "on": bool(body.get("on", True)), "updated": _now(na), "by": by})
        d["items"] = items
        na.jwrite(_p(FAQ_FILE), d)
    return it


def faq_delete(na, fid):
    with na.locked():
        d = na.jread(_p(FAQ_FILE), {})
        d["items"] = [x for x in d.get("items", []) if str(x["id"]) != str(fid)]
        na.jwrite(_p(FAQ_FILE), d)


# ======================================================================= 답변 푸시
def push_answer(na, it, text):
    res = {"sent": 0, "errors": []}
    try:
        import app_api
        import fcm
        if not fcm.configured():
            res["error"] = "앱 푸시 미설정"
            return res
        gone = []
        for th, dev, rec in app_api._push_targets(na, code=it.get("code") or None):
            u = app_api._user_of(rec, dev)
            if not u or _digits(rec.get("bizno")) != it["bizno"] or _digits(u["phone"]) != it["phone"]:
                continue
            body = " ".join(text.split())
            try:
                r = fcm.send(dev["fcm"], "💬 문의에 답변이 왔어요", body[:120] + ("…" if len(body) > 120 else ""),
                             {"type": "support", "qna_id": str(it["id"])})
            except fcm.FcmError as ex:
                res["errors"].append(str(ex)[:120])
                continue
            if r == "gone":
                gone.append(th)
            else:
                res["sent"] += 1
        app_api._drop_tokens(na, gone)
    except Exception as ex:                     # 푸시 실패해도 답변은 저장됨
        res["errors"].append(str(ex)[:120])
    return res


def stats(na):
    items = na.jread(_p(QNA_FILE), {}).get("items", [])
    return {"waiting": sum(1 for x in items if x.get("status") == "wait"), "total": len(items),
            "faq": len(faq_items())}
