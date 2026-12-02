# -*- coding: utf-8 -*-
"""
텔레그램 봇 알림 — 관리자 알림 (홈페이지 서비스 신청·해지신청). 로그인·토큰 만료 없음
(2026-12-02 카카오톡 나에게 보내기를 먼저 만들었다가 설정이 어려워 텔레그램으로 바꾸고 카카오는 삭제함)

- 관리자가 @BotFather 로 봇을 만들고 받은 '봇 토큰'을 관리자 페이지에 저장 → getMe 로 확인, 1회용 연결 코드 발급
- 관리자 페이지의 링크(t.me/<봇>?start=<코드>)로 봇을 열고 '시작' → '연결 확인' 을 누르면 getUpdates 에서
  '/start <코드>' 를 보낸 채팅을 찾아 그 chat_id 로만 보냄 (다른 사람이 봇에 말을 걸어도 알림이 가지 않음)
- 토큰·chat_id 는 data/telegram.json (웹 공개 안 됨). 오류 문구에 토큰이 섞이지 않게 가림
- notify() 는 실패해도 예외를 내지 않음
"""
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.telegram.org"
TIMEOUT = 6
TEXT_MAX = 3500


class TelegramError(Exception):
    pass


def _path():
    return os.path.join(os.environ.get("NARA_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"),
                        "telegram.json")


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


def _call(token, method, params=None):
    """텔레그램 Bot API 호출 → result. 실패 시 TelegramError(토큰 가림)"""
    url = "%s/bot%s/%s" % (API, token, method)
    body = urllib.parse.urlencode(params or {}).encode("utf-8")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=TIMEOUT) as r:
            j = json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            j = {"description": "HTTP %s" % e.code}
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise TelegramError("텔레그램 서버에 연결하지 못했습니다: %s" % type(e).__name__)
    if not j.get("ok"):
        msg = str(j.get("description") or "알 수 없는 오류").replace(token, "****")
        if j.get("error_code") == 401:
            msg = "봇 토큰이 올바르지 않습니다 (Unauthorized)"
        raise TelegramError("텔레그램 오류: %s" % msg[:200])
    return j.get("result")


# ----------------------------------------------------------------------- 설정·연결
def set_token(token):
    """토큰 확인(getMe) 후 저장, 새 연결 코드 발급. 돌려줌: 봇 사용자명"""
    me = _call(token, "getMe")
    save({"token": token, "bot": me.get("username", ""), "bot_name": me.get("first_name", ""),
          "code": secrets.token_hex(6)})
    return me.get("username", "")


def link():
    d = load()
    if not d.get("bot") or not d.get("code"):
        return ""
    return "https://t.me/%s?start=%s" % (d["bot"], d["code"])


def confirm():
    """'/start <코드>' 를 보낸 채팅 찾기 → (성공 여부, 안내 문구)"""
    d = load()
    if not d.get("token"):
        return False, "먼저 봇 토큰을 저장하세요."
    updates = _call(d["token"], "getUpdates", {"limit": 100, "allowed_updates": json.dumps(["message"])}) or []
    found, last = None, None
    for u in updates:
        last = u.get("update_id", last)
        m = u.get("message") or {}
        text = (m.get("text") or "").strip()
        if d.get("code") and text in ("/start " + d["code"], d["code"]):
            found = m.get("chat") or {}
    if last is not None:                              # 읽은 메시지는 비움 (다음 확인 때 다시 안 보이게)
        try:
            _call(d["token"], "getUpdates", {"offset": last + 1, "limit": 1})
        except TelegramError:
            pass
    if not found:
        return False, "봇에서 '시작'을 누른 기록을 찾지 못했어요. 링크로 봇을 열어 '시작'(START)을 누른 뒤 다시 확인해 주세요."
    d.update(chat_id=found.get("id"), chat_name=" ".join(x for x in (found.get("first_name"), found.get("last_name")) if x)
             or found.get("username") or "", connected_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    d.pop("code", None)                               # 코드는 한 번만
    d.pop("last_error", None)
    save(d)
    try:
        send("✅ Bizone 관리자 알림이 연결됐어요.\n홈페이지 서비스 신청·해지신청이 들어오면 여기로 알려 드릴게요.")
    except TelegramError:
        pass
    return True, "텔레그램이 연결됐습니다."


def disconnect():
    d = load()
    for k in ("chat_id", "chat_name", "connected_at", "last_sent", "last_error"):
        d.pop(k, None)
    d["code"] = secrets.token_hex(6)
    save(d)


# ----------------------------------------------------------------------- 보내기
def send(text, link_url=None, button="관리자 페이지 열기"):
    d = load()
    if not d.get("token") or not d.get("chat_id"):
        raise TelegramError("텔레그램이 연결돼 있지 않습니다.")
    params = {"chat_id": d["chat_id"], "text": text[:TEXT_MAX], "disable_web_page_preview": "true"}
    if link_url and link_url.startswith("https://"):
        params["reply_markup"] = json.dumps({"inline_keyboard": [[{"text": button, "url": link_url}]]}, ensure_ascii=False)
    try:
        _call(d["token"], "sendMessage", params)
    except TelegramError as e:
        d = load()
        d["last_error"] = "%s 보내기 실패 — %s" % (time.strftime("%Y-%m-%d %H:%M"), e)
        save(d)
        raise
    d = load()
    d["last_sent"] = time.strftime("%Y-%m-%d %H:%M:%S")
    d.pop("last_error", None)
    save(d)
    return True


def notify(text, link_url=None):
    try:
        d = load()
        if not d.get("token") or not d.get("chat_id"):
            return False
        return send(text, link_url)
    except Exception:  # noqa — 알림 실패가 홈페이지 신청을 막으면 안 됨
        return False


def status():
    d = load()
    return {"hasToken": bool(d.get("token")), "bot": d.get("bot", ""), "botName": d.get("bot_name", ""),
            "connected": bool(d.get("chat_id")), "chatName": d.get("chat_name", ""), "connectedAt": d.get("connected_at", ""),
            "link": link() if not d.get("chat_id") else "", "lastSent": d.get("last_sent", ""), "lastError": d.get("last_error", "")}
