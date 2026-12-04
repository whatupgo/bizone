# -*- coding: utf-8 -*-
"""
로컬 개발 서버 — NAS(Web Station uWSGI)와 같은 blog/wsgi.py 를 그대로 띄운다.

  실행:  dev\run.ps1            (또는 python dev\serve.py [--port 8770])
  주소:  http://127.0.0.1:8770/nara/

- 운영 데이터(nara/data)는 건드리지 않고 nara/dev/data 를 쓴다 (NARA_DATA 환경변수).
- 여러 요청을 동시에 처리하도록 스레드 서버를 쓴다 (uWSGI 여러 프로세스 흉내).
- 이 파일은 NAS에 올리지 않는다.
"""
import os
import socketserver
import sys
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

DEV = os.path.dirname(os.path.abspath(__file__))
NARA = os.path.dirname(DEV)
BLOG = os.path.dirname(NARA)
os.environ.setdefault("NARA_DATA", os.path.join(DEV, "data"))
# 회원목록·자동화 결과도 개발용 폴더로 (blog/bizone 의 실제 members.xlsx 를 건드리지 않게)
os.environ.setdefault("NARA_PRESETS", os.path.join(os.environ["NARA_DATA"], "bizone"))
os.environ.setdefault("NARA_SITE", os.path.join(os.environ["NARA_DATA"], "weekly_site"))  # 주간 글 홈페이지 페이지 (실제 web/home/weekly 안 건드림)
os.makedirs(os.path.join(os.environ["NARA_DATA"], "specs"), exist_ok=True)
sys.path.insert(0, BLOG)

import wsgi  # noqa: E402  (blog/wsgi.py — 운영과 같은 진입점)


class ThreadingWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True


class QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt, *args):
        # 인증키가 로그에 찍히지 않게 (core.mask)
        msg = fmt % args
        try:
            import core
            msg = core.mask(msg, core.get_key()[0])
        except Exception:
            pass
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), msg))


def main():
    port = 8770
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    srv = make_server("127.0.0.1", port, wsgi.application, server_class=ThreadingWSGIServer, handler_class=QuietHandler)
    print("나라장터 조회기 로컬 서버: http://127.0.0.1:%d/nara/   (데이터: %s, 종료: Ctrl+C)"
          % (port, os.environ["NARA_DATA"]), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
