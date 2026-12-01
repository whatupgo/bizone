# -*- coding: utf-8 -*-
"""
카카오톡 '나에게 보내기' — 관리자 알림 (홈페이지 서비스 신청·해지신청)

- 관리자가 카카오 디벨로퍼스 앱의 REST API 키를 관리자 페이지에 저장 → '카카오톡 연결'로 본인 계정 로그인(동의: talk_message)
  → 콜백(api/kakao/callback)에서 인가 코드 → 토큰. 토큰·키는 data/kakao.json (웹 공개 안 됨, 응답·로그에 안 내보냄)
- 콜백은 카카오에서 돌아오는 다른 사이트 이동이라 SameSite=Strict 세션 쿠키가 안 붙음 → 관리자가 만든 1회용 state(10분)로만 확인
- 액세스 토큰(약 6시간)은 보낼 때 만료 5분 전이면 리프레시 토큰으로 갱신. 리프레시 토큰(2개월)은 남은 기간이 1개월 미만일 때
  갱신 요청에서 새로 내려옴 → 예약 실행(bizone.main)이 매일 refresh() 해서 끊기지 않게
- notify() 는 실패해도 예외를 내지 않음 (신청 접수가 카톡 때문에 실패하면 안 됨). 마지막 성공/오류는 상태에 기록
"""
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

AUTH = "https://kauth.kakao.com"
API = "https://kapi.kakao.com"
STATE_SEC = 600
TIMEOUT = 5
TEXT_MAX = 200          # 텍스트 템플릿 최대 글자 수


class KakaoError(Exception):
    pass


def _path():
    return os.path.join(os.environ.get("NARA_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"),
                        "kakao.json")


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


def _post(url, data, token=None):
    """폼 POST → JSON. 카카오 오류는 KakaoError(사람이 읽을 문구)"""
    body = urllib.parse.urlencode(data).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            j = {}
        msg = j.get("error_description") or j.get("msg") or j.get("error") or ""
        code = j.get("error_code") or j.get("code") or e.code
        raise KakaoError("카카오 오류 %s: %s" % (code, msg[:200]))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise KakaoError("카카오 서버에 연결하지 못했습니다: %s" % type(e).__name__)


# ----------------------------------------------------------------------- 설정·연결
def set_key(rest_key, client_secret=""):
    d = load()
    if rest_key != d.get("rest_key") or client_secret != d.get("client_secret", ""):
        d = {"rest_key": rest_key, "client_secret": client_secret}     # 키가 바뀌면 토큰은 다시 연결해야 함
    save(d)


def login_url(redirect_uri):
    d = load()
    if not d.get("rest_key"):
        raise KakaoError("먼저 REST API 키를 저장하세요.")
    state = secrets.token_urlsafe(24)
    d["pending"] = {"state": state, "redirect": redirect_uri, "exp": time.time() + STATE_SEC}
    save(d)
    return "%s/oauth/authorize?%s" % (AUTH, urllib.parse.urlencode({
        "client_id": d["rest_key"], "redirect_uri": redirect_uri, "response_type": "code",
        "scope": "talk_message", "state": state}))


def _store_tokens(d, t, now):
    d["access_token"] = t["access_token"]
    d["access_exp"] = now + int(t.get("expires_in") or 0)
    if t.get("refresh_token"):
        d["refresh_token"] = t["refresh_token"]
        d["refresh_exp"] = now + int(t.get("refresh_token_expires_in") or 0)


def callback(code, state):
    """카카오 로그인 콜백 → (성공 여부, 안내 문구)"""
    d = load()
    p = d.get("pending") or {}
    if not state or not p.get("state") or not secrets.compare_digest(str(state), str(p["state"])) or p.get("exp", 0) < time.time():
        return False, "연결 요청이 만료됐거나 올바르지 않습니다. 관리자 페이지에서 다시 '카카오톡 연결'을 눌러 주세요."
    if not code:
        return False, "카카오 로그인이 취소됐습니다."
    data = {"grant_type": "authorization_code", "client_id": d.get("rest_key", ""), "redirect_uri": p["redirect"], "code": code}
    if d.get("client_secret"):
        data["client_secret"] = d["client_secret"]
    try:
        t = _post(AUTH + "/oauth/token", data)
    except KakaoError as e:
        return False, str(e)
    if "talk_message" not in str(t.get("scope", "talk_message")):
        return False, "'카카오톡 메시지 전송' 동의가 빠졌습니다. 앱 동의항목을 켜고 다시 연결해 주세요."
    now = time.time()
    _store_tokens(d, t, now)
    d.pop("pending", None)
    d["connected_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    d.pop("last_error", None)
    save(d)
    return True, "카카오톡이 연결됐습니다."


def disconnect():
    d = load()
    for k in ("access_token", "access_exp", "refresh_token", "refresh_exp", "connected_at", "pending"):
        d.pop(k, None)
    save(d)


def refresh(force=True):
    """리프레시 토큰으로 갱신 (예약 실행이 매일 부름). 연결 안 됐으면 None, 성공 True, 실패 시 KakaoError"""
    d = load()
    if not d.get("refresh_token"):
        return None
    now = time.time()
    if not force and d.get("access_exp", 0) - now > 300:
        return True
    data = {"grant_type": "refresh_token", "client_id": d.get("rest_key", ""), "refresh_token": d["refresh_token"]}
    if d.get("client_secret"):
        data["client_secret"] = d["client_secret"]
    try:
        t = _post(AUTH + "/oauth/token", data)
    except KakaoError as e:
        d["last_error"] = "%s 토큰 갱신 실패 — %s" % (time.strftime("%Y-%m-%d %H:%M"), e)
        save(d)
        raise
    _store_tokens(d, t, now)
    d["refreshed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save(d)
    return True


# ----------------------------------------------------------------------- 보내기
def send(text, link=None, button="관리자 페이지 열기"):
    """나에게 보내기 (텍스트 템플릿). 실패 시 KakaoError"""
    if refresh(force=False) is None:
        raise KakaoError("카카오톡이 연결돼 있지 않습니다.")
    d = load()
    text = text if len(text) <= TEXT_MAX else text[:TEXT_MAX - 1] + "…"
    obj = {"object_type": "text", "text": text,
           "link": {"web_url": link or "", "mobile_web_url": link or ""}}
    if link:
        obj["button_title"] = button
    try:
        r = _post(API + "/v2/api/talk/memo/default/send", {"template_object": json.dumps(obj, ensure_ascii=False)},
                  d["access_token"])
    except KakaoError as e:
        d = load()
        d["last_error"] = "%s 보내기 실패 — %s" % (time.strftime("%Y-%m-%d %H:%M"), e)
        save(d)
        raise
    if r.get("result_code", 0) != 0:
        raise KakaoError("카카오 응답 오류: %s" % r)
    d = load()
    d["last_sent"] = time.strftime("%Y-%m-%d %H:%M:%S")
    d.pop("last_error", None)
    save(d)
    return True


def notify(text, link=None):
    """알림 — 연결 안 됐거나 실패해도 조용히 False (신청 접수에 영향 없게)"""
    try:
        if not load().get("refresh_token"):
            return False
        return send(text, link)
    except Exception:  # noqa — 카톡 실패가 홈페이지 신청을 막으면 안 됨
        return False


def status():
    """관리자 화면용 (키·토큰 값은 내보내지 않음)"""
    d = load()
    key = d.get("rest_key", "")
    fmt = lambda t: time.strftime("%Y-%m-%d", time.localtime(t)) if t else ""  # noqa: E731
    return {"hasKey": bool(key), "keyTail": key[-4:] if key else "", "hasSecret": bool(d.get("client_secret")),
            "connected": bool(d.get("refresh_token")), "connectedAt": d.get("connected_at", ""),
            "refreshExp": fmt(d.get("refresh_exp")), "lastSent": d.get("last_sent", ""), "lastError": d.get("last_error", "")}
