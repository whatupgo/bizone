# -*- coding: utf-8 -*-
"""
파트너 소개 코드 (2026-12-07) — 세무사·행정사·입찰 컨설턴트 등이 고객사에 원픽을 소개

- 관리자 '🤝 파트너' 탭에서 파트너를 만들면 코드(예: TX7K2P)와 소개 링크(https://wonpick.dscloud.biz/?ref=코드)가 생김
- 홈페이지는 ?ref= 를 30일 기억해 서비스 신청·연장신청 때 함께 보냄(신청 폼 '소개 코드' 칸에 직접 넣어도 됨)
- 서버는 사업자번호별로 '처음 소개한 파트너'만 기록(data/partners.json) → 관리자에서 파트너별 가입·유료 전환 수
- 보상(이용기간 연장·수수료)은 관리자가 이 숫자를 보고 직접 — 자동 지급 없음
"""
import datetime
import os
import random
import re

import bizone

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 헷갈리는 I·O·0·1 뺌
CODE_LEN = 6
SITE = "https://wonpick.dscloud.biz/"


def _path():
    return os.path.join(bizone.data_dir(), "partners.json")


def _load():
    d = bizone._jread(_path(), {})
    return {"partners": d.get("partners") or {}, "refs": d.get("refs") or {}}


def _save(d):
    bizone._jwrite(_path(), d)


def clean_code(c):
    c = re.sub(r"[^A-Za-z0-9]", "", str(c or "")).upper()[:12]
    return c if len(c) >= 4 else ""


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def add(name, contact="", memo="", by=""):
    """파트너 추가 → 기록. locked() 안에서"""
    name = " ".join(str(name or "").split())[:40]
    if not name:
        raise ValueError("파트너 이름을 넣어 주세요.")
    d = _load()
    for _ in range(50):
        code = "".join(random.SystemRandom().choice(ALPHABET) for _ in range(CODE_LEN))
        if code not in d["partners"]:
            break
    d["partners"][code] = {"name": name, "contact": " ".join(str(contact or "").split())[:60],
                           "memo": " ".join(str(memo or "").split())[:200], "created": _now(), "by": by, "off": False}
    _save(d)
    return dict(d["partners"][code], code=code, link=SITE + "?ref=" + code)


def set_off(code, off):
    """코드 사용 중지·다시 사용 (기존 소개 기록은 남김). locked() 안에서"""
    d = _load()
    code = clean_code(code)
    if code not in d["partners"]:
        raise ValueError("없는 파트너 코드입니다.")
    d["partners"][code]["off"] = bool(off)
    _save(d)


def lookup(code):
    """쓸 수 있는 코드면 파트너 dict(code 포함), 아니면 None"""
    code = clean_code(code)
    p = _load()["partners"].get(code) if code else None
    return dict(p, code=code) if p and not p.get("off") else None


def record(bizno, code, via):
    """신청·연장신청에 코드가 오면 기록 — 사업자번호마다 처음 소개한 파트너만. 기록했으면 파트너 dict. locked() 안에서"""
    bz = re.sub(r"\D", "", str(bizno or ""))
    p = lookup(code)
    if not p or len(bz) != 10:
        return None
    d = _load()
    if bz in d["refs"]:
        return None
    d["refs"][bz] = {"code": p["code"], "at": _now(), "via": via}
    _save(d)
    return p


def overview(today=None):
    """관리자 화면: 파트너별 소개 회원(지금 요금제·상태)과 숫자"""
    d = _load()
    rows = {}
    for m in bizone.member_rows():
        bz = re.sub(r"\D", "", str(m.get("bizno", "")))
        if bz in d["refs"]:
            rows[bz] = m
    out = []
    for code, p in sorted(d["partners"].items(), key=lambda kv: kv[1].get("created", ""), reverse=True):
        mem = []
        for bz, ref in d["refs"].items():
            if ref["code"] != code:
                continue
            m = rows.get(bz) or {}
            plan = str(m.get("plan", "") or "")
            mem.append({"bizno": "%s-%s-%s" % (bz[:3], bz[3:5], bz[5:]), "name": m.get("name", "") or "(회원 목록에 없음)",
                        "plan": plan or "무료", "paid": bool(m) and not bizone.is_free(plan),
                        "cancelled": bizone._yes(m.get("cancelled"), False) if m else False, "at": ref["at"], "via": ref["via"]})
        mem.sort(key=lambda x: x["at"], reverse=True)
        out.append(dict(p, code=code, link=SITE + "?ref=" + code, members=mem, signups=len(mem),
                        paid=sum(1 for x in mem if x["paid"] and not x["cancelled"])))
    return {"ok": True, "partners": out, "site": SITE}
