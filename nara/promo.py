"""홍보 현황 (2026-12-07) — PC(작업 스케줄러)에서 도는 블로그 임시저장·쇼츠·카드뉴스를 서버에서 보고 다시 시킴

  PC → 서버 (blogbot 토큰):  status(단계 결과 보고) · command(다시 실행 명령 받기/끝 보고) · files/upload(미리보기 파일)
  관리자 → 서버:             overview(📣 홍보 현황 탭) · run(다시 실행 명령) · mark(유튜브·인스타 올림 표시) · file(미리보기)
  매시간 실행(bizone):        watchdog() — 월요일 12시 지나면 지난주 점검표를 텔레그램으로 한 번 (PC 보고가 없으면 경고)

  저장: data/promo_status.json (상태·명령), data/promo_alert.json (알림 보낸 주 — 매시간 실행이 씀),
        data/promo/<주>/ (PC가 올린 쇼츠 mp4·txt, 카드 png·글.txt — 웹 폴더 밖, 관리자만 받음)
"""
import datetime
import os
import re
import shutil
import time
from contextlib import contextmanager

import bizone

try:
    import fcntl
except ImportError:  # Windows 로컬 개발
    fcntl = None

STEPS = ("blog", "shorts", "cards", "showcase", "upload")
STEP_NAMES = {"blog": "블로그 임시저장", "shorts": "쇼츠 영상", "cards": "카드뉴스", "showcase": "낙찰 축하·월간 동향", "upload": "미리보기 올리기"}
ACTIONS = ("all", "blog", "shorts", "cards", "showcase", "upload")
KEEP_WEEKS = 6                 # 미리보기 파일 보관 주 수 (쇼츠 한 주 약 85MB)
MAX_FILE = 60 * 1024 * 1024    # 파일 하나 최대 (쇼츠 한 편 약 10MB)
CHUNK = 1_000_000              # Req.body 와 같은 한도
CMD_STALE_MIN = 120            # 실행 중 명령이 이보다 오래되면 멈춘 것으로 봄
NAME_RE = re.compile(r"^(?:\d{2}-[a-z]+\.(?:mp4|txt)|card-\d{2}\.png|글\.txt)$")
WEEK_RE = re.compile(r"^\d{8}$")
CAPTION = ("글.txt", "caption.txt")   # NAS 파이썬은 파일 이름 인코딩이 ASCII → 한글 이름은 디스크에 영문으로


def _disk(name):
    return CAPTION[1] if name == CAPTION[0] else name


def _data():
    return bizone.data_dir()


def _path():
    return os.path.join(_data(), "promo_status.json")


def _alert_path():
    return os.path.join(_data(), "promo_alert.json")


def _root():
    return os.path.join(_data(), "promo")


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def _own(path):
    try:
        import report
        report._own(path, _data())
    except Exception:
        pass


@contextmanager
def _locked():
    f = open(os.path.join(_data(), ".promo.lock"), "a+")
    try:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        yield
    finally:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_UN)
        f.close()


def load():
    d = bizone._jread(_path(), {})
    for k, v in (("pc", {}), ("steps", {}), ("runs", []), ("weeks", {}), ("command", None)):
        d.setdefault(k, v)
    return d


def _save(d):
    bizone._jwrite(_path(), d)
    _own(_path())


def _clean(s, n=300):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(s or ""))[:n].strip()


def _wk(d, week):
    return d["weeks"].setdefault(week, {})


# ----------------------------------------------------------------------- PC 보고
def touch(d, how):
    d["pc"]["seen"] = _now()
    d["pc"][how] = d["pc"]["seen"]


def report_step(body):
    """PC 단계 결과: {step, ok, code, msg, week, drafts:[주/업종], made:n, login:'ok'|'need'}"""
    step = str(body.get("step") or "")
    if step not in STEPS and step != "run":
        raise ValueError("없는 단계입니다")
    week = str(body.get("week") or "")
    if week and not WEEK_RE.match(week):
        raise ValueError("주 형식이 틀렸습니다")
    with _locked():
        d = load()
        touch(d, "report")
        rec = {"at": _now(), "ok": bool(body.get("ok")), "code": int(body.get("code") or 0), "msg": _clean(body.get("msg"), 600)}
        if week:
            rec["week"] = week
        if step != "run":
            d["steps"][step] = rec
        d["runs"] = ([dict(rec, step=step)] + d["runs"])[:60]
        if body.get("login") in ("ok", "need"):
            d["pc"]["login"] = body["login"]
            d["pc"]["loginAt"] = rec["at"]
        if isinstance(body.get("drafts"), list):   # PC _drafts.json — 임시저장했지만 아직 발행 안 된 글
            d["pc"]["drafts"] = [_clean(x, 40) for x in body["drafts"][:60]]
        if week and step in ("shorts", "cards") and body.get("made") is not None:
            _wk(d, week)[step + "Made"] = max(0, min(int(body.get("made") or 0), 99))
        _save(d)
    return rec


# ----------------------------------------------------------------------- 다시 실행 명령 (관리자 → PC)
def _stale(cmd):
    if not cmd or cmd.get("state") != "run":
        return False
    try:
        t = datetime.datetime.strptime(cmd.get("started", ""), "%Y-%m-%d %H:%M")
    except ValueError:
        return True
    return datetime.datetime.now() - t > datetime.timedelta(minutes=CMD_STALE_MIN)


def set_command(action, force=False, by=""):
    if action not in ACTIONS:
        raise ValueError("없는 작업입니다")
    with _locked():
        d = load()
        cur = d["command"]
        if cur and cur.get("state") == "run" and not _stale(cur):
            raise ValueError("PC에서 이미 실행 중입니다 (%s 시작)" % cur.get("started", ""))
        d["command"] = {"id": "%x" % int(time.time() * 1000), "action": action, "force": bool(force), "by": _clean(by, 40),
                        "at": _now(), "state": "wait"}
        _save(d)
        return d["command"]


def cancel_command():
    with _locked():
        d = load()
        if d["command"] and d["command"].get("state") in ("wait", "run"):
            d["command"]["state"] = "cancel"
            d["command"]["done"] = _now()
            _save(d)
        return d["command"]


def take_command():
    """PC가 30분마다 물어봄 — 기다리는 명령이 있으면 '실행 중'으로 바꿔 줌. 마지막 접속 시각도 기록"""
    with _locked():
        d = load()
        touch(d, "poll")
        cmd = d["command"]
        out = None
        if cmd and cmd.get("state") == "wait":
            cmd["state"] = "run"
            cmd["started"] = _now()
            out = cmd
        _save(d)
        return out


def finish_command(cid, ok, msg=""):
    with _locked():
        d = load()
        cmd = d["command"]
        if not cmd or cmd.get("id") != cid:
            return None
        cmd.update(state="done", ok=bool(ok), msg=_clean(msg, 600), done=_now())
        touch(d, "report")
        _save(d)
        return cmd


# ----------------------------------------------------------------------- 미리보기 파일 (PC → 서버, 나눠 올림)
def file_path(week, name):
    if not WEEK_RE.match(str(week or "")) or not NAME_RE.match(str(name or "")):
        return None
    p = os.path.join(_root(), week, _disk(name))
    return p if os.path.isfile(p) else None


def list_files(week):
    if not WEEK_RE.match(str(week or "")):
        return {}
    folder = os.path.join(_root(), week)
    try:
        names = os.listdir(folder)
        out = {n: os.path.getsize(os.path.join(folder, n)) for n in sorted(names) if NAME_RE.match(n)}
        if CAPTION[1] in names:
            out[CAPTION[0]] = os.path.getsize(os.path.join(folder, CAPTION[1]))
        return out
    except OSError:
        return {}


def save_chunk(week, name, off, total, data):
    """off 위치에 data 를 씀. 마지막 조각이면 완성 파일로 바꿈 → 완성 여부"""
    if not WEEK_RE.match(str(week or "")) or not NAME_RE.match(str(name or "")):
        raise ValueError("파일 이름이 틀렸습니다")
    if not (0 < total <= MAX_FILE) or off < 0 or off + len(data) > total or len(data) > CHUNK:
        raise ValueError("크기가 틀렸습니다")
    folder = os.path.join(_root(), week)
    if not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
        _own(_root())
        _own(folder)
        _prune()
    part = os.path.join(folder, _disk(name) + ".part")
    if off == 0:
        with open(part, "wb"):
            pass
    elif not os.path.isfile(part) or os.path.getsize(part) != off:
        raise ValueError("이어 올릴 위치가 맞지 않습니다 (처음부터 다시)")
    with open(part, "r+b") as f:
        f.seek(off)
        f.write(data)
    if off + len(data) < total:
        return False
    final = os.path.join(folder, _disk(name))
    os.replace(part, final)
    _own(final)
    return True


def _prune():
    try:
        weeks = sorted(n for n in os.listdir(_root()) if WEEK_RE.match(n))
    except OSError:
        return
    for old in weeks[:-KEEP_WEEKS]:
        shutil.rmtree(os.path.join(_root(), old), ignore_errors=True)


# ----------------------------------------------------------------------- 올림 표시 (유튜브 쇼츠·인스타)
def mark(week, kind, name, on):
    if not WEEK_RE.match(str(week or "")):
        raise ValueError("주 형식이 틀렸습니다")
    if kind == "short" and not re.match(r"^\d{2}-[a-z]+$", str(name or "")):
        raise ValueError("영상 이름이 틀렸습니다")
    if kind not in ("short", "insta"):
        raise ValueError("없는 종류입니다")
    with _locked():
        d = load()
        w = _wk(d, week)
        if kind == "short":
            up = w.setdefault("shortsUp", {})
            if on:
                up[name] = _now()
            else:
                up.pop(name, None)
        else:
            w["insta"] = _now() if on else ""
        _save(d)
        return w


# ----------------------------------------------------------------------- 한눈에 보기
def _week_info(w, st, today):
    import weekly
    mon = datetime.datetime.strptime(w["week"], "%Y%m%d").date()
    posts = [p for p in w.get("posts") or [] if p["counts"]["bids"]]
    drafts = set(st["pc"].get("drafts") or [])
    files = list_files(w["week"])
    ws = st["weeks"].get(w["week"], {})
    up = ws.get("shortsUp", {})
    shorts = []
    for i, p in enumerate(w.get("posts") or [], 1):
        base = "%02d-%s" % (i, p["slug"])
        shorts.append({"name": base, "sector": p["sector"], "mp4": base + ".mp4" in files, "txt": base + ".txt" in files,
                       "uploaded": up.get(base, "")})
    cards = sorted(n for n in files if n.startswith("card-"))
    label, year = weekly.week_label(mon)
    return {"week": w["week"], "label": "%d년 %s" % (year, label), "period": weekly.period_text(mon),
            "finished": mon + datetime.timedelta(days=6) < today,
            "blog": {"total": len(posts), "posted": sum(1 for p in posts if p.get("blogPosted")),
                     "drafted": sum(1 for p in posts if not p.get("blogPosted") and "%s/%s" % (w["week"], p["slug"]) in drafts),
                     "posts": [{"sector": p["sector"], "slug": p["slug"], "posted": p.get("blogPosted", ""), "url": p.get("blogUrl", ""),
                                "drafted": "%s/%s" % (w["week"], p["slug"]) in drafts} for p in posts]},
            "shorts": shorts, "shortsMade": ws.get("shortsMade", 0),
            "cards": cards, "cardsMade": ws.get("cardsMade", 0), "caption": "글.txt" in files, "insta": ws.get("insta", "")}


def problems(st, weeks, now=None):
    """해야 할 일·문제 목록 [{text, fix(다시 실행 작업 또는 '')}]"""
    now = now or datetime.datetime.now()
    out = []
    cmd = st.get("command")
    if _stale(cmd):
        out.append({"text": "PC에서 '%s' 실행이 %d분 넘게 끝나지 않았어요 (PC가 꺼졌거나 멈춤)" % (cmd.get("action"), CMD_STALE_MIN), "fix": cmd.get("action", "")})
    if st["pc"].get("login") == "need":
        out.append({"text": "네이버 로그인이 풀렸어요 — PC 앞에 뜬 네이버 창에서 로그인('로그인 상태 유지')한 뒤 '블로그 다시'를 누르세요", "fix": "blog"})
    for s in STEPS:
        r = st["steps"].get(s)
        if r and not r.get("ok") and not (s == "blog" and r.get("code") == 2):
            tail = [x for x in (r.get("msg") or "").splitlines() if x.strip()][-1:] or ["원인 모름"]
            out.append({"text": "%s 실패 (%s): %s" % (STEP_NAMES[s], r.get("at", ""), tail[0][:120]), "fix": s})
    last = next((w for w in weeks if w["finished"]), None)
    due = last and datetime.datetime.strptime(last["week"], "%Y%m%d").date() + datetime.timedelta(days=7)   # 그다음 월요일
    if due and (now.date() > due or now.hour >= 12):   # 월요일 낮 12시부터 (PC 자동 실행에 반나절 여유)
        b = last["blog"]
        if b["total"] and not b["posted"] and not b["drafted"]:
            out.append({"text": "%s 블로그 글이 아직 임시저장되지 않았어요" % last["label"], "fix": "blog"})
        if not any(x["mp4"] for x in last["shorts"]) and not last["shortsMade"]:
            out.append({"text": "%s 쇼츠 영상이 아직 없어요" % last["label"], "fix": "shorts"})
        if not last["cards"] and not last["cardsMade"]:
            out.append({"text": "%s 카드뉴스가 아직 없어요" % last["label"], "fix": "cards"})
        elif (last["shortsMade"] and not any(x["mp4"] for x in last["shorts"])) or (last["cardsMade"] and not last["cards"]):
            out.append({"text": "%s 미리보기 파일이 아직 서버에 안 올라왔어요" % last["label"], "fix": "upload"})
    return out


def overview(today=None):
    import weekly
    today = today or datetime.date.today()
    st = load()
    weeks = [_week_info(w, st, today) for w in weekly.list_weeks()[:4] if w.get("posts")]
    cmd = st["command"]
    if cmd:
        cmd = dict(cmd, stale=_stale(cmd))
    return {"ok": True, "pc": st["pc"], "steps": st["steps"], "runs": st["runs"][:20], "command": cmd,
            "weeks": weeks, "problems": problems(st, weeks), "alert": bizone._jread(_alert_path(), {}),
            "stepNames": STEP_NAMES}


def checklist(info):
    b = info["blog"]
    made = sum(1 for x in info["shorts"] if x["mp4"]) or info["shortsMade"]
    up = sum(1 for x in info["shorts"] if x["uploaded"])
    lines = ["📋 %s 홍보 점검" % info["label"],
             "%s 블로그  발행 %d/%d · 임시저장 %d" % ("✅" if b["total"] and b["posted"] >= b["total"] else "⬜", b["posted"], b["total"], b["drafted"]),
             "%s 쇼츠  만듦 %d/%d · 올림 %d" % ("✅" if made and up >= made else "⬜", made, len(info["shorts"]), up),
             "%s 카드뉴스  %d장 · 인스타 %s" % ("✅" if info["insta"] else "⬜", len(info["cards"]) or info["cardsMade"], "올림" if info["insta"] else "아직")]
    return "\n".join(lines)


def watchdog(now=None):
    """매시간 실행에서 부름 — 월요일 12시 이후 그 주 한 번: 지난주 점검표 + 문제 (PC 보고 없으면 경고)"""
    now = now or datetime.datetime.now()
    import weekly
    mon = weekly.monday(now.date())
    if now.date() == mon and now.hour < 12:
        return None
    key = mon.strftime("%Y%m%d")
    al = bizone._jread(_alert_path(), {})
    if al.get("week") == key:
        return None
    ov = overview(now.date())
    seen = ov["pc"].get("seen", "")
    no_pc = seen < mon.strftime("%Y-%m-%d")
    last = next((w for w in ov["weeks"] if w["finished"]), None)
    parts = []
    if no_pc:
        parts.append("⚠️ 이번 주 PC 보고가 아직 없어요 (마지막 %s). PC를 켜고 로그인하면 자동으로 만들어요." % (seen or "없음"))
    if last:
        parts.append(checklist(last))
    probs = [p["text"] for p in ov["problems"]]
    if probs:
        parts.append("해야 할 일\n" + "\n".join("• " + t for t in probs[:6]))
    parts.append("관리자 '📣 홍보 현황'에서 미리보기·다시 실행")
    sent = False
    try:
        import telegram
        sent = bool(telegram.notify("[원픽 홍보]\n" + "\n\n".join(parts)))
    except Exception:
        pass
    bizone._jwrite(_alert_path(), {"week": key, "at": _now(), "sent": sent, "noPc": no_pc})
    _own(_alert_path())
    return {"week": key, "sent": sent, "noPc": no_pc, "problems": len(probs)}
