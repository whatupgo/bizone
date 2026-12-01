# -*- coding: utf-8 -*-
"""
나라장터 조회기 자동 테스트 — 인터넷·인증키 없이 돈다 (data.go.kr 호출은 가짜로 바꿔 끼움)

  실행: dev\test.ps1      (또는 python -m unittest discover -s dev\tests -v)

blog/wsgi.py → nara_app.handle() 를 실제 WSGI 요청처럼 불러서 확인한다.
매 테스트마다 임시 폴더를 데이터 폴더로 쓰므로 운영·개발 데이터에 영향 없음.
"""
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

    def test_run_saves_csv_per_company(self):
        import csv
        self.write("bizone.txt", "bizone 정보화, 유지보수 ISMP\n# 주석\n../bad 정보화\n")
        r1 = {"bidNtceNo": "R1", "bidNtceOrd": "000", "bidNtceNm": "=위험한 공고명",
              "bidNtceDtlUrl": "https://www.g2b.go.kr/x?a=1&b=2"}
        items = {
            "정보화": [r1],
            "유지보수": [{"bidNtceNo": "R2", "bidNtceOrd": "000", "bidNtceNm": "유지보수 용역"}, dict(r1)],  # 겹침 → 1건
            "ISMP": [],
        }
        fake = fake_api(items)
        with mock.patch.object(nara_app, "_orig_call_api", fake):
            r = self.admin().post("/nara/api/automate")["json"]
        self.assertTrue(r["ok"], r)
        ok, bad = r["results"]
        self.assertEqual(bad["company"], "../bad")
        self.assertIn("error", bad)
        self.assertEqual(ok["count"], 2)
        self.assertEqual(ok["perKeyword"], {"정보화": 1, "유지보수": 2, "ISMP": 0})
        self.assertEqual(len(fake.calls), 3)
        self.assertTrue(all(c["params"]["inqryDiv"] == "1" for c in fake.calls))
        path = os.path.join(self.dir, *ok["saved"].split("/")[1:])
        self.assertTrue(path.endswith("_bid.csv") and os.path.isfile(path), path)
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1][1], "공고번호")
        self.assertEqual(rows[2][3], "'=위험한 공고명")
        self.assertEqual(rows[2][-1], '=HYPERLINK("https://www.g2b.go.kr/x?a=1&b=2","공고 보기")')
        self.assertFalse(os.path.exists(os.path.join(TMP, "bad")))
        usage = self.admin_usage()
        self.assertEqual(usage["api"][PK], 3)

    def test_cli_scheduler(self):
        self.write("bizone.txt", "bizone 정보화\n")
        fake = fake_api()
        with mock.patch.object(nara_app, "_orig_call_api", fake), mock.patch("builtins.print"):
            code = nara_app.bizone.main([])
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)
        u = nara_app.jread(nara_app.USAGE, {})[nara_app.today()]
        self.assertEqual(u["user"], {"scheduler": 1})
        with open(os.path.join(TMP, "automate.log"), encoding="utf-8") as f:
            line = json.loads(f.read().splitlines()[-1])
        self.assertEqual(line["error"], "")
        self.assertEqual(line["results"][0]["count"], 1)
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
