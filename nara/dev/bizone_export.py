# -*- coding: utf-8 -*-
"""
bizone 자동화를 이 PC에서 실행 (웹서비스의 관리자 '자동화' 버튼과 같은 일) — NAS에 올리지 않음

  python dev\bizone_export.py [--days 7]

- 로컬 web/blog/bizone/*.txt 를 읽어 로컬 bizone/<회사명>/<YYYYMMDD>_bid.csv 에 저장
- 인증키는 nara/data/key.txt (운영 사본). data.go.kr 하루 한도를 같이 쓴다. 로직은 nara/bizone.py
"""
import argparse
import os
import sys

DEV = os.path.dirname(os.path.abspath(__file__))
NARA = os.path.dirname(DEV)
os.environ.setdefault("NARA_DATA", os.path.join(NARA, "data"))
sys.path.insert(0, NARA)
import bizone  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7, help="최근 며칠 공고 (나라장터 최대 7일 권장)")
    for r in bizone.run(days=ap.parse_args().days):
        print(r["company"], "→", r.get("error") or "%d건 %s → %s" % (r["count"], r["perKeyword"], r["saved"]))
