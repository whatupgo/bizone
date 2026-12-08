"""공식 도메인 IP 확인 (2026-12-08).

wonpick.kr(루트)은 whois DNS 의 A 레코드라 집 NAS 공인 IP 가 바뀌면 따라가지 않는다
(www·blog 는 CNAME → wonpick.dscloud.biz 라 자동). Synology DDNS(wonpick.dscloud.biz)가 가리키는 IP 와
wonpick.kr 의 IP 가 다르면 관리자 텔레그램으로 알린다 — 다른 동안 한 번, 다시 같아지면 한 번.
매시간 수집(bizone.py --hourly) 끝에서 부름. 실패해도 수집과 무관.
"""
import os
import socket

import bizone

DOMAIN = "wonpick.kr"
DDNS = "wonpick.dscloud.biz"
STATE = "domain_ip.json"


def _ips(host):
    try:
        return sorted({a[4][0] for a in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)})
    except OSError:
        return []


def check(data, resolve=_ips, notify=None):
    """반환: {"domain": [...], "ddns": [...], "ok": bool, "sent": 문구|None}"""
    dom, ddns = resolve(DOMAIN), resolve(DDNS)
    res = {"domain": dom, "ddns": ddns, "ok": True, "sent": None}
    if not dom or not ddns:          # 조회 실패는 판단 안 함 (일시 장애)
        return res
    ok = bool(set(dom) & set(ddns))
    res["ok"] = ok
    path = os.path.join(data, STATE)
    st = bizone._jread(path, {})
    key = "" if ok else "%s>%s" % (",".join(dom), ",".join(ddns))
    if st.get("bad", "") == key:
        return res
    if ok:
        text = "[원픽] ✅ %s 주소가 다시 NAS(%s)를 가리킵니다." % (DOMAIN, ", ".join(ddns))
    else:
        text = ("[원픽] ⚠️ 집 IP 가 바뀐 것 같아요 — %s 접속이 안 될 수 있음\n\n"
                "%s → %s\nNAS(%s) → %s\n\n"
                "whois 도메인 관리 › 네임서버 고급설정에서 %s 의 A 레코드 IP 를 %s 로 바꿔 주세요."
                % (DOMAIN, DOMAIN, ", ".join(dom), DDNS, ", ".join(ddns), DOMAIN, ddns[0]))
    if notify is None:
        import telegram
        notify = telegram.notify
    notify(text)
    bizone._jwrite(path, {"bad": key})
    res["sent"] = text
    return res
