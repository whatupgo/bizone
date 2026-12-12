# -*- coding: utf-8 -*-
"""
FCM(Firebase Cloud Messaging) HTTP v1 푸시 발송 — 안드로이드 앱 알림. 표준 라이브러리만 사용

- 관리자 페이지 '📱 앱 푸시' 탭에 Firebase '서비스 계정 키'(JSON) 를 붙여넣어 저장 → data/fcm.json (600, 웹 공개 안 됨)
  (Firebase 콘솔 → 프로젝트 설정 → 서비스 계정 → '새 비공개 키 생성')
- 구글 OAuth 액세스 토큰: 서비스 계정 개인키로 JWT(RS256) 서명 → token_uri 로 교환 (1시간, data/fcm_token.json 에 캐시)
  RS256 = RSASSA-PKCS1-v1_5 + SHA-256. NAS 파이썬에 cryptography 가 없어 PEM(PKCS#8/PKCS#1) 을 직접 읽고 pow() 로 서명
- 개인키는 status()·오류 문구에 절대 나오지 않음
"""
import base64
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import privfile  # 비밀 설정 파일 읽기·쓰기 (예약 실행 권한 문제 대응)

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
SEND_URL = "https://fcm.googleapis.com/v1/projects/%s/messages:send"
TIMEOUT = 10
CHANNEL = "notices"          # 앱의 알림 채널 id (BizoneApplication 과 같게)


class FcmError(Exception):
    pass


def _dir():
    return os.environ.get("NARA_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _read(name):
    return privfile.read_json(os.path.join(_dir(), name))


def load_error():
    """fcm.json 을 못 읽은 사유 ('' = 문제 없음)"""
    return privfile.error(os.path.join(_dir(), "fcm.json"))


def _write(name, d):
    p = os.path.join(_dir(), name)
    if not privfile.writable(p):                   # 예약 실행(다른 계정)이 덮어쓰면 웹서비스가 못 읽게 됨 → 건너뜀
        return
    tmp = "%s.%s.tmp" % (p, secrets.token_hex(4))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def load():
    return _read("fcm.json")


# ======================================================================= RSA (PEM 읽기·서명)
def _der(buf, pos):
    """DER 한 덩어리 → (태그, 내용 bytes, 다음 위치)"""
    tag = buf[pos]
    ln = buf[pos + 1]
    pos += 2
    if ln & 0x80:
        n = ln & 0x7F
        ln = int.from_bytes(buf[pos:pos + n], "big")
        pos += n
    return tag, buf[pos:pos + ln], pos + ln


def _seq(body):
    out, pos = [], 0
    while pos < len(body):
        tag, val, pos = _der(body, pos)
        out.append((tag, val))
    return out


def parse_key(pem):
    """PEM 개인키(PKCS#8 'PRIVATE KEY' 또는 PKCS#1 'RSA PRIVATE KEY') → dict(n, e, d, p, q, dp, dq, qi)"""
    m = re.search(r"-----BEGIN (RSA )?PRIVATE KEY-----(.+?)-----END (RSA )?PRIVATE KEY-----", str(pem or ""), re.S)
    if not m:
        raise FcmError("개인키(private_key) 형식이 아닙니다.")
    try:
        der = base64.b64decode(re.sub(r"\s+", "", m.group(2)))
        tag, body, _ = _der(der, 0)
        items = _seq(body)
        if not m.group(1):                                   # PKCS#8: version, 알고리즘, OCTET STRING(PKCS#1)
            if items[2][0] != 0x04:
                raise ValueError("no octet string")
            tag, body, _ = _der(items[2][1], 0)
            items = _seq(body)
        ints = [int.from_bytes(v, "big") for t, v in items if t == 0x02]
        n, e, d, p, q, dp, dq, qi = ints[1:9]
    except (ValueError, IndexError, TypeError) as ex:
        raise FcmError("개인키를 읽지 못했습니다 (%s)." % type(ex).__name__)
    if p * q != n or n.bit_length() < 2048:
        raise FcmError("개인키가 올바른 RSA 2048비트 이상 키가 아닙니다.")
    return {"n": n, "e": e, "d": d, "p": p, "q": q, "dp": dp, "dq": dq, "qi": qi}


_SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")   # DigestInfo 머리 (PKCS#1 v1.5)


def rs256(key, data):
    """RSASSA-PKCS1-v1_5 SHA-256 서명 bytes"""
    k = (key["n"].bit_length() + 7) // 8
    t = _SHA256_INFO + hashlib.sha256(data).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    m = int.from_bytes(em, "big")
    s1, s2 = pow(m, key["dp"], key["p"]), pow(m, key["dq"], key["q"])        # CRT 로 빠르게
    s = s2 + ((key["qi"] * (s1 - s2)) % key["p"]) * key["q"]
    if pow(s, key["e"], key["n"]) != m:                                     # 잘못된 키로 엉뚱한 서명이 나가지 않게
        raise FcmError("서명 확인 실패 — 개인키가 손상됐을 수 있습니다.")
    return s.to_bytes(k, "big")


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=")


def jwt(sa, key, now=None):
    now = int(now or time.time())
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claim = _b64(json.dumps({"iss": sa["client_email"], "scope": SCOPE, "aud": sa["token_uri"],
                             "iat": now, "exp": now + 3600}, separators=(",", ":")).encode())
    msg = head + b"." + claim
    return (msg + b"." + _b64(rs256(key, msg))).decode()


# ======================================================================= 설정
def set_config(text):
    """서비스 계정 JSON(문자열) 확인 후 저장. 오류 문구 또는 ''"""
    try:
        sa = json.loads(text) if isinstance(text, str) else dict(text or {})
    except ValueError:
        return "JSON 형식이 아닙니다. 내려받은 키 파일 내용을 그대로 붙여넣으세요."
    if sa.get("type") != "service_account":
        return "서비스 계정 키가 아닙니다. (google-services.json 은 앱에 넣는 파일이고, 여기는 '서비스 계정 비공개 키'입니다)"
    for k in ("project_id", "client_email", "private_key", "token_uri"):
        if not str(sa.get(k) or "").strip():
            return "키 파일에 %s 가 없습니다." % k
    if not str(sa["token_uri"]).startswith("https://"):
        return "token_uri 가 https 가 아닙니다."
    if not re.fullmatch(r"[a-z0-9\-]{4,40}", sa["project_id"]):
        return "project_id 형식이 이상합니다."
    try:
        parse_key(sa["private_key"])
    except FcmError as e:
        return str(e)
    old = load()
    d = {k: sa[k] for k in ("project_id", "client_email", "private_key", "token_uri", "private_key_id") if k in sa}
    for k in ("last_sent", "last_error", "last_daily"):
        if old.get(k) and old.get("project_id") == d["project_id"]:
            d[k] = old[k]
    d["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _write("fcm.json", d)
    _write("fcm_token.json", {})                     # 키가 바뀌면 토큰도 새로
    return ""


def clear():
    for name in ("fcm.json", "fcm_token.json"):
        try:
            os.remove(os.path.join(_dir(), name))
        except OSError:
            pass


def configured():
    d = load()
    return bool(d.get("project_id") and d.get("private_key"))


def status():
    d = load()
    return {"configured": configured(), "projectId": d.get("project_id", ""), "clientEmail": d.get("client_email", ""),
            "savedAt": d.get("saved_at", ""), "lastSent": d.get("last_sent", ""), "lastError": d.get("last_error", ""),
            "lastDaily": d.get("last_daily", {})}


def _note(**kw):
    d = load()
    if not d:
        return
    for k, v in kw.items():
        if v is None:
            d.pop(k, None)
        else:
            d[k] = v
    _write("fcm.json", d)


# ======================================================================= 호출
def _post(url, body, headers):
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise FcmError("구글 서버에 연결하지 못했습니다: %s" % type(e).__name__)


def access_token(force=False):
    sa = load()
    if not configured():
        raise FcmError("앱 푸시(Firebase 서비스 계정)가 아직 설정되지 않았습니다.")
    cache = _read("fcm_token.json")
    if not force and cache.get("token") and cache.get("exp", 0) > time.time() + 120:
        return cache["token"]
    assertion = jwt(sa, parse_key(sa["private_key"]))
    status_, j = _post(sa["token_uri"], urllib.parse.urlencode(
        {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"})
    if status_ != 200 or not j.get("access_token"):
        msg = str(j.get("error_description") or j.get("error") or "HTTP %s" % status_)[:160]
        raise FcmError("구글 인증 실패: %s (서비스 계정 키가 삭제·변경됐는지 확인하세요)" % msg)
    _write("fcm_token.json", {"token": j["access_token"], "exp": time.time() + int(j.get("expires_in", 3600))})
    return j["access_token"]


def message(token, title, body, data=None):
    return {"message": {"token": token, "notification": {"title": title[:100], "body": body[:240]},
                        "data": {str(k): str(v) for k, v in (data or {}).items()},
                        "android": {"priority": "HIGH", "notification": {"channel_id": CHANNEL}}}}


def send(token, title, body, data=None):
    """한 기기로 보냄 → 'ok' | 'gone'(앱 삭제·토큰 만료 → 지워야 함). 그 밖의 실패는 FcmError"""
    sa = load()
    payload = json.dumps(message(token, title, body, data), ensure_ascii=False).encode("utf-8")
    for attempt in (0, 1):
        at = access_token(force=bool(attempt))
        st, j = _post(SEND_URL % sa["project_id"], payload,
                      {"Content-Type": "application/json; charset=utf-8", "Authorization": "Bearer " + at})
        if st == 401 and not attempt:                    # 토큰 만료 → 한 번 새로 받아 다시
            continue
        break
    if st == 200:
        _note(last_sent=time.strftime("%Y-%m-%d %H:%M:%S"), last_error=None)
        return "ok"
    err = j.get("error") or {}
    codes = {str(x.get("errorCode", "")) for x in err.get("details", []) if isinstance(x, dict)}
    if st == 404 or "UNREGISTERED" in codes or (st == 400 and "INVALID_ARGUMENT" in codes | {err.get("status", "")}
                                                 and "token" in str(err.get("message", "")).lower()):
        return "gone"
    msg = "FCM 오류 %s: %s" % (st, str(err.get("message") or err.get("status") or "")[:160])
    _note(last_error="%s %s" % (time.strftime("%Y-%m-%d %H:%M"), msg))
    raise FcmError(msg)
