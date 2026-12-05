# -*- coding: utf-8 -*-
"""
회원 DB (SQLite, 2026-12-05) — 예전 members.xlsx·cancels.xlsx·renewals.xlsx 를 대신하는 원본.

  파일: <회원 폴더(NARA_PRESETS, 운영 = bizone-data/bizone)>/bizone.db  — 웹 밖, 표준 라이브러리 sqlite3 만
  표: members · cancels · renewals  (칸 = bizone 의 MEMBER_COLS·CANCEL_COLS·RENEW_COLS 키, 모두 TEXT, 순서 = id)
      users    회원(회사)마다 '함께 쓰는 사람' (대표는 members 줄의 이름·연락처·이메일 — 여기엔 추가 사용자만)
      meta     옮긴 날짜 등

  - 표 구조는 bizone 이 넘겨 주는 키 목록으로 만들고, 키가 늘면 칸을 자동으로 더함(ALTER TABLE ADD COLUMN)
  - 쓰기는 BEGIN IMMEDIATE 로 처음부터 쓰기 잠금 → uWSGI 여러 프로세스·예약 실행이 동시에 써도 하나씩
  - NAS SQLite 3.34 — 3.35 이후 기능(RETURNING·STRICT·DROP COLUMN)은 쓰지 말 것
  - 웹서비스(uWSGI)는 root → 새로 만든 DB 파일 주인을 회원 폴더 주인으로 맞춤(권한을 내려 도는 예약 실행도 쓸 수 있게)
"""
import contextlib
import datetime
import os
import sqlite3

DB_NAME = "bizone.db"
TIMEOUT = 20                      # 다른 프로세스가 쓰는 중이면 최대 20초 기다림
USER_KEYS = ("code", "name", "phone", "email", "added", "memo")
_ENSURED = set()


def _fs(p):
    return p.encode("utf-8") if isinstance(p, str) else p


def db_path(folder):
    return os.path.join(folder, DB_NAME)


def exists(folder):
    return os.path.isfile(_fs(db_path(folder)))


def _own(path, like):
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    try:
        st = os.stat(_fs(like))
        if st.st_uid != 0:
            os.chown(_fs(path), st.st_uid, st.st_gid)
    except OSError:
        pass


def _q(name):
    """칸·표 이름 — 우리 코드의 키만 오지만 그래도 영문·숫자·_ 만 허용"""
    if not name.replace("_", "").isalnum() or not name.isascii():
        raise ValueError("bad column name: %r" % name)
    return '"%s"' % name


@contextlib.contextmanager
def connect(folder, tables=None, write=False):
    """연결 (with 블록). tables = {표: [키…]} 이면 표·칸이 없을 때 만듦. write=True 면 쓰기 트랜잭션(끝나면 commit, 오류면 rollback)"""
    os.makedirs(_fs(folder), exist_ok=True)
    path = db_path(folder)
    new = not os.path.isfile(_fs(path))
    con = sqlite3.connect(path, timeout=TIMEOUT, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        if new:
            _own(path, folder)
        sig = (os.path.abspath(path), tuple(sorted((t, tuple(k)) for t, k in (tables or {}).items())))
        if new or sig not in _ENSURED:                # 표·칸 확인은 프로세스마다 한 번 (DB 파일이 새로 생기면 다시)
            _ensure(con, tables or {})
            _ENSURED.add(sig)
        if write:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        else:
            yield con
    finally:
        con.close()


def _ensure(con, tables):
    con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL DEFAULT '')")
    con.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, %s)"
                % ", ".join("%s TEXT NOT NULL DEFAULT ''" % _q(k) for k in USER_KEYS))
    con.execute("CREATE INDEX IF NOT EXISTS users_code ON users(code)")
    for table, keys in tables.items():
        con.execute("CREATE TABLE IF NOT EXISTS %s (id INTEGER PRIMARY KEY)" % _q(table))
        have = {r[1] for r in con.execute("PRAGMA table_info(%s)" % _q(table))}
        for k in keys:
            if k not in have:
                con.execute("ALTER TABLE %s ADD COLUMN %s TEXT NOT NULL DEFAULT ''" % (_q(table), _q(k)))


def _s(v):
    return "" if v is None else str(v)


# ----------------------------------------------------------------------- 목록 표 (members·cancels·renewals)
def rows(folder, table, keys):
    """[{키: 값}] — 저장한 순서대로"""
    with connect(folder, {table: keys}) as con:
        cur = con.execute("SELECT %s FROM %s ORDER BY id" % (", ".join(_q(k) for k in keys), _q(table)))
        return [{k: r[k] for k in keys} for r in cur]


def replace(folder, table, keys, recs):
    """표 전체를 recs 로 바꿈 (한 트랜잭션 — 중간에 실패하면 예전 그대로)"""
    with connect(folder, {table: keys}, write=True) as con:
        con.execute("DELETE FROM %s" % _q(table))
        con.executemany("INSERT INTO %s (%s) VALUES (%s)" % (_q(table), ", ".join(_q(k) for k in keys), ", ".join("?" * len(keys))),
                        [tuple(_s(r.get(k)) for k in keys) for r in recs])


def count(folder, table, keys):
    with connect(folder, {table: keys}) as con:
        return con.execute("SELECT COUNT(*) FROM %s" % _q(table)).fetchone()[0]


# ----------------------------------------------------------------------- 함께 쓰는 사람
def users(folder, code=None):
    """추가 사용자 [{id, code, name, phone, email, added, memo}] — 등록 순서대로. code 를 주면 그 회원만"""
    with connect(folder, {}) as con:
        sql = "SELECT id, %s FROM users" % ", ".join(_q(k) for k in USER_KEYS)
        cur = con.execute(sql + (" WHERE code = ? ORDER BY id" if code is not None else " ORDER BY code, id"),
                          (code,) if code is not None else ())
        return [dict(r) for r in cur]


def add_user(folder, rec):
    with connect(folder, {}, write=True) as con:
        cur = con.execute("INSERT INTO users (%s) VALUES (%s)" % (", ".join(_q(k) for k in USER_KEYS), ", ".join("?" * len(USER_KEYS))),
                          tuple(_s(rec.get(k)) for k in USER_KEYS))
        return cur.lastrowid


def remove_user(folder, code, uid):
    """그 회원의 사용자면 지우고 True"""
    with connect(folder, {}, write=True) as con:
        return con.execute("DELETE FROM users WHERE id = ? AND code = ?", (int(uid), code)).rowcount > 0


def remove_users_of(folder, code):
    with connect(folder, {}, write=True) as con:
        return con.execute("DELETE FROM users WHERE code = ?", (code,)).rowcount


# ----------------------------------------------------------------------- meta
def meta_get(folder, k, default=""):
    with connect(folder, {}) as con:
        r = con.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
        return r[0] if r else default


def meta_set(folder, k, v):
    with connect(folder, {}, write=True) as con:
        con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", (k, _s(v)))


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def insert_all(con, table, keys, recs):
    """열린 쓰기 트랜잭션 안에서 여러 줄 추가 (예전 엑셀 옮기기용)"""
    con.executemany("INSERT INTO %s (%s) VALUES (%s)" % (_q(table), ", ".join(_q(k) for k in keys), ", ".join("?" * len(keys))),
                    [tuple(_s(r.get(k)) for k in keys) for r in recs])
