# -*- coding: utf-8 -*-
"""
나라장터 조회기 자동 테스트 — 인터넷·인증키 없이 돈다 (data.go.kr 호출은 가짜로 바꿔 끼움)

  실행: dev\test.ps1      (또는 python -m unittest discover -s dev\tests -v)

blog/wsgi.py → nara_app.handle() 를 실제 WSGI 요청처럼 불러서 확인한다.
매 테스트마다 임시 폴더를 데이터 폴더로 쓰므로 운영·개발 데이터에 영향 없음.
"""
import datetime
import html
import io
import json
import os
import re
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
os.environ["NARA_SITE"] = os.path.join(TMP, "_site")  # 주간 글 홈페이지 페이지 (실제 web/home/weekly 안 건드림)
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
        for p in ("/nara/", "/nara/index.html"):          # 로그인 안 한 방문자 → 홈페이지 (2026-12-08)
            r = c.get(p)
            self.assertEqual((r["status"], dict(r["headers"])["Location"]), (302, nara_app.HOME_URL), p)
        for p in ("/nara/login", "/nara/login.html"):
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
class TestD2bLink(Base):
    """국방전자조달 원문 = 그 공고 한 건만 걸러진 업무별 목록 (2026-12-07)"""

    def test_links(self):
        import others
        row = {"orntCode": "HDQ", "pblancSeCode": "A", "pblancNo": "HDQ0072", "pblancOdr": "1", "dcsNo": "51276",
               "demandYear": "2026", "busiDivs": "물품", "bidNm": "식자재", "pblancDate": "20261127"}
        u = others.dapa_bid(dict(row))["bidNtceDtlUrl"]
        self.assertTrue(u.startswith(others.DAPA_LIST["물품"] + "&"))
        for part in ("search_numb=HDQ0072", "numb_divs=1", "date_divs=0", "date_from=20261127", "date_to=20261127"):
            self.assertIn(part, u)
        f = others.dapa_bid({"pblancNo": "HDG0084", "pblancDate": "20261127", "busiDivs": "공사", "cntrwkNm": "방호벽", "cntrwkNo": "2026-19772"})
        self.assertTrue(f["bidNtceDtlUrl"].startswith(others.DAPA_LIST["공사"] + "&"))
        self.assertEqual(others.dapa_bid(dict(row, pblancDate=""))["bidNtceDtlUrl"], others.DAPA_LIST["물품"])   # 값이 모자라면 목록만
        self.assertEqual(others.dapa_bid(dict(row, pblancNo="a&b"))["bidNtceDtlUrl"], others.DAPA_LIST["물품"])

    def test_app_detail_query(self):
        """앱 안 화면용 상세값 — 물품·용역은 판단번호·요구년도, 공사는 공사번호·공고년도 (2026-12-07)"""
        import others
        row = {"orntCode": "HDQ", "pblancSeCode": "A", "pblancNo": "HDQ0072", "pblancOdr": "01", "dcsNo": "51276",
               "demandYear": "2026", "busiDivs": "물품", "bidNm": "식자재", "pblancDate": "20261127"}
        self.assertEqual(others.dapa_bid(dict(row))["_d2b"], "k=p&c=HDQ&s=A&n=HDQ0072&o=1&d=51276&y=2026")
        f = others.dapa_bid({"orntCode": "HDG", "pblancSeCode": "B", "pblancNo": "HDG0084", "pblancOdr": "0", "pblancYear": "2026",
                             "cntrwkNo": "2026-19772", "busiDivs": "공사", "cntrwkNm": "방호벽"})
        self.assertEqual(f["_d2b"], "k=e&c=HDG&s=B&n=HDG0084&o=0&d=2026-19772&y=2026")
        self.assertEqual(others.dapa_bid(dict(row, dcsNo=""))["_d2b"], "")          # 모자라면 빈 값 → 앱은 걸러진 목록
        self.assertEqual(others.dapa_bid(dict(row, orntCode="a&b"))["_d2b"], "")

    def test_old_links_fixed(self):
        """예전에 모은 방위사업청 공고(업무별 목록 주소)도 앱 사본·수집 정보 조회에서 걸러진 목록으로"""
        import others, bizone
        old = {"_출처": "방위사업청", "_구분": "용역", "_원번호": "LKQ0031-1", "bidNtceDt": "2026-11-27 00:00:00",
               "bidNtceDtlUrl": others.DAPA_LIST["용역"]}
        self.assertIn("search_numb=LKQ0031", others.fix_d2b_url(old)["bidNtceDtlUrl"])
        self.assertIn("date_from=20261127", others.fix_d2b_url(old)["bidNtceDtlUrl"])
        g2b = {"bidNtceDtlUrl": "https://www.g2b.go.kr/x"}
        self.assertIs(others.fix_d2b_url(g2b), g2b)
        self.assertIn("search_numb=LKQ0031", bizone.fix_url(others.DAPA_LIST["용역"], "D2B2026LKQ0031", "2026-11-27 09:00"))
        self.assertEqual(bizone.fix_url(others.DAPA_LIST["용역"]), others.DAPA_LIST["용역"])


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

    PRE = "15129437"

    def use_pre(self):
        src = os.path.join(NARA, "data", "specs", self.PRE + ".json")
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(TMP, "specs", self.PRE + ".json"))
        core.save_apis([PK, self.PRE])

    def members(self, recs):
        # 요금제를 안 적은 회원은 월간으로 (무료 요금제 제한은 test_free_plan_limits 에서 따로 시험)
        recs = [r if "plan" in r or "joined" in r else dict(r, plan="월간") for r in recs]
        nara_app.bizone._save_members(self.dir, recs)              # 회원 DB 에 그대로 (예전엔 members.xlsx 에 씀)

    def fake_by_op(self, by_op):
        """오퍼레이션별 목록을 돌려주는 가짜 data.go.kr"""
        calls = []

        def f(base, op, params, key, page, rows):
            calls.append({"op": op, "params": dict(params), "page": page, "pk": getattr(nara_app._CTX, "pk", "?")})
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
            "getPublicPrcureThngInfoServcPPSSrch": [
                {"bfSpecRgstNo": "P1", "prdctClsfcNoNm": "차세대 정보화 시스템 구축", "asignBdgtAmt": "900000000",
                 "opninRgstClseDt": "2026-12-08 18:00", "specDocFileUrl1": "https://www.g2b.go.kr/spec?id=1"},
                {"bfSpecRgstNo": "P2", "prdctClsfcNoNm": "청소 용역", "asignBdgtAmt": "10000000"}],
        }

    def test_no_members(self):
        r = self.admin().post("/nara/api/automate")["json"]
        self.assertFalse(r["ok"])
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "bizone.db")))      # 빈 회원 DB 를 만들어 줌
        self.assertFalse(os.path.isfile(os.path.join(self.dir, "members.xlsx")))  # 엑셀은 원본이 아님

    def test_members_codes_and_legacy_migration(self):
        b = nara_app.bizone
        self.write("bizone.txt", "bizone 정보화, 유지보수 -청소\n회사: 가나다상사\n포함: 공사\n구분: 공사\n")
        ms, warns = b.load_members(self.dir)                 # DB·members.xlsx 없음 → txt 조건을 DB 로 옮기고 코드 발급
        self.assertEqual(warns, [])
        self.assertEqual([(m["code"], m["name"]) for m in ms], [("000001", "bizone"), ("000002", "가나다상사")])
        self.assertEqual((ms[0]["include"], ms[0]["exclude"]), (["정보화", "유지보수"], ["청소"]))
        rows = b.read_xlsx(b.file_path("", "members.xlsx", folder=self.dir))   # 관리자 내려받기 = DB 에서 새로 만든 엑셀
        self.assertEqual(rows[0], ["회원코드", "입력일자", "사업명", "사업자번호", "이름", "연락처", "이메일", "요금제", "이용종료일", "갱신일자", "포함", "제외",
                                   "구분", "금액", "사전규격", "사용", "해지여부", "해지일자", "메모"])
        self.assertEqual([r[0] for r in rows[1:]], ["000001", "000002"])      # 코드가 채워짐
        # 새 줄 추가(코드 비움) + 기존 업체 이름 같은 줄 → 기존 코드 재사용, 새 업체는 다음 번호
        self.members([{"code": "000001", "name": "bizone", "include": "정보화"},
                      {"name": "새회사", "include": "*", "kinds": "전체", "amount": "1억~", "pre": "N"},
                      {"name": "가나다상사", "include": "공사", "active": "N"},
                      {"code": "12", "name": "코드잘못", "include": "x"},
                      {"name": "오류", "include": "", "kinds": "우주"}])
        ms, _ = b.load_members(self.dir)
        got = {m["name"]: m for m in ms}
        self.assertEqual(got["새회사"]["code"], "000013")      # 12 → 000012 등록됐으므로 다음은 13
        self.assertEqual(got["코드잘못"]["code"], "000012")
        self.assertEqual(got["가나다상사"]["code"], "000002")
        self.assertFalse(got["가나다상사"]["active"])
        self.assertTrue(got["새회사"]["all"] and not got["새회사"]["pre"])
        self.assertEqual(got["새회사"]["kinds"], ["용역", "물품", "공사"])
        self.assertIn("구분", got["오류"]["error"])
        self.assertIn("포함", got["오류"]["error"])
        self.assertEqual(b.member_names()["000002"], "가나다상사")

    def test_read_foreign_xlsx(self):
        """엑셀이 저장한 형식(공유 문자열·숫자 코드) 읽기"""
        import zipfile
        p = os.path.join(self.dir, "members.xlsx")
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/workbook.xml", '<workbook %s xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                       '<sheets><sheet name="a" sheetId="1" r:id="rId1"/></sheets></workbook>' % ns)
            z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="x" Target="worksheets/sheet9.xml"/></Relationships>')
            z.writestr("xl/sharedStrings.xml", '<sst %s><si><t>회원코드</t></si><si><t>업체명</t></si><si><t>포함</t></si>'
                       '<si><r><t>에이</t></r><r><t>비</t></r></si><si><t>정보화, ISP</t></si></sst>' % ns)
            z.writestr("xl/worksheets/sheet9.xml", '<worksheet %s><sheetData>'
                       '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>'
                       '<row r="2"><c r="A2"><v>7</v></c><c r="B2" t="s"><v>3</v></c><c r="D2"><v>1</v></c><c r="C2" t="s"><v>4</v></c></row>'
                       '</sheetData></worksheet>' % ns)
        ms, _ = nara_app.bizone.load_members(self.dir)
        self.assertEqual((ms[0]["code"], ms[0]["name"], ms[0]["include"]), ("000007", "에이비", ["정보화", "ISP"]))

    def test_parse_amount_and_window(self):
        import datetime as dt
        b = nara_app.bizone
        self.assertEqual(b.won("1억5000만"), 150000000)
        self.assertEqual(b.parse_amount("~3억"), (None, 3 * 10 ** 8))
        now = dt.datetime(2026, 12, 7, 20, 0)
        self.assertEqual(b.window(now, None)[0], dt.datetime(2026, 12, 6, 20, 0))           # 처음: 24시간
        self.assertEqual(b.window(now, "202612042000")[0], dt.datetime(2026, 12, 4, 20, 0))  # 월요일: 금요일 20시부터
        self.assertEqual(b.window(now, "202611010000")[0], dt.datetime(2026, 11, 30, 20, 1))  # 최대 7일

    def test_run_bids_and_prespec(self):
        import datetime as dt
        self.use_pre()
        self.members([{"name": "bizone", "include": "정보화, 유지보수, ISMP -청소"},
                      {"name": "에이크미", "include": "유지보수", "kinds": "전체", "amount": "1000만~", "pre": "N"},
                      {"name": "", "include": "x"},          # 업체명 없음 → 오류
                      {"name": "쉬는곳", "include": "x", "active": "N"}])
        os.makedirs(os.path.join(self.dir, "000001"))
        for n in ("20261130_000001.xlsx", "20261130_000001_pre.xlsx"):   # 어제 파일 → backup
            open(os.path.join(self.dir, "000001", n), "w").close()
        fake = self.fake_by_op(self.bids())
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            nara_app._CTX.user = "t"
            r = nara_app.bizone.run(now=dt.datetime(2026, 12, 1, 20, 0), scheduled=True, apis=core.load_apis())
        self.assertTrue(r["ok"], r)
        b = nara_app.bizone
        # 회원 수와 상관없이 구분별 1번씩. 사전규격은 사전규격 원하는 회원의 구분(용역)만
        self.assertEqual(sorted(c["op"] for c in fake.calls), sorted(list(b.KINDS.values()) + [b.PRE_KINDS["용역"]]))
        self.assertEqual({c["op"]: c["pk"] for c in fake.calls}[b.PRE_KINDS["용역"]], self.PRE)  # 사용량은 사전규격 API로
        self.assertTrue(all("bidNtceNm" not in c["params"] for c in fake.calls))
        self.assertEqual((r["kinds"], r["preKinds"]), ({"용역": 3, "물품": 1, "공사": 0}, {"용역": 2}))
        res = {x["name"]: x for x in r["results"]}
        self.assertEqual(len(r["results"]), 3)                      # 사용=N 은 빠짐
        self.assertIn("업체명", res[""]["error"])
        bz, ac = res["bizone"], res["에이크미"]
        self.assertEqual((bz["code"], ac["code"]), ("000001", "000002"))
        self.assertEqual((bz["bid"]["count"], bz["bid"]["perKeyword"]), (2, {"정보화": 1, "유지보수": 1}))
        self.assertEqual((bz["pre"]["count"], bz["pre"]["file"]), (1, "20261201_000001_pre.xlsx"))   # P1. P2 는 청소로 제외
        self.assertEqual(ac["bid"]["count"], 2)                     # S2·S3. T1(9백만) 금액 미달
        self.assertNotIn("pre", ac)                                 # 사전규격 N
        rows, rels = self.read_xlsx(os.path.join(self.dir, "000001", "20261201_000001.xlsx"))
        self.assertIn("공고번호", rows[1])
        self.assertEqual(rows[2][3], "S3")                          # 마감 빠른 순 (출처 칸 뒤)
        self.assertEqual(rows[2][1], "나라장터")
        self.assertIn("<정보화> 전략계획(ISP) 수립", rows[3])
        self.assertIn("https://www.g2b.go.kr/x?a=1&amp;b=2", rels)
        prow, prels = self.read_xlsx(os.path.join(self.dir, "000001", "20261201_000001_pre.xlsx"))
        self.assertIn("사전규격등록번호", prow[1])                  # 사전규격은 다른 열 구성
        self.assertIn("차세대 정보화 시스템 구축", prow[2])
        self.assertIn("spec?id=1", prels)
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "000001"))),
                         ["20261201_000001.xlsx", "20261201_000001_mail.xlsx", "20261201_000001_pre.xlsx", "backup"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "_all"))), ["20261201_all.xlsx", "20261201_pre_all.xlsx"])
        self.assertTrue(os.path.isfile(os.path.join(TMP, "prespec", "20261201.json")))
        self.assertEqual(r["moved"], 2)
        self.assertEqual(nara_app.bizone.load_state(), {"last": "202612012000", "start": "202611302000", "day": "20261201"})
        with mock.patch.object(nara_app, "_orig_call_api", fake):    # 같은 날 다시 돌려도 시작 시각 유지
            r2 = nara_app.bizone.run(now=dt.datetime(2026, 12, 1, 21, 0))
        self.assertEqual(r2["period"], ["202611302000", "202612012100"])

    def test_run_award_and_backup_before_save(self):
        """낙찰정보도 같은 기간(개찰일시 기준)으로 받아 _award 파일, 저장 전 전날 파일 3종 모두 backup → 오늘 파일만"""
        import datetime as dt
        b = nara_app.bizone
        self.use_pre()
        core.save_apis([PK, self.PRE, b.AWARD_PK])
        self.members([{"name": "bizone", "include": "정보화, 유지보수", "amount": "1000만~"},
                      {"name": "사전안봄", "include": "유지보수", "pre": "N"}])
        by_op = self.bids()
        by_op[b.AWARD_KINDS["용역"]] = [
            {"bidNtceNo": "A1", "bidNtceOrd": "000", "bidClsfcNo": "0", "rbidNo": "0", "bidNtceNm": "정보시스템 유지보수",
             "bidwinnrNm": "가나(주)", "sucsfbidAmt": "45000000", "sucsfbidRate": "87.745", "rlOpengDt": "2026-12-01 11:00:00"},
            {"bidNtceNo": "A1", "bidNtceOrd": "000", "bidClsfcNo": "0", "rbidNo": "0", "bidNtceNm": "정보시스템 유지보수"},  # 중복
            {"bidNtceNo": "A2", "bidNtceOrd": "000", "bidClsfcNo": "0", "rbidNo": "0", "bidNtceNm": "소규모 유지보수",
             "sucsfbidAmt": "5000000", "rlOpengDt": "2026-12-01 10:00:00"},                            # 금액 미달(1000만~)
            {"bidNtceNo": "A3", "bidNtceOrd": "000", "bidClsfcNo": "0", "rbidNo": "0", "bidNtceNm": "청사 경비 용역",
             "sucsfbidAmt": "90000000", "rlOpengDt": "2026-12-01 09:00:00"}]
        for code, names in (("000001", ["20261130_000001.xlsx", "20261130_000001_pre.xlsx", "20261130_000001_award.xlsx"]),
                            ("_all", ["20261130_all.xlsx", "20261130_pre_all.xlsx", "20261130_award_all.xlsx"])):
            os.makedirs(os.path.join(self.dir, code))
            for n in names:
                open(os.path.join(self.dir, code, n), "w").close()
        fake = self.fake_by_op(by_op)
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            nara_app._CTX.user = "t"
            r = b.run(now=dt.datetime(2026, 12, 1, 20, 0), apis=core.load_apis())
        self.assertTrue(r["ok"], r)
        award_calls = [c for c in fake.calls if c["op"] in b.AWARD_KINDS.values()]
        self.assertEqual(len(award_calls), 1)                                          # 회원 구분(용역)만
        self.assertEqual(award_calls[0]["params"]["inqryDiv"], "2")                    # 개찰일시 기준
        self.assertEqual((award_calls[0]["params"]["inqryBgnDt"], award_calls[0]["pk"]), ("202611302000", b.AWARD_PK))
        self.assertEqual(r["awardKinds"], {"용역": 3})
        res = {x["name"]: x for x in r["results"]}
        self.assertEqual((res["bizone"]["award"]["file"], res["bizone"]["award"]["count"]), ("20261201_000001_award.xlsx", 1))
        self.assertEqual(res["사전안봄"]["award"]["count"], 2)                           # A1, A2 (금액 조건 없음)
        self.assertNotIn("pre", res["사전안봄"])
        rows, _ = self.read_xlsx(os.path.join(self.dir, "000001", "20261201_000001_award.xlsx"))
        self.assertIn("낙찰업체", rows[1])
        self.assertIn("가나(주)", rows[2])
        # 폴더마다 오늘 파일만, 전날 파일 3종은 backup
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "000001"))),
                         ["20261201_000001.xlsx", "20261201_000001_award.xlsx", "20261201_000001_mail.xlsx", "20261201_000001_pre.xlsx", "backup"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "000001", "backup"))),
                         ["20261130_000001.xlsx", "20261130_000001_award.xlsx", "20261130_000001_pre.xlsx"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "_all"))),
                         ["20261201_all.xlsx", "20261201_award_all.xlsx", "20261201_pre_all.xlsx", "backup"])
        self.assertEqual(len(os.listdir(os.path.join(self.dir, "_all", "backup"))), 3)
        self.assertEqual(r["moved"], 6)
        self.assertTrue(os.path.isfile(os.path.join(TMP, "award", "20261201.json")))

    def test_award_failure_does_not_block_bids(self):
        import datetime as dt
        b = nara_app.bizone
        self.members([{"name": "bizone", "include": "정보화"}])
        fake = self.fake_by_op(self.bids())

        def f(base, op, params, key, page, rows):
            if op in b.AWARD_KINDS.values():
                return {"ok": False, "error": "07 입력범위값 초과 에러"}
            return fake(base, op, params, key, page, rows)
        with mock.patch.object(nara_app, "_orig_call_api", f):
            r = b.run(now=dt.datetime(2026, 12, 1, 20, 0), apis=[PK, b.AWARD_PK])
        self.assertTrue(r["ok"], r)
        self.assertTrue(any("낙찰정보 수집 실패" in w for w in r["warnings"]))
        self.assertNotIn("award", r["results"][0])
        self.assertIn("bid", r["results"][0])

    def test_lh_dapa_awards(self):
        """LH 개찰 1순위(심사 전)·방위사업청 낙찰/1순위 → 낙찰정보 칸, 넣은 결과는 다시 안 부름 (2026-12-07 실제 응답 모양)"""
        import datetime as dt
        o = nara_app.bizone.others
        lh = [{"bidNum": "2604263", "bidDegree": "00", "cstrtnJobGbNm": "시설공사", "bidnmKor": "아파트 정보화 공사", "openDtm": "2026/12/04 11:00",
               "designPrc": "180000000", "expectPrc": "177679000", "taxregno": "1", "tndrVndrNm": "하한미만(주)", "decTndrAmt": "158729450",
               "invtgtRate": "88.111", "vndrSccfBidStatusNm": "낙찰하한율미만"},
              {"bidNum": "2604263", "bidDegree": "00", "cstrtnJobGbNm": "시설공사", "bidnmKor": "아파트 정보화 공사", "openDtm": "2026/12/04 11:00",
               "taxregno": "123-45-67890", "tndrVndrNm": "일순위건설", "decTndrAmt": "160000000", "invtgtRate": "90.05", "vndrSccfBidStatusNm": "미심사"},
              {"bidNum": "2604263", "bidDegree": "00", "cstrtnJobGbNm": "시설공사", "bidnmKor": "아파트 정보화 공사", "openDtm": "2026/12/04 11:00",
               "taxregno": "3", "tndrVndrNm": "이순위", "decTndrAmt": "161000000", "invtgtRate": "90.6", "vndrSccfBidStatusNm": "미심사"},
              {"bidNum": "2604310", "bidDegree": "00", "cstrtnJobGbNm": "시설공사", "bidnmKor": "정보화 전부 하한 미만", "openDtm": "2026/12/04 11:00",
               "tndrVndrNm": "x", "decTndrAmt": "1", "vndrSccfBidStatusNm": "낙찰하한율미만"}]
        a = o.lh_awards(lh)
        self.assertEqual(len(a), 1)
        x = a[0]
        self.assertEqual((x["bidNtceNo"], x["bidwinnrNm"], x["bidwinnrBizno"], x["sucsfbidAmt"], x["prtcptCnum"], x["rlOpengDt"], x["_구분"]),
                         ("LH2604263", "일순위건설" + o.RANK1, "1234567890", "160000000", "3", "2026-12-04 11:00:00", "공사"))
        dom = [{"bidNm": "26-정보화 설계용역", "bidResult": "낙찰", "dcsNo": "41553", "demandYear": "2026", "iemNo": "***", "opengDate": "20261204",
                "opengDt": "202612041030", "ornt": "수도군단", "orntCode": "LPN", "pblancNo": "LPN0023", "pblancOdr": "1"},
               {"bidNm": "26-정보화 싱크대 제조", "bidResult": "순위확정", "dcsNo": "50819", "demandYear": "2026", "iemNo": "***", "opengDate": "20261204",
                "opengDt": "202612041100", "ornt": "공군", "orntCode": "HDG", "pblancNo": "HDG0030", "pblancOdr": "1"},
               {"bidNm": "26-정보화 유찰", "bidResult": "유찰", "pblancNo": "X1", "demandYear": "2026"}]
        firms = {"41553": [{"bidnRank": "", "bidnRate": "91.128", "bidxNote": "낙찰", "bidnRslt": "Y", "bznsRgnb": "3048106749",
                            "mfkrName": "주식회사 경우크린텍", "rptrKore": "심상조", "tbidAmnt": "55000000"}, {"bidxNote": "", "mfkrName": "2등"}],
                 "50819": [{"bidnRank": "01", "bidnRate": "90.011", "bidxNote": "1순위", "bznsRgnb": "5048173931", "mfkrName": "주식회사 디아이티",
                            "rptrKore": "김동락", "tbidAmnt": "648149000"}]}
        calls = []

        def oc(pk, op, params):
            calls.append(op)
            if op == o.LH_AWARD_OP:
                return lh
            if op == o.DAPA_AWARD_OPS["domestic"][0]:
                return dom
            if op == o.DAPA_AWARD_OPS["domestic"][1]:
                return firms[params["dcsNo"]]
            return []
        apis = [o.LH_AWARD_PK, o.DAPA_AWARD_PK]
        day = dt.datetime(2026, 12, 4, 20, 0)
        with mock.patch.object(o, "_call", oc):
            aw, cnt, w = o.collect_awards(day, day, ["용역", "물품", "공사"], apis, TMP, nara_app.jread, nara_app.jwrite, now=day)
            self.assertEqual((cnt, w), ({"LH 개찰결과": 1, "방위사업청 입찰결과": 2}, []))
            got = {it["bidNtceNo"]: it for it in aw}
            self.assertEqual((got["D2B2026LPN0023"]["bidwinnrNm"], got["D2B2026LPN0023"]["_구분"], got["D2B2026LPN0023"]["sucsfbidRate"]),
                             ("주식회사 경우크린텍", "용역", "91.128"))                     # 확정 낙찰은 표시 없이
            self.assertEqual((got["D2B2026HDG0030"]["bidwinnrNm"], got["D2B2026HDG0030"]["_구분"]), ("주식회사 디아이티" + o.RANK1, "물품"))
            self.assertIn(o.DAPA_AWARD_OPS["facility"][0], calls)                         # 공사도 원함 → 시설공사 목록도 부름(빈 응답)
            # 다음 날: 같은 결과는 업체 목록을 다시 부르지 않고, 원본에도 다시 안 넣음
            calls.clear()
            nxt = day + dt.timedelta(days=1)
            aw, cnt, w = o.collect_awards(day, nxt, ["용역", "물품"], apis, TMP, nara_app.jread, nara_app.jwrite, now=nxt)
            self.assertEqual((aw, cnt), ([], {}))
            self.assertNotIn(o.DAPA_AWARD_OPS["domestic"][1], calls)
            # 1순위였던 공고가 낙찰로 바뀌면 그때 한 번 더 (확정 낙찰자)
            dom[1]["bidResult"] = "낙찰"
            firms["50819"][0]["bidxNote"] = "낙찰"
            aw, cnt, w = o.collect_awards(day, nxt, ["물품"], apis, TMP, nara_app.jread, nara_app.jwrite, now=nxt)
            self.assertEqual([(x["bidNtceNo"], x["bidwinnrNm"]) for x in aw], [("D2B2026HDG0030", "주식회사 디아이티")])

    def test_dapa_awards_call_budget(self):
        """방사청 입찰결과 호출 줄이기 (2026-12-07 하루 한도 초과): 같은 날 업체 목록 다시 안 부름·정해진 시각만·오늘·어제만"""
        import datetime as dt
        o = nara_app.bizone.others
        dom = [{"bidNm": "26-정보화 설계용역", "bidResult": "낙찰", "dcsNo": "1", "demandYear": "2026", "opengDate": "20261207",
                "ornt": "수도군단", "orntCode": "LPN", "pblancNo": "LPN0001", "pblancOdr": "1"},
               {"bidNm": "26-낙찰자 없는 용역", "bidResult": "순위확정", "dcsNo": "2", "demandYear": "2026", "opengDate": "20261207",
                "ornt": "공군", "orntCode": "HDG", "pblancNo": "HDG0002", "pblancOdr": "1"}]
        firms = {"1": [{"bidxNote": "낙찰", "mfkrName": "확정업체", "tbidAmnt": "1000"}], "2": [{"bidnRank": "", "mfkrName": "순위없음"}]}
        calls = []

        def oc(pk, op, params):
            calls.append((op, params))
            if op == o.DAPA_AWARD_OPS["domestic"][0]:
                return dom
            if op == o.DAPA_AWARD_OPS["domestic"][1]:
                return firms[params["dcsNo"]]
            return []
        apis = [o.DAPA_AWARD_PK]
        start = dt.datetime(2026, 12, 4, 20, 0)                       # 월요일: 지난 저녁 실행이 금요일
        run = lambda h, record=True: o.collect_awards(start, dt.datetime(2026, 12, 7, h, 0), ["용역"], apis, TMP,
                                                      nara_app.jread, nara_app.jwrite, now=dt.datetime(2026, 12, 7, h, 0), record=record)
        firm_calls = lambda: [c for c in calls if c[0] == o.DAPA_AWARD_OPS["domestic"][1]]
        with mock.patch.object(o, "_call", oc):
            aw, cnt, w = run(9)
            self.assertEqual(([x["bidwinnrNm"] for x in aw], w), (["확정업체"], []))
            self.assertEqual(len(firm_calls()), 2)                    # 결과 2건 → 업체 목록 2번 (낙찰자 없는 것도)
            self.assertEqual(calls[0][1]["opengDateBegin"], "20261206")  # 금요일부터가 아니라 어제부터
            calls.clear()
            aw, cnt, w = run(10)                                      # 정해진 시각 아님 → 아예 안 부름, 오늘 결과는 그대로
            self.assertEqual((calls, [x["bidwinnrNm"] for x in aw]), ([], ["확정업체"]))
            aw, cnt, w = run(12)                                      # 다시 부르는 시각: 목록만, 업체 목록은 안 부름
            self.assertEqual((len(calls), firm_calls(), [x["bidwinnrNm"] for x in aw]), (1, [], ["확정업체"]))
            calls.clear()
            run(11, record=False)                                     # 관리자 미리 돌려보기는 시각 상관없이 (캐시는 씀)
            self.assertEqual((len(calls), firm_calls()), (1, []))

    def test_backfill_fills_only_missing_past_days(self):
        """지난 공고 보충: 원본 없는 날만 최근부터 days 일씩, 있는 날은 그대로 (2026-12-07)"""
        import datetime as dt
        b = nara_app.bizone
        b._save_raw("bids", "20261203", [{"bidNtceNo": "KEEP"}], {"period": ["x", "y"]})
        with mock.patch.object(nara_app, "_orig_call_api", self.fake_by_op(self.bids())):
            r = b.backfill(now=dt.datetime(2026, 12, 6, 21, 0), apis=[PK, b.PRE_PK], days=2, floor="20261201")
        self.assertEqual((r["days"], r["left"], r.get("error")), (["20261204", "20261202"], 1, None))
        self.assertEqual(b.read_raw("bids", "20261203")["items"], [{"bidNtceNo": "KEEP"}])        # 있던 날은 안 건드림
        got = b.read_raw("bids", "20261204")
        self.assertEqual(got["period"], ["202612040000", "202612042359"])
        self.assertTrue(got["items"] and got["backfill"])
        self.assertTrue(os.path.exists(b.raw_path("prespec", "20261202")))
        self.assertFalse(os.path.exists(b.raw_path("bids", "20261205")))                           # 어제는 매시간 수집 몫
        self.assertEqual(b.backfill(apis=["x"])["error"][:7], "입찰공고정보서")

    def test_lh_dapa_notices_join_member_files(self):
        """LH·방위사업청 공고를 나라장터 칸으로 바꿔 같은 원본·회원 파일에 넣음, 다음 날엔 다시 안 넣음 (2026-12-06)"""
        import datetime as dt
        b, o = nara_app.bizone, nara_app.bizone.others
        self.members([{"name": "bizone", "include": "정보화, 감리"}])
        fake = self.fake_by_op(self.bids())
        lh = [{"bidNum": "2604411", "bidDegree": "00", "cstrtnJobGbNm": "용역", "bidnmKor": "LH 정보화 감리 용역", "zoneHqCd": "경기본부",
               "tndrbidRegDt": "20261201", "presmtPrc": "120000000", "fdmtlAmt": "130000000", "tndrdocAcptEndDtm": "2026/12/10 10:00",
               "openDtm": "2026/12/10 11:00", "tndrCtrctMedCd": "제한경쟁", "sunjungNm": "적격심사", "bidKind": "일반공고"},
              {"bidNum": "2604412", "bidDegree": "00", "cstrtnJobGbNm": "시설공사", "bidnmKor": "아파트 정보화 공사", "tndrbidRegDt": "20261201"}]
        pre = [{"cstrtnJobGbNm": "용역", "gdsnm": "정보화 시스템 구축 용역", "revertDeptNm": "디지털혁신처", "assignBudgetAmt": "90000000",
                "opinionRegEndDtm": "2026/12/09 18:00", "chpsnTelNum": "0550000000"}]
        dapa = [{"bidNm": "27-K-정보화 유지보수 용역", "busiDivs": "용역", "demandYear": "2026", "pblancNo": "SFG0142", "pblancOdr": "1",
                 "ornt": "제9181부대", "bsicExpt": "172790060", "pblancDate": "20261201", "biddocPresentnClosDt": "202612081000",
                 "opengDt": "202612081030", "cntrctMth": "제한경쟁", "pblancSe": "일반공고", "g2bPblancNo": "X1"},
                {"bidNm": "정보화 중복 공고", "busiDivs": "용역", "demandYear": "2026", "pblancNo": "AAA1", "pblancOdr": "1",
                 "pblancDate": "20261201", "g2bPblancNo": "S1"}]                      # 나라장터에도 있는 공고(S1) → 뺌
        calls = []

        def oc(pk, op, params):
            calls.append((pk, op, dict(params)))
            return {o.LH_BID_OP: lh, o.LH_PRE_OP: pre, o.DAPA_OPS["domestic"]: dapa}.get(op, [])
        apis = [PK, b.PRE_PK, o.LH_BID_PK, o.LH_PRE_PK, o.DAPA_BID_PK]
        with mock.patch.object(nara_app, "_orig_call_api", fake), mock.patch.object(o, "_call", oc):
            r = b.run(now=dt.datetime(2026, 11, 30, 20, 0), apis=apis)           # 미리 돌려보기(예약 아님) → '처음 본 날' 기록 안 함
            self.assertFalse(os.path.exists(os.path.join(TMP, o.SEEN_FILE)))
            calls.clear()
            r = b.run(now=dt.datetime(2026, 12, 1, 20, 0), apis=apis, scheduled=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["otherKinds"], {"LH 입찰공고": 1, "방위사업청 입찰공고": 1, "LH 사전규격": 1})   # 공사는 회원이 안 받음
        self.assertNotIn(o.DAPA_OPS["facility"], [c[1] for c in calls])                               # 공사 원하는 회원 없음 → 안 부름
        self.assertEqual(dict(calls[0][2]), {"tndrbidRegDtStart": "20261130", "tndrbidRegDtEnd": "20261201"})
        raw = b.read_raw("bids", "20261201", {})
        got = {it["bidNtceNo"]: it for it in raw["items"]}
        self.assertIn("LH2604411", got)
        self.assertIn("D2B2026SFG0142", got)
        self.assertNotIn("D2B2026AAA1", got)
        x = got["LH2604411"]
        self.assertEqual((x["_구분"], x["bidNtceOrd"], x["bidClseDt"], x["asignBdgtAmt"], x["ntceInsttNm"], x["bidNtceDtlUrl"]),
                         ("용역", "000", "2026-12-10 10:00:00", "130000000", "한국토지주택공사 경기본부",
                          o.LH_URL + "ebid.et.tp.cmd.BidsrvcsDetailListCmd.dev?bidNum=2604411&bidDegree=00&cstrtnJobGbCd=20"))
        self.assertEqual(got["D2B2026SFG0142"]["bidClseDt"], "2026-12-08 10:00:00")
        self.assertTrue(got["D2B2026SFG0142"]["bidNtceDtlUrl"].startswith(o.DAPA_LIST["용역"] + "&numb_divs=1&search_numb=SFG0142"))  # 그 공고만 걸러진 업무별 목록
        pres = b.read_raw("prespec", "20261201", {})["items"]
        lp = [p for p in pres if p["bfSpecRgstNo"].startswith("LH")]
        self.assertEqual((len(lp), lp[0]["opninRgstClseDt"], lp[0]["rcptDt"]), (1, "2026-12-09 18:00:00", "2026-12-01 20:00:00"))
        self.assertEqual(lp[0]["specDocFileUrl1"], o.LH_PRE_LIST)                                     # LH 첫 화면 말고 사전규격 목록
        # 화면·메일·엑셀에 보일 번호는 기관 원번호, 내부 머리(LH·D2B)는 안 보임 (2026-12-07)
        self.assertEqual((b.notice_no(x), b.notice_no(got["D2B2026SFG0142"]), b.notice_no(lp[0])), ("2604411-00", "SFG0142-1", ""))
        self.assertEqual(b.notice_no({"bidNtceNo": "R26BK0001", "bidNtceOrd": "000"}), "R26BK0001-000")
        rows, _ = self.read_xlsx(os.path.join(self.dir, "000001", "20261201_000001.xlsx"))
        flat = [c for row in rows for c in row]
        self.assertIn("출처", rows[1])
        self.assertIn("2604411-00", flat)
        self.assertIn("방위사업청", flat)
        self.assertNotIn("LH2604411", flat)
        self.assertEqual(r["results"][0]["bid"]["count"], 3)                                          # S1 + LH + 방위사업청
        # 같은 날 다시 돌려도 그대로(누적), 다음 날엔 어제 본 공고를 '새 공고'로 다시 넣지 않음
        with mock.patch.object(nara_app, "_orig_call_api", fake), mock.patch.object(o, "_call", oc):
            r = b.run(now=dt.datetime(2026, 12, 1, 21, 0), apis=apis, scheduled=True)
            self.assertEqual(r["otherKinds"]["LH 입찰공고"], 1)
            r = b.run(now=dt.datetime(2026, 12, 2, 20, 0), apis=apis, scheduled=True)
        self.assertEqual(r["otherKinds"], {})
        # LH 가 실패해도 나라장터 수집은 정상, 경고만
        def bad(pk, op, params):
            raise RuntimeError("SERVICE ERROR")
        with mock.patch.object(nara_app, "_orig_call_api", fake), mock.patch.object(o, "_call", bad):
            r = b.run(now=dt.datetime(2026, 12, 3, 20, 0), apis=apis)
        self.assertTrue(r["ok"])
        self.assertTrue(any("LH 입찰공고 수집 실패" in w for w in r["warnings"]))
        # API 목록에 없으면 부르지 않음
        calls.clear()
        with mock.patch.object(nara_app, "_orig_call_api", fake), mock.patch.object(o, "_call", oc):
            b.run(now=dt.datetime(2026, 12, 4, 20, 0), apis=[PK])
        self.assertEqual(calls, [])

    def test_prespec_skipped_when_not_registered(self):
        self.members([{"name": "bizone", "include": "정보화"}])
        fake = self.fake_by_op(self.bids())
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            r = nara_app.bizone.run(apis=[PK])
        self.assertTrue(r["ok"])
        self.assertTrue(any("사전규격" in w for w in r["warnings"]))
        self.assertNotIn("pre", r["results"][0])

    def test_free_plan_expires_after_one_month(self):
        """무료(요금제 빈칸·무료)는 입력일자 + 1개월부터 발송 중지, 월간·연간·입력일자 없음은 계속"""
        import datetime as dt
        b = nara_app.bizone
        self.assertEqual(b.free_until("2026-12-02 10:00:00"), dt.date(2027, 1, 2))
        self.assertEqual(b.free_until("2027-01-31"), dt.date(2027, 2, 28))      # 말일 보정
        self.assertEqual(b.free_until("46358"), dt.date(2027, 1, 2))            # 엑셀 날짜 일련번호(2026-12-02)
        self.assertIsNone(b.free_until(""))
        self.members([{"name": "새무료", "include": "정보화", "joined": "2026-12-10 09:00:00"},
                      {"name": "끝난무료", "include": "정보화", "joined": "2026-11-01 09:00:00"},
                      {"name": "무료표시", "include": "정보화", "joined": "2026-10-01", "plan": "무료"},
                      {"name": "월간회원", "include": "정보화", "joined": "2026-10-01", "plan": "월간"},
                      {"name": "날짜없음", "include": "정보화"}])
        fake = self.fake_by_op(self.bids())
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            r = b.run(now=dt.datetime(2026, 12, 15, 20, 0), apis=[PK])
        self.assertTrue(r["ok"], r)
        self.assertEqual(sorted(x["name"] for x in r["results"]), ["날짜없음", "새무료", "월간회원"])
        self.assertEqual([(e["name"], e["until"]) for e in r["expired"]],
                         [("끝난무료", "2026-12-01"), ("무료표시", "2026-11-01")])
        self.assertTrue(any("이용기간" in w for w in r["warnings"]))
        sent = []
        with mock.patch("telegram.notify", lambda text, link=None: sent.append(text)):
            self.assertEqual(b.notify_expired(r["expired"]), 2)
            self.assertEqual(b.notify_expired(r["expired"]), 0)            # 같은 회원은 한 번만 알림
        self.assertEqual(len(sent), 1)
        self.assertIn("끝난무료", sent[0])

    def test_web_automate_and_download(self):
        self.use_pre()
        self.members([{"name": "bizone", "include": "정보화"}])
        a = self.admin()
        with mock.patch.object(nara_app, "_orig_call_api", self.fake_by_op(self.bids())):
            r = a.post("/nara/api/automate")["json"]
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["results"][0]["bid"]["count"], r["results"][0]["pre"]["count"]), (1, 1))
        u = self.admin_usage()["api"]
        self.assertEqual((u[PK], u[self.PRE]), (1, 1))                 # API별로 카운트
        self.assertEqual(nara_app.bizone.load_state(), {})              # 수동 실행은 상태 기록 안 함
        lst = a.get("/nara/api/automate/files")["json"]
        self.assertTrue(lst["hasMembersFile"])
        self.assertEqual([(m["code"], m["name"]) for m in lst["members"]], [("_all", "전체 공고"), ("000001", "bizone")])
        name = lst["members"][1]["files"][0]["name"]
        d = a.get("/nara/api/automate/file?c=000001&f=" + name)
        self.assertEqual(d["status"], 200)
        self.assertTrue(d["body"].startswith(b"PK"))
        self.assertIn("attachment", dict(d["headers"])["Content-Disposition"])
        self.assertEqual(a.get("/nara/api/automate/file?c=&f=members.xlsx")["status"], 200)
        for bad in ("c=..&f=" + name, "c=000001&f=../x.xlsx", "c=&f=../members.xlsx", "c=bizone&f=" + name):
            self.assertEqual(a.get("/nara/api/automate/file?" + bad)["status"], 404, bad)
        self.assertEqual(self.user(a).get("/nara/api/automate/files")["status"], 403)
        with mock.patch.object(wsgi, "BASE_DIR", TMP):                   # 블로그 정적 서빙으로는 bizone 폴더 접근 불가
            self.assertEqual(Client().get("/bizone/members.xlsx")["status"], 404)

    def test_cli_scheduler(self):
        self.members([{"name": "bizone", "include": "정보화"}])
        fake = self.fake_by_op(self.bids())
        with mock.patch.object(nara_app, "_orig_call_api", fake), mock.patch("builtins.print"), \
                mock.patch.object(nara_app.bizone, "BACKFILL_FROM", "29990101"):     # 지난 공고 보충은 따로 시험
            code = nara_app.bizone.main([])
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)                            # 사전규격 API 미등록(기본 테스트 설정) → 입찰공고만
        u = nara_app.jread(nara_app.USAGE, {})[nara_app.today()]
        self.assertEqual(u["user"], {"scheduler": 1})
        with open(os.path.join(TMP, "automate.log"), encoding="utf-8") as f:
            line = json.loads(f.read().splitlines()[-1])
        self.assertTrue(line["ok"])
        self.assertEqual(line["results"][0], {"code": "000001", "bid": 1, "pre": None, "award": None, "error": None})
        self.assertEqual(line["backfill"], {"days": [], "left": 0})
        self.assertIn("last", nara_app.bizone.load_state())
        self.members([])
        with mock.patch("builtins.print"):
            self.assertEqual(nara_app.bizone.main([]), 1)  # 회원 없음 → 실패 코드

    def test_mail_dday_long(self):
        """마감이 90일 넘게 남은 공고(조달청 단가계약 등)는 D-3000 대신 '상시접수'"""
        import daily_mail as dm
        t = datetime.date(2026, 12, 4)
        self.assertEqual(dm.dday("2026-12-04 18:00:00", t), ("오늘", 0))
        self.assertEqual(dm.dday("2027-03-04 18:00:00", t), ("D-90", 90))
        self.assertEqual(dm.dday("2037-10-01 18:00:00", t)[0], "상시접수")
        self.assertEqual(dm.dday("2026-12-01 18:00:00", t)[0], "마감")

    def test_weekly_far_deadline(self):
        """주간 글: 그 주보다 90일 넘게 먼 마감은 연도 없는 '10/1' 대신 '상시접수(~2037.10.01)'"""
        import weekly
        self.assertEqual(weekly._short_dt("2026-12-07 10:00:00", "20261130"), "12/7 10:00")
        self.assertEqual(weekly._short_dt("2037-10-01 18:00:00", "20261130"), "상시접수(~2037.10.01)")
        self.assertEqual(weekly._short_dt("2037-10-01 18:00:00"), "10/1 18:00")
        self.assertEqual(weekly._short_dt(""), "-")

    def test_member_mail_book_and_send(self):
        """회원 메일: 입찰공고·사전규격·낙찰을 한 엑셀(요약 시트 포함)로 → HTML 본문 + 첨부, 0건·이메일 없음은 안 보냄, 하루 1번"""
        import datetime as dt
        import re
        import zipfile
        import daily_mail as dm
        b = nara_app.bizone
        self.use_pre()
        self.members([{"name": "bizone", "person": "홍길동", "email": "hong@example.com", "include": "정보화, 유지보수 -청소"},
                      {"name": "메일없음", "include": "유지보수"},
                      {"name": "안맞음", "email": "x@example.com", "include": "우주선"}])
        with mock.patch.object(nara_app, "_orig_call_api", self.fake_by_op(self.bids())):
            nara_app._CTX.user = "t"
            r = b.run(now=dt.datetime(2026, 12, 3, 20, 0), scheduled=True, apis=core.load_apis())
        self.assertTrue(r["ok"], r)
        path = os.path.join(self.dir, "000001", "20261203_000001_mail.xlsx")
        self.assertEqual(r["results"][0]["mail"], {"file": "20261203_000001_mail.xlsx"})
        with zipfile.ZipFile(path) as z:
            wb = z.read("xl/workbook.xml").decode("utf-8")
            s1, s2, s3 = (z.read("xl/worksheets/sheet%d.xml" % i).decode("utf-8") for i in (1, 2, 3))
            rel2 = z.read("xl/worksheets/_rels/sheet2.xml.rels").decode("utf-8")
            z.read("xl/styles.xml")
        self.assertEqual(re.findall(r'<sheet name="([^"]+)"', wb), ["요약", "입찰공고", "사전규격"])   # 낙찰 API 미등록 → 시트 없음
        self.assertIn("원픽 맞춤 조달정보", s1)
        self.assertIn("bizone (000001)", s1)
        self.assertIn("&lt;정보화&gt; 전략계획(ISP) 수립", s2)
        self.assertIn("D-4", s2)                                         # 12-07 마감 → 3일 넘음
        self.assertIn("https://www.g2b.go.kr/x?a=1&amp;b=2", rel2)
        self.assertIn("차세대 정보화 시스템 구축", s3)

        sent = []

        def fake_send(to, subject, text, html=None, attachments=None):
            sent.append({"to": to, "subject": subject, "text": text, "html": html, "att": attachments})
        with mock.patch.object(nara_app.mail, "configured", lambda: True), mock.patch.object(nara_app.mail, "send", fake_send):
            off = dm.send_daily(r, today=dt.date(2026, 12, 3))             # 기본 꺼짐 → 아무에게도 안 감
        self.assertEqual((off["sent"], sent), (0, []))
        self.assertIn("꺼짐", off["error"])
        on = mock.patch.object(nara_app.mail, "load", lambda: {"daily_on": True})
        on.start()
        self.addCleanup(on.stop)
        with mock.patch.object(nara_app.mail, "configured", lambda: True), mock.patch.object(nara_app.mail, "send", fake_send):
            out = dm.send_daily(r, today=dt.date(2026, 12, 3))
            again = dm.send_daily(r, today=dt.date(2026, 12, 3))
        self.assertEqual((out["sent"], out["noEmail"], out["noItems"], out["errors"]), (1, 1, 1, []))
        self.assertEqual((again["sent"], again["skipped"]), (0, 1))     # 같은 날 두 번 안 보냄
        (m,) = sent
        self.assertEqual(m["to"], "hong@example.com")
        self.assertIn("12월 3일(목) 맞춤 조달정보 — 입찰공고 2건 · 사전규격 1건", m["subject"])
        self.assertIn("bizone 홍길동님", m["html"])
        self.assertIn("&lt;정보화&gt; 전략계획(ISP) 수립", m["html"])
        self.assertIn("조달청·나라장터와 무관", m["html"])
        self.assertRegex(m["html"], r'<a href="https://wonpick.kr/"[^>]*><img src="https://wonpick.kr/mail-logo\.png"')
        (name, data, ctype), = m["att"]
        self.assertEqual(name, "원픽_맞춤조달정보_20261203.xlsx")
        self.assertTrue(data.startswith(b"PK") and "spreadsheetml" in ctype)
        # 실제 MIME: 텍스트+HTML 대체 본문 + 한글 이름 첨부
        msg = nara_app.mail.build_message("t", "<b>h</b>", [(name, data, ctype)]).as_string()
        self.assertIn("multipart/alternative", msg)
        self.assertIn("filename*=utf-8''%EC%9B%90%ED%94%BD_", msg)
        # 해지된 회원은 보내지 않음
        rows = b.member_rows(self.dir)
        rows[0]["cancelled"] = "Y"
        b._save_members(self.dir, rows)
        os.remove(os.path.join(TMP, "mail_daily.json"))
        with mock.patch.object(nara_app.mail, "configured", lambda: True), mock.patch.object(nara_app.mail, "send", fake_send):
            self.assertEqual(dm.send_daily(r, today=dt.date(2026, 12, 3))["sent"], 0)

    def test_free_plan_limits(self):
        """무료 요금제: 포함 키워드 앞 3개만·사전규격·낙찰결과 없음 (엑셀 조건은 그대로 → 월간으로 바꾸면 다 적용)"""
        import datetime as dt
        import zipfile
        import daily_mail as dm
        b = nara_app.bizone
        self.use_pre()
        self.members([{"name": "무료사", "email": "f@example.com", "joined": "2026-12-01 10:00:00",
                       "include": "우주선, 로켓, 위성, 유지보수", "pre": "Y"}])
        with mock.patch.object(nara_app, "_orig_call_api", self.fake_by_op(self.bids())):
            nara_app._CTX.user = "t"
            r = b.run(now=dt.datetime(2026, 12, 3, 20, 0), scheduled=True, apis=core.load_apis())
        res = r["results"][0]
        self.assertEqual(res["bid"]["count"], 0)                      # 4번째 단어 '유지보수'는 적용 안 됨
        self.assertNotIn("pre", res)                                   # 사전규격 파일 없음
        self.assertEqual(b.member_rows(self.dir)[0]["include"], "우주선, 로켓, 위성, 유지보수")   # 엑셀은 그대로
        m = b.plan_limit(b.load_members(self.dir)[0][0])
        self.assertEqual((m["include"], m["pre"], m["results"], m["limited"]),
                         (["우주선", "로켓", "위성"], False, False, {"keywords": ["유지보수"], "pre": True}))
        self.assertIs(b.plan_limit(m), m)                              # 두 번 적용해도 같음
        with zipfile.ZipFile(os.path.join(self.dir, "000001", "20261203_000001_mail.xlsx")) as z:
            self.assertNotIn("xl/worksheets/sheet3.xml", z.namelist())  # 요약·입찰공고만
        html = dm.build_mail({"name": "무료사"}, m, {"bid": []}, dt.date(2026, 12, 3))[2]
        self.assertIn("무료 체험은 관심 키워드 3개와 입찰공고만", html)
        self.assertIn("유지보수", html)
        # 월간으로 바꾸면 적어 둔 조건이 다 적용
        rows = b.member_rows(self.dir)
        rows[0]["plan"] = "월간"
        b._save_members(self.dir, rows)
        with mock.patch.object(nara_app, "_orig_call_api", self.fake_by_op(self.bids())):
            r = b.run(now=dt.datetime(2026, 12, 3, 20, 5), apis=core.load_apis())
        res = r["results"][0]
        self.assertEqual((res["bid"]["count"], res["pre"]["count"]), (2, 0))   # '유지보수'(띄어쓰기 무시) 2건 / 사전규격 파일 생김
        self.assertNotIn("무료 체험", dm.build_mail({"name": "무료사"}, b.plan_limit(b.load_members(self.dir)[0][0]),
                                                 {"bid": []}, dt.date(2026, 12, 3))[2])

    def admin_usage(self):
        with open(nara_app.USAGE, encoding="utf-8") as f:
            return json.load(f)[nara_app.today()]


class SignupBase(Base):
    ORIGIN = {"Origin": "https://wonpick.dscloud.biz"}
    BIZ1, BIZ2 = "123-45-67891", "1111111119"    # 검증번호가 맞는 가짜 사업자번호

    def setUp(self):
        super().setUp()
        self.dir = os.path.join(TMP, "bizone")
        os.makedirs(self.dir)
        self.p = mock.patch.object(nara_app.bizone, "FOLDER", self.dir)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def sign(self, body, ip="203.0.113.5", **kw):
        b = dict({"name": "가나정보", "bizno": self.BIZ1, "person": "홍길동", "phone": "010-1234-5678",
                  "email": "a@b.co.kr", "include": "정보화, 유지보수", "exclude": "", "kinds": ["용역"], "pre": True,
                  "consent": True}, **body)
        return Client(ip).post("/nara/api/signup", b, headers=kw.get("headers", self.ORIGIN))

    def rows(self):
        return nara_app.bizone.member_rows(self.dir)


class TestSignup(SignupBase):
    def test_preflight_and_origin(self):
        r = Client().req("OPTIONS", "/nara/api/signup", headers=self.ORIGIN)
        self.assertEqual(r["status"], 204)
        h = dict(r["headers"])
        self.assertEqual(h["Access-Control-Allow-Origin"], "https://wonpick.dscloud.biz")
        self.assertIn("X-Requested-With", h["Access-Control-Allow-Headers"])
        r = self.sign({}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r["status"], 403)
        self.assertNotIn("Access-Control-Allow-Origin", dict(r["headers"]))
        self.assertEqual(self.sign({}, headers={})["status"], 403)          # Origin 없음
        r = Client().post("/nara/api/signup", {"email": "a@b.co.kr"}, headers=self.ORIGIN, csrf=False)
        self.assertEqual(r["status"], 403)                                   # X-Requested-With 없음

    def test_save_to_members_xlsx(self):
        r = self.sign({"email": "Kim@Example.com", "include": " 정보화 ,유지보수,,정보화\n 홈페이지 ", "exclude": "청소, 경비"})
        self.assertEqual(r["status"], 200, r["json"])
        self.assertEqual((r["json"]["ok"], r["json"]["already"], r["json"]["code"]), (True, False, "000001"))
        self.assertEqual(dict(r["headers"])["Access-Control-Allow-Origin"], "https://wonpick.dscloud.biz")
        (row,) = self.rows()
        self.assertEqual({k: row[k] for k in ("code", "name", "bizno", "person", "phone", "email", "include", "exclude",
                                               "kinds", "pre", "active")},
                         {"code": "000001", "name": "가나정보", "bizno": "123-45-67891", "person": "홍길동",
                          "phone": "010-1234-5678", "email": "kim@example.com", "include": "정보화, 유지보수, 홈페이지",
                          "exclude": "청소, 경비", "kinds": "용역", "pre": "Y", "active": "Y"})
        self.assertRegex(row["joined"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        # 자동화가 읽는 조건으로도 그대로 쓰임
        ms, _ = nara_app.bizone.load_members(self.dir)
        self.assertEqual((ms[0]["include"], ms[0]["exclude"]), (["정보화", "유지보수", "홈페이지"], ["청소", "경비"]))
        # 같은 사업자번호 → 그 줄을 고침 (입력일자·회원코드 유지), 다른 사업자 → 새 줄·새 코드
        joined = row["joined"]
        r = self.sign({"bizno": "1234567891", "phone": "01012345678", "kinds": ["공사", "용역", "용역"], "pre": False})
        self.assertTrue(r["json"]["already"])
        # 사업자번호만 같고 연락처가 다르면 남의 줄을 덮어쓰지 못함 (앱 로그인·알림 가로채기 방지)
        r = self.sign({"phone": "0212345678", "email": "evil@x.com", "include": "가로채기"})
        self.assertEqual(r["status"], 409, r["json"])
        self.assertIn("이미 가입된", r["json"]["error"])
        self.assertEqual((self.rows()[0]["email"], self.rows()[0]["phone"]), ("a@b.co.kr", "010-1234-5678"))
        m0 = nara_app.bizone.load_members(self.dir)[0][0]
        self.assertEqual((m0["kinds"], m0["pre"]), (["용역", "공사"], False))   # 자동화: 두 구분 조회, 사전규격 안 받음
        r = self.sign({"name": "다라건설", "bizno": self.BIZ2, "pre": None})     # 체크 안 함(값 없음) → N
        self.assertEqual(r["json"]["code"], "000002")
        rows = self.rows()
        self.assertEqual([(x["code"], x["name"], x["phone"], x["kinds"], x["pre"]) for x in rows],
                         [("000001", "가나정보", "010-1234-5678", "용역, 공사", "N"),
                          ("000002", "다라건설", "010-1234-5678", "용역", "N")])
        self.assertEqual(rows[0]["joined"], joined)

    def test_validation(self):
        for body in ({"name": ""}, {"bizno": "123-45-67890"}, {"bizno": "12345"}, {"person": " "},
                     {"phone": "1234"}, {"email": "nope"}, {"include": " , ,"}, {"kinds": ["기타"]}, {"kinds": []},
                     {"kinds": ["용역", "전체"]}, {"consent": False}):
            r = self.sign(body, ip="192.0.2.%d" % (len(str(body)) % 200))
            self.assertEqual(r["status"], 400, body)
        self.sign({"company_url": "http://spam"})                      # 봇 칸 채우면 저장 안 함
        self.assertEqual(self.rows(), [])

    def test_rate_limit(self):
        for i in range(5):
            self.assertEqual(self.sign({"email": "u%d@x.com" % i}, ip="198.51.100.9")["status"], 200)
        self.assertEqual(self.sign({"email": "u9@x.com"}, ip="198.51.100.9")["status"], 429)
        self.assertEqual(self.sign({"email": "u9@x.com"}, ip="198.51.100.10")["status"], 200)

    def test_admin_list(self):
        self.sign({"email": "lee@x.com"})
        a = self.admin()
        u = self.user(a)
        self.assertEqual(u.get("/nara/api/signups")["status"], 403)
        self.assertEqual(Client().get("/nara/api/signups")["status"], 401)
        self.assertEqual([x["email"] for x in a.get("/nara/api/signups")["json"]["members"]], ["lee@x.com"])
        self.assertEqual(Client().get("/bizone/members.xlsx")["status"], 404)          # 웹으로 못 받음


class TestCancelAdmin(SignupBase):
    def cancel(self, body, ip="203.0.113.77"):
        return Client(ip).post("/nara/api/cancel", body, headers=self.ORIGIN)

    def test_cancel_request(self):
        self.sign({})                                                         # 가나정보 123-45-67891 / 010-1234-5678
        self.assertEqual(self.cancel({"bizno": "123-45-67890", "phone": "01012345678"})["status"], 400)
        self.assertEqual(self.cancel({"bizno": self.BIZ1, "phone": "12"})["status"], 400)
        r = self.cancel({"bizno": self.BIZ1, "phone": "010-9999-9999"})      # 번호 불일치
        self.assertEqual(r["status"], 404)
        self.assertEqual(self.cancel({"bizno": self.BIZ2, "phone": "01012345678"})["status"], 404)
        r = self.cancel({"bizno": "1234567891", "phone": "010 1234 5678"})
        self.assertEqual((r["status"], r["json"]["state"], r["json"]["no"]), (200, "requested", 1))
        self.assertEqual(dict(r["headers"])["Access-Control-Allow-Origin"], "https://wonpick.dscloud.biz")
        self.assertEqual(self.cancel({"bizno": self.BIZ1, "phone": "01012345678"})["json"]["state"], "pending")
        (c,) = nara_app.bizone.cancel_rows(self.dir)
        self.assertEqual((c["no"], c["code"], c["name"], c["bizno"], c["status"], c["cancel_date"]),
                         ("1", "000001", "가나정보", "123-45-67891", "대기", ""))
        self.assertRegex(c["requested"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertEqual(Client().req("OPTIONS", "/nara/api/cancel", headers=self.ORIGIN)["status"], 204)
        self.assertEqual(Client().post("/nara/api/cancel", {"bizno": self.BIZ1}, headers={"Origin": "https://x.example"})["status"], 403)

    def test_admin_page_hidden(self):
        a = self.admin()
        u = self.user(a)
        r = Client().get("/nara/admin")                                       # 비로그인 → 로그인 화면으로 (돌아올 곳 admin)
        self.assertEqual(r["status"], 302)
        self.assertEqual(dict(r["headers"])["Location"], "/nara/login?next=admin")
        self.assertNotIn("원픽".encode(), r["body"])
        r = u.get("/nara/admin")                                              # 일반 사용자 → 없는 주소처럼
        self.assertEqual(r["status"], 404)
        self.assertNotIn("원픽".encode(), r["body"])
        self.assertEqual(u.get("/nara/api/admin/members")["status"], 403)
        self.assertEqual(Client().get("/nara/api/admin/members")["status"], 401)
        r = a.get("/nara/admin")
        self.assertEqual(r["status"], 200)
        self.assertIn("noindex", dict(r["headers"]).get("X-Robots-Tag", ""))
        # 나눈 CSS·JS (2026-12-07): 화면이 부르는 파일이 모두 있고, 관리자만 받음
        for name in re.findall(r'(?:href|src)="(admin[\w-]*\.(?:css|js))"', r["body"].decode("utf-8")):
            for path in ("/nara/" + name, "/nara/admin/" + name):
                g = a.get(path)
                self.assertEqual((g["status"], dict(g["headers"])["Content-Type"].split(";")[0]),
                                 (200, "text/css" if name.endswith(".css") else "text/javascript"), path)
            self.assertEqual(u.get("/nara/" + name)["status"], 404)
            self.assertEqual(Client().get("/nara/" + name)["status"], 404)
        self.assertEqual(len(re.findall(r'(?:href|src)="admin', r["body"].decode("utf-8"))), 3)
        # 조회기(/nara/)는 관리자 페이지에 합침 → 관리자는 그리로, 일반 사용자는 예전 조회 화면
        for p in ("/nara/", "/nara/index.html"):
            r = a.get(p)
            self.assertEqual((r["status"], dict(r["headers"])["Location"]), (302, "/nara/admin"))
            self.assertEqual(u.get(p)["status"], 200)
        self.assertEqual(Client().get("/nara/")["status"], 302)                   # 로그인 안 함 → 홈페이지
        # 허용 IP 목록이 있으면 그 밖에서는 관리자도 404
        with open(nara_app.ADMIN_IPS, "w", encoding="utf-8") as f:
            f.write("192.168.0.0/24  # 집\n")
        try:
            self.assertEqual(a.get("/nara/admin")["status"], 404)              # 테스트 클라이언트 IP 127.0.0.1
            self.assertEqual(a.get("/nara/")["status"], 200)                   # 관리자 페이지를 못 열면 예전 조회 화면
            self.assertEqual(a.get("/nara/api/admin/members")["status"], 404)
            a.ip = "192.168.0.7"
            self.assertEqual(a.get("/nara/admin")["status"], 200)
        finally:
            os.remove(nara_app.ADMIN_IPS)

    def test_admin_shows_free_expired(self):
        """관리자 회원 목록: 무료 기간 끝난 회원은 _expired, 월간으로 바꾸면 풀림"""
        self.sign({})
        a = self.admin()
        rows = self.rows()
        rows[0]["joined"] = "2026-01-05 10:00:00"
        nara_app.bizone.save_member_rows(rows)
        m = a.get("/nara/api/admin/members")["json"]["members"][0]
        self.assertEqual((m["_expired"], m["_freeUntil"]), (True, "2026-02-05"))
        f = {k: v for k, v in m.items() if not k.startswith("_") and k != "code"}
        f["plan"] = "월간"
        self.assertTrue(a.post("/nara/api/admin/members/save", {"code": m["code"], "fields": f})["json"]["ok"])
        m = a.get("/nara/api/admin/members")["json"]["members"][0]
        self.assertEqual((m["_expired"], m["_freeUntil"], m["_active"]), (False, "", True))

    def test_admin_edit_add_delete(self):
        self.sign({})
        a = self.admin()
        r = a.get("/nara/api/admin/members")["json"]
        self.assertEqual([m["code"] for m in r["members"]], ["000001"])
        self.assertIn(["cancelled", "해지여부"], r["cols"])
        f = {k: v for k, v in r["members"][0].items() if not k.startswith("_") and k != "code"}
        f.update(include="보안, 관제", active="N", memo="전화 상담")
        self.assertTrue(a.post("/nara/api/admin/members/save", {"code": "000001", "fields": f})["json"]["ok"])
        bad = dict(f, include="")
        self.assertEqual(a.post("/nara/api/admin/members/save", {"code": "000001", "fields": bad})["status"], 400)
        r = a.post("/nara/api/admin/members/save", {"code": "", "fields": {"name": "직접추가", "include": "*", "kinds": "물품"}})
        self.assertTrue(r["json"]["ok"])
        rows = self.rows()
        self.assertEqual([(x["code"], x["name"], x["include"], x["active"]) for x in rows],
                         [("000001", "가나정보", "보안, 관제", "N"), ("000002", "직접추가", "*", "")])
        self.assertTrue(rows[1]["joined"])
        self.assertTrue(a.post("/nara/api/admin/members/delete", {"code": "000002"})["json"]["ok"])
        self.assertEqual(a.post("/nara/api/admin/members/delete", {"code": "000002"})["status"], 404)
        self.assertEqual([x["code"] for x in self.rows()], ["000001"])

    def test_approve_and_reject(self):
        self.sign({})
        self.sign({"name": "다라건설", "bizno": self.BIZ2, "phone": "02-555-6666"})
        self.cancel({"bizno": self.BIZ1, "phone": "01012345678"})
        self.cancel({"bizno": self.BIZ2, "phone": "025556666"})
        a = self.admin()
        cs = a.get("/nara/api/admin/cancels")["json"]["cancels"]
        self.assertEqual([(c["no"], c["status"]) for c in cs], [("2", "대기"), ("1", "대기")])
        r = a.post("/nara/api/admin/cancels/approve", {"no": "1"})
        self.assertTrue(r["json"]["ok"], r["json"])
        self.assertEqual(a.post("/nara/api/admin/cancels/approve", {"no": "1"})["status"], 400)   # 두 번 처리 안 됨
        self.assertTrue(a.post("/nara/api/admin/cancels/reject", {"no": "2", "memo": "본인 확인 안 됨"})["json"]["ok"])
        c1, c2 = sorted(nara_app.bizone.cancel_rows(self.dir), key=lambda c: c["no"])
        self.assertEqual((c1["status"], c1["handled_by"]), ("승인", "admin"))
        self.assertRegex(c1["cancel_date"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertEqual((c2["status"], c2["cancel_date"], c2["memo"]), ("반려", "", "본인 확인 안 됨"))
        m1, m2 = self.rows()
        self.assertEqual((m1["cancelled"], m1["cancel_date"], m1["active"]), ("Y", c1["cancel_date"], "N"))
        self.assertEqual((m2.get("cancelled", ""), m2["active"]), ("", "Y"))
        head = nara_app.bizone.read_xlsx(nara_app.bizone.file_path("", "members.xlsx"))[0]
        self.assertIn("해지여부", head)
        self.assertIn("해지일자", head)
        ms = {m["code"]: m for m in nara_app.bizone.load_members(self.dir)[0]}
        self.assertFalse(ms["000001"]["active"])                              # 자동 수집에서 빠짐
        self.assertTrue(ms["000002"]["active"])
        self.assertEqual(self.cancel({"bizno": self.BIZ1, "phone": "01012345678"})["json"]["state"], "cancelled")
        # 해지 회원이 다시 신청 → 재가입 (해지여부 지움, 사용 Y)
        self.assertTrue(self.sign({})["json"]["already"])
        m1 = self.rows()[0]
        self.assertEqual((m1["cancelled"], m1["cancel_date"], m1["active"]), ("", "", "Y"))
        self.assertIn("재가입", m1["memo"])
        # cancels.xlsx 다운로드는 관리자만
        self.assertEqual(a.get("/nara/api/automate/file?c=&f=cancels.xlsx")["status"], 200)
        self.assertEqual(Client().get("/bizone/cancels.xlsx")["status"], 404)


class TestRenew(SignupBase):
    def renew(self, body, ip="203.0.113.88"):
        return Client(ip).post("/nara/api/renew", body, headers=self.ORIGIN)

    def test_period_rules(self):
        import datetime as dt
        b = nara_app.bizone
        today = dt.date(2027, 1, 10)
        self.assertEqual(b.renew_period({"plan": ""}, "월간", today), (today, dt.date(2027, 2, 9)))
        self.assertEqual(b.renew_period({"plan": "월간", "until": "2027-01-20"}, "연간", today),   # 남은 기간 뒤로 이어 붙임
                         (dt.date(2027, 1, 21), dt.date(2028, 1, 20)))
        self.assertEqual(b.renew_period({"plan": "월간", "until": "2027-01-05"}, "월간", today), (today, dt.date(2027, 2, 9)))
        # 유료: 이용종료일 다음 날부터 중지, 종료일이 없으면 계속
        self.assertTrue(b.free_expired({"plan": "월간", "until": "2027-01-09"}, today))
        self.assertFalse(b.free_expired({"plan": "월간", "until": "2027-01-10"}, today))
        self.assertFalse(b.free_expired({"plan": "연간", "until": ""}, today))

    def test_request_approve_flow(self):
        self.sign({})
        rows = self.rows()
        rows[0]["joined"] = "2026-01-05 10:00:00"                                   # 무료 기간 끝남
        nara_app.bizone.save_member_rows(rows)
        self.assertEqual(Client().post("/nara/api/renew", {"bizno": self.BIZ1}, headers={"Origin": "https://evil.example"})["status"], 403)
        self.assertEqual(self.renew({"bizno": self.BIZ1, "phone": "010-1234-5678", "plan": "주간"})["status"], 400)
        self.assertEqual(self.renew({"bizno": self.BIZ1, "phone": "010-9999-0000", "plan": "월간"})["status"], 404)
        sent = []
        with mock.patch.object(nara_app, "alert", lambda text, link=None: sent.append(text)):
            r = self.renew({"bizno": self.BIZ1, "phone": "01012345678", "plan": "월간"})["json"]
            self.assertEqual((r["ok"], r["state"], r["price"]), (True, "requested", 9900))
            r = self.renew({"bizno": self.BIZ1, "phone": "01012345678", "plan": "연간"}, ip="203.0.113.89")["json"]
            self.assertEqual((r["state"], r["no"]), ("pending", "1"))               # 대기 건은 요금제만 바뀜
        self.assertIn("연장신청", sent[0])
        rn = nara_app.bizone.renewal_rows()
        self.assertEqual([(x["no"], x["plan"], x["price"], x["status"]) for x in rn], [("1", "연간", "99,000", "대기")])
        a = self.admin()
        lst = a.get("/nara/api/admin/renewals")["json"]["renewals"]
        self.assertEqual((lst[0]["_curPlan"], lst[0]["_curStop"]), ("무료", "2026-02-05"))
        self.assertIn(" ~ ", lst[0]["_newPeriod"])
        r = a.post("/nara/api/admin/renewals/approve", {"no": "1"})["json"]
        self.assertTrue(r["ok"], r)
        m = self.rows()[0]
        self.assertEqual(m["plan"], "연간")
        self.assertEqual(m["until"], r["period"].split(" ~ ")[1])
        self.assertEqual(m["renewed"], nara_app.datetime.date.today().isoformat())             # 갱신일자 = 승인한 날
        self.assertEqual(m["joined"][:10], "2026-01-05")                                       # 가입일은 그대로
        am = a.get("/nara/api/admin/members")["json"]["members"][0]
        self.assertFalse(am["_expired"])                                                       # 다시 발송 대상
        self.assertEqual((am["_plan"], am["_lastDay"]), ("연간", m["until"]))
        self.assertEqual(a.post("/nara/api/admin/renewals/approve", {"no": "1"})["status"], 400)  # 두 번 승인 안 됨
        x = nara_app.bizone.renewal_rows()[0]
        self.assertEqual((x["status"], x["period"], x["handled_by"]), ("승인", r["period"], "admin"))
        # 이용종료일 직접 수정: 날짜 형식만
        f = {k: v for k, v in m.items() if k != "code"}
        self.assertEqual(a.post("/nara/api/admin/members/save", {"code": m["code"], "fields": dict(f, until="내일")})["status"], 400)
        self.assertTrue(a.post("/nara/api/admin/members/save", {"code": m["code"], "fields": dict(f, until="2027.3.1")})["json"]["ok"])
        self.assertEqual(self.rows()[0]["until"], "2027-03-01")
        self.assertEqual(a.post("/nara/api/admin/members/save", {"code": m["code"], "fields": dict(f, renewed="어제")})["status"], 400)
        self.assertTrue(a.post("/nara/api/admin/members/save", {"code": m["code"], "fields": dict(f, renewed="2026/12/3")})["json"]["ok"])
        self.assertEqual(self.rows()[0]["renewed"], "2026-12-03")

    def test_signup_paid_plan_pay_guide(self):
        """신청 때 월간·연간 → 무료 체험으로 시작 + 연장 신청 대기 + 입금 안내(계좌는 서버 설정) + 메일 (2026-12-08)"""
        import pay
        mails = []
        with mock.patch.object(pay, "send", lambda to, built: mails.append((to, built[0], built[1])) or ""):
            self.assertEqual(self.sign({"plan": "주간"})["status"], 400)
            r = self.sign({"plan": "연간", "include": "가, 나, 다, 라, 마"})["json"]          # 유료를 고르면 키워드 제한 없이 저장
            self.assertTrue(r["ok"], r)
            p = r["pay"]
            self.assertEqual((r["plan"], p["plan"], p["price"], p["total"], p["no"], p["ready"]), ("연간", "연간", 99000, 99000, "1", False))   # 요금은 부가세 포함
            self.assertNotIn("account", p)                                                # 계좌 미설정 → 담당자 안내
            m = self.rows()[0]
            self.assertTrue(nara_app.bizone.is_free(m.get("plan")))                       # 입금 전엔 무료 체험
            self.assertEqual(m["include"], "가, 나, 다, 라, 마")
            self.assertEqual([(x["plan"], x["status"]) for x in nara_app.bizone.renewal_rows()], [("연간", "대기")])
            self.assertIn("입금 안내", mails[-1][1])
            # 관리자 계좌 설정 → 다음 안내부터 계좌·기한
            a = self.admin()
            self.assertEqual(a.post("/nara/api/admin/pay/save", {"bank": "국민", "account": "계좌", "holder": "원픽"})["status"], 400)
            self.assertTrue(a.post("/nara/api/admin/pay/save", {"bank": "국민은행", "account": "123-45-678", "holder": "주식회사 원픽", "days": 5})["json"]["ready"])
            r = self.renew({"bizno": self.BIZ1, "phone": "01012345678", "plan": "월간"})["json"]
            self.assertEqual((r["state"], r["pay"]["account"], r["pay"]["total"], r["mailed"]), ("pending", "123-45-678", 9900, True))
            self.assertEqual(r["pay"]["due"], (nara_app.datetime.date.today() + nara_app.datetime.timedelta(days=5)).isoformat())
            self.assertIn("123-45-678", mails[-1][2])
            self.assertEqual(Client().get("/nara/api/admin/pay")["status"] in (401, 403), True)   # 설정은 관리자만
            # 무료로 고르면 입금 안내 없음 (다른 사업자) · 무료는 키워드 3개까지
            self.assertEqual(self.sign({"bizno": self.BIZ2, "phone": "010-2222-3333", "include": "가, 나, 다, 라"}, ip="203.0.113.6")["status"], 400)
            r = self.sign({"bizno": self.BIZ2, "phone": "010-2222-3333"}, ip="203.0.113.7")["json"]
            self.assertEqual((r["plan"], "pay" in r), ("무료", False))
            self.assertIn("연장신청", mails[-1][2])
            # 승인 → 이용 시작 메일
            r = a.post("/nara/api/admin/renewals/approve", {"no": "1"})["json"]
            self.assertEqual((r["ok"], r["mailed"]), (True, True))
            self.assertIn("월간 이용이 시작", mails[-1][1])

    def test_cancelled_member_cannot_renew(self):
        self.sign({})
        rows = self.rows()
        rows[0]["cancelled"] = "Y"
        nara_app.bizone.save_member_rows(rows)
        r = self.renew({"bizno": self.BIZ1, "phone": "010-1234-5678", "plan": "월간"})
        self.assertEqual(r["status"], 400)
        self.assertIn("서비스 신청", r["json"]["error"])


class TestSms(SignupBase):
    KEY, SECRET = "NCSABCDEFGH12345", "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"

    def fake(self, status=200, body=None):
        calls = []

        import sms

        def f(d, payload):
            calls.append({"auth": sms._auth(d), "payload": payload})
            return status, (body if body is not None else {"statusCode": "2000", "messageId": "M1"})
        f.calls = calls
        return f

    def test_config_and_send_to_expired_member(self):
        import sms
        self.sign({})
        a = self.admin()
        r = a.post("/nara/api/admin/members/sms", {"codes": ["000001"]})
        self.assertEqual(r["status"], 400)                                      # 설정 전
        self.assertEqual(a.post("/nara/api/admin/sms/save", {"api_key": self.KEY, "api_secret": "", "sender": "01011112222"})["status"], 400)
        r = a.post("/nara/api/admin/sms/save", {"api_key": self.KEY, "api_secret": self.SECRET, "sender": "010-1111-2222",
                                                 "template": "[원픽] {사업명} {이름}님 {중지일}부터 중지"})
        self.assertTrue(r["json"]["ok"], r["json"])
        st = a.get("/nara/api/admin/sms")["json"]
        self.assertNotIn(self.SECRET, json.dumps(st))                           # Secret 은 화면에 안 나옴
        self.assertNotIn(self.KEY, json.dumps(st))
        self.assertTrue(st["configured"] and st["hasSecret"])
        # 키·Secret 비우고 문구만 바꿔도 유지
        self.assertTrue(a.post("/nara/api/admin/sms/save", {"sender": "01011112222", "template": "[원픽] {사업명} {이름}님 {중지일}부터 중지"})["json"]["ok"])
        self.assertEqual(sms.load()["api_secret"], self.SECRET)
        rows = self.rows()
        rows[0]["joined"] = "2026-01-05 10:00:00"
        nara_app.bizone.save_member_rows(rows)
        fake = self.fake()
        with mock.patch.object(sms, "_post", fake):
            r = a.post("/nara/api/admin/members/sms", {"codes": ["000001", "999999"]})
        self.assertTrue(r["json"]["ok"], r["json"])
        self.assertEqual(r["json"]["sent"], 1)
        msg = fake.calls[0]["payload"]["message"]
        self.assertEqual((msg["to"], msg["from"]), ("01012345678", "01011112222"))
        self.assertEqual(msg["text"], "[원픽] 가나정보 홍길동님 2026-02-05부터 중지")
        self.assertRegex(fake.calls[0]["auth"], r"^HMAC-SHA256 apiKey=%s, date=\S+Z, salt=[0-9a-f]+, signature=[0-9a-f]{64}$" % self.KEY)
        m = a.get("/nara/api/admin/members")["json"]["members"][0]
        self.assertTrue(m["_smsAt"])                                            # 보낸 기록이 목록에 보임

    def test_send_error_hides_secret(self):
        import sms
        sms.save({"api_key": self.KEY, "api_secret": self.SECRET, "sender": "01011112222"})
        with mock.patch.object(sms, "_post", self.fake(401, {"errorCode": "InvalidAPIKey", "errorMessage": "bad %s" % self.SECRET})):
            with self.assertRaises(sms.SmsError) as cm:
                sms.send("010-9999-8888", "hi")
        self.assertIn("인증 실패", str(cm.exception))
        self.assertNotIn(self.SECRET, str(cm.exception))
        self.assertNotIn(self.SECRET, sms.load()["last_error"])
        with self.assertRaises(sms.SmsError):
            sms.send("02-123-4567", "hi")                                       # 휴대폰 번호만
        self.assertEqual(Client().get("/nara/data/sms.json")["status"], 404)


class TestTelegram(SignupBase):
    TOKEN = "1234567890:AAHabcdefghijklmnopqrstuvwxyz012345"

    def fake(self, updates=None, fail_send=False):
        calls = []

        def f(token, method, params=None):
            calls.append({"token": token, "method": method, "params": dict(params or {})})
            if method == "getMe":
                return {"id": 1, "username": "bizone_alert_bot", "first_name": "원픽 알림"}
            if method == "getUpdates":
                return [] if (params or {}).get("offset") else list(updates or [])
            if method == "sendMessage" and fail_send:
                raise nara_app.telegram.TelegramError("텔레그램 오류: Forbidden: bot was blocked by the user")
            return {"message_id": 7}
        f.calls = calls
        return f

    def start_update(self, code, chat_id=555, text=None):
        return {"update_id": 10, "message": {"chat": {"id": chat_id, "first_name": "홍", "last_name": "길동"},
                                             "text": text or "/start " + code}}

    def connect(self, a):
        fake = self.fake()
        with mock.patch.object(nara_app.telegram, "_call", fake):
            r = a.post("/nara/api/admin/telegram/token", {"token": self.TOKEN})["json"]
        self.assertTrue(r["ok"], r)
        code = r["link"].split("start=")[1]
        self.assertEqual(r["link"], "https://t.me/bizone_alert_bot?start=" + code)
        fake = self.fake([self.start_update("wrong", 999), self.start_update(code)])
        with mock.patch.object(nara_app.telegram, "_call", fake):
            r = a.post("/nara/api/admin/telegram/confirm")["json"]
        self.assertTrue(r["ok"], r)
        self.assertEqual(nara_app.telegram.load()["chat_id"], 555)                     # 코드를 보낸 채팅만
        self.assertIn("offset", [c for c in fake.calls if c["method"] == "getUpdates"][-1]["params"])
        return code

    def test_token_confirm_and_status(self):
        a = self.admin()
        self.assertEqual(a.post("/nara/api/admin/telegram/token", {"token": "nope"})["status"], 400)
        self.assertEqual(self.user(a).get("/nara/api/admin/telegram")["status"], 403)
        with mock.patch.object(nara_app.telegram, "_call", self.fake()):
            a.post("/nara/api/admin/telegram/token", {"token": self.TOKEN})
        with mock.patch.object(nara_app.telegram, "_call", self.fake([])):           # 아직 시작 안 누름
            r = a.post("/nara/api/admin/telegram/confirm")
        self.assertEqual(r["status"], 400)
        code = self.connect(a)
        s = a.get("/nara/api/admin/telegram")
        self.assertTrue(s["json"]["connected"])
        self.assertEqual((s["json"]["bot"], s["json"]["chatName"]), ("bizone_alert_bot", "홍 길동"))
        self.assertNotIn(self.TOKEN.encode(), s["body"])
        self.assertNotIn(code.encode(), s["body"])                                       # 연결 뒤엔 코드도 없어짐
        fake = self.fake()
        with mock.patch.object(nara_app.telegram, "_call", fake):
            self.assertTrue(a.post("/nara/api/admin/telegram/test")["json"]["ok"])
        sent = fake.calls[-1]
        self.assertEqual((sent["method"], sent["params"]["chat_id"]), ("sendMessage", 555))
        self.assertNotIn("reply_markup", sent["params"])                                 # 시험 환경 주소는 http → 버튼 없음
        with mock.patch.object(nara_app.telegram, "_call", fake):                        # 운영(https) 주소면 버튼
            nara_app.telegram.send("x", "https://blog.wonpick.dscloud.biz/nara/admin")
        self.assertIn("관리자 페이지", fake.calls[-1]["params"]["reply_markup"])
        self.assertTrue(a.post("/nara/api/admin/telegram/disconnect")["json"]["ok"])
        self.assertFalse(a.get("/nara/api/admin/telegram")["json"]["connected"])

    def test_notify_on_signup_and_cancel(self):
        a = self.admin()
        self.connect(a)
        fake = self.fake()
        with mock.patch.object(nara_app.telegram, "_call", fake):
            self.assertTrue(self.sign({})["json"]["ok"])
            Client("203.0.113.9").post("/nara/api/cancel", {"bizno": self.BIZ1, "phone": "01012345678"}, headers=self.ORIGIN)
        texts = [c["params"]["text"] for c in fake.calls if c["method"] == "sendMessage"]
        self.assertEqual(len(texts), 2)
        self.assertIn("새 서비스 신청", texts[0])
        self.assertIn("해지신청 접수", texts[1])

    def test_resend_signup_notice(self):
        self.sign({"exclude": "청소"})
        a = self.admin()
        self.connect(a)
        fake = self.fake()
        with mock.patch.object(nara_app.telegram, "_call", fake):
            self.assertTrue(a.post("/nara/api/admin/members/notify", {"code": "000001"})["json"]["ok"])
            self.assertEqual(a.post("/nara/api/admin/members/notify", {"code": "999999"})["status"], 404)
        text = fake.calls[-1]["params"]["text"]
        for part in ("새 서비스 신청", "가나정보 · 홍길동 010-1234-5678", "구분: 용역 · 사전규격 Y", "포함: 정보화, 유지보수",
                     "제외: 청소", "회원번호 000001"):
            self.assertIn(part, text)
        self.assertEqual(self.user(a).post("/nara/api/admin/members/notify", {"code": "000001"})["status"], 403)
        with mock.patch.object(nara_app.telegram, "_call", fake):                        # 해지 알림 (기록은 안 바뀜)
            self.assertTrue(a.post("/nara/api/admin/members/notify", {"code": "000001", "kind": "cancel"})["json"]["ok"])
            self.assertEqual(a.post("/nara/api/admin/members/notify", {"code": "000001", "kind": "x"})["status"], 400)
        text = fake.calls[-1]["params"]["text"]
        self.assertIn("해지신청 접수", text)
        self.assertIn("가나정보 (000001) · 123-45-67891", text)
        self.assertNotIn("접수 ", text.split("\n")[-1].replace("승인해 주세요", ""))
        self.assertEqual(nara_app.bizone.cancel_rows(self.dir), [])

    def otp_from(self, fake):
        import re as _re
        text = [c for c in fake.calls if c["method"] == "sendMessage"][-1]["params"]["text"]
        self.assertIn("인증번호", text)
        return _re.search(r"\b(\d{6})\b", text).group(1)

    def test_admin_login_needs_telegram_otp_from_outside(self):
        a = self.admin()                                                       # admin / admin1234 (내부망에서 설정)
        self.user(a)                                                           # kim / kimpass123 (일반)
        cred = {"username": "admin", "password": "admin1234"}
        out = Client("1.2.3.50")
        r = out.post("/nara/api/login", cred)                                 # 텔레그램 연결 전 → 비밀번호만
        self.assertTrue(r["json"]["ok"])
        self.connect(a)
        out = Client("1.2.3.50")
        fake = self.fake()
        with mock.patch.object(nara_app.telegram, "_call", fake):
            r = out.post("/nara/api/login", cred)
        self.assertEqual((r["json"]["ok"], r["json"].get("otp")), (False, True))
        self.assertNotIn("NARASID", out.cookies)                               # 아직 로그인 아님
        code = self.otp_from(fake)
        self.assertIn("1.2.3.50", [c for c in fake.calls if c["method"] == "sendMessage"][-1]["params"]["text"])
        wrong = "%06d" % ((int(code) + 1) % 10 ** 6)
        r = out.post("/nara/api/login", dict(cred, otp=wrong))
        self.assertEqual(r["status"], 401)
        self.assertTrue(r["json"].get("otp"))
        r = out.post("/nara/api/login", dict(cred, otp=code))
        self.assertTrue(r["json"]["ok"], r["json"])
        self.assertIn("NARASID", out.cookies)
        self.assertEqual(out.get("/nara/admin")["status"], 200)
        self.assertEqual(out.post("/nara/api/login", dict(cred, otp=code))["status"], 401)   # 같은 번호 재사용 불가
        # 비밀번호가 틀리면 인증번호를 보내지 않음
        fake2 = self.fake()
        with mock.patch.object(nara_app.telegram, "_call", fake2):
            self.assertEqual(Client("1.2.3.51").post("/nara/api/login", dict(cred, password="nope1234"))["status"], 401)
        self.assertEqual([c for c in fake2.calls if c["method"] == "sendMessage"], [])
        # 내부망·일반 사용자는 인증번호 없이
        self.assertTrue(Client("192.168.0.9").post("/nara/api/login", cred)["json"]["ok"])
        self.assertTrue(Client("1.2.3.52").post("/nara/api/login", {"username": "kim", "password": "kimpass123"})["json"]["ok"])

    def test_otp_tries_and_send_failure(self):
        a = self.admin()
        self.connect(a)
        cred = {"username": "admin", "password": "admin1234"}
        fake = self.fake()
        with mock.patch.object(nara_app.telegram, "_call", fake):
            Client("1.2.3.60").post("/nara/api/login", cred)
        code = self.otp_from(fake)
        for i in range(5):                                                      # 5번 틀리면 그 번호는 폐기
            c = Client("1.2.3.%d" % (61 + i))
            c.post("/nara/api/login", dict(cred, otp="%06d" % ((int(code) + 1 + i) % 10 ** 6)))
        self.assertEqual(Client("1.2.3.70").post("/nara/api/login", dict(cred, otp=code))["status"], 401)
        with mock.patch.object(nara_app.telegram, "_call", self.fake(fail_send=True)):
            r = Client("1.2.3.71").post("/nara/api/login", cred)
        self.assertEqual(r["status"], 503)
        self.assertIn("보내지 못했습니다", r["json"]["error"])

    def test_signup_ok_when_telegram_fails(self):
        a = self.admin()
        self.connect(a)
        with mock.patch.object(nara_app.telegram, "_call", self.fake(fail_send=True)):
            self.assertTrue(self.sign({})["json"]["ok"])
        self.assertIn("blocked", a.get("/nara/api/admin/telegram")["json"]["lastError"])

    def test_error_hides_token(self):
        import urllib.error
        tok = self.TOKEN

        def boom(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "x", {}, io.BytesIO(
                json.dumps({"ok": False, "error_code": 400, "description": "bad " + tok}).encode()))
        with mock.patch.object(nara_app.telegram.urllib.request, "urlopen", boom):
            with self.assertRaises(nara_app.telegram.TelegramError) as cm:
                nara_app.telegram._call(tok, "getMe")
        self.assertNotIn(tok, str(cm.exception))


class TestReport(Base):
    AWARD = "15129397"

    def setUp(self):
        super().setUp()
        write_key(FAKE_KEY)
        src = os.path.join(NARA, "data", "specs", self.AWARD + ".json")
        if not os.path.exists(src):
            self.skipTest("낙찰정보서비스 명세 캐시 없음")
        shutil.copy2(src, os.path.join(TMP, "specs", self.AWARD + ".json"))
        core.save_apis([PK, self.AWARD])
        self.dir = os.path.join(TMP, "bizone")
        os.makedirs(self.dir)
        self.p = mock.patch.object(nara_app.bizone, "FOLDER", self.dir)
        self.p.start()
        self.b = nara_app.bizone
        self.r = nara_app.report
        self.b.write_members(os.path.join(self.dir, "members.xlsx"), [
            {"name": "가나정보", "bizno": "123-45-67891", "include": "정보화, 홈페이지", "exclude": "청소", "plan": "연간"},
            {"name": "월간사", "include": "정보화", "plan": "월간"},
            {"name": "물품사", "include": "노트북", "kinds": "물품", "plan": "연간", "active": "N"}])

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def fake(self):
        """개찰일 하루에 용역 3건 — 기간 안 날짜마다 만들어 줌"""
        import datetime as dt
        calls = []

        def f(base, op, params, key, page, rows):
            calls.append({"op": op, "div": params.get("inqryDiv"), "bgn": params["inqryBgnDt"], "end": params["inqryEndDt"]})
            d = dt.datetime.strptime(params["inqryBgnDt"][:8], "%Y%m%d").date()
            e = dt.datetime.strptime(params["inqryEndDt"][:8], "%Y%m%d").date()
            items = []
            while d <= e and "Servc" in op:
                s = d.strftime("%Y-%m-%d")
                n = d.strftime("%Y%m%d")
                items += [
                    {"bidNtceNo": "A%s1" % n, "bidNtceOrd": "000", "bidNtceNm": "정보화 시스템 유지보수", "prtcptCnum": "12",
                     "bidwinnrNm": "가나정보", "bidwinnrBizno": "1234567891", "sucsfbidAmt": "100000000",
                     "sucsfbidRate": "88.5", "rlOpengDt": s + " 10:00:00", "dminsttNm": "가시청"},
                    {"bidNtceNo": "A%s2" % n, "bidNtceOrd": "000", "bidNtceNm": "청사 청소 용역", "prtcptCnum": "30",
                     "bidwinnrNm": "청소왕", "bidwinnrBizno": "2222222222", "sucsfbidAmt": "5000000",
                     "sucsfbidRate": "87.7", "rlOpengDt": s + " 11:00:00", "dminsttNm": "나군청"},
                    {"bidNtceNo": "A%s3" % n, "bidNtceOrd": "000", "bidNtceNm": "홈페이지 고도화", "prtcptCnum": "1",
                     "bidwinnrNm": "다라소프트", "bidwinnrBizno": "3333333333", "sucsfbidAmt": "30000000",
                     "sucsfbidRate": "95.2", "rlOpengDt": s + " 14:00:00", "dminsttNm": "가시청"}]
                d += dt.timedelta(days=1)
            return {"ok": True, "url": "x", "status": 200, "resultCode": "00", "resultMsg": "OK", "totalCount": len(items),
                    "pageNo": page, "numOfRows": rows, "items": items}
        f.calls = calls
        return f

    def member(self, name="가나정보"):
        ms, _ = self.b.load_members(self.dir)
        m = next(x for x in ms if x["name"] == name)
        rec = next(x for x in self.b.member_rows(self.dir) if x["code"] == m["code"])
        return m, rec

    def sheets(self, path):
        import zipfile
        import re as _re
        out = {}
        with zipfile.ZipFile(path) as z:
            names = _re.findall(r'<sheet name="([^"]+)"', z.read("xl/workbook.xml").decode())
            for i, n in enumerate(names, 1):
                xml = z.read("xl/worksheets/sheet%d.xml" % i).decode()
                out[html.unescape(n)] = [[html.unescape(a or b) for a, b in _re.findall(r"<t[^>]*>(.*?)</t>|<v>(.*?)</v>", row)]
                                         for row in _re.findall(r"<row [^>]*>(.*?)</row>", xml)]
        return out

    def test_build_and_cache(self):
        import datetime as dt
        m, rec = self.member()
        fake = self.fake()
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            fname, s = self.r.build(m, rec, "202611", self.dir, dt.date(2026, 12, 10), budget=None)
        self.assertEqual(fname, "202611_000001_report.xlsx")
        self.assertTrue(all(c["div"] == "2" for c in fake.calls))                 # 개찰일시 기준
        for c in fake.calls:                                                      # 7일 이하로 나눔, 오늘 이후 없음
            a, b = dt.datetime.strptime(c["bgn"][:8], "%Y%m%d"), dt.datetime.strptime(c["end"][:8], "%Y%m%d")
            self.assertLess((b - a).days, 7)
            self.assertLess(c["end"][:8], "20261210")
        self.assertEqual(min(c["bgn"] for c in fake.calls), "202606010000")       # 6개월 추이
        # 11월 30일 × (정보화 1 + 홈페이지 1, 청소 제외) = 60건, 우리 회사(가나정보) 30건
        self.assertEqual((s["count"], s["mine"], s["incomplete"]), (60, 30, False))
        sh = self.sheets(os.path.join(self.dir, "000001", "reports", fname))
        self.assertEqual(list(sh), ["요약", "낙찰률 분포", "월별 추이", "낙찰업체 TOP", "수요기관 TOP", "주요 발주기관", "낙찰 목록"])
        ag = sh["주요 발주기관"][2]                                                # 6~11월 183일 × 2건 (청소 제외 → 나군청 없음)
        self.assertEqual(ag[1:4], ["가시청", "366", "23790000000"])
        self.assertEqual(ag[7], "50")                                             # 단독응찰 비율 (홈페이지 건 1곳)
        self.assertEqual(len(sh["주요 발주기관"]), 3)
        summ = {r[0]: r[1] for r in sh["요약"][2:] if len(r) == 2}
        self.assertEqual(summ["낙찰 건수"], "60건")
        self.assertEqual(summ["평균 낙찰률"], "91.85%")                            # (88.5+95.2)/2
        self.assertEqual(summ["단독 응찰(1곳) 건수"], "30건")
        self.assertIn("30건", summ["우리 회사 낙찰"])
        self.assertEqual(len(sh["낙찰 목록"]) - 2, 60)
        self.assertEqual(sh["낙찰업체 TOP"][2][:4], ["1", "가나정보", "1234567891", "30"])
        self.assertEqual(sh["수요기관 TOP"][2][:3], ["1", "가시청", "60"])
        self.assertEqual([r[0] for r in sh["월별 추이"][2:]], ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"])
        # 다시 만들면: 확정 전(개찰 후 14일 안에 받은) 11/27~30 만 다시 받음
        fake2 = self.fake()
        with mock.patch.object(nara_app, "_orig_call_api", fake2):
            self.r.build(m, rec, "202611", self.dir, dt.date(2026, 12, 10), budget=None)
        self.assertTrue(fake2.calls)
        self.assertTrue(all(c["bgn"][:8] >= "20261127" for c in fake2.calls), fake2.calls)

    def test_budget_and_incomplete(self):
        import datetime as dt
        m, rec = self.member()
        fake = self.fake()
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            _, s = self.r.build(m, rec, "202611", self.dir, dt.date(2026, 12, 10), budget=2)
        self.assertEqual(len(fake.calls), 2)
        self.assertTrue(s["incomplete"])                    # 최근 구간부터 2번만 → 11월 앞부분 없음
        self.assertIn("수집 전", self.sheets(os.path.join(self.dir, "000001", "reports", s["file"]))["요약"][14][1])

    def test_daily_annual_only_once(self):
        import datetime as dt
        fake = self.fake()
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            r = self.r.daily(dt.datetime(2026, 12, 3, 20, 0), self.dir)        # 5일 전: 데이터만 모음
            self.assertEqual(r["reports"], [])
            self.assertGreater(r["calls"], 0)
            r = self.r.daily(dt.datetime(2026, 12, 6, 20, 0), self.dir)
            self.assertEqual([(x["code"], x["month"]) for x in r["reports"]], [("000001", "202611")])   # 연간·사용 중만
            r = self.r.daily(dt.datetime(2026, 12, 7, 20, 0), self.dir)        # 같은 달은 한 번만
            self.assertEqual(r["reports"], [])
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "000001", "reports", "202611_000001_report.xlsx")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "000002", "reports")))
        self.assertTrue(all("Servc" in c["op"] for c in fake.calls))          # 사용 중 회원의 구분(용역)만 수집

    def test_admin_api(self):
        a = self.admin()
        u = self.user(a)
        self.assertEqual(u.get("/nara/api/admin/reports")["status"], 403)
        r = a.get("/nara/api/admin/reports")["json"]
        self.assertTrue(r["ok"] and r["registered"])
        self.assertEqual([(m["code"], m["plan"]) for m in r["members"]], [("000001", "연간"), ("000002", "월간"), ("000003", "연간")])
        fake = self.fake()
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            r = a.post("/nara/api/admin/reports/make", {"code": "000002", "month": "202611"})["json"]   # 연간 아니어도 수동 생성 가능
        self.assertTrue(r["ok"], r)
        self.assertLessEqual(len(fake.calls), nara_app.report.WEB_BUDGET)
        self.assertEqual(a.post("/nara/api/admin/reports/make", {"code": "000002", "month": "2026-11"})["status"], 400)
        self.assertEqual(a.post("/nara/api/admin/reports/make", {"code": "999999", "month": "202611"})["status"], 404)
        files = a.get("/nara/api/admin/reports")["json"]["members"][1]["files"]
        self.assertEqual([f["name"] for f in files], ["202611_000002_report.xlsx"])
        r = a.get("/nara/api/admin/reports/file?c=000002&f=202611_000002_report.xlsx")
        self.assertEqual(r["status"], 200)
        self.assertTrue(r["body"].startswith(b"PK"))
        for bad in ("c=000002&f=../members.xlsx", "c=000001&f=202611_000002_report.xlsx", "c=..&f=x"):
            self.assertEqual(a.get("/nara/api/admin/reports/file?" + bad)["status"], 404)
        self.assertEqual(u.get("/nara/api/admin/reports/file?c=000002&f=202611_000002_report.xlsx")["status"], 403)


# ----------------------------------------------------------------------- 주간 업종별 공고 글
class TestWeekly(Base):
    def raw(self):
        os.makedirs(os.path.join(TMP, "bids"), exist_ok=True)
        os.makedirs(os.path.join(TMP, "prespec"), exist_ok=True)

        def bid(no, name, dt, amt, ord_="000", kind="등록공고"):
            return {"_구분": "용역", "bidNtceNo": no, "bidNtceOrd": ord_, "bidNtceNm": name, "bidNtceDt": dt, "ntceKindNm": kind,
                    "dminsttNm": "테스트시청", "asignBdgtAmt": str(amt), "bidClseDt": "2026-12-10 10:00:00",
                    "bidNtceDtlUrl": "https://www.g2b.go.kr/x?no=" + no}
        bids = [bid("R1", "본관 청소 용역", "2026-11-30 09:00:00", 300000000),
                bid("R1", "본관 청소 용역(정정)", "2026-12-01 09:00:00", 310000000, "001"),   # 같은 공고 → 최신 차수만
                bid("R2", "<b>환경미화</b> 위탁", "2026-12-02 09:00:00", 50000000),
                bid("R3", "청소년 수련관 운영", "2026-12-02 09:00:00", 90000000),            # 제외 단어
                bid("R4", "청사 청소 용역", "2026-12-03 09:00:00", 70000000, kind="취소공고"),  # 취소공고 제외
                bid("R5", "다음주 청소 용역", "2026-12-08 09:00:00", 80000000),              # 다른 주
                bid("R6", "정보시스템 유지보수", "2026-12-04 09:00:00", 900000000)]
        pres = [{"_구분": "용역", "bfSpecRgstNo": "P1", "prdctClsfcNoNm": "청사 미화 용역", "rcptDt": "2026-12-01 10:00:00",
                 "rlDminsttNm": "테스트구청", "asignBdgtAmt": "120000000", "opninRgstClseDt": "2026-12-06 18:00:00"}]
        with open(os.path.join(TMP, "bids", "20261201.json"), "w", encoding="utf-8") as f:
            json.dump({"items": bids[:3]}, f, ensure_ascii=False)
        with open(os.path.join(TMP, "bids", "20261208.json"), "w", encoding="utf-8") as f:
            json.dump({"items": bids[3:]}, f, ensure_ascii=False)
        with open(os.path.join(TMP, "prespec", "20261202.json"), "w", encoding="utf-8") as f:
            json.dump({"items": pres}, f, ensure_ascii=False)

    def test_generate_and_site(self):
        import weekly
        self.raw()
        self.assertEqual(weekly.krw(1660000000), "16억 6,000만원")
        self.assertEqual(weekly.krw(8000000), "800만원")
        self.assertEqual(weekly.week_label(weekly.monday(__import__("datetime").date(2026, 12, 3))), ("12월 1주차", 2026))
        r = weekly.generate("20261202")                          # 아무 날이나 → 그 주 월요일
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["week"], r["label"], r["warning"]), ("20261130", "2026년 12월 1주차", ""))
        posts = {p["slug"]: p for p in weekly.load_week_posts("20261130")["posts"]}
        self.assertEqual(len(posts), len(weekly.SECTORS))
        c = posts["clean"]
        self.assertEqual([b["title"] for b in c["bids"]], ["본관 청소 용역(정정)", "<b>환경미화</b> 위탁"])
        self.assertEqual(c["counts"], {"bids": 2, "pre": 1, "total": 360000000})
        self.assertEqual(posts["it"]["counts"]["bids"], 1)
        h = weekly.blog_html(c)
        self.assertIn("&lt;b&gt;환경미화", h)                   # 공고명은 이스케이프
        self.assertNotIn("<b>환경미화", h)
        self.assertIn('href="https://www.g2b.go.kr/x?no=R1"', h)
        self.assertIn("3억 1,000만원", h)
        self.assertIn("조달 위클리", h)                           # 신문형 제호·호수(2026-11-30 주 = 제1호)
        self.assertIn("제1호", h)
        self.assertEqual(weekly.issue_no("20261214"), 3)
        site = os.environ["NARA_SITE"]
        names = sorted(os.listdir(site))
        self.assertIn("index.html", names)
        self.assertIn("20261130-clean.html", names)
        with open(os.path.join(site, "20261130-clean.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn('<link rel="canonical" href="https://wonpick.kr/weekly/20261130-clean.html">', page)
        self.assertNotIn("<b>환경미화", page)
        # 검색엔진용: 대표 이미지·기사 구조화 데이터(JSON 으로 읽힘)
        self.assertIn('<meta property="og:image" content="https://wonpick.kr/og-image.png">', page)
        self.assertIn('<meta property="og:type" content="article">', page)
        ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page).group(1))
        self.assertEqual(ld["@type"], "NewsArticle")
        self.assertEqual(ld["datePublished"], "2026-12-07")
        self.assertEqual(ld["mainEntityOfPage"], "https://wonpick.kr/weekly/20261130-clean.html")
        with open(os.path.join(site, "index.html"), encoding="utf-8") as f:
            self.assertIn('href="20261130-clean.html"', f.read())
        with open(os.path.join(site, "sitemap.xml"), encoding="utf-8") as f:
            sm = f.read()
        self.assertIn("<loc>https://wonpick.kr/weekly/</loc>", sm)
        self.assertIn("<loc>https://wonpick.kr/weekly/20261130-clean.html</loc>", sm)
        self.assertNotIn("20261130-clean.html.", sm)
        import xml.etree.ElementTree as ET
        self.assertGreater(len(ET.fromstring(sm)), 1)                # 올바른 XML
        with self.assertRaises(ValueError):
            weekly.generate("20990105")

    def test_week_summary(self):
        """카드뉴스용 그 주 전체 요약: 업종 구분 없는 건수·최대 공고·다음 주 마감·최대 사전규격 (2026-12-07)"""
        import weekly
        self.raw()
        weekly.generate("20261130", site=False)
        s = weekly.load_week_posts("20261130")["summary"]
        self.assertEqual((s["bids"], s["pre"], s["kinds"]), (4, 1, ["용역"]))   # 취소·다른 주 빼고, 차수는 최신 하나
        self.assertEqual([b["title"] for b in s["top"]][:2], ["정보시스템 유지보수", "본관 청소 용역(정정)"])
        self.assertEqual((s["top"][0]["sector"], s["top"][1]["sector"]), ("정보화·SW", "청소·미화"))
        self.assertEqual((s["dueFrom"], s["dueTo"], len(s["due"])), ("2026-12-07", "2026-12-11", 4))  # 마감 12-10 → 발행 주 안
        self.assertEqual((s["preTop"][0]["title"], s["preTop"][0]["sector"]), ("청사 미화 용역", "청소·미화"))
        # 단가계약·마감이 아주 먼 공고는 TOP 에서 뺌
        mon = __import__("datetime").date(2026, 11, 30)
        far = {"_구분": "용역", "bidNtceNm": "단가 공고", "asignBdgtAmt": "9000000000", "bidClseDt": "2030-01-01 10:00:00"}
        ok = {"_구분": "용역", "bidNtceNm": "보통 공고", "asignBdgtAmt": "100000000", "bidClseDt": "2026-12-20 10:00:00"}
        unit = dict(ok, bidNtceNm="단가계약 공고", asignBdgtAmt="5000000000", cntrctCnclsMthdNm="제한경쟁(단가계약)")
        huge = dict(ok, bidNtceNm="입력 오류 공고", asignBdgtAmt="1780000000000")
        titled = dict(ok, bidNtceNm="청사 청소 용역(단가계약)", asignBdgtAmt="3000000000")
        s2 = weekly.week_summary(mon, [far, ok, unit, huge, titled], [])
        self.assertEqual(([b["title"] for b in s2["top"]], s2["bids"], s2["due"]), (["보통 공고"], 5, []))
        # 예전에 만든 주(summary 없음)도 쇼츠·카드뉴스 API 는 원본에서 계산해 줌
        obj = weekly.load_week_posts("20261130")
        del obj["summary"]
        weekly.bizone._jwrite(weekly._week_path("20261130"), obj)
        self.assertEqual(weekly.bot_week("20261130")["summary"]["bids"], 4)

    def test_admin_api_and_posted(self):
        self.raw()
        a = self.admin()
        u = self.user(a)
        self.assertEqual(u.get("/nara/api/admin/weekly")["status"], 403)
        r = a.get("/nara/api/admin/weekly")["json"]
        self.assertEqual((r["ok"], r["weeks"], r["next"]), (True, [], None))
        self.assertEqual(a.post("/nara/api/admin/weekly/make", {"week": "2026-11-30"})["status"], 400)
        r = a.post("/nara/api/admin/weekly/make", {"week": "20261130"})["json"]
        self.assertTrue(r["ok"], r)
        r = a.get("/nara/api/admin/weekly")["json"]
        self.assertEqual(r["weeks"][0]["label"], "2026년 12월 1주차")
        self.assertEqual(r["next"], {"week": "20261130", "slug": "it"})       # 업종 순서대로, 공고 0건 업종은 건너뜀
        p = a.get("/nara/api/admin/weekly/post?w=20261130&s=clean")["json"]
        self.assertTrue(p["ok"])
        self.assertIn("청소", p["text"])
        self.assertEqual(a.get("/nara/api/admin/weekly/post?w=../x&s=clean")["status"], 404)
        self.assertTrue(a.post("/nara/api/admin/weekly/posted", {"week": "20261130", "slug": "it", "posted": True, "url": "https://blog.naver.com/x/1"})["json"]["ok"])
        self.assertEqual(a.get("/nara/api/admin/weekly")["json"]["next"], {"week": "20261130", "slug": "clean"})
        a.post("/nara/api/admin/weekly/make", {"week": "20261130"})            # 다시 만들어도 게시 표시 유지
        self.assertEqual(a.get("/nara/api/admin/weekly")["json"]["next"]["slug"], "clean")
        self.assertEqual(a.post("/nara/api/admin/weekly/posted", {"week": "20261130", "slug": "nope", "posted": True})["status"], 404)

    def test_blogbot_token(self):
        """PC 블로그 자동 입력 도구: 관리자가 발급한 토큰으로만 다음 글 받기·게시 기록"""
        self.raw()
        a = self.admin()
        a.post("/nara/api/admin/weekly/make", {"week": "20261130"})
        c = Client()
        self.assertEqual(c.get("/nara/api/blogbot/next")["status"], 401)              # 토큰 없음
        tok = a.post("/nara/api/admin/weekly/bot-token")["json"]["token"]
        self.assertTrue(tok.startswith("bzb_"))
        self.assertNotIn(tok, json.dumps(a.get("/nara/api/admin/weekly")["json"]))     # 원문은 발급 응답에서만
        bad = {"Authorization": "Bearer " + tok + "x"}
        good = {"Authorization": "Bearer " + tok}
        self.assertEqual(c.get("/nara/api/blogbot/next", headers=bad)["status"], 401)
        r = c.get("/nara/api/blogbot/next", headers=good)["json"]
        self.assertEqual((r["next"]["week"], r["next"]["slug"]), ("20261130", "it"))
        self.assertIn("<table", r["next"]["html"])
        self.assertEqual(c.get("/nara/api/blogbot/week")["status"], 401)              # 쇼츠용 한 주 데이터
        w = c.get("/nara/api/blogbot/week", headers=good)["json"]["week"]
        self.assertEqual((w["week"], w["posts"][0]["slug"]), ("20261130", "it"))
        self.assertTrue(len(w["posts"][0]["bids"]) <= 5 and "url" not in w["posts"][0]["bids"][0])
        self.assertEqual(c.get("/nara/api/blogbot/week?week=20261130", headers=good)["json"]["week"]["week"], "20261130")
        self.assertEqual(c.get("/nara/api/blogbot/week?week=19990104", headers=good)["status"], 404)
        self.assertEqual(c.get("/nara/api/blogbot/week?week=../x", headers=good)["status"], 404)
        r = c.get("/nara/api/blogbot/next?skip=20261130/it", headers=good)["json"]   # 임시저장한 글 건너뛰기
        self.assertEqual((r["next"]["week"], r["next"]["slug"]), ("20261130", "clean"))
        r = c.get("/nara/api/blogbot/next?skip=20261130/it,20261130/clean", headers=good)["json"]
        self.assertNotIn((r["next"] or {}).get("slug"), ("it", "clean"))
        self.assertEqual(c.post("/nara/api/blogbot/posted", {"week": "20261130", "slug": "it", "url": "https://evil.example/x"}, headers=good)["status"], 400)
        r = c.post("/nara/api/blogbot/posted", {"week": "20261130", "slug": "it", "url": "https://blog.naver.com/x/224000000001"}, headers=good)["json"]
        self.assertEqual(r["next"], {"week": "20261130", "slug": "clean"})
        w = a.get("/nara/api/admin/weekly")["json"]
        self.assertTrue(w["bot"]["has"] and w["bot"]["used"])
        it = next(p for p in w["weeks"][0]["posts"] if p["slug"] == "it")
        self.assertEqual(it["blogUrl"], "https://blog.naver.com/x/224000000001")
        import telegram                                                                # PC 자동 임시저장 결과 → 텔레그램
        sent = []
        orig, telegram.notify = telegram.notify, lambda text, link_url=None: sent.append(text) or True
        try:
            nara_app.BOT_NOTIFY.clear()
            self.assertEqual(c.post("/nara/api/blogbot/notify", {"text": "x"})["status"], 401)
            self.assertEqual(c.post("/nara/api/blogbot/notify", {"text": "  "}, headers=good)["status"], 400)
            r = c.post("/nara/api/blogbot/notify", {"text": "임시저장 3개\x07" + "가" * 900}, headers=good)["json"]
            self.assertTrue(r["ok"] and r["sent"])
            self.assertTrue(sent[0].startswith("[원픽 블로그] 임시저장 3개가") and len(sent[0]) <= 620)
            for _ in range(5):
                c.post("/nara/api/blogbot/notify", {"text": "y"}, headers=good)
            self.assertEqual(c.post("/nara/api/blogbot/notify", {"text": "z"}, headers=good)["status"], 429)
        finally:
            telegram.notify = orig
            nara_app.BOT_NOTIFY.clear()
        a.post("/nara/api/admin/weekly/bot-token")                                     # 다시 발급 → 옛 토큰 무효
        self.assertEqual(c.get("/nara/api/blogbot/next", headers=good)["status"], 401)

    def test_finished_week_only(self):
        """진행 중인 주는 PC 자동 임시저장·쇼츠 기본값에서 뺌 (2026-12-07 주중에 만든 주가 덜 모인 숫자로 올라간 일 이후)"""
        import datetime as dt
        import weekly
        self.assertFalse(weekly.finished("20261130", dt.date(2026, 12, 6)))   # 일요일까지는 진행 중
        self.assertTrue(weekly.finished("20261130", dt.date(2026, 12, 7)))
        self.assertFalse(weekly.finished("../x"))
        posts = [{"slug": "it", "counts": {"bids": 3}, "blogPosted": ""}]
        weeks = [{"week": "20991228", "posts": posts}, {"week": "20261130", "posts": posts}]
        self.assertEqual(weekly.next_to_post(weeks)["week"], "20991228")                 # 관리자 화면은 그대로
        self.assertEqual(weekly.next_to_post(weeks, done_only=True)["week"], "20261130")  # PC 자동 저장은 끝난 주만

    def test_promo_status(self):
        """📣 홍보 현황: PC 보고 → 관리자 화면, 다시 실행 명령, 미리보기 나눠 올리기·Range, 올림 표시, 월요일 점검표"""
        import datetime as dt
        import promo
        import telegram
        self.raw()
        a = self.admin()
        a.post("/nara/api/admin/weekly/make", {"week": "20261130"})
        good = {"Authorization": "Bearer " + a.post("/nara/api/admin/weekly/bot-token")["json"]["token"]}
        c = Client()
        self.assertEqual(c.post("/nara/api/blogbot/status", {"step": "blog", "ok": True})["status"], 401)
        self.assertEqual(c.post("/nara/api/blogbot/status", {"step": "rm -rf"}, headers=good)["status"], 400)
        r = c.post("/nara/api/blogbot/status", {"step": "blog", "ok": False, "code": 2, "msg": "로그인 필요", "login": "need",
                                                 "drafts": ["20261130/clean"]}, headers=good)["json"]
        self.assertTrue(r["ok"])
        c.post("/nara/api/blogbot/status", {"step": "shorts", "ok": False, "code": 1, "msg": "줄1\nffmpeg 없음\n", "week": "20261130", "made": 0}, headers=good)
        ov = a.get("/nara/api/admin/promo")["json"]
        self.assertEqual(ov["pc"]["login"], "need")
        w = ov["weeks"][0]
        self.assertEqual((w["week"], w["finished"], w["blog"]["drafted"]), ("20261130", True, 1))
        texts = " / ".join(p["text"] for p in ov["problems"])
        self.assertIn("로그인", texts)
        self.assertIn("ffmpeg 없음", texts)                                       # 실패 마지막 줄
        self.assertNotIn("블로그 임시저장 실패", texts)                           # 로그인 풀림(2)은 따로 한 번만
        self.assertEqual(Client().get("/nara/api/admin/promo")["status"], 401)   # 관리자만
        # 다시 실행 명령: 관리자가 남김 → PC가 가져감(한 번만) → 끝 보고
        self.assertEqual(c.get("/nara/api/blogbot/command", headers=good)["json"]["command"], None)
        self.assertEqual(a.post("/nara/api/admin/promo/run", {"action": "format c:"})["status"], 400)
        cmd = a.post("/nara/api/admin/promo/run", {"action": "shorts", "force": True})["json"]["command"]
        self.assertEqual((cmd["state"], cmd["force"]), ("wait", True))
        got = c.get("/nara/api/blogbot/command", headers=good)["json"]["command"]
        self.assertEqual((got["id"], got["state"]), (cmd["id"], "run"))
        self.assertIsNone(c.get("/nara/api/blogbot/command", headers=good)["json"]["command"])
        self.assertEqual(a.post("/nara/api/admin/promo/run", {"action": "all"})["status"], 400)   # 실행 중엔 또 못 남김
        self.assertFalse(c.post("/nara/api/blogbot/command", {"id": "nope", "ok": True}, headers=good)["json"]["ok"])
        self.assertTrue(c.post("/nara/api/blogbot/command", {"id": cmd["id"], "ok": True, "msg": "9개"}, headers=good)["json"]["ok"])
        self.assertEqual(a.get("/nara/api/admin/promo")["json"]["command"]["state"], "done")
        a.post("/nara/api/admin/promo/run", {"action": "blog"})
        self.assertEqual(a.post("/nara/api/admin/promo/cancel")["json"]["command"]["state"], "cancel")
        self.assertIsNone(c.get("/nara/api/blogbot/command", headers=good)["json"]["command"])
        # 미리보기: 날 바이트를 나눠 올림 (JSON 아님)
        data = bytes(range(256)) * 10
        up = lambda f, off, chunk, total=len(data), w="20261130": c.req(
            "POST", "/nara/api/blogbot/upload?w=%s&f=%s&off=%d&total=%d" % (w, f, off, total), headers=good, body=None) \
            if chunk is None else self._raw(c, "/nara/api/blogbot/upload?w=%s&f=%s&off=%d&total=%d" % (w, f, off, total), chunk, good)
        self.assertEqual(up("../x.mp4", 0, data[:10])["status"], 400)
        self.assertEqual(up("01-it.exe", 0, data[:10])["status"], 400)
        self.assertEqual(up("01-it.mp4", 0, data[:10], w="2026113")["status"], 400)
        self.assertEqual(up("01-it.mp4", 5, data[:10])["status"], 400)                 # 처음 조각이 아님
        self.assertFalse(up("01-it.mp4", 0, data[:1000])["json"]["done"])
        self.assertEqual(c.get("/nara/api/blogbot/files?w=20261130", headers=good)["json"]["files"], {})   # 덜 올라간 건 안 보임
        self.assertTrue(up("01-it.mp4", 1000, data[1000:])["json"]["done"])
        self.assertTrue(self._raw(c, "/nara/api/blogbot/upload?w=20261130&f=%s&off=0&total=3" % "%EA%B8%80.txt", b"abc", good)["json"]["done"])
        self.assertEqual(c.get("/nara/api/blogbot/files?w=20261130", headers=good)["json"]["files"], {"01-it.mp4": len(data), "글.txt": 3})
        r = a.get("/nara/api/admin/promo/file?w=20261130&f=01-it.mp4")
        self.assertEqual((r["status"], r["body"]), (200, data))
        self.assertEqual(dict(r["headers"])["Content-Type"], "video/mp4")
        r = a.get("/nara/api/admin/promo/file?w=20261130&f=01-it.mp4", headers={"Range": "bytes=10-19"})
        self.assertEqual((r["status"], r["body"], dict(r["headers"])["Content-Range"]), (206, data[10:20], "bytes 10-19/%d" % len(data)))
        self.assertEqual(a.get("/nara/api/admin/promo/file?w=20261130&f=01-it.mp4", headers={"Range": "bytes=-5"})["body"], data[-5:])
        self.assertIn("attachment", dict(a.get("/nara/api/admin/promo/file?w=20261130&f=01-it.mp4&dl=1")["headers"])["Content-Disposition"])
        self.assertEqual(a.get("/nara/api/admin/promo/file?w=20261130&f=../promo_status.json")["status"], 404)
        self.assertEqual(Client().get("/nara/api/admin/promo/file?w=20261130&f=01-it.mp4")["status"], 401)
        # 올림 표시
        self.assertEqual(a.post("/nara/api/admin/promo/mark", {"week": "20261130", "kind": "short", "name": "../x", "on": True})["status"], 400)
        a.post("/nara/api/admin/promo/mark", {"week": "20261130", "kind": "short", "name": "01-it", "on": True})
        a.post("/nara/api/admin/promo/mark", {"week": "20261130", "kind": "insta", "on": True})
        w = a.get("/nara/api/admin/promo")["json"]["weeks"][0]
        self.assertTrue(w["shorts"][0]["mp4"] and w["shorts"][0]["uploaded"] and w["insta"] and w["caption"])
        # 월요일 점검표: 12시 전엔 안 보냄, 그 뒤 주마다 한 번
        sent = []
        orig, telegram.notify = telegram.notify, lambda text, link_url=None: sent.append(text) or True
        try:
            self.assertIsNone(promo.watchdog(dt.datetime(2026, 12, 7, 9, 0)))
            r = promo.watchdog(dt.datetime(2026, 12, 7, 12, 5))
            self.assertTrue(r["sent"])
            self.assertIn("2026년 12월 1주차 홍보 점검", sent[0])
            self.assertIn("올림 1", sent[0])
            self.assertIsNone(promo.watchdog(dt.datetime(2026, 12, 7, 15, 0)))
            self.assertEqual(len(sent), 1)
        finally:
            telegram.notify = orig

    def _raw(self, c, path, chunk, headers):
        p, _, qs = path.partition("?")
        out = {}
        env = {"REQUEST_METHOD": "POST", "PATH_INFO": p, "QUERY_STRING": qs, "CONTENT_LENGTH": str(len(chunk)),
               "wsgi.input": io.BytesIO(chunk), "REMOTE_ADDR": c.ip, "wsgi.url_scheme": "http", "HTTP_X_REQUESTED_WITH": "nara",
               "HTTP_AUTHORIZATION": headers["Authorization"]}
        body = b"".join(wsgi.application(env, lambda s, h: out.update(status=int(s.split()[0]))))
        out["json"] = json.loads(body.decode())
        return out

    def test_scheduled_once_a_week(self):
        import datetime as dt
        import weekly
        self.raw()
        r = weekly.scheduled(dt.date(2026, 11, 30))                         # 원본 없는 주 → 글 안 만듦
        self.assertTrue(r["skipped"])
        self.assertEqual(weekly.list_weeks(), [])
        mon = dt.date(2026, 12, 7)
        self.assertEqual(weekly.weekly_due(mon), "20261130")
        r = weekly.scheduled(mon)
        self.assertTrue(r["ok"])
        self.assertIsNone(weekly.weekly_due(dt.date(2026, 12, 9)))            # 같은 주 다시는 안 만듦
        self.assertIsNone(weekly.scheduled(dt.date(2026, 12, 11)))
        self.assertEqual(weekly.weekly_due(dt.date(2026, 12, 14)), "20261207")


class TestDropRoot(unittest.TestCase):
    """예약 실행(root → data 주인)이 웹서비스가 root 로 저장한 설정 파일을 읽을 수 있게 넘기는지 (2026-12-03 메일 미발송)"""

    def test_root_files_given_to_data_owner_before_setuid(self):
        import bizone
        import stat as st_
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for n in ("mail.json", "fcm.json", "automate.log"):
            open(os.path.join(d, n), "w").close()
        os.mkdir(os.path.join(d, "bids"))
        uids = {"mail.json": 0, "fcm.json": 0, "automate.log": 1026, "bids": 0}
        real_lstat = os.lstat
        dirs = {"bids"}

        def fake_lstat(p):
            s = real_lstat(p)
            n = os.path.basename(p)
            mode = st_.S_IFDIR if n in dirs else st_.S_IFREG
            return os.stat_result((mode | 0o600, s.st_ino, s.st_dev, 1, uids.get(n, 0), 0, 0, 0, 0, 0))

        calls = []
        dstat = os.stat_result((st_.S_IFDIR | 0o755, 0, 0, 1, 1026, 100, 0, 0, 0, 0))
        pwmod = mock.MagicMock()
        pwmod.getpwuid.return_value.pw_name = "wonnycom"
        with mock.patch.object(bizone.os, "geteuid", create=True, return_value=0), \
                mock.patch.object(bizone.os, "stat", return_value=dstat), \
                mock.patch.object(bizone.os, "lstat", side_effect=fake_lstat), \
                mock.patch.object(bizone.os, "chown", create=True, side_effect=lambda p, u, g: calls.append(("chown", os.path.basename(p), u, g))), \
                mock.patch.object(bizone.os, "initgroups", create=True, side_effect=lambda *a: calls.append(("initgroups",))), \
                mock.patch.object(bizone.os, "setgid", create=True, side_effect=lambda g: calls.append(("setgid", g))), \
                mock.patch.object(bizone.os, "setuid", create=True, side_effect=lambda u: calls.append(("setuid", u))), \
                mock.patch.dict(sys.modules, {"pwd": pwmod}):
            bizone._drop_root(d)
        chowned = sorted(c[1] for c in calls if c[0] == "chown")
        self.assertEqual(chowned, ["fcm.json", "mail.json"])  # root 소유 파일만, 폴더·이미 넘긴 파일 제외
        self.assertTrue(all(c[2:] == (1026, 100) for c in calls if c[0] == "chown"))
        self.assertEqual(calls[-1], ("setuid", 1026))
        self.assertLess(max(i for i, c in enumerate(calls) if c[0] == "chown"), calls.index(("setuid", 1026)))

    def test_not_root_does_nothing(self):
        import bizone
        with mock.patch.object(bizone.os, "geteuid", create=True, return_value=1026), \
                mock.patch.object(bizone, "_give_root_files") as g:
            bizone._drop_root(tempfile.gettempdir())
        g.assert_not_called()


class TestRunSummary(unittest.TestCase):
    """예약 실행 결과 텔레그램 문구"""

    def line(self, **kw):
        d = {"at": "2026-12-04 20:00:02", "sec": 590.1, "ok": True, "error": "", "kinds": {"용역": 1300, "물품": 700},
             "preKinds": {"용역": 500}, "awardKinds": {"용역": 120},
             "results": [{"code": "000002", "error": None}, {"code": "000003", "error": None}],
             "mail": {"sent": 2, "skipped": 0, "noItems": 1, "noEmail": 0, "errors": []},
             "push": {"devices": 1, "sent": 1, "errors": []}}
        d.update(kw)
        return d

    def test_ok(self):
        import bizone
        t = bizone.run_summary(self.line())
        self.assertIn("✅ 정상", t)
        self.assertIn("입찰공고 2000 · 사전규격 500 · 낙찰 120", t)
        self.assertIn("메일: 보냄 2 · 공고 없음 1", t)
        self.assertIn("앱 푸시: 보냄 1 (기기 1)", t)

    def test_mail_not_configured_is_warning(self):
        import bizone
        t = bizone.run_summary(self.line(mail={"sent": 0, "errors": [], "error": "메일 발송 미설정"},
                                         push={"errors": [], "error": "앱 푸시 미설정"}))
        self.assertIn("⚠️ 확인 필요", t)
        self.assertIn("메일: 못 보냄 — 메일 발송 미설정", t)
        self.assertIn("앱 푸시: 못 보냄", t)

    def test_mail_switch_off_is_not_warning(self):
        import bizone
        t = bizone.run_summary(self.line(mail={"sent": 0, "errors": [], "error": "회원 메일 꺼짐 (관리자 페이지 ✉️ 메일 발송에서 켜기)"}))
        self.assertIn("✅ 정상", t)
        self.assertIn("회원 메일 꺼짐", t)

    def test_collect_fail_and_member_error_and_test_run(self):
        import bizone
        t = bizone.run_summary(self.line(ok=False, error="API 오류", mail=None, push=None))
        self.assertIn("⚠️", t)
        self.assertIn("수집 실패: API 오류", t)
        t = bizone.run_summary(self.line(results=[{"code": "000002", "error": "조건 오류"}]))
        self.assertIn("오류 1명 (000002)", t)
        t = bizone.run_summary(self.line(mail=None, push=None), test=True)
        self.assertIn("시험 자동 실행", t)
        self.assertIn("보내지 않음", t)

    def test_main_sends_summary(self):
        import bizone
        tg = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"telegram": tg}), \
                mock.patch.object(bizone.core, "load_apis", return_value={}), \
                mock.patch.object(bizone, "_drop_root"), \
                mock.patch("builtins.open", mock.mock_open()), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            bizone.main(["--no-state"])
        tg.notify.assert_called_once()
        self.assertIn("수집 실패", tg.notify.call_args[0][0])


class TestHourly(unittest.TestCase):
    """매시간 수집(--hourly): 수집 + 새 공고 푸시 + 주간 글(주마다 한 번), 메일·리포트 없음, 문제 있을 때만 텔레그램(하루 한 번)"""

    def go(self, run_res, push_res=None, weekly_res=None):
        import bizone
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        tg, dm, rp, wk, aa = (mock.MagicMock() for _ in range(5))
        aa.push_new.return_value = dict(push_res or {"devices": 1, "sent": 1, "new": 2, "errors": []})
        wk.scheduled.side_effect = list(weekly_res or [None, None])
        mods = {"telegram": tg, "daily_mail": dm, "report": rp, "weekly": wk, "app_api": aa}
        outs = []
        with mock.patch.dict(sys.modules, mods), mock.patch.dict(os.environ, {"NARA_DATA": d}), \
                mock.patch.object(bizone.core, "load_apis", return_value={bizone.PK: {}}), \
                mock.patch.object(nara_app.bizone, "run", return_value=run_res) as run, \
                mock.patch.object(bizone, "_drop_root"), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            for _ in range(2):
                outs.append(bizone.main(["--hourly"]))
        with open(os.path.join(d, "automate.log"), encoding="utf-8") as f:
            lines = [json.loads(x) for x in f]
        return outs, lines, tg, dm, rp, wk, aa, run

    def test_ok_no_mail_no_telegram(self):
        outs, lines, tg, dm, rp, wk, aa, run = self.go({"ok": True, "results": [{"code": "000001"}]})
        self.assertEqual(outs, [0, 0])
        self.assertEqual(run.call_args.kwargs.get("scheduled"), True)
        self.assertEqual(aa.push_new.call_count, 2)
        dm.send_daily.assert_not_called()
        rp.daily.assert_not_called()
        self.assertEqual(wk.scheduled.call_count, 2)                # 이미 만든 주면 weekly.scheduled 가 None
        tg.notify.assert_not_called()
        self.assertEqual([x["mode"] for x in lines], ["hourly", "hourly"])
        self.assertEqual(lines[0]["push"]["sent"], 1)
        self.assertNotIn("weekly", lines[0])

    def test_weekly_made_in_first_hourly_run(self):
        """월요일 아침 첫 매시간 실행에서 지난주 글을 만듦 — 오늘 수집이 실패해도, 두 번째부터는 None"""
        made = {"ok": True, "week": "20261130", "label": "12월 1주차", "warning": ""}
        outs, lines, tg, dm, rp, wk, aa, run = self.go({"ok": False, "error": "API 오류"}, weekly_res=[made, None])
        self.assertEqual(wk.scheduled.call_count, 2)
        self.assertEqual(lines[0]["weekly"]["week"], "20261130")
        self.assertNotIn("weekly", lines[1])
        outs, lines, tg, *_ = self.go({"ok": True, "results": []}, weekly_res=[{"error": "OSError: 권한"}, None])
        tg.notify.assert_called_once()                               # 주간 글 오류도 알림 (하루 한 번)

    def test_failure_alerts_once_a_day(self):
        outs, lines, tg, dm, rp, wk, aa, run = self.go({"ok": False, "error": "API 오류"})
        self.assertEqual(outs, [1, 1])
        aa.push_new.assert_not_called()
        tg.notify.assert_called_once()
        self.assertIn("매시간 수집", tg.notify.call_args[0][0])
        self.assertIn("수집 실패: API 오류", tg.notify.call_args[0][0])

    def test_push_not_configured_is_quiet(self):
        outs, lines, tg, *_ = self.go({"ok": True, "results": []}, {"errors": [], "error": "앱 푸시 미설정"})
        tg.notify.assert_not_called()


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

    def test_other_agencies(self):
        """LH·방위사업청(XML만, LH 는 EUC-KR)·창업진흥원(data[])·중소벤처유통원(item[]) 응답도 목록으로 (2026-12-06)"""
        xml = ('<?xml version="1.0" encoding="EUC-KR"?>\r\n\t<response><header><resultCode>00</resultCode><resultMsg>NORMAL SERVICE</resultMsg></header>'
               '<body><items><item><bidNum>1</bidNum><bidnmKor>시설 공사</bidnmKor></item><item><bidNum>2</bidNum></item></items>'
               '<totalCount>12</totalCount><pageNo>1</pageNo><numOfRows>2</numOfRows></body></response>')
        r = core.parse_response(200, core.decode_body(xml.encode("cp949")), "u")
        self.assertTrue(r["ok"])
        self.assertEqual((r["totalCount"], r["numOfRows"], r["items"][0]["bidnmKor"], len(r["items"])), (12, 2, "시설 공사", 2))
        r = core.parse_response(200, '{"currentCount":1,"data":[{"a":1}],"matchCount":30,"page":1,"perPage":5,"totalCount":900}', "u")
        self.assertEqual((r["ok"], r["totalCount"], r["numOfRows"], r["items"]), (True, 30, 5, [{"a": 1}]))
        r = core.parse_response(200, '{"resultCode":"00","resultMsg":"ok","numOfRows":5,"pageNo":1,"totalCount":117,"item":[{"x":"1"}]}', "u")
        self.assertEqual((r["ok"], r["totalCount"], r["items"]), (True, 117, [{"x": "1"}]))
        self.assertEqual(core.decode_body('{"a":"한글"}'.encode("utf-8")), '{"a":"한글"}')

    def test_mask(self):
        k = "ab+c/d=="
        self.assertEqual(core.mask("x %s y %s" % (k, "ab%2Bc%2Fd%3D%3D"), k), "x **** y ****")


if __name__ == "__main__":
    unittest.main()
