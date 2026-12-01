# -*- coding: utf-8 -*-
"""
나라장터 조회기 자동 테스트 — 인터넷·인증키 없이 돈다 (data.go.kr 호출은 가짜로 바꿔 끼움)

  실행: dev\test.ps1      (또는 python -m unittest discover -s dev\tests -v)

blog/wsgi.py → nara_app.handle() 를 실제 WSGI 요청처럼 불러서 확인한다.
매 테스트마다 임시 폴더를 데이터 폴더로 쓰므로 운영·개발 데이터에 영향 없음.
"""
import html
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

DEV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NARA = os.path.dirname(DEV)
BLOG = os.path.dirname(NARA)

TMP = tempfile.mkdtemp(prefix="nara-test-")
os.environ["NARA_DATA"] = TMP
os.environ.pop("DATA_GO_KR_KEY", None)
sys.path[:0] = [BLOG, NARA]

import core  # noqa: E402
import nara_app  # noqa: E402
import wsgi  # noqa: E402

PK = "15129394"  # 입찰공고정보서비스
SPEC_SRC = os.path.join(NARA, "data", "specs", PK + ".json")
FAKE_KEY = "TESTKEY" + "a" * 40


def write_key(k):
    with open(os.path.join(TMP, "key.txt"), "w", encoding="utf-8") as f:
        f.write(k)


# ----------------------------------------------------------------------- 도우미
class Client:
    """쿠키를 기억하는 아주 작은 WSGI 클라이언트"""

    def __init__(self, ip="127.0.0.1"):
        self.cookies = {}
        self.ip = ip

    def req(self, method, path, body=None, headers=None, csrf=True):
        raw = json.dumps(body).encode() if body is not None else b""
        path, _, qs = path.partition("?")
        env = {
            "REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": qs,
            "CONTENT_LENGTH": str(len(raw)), "wsgi.input": io.BytesIO(raw),
            "REMOTE_ADDR": self.ip, "wsgi.url_scheme": "http",
            "HTTP_COOKIE": "; ".join("%s=%s" % kv for kv in self.cookies.items()),
        }
        if csrf and method == "POST":
            env["HTTP_X_REQUESTED_WITH"] = "nara"
        for k, v in (headers or {}).items():
            env["HTTP_" + k.upper().replace("-", "_")] = v
        out = {}

        def start_response(status, hdrs):
            out["status"], out["headers"] = int(status.split()[0]), hdrs

        data = b"".join(wsgi.application(env, start_response))
        for k, v in out["headers"]:
            if k.lower() == "set-cookie":
                name, _, val = v.split(";")[0].partition("=")
                if val:
                    self.cookies[name] = val
                else:
                    self.cookies.pop(name, None)
        out["body"] = data
        ctype = dict(out["headers"]).get("Content-Type", "")
        out["json"] = json.loads(data.decode()) if "json" in ctype and data else None
        return out

    def get(self, path, **kw):
        return self.req("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.req("POST", path, body or {}, **kw)


def fake_api(items_by_kw=None, total=None):
    """core.call_api 대신 쓰는 가짜 — 호출 기록을 남긴다"""
    calls = []

    def f(base, op, params, key, page, rows):
        calls.append({"op": op, "params": dict(params), "page": page, "rows": rows})
        kw = params.get("bidNtceNm")
        items = (items_by_kw or {}).get(kw, [{"bidNtceNo": "R25BK0000000%d" % page, "bidNtceNm": "공고 p%d" % page}])
        return {"ok": True, "url": "%s/%s?serviceKey=****" % (base, op), "status": 200, "resultCode": "00",
                "resultMsg": "NORMAL SERVICE.", "totalCount": total if total is not None else len(items),
                "pageNo": page, "numOfRows": rows, "items": items}

    f.calls = calls
    return f


class Base(unittest.TestCase):
    def setUp(self):
        for name in os.listdir(TMP):
            p = os.path.join(TMP, name)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        os.makedirs(os.path.join(TMP, "specs"))
        if os.path.exists(SPEC_SRC):
            shutil.copy2(SPEC_SRC, os.path.join(TMP, "specs", PK + ".json"))
        core.save_apis([PK])
        self.sleep = mock.patch.object(nara_app.time, "sleep", lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()

    def admin(self):
        c = Client()
        r = c.post("/nara/api/setup", {"username": "admin", "password": "admin1234"})
        self.assertTrue(r["json"]["ok"], r["json"])
        return c

    def user(self, admin_client, name="kim", pw="kimpass123"):
        r = admin_client.post("/nara/api/users/add", {"username": name, "password": pw})
        self.assertTrue(r["json"]["ok"], r["json"])
        c = Client()
        self.assertTrue(c.post("/nara/api/login", {"username": name, "password": pw})["json"]["ok"])
        return c


# ----------------------------------------------------------------------- 화면·라우팅
class TestRouting(Base):
    def test_pages_and_redirect(self):
        c = Client()
        r = c.get("/nara")
        self.assertEqual(r["status"], 301)
        self.assertIn(("Location", "/nara/"), r["headers"])
        for p in ("/nara/", "/nara/index.html", "/nara/login", "/nara/login.html"):
            r = c.get(p)
            self.assertEqual(r["status"], 200, p)
            self.assertIn("text/html", dict(r["headers"])["Content-Type"])
            self.assertIn("Content-Security-Policy", dict(r["headers"]))

    def test_healthz(self):
        r = Client().get("/nara/healthz")
        self.assertTrue(r["json"]["ok"])
        self.assertTrue(r["json"]["needSetup"])

    def test_secret_files_not_served(self):
        c = Client()
        write_key(FAKE_KEY)
        for p in ("/nara/data/key.txt", "/nara/data/users.json", "/nara/nara_app.py", "/nara/core.py",
                  "/nara/dev/serve.py", "/wsgi.py", "/data/visits.json", "/nara/../wsgi.py"):
            r = c.get(p)
            self.assertIn(r["status"], (404, 401), p)
            self.assertNotIn(FAKE_KEY.encode(), r["body"], p)

    def test_blog_api(self):
        r = Client().get("/api/health")
        self.assertTrue(r["json"]["ok"])


# ----------------------------------------------------------------------- 로그인·계정
class TestAuth(Base):
    def test_setup_only_once_and_only_internal(self):
        r = Client(ip="8.8.8.8").post("/nara/api/setup", {"username": "admin", "password": "admin1234"})
        self.assertEqual(r["status"], 403)
        self.admin()
        r = Client().post("/nara/api/setup", {"username": "x2", "password": "admin1234"})
        self.assertEqual(r["status"], 403)

    def test_password_rules(self):
        c = Client()
        for pw in ("short1", "12345678", "abcdefgh"):
            r = c.post("/nara/api/setup", {"username": "admin", "password": pw})
            self.assertFalse(r["json"]["ok"], pw)

    def test_login_required_and_csrf(self):
        self.admin()
        c = Client()
        r = c.get("/nara/api/me")
        self.assertEqual(r["status"], 401)
        self.assertTrue(r["json"]["login"])
        r = c.post("/nara/api/login", {"username": "admin", "password": "admin1234"}, csrf=False)
        self.assertEqual(r["status"], 403)

    def test_login_logout(self):
        self.admin()
        c = Client()
        self.assertEqual(c.post("/nara/api/login", {"username": "admin", "password": "nope12345"})["status"], 401)
        self.assertTrue(c.post("/nara/api/login", {"username": "admin", "password": "admin1234"})["json"]["ok"])
        self.assertEqual(c.get("/nara/api/me")["json"], {"user": "admin", "admin": True})
        c.post("/nara/api/logout")
        self.assertEqual(c.get("/nara/api/me")["status"], 401)

    def test_lockout_after_5_fails(self):
        self.admin()
        c = Client(ip="10.0.0.5")
        for _ in range(5):
            c.post("/nara/api/login", {"username": "admin", "password": "wrong12345"})
        r = c.post("/nara/api/login", {"username": "admin", "password": "admin1234"})
        self.assertEqual(r["status"], 429)
        # 다른 IP는 영향 없음
        self.assertTrue(Client(ip="10.0.0.6").post("/nara/api/login", {"username": "admin", "password": "admin1234"})["json"]["ok"])

    def test_forwarded_ip_used_behind_proxy(self):
        self.admin()
        c = Client()
        for _ in range(5):
            c.post("/nara/api/login", {"username": "admin", "password": "wrong12345"},
                   headers={"X-Forwarded-For": "203.0.113.9"})
        r = c.post("/nara/api/login", {"username": "admin", "password": "admin1234"})
        self.assertTrue(r["json"]["ok"], "역방향 프록시 뒤 실제 IP(203.0.113.9)만 잠겨야 함")

    def test_password_change_kicks_other_sessions(self):
        a = self.admin()
        other = Client()
        other.post("/nara/api/login", {"username": "admin", "password": "admin1234"})
        r = a.post("/nara/api/password", {"old": "admin1234", "new": "newpass999"})
        self.assertTrue(r["json"]["ok"])
        self.assertEqual(other.get("/nara/api/me")["status"], 401)
        self.assertEqual(a.get("/nara/api/me")["status"], 200)

    def test_user_management_admin_only(self):
        a = self.admin()
        u = self.user(a)
        for path in ("/nara/api/users/add", "/nara/api/key", "/nara/api/add", "/nara/api/remove"):
            self.assertEqual(u.post(path, {"username": "z", "password": "zzzz1234"})["status"], 403, path)
        self.assertEqual(u.get("/nara/api/users")["status"], 403)
        names = [x["name"] for x in a.get("/nara/api/users")["json"]["users"]]
        self.assertEqual(names, ["admin", "kim"])
        self.assertTrue(a.post("/nara/api/users/delete", {"username": "kim"})["json"]["ok"])
        self.assertEqual(u.get("/nara/api/me")["status"], 401)
        self.assertFalse(a.post("/nara/api/users/delete", {"username": "admin"})["json"]["ok"])


# ----------------------------------------------------------------------- 인증키·명세
class TestKeyAndSpecs(Base):
    def test_key_set_status_clear(self):
        a = self.admin()
        u = self.user(a)
        self.assertFalse(a.get("/nara/api/key-status")["json"]["hasKey"])
        self.assertFalse(a.post("/nara/api/key", {"key": "bad key!"})["json"]["ok"])
        self.assertTrue(a.post("/nara/api/key", {"key": FAKE_KEY})["json"]["ok"])
        st = a.get("/nara/api/key-status")["json"]
        self.assertEqual((st["hasKey"], st["length"]), (True, len(FAKE_KEY)))
        st = u.get("/nara/api/key-status")["json"]  # 일반 사용자에겐 출처·길이 숨김
        self.assertEqual((st["hasKey"], st["source"], st["length"]), (True, "", 0))
        self.assertTrue(a.post("/nara/api/key", {})["json"]["cleared"])
        self.assertFalse(a.get("/nara/api/key-status")["json"]["hasKey"])

    @unittest.skipUnless(os.path.exists(SPEC_SRC), "명세 캐시 없음")
    def test_specs_from_cache(self):
        a = self.admin()
        r = a.get("/nara/api/specs")["json"]
        self.assertEqual(r["errors"], [])
        spec = r["apis"][0]
        self.assertEqual(spec["pk"], PK)
        self.assertTrue(spec["base"].startswith("https://apis.data.go.kr"))
        self.assertTrue(any("PPSSrch" in o["id"] for o in spec["ops"]))
        self.assertIn("PPSSrch", spec["ops"][0]["id"], "PPSSrch 오퍼레이션이 먼저 와야 함")


# ----------------------------------------------------------------------- 조회
@unittest.skipUnless(os.path.exists(SPEC_SRC), "명세 캐시 없음")
class TestCall(Base):
    def setUp(self):
        super().setUp()
        write_key(FAKE_KEY)
        self.a = self.admin()

    def call(self, fake, **body):
        b = dict(pk=PK, op="getBidPblancListInfoServcPPSSrch", params={}, pageNo=1, numOfRows=10)
        b.update(body)
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            return self.a.post("/nara/api/call", b)["json"]

    def test_simple_call_and_usage(self):
        f = fake_api()
        r = self.call(f, params={"inqryDiv": "1", "bad-name": "x", "inqryBgnDt": "202611230000"})
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["items"]), 1)
        self.assertEqual(f.calls[0]["params"], {"inqryDiv": "1", "inqryBgnDt": "202611230000"}, "이상한 이름의 파라미터는 버림")
        u = self.a.get("/nara/api/usage")["json"]
        self.assertEqual((u["api"][PK], u["mine"], u["user"]["admin"]), (1, 1, 1))

    def test_keywords_merge_and_dedupe(self):
        same = {"bidNtceNo": "R1", "bidNtceNm": "정보화 유지보수"}
        f = fake_api({"정보화": [same, {"bidNtceNo": "R2", "bidNtceNm": "정보화"}], "유지보수": [same]})
        r = self.call(f, kwParam="bidNtceNm", keywords="정보화, 유지보수")
        self.assertEqual([c["params"]["bidNtceNm"] for c in f.calls], ["정보화", "유지보수"])
        self.assertEqual([x["bidNtceNo"] for x in r["items"]], ["R1", "R2"])
        self.assertEqual(r["items"][0]["_검색키워드"], "정보화")
        self.assertEqual(r["calls"], 2)

    def test_all_pages_stops_at_total_and_max(self):
        f = fake_api(total=25)
        r = self.call(f, allPages=True, numOfRows=10)
        self.assertEqual([c["page"] for c in f.calls], [1, 2, 3])
        f = fake_api(total=10 ** 6)
        self.call(f, allPages=True, numOfRows=1)
        self.assertEqual(len(f.calls), core.MAX_PAGES)

    def test_daily_limit(self):
        f = fake_api()
        with mock.patch.object(nara_app, "DAILY_LIMIT", 2):
            self.assertTrue(self.call(f)["ok"])
            self.assertTrue(self.call(f)["ok"])
            r = self.call(f)
        self.assertFalse(r["ok"])
        self.assertIn("한도", r["error"])
        self.assertEqual(len(f.calls), 2)

    def test_bad_inputs(self):
        f = fake_api()
        self.assertFalse(self.call(f, pk="99999999")["ok"])   # 목록에 없는 API
        self.assertFalse(self.call(f, op="../etc")["ok"])     # 이상한 오퍼레이션 이름
        self.assertEqual(f.calls, [])

    def test_no_key(self):
        os.remove(os.path.join(TMP, "key.txt"))
        r = self.call(fake_api())
        self.assertFalse(r["ok"])
        self.assertIn("인증키", r["error"])


# ----------------------------------------------------------------------- core 응답 해석
class TestAutomate(Base):
    def setUp(self):
        super().setUp()
        write_key(FAKE_KEY)
        self.dir = os.path.join(TMP, "bizone")
        os.makedirs(self.dir)
        self.p = mock.patch.object(nara_app.bizone, "FOLDER", self.dir)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8-sig") as f:
            f.write(text)

    def test_admin_only(self):
        a = self.admin()
        self.assertEqual(self.user(a).post("/nara/api/automate")["status"], 403)
        self.assertEqual(Client().post("/nara/api/automate")["status"], 401)

    def test_no_presets(self):
        self.assertFalse(self.admin().post("/nara/api/automate")["json"]["ok"])

    def fake_by_op(self, by_op):
        """오퍼레이션별 공고 목록을 돌려주는 가짜 data.go.kr"""
        calls = []

        def f(base, op, params, key, page, rows):
            calls.append({"op": op, "params": dict(params), "page": page})
            items = by_op.get(op, [])
            return {"ok": True, "url": "x", "status": 200, "resultCode": "00", "resultMsg": "OK",
                    "totalCount": len(items), "pageNo": page, "numOfRows": rows, "items": items}
        f.calls = calls
        return f

    def read_xlsx(self, path):
        import zipfile
        import re as _re
        with zipfile.ZipFile(path) as z:
            sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
            rels = z.read("xl/worksheets/_rels/sheet1.xml.rels").decode("utf-8") if \
                "xl/worksheets/_rels/sheet1.xml.rels" in z.namelist() else ""
            for n in ("[Content_Types].xml", "xl/workbook.xml", "xl/styles.xml"):
                z.read(n)
        rows = []
        for row in _re.findall(r"<row [^>]*>(.*?)</row>", sheet):
            rows.append([html.unescape(v) for v in _re.findall(r"<t[^>]*>(.*?)</t>|<v>(.*?)</v>", row) for v in v if v])
        return rows, rels

    def bids(self):
        return {
            "getBidPblancListInfoServcPPSSrch02": [
                {"bidNtceNo": "S1", "bidNtceOrd": "000", "bidNtceNm": "<정보화> 전략계획(ISP) 수립", "asignBdgtAmt": "300000000",
                 "bidClseDt": "2026-12-10 10:00", "bidNtceDtlUrl": "https://www.g2b.go.kr/x?a=1&b=2"},
                {"bidNtceNo": "S2", "bidNtceOrd": "000", "bidNtceNm": "청사 시설 유지 보수 및 청소 용역", "asignBdgtAmt": "50000000",
                 "bidClseDt": "2026-12-05 10:00"},
                {"bidNtceNo": "S3", "bidNtceOrd": "000", "bidNtceNm": "홈페이지 유지보수", "presmptPrce": "20000000",
                 "bidClseDt": "2026-12-07 10:00"},
                {"bidNtceNo": "S3", "bidNtceOrd": "000", "bidNtceNm": "홈페이지 유지보수", "presmptPrce": "20000000",
                 "bidClseDt": "2026-12-07 10:00"},  # 같은 공고 두 번 → 1건
            ],
            "getBidPblancListInfoThngPPSSrch02": [
                {"bidNtceNo": "T1", "bidNtceOrd": "000", "bidNtceNm": "서버 유지보수 부품 구매", "presmptPrce": "9000000"}],
        }

    def test_parse_presets(self):
        ps = nara_app.bizone.parse_presets(
            "bizone 정보화, 유지보수 ISMP -청소 !경비\n# 주석\n../bad 정보화\n"
            "회사: acme\n포함: *\n제외: 청소\n구분: 물품, 용역\n금액: 1억~10억\n"
            "회사: x1\n포함: a\n구분: 우주\n금액: 많이\n", "t.txt")
        self.assertEqual([p["company"] for p in ps], ["bizone", "../bad", "acme", "x1"])
        b, bad, acme, x1 = ps
        self.assertEqual((b["include"], b["exclude"], b["kinds"]), (["정보화", "유지보수", "ISMP"], ["청소", "경비"], ["용역"]))
        self.assertIn("error", bad)
        self.assertTrue(acme["all"])
        self.assertEqual((acme["kinds"], acme["amount"]), (["용역", "물품"], (10 ** 8, 10 ** 9)))
        self.assertNotIn("error", acme)
        self.assertIn("구분", x1["error"])
        self.assertIn("금액", x1["error"])
        self.assertEqual(nara_app.bizone.won("1억5000만"), 150000000)
        self.assertEqual(nara_app.bizone.parse_amount("~3억"), (None, 3 * 10 ** 8))

    def test_window(self):
        import datetime as dt
        w = nara_app.bizone.window
        now = dt.datetime(2026, 12, 7, 20, 0)
        self.assertEqual(w(now, None)[0], dt.datetime(2026, 12, 6, 20, 0))           # 처음: 24시간
        self.assertEqual(w(now, "202612042000")[0], dt.datetime(2026, 12, 4, 20, 0))  # 월요일: 금요일 20시부터
        self.assertEqual(w(now, "202611010000")[0], dt.datetime(2026, 11, 30, 20, 1))  # 최대 7일

    def test_run_collects_once_and_splits(self):
        import datetime as dt
        self.write("bizone.txt", "bizone 정보화, 유지보수, ISMP -청소\n../bad 정보화\n")
        self.write("acme.txt", "회사: acme\n포함: 유지보수\n구분: 전체\n금액: 1000만~\n")
        # 어제 파일 → backup 으로 가야 함
        os.makedirs(os.path.join(self.dir, "bizone"))
        for n in ("20261130_bid.csv", "20261130_bid.xlsx"):
            open(os.path.join(self.dir, "bizone", n), "w").close()
        fake = self.fake_by_op(self.bids())
        now = dt.datetime(2026, 12, 1, 20, 0)
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            nara_app._CTX.pk = PK
            r = nara_app.bizone.run(now=now, scheduled=True)
        self.assertTrue(r["ok"], r)
        # 업체 수와 상관없이 구분별 1번씩 (용역·물품·공사)
        self.assertEqual(sorted(c["op"] for c in fake.calls), sorted(nara_app.bizone.KINDS.values()))
        self.assertTrue(all("bidNtceNm" not in c["params"] for c in fake.calls))
        self.assertEqual(fake.calls[0]["params"]["inqryBgnDt"], "202611302000")
        self.assertEqual(r["kinds"], {"용역": 3, "물품": 1, "공사": 0})
        res = {x["company"]: x for x in r["results"]}
        self.assertIn("error", res["../bad"])
        self.assertEqual(res["bizone"]["count"], 2)                     # S1(정보화), S3(유지보수). S2 는 청소로 제외
        self.assertEqual(res["bizone"]["perKeyword"], {"정보화": 1, "유지보수": 1})
        self.assertEqual(res["acme"]["count"], 2)                       # S2·S3. T1(9백만)은 금액 미달로 제외
        rows, rels = self.read_xlsx(os.path.join(self.dir, "bizone", "20261201_bid.xlsx"))
        self.assertIn("공고번호", rows[1])
        self.assertEqual(rows[2][2], "S3")                              # 마감 빠른 순
        self.assertIn("<정보화> 전략계획(ISP) 수립", rows[3])
        self.assertIn("300000000", rows[3])
        self.assertIn("https://www.g2b.go.kr/x?a=1&amp;b=2", rels)
        # 지난 파일은 backup, 폴더엔 오늘 파일만
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "bizone"))), ["20261201_bid.xlsx", "backup"])
        self.assertEqual(len(os.listdir(os.path.join(self.dir, "bizone", "backup"))), 2)
        self.assertEqual(r["moved"], 2)
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "_all", "20261201_all.xlsx")))
        self.assertTrue(os.path.isfile(os.path.join(TMP, "bids", "20261201.json")))
        self.assertFalse(os.path.exists(os.path.join(TMP, "bad")))
        self.assertEqual(nara_app.bizone.load_state(), {"last": "202612012000", "start": "202611302000", "day": "20261201"})
        # 같은 날 다시 돌려도(수동) 오늘 파일의 시작 시각은 그대로
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            r2 = nara_app.bizone.run(now=dt.datetime(2026, 12, 1, 21, 0))
        self.assertEqual(r2["period"], ["202611302000", "202612012100"])

    def test_web_automate_and_download(self):
        self.write("bizone.txt", "bizone 정보화\n")
        a = self.admin()
        with mock.patch.object(nara_app, "_orig_call_api", self.fake_by_op(self.bids())):
            r = a.post("/nara/api/automate")["json"]
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["results"][0]["count"], 1)
        self.assertEqual(self.admin_usage()["api"][PK], 1)              # 용역만 필요 → 1번
        self.assertEqual(nara_app.bizone.load_state(), {})              # 수동 실행은 상태 기록 안 함
        lst = a.get("/nara/api/automate/files")["json"]
        self.assertEqual([c["company"] for c in lst["companies"]], ["_all", "bizone"])
        name = lst["companies"][1]["files"][0]["name"]
        d = a.get("/nara/api/automate/file?c=bizone&f=" + name)
        self.assertEqual(d["status"], 200)
        self.assertTrue(d["body"].startswith(b"PK"))
        self.assertIn("attachment", dict(d["headers"])["Content-Disposition"])
        for bad in ("c=..&f=" + name, "c=bizone&f=../x.xlsx", "c=bizone&f=bizone.txt"):
            self.assertEqual(a.get("/nara/api/automate/file?" + bad)["status"], 404, bad)
        self.assertEqual(self.user(a).get("/nara/api/automate/files")["status"], 403)
        # 블로그 정적 서빙으로는 bizone 폴더 접근 불가
        with mock.patch.object(wsgi, "BASE_DIR", TMP):
            self.assertEqual(Client().get("/bizone/bizone.txt")["status"], 404)

    def test_cli_scheduler(self):
        self.write("bizone.txt", "bizone 정보화\n")
        fake = self.fake_by_op(self.bids())
        with mock.patch.object(nara_app, "_orig_call_api", fake), mock.patch("builtins.print"):
            code = nara_app.bizone.main([])
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)
        u = nara_app.jread(nara_app.USAGE, {})[nara_app.today()]
        self.assertEqual(u["user"], {"scheduler": 1})
        with open(os.path.join(TMP, "automate.log"), encoding="utf-8") as f:
            line = json.loads(f.read().splitlines()[-1])
        self.assertTrue(line["ok"])
        self.assertEqual(line["results"][0]["count"], 1)
        self.assertIn("last", nara_app.bizone.load_state())
        os.remove(os.path.join(self.dir, "bizone.txt"))
        with mock.patch("builtins.print"):
            self.assertEqual(nara_app.bizone.main([]), 1)  # 검색조건 없음 → 실패 코드


    def admin_usage(self):
        with open(nara_app.USAGE, encoding="utf-8") as f:
            return json.load(f)[nara_app.today()]


class TestParse(unittest.TestCase):
    def test_normal(self):
        raw = json.dumps({"response": {"header": {"resultCode": "00", "resultMsg": "OK"},
                                       "body": {"items": [{"a": 1}], "totalCount": 1, "pageNo": 1, "numOfRows": 10}}})
        r = core.parse_response(200, raw, "u")
        self.assertTrue(r["ok"])
        self.assertEqual(r["items"], [{"a": 1}])

    def test_single_item_dict_and_no_data(self):
        raw = json.dumps({"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": {"a": 1}}, "totalCount": 1}}})
        self.assertEqual(core.parse_response(200, raw, "u")["items"], [{"a": 1}])
        raw = json.dumps({"response": {"header": {"resultCode": "03", "resultMsg": "NO_DATA"}, "body": {"items": ""}}})
        r = core.parse_response(200, raw, "u")
        self.assertTrue(r["ok"])
        self.assertEqual(r["items"], [])

    def test_gateway_xml_error(self):
        raw = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
               "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg><returnReasonCode>30</returnReasonCode>"
               "</cmmMsgHeader></OpenAPI_ServiceResponse>")
        r = core.parse_response(200, raw, "u")
        self.assertFalse(r["ok"])
        self.assertIn("SERVICE_KEY_IS_NOT_REGISTERED_ERROR", r["error"])
        self.assertIn("인증키", r["hint"])

    def test_range_error_hint(self):
        raw = json.dumps({"nkoneps.com.response.ResponseError": {"header": {"resultCode": "07", "resultMsg": "입력범위값 초과 에러"}}}, ensure_ascii=False)
        r = core.parse_response(200, raw, "u")
        self.assertFalse(r["ok"])
        self.assertIn("[07]", r["error"])
        self.assertIn("기간", r["hint"])

    def test_mask(self):
        k = "ab+c/d=="
        self.assertEqual(core.mask("x %s y %s" % (k, "ab%2Bc%2Fd%3D%3D"), k), "x **** y ****")


if __name__ == "__main__":
    unittest.main()
