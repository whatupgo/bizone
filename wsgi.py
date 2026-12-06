# -*- coding: utf-8 -*-
"""
blog.wonpick.dscloud.biz — 파이썬 웹서비스 (Synology Web Station + uWSGI, Python 3.9)

Web Station 설정
  가상 호스트 → Backend → 스크립트 언어: Python (Default Profile, Python 3.9)
  WSGI file : web/blog/wsgi.py      호출 가능(callable): application

구조
  - 표준 라이브러리만 사용 (패키지 설치 불필요, Python 3.9 호환)
  - /api/...  : 파이썬이 처리하는 기능 (ROUTES에 함수만 추가하면 됨)
  - 그 외     : 이 폴더의 정적 파일(index.html, 이미지, css 등)을 그대로 제공
  - .py 원본·숨김 파일·data 폴더는 웹으로 내려받을 수 없음
"""
import datetime
import json
import mimetypes
import os
import platform
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")          # 파이썬이 저장하는 파일 (웹에서 차단)
STARTED = time.time()
BLOCKED_EXT = {".py", ".pyc", ".pyo", ".ini", ".cfg", ".log", ".sqlite", ".db", ".env", ".toml", ".yml", ".yaml"}
BLOCKED_DIRS = {"data", "__pycache__", "nara", "bizone"}   # nara 는 위 라우터가 따로 처리, bizone(업체별 결과)은 나라 관리자 화면에서만

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/webp", ".webp")


# ======================================================================= 응답 도우미
def json_response(start_response, obj, status="200 OK"):
    body = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
    start_response(status, [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
    ])
    return [body]


def text_response(start_response, status, text):
    body = text.encode("utf-8")
    start_response(status, [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body)))])
    return [body]


def read_json_body(environ, limit=100_000):
    try:
        n = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        n = 0
    if n <= 0 or n > limit:
        return {}
    try:
        return json.loads(environ["wsgi.input"].read(n).decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return {}


# ======================================================================= API (여기에 기능 추가)
def api_health(environ):
    return {
        "ok": True,
        "service": "blog.wonpick.dscloud.biz",
        "python": platform.python_version(),
        "server": environ.get("SERVER_SOFTWARE", ""),
        "uptime_sec": int(time.time() - STARTED),
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
    }


def api_hello(environ):
    from urllib.parse import parse_qs
    name = (parse_qs(environ.get("QUERY_STRING", "")).get("name") or ["방문자"])[0][:40]
    return {"message": f"안녕하세요, {name}님! 이 응답은 NAS의 파이썬이 만들었습니다."}


def api_visits(environ):
    """간단한 방문 카운터 — data/visits.json 에 저장 (data 폴더에 http 쓰기 권한 필요)"""
    path = os.path.join(DATA_DIR, "visits.json")
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        try:
            with open(path, encoding="utf-8") as f:
                n = int(json.load(f).get("count", 0))
        except (OSError, ValueError):
            n = 0
        n += 1
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"count": n, "updated": datetime.datetime.now().isoformat(timespec="seconds")}, f)
        os.replace(tmp, path)
        return {"ok": True, "count": n}
    except OSError as e:
        return {"ok": False, "error": "data 폴더에 쓸 수 없습니다 (http 쓰기 권한 확인): %s" % e.__class__.__name__}


ROUTES = {
    "/api/health": api_health,
    "/api/hello": api_hello,
    "/api/visits": api_visits,
}


# ======================================================================= 정적 파일
def serve_static(environ, start_response, path):
    rel = path.lstrip("/") or "index.html"
    parts = [p for p in rel.split("/") if p]
    if any(p.startswith(".") for p in parts) or (parts and parts[0] in BLOCKED_DIRS):
        return text_response(start_response, "404 Not Found", "<h1>404</h1>")
    full = os.path.realpath(os.path.join(BASE_DIR, *parts))
    if not (full == BASE_DIR or full.startswith(BASE_DIR + os.sep)):      # 폴더 밖 접근 차단
        return text_response(start_response, "404 Not Found", "<h1>404</h1>")
    if os.path.isdir(full):
        full = os.path.join(full, "index.html")
        if not path.endswith("/"):
            start_response("301 Moved Permanently", [("Location", path + "/")])
            return [b""]
    if os.path.splitext(full)[1].lower() in BLOCKED_EXT or not os.path.isfile(full):
        return text_response(start_response, "404 Not Found", "<h1>404 Not Found</h1>")

    st = os.stat(full)
    etag = '"%x-%x"' % (int(st.st_mtime), st.st_size)
    if environ.get("HTTP_IF_NONE_MATCH") == etag:
        start_response("304 Not Modified", [("ETag", etag)])
        return [b""]
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
        ctype += "; charset=utf-8"
    headers = [("Content-Type", ctype), ("Content-Length", str(st.st_size)), ("ETag", etag),
               ("Cache-Control", "no-cache" if full.endswith(".html") else "public, max-age=3600"),
               ("X-Content-Type-Options", "nosniff")]
    start_response("200 OK", headers)
    if environ.get("REQUEST_METHOD") == "HEAD":
        return [b""]
    with open(full, "rb") as f:
        return [f.read()]


# ======================================================================= WSGI 진입점
_nara = None


def nara_app():
    """나라장터 조회기(nara/nara_app.py)는 처음 요청 때 한 번만 불러온다"""
    global _nara
    if _nara is None:
        sys.path.insert(0, os.path.join(BASE_DIR, "nara"))
        import nara_app as m
        _nara = m
    return _nara


def application(environ, start_response):
    path = environ.get("PATH_INFO") or "/"
    if path == "/nara" or path.startswith("/nara/"):        # 나라장터 OpenAPI 조회기
        return nara_app().handle(environ, start_response, "/nara")
    try:
        if path.startswith("/api/"):
            fn = ROUTES.get(path.rstrip("/"))
            if not fn:
                return json_response(start_response, {"ok": False, "error": "없는 API입니다."}, "404 Not Found")
            return json_response(start_response, fn(environ))
        if environ.get("REQUEST_METHOD") not in ("GET", "HEAD"):
            return text_response(start_response, "405 Method Not Allowed", "<h1>405</h1>")
        return serve_static(environ, start_response, path)
    except Exception as e:  # 오류 내용은 서버 로그에만
        sys.stderr.write("[blog wsgi] %r\n" % (e,))
        return json_response(start_response, {"ok": False, "error": "서버 오류"}, "500 Internal Server Error")


# 내 PC에서 시험: python wsgi.py  → http://127.0.0.1:8770
if __name__ == "__main__":
    from wsgiref.simple_server import make_server
    print("http://127.0.0.1:8770")
    make_server("127.0.0.1", 8770, application).serve_forever()
