# -*- coding: utf-8 -*-
"""
bizone 자동화 — 검색조건 파일(web/blog/bizone/*.txt)로 입찰공고(용역)를 조회해 CSV 로 저장

  파일 한 줄 = "회사명 키워드1, 키워드2 키워드3"   (# 로 시작하는 줄은 무시)
  저장 위치  = bizone/<회사명>/<실행일자 YYYYMMDD>_bid.csv  (UTF-8 BOM, 엑셀용. 같은 날 다시 하면 덮어씀)

웹서비스(nara_app 'automate', 관리자 '자동화' 버튼)와 dev/bizone_export.py 가 같이 쓴다.
"""
import csv
import datetime
import os
import re

import core

FOLDER = os.environ.get("NARA_PRESETS") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bizone")
PK = "15129394"                            # 입찰공고정보서비스
OP = "getBidPblancListInfoServcPPSSrch02"  # 나라장터검색조건에 의한 입찰공고용역조회
COMPANY_RE = re.compile(r"^[\w.\-가-힣]{1,40}$")
COLS = [("_검색키워드", "검색키워드"), ("bidNtceNo", "공고번호"), ("bidNtceOrd", "차수"), ("bidNtceNm", "공고명"),
        ("ntceInsttNm", "공고기관"), ("dminsttNm", "수요기관"), ("asignBdgtAmt", "배정예산"), ("presmptPrce", "추정가격"),
        ("bidNtceDt", "공고일시"), ("bidClseDt", "입찰마감일시"), ("opengDt", "개찰일시"),
        ("cntrctCnclsMthdNm", "계약방법"), ("bidNtceDtlUrl", "공고상세URL")]


def cell(key, v):
    """엑셀용 칸 값: 상세URL 은 클릭되는 링크(HYPERLINK 수식), 나머지가 = + - @ 로 시작하면 수식으로 실행되지 않게 ' 를 붙임"""
    v = "" if v is None else str(v)
    if key == "bidNtceDtlUrl":
        return '=HYPERLINK("%s","공고 보기")' % v.replace('"', "%22") if v.startswith(("http://", "https://")) else ""
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


def _fs(p):
    """파일 경로를 UTF-8 바이트로 — NAS uWSGI 의 파이썬은 파일시스템 인코딩이 ASCII 라 한글 경로를 str 로 못 다룸"""
    return p.encode("utf-8") if isinstance(p, str) else p


def load_presets(folder=None):
    """[{file, company, keywords}] — 회사명은 폴더 이름이 되므로 글자·숫자·._- 만 허용"""
    folder = folder or FOLDER
    out = []
    try:
        names = sorted(n for n in os.listdir(_fs(folder)) if n.lower().endswith(b".txt"))
    except OSError:
        return out
    for bname in names:
        name = bname.decode("utf-8", "replace")
        path = os.path.join(_fs(folder), bname)
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > 65536:
                continue
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for line in lines:
            parts = line.strip().split(None, 1)
            if len(parts) < 2 or parts[0].startswith("#"):
                continue
            kws = []
            for k in re.split(r"[,\s]+", parts[1]):
                if k and k[:40] not in kws:
                    kws.append(k[:40])
            out.append({"file": name, "company": parts[0], "keywords": kws[:10]})
            if len(out) >= 20:
                return out
    return out


def write_csv(path, items, header):
    path = _fs(path)
    tmp = path + b".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerow([c[1] for c in COLS])
        for it in items:
            w.writerow([cell(k, it.get(k, "")) for k, _ in COLS])
    os.replace(tmp, path)


def run(folder=None, days=7, now=None):
    """모든 검색조건을 조회·저장하고 회사별 결과 요약 목록을 돌려줌"""
    folder = folder or FOLDER
    now = now or datetime.datetime.now()
    bgn = (now - datetime.timedelta(days=days - 1)).strftime("%Y%m%d0000")
    end = now.strftime("%Y%m%d2359")
    results = []
    for p in load_presets(folder):
        company, kws = p["company"], p["keywords"]
        r = {"company": company, "file": p["file"], "keywords": kws}
        results.append(r)
        if not COMPANY_RE.match(company) or company.strip(".") == "":
            r["error"] = "회사명에 쓸 수 없는 문자가 있습니다 (글자·숫자·._- 만)"
            continue
        if not kws:
            r["error"] = "검색어가 없습니다"
            continue
        res = core.call_all(PK, OP, {"inqryDiv": "1", "inqryBgnDt": bgn, "inqryEndDt": end}, 1, 999, True, "bidNtceNm", kws)
        if not res.get("ok"):
            r["error"] = core.mask(str(res.get("error") or "조회 실패"))
            continue
        rel = "%s/%s_bid.csv" % (company, now.strftime("%Y%m%d"))  # 파일 이름은 영문 (블로그 wsgi.py 가 한글 파일명을 못 내려줌)
        try:
            os.makedirs(_fs(os.path.join(folder, company)), exist_ok=True)
            write_csv(os.path.join(folder, company, rel.split("/")[1]), res["items"],
                      ["조회일시 " + now.strftime("%Y-%m-%d %H:%M"), "기간 %s~%s" % (bgn, end), "검색어 " + ", ".join(kws)])
        except OSError as e:
            r["error"] = "파일 저장 실패 (NAS 폴더 쓰기 권한 확인): %s" % e.strerror
            continue
        r.update(count=len(res["items"]), saved="bizone/" + rel,
                 perKeyword={l["keyword"]: l["total"] for l in res.get("logs", []) if l.get("page") == 1})
    return results


def _drop_root(path):
    """root(작업 스케줄러)로 실행되면 data 폴더 주인(http)으로 바꿔 실행 — root 소유 파일이 생겨 웹서비스가 못 쓰는 일 방지"""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    st = os.stat(path)
    if st.st_uid != 0:
        import pwd
        os.initgroups(pwd.getpwuid(st.st_uid).pw_name, st.st_gid)  # 보조 그룹까지 (웹서비스와 같은 읽기 권한)
        os.setgid(st.st_gid)
        os.setuid(st.st_uid)


def main(argv=None):
    """예약 실행용: python3 nara/bizone.py [--days 7]  — 웹 '자동화' 버튼과 같은 일. 사용량은 사용자 'scheduler' 로 카운트,
    결과는 data/automate.log 에 한 줄씩 기록"""
    import argparse
    import json
    import sys
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    days = ap.parse_args(argv).days
    here = os.path.dirname(os.path.abspath(__file__))
    data = os.environ.get("NARA_DATA") or os.path.join(here, "data")
    import nara_app  # data 폴더 지정 + core.call_api 를 사용량 카운트 버전으로 바꿈 (권한 내리기 전에 읽어 둠)
    _drop_root(data)
    nara_app._CTX.pk, nara_app._CTX.user = PK, "scheduler"
    started = datetime.datetime.now()
    try:
        if PK not in core.load_apis():
            res, err = [], "API %s not registered" % PK
        else:
            res = nara_app.bizone.run(days=days)
            err = "" if res else "no preset txt"
    except Exception as e:  # 예약 실행이라 어디서 죽었는지 로그로 남김
        res, err = [], "%s: %s" % (type(e).__name__, core.mask(str(e)))
    line = {"at": started.strftime("%Y-%m-%d %H:%M:%S"), "sec": round((datetime.datetime.now() - started).total_seconds(), 1),
            "error": err, "results": [{k: r.get(k) for k in ("company", "count", "saved", "error")} for r in res]}
    try:
        with open(os.path.join(data, "automate.log"), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass
    print(json.dumps(line))  # ensure_ascii → NAS 콘솔(ASCII)에서도 안전
    return 1 if err or any(r.get("error") for r in res) else 0


if __name__ == "__main__":
    raise SystemExit(main())
