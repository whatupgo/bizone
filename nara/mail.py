# -*- coding: utf-8 -*-
"""
메일 발송 (SMTP) — 앱 로그인 인증번호 등. 표준 라이브러리(smtplib)만 사용

- 설정은 관리자 페이지 '✉️ 메일 발송' 탭에서 저장 → data/mail.json (웹 공개 안 됨, 600)
  {host, port, security: ssl|starttls|none, user, password, from_addr, from_name}
- 비밀번호는 status()·오류 문구에 절대 나오지 않음
- 예: Gmail = smtp.gmail.com / 465 / ssl / 계정 / '앱 비밀번호'(구글 계정 2단계 인증 후 발급)
      네이버 = smtp.naver.com / 465 / ssl (네이버 메일 환경설정에서 SMTP 사용 켜기)
"""
import json
import os
import re
import secrets
import smtplib
import socket
import ssl
import time
from email import encoders
from email.header import Header
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid

TIMEOUT = 12
SECURITIES = ("ssl", "starttls", "none")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.\-]{3,253}$")


class MailError(Exception):
    pass


def _path():
    return os.path.join(os.environ.get("NARA_DATA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"),
                        "mail.json")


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


def configured():
    d = load()
    return bool(d.get("host") and d.get("from_addr"))


def set_config(body):
    """관리자 페이지 저장. 비밀번호를 비우면 기존 비밀번호 유지. 오류 문구 또는 ''"""
    old = load()
    host = str(body.get("host", "")).strip()
    sec = str(body.get("security", "ssl")).strip()
    user = str(body.get("user", "")).strip()[:120]
    from_addr = str(body.get("from_addr", "")).strip()[:120]
    from_name = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("from_name", "") or "")).strip()[:40]
    pw = str(body.get("password", "") or "")
    try:
        port = int(body.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not HOST_RE.match(host):
        return "SMTP 서버 주소를 확인하세요. (예: smtp.gmail.com)"
    if not 1 <= port <= 65535:
        return "포트 번호를 확인하세요. (보통 465 또는 587)"
    if sec not in SECURITIES:
        return "보안 방식은 ssl / starttls / none 중 하나입니다."
    if not EMAIL_RE.match(from_addr):
        return "보내는 사람 메일 주소를 확인하세요."
    same_user = user.lower() == str(old.get("user", "")).strip().lower()
    if not pw and user and old.get("password") and not same_user:   # 아이디가 바뀌었는데 비밀번호 칸이 비면 조용히 지우지 않음
        return "아이디(메일 계정)를 바꾸면 비밀번호도 다시 입력하세요."      # (2026-12-06 브라우저 자동 채움 등으로 비밀번호가 지워져 발송 실패)
    d = {"host": host, "port": port, "security": sec, "user": user, "from_addr": from_addr, "from_name": from_name,
         "password": pw if pw else (old.get("password", "") if same_user else "")}
    for k in ("last_sent", "last_error", "daily_on"):
        if old.get(k):
            d[k] = old[k]
    save(d)
    return ""


def status():
    d = load()
    return {"configured": configured(), "host": d.get("host", ""), "port": d.get("port", ""),
            "security": d.get("security", "ssl"), "user": d.get("user", ""), "hasPassword": bool(d.get("password")),
            "fromAddr": d.get("from_addr", ""), "fromName": d.get("from_name", ""),
            "lastSent": d.get("last_sent", ""), "lastError": d.get("last_error", ""), "dailyOn": bool(d.get("daily_on"))}


def _hide(msg, d):
    msg = str(msg)
    if d.get("password"):
        msg = msg.replace(d["password"], "****")
    return msg[:200]


def build_message(text, html=None, attachments=None):
    """본문(텍스트, 선택 HTML) + 첨부 [(파일이름, 바이트, MIME 형식)] → MIME 메시지 (머리글은 send 가 채움)"""
    body = MIMEText(text, "plain", "utf-8")
    if html:
        alt = MIMEMultipart("alternative")
        alt.attach(body)
        alt.attach(MIMEText(html, "html", "utf-8"))
        body = alt
    if not attachments:
        return body
    msg = MIMEMultipart("mixed")
    msg.attach(body)
    for name, data, ctype in attachments:
        main, _, sub = (ctype or "application/octet-stream").partition("/")
        part = MIMEBase(main, sub)
        part.set_payload(data)
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", "attachment", filename=("utf-8", "", name))   # 한글 파일 이름(RFC 2231)
        msg.attach(part)
    return msg


def send(to, subject, text, html=None, attachments=None):
    """메일 한 통 (텍스트 본문, 선택: HTML 본문·첨부). 실패 시 MailError — 비밀번호는 가림"""
    d = load()
    if not configured():
        raise MailError("메일 발송이 아직 설정되지 않았습니다.")
    if not EMAIL_RE.match(str(to or "")):
        raise MailError("받는 사람 메일 주소가 올바르지 않습니다.")
    if d.get("user") and not d.get("password"):
        raise MailError("메일 비밀번호(앱 비밀번호)가 저장돼 있지 않습니다. 관리자 ✉️ 메일 발송 탭에서 다시 입력해 저장하세요.")
    msg = build_message(text, html, attachments)
    msg["Subject"] = str(Header(subject, "utf-8"))
    msg["From"] = formataddr((str(Header(d.get("from_name") or "원픽", "utf-8")), d["from_addr"]))
    msg["To"] = to
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=d["from_addr"].split("@")[-1])
    try:
        if d.get("security") == "ssl":
            s = smtplib.SMTP_SSL(d["host"], int(d["port"]), timeout=TIMEOUT, context=ssl.create_default_context())
        else:
            s = smtplib.SMTP(d["host"], int(d["port"]), timeout=TIMEOUT)
        try:
            if d.get("security") == "starttls":
                s.starttls(context=ssl.create_default_context())
            if d.get("user"):
                s.login(d["user"], d.get("password", ""))
            s.sendmail(d["from_addr"], [to], msg.as_string())
        finally:
            try:
                s.quit()
            except (smtplib.SMTPException, OSError):
                pass
    except smtplib.SMTPAuthenticationError:
        err = "메일 계정 로그인 실패 — 아이디·비밀번호(Gmail 은 앱 비밀번호)를 확인하세요."
    except (smtplib.SMTPException, socket.timeout, OSError, ssl.SSLError) as e:
        err = "메일 서버 오류: %s" % _hide("%s %s" % (type(e).__name__, e), d)
    else:
        err = ""
    d = load()
    if err:
        d["last_error"] = "%s %s" % (time.strftime("%Y-%m-%d %H:%M"), err)
        save(d)
        raise MailError(err)
    d["last_sent"] = time.strftime("%Y-%m-%d %H:%M:%S")
    d.pop("last_error", None)
    save(d)
    return True


def set_daily(on):
    """매일 회원 메일 켜기/끄기 (기본 꺼짐 — 관리자가 미리 받아 보고 켬)"""
    d = load()
    d["daily_on"] = bool(on)
    save(d)


def mask_email(e):
    """kim1234@example.com → ki*****@example.com"""
    e = str(e or "")
    name, at, dom = e.partition("@")
    if not at:
        return ""
    keep = 2 if len(name) > 3 else 1
    return name[:keep] + "*" * max(3, len(name) - keep) + "@" + dom
