# -*- coding: utf-8 -*-
"""조달청(나라장터) 밖 공고 — LH(한국토지주택공사)·방위사업청(국방전자조달) (2026-12-06)

각 기관 응답을 나라장터 입찰공고·사전규격과 **같은 칸 이름**으로 바꿔 bizone.run() 의 목록에 더한다.
→ 회원 엑셀·매일 메일·앱 공고·푸시·수집 이력 DB·주간 글이 따로 손대지 않아도 함께 쓴다.

- 이 기관 API 는 날짜(일) 단위로만 조회된다. 매시간 수집이 같은 날을 여러 번 받으므로
  `data/others_seen.json`(공고 id → 처음 본 날)으로 **처음 본 날의 원본에만** 넣는다 (다음 날 또 '새 공고'로 가지 않게)
- LH 사전규격은 등록일이 없어 의견마감이 오늘~SPEC_DAYS 일 뒤인 것을 받고, 처음 본 날·시각을 접수일시로 쓴다
- 실패해도 나라장터 수집은 그대로 — 경고만 남긴다
- 표준 라이브러리만 (Python 3.9)
"""
import datetime
import hashlib
import os
import re

import core

LH_BID_PK, LH_PRE_PK = "15159012", "15159011"
DAPA_BID_PK = "15158416"
LH_BID_OP, LH_PRE_OP = "getOpenBidInfo", "getOpenAdvcinfoReqList"
DAPA_OPS = {"domestic": "getDmstcCmpetBidPblancList", "facility": "getFcltyCmpetBidPblancList"}  # 물품·용역 / 시설공사
LH_URL = "https://ebid.lh.or.kr/"
DAPA_URL = "https://www.d2b.go.kr/"
# LH 공고 상세 (2026-12-07 확인: GET 으로 열림, 차수는 꼭 2자리 '00')
LH_DETAIL = {"10": "ebid.et.tp.cmd.BidConstructDetailListCmd.dev", "20": "ebid.et.tp.cmd.BidsrvcsDetailListCmd.dev",
             "30": "ebid.et.tp.cmd.BidgdsDetailListCmd.dev", "40": "ebid.et.tp.cmd.BidctrctgdsDetailListCmd.dev"}
# 국방전자조달 상세는 내부 코드(발주기관·결정번호)를 POST 해야 열려 바로 갈 수 없음 → 업무별 입찰공고 목록으로
DAPA_LIST = {"물품": DAPA_URL + "pdb/bid/goodsBidAnnounceList.do?key=129",
             "용역": DAPA_URL + "psb/bid/serviceBidAnnounceList.do?key=137",
             "공사": DAPA_URL + "peb/bid/announceList.do?key=541"}
LH_NAME = "한국토지주택공사"
SPEC_DAYS = 30            # LH 사전규격: 의견마감이 이 날 수 안에 있는 것
SEEN_FILE = "others_seen.json"
SEEN_KEEP_DAYS = 120      # 이보다 오래된 '처음 본 날' 기록은 지움
PK_HOOK = None            # bizone.PK_HOOK 과 같은 사용량 카운트 (bizone 이 연결)


def _dt(s):
    """'2026/12/10 10:00'·'202612081000'·'20261204' → '2026-12-10 10:00:00' (나라장터 형식)"""
    d = re.sub(r"\D", "", str(s or ""))
    if len(d) < 8:
        return ""
    d = (d + "000000")[:14]
    return "%s-%s-%s %s:%s:%s" % (d[:4], d[4:6], d[6:8], d[8:10], d[10:12], d[12:14])


def lh_kind(name):
    """LH 업무구분 → 우리 구분 (시설공사·전기공사… → 공사, 물품·지급자재 → 물품)"""
    n = str(name or "")
    if "용역" in n:
        return "용역"
    if "공사" in n:
        return "공사"
    if "물품" in n or "자재" in n or "구매" in n:
        return "물품"
    return ""


def lh_url(it):
    """LH 입찰공고 상세 주소 (업무코드 10 시설공사·20 용역·30 물품·40 지급자재)"""
    no = re.sub(r"\D", "", str(it.get("bidNum") or ""))
    if not no:
        return LH_URL
    code = re.sub(r"\D", "", str(it.get("cstrtnJobGbCd") or ""))
    if code not in LH_DETAIL:
        n = str(it.get("cstrtnJobGbNm") or "")
        code = "20" if "용역" in n else "40" if "자재" in n else "30" if ("물품" in n or "구매" in n) else "10"
    deg = (re.sub(r"\D", "", str(it.get("bidDegree") or "")) or "0").zfill(2)[-2:]
    return "%s%s?bidNum=%s&bidDegree=%s&cstrtnJobGbCd=%s" % (LH_URL, LH_DETAIL[code], no, deg, code)


def lh_bid(it):
    no = re.sub(r"\W", "", str(it.get("bidNum") or ""))
    ord_ = re.sub(r"\D", "", str(it.get("bidDegree") or "")) or "0"
    hq = str(it.get("zoneHqCd") or "").strip()
    method = " · ".join(x for x in (it.get("tndrCtrctMedCd"), it.get("sunjungNm")) if x)
    return {"_출처": "LH", "_구분": lh_kind(it.get("cstrtnJobGbNm")),
            "bidNtceNo": "LH" + no, "bidNtceOrd": ord_.zfill(3)[-3:],
            "bidNtceNm": str(it.get("bidnmKor") or "").strip(),
            "ntceInsttNm": (LH_NAME + " " + hq).strip(), "dminsttNm": (LH_NAME + " " + hq).strip(),
            "asignBdgtAmt": str(it.get("fdmtlAmt") or it.get("designPrc") or ""), "presmptPrce": str(it.get("presmtPrc") or ""),
            "bidNtceDt": _dt(it.get("tndrbidRegDt")), "bidClseDt": _dt(it.get("tndrdocAcptEndDtm")), "opengDt": _dt(it.get("openDtm")),
            "cntrctCnclsMthdNm": method, "ntceKindNm": str(it.get("bidKind") or ""),
            "bidNtceDtlUrl": lh_url(it), "orgUpmuNm": str(it.get("cstrtnJobGbNm") or "")}


def lh_pre(it, now):
    name = str(it.get("gdsnm") or it.get("inadvcStddztNm") or "").strip()
    dept = str(it.get("revertDeptNm") or "").strip()
    close = _dt(it.get("opinionRegEndDtm"))
    sig = "|".join((name, dept, close, str(it.get("assignBudgetAmt") or "")))
    return {"_출처": "LH", "_구분": lh_kind(it.get("cstrtnJobGbNm")),
            "bfSpecRgstNo": "LH" + hashlib.sha1(sig.encode("utf-8")).hexdigest()[:10].upper(),
            "prdctClsfcNoNm": name, "orderInsttNm": LH_NAME, "rlDminsttNm": (LH_NAME + " " + dept).strip(),
            "asignBdgtAmt": str(it.get("assignBudgetAmt") or ""), "rcptDt": now.strftime("%Y-%m-%d %H:%M:00"),
            "opninRgstClseDt": close, "ofclTelNo": str(it.get("chpsnTelNum") or ""),
            "specDocFileUrl1": LH_URL}


def dapa_bid(it):
    year = re.sub(r"\D", "", str(it.get("demandYear") or it.get("pblancYear") or ""))[:4]
    no = re.sub(r"\W", "", str(it.get("pblancNo") or ""))
    ord_ = re.sub(r"\D", "", str(it.get("pblancOdr") or "")) or "0"
    kind = str(it.get("busiDivs") or "").strip()
    kind = "공사" if "공사" in kind or it.get("cntrwkNm") else ("용역" if "용역" in kind else ("물품" if kind else ""))
    unit = str(it.get("ornt") or "").strip()
    amt = str(it.get("bsicExpt") or it.get("baseAmnt") or "")
    return {"_출처": "방위사업청", "_구분": kind,
            "bidNtceNo": "D2B" + year + no, "bidNtceOrd": ord_.zfill(3)[-3:],
            "bidNtceNm": str(it.get("bidNm") or it.get("cntrwkNm") or "").strip(),
            "ntceInsttNm": unit, "dminsttNm": unit, "asignBdgtAmt": amt, "presmptPrce": "",
            "bidNtceDt": _dt(it.get("pblancDate")), "bidClseDt": _dt(it.get("biddocPresentnClosDt")), "opengDt": _dt(it.get("opengDt")),
            "cntrctCnclsMthdNm": str(it.get("cntrctMth") or ""), "ntceKindNm": str(it.get("pblancSe") or ""),
            "bidNtceDtlUrl": DAPA_LIST.get(kind, DAPA_URL), "_g2b": str(it.get("g2bPblancNo") or "")}


def _call(pk, op, params):
    if PK_HOOK:
        PK_HOOK(pk)
    res = core.call_all(pk, op, params, 1, 999, True, None, None)
    if not res.get("ok"):
        raise RuntimeError(str(res.get("error") or "알 수 없는 오류"))
    return res["items"]


def _seen_path(data_dir):
    return os.path.join(data_dir, SEEN_FILE)


def _first_seen(items, id_of, seen, today):
    """처음 본 날이 오늘인 것만 (처음이면 오늘로 기록)"""
    out = []
    for it in items:
        k = id_of(it)
        if seen.setdefault(k, today) == today:
            out.append(it)
    return out


def collect(start, end, kinds, pre_kinds, apis, data_dir, jread, jwrite, mask=lambda s: s, now=None, g2b_nos=(), record=True):
    """(입찰공고 목록, 사전규격 목록, 건수 {'LH 입찰공고': n,…}, 경고) — 등록된 API(apis)만, 회원이 원하는 구분만
    g2b_nos = 이번에 받은 나라장터 공고번호 → 방위사업청 공고 중 나라장터에도 올라온 것(g2bPblancNo)은 뺌
    record = '처음 본 날' 기록 저장 — 예약 실행만. 관리자 '미리 돌려보기'가 저장하면 다음 예약 실행에서
             그 공고가 '어제 본 것'으로 빠짐 (2026-12-07 실제 발생: 일요일 미리 돌려보기 → 월요일 0건)"""
    now = now or datetime.datetime.now()
    today = now.strftime("%Y%m%d")
    d0, d1 = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    bids, pres, counts, warns = [], [], {}, []
    want, want_pre = set(kinds or ()), set(pre_kinds or ())
    has = (lambda pk: True) if apis is None else (lambda pk: pk in apis)
    seen = jread(_seen_path(data_dir), {}) or {}
    if want and has(LH_BID_PK):
        try:
            got = [lh_bid(x) for x in _call(LH_BID_PK, LH_BID_OP, {"tndrbidRegDtStart": d0, "tndrbidRegDtEnd": d1})]
            got = [x for x in got if x["_구분"] in want and x["bidNtceNm"]]
            bids += got
            counts["LH 입찰공고"] = len(got)
        except Exception as e:
            warns.append("LH 입찰공고 수집 실패 (건너뜀): %s" % mask(str(e)))
    if want_pre and has(LH_PRE_PK):
        try:
            close_to = (now + datetime.timedelta(days=SPEC_DAYS)).strftime("%Y%m%d")
            got = [lh_pre(x, now) for x in _call(LH_PRE_PK, LH_PRE_OP, {"opinionRegEndDtmStart": today, "opinionRegEndDtmEnd": close_to})]
            got = [x for x in got if x["_구분"] in want_pre and x["prdctClsfcNoNm"]
                   and (not x["opninRgstClseDt"] or x["opninRgstClseDt"] >= now.strftime("%Y-%m-%d %H:%M:00"))]   # 이미 마감된 것 뺌
            pres += got
            counts["LH 사전규격"] = len(got)
        except Exception as e:
            warns.append("LH 사전규격 수집 실패 (건너뜀): %s" % mask(str(e)))
    if want and has(DAPA_BID_PK):
        for key, op in DAPA_OPS.items():
            if key == "facility" and "공사" not in want:
                continue
            if key == "domestic" and not (want & {"용역", "물품"}):
                continue
            try:
                got = [dapa_bid(x) for x in _call(DAPA_BID_PK, op, {"anmtDateBegin": d0, "anmtDateEnd": d1})]
                got = [x for x in got if x["_구분"] in want and x["bidNtceNm"]]
                bids += got
                counts["방위사업청 " + ("시설공사" if key == "facility" else "물품·용역")] = len(got)
            except Exception as e:
                warns.append("방위사업청 입찰공고 수집 실패 (건너뜀): %s" % mask(str(e)))
    # 같은 공고(번호·차수) 한 번만, 처음 본 날에만
    g2b_nos = set(g2b_nos or ())
    bids = [it for it in bids if not it.get("_g2b") or it["_g2b"] not in g2b_nos]
    uniq = {}
    for it in bids:
        uniq.setdefault((it["bidNtceNo"], it["bidNtceOrd"]), it)
    bids = _first_seen(list(uniq.values()), lambda it: "b:%s-%s" % (it["bidNtceNo"], it["bidNtceOrd"]), seen, today)
    uniq = {}
    for it in pres:
        uniq.setdefault(it["bfSpecRgstNo"], it)
    pres = _first_seen(list(uniq.values()), lambda it: "p:" + it["bfSpecRgstNo"], seen, today)
    called = bool(counts)
    counts = {}                                      # 오늘 처음 본(= 원본에 들어가는) 건수
    for it in bids:
        k = "%s 입찰공고" % it["_출처"]
        counts[k] = counts.get(k, 0) + 1
    for it in pres:
        k = "%s 사전규격" % it["_출처"]
        counts[k] = counts.get(k, 0) + 1
    if called and record:
        limit = (now - datetime.timedelta(days=SEEN_KEEP_DAYS)).strftime("%Y%m%d")
        try:
            jwrite(_seen_path(data_dir), {k: v for k, v in seen.items() if v >= limit})
        except OSError as e:
            warns.append("기관 공고 기록 저장 실패: %s" % e)
    return bids, pres, counts, warns
