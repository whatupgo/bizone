# -*- coding: utf-8 -*-
"""
원픽 안드로이드 앱용 API — /nara/api/app/*  (nara_app._route 가 넘겨줌)

로그인: 사업자번호 + 등록한 연락처 → 회원 DB 의 대표 또는 '함께 쓰는 사람'(연간, 대표 포함 최대 3명)과 맞으면
       그 사람의 이메일로 6자리 인증번호(mail.py)
       → 인증번호 확인 → 기기 토큰 발급(서버엔 sha256 만). 이후 요청은 'Authorization: Bearer <토큰>'
공고:   그날그날 수집한 원본(data/bids|prespec|award/YYYYMMDD.json)을 회원의 '현재' 조건으로 비교 (bizone.match)
       원본은 하루 수 MB 라 필요한 칸만 뽑은 사본을 data/app_index/ 에 만들어 두고 씀(원본이 바뀌면 다시 만듦)

데이터 (모두 data/, 웹 공개 안 됨)
  app_codes.json    {"사업자번호:연락처": {hash, exp, tries}}  인증번호 5분, 5번 틀리면 폐기, 1회용 (같은 회사 여러 사람이 동시에 받아도 안 겹침)
  app_rate.json     {"ip:…"|"biz:…": [시각…]}          요청 횟수 제한
  app_devices.json  {sha256(토큰): {bizno, phone, code, created, seen, device, fcm}}  사람(사업자번호+연락처)당 최대 MAX_DEVICES
                    phone 없는 예전 기록 = 대표
  app_review.json   (선택) Play 심사용 계정 {"bizno": "...", "phone": "...", "code": "6자리"} — 메일 없이 고정 인증번호
"""
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import time

import bizone
import mail
import others

CODE_SEC, CODE_TRIES = 300, 5
RATE = {"ip": (10, 600), "biz": (10, 3600)}    # IP당 10분 10회, 사업자번호당 1시간 10회 (인증번호 요청 — 한 회사 최대 3명)
VERIFY_RATE = (20, 600)                         # IP당 10분 20회 (인증번호 확인)
MAX_DEVICES = 5
DEFAULT_DAYS, MAX_DAYS = 7, 14
SEEN_EVERY = 3600                               # 기기 '마지막 사용' 기록 간격(초) — 매 요청마다 파일 쓰지 않게
G2B = "https://www.g2b.go.kr/"
# 입찰공고 상세 화면 — 입찰공고 API 의 bidNtceDtlUrl 과 같은 형식. 낙찰정보 API 엔 주소 칸이 없어 공고번호로 만든다 (2026-12-05)
G2B_BID = "https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=%s&bidPbancOrd=%s"


def bid_link(no, ord_=""):
    """공고번호·차수로 나라장터 입찰공고 상세 주소. 번호 모양이 이상하면 나라장터 첫 화면"""
    no, ord_ = str(no or "").strip(), str(ord_ or "").strip() or "000"
    if not re.fullmatch(r"[A-Za-z0-9]{6,24}", no) or not re.fullmatch(r"\d{1,3}", ord_):
        return G2B
    return G2B_BID % (no, ord_.zfill(3))

notice_no = bizone.notice_no

BID_KEYS = ("_구분", "bidNtceNo", "bidNtceOrd", "bidNtceNm", "ntceInsttNm", "dminsttNm", "asignBdgtAmt", "presmptPrce",
            "bidNtceDt", "bidClseDt", "opengDt", "cntrctCnclsMthdNm", "bidNtceDtlUrl", "_출처", "_원번호", "_d2b")
PRE_KEYS = ("_구분", "bfSpecRgstNo", "prdctClsfcNoNm", "orderInsttNm", "rlDminsttNm", "asignBdgtAmt", "rcptDt",
            "opninRgstClseDt", "specDocFileUrl1", "_출처", "_원번호")
INDEX_V = 5                                      # 2026-12-07 LH·방위사업청 출처·원번호·상세주소 보관 / 4: 예전 방위사업청 공고 주소도 걸러진 목록으로 / 5: 방위사업청 앱 상세값 _d2b
AWARD_KEYS = ("_구분", "bidNtceNo", "bidNtceOrd", "bidClsfcNo", "rbidNo", "bidNtceNm", "ntceInsttNm", "dminsttNm",
              "prtcptCnum", "bidwinnrNm", "bidwinnrBizno", "sucsfbidAmt", "sucsfbidRate", "rlOpengDt", "fnlSucsfDate",
              "_출처", "_원번호", "bidNtceDtlUrl")


def _p(name):
    return os.path.join(bizone.data_dir(), name)


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


def _h(*parts):
    return hashlib.sha256(":".join(parts).encode("utf-8")).hexdigest()


# ======================================================================= 회원
find_member = bizone.find_member
USERS_RATE = (10, 3600)                         # 함께 쓰는 사람 추가·삭제: 회원당 1시간 10회
RIVAL_RATE = (60, 3600)                         # 경쟁사 검색·추천: 회원당 1시간 60회


def _user_of(rec, dev):
    """기기 기록의 사람 (대표 또는 추가 사용자, active 포함) — phone 없는 예전 기록은 대표. 없으면 None"""
    phone = _digits(dev.get("phone"))
    us = bizone.member_users(rec)
    if not phone:
        return us[0] if us else None
    return next((u for u in us if u["phone"] == phone), None)


def _resting(rec):
    return ("함께 쓰기는 연간 요금제에서 대표 포함 최대 %d명까지 가능해요. 지금 요금제(%s)에서는 대표만 이용할 수 있어요."
            % (bizone.MAX_USERS["연간"], rec.get("plan") or "무료"))


def drop_devices(na, bizno, phone=None):
    """그 회원(phone 을 주면 그 사람)의 앱 로그인을 모두 끊음 — 함께 쓰는 사람에서 뺄 때"""
    bizno, phone = _digits(bizno), (_digits(phone) if phone else None)
    with na.locked():
        devs = na.jread(_p("app_devices.json"), {})
        gone = [k for k, v in devs.items() if v.get("bizno") == bizno and (phone is None or _digits(v.get("phone")) == phone)]
        for k in gone:
            devs.pop(k, None)
        if gone:
            na.jwrite(_p("app_devices.json"), devs)
    import favorites
    favorites.drop_person(na, bizno, phone)                # 그 사람의 알림 즐겨찾기도
    import support
    support.drop_person(na, bizno, phone)                  # 그 사람의 1:1 문의도
    return len(gone)


def member_state(rec, today=None):
    """'' = 사용 중 / 아니면 안내 문구 (판정은 메일·푸시와 같은 bizone.member_block)"""
    why = bizone.member_block(rec, today)
    if why == "cancelled":
        return "해지된 회원입니다. 다시 이용하시려면 홈페이지에서 신청해 주세요."
    if why == "inactive":
        return "서비스 이용이 잠시 중지된 회원입니다. 관리자에게 문의해 주세요."
    if why == "expired":
        stop = bizone.stop_date(rec)
        return ("이용기간이 끝나 %s부터 서비스가 중지됐어요. 계속 이용하시려면 연장신청을 해 주세요."
                % (stop.strftime("%Y-%m-%d") if stop else ""))
    return ""


RENEW_URL = "https://wonpick.kr/#renew"


def _blocked(rec, msg, today=None):
    """로그인·토큰 거절 응답 본문 — 이용기간이 끝난 회원이면 앱이 '연장신청' 버튼을 띄우도록 renew 주소를 붙임"""
    out = {"ok": False, "error": msg}
    if rec and bizone.member_block(rec, today) == "expired":
        out["renew"] = RENEW_URL
    return out


def _last_day(rec):
    """이용 마지막 날 'YYYY-MM-DD' (모르면 '')"""
    stop = bizone.stop_date(rec)
    return (stop - datetime.timedelta(days=1)).isoformat() if stop else ""


def _review():
    d = bizone._jread(_p("app_review.json"), {})
    if _digits(d.get("bizno")) and _digits(d.get("phone")) and re.fullmatch(r"\d{6}", str(d.get("code", ""))):
        return {"bizno": _digits(d["bizno"]), "phone": _digits(d["phone"]), "code": str(d["code"])}
    return None


# ======================================================================= 요청 횟수 제한
def _rate_ok(na, keys):
    """keys = [(키, (횟수, 초))…] 모두 한도 안이면 기록하고 True. locked() 안에서 부를 것"""
    now, path = time.time(), _p("app_rate.json")
    rate = {k: [t for t in ts if now - t < 3600] for k, ts in na.jread(path, {}).items()}
    rate = {k: ts for k, ts in rate.items() if ts}
    for k, (n, sec) in keys:
        if len([t for t in rate.get(k, []) if now - t < sec]) >= n:
            return False
    for k, _ in keys:
        rate.setdefault(k, []).append(now)
    na.jwrite(path, rate)
    return True


# ======================================================================= 인증번호
def request_code(na, r):
    bizno, phone = _digits(r.s("bizno")), _digits(r.s("phone"))
    if not na.valid_bizno(bizno):
        return "400 Bad Request", {"ok": False, "error": "사업자등록번호 10자리를 다시 확인해 주세요."}
    if not bizone.valid_phone(phone):
        return "400 Bad Request", {"ok": False, "error": "연락처를 다시 확인해 주세요."}
    rv = _review()
    if rv and rv["bizno"] == bizno and rv["phone"] == phone:          # Play 심사용 계정 — 메일 없이 고정 인증번호
        return "200 OK", {"ok": True, "email": "(심사용 계정)", "review": True}
    with na.locked():
        if not _rate_ok(na, [("ip:" + r.ip, RATE["ip"]), ("biz:" + bizno, RATE["biz"])]):
            return na.TOO_MANY
    rec, user = bizone.find_login(bizno, phone)
    if not rec:
        return "404 Not Found", {"ok": False, "error": "일치하는 가입 정보가 없어요. 서비스 신청 때 입력한 사업자등록번호와 연락처를 확인해 주세요."}
    msg = member_state(rec)
    if msg:
        return "403 Forbidden", _blocked(rec, msg)
    if not user["active"]:
        return "403 Forbidden", {"ok": False, "error": _resting(rec)}
    email = str(user.get("email", "")).strip()
    if not mail.EMAIL_RE.match(email):
        return "409 Conflict", {"ok": False, "error": "등록된 이메일이 없어 인증번호를 보낼 수 없어요. 관리자에게 문의해 주세요."}
    code = "%06d" % secrets.randbelow(10 ** 6)
    with na.locked():
        codes = {k: v for k, v in na.jread(_p("app_codes.json"), {}).items() if v.get("exp", 0) > time.time()}
        codes[bizno + ":" + phone] = {"hash": _h(bizno, phone, code), "exp": time.time() + CODE_SEC, "tries": 0}
        na.jwrite(_p("app_codes.json"), codes)
    try:
        mail.send(email, "[원픽] 앱 로그인 인증번호 %s" % code,
                  "원픽 앱 로그인 인증번호입니다.\n\n    %s\n\n5분 안에 앱에 입력해 주세요.\n"
                  "본인이 요청하지 않았다면 이 메일은 무시하셔도 됩니다.\n\n"
                  "— 원픽 조달정보 알림 (조달청·나라장터와 무관한 민간 서비스)\nhttps://wonpick.kr/" % code)
    except mail.MailError as e:
        with na.locked():
            codes = na.jread(_p("app_codes.json"), {})
            codes.pop(bizno + ":" + phone, None)
            na.jwrite(_p("app_codes.json"), codes)
        na.alert("[원픽] 앱 인증번호 메일 발송 실패 ⚠️\n%s (%s)\n%s" % (rec.get("name", ""), rec.get("code", ""), e))
        return "503 Service Unavailable", {"ok": False, "error": "인증번호 메일을 보내지 못했어요. 잠시 후 다시 시도해 주세요."}
    return "200 OK", {"ok": True, "email": mail.mask_email(email)}


def verify_code(na, r):
    bizno, phone, code = _digits(r.s("bizno")), _digits(r.s("phone")), _digits(r.s("code"))
    if not (na.valid_bizno(bizno) and bizone.valid_phone(phone) and re.fullmatch(r"\d{6}", code)):
        return "400 Bad Request", {"ok": False, "error": "입력한 내용을 다시 확인해 주세요."}
    with na.locked():
        if not _rate_ok(na, [("vip:" + r.ip, VERIFY_RATE)]):
            return na.TOO_MANY
    rv = _review()
    review = bool(rv and rv["bizno"] == bizno and rv["phone"] == phone)
    if review:
        ok = hmac.compare_digest(rv["code"], code)
    else:
        with na.locked():
            codes = na.jread(_p("app_codes.json"), {})
            ck = bizno + ":" + phone
            rec = codes.get(ck)
            if not rec or rec.get("exp", 0) < time.time() or rec.get("tries", 0) >= CODE_TRIES:
                codes.pop(ck, None)
                ok = False
            else:
                ok = hmac.compare_digest(rec["hash"], _h(bizno, phone, code))
                if ok:
                    codes.pop(ck, None)
                else:
                    rec["tries"] = rec.get("tries", 0) + 1
            na.jwrite(_p("app_codes.json"), codes)
    if not ok:
        na.time.sleep(0.5)
        return "401 Unauthorized", {"ok": False, "error": "인증번호가 틀렸거나 만료됐어요. 다시 받으려면 '인증번호 다시 받기'를 눌러 주세요."}
    rec, user = bizone.find_login(bizno, phone)
    if not rec:
        return "404 Not Found", {"ok": False, "error": "일치하는 가입 정보가 없어요."}
    msg = member_state(rec)
    if msg:
        return "403 Forbidden", _blocked(rec, msg)
    if not user["active"]:
        return "403 Forbidden", {"ok": False, "error": _resting(rec)}
    token = secrets.token_urlsafe(32)
    now = na.now_str()
    with na.locked():
        devs = na.jread(_p("app_devices.json"), {})
        owner = user.get("owner")
        mine = sorted((v.get("seen", ""), k) for k, v in devs.items()
                      if v.get("bizno") == bizno and (_digits(v.get("phone")) == phone or (owner and not v.get("phone"))))
        for _, k in mine[:max(0, len(mine) - (MAX_DEVICES - 1))]:   # 그 사람의 오래된 기기부터 정리
            devs.pop(k, None)
        devs[_h(token)] = {"bizno": bizno, "phone": phone, "code": rec.get("code", ""), "created": now, "seen": now,
                           "device": re.sub(r"[\x00-\x1f\x7f]", "", r.s("device"))[:60], "fcm": "", "review": review}
        na.jwrite(_p("app_devices.json"), devs)
    return "200 OK", {"ok": True, "token": token, "member": member_info(rec, user)}


# ======================================================================= 기기 토큰
def device(na, r):
    """(토큰 해시, 기기 기록, 회원 줄) 또는 (None, None, 오류 응답)"""
    auth = r.env.get("HTTP_AUTHORIZATION", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,100}", token):
        return None, None, ("401 Unauthorized", {"ok": False, "error": "다시 로그인해 주세요.", "login": True})
    th = _h(token)
    dev = na.jread(_p("app_devices.json"), {}).get(th)
    if not dev:
        return None, None, ("401 Unauthorized", {"ok": False, "error": "다시 로그인해 주세요.", "login": True})
    rec = find_member(dev["bizno"])
    msg = member_state(rec) if rec else "가입 정보를 찾을 수 없어요."
    if not msg:
        user = _user_of(rec, dev)
        if not user:
            msg = "함께 쓰는 사람에서 빠져 로그아웃됐어요. 회사 대표에게 문의해 주세요."
        elif not user["active"]:
            msg = _resting(rec)
    if msg:                                          # 해지·중지·삭제·함께 쓰기에서 빠짐 → 토큰 끊기
        with na.locked():
            devs = na.jread(_p("app_devices.json"), {})
            devs.pop(th, None)
            na.jwrite(_p("app_devices.json"), devs)
        return None, None, ("401 Unauthorized", dict(_blocked(rec, msg), login=True))
    if not str(dev.get("seen", "")).startswith(na.now_str()[:13]):   # 1시간에 한 번만 '마지막 사용' 기록
        with na.locked():
            devs = na.jread(_p("app_devices.json"), {})
            if th in devs:
                devs[th]["seen"] = na.now_str()
                na.jwrite(_p("app_devices.json"), devs)
    return th, dev, rec


def _users_info(rec, user):
    """앱 설정 '함께 쓰는 사람' — 연락처·이메일은 가려서. 대표만 추가·삭제(canManage)"""
    owner = bool(user and user.get("owner"))
    us = bizone.member_users(rec)
    limit = bizone.max_users(rec.get("plan"))
    return {"max": limit, "annualMax": bizone.MAX_USERS["연간"], "isOwner": owner, "canManage": owner and limit > 1,
            "list": [{"id": str(u["id"]), "name": u["name"], "phone": bizone_mask_phone(u["phone"]),
                      "email": mail.mask_email(u["email"]), "owner": u["owner"], "active": u["active"],
                      "me": bool(user and u["phone"] == user.get("phone"))} for u in us]}


def bizone_mask_phone(d):
    d = _digits(d)
    return d[:3] + "-****-" + d[-4:] if len(d) >= 10 else d


def member_info(rec, user=None):
    """앱 설정 '이용 정보' — include·pre 는 요금제 제한을 적용한 '실제로 받는' 조건,
    limits = 무료 요금제 안내 {keywords: 한도, cut: [적용 안 된 단어], pre: 사전규격 신청했지만 빠짐, results: 낙찰결과 받음}
    user = 이 기기로 로그인한 사람 (없으면 대표) → me·users"""
    m = bizone.plan_limit(bizone._member(rec, 0))
    lim = m.get("limited") or {}
    user = user or (bizone.member_users(rec) or [None])[0]
    return {"users": _users_info(rec, user),
            "me": {"name": (user or {}).get("name", ""), "owner": bool(user and user.get("owner")),
                   "email": mail.mask_email((user or {}).get("email", ""))},"code": rec.get("code", ""), "name": rec.get("name", ""), "bizno": _digits(rec.get("bizno")),
            "phone": _digits(rec.get("phone")), "email": mail.mask_email(rec.get("email", "")),
            "plan": rec.get("plan", "") or "무료", "joined": str(rec.get("joined", ""))[:10], "lastDay": _last_day(rec),
            "renewUrl": RENEW_URL, "include": m["include"], "all": m["all"], "exclude": m["exclude"],
            "kinds": m["kinds"], "pre": m["pre"], "amount": rec.get("amount", ""), "conditionError": m.get("error", ""),
            "limits": {"free": not m["results"], "keywords": bizone.FREE_KEYWORDS if not m["results"] else None,
                       "cut": lim.get("keywords", []), "pre": bool(lim.get("pre")), "results": m["results"]}}


# ======================================================================= 공고
def _day_index(day):
    """그날 원본에서 필요한 칸만 뽑은 사본 {received, bids, pres, awards} — 원본 수정 시각이 바뀌면 다시 만듦"""
    srcs = [os.path.join(bizone.data_dir(), sub, day + ".json") for sub in ("bids", "prespec", "award")]
    # 수정 시각 + 크기 (매시간 수집으로 같은 날 원본이 계속 바뀜 — 같은 초에 바뀌어도 크기로 알아챔)
    sig = [[int(os.path.getmtime(p)), os.path.getsize(p)] if os.path.isfile(p) else 0 for p in srcs]
    if not any(sig):
        return None
    sig.append(INDEX_V)                              # 뽑는 칸(*_KEYS)이 바뀌면 사본 다시 만들기
    idx_dir = _p("app_index")
    path = os.path.join(idx_dir, day + ".json")
    cached = bizone._jread(path, None)
    if cached and cached.get("sig") == sig:
        return cached
    out = {"sig": sig, "received": "", "bids": [], "pres": [], "awards": []}
    ends = []
    for p, key, keys in ((srcs[0], "bids", BID_KEYS), (srcs[1], "pres", PRE_KEYS), (srcs[2], "awards", AWARD_KEYS)):
        raw = bizone._jread(p, None)
        if not raw:
            continue
        end = str((raw.get("period") or ["", ""])[-1])
        if re.fullmatch(r"\d{12}", end):
            ends.append(end)
        out[key] = [{k: it.get(k) for k in keys if it.get(k) not in (None, "")} for it in raw.get("items", [])]
        if key == "bids":                            # 예전 방위사업청 공고 주소 → 그 공고만 걸러진 목록 (2026-12-07)
            out[key] = [others.fix_d2b_url(it) for it in out[key]]
    if ends:                                         # 받은 시각 = 수집 기간 끝 (예약 실행 시각)
        e = max(ends)
        out["received"] = "%s-%s-%s %s:%s" % (e[:4], e[4:6], e[6:8], e[8:10], e[10:12])
    _stamp_got(out, cached)
    os.makedirs(idx_dir, exist_ok=True)
    bizone._jwrite(path, out)
    for old in sorted(n for n in os.listdir(idx_dir) if n.endswith(".json"))[:-(MAX_DAYS + 2)]:
        try:
            os.remove(os.path.join(idx_dir, old))
        except OSError:
            pass
    return out


_GOT_KEYS = {"bids": (("bidNtceNo", "bidNtceOrd"), "bidNtceDt"), "pres": (("bfSpecRgstNo",), "rcptDt"),
             "awards": (("bidNtceNo", "bidNtceOrd", "bidClsfcNo", "rbidNo"), "")}


def _stamp_got(out, cached):
    """공고마다 처음 들어온 시각 `_got` — 매시간 수집이 그날 원본을 통째로 다시 써서 received(마지막 수집 시각)만으론
    앱에 전부 같은 시각으로 보였음(2026-12-04). 이전 사본의 `_got` 을 이어받고, 새로 생긴 공고는 이번 수집 시각.
    이전 사본에 `_got` 이 없으면(처음 만들 때·배포 직후) 공고 게시 시각으로 짐작 (그날 안·이번 수집 시각보다 늦지 않게)"""
    rec = out["received"]
    for key, (fields, posted_k) in _GOT_KEYS.items():
        old_items = (cached or {}).get(key) or []
        prev = {tuple(str(x.get(f, "")) for f in fields): x["_got"] for x in old_items if x.get("_got")}
        stamped = bool(prev) or any(x.get("_got") for k in _GOT_KEYS for x in (cached or {}).get(k) or [])
        for it in out[key]:
            got = prev.get(tuple(str(it.get(f, "")) for f in fields))
            if not got:
                got = rec
                ps = _t(it.get(posted_k)) if posted_k else ""
                if not stamped and rec and re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d$", ps) and ps[:10] == rec[:10] and ps < rec:
                    got = ps
            if got:
                it["_got"] = got


def _t(s):
    """'2026-12-01 10:58:04' → '2026-12-01 10:58' (형식이 다르면 그대로)"""
    s = str(s or "").strip()
    return s[:16] if re.match(r"^\d{4}-\d\d-\d\d \d\d:\d\d", s) else s


def _days(n, today=None):
    names = []
    for sub in ("bids", "prespec", "award"):
        try:
            names += os.listdir(os.path.join(bizone.data_dir(), sub))
        except OSError:
            pass
    since = ((today or datetime.date.today()) - datetime.timedelta(days=n - 1)).strftime("%Y%m%d")
    return sorted({x[:8] for x in names if re.fullmatch(r"\d{8}\.json", x) and x[:8] >= since}, reverse=True)


def bid_item(it, hits, received):
    """입찰공고 원본 한 줄 → 앱 공고 모양 (notices · 즐겨찾기 알림 favorites 가 같이 씀)"""
    return {"id": "b:%s-%s" % (it.get("bidNtceNo", ""), it.get("bidNtceOrd") or "000"), "kind": "bid", "cat": it.get("_구분", ""),
            "title": str(it.get("bidNtceNm", "")).strip(),
            "agency": it.get("ntceInsttNm", ""), "demand": it.get("dminsttNm", ""),
            "no": notice_no(it), "source": it.get("_출처") or "나라장터",
            "amount": bizone.item_amount(it) or None, "method": it.get("cntrctCnclsMthdNm", ""),
            "deadline": _t(it.get("bidClseDt")), "opening": _t(it.get("opengDt")), "posted": _t(it.get("bidNtceDt")),
            "keywords": [h for h in hits if h != "*"], "received": received or _t(it.get("bidNtceDt")),
            "url": it.get("bidNtceDtlUrl") if str(it.get("bidNtceDtlUrl", "")).startswith("https://") else G2B,
            "d2b": it.get("_d2b") or ""}                       # 방위사업청: 앱 안에서 상세를 바로 여는 값


def pre_item(it, hits, received):
    """사전규격 원본 한 줄 → 앱 공고 모양 (notices · 즐겨찾기 '비슷한 공고' 알림이 같이 씀)"""
    url = bizone.fix_url(it.get("specDocFileUrl1", ""))
    return {"id": "p:%s" % it.get("bfSpecRgstNo", ""), "kind": "pre", "cat": it.get("_구분", ""),
            "title": str(it.get("prdctClsfcNoNm", "")).strip(),
            "agency": it.get("orderInsttNm", ""), "demand": it.get("rlDminsttNm", ""),
            "no": notice_no(it), "source": it.get("_출처") or "나라장터", "amount": bizone.item_amount(it) or None, "method": "",
            "deadline": _t(it.get("opninRgstClseDt")), "opening": "", "posted": _t(it.get("rcptDt")),
            "keywords": [h for h in hits if h != "*"], "received": received or _t(it.get("rcptDt")),
            "url": url if url.startswith("https://") else G2B}


def result_id(it):
    return "r:%s-%s-%s-%s" % (it.get("bidNtceNo", ""), it.get("bidNtceOrd", ""), it.get("bidClsfcNo", ""), it.get("rbidNo", ""))


def result_item(it, hits, received, bid_url=None):
    """낙찰정보 원본 한 줄 → 앱 개찰결과 모양 (notices · 경쟁사 낙찰 알림 rivals 가 같이 씀)"""
    return {"id": result_id(it), "kind": "result", "cat": it.get("_구분", ""), "title": str(it.get("bidNtceNm", "")).strip(),
            "agency": it.get("ntceInsttNm") or it.get("dminsttNm", ""), "demand": it.get("dminsttNm", ""),
            "no": notice_no(it), "source": it.get("_출처") or "나라장터",
            "amount": bizone.item_amount(it) or None, "rate": _num(it.get("sucsfbidRate")),
            "winner": str(it.get("bidwinnrNm", "")).strip(), "winnerBizno": _digits(it.get("bidwinnrBizno")),
            "bidders": _int(it.get("prtcptCnum")),
            "method": "", "deadline": "", "opening": _t(it.get("rlOpengDt")), "posted": _t(it.get("rlOpengDt")),
            "keywords": [h for h in hits if h != "*"], "received": received,
            "url": (bid_url or {}).get((str(it.get("bidNtceNo", "")), str(it.get("bidNtceOrd", ""))))
                   or (it.get("bidNtceDtlUrl") if it.get("_출처") else "")      # LH·방위사업청 낙찰은 기관 링크
                   or (G2B if it.get("_출처") else bid_link(it.get("bidNtceNo"), it.get("bidNtceOrd")))}


def notices(rec, days=DEFAULT_DAYS, today=None):
    """회원 조건에 맞는 최근 days 일 공고 (최신 수집일 먼저, 같은 날은 마감 빠른 순) — 무료 요금제 제한(plan_limit) 적용"""
    m = bizone.plan_limit(bizone._member(rec, 0))
    if m.get("error"):
        return [], m["error"]
    out, seen = [], set()
    for day in _days(days, today):
        idx = _day_index(day)
        if not idx:
            continue
        got = []
        for it in idx["bids"]:
            hits = bizone.match(m, it, "bidNtceNm")
            if hits is None:
                continue
            nid = "b:%s-%s" % (it.get("bidNtceNo", ""), it.get("bidNtceOrd", "000"))
            if nid in seen:
                continue
            seen.add(nid)
            got.append(bid_item(it, hits, it.get("_got") or idx["received"]))
        if m["pre"]:
            for it in idx["pres"]:
                hits = bizone.match(m, it, "prdctClsfcNoNm")
                if hits is None:
                    continue
                nid = "p:%s" % it.get("bfSpecRgstNo", "")
                if nid in seen:
                    continue
                seen.add(nid)
                got.append(pre_item(it, hits, it.get("_got") or idx["received"]))
        got.sort(key=lambda x: (x["deadline"] or "9999", x["id"]))
        res = []
        bid_url = {(str(b.get("bidNtceNo", "")), str(b.get("bidNtceOrd", ""))): b.get("bidNtceDtlUrl") for b in idx["bids"]
                   if str(b.get("bidNtceDtlUrl", "")).startswith("https://")} if m["results"] else {}
        for it in (idx.get("awards", []) if m["results"] else []):   # 개찰결과 — 금액 조건은 낙찰금액(bizone.AMOUNT_KEYS)
            hits = bizone.match(m, it, "bidNtceNm")
            if hits is None:
                continue
            nid = result_id(it)
            if nid in seen:
                continue
            seen.add(nid)
            res.append(result_item(it, hits, it.get("_got") or idx["received"], bid_url))
        res.sort(key=lambda x: (x["opening"], x["id"]), reverse=True)   # 최근 개찰 먼저
        out += got + res
    return out, ""


TOP_N, TOP_DAYS = 10, 3
TOP_MAX_LEFT = 30                               # 마감이 30일 넘게 남은 공고(조달청 단가계약 등 수년짜리)는 홈페이지 TOP 10 에서 뺌


def public_top(n=TOP_N, days=TOP_DAYS, now=None):
    """홈페이지 '실시간 예시' — 최근 수집분 중 마감이 안 지났고 30일 안에 끝나는 입찰공고·사전규격을 금액 큰 순으로 n건.
    공개 공고 정보만(회원 정보 없음). 로그인 없이 GET api/public/top"""
    now_s = (now or datetime.datetime.now()).strftime("%Y-%m-%d %H:%M")
    max_s = ((now or datetime.datetime.now()) + datetime.timedelta(days=TOP_MAX_LEFT)).strftime("%Y-%m-%d 23:59")
    items, seen, updated = [], set(), ""
    for day in _days(days, (now or datetime.datetime.now()).date()):
        idx = _day_index(day)
        if not idx:
            continue
        updated = max(updated, idx.get("received", ""))
        for kind, key, title_k, agency_k, dl_k, id_f in (
                ("bid", "bids", "bidNtceNm", "ntceInsttNm", "bidClseDt",
                 lambda it: "b:%s-%s" % (it.get("bidNtceNo", ""), it.get("bidNtceOrd", "000"))),
                ("pre", "pres", "prdctClsfcNoNm", "orderInsttNm", "opninRgstClseDt",
                 lambda it: "p:%s" % it.get("bfSpecRgstNo", ""))):
            for it in idx.get(key, []):
                nid = id_f(it)
                amount = bizone.item_amount(it) or 0
                deadline = _t(it.get(dl_k))
                title = " ".join(str(it.get(title_k, "")).split())
                if nid in seen or amount <= 0 or not title or not re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d$", deadline) or deadline <= now_s or deadline > max_s:
                    continue
                seen.add(nid)
                items.append({"kind": kind, "cat": it.get("_구분", ""), "title": title[:120],
                              "agency": str(it.get(agency_k, "")).strip()[:60], "amount": int(amount), "deadline": deadline,
                              "source": it.get("_출처") or "나라장터"})
    items.sort(key=lambda x: (-x["amount"], x["deadline"]))
    return {"ok": True, "items": items[:n], "updated": updated}


def _num(v):
    try:
        f = float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return round(f, 3) if f > 0 else None


def _int(v):
    f = _num(v)
    return int(f) if f else None


# ======================================================================= 관심 조건 변경 (앱 설정)
COND_RATE = (10, 3600)                          # 회원당 1시간 10회


def update_conditions(na, r, rec, user=None):
    """앱에서 관심 조건(포함·제외 단어, 공고 구분, 사전규격) 바꾸기 → members.xlsx 그 회원 줄만 고침.
    홈페이지 신청과 같은 검사(na._word_list·SIGNUP_KINDS). 포함 '*' = 전부 받기. 이름·연락처·이메일은 못 바꿈"""
    b = r.body if isinstance(r.body, dict) else {}
    include, exclude = na._word_list(b.get("include")), na._word_list(b.get("exclude"))
    raw = b.get("kinds")
    picked = [str(k).strip() for k in (raw if isinstance(raw, list) else re.split(r"[,，]", str(raw or "")))][:10]
    picked = [k for k in picked if k]
    if not include:
        return "400 Bad Request", {"ok": False, "error": "관심 키워드를 하나 이상 입력해 주세요."}
    if not picked or any(k not in na.SIGNUP_KINDS for k in picked):
        return "400 Bad Request", {"ok": False, "error": "공고 구분(용역·물품·공사)을 하나 이상 골라 주세요."}
    kinds = ", ".join(k for k in na.SIGNUP_KINDS if k in picked)
    pre = "Y" if b.get("pre") is True else "N"
    bizno = _digits(rec.get("bizno"))
    with na.locked():
        if not _rate_ok(na, [("cond:" + bizno, COND_RATE)]):
            return na.TOO_MANY
        cur = find_member(bizno)
        if not cur:
            return "404 Not Found", {"ok": False, "error": "가입 정보를 찾을 수 없어요.", "login": True}
        err = bizone.free_keyword_error(include, cur.get("plan", ""))
        if err:
            return "400 Bad Request", {"ok": False, "error": err}
        bizone.add_member({"bizno": cur.get("bizno", ""), "include": include, "exclude": exclude,
                           "kinds": kinds, "pre": pre})
        new = find_member(bizno)
    try:
        na.alert("[원픽] 앱에서 조건 변경 ✏️\n%s · %s\n구분: %s · 사전규격 %s\n포함: %s%s\n회원번호 %s"
                 % (new.get("name", ""), (user or {}).get("name") or new.get("person", ""), kinds, pre, include,
                    ("\n제외: " + exclude) if exclude else "", new.get("code", "")))
    except Exception:
        pass
    return "200 OK", {"ok": True, "member": member_info(new, user)}


# ======================================================================= 라우터
def route(na, r, a):
    """(HTTP 상태, 응답 dict). a = 'app/' 뒤 경로"""
    if a == "code" and r.method == "POST":
        return request_code(na, r)
    if a == "verify" and r.method == "POST":
        return verify_code(na, r)
    th, dev, rec = device(na, r)
    if th is None:
        return rec
    user = _user_of(rec, dev)
    if a == "me" and r.method == "GET":
        return "200 OK", {"ok": True, "member": member_info(rec, user), "review": bool(dev.get("review"))}
    if a in ("users/add", "users/remove") and r.method == "POST":
        return change_users(na, r, rec, user, a.endswith("/add"))
    if a == "status" and r.method == "GET":       # 서비스 공지 + 응답 없는 원문 사이트 (notice.py, 2026-12-07)
        import notice
        return "200 OK", notice.for_app(na)
    if a == "notices" and r.method == "GET":
        try:
            days = max(1, min(MAX_DAYS, int(r.qs.get("days") or DEFAULT_DAYS)))
        except ValueError:
            days = DEFAULT_DAYS
        items, warn = notices(rec, days)
        return "200 OK", {"ok": True, "days": days, "items": items, "warning": warn,
                          "updated": max([x["received"] for x in items] + [""])}
    if a == "agency" and r.method == "GET":       # 발주기관 통계 (agency.py) — 무료 요금제는 낙찰 경향·업체 잠김
        name = " ".join(str(r.qs.get("name") or "").split())
        if not name or len(name) > 80:
            return "400 Bad Request", {"ok": False, "error": "기관 이름이 필요합니다."}
        import agency
        return "200 OK", agency.stats(name, bool(bizone.plan_limit(bizone._member(rec, 0)).get("results")))
    if a == "company" and r.method == "GET":      # 낙찰업체 통계 (agency.py) — 월간·연간 전용. mine=1 = 로그인한 회사
        bizno = _digits(rec.get("bizno")) if r.qs.get("mine") == "1" else _digits(r.qs.get("bizno"))
        name = " ".join(str(r.qs.get("name") or "").split())
        if not (bizno or name) or len(bizno) > 13 or len(name) > 60:
            return "400 Bad Request", {"ok": False, "error": "업체 사업자번호나 이름이 필요합니다."}
        import agency
        return "200 OK", agency.company_stats(bizno, name, bool(bizone.plan_limit(bizone._member(rec, 0)).get("results")))
    if a == "fcm" and r.method == "POST":
        tok = r.s("token")
        if tok and not re.fullmatch(r"[A-Za-z0-9_:\-]{20,300}", tok):
            return "400 Bad Request", {"ok": False, "error": "잘못된 푸시 토큰입니다."}
        with na.locked():
            devs = na.jread(_p("app_devices.json"), {})
            if th in devs:
                devs[th]["fcm"] = tok
                devs[th]["push"] = bool(r.body.get("enabled", True)) if isinstance(r.body, dict) else True
                na.jwrite(_p("app_devices.json"), devs)
        return "200 OK", {"ok": True}
    if a == "favorites":                          # 알림 받는 즐겨찾기 (favorites.py, 2026-12-09) — 사람마다 따로
        import favorites
        phone = (user or {}).get("phone") or dev.get("phone") or rec.get("phone")
        if r.method == "GET":
            return "200 OK", favorites.state(na, rec.get("bizno"), phone)
        if r.method == "POST":
            return favorites.save(na, rec.get("bizno"), phone, (r.body or {}).get("items") if isinstance(r.body, dict) else None)
    if a.startswith("rivals"):                    # 경쟁사 낙찰 알림 (rivals.py, 2026-12-10) — 회사 단위, 월간·연간
        import rivals
        if a == "rivals" and r.method == "GET":
            return "200 OK", rivals.state(na, rec)
        if a in ("rivals/search", "rivals/suggest") and r.method == "GET":
            if not rivals.max_for(rec):
                return "403 Forbidden", {"ok": False, "locked": True, "renew": RENEW_URL,
                                         "error": "경쟁사 낙찰 알림은 월간·연간 요금제에서 쓸 수 있어요."}
            with na.locked():
                if not _rate_ok(na, [("rivals:" + _digits(rec.get("bizno")), RIVAL_RATE)]):
                    return na.TOO_MANY
            if a.endswith("search"):
                return "200 OK", rivals.search(r.qs.get("q") or "", _digits(rec.get("bizno")))
            have = set(rivals._rec_of(na, rec.get("bizno")))
            return "200 OK", {"ok": True, "items": rivals.suggest(rec, have)}
        if a == "rivals/add" and r.method == "POST":
            return rivals.add(na, rec, r.s("key"), r.s("name"), by=(user or {}).get("name") or "")
        if a == "rivals/remove" and r.method == "POST":
            return rivals.remove(na, rec, r.s("key"))
    if a.startswith("support"):                   # 고객센터 FAQ + 1:1 문의 (support.py, 2026-12-10) — 본인 문의만
        import support
        phone = (user or {}).get("phone") or dev.get("phone") or rec.get("phone")
        who = dict(user or {}, phone=phone)
        if a == "support" and r.method == "GET":
            return "200 OK", support.app_state(na, rec.get("bizno"), phone)
        if r.method == "POST" and a in ("support/ask", "support/reply"):
            if a.endswith("ask"):
                st, out, msg = support.ask(na, rec, who, r.s("cat"), (r.body or {}).get("text") if isinstance(r.body, dict) else "")
            else:
                st, out, msg = support.reply(na, rec, who, r.s("id"), (r.body or {}).get("text") if isinstance(r.body, dict) else "")
            if msg:
                try:
                    na.alert(msg, na.admin_url(r) + "#support")
                except Exception:
                    pass
            return st, out
        if r.method == "POST" and a in ("support/read", "support/close"):
            return support.mark(na, rec, who, r.s("id"), close=a.endswith("close"))
    if a == "conditions" and r.method == "POST":
        return update_conditions(na, r, rec, user)
    if a == "logout" and r.method == "POST":
        with na.locked():
            devs = na.jread(_p("app_devices.json"), {})
            devs.pop(th, None)
            na.jwrite(_p("app_devices.json"), devs)
        return "200 OK", {"ok": True}
    return "404 Not Found", {"ok": False, "error": "없는 기능입니다."}


# ======================================================================= 함께 쓰는 사람 (앱 설정)
def change_users(na, r, rec, user, add):
    """대표만: POST app/users/add {name, phone, email} / app/users/remove {id} → member 응답(= me)"""
    if not (user and user.get("owner")):
        return "403 Forbidden", {"ok": False, "error": "함께 쓰는 사람은 회사 대표(가입자)만 바꿀 수 있어요."}
    code = rec.get("code", "")
    with na.locked():
        if not _rate_ok(na, [("users:" + code, USERS_RATE)]):
            return na.TOO_MANY
    if add:
        email = r.s("email")
        if not mail.EMAIL_RE.match(email):
            return "400 Bad Request", {"ok": False, "error": "이메일 주소를 확인해 주세요. 로그인 인증번호를 이 주소로 보내요."}
        with na.locked():
            u, err = bizone.add_user(rec, r.s("name"), r.s("phone"), email, by="앱(대표)")
        if err:
            return "400 Bad Request", {"ok": False, "error": err}
        what = "추가 ➕"
    else:
        with na.locked():
            u = bizone.remove_user(rec, r.s("id"))
        if not u:
            return "404 Not Found", {"ok": False, "error": "없는 사용자예요. 새로고침해 주세요."}
        drop_devices(na, rec.get("bizno"), u["phone"])
        what = "삭제 ➖"
    try:
        na.alert("[원픽] 함께 쓰는 사람 %s\n%s (%s)\n%s" % (what, rec.get("name", ""), code, u["name"]))
    except Exception:
        pass
    return "200 OK", {"ok": True, "member": member_info(rec, user)}


# ======================================================================= 푸시 (fcm.py)
def _push_targets(na, code=None, today=None):
    """[(토큰 해시, 기기 기록, 회원 줄)] — FCM 토큰 있고 알림 켠 기기, 사용 중인 회원만"""
    out, members = [], {}
    for th, dev in na.jread(_p("app_devices.json"), {}).items():
        if not dev.get("fcm") or dev.get("push") is False or (code and dev.get("code") != code):
            continue
        if dev["bizno"] not in members:
            members[dev["bizno"]] = find_member(dev["bizno"])
        rec = members[dev["bizno"]]
        if rec and not member_state(rec, today):           # 해지·중지·이용기간 끝난 회원은 메일처럼 푸시도 멈춤
            user = _user_of(rec, dev)
            if user and user["active"]:                    # 함께 쓰기에서 빠졌거나 인원 초과로 쉬는 사람은 안 보냄
                out.append((th, dev, rec))
    return out


def _drop_tokens(na, ths):
    """앱 삭제·토큰 만료된 기기의 FCM 토큰 지움 (로그인은 유지)"""
    if not ths:
        return
    with na.locked():
        devs = na.jread(_p("app_devices.json"), {})
        for th in ths:
            if th in devs:
                devs[th]["fcm"] = ""
        na.jwrite(_p("app_devices.json"), devs)


PUSH_IDS_MAX = 3000   # FCM data 는 4KB 까지 — 공고 id 는 이 글자 수만큼만 (넘치면 앞쪽만)


def push_ids(items):
    """푸시에 실어 보내는 공고 id (쉼표로). 앱은 알림을 눌러 열면 이 공고들을 NEW 로 표시
    → 푸시 'N건'과 앱 '새 공고 N건'이 같아짐 (2026-12-07)"""
    out, n = [], 0
    for x in items:
        n += len(x["id"]) + 1
        if n > PUSH_IDS_MAX:
            break
        out.append(x["id"])
    return ",".join(out)


def push_daily(na, today=None):
    """예약 수집 뒤: 오늘 수집분 중 회원 조건에 맞는 공고가 있으면 회원 기기로 '오늘 맞춤 공고 N건'. 같은 날 두 번 안 보냄"""
    import fcm
    today = today or datetime.date.today()
    day = today.strftime("%Y%m%d")
    res = {"day": day, "devices": 0, "sent": 0, "gone": 0, "errors": [], "skipped": 0}
    if not fcm.configured():
        res["error"] = "앱 푸시 미설정"
        return res
    state = na.jread(_p("app_push.json"), {})
    state = {k: v for k, v in state.items() if v >= (today - datetime.timedelta(days=7)).strftime("%Y%m%d")}
    gone, cache = [], {}
    for th, dev, rec in _push_targets(na, today=today):
        res["devices"] += 1
        if state.get(th) == day:
            res["skipped"] += 1
            continue
        if rec.get("code") not in cache:
            items, _ = notices(rec, 1, today)
            cache[rec.get("code")] = [x for x in items if x["received"][:10] == today.isoformat() and x["kind"] != "result"]
        items = cache[rec.get("code")]
        if not items:
            continue
        title = "오늘 맞춤 공고 %d건" % len(items)
        body = items[0]["title"] + (" 외 %d건" % (len(items) - 1) if len(items) > 1 else "")
        try:
            r = fcm.send(dev["fcm"], title, body, {"type": "daily", "day": day, "count": len(items), "ids": push_ids(items)})
        except fcm.FcmError as e:
            res["errors"].append(str(e)[:120])
            if len(res["errors"]) >= 3:                  # 설정 문제면 계속 해도 다 실패 → 멈춤
                break
            continue
        if r == "gone":
            gone.append(th)
            res["gone"] += 1
        else:
            res["sent"] += 1
            state[th] = day
    _drop_tokens(na, gone)
    with na.locked():
        na.jwrite(_p("app_push.json"), state)
    fcm._note(last_daily={k: res[k] for k in ("day", "devices", "sent", "gone", "skipped")})
    return res


PUSH_NEW_FILE = "app_push_new.json"   # data/ — 기기별 그날 이미 알린 공고 id {토큰 해시: {"day": YYYYMMDD, "ids": [...]}}


def _closed(x, now):
    """이미 마감 시각이 지난 공고 (정정·취소 차수나 늦게 올라온 수의계약) — 새 공고 푸시에서 뺌 (12-10)"""
    d = x.get("deadline") or ""
    return len(d) == 16 and d < now


def push_new(na, today=None):
    """매시간·저녁 수집 뒤: 오늘 수집분 중 이 기기에 아직 안 알린 맞춤 공고만 '새 맞춤 공고 N건'.
    같은 공고는 하루 한 번만 (새 공고가 없으면 안 보냄). 결과 요약 dict"""
    import fcm
    today = today or datetime.date.today()
    day = today.strftime("%Y%m%d")
    res = {"day": day, "devices": 0, "sent": 0, "new": 0, "gone": 0, "errors": [], "skipped": 0}
    _day_index(day)                     # 매 수집 뒤 사본을 갱신해야 공고별 처음 들어온 시각(_got)이 그 수집 시각으로 남음
    try:                                # 즐겨찾기 알림: 정정·취소·본공고·개찰결과 (FCM 미설정이어도 메일용 기록은 남김)
        import favorites
        res["fav"] = favorites.check(na, today)
        res["fav"]["errors"] = res["fav"]["errors"][:3]
    except Exception as e:              # 알림이 실패해도 새 공고 푸시는 그대로
        res["fav"] = {"error": "%s: %s" % (type(e).__name__, str(e)[:160])}
    try:                                # 경쟁사 낙찰 알림 (rivals.py, 2026-12-10)
        import rivals
        res["rival"] = rivals.check(na, today)
        res["rival"]["errors"] = res["rival"]["errors"][:3]
    except Exception as e:
        res["rival"] = {"error": "%s: %s" % (type(e).__name__, str(e)[:160])}
    if not fcm.configured():
        res["error"] = "앱 푸시 미설정"
        return res
    state = {k: v for k, v in na.jread(_p(PUSH_NEW_FILE), {}).items() if isinstance(v, dict) and v.get("day") == day}
    gone, cache = [], {}
    for th, dev, rec in _push_targets(na, today=today):
        res["devices"] += 1
        if rec.get("code") not in cache:
            items, _ = notices(rec, 1, today)
            cache[rec.get("code")] = [x for x in items if x["received"][:10] == today.isoformat() and x["kind"] != "result"]
        done = set(state.get(th, {}).get("ids", []))
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        items = [x for x in cache[rec.get("code")] if x["id"] not in done and not _closed(x, now)]
        if not items:
            res["skipped"] += 1
            continue
        title = "새 맞춤 공고 %d건" % len(items)
        body = items[0]["title"] + (" 외 %d건" % (len(items) - 1) if len(items) > 1 else "")
        try:
            r = fcm.send(dev["fcm"], title, body, {"type": "new", "day": day, "count": len(items), "ids": push_ids(items)})
        except fcm.FcmError as e:
            res["errors"].append(str(e)[:120])
            if len(res["errors"]) >= 3:                  # 설정 문제면 계속 해도 다 실패 → 멈춤
                break
            continue
        if r == "gone":
            gone.append(th)
            res["gone"] += 1
        else:
            res["sent"] += 1
            res["new"] += len(items)
            state[th] = {"day": day, "ids": sorted(done | {x["id"] for x in items})}
    _drop_tokens(na, gone)
    with na.locked():
        na.jwrite(_p(PUSH_NEW_FILE), state)
    fcm._note(last_daily={k: res[k] for k in ("day", "devices", "sent", "gone", "skipped")})
    return res


def push_test(na, code):
    """관리자 '시험 푸시': 회원코드의 기기들로. (보낸 수, 오류 문구)"""
    import fcm
    targets = _push_targets(na, code)
    if not targets:
        return 0, "이 회원은 알림을 받을 수 있는 앱 기기가 없습니다. (앱 로그인 + 알림 허용 필요)"
    sent, gone = 0, []
    for th, dev, rec in targets:
        try:
            r = fcm.send(dev["fcm"], "원픽 시험 알림", "%s님, 앱 푸시가 잘 연결됐어요." % (rec.get("name") or "회원"),
                         {"type": "test"})
        except fcm.FcmError as e:
            return sent, str(e)
        if r == "gone":
            gone.append(th)
        else:
            sent += 1
    _drop_tokens(na, gone)
    return sent, "" if sent else "기기 토큰이 만료됐습니다. 앱을 한 번 열면 다시 등록됩니다."


def push_stats(na):
    devs = na.jread(_p("app_devices.json"), {}).values()
    return {"devices": len(devs), "withToken": sum(1 for d in devs if d.get("fcm")),
            "pushOn": sum(1 for d in devs if d.get("fcm") and d.get("push") is not False),
            "members": len({d.get("code") for d in devs})}


def devices_for(code):
    """관리자용: 회원코드의 등록 기기 수"""
    return sum(1 for v in bizone._jread(_p("app_devices.json"), {}).values() if v.get("code") == code)
