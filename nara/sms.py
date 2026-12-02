# -*- coding: utf-8 -*-
"""
문자 발송 (솔라피 SOLAPI, https://solapi.com) — 무료 기간이 끝난 회원 담당자에게 안내 문자. 표준 라이브러리만 사용

- 설정은 관리자 페이지 '💬 문자 발송' 탭에서 저장 → data/sms.json (웹 공개 안 됨, 600)
  {api_key, api_secret, sender, template, last_sent, last_error}
- API Secret 은 status()·오류 문구에 절대 나오지 않음
- 솔라피: 가입 → 충전 → [발신번호 관리]에서 보내는 번호 등록(법적 의무) → [API Key 관리]에서 키 발급
- 인증: Authorization: HMAC-SHA256 apiKey=, date=, salt=, signature=hex(HMAC_SHA256(secret, date+salt))
- 90바이트가 넘으면 솔라피가 알아서 장문(LMS)으로 보냄
"""
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request

API = "https://api.solapi.com/messages/v4/send"
TIMEOUT = 12
KEY_RE = re.compile(r"^[A-Za-z0-9]{10,40}$")
SECRET_RE = re.compile(r"^[A-Za-z0-9]{20,80}$")
PHONE_RE = re.compile(r"^01[016789]\d{7,8}$")
SENDER_RE = re.compile(r"^0\d{7,11}$|^1[5-9]\d{6}$")   # 일반 전화·휴대폰·대표번호(1588 등)
MAX_TEXT = 1000

DEFAULT_TEMPLATE = ("[Bizone] {사업명} {이름}님, 무료 이용기간(1개월)이 끝나 {중지일}부터 조달정보 알림 발송이 중지되었습니다.\n"
                    "계속 받아보시려면 월간(9,900원)·연간(99,000원) 플랜으로 전환해 주세요.\n"
                    "문의·전환: https://bizone.dscloud.biz")


class SmsError(Exception):
    pass


def _path():
    return os.path.join(os.environ.get("NARA_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"),
                        "sms.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(d):
    p = _path()
    tmp = "%s.%s.tmp" % (p, secrets.token_hex(4))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def digits(v):
    return re.sub(r"\D", "", str(v or ""))


def configured():
    d = load()
    return bool(d.get("api_key") and d.get("api_secret") and d.get("sender"))


def template():
    return load().get("template") or DEFAULT_TEMPLATE


def set_config(body):
    """관리자 페이지 저장. Secret 을 비우면 기존 값 유지(같은 키일 때만). 오류 문구 또는 ''"""
    old = load()
    key = str(body.get("api_key", "") or "").strip() or old.get("api_key", "")   # 비우면 저장된 키 유지
    secret = str(body.get("api_secret", "") or "").strip()
    sender = digits(body.get("sender"))
    tpl = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", str(body.get("template", "") or "")).strip()[:MAX_TEXT]
    if not KEY_RE.match(key):
        return "API Key 를 확인하세요. (솔라피 [API Key 관리]의 API Key)"
    if secret and not SECRET_RE.match(secret):
        return "API Secret 을 확인하세요."
    if not secret and (key != old.get("api_key") or not old.get("api_secret")):
        return "API Secret 을 넣어 주세요."
    if not SENDER_RE.match(sender):
        return "발신번호를 확인하세요. (솔라피에 등록한 번호, 예: 01012345678)"
    d = {"api_key": key, "api_secret": secret or old.get("api_secret", ""), "sender": sender,
         "template": "" if tpl == DEFAULT_TEMPLATE else tpl}
    for k in ("last_sent", "last_error"):
        if old.get(k):
            d[k] = old[k]
    save(d)
    return ""


def status():
    d = load()
    k = d.get("api_key", "")
    return {"configured": configured(), "apiKey": (k[:4] + "*" * max(4, len(k) - 4)) if k else "",
            "hasSecret": bool(d.get("api_secret")), "sender": d.get("sender", ""),
            "template": template(), "defaultTemplate": DEFAULT_TEMPLATE,
            "lastSent": d.get("last_sent", ""), "lastError": d.get("last_error", "")}


def fill(tpl, m, until=""):
    """{사업명} {이름} {중지일} {회원코드} 채우기"""
    vals = {"사업명": m.get("name", ""), "이름": m.get("person", ""), "중지일": until, "회원코드": m.get("code", "")}
    return re.sub(r"\{(사업명|이름|중지일|회원코드)\}", lambda x: str(vals[x.group(1)] or ""), tpl).strip()


def _auth(d):
    date = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    salt = secrets.token_hex(16)
    sig = hmac.new(d["api_secret"].encode(), (date + salt).encode(), hashlib.sha256).hexdigest()
    return "HMAC-SHA256 apiKey=%s, date=%s, salt=%s, signature=%s" % (d["api_key"], date, salt, sig)


def _hide(msg, d):
    msg = str(msg)
    for k in ("api_secret",):
        if d.get(k):
            msg = msg.replace(d[k], "****")
    return msg[:200]


def _post(d, body):
    """솔라피 호출 → (HTTP 코드, JSON). 테스트에서 바꿔 끼움"""
    req = urllib.request.Request(API, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": _auth(d)})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            return res.status, json.loads(res.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            return e.code, {}


def send(to, text):
    """문자 한 통. 성공하면 메시지 ID, 실패하면 SmsError (Secret 은 가림)"""
    d = load()
    if not configured():
        raise SmsError("문자 발송이 아직 설정되지 않았습니다. '💬 문자 발송' 탭에서 솔라피 키를 저장하세요.")
    to = digits(to)
    if not PHONE_RE.match(to):
        raise SmsError("받는 사람 휴대폰 번호가 올바르지 않습니다.")
    text = str(text or "").strip()
    if not text:
        raise SmsError("보낼 내용이 없습니다.")
    if len(text) > MAX_TEXT:
        raise SmsError("내용이 너무 깁니다. (%d자 이내)" % MAX_TEXT)
    try:
        code, j = _post(d, {"message": {"to": to, "from": d["sender"], "text": text}})
    except (urllib.error.URLError, OSError, ValueError) as e:
        code, j = 0, {"errorMessage": "솔라피 연결 실패: %s" % getattr(e, "reason", e)}
    ok = code == 200 and str(j.get("statusCode", "2000")).startswith("2")
    d = load()
    if not ok:
        err = _hide(j.get("errorMessage") or j.get("statusMessage") or ("HTTP %s" % code), d)
        if code in (401, 403):
            err = "솔라피 인증 실패 — API Key·Secret 을 확인하세요. (%s)" % err
        d["last_error"] = "%s %s" % (time.strftime("%Y-%m-%d %H:%M"), err)
        save(d)
        raise SmsError(err)
    d["last_sent"] = time.strftime("%Y-%m-%d %H:%M:%S")
    d.pop("last_error", None)
    save(d)
    return j.get("messageId", "")
