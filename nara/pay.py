# -*- coding: utf-8 -*-
"""
유료 요금제 입금 안내 (2026-12-08) — 결제(PG) 연동 전까지 무통장 입금으로
- 관리자 '🔄 연장 신청' 탭 '입금 안내 설정' → data/pay.json {bank, account, holder, days, vat}
  (계좌는 서버에만 — 홈페이지 코드·공개 저장소에 안 들어감. 신청 응답으로만 내려감)
- 홈페이지 서비스 신청에서 월간·연간을 고르면: 무료 체험으로 바로 시작 + 연장 신청(대기) 자동 등록 + 완료 화면·메일로 입금 안내
- 연장신청도 같은 입금 안내. 관리자가 입금 확인 → 승인하면 '이용 시작' 메일
- 메일은 mail.py 가 설정돼 있을 때만, 실패해도 신청은 그대로 (결과는 응답 mailed 로)
"""
import datetime
import html
import os

import bizone

PAY_FILE = "pay.json"
DEFAULT_DAYS = 7          # 입금 기한(신청일부터)
SITE = "https://wonpick.dscloud.biz/"


def _path():
    return os.path.join(bizone.data_dir(), PAY_FILE)


def settings():
    d = bizone._jread(_path(), {}) or {}
    return {"bank": str(d.get("bank") or ""), "account": str(d.get("account") or ""), "holder": str(d.get("holder") or ""),
            "days": int(d.get("days") or DEFAULT_DAYS), "vat": bool(d.get("vat", True))}


def ready(s=None):
    s = s or settings()
    return bool(s["bank"] and s["account"] and s["holder"])


def save(body):
    """관리자 저장 → 저장한 설정. 형식 틀리면 ValueError"""
    clean = lambda k, n: " ".join(str(body.get(k) or "").split())[:n]   # noqa: E731
    bank, account, holder = clean("bank", 30), clean("account", 40), clean("holder", 40)
    if account and not all(c.isdigit() or c in "- " for c in account):
        raise ValueError("계좌번호는 숫자와 - 만 넣어 주세요.")
    try:
        days = int(body.get("days") or DEFAULT_DAYS)
    except (TypeError, ValueError):
        raise ValueError("입금 기한(일)을 숫자로 넣어 주세요.")
    if not 1 <= days <= 30:
        raise ValueError("입금 기한은 1~30일로 넣어 주세요.")
    d = {"bank": bank, "account": account, "holder": holder, "days": days, "vat": body.get("vat") is not False}
    bizone._jwrite(_path(), d)
    return d


def amounts(plan, vat=True):
    """(공급가, 부가세, 입금액)"""
    price = bizone.PLAN_PRICE.get(plan, 0)
    tax = price // 10 if vat else 0
    return price, tax, price + tax


def info(plan, member, no="", today=None):
    """신청 응답·메일에 넣을 입금 안내 (계좌 미설정이면 ready False — 화면은 '담당자가 연락' 문구)"""
    s = settings()
    today = today or datetime.date.today()
    price, tax, total = amounts(plan, s["vat"])
    out = {"plan": plan, "months": bizone.PLAN_MONTHS.get(plan, 0), "price": price, "vat": tax, "total": total,
           "due": (today + datetime.timedelta(days=s["days"])).isoformat(), "payer": str(member.get("name") or "")[:20],
           "code": str(member.get("code") or ""), "no": str(no or ""), "ready": ready(s)}
    if out["ready"]:
        out.update(bank=s["bank"], account=s["account"], holder=s["holder"])
    return out


def won(n):
    return "{:,}원".format(int(n or 0))


def _pay_lines(p):
    lines = ["요금제: %s (%d개월)" % (p["plan"], p["months"]),
             "입금액: %s%s" % (won(p["total"]), " (공급가 %s + 부가세 %s)" % (won(p["price"]), won(p["vat"])) if p["vat"] else "")]
    if p["ready"]:
        lines += ["입금 계좌: %s %s (예금주 %s)" % (p["bank"], p["account"], p["holder"]),
                  "입금자명: %s (다른 이름으로 보내시면 회원번호 %s 를 함께 적어 주세요)" % (p["payer"], p["code"]),
                  "입금 기한: %s" % p["due"]]
    else:
        lines += ["입금 계좌는 담당자가 남겨주신 연락처로 따로 안내해 드려요."]
    return lines


# ---------------------------------------------------------------- 메일 본문 (텍스트 + 간단한 HTML)
def _html(title, intro, rows, outro, box=None):
    e = html.escape
    tr = "".join('<tr><td style="padding:7px 0;color:#6B6890;width:96px;vertical-align:top">%s</td><td style="padding:7px 0;font-weight:600">%s</td></tr>'
                 % (e(k), e(v)) for k, v in rows)
    boxh = ""
    if box:
        boxh = ('<div style="margin:18px 0;padding:16px 18px;border-radius:14px;background:#F1EFFF">'
                '<div style="font-weight:800;color:#4B3BFF;margin-bottom:6px">%s</div>%s</div>'
                % (e(box[0]), "".join('<div style="padding:3px 0">%s</div>' % e(x) for x in box[1])))
    return ('<div style="font-family:Apple SD Gothic Neo,Malgun Gothic,sans-serif;max-width:560px;margin:0 auto;color:#14113D;line-height:1.6">'
            '<div style="background:#4B3BFF;color:#fff;padding:22px 24px;border-radius:16px 16px 0 0;font-size:20px;font-weight:800">%s</div>'
            '<div style="border:1px solid #E6E4F2;border-top:0;padding:22px 24px;border-radius:0 0 16px 16px">'
            '<p style="margin:0 0 12px">%s</p><table style="border-collapse:collapse;width:100%%">%s</table>%s'
            '<p style="margin:16px 0 0;color:#6B6890;font-size:13px">%s</p>'
            '<p style="margin:16px 0 0;font-size:13px"><a href="%s" style="color:#4B3BFF">원픽 홈페이지</a></p></div></div>'
            % (e(title), e(intro), tr, boxh, e(outro), SITE))


def _text(title, intro, rows, outro, box=None):
    out = ["[원픽] " + title, "", intro, ""] + ["%s: %s" % kv for kv in rows]
    if box:
        out += ["", "■ " + box[0]] + ["- " + x for x in box[1]]
    return "\n".join(out + ["", outro, "", SITE])


def _rows(m):
    rows = [("회원번호", m.get("code", "")), ("사업명", m.get("name", "")), ("공고 구분", m.get("kinds", "") or "용역"),
            ("포함 단어", m.get("include", ""))]
    if m.get("exclude"):
        rows.append(("제외 단어", m["exclude"]))
    return rows


def signup_mail(m, p=None, updated=False):
    """서비스 신청 확인 메일 (제목, 텍스트, HTML). p = 유료 선택 시 입금 안내"""
    title = "신청 내용이 바뀌었어요" if updated else "서비스 신청이 완료됐어요"
    intro = "%s님, 원픽 맞춤 조달정보 서비스를 신청해 주셔서 감사합니다." % (m.get("person") or m.get("name") or "")
    box, outro = None, "앱은 등록한 사업자번호와 연락처로 로그인하고, 인증번호는 이 메일 주소로 보내 드려요."
    if p:
        box = ("%s 요금제 입금 안내" % p["plan"], _pay_lines(p) + ["입금 전에도 무료 체험으로 바로 공고를 받아 보실 수 있어요. 입금이 확인되면 %s 요금제로 바꿔 드리고 메일로 알려 드릴게요." % p["plan"]])
    else:
        outro = "무료 체험은 가입일부터 1개월, 포함 단어 3개까지 입찰공고를 받아요. 계속 이용하시려면 홈페이지 맨 아래 '연장신청'에서 월간·연간을 골라 주세요. " + outro
    subj = "[원픽] " + title + (" — %s 입금 안내" % p["plan"] if p else "")
    return subj, _text(title, intro, _rows(m), outro, box), _html(title, intro, _rows(m), outro, box)


def renew_mail(m, p):
    title = "%s 연장 신청이 접수됐어요" % p["plan"]
    intro = "%s님, 원픽 이용 연장을 신청해 주셔서 감사합니다. 아래 계좌로 입금해 주시면 확인 후 이용기간을 늘려 드려요." % (m.get("person") or m.get("name") or "")
    rows = [("회원번호", m.get("code", "")), ("사업명", m.get("name", "")), ("접수번호", p.get("no", ""))]
    return ("[원픽] %s 연장 신청 — 입금 안내" % p["plan"], _text(title, intro, rows, "문의는 이 메일에 답장해 주세요.", ("입금 안내", _pay_lines(p))),
            _html(title, intro, rows, "문의는 이 메일에 답장해 주세요.", ("입금 안내", _pay_lines(p))))


def start_mail(m, plan, period):
    title = "%s 이용이 시작됐어요" % plan
    intro = "%s님, 입금을 확인했어요. 이용해 주셔서 감사합니다." % (m.get("person") or m.get("name") or "")
    rows = [("회원번호", m.get("code", "")), ("사업명", m.get("name", "")), ("요금제", plan), ("이용기간", period)]
    extra = ["포함 단어 제한 없이 입찰공고·사전규격·개찰결과를 받아요."]
    if plan == "연간":
        extra += ["앱 설정 → 함께 쓰는 사람에서 직원 2명까지 추가할 수 있어요.", "매달 낙찰 결과 통계 리포트를 보내 드려요."]
    outro = "관심 조건은 앱 설정 → 관심 조건에서 바꿀 수 있어요."
    return ("[원픽] " + title, _text(title, intro, rows, outro, ("이제 이렇게 달라져요", extra)),
            _html(title, intro, rows, outro, ("이제 이렇게 달라져요", extra)))


def send(to, built):
    """(제목, 텍스트, HTML) 발송 → '' 성공 / 사유. 메일 미설정·실패여도 예외 없음"""
    import mail
    if not to:
        return "이메일 없음"
    try:
        if not mail.configured():
            return "메일 발송 미설정"
        mail.send(to, built[0], built[1], built[2])
        return ""
    except Exception as e:
        return str(e)[:200]
