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

VERSION = 2              # 2: notice.url · aw.no 칸 추가 (관리자 '수집 정보 조회') → 원본 다시 반영
NOTICE_DIRS = (("bid", "bids"), ("pre", "prespec"))
AWARD_DIRS = (("용역", "servc"), ("물품", "thng"), ("공사", "cnstwk"))
_SEEN = {}              # what → (마지막으로 반영한 원본 sig 묶음, 시각) — 같으면 DB 를 열지 않음

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS files (src TEXT PRIMARY KEY, sig TEXT, rows INTEGER, synced TEXT);
CREATE TABLE IF NOT EXISTS aw (src TEXT, kind TEXT, ym TEXT, opened TEXT, title TEXT, agency TEXT, bizno TEXT, winner TEXT,
                               amt INTEGER, rate REAL, bidders INTEGER, no TEXT);
CREATE INDEX IF NOT EXISTS aw_src ON aw(src);
CREATE INDEX IF NOT EXISTS aw_ym ON aw(ym);
CREATE INDEX IF NOT EXISTS aw_agency ON aw(agency);
CREATE INDEX IF NOT EXISTS aw_bizno ON aw(bizno);
CREATE INDEX IF NOT EXISTS aw_winner ON aw(winner);
CREATE INDEX IF NOT EXISTS aw_opened ON aw(opened);
CREATE TABLE IF NOT EXISTS notice (kind TEXT, no TEXT, ord TEXT, src TEXT, day TEXT, ym TEXT, cat TEXT, title TEXT,
                                   inst TEXT, dminst TEXT, amount INTEGER, posted TEXT, deadline TEXT, method TEXT, ntce TEXT,
                                   url TEXT, PRIMARY KEY (kind, no, ord));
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
                         int(bidders) if bidders else None,
                         "-".join(x for x in (str(it.get("bidNtceNo") or "").strip(), str(it.get("bidNtceOrd") or "").strip()) if x)))
    return rows


def notice_rows(src, kind, data, day):
    rows = {}
    for it in data.get("items") or []:
        if kind == "bid":
            no, ord_ = str(it.get("bidNtceNo") or "").strip(), str(it.get("bidNtceOrd") or "").strip()
            title, inst, dminst = it.get("bidNtceNm"), it.get("ntceInsttNm"), it.get("dminsttNm")
            posted, deadline, method = _t(it.get("bidNtceDt")), _t(it.get("bidClseDt")), it.get("cntrctCnclsMthdNm")
            url = str(it.get("bidNtceDtlUrl") or "")
        else:
            no, ord_ = str(it.get("bfSpecRgstNo") or "").strip(), ""
            title, inst, dminst = it.get("prdctClsfcNoNm"), it.get("orderInsttNm"), it.get("rlDminsttNm")
            posted, deadline, method = _t(it.get("rcptDt")), _t(it.get("opninRgstClseDt")), ""
            url = str(it.get("specDocFileUrl1") or "")
        if not no:
            continue
        ym = _biz(posted)[:6] or day[:6]
        rows[(no, ord_)] = (kind, no, ord_, src, day, ym, str(it.get("_구분") or ""), norm(title)[:200], norm(inst)[:80],
                            norm(dminst or inst)[:80], bizone.item_amount(it) or None, posted, deadline,
                            norm(method)[:40], norm(it.get("ntceKindNm"))[:20], url[:400] if url.startswith("https://") else "")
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
    if not v or int(v[0]) < VERSION:
        con.execute("BEGIN IMMEDIATE")
        try:
            for table, col in (("aw", "no"), ("notice", "url")):       # 예전 DB 에 새 칸 (줄 끝에 붙음 — 새 DB 도 같은 순서)
                if col not in [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]:
                    con.execute("ALTER TABLE %s ADD COLUMN %s TEXT" % (table, col))
            if v:
                con.execute("DELETE FROM files")                         # 남아 있는 원본은 다시 반영해 새 칸 채움
            con.execute("INSERT OR REPLACE INTO meta VALUES ('version', ?)", (str(VERSION),))
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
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
                    con.executemany("INSERT INTO aw VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                else:
                    con.execute("DELETE FROM notice WHERE src=?", (src,))
                    con.executemany("INSERT OR REPLACE INTO notice VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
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


# ----------------------------------------------------------------------- 관리자 '수집 정보 조회'
PAGE = 50
EXPORT_MAX = 5000
CATS = ("용역", "물품", "공사")


def _like(q):
    return "%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def _date(v):
    d = re.sub(r"\D", "", str(v or ""))[:8]
    return "%s-%s-%s" % (d[:4], d[4:6], d[6:8]) if len(d) == 8 else ""


def _int(v):
    try:
        return max(0, int(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return 0


def query(f, export=False):
    """조건 조회. f = {kind: bid|pre|award, from, to (YYYY-MM-DD), cat, q, min, max, sort: new|old|amount|deadline, page}
    → {total, amount, page, pages, items[]}. export=True 면 첫 EXPORT_MAX 줄 전부"""
    kind = f.get("kind") if f.get("kind") in ("bid", "pre", "award") else "bid"
    frm, to = _date(f.get("from")), _date(f.get("to"))
    cat = f.get("cat") if f.get("cat") in CATS else ""
    q = norm(f.get("q"))[:60]
    amin, amax = _int(f.get("min")), _int(f.get("max"))
    sort = f.get("sort") or "new"
    if kind == "award":
        date_col, amt_col, table = "opened", "amt", "aw"
        cols = "kind, opened, '', title, agency, '', amt, no, '', winner, rate, bidders, bizno"
        where, args = [], []
        if cat:
            where.append("kind=?"); args.append(cat)
        if q:
            where.append("(title LIKE ?1x ESCAPE '!' OR agency LIKE ?1x ESCAPE '!' OR winner LIKE ?1x ESCAPE '!')")
    else:
        date_col, amt_col, table = "posted", "amount", "notice"
        cols = "cat, posted, deadline, title, dminst, inst, amount, no || CASE WHEN ord != '' THEN '-' || ord ELSE '' END, url, method, ntce, NULL, ''"
        where, args = ["kind=?"], [kind]
        if cat:
            where.append("cat=?"); args.append(cat)
        if q:
            where.append("(title LIKE ?1x ESCAPE '!' OR dminst LIKE ?1x ESCAPE '!' OR inst LIKE ?1x ESCAPE '!')")
    if q:   # 같은 패턴 세 번 → 자리표시 셋
        where[-1] = where[-1].replace("?1x", "?")
        args += [_like(q)] * 3
    if frm:
        where.append("%s >= ?" % date_col); args.append(frm)
    if to:
        where.append("%s < ?" % date_col); args.append(to + "~")       # 그날 끝까지 ('~' 는 숫자·공백보다 큼)
    if amin:
        where.append("%s >= ?" % amt_col); args.append(amin)
    if amax:
        where.append("%s <= ?" % amt_col); args.append(amax)
    order = {"old": "%s ASC" % date_col, "amount": "%s DESC" % amt_col,
             "deadline": "(deadline = '') ASC, deadline ASC" if kind != "award" else "%s DESC" % date_col}.get(sort, "%s DESC" % date_col)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    con = connect(("aw", "notice"))
    try:
        total, amount = con.execute("SELECT COUNT(*), SUM(%s) FROM %s%s" % (amt_col, table, w), args).fetchone()
        size = EXPORT_MAX if export else PAGE
        pages = max(1, (total + PAGE - 1) // PAGE)
        page = 1 if export else min(max(1, _int(f.get("page")) or 1), pages)
        rows = con.execute("SELECT %s FROM %s%s ORDER BY %s, rowid DESC LIMIT ? OFFSET ?" % (cols, table, w, order),
                           args + [size, (page - 1) * PAGE]).fetchall()
    finally:
        con.close()
    items = []
    for r in rows:
        x = {"cat": r[0], "date": r[1], "deadline": r[2], "title": r[3], "agency": r[4] or r[5], "inst": r[5], "amount": r[6] or None,
             "no": bizone.shown_no(r[7])[0], "source": bizone.shown_no(r[7])[1], "url": bizone.fix_url(r[8], *(() if kind == "award" else (r[7], r[1])))}
        if kind == "award":
            x.update(winner=r[9], rate=r[10], bidders=r[11], bizno=r[12] if str(r[12]).isdigit() else "")
        else:
            x.update(method=r[9], ntce=r[10])
        items.append(x)
    return {"ok": True, "kind": kind, "total": total, "amount": amount or 0, "page": page, "pages": pages, "size": PAGE,
            "filters": {"from": frm, "to": to, "cat": cat, "q": q, "min": amin, "max": amax, "sort": sort}, "items": items}


def export_sheet(res):
    """query(export=True) 결과 → bizone.write_xlsx 시트"""
    kind = res["kind"]
    if kind == "award":
        cols = [("개찰일시", 17, "s"), ("구분", 7, "s"), ("출처", 9, "s"), ("공고번호", 18, "s"), ("공고명", 60, "s"), ("발주기관", 28, "s"),
                ("낙찰업체", 24, "s"), ("사업자번호", 13, "s"), ("낙찰금액", 15, "n"), ("낙찰률", 9, "s"), ("참가업체", 9, "n")]
        rows = [[x["date"], x["cat"], x["source"], x["no"], x["title"], x["agency"], x["winner"], x["bizno"], x["amount"] or "",
                 "" if x["rate"] is None else x["rate"], x["bidders"] or ""] for x in res["items"]]
        name = "낙찰"
    else:
        pre = kind == "pre"
        cols = [("접수일시" if pre else "공고일시", 17, "s"), ("구분", 7, "s"), ("출처", 9, "s"), ("등록번호" if pre else "공고번호", 20, "s"),
                ("품명" if pre else "공고명", 60, "s"), ("수요기관", 28, "s"), ("공고기관", 24, "s"), ("금액", 15, "n"),
                ("의견마감" if pre else "입찰마감", 17, "s")] + ([] if pre else [("계약방법", 16, "s"), ("공고종류", 10, "s")]) \
            + [("규격서" if pre else "원문", 10, "u")]
        rows = [[x["date"], x["cat"], x["source"], x["no"], x["title"], x["agency"], x["inst"], x["amount"] or "", x["deadline"]]
                + ([] if pre else [x["method"], x["ntce"]]) + [x["url"]] for x in res["items"]]
        name = "사전규격" if pre else "입찰공고"
    fl = res["filters"]
    title = "원픽 수집 정보 · %s · %s ~ %s%s · %s건%s" % (
        name, fl["from"] or "처음", fl["to"] or "지금", (" · '%s'" % fl["q"]) if fl["q"] else "", format(res["total"], ","),
        (" (앞 %s건만)" % format(EXPORT_MAX, ",")) if res["total"] > EXPORT_MAX else "")
    return name, [{"name": name, "title": title, "cols": cols, "rows": rows}]
