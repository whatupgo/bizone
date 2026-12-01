# -*- coding: utf-8 -*-
"""
로컬 개발용 데이터(nara/dev/data) 만들기 — 운영 데이터(nara/data)는 읽기만 한다.

  python dev\seed.py          : API 목록·명세 캐시·인증키를 복사하고, 개발용 계정 2개를 만든다
  python dev\seed.py --reset  : dev/data 를 지우고 다시 만든다

개발용 계정 비밀번호는 dev/data/DEV_ACCOUNT.txt 에 저장된다 (NAS에 올리지 말 것).
"""
import os
import secrets
import shutil
import sys

DEV = os.path.dirname(os.path.abspath(__file__))
NARA = os.path.dirname(DEV)
PROD = os.path.join(NARA, "data")
DATA = os.path.join(DEV, "data")

if "--reset" in sys.argv and os.path.isdir(DATA):
    shutil.rmtree(DATA)
os.makedirs(os.path.join(DATA, "specs"), exist_ok=True)

# 1) 운영 쪽에서 복사 (계정·세션·사용량은 복사하지 않음)
copied = []
for name in ("apis.json", "key.txt"):
    src, dst = os.path.join(PROD, name), os.path.join(DATA, name)
    if os.path.exists(src) and not os.path.exists(dst):
        shutil.copy2(src, dst)
        copied.append(name)
spec_src = os.path.join(PROD, "specs")
if os.path.isdir(spec_src):
    for f in os.listdir(spec_src):
        if f.endswith(".json") and not os.path.exists(os.path.join(DATA, "specs", f)):
            shutil.copy2(os.path.join(spec_src, f), os.path.join(DATA, "specs", f))
            copied.append("specs/" + f)

# 2) 개발용 계정
os.environ["NARA_DATA"] = DATA
sys.path.insert(0, NARA)
import nara_app  # noqa: E402

acct = os.path.join(DATA, "DEV_ACCOUNT.txt")
if not nara_app.users():
    lines = []
    for name, admin in (("devadmin", True), ("devuser", False)):
        pw = "dev" + secrets.token_hex(5) + "1"
        err = nara_app.add_user(name, pw, admin)
        if err:
            sys.exit("계정 생성 실패: " + err)
        lines.append("%s\t%s\t%s" % (name, pw, "관리자" if admin else "일반"))
    with open(acct, "w", encoding="utf-8") as f:
        f.write("# 로컬 개발 서버 전용 계정 (http://127.0.0.1:8770/nara/)\n" + "\n".join(lines) + "\n")

print("dev/data 준비 완료. 복사: %s" % (", ".join(copied) or "(이미 있음)"))
print("인증키: %s" % ("있음" if os.path.exists(os.path.join(DATA, "key.txt")) else "없음 — 화면의 '인증키 설정'에서 등록"))
print("개발 계정: %s" % acct)
