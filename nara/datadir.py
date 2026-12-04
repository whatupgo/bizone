# -*- coding: utf-8 -*-
"""
운영 비밀 데이터 위치 — 웹 공유 폴더 밖을 우선 사용

NAS 기본 웹 서버(Web Station Default server)는 문서 루트가 web 공유 폴더 전체라서
IP 로 직접 들어오면 web/blog/nara/data·web/blog/bizone 파일이 그대로 내려받아진다(파일 권한도 무시).
그래서 web 공유 폴더와 나란히 있는 'bizone-data' 공유 폴더가 있으면 거기를 쓴다.

  <web 공유 폴더의 부모>/bizone-data/nara    → NARA_DATA    (계정·키·세션·수집 결과)
  <web 공유 폴더의 부모>/bizone-data/bizone  → NARA_PRESETS (members.xlsx·회원별 결과)

환경변수를 이미 지정했으면(로컬 개발 dev/serve.py, 테스트) 그대로 둔다. 폴더가 없으면 예전 위치(nara/data, bizone).
bizone.py(예약 실행)·nara_app.py(웹) 가 다른 모듈보다 먼저 import 한다.
"""
import os

BLOG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))       # .../web/blog
SAFE = os.path.join(os.path.dirname(os.path.dirname(BLOG)), "bizone-data")  # .../bizone-data (web 밖)


def apply():
    nara = os.path.join(SAFE, "nara")
    if os.path.isdir(nara):
        os.environ.setdefault("NARA_DATA", nara)
        presets = os.path.join(SAFE, "bizone")
        if os.path.isdir(presets):
            os.environ.setdefault("NARA_PRESETS", presets)


apply()
