# -*- coding: utf-8 -*-
"""
수집 이력 DB — data/history.db (SQLite, 2026-12-06). API 로 받은 원본을 지우지 않고 쌓아 과거 통계를 볼 수 있게.

- 원본 파일은 그대로 진짜 원본: 입찰공고·사전규격 data/bids|prespec/YYYYMMDD.json(.gz, 90일 지나면 압축),
  낙찰 data/awards/<구분>/YYYYMM.json.gz. 이 모듈은 거기서 필요한 칸만 뽑아 표에 넣는 '색인'
- 점진 반영: 파일마다 크기·수정 시각(sig)을 files 표에 기록 → 바뀐 파일만 그 파일 줄을 지우고 다시 넣음(한 트랜잭션).
  원본 파일이 없어져도 DB 줄은 지우지 않음(영구 보관)
- 표 notice(입찰공고 kind='bid' · 사전규격 kind='pre', 같은 공고번호·차수는 한 줄), aw(최종 낙찰 — agency.py 통계가 씀)
- 쓰는 곳: 예약 수집(bizone.main → sync()) · 앱/관리자 통계 요청(agency → connect(("aw",)), 낙찰만 확인)
  동시에 여러 프로세스가 써도 BEGIN IMMEDIATE 안에서 sig 를 다시 보고 처리 → 같은 파일을 두 번 넣지 않음
- WAL 안 씀: uWSGI(root)와 예약 실행(데이터 주인)이 함께 써서 -wal/-shm 권한이 꼬일 수 있음 → 기본 저널 + timeout
"""
import datetime
import gzip
import json
import os
import re
import sqlite3
import time

import bizone
import report

VERSION = 1
NOTICE_DIRS = (("bid", "bids"), ("pre", "prespec"))
AWARD_DIRS = (("용역", "servc"), ("물품", "thng"), ("공사", "cnstwk"))
_SEEN = {}              # what → (마지막으로 반영한 원본 sig 묶음, 시각) — 같으면 DB 를 열지 않음

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS files (src TEXT PRIMARY KEY, sig TEXT, rows INTEGER, synced TEXT);
CREATE TABLE IF NOT EXISTS aw (src TEXT, kind TEXT, ym TEXT, opened TEXT, title TEXT, agency TEXT, bizno TEXT, winner TEXT,
                               amt INTEGER, rate REAL, bidders INTEGER);
CREATE INDEX IF NOT EXISTS aw_src ON aw(src);
CREATE INDEX IF NOT EXISTS aw_ym ON aw(ym);
CREATE INDEX IF NOT EXISTS aw_agency ON aw(agency);
CREATE INDEX IF NOT EXISTS aw_bizno ON aw(bizno);
CREATE INDEX IF NOT EXISTS aw_winner ON aw(winner);
CREATE TABLE IF NOT EXISTS notice (kind TEXT, no TEXT, ord TEXT, src TEXT, day TEXT, ym TEXT, cat TEXT, title TEXT,
                                   inst TEXT, dminst TEXT, amount INTEGER, posted TEXT, deadline TEXT, method TEXT, ntce TEXT,
                                   PRIMARY KEY (kind, no, ord));
CREATE INDEX IF NOT EXISTS notice_src ON notice(src);
CREATE INDEX IF NOT EXISTS notice_ym ON notice(ym);
CREATE INDEX IF NOT EXISTS notice_dminst ON notice(dminst);
CREATE INDEX IF NOT EXISTS notice_posted ON notice(posted);
"""


def path():
    return os.path.join(bizone.data_dir(), "history.db")


def norm(s):
    return " ".join(str(s or "").split())


def _f(v):
    try:
        x = float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None
    return x if x > 0 else None


def _biz(v):
    return re.sub(r"\D", "", str(v or ""))


def _t(v):
    """'2026-12-01 10:12:00' / '202612011012' → '2026-12-01 10:12'"""
    s = str(v or "").strip()
    d = re.sub(r"\D", "", s)
    if len(d) >= 12:
        return "%s-%s-%s %s:%s" % (d[:4], d[4:6], d[6:8], d[8:10], d[10:12])
    if len(d) >= 8:
        return "%s-%s-%s" % (d[:4], d[4:6], d[6:8])
    return s[:16]


# ----------------------------------------------------------------------- 원본 목록
def sources(what=("aw", "notice")):
    """[(src, 종류, 구분, 경로)] — src 는 확장자 없는 이름(압축돼도 같은 src)"""
    base = bizone.data_dir()
    out = []
    if "notice" in what:
        for kind, sub in NOTICE_DIRS:
            d = os.path.join(base, sub)
            try:
                names = os.listdir(d)
            except OSError:
                continue
            plain = {n[:8] for n in names if re.fullmatch(r"\d{8}\.json", n)}
            for n in sorted(names):
                m = re.fullmatch(r"(\d{8})\.json(\.gz)?", n)
                if m and not (m.group(2) and m.group(1) in plain):   # 둘 다 있으면 압축 안 된 쪽
                    out.append(("%s/%s" % (sub, m.group(1)), "notice", kind, os.path.join(d, n)))
    if "aw" in what:
        for kind, sub in AWARD_DIRS:
            d = os.path.join(base, "awards", sub)
            try:
                names = sorted(n for n in os.listdir(d) if re.fullmatch(r"\d{6}\.json\.gz", n))
            except OSError:
                continue
            out += [("awards/%s/%s" % (sub, n[:6]), "aw", kind, os.path.join(d, n)) for n in names]
    return out


def _sig(p):
    st = os.stat(p)
    return "%s:%d:%d" % (os.path.basename(p), int(st.st_mtime), st.st_size)


def _load(p):
    try:
        if p.endswith(".gz"):
            with gzip.open(bizone._fs(p), "rt", encoding="utf-8") as f:
                return json.load(f)
        with open(bizone._fs(p), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ----------------------------------------------------------------------- 줄 만들기
def award_rows(src, kind, data, ym):
    rows = []
    for day, items in (data.get("days") or {}).items():
        for it in items:
            opened = str(it.get("rlOpengDt", ""))[:16]
            winner = norm(it.get("bidwinnrNm"))[:60]
            bidders = _f(it.get("prtcptCnum"))
            rows.append((src, kind, (_biz(opened) or day)[:6] or ym, opened, norm(it.get("bidNtceNm"))[:120],
                         norm(it.get("dminsttNm"))[:80], _biz(it.get("bidwinnrBizno"))[:13] or ("~" + winner),
                         winner, int(_f(it.get("sucsfbidAmt")) or 0), _f(it.get("sucsfbidRate")),
                         int(bidders) if bidders else None))
    return rows


def notice_rows(src, kind, data, day):
    rows = {}
    for it in data.get("items") or []:
        if kind == "bid":
            no, ord_ = str(it.get("bidNtceNo") or "").strip(), str(it.get("bidNtceOrd") or "").strip()
            title, inst, dminst = it.get("bidNtceNm"), it.get("ntceInsttNm"), it.get("dminsttNm")
            posted, deadline, method = _t(it.get("bidNtceDt")), _t(it.get("bidClseDt")), it.get("cntrctCnclsMthdNm")
        else:
            no, ord_ = str(it.get("bfSpecRgstNo") or "").strip(), ""
            title, inst, dminst = it.get("prdctClsfcNoNm"), it.get("orderInsttNm"), it.get("rlDminsttNm")
            posted, deadline, method = _t(it.get("rcptDt")), _t(it.get("opninRgstClseDt")), ""
        if not no:
            continue
        ym = _biz(posted)[:6] or day[:6]
        rows[(no, ord_)] = (kind, no, ord_, src, day, ym, str(it.get("_구분") or ""), norm(title)[:200], norm(inst)[:80],
                            norm(dminst or inst)[:80], bizone.item_amount(it) or None, posted, deadline,
                            norm(method)[:40], norm(it.get("ntceKindNm"))[:20])
    return list(rows.values())


# ----------------------------------------------------------------------- 반영
def _open():
    p = path()
    new = not os.path.exists(p)
    con = sqlite3.connect(p, timeout=30, isolation_level=None)
    if new:
        report._own(p, bizone.data_dir())
    con.executescript(SCHEMA)
    v = con.execute("SELECT v FROM meta WHERE k='version'").fetchone()
    if not v:
        con.execute("INSERT OR REPLACE INTO meta VALUES ('version', ?)", (str(VERSION),))
    return con


def sync(what=("aw", "notice"), force=False):
    """바뀐 원본 파일만 DB 에 반영 → {"files": 반영한 파일 수, "rows": 넣은 줄 수}"""
    srcs = sources(what)
    sigs = {}
    for src, typ, kind, p in srcs:
        try:
            sigs[src] = _sig(p)
        except OSError:
            pass
    key = tuple(sorted(what))
    allsig = json.dumps(sorted(sigs.items()))
    seen = _SEEN.get(key)
    if not force and seen and seen[0] == allsig and os.path.exists(path()):
        return {"files": 0, "rows": 0}
    con = _open()
    done = {"files": 0, "rows": 0}
    try:
        have = dict(con.execute("SELECT src, sig FROM files").fetchall())
        for src, typ, kind, p in srcs:
            sig = sigs.get(src)
            if not sig or have.get(src) == sig:
                continue
            data = _load(p)
            if data is None:
                continue
            name = os.path.basename(p)
            rows = award_rows(src, kind, data, name[:6]) if typ == "aw" else notice_rows(src, kind, data, name[:8])
            con.execute("BEGIN IMMEDIATE")
            try:
                cur = con.execute("SELECT sig FROM files WHERE src=?", (src,)).fetchone()
                if cur and cur[0] == sig:          # 그 사이 다른 프로세스가 넣음
                    con.execute("ROLLBACK")
                    continue
                if typ == "aw":
                    con.execute("DELETE FROM aw WHERE src=?", (src,))
                    con.executemany("INSERT INTO aw VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
                else:
                    con.execute("DELETE FROM notice WHERE src=?", (src,))
                    con.executemany("INSERT OR REPLACE INTO notice VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
                con.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (src, sig, len(rows), now))
                con.execute("INSERT OR REPLACE INTO meta VALUES ('synced', ?)", (now,))
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
            done["files"] += 1
            done["rows"] += len(rows)
    finally:
        con.close()
    _SEEN[key] = (allsig, time.time())
    return done


def connect(what=("aw",)):
    """반영 확인 후 읽기 전용 연결"""
    sync(what)          # 원본 목록 stat 만 하고, 바뀐 게 없으면 DB 는 열지 않음
    return sqlite3.connect("file:%s?mode=ro" % path(), uri=True, timeout=30)


def meta(con):
    return dict(con.execute("SELECT k, v FROM meta").fetchall())


def months(con, table="aw"):
    return [r[0] for r in con.execute("SELECT DISTINCT ym FROM %s WHERE ym != '' ORDER BY ym" % table).fetchall()]


def reset_cache():
    _SEEN.clear()
