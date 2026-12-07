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
import urllib.parse

import core

LH_BID_PK, LH_PRE_PK = "15159012", "15159011"
DAPA_BID_PK = "15158416"
LH_BID_OP, LH_PRE_OP = "getOpenBidInfo", "getOpenAdvcinfoReqList"
DAPA_OPS = {"domestic": "getDmstcCmpetBidPblancList", "facility": "getFcltyCmpetBidPblancList"}  # 물품·용역 / 시설공사
LH_URL = "https://ebid.lh.or.kr/"
LH_PRE_LIST = LH_URL + "ebid.op.op.cmd.AdvcInfoReqListCmd.dev"   # 사전규격공개 목록 (API 에 상세 번호가 없어 목록으로)
DAPA_URL = "https://www.d2b.go.kr/"
# LH 공고 상세 (2026-12-07 확인: GET 으로 열림, 차수는 꼭 2자리 '00')
LH_DETAIL = {"10": "ebid.et.tp.cmd.BidConstructDetailListCmd.dev", "20": "ebid.et.tp.cmd.BidsrvcsDetailListCmd.dev",
             "30": "ebid.et.tp.cmd.BidgdsDetailListCmd.dev", "40": "ebid.et.tp.cmd.BidctrctgdsDetailListCmd.dev"}
# 국방전자조달 상세는 내부 코드(발주기관·결정번호)를 POST 해야 열려 바로 갈 수 없음 → 업무별 입찰공고 목록으로
DAPA_LIST = {"물품": DAPA_URL + "pdb/bid/goodsBidAnnounceList.do?key=129",
             "용역": DAPA_URL + "psb/bid/serviceBidAnnounceList.do?key=137",
             "공사": DAPA_URL + "peb/bid/announceList.do?key=541"}
# 국방전자조달 공고 링크 (2026-12-07 실제 화면으로 확인): 상세는 POST 인데 그 사이트 세션이 있어야 열려(처음 온 사람은 500)
# 다른 사이트에서 대신 열 수 없음 → 업무별 목록을 GET 검색값(공고번호·공고일)과 함께 열면 그 공고 한 건만 걸러져 나옴.
# 거기서 제목을 누르면 상세(목록을 연 순간 세션이 생김)
def d2b_link(kind, it):
    base = DAPA_LIST.get(kind)
    no = str(it.get("pblancNo") or "").strip()
    day = re.sub(r"\D", "", str(it.get("pblancDate") or ""))[:8]
    if not base or not re.fullmatch(r"[A-Z0-9]{3,15}", no) or len(day) != 8:
        return base or DAPA_URL
    return base + "&" + urllib.parse.urlencode({"numb_divs": "1", "search_numb": no, "date_divs": "0", "date_from": day, "date_to": day})


# 앱 안 화면(웹뷰)은 그 사이트 세션을 만든 뒤 상세를 POST 로 바로 열 수 있음 (2026-12-07 에뮬레이터로 확인)
# → 상세에 꼭 필요한 6칸을 'k=p|e&c=&s=&n=&o=&d=&y=' 로 보관해 앱에 줌 (앱 D2bViewerActivity.postOf 와 같은 규칙)
D2B_RULES = (("c", r"[A-Z0-9]{2,6}"), ("s", r"[A-Z]"), ("n", r"[A-Z0-9]{3,15}"), ("o", r"\d{1,3}"),
             ("d", r"[0-9A-Za-z-]{1,20}"), ("y", r"\d{4}"))


def d2b_query(kind, it):
    """방위사업청 입찰공고 API 한 줄 → 앱 상세 값. 모자라면 ''"""
    facility = kind == "공사"
    v = {"c": it.get("orntCode"), "s": it.get("pblancSeCode"), "n": it.get("pblancNo"),
         "o": str(int(re.sub(r"\D", "", str(it.get("pblancOdr") or "")) or "0")),
         "d": it.get("cntrwkNo") if facility else it.get("dcsNo"),
         "y": re.sub(r"\D", "", str((it.get("pblancYear") if facility else it.get("demandYear")) or ""))[:4]}
    v = {k: str(x or "").strip() for k, x in v.items()}
    if kind not in DAPA_LIST or not all(re.fullmatch(r, v[k]) for k, r in D2B_RULES):
        return ""
    return urllib.parse.urlencode([("k", "e" if facility else "p")] + [(k, v[k]) for k, _ in D2B_RULES])


def fix_d2b_url(it):
    """예전에 수집한 방위사업청 입찰공고(업무별 목록 주소)도 걸러진 목록 주소로 — 원번호(공고번호-차수)·공고일로 다시 만듦"""
    url = str(it.get("bidNtceDtlUrl") or "")
    if it.get("_출처") != "방위사업청" or "search_numb=" in url or url not in set(DAPA_LIST.values()) | {DAPA_URL}:
        return it
    no = str(it.get("_원번호") or "").rsplit("-", 1)[0]
    new = d2b_link(it.get("_구분", ""), {"pblancNo": no, "pblancDate": it.get("bidNtceDt", "")})
    return dict(it, bidNtceDtlUrl=new) if "search_numb=" in new else it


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
            "_원번호": "%s-%s" % (no, ord_.zfill(2)[-2:]),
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
            "specDocFileUrl1": LH_PRE_LIST, "_원번호": ""}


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
            "_원번호": "%s-%s" % (str(it.get("pblancNo") or "").strip(), ord_),
            "bidNtceDtlUrl": d2b_link(kind, it), "_d2b": d2b_query(kind, it),
            "_g2b": str(it.get("g2bPblancNo") or "")}


# ---------------------------------------------------------------- 개찰(낙찰) 결과 (2026-12-07, 실제 응답 보고 정함)
LH_AWARD_PK, LH_AWARD_OP = "15159014", "getOpenTenderopenList"   # 입찰업체별 줄, 투찰금액 낮은 순. 낙찰 표시 칸 없음
DAPA_AWARD_PK = "15158417"
DAPA_AWARD_OPS = {"domestic": ("getDmstcCmpetBidResultList", "getDmstcCmpetBidResultMnufList"),
                  "facility": ("getFcltyCmpetBidResultList", "getFcltyCmpetBidResultMnufList")}
DAPA_AWARD_MAX = 40       # 한 번 실행에 업체 목록(MnufList) 부르는 한도 — 이미 넣은 결과는 다시 안 부름
DAPA_AWARD_HOURS = (9, 12, 15, 18, 20)   # 방사청 입찰결과는 이 시각 예약 실행만 (하루 한도 ~100건, 2026-12-07 127번 불러 14시부터 실패)
DAPA_AWARD_DAYS = 2       # 입찰결과 목록은 오늘·어제 개찰만 (월요일에 금요일부터 다시 훑지 않게)
DAPA_CACHE = "others_dapa_cache.json"   # 오늘 업체 목록으로 만든 결과 {day, items: {키: 결과|null}} — 같은 날 다시 안 부름
RANK1 = " (개찰 1순위·심사 전)"   # 확정 낙찰자가 아님을 낙찰업체 칸에 그대로 보임


def _won(s):
    d = re.sub(r"[^\d.]", "", str(s or ""))
    return d.split(".")[0] if d else ""


def lh_awards(rows):
    """LH 개찰결과 줄들 → 공고별 1건. 상태 '미심사'(하한율미만·예가초과·심사제외 아님) 중 최저가 = 개찰 1순위(적격심사 전).
    1순위가 없으면(전부 하한율 미만 등) 뺌. LH 는 이 API 로 확정 낙찰자를 알 수 없음"""
    groups = {}
    for it in rows:
        no = re.sub(r"\D", "", str(it.get("bidNum") or ""))
        if no:
            groups.setdefault((no, str(it.get("bidDegree") or "")), []).append(it)
    out = []
    for (no, deg), g in groups.items():
        g = sorted(g, key=lambda x: float(_won(x.get("decTndrAmt")) or 0))
        top = next((x for x in g if str(x.get("vndrSccfBidStatusNm") or "").strip() == "미심사"), None)
        if not top:
            continue
        f = g[0]
        ord_ = re.sub(r"\D", "", deg) or "0"
        out.append({"_출처": "LH", "_구분": lh_kind(f.get("cstrtnJobGbNm")), "_결과": "1순위",
                    "bidNtceNo": "LH" + no, "bidNtceOrd": ord_.zfill(3)[-3:], "bidNtceNm": str(f.get("bidnmKor") or "").strip(),
                    "dminsttNm": LH_NAME, "prtcptCnum": str(len(g)),
                    "bidwinnrNm": str(top.get("tndrVndrNm") or "").strip() + RANK1, "bidwinnrBizno": re.sub(r"\D", "", str(top.get("taxregno") or "")),
                    "bidwinnrCeoNm": "", "sucsfbidAmt": _won(top.get("decTndrAmt")), "sucsfbidRate": str(top.get("invtgtRate") or ""),
                    "rlOpengDt": _dt(f.get("openDtm")), "fnlSucsfDate": "", "asignBdgtAmt": _won(f.get("designPrc")),
                    "presmptPrce": _won(f.get("expectPrc")), "_원번호": "%s-%s" % (no, ord_.zfill(2)[-2:]), "bidNtceDtlUrl": lh_url(f)})
    return out


def dapa_award(row, firms, facility):
    """방위사업청 입찰결과 목록 1줄 + 그 공고 업체 목록 → 1건 (없으면 None).
    결과 '낙찰' → 비고 '낙찰' 업체(확정), '순위확정' → 순위 1 업체(개찰 1순위·심사 전)"""
    final = str(row.get("bidResult") or "") == "낙찰"
    win = next((f for f in firms if str(f.get("bidxNote") or "").strip() == "낙찰"), None) if final else None
    if not win:
        win = next((f for f in firms if re.sub(r"\D", "", str(f.get("bidnRank") or "")).lstrip("0") == "1"), None)
        final = False
    if not win:
        return None
    year = re.sub(r"\D", "", str(row.get("demandYear") or row.get("opengDate") or ""))[:4]
    no = re.sub(r"\W", "", str(row.get("pblancNo") or ""))
    ord_ = re.sub(r"\D", "", str(row.get("pblancOdr") or "")) or "0"
    name = str(row.get("cntrwkNm") or row.get("bidNm") or "").strip()
    kind = "공사" if facility else ("용역" if "용역" in name else "물품")   # 물품·용역 목록엔 구분 칸이 없어 이름으로
    unit = str(row.get("ornt") or "").strip()
    return {"_출처": "방위사업청", "_구분": kind, "_결과": "낙찰" if final else "1순위",
            "bidNtceNo": "D2B" + year + no, "bidNtceOrd": ord_.zfill(3)[-3:], "bidNtceNm": name, "dminsttNm": unit,
            "prtcptCnum": str(len(firms)), "bidwinnrNm": str(win.get("mfkrName") or "").strip() + ("" if final else RANK1),
            "bidwinnrBizno": re.sub(r"\D", "", str(win.get("bznsRgnb") or "")), "bidwinnrCeoNm": str(win.get("rptrKore") or "").strip(),
            "sucsfbidAmt": _won(win.get("tbidAmnt")), "sucsfbidRate": str(win.get("bidnRate") or ""),
            "rlOpengDt": _dt(row.get("opengDt") or row.get("opengDate")), "fnlSucsfDate": "",
            "_원번호": "%s-%s" % (str(row.get("pblancNo") or "").strip(), ord_), "bidNtceDtlUrl": DAPA_LIST.get(kind, DAPA_URL)}


def collect_awards(start, end, kinds, apis, data_dir, jread, jwrite, mask=lambda s: s, now=None, record=True):
    """(개찰결과 목록, 건수 {'LH 개찰결과': n, '방위사업청 입찰결과': n}, 경고) — 나라장터 낙찰정보 칸으로.
    같은 공고는 '1순위'·'낙찰' 상태마다 처음 본 날 한 번만 (others_seen.json 'a:' 키, 예약 실행만 기록)"""
    now = now or datetime.datetime.now()
    today = now.strftime("%Y%m%d")
    d0, d1 = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    want = set(kinds or ())
    has = (lambda pk: True) if apis is None else (lambda pk: pk in apis)
    seen = jread(_seen_path(data_dir), {}) or {}
    key = lambda it: "a:%s-%s:%s" % (it["bidNtceNo"], it["bidNtceOrd"], it["_결과"])
    out, warns, called = [], [], False
    if want and has(LH_AWARD_PK):
        try:
            got = [x for x in lh_awards(_call(LH_AWARD_PK, LH_AWARD_OP, {"openDtmStart": d0, "openDtmEnd": d1}))
                   if x["_구분"] in want and x["bidNtceNm"]]
            out += got
            called = True
        except Exception as e:
            warns.append("LH 개찰결과 수집 실패 (건너뜀): %s" % mask(str(e)))
    if want and has(DAPA_AWARD_PK):
        # 업체 목록(MnufList)은 결과 1건마다 1번 → 오늘 만든 결과는 캐시에서 다시 씀 (매시간 같은 결과를 다시 부르던 문제)
        cache = jread(os.path.join(data_dir, DAPA_CACHE), {}) or {}
        cache = cache.get("items") if cache.get("day") == today and isinstance(cache.get("items"), dict) else {}
        n_cache = len(cache)
        if record and now.hour not in DAPA_AWARD_HOURS:
            out += [it for it in cache.values() if it and it["_구분"] in want]      # 이번 시각은 안 부름 — 오늘 원본엔 그대로 남게
        else:
            b0 = max(d0, (now - datetime.timedelta(days=DAPA_AWARD_DAYS - 1)).strftime("%Y%m%d"))
            budget = DAPA_AWARD_MAX
            for part, (list_op, firm_op) in DAPA_AWARD_OPS.items():
                facility = part == "facility"
                if (facility and "공사" not in want) or (not facility and not (want & {"용역", "물품"})):
                    continue
                try:
                    rows = _call(DAPA_AWARD_PK, list_op, {"opengDateBegin": b0, "opengDateEnd": d1})
                    called = True
                    for row in rows:
                        res = str(row.get("bidResult") or "")
                        if res not in ("낙찰", "순위확정"):
                            continue
                        year = re.sub(r"\D", "", str(row.get("demandYear") or row.get("opengDate") or ""))[:4]
                        base = "a:D2B%s%s-%s:" % (year, re.sub(r"\W", "", str(row.get("pblancNo") or "")),
                                                 (re.sub(r"\D", "", str(row.get("pblancOdr") or "")) or "0").zfill(3)[-3:])
                        ck = base + ("낙찰" if res == "낙찰" else "1순위")
                        if seen.get(ck, today) != today:
                            continue                          # 예전에 넣은 결과 → 업체 목록 다시 안 부름
                        if ck in cache:                       # 오늘 이미 부름 (낙찰자 못 찾은 것도 null 로 기억)
                            it = cache[ck]
                        else:
                            if budget <= 0:
                                warns.append("방위사업청 입찰결과: 한 번에 %d건까지만 조회 (나머지는 다음 실행)" % DAPA_AWARD_MAX)
                                break
                            budget -= 1
                            p = ({"orntCode": row.get("orntCode"), "cntrwkNo": row.get("cntrwkNo"), "ntatPlanDate": row.get("opengDate")} if facility else
                                 {"dcsNo": row.get("dcsNo"), "demandYear": row.get("demandYear"), "iemNo": row.get("iemNo"),
                                  "opengDate": row.get("opengDate"), "orntCode": row.get("orntCode")})
                            it = cache[ck] = dapa_award(row, _call(DAPA_AWARD_PK, firm_op, p), facility)
                        if it and it["_구분"] in want and it["bidNtceNm"]:
                            out.append(it)
                except Exception as e:
                    warns.append("방위사업청 입찰결과 수집 실패 (건너뜀): %s" % mask(str(e)))
            if record and len(cache) != n_cache:
                try:
                    jwrite(os.path.join(data_dir, DAPA_CACHE), {"day": today, "items": cache})
                except OSError as e:
                    warns.append("방위사업청 입찰결과 캐시 저장 실패: %s" % e)
    uniq = {}
    for it in out:
        uniq.setdefault(key(it), it)
    out = _first_seen(list(uniq.values()), key, seen, today)
    counts = {}
    for it in out:
        k = "%s %s" % (it["_출처"], "개찰결과" if it["_출처"] == "LH" else "입찰결과")
        counts[k] = counts.get(k, 0) + 1
    if called and record:
        limit = (now - datetime.timedelta(days=SEEN_KEEP_DAYS)).strftime("%Y%m%d")
        try:
            jwrite(_seen_path(data_dir), {k: v for k, v in seen.items() if v >= limit})
        except OSError as e:
            warns.append("기관 개찰결과 기록 저장 실패: %s" % e)
    return out, counts, warns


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
