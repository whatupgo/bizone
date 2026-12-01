# -*- coding: utf-8 -*-
"""
bizone 자동화를 이 PC에서 실행 (웹서비스의 관리자 '자동화' 버튼과 같은 일) — NAS에 올리지 않음

  python dev\bizone_export.py [--folder 경로]

- web/blog/bizone/*.txt (또는 --folder) 의 업체 조건으로 그날 공고 전체를 받아 업체별 xlsx 저장
- 인증키는 nara/data/key.txt (운영 사본). data.go.kr 하루 한도를 같이 쓴다. 로직은 nara/bizone.py
- 마지막 실행 시각(상태)은 기록하지 않음 → 기간은 최근 24시간
"""
import argparse
import json
import os
import sys

DEV = os.path.dirname(os.path.abspath(__file__))
NARA = os.path.dirname(DEV)
os.environ.setdefault("NARA_DATA", os.path.join(NARA, "data"))
sys.path.insert(0, NARA)
import bizone  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", help="검색조건·결과 폴더 (기본 web/blog/bizone)")
    r = bizone.run(folder=ap.parse_args().folder)
    print(json.dumps({k: v for k, v in r.items() if k != "results"}, ensure_ascii=False))
    for x in r.get("results", []):
        print(x["company"], "→", x.get("error") or "%d건 %s" % (x["count"], x["perKeyword"]))
