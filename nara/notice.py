# -*- coding: utf-8 -*-
"""
서비스 공지 + 원문 사이트 자동 점검 (2026-12-07) — 사용자 요청: 국방전자조달 장애 때 앱 사용자가 이유를 알 수 있게

공지 (관리자 '📢 공지' 탭)
- data/notices.json {"items": [{id, level(down|maint|info), site(all|g2b|d2b|lh), title, body, start, end, by, created}]}
- 보이는 기간(start~end, 비면 바로·무기한) 안의 것만 앱에 감. 지난 공지는 관리자 목록에만

사이트 자동 점검
- 나라장터·국방전자조달·LH 첫 화면에 접속해 봄. 응답이 아예 없거나(연결 끊김·시간 초과·빈 응답) 5xx 면 실패
  (인증서 오류·4xx 는 사이트가 살아 있는 것으로 봄)
- 연속 FAIL_N 번 실패하면 '응답 없음' → 앱에 자동 안내 + 관리자 텔레그램. 다시 응답하면 자동으로 풀고 텔레그램
- 점검 시점: 앱이 상태를 물을 때(app/status, CHECK_EVERY 지났으면) + 매시간 수집 끝 + 관리자 '지금 점검'
  (따로 예약 작업을 만들지 않음 — 앱을 아무도 안 쓰는 밤·주말엔 점검도 쉼)
"""
import datetime
import os
import random
import re
import socket
import ssl
import time
import urllib.error
import urllib.request

import bizone

SITES = {"g2b": ("나라장터", "https://www.g2b.go.kr/"),
         "d2b": ("국방전자조달", "https://www.d2b.go.kr/"),
         "lh": ("LH 전자조달", "https://ebid.lh.or.kr/")}
SITE_NAMES = dict({"all": "원픽 전체"}, **{k: v[0] for k, v in SITES.items()})
LEVELS = {"down": "장애", "maint": "점검", "info": "안내"}
CHECK_EVERY = 10 * 60      # 앱 요청으로 점검하는 최소 간격(초)
FAIL_N = 2                 # 연속 실패 횟수 → 응답 없음
TIMEOUT = 6                # 사이트 하나 접속 제한(초)
KEEP_DAYS = 90             # 끝난 공지 보관
MAX_ITEMS = 200
UA = "Mozilla/5.0 (compatible; WonpickSiteCheck/1.0)"


def _p(name):
    return os.path.join(bizone.data_dir(), name)


def _now():
    return datetime.datetime.now()


def _fmt(t):
    return t.strftime("%Y-%m-%d %H:%M")


def _parse(s):
    s = str(s or "").strip().replace("T", " ")[:16]
    if not s:
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d %H:%M")
    except ValueError:
        try:
            return datetime.datetime.strptime(s[:10], "%Y-%m-%d")
        except ValueError:
            raise ValueError("날짜·시각 형식을 확인해 주세요 (예: 2026-12-08 18:00).")


# ======================================================================= 공지
def _load():
    d = bizone._jread(_p("notices.json"), {})
    return d.get("items") if isinstance(d.get("items"), list) else []


def _save(items):
    bizone._jwrite(_p("notices.json"), {"items": items})


def _active(it, now):
    s, e = it.get("start") or "", it.get("end") or ""
    return (not s or s <= _fmt(now)) and (not e or _fmt(now) < e)


def save(body, by=""):
    """공지 추가·수정 → 저장한 공지. locked() 안에서. body: id(수정 때), level, site, title, body, start, end"""
    level = str(body.get("level") or "info")
    site = str(body.get("site") or "all")
    title = " ".join(str(body.get("title") or "").split())[:80]
    text = str(body.get("body") or "").strip()[:1000]
    if level not in LEVELS:
        raise ValueError("종류를 골라 주세요.")
    if site not in SITE_NAMES:
        raise ValueError("대상 사이트를 골라 주세요.")
    if not title:
        raise ValueError("제목을 넣어 주세요.")
    start, end = _parse(body.get("start")), _parse(body.get("end"))
    if start and end and end <= start:
        raise ValueError("끝나는 시각이 시작보다 뒤여야 해요.")
    items = _load()
    nid = str(body.get("id") or "")
    old = next((x for x in items if x.get("id") == nid), None) if nid else None
    if nid and not old:
        raise ValueError("없는 공지예요. 새로고침 후 다시 해 주세요.")
    it = {"id": nid or "%s%04d" % (_now().strftime("%Y%m%d%H%M%S"), random.randint(0, 9999)),
          "level": level, "site": site, "title": title, "body": text,
          "start": _fmt(start) if start else (old or {}).get("start") or _fmt(_now()),
          "end": _fmt(end) if end else "", "by": by,
          "created": (old or {}).get("created") or _fmt(_now()), "updated": _fmt(_now())}
    items = [x for x in items if x.get("id") != it["id"]]
    cut = _fmt(_now() - datetime.timedelta(days=KEEP_DAYS))
    items = [x for x in items if not x.get("end") or x["end"] >= cut]
    items.insert(0, it)
    _save(items[:MAX_ITEMS])
    return it


def end_now(nid):
    """지금 내리기 (기록은 남김). locked() 안에서"""
    items = _load()
    for x in items:
        if x.get("id") == nid:
            x["end"] = _fmt(_now())
            _save(items)
            return x
    raise ValueError("없는 공지예요.")


def delete(nid):
    items = _load()
    if not any(x.get("id") == nid for x in items):
        raise ValueError("없는 공지예요.")
    _save([x for x in items if x.get("id") != nid])


# ======================================================================= 사이트 점검
def _probe(url):
    """(살아 있음, 짧은 사유)"""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            return True, "HTTP %s" % res.status
    except urllib.error.HTTPError as e:
        return e.code < 500, "HTTP %s" % e.code
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLCertVerificationError):
            return True, "인증서 확인 실패(사이트는 응답)"
        return False, _why(e.reason)
    except (socket.timeout, ConnectionError, OSError) as e:
        return False, _why(e)
    except Exception as e:                     # http.client.RemoteDisconnected 등 — 빈 응답
        return False, _why(e)


def _why(e):
    s = type(e).__name__ if not str(e) else str(e)
    if "timed out" in s or isinstance(e, socket.timeout):
        return "시간 초과"
    if "RemoteDisconnected" in type(e).__name__ or "without response" in s:
        return "빈 응답(연결 끊김)"
    return re.sub(r"\s+", " ", s)[:80]


def state():
    return bizone._jread(_p("site_status.json"), {})


def check(na, force=False, probe=None):
    """사이트 점검 → 바뀐 것만 텔레그램. 다른 요청이 점검 중이거나 CHECK_EVERY 안 지났으면 건너뜀. 점검했으면 True"""
    probe = probe or _probe
    now = time.time()
    with na.locked():
        st = state()
        if not force and (now - float(st.get("_checked") or 0) < CHECK_EVERY or now < float(st.get("_busy") or 0)):
            return False
        st["_busy"] = now + TIMEOUT * len(SITES) + 5      # 점검 도는 동안 다른 요청은 그냥 지나감
        bizone._jwrite(_p("site_status.json"), st)
    got = {}
    for k, (_, url) in SITES.items():                         # 잠금 밖에서 (느릴 수 있음)
        got[k] = probe(url)
        if not got[k][0]:
            got[k] = probe(url)                               # 순간 끊김으로 잘못 알리지 않게 바로 한 번 더
    changes = []
    with na.locked():
        st = state()
        for k, (ok, why) in got.items():
            s = st.get(k) or {}
            was = bool(s.get("down"))
            if ok:
                s.update(fails=0, down=False, lastOk=_fmt(_now()), why=why)
                if was:
                    changes.append("✅ %s 사이트가 다시 응답해요 (%s부터 응답 없었음)" % (SITES[k][0], s.get("since", "")))
                s.pop("since", None)
            else:
                s["fails"] = int(s.get("fails") or 0) + 1
                s["why"] = why
                s.setdefault("firstFail", _fmt(_now()))
                if s["fails"] >= FAIL_N and not was:
                    s["down"], s["since"] = True, s.pop("firstFail")
                    changes.append("🔴 %s 사이트가 응답하지 않아요 (%s, %s부터)\n앱에는 자동으로 안내가 떠요. 필요하면 관리자 '📢 공지'에 자세히 적어 주세요."
                                   % (SITES[k][0], why, s["since"]))
            if ok:
                s.pop("firstFail", None)
            s["checked"] = _fmt(_now())
            st[k] = s
        st["_checked"], st["_busy"] = now, 0
        bizone._jwrite(_p("site_status.json"), st)
    for c in changes:
        na.alert("[원픽] " + c)
    return True


# ======================================================================= 앱·관리자용
def for_app(na, check_now=True):
    """앱 app/status: 지금 보이는 공지 + 응답 없는 사이트"""
    if check_now:
        try:
            check(na)
        except Exception:
            pass
    now = _now()
    st = state()
    items = [{"id": x["id"], "level": x["level"], "site": x["site"], "siteName": SITE_NAMES[x["site"]],
              "title": x["title"], "body": x.get("body", ""), "start": x.get("start", ""), "end": x.get("end", "")}
             for x in _load() if _active(x, now)]
    rank = {"down": 0, "maint": 1, "info": 2}
    items.sort(key=lambda x: (rank.get(x["level"], 3), x["start"]), reverse=False)
    down = [{"site": k, "siteName": SITES[k][0], "since": (st.get(k) or {}).get("since", ""), "auto": True}
            for k in SITES if (st.get(k) or {}).get("down")]
    return {"ok": True, "notices": items, "down": down}


def overview():
    """관리자: 공지 전체(최신 먼저) + 사이트 상태"""
    now = _now()
    st = state()
    return {"ok": True, "items": [dict(x, active=_active(x, now)) for x in _load()],
            "sites": [dict({"site": k, "name": n, "url": u}, **{kk: vv for kk, vv in (st.get(k) or {}).items()})
                      for k, (n, u) in SITES.items()],
            "levels": LEVELS, "siteNames": SITE_NAMES, "checkEvery": CHECK_EVERY // 60, "failN": FAIL_N}
