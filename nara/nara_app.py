# -*- coding: utf-8 -*-
"""
나라장터 OpenAPI 조회기 — WSGI(파이썬) 버전
blog 사이트의 wsgi.py 가 /nara/ 로 들어온 요청을 이 모듈의 handle() 로 넘긴다.

- Synology Web Station uWSGI(여러 프로세스) 환경을 고려해 세션·사용량·계정을 모두 파일에 저장하고
  파일 잠금(fcntl)으로 동시 수정을 막는다.
- 조회 로직은 core.py (PC판과 같은 코드) 를 그대로 사용한다.
- 비밀 데이터(nara/data/*)는 이 모듈이 정해 둔 화면 파일 외에는 웹으로 내보내지 않는다.
"""
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from urllib.parse import parse_qsl, quote

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import datadir  # noqa: E402,F401  웹 밖 데이터 폴더(bizone-data) 우선 — DATA 계산보다 먼저
DATA = os.environ.get("NARA_DATA") or os.path.join(HERE, "data")  # 로컬 개발: dev/serve.py 가 dev/data 로 지정
os.environ["NARA_DATA"] = DATA                # core.py 가 같은 폴더를 쓰도록 (import 전에 지정)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import core  # noqa: E402
import bizone  # noqa: E402
import report  # noqa: E402
import telegram  # noqa: E402
import visits  # noqa: E402
import mail  # noqa: E402
import sms  # noqa: E402
import app_api  # noqa: E402
import fcm  # noqa: E402
import partners  # noqa: E402
import pay  # noqa: E402
import weekly  # noqa: E402


def alert(text, link=None):
    """관리자 알림 — 텔레그램이 연결돼 있으면. 실패해도 예외 없음"""
    telegram.notify(text, link)

try:
    import fcntl  # NAS(리눅스)
except ImportError:  # Windows 시험용
    fcntl = None

COOKIE = "NARASID"
SESSION_SEC = 12 * 3600
DAILY_LIMIT = 1000
PBKDF2_ITER = 240_000
USERS = os.path.join(DATA, "users.json")
SESSIONS = os.path.join(DATA, "sessions.json")
USAGE = os.path.join(DATA, "usage.json")
FAILS = os.path.join(DATA, "fails.json")
HOME_URL = "https://wonpick.kr/"   # 원픽 홈페이지(로그인 안 한 /nara/ 방문자를 보냄)
# 원픽 홈페이지 신청 → bizone/members.xlsx (개인정보 — 웹 공개 금지, blog wsgi.py 가 bizone 폴더 차단)
SIGNUP_RATE = os.path.join(DATA, "signup_rate.json")
SIGNUP_ORIGINS = {"https://wonpick.kr", "http://wonpick.kr", "https://www.wonpick.kr", "http://www.wonpick.kr",   # 공식 도메인 (2026-12-08)
                  "https://wonpick.dscloud.biz", "http://wonpick.dscloud.biz",
                  "https://bizone.dscloud.biz", "http://bizone.dscloud.biz",   # 옛 주소 (2026-12-06 wonpick 으로 이전)
                  "http://127.0.0.1:8792", "http://localhost:8792"}   # 뒤 둘은 로컬 미리보기
SIGNUP_KINDS = ("용역", "물품", "공사")                 # 홈페이지 체크박스 (여러 개 선택 → "용역, 물품")
SIGNUP_MAX = 3000                                       # members.xlsx 최대 줄 수 (넘으면 접수 중단)
SIGNUP_RATE_N, SIGNUP_RATE_SEC = 5, 600                 # IP당 10분 5회
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
STATIC = {"": "index.html", "index.html": "index.html", "login": "login.html", "login.html": "login.html"}
ADMIN_ASSETS = {"admin.css": "text/css; charset=utf-8", "admin.js": "text/javascript; charset=utf-8",
                "admin-tools.js": "text/javascript; charset=utf-8"}
_TLOCK = threading.Lock()

os.makedirs(os.path.join(DATA, "specs"), exist_ok=True)


# ======================================================================= 파일 저장소 (프로세스 간 잠금)
@contextmanager
def locked():
    with _TLOCK:
        f = open(os.path.join(DATA, ".lock"), "a+")
        try:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_EX)
            yield
        finally:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_UN)
            f.close()


def jread(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def jwrite(path, obj):
    tmp = "%s.%s.tmp" % (path, secrets.token_hex(4))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def today():
    return datetime.date.today().isoformat()


# ======================================================================= 사용자
NAME_RE = re.compile(r"^[A-Za-z0-9_.\-가-힣]{2,30}$")


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITER).hex()
    return "pbkdf2$%d$%s$%s" % (PBKDF2_ITER, salt, h)


def check_pw(pw, stored):
    try:
        _, it, salt, h = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), int(it)).hex()
        return hmac.compare_digest(calc, h)
    except Exception:
        return False


def validate_pw(pw):
    if len(pw) < 8:
        return "비밀번호는 8자 이상이어야 합니다."
    if pw.isdigit() or not re.search(r"\d", pw):
        return "비밀번호에 숫자와 문자를 섞어 주세요."
    return ""


def users():
    return jread(USERS, {})


def add_user(name, pw, admin=False):
    if not NAME_RE.match(name or ""):
        return "아이디는 2~30자의 한글·영문·숫자·._- 만 쓸 수 있습니다."
    err = validate_pw(pw or "")
    if err:
        return err
    with locked():
        u = users()
        if name in u:
            return "이미 있는 아이디입니다."
        u[name] = {"pw": hash_pw(pw), "admin": bool(admin), "created": today(), "ver": 1}
        jwrite(USERS, u)
    return ""


def bump_ver(name):
    """비밀번호 변경·재설정·삭제 시 그 사용자의 기존 로그인을 모두 끊는다"""
    with locked():
        s = jread(SESSIONS, {})
        for k in [k for k, v in s.items() if v.get("user") == name]:
            s.pop(k)
        jwrite(SESSIONS, s)


# ======================================================================= 세션 (파일 저장 → 여러 uWSGI 프로세스가 공유)
def new_session(name):
    sid = secrets.token_urlsafe(32)
    with locked():
        s = jread(SESSIONS, {})
        now = time.time()
        s = {k: v for k, v in s.items() if v.get("exp", 0) > now}
        s[hashlib.sha256(sid.encode()).hexdigest()] = {"user": name, "exp": now + SESSION_SEC}
        jwrite(SESSIONS, s)
    return sid


def session_user(sid):
    if not sid:
        return None
    rec = jread(SESSIONS, {}).get(hashlib.sha256(sid.encode()).hexdigest())
    if not rec or rec.get("exp", 0) < time.time():
        return None
    u = users().get(rec["user"])
    if not u:
        return None
    return {"name": rec["user"], "admin": bool(u.get("admin"))}


def drop_session(sid):
    with locked():
        s = jread(SESSIONS, {})
        s.pop(hashlib.sha256(sid.encode()).hexdigest(), None)
        jwrite(SESSIONS, s)


# ======================================================================= 로그인 실패 제한
def too_many_fails(ip):
    now = time.time()
    return len([t for t in jread(FAILS, {}).get(ip, []) if now - t < 600]) >= 5


def note_fail(ip):
    with locked():
        f = jread(FAILS, {})
        now = time.time()
        f = {k: [t for t in v if now - t < 600] for k, v in f.items()}
        f = {k: v for k, v in f.items() if v}
        f.setdefault(ip, []).append(now)
        jwrite(FAILS, f)


# ----------------------------------------------------------------------- 관리자 2단계 로그인 (텔레그램 인증번호)
OTPS = os.path.join(DATA, "otp.json")
OTP_SEC, OTP_TRIES = 300, 5


def need_otp(r, rec):
    """관리자 계정 + 텔레그램 연결됨 + 바깥(내부망 아님) 접속이면 인증번호 필요.
    내부망(집 공유기)은 텔레그램이 안 될 때 잠기지 않도록 비밀번호만"""
    return bool(rec.get("admin")) and telegram.load().get("chat_id") and not is_private(r.ip)


def send_otp(name, ip):
    """6자리 인증번호 발급 → 텔레그램. 오류 문구 또는 ''"""
    code = "%06d" % secrets.randbelow(10 ** 6)
    with locked():
        o = {k: v for k, v in jread(OTPS, {}).items() if v.get("exp", 0) > time.time()}
        o[name] = {"hash": hashlib.sha256(("%s:%s" % (name, code)).encode()).hexdigest(), "exp": time.time() + OTP_SEC, "tries": 0}
        jwrite(OTPS, o)
    try:
        telegram.send("[원픽] 관리자 로그인 인증번호 🔐\n\n%s\n\n5분 안에 입력하세요. (아이디 %s · 접속 IP %s)\n본인이 아니면 비밀번호를 바꾸세요."
                      % (code, name, ip))
    except telegram.TelegramError as e:
        return "인증번호를 텔레그램으로 보내지 못했습니다: %s" % e
    return ""


def check_otp(name, code):
    with locked():
        o = jread(OTPS, {})
        rec = o.get(name)
        if not rec or rec.get("exp", 0) < time.time() or rec.get("tries", 0) >= OTP_TRIES:
            o.pop(name, None)
            jwrite(OTPS, o)
            return False
        ok = hmac.compare_digest(rec["hash"], hashlib.sha256(("%s:%s" % (name, code)).encode()).hexdigest())
        if ok:
            o.pop(name, None)
        else:
            rec["tries"] = rec.get("tries", 0) + 1
        jwrite(OTPS, o)
        return ok


def is_private(ip):
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback
    except ValueError:
        return False


# ======================================================================= 사용량 (API별 하루 한도)
_CTX = threading.local()
_orig_call_api = core.call_api


def counted_call_api(base, op, params, key, page, rows):
    pk, user = getattr(_CTX, "pk", "?"), getattr(_CTX, "user", "?")
    with locked():
        u = jread(USAGE, {})
        d = u.setdefault(today(), {"api": {}, "user": {}})
        if d["api"].get(pk, 0) >= DAILY_LIMIT:
            return {"ok": False, "url": "", "error": "오늘 이 API의 호출 한도(%d건)를 모두 썼습니다." % DAILY_LIMIT,
                    "hint": "자정 이후에 다시 시도하세요."}
        d["api"][pk] = d["api"].get(pk, 0) + 1
        d["user"][user] = d["user"].get(user, 0) + 1
        for k in sorted(u)[:-30]:
            u.pop(k, None)
        jwrite(USAGE, u)
    return _orig_call_api(base, op, params, key, page, rows)


core.call_api = counted_call_api
bizone.PK_HOOK = lambda pk: setattr(_CTX, "pk", pk)  # 자동화가 입찰공고·사전규격을 오갈 때 사용량을 API별로 카운트


# ======================================================================= 요청 처리
class Req:
    def __init__(self, environ, prefix):
        self.env = environ
        self.method = environ.get("REQUEST_METHOD", "GET")
        self.path = (environ.get("PATH_INFO") or "/")[len(prefix):].lstrip("/")
        self.qs = dict(parse_qsl(environ.get("QUERY_STRING", "")))
        self.prefix = prefix.rstrip("/") + "/"
        self.cookies = {}
        for part in (environ.get("HTTP_COOKIE") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k:
                self.cookies[k] = v
        self._body = None

    @property
    def body(self):
        if self._body is None:
            try:
                n = int(self.env.get("CONTENT_LENGTH") or 0)
            except ValueError:
                n = 0
            if n > 1_000_000:
                raise ValueError("요청이 너무 큽니다.")
            raw = self.env["wsgi.input"].read(n) if n > 0 else b""
            try:
                self._body = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                self._body = {}
        return self._body

    def s(self, k):
        return str(self.body.get(k, "") or "").strip()

    @property
    def ip(self):
        ip = self.env.get("REMOTE_ADDR", "")
        if ip in ("127.0.0.1", "::1") and self.env.get("HTTP_X_FORWARDED_FOR"):
            ip = self.env["HTTP_X_FORWARDED_FOR"].split(",")[0].strip()
        return ip

    @property
    def https(self):
        return (self.env.get("HTTPS", "").lower() in ("on", "1") or self.env.get("wsgi.url_scheme") == "https"
                or self.env.get("HTTP_X_FORWARDED_PROTO", "").lower() == "https")

    def cookie(self, value, max_age):
        a = "%s=%s; Path=%s; HttpOnly; SameSite=Strict; Max-Age=%d" % (COOKIE, value, self.prefix, max_age)
        return a + ("; Secure" if self.https else "")


SEC = [("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "same-origin"),
       ("Cache-Control", "no-store"),
       # HSTS: 브라우저가 1년간 이 호스트를 https 로만 접속 (http 응답에선 브라우저가 무시 — 로컬 개발 영향 없음)
       ("Strict-Transport-Security", "max-age=31536000")]


def reply(start_response, obj, status="200 OK", extra=None):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    start_response(status, [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body)))]
                   + SEC + (extra or []))
    return [body]


def fail(start_response, msg, status="200 OK", **kw):
    return reply(start_response, dict({"ok": False, "error": msg}, **kw), status)


def page(start_response, name, extra=None):
    with open(os.path.join(HERE, name), "rb") as f:
        body = f.read()
    start_response("200 OK", [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))),
                              ("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                               "style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")]
                   + SEC + (extra or []))
    return [body]


# ----------------------------------------------------------------------- 원픽 사전 신청
def signup_cors(r):
    o = r.env.get("HTTP_ORIGIN", "")
    h = [("Vary", "Origin")]
    if o in SIGNUP_ORIGINS:
        h += [("Access-Control-Allow-Origin", o), ("Access-Control-Allow-Methods", "POST, OPTIONS"),
              ("Access-Control-Allow-Headers", "Content-Type, X-Requested-With"), ("Access-Control-Max-Age", "86400")]
    return h


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def valid_bizno(d):
    """사업자등록번호 10자리 검증번호 확인"""
    if not re.fullmatch(r"\d{10}", d):
        return False
    w = (1, 3, 7, 1, 3, 7, 1, 3, 5)
    s = sum(int(d[i]) * w[i] for i in range(9)) + int(d[8]) * 5 // 10
    return (10 - s % 10) % 10 == int(d[9])


def fmt_phone(d):
    if d.startswith("02"):
        return "%s-%s-%s" % (d[:2], d[2:-4], d[-4:])
    return "%s-%s-%s" % (d[:3], d[3:-4], d[-4:])


def _clean(s, n):
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(s or "")).strip()[:n]


def _word_list(s, n_words=30, n_len=30):
    """'a, b ,,c' → 'a, b, c' (쉼표·줄바꿈 구분, 중복 제거)"""
    out = []
    for w in re.split(r"[,，\r\n]", str(s or "")[:2000]):
        w = re.sub(r"\s+", " ", _clean(w, 200)).strip()[:n_len]
        if w and w not in out:
            out.append(w)
    return ", ".join(out[:n_words])


TOO_MANY = ("429 Too Many Requests", {"ok": False, "error": "요청이 많습니다. 잠시 후 다시 시도해 주세요."})
BOT_NOTIFY = []   # blogbot/notify 보낸 시각 (프로세스마다, 1시간 6번)


def rate_ok(ip, path=None, n=None, sec=None):
    """홈페이지 신청·해지신청 공통: IP당 10분 5회 (path·n·sec 로 다른 기록·한도). locked() 안에서 부를 것"""
    path, n, sec = path or SIGNUP_RATE, n or SIGNUP_RATE_N, sec or SIGNUP_RATE_SEC
    now = time.time()
    rate = {k: [t for t in ts if now - t < sec] for k, ts in jread(path, {}).items()}
    rate = {k: ts for k, ts in rate.items() if ts}
    mine = rate.get(ip, [])
    if len(mine) >= n:
        return False
    rate[ip] = mine + [now]
    jwrite(path, rate)
    return True


SCORE_RATE = os.path.join(DATA, "score_rate.json")   # 홈페이지 '낙찰 성적표' 조회: IP당 10분 20회 (2026-12-07)


def add_cancel(r):
    """(HTTP 상태, 응답) — 홈페이지 해지신청: 사업자번호+연락처가 회원목록과 맞으면 cancels.xlsx 에 '대기'로 추가"""
    b = r.body if isinstance(r.body, dict) else {}
    if str(b.get("company_url", "") or "").strip():
        return "200 OK", {"ok": True}
    bizno, phone = re.sub(r"\D", "", r.s("bizno")), re.sub(r"\D", "", r.s("phone"))
    if not valid_bizno(bizno):
        return "400 Bad Request", {"ok": False, "error": "사업자등록번호 10자리를 다시 확인해 주세요."}
    if not bizone.valid_phone(phone):
        return "400 Bad Request", {"ok": False, "error": "전화번호를 다시 확인해 주세요."}
    with locked():
        if not rate_ok(r.ip):
            return TOO_MANY
        member = bizone.find_member(bizno, phone)
        if not member:
            return "404 Not Found", {"ok": False, "error": "일치하는 가입 정보가 없어요. 신청 때 입력한 사업자등록번호와 전화번호를 확인해 주세요."}
        if bizone._yes(member.get("cancelled"), False):
            return "200 OK", {"ok": True, "state": "cancelled", "message": "이미 해지된 회원입니다."}
        rows = bizone.cancel_rows()
        bz = member.get("bizno", "")
        if any(c.get("bizno") == bz and c.get("status") == "대기" for c in rows):
            return "200 OK", {"ok": True, "state": "pending", "message": "이미 해지 신청이 접수돼 있어요. 처리되면 연락드릴게요."}
        no = max([int(c["no"]) for c in rows if str(c.get("no", "")).isdigit()] + [0]) + 1
        rows.append({"no": str(no), "requested": now_str(), "code": member.get("code", ""), "name": member.get("name", ""),
                     "bizno": bz, "person": member.get("person", ""), "phone": member.get("phone", ""),
                     "email": member.get("email", ""), "status": "대기"})
        bizone.write_cancels(rows)
    alert(cancel_message(member, no), admin_url(r))
    return "200 OK", {"ok": True, "state": "requested", "no": no}


def add_renew(r):
    """(HTTP 상태, 응답) — 홈페이지 연장(유료 전환)신청: 사업자번호+연락처가 회원목록과 맞으면 renewals.xlsx 에 '대기'로 추가.
    같은 회원의 대기 건이 있으면 요금제만 고침"""
    b = r.body if isinstance(r.body, dict) else {}
    if str(b.get("company_url", "") or "").strip():
        return "200 OK", {"ok": True}
    bizno, phone, plan = re.sub(r"\D", "", r.s("bizno")), re.sub(r"\D", "", r.s("phone")), r.s("plan")
    if not valid_bizno(bizno):
        return "400 Bad Request", {"ok": False, "error": "사업자등록번호 10자리를 다시 확인해 주세요."}
    if not bizone.valid_phone(phone):
        return "400 Bad Request", {"ok": False, "error": "전화번호를 다시 확인해 주세요."}
    if plan not in bizone.PLAN_MONTHS:
        return "400 Bad Request", {"ok": False, "error": "요금제(월간·연간)를 골라 주세요."}
    with locked():
        if not rate_ok(r.ip):
            return TOO_MANY
        member = bizone.find_member(bizno, phone)
        if not member:
            return "404 Not Found", {"ok": False, "error": "일치하는 가입 정보가 없어요. 신청 때 입력한 사업자등록번호와 전화번호를 확인해 주세요. "
                                                           "처음이시면 '서비스 신청'을 먼저 해 주세요."}
        if bizone._yes(member.get("cancelled"), False):
            return "400 Bad Request", {"ok": False, "error": "해지된 회원이에요. 홈페이지 '서비스 신청'으로 다시 가입해 주세요."}
        no, state = queue_renew(member, plan)
        ref = partners.record(member.get("bizno", ""), r.s("ref"), "연장신청")
    alert(renew_message(member, plan, no) + ("\n소개: %s (%s)" % (ref["name"], ref["code"]) if ref else ""), admin_url(r))
    p = pay.info(plan, member, no)
    why = pay.send(member.get("email", ""), pay.renew_mail(member, p))
    return "200 OK", {"ok": True, "state": state, "no": no, "plan": plan, "price": bizone.PLAN_PRICE[plan], "pay": p, "mailed": not why}


def queue_renew(member, plan):
    """연장(유료 전환) 신청을 renewals 에 '대기'로 (같은 회원 대기 건은 요금제만 고침) → (접수번호, 'requested'|'pending'). locked() 안에서"""
    price = bizone.PLAN_PRICE[plan]
    rows = bizone.renewal_rows()
    bz = member.get("bizno", "")
    old = next((x for x in rows if x.get("bizno") == bz and x.get("status") == "대기"), None)
    if old:
        old.update(plan=plan, price="{:,}".format(price), requested=now_str())
        no, state = old.get("no"), "pending"
    else:
        no = str(max([int(x["no"]) for x in rows if str(x.get("no", "")).isdigit()] + [0]) + 1)
        rows.append({"no": no, "requested": now_str(), "code": member.get("code", ""), "name": member.get("name", ""),
                     "bizno": bz, "person": member.get("person", ""), "phone": member.get("phone", ""),
                     "email": member.get("email", ""), "plan": plan, "price": "{:,}".format(price), "status": "대기"})
        state = "requested"
    bizone.write_renewals(rows)
    return no, state


def renew_message(m, plan, no=None):
    stop = bizone.stop_date(m)
    return ("[원픽] 연장신청 접수 🔄\n%s (%s) · %s\n%s %s\n신청 요금제: %s (%s원)%s\n입금 확인 후 관리자 페이지에서 승인해 주세요%s"
            % (m.get("name", ""), m.get("code", ""), m.get("bizno", ""), m.get("person", ""), m.get("phone", ""),
               plan, "{:,}".format(bizone.PLAN_PRICE.get(plan, 0)),
               "\n현재: %s · %s" % ("무료" if bizone.is_free(m.get("plan")) else m.get("plan"),
                                    "%s부터 중지" % stop.strftime("%Y-%m-%d") if stop else "종료일 없음"),
               " (접수 %s번)" % no if no else ""))


def cancel_message(m, no=None):
    """해지신청 알림 문구 (members.xlsx 한 줄 dict)"""
    return ("[원픽] 해지신청 접수 🚪\n%s (%s) · %s\n%s %s\n관리자 페이지에서 승인해 주세요%s"
            % (m.get("name", ""), m.get("code", ""), m.get("bizno", ""), m.get("person", ""), m.get("phone", ""),
               " (접수 %s번)" % no if no else ""))


def base_url(r):
    """이 서버의 바깥 주소 (알림의 관리자 페이지 링크) — 운영 도메인은 항상 https"""
    host = re.sub(r"[^A-Za-z0-9.:\-]", "", r.env.get("HTTP_HOST") or r.env.get("SERVER_NAME") or "localhost")
    scheme = "https" if host.split(":")[0].endswith((".dscloud.biz", "wonpick.kr")) or r.https else "http"
    return "%s://%s" % (scheme, host)


def admin_url(r):
    return base_url(r) + r.prefix + "admin"


# ----------------------------------------------------------------------- 관리자 페이지 (회원·해지)
SMS_SENT = os.path.join(DATA, "sms_sent.json")      # 회원코드 → 마지막 문자 보낸 시각 (관리자 회원 목록 표시용)
ADMIN_IPS = os.path.join(DATA, "admin_ips.txt")    # 있으면 이 IP/대역에서만 관리자 페이지 허용 (한 줄에 하나, 예: 192.168.0.0/24)
MEMBER_EDIT_KEYS = [c[0] for c in bizone.MEMBER_COLS if c[0] != "code"]


def admin_ip_ok(ip):
    try:
        with open(ADMIN_IPS, encoding="utf-8") as f:
            nets = [x.split("#")[0].strip() for x in f if x.split("#")[0].strip()]
    except OSError:
        return True
    try:
        a = ipaddress.ip_address(ip)
        return any(a in ipaddress.ip_network(n, strict=False) for n in nets)
    except ValueError:
        return False


def admin_api(r, a, me):
    """api/admin/* — 관리자 로그인 + (admin_ips.txt 가 있으면) 허용 IP. (상태, 응답)"""
    if a == "members" and r.method == "GET":
        with locked():
            ms = {m.get("code"): m for m in bizone.load_members()[0]} if bizone.member_rows() else {}
            rows = bizone.member_rows()
        sent = bizone._jread(SMS_SENT, {})
        extra = bizone.users_by_code(rows)
        for row in rows:
            row["_smsAt"] = sent.get(row.get("code"), "")
            row["_users"] = extra.get(row.get("code"), [])               # 함께 쓰는 사람 (대표 제외)
            row["_maxUsers"] = bizone.max_users(row.get("plan"))
            m = ms.get(row.get("code"), {})
            row["_error"] = m.get("error", "")
            row["_active"] = bool(m.get("active"))
            until = bizone.stop_date(row)
            row["_freeUntil"] = until.strftime("%Y-%m-%d") if until else ""   # 이날부터 발송 중지 (무료·유료 공통)
            row["_lastDay"] = (until - datetime.timedelta(days=1)).strftime("%Y-%m-%d") if until else ""   # 마지막 이용일
            row["_plan"] = "무료" if bizone.is_free(row.get("plan")) else str(row.get("plan", "")).strip()
            row["_expired"] = bool(m.get("active")) and bizone.free_expired(m)
        return "200 OK", {"ok": True, "members": rows, "cols": [[c[0], c[1]] for c in bizone.MEMBER_COLS]}
    if a == "reports" and r.method == "GET":       # 낙찰 결과 통계 리포트 목록 + 데이터 수집 현황
        members = [m for m in bizone.load_members()[0] if m["active"] and not m.get("error")] if bizone.member_rows() else []
        kinds = [k for k in report.AWARD_OPS if any(k in m["kinds"] for m in members)]
        pm = report.prev_month(datetime.date.today())
        t0, _ = report.trend_range(pm)
        cov = report.coverage(kinds, t0, datetime.date.today())
        return "200 OK", {"ok": True, "members": report.list_reports(), "defaultMonth": pm,
                          "registered": report.AWARD_PK in core.load_apis(),
                          "coverage": {k: {"got": g, "total": t} for k, (g, t) in cov.items()},
                          "since": t0.isoformat(), "state": bizone._jread(report._state_path(), {}),
                          "reportDay": report.REPORT_DAY, "trendMonths": report.TREND_MONTHS}
    if a == "collected" and r.method == "GET":     # 🔎 수집 정보 조회 (history.py — 입찰공고·사전규격·낙찰 이력, 조건·쪽)
        import history
        return "200 OK", history.query(r.qs)
    if a in ("data", "stats/search", "stats/agency", "stats/company") and r.method == "GET":   # 🗄 데이터 현황·통계 검색 (agency.py)
        import agency
        if a == "data":
            return "200 OK", agency.data_status()
        if a == "stats/search":
            res = agency.search(r.qs.get("q", ""), r.qs.get("kind", "agency"))
            return ("200 OK" if res["ok"] else "400 Bad Request"), res
        whole = r.qs.get("all") == "1"   # 관리자: 이력 DB 전체 기간
        if a == "stats/agency":
            return "200 OK", agency.stats(r.qs.get("name", ""), True, all_time=whole)
        return "200 OK", agency.company_stats(r.qs.get("bizno", ""), r.qs.get("name", ""), True, all_time=whole)
    if a == "telegram" and r.method == "GET":      # 텔레그램 알림 연결 상태
        return "200 OK", dict(telegram.status(), ok=True)
    if a == "mail" and r.method == "GET":          # 메일 발송(SMTP) 설정 상태 — 비밀번호는 안 내려감
        return "200 OK", dict(mail.status(), ok=True)
    if a == "sms" and r.method == "GET":           # 문자 발송(솔라피) 설정 상태 — Secret 은 안 내려감
        return "200 OK", dict(sms.status(), ok=True)
    if a == "fcm" and r.method == "GET":           # 앱 푸시(Firebase) 설정 상태 + 등록 기기 수 — 개인키는 안 내려감
        import favorites
        return "200 OK", dict(fcm.status(), ok=True, fav=favorites.stats(sys.modules[__name__]),
                              **app_api.push_stats(sys.modules[__name__]))
    if a == "cancels" and r.method == "GET":
        rows = bizone.cancel_rows()
        rows.sort(key=lambda c: (c.get("status") != "대기", -(int(c["no"]) if str(c.get("no", "")).isdigit() else 0)))
        return "200 OK", {"ok": True, "cancels": rows}
    if a == "renewals" and r.method == "GET":
        rows = bizone.renewal_rows()
        rows.sort(key=lambda c: (c.get("status") != "대기", -(int(c["no"]) if str(c.get("no", "")).isdigit() else 0)))
        cur = {re.sub(r"\D", "", x.get("bizno", "")): x for x in bizone.member_rows()}
        for x in rows:   # 지금 회원 상태 (요금제·중지일) — 승인 판단용
            m = cur.get(re.sub(r"\D", "", x.get("bizno", "")), {})
            stop = bizone.stop_date(m) if m else None
            x["_curPlan"] = ("무료" if bizone.is_free(m.get("plan")) else m.get("plan")) if m else ""
            x["_curStop"] = stop.strftime("%Y-%m-%d") if stop else ""
            if x.get("status") == "대기" and m and x.get("plan") in bizone.PLAN_MONTHS:
                s, e = bizone.renew_period(m, x["plan"])
                x["_newPeriod"] = "%s ~ %s" % (s, e)
        return "200 OK", {"ok": True, "renewals": rows, "pay": dict(pay.settings(), ready=pay.ready())}
    if a == "pay" and r.method == "GET":           # 입금 안내 설정 (2026-12-08)
        return "200 OK", dict(pay.settings(), ok=True, ready=pay.ready(), prices=bizone.PLAN_PRICE)
    if a == "pay/save" and r.method == "POST":
        try:
            with locked():
                d = pay.save(r.body if isinstance(r.body, dict) else {})
        except ValueError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "200 OK", dict(d, ok=True, ready=pay.ready(d))
    if a == "weekly" and r.method == "GET":        # 주간 업종별 공고 글 목록 (홍보용 블로그 초안·홈페이지 페이지)
        weeks = weekly.list_weeks()
        out = []
        for w in weeks:
            mon = datetime.datetime.strptime(w["week"], "%Y%m%d").date()
            label, year = weekly.week_label(mon)
            out.append({"week": w["week"], "label": "%d년 %s" % (year, label), "period": weekly.period_text(mon),
                        "made": w.get("made", ""), "source": w.get("source", {}),
                        "posts": [{k: p.get(k) for k in ("slug", "sector", "title", "counts", "blogPosted", "blogUrl", "url")}
                                  for p in w.get("posts") or []]})
        return "200 OK", {"ok": True, "weeks": out, "next": weekly.next_to_post(weeks),
                          "defaultWeek": weekly.default_week().strftime("%Y%m%d"),
                          "state": bizone._jread(weekly._state_path(), {}), "siteUrl": weekly.SITE_URL + "/weekly/",
                          "bot": weekly.bot_status()}
    if a == "weekly/post" and r.method == "GET":   # 글 하나 — 블로그 붙여넣기용 HTML·텍스트
        wk, slug = r.qs.get("w", ""), r.qs.get("s", "")
        post = next((p for p in weekly.load_week_posts(wk).get("posts") or [] if p["slug"] == slug), None)             if re.fullmatch(r"\d{8}", wk) else None
        if not post:
            return "404 Not Found", {"ok": False, "error": "글이 없습니다."}
        return "200 OK", {"ok": True, "post": post, "html": weekly.blog_html(post), "text": weekly.blog_text(post)}
    if a == "visits" and r.method == "GET":       # 📈 홈페이지 방문 통계 — visits.py
        try:
            days = int(r.qs.get("days", "30"))
        except ValueError:
            days = 30
        return "200 OK", visits.summary(DATA, days)
    if a.startswith("partners"):                  # 🤝 파트너 소개 코드 — partners.py
        try:
            if a == "partners" and r.method == "GET":
                return "200 OK", partners.overview()
            if a == "partners/add" and r.method == "POST":
                with locked():
                    p = partners.add(r.s("name"), r.s("contact"), r.s("memo"), me["name"])
                return "200 OK", {"ok": True, "partner": p}
            if a == "partners/off" and r.method == "POST":
                with locked():
                    partners.set_off(r.s("code"), bool(r.body.get("off")))
                return "200 OK", {"ok": True}
        except ValueError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "404 Not Found", {"ok": False, "error": "없는 기능입니다."}
    if a.startswith("notices") or a == "sites/check":   # 📢 공지·원문 사이트 점검 — notice.py
        import notice
        try:
            if a == "notices" and r.method == "GET":
                return "200 OK", notice.overview()
            if r.method == "POST":
                if a == "sites/check":
                    notice.check(sys.modules[__name__], force=True)
                    return "200 OK", notice.overview()
                with locked():
                    if a == "notices/save":
                        it = notice.save(r.body if isinstance(r.body, dict) else {}, me["name"])
                    elif a == "notices/end":
                        it = notice.end_now(r.s("id"))
                    elif a == "notices/delete":
                        notice.delete(r.s("id"))
                        it = None
                    else:
                        return "404 Not Found", {"ok": False, "error": "없는 기능입니다."}
                return "200 OK", dict(notice.overview(), saved=it)
        except ValueError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "404 Not Found", {"ok": False, "error": "없는 기능입니다."}
    if a.startswith("support") or a.startswith("faq/"):   # 💬 문의 · FAQ — support.py
        import support
        na = sys.modules[__name__]
        try:
            if a == "support" and r.method == "GET":
                return "200 OK", support.overview(na)
            if r.method == "POST":
                if a == "support/answer":
                    it, pushed = support.answer(na, r.s("id"), (r.body or {}).get("text", ""), me["name"])
                    return "200 OK", dict(support.overview(na), pushed=pushed)
                if a in ("support/close", "support/delete"):
                    support.admin_close(na, r.s("id"), delete=a.endswith("delete"))
                    return "200 OK", support.overview(na)
                if a == "faq/save":
                    support.faq_save(na, r.body if isinstance(r.body, dict) else {}, me["name"])
                    return "200 OK", support.overview(na)
                if a == "faq/delete":
                    support.faq_delete(na, r.s("id"))
                    return "200 OK", support.overview(na)
        except ValueError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "404 Not Found", {"ok": False, "error": "없는 기능입니다."}
    if a.startswith("promo"):                     # 📣 홍보 현황 (PC 블로그·쇼츠·카드뉴스) — promo.py
        import promo
        try:
            if a == "promo" and r.method == "GET":
                return "200 OK", promo.overview()
            if a == "promo/run" and r.method == "POST":
                return "200 OK", {"ok": True, "command": promo.set_command(r.s("action"), bool(r.body.get("force")), me["name"])}
            if a == "promo/cancel" and r.method == "POST":
                return "200 OK", {"ok": True, "command": promo.cancel_command()}
            if a == "promo/mark" and r.method == "POST":
                return "200 OK", {"ok": True, "week": promo.mark(r.s("week"), r.s("kind"), r.s("name"), bool(r.body.get("on")))}
        except ValueError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "404 Not Found", {"ok": False, "error": "없는 기능입니다."}
    if r.method != "POST":
        return "404 Not Found", {"ok": False, "error": "없는 기능입니다."}
    if a == "telegram/token":
        token = r.s("token")
        if not re.fullmatch(r"\d{5,15}:[A-Za-z0-9_\-]{30,60}", token):
            return "400 Bad Request", {"ok": False, "error": "봇 토큰 형식이 아닙니다. BotFather 가 준 '숫자:영문' 형태 전체를 넣어 주세요."}
        try:
            with locked():
                bot = telegram.set_token(token)
        except telegram.TelegramError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "200 OK", {"ok": True, "bot": bot, "link": telegram.link()}
    if a in ("telegram/confirm", "telegram/test", "telegram/disconnect"):
        try:
            if a.endswith("confirm"):
                with locked():
                    ok, msg = telegram.confirm()
                return ("200 OK" if ok else "400 Bad Request"), {"ok": ok, "error": "" if ok else msg, "message": msg}
            if a.endswith("test"):
                telegram.send("[원픽] 텔레그램 알림 시험 메시지예요 🔔\n홈페이지 서비스 신청·해지신청이 들어오면 이렇게 알려 드려요.\n(%s, %s)"
                              % (now_str()[:16], me["name"]), admin_url(r))
                return "200 OK", {"ok": True}
            with locked():
                telegram.disconnect()
            return "200 OK", {"ok": True}
        except telegram.TelegramError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
    if a == "fcm/save":                            # Firebase 서비스 계정 키(JSON 문자열) 저장
        with locked():
            err = fcm.set_config(str(r.body.get("key") or "") if isinstance(r.body, dict) else "")
        if err:
            return "400 Bad Request", {"ok": False, "error": err}
        return "200 OK", dict(fcm.status(), ok=True)
    if a == "fcm/clear":
        with locked():
            fcm.clear()
        return "200 OK", {"ok": True}
    if a == "fcm/test":                            # 회원코드의 앱 기기로 시험 푸시
        try:
            fcm.access_token()
        except fcm.FcmError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        sent, err = app_api.push_test(sys.modules[__name__], r.s("code"))
        if err:
            return "400 Bad Request", {"ok": False, "error": err, "sent": sent}
        return "200 OK", {"ok": True, "sent": sent}
    if a == "mail/save":
        with locked():
            err = mail.set_config(r.body if isinstance(r.body, dict) else {})
        if err:
            return "400 Bad Request", {"ok": False, "error": err}
        return "200 OK", dict(mail.status(), ok=True)
    if a == "mail/test":
        to = r.s("to") or mail.load().get("from_addr", "")
        try:
            mail.send(to, "[원픽] 메일 발송 시험",
                      "원픽 메일 발송 시험 메일입니다.\n앱 로그인 인증번호가 이 설정으로 발송됩니다.\n(%s, %s)" % (now_str()[:16], me["name"]))
        except mail.MailError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "200 OK", {"ok": True, "to": to}
    if a == "mail/daily":                          # 매일 회원 메일 켜기/끄기
        if not mail.configured():
            return "400 Bad Request", {"ok": False, "error": "먼저 SMTP 설정을 저장하세요."}
        with locked():
            mail.set_daily(r.body.get("on") is True if isinstance(r.body, dict) else False)
        return "200 OK", dict(mail.status(), ok=True)
    if a == "mail/daily-test":                     # 회원의 오늘 메일(본문+합친 엑셀)을 관리자 주소로 미리 받기
        import daily_mail
        code, to = r.s("code"), r.s("to") or mail.load().get("from_addr", "")
        rec = next((x for x in bizone.member_rows() if x.get("code") == code), None) if bizone.CODE_RE.match(code) else None
        m = next((x for x in bizone.load_members(assign=False)[0] if x.get("code") == code), None) if rec else None
        if not m:
            return "404 Not Found", {"ok": False, "error": "회원코드를 찾을 수 없습니다."}
        today = datetime.date.today()
        path = os.path.join(bizone.FOLDER, code, "%s_%s_mail.xlsx" % (today.strftime("%Y%m%d"), code))
        if not os.path.isfile(bizone._fs(path)):
            return "404 Not Found", {"ok": False, "error": "오늘 이 회원의 메일용 엑셀이 없습니다. 저녁 8시 예약 수집 뒤나 '⚙ 자동화'를 돌린 뒤에 해 보세요."}
        try:
            subject = daily_mail.send_one(rec, m, today, path, to=to)
        except mail.MailError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "200 OK", {"ok": True, "to": to, "subject": subject}
    if a == "sms/save":
        with locked():
            err = sms.set_config(r.body if isinstance(r.body, dict) else {})
        if err:
            return "400 Bad Request", {"ok": False, "error": err}
        return "200 OK", dict(sms.status(), ok=True)
    if a == "sms/test":
        try:
            sms.send(r.s("to"), "[원픽] 문자 발송 시험입니다. (%s)" % now_str()[:16])
        except sms.SmsError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "200 OK", {"ok": True}
    if a == "members/sms":                         # 회원 담당자 연락처로 문자 (codes 여러 명, text 비우면 저장된 안내 문구)
        codes = r.body.get("codes") if isinstance(r.body.get("codes"), list) else []
        codes = [str(c) for c in codes if isinstance(c, (str, int))][:50]
        if not codes:
            return "400 Bad Request", {"ok": False, "error": "보낼 회원을 고르세요."}
        if not sms.configured():
            return "400 Bad Request", {"ok": False, "error": "문자 발송이 아직 설정되지 않았습니다. '💬 문자 발송' 탭에서 먼저 저장하세요."}
        text = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", str(r.body.get("text") or "")).strip()[:sms.MAX_TEXT]
        tpl = text or sms.template()
        rows = {x.get("code"): x for x in bizone.member_rows()}
        results, stamp = [], now_str()[:16]
        for code in codes:
            m = rows.get(code)
            if not m:
                results.append({"code": code, "ok": False, "error": "없는 회원"})
                continue
            until = bizone.free_until(m.get("joined")) if bizone.is_free(m.get("plan")) else None
            try:
                sms.send(m.get("phone"), sms.fill(tpl, m, until.strftime("%Y-%m-%d") if until else ""))
            except sms.SmsError as e:
                results.append({"code": code, "name": m.get("name", ""), "ok": False, "error": str(e)})
                continue
            results.append({"code": code, "name": m.get("name", ""), "ok": True})
            with locked():
                sent = bizone._jread(SMS_SENT, {})
                sent[code] = stamp
                bizone._jwrite(SMS_SENT, sent)
        n = sum(1 for x in results if x["ok"])
        return ("200 OK" if n else "400 Bad Request"), {"ok": bool(n), "sent": n, "results": results,
                                                        "error": "" if n else results[0].get("error", "보내지 못했습니다")}
    if a == "weekly/make":                         # 한 주 글 다시 만들기 (원본 data/ 만 씀, API 호출 없음)
        wk = r.s("week")
        if not re.fullmatch(r"20\d{6}", wk):
            return "400 Bad Request", {"ok": False, "error": "주(YYYYMMDD)를 확인해 주세요."}
        try:
            res = weekly.generate(wk)
        except ValueError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "200 OK", res
    if a == "weekly/bot-token":                    # 블로그 자동 입력 도구 토큰 새로 발급 (원문은 이 응답에서만)
        return "200 OK", {"ok": True, "token": weekly.new_bot_token()}
    if a == "weekly/posted":                       # 블로그에 올렸다고 표시 (순서대로 올리기 관리)
        p = weekly.mark_posted(r.s("week"), r.s("slug"), bool(r.body.get("posted")), r.s("url"))
        if not p:
            return "404 Not Found", {"ok": False, "error": "글이 없습니다."}
        return "200 OK", {"ok": True, "blogPosted": p["blogPosted"]}
    if a == "reports/make":                        # 회원 한 명 리포트 만들기 (데이터가 모자라면 조금 보충)
        code, ym = r.s("code"), r.s("month")
        if not re.fullmatch(r"20\d{2}(0[1-9]|1[0-2])", ym):
            return "400 Bad Request", {"ok": False, "error": "달(YYYYMM)을 확인해 주세요."}
        if report.AWARD_PK not in core.load_apis():
            return "400 Bad Request", {"ok": False, "error": "낙찰정보서비스(%s)가 API 목록에 없습니다." % report.AWARD_PK}
        member = next((m for m in bizone.load_members()[0] if m.get("code") == code), None)
        if not member:
            return "404 Not Found", {"ok": False, "error": "없는 회원입니다."}
        rec = next((x for x in bizone.member_rows() if x.get("code") == code), {})
        _CTX.pk, _CTX.user = report.AWARD_PK, me["name"]
        try:
            _, s = report.build(member, rec, ym)
        except RuntimeError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "200 OK", dict(s, ok=True)
    if a == "members/save":
        code = r.s("code")
        f = r.body.get("fields") if isinstance(r.body.get("fields"), dict) else {}
        vals = {k: _clean(f.get(k, ""), 600) for k in MEMBER_EDIT_KEYS}
        err = bizone.check_member(vals)
        for k, label in (("until", "이용종료일"), ("renewed", "갱신일자")):
            if vals.get(k) and not bizone.parse_date(vals[k]):
                err = err or "%s는 2027-01-31 처럼 날짜로 넣어 주세요." % label
            elif vals.get(k):
                vals[k] = bizone.parse_date(vals[k]).strftime("%Y-%m-%d")
        if err:
            return "400 Bad Request", {"ok": False, "error": err}
        with locked():
            rows = bizone.member_rows()
            if code:
                row = next((x for x in rows if x.get("code") == code), None)
                if not row:
                    return "404 Not Found", {"ok": False, "error": "없는 회원입니다(다른 곳에서 바뀌었을 수 있음). 새로고침하세요."}
                row.update(vals)
            else:
                vals["joined"] = vals.get("joined") or now_str()
                rows.append(vals)
            bizone.save_member_rows(rows)
        return "200 OK", {"ok": True}
    if a == "members/notify":                      # 그 회원의 신청(kind=signup)·해지(kind=cancel) 알림을 텔레그램으로 보내기 (기록은 안 바뀜)
        code, kind = r.s("code"), r.s("kind") or "signup"
        m = next((x for x in bizone.member_rows() if x.get("code") == code), None)
        if not code or not m:
            return "404 Not Found", {"ok": False, "error": "없는 회원입니다."}
        if kind not in ("signup", "cancel"):
            return "400 Bad Request", {"ok": False, "error": "알림 종류를 확인해 주세요."}
        try:
            telegram.send(signup_message(m) if kind == "signup" else cancel_message(m), admin_url(r))
        except telegram.TelegramError as e:
            return "400 Bad Request", {"ok": False, "error": str(e)}
        return "200 OK", {"ok": True}
    if a == "members/delete":
        code = r.s("code")
        with locked():
            rows = bizone.member_rows()
            left = [x for x in rows if x.get("code") != code]
            if not code or len(left) == len(rows):
                return "404 Not Found", {"ok": False, "error": "없는 회원입니다."}
            bizone.save_member_rows(left)
            bizone.memberdb.remove_users_of(bizone._db(), code)        # 함께 쓰는 사람도
        gone = next((x for x in rows if x.get("code") == code), {})
        try:                                                           # 경쟁사 목록·소식도 (rivals.py)
            import rivals
            rivals.drop_company(sys.modules[__name__], gone.get("bizno"))
        except Exception:
            pass
        try:                                                           # 1:1 문의도 (support.py)
            import support
            support.drop_person(sys.modules[__name__], gone.get("bizno"))
        except Exception:
            pass
        return "200 OK", {"ok": True}
    if a in ("members/users/add", "members/users/remove"):        # 함께 쓰는 사람 (연간: 대표 포함 최대 3명)
        code = r.s("code")
        with locked():
            rec = next((x for x in bizone.member_rows() if x.get("code") == code), None) if code else None
            if not rec:
                return "404 Not Found", {"ok": False, "error": "없는 회원입니다."}
            if a.endswith("/add"):
                email = r.s("email")
                if not mail.EMAIL_RE.match(email):
                    return "400 Bad Request", {"ok": False, "error": "이메일 주소를 확인해 주세요."}
                u, err = bizone.add_user(rec, r.s("name"), r.s("phone"), email, by="관리자 " + me["name"])
            else:
                u = bizone.remove_user(rec, r.s("id"))
                err = "" if u else "없는 사용자입니다."
        if err:
            return "400 Bad Request", {"ok": False, "error": err}
        if a.endswith("/remove"):                    # 지운 사람의 앱 로그인도 끊음 (locked 밖 — drop_devices 가 따로 잠금)
            app_api.drop_devices(sys.modules[__name__], rec.get("bizno"), u["phone"])
        return "200 OK", {"ok": True, "users": bizone.member_users(rec)}
    if a in ("cancels/approve", "cancels/reject"):
        no = r.s("no")
        with locked():
            rows = bizone.cancel_rows()
            c = next((x for x in rows if x.get("no") == no), None)
            if not c:
                return "404 Not Found", {"ok": False, "error": "없는 해지 신청입니다."}
            if c.get("status") != "대기":
                return "400 Bad Request", {"ok": False, "error": "이미 처리된 신청입니다 (%s)." % c.get("status")}
            stamp = now_str()
            c.update(status="승인" if a.endswith("approve") else "반려", handled_by=me["name"],
                     memo=_clean(r.body.get("memo", ""), 200) or c.get("memo", ""))
            warn = ""
            if a.endswith("approve"):
                c["cancel_date"] = stamp
                members = bizone.member_rows()
                m = next((x for x in members if re.sub(r"\D", "", x.get("bizno", "")) == re.sub(r"\D", "", c.get("bizno", ""))), None)
                if m:
                    m.update(cancelled="Y", cancel_date=stamp, active="N")
                    bizone.save_member_rows(members)
                else:
                    warn = "회원목록에서 이 사업자번호를 찾지 못해 해지 파일만 승인 처리했습니다."
            bizone.write_cancels(rows)
        return "200 OK", {"ok": True, "warning": warn}
    if a in ("renewals/approve", "renewals/reject"):
        no = r.s("no")
        with locked():
            rows = bizone.renewal_rows()
            c = next((x for x in rows if x.get("no") == no), None)
            if not c:
                return "404 Not Found", {"ok": False, "error": "없는 연장 신청입니다."}
            if c.get("status") != "대기":
                return "400 Bad Request", {"ok": False, "error": "이미 처리된 신청입니다 (%s)." % c.get("status")}
            period = ""
            if a.endswith("approve"):
                if c.get("plan") not in bizone.PLAN_MONTHS:
                    return "400 Bad Request", {"ok": False, "error": "신청 요금제를 알 수 없습니다."}
                members = bizone.member_rows()
                m = next((x for x in members if re.sub(r"\D", "", x.get("bizno", "")) == re.sub(r"\D", "", c.get("bizno", ""))), None)
                if not m:
                    return "404 Not Found", {"ok": False, "error": "회원목록에서 이 사업자번호를 찾지 못했습니다. 회원 정보를 먼저 확인하세요."}
                s, e = bizone.renew_period(m, c["plan"])
                m.update(plan=c["plan"], until=e.strftime("%Y-%m-%d"), renewed=datetime.date.today().isoformat(), active="Y")
                bizone.save_member_rows(members)
                period = "%s ~ %s" % (s, e)
                c["period"] = period
            c.update(status="승인" if a.endswith("approve") else "반려", handled_by=me["name"], handled_at=now_str(),
                     memo=_clean(r.body.get("memo", ""), 200) or c.get("memo", ""))
            bizone.write_renewals(rows)
        mailed = None
        if period:                                  # 승인 → '이용 시작' 메일 (2026-12-08)
            mailed = not pay.send(m.get("email", ""), pay.start_mail(m, c["plan"], period))
        return "200 OK", {"ok": True, "period": period, "mailed": mailed}
    return "404 Not Found", {"ok": False, "error": "없는 기능입니다."}


def add_signup(r):
    """(HTTP 상태, 응답) — 홈페이지 신청 한 건 → bizone/members.xlsx. 같은 사업자번호는 그 줄을 고침"""
    b = r.body if isinstance(r.body, dict) else {}
    if str(b.get("company_url", "") or "").strip():      # 사람에겐 안 보이는 칸(봇 걸러내기) — 저장하지 않고 성공처럼
        return "200 OK", {"ok": True}
    bad = lambda msg: ("400 Bad Request", {"ok": False, "error": msg})  # noqa: E731
    name, person = _clean(b.get("name"), 60), _clean(b.get("person"), 30)
    bizno, phone = re.sub(r"\D", "", r.s("bizno")), re.sub(r"\D", "", r.s("phone"))
    email = r.s("email").lower()
    include, exclude = _word_list(b.get("include")), _word_list(b.get("exclude"))
    raw = b.get("kinds")
    picked = [str(k).strip() for k in (raw if isinstance(raw, list) else re.split(r"[,，]", str(raw or "")))][:10]
    picked = [k for k in picked if k]
    kinds = ", ".join(k for k in SIGNUP_KINDS if k in picked)
    if not name:
        return bad("사업명을 입력해 주세요.")
    if not valid_bizno(bizno):
        return bad("사업자번호 10자리를 다시 확인해 주세요.")
    if not person:
        return bad("이름을 입력해 주세요.")
    if not bizone.valid_phone(phone):
        return bad("연락처를 다시 확인해 주세요.")
    if len(email) > 254 or not EMAIL_RE.match(email):
        return bad("이메일 주소를 다시 확인해 주세요.")
    if not include:
        return bad("공고명 포함 단어를 하나 이상 입력해 주세요.")
    if not picked or any(k not in SIGNUP_KINDS for k in picked):
        return bad("공고 구분(용역·물품·공사)을 하나 이상 선택해 주세요.")
    if b.get("consent") is not True:
        return bad("개인정보 수집·이용에 동의해 주세요.")
    plan = r.s("plan") or "무료"          # 2026-12-08 신청 때 요금제 선택 — 월간·연간은 무료 체험으로 시작 + 연장 신청(입금 대기)
    if plan not in ("무료",) + tuple(bizone.PLAN_MONTHS):
        return bad("요금제(무료·월간·연간)를 골라 주세요.")
    paid = plan in bizone.PLAN_MONTHS
    with locked():
        if not rate_ok(r.ip):
            return TOO_MANY
        old = bizone.find_member(bizno)
        if old and not bizone._yes(old.get("cancelled"), False) and re.sub(r"\D", "", old.get("phone", "")) != phone:
            # 사업자번호만 알면 남의 연락처·이메일을 바꿔 앱 로그인·알림을 가로챌 수 있으므로, 사용 중인 회원은 등록 연락처가 맞을 때만 수정
            return "409 Conflict", {"ok": False, "error": "이미 가입된 사업자등록번호예요. 처음 신청 때 입력한 연락처로 다시 신청하시거나, "
                                                          "연락처가 바뀌었으면 관리자에게 문의해 주세요."}
        # 새 신청·무료 회원은 키워드 3개까지 (유료 회원이 다시 신청하면 그 요금제대로)
        cur_plan = old.get("plan", "") if old and not bizone._yes(old.get("cancelled"), False) else ""
        err = bizone.free_keyword_error(include, cur_plan if not bizone.is_free(cur_plan) or not paid else plan)   # 유료를 고르면 키워드 제한 없이 저장
        if err:
            return bad(err)
        if len(bizone.member_rows()) >= SIGNUP_MAX:
            return "503 Service Unavailable", {"ok": False, "error": "접수가 잠시 중단됐습니다. 나중에 다시 시도해 주세요."}
        code, updated = bizone.add_member({
            "joined": now_str(), "name": name, "bizno": "%s-%s-%s" % (bizno[:3], bizno[3:5], bizno[5:]),
            "person": person, "phone": fmt_phone(phone), "email": email, "include": include, "exclude": exclude,
            "kinds": kinds, "pre": "Y" if b.get("pre") is True else "N"})
        ref = partners.record(bizno, r.s("ref"), "서비스 신청")
        member = bizone.find_member(bizno) or {}
        no = ""
        if paid and bizone.is_free(member.get("plan")):          # 이미 유료 회원이 조건만 바꾸는 신청이면 연장 신청은 안 만듦
            no, _ = queue_renew(member, plan)
    msg = signup_message({"name": name, "person": person, "phone": fmt_phone(phone), "kinds": kinds,
                          "pre": "Y" if b.get("pre") is True else "N", "include": include, "exclude": exclude, "code": code}, updated)
    if no:
        msg += "\n선택 요금제: %s (입금 대기 · 연장 신청 %s번)" % (plan, no)
    alert(msg + ("\n소개: %s (%s)" % (ref["name"], ref["code"]) if ref else ""), admin_url(r))
    p = pay.info(plan, member, no) if no else None
    why = pay.send(email, pay.signup_mail(member, p, updated))
    out = {"ok": True, "already": updated, "code": code, "plan": plan if no else ("무료" if bizone.is_free(member.get("plan")) else member.get("plan")),
           "mailed": not why}
    if p:
        out["pay"] = p
    return "200 OK", out


def signup_message(m, updated=False):
    """신청 알림 문구 (members.xlsx 한 줄 dict 그대로 써도 됨)"""
    return ("[원픽] %s\n%s · %s %s\n구분: %s · 사전규격 %s\n포함: %s%s\n회원번호 %s"
            % ("신청 내용 변경 ✏️" if updated else "새 서비스 신청 🎉", m.get("name", ""), m.get("person", ""),
               m.get("phone", ""), m.get("kinds", "") or "용역", m.get("pre", "") or "Y", m.get("include", ""),
               ("\n제외: " + m["exclude"]) if m.get("exclude") else "", m.get("code", "")))


def handle(environ, start_response, prefix="/nara"):
    """wsgi.py 에서 PATH_INFO 가 prefix 로 시작할 때 호출"""
    r = Req(environ, prefix)
    try:
        return _route(r, start_response)
    except Exception as e:
        key, _ = core.get_key()
        try:  # NAS uWSGI 의 stderr 는 ASCII 일 수 있음 → 한글 오류 메시지로 로그 쓰다 죽지 않게
            sys.stderr.write(("[nara] %s\n" % core.mask(repr(e), key)).encode("ascii", "backslashreplace").decode("ascii"))
        except Exception:
            pass
        return fail(start_response, core.mask("서버 오류: %s" % e, key), "500 Internal Server Error")


def _route(r, sr):
    p = r.path
    # /nara → /nara/ (상대경로 화면이 제대로 동작하도록)
    if p == "" and not (r.env.get("PATH_INFO") or "").endswith("/"):
        sr("301 Moved Permanently", [("Location", r.prefix)])
        return [b""]
    if r.method == "GET" and p in STATIC:
        if STATIC[p] == "index.html":              # 조회기 기능은 관리자 페이지에 합침(2026-12-06) → 관리자는 그리로
            me = session_user(r.cookies.get(COOKIE, ""))
            if me and me["admin"] and admin_ip_ok(r.ip):
                sr("302 Found", [("Location", r.prefix + "admin"), ("Content-Length", "0")] + SEC)
                return [b""]
            if not me:                             # 로그인 안 한 방문자에겐 옛 조회기 화면 대신 홈페이지(2026-12-08). 관리자는 /nara/admin·login 으로
                sr("302 Found", [("Location", HOME_URL), ("Content-Length", "0")] + SEC)
                return [b""]
        return page(sr, STATIC[p])
    asset = p[6:] if p.startswith("admin/") else p
    if asset in ADMIN_ASSETS:                       # 관리자 화면의 CSS·JS (2026-12-07 admin.html 에서 나눔) — 관리자만
        me = session_user(r.cookies.get(COOKIE, ""))
        if r.method != "GET" or not admin_ip_ok(r.ip) or not me or not me["admin"]:
            return fail(sr, "없는 주소입니다.", "404 Not Found")
        with open(os.path.join(HERE, asset), "rb") as f:
            body = f.read()
        sr("200 OK", [("Content-Type", ADMIN_ASSETS[asset]), ("Content-Length", str(len(body))), ("Cache-Control", "no-cache"),
                      ("X-Robots-Tag", "noindex, nofollow")] + SEC)
        return [body]
    if p in ("admin", "admin/"):                    # 관리자 페이지
        me = session_user(r.cookies.get(COOKIE, ""))
        if r.method != "GET" or not admin_ip_ok(r.ip) or (me and not me["admin"]):
            return fail(sr, "없는 주소입니다.", "404 Not Found")
        if not me:                                 # 로그인 안 됨(텔레그램 버튼 등) → 로그인 화면 → 로그인하면 돌아옴
            sr("302 Found", [("Location", r.prefix + "login?next=admin"), ("Content-Length", "0")] + SEC)
            return [b""]
        return page(sr, "admin.html", [("X-Robots-Tag", "noindex, nofollow")])
    if p == "healthz":
        try:
            import sqlite3
            sqlite = sqlite3.sqlite_version
        except ImportError:
            sqlite = ""
        return reply(sr, {"ok": True, "python": sys.version.split()[0], "writable": os.access(DATA, os.W_OK),
                          "needSetup": not users(), "sqlite": sqlite})
    if not p.startswith("api/"):
        return fail(sr, "없는 주소입니다.", "404 Not Found")
    a = p[4:]

    # ---------- 원픽 홈페이지(다른 도메인)의 서비스 신청·해지신청 — CORS 허용 출처만
    if a in ("signup", "cancel", "renew"):
        cors = signup_cors(r)
        if r.env.get("HTTP_ORIGIN", "") not in SIGNUP_ORIGINS:
            return reply(sr, {"ok": False, "error": "허용되지 않은 요청입니다."}, "403 Forbidden", cors)
        if r.method == "OPTIONS":
            sr("204 No Content", cors + SEC)
            return [b""]
        if r.method != "POST" or r.env.get("HTTP_X_REQUESTED_WITH") != "nara":
            return reply(sr, {"ok": False, "error": "잘못된 요청입니다."}, "403 Forbidden", cors)
        status, obj = add_signup(r) if a == "signup" else add_cancel(r) if a == "cancel" else add_renew(r)
        if status.startswith("200") and obj.get("ok") and not obj.get("already") and obj.get("state", "requested") == "requested":   # 방문 통계의 사건(새 접수만)
            visits.event(DATA, ("signup_paid" if obj.get("pay") else "signup") if a == "signup" else a)
        return reply(sr, obj, status, cors)

    # ---------- 원픽 홈페이지 방문 통계 — 화면 그릴 때 한 번 (visits.py, IP 는 저장 안 함). 우리 사이트에서 온 것만 셈
    if a == "public/hit":
        if r.method == "GET":
            m = re.match(r"^https?://([^/:]+)", r.env.get("HTTP_REFERER", ""))
            host = m.group(1).lower() if m else ""
            if host.endswith(visits.OWN_HOSTS) or (host in ("localhost", "127.0.0.1") and is_private(r.ip)):
                try:
                    visits.hit(DATA, r.ip, r.env.get("HTTP_USER_AGENT", ""), r.qs.get("p", "/"), r.qs.get("r", ""), r.qs.get("u", ""))
                except Exception:
                    pass
        sr("204 No Content", [("Cache-Control", "no-store"), ("Content-Length", "0")] + SEC)
        return [b""]

    # ---------- 원픽 홈페이지 '실시간 예시' — 금액 큰 공고 TOP10 (공개 공고 정보만, 로그인 없이 GET)
    if a == "public/top":
        cors = [("Vary", "Origin")]
        if r.env.get("HTTP_ORIGIN", "") in SIGNUP_ORIGINS:
            cors += [("Access-Control-Allow-Origin", r.env["HTTP_ORIGIN"]), ("Access-Control-Allow-Methods", "GET")]
        if r.method != "GET":
            return reply(sr, {"ok": False, "error": "잘못된 요청입니다."}, "405 Method Not Allowed", cors)
        try:
            return reply(sr, app_api.public_top(), "200 OK", cors)
        except Exception:                          # 데이터 문제로 홈페이지가 깨지지 않게 — 빈 목록이면 예시 문구 유지
            return reply(sr, {"ok": False, "items": []}, "200 OK", cors)

    # ---------- 원픽 홈페이지 '우리 회사 낙찰 성적표' — 공개 개찰결과로 만든 숫자만, 로그인 없이 GET (showcase.py)
    if a == "public/company":
        cors = [("Vary", "Origin")]
        if r.env.get("HTTP_ORIGIN", "") in SIGNUP_ORIGINS:
            cors += [("Access-Control-Allow-Origin", r.env["HTTP_ORIGIN"]), ("Access-Control-Allow-Methods", "GET")]
        if r.method != "GET":
            return reply(sr, {"ok": False, "error": "잘못된 요청입니다."}, "405 Method Not Allowed", cors)
        with locked():
            ok = rate_ok(r.ip, SCORE_RATE, 20, 600)
        if not ok:
            return reply(sr, TOO_MANY[1], TOO_MANY[0], cors)
        import showcase
        try:
            res = showcase.scorecard(r.qs.get("q", ""))
            if res.get("ok"):
                visits.event(DATA, "score")
            return reply(sr, res, "200 OK", cors)
        except Exception:
            return reply(sr, {"ok": False, "error": "잠시 후 다시 시도해 주세요."}, "200 OK", cors)

    if r.method == "POST" and r.env.get("HTTP_X_REQUESTED_WITH") != "nara":
        return fail(sr, "잘못된 요청입니다.", "403 Forbidden")

    # ---------- 블로그 자동 입력 도구 (PC 스크립트, 토큰) — 주간 글 다음 차례 받기·게시 표시만
    if a.startswith("blogbot/"):
        auth = r.env.get("HTTP_AUTHORIZATION", "")
        if not weekly.bot_ok(auth[7:].strip() if auth.startswith("Bearer ") else ""):
            return fail(sr, "인증에 실패했습니다.", "401 Unauthorized")
        if a == "blogbot/next" and r.method == "GET":
            skip = {x.strip() for x in r.qs.get("skip", "").split(",") if x.strip()}   # 이미 임시저장한 "주/업종"
            return reply(sr, {"ok": True, "next": weekly.bot_next(skip)})
        if a == "blogbot/posted" and r.method == "POST":
            url = r.s("url")
            if url and not re.match(r"^https://(m\.)?blog\.naver\.com/", url):
                return fail(sr, "블로그 글 주소가 아닙니다.", "400 Bad Request")
            p = weekly.mark_posted(r.s("week"), r.s("slug"), True, url)
            if not p:
                return fail(sr, "글이 없습니다.", "404 Not Found")
            return reply(sr, {"ok": True, "blogPosted": p["blogPosted"], "next": weekly.next_to_post()})
        if a == "blogbot/week" and r.method == "GET":   # 쇼츠 영상 만들기용 (PC dev/shorts)
            w = weekly.bot_week(r.qs.get("week", ""))
            return reply(sr, {"ok": bool(w), "week": w}) if w else fail(sr, "주간 글이 없습니다.", "404 Not Found")
        if a in ("blogbot/congrats", "blogbot/monthly") and r.method == "GET":   # 낙찰 축하 카드·월간 동향 (PC dev/congrats·dev/monthly)
            import showcase
            if a == "blogbot/congrats":
                week = r.qs.get("week", "")
                return reply(sr, showcase.congrats(week if re.match(r"^\d{8}$", week) else ""))
            ym = r.qs.get("ym", "")
            return reply(sr, showcase.monthly(ym if re.match(r"^\d{6}$", ym) else ""))
        if a == "blogbot/notify" and r.method == "POST":
            # PC 자동 임시저장(작업 스케줄러) 결과를 텔레그램으로 — 짧은 글만, 1시간 6번까지 (2026-12-05)
            text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", r.s("text"))[:600].strip()
            if not text:
                return fail(sr, "알림 내용이 없습니다.", "400 Bad Request")
            now = time.time()
            BOT_NOTIFY[:] = [t for t in BOT_NOTIFY if now - t < 3600]
            if len(BOT_NOTIFY) >= 6:
                return fail(sr, "알림을 너무 자주 보냈습니다.", "429 Too Many Requests")
            BOT_NOTIFY.append(now)
            import telegram
            return reply(sr, {"ok": True, "sent": bool(telegram.notify("[원픽 블로그] " + text))})
        # 홍보 현황 (2026-12-07) — PC 단계 보고 · 다시 실행 명령 · 미리보기 파일 (promo.py)
        import promo
        try:
            if a == "blogbot/status" and r.method == "POST":
                return reply(sr, {"ok": True, "saved": promo.report_step(r.body)})
            if a == "blogbot/command" and r.method == "GET":
                return reply(sr, {"ok": True, "command": promo.take_command()})
            if a == "blogbot/command" and r.method == "POST":
                cmd = promo.finish_command(r.s("id"), bool(r.body.get("ok")), r.s("msg"))
                return reply(sr, {"ok": bool(cmd), "command": cmd})
            if a == "blogbot/files" and r.method == "GET":
                return reply(sr, {"ok": True, "files": promo.list_files(r.qs.get("w", ""))})
            if a == "blogbot/upload" and r.method == "POST":   # 날 바이트 조각 (JSON 아님) — r.body 를 읽지 말 것
                n = int(r.env.get("CONTENT_LENGTH") or 0)
                if not 0 < n <= promo.CHUNK:
                    return fail(sr, "조각 크기가 틀렸습니다.", "400 Bad Request")
                done = promo.save_chunk(r.qs.get("w", ""), r.qs.get("f", ""), int(r.qs.get("off", "-1")),
                                        int(r.qs.get("total", "0")), r.env["wsgi.input"].read(n))
                return reply(sr, {"ok": True, "done": done})
        except ValueError as e:
            return fail(sr, str(e), "400 Bad Request")
        return fail(sr, "없는 기능입니다.", "404 Not Found")

    # ---------- 원픽 안드로이드 앱 (쿠키 대신 기기 토큰) — app_api.py
    if a.startswith("app/"):
        status, obj = app_api.route(sys.modules[__name__], r, a[4:])
        return reply(sr, obj, status)

    # ---------- 로그인 없이
    if a == "setup-status":
        return reply(sr, {"needSetup": not users(), "allowed": is_private(r.ip)})
    if a == "setup" and r.method == "POST":
        if users():
            return fail(sr, "이미 관리자가 있습니다.", "403 Forbidden")
        if not is_private(r.ip):
            return fail(sr, "최초 관리자 설정은 내부망(같은 공유기)에서만 할 수 있습니다.", "403 Forbidden")
        err = add_user(r.s("username"), str(r.body.get("password", "")), True)
        if err:
            return fail(sr, err)
        return reply(sr, {"ok": True}, extra=[("Set-Cookie", r.cookie(new_session(r.s("username")), SESSION_SEC))])
    if a == "login" and r.method == "POST":
        if too_many_fails(r.ip):
            return fail(sr, "로그인 실패가 많아 10분간 잠겼습니다.", "429 Too Many Requests")
        rec = users().get(r.s("username"))
        if not rec or not check_pw(str(r.body.get("password", "")), rec["pw"]):
            note_fail(r.ip)
            time.sleep(0.7)
            return fail(sr, "아이디 또는 비밀번호가 틀렸습니다.", "401 Unauthorized")
        if need_otp(r, rec):                       # 2단계: 텔레그램 인증번호
            code = re.sub(r"\D", "", r.s("otp"))
            if not code:
                err = send_otp(r.s("username"), r.ip)
                if err:
                    return fail(sr, err, "503 Service Unavailable")
                return reply(sr, {"ok": False, "otp": True, "message": "텔레그램으로 보낸 6자리 인증번호를 입력하세요. (5분 안에)"})
            if not check_otp(r.s("username"), code):
                note_fail(r.ip)
                time.sleep(0.7)
                return fail(sr, "인증번호가 틀렸거나 만료됐습니다. 다시 받으려면 '인증번호 다시 받기'를 누르세요.",
                            "401 Unauthorized", otp=True)
        return reply(sr, {"ok": True}, extra=[("Set-Cookie", r.cookie(new_session(r.s("username")), SESSION_SEC))])

    # ---------- 로그인 필요
    sid = r.cookies.get(COOKIE, "")
    me = session_user(sid)
    if not me:
        return fail(sr, "로그인이 필요합니다.", "401 Unauthorized", login=True)

    if a == "me":
        return reply(sr, {"user": me["name"], "admin": me["admin"]})
    if a == "logout":
        drop_session(sid)
        return reply(sr, {"ok": True}, extra=[("Set-Cookie", r.cookie("", 0))])
    if a == "specs":
        refresh = r.qs.get("refresh") == "1" and me["admin"]
        out, errs = [], []
        for pk in core.load_apis():
            try:
                out.append(core.fetch_spec(pk, refresh))
            except Exception as e:
                errs.append("%s: %s" % (pk, e))
        return reply(sr, {"apis": out, "errors": errs})
    if a == "key-status":
        k, src = core.get_key()
        return reply(sr, {"hasKey": bool(k), "source": src if me["admin"] else "", "length": len(k) if me["admin"] else 0})
    if a == "usage":
        d = jread(USAGE, {}).get(today(), {"api": {}, "user": {}})
        out = {"date": today(), "limit": DAILY_LIMIT, "api": d.get("api", {}), "mine": d.get("user", {}).get(me["name"], 0)}
        if me["admin"]:
            out["user"] = d.get("user", {})
        return reply(sr, out)
    if a == "call" and r.method == "POST":
        pk = r.s("pk")
        if pk not in core.load_apis():
            return fail(sr, "등록되지 않은 API입니다.", "400 Bad Request")
        op = r.s("op")
        if not re.match(r"^[A-Za-z0-9_]+$", op):
            return fail(sr, "잘못된 오퍼레이션입니다.")
        kws = [k.strip() for k in re.split(r"[,\n]", str(r.body.get("keywords", ""))) if k.strip()][:10]
        params = {str(k): str(v) for k, v in (r.body.get("params") or {}).items() if re.match(r"^[A-Za-z0-9_]+$", str(k))}
        _CTX.pk, _CTX.user = pk, me["name"]
        res = core.call_all(pk, op, params, max(1, int(r.body.get("pageNo") or 1)),
                            max(1, min(999, int(r.body.get("numOfRows") or 100))),
                            bool(r.body.get("allPages")), r.s("kwParam"), kws)
        return reply(sr, res)
    if a == "password" and r.method == "POST":
        new = str(r.body.get("new", ""))
        with locked():
            u = users()
            if not check_pw(str(r.body.get("old", "")), u[me["name"]]["pw"]):
                return fail(sr, "현재 비밀번호가 틀렸습니다.")
            err = validate_pw(new)
            if err:
                return fail(sr, err)
            u[me["name"]]["pw"] = hash_pw(new)
            jwrite(USERS, u)
        bump_ver(me["name"])                       # 다른 기기 로그인 끊기
        return reply(sr, {"ok": True}, extra=[("Set-Cookie", r.cookie(new_session(me["name"]), SESSION_SEC))])

    # ---------- 관리자 전용
    if not me["admin"]:
        return fail(sr, "관리자만 할 수 있습니다.", "403 Forbidden")
    if a.startswith("admin/"):                     # 관리자 페이지 API (회원·해지·리포트)
        if not admin_ip_ok(r.ip):
            return fail(sr, "없는 주소입니다.", "404 Not Found")
        if a == "admin/reports/file":              # 리포트 엑셀 내려받기
            path = report.report_path(r.qs.get("c", ""), r.qs.get("f", ""))
            if not path:
                return fail(sr, "파일이 없습니다.", "404 Not Found")
            with open(path, "rb") as fh:
                body = fh.read()
            f = r.qs.get("f", "")
            sr("200 OK", [("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                          ("Content-Length", str(len(body))),
                          ("Content-Disposition", "attachment; filename=\"%s\"" % f)] + SEC)
            return [body]
        if a == "admin/promo/file":                # 홍보 미리보기 (쇼츠 mp4·카드 png·글 txt) — 영상 넘겨 보기용 Range 지원
            import promo
            path = promo.file_path(r.qs.get("w", ""), r.qs.get("f", ""))
            if not path:
                return fail(sr, "파일이 없습니다.", "404 Not Found")
            f = r.qs.get("f", "")
            ctype = {"mp4": "video/mp4", "png": "image/png"}.get(f.rsplit(".", 1)[-1], "text/plain; charset=utf-8")
            size = os.path.getsize(path)
            start, end, status = 0, size - 1, "200 OK"
            m = re.match(r"bytes=(\d*)-(\d*)$", r.env.get("HTTP_RANGE", ""))
            if m and (m.group(1) or m.group(2)) and size:
                if m.group(1):
                    start, end = int(m.group(1)), min(int(m.group(2) or size - 1), size - 1)
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end:
                    sr("416 Range Not Satisfiable", [("Content-Range", "bytes */%d" % size), ("Content-Length", "0")] + SEC)
                    return [b""]
                status = "206 Partial Content"
            with open(path, "rb") as fh:
                fh.seek(start)
                body = fh.read(end - start + 1)
            disp = ("attachment" if r.qs.get("dl") else "inline") + "; filename*=UTF-8''" + quote(f)
            hdr = [("Content-Type", ctype), ("Content-Length", str(len(body))), ("Accept-Ranges", "bytes"),
                   ("Content-Disposition", disp)]
            if status.startswith("206"):
                hdr.append(("Content-Range", "bytes %d-%d/%d" % (start, end, size)))
            sr(status, hdr + SEC)
            return [body]
        if a == "admin/collected/xlsx":            # 수집 정보 조회 결과 엑셀 (지금 조건, 최대 EXPORT_MAX 줄)
            import history
            import tempfile
            res = history.query(r.qs, export=True)
            name, sheets = history.export_sheet(res)
            fd, tmp = tempfile.mkstemp(suffix=".xlsx")
            os.close(fd)
            try:
                bizone.write_xlsx(tmp, sheets)
                with open(tmp, "rb") as fh:
                    body = fh.read()
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            fn = "wonpick_%s_%s.xlsx" % (res["kind"], now_str()[:10].replace("-", ""))
            dl = "원픽_수집정보_%s_%s.xlsx" % (name, now_str()[:10].replace("-", ""))
            sr("200 OK", [("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                          ("Content-Length", str(len(body))),
                          ("Content-Disposition", "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (fn, quote(dl)))] + SEC)
            return [body]
        status, obj = admin_api(r, a[6:], me)
        return reply(sr, obj, status)
    if a == "users":
        return reply(sr, {"users": [{"name": n, "admin": bool(v.get("admin")), "created": v.get("created", "")}
                                    for n, v in sorted(users().items())]})
    if a == "automate/files":                      # 회원별 오늘 결과 파일 목록
        return reply(sr, {"ok": True, "members": bizone.list_files(), "state": bizone.load_state(),
                          "hasMembersFile": bool(bizone.file_path("", bizone.MEMBERS_FILE))})
    if a == "automate/file":                       # 결과 파일·회원목록 내려받기 (bizone 폴더는 웹 공개 안 함)
        c, f = r.qs.get("c", ""), r.qs.get("f", "")
        path = bizone.file_path(c, f, r.qs.get("b") == "1")
        if not path:
            return fail(sr, "파일이 없습니다.", "404 Not Found")
        with open(path, "rb") as fh:
            body = fh.read()
        ctype = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if f.endswith(".xlsx")
                 else "text/csv; charset=utf-8")
        dl = f if not c else "%s_%s" % ("전체" if c == bizone.ALL_DIR else bizone.member_names().get(c, c), f)
        sr("200 OK", [("Content-Type", ctype), ("Content-Length", str(len(body))),
                      ("Content-Disposition", "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (f, quote(dl)))] + SEC)
        return [body]
    if a == "signups":                             # 회원 신청 목록 (members.xlsx, 입력일자 최신순)
        rows = sorted(bizone.member_rows(), key=lambda x: x.get("joined", ""), reverse=True)
        return reply(sr, {"ok": True, "members": rows})
    if r.method != "POST":
        return fail(sr, "없는 기능입니다.", "404 Not Found")
    if a == "automate":                            # 그날 입찰공고·사전규격 전체 수집 → 회원별 xlsx (bizone.run)
        _CTX.pk, _CTX.user = bizone.PK, me["name"]
        apis = core.load_apis()
        if bizone.PK not in apis:
            return fail(sr, "입찰공고정보서비스(%s)가 API 목록에 없습니다." % bizone.PK)
        return reply(sr, bizone.run(apis=apis))
    if a == "users/add":
        err = add_user(r.s("username"), str(r.body.get("password", "")), bool(r.body.get("admin")))
        return reply(sr, {"ok": not err, "error": err})
    if a == "users/delete":
        n = r.s("username")
        if n == me["name"]:
            return fail(sr, "자기 자신은 삭제할 수 없습니다.")
        with locked():
            u = users()
            u.pop(n, None)
            jwrite(USERS, u)
        bump_ver(n)
        return reply(sr, {"ok": True})
    if a == "users/reset":
        n, pw = r.s("username"), str(r.body.get("password", ""))
        err = validate_pw(pw)
        if err:
            return fail(sr, err)
        with locked():
            u = users()
            if n not in u:
                return fail(sr, "없는 사용자입니다.")
            u[n]["pw"] = hash_pw(pw)
            jwrite(USERS, u)
        bump_ver(n)
        return reply(sr, {"ok": True})
    if a == "key":
        k = r.s("key")
        if not k:
            if os.path.exists(core.KEY_FILE):
                os.remove(core.KEY_FILE)
            return reply(sr, {"ok": True, "cleared": True})
        if not re.match(r"^[A-Za-z0-9+/=%]{20,200}$", k):
            return fail(sr, "인증키 형식이 올바르지 않습니다.")
        with open(core.KEY_FILE, "w", encoding="utf-8") as f:
            f.write(k)
        return reply(sr, {"ok": True})
    if a == "add":
        pk = re.sub(r"\D", "", r.s("pk"))
        if not pk:
            return fail(sr, "publicDataPk(숫자)를 입력하세요.")
        spec = core.fetch_spec(pk, refresh=True)
        lst = core.load_apis()
        if pk not in lst:
            lst.append(pk)
            core.save_apis(lst)
        return reply(sr, {"ok": True, "title": spec["title"]})
    if a == "remove":
        core.save_apis([x for x in core.load_apis() if x != r.s("pk")])
        return reply(sr, {"ok": True})
    return fail(sr, "없는 기능입니다.", "404 Not Found")
