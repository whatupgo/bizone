# -*- coding: utf-8 -*-
"""
안드로이드 앱 API(app_api.py)·메일 발송(mail.py) 자동 테스트 — 메일은 가짜로 바꿔 끼움
test_nara.py 의 도우미·임시 데이터 폴더를 그대로 쓴다.
"""
import datetime
import json
import os
import smtplib
import unittest
from unittest import mock

from test_nara import TMP, Client, SignupBase, nara_app

app_api = nara_app.app_api
import daily_mail  # noqa: E402
mail = nara_app.mail


def jload(name):
    with open(os.path.join(TMP, name), encoding="utf-8") as f:
        return json.load(f)


class FakeMail:
    """mail.send 대신 — 보낸 메일 기록"""

    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def __call__(self, to, subject, text):
        if self.fail:
            raise mail.MailError("메일 서버 오류: 시험")
        self.sent.append({"to": to, "subject": subject, "text": text})
        return True

    def code(self):
        import re
        return re.search(r"\b(\d{6})\b", self.sent[-1]["text"]).group(1)


class AppBase(SignupBase):
    PHONE = "010-1234-5678"

    def setUp(self):
        super().setUp()
        self.mail = FakeMail()
        self.pm = mock.patch.object(mail, "send", self.mail)
        self.pm.start()
        self.sign({"email": "kimbiz@example.com"})                   # 회원 000001 (포함: 정보화, 유지보수 / 용역 / 사전규격 Y)

    def tearDown(self):
        self.pm.stop()
        super().tearDown()

    def code(self, bizno=None, phone=None, ip="198.51.100.7"):
        return Client(ip).post("/nara/api/app/code", {"bizno": bizno or self.BIZ1, "phone": phone or self.PHONE})

    def verify(self, code, bizno=None, phone=None, ip="198.51.100.7"):
        return Client(ip).post("/nara/api/app/verify", {"bizno": bizno or self.BIZ1, "phone": phone or self.PHONE,
                                                        "code": code, "device": "Pixel 7"})

    def login(self):
        self.assertEqual(self.code()["status"], 200)
        r = self.verify(self.mail.code())
        self.assertEqual(r["status"], 200, r["json"])
        return r["json"]["token"]

    def api(self, method, path, token, body=None):
        c = Client("198.51.100.7")
        return c.req(method, "/nara/api/app/" + path, body if method == "POST" else None,
                     headers={"Authorization": "Bearer " + token})

    def raw(self, day, bids=(), pres=(), end=None, awards=None):
        sets = [("bids", bids), ("prespec", pres)] + ([("award", awards)] if awards is not None else [])
        for sub, items in sets:
            os.makedirs(os.path.join(TMP, sub), exist_ok=True)
            with open(os.path.join(TMP, sub, day + ".json"), "w", encoding="utf-8") as f:
                json.dump({"period": [day + "0000", end or day + "2000"], "items": list(items)}, f, ensure_ascii=False)


class TestAppLogin(AppBase):
    def test_code_and_verify(self):
        r = self.code()
        self.assertEqual(r["status"], 200, r["json"])
        self.assertEqual(r["json"]["email"], "ki****@example.com")      # 가려서
        (m,) = self.mail.sent
        self.assertEqual(m["to"], "kimbiz@example.com")
        code = self.mail.code()
        stored = jload("app_codes.json")
        self.assertNotIn(code, json.dumps(stored))                      # 인증번호는 해시로만 저장
        wrong = "000000" if code != "000000" else "111111"
        self.assertEqual(self.verify(wrong)["status"], 401)
        r = self.verify(code)
        self.assertEqual(r["status"], 200, r["json"])
        tok = r["json"]["token"]
        self.assertEqual(r["json"]["member"]["name"], "가나정보")
        self.assertEqual(r["json"]["member"]["include"], ["정보화", "유지보수"])
        devs = jload("app_devices.json")
        self.assertNotIn(tok, json.dumps(devs))                         # 토큰도 해시로만
        (d,) = devs.values()
        self.assertEqual((d["code"], d["device"]), ("000001", "Pixel 7"))
        self.assertEqual(self.verify(code)["status"], 401)              # 1회용
        me = self.api("GET", "me", tok)
        self.assertEqual(me["json"]["member"]["code"], "000001")

    def test_wrong_member_and_validation(self):
        self.assertEqual(self.code(phone="010-9999-0000")["status"], 404)   # 연락처 불일치
        self.assertEqual(self.code(bizno="123-45-67890")["status"], 400)    # 검증번호 틀림
        self.assertEqual(self.code(phone="12345")["status"], 400)
        self.assertEqual(self.mail.sent, [])
        r = Client().post("/nara/api/app/code", {"bizno": self.BIZ1, "phone": self.PHONE}, csrf=False)
        self.assertEqual(r["status"], 403)                                  # X-Requested-With 없음

    def test_tries_and_expiry(self):
        self.code()
        code = self.mail.code()
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(app_api.CODE_TRIES):
            self.assertEqual(self.verify(wrong)["status"], 401)
        self.assertEqual(self.verify(code)["status"], 401)                 # 5번 틀리면 폐기
        self.code(ip="198.51.100.8")
        code = self.mail.code()
        with mock.patch.object(app_api.time, "time", lambda: 9e12):       # 5분 지남
            self.assertEqual(self.verify(code)["status"], 401)

    def test_rate_limit(self):
        for i in range(app_api.RATE["biz"][0]):
            self.assertEqual(self.code(ip="198.51.100.%d" % (20 + i))["status"], 200)
        self.assertEqual(self.code(ip="198.51.100.99")["status"], 429)     # 같은 사업자번호 1시간 5회
        for i in range(app_api.RATE["ip"][0]):                             # 같은 IP 10분 10회 (없는 회원이어도 셈)
            self.code(bizno="1111111119", ip="198.51.100.200")
        self.assertEqual(self.code(bizno="1111111119", ip="198.51.100.200")["status"], 429)

    def test_mail_failure_and_no_email(self):
        self.mail.fail = True
        with mock.patch.object(nara_app.telegram, "notify", lambda *a, **k: False):
            r = self.code()
        self.assertEqual(r["status"], 503)
        self.assertFalse(os.path.exists(os.path.join(TMP, "app_codes.json")) and
                         jload("app_codes.json"))   # 못 보낸 인증번호는 지움
        rows = self.rows()
        rows[0]["email"] = ""
        nara_app.bizone.save_member_rows(rows, self.dir)
        self.mail.fail = False
        self.assertEqual(self.code(ip="198.51.100.9")["status"], 409)

    def test_cancelled_member_loses_token(self):
        tok = self.login()
        self.assertEqual(self.api("GET", "me", tok)["status"], 200)
        rows = self.rows()
        rows[0].update(cancelled="Y", active="N")
        nara_app.bizone.save_member_rows(rows, self.dir)
        r = self.api("GET", "me", tok)
        self.assertEqual(r["status"], 401)
        self.assertIn("해지", r["json"]["error"])
        self.assertEqual(jload("app_devices.json"), {})
        self.assertEqual(self.code(ip="198.51.100.10")["status"], 403)

    def test_expired_member_blocked_like_mail(self):
        """이용기간 끝난 회원은 메일·푸시처럼 앱도 막힘 (판정은 bizone.member_block 하나)"""
        tok = self.login()
        rows = self.rows()
        rows[0]["joined"] = "2026-01-05 10:00:00"                           # 무료 1개월 지남
        nara_app.bizone.save_member_rows(rows, self.dir)
        r = self.api("GET", "notices", tok)
        self.assertEqual(r["status"], 401)
        self.assertIn("이용기간이 끝나 2026-02-05부터", r["json"]["error"])
        self.assertEqual(r["json"]["renew"], app_api.RENEW_URL)               # 앱이 '연장신청' 버튼을 띄움
        self.assertEqual(jload("app_devices.json"), {})
        r = self.code(ip="198.51.100.11")
        self.assertEqual(r["status"], 403)                                  # 다시 로그인도 안 됨
        self.assertEqual(r["json"]["renew"], app_api.RENEW_URL)
        rows = self.rows()
        rows[0].update(plan="월간", until="2099-12-31")                      # 연장 승인되면 다시 됨
        nara_app.bizone.save_member_rows(rows, self.dir)
        self.assertEqual(self.code(ip="198.51.100.12")["status"], 200)
        tok = self.verify(self.mail.code(), ip="198.51.100.12")["json"]["token"]
        m = self.api("GET", "me", tok)["json"]["member"]
        self.assertEqual((m["plan"], m["lastDay"], m["joined"], m["renewUrl"]),
                         ("월간", "2099-12-31", "2026-01-05", app_api.RENEW_URL))

    def test_cancelled_has_no_renew(self):
        rows = self.rows()
        rows[0].update(cancelled="Y", active="N")
        nara_app.bizone.save_member_rows(rows, self.dir)
        r = self.code()
        self.assertEqual(r["status"], 403)
        self.assertNotIn("renew", r["json"])

    def test_bad_token_logout_and_device_limit(self):
        self.assertEqual(self.api("GET", "me", "x" * 43)["status"], 401)
        self.assertEqual(Client().get("/nara/api/app/me")["status"], 401)
        toks = []
        self.addCleanup(app_api.RATE.__setitem__, "biz", app_api.RATE["biz"])
        app_api.RATE["biz"] = (100, 3600)                                    # 사업자번호당 요청 제한은 따로 시험
        for i in range(app_api.MAX_DEVICES + 1):
            self.code(ip="198.51.101.%d" % i)
            toks.append(self.verify(self.mail.code(), ip="198.51.101.%d" % i)["json"]["token"])
        devs = jload("app_devices.json")
        self.assertEqual(len(devs), app_api.MAX_DEVICES)                    # 오래된 기기 정리
        self.assertEqual(self.api("GET", "me", toks[-1])["status"], 200)
        self.assertEqual(self.api("POST", "fcm", toks[-1], {"token": "fcm_" + "a" * 40})["status"], 200)
        devs = jload("app_devices.json")
        self.assertIn("fcm_" + "a" * 40, [d["fcm"] for d in devs.values()])
        self.assertEqual(self.api("POST", "logout", toks[-1])["status"], 200)
        self.assertEqual(self.api("GET", "me", toks[-1])["status"], 401)

    def test_review_account(self):
        with open(os.path.join(TMP, "app_review.json"), "w", encoding="utf-8") as f:
            json.dump({"bizno": self.BIZ1, "phone": self.PHONE, "code": "246810"}, f)
        r = self.code()
        self.assertEqual((r["status"], r["json"].get("review")), (200, True))
        self.assertEqual(self.mail.sent, [])                                 # 메일 안 보냄
        self.assertEqual(self.verify("123456")["status"], 401)
        r = self.verify("246810")
        self.assertEqual(r["status"], 200, r["json"])
        self.assertTrue(self.api("GET", "me", r["json"]["token"])["json"]["review"])


class TestAppNotices(AppBase):
    def bid(self, no, name, kind="용역", amt="100000000", close="2026-12-10 10:00:00"):
        return {"_구분": kind, "bidNtceNo": no, "bidNtceOrd": "000", "bidNtceNm": name, "ntceInsttNm": "가나시청",
                "dminsttNm": "가나시 정보과", "asignBdgtAmt": amt, "bidNtceDt": "2026-12-01 10:58:04", "bidClseDt": close,
                "opengDt": "2026-12-10 11:00:00", "cntrctCnclsMthdNm": "일반경쟁", "bidNtceDtlUrl": "https://www.g2b.go.kr/link/x?bidPbancNo=" + no,
                "big": "x" * 500}

    def paid(self):
        rows = self.rows()
        rows[0]["plan"] = "월간"
        nara_app.bizone.save_member_rows(rows, self.dir)

    def test_notices(self):
        tok = self.login()
        self.paid()
        today = datetime.date.today()
        d0, d1, old = (today.strftime("%Y%m%d"), (today - datetime.timedelta(days=1)).strftime("%Y%m%d"),
                       (today - datetime.timedelta(days=20)).strftime("%Y%m%d"))
        self.raw(d0, bids=[self.bid("R1", "정보화 사업 B", close="2026-12-20 10:00:00"), self.bid("R2", "청소 용역"),
                           self.bid("R3", "정보 화 사업 A", close="2026-12-05 10:00:00"),   # 띄어쓰기 무시
                           self.bid("R4", "정보화 공사", kind="공사")],                      # 구분 안 맞음
                 pres=[{"_구분": "용역", "bfSpecRgstNo": "P1", "prdctClsfcNoNm": "전산 유지보수", "orderInsttNm": "다라청",
                        "asignBdgtAmt": "5000000", "rcptDt": "2026-12-01 09:00:00", "opninRgstClseDt": "2026-12-04 00:00:00"}])
        self.raw(d1, bids=[self.bid("R5", "유지보수 용역")], end=d1 + "2001")
        self.raw(old, bids=[self.bid("R9", "정보화 오래된 공고")])
        r = self.api("GET", "notices", tok)
        self.assertEqual(r["status"], 200, r["json"])
        items = r["json"]["items"]
        self.assertEqual([x["id"] for x in items], ["p:P1", "b:R3-000", "b:R1-000", "b:R5-000"])   # 최신 수집일 먼저, 그날은 마감순
        b = items[1]
        self.assertEqual((b["kind"], b["title"], b["agency"], b["amount"], b["deadline"], b["keywords"], b["received"]),
                         ("bid", "정보 화 사업 A", "가나시청", 100000000, "2026-12-05 10:00", ["정보화"],
                          "%s-%s-%s 20:00" % (d0[:4], d0[4:6], d0[6:])))
        self.assertTrue(b["url"].startswith("https://www.g2b.go.kr/link/"))
        self.assertNotIn("big", json.dumps(items))                                   # 필요한 칸만
        p = items[0]
        self.assertEqual((p["kind"], p["agency"], p["url"]), ("pre", "다라청", app_api.G2B))
        self.assertEqual(r["json"]["updated"], "%s-%s-%s 20:00" % (d0[:4], d0[4:6], d0[6:]))
        self.assertTrue(os.path.isfile(os.path.join(TMP, "app_index", d0 + ".json")))   # 사본 만들어 둠
        r = self.api("GET", "notices?days=1", tok)
        self.assertEqual(len(r["json"]["items"]), 3)
        # 조건을 바꾸면 바로 반영 (사전규격 끔 + 제외 단어)
        rows = self.rows()
        rows[0].update(pre="N", exclude="사업A")
        nara_app.bizone.save_member_rows(rows, self.dir)
        ids = [x["id"] for x in self.api("GET", "notices", tok)["json"]["items"]]
        self.assertEqual(ids, ["b:R1-000", "b:R5-000"])

    def test_received_per_notice(self):
        """매시간 수집이 그날 원본을 통째로 다시 써도, 공고마다 처음 들어온 수집 시각을 유지 (마지막 수집 시각으로 바뀌지 않음)"""
        import app_api
        day = "20261201"
        a = self.bid("A1", "공고 A")
        b = dict(self.bid("B1", "공고 B"), bidNtceDt="2026-12-01 13:20:00")
        # 사본이 처음 만들어질 때(이전 기록 없음) = 게시 시각으로 짐작 (이번 수집 시각보다 늦으면 수집 시각)
        self.raw(day, bids=[a], end=day + "1100")
        idx = app_api._day_index(day)
        self.assertEqual(idx["received"], "2026-12-01 11:00")
        self.assertEqual(idx["bids"][0]["_got"], "2026-12-01 10:58")
        # 다음 수집: A 는 그대로, 새로 생긴 B 는 이번 수집 시각
        self.raw(day, bids=[a, b], end=day + "1400")
        idx = app_api._day_index(day)
        got = {x["bidNtceNo"]: x["_got"] for x in idx["bids"]}
        self.assertEqual(got, {"A1": "2026-12-01 10:58", "B1": "2026-12-01 14:00"})
        self.raw(day, bids=[a, b, dict(self.bid("C1", "공고 C"), bidNtceDt="2026-12-01 14:30:00")], end=day + "1500")
        got = {x["bidNtceNo"]: x["_got"] for x in app_api._day_index(day)["bids"]}
        self.assertEqual(got, {"A1": "2026-12-01 10:58", "B1": "2026-12-01 14:00", "C1": "2026-12-01 15:00"})

    def test_public_top(self):
        """홈페이지 '실시간 예시' — 로그인 없이, 마감 안 지난 공고를 금액 큰 순 10건, 허용 출처만 CORS"""
        now = datetime.datetime.now()
        fut = lambda d: (now + datetime.timedelta(days=d)).strftime("%Y-%m-%d %H:%M:%S")
        today = now.date()
        d0, d1, old = (today.strftime("%Y%m%d"), (today - datetime.timedelta(days=1)).strftime("%Y%m%d"),
                       (today - datetime.timedelta(days=5)).strftime("%Y%m%d"))
        bids = [self.bid("T%02d" % i, "공고 %d" % i, amt=str((i + 1) * 10000000), close=fut(i + 1)) for i in range(12)]
        bids.append(self.bid("PAST", "마감 지난 큰 공고", amt="9000000000", close=fut(-1)))
        bids.append(self.bid("ZERO", "금액 없는 공고", amt="", close=fut(3)))
        bids.append(self.bid("LONG", "단가계약 수년짜리 공고", amt="99000000000", close=fut(3000)))   # 30일 넘게 남음 → 뺌
        bids.append(self.bid("D29", "29일 남은 공고", amt="45000000", close=fut(29)))              # 30일 안 → 남김
        self.raw(d0, bids=bids, pres=[{"_구분": "물품", "bfSpecRgstNo": "PBIG", "prdctClsfcNoNm": "사전규격 큰 것", "orderInsttNm": "다라청",
                                        "asignBdgtAmt": "5000000000", "opninRgstClseDt": fut(2)}])
        self.raw(d1, bids=[self.bid("T11", "공고 11", amt="120000000", close=fut(12))], end=d1 + "2001")   # 같은 공고 중복 없음
        self.raw(old, bids=[self.bid("OLD", "오래된 큰 공고", amt="8000000000", close=fut(30))])          # 최근 3일 밖
        r = Client().get("/nara/api/public/top", headers={"Origin": "https://wonpick.dscloud.biz"})
        self.assertEqual(r["status"], 200, r["json"])
        items = r["json"]["items"]
        self.assertEqual(len(items), 10)
        self.assertEqual(items[0], {"kind": "pre", "cat": "물품", "title": "사전규격 큰 것", "agency": "다라청",
                                    "amount": 5000000000, "deadline": fut(2)[:16], "source": "나라장터"})
        self.assertEqual([x["title"] for x in items[1:4]], ["공고 11", "공고 10", "공고 9"])
        self.assertNotIn("마감 지난 큰 공고", json.dumps(items, ensure_ascii=False))
        self.assertNotIn("단가계약", json.dumps(items, ensure_ascii=False))
        self.assertIn("29일 남은 공고", [x["title"] for x in items])
        self.assertNotIn("오래된", json.dumps(items, ensure_ascii=False))
        self.assertNotIn("big", json.dumps(items))
        self.assertIn(("Access-Control-Allow-Origin", "https://wonpick.dscloud.biz"), r["headers"])
        h = dict(r["headers"])                                                   # 보안 헤더 (HSTS 포함)
        self.assertEqual((h.get("Strict-Transport-Security"), h.get("X-Content-Type-Options"), h.get("X-Frame-Options")),
                         ("max-age=31536000", "nosniff", "DENY"))
        for o in ("https://wonpick.kr", "https://www.wonpick.kr"):                  # 공식 도메인 (2026-12-08)
            r = Client().get("/nara/api/public/top", headers={"Origin": o})
            self.assertIn(("Access-Control-Allow-Origin", o), r["headers"])
        r = Client().get("/nara/api/public/top", headers={"Origin": "https://evil.example"})
        self.assertEqual(r["status"], 200)
        self.assertNotIn("Access-Control-Allow-Origin", dict(r["headers"]))
        self.assertEqual(Client().post("/nara/api/public/top", {})["status"], 405)

    def test_result_links(self):
        """개찰결과 '원문 보기' = 그 공고의 입찰공고 상세 화면 (같은 번호 입찰공고 주소, 없으면 번호로 만듦)"""
        self.assertEqual(app_api.bid_link("R26BK01876012", "000"),
                         "https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK01876012&bidPbancOrd=000")
        self.assertEqual(app_api.bid_link("R26BK01876012", "1"),
                         "https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK01876012&bidPbancOrd=001")
        self.assertEqual(app_api.bid_link("R26BK01876012", ""), app_api.G2B_BID % ("R26BK01876012", "000"))
        for no, o in (("", "000"), ("R26&x=1", "000"), ("R26BK01876012", "00a"), (None, None)):
            self.assertEqual(app_api.bid_link(no, o), app_api.G2B)
        tok = self.login()
        self.paid()
        d0 = datetime.date.today().strftime("%Y%m%d")

        def aw(no, name):
            return {"_구분": "용역", "bidNtceNo": no, "bidNtceOrd": "000", "bidClsfcNo": "1", "rbidNo": "0", "bidNtceNm": name,
                    "sucsfbidAmt": "88000000", "rlOpengDt": "2026-12-01 11:00:00"}
        lh_url = "https://ebid.lh.or.kr/ebid.et.tp.cmd.BidsrvcsDetailListCmd.dev?bidNum=2604263&bidDegree=00&cstrtnJobGbCd=20"
        lh_aw = dict(aw("LH2604263", "정보화 LH 용역"), _출처="LH", _원번호="2604263-00", bidNtceDtlUrl=lh_url)
        d2b_aw = dict(aw("D2B2026SFG0142", "정보화 국방 용역"), _출처="방위사업청", _원번호="SFG0142-001",
                      bidNtceDtlUrl="https://www.d2b.go.kr/psb/bid/serviceBidAnnounceList.do?key=137")
        self.raw(d0, bids=[self.bid("R26BK00000001", "정보화 사업")],
                 awards=[aw("R26BK00000001", "정보화 사업"), aw("R26BK00000002", "정보화 다른 사업"), lh_aw, d2b_aw])
        items = {x["id"]: x for x in self.api("GET", "notices", tok)["json"]["items"]}
        url = {k: x["url"] for k, x in items.items()}
        self.assertEqual(url["r:R26BK00000001-000-1-0"], url["b:R26BK00000001-000"])
        self.assertEqual(url["r:R26BK00000002-000-1-0"], app_api.G2B_BID % ("R26BK00000002", "000"))
        # LH·방위사업청 개찰결과 = 기관 원문 (색인에 출처·상세주소가 남아야 함 — 예전엔 빠져서 엉뚱한 나라장터 주소였음)
        self.assertEqual(url["r:LH2604263-000-1-0"], lh_url)
        self.assertTrue(url["r:D2B2026SFG0142-000-1-0"].startswith("https://www.d2b.go.kr/"))
        x = items["r:LH2604263-000-1-0"]
        self.assertEqual((x["source"], x["no"]), ("LH", "2604263-00"))
        self.assertEqual((items["r:R26BK00000001-000-1-0"]["source"], items["b:R26BK00000001-000"]["no"]), ("나라장터", "R26BK00000001-000"))

    def test_results(self):
        """개찰결과(낙찰정보)도 회원 조건으로 골라 줌 — 금액 조건은 낙찰금액, 푸시 건수에는 안 셈"""
        tok = self.login()
        self.paid()
        d0 = datetime.date.today().strftime("%Y%m%d")

        def aw(no, name, kind="용역", amt="88000000", at="2026-12-01 11:00:00"):
            return {"_구분": kind, "bidNtceNo": no, "bidNtceOrd": "000", "bidClsfcNo": "1", "rbidNo": "0", "bidNtceNm": name,
                    "dminsttNm": "가나시 정보과", "prtcptCnum": "12", "bidwinnrNm": "(주)다라", "sucsfbidAmt": amt,
                    "sucsfbidRate": "87.912", "rlOpengDt": at, "bidwinnrCeoNm": "홍길동"}
        self.raw(d0, bids=[self.bid("R1", "정보화 사업")],
                 awards=[aw("A1", "정보화 유지관리", at="2026-12-01 10:00:00"), aw("A2", "유지보수 용역", at="2026-12-01 15:00:00"),
                         aw("A3", "청소 용역"), aw("A4", "정보화 공사", kind="공사")])
        items = self.api("GET", "notices", tok)["json"]["items"]
        self.assertEqual([x["id"] for x in items], ["b:R1-000", "r:A2-000-1-0", "r:A1-000-1-0"])   # 공고 뒤, 최근 개찰 먼저
        r = items[1]
        self.assertEqual((r["kind"], r["amount"], r["rate"], r["winner"], r["bidders"], r["opening"], r["agency"], r["deadline"]),
                         ("result", 88000000, 87.912, "(주)다라", 12, "2026-12-01 15:00", "가나시 정보과", ""))
        self.assertNotIn("홍길동", json.dumps(items))                              # 필요한 칸만
        self.assertEqual(r["url"], app_api.G2B)                                     # 번호 모양이 이상하면 나라장터 첫 화면
        d2 = (datetime.date.today() - datetime.timedelta(days=2)).strftime("%Y%m%d")
        os.makedirs(os.path.join(TMP, "award"), exist_ok=True)                      # 개찰결과만 있는 날도 목록에
        with open(os.path.join(TMP, "award", d2 + ".json"), "w", encoding="utf-8") as f:
            json.dump({"period": [d2 + "0000", d2 + "2000"], "items": [aw("A9", "정보화 결과만")]}, f, ensure_ascii=False)
        ids = [x["id"] for x in self.api("GET", "notices", tok)["json"]["items"]]
        self.assertEqual(ids[-1], "r:A9-000-1-0")
        rows = self.rows()
        rows[0]["amount"] = "1억~10억"                                             # 낙찰금액 8,800만 → 빠짐
        nara_app.bizone.save_member_rows(rows, self.dir)
        items = self.api("GET", "notices", tok)["json"]["items"]
        self.assertEqual([x["kind"] for x in items], ["bid"])

    def test_free_plan_limits(self):
        """무료 요금제: 앱도 키워드 3개·입찰공고만, me 에 limits"""
        tok = self.login()
        rows = self.rows()
        rows[0].update(include="정보화, 유지보수, 홈페이지, 클라우드")
        nara_app.bizone.save_member_rows(rows, self.dir)
        d0 = datetime.date.today().strftime("%Y%m%d")
        self.raw(d0, bids=[self.bid("R1", "정보화 사업"), self.bid("R2", "클라우드 전환")],
                 pres=[{"_구분": "용역", "bfSpecRgstNo": "P1", "prdctClsfcNoNm": "정보화 ISP", "opninRgstClseDt": "2026-12-04 00:00:00"}],
                 awards=[{"_구분": "용역", "bidNtceNo": "A1", "bidNtceNm": "정보화 유지관리", "sucsfbidAmt": "1000"}])
        ids = [x["id"] for x in self.api("GET", "notices", tok)["json"]["items"]]
        self.assertEqual(ids, ["b:R1-000"])                                  # 4번째 키워드·사전규격·개찰결과 빠짐
        m = self.api("GET", "me", tok)["json"]["member"]
        self.assertEqual((m["plan"], m["include"], m["pre"]), ("무료", ["정보화", "유지보수", "홈페이지"], False))
        self.assertEqual(m["limits"], {"free": True, "keywords": 3, "cut": ["클라우드"], "pre": True, "results": False})
        self.paid()
        self.assertEqual(len(self.api("GET", "notices", tok)["json"]["items"]), 4)
        self.assertEqual(self.api("GET", "me", tok)["json"]["member"]["limits"]["free"], False)

    def test_update_conditions(self):
        tok = self.login()
        before = dict(self.rows()[0])
        r = self.api("POST", "conditions", tok, {"include": "AI, 데이터,, AI ", "exclude": "청소",
                                                 "kinds": ["물품", "용역"], "pre": False})
        self.assertEqual(r["status"], 200, r["json"])
        m = r["json"]["member"]
        self.assertEqual((m["include"], m["exclude"], m["pre"]), (["AI", "데이터"], ["청소"], False))
        row = self.rows()[0]
        self.assertEqual((row["include"], row["exclude"], row["kinds"], row["pre"]), ("AI, 데이터", "청소", "용역, 물품", "N"))
        for k in ("name", "person", "phone", "email", "code", "joined"):     # 다른 칸은 그대로
            self.assertEqual(row.get(k), before.get(k), k)
        self.assertEqual(len(self.rows()), 1)
        self.paid()                                                    # 전부 받기는 유료만
        r = self.api("POST", "conditions", tok, {"include": "*", "kinds": ["공사"], "pre": True})   # 전부 받기
        self.assertEqual((r["status"], r["json"]["member"]["all"]), (200, True))
        me = self.api("GET", "me", tok)["json"]["member"]
        self.assertEqual((me["all"], me["kinds"]), (True, ["공사"]))

    def test_update_conditions_validation_and_auth(self):
        tok = self.login()
        bad = [({"include": " , ", "kinds": ["용역"]}, "키워드"), ({"include": "AI", "kinds": []}, "공고 구분"),
               ({"include": "AI", "kinds": ["해킹"]}, "공고 구분")]
        for body, word in bad:
            r = self.api("POST", "conditions", tok, body)
            self.assertEqual(r["status"], 400)
            self.assertIn(word, r["json"]["error"])
        self.assertEqual(self.rows()[0]["include"], "정보화, 유지보수")
        self.assertEqual(self.api("POST", "conditions", "x" * 30, {"include": "AI", "kinds": ["용역"]})["status"], 401)
        for _ in range(nara_app.app_api.COND_RATE[0]):      # 잘못된 요청(400)은 횟수에 안 셈
            self.assertEqual(self.api("POST", "conditions", tok, {"include": "AI", "kinds": ["용역"]})["status"], 200)
        self.assertEqual(self.api("POST", "conditions", tok, {"include": "AI", "kinds": ["용역"]})["status"], 429)

    def test_free_keyword_input_limit(self):
        """무료: 앱·홈페이지 신청 모두 관심 키워드 3개까지, '*' 안 됨 / 유료는 제한 없음"""
        tok = self.login()
        for inc in ("AI, 데이터, 클라우드, 보안", "*"):
            r = self.api("POST", "conditions", tok, {"include": inc, "kinds": ["용역"]})
            self.assertEqual(r["status"], 400, inc)
            self.assertIn("무료 체험", r["json"]["error"])
        self.assertEqual(self.rows()[0]["include"], "정보화, 유지보수")
        self.assertEqual(self.api("POST", "conditions", tok, {"include": "AI, 데이터, 클라우드", "kinds": ["용역"]})["status"], 200)
        r = self.sign({"bizno": self.BIZ2, "phone": "010-5555-6666", "include": "가, 나, 다, 라"})     # 새 신청 = 무료
        self.assertEqual(r["status"], 400)
        self.assertIn("3개", r["json"]["error"])
        self.paid()
        self.assertEqual(self.api("POST", "conditions", tok, {"include": "가, 나, 다, 라, 마", "kinds": ["용역"]})["status"], 200)
        r = self.sign({"email": "kimbiz@example.com", "include": "가, 나, 다, 라, 마"})                # 유료 회원 다시 신청
        self.assertEqual(r["status"], 200, r["json"])

    def test_condition_error(self):
        tok = self.login()
        rows = self.rows()
        rows[0]["amount"] = "엉터리"
        nara_app.bizone.save_member_rows(rows, self.dir)
        r = self.api("GET", "notices", tok)
        self.assertEqual((r["status"], r["json"]["items"]), (200, []))
        self.assertIn("금액", r["json"]["warning"])


class TestAgency(AppBase):
    """발주기관 통계 — 낙찰 원본(awards) 집계 + 최근 입찰공고, 무료 요금제는 낙찰 경향·업체 잠김"""

    def awards(self, kind, ym, days):
        import gzip
        d = os.path.join(TMP, "awards", kind)
        os.makedirs(d, exist_ok=True)
        with gzip.open(os.path.join(d, ym + ".json.gz"), "wt", encoding="utf-8") as f:
            json.dump({"fetched": {k: "20261201" for k in days}, "days": days}, f, ensure_ascii=False)

    def aw(self, no, inst, winner, amt, rate, n, day):
        return {"bidNtceNo": no, "bidNtceOrd": "000", "bidNtceNm": "공고 " + no, "dminsttNm": inst, "bidwinnrNm": winner,
                "bidwinnrBizno": {"갑": "111", "을": "222", "병": "333"}[winner], "sucsfbidAmt": str(amt),
                "sucsfbidRate": str(rate), "prtcptCnum": str(n), "rlOpengDt": "%s-%s-%s 10:00:00" % (day[:4], day[4:6], day[6:])}

    def setUp(self):
        super().setUp()
        import history
        history.reset_cache()
        self.addCleanup(history.reset_cache)
        self.awards("servc", "202610", {"20261005": [self.aw("A1", "가나시 정보과", "갑", 100, 88, 10, "20261005"),
                                                     self.aw("A2", "가나시 정보과", "갑", 200, 90, 1, "20261005"),
                                                     self.aw("A3", "다라청", "을", 50, 95, 3, "20261005")]})
        self.awards("thng", "202611", {"20261103": [self.aw("A4", " 가나시  정보과", "병", 300, 86, 5, "20261103")]})

    def tearDown(self):
        import shutil
        shutil.rmtree(os.path.join(TMP, "awards"), ignore_errors=True)
        for n in ("history.db",):
            try:
                os.remove(os.path.join(TMP, n))
            except OSError:
                pass
        super().tearDown()

    def test_stats(self):
        import agency
        tok = self.login()
        day = datetime.date.today().strftime("%Y%m%d")
        self.raw(day, bids=[{"_구분": "용역", "bidNtceNo": "B1", "bidNtceOrd": "000", "bidNtceNm": "정보 시스템",
                             "ntceInsttNm": "조달청", "dminsttNm": "가나시 정보과", "asignBdgtAmt": "70000000",
                             "bidNtceDt": "2026-12-01 10:00:00", "bidClseDt": "2026-12-10 10:00:00"},
                            {"_구분": "용역", "bidNtceNo": "B2", "bidNtceOrd": "000", "bidNtceNm": "다른 기관",
                             "ntceInsttNm": "다라청", "dminsttNm": "다라청", "asignBdgtAmt": "1"}])
        # 무료 요금제: 발주 규모·최근 공고만
        r = self.api("GET", "agency?name=" + nara_app.quote("가나시 정보과"), tok)
        self.assertEqual(r["status"], 200, r["json"])
        j = r["json"]
        self.assertTrue(j["found"] and j["locked"])
        self.assertEqual((j["scale"]["count"], j["scale"]["amount"]), (3, 600))           # 이름 공백 정리해서 합침
        self.assertEqual([(m["ym"], m["n"]) for m in j["scale"]["months"]], [("202610", 2), ("202611", 1)])
        self.assertEqual([(k["cat"], k["n"]) for k in j["scale"]["kinds"]], [("용역", 2), ("물품", 1)])
        self.assertEqual((j["bids"]["count"], j["bids"]["amount"], j["bids"]["items"][0]["title"]), (1, 70000000, "정보 시스템"))
        self.assertNotIn("winners", j)
        self.assertNotIn("award", j)
        # 유료: 낙찰 경향·업체·최근 낙찰
        rows = self.rows()
        rows[0]["plan"] = "월간"
        nara_app.bizone.save_member_rows(rows, self.dir)
        j = j0 = self.api("GET", "agency?name=" + nara_app.quote("가나시 정보과"), tok)["json"]
        self.assertFalse(j["locked"])
        self.assertEqual((j["award"]["rateAvg"], j["award"]["rateMed"], j["award"]["biddersAvg"], j["award"]["solo"]),
                         (88.0, 88.0, 5.3, 1))
        self.assertEqual([(w["name"], w["n"], w["amount"]) for w in j["winners"]], [("갑", 2, 300), ("병", 1, 300)])
        self.assertEqual(j["recentAwards"][0]["title"], "공고 A4")                          # 최근 개찰 먼저
        self.assertTrue(os.path.isfile(os.path.join(TMP, "history.db")))                   # 이력 DB
        # 원본이 바뀌면 다시 만듦
        self.awards("thng", "202612", {"20261201": [self.aw("A5", "가나시 정보과", "병", 1, 80, 2, "20261201")]})
        j = self.api("GET", "agency?name=" + nara_app.quote("가나시 정보과"), tok)["json"]
        self.assertEqual(j["scale"]["count"], 4)
        import history
        history.reset_cache()                                                              # 저장본에서 읽어도 같음
        self.assertEqual(agency.stats("가나시 정보과")["scale"]["count"], 4)
        # 없는 기관·이름 없음
        j = self.api("GET", "agency?name=" + nara_app.quote("없는 기관"), tok)["json"]
        self.assertFalse(j["found"])
        self.assertEqual(self.api("GET", "agency?name=", tok)["status"], 400)
        self.assertEqual(j0["winners"][0]["bizno"], "111")

    def test_company(self):
        tok = self.login()
        q = lambda s: self.api("GET", "company?" + s, tok)
        # 무료: 잠김 (숫자 없음)
        j = q("bizno=111")["json"]
        self.assertTrue(j["locked"])
        self.assertNotIn("scale", j)
        rows = self.rows()
        rows[0]["plan"] = "연간"
        nara_app.bizone.save_member_rows(rows, self.dir)
        j = q("bizno=111")["json"]
        self.assertEqual((j["found"], j["name"], j["scale"]["count"], j["scale"]["amount"]), (True, "갑", 2, 300))
        self.assertEqual((j["award"]["rateAvg"], j["award"]["solo"]), (89.0, 1))
        self.assertEqual([(x["name"], x["n"]) for x in j["agencies"]], [("가나시 정보과", 2)])
        self.assertEqual(j["recentAwards"][0]["agency"], "가나시 정보과")
        j = q("name=" + nara_app.quote("을"))["json"]                                   # 이름으로 찾기
        self.assertEqual((j["bizno"], j["scale"]["count"]), ("222", 1))
        self.assertFalse(q("bizno=999")["json"]["found"])
        self.assertEqual(q("bizno=")["status"], 400)
        # mine=1 = 로그인한 회사 사업자번호 (낙찰 기록 없음)
        j = q("mine=1")["json"]
        self.assertEqual((j["found"], j["bizno"]), (False, nara_app.app_api._digits(self.BIZ1)))

    def test_admin_data(self):
        """관리자 🗄 데이터 현황 — 저장 현황·통계 DB 숫자·검색 (%·_ 는 글자 그대로)"""
        import agency
        d = agency.data_status()
        src = {s["path"]: s for s in d["sources"]}
        self.assertEqual((src["data/awards/servc"]["files"], src["data/awards/servc"]["first"]), (1, "202610"))
        self.assertEqual(src["data/awards/cnstwk"]["files"], 0)
        self.assertEqual((d["db"]["rows"], d["db"]["agencies"], d["db"]["companies"]), (4, 2, 3))
        s = agency.search("가나시", "agency")
        self.assertEqual([(x["name"], x["n"]) for x in s["items"]], [("가나시 정보과", 3)])
        self.assertEqual([x["bizno"] for x in agency.search("222", "company")["items"]], ["222"])
        self.assertEqual(len(agency.search("공고 A", "title")["items"]), 4)
        self.assertEqual(agency.search("%%", "title")["items"], [])                 # % 는 와일드카드 아님
        self.assertFalse(agency.search("가", "agency")["ok"])

    def test_history(self):
        """수집 이력 DB — 바뀐 파일만 반영, 압축해도 같은 줄, 원본이 지워져도 DB 는 남음, 공고 검색·월별 추이"""
        import agency
        import history
        bid = lambda no, ord_, title, inst, amt, dt: {"_구분": "용역", "bidNtceNo": no, "bidNtceOrd": ord_, "bidNtceNm": title,
                                                      "ntceInsttNm": inst, "dminsttNm": inst, "asignBdgtAmt": str(amt),
                                                      "bidNtceDt": dt, "bidClseDt": "2026-12-20 10:00:00"}
        self.raw("20260901", bids=[bid("H1", "000", "옛 정보화 사업", "가나시 정보과", 100, "2026-09-01 09:00:00")],
                 pres=[{"_구분": "용역", "bfSpecRgstNo": "P1", "prdctClsfcNoNm": "옛 사전규격", "rlDminsttNm": "다라청",
                        "asignBdgtAmt": "50", "rcptDt": "2026-09-01 10:00:00"}])
        self.raw("20260902", bids=[bid("H1", "001", "옛 정보화 사업 (정정)", "가나시 정보과", 120, "2026-09-02 09:00:00"),
                                   bid("H1", "000", "옛 정보화 사업", "가나시 정보과", 100, "2026-09-01 09:00:00")])
        r = history.sync()
        self.assertEqual(r["files"], 2 + 2 + 2)                                            # bids 2 · prespec 2(빈 날 포함) · awards 2
        self.assertEqual(history.sync()["files"], 0)                                       # 바뀐 것 없음
        con = history.connect(("notice",))
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM notice WHERE kind='bid'").fetchone()[0], 2)   # 같은 번호·차수는 한 줄
            self.assertEqual(con.execute("SELECT ym FROM notice WHERE kind='pre'").fetchone()[0], "202609")
        finally:
            con.close()
        # 90일 지난 원본은 압축 → 같은 줄 그대로, 읽기도 됨
        self.assertEqual(nara_app.bizone.compress_old(os.path.join(TMP, "bids"), keep=0), 2)
        self.assertTrue(os.path.isfile(os.path.join(TMP, "bids", "20260901.json.gz")))
        self.assertEqual(nara_app.bizone.read_raw("bids", "20260901")["items"][0]["bidNtceNo"], "H1")
        history.sync()
        s = agency.search("정보화", "notice")
        self.assertEqual([(x["no"], x["amount"]) for x in s["items"]], [("H1-001", 120), ("H1-000", 100)])
        # 원본이 없어져도(예전 보관 기간 삭제 등) DB 줄은 남음
        import shutil
        shutil.rmtree(os.path.join(TMP, "awards", "thng"))
        history.reset_cache()
        self.assertEqual(agency.stats("가나시 정보과", all_time=True)["scale"]["count"], 3)
        d = agency.data_status()
        self.assertEqual((d["db"]["bids"], d["db"]["pres"], d["db"]["rows"]), (2, 1, 4))
        t = {x["ym"]: x for x in d["db"]["trend"]}
        self.assertEqual((t["202609"]["bid"], t["202609"]["bidAmt"], t["202609"]["pre"], t["202610"]["award"]), (2, 220, 1, 3))
        self.assertIn("영구", {x["path"]: x for x in d["sources"]}["data/bids"]["keep"])

    def test_collected_query(self):
        """관리자 수집 정보 조회 — 종류·기간·구분·검색어·금액·정렬·쪽, 엑셀 내려받기"""
        import history
        bid = lambda no, title, cat, amt, dt, url="https://www.g2b.go.kr/x": {
            "_구분": cat, "bidNtceNo": no, "bidNtceOrd": "000", "bidNtceNm": title, "ntceInsttNm": "조달청", "dminsttNm": "가나시",
            "asignBdgtAmt": str(amt), "bidNtceDt": dt, "bidClseDt": "2026-12-20 10:00:00", "bidNtceDtlUrl": url, "ntceKindNm": "등록공고"}
        self.raw("20261201", bids=[bid("Q1", "정보 시스템 구축", "용역", 300000000, "2026-12-01 09:00:00"),
                                   bid("Q2", "청소 용역", "용역", 50000000, "2026-12-01 10:00:00", url="javascript:x"),
                                   bid("Q3", "노트북 구매", "물품", 20000000, "2026-11-28 10:00:00")])
        q = lambda **f: history.query(dict({"kind": "bid"}, **f))
        r = q()
        self.assertEqual((r["total"], r["amount"], [x["no"] for x in r["items"]]), (3, 370000000, ["Q2-000", "Q1-000", "Q3-000"]))
        self.assertEqual(r["items"][1]["url"], "https://www.g2b.go.kr/x")
        self.assertEqual(r["items"][0]["url"], "")                                          # https 아닌 링크는 버림
        self.assertEqual(q(cat="물품")["total"], 1)
        self.assertEqual(q(**{"from": "2026-12-01", "to": "2026-12-01"})["total"], 2)       # 그날 끝까지
        self.assertEqual(q(q="정보")["total"], 1)
        self.assertEqual(q(q="가나시")["total"], 3)                                          # 기관 이름
        self.assertEqual(q(min="100000000")["total"], 1)
        self.assertEqual(q(sort="amount")["items"][0]["no"], "Q1-000")
        self.assertEqual(q(kind="award", q="갑")["total"], 2)                               # 낙찰은 낙찰업체도
        self.assertEqual(q(kind="award", cat="물품")["items"][0]["winner"], "병")
        # 엑셀 (관리자 API 경로는 로컬 서버에서 확인)
        name, sheets = history.export_sheet(history.query({"kind": "bid"}, export=True))
        self.assertEqual((name, len(sheets[0]["rows"]), sheets[0]["cols"][-1][0]), ("입찰공고", 3, "원문"))
        name, sheets = history.export_sheet(history.query({"kind": "award"}, export=True))
        self.assertEqual((name, len(sheets[0]["rows"])), ("낙찰", 4))
        p = os.path.join(TMP, "x.xlsx")
        nara_app.bizone.write_xlsx(p, sheets)
        self.assertTrue(os.path.getsize(p) > 0)

    def test_result_winner_bizno(self):
        """개찰결과 공고에 낙찰업체 사업자번호 (앱 → 업체 통계)"""
        tok = self.login()
        rows = self.rows()
        rows[0]["plan"] = "월간"
        nara_app.bizone.save_member_rows(rows, self.dir)
        day = datetime.date.today().strftime("%Y%m%d")
        self.raw(day, awards=[dict(self.aw("R1", "가나시 정보과", "을", 100, 88, 3, day), bidNtceNm="정보화 결과", _구분="용역")])
        items = self.api("GET", "notices", tok)["json"]["items"]
        r = [x for x in items if x["kind"] == "result"][0]
        self.assertEqual((r["winner"], r["winnerBizno"]), ("을", "222"))


class TestMailConfig(SignupBase):
    def test_admin_save_and_status(self):
        c = self.admin()
        self.assertFalse(c.get("/nara/api/admin/mail")["json"]["configured"])
        r = c.post("/nara/api/admin/mail/save", {"host": "smtp.example.com", "port": 465, "security": "ssl",
                                                 "user": "me@example.com", "password": "s3cret-pw",
                                                 "from_addr": "me@example.com", "from_name": "원픽"})
        self.assertTrue(r["json"]["ok"], r["json"])
        s = c.get("/nara/api/admin/mail")
        self.assertTrue(s["json"]["configured"] and s["json"]["hasPassword"])
        self.assertNotIn("s3cret-pw", json.dumps(s["json"]))                    # 비밀번호는 안 내려감
        c.post("/nara/api/admin/mail/save", {"host": "smtp.example.com", "port": 465, "security": "ssl",
                                             "user": "me@example.com", "password": "", "from_addr": "me@example.com"})
        self.assertEqual(mail.load()["password"], "s3cret-pw")                  # 비우면 유지
        c.post("/nara/api/admin/mail/save", {"host": "smtp.example.com", "port": 465, "security": "ssl",
                                             "user": "Me@Example.com ", "password": "", "from_addr": "me@example.com"})
        self.assertEqual(mail.load()["password"], "s3cret-pw")                  # 대소문자·공백만 달라도 유지
        r = c.post("/nara/api/admin/mail/save", {"host": "smtp.example.com", "port": 465, "security": "ssl",
                                                 "user": "other@example.com", "password": "", "from_addr": "me@example.com"})
        self.assertEqual(r["status"], 400)                                       # 아이디 바뀌고 비밀번호 비면 거절
        self.assertEqual(mail.load()["password"], "s3cret-pw")                  # 기존 비밀번호 그대로
        mail.save(dict(mail.load(), password=""))
        with self.assertRaises(mail.MailError) as e:
            mail.send("to@example.com", "제목", "본문")
        self.assertIn("비밀번호", str(e.exception))                              # 비밀번호 없으면 분명한 안내
        for bad in ({"host": "x"}, {"port": 0}, {"security": "tls13"}, {"from_addr": "nope"}):
            body = dict({"host": "smtp.example.com", "port": 465, "security": "ssl", "from_addr": "me@example.com"}, **bad)
            self.assertEqual(c.post("/nara/api/admin/mail/save", body)["status"], 400)
        self.assertEqual(Client().get("/nara/api/admin/mail")["status"], 401)   # 로그인 필요

    def test_send_hides_password(self):
        mail.save({"host": "smtp.example.com", "port": 465, "security": "ssl", "user": "u", "password": "PW-123456",
                   "from_addr": "me@example.com"})

        class Boom:
            def __init__(self, *a, **k):
                raise smtplib.SMTPException("bad PW-123456 here")

        with mock.patch.object(mail.smtplib, "SMTP_SSL", Boom):
            with self.assertRaises(mail.MailError) as cm:
                mail.send("to@example.com", "s", "t")
        self.assertNotIn("PW-123456", str(cm.exception))
        self.assertNotIn("PW-123456", mail.load().get("last_error", ""))

        sent = {}

        class Fake:
            def __init__(self, host, port, timeout=None, context=None):
                sent["host"] = host

            def login(self, u, p):
                sent["login"] = (u, p)

            def sendmail(self, frm, to, msg):
                sent["msg"] = msg

            def quit(self):
                pass

        with mock.patch.object(mail.smtplib, "SMTP_SSL", Fake):
            mail.send("to@example.com", "[원픽] 한글 제목", "본문 123456")
        self.assertEqual((sent["host"], sent["login"]), ("smtp.example.com", ("u", "PW-123456")))
        self.assertIn("Subject: =?utf-8?", sent["msg"])
        self.assertTrue(mail.load().get("last_sent"))

    def test_mask_email(self):
        self.assertEqual(mail.mask_email("kim1234@example.com"), "ki*****@example.com")
        self.assertEqual(mail.mask_email("ab@x.kr"), "a***@x.kr")
        self.assertEqual(mail.mask_email("nope"), "")


# ----------------------------------------------------------------------- 앱 푸시 (fcm.py)
fcm = nara_app.fcm
_KEY = {}


def _prime(bits):
    import secrets as s
    small = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]
    while True:
        n = s.randbits(bits) | (1 << (bits - 1)) | 1
        if any(n % p == 0 for p in small):
            continue
        d, r = n - 1, 0
        while d % 2 == 0:
            d, r = d // 2, r + 1
        for _ in range(20):
            x = pow(s.randbelow(n - 3) + 2, d, n)
            if x in (1, n - 1):
                continue
            for _ in range(r - 1):
                x = pow(x, 2, n)
                if x == n - 1:
                    break
            else:
                break
        else:
            return n


def test_key():
    """시험용 RSA 2048 키를 실행 때 만들어 PEM(PKCS#8·PKCS#1)으로 — 저장소에 개인키를 두지 않으려고"""
    if not _KEY:
        import base64
        e = 65537
        while True:
            p, q = _prime(1024), _prime(1024)
            phi = (p - 1) * (q - 1)
            if p != q and phi % e and (p * q).bit_length() == 2048:
                break
        n, d = p * q, pow(e, -1, phi)

        def ln(b):
            return bytes([len(b)]) if len(b) < 128 else bytes([0x80 | 2]) + len(b).to_bytes(2, "big")

        def tlv(tag, b):
            return bytes([tag]) + ln(b) + b

        def integer(v):
            b = v.to_bytes((v.bit_length() + 8) // 8 or 1, "big")
            return tlv(0x02, b)

        pk1 = tlv(0x30, b"".join(integer(v) for v in (0, n, e, d, p, q, d % (p - 1), d % (q - 1), pow(q, -1, p))))
        alg = tlv(0x30, tlv(0x06, bytes.fromhex("2a864886f70d010101")) + b"\x05\x00")
        pk8 = tlv(0x30, integer(0) + alg + tlv(0x04, pk1))

        def pem(der, label):
            b = base64.b64encode(der).decode()
            return "-----BEGIN %s-----\n%s\n-----END %s-----\n" % (label, "\n".join(b[i:i + 64] for i in range(0, len(b), 64)), label)

        _KEY.update(n=n, e=e, pk8=pem(pk8, "PRIVATE KEY"), pk1=pem(pk1, "RSA PRIVATE KEY"))
    return _KEY


def service_account(**kw):
    sa = {"type": "service_account", "project_id": "bizone-test", "private_key_id": "abc",
          "private_key": test_key()["pk8"], "client_email": "push@bizone-test.iam.gserviceaccount.com",
          "token_uri": "https://oauth2.googleapis.com/token"}
    sa.update(kw)
    return sa


class TestFcmKey(unittest.TestCase):
    def test_parse_and_sign(self):
        import base64
        import hashlib
        k = test_key()
        for pem in (k["pk8"], k["pk1"]):
            key = fcm.parse_key(pem)
            self.assertEqual((key["n"], key["e"]), (k["n"], k["e"]))
        sig = fcm.rs256(fcm.parse_key(k["pk8"]), b"hello")
        m = pow(int.from_bytes(sig, "big"), k["e"], k["n"]).to_bytes(256, "big")
        self.assertTrue(m.startswith(b"\x00\x01\xff"))
        self.assertTrue(m.endswith(hashlib.sha256(b"hello").digest()))
        tok = fcm.jwt(service_account(), fcm.parse_key(k["pk8"]), now=1000)
        head, claim, _ = tok.split(".")
        c = json.loads(base64.urlsafe_b64decode(claim + "=="))
        self.assertEqual((c["iat"], c["exp"], c["scope"]), (1000, 4600, fcm.SCOPE))
        for bad in ("", "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----"):
            with self.assertRaises(fcm.FcmError):
                fcm.parse_key(bad)


class TestPush(AppBase):
    def setUp(self):
        super().setUp()
        self.pushed = []
        self.gone = set()

        def fake_send(token, title, body, data=None):
            if token in self.gone:
                return "gone"
            self.pushed.append({"token": token, "title": title, "body": body, "data": data})
            return "ok"

        self.ps = [mock.patch.object(fcm, "send", fake_send), mock.patch.object(fcm, "access_token", lambda force=False: "AT")]
        for p in self.ps:
            p.start()

    def tearDown(self):
        for p in self.ps:
            p.stop()
        super().tearDown()

    def bids(self, day):
        names = ["정보화 사업 하나", "정보화 사업 둘", "청소 용역"]
        self.raw(day, bids=[{"_구분": "용역", "bidNtceNo": "R%d" % i, "bidNtceOrd": "000", "bidNtceNm": n,
                             "bidClseDt": "2026-12-2%d 10:00:00" % i} for i, n in enumerate(names)])

    def test_admin_config(self):
        c = self.admin()
        self.assertFalse(c.get("/nara/api/admin/fcm")["json"]["configured"])
        self.assertEqual(c.post("/nara/api/admin/fcm/save", {"key": "{}"})["status"], 400)
        self.assertIn("google-services", c.post("/nara/api/admin/fcm/save",
                                                {"key": json.dumps({"project_info": {}})})["json"]["error"])
        r = c.post("/nara/api/admin/fcm/save", {"key": json.dumps(service_account())})
        self.assertTrue(r["json"]["ok"], r["json"])
        s = c.get("/nara/api/admin/fcm")["json"]
        self.assertEqual((s["configured"], s["projectId"]), (True, "bizone-test"))
        self.assertNotIn("PRIVATE KEY", json.dumps(s))                         # 개인키는 안 내려감
        self.assertEqual(Client().get("/nara/api/admin/fcm")["status"], 401)

    def test_daily_and_test_push(self):
        fcm.set_config(json.dumps(service_account()))
        tok = self.login()
        today = datetime.date.today()
        day = today.strftime("%Y%m%d")
        self.bids(day)
        self.assertEqual(nara_app.app_api.push_daily(nara_app, today)["devices"], 0)   # FCM 토큰 등록 전
        self.assertEqual(self.api("POST", "fcm", tok, {"token": "fcm_" + "a" * 40, "enabled": True})["status"], 200)
        r = nara_app.app_api.push_daily(nara_app, today)
        self.assertEqual((r["devices"], r["sent"]), (1, 1), r)
        self.assertEqual(self.pushed[0]["title"], "오늘 맞춤 공고 2건")
        self.assertEqual(self.pushed[0]["body"], "정보화 사업 하나 외 1건")
        self.assertEqual(nara_app.app_api.push_daily(nara_app, today)["sent"], 0)      # 같은 날 두 번 안 보냄
        # 관리자 시험 푸시
        c = self.admin()
        r = c.post("/nara/api/admin/fcm/test", {"code": "000001"})
        self.assertEqual((r["status"], r["json"]["sent"]), (200, 1), r["json"])
        self.assertEqual(c.post("/nara/api/admin/fcm/test", {"code": "999999"})["status"], 400)
        # 앱에서 알림 끔 → 안 보냄
        self.api("POST", "fcm", tok, {"token": "fcm_" + "a" * 40, "enabled": False})
        self.assertEqual(nara_app.app_api.push_daily(nara_app, today + datetime.timedelta(days=1))["devices"], 0)
        # 앱 삭제(토큰 만료) → 토큰 지움
        self.api("POST", "fcm", tok, {"token": "fcm_" + "b" * 40, "enabled": True})
        self.gone.add("fcm_" + "b" * 40)
        tomorrow = today + datetime.timedelta(days=1)
        self.bids(tomorrow.strftime("%Y%m%d"))
        self.assertEqual(nara_app.app_api.push_daily(nara_app, tomorrow)["gone"], 1)
        self.assertEqual(list(jload("app_devices.json").values())[0]["fcm"], "")

    def test_push_new_only_once_per_notice(self):
        """매시간 수집: 아직 안 알린 맞춤 공고만, 새 공고가 없으면 안 보냄"""
        fcm.set_config(json.dumps(service_account()))
        tok = self.login()
        self.api("POST", "fcm", tok, {"token": "fcm_" + "a" * 40, "enabled": True})
        today = datetime.date.today()
        day = today.strftime("%Y%m%d")
        self.bids(day)
        r = nara_app.app_api.push_new(nara_app, today)
        self.assertEqual((r["devices"], r["sent"], r["new"]), (1, 1, 2), r)
        self.assertEqual((self.pushed[0]["title"], self.pushed[0]["body"]), ("새 맞춤 공고 2건", "정보화 사업 하나 외 1건"))
        r = nara_app.app_api.push_new(nara_app, today)                             # 한 시간 뒤: 새 공고 없음
        self.assertEqual((r["sent"], r["skipped"]), (0, 1))
        # 다음 수집에서 같은 날 원본에 새 공고가 더해짐 (누적)
        self.raw(day, bids=[{"_구분": "용역", "bidNtceNo": "R%d" % i, "bidNtceOrd": "000", "bidNtceNm": n,
                             "bidClseDt": "2026-12-2%d 10:00:00" % i}
                            for i, n in enumerate(["정보화 사업 하나", "정보화 사업 둘", "청소 용역", "정보화 사업 셋"])])
        r = nara_app.app_api.push_new(nara_app, today)
        self.assertEqual((r["sent"], r["new"]), (1, 1), r)
        self.assertEqual((self.pushed[-1]["title"], self.pushed[-1]["body"]), ("새 맞춤 공고 1건", "정보화 사업 셋"))
        # 푸시에 그 공고 id 를 실어 보냄 → 앱이 눌러 열면 이 공고만 NEW (푸시 건수 = 앱 새 공고 건수)
        self.assertEqual(self.pushed[-1]["data"]["ids"], "b:R3-000")
        self.assertEqual(len(self.pushed[0]["data"]["ids"].split(",")), 2)
        self.assertEqual(nara_app.app_api.push_ids([{"id": "x" * 2000}, {"id": "y" * 2000}]), "x" * 2000)
        # 다음 날은 기록이 새로 시작
        tomorrow = today + datetime.timedelta(days=1)
        self.bids(tomorrow.strftime("%Y%m%d"))
        self.assertEqual(nara_app.app_api.push_new(nara_app, tomorrow)["new"], 2)
        self.assertEqual(list(jload("app_push_new.json").values())[0]["day"], tomorrow.strftime("%Y%m%d"))

    def test_no_match_no_push(self):
        fcm.set_config(json.dumps(service_account()))
        tok = self.login()
        self.api("POST", "fcm", tok, {"token": "fcm_" + "a" * 40})
        today = datetime.date.today()
        self.raw(today.strftime("%Y%m%d"), bids=[{"_구분": "용역", "bidNtceNo": "X1", "bidNtceNm": "청소 용역"}])
        r = nara_app.app_api.push_daily(nara_app, today)
        self.assertEqual((r["devices"], r["sent"]), (1, 0))
        self.assertEqual(self.pushed, [])


if __name__ == "__main__":
    unittest.main()


class TestUsers(AppBase):
    """함께 쓰는 사람 (연간 요금제 대표 포함 3명) — 앱 대표 관리·추가 사용자 로그인·푸시 대상·관리자 API·매일 메일 주소"""
    P2, P3 = "010-2222-3333", "010-4444-5555"

    def plan(self, plan):
        rows = self.rows()
        rows[0]["plan"] = plan
        rows[0]["until"] = "2099-12-31" if plan in ("월간", "연간") else ""
        nara_app.bizone.save_member_rows(rows, self.dir)

    def add(self, tok, name, phone, email):
        return self.api("POST", "users/add", tok, {"name": name, "phone": phone, "email": email})

    def test_owner_adds_and_extra_logs_in(self):
        tok = self.login()
        r = self.add(tok, "이몽룡", self.P2, "lee@example.com")
        self.assertEqual(r["status"], 400)                       # 무료는 대표만
        self.assertIn("연간", r["json"]["error"])
        me = self.api("GET", "me", tok)["json"]["member"]
        self.assertEqual((me["users"]["max"], me["users"]["isOwner"], me["me"]["owner"]), (1, True, True))
        self.plan("연간")
        self.assertEqual(self.add(tok, "이몽룡", self.P2, "nope")["status"], 400)      # 이메일 형식
        self.assertEqual(self.add(tok, "이몽룡", self.PHONE, "lee@example.com")["status"], 400)   # 대표 연락처와 같음
        r = self.add(tok, "이몽룡", self.P2, "lee@example.com")
        self.assertEqual(r["status"], 200, r["json"])
        lst = r["json"]["member"]["users"]["list"]
        self.assertEqual([u["name"] for u in lst], ["홍길동", "이몽룡"])
        self.assertNotIn("lee@example.com", json.dumps(lst))     # 앱에는 가린 주소만
        self.assertEqual(self.add(tok, "성춘향", self.P3, "sung@example.com")["status"], 200)
        r = self.add(tok, "방자", "010-6666-7777", "bang@example.com")
        self.assertEqual(r["status"], 400)                       # 대표 포함 3명까지
        # 추가 사용자 로그인 — 인증번호는 그 사람 메일로
        self.assertEqual(self.code(phone=self.P2)["status"], 200)
        self.assertEqual(self.mail.sent[-1]["to"], "lee@example.com")
        r = self.verify(self.mail.code(), phone=self.P2)
        self.assertEqual(r["status"], 200, r["json"])
        tok2 = r["json"]["token"]
        me2 = self.api("GET", "me", tok2)["json"]["member"]
        self.assertEqual((me2["me"]["name"], me2["me"]["owner"], me2["users"]["canManage"]), ("이몽룡", False, False))
        self.assertEqual(self.api("GET", "notices", tok2)["status"], 200)
        self.assertEqual(self.add(tok2, "방자", "010-6666-7777", "bang@example.com")["status"], 403)   # 대표만
        # 매일 메일 주소 = 대표 + 추가 사용자
        rec = nara_app.bizone.find_member(self.BIZ1)
        self.assertEqual(daily_mail.recipients(rec, self.dir), ["kimbiz@example.com", "lee@example.com", "sung@example.com"])
        # 연간 → 월간: 추가 사용자는 지워지지 않고 쉼 → 토큰 끊김·로그인 거절
        self.plan("월간")
        self.assertEqual(self.api("GET", "me", tok2)["status"], 401)
        self.assertEqual(self.code(phone=self.P3)["status"], 403)
        self.assertEqual(daily_mail.recipients(nara_app.bizone.find_member(self.BIZ1), self.dir), ["kimbiz@example.com"])
        self.assertEqual(self.api("GET", "me", tok)["status"], 200)       # 대표는 그대로
        self.plan("연간")                                                  # 다시 연간이면 돌아옴
        self.assertEqual(self.code(phone=self.P3)["status"], 200)

    def test_remove_logs_out_and_push_targets(self):
        self.plan("연간")
        tok = self.login()
        uid = self.add(tok, "이몽룡", self.P2, "lee@example.com")["json"]["member"]["users"]["list"][1]["id"]
        self.code(phone=self.P2)
        tok2 = self.verify(self.mail.code(), phone=self.P2)["json"]["token"]
        for t in (tok, tok2):
            self.assertEqual(self.api("POST", "fcm", t, {"token": "f" * 40 + t[:4], "enabled": True})["status"], 200)
        self.assertEqual(len(app_api._push_targets(nara_app)), 2)
        self.assertEqual(self.api("POST", "users/remove", tok, {"id": "owner"})["status"], 404)   # 대표는 못 뺌
        r = self.api("POST", "users/remove", tok, {"id": uid})
        self.assertEqual(r["status"], 200, r["json"])
        self.assertEqual(len(r["json"]["member"]["users"]["list"]), 1)
        self.assertEqual(self.api("GET", "me", tok2)["status"], 401)
        self.assertEqual(len(app_api._push_targets(nara_app)), 1)
        self.assertEqual(self.api("GET", "me", tok)["status"], 200)

    def test_admin_users_and_export(self):
        self.plan("연간")
        a = self.admin()
        code = self.rows()[0]["code"]
        r = a.post("/nara/api/admin/members/users/add", {"code": code, "name": "이몽룡", "phone": self.P2, "email": "lee@example.com"})
        self.assertTrue(r["json"]["ok"], r["json"])
        m = a.get("/nara/api/admin/members")["json"]["members"][0]
        self.assertEqual((m["_maxUsers"], [u["name"] for u in m["_users"]]), (3, ["이몽룡"]))
        import zipfile
        with open(nara_app.bizone.file_path("", "members.xlsx", folder=self.dir), "rb") as fh, zipfile.ZipFile(fh) as z:
            alltext = "".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml"))
        self.assertIn("함께쓰는사람", alltext)                                  # 내려받기 엑셀 '함께쓰는사람' 시트
        self.assertIn("이몽룡", alltext)
        uid = m["_users"][0]["id"]
        r = a.post("/nara/api/admin/members/users/remove", {"code": code, "id": uid})
        self.assertEqual((r["json"]["ok"], len(r["json"]["users"])), (True, 1))
        a.post("/nara/api/admin/members/users/add", {"code": code, "name": "성춘향", "phone": self.P3, "email": "s@example.com"})
        self.assertTrue(a.post("/nara/api/admin/members/delete", {"code": code})["json"]["ok"])
        self.assertEqual(nara_app.bizone.memberdb.users(nara_app.bizone._db(), code), [])   # 회원 삭제 → 사용자도


class TestDbMigrate(unittest.TestCase):
    """예전 members.xlsx·cancels.xlsx → bizone.db (한 번만), 엑셀은 before_db/ 로"""

    def test_migrate_once(self):
        import tempfile
        b = nara_app.bizone
        d = tempfile.mkdtemp(dir=TMP if os.path.isdir(TMP) else None)
        head = [(c[1], 10, "") for c in b.MEMBER_COLS]
        row = {"code": "000007", "name": "다라상사", "bizno": "1111111119", "person": "김대표", "phone": "010-1111-2222",
               "email": "d@example.com", "include": "청소", "kinds": "용역", "active": "Y", "plan": "연간"}
        b.write_xlsx(os.path.join(d, "members.xlsx"), [{"name": "회원목록", "cols": head, "rows": [[row.get(c[0], "") for c in b.MEMBER_COLS]]}])
        b.write_xlsx(os.path.join(d, "cancels.xlsx"), [{"name": "해지", "cols": [(c[1], 10, "") for c in b.CANCEL_COLS],
                                                                             "rows": [["1", "2026-12-01 10:00", "000007", "다라상사"]]}])
        recs = b.member_rows(d)
        self.assertEqual([(r["code"], r["name"], r["plan"]) for r in recs], [("000007", "다라상사", "연간")])
        self.assertEqual([c["code"] for c in b.cancel_rows(d)], ["000007"])
        self.assertFalse(os.path.exists(os.path.join(d, "members.xlsx")))
        self.assertEqual(len(os.listdir(os.path.join(d, b.BEFORE_DB_DIR))), 2)
        b._READY.discard(os.path.abspath(d))                 # 다른 프로세스처럼 다시 와도 두 번 옮기지 않음
        b.write_xlsx(os.path.join(d, "members.xlsx"), [{"name": "회원목록", "cols": head, "rows": []}])
        self.assertEqual(len(b.member_rows(d)), 1)
        self.assertIn("members 1", b.memberdb.meta_get(d, "migrated"))


class TestShowcase(TestAgency):
    """홍보용 데이터 (showcase.py) — 공개 낙찰 성적표·낙찰 축하 카드·월간 동향 + 파트너 소개 코드 (2026-12-07)"""
    BZ = {"갑": "1110000000", "을": "2220000000", "병": "3330000000"}
    test_stats = test_company = test_admin_data = test_history = test_collected_query = test_result_winner_bizno = None   # TestAgency 시험은 다시 안 돌림

    def aw(self, no, inst, winner, amt, rate, n, day):
        return dict(super().aw(no, inst, winner, amt, rate, n, day), bidwinnrNm=winner + "건설", bidwinnrBizno=self.BZ[winner])

    def test_scorecard(self):
        import showcase
        soon = (datetime.date.today() + datetime.timedelta(days=5)).strftime("%Y-%m-%d 10:00:00")
        self.raw(datetime.date.today().strftime("%Y%m%d"),
                 bids=[{"_구분": "용역", "bidNtceNo": "O1", "bidNtceOrd": "000", "bidNtceNm": "가나시 새 사업", "ntceInsttNm": "조달청",
                        "dminsttNm": "가나시 정보과", "asignBdgtAmt": "70000000", "bidNtceDt": "2026-12-01 10:00:00", "bidClseDt": soon},
                       {"_구분": "용역", "bidNtceNo": "O2", "bidNtceOrd": "000", "bidNtceNm": "마감 지남", "ntceInsttNm": "조달청",
                        "dminsttNm": "가나시 정보과", "asignBdgtAmt": "1", "bidNtceDt": "2026-12-01 10:00:00", "bidClseDt": "2020-01-01 10:00:00"}])
        j = showcase.scorecard("111-00-00000")
        self.assertEqual((j["found"], j["name"], j["bizno"], j["count"], j["amount"]), (True, "갑건설", "111-00-00000", 2, 300))
        self.assertEqual((j["rank"]["companies"], j["rank"]["pct"]), (3, 33.3))                 # 3곳 중 1등
        self.assertEqual([a["name"] for a in j["agencies"]], ["가나시 정보과"])
        self.assertEqual([(x["name"], x["n"]) for x in j["rivals"]], [("병건설", 1)])          # 같은 기관 다른 낙찰업체
        self.assertEqual((j["open"]["count"], j["open"]["items"][0]["title"]), (1, "가나시 새 사업"))   # 마감 지난 건 뺌
        self.assertEqual(len(showcase.scorecard("건설")["choices"]), 3)                          # 여러 회사 → 고르기
        self.assertEqual(showcase.scorecard("을건설")["name"], "을건설")                          # 이름이 딱 맞으면 바로
        self.assertEqual(showcase.scorecard("없는회사"), {"ok": True, "found": False, "choices": [], "q": "없는회사"})
        self.assertFalse(showcase.scorecard("갑")["ok"])                                         # 한 글자
        # 공개 API: 로그인 없이, 홈페이지 출처만 CORS, IP당 10분 20번
        c = Client("198.51.100.99")
        r = c.get("/nara/api/public/company?q=1110000000", headers=self.ORIGIN)
        self.assertEqual((r["status"], r["json"]["count"]), (200, 2))
        self.assertEqual(dict(r["headers"])["Access-Control-Allow-Origin"], "https://wonpick.dscloud.biz")
        for _ in range(19):
            c.get("/nara/api/public/company?q=1110000000")
        self.assertEqual(c.get("/nara/api/public/company?q=1110000000")["status"], 429)
        self.assertEqual(Client("198.51.100.98").get("/nara/api/public/company?q=1110000000")["status"], 200)

    def test_congrats_monthly(self):
        import showcase
        c = showcase.congrats("20261007")                                                        # 그 주 월요일로
        self.assertEqual((c["week"], c["count"], c["amount"], c["companies"]), ("20261005", 3, 350, 2))
        k = {x["cat"]: x for x in c["kinds"]}
        self.assertEqual([(t["winner"], t["amount"]) for t in k["용역"]["top"]], [("갑건설", 200), ("을건설", 50)])   # 같은 회사는 큰 1건
        self.assertEqual(k["물품"]["top"], [])
        m = showcase.monthly("202611")
        self.assertEqual((m["count"], m["amount"], m["prevYm"], m["hasPrev"], m["amountPct"]), (1, 300, "202610", True, -14.3))
        self.assertEqual(m["topAgencies"][0]["name"], "가나시 정보과")
        self.assertEqual(m["sources"], [{"name": "나라장터", "n": 1, "amount": 300}])
        self.assertEqual((m["biggest"]["winner"], m["topCompanies"][0]["name"]), ("병건설", "병건설"))
        self.assertEqual(showcase.monthly("")["ym"], "202611")                                    # 지난달이 없으면 마지막 달
        # PC 도구용 (blogbot 토큰)
        a = Client()
        a.post("/nara/api/setup", {"username": "admin", "password": "admin1234"})
        tok = a.post("/nara/api/admin/weekly/bot-token")["json"]["token"]
        g = {"Authorization": "Bearer " + tok}
        self.assertEqual(Client().get("/nara/api/blogbot/congrats?week=20261005")["status"], 401)
        self.assertEqual(Client().get("/nara/api/blogbot/congrats?week=20261005", headers=g)["json"]["count"], 3)
        self.assertEqual(Client().get("/nara/api/blogbot/monthly?ym=202611", headers=g)["json"]["count"], 1)
        self.assertEqual(Client().get("/nara/api/blogbot/monthly?ym=../x", headers=g)["json"]["ym"], "202611")   # 이상한 값은 기본


class TestPartners(SignupBase):
    """파트너 소개 코드 — 관리자 만들기, 홈페이지 신청·연장신청의 ref 기록(사업자번호마다 처음 1번), 중지, 알림"""

    def test_partner_flow(self):
        from unittest import mock as m
        a = self.admin()
        self.assertEqual(a.post("/nara/api/admin/partners/add", {"name": ""})["status"], 400)
        p = a.post("/nara/api/admin/partners/add", {"name": "김세무회계", "contact": "02-000-0000", "memo": "가입 1곳당 1개월"})["json"]["partner"]
        self.assertRegex(p["code"], r"^[A-Z2-9]{6}$")
        self.assertTrue(p["link"].endswith("?ref=" + p["code"]))
        sent = []
        with m.patch.object(nara_app, "alert", lambda text, link=None: sent.append(text)):
            self.assertEqual(self.sign({"ref": p["code"].lower()})["status"], 200)           # 소문자도
            self.sign({"ref": "ZZZZZZ"}, ip="203.0.113.6")                                    # 없는 코드 — 신청은 그대로
            self.sign({"name": "다라건설", "bizno": self.BIZ2, "ref": p["code"]}, ip="203.0.113.7")
        self.assertIn("소개: 김세무회계 (%s)" % p["code"], sent[0])
        self.assertNotIn("소개:", sent[1])
        o = a.get("/nara/api/admin/partners")["json"]["partners"][0]
        self.assertEqual((o["signups"], o["paid"], sorted(x["bizno"] for x in o["members"])), (2, 0, ["111-11-11119", "123-45-67891"]))
        # 다른 파트너가 나중에 소개해도 처음 파트너 그대로
        q = a.post("/nara/api/admin/partners/add", {"name": "박행정사"})["json"]["partner"]
        self.sign({"ref": q["code"]}, ip="203.0.113.8")
        ov = {x["code"]: x for x in a.get("/nara/api/admin/partners")["json"]["partners"]}
        self.assertEqual((ov[p["code"]]["signups"], ov[q["code"]]["signups"]), (2, 0))
        # 유료로 바뀌면 유료 수
        rows = self.rows()
        rows[0]["plan"] = "연간"
        nara_app.bizone.save_member_rows(rows, self.dir)
        self.assertEqual({x["code"]: x for x in a.get("/nara/api/admin/partners")["json"]["partners"]}[p["code"]]["paid"], 1)
        # 중지한 코드는 기록 안 함
        a.post("/nara/api/admin/partners/off", {"code": q["code"], "off": True})
        self.assertIsNone(nara_app.partners.lookup(q["code"]))
        self.assertEqual(a.post("/nara/api/admin/partners/off", {"code": "NOPE99"})["status"], 400)
        self.assertEqual(Client().get("/nara/api/admin/partners")["status"], 401)                # 관리자만


class TestDomainCheck(unittest.TestCase):
    """wonpick.kr A 레코드 ↔ DDNS IP 비교 알림 (domaincheck.py, 2026-12-08)"""

    def test_alert_once_and_recover(self):
        import domaincheck
        d = os.path.join(TMP, "domaincheck")
        os.makedirs(d, exist_ok=True)
        ips = {"wonpick.kr": ["1.1.1.1"], "wonpick.dscloud.biz": ["1.1.1.1"]}
        sent = []
        run = lambda: domaincheck.check(d, resolve=lambda h: ips[h], notify=sent.append)
        self.assertTrue(run()["ok"])
        self.assertEqual(sent, [])                                    # 처음부터 같으면 조용
        ips["wonpick.dscloud.biz"] = ["2.2.2.2"]
        self.assertFalse(run()["ok"])
        run()
        self.assertEqual(len(sent), 1)                                # 바뀐 동안 한 번만
        self.assertIn("2.2.2.2", sent[0])
        ips["wonpick.dscloud.biz"] = []
        self.assertTrue(run()["ok"])                                  # 조회 실패는 판단 안 함
        ips["wonpick.dscloud.biz"] = ["1.1.1.1"]
        run()
        run()
        self.assertEqual(len(sent), 2)                                # 돌아오면 한 번
        self.assertIn("다시", sent[1])


class TestNoticeStatus(AppBase):
    """📢 공지 + 원문 사이트 자동 점검 → 앱 app/status (notice.py, 2026-12-07)"""

    def test_admin_notice_to_app(self):
        import notice
        tok = self.login()
        a = self.admin()
        with mock.patch.object(notice, "check", lambda *x, **k: False):
            self.assertEqual(self.api("GET", "status", tok)["json"], {"ok": True, "notices": [], "down": []})
            r = a.post("/nara/api/admin/notices/save", {"level": "down", "site": "d2b", "title": "국방전자조달 접속 장애",
                                                         "body": "원문 보기가 열리지 않아요."})
            self.assertEqual(r["status"], 200, r["json"])
            nid = r["json"]["saved"]["id"]
            # 미래 공지·끝난 공지는 앱에 안 감
            a.post("/nara/api/admin/notices/save", {"level": "info", "site": "all", "title": "다음 주 점검", "start": "2099-01-01 09:00"})
            a.post("/nara/api/admin/notices/save", {"level": "info", "site": "all", "title": "지난 공지", "start": "2020-01-01", "end": "2020-01-02"})
            j = self.api("GET", "status", tok)["json"]
            self.assertEqual([x["title"] for x in j["notices"]], ["국방전자조달 접속 장애"])
            self.assertEqual(j["notices"][0]["siteName"], "국방전자조달")
            self.assertEqual(len(a.get("/nara/api/admin/notices")["json"]["items"]), 3)
            self.assertEqual(a.post("/nara/api/admin/notices/save", {"level": "x", "site": "all", "title": "t"})["status"], 400)
            self.assertEqual(a.post("/nara/api/admin/notices/save", {"level": "info", "site": "all", "title": ""})["status"], 400)
            a.post("/nara/api/admin/notices/end", {"id": nid})                    # 지금 내리기
            self.assertEqual(self.api("GET", "status", tok)["json"]["notices"], [])
            a.post("/nara/api/admin/notices/delete", {"id": nid})
            self.assertEqual(len(a.get("/nara/api/admin/notices")["json"]["items"]), 2)
        self.assertEqual(Client("198.51.100.7").get("/nara/api/admin/notices")["status"] in (401, 403, 404), True)

    def test_site_check_marks_down_and_up(self):
        import notice
        tok = self.login()
        ok = {"v": False}
        probe = lambda url: (True, "HTTP 200") if ok["v"] or "d2b" not in url else (False, "빈 응답(연결 끊김)")
        sent = []
        with mock.patch.object(nara_app.telegram, "notify", lambda t, l=None: sent.append(t)):
            notice.check(nara_app, force=True, probe=probe)
            self.assertEqual(self.api_status(tok)["down"], [])                 # 한 번 실패로는 아직
            notice.check(nara_app, force=True, probe=probe)
            down = self.api_status(tok)["down"]
            self.assertEqual([d["site"] for d in down], ["d2b"])
            self.assertEqual(len(sent), 1)
            self.assertIn("국방전자조달", sent[0])
            self.assertFalse(notice.check(nara_app, probe=probe))              # 10분 안엔 다시 안 함
            ok["v"] = True
            notice.check(nara_app, force=True, probe=probe)
            self.assertEqual(self.api_status(tok)["down"], [])
            self.assertEqual(len(sent), 2)
            self.assertIn("다시 응답", sent[1])

    def api_status(self, tok):
        import notice
        with mock.patch.object(notice, "check", lambda *x, **k: False):
            return self.api("GET", "status", tok)["json"]


class TestVisits(SignupBase):
    """홈페이지 방문 통계 (visits.py, 2026-12-08) — 우리 사이트에서 온 조회만, 봇 제외, 하루 방문자, 신청 사건, 관리자 요약"""

    UA = {"User-Agent": "Mozilla/5.0 (iPhone) Safari", "Referer": "https://wonpick.kr/"}

    def hit(self, ip="1.2.3.4", qs="p=/&r=https%3A%2F%2Fsearch.naver.com%2Fx&u=", **h):
        return Client(ip).get("/nara/api/public/hit?" + qs, headers=dict(self.UA, **h))

    def test_visits(self):
        import visits
        self.assertEqual(self.hit()["status"], 204)
        self.hit()                                                                   # 같은 사람 두 번째 조회
        self.hit(ip="1.2.3.5", qs="p=/weekly/x.html&r=&u=blog")                      # 다른 사람, 직접 + utm
        self.hit(ip="1.2.3.6", **{"User-Agent": "Googlebot/2.1"})                    # 봇 → 안 셈
        self.hit(ip="1.2.3.7", **{"Referer": "https://evil.example/"})               # 다른 사이트에서 부름 → 안 셈
        self.assertEqual(Client("1.2.3.8").get("/nara/api/public/hit?p=/", headers={"User-Agent": "Mozilla"})["status"], 204)  # Referer 없음 → 안 셈
        self.assertEqual(self.sign({})["json"]["ok"], True)                         # 신청 → 사건
        self.assertTrue(self.sign({})["json"]["already"])                           # 같은 사업자번호 고침 → 안 셈
        s = visits.summary(nara_app.DATA, 7)
        t = s["total"]
        self.assertEqual((t["views"], t["visitors"], t["signups"]), (3, 2, 1))
        self.assertEqual(t["rate"], 50.0)
        self.assertEqual({x["name"]: x["n"] for x in s["refs"]}, {"네이버": 1, "직접": 1})
        self.assertEqual({x["name"]: x["n"] for x in s["pages"]}, {"/": 2, "/weekly/x.html": 1})
        self.assertEqual(s["utm"], [{"name": "blog", "n": 1}])
        # IP 는 저장하지 않음 — 저장 파일 어디에도 IP 문자열이 없어야 함
        vdir = os.path.join(nara_app.DATA, "visits")
        for name in os.listdir(vdir):
            with open(os.path.join(vdir, name), encoding="utf-8", errors="ignore") as f:
                self.assertNotIn("1.2.3.4", f.read(), name)
        # 관리자만
        self.assertNotEqual(Client().get("/nara/api/admin/visits")["status"], 200)
        r = self.admin().get("/nara/api/admin/visits?days=30")["json"]
        self.assertEqual((r["days"], len(r["series"]), r["total"]["visitors"]), (30, 30, 2))

    def test_ref_name(self):
        import visits
        self.assertEqual([visits.ref_name(x) for x in ("", "https://wonpick.kr/weekly/", "https://m.search.naver.com/a", "https://www.google.co.kr/",
                                                         "https://www.example.com/a", "http://localhost:8792/")],
                         ["직접", "직접", "네이버", "구글", "example.com", "직접"])



class TestFavorites(TestPush):
    """즐겨찾기 알림 (favorites.py): 저장·정정·본공고·개찰결과 푸시·매일 메일 칸"""

    def test_flow(self):
        import favorites
        fcm.set_config(json.dumps(service_account()))
        tok = self.login()
        self.api("POST", "fcm", tok, {"token": "fcm_" + "a" * 40, "enabled": True})
        today = datetime.date.today()
        day = today.strftime("%Y%m%d")
        r = self.api("POST", "favorites", tok, {"items": [
            {"id": "b:R1-000", "title": "정보화 사업 하나", "deadline": "2026-12-20 10:00", "amount": 100000000},
            {"id": "p:P1", "title": "전산 유지보수", "deadline": "2026-12-04 00:00"},
            {"id": "bad id", "title": "x"}]})
        self.assertEqual(r["status"], 200, r["json"])
        self.assertEqual(r["json"]["items"], ["b:R1-000", "p:P1"])
        self.assertEqual(self.api("GET", "favorites", tok)["json"]["items"], ["b:R1-000", "p:P1"])
        # 정정 공고(차수 001, 마감·금액 바뀜) + 사전규격 P1 의 본공고 R7
        self.raw(day, bids=[
            {"_구분": "용역", "bidNtceNo": "R1", "bidNtceOrd": "001", "bidNtceNm": "정보화 사업 하나", "ntceKindNm": "변경공고",
             "bidClseDt": "2026-12-22 10:00:00", "asignBdgtAmt": "120000000"},
            {"_구분": "용역", "bidNtceNo": "R7", "bidNtceOrd": "000", "bidNtceNm": "○○시 통합유지관리 용역", "bfSpecRgstNo": "P1",
             "bidClseDt": "2026-12-18 10:00:00", "asignBdgtAmt": "320000000", "bidNtceDt": "2026-12-09 09:00:00"}])
        res = nara_app.app_api.push_new(nara_app, today)
        self.assertEqual((res["fav"]["events"], res["fav"]["sent"]), (2, 2), res)
        fav = [p for p in self.pushed if (p["data"] or {}).get("type") == "fav"]
        by = {p["data"]["event"]: p for p in fav}
        self.assertEqual(by["change"]["title"], "🔔 찜한 공고가 정정됐어요")
        self.assertIn("마감 12.20 10:00 → 12.22 10:00", by["change"]["body"])
        self.assertIn("1억원 → 1억 2천만원", by["change"]["body"])
        self.assertEqual(by["main"]["title"], "🔔 찜한 사전규격이 본공고로 올라왔어요")
        self.assertEqual(by["main"]["body"], "○○시 통합유지관리 용역 · 마감 12.18(금) · 3억 2천만원")
        self.assertEqual(by["main"]["data"]["notice_id"], "b:R7-000")
        self.assertEqual(json.loads(by["main"]["data"]["notice"])["title"], "○○시 통합유지관리 용역")
        st = self.api("GET", "favorites", tok)["json"]                     # 즐겨찾기가 새 공고로 옮겨짐
        self.assertEqual(st["items"], ["b:R1-001", "b:R7-000"])
        self.assertEqual(st["moved"], {"b:R1-000": "b:R1-001", "p:P1": "b:R7-000"})
        self.assertIn("b:R7-000", st["notices"])
        # 앱이 예전 id 로 다시 보내도 새 id 로
        self.assertEqual(self.api("POST", "favorites", tok, {"items": [{"id": "p:P1"}, {"id": "b:R1-000"}]})["json"]["items"],
                         ["b:R1-001", "b:R7-000"])
        n = len(self.pushed)
        self.assertEqual(nara_app.app_api.push_new(nara_app, today)["fav"]["events"], 0)     # 같은 소식 두 번 안 보냄
        self.assertEqual(len(self.pushed), n)
        # 개찰결과
        self.raw(day, bids=[], awards=[{"bidNtceNo": "R7", "bidNtceOrd": "000", "bidNtceNm": "○○시 통합유지관리 용역",
                                         "bidwinnrNm": "가나다(주)", "sucsfbidAmt": "290000000", "sucsfbidRate": "88.123", "prtcptCnum": "12"}])
        res = nara_app.app_api.push_new(nara_app, today)
        self.assertEqual(res["fav"]["events"], 1, res)
        self.assertEqual(self.pushed[-1]["body"], "○○시 통합유지관리 용역 · 낙찰 가나다(주) · 2억 9천만원 · 낙찰률 88.123% · 12곳 참가")
        # 매일 메일: 맞춤 공고 0건이어도 즐겨찾기 소식이 있으면 (엑셀 없이) 보냄, 보낸 소식은 다음 날 다시 안 넣음
        sent = []

        def fake_send(to, subject, text, html=None, attachments=None):
            sent.append({"to": to, "subject": subject, "html": html, "att": attachments})
        res = {"results": [{"code": "000001", "mail": {"file": "none.xlsx"}, "bid": {"count": 0}}]}
        with mock.patch.object(mail, "configured", lambda: True), mock.patch.object(mail, "send", fake_send), \
                mock.patch.object(mail, "load", lambda: {"daily_on": True}):
            out = daily_mail.send_daily(res, today=today)
            self.assertEqual((out["sent"], out.get("fav")), (1, 1), out)
            self.assertIn("즐겨찾기 소식 3건", sent[0]["subject"])
            self.assertIn("★ 내 즐겨찾기 소식", sent[0]["html"])
            self.assertIn("가나다(주)", sent[0]["html"])
            self.assertIn("사전규격 「전산 유지보수」 → 본공고", sent[0]["html"])
            self.assertEqual(sent[0]["att"], [])
            os.remove(os.path.join(TMP, "mail_daily.json"))
            out = daily_mail.send_daily(res, today=today)
        self.assertEqual((out["sent"], out["noItems"]), (0, 1))             # 이미 알린 소식 → 안 보냄
        # 마감 3일 이내는 메일 칸에
        soon = (today + datetime.timedelta(days=1)).strftime("%Y-%m-%d 10:00")
        self.api("POST", "favorites", tok, {"items": [{"id": "b:R9-000", "title": "내일 마감", "deadline": soon}]})
        news = favorites.mail_news(nara_app, self.BIZ1, self.PHONE, today)
        self.assertEqual([(x["tag"], x["title"]) for x in news], [("D-1", "내일 마감")])
        # 관리자 현황
        s = self.admin().get("/nara/api/admin/fcm")["json"]["fav"]
        self.assertEqual((s["people"], s["items"], s["week"]["result"]), (1, 1, 1))
        # 빈 목록 → 기록 지움
        self.api("POST", "favorites", tok, {"items": []})
        self.assertEqual(self.api("GET", "favorites", tok)["json"]["items"], [])

    def test_brief(self):
        """매일 메일 '입찰 준비 자료': 원본에서 일정·조건·첨부, 무료는 통계 잠금"""
        import favorites
        tok = self.login()
        today = datetime.date.today()
        day = today.strftime("%Y%m%d")
        end = (today + datetime.timedelta(days=2)).strftime("%Y-%m-%d 10:00")
        self.raw(day, bids=[{"_구분": "용역", "bidNtceNo": "Q1", "bidNtceOrd": "000", "bidNtceNm": "도서관 정보화 유지보수 용역",
                             "dminsttNm": "○○구청", "bidClseDt": end + ":00", "bidQlfctRgstDt": end, "opengDt": end,
                             "presmptPrce": "100000000", "VAT": "10000000", "cntrctCnclsMthdNm": "제한경쟁",
                             "sucsfbidMthdNm": "적격심사제-최저가", "sucsfbidLwltRate": "87.745",
                             "ntceInsttOfclNm": "홍길동", "ntceInsttOfclTelNo": "02-000-0000",
                             "ntceSpecFileNm1": "공고문.hwp", "ntceSpecDocUrl1": "https://www.g2b.go.kr/f?1",
                             "bidNtceDtlUrl": "https://www.g2b.go.kr/link/x"}])
        self.api("POST", "favorites", tok, {"items": [{"id": "b:Q1-000", "title": "도서관 정보화 유지보수 용역", "deadline": end},
                                                      {"id": "b:Q2-000", "title": "지난 공고", "deadline": "2020-01-01 10:00"}]})
        full, rest = favorites.briefs(nara_app, self.BIZ1, self.PHONE, today)
        self.assertEqual(([b["id"] for b in full], rest), (["b:Q1-000"], []))          # 마감 지난 건 빠짐
        b = full[0]
        self.assertEqual([x[0] for x in b["schedule"]], ["참가자격 등록 마감", "입찰 마감", "개찰"])
        self.assertIn("낙찰방법 적격심사제 · 낙찰하한율 87.745%", b["conds"])
        self.assertEqual((b["contact"], b["nfiles"], b["base"]), ("홍길동 02-000-0000", 1, 110000000))
        html = daily_mail._brief_html(full, rest, today)
        self.assertIn("입찰 준비 자료", html)
        self.assertIn("공고문 내려받기", html)
        self.assertIn("https://www.g2b.go.kr/link/x", html)
        locked = favorites.briefs(nara_app, self.BIZ1, self.PHONE, today, results=False)[0]
        self.assertIn("월간·연간 요금제에서", daily_mail._brief_html(locked, [], today))

    def test_similar(self):
        """개찰결과 즐겨찾기 → 같은 기관·비슷한 이름의 새 입찰공고·사전규격 푸시 (즐겨찾기는 그대로)"""
        import favorites
        fcm.set_config(json.dumps(service_account()))
        tok = self.login()
        self.api("POST", "fcm", tok, {"token": "fcm_" + "b" * 40, "enabled": True})
        today = datetime.date.today()
        day = today.strftime("%Y%m%d")
        r = self.api("POST", "favorites", tok, {"items": [
            {"id": "r:R5-000-1-0", "title": "2026년 클라우드서버 유지관리 용역", "agency": "국립기상과학원", "demand": "기상청 국립기상과학원"}]})
        self.assertEqual(r["json"]["items"], ["r:R5-000-1-0"])
        end = (today + datetime.timedelta(days=9)).strftime("%Y-%m-%d 10:00:00")
        self.raw(day, bids=[
            {"_구분": "용역", "bidNtceNo": "R5", "bidNtceOrd": "000", "bidNtceNm": "2026년 클라우드서버 유지관리 용역",
             "ntceInsttNm": "국립기상과학원", "bidClseDt": end},                                    # 찜한 그 공고 → 아님
            {"_구분": "용역", "bidNtceNo": "R8", "bidNtceOrd": "000", "bidNtceNm": "2027년 클라우드서버 유지관리 용역",
             "ntceInsttNm": "국립기상과학원", "dminsttNm": "기상청 국립기상과학원", "bidClseDt": end, "asignBdgtAmt": "72000000"},
            {"_구분": "용역", "bidNtceNo": "R9", "bidNtceOrd": "000", "bidNtceNm": "2027년 클라우드서버 유지관리 용역",
             "ntceInsttNm": "다른 기관", "bidClseDt": end},                                          # 다른 기관 → 아님
            {"_구분": "용역", "bidNtceNo": "R10", "bidNtceOrd": "000", "bidNtceNm": "청사 청소 용역",
             "ntceInsttNm": "국립기상과학원", "bidClseDt": end}],                                     # 이름이 다름 → 아님
            pres=[{"_구분": "용역", "bfSpecRgstNo": "P8", "prdctClsfcNoNm": "2027년 클라우드 서버 유지관리",
                   "orderInsttNm": "국립기상과학원", "opninRgstClseDt": end}])
        res = nara_app.app_api.push_new(nara_app, today)
        self.assertEqual(res["fav"]["events"], 2, res)
        fav = {p["data"]["notice_id"]: p for p in self.pushed if (p["data"] or {}).get("type") == "fav"}
        self.assertEqual(sorted(fav), ["b:R8-000", "p:P8"])
        self.assertEqual(fav["b:R8-000"]["title"], "🔔 찜한 개찰결과와 비슷한 공고가 올라왔어요")
        self.assertIn("7,200만원", fav["b:R8-000"]["body"])
        self.assertEqual(fav["b:R8-000"]["data"]["event"], "similar")
        self.assertEqual(json.loads(fav["b:R8-000"]["data"]["notice"])["title"], "2027년 클라우드서버 유지관리 용역")
        self.assertEqual(fav["p:P8"]["title"], "🔔 찜한 개찰결과와 비슷한 사전규격이 올라왔어요")
        self.assertEqual(self.api("GET", "favorites", tok)["json"]["items"], ["r:R5-000-1-0"])   # 즐겨찾기 그대로
        self.assertEqual(nara_app.app_api.push_new(nara_app, today)["fav"]["events"], 0)        # 같은 소식 한 번
        news = favorites.mail_news(nara_app, self.BIZ1, self.PHONE, today)
        self.assertEqual({x["tag"] for x in news}, {"비슷한 공고"})
        self.assertIn("찜한 「2026년 클라우드서버 유지관리 용역」와 비슷해요", news[0]["text"])
        ev = json.load(open(os.path.join(TMP, "app_fav_events.json"), encoding="utf-8"))
        self.assertNotIn("_notice", json.dumps(ev))                                              # 공고 통째는 기록 안 함

    def test_won(self):
        import favorites
        self.assertEqual([favorites.won(v) for v in (320000000, 100000000, 45000000, 9500000, 0, 123456789)],
                         ["3억 2천만원", "1억원", "4,500만원", "950만원", "", "1억 2,345만원"])


class TestRivals(TestPush):
    """경쟁사 낙찰 알림 (rivals.py) — 무료 잠금 · 추천·검색·등록 · 새 낙찰 푸시(처음 낙찰한 기관) · 매일 메일 칸 · 엑셀 시트"""
    GAP, EUL = "1112223333", "4445556666"

    def setUp(self):
        super().setUp()
        import gzip
        import history
        history.reset_cache()
        self.addCleanup(history.reset_cache)
        today = datetime.date.today()
        d1, d2 = today - datetime.timedelta(days=5), today - datetime.timedelta(days=45)

        def aw(no, title, inst, winner, biz, amt, d):
            return {"bidNtceNo": no, "bidNtceOrd": "000", "bidNtceNm": title, "dminsttNm": inst, "bidwinnrNm": winner,
                    "bidwinnrBizno": biz, "sucsfbidAmt": str(amt), "sucsfbidRate": "88.5", "prtcptCnum": "7",
                    "rlOpengDt": d.strftime("%Y-%m-%d 10:00:00")}
        for d, items in ((d1, [aw("A1", "가나시 정보화 유지보수", "가나시", "갑정보(주)", self.GAP, 300000000, d1),
                               aw("A2", "다라청 정보화 전략", "다라청", "갑정보(주)", self.GAP, 100000000, d1),
                               aw("A3", "청사 청소 용역", "다라청", "을청소", self.EUL, 50000000, d1)]),
                         (d2, [aw("A4", "마바시 유지보수 사업", "마바시", "을청소", self.EUL, 80000000, d2)])):
            folder = os.path.join(TMP, "awards", "servc")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, d.strftime("%Y%m") + ".json.gz")
            old = {"fetched": {}, "days": {}}
            if os.path.exists(path):
                with gzip.open(path, "rt", encoding="utf-8") as f:
                    old = json.load(f)
            old["fetched"][d.strftime("%Y%m%d")] = d.strftime("%Y%m%d")
            old["days"].setdefault(d.strftime("%Y%m%d"), []).extend(items)
            with gzip.open(path, "wt", encoding="utf-8") as f:
                json.dump(old, f, ensure_ascii=False)

    def tearDown(self):
        import shutil
        shutil.rmtree(os.path.join(TMP, "awards"), ignore_errors=True)
        try:
            os.remove(os.path.join(TMP, "history.db"))
        except OSError:
            pass
        super().tearDown()

    def test_flow(self):
        import rivals
        fcm.set_config(json.dumps(service_account()))
        tok = self.login()
        self.api("POST", "fcm", tok, {"token": "fcm_" + "a" * 40, "enabled": True})
        # 무료: 잠금
        j = self.api("GET", "rivals", tok)["json"]
        self.assertTrue(j["locked"] and j["renew"])
        self.assertEqual(self.api("POST", "rivals/add", tok, {"key": self.GAP})["status"], 403)
        self.assertEqual(self.api("GET", "rivals/search?q=" + nara_app.quote("갑정보"), tok)["status"], 403)
        rows = nara_app.bizone.member_rows(self.dir)
        rows[0]["plan"] = "월간"
        nara_app.bizone.save_member_rows(rows, self.dir)
        j = self.api("GET", "rivals", tok)["json"]
        self.assertEqual((j["locked"], j["max"], j["items"]), (False, 5, []))
        # 추천: 관심 키워드(정보화·유지보수) 낙찰을 많이 딴 회사 먼저
        sug = self.api("GET", "rivals/suggest", tok)["json"]["items"]
        self.assertEqual([(s["name"], s["hits"]) for s in sug], [("갑정보(주)", 2), ("을청소", 1)])
        self.assertEqual(sug[0]["bizno"], "111-22-23333")
        # 검색
        found = self.api("GET", "rivals/search?q=" + nara_app.quote("갑정보"), tok)["json"]["items"]
        self.assertEqual([(f["key"], f["n"], f["agencies"][:1]) for f in found], [(self.GAP, 2, ["가나시"])])
        # 등록 (우리 회사는 안 됨)
        self.assertEqual(self.api("POST", "rivals/add", tok, {"key": nara_app.bizone.re.sub(r"\D", "", self.BIZ1)})["status"], 400)
        j = self.api("POST", "rivals/add", tok, {"key": self.GAP, "name": "아무 이름"})["json"]
        self.assertEqual([(i["key"], i["name"], i["n"]) for i in j["items"]], [(self.GAP, "갑정보(주)", 2)])
        self.assertEqual([w["title"] for w in j["wins"]], ["다라청 정보화 전략", "가나시 정보화 유지보수"]
                         if j["wins"][0]["title"].startswith("다라청") else ["가나시 정보화 유지보수", "다라청 정보화 전략"])
        # 오늘 새 낙찰: 갑정보 → 처음 보는 기관 / 을청소(등록 안 함) → 무시
        day = datetime.date.today().strftime("%Y%m%d")
        self.raw(day, bids=[], awards=[
            {"_구분": "용역", "bidNtceNo": "N1", "bidNtceOrd": "000", "bidClsfcNo": "0", "rbidNo": "000", "bidNtceNm": "새기관 정보시스템 구축",
             "dminsttNm": "새기관", "bidwinnrNm": "갑정보(주)", "bidwinnrBizno": "111-22-23333", "sucsfbidAmt": "324000000",
             "sucsfbidRate": "87.9", "prtcptCnum": "8", "rlOpengDt": datetime.date.today().strftime("%Y-%m-%d 11:00:00")},
            {"_구분": "용역", "bidNtceNo": "N2", "bidNtceOrd": "000", "bidNtceNm": "다른 낙찰", "dminsttNm": "다라청",
             "bidwinnrNm": "을청소", "bidwinnrBizno": self.EUL, "sucsfbidAmt": "1000"}])
        res = nara_app.app_api.push_new(nara_app, datetime.date.today())
        self.assertEqual((res["rival"]["events"], res["rival"]["sent"]), (1, 1), res)
        p = [x for x in self.pushed if (x["data"] or {}).get("type") == "rival"][0]
        self.assertEqual(p["title"], "🏆 경쟁사 낙찰 · 갑정보(주)")
        self.assertEqual(p["body"], "새기관 정보시스템 구축 — 3억 2,400만원 · 낙찰률 87.9% · 8개사 참가 · 처음 낙찰한 기관")
        self.assertEqual(json.loads(p["data"]["notice"])["winner"], "갑정보(주)")
        self.assertEqual(nara_app.app_api.push_new(nara_app, datetime.date.today())["rival"]["events"], 0)   # 같은 낙찰 한 번
        self.assertIn("새기관 정보시스템 구축", [w["title"] for w in self.api("GET", "rivals", tok)["json"]["wins"]])
        # 매일 메일: 맞춤 공고 0건이어도 경쟁사 소식이 있으면 보냄, 보낸 소식은 다시 안 넣음
        sent = []

        def fake_send(to, subject, text, html=None, attachments=None):
            sent.append({"subject": subject, "html": html, "text": text})
        mres = {"results": [{"code": "000001", "mail": {"file": "none.xlsx"}, "bid": {"count": 0}}]}
        with mock.patch.object(mail, "configured", lambda: True), mock.patch.object(mail, "send", fake_send), \
                mock.patch.object(mail, "load", lambda: {"daily_on": True}):
            out = daily_mail.send_daily(mres, today=datetime.date.today())
            self.assertEqual((out["sent"], out.get("rival")), (1, 1), out)
            self.assertIn("경쟁사 낙찰 1건", sent[0]["subject"])
            self.assertIn("🏆 경쟁사 낙찰", sent[0]["html"])
            self.assertIn("처음 낙찰한 기관", sent[0]["text"])
            os.remove(os.path.join(TMP, "mail_daily.json"))
            out = daily_mail.send_daily(mres, today=datetime.date.today())
        self.assertEqual((out["sent"], out["noItems"]), (0, 1))
        # 엑셀 '경쟁사 낙찰' 시트
        path = os.path.join(TMP, "rv.xlsx")
        m = nara_app.bizone.plan_limit(nara_app.bizone.load_members(self.dir)[0][0])
        daily_mail.write_member_book(path, m, {"bid": [], "rival": rivals.sheet_items(m["bizno"])}, datetime.date.today(), "기간", "")
        import zipfile
        with zipfile.ZipFile(path) as z:
            wb = z.read("xl/workbook.xml").decode("utf-8")
        self.assertIn('name="경쟁사 낙찰"', wb)
        # 등록 한도 (월간 5곳)
        for i in range(4):
            self.assertEqual(self.api("POST", "rivals/add", tok, {"key": "99900000%02d" % i, "name": "회사%d" % i})["status"], 200)
        r = self.api("POST", "rivals/add", tok, {"key": "9990000099", "name": "여섯째"})
        self.assertEqual(r["status"], 400)
        self.assertIn("5곳까지", r["json"]["error"])
        j = self.api("POST", "rivals/remove", tok, {"key": self.GAP})["json"]
        self.assertNotIn(self.GAP, [i["key"] for i in j["items"]])


class TestSupport(TestPush):
    """고객센터 (support.py) — 본인 문의만 보임(함께 쓰는 사람끼리도), 관리자 답변 → 그 사람 푸시·새 답변 표시, 이어 묻기·닫기, FAQ 공개 여부, 하루 한도"""
    P2 = "010-2222-3333"

    def test_flow(self):
        fcm.set_config(json.dumps(service_account()))
        tok = self.login()
        self.api("POST", "fcm", tok, {"token": "fcm_" + "a" * 40, "enabled": True})
        # 연간으로 바꾸고 직원 한 명 추가 → 직원도 로그인
        rows = self.rows()
        rows[0]["plan"], rows[0]["until"] = "연간", "2099-12-31"
        nara_app.bizone.save_member_rows(rows, self.dir)
        self.assertEqual(self.api("POST", "users/add", tok, {"name": "이몽룡", "phone": self.P2, "email": "lee@example.com"})["status"], 200)
        self.code(phone=self.P2)
        tok2 = self.verify(self.mail.code(), phone=self.P2)["json"]["token"]
        self.api("POST", "fcm", tok2, {"token": "fcm_" + "b" * 40, "enabled": True})
        # 묻기
        self.assertEqual(self.api("POST", "support/ask", tok, {"cat": "알림·메일", "text": "짧음"})["status"], 400)
        r = self.api("POST", "support/ask", tok, {"cat": "알림·메일", "text": "알림이 안 와요. 어떻게 하나요?"})
        self.assertEqual(r["status"], 200, r["json"])
        qid = r["json"]["asked"]
        self.assertEqual([(q["cat"], q["status"]) for q in r["json"]["qna"]], [("알림·메일", "wait")])
        self.assertEqual(self.api("POST", "support/ask", tok2, {"cat": "없는분류", "text": "직원 문의입니다 다섯자"})["json"]["qna"][0]["cat"], "기타")
        # 본인 것만 — 직원은 대표 문의를 못 보고, 번호를 바꿔도 못 건드림
        j2 = self.api("GET", "support", tok2)["json"]
        self.assertEqual([q["msgs"][0]["text"] for q in j2["qna"]], ["직원 문의입니다 다섯자"])
        self.assertEqual(self.api("POST", "support/reply", tok2, {"id": qid, "text": "끼어들기"})["status"], 404)
        self.assertEqual(self.api("POST", "support/close", tok2, {"id": qid})["status"], 404)
        # 관리자: 둘 다 보임, 연락처는 가림
        a = self.admin()
        ov = a.get("/nara/api/admin/support")["json"]
        self.assertEqual(ov["waiting"], 2)
        self.assertNotIn("1234-5678", json.dumps(ov["qna"], ensure_ascii=False))
        r = a.post("/nara/api/admin/support/answer", {"id": qid, "text": "앱 설정에서 알림을 켜 주세요."})
        self.assertEqual(r["status"], 200, r["json"])
        self.assertEqual(r["json"]["pushed"]["sent"], 1)
        p = [x for x in self.pushed if (x["data"] or {}).get("type") == "support"]
        self.assertEqual([(x["token"][:5], x["data"]["qna_id"]) for x in p], [("fcm_a", str(qid))])   # 대표 기기에만
        j = self.api("GET", "support", tok)["json"]
        self.assertEqual((j["unread"], j["qna"][0]["status"], j["qna"][0]["msgs"][-1]["who"]), (1, "answered", "admin"))
        self.assertEqual(self.api("POST", "support/read", tok, {"id": qid})["json"]["unread"], 0)
        # 이어 묻기 → 다시 대기, 닫기
        j = self.api("POST", "support/reply", tok, {"id": qid, "text": "켰는데도 안 와요"})["json"]
        self.assertEqual(j["qna"][0]["status"], "wait")
        self.assertEqual(self.api("POST", "support/close", tok, {"id": qid})["json"]["qna"][0]["status"], "closed")
        # FAQ: 공개한 것만 앱에
        a.post("/nara/api/admin/faq/save", {"cat": "알림·메일", "q": "알림이 안 와요", "a": "설정에서 켜 주세요", "on": True})
        r = a.post("/nara/api/admin/faq/save", {"cat": "요금·연장", "q": "숨긴 질문", "a": "숨김", "on": False})
        self.assertEqual(len(r["json"]["faq"]), 2)
        self.assertEqual(a.post("/nara/api/admin/faq/save", {"q": "", "a": "x"})["status"], 400)
        self.assertEqual([f["q"] for f in self.api("GET", "support", tok)["json"]["faq"]], ["알림이 안 와요"])
        fid = [f for f in r["json"]["faq"] if f["q"] == "숨긴 질문"][0]["id"]
        self.assertEqual(len(a.post("/nara/api/admin/faq/delete", {"id": fid})["json"]["faq"]), 1)
        # 하루 한도
        for i in range(9):
            self.api("POST", "support/ask", tok, {"text": "한도 시험 문의 %d" % i})
        self.assertEqual(self.api("POST", "support/ask", tok, {"text": "열한 번째 문의"})["status"], 429)
        # 직원을 빼면 그 사람 문의도 지워짐
        me = self.api("GET", "me", tok)["json"]["member"]
        uid = [u["id"] for u in me["users"]["list"] if not u["owner"]][0]
        self.api("POST", "users/remove", tok, {"id": uid})
        self.assertEqual(sum(1 for q in a.get("/nara/api/admin/support")["json"]["qna"] if q["name"] == "이몽룡"), 0)
