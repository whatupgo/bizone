"""원픽 홈페이지 방문 통계 (2026-12-08) — 외부 분석 도구 없이 서버에서 하루 단위로만 셈.

- 홈페이지·주간 글이 `GET api/public/hit?p=경로&r=들어온 곳&u=utm_source` 를 부름(화면 그릴 때 한 번).
- 저장: data/visits/YYYYMM.json = {"days": {"YYYYMMDD": {"v": 조회, "u": 방문자, "ev": {signup: n, …},
  "pages": {경로: n}, "refs": {들어온 곳: n}, "utm": {이름: n}}}}
- 방문자 수: 그날의 무작위 salt + IP + 브라우저 정보를 sha256 으로 줄인 값을 그날 파일(_seen_YYYYMMDD.json)에만 두고
  이틀 지나면 지움 → IP·브라우저 정보 자체는 어디에도 저장하지 않음(개인정보 아님).
- 신청·연장·성적표 조회 같은 '사건'은 서버가 처리할 때 event() 로 셈(홈페이지 스크립트를 막아도 정확).
"""
import datetime
import glob
import hashlib
import json
import os
import re
import secrets
from contextlib import contextmanager

try:
    import fcntl
except ImportError:            # Windows 로컬
    fcntl = None

MAX_KEYS = 150                 # 하루 pages·refs·utm 칸 수 한도 (넘으면 '기타')
PER_VISITOR = 300              # 한 방문자가 하루에 셀 수 있는 조회 수 (새로고침 폭탄 방지)
BOT_RE = re.compile(r"bot|spider|crawl|slurp|preview|headless|facebookexternalhit|lighthouse|python|curl|wget", re.I)
OWN_HOSTS = ("wonpick.kr", "wonpick.dscloud.biz")
EVENTS = ("signup", "signup_paid", "renew", "cancel", "score")


def _dir(data):
    d = os.path.join(data, "visits")
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    return d


@contextmanager
def _locked(data):
    f = open(os.path.join(_dir(data), ".lock"), "a+")
    try:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        yield
    finally:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_UN)
        f.close()


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, obj):
    tmp = "%s.%s.tmp" % (path, secrets.token_hex(4))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def _bump(d, key, n=1):
    if key not in d and len(d) >= MAX_KEYS:
        key = "기타"
    d[key] = d.get(key, 0) + n


def _day_rec(month, day):
    return month.setdefault("days", {}).setdefault(day, {"v": 0, "u": 0, "ev": {}, "pages": {}, "refs": {}, "utm": {}})


def ref_name(ref):
    """들어온 곳 → 짧은 이름 (검색·SNS 는 묶음, 그 밖은 도메인). 우리 사이트·없음 = '직접'"""
    ref = (ref or "").strip().lower()
    m = re.match(r"^(?:https?://)?([a-z0-9.-]+)", ref)
    host = m.group(1) if m else ""
    if not host or host.endswith(OWN_HOSTS) or host in ("localhost", "127.0.0.1"):
        return "직접"
    for key, name in (("naver", "네이버"), ("google", "구글"), ("daum", "다음"), ("kakao", "카카오"), ("bing", "빙"),
                      ("youtube", "유튜브"), ("instagram", "인스타그램"), ("facebook", "페이스북"), ("threads", "스레드"),
                      ("tistory", "티스토리"), ("t.co", "X"), ("twitter", "X"), ("x.com", "X")):
        if key in host:
            return name
    return host[4:] if host.startswith("www.") else host


def _clean(s, n):
    return re.sub(r"[\x00-\x1f<>\"']", "", str(s or ""))[:n]


def hit(data, ip, ua, path="/", ref="", utm="", now=None):
    """조회 한 번. 봇이면 안 셈. 반환 True = 셈"""
    if not ua or BOT_RE.search(ua):
        return False
    now = now or datetime.datetime.now()
    day = now.strftime("%Y%m%d")
    path = _clean(path, 80) or "/"
    if not path.startswith("/"):
        path = "/" + path
    path = path.split("?")[0].split("#")[0]
    if path.endswith("/index.html"):
        path = path[:-10]
    with _locked(data):
        d = _dir(data)
        salt_path = os.path.join(d, "_salt_%s.txt" % day)
        try:
            with open(salt_path, encoding="ascii") as f:
                salt = f.read().strip()
        except OSError:
            salt = secrets.token_hex(16)
            with open(salt_path, "w", encoding="ascii") as f:
                f.write(salt)
        vid = hashlib.sha256(("%s|%s|%s" % (salt, ip, ua)).encode("utf-8", "replace")).hexdigest()[:16]
        seen_path = os.path.join(d, "_seen_%s.json" % day)
        seen = _read(seen_path, {})
        n = seen.get(vid, 0)
        if n >= PER_VISITOR:
            return False
        seen[vid] = n + 1
        _write(seen_path, seen)
        mpath = os.path.join(d, "%s.json" % day[:6])
        month = _read(mpath, {})
        rec = _day_rec(month, day)
        rec["v"] += 1
        if n == 0:
            rec["u"] += 1
            _bump(rec["refs"], ref_name(ref))            # 들어온 곳은 그날 첫 조회 때만 (사이트 안 이동은 안 셈)
            u = _clean(utm, 40)
            if u:
                _bump(rec["utm"], u)
        _bump(rec["pages"], path)
        _write(mpath, month)
        for old in glob.glob(os.path.join(d, "_s*_*.*")):   # 이틀 지난 salt·방문자 파일 삭제
            m = re.search(r"_(\d{8})\.", old)
            if m and m.group(1) < (now - datetime.timedelta(days=1)).strftime("%Y%m%d"):
                try:
                    os.remove(old)
                except OSError:
                    pass
    return True


def event(data, name, now=None):
    """신청·연장 같은 사건 하나 (서버가 처리 성공 때 부름). 실패해도 예외 안 냄"""
    try:
        now = now or datetime.datetime.now()
        day = now.strftime("%Y%m%d")
        with _locked(data):
            mpath = os.path.join(_dir(data), "%s.json" % day[:6])
            month = _read(mpath, {})
            _bump(_day_rec(month, day)["ev"], name)
            _write(mpath, month)
    except Exception:
        pass


def summary(data, days=30, today=None):
    """관리자 화면용: 최근 days 일 날짜별 숫자 + 기간 합계·상위 목록"""
    today = today or datetime.date.today()
    days = max(1, min(int(days or 30), 400))
    months, series = {}, []
    tot = {"v": 0, "u": 0, "ev": {}, "pages": {}, "refs": {}, "utm": {}}
    for i in range(days - 1, -1, -1):
        d = today - datetime.timedelta(days=i)
        ym, key = d.strftime("%Y%m"), d.strftime("%Y%m%d")
        if ym not in months:
            months[ym] = _read(os.path.join(data, "visits", "%s.json" % ym), {})
        rec = months[ym].get("days", {}).get(key) or {}
        ev = rec.get("ev", {})
        series.append({"day": key, "v": rec.get("v", 0), "u": rec.get("u", 0),
                       "signup": ev.get("signup", 0) + ev.get("signup_paid", 0), "ev": ev})
        tot["v"] += rec.get("v", 0)
        tot["u"] += rec.get("u", 0)
        for k in ("ev", "pages", "refs", "utm"):
            for name, n in (rec.get(k) or {}).items():
                tot[k][name] = tot[k].get(name, 0) + n

    def top(d, n=15):
        return [{"name": k, "n": v} for k, v in sorted(d.items(), key=lambda x: -x[1])[:n]]
    signups = tot["ev"].get("signup", 0) + tot["ev"].get("signup_paid", 0)
    return {"ok": True, "days": days, "series": series,
            "total": {"views": tot["v"], "visitors": tot["u"], "signups": signups, "events": tot["ev"],
                      "rate": round(100.0 * signups / tot["u"], 2) if tot["u"] else None},
            "pages": top(tot["pages"]), "refs": top(tot["refs"]), "utm": top(tot["utm"])}
