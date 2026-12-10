"use strict";
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const src = x => x.source && x.source !== "나라장터" ? `<b>${esc(x.source)}</b> · ` : "";   // LH·방위사업청 표시 (2026-12-07)
const get = u => fetch(u, {cache:"no-store"}).then(r => r.json());
const post = (u, o) => fetch(u, {method:"POST", headers:{"Content-Type":"application/json","X-Requested-With":"nara"}, body:JSON.stringify(o || {})}).then(r => r.json());
const yes = v => /^(y|yes|o|1|true|예|사용)$/i.test(String(v || "").trim());
let COLS = [], MEMBERS = [], CANCELS = [], CUR = null;

function toast(t){ const el = $("#toast"); el.textContent = t; el.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.remove("show"), 2200); }
function state(m){
  if (yes(m.cancelled)) return ["cancel", '<span class="pill p-cancel">해지</span>'];
  if (m._error) return ["err", '<span class="pill p-err" title="' + esc(m._error) + '">조건 오류</span>'];
  if (m._expired) { const free = !m.plan || /무료/.test(m.plan);
    return ["expired", `<span class="pill p-exp" title="${free ? "무료 기간(1개월)" : esc(m.plan) + " 이용기간"} 종료 — ${esc(m._freeUntil)}부터 발송 중지. 연장신청 승인(또는 요금제·이용종료일 수정)하면 다시 발송">⏸ ${free ? "무료" : esc(m.plan)} 만료</span>`]; }
  if (m._active) return ["on", '<span class="pill p-on">사용 중</span>'];
  return ["off", '<span class="pill p-off">사용 안 함</span>'];
}

/* ---------- 회원 ---------- */
const SHOW = [["code","코드"],["_plan","요금제"],["joined","가입일"],["renewed","갱신일"],["_lastDay","이용 마지막 날"],["name","사업명"],["bizno","사업자번호"],
  ["person","이름"],["_team","함께 쓰는 사람"],["phone","연락처"],["email","이메일"],["include","포함"],["exclude","제외"],["kinds","구분"],["pre","사전규격"]];
const PLAN_CLS = {"무료": "p-free", "월간": "p-month", "연간": "p-year"};
function cell(m, k){
  if (k === "_plan") return `<span class="pill ${PLAN_CLS[m._plan] || "p-off"}">${esc(m._plan || "무료")}</span>`;
  if (k === "joined") return esc(String(m.joined || "").slice(0, 10));
  if (k === "renewed") return m.renewed ? esc(m.renewed) : '<span class="hint">-</span>';
  if (k === "_team") {   /* 함께 쓰는 사람 (연간 대표 포함 최대 3명, 2026-12-09) — 누르면 회원 창의 '함께 쓰는 사람'으로 */
    const us = m._users || [], max = m._maxUsers || 1;
    if (!us.length) return max > 1 ? `<span class="team" data-team="1">👥 1/${max} <span class="hint">추가 ›</span></span>` : '<span class="hint">-</span>';
    const tip = us.map(u => `${u.name} ${fmtPhone(u.phone)} ${u.email}${u.active ? "" : " (쉼)"}`).join("\n");
    return `<span class="team" data-team="1" title="${esc(tip)}">👥 ${1 + us.filter(u => u.active).length}/${max} · ${esc(us.map(u => u.name).join(", "))}</span>`;
  }
  if (k === "_lastDay") return m._lastDay ? esc(m._lastDay) + (m._plan === "무료" ? ' <span class="hint">(체험)</span>' : "") : '<span class="hint">기한 없음</span>';
  return esc(m[k]);
}
async function loadMembers(){
  const r = await get("api/admin/members");
  if (!r.ok) { $("#mBody").innerHTML = `<tr><td class="empty" colspan="15">${esc(r.error || "불러오지 못했습니다")}</td></tr>`; return; }
  COLS = r.cols; MEMBERS = r.members;
  $("#mHead").innerHTML = "<tr>" + SHOW.map(c => `<th>${c[1]}</th>`).join("") + "<th>상태</th></tr>";
  renderMembers(); stats();
}
function renderMembers(){
  const q = $("#q").value.trim().toLowerCase().replace(/-/g, ""), f = $("#filter").value;
  $("#smsAllBtn").hidden = f !== "expired" || !MEMBERS.some(m => state(m)[0] === "expired");
  const pf = $("#planFilter").value;
  const rows = MEMBERS.filter(m => (!f || state(m)[0] === f) && (!pf || m._plan === pf) &&
    (!q || ["name","bizno","person","phone","email","include","code"].some(k => String(m[k] || "").toLowerCase().replace(/-/g, "").includes(q)) ||
      (m._users || []).some(u => [u.name, u.phone, u.email].some(v => String(v || "").toLowerCase().replace(/-/g, "").includes(q)))));
  $("#mBody").innerHTML = rows.length ? rows.map(m => `<tr data-code="${esc(m.code)}">` +
    SHOW.map(c => `<td class="${c[0] === "include" || c[0] === "exclude" ? "kw" : "nowrap"}">${cell(m, c[0])}</td>`).join("") +
    `<td class="nowrap">${state(m)[1]}${m._smsAt ? ` <span class="hint" title="마지막 문자 ${esc(m._smsAt)}">💬 ${esc(m._smsAt.slice(5, 10))}</span>` : ""}</td></tr>`).join("")
    : `<tr><td class="empty" colspan="15">${MEMBERS.length ? "조건에 맞는 회원이 없습니다." : "아직 회원이 없습니다."}</td></tr>`;
}
function field(k, label, v){
  const wide = ["include","exclude","memo","email"].includes(k) ? " wide" : "";
  const sel = (opts) => `<select name="${k}">${opts.map(o => `<option value="${o[0]}"${String(v || "") === o[0] ? " selected" : ""}>${o[1]}</option>`).join("")}</select>`;
  let input;
  if (k === "pre" || k === "active") input = sel([["Y","Y (예)"],["N","N (아니오)"]]);
  else if (k === "cancelled") input = sel([["","아니오"],["Y","Y (해지)"]]);
  else if (k === "plan") input = sel([["","무료 (비움)"],["무료","무료"],["월간","월간"],["연간","연간 (리포트 제공)"]]);
  else input = `<input name="${k}" value="${esc(v)}"${k === "code" ? " readonly" : ""} autocomplete="off">`;
  if ((k === "pre" || k === "active") && !v) input = input.replace('value="Y"', 'value="Y" selected');
  return `<div class="${wide.trim()}"><label>${esc(label)}</label>${input}</div>`;
}
function openMember(m){
  CUR = m;
  $("#dlgTitle").textContent = m ? `${m.name || "(이름 없음)"} — ${m.code || "코드 미발급"}` : "회원 추가";
  $("#dlgState").innerHTML = m ? state(m)[1] + (m._freeUntil && !yes(m.cancelled) ? ` <span class="hint">${esc(m._freeUntil)}부터 발송 중지${m._expired ? " (연장신청 승인 또는 요금제·이용종료일 수정 시 재개)" : ""}</span>` : "") : "";
  $("#dlgBody").innerHTML = COLS.map(c => field(c[0], c[1], m ? m[c[0]] : (c[0] === "kinds" ? "용역" : ""))).join("") +
    (m && m._error ? `<div class="wide msg err">⚠ ${esc(m._error)}</div>` : "") +
    (m ? `<div class="wide users" id="usersBox"></div>` : "");
  if (m) renderUsers(m._users || []);
  $("#delBtn").hidden = !m; $("#notifyBtn").hidden = !m; $("#notifyCancelBtn").hidden = !m; $("#smsBtn").hidden = !m; $("#dlgMsg").textContent = ""; $("#dlgMsg").className = "msg";
  $("#dlg").showModal();
}
const fmtPhone = p => { const d = String(p || "").replace(/\D/g, ""); return d.length === 11 ? d.replace(/(\d{3})(\d{4})(\d{4})/, "$1-$2-$3") : d.length === 10 ? d.replace(/(\d{2,3})(\d{3,4})(\d{4})/, "$1-$2-$3") : p || ""; };
/* 함께 쓰는 사람 — 연간 요금제는 대표 포함 최대 3명 (앱 로그인·푸시·매일 메일). 입력 칸엔 name 이 없어 회원 저장에 안 섞임 */
function renderUsers(list){
  const m = CUR, max = m._maxUsers || 1, box = $("#usersBox");
  CUR._users = list;
  const rows = list.map(u => `<tr><td>${esc(u.name)}</td><td>${esc(fmtPhone(u.phone))}</td><td>${esc(u.email)}</td>` +
    `<td>${u.active ? "" : '<span class="pill p-off" title="요금제 인원 초과 — 연간이면 다시 사용">쉼</span>'}</td>` +
    `<td class="hint">${esc(String(u.added || "").slice(0, 10))}</td>` +
    `<td><button type="button" class="btn" data-uid="${esc(u.id)}">빼기</button></td></tr>`).join("");
  box.innerHTML = `<h3>👥 함께 쓰는 사람 <span class="hint">대표 포함 ${1 + list.filter(u => u.active).length}/${max}명 · ` +
    `${max > 1 ? "추가한 사람도 앱 로그인·푸시·매일 메일을 받아요" : "연간 요금제에서 대표 포함 최대 3명까지 (지금은 대표만)"}</span></h3>` +
    `<table><tr><td><b>${esc(m.person)}</b> <span class="hint">대표</span></td><td>${esc(m.phone)}</td><td>${esc(m.email)}</td><td></td><td></td><td></td></tr>${rows}</table>` +
    (max > 1 && list.length < max - 1 ? `<div class="uadd"><input id="uName" placeholder="이름" autocomplete="off">` +
      `<input id="uPhone" placeholder="연락처 010-0000-0000" autocomplete="off"><input id="uEmail" placeholder="이메일 (로그인 인증번호·매일 메일)" autocomplete="off">` +
      `<button type="button" class="btn primary" id="uAdd">추가</button></div>` : "");
}
$("#dlgBody").addEventListener("keydown", e => { if (e.key === "Enter" && e.target.closest(".uadd")) { e.preventDefault(); $("#uAdd").click(); } });
$("#dlgBody").addEventListener("click", async e => {
  const add = e.target.closest("#uAdd"), del = e.target.closest("[data-uid]");
  if (!CUR || !(add || del)) return;
  let r;
  if (add) {
    r = await post("api/admin/members/users/add", {code: CUR.code, name: $("#uName").value.trim(), phone: $("#uPhone").value.trim(), email: $("#uEmail").value.trim()});
  } else {
    if (!confirm("이 사람을 함께 쓰는 사람에서 뺄까요? 앱에서 바로 로그아웃되고 메일도 안 가요.")) return;
    r = await post("api/admin/members/users/remove", {code: CUR.code, id: del.dataset.uid});
  }
  if (!r.ok) { $("#dlgMsg").textContent = r.error || "처리하지 못했습니다"; $("#dlgMsg").className = "msg err"; return; }
  $("#dlgMsg").textContent = ""; renderUsers(r.users.filter(u => !u.owner)); toast(add ? "추가했습니다" : "뺐습니다"); loadMembers();
});
$("#mBody").onclick = e => {
  const tr = e.target.closest("tr[data-code]"); if (!tr) return;
  openMember(MEMBERS.find(m => m.code === tr.dataset.code));
  if (e.target.closest("[data-team]")) { const b = $("#usersBox"); if (b) { b.scrollIntoView({block: "center"}); b.classList.add("flash"); setTimeout(() => b.classList.remove("flash"), 1500); } }
};
$("#addBtn").onclick = () => openMember(null);
$("#cancelBtn").onclick = () => $("#dlg").close();
$("#q").oninput = renderMembers; $("#filter").onchange = renderMembers; $("#planFilter").onchange = renderMembers;
$("#sExpBox").onclick = () => { document.querySelector('.tab[data-tab="members"]').click(); $("#filter").value = "expired"; renderMembers(); };
$("#mForm").onsubmit = async e => {
  e.preventDefault();
  const fields = {}; new FormData($("#mForm")).forEach((v, k) => { if (k !== "code") fields[k] = v; });
  $("#saveBtn").disabled = true;
  const r = await post("api/admin/members/save", {code: CUR ? CUR.code : "", fields});
  $("#saveBtn").disabled = false;
  if (!r.ok) { $("#dlgMsg").textContent = r.error || "저장하지 못했습니다"; $("#dlgMsg").className = "msg err"; return; }
  $("#dlg").close(); toast("저장했습니다"); loadMembers();
};
[$("#notifyBtn"), $("#notifyCancelBtn")].forEach(b => b.onclick = async () => {
  if (!CUR) return;
  b.disabled = true;
  const r = await post("api/admin/members/notify", {code: CUR.code, kind: b.dataset.kind});
  b.disabled = false;
  if (!r.ok) { $("#dlgMsg").textContent = r.error; $("#dlgMsg").className = "msg err"; return; }
  toast(`텔레그램으로 ${b.dataset.kind === "cancel" ? "해지" : "신청"} 알림을 보냈어요`);
});
$("#delBtn").onclick = async () => {
  if (!CUR || !confirm(`${CUR.name} (${CUR.code}) 회원을 삭제할까요? (함께 쓰는 사람도 같이 지워짐)\n되돌릴 수 없습니다. 해지 처리만 하려면 '해지여부'를 Y 로 저장하세요.`)) return;
  const r = await post("api/admin/members/delete", {code: CUR.code});
  if (!r.ok) { alert(r.error); return; }
  $("#dlg").close(); toast("삭제했습니다"); loadMembers();
};

/* ---------- 연장 신청 ---------- */
let RENEWALS = [];
async function loadRenewals(){
  const r = await get("api/admin/renewals");
  if (!r.ok) { $("#rnBody").innerHTML = `<tr><td class="empty" colspan="15">${esc(r.error || "불러오지 못했습니다")}</td></tr>`; return; }
  RENEWALS = r.renewals; renderRenewals(); stats();
  if (r.pay) showPay(r.pay);
}
/* 입금 안내 설정 (2026-12-08) */
function showPay(p){
  $("#payBank").value = p.bank || ""; $("#payHolder").value = p.holder || ""; $("#payAccount").value = p.account || "";
  $("#payDays").value = p.days || 7;
  $("#payState").innerHTML = p.ready ? `<span class="pill p-on">설정됨</span> ${esc(p.bank)} ${esc(p.account)} (${esc(p.holder)})`
    : `<span class="pill p-wait">미설정</span> 계좌를 넣기 전에는 "담당자가 연락처로 입금 안내"라고만 보여요`;
}
$("#payForm").onsubmit = async e => {
  e.preventDefault();
  const r = await post("api/admin/pay/save", {bank: $("#payBank").value, holder: $("#payHolder").value, account: $("#payAccount").value,
    days: +$("#payDays").value});
  if (!r.ok) { $("#payMsg").textContent = r.error; return; }
  $("#payMsg").textContent = ""; showPay(r); toast("입금 안내 설정을 저장했습니다");
};
function renderRenewals(){
  const f = $("#rnFilter").value, rows = RENEWALS.filter(c => !f || c.status === f);
  const pill = s => `<span class="pill ${s === "대기" ? "p-wait" : s === "승인" ? "p-on" : "p-off"}">${esc(s)}</span>`;
  $("#rnBody").innerHTML = rows.length ? rows.map(c => `<tr style="cursor:default">
    <td class="nowrap">${esc(c.no)}</td><td class="nowrap">${esc(c.requested)}</td><td class="nowrap">${esc(c.code)}</td><td class="nowrap">${esc(c.name)}</td>
    <td class="nowrap">${esc(c.bizno)}</td><td class="nowrap">${esc(c.person)}</td><td class="nowrap">${esc(c.phone)}</td>
    <td class="nowrap">${esc(c._curPlan)}${c._curStop ? `<br><span class="hint">${esc(c._curStop)}부터 중지</span>` : ""}</td>
    <td class="nowrap"><b>${esc(c.plan)}</b></td><td class="nowrap">${esc(c.price)}원</td><td>${pill(c.status)}</td>
    <td class="nowrap">${esc(c.period || (c._newPeriod ? "승인 시 " + c._newPeriod : ""))}</td><td class="nowrap">${esc(c.handled_by)}</td><td class="kw">${esc(c.memo)}</td>
    <td class="nowrap">${c.status === "대기" ? `<button class="btn sm ok" data-ok="${esc(c.no)}">입금 확인·승인</button> <button class="btn sm danger" data-no="${esc(c.no)}">반려</button>` : ""}</td></tr>`).join("")
    : `<tr><td class="empty" colspan="15">${f === "대기" ? "승인을 기다리는 연장 신청이 없습니다." : "연장 신청이 없습니다."}</td></tr>`;
}
$("#rnFilter").onchange = renderRenewals;
$("#rnBody").onclick = async e => {
  const ok = e.target.dataset.ok, no = e.target.dataset.no;
  if (ok) {
    const c = RENEWALS.find(x => x.no === ok);
    if (!confirm(`${c.name} (${c.bizno}) — ${c.plan} ${c.price}원\n입금을 확인했고 연장을 승인할까요?\n\n· 이용기간 ${c._newPeriod || ""}\n· 회원 DB 요금제 ${c.plan}·이용종료일 기록, 사용 Y`)) return;
    const r = await post("api/admin/renewals/approve", {no: ok});
    if (!r.ok) { alert(r.error); return; }
    toast(`승인했습니다 (${r.period})${r.mailed ? " · 이용 시작 메일 보냄" : r.mailed === false ? " · 메일은 못 보냄" : ""}`); loadRenewals(); loadMembers();
  } else if (no) {
    const memo = prompt("반려 사유(선택)를 입력하세요", "");
    if (memo === null) return;
    const r = await post("api/admin/renewals/reject", {no, memo});
    if (!r.ok) { alert(r.error); return; }
    toast("반려했습니다"); loadRenewals();
  }
};

/* ---------- 해지 신청 ---------- */
async function loadCancels(){
  const r = await get("api/admin/cancels");
  if (!r.ok) { $("#cBody").innerHTML = `<tr><td class="empty" colspan="13">${esc(r.error || "불러오지 못했습니다")}</td></tr>`; return; }
  CANCELS = r.cancels; renderCancels(); stats();
}
function renderCancels(){
  const f = $("#cFilter").value, rows = CANCELS.filter(c => !f || c.status === f);
  const pill = s => `<span class="pill ${s === "대기" ? "p-wait" : s === "승인" ? "p-cancel" : "p-off"}">${esc(s === "승인" ? "승인(해지)" : s)}</span>`;
  $("#cBody").innerHTML = rows.length ? rows.map(c => `<tr style="cursor:default">
    <td class="nowrap">${esc(c.no)}</td><td class="nowrap">${esc(c.requested)}</td><td class="nowrap">${esc(c.code)}</td><td class="nowrap">${esc(c.name)}</td>
    <td class="nowrap">${esc(c.bizno)}</td><td class="nowrap">${esc(c.person)}</td><td class="nowrap">${esc(c.phone)}</td><td class="nowrap">${esc(c.email)}</td>
    <td>${pill(c.status)}</td><td class="nowrap">${esc(c.cancel_date)}</td><td class="nowrap">${esc(c.handled_by)}</td><td class="kw">${esc(c.memo)}</td>
    <td class="nowrap">${c.status === "대기" ? `<button class="btn sm ok" data-ok="${esc(c.no)}">승인</button> <button class="btn sm danger" data-no="${esc(c.no)}">반려</button>` : ""}</td></tr>`).join("")
    : `<tr><td class="empty" colspan="13">${f === "대기" ? "승인을 기다리는 해지 신청이 없습니다." : "해지 신청이 없습니다."}</td></tr>`;
}
$("#cFilter").onchange = renderCancels;
$("#cBody").onclick = async e => {
  const ok = e.target.dataset.ok, no = e.target.dataset.no;
  if (ok) {
    const c = CANCELS.find(x => x.no === ok);
    if (!confirm(`${c.name} (${c.bizno}) 해지를 승인할까요?\n\n· 해지 목록에 해지일자 기록\n· 회원 해지여부 Y, 사용 N`)) return;
    const r = await post("api/admin/cancels/approve", {no: ok});
    if (!r.ok) { alert(r.error); return; }
    toast(r.warning || "해지 승인했습니다"); loadCancels(); loadMembers();
  } else if (no) {
    const memo = prompt("반려 사유(선택)를 입력하세요", "");
    if (memo === null) return;
    const r = await post("api/admin/cancels/reject", {no, memo});
    if (!r.ok) { alert(r.error); return; }
    toast("반려했습니다"); loadCancels();
  }
};

/* ---------- 낙찰 리포트 ---------- */
let REPORTS = null;
const ymInput = ym => ym.slice(0, 4) + "-" + ym.slice(4, 6);
async function loadReports(){
  const r = await get("api/admin/reports");
  if (!r.ok) { $("#rInfo").textContent = r.error || "불러오지 못했습니다"; return; }
  REPORTS = r;
  if (!$("#rMonth").value) $("#rMonth").value = ymInput(r.defaultMonth);
  $("#rDay").textContent = r.reportDay;
  const cov = Object.entries(r.coverage).map(([k, c]) => {
    const p = c.total ? Math.round(c.got * 100 / c.total) : 0;
    return `${esc(k)} <span class="bar"><i style="width:${p}%"></i></span>${c.got}/${c.total}일`;
  }).join(" &nbsp; · &nbsp; ");
  const st = r.state && r.state.month ? `마지막 자동 생성: <b>${esc(r.state.month.slice(0,4))}년 ${+r.state.month.slice(4)}월분</b> (${esc(r.state.at)}, ${r.state.count}건)` : "아직 자동 생성 기록 없음";
  $("#rInfo").innerHTML = (r.registered ? "" : `<div class="msg err">⚠ 낙찰정보서비스(15129397)가 조회기 API 목록에 없습니다. 조회기 '⚙ 관리'에서 등록하세요.</div>`) +
    `<b>낙찰 데이터 수집</b> (${esc(r.since)} 부터, 최근 ${r.trendMonths}개월 · 매일 저녁 자동 보충): ${cov || "사용 중인 회원이 없습니다"}<br>${st}`;
  renderReports();
}
function renderReports(){
  if (!REPORTS) return;
  const f = $("#rFilter").value;
  const rows = REPORTS.members.filter(m => !m.cancelled && (!f || (m.plan || "") === f));
  $("#rBody").innerHTML = rows.length ? rows.map(m => `<tr style="cursor:default">
    <td class="nowrap">${esc(m.code)}</td><td class="nowrap">${esc(m.name)}</td>
    <td>${m.plan === "연간" ? '<span class="pill p-on">연간</span>' : esc(m.plan || "무료")}</td>
    <td class="files">${m.files.map(x => `<a href="api/admin/reports/file?c=${encodeURIComponent(m.code)}&f=${encodeURIComponent(x.name)}" title="${esc(x.mtime)} · ${(x.size/1024).toFixed(0)}KB">⬇ ${esc(x.month.slice(0,4))}.${esc(x.month.slice(4))}</a>`).join("") || '<span style="color:var(--muted)">없음</span>'}</td>
    <td class="nowrap"><button class="btn sm" data-make="${esc(m.code)}">리포트 만들기</button></td></tr>`).join("")
    : `<tr><td class="empty" colspan="5">${f ? "요금제가 연간인 회원이 없습니다. 회원 관리에서 요금제를 '연간'으로 바꾸세요." : "회원이 없습니다."}</td></tr>`;
}
$("#rFilter").onchange = renderReports;
$("#rBody").onclick = async e => {
  const code = e.target.dataset.make; if (!code) return;
  const ym = $("#rMonth").value.replace("-", "");
  if (!/^\d{6}$/.test(ym)) { alert("리포트 달을 고르세요"); return; }
  const btn = e.target; btn.disabled = true; btn.textContent = "만드는 중…";
  try {
    const r = await post("api/admin/reports/make", {code, month: ym});
    if (!r.ok) { alert(r.error || "만들지 못했습니다"); return; }
    toast(`${r.name} ${ym.slice(0,4)}.${ym.slice(4)} 리포트 — 낙찰 ${r.count}건` + (r.incomplete ? " (데이터 일부 수집 중)" : ""));
    loadReports();
  } finally { btn.disabled = false; btn.textContent = "리포트 만들기"; }
};

/* ---------- 🗄 데이터 현황 (agency.py) ---------- */
const nf = n => (n ?? 0).toLocaleString("ko-KR");
const wonK = w => { w = +w || 0; const e = Math.floor(w / 1e8), m = Math.floor(w % 1e8 / 1e4);
  return e ? `${nf(e)}억${m ? " " + nf(m) + "만" : ""}원` : m ? `${nf(m)}만원` : `${nf(w)}원`; };
const kb = b => b > 1048576 ? (b / 1048576).toFixed(1) + "MB" : Math.max(1, Math.round(b / 1024)) + "KB";
const dYmd = s => s.length === 8 ? `${s.slice(0,4)}.${s.slice(4,6)}.${s.slice(6)}` : s.length === 6 ? `${s.slice(0,4)}.${s.slice(4)}` : s;
async function loadData(){
  const r = await get("api/admin/data");
  if (!r.ok) { $("#dCards").innerHTML = `<div class="msg err">${esc(r.error || "불러오지 못했습니다")}</div>`; return; }
  const db = r.db;
  $("#dCards").innerHTML = db.ok ? [["입찰공고 · 사전규격 이력", nf(db.bids) + " · " + nf(db.pres) + "건"], ["낙찰 이력", nf(db.rows) + "건"],
    ["발주기관 · 낙찰업체", nf(db.agencies) + " · " + nf(db.companies) + "곳"], ["낙찰금액 합계", wonK(db.amount)]].map(([k, v]) => `<div class="dcard"><span>${k}</span><b>${v}</b></div>`).join("")
    : `<div class="msg err">이력 DB 오류: ${esc(db.error || "")}</div>`;
  $("#dSrc").innerHTML = r.sources.map(s => `<tr style="cursor:default"><td class="nowrap"><b>${esc(s.label)}</b></td><td class="nowrap" style="color:var(--muted)">${esc(s.path)}</td>
    <td>${esc(s.keep)}</td><td class="nowrap">${s.files ? nf(s.files) + "개" + (s.gz ? ` <span style="color:var(--muted)">(압축 ${nf(s.gz)})</span>` : "") : '<span style="color:var(--hot)">없음</span>'}</td>
    <td class="nowrap">${s.files ? dYmd(s.first) + " ~ " + dYmd(s.last) : "-"}</td><td>${s.files ? kb(s.size) : "-"}</td><td class="nowrap">${esc(s.updated || "-")}</td></tr>`).join("")
    + (db.ok ? `<tr style="cursor:default;background:#FAF9FF"><td><b>수집 이력 DB</b></td><td style="color:var(--muted)">${esc(db.path)}</td><td>영구</td>
      <td class="nowrap">${nf(db.bids + db.pres + db.rows)}줄</td><td class="nowrap">${db.months.length ? dYmd(db.months[0]) + " ~ " + dYmd(db.months.at(-1)) : "-"}</td><td>${kb(db.size)}</td><td>${esc(db.built)}</td></tr>` : "");
  $("#dHint").innerHTML = "조달청 API 로 받은 원본은 위 폴더에 파일로 저장되고(웹 밖 bizone-data) 지우지 않습니다 — 일 파일은 90일이 지나면 압축만 합니다. "
    + "수집 이력 DB 는 원본에서 필요한 칸을 뽑아 쌓아 둔 것으로, 수집할 때마다 바뀐 파일만 반영하고 원본이 없어져도 줄은 남습니다."
    + (db.ok ? ` 낙찰 구분별: ${Object.entries(db.kinds).map(([k, n]) => esc(k) + " " + nf(n) + "건").join(" · ")}` : "");
  const tr = (db.trend || []).slice().reverse(), mx = Math.max(1, ...tr.map(t => t.bid + t.pre + t.award));
  $("#dTrend").innerHTML = tr.length ? tr.map(t => `<tr style="cursor:default"><td class="nowrap"><b>${t.ym.slice(0,4)}.${t.ym.slice(4)}</b></td>
      <td class="nowrap">${nf(t.bid)}건</td><td class="nowrap">${t.bidAmt ? wonK(t.bidAmt) : "-"}</td><td class="nowrap">${nf(t.pre)}건</td>
      <td class="nowrap">${nf(t.award)}건</td><td class="nowrap">${t.awardAmt ? wonK(t.awardAmt) : "-"}</td>
      <td style="width:34%"><span class="tbar"><i style="width:${100 * t.bid / mx}%"></i><i class="p" style="width:${100 * t.pre / mx}%"></i><i class="a" style="width:${100 * t.award / mx}%"></i></span></td></tr>`).join("")
    : `<tr><td class="empty" colspan="7">아직 쌓인 이력이 없습니다</td></tr>`;
}
// ── 수집 정보 조회 (history.py query)
const BROWSE = {kind: "bid", page: 1, loaded: false};
const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
function bQuick(){
  const v = $("#bQuick").value; if (v === "") return;
  if (v === "all") { $("#bFrom").value = ""; $("#bTo").value = ""; return; }
  const to = new Date(), from = new Date(); from.setDate(to.getDate() - (+v)); $("#bFrom").value = ymd(from); $("#bTo").value = ymd(to);
}
function bParams(page){
  const p = new URLSearchParams({kind: BROWSE.kind, from: $("#bFrom").value, to: $("#bTo").value, cat: $("#bCat").value,
    min: $("#bMin").value, sort: $("#bSort").value, q: $("#bQ").value.trim()});
  if (page) p.set("page", page);
  return p;
}
function dday(s){
  if (!s) return "";
  const d = Math.ceil((new Date(s.replace(" ", "T")) - new Date()) / 864e5);
  return d < 0 ? '<span class="dl ok">마감</span>' : d > 90 ? '<span class="dl ok">상시</span>' : `<span class="dl ${d <= 3 ? "soon" : "ok"}">D-${d}</span>`;
}
async function bSearch(page){
  BROWSE.loaded = true; BROWSE.page = page || 1;
  $("#bBody").innerHTML = `<tr><td class="empty">조회 중…</td></tr>`;
  const r = await get("api/admin/collected?" + bParams(BROWSE.page));
  if (!r.ok) { $("#bBody").innerHTML = `<tr><td class="empty">${esc(r.error || "불러오지 못했습니다")}</td></tr>`; return; }
  const k = r.kind, f = r.filters;
  $("#bSum").innerHTML = `<b>${nf(r.total)}건</b> · 금액 합계 <b>${wonK(r.amount)}</b> · ${f.from || "처음"} ~ ${f.to || "지금"}${f.q ? ` · '${esc(f.q)}'` : ""}`;
  const link = x => x.url ? `<a class="ln" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.title)}</a>` : esc(x.title);
  if (k === "award") {
    $("#bHead").innerHTML = "<tr><th>개찰일시</th><th>구분</th><th>공고명</th><th>발주기관</th><th>낙찰업체</th><th>낙찰금액</th><th>낙찰률</th><th>참가</th></tr>";
    $("#bBody").innerHTML = r.items.map(x => `<tr style="cursor:default"><td class="nowrap">${esc(x.date)}</td><td class="nowrap">${esc(x.cat)}</td>
      <td>${esc(x.title)}<div class="no">${src(x)}${esc(x.no)}</div></td><td><a href="#" data-ag="${esc(x.agency)}">${esc(x.agency)}</a></td>
      <td><a href="#" data-co="${esc(x.bizno)}" data-nm="${esc(x.winner)}">${esc(x.winner)}</a></td><td class="nowrap">${x.amount ? wonK(x.amount) : "-"}</td>
      <td class="nowrap">${x.rate != null ? x.rate + "%" : "-"}</td><td class="nowrap">${x.bidders ? x.bidders + "곳" : "-"}</td></tr>`).join("")
      || `<tr><td class="empty" colspan="8">조건에 맞는 낙찰이 없습니다</td></tr>`;
  } else {
    const pre = k === "pre";
    $("#bHead").innerHTML = `<tr><th>${pre ? "접수일시" : "공고일시"}</th><th>구분</th><th>${pre ? "품명" : "공고명"}</th><th>수요기관</th><th>금액</th><th>${pre ? "의견마감" : "입찰마감"}</th>${pre ? "" : "<th>계약방법</th>"}</tr>`;
    $("#bBody").innerHTML = r.items.map(x => `<tr style="cursor:default"><td class="nowrap">${esc(x.date)}</td><td class="nowrap">${esc(x.cat)}</td>
      <td>${link(x)}${x.ntce && x.ntce !== "등록공고" ? ` <span class="no">(${esc(x.ntce)})</span>` : ""}<div class="no">${src(x)}${esc(x.no)}${x.inst && x.inst !== x.agency ? " · 공고 " + esc(x.inst) : ""}</div></td>
      <td><a href="#" data-ag="${esc(x.agency)}">${esc(x.agency)}</a></td><td class="nowrap">${x.amount ? wonK(x.amount) : "-"}</td>
      <td class="nowrap">${esc(x.deadline || "-")}${dday(x.deadline)}</td>${pre ? "" : `<td class="nowrap" style="color:var(--muted)">${esc(x.method || "")}</td>`}</tr>`).join("")
      || `<tr><td class="empty" colspan="7">조건에 맞는 공고가 없습니다</td></tr>`;
  }
  $("#bPager").innerHTML = r.pages > 1 ? `<button class="btn sm" data-pg="1" ${r.page <= 1 ? "disabled" : ""}>« 처음</button>
    <button class="btn sm" data-pg="${r.page - 1}" ${r.page <= 1 ? "disabled" : ""}>‹ 이전</button><span><b>${r.page}</b> / ${nf(r.pages)}쪽</span>
    <button class="btn sm" data-pg="${r.page + 1}" ${r.page >= r.pages ? "disabled" : ""}>다음 ›</button>
    <button class="btn sm" data-pg="${r.pages}" ${r.page >= r.pages ? "disabled" : ""}>끝 »</button>` : "";
  document.querySelector("#pBrowse .tablewrap").scrollTop = 0;
}
$("#bKind").onclick = e => {
  const b = e.target.closest("button[data-k]"); if (!b) return;
  BROWSE.kind = b.dataset.k; $("#bKind").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
  $("#bSort").querySelector('[value="deadline"]').disabled = BROWSE.kind === "award";
  if (BROWSE.kind === "award" && $("#bSort").value === "deadline") $("#bSort").value = "new";
  bSearch(1);
};
$("#bQuick").onchange = () => { bQuick(); bSearch(1); };
["#bFrom", "#bTo"].forEach(id => $(id).onchange = () => { $("#bQuick").value = ""; });
["#bCat", "#bMin", "#bSort"].forEach(id => $(id).onchange = () => bSearch(1));
$("#bGo").onclick = () => bSearch(1);
$("#bQ").onkeydown = e => { if (e.key === "Enter") bSearch(1); };
$("#bPager").onclick = e => { const b = e.target.closest("[data-pg]"); if (b) bSearch(+b.dataset.pg); };
$("#bXlsx").onclick = () => { location.href = "api/admin/collected/xlsx?" + bParams(); };
$("#bBody").onclick = e => {
  const el = e.target.closest("[data-ag],[data-co]"); if (!el) return;
  e.preventDefault();
  document.querySelector('.tab[data-tab="data"]').click();
  if (el.dataset.ag !== undefined) dAgency(el.dataset.ag); else dCompany(el.dataset.co, el.dataset.nm);
  setTimeout(() => $("#dDetail").scrollIntoView({behavior: "smooth", block: "start"}), 300);
};
bQuick();

let DKIND = "agency";
async function dSearch(){
  const q = $("#dQ").value.trim(), kind = $("#dKind").value;
  if (q.length < 2) { toast("두 글자 이상 입력하세요"); return; }
  $("#dBody").innerHTML = `<tr><td class="empty">조회 중…</td></tr>`;
  const r = await get(`api/admin/stats/search?kind=${kind}&q=${encodeURIComponent(q)}`);
  DKIND = kind;
  document.querySelector(".dsplit").classList.toggle("wide", kind === "notice" || kind === "title");
  if (!r.ok) { $("#dBody").innerHTML = `<tr><td class="empty">${esc(r.error)}</td></tr>`; return; }
  if (kind === "notice") {
    $("#dHead").innerHTML = "<tr><th>공고일</th><th>구분</th><th>공고명</th><th>기관</th><th>금액</th><th>마감</th></tr>";
    $("#dBody").innerHTML = r.items.map(x => `<tr style="cursor:default"><td class="nowrap">${esc((x.posted || "").slice(0,10))}</td>
      <td class="nowrap"><span class="kpill ${x.kind === "pre" ? "co" : "ag"}">${x.kind === "pre" ? "사전규격" : "입찰"}</span>${esc(x.cat)}</td>
      <td>${esc(x.title)}${x.ntce && x.ntce !== "등록공고" ? ` <span style="color:var(--muted);font-size:12px">(${esc(x.ntce)})</span>` : ""}<div style="color:var(--faint);font-size:11.5px">${esc(x.no)}</div></td>
      <td><a href="#" data-ag="${esc(x.agency)}">${esc(x.agency)}</a></td><td class="nowrap">${x.amount ? wonK(x.amount) : "-"}</td>
      <td class="nowrap">${esc((x.deadline || "").slice(0,10)) || "-"}</td></tr>`).join("") || `<tr><td class="empty" colspan="6">없습니다</td></tr>`;
    return;
  }
  if (kind === "title") {
    $("#dHead").innerHTML = "<tr><th>개찰일</th><th>공고명</th><th>발주기관</th><th>낙찰업체</th><th>낙찰금액</th><th>낙찰률</th></tr>";
    $("#dBody").innerHTML = r.items.map(x => `<tr><td class="nowrap">${esc(x.opening.slice(0,10))}</td><td>${esc(x.title)}</td>
      <td><a href="#" data-ag="${esc(x.agency)}">${esc(x.agency)}</a></td><td><a href="#" data-co="${esc(x.bizno)}" data-nm="${esc(x.winner)}">${esc(x.winner)}</a></td>
      <td class="nowrap">${x.amount ? wonK(x.amount) : "-"}</td><td>${x.rate ?? "-"}</td></tr>`).join("") || `<tr><td class="empty" colspan="6">없습니다</td></tr>`;
    return;
  }
  $("#dHead").innerHTML = `<tr><th>${kind === "agency" ? "발주기관" : "낙찰업체"}</th>${kind === "company" ? "<th>사업자번호</th>" : ""}<th>낙찰</th><th>금액</th></tr>`;
  $("#dBody").innerHTML = r.items.map(x => `<tr ${kind === "agency" ? `data-ag="${esc(x.key)}"` : `data-co="${esc(x.bizno)}" data-nm="${esc(x.name)}"`}>
    <td>${esc(x.name)}</td>${kind === "company" ? `<td class="nowrap">${esc(x.bizno.replace(/^(\d{3})(\d{2})(\d{5})$/, "$1-$2-$3"))}</td>` : ""}
    <td class="nowrap">${nf(x.n)}건</td><td class="nowrap">${wonK(x.amount)}</td></tr>`).join("") || `<tr><td class="empty" colspan="4">없습니다</td></tr>`;
}
$("#dGo").onclick = dSearch;
$("#dQ").onkeydown = e => { if (e.key === "Enter") dSearch(); };
$("#dBody").onclick = e => {
  const el = e.target.closest("[data-ag],[data-co]"); if (!el) return;
  e.preventDefault();
  if (el.dataset.ag !== undefined) dAgency(el.dataset.ag); else dCompany(el.dataset.co, el.dataset.nm);
};
$("#dDetail").onclick = e => {
  const el = e.target.closest("[data-ag],[data-co]"); if (!el) return;
  e.preventDefault();
  if (el.dataset.ag !== undefined) dAgency(el.dataset.ag); else dCompany(el.dataset.co, el.dataset.nm);
};
function dStats(s, other){
  if (!s.scale) return '<div class="empty">낙찰 기록이 없습니다</div>';
  const sc = s.scale, a = s.award || {}, max = Math.max(1, ...sc.months.map(m => m.n));
  const top = (other === "co" ? s.winners : s.agencies) || [];
  return `<div class="dgrid" style="grid-template-columns:repeat(4,1fr)">
      ${[["낙찰", nf(sc.count) + "건"], ["금액", wonK(sc.amount)], ["평균 낙찰률", a.rateAvg != null ? a.rateAvg + "%" : "-"], ["단독응찰", a.soloPct != null ? a.soloPct + "% (" + a.solo + "건)" : "-"]]
        .map(([k, v]) => `<div class="dcard"><span>${k}</span><b style="font-size:17px">${v}</b></div>`).join("")}</div>
    <div style="color:var(--muted);font-size:12.5px">중앙 낙찰률 ${a.rateMed ?? "-"}% · 평균 참가업체 ${a.biddersAvg ?? "-"}곳 · ${sc.kinds.map(k => esc(k.cat) + " " + nf(k.n) + "건").join(" · ")}</div>
    <h4>월별 낙찰 <span style="font-weight:500;color:var(--muted)">(최근 ${sc.months.length}개월)</span></h4><div class="mbar">${sc.months.map(m => `<div>${m.n}<i style="height:${Math.round(60 * m.n / max) + 1}px"></i>${m.ym.slice(2,4)}.${+m.ym.slice(4)}</div>`).join("")}</div>
    <h4>${other === "co" ? "주요 낙찰업체 (누르면 업체 통계)" : "주로 따낸 발주기관 (누르면 기관 통계)"}</h4>
    <table><tbody>${top.map((w, i) => `<tr><td>${i + 1}</td><td><a href="#" ${other === "co" ? `data-co="${esc(w.bizno || "")}" data-nm="${esc(w.name)}"` : `data-ag="${esc(w.key)}"`}>${esc(w.name)}</a></td>
      <td class="nowrap">${nf(w.n)}건</td><td class="nowrap">${wonK(w.amount)}</td><td>${w.rate ?? "-"}%</td></tr>`).join("")}</tbody></table>
    <h4>최근 낙찰</h4>
    <table><tbody>${(s.recentAwards || []).map(x => `<tr><td class="nowrap">${esc(x.opening.slice(0,10))}</td><td>${esc(x.title)}</td>
      <td>${esc(other === "co" ? x.winner : x.agency)}</td><td class="nowrap">${x.amount ? wonK(x.amount) : "-"}</td><td>${x.rate ?? "-"}%</td></tr>`).join("")}</tbody></table>`;
}
async function dAgency(name){
  const p = $("#dDetail"); p.className = "dpanel ag"; p.innerHTML = '<div class="empty">불러오는 중…</div>';
  if (document.querySelector(".dsplit.wide")) p.scrollIntoView({behavior: "smooth", block: "start"});
  const s = await get("api/admin/stats/agency?all=1&name=" + encodeURIComponent(name));
  p.innerHTML = `<span class="kpill ag">🏛 발주기관</span><h3 style="display:inline">${esc(s.name)}</h3>
    <div style="color:var(--muted);font-size:12.5px;margin:4px 0 10px">최근 ${s.bids.days}일 입찰공고 ${nf(s.bids.count)}건 · ${wonK(s.bids.amount)} · 낙찰은 이력 전체 기간 · ${esc(s.built)} 반영</div>${dStats(s, "co")}`;
}
async function dCompany(bizno, name){
  const p = $("#dDetail"); p.className = "dpanel co"; p.innerHTML = '<div class="empty">불러오는 중…</div>';
  if (document.querySelector(".dsplit.wide")) p.scrollIntoView({behavior: "smooth", block: "start"});
  const s = await get(`api/admin/stats/company?all=1&bizno=${encodeURIComponent(bizno || "")}&name=${encodeURIComponent(name || "")}`);
  p.innerHTML = `<span class="kpill co">🏆 낙찰업체</span><h3 style="display:inline">${esc(s.name)}</h3>
    <div style="color:var(--muted);font-size:12.5px;margin:4px 0 10px">${esc((s.bizno || "").replace(/^(\d{3})(\d{2})(\d{5})$/, "$1-$2-$3")) || "사업자번호 없음"} · 이력 전체 기간 · ${esc(s.built)} 반영</div>${dStats(s, "ag")}`;
}

/* ---------- 주간 글 ---------- */
let WEEKLY = null, WCUR = null;
async function loadWeekly(keep){
  const r = await get("api/admin/weekly");
  if (!r.ok) { $("#wInfo").textContent = r.error || "불러오지 못했습니다"; return; }
  WEEKLY = r;
  $("#wSite").href = r.siteUrl;
  if (!$("#wDate").value) $("#wDate").value = r.defaultWeek.replace(/(\d{4})(\d{2})(\d{2})/, "$1-$2-$3");
  const cur = keep && $("#wWeek").value;
  $("#wWeek").innerHTML = r.weeks.map(w => `<option value="${esc(w.week)}">${esc(w.label)} (${esc(w.period)})</option>`).join("") || '<option value="">아직 없음</option>';
  if (cur && r.weeks.some(w => w.week === cur)) $("#wWeek").value = cur;
  else if (r.next) $("#wWeek").value = r.next.week;
  const left = r.weeks.reduce((n, w) => n + w.posts.filter(p => !p.blogPosted && p.counts.bids).length, 0);
  $("#weeklyBadge").hidden = !left; $("#weeklyBadge").textContent = left;
  const nx = r.next && r.weeks.find(w => w.week === r.next.week);
  const np = nx && nx.posts.find(p => p.slug === r.next.slug);
  $("#wInfo").innerHTML = (r.weeks.length ? "" : `아직 만든 글이 없습니다. 오른쪽 위 날짜를 고르고 <b>다른 주 만들기</b>로 지난주 글을 만들어 보세요. `) +
    (np ? `👉 <b>다음에 올릴 글:</b> ${esc(nx.label)} · <b>${esc(np.sector)}</b> (입찰공고 ${np.counts.bids}건) &nbsp; ` : (r.weeks.length ? "✅ 만든 글을 모두 블로그에 올렸습니다. " : "")) +
    `<br>블로그에 아직 안 올린 글 <b>${left}</b>개 · 마지막 자동 생성: ${r.state && r.state.week ? esc(r.state.at) : "없음"}` +
    ` · 자동 입력 도구: ${r.bot && r.bot.has ? "토큰 있음(" + esc(r.bot.made) + " 발급" + (r.bot.used ? ", 마지막 사용 " + esc(r.bot.used) : "") + ")" : "토큰 없음"}`;
  renderWeekly();
  if (!WCUR && r.next) openPost(r.next.week, r.next.slug);
}
function renderWeekly(){
  const w = WEEKLY && WEEKLY.weeks.find(x => x.week === $("#wWeek").value);
  if (!w) { $("#wList").innerHTML = '<div class="empty">글이 없습니다</div>'; return; }
  const nx = WEEKLY.next || {};
  $("#wList").innerHTML = w.posts.map(p => `<button class="witem${WCUR && WCUR.week === w.week && WCUR.slug === p.slug ? " on" : ""}" data-w="${esc(w.week)}" data-s="${esc(p.slug)}">
    <b>${esc(p.sector)}</b> ${p.blogPosted ? '<span class="pill p-on">블로그 올림</span>' : (nx.week === w.week && nx.slug === p.slug ? '<span class="pill p-wait">다음 차례</span>' : "")}
    <small>입찰공고 ${p.counts.bids}건 · 사전규격 ${p.counts.pre}건${p.blogPosted ? " · " + esc(p.blogPosted) : ""}</small></button>`).join("");
}
async function openPost(week, slug){
  const r = await get(`api/admin/weekly/post?w=${encodeURIComponent(week)}&s=${encodeURIComponent(slug)}`);
  if (!r.ok) { toast(r.error || "불러오지 못했습니다"); return; }
  WCUR = {week, slug, ...r};
  if ($("#wWeek").value !== week) $("#wWeek").value = week;
  renderWeekly();
  const p = r.post;
  $("#wView").innerHTML = `<div class="wbtns">
      <button class="btn sm" data-copy="title">제목 복사</button>
      <button class="btn sm primary" data-copy="html">본문 복사 (서식 포함)</button>
      <button class="btn sm" data-copy="text">본문 복사 (글자만)</button>
      <button class="btn sm" data-copy="tags">태그 복사</button>
      <a class="btn sm" href="${esc(p.url)}" target="_blank" rel="noopener">홈페이지에서 보기</a>
      <span style="flex:1"></span>
      ${p.blogPosted ? `<button class="btn sm" data-posted="0">올림 취소</button>` : `<button class="btn sm ok" data-posted="1">✔ 블로그에 올림</button>`}
    </div>
    <div class="hint" style="margin:0 0 10px">태그: ${esc(p.tags.map(t => "#" + t).join(" "))}${p.blogUrl ? ` · <a href="${esc(p.blogUrl)}" target="_blank" rel="noopener">올린 글 보기</a>` : ""}</div>
    <div class="wprev" id="wPrev">${r.html}</div>`;
}
async function copyRich(html, text){
  try {
    await navigator.clipboard.write([new ClipboardItem({"text/html": new Blob([html], {type: "text/html"}), "text/plain": new Blob([text], {type: "text/plain"})})]);
  } catch (e) {   // http 등 ClipboardItem 못 쓰면 미리보기 영역을 선택해 복사
    const sel = getSelection(), range = document.createRange();
    range.selectNodeContents($("#wPrev")); sel.removeAllRanges(); sel.addRange(range);
    document.execCommand("copy"); sel.removeAllRanges();
  }
}
async function copyText(t){
  try { await navigator.clipboard.writeText(t); }
  catch (e) { const ta = document.createElement("textarea"); ta.value = t; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
}
$("#wWeek").onchange = renderWeekly;
$("#wBot").onclick = async () => {
  if (WEEKLY && WEEKLY.bot && WEEKLY.bot.has && !confirm("새 토큰을 만들면 지금 쓰는 토큰은 더 이상 동작하지 않습니다. 계속할까요?")) return;
  const r = await post("api/admin/weekly/bot-token");
  if (!r.ok) { alert(r.error || "만들지 못했습니다"); return; }
  await copyText(r.token);
  prompt("토큰을 복사했습니다. PC의 dev/naver_blog/token.txt 에 붙여넣어 저장하세요. (이 창을 닫으면 다시 볼 수 없습니다)", r.token);
  loadWeekly(true);
};
$("#wList").onclick = e => { const b = e.target.closest(".witem"); if (b) openPost(b.dataset.w, b.dataset.s); };
$("#wView").onclick = async e => {
  if (!WCUR) return;
  const c = e.target.dataset.copy, ps = e.target.dataset.posted;
  if (c === "title") { await copyText(WCUR.post.title); toast("제목을 복사했습니다"); }
  if (c === "html") { await copyRich(WCUR.html, WCUR.text); toast("본문을 복사했습니다 — 블로그 본문에 붙여넣으세요"); }
  if (c === "text") { await copyText(WCUR.text); toast("글자만 복사했습니다"); }
  if (c === "tags") { await copyText(WCUR.post.tags.join(",")); toast("태그를 복사했습니다"); }
  if (ps) {
    let url = "";
    if (ps === "1") { url = prompt("올린 블로그 글 주소(선택, 비워도 됨)", "") ; if (url === null) return; }
    const r = await post("api/admin/weekly/posted", {week: WCUR.week, slug: WCUR.slug, posted: ps === "1", url});
    if (!r.ok) { alert(r.error || "저장하지 못했습니다"); return; }
    toast(ps === "1" ? "블로그에 올림으로 표시했습니다" : "표시를 지웠습니다");
    const was = {...WCUR}; WCUR = null;
    await loadWeekly(true);
    if (ps === "1" && WEEKLY.next) openPost(WEEKLY.next.week, WEEKLY.next.slug); else openPost(was.week, was.slug);
  }
};
async function makeWeek(week, btn){
  btn.disabled = true; const t = btn.textContent; btn.textContent = "만드는 중…";
  try {
    const r = await post("api/admin/weekly/make", {week});
    if (!r.ok) { alert(r.error || "만들지 못했습니다"); return; }
    toast(`${r.label} — 업종 ${r.posts}개 (원본 입찰공고 ${r.source.bids}건)` + (r.warning ? " ⚠ " + r.warning : ""));
    if (r.empty) alert("그 주에 모아 둔 공고 원본이 없습니다. 자동 수집이 시작된 뒤의 주만 만들 수 있습니다(원본 90일 보관).");
    $("#wWeek").value = r.week; WCUR = null;
    await loadWeekly(true); $("#wWeek").value = r.week; renderWeekly();
    const w = WEEKLY.weeks.find(x => x.week === r.week); if (w && w.posts.length) openPost(r.week, w.posts[0].slug);
  } finally { btn.disabled = false; btn.textContent = t; }
}
$("#wRemake").onclick = e => { if ($("#wWeek").value) makeWeek($("#wWeek").value, e.target); };
$("#wMake").onclick = e => {
  const v = $("#wDate").value; if (!v) { alert("날짜를 고르세요 (그 날짜가 속한 월~일 주)"); return; }
  const d = new Date(v + "T00:00:00"); d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  const wk = d.getFullYear() + String(d.getMonth() + 1).padStart(2, "0") + String(d.getDate()).padStart(2, "0");
  makeWeek(wk, e.target);
};

/* ---------- 홍보 현황 (PC 블로그·쇼츠·카드뉴스) ---------- */
let PROMO = null;
const prFile = (w, f, dl) => `api/admin/promo/file?w=${encodeURIComponent(w)}&f=${encodeURIComponent(f)}${dl ? "&dl=1" : ""}`;
const prAgo = s => { if (!s) return "없음"; const m = Math.round((Date.now() - new Date(s.replace(" ", "T"))) / 60000);
  return m < 1 ? "방금" : m < 60 ? m + "분 전" : m < 1440 ? Math.round(m / 60) + "시간 전" : Math.round(m / 1440) + "일 전"; };
async function loadPromo(keep){
  const r = await get("api/admin/promo");
  if (!r.ok) { $("#prInfo").textContent = r.error || "불러오지 못했습니다"; return; }
  PROMO = r;
  $("#promoBadge").hidden = !r.problems.length; $("#promoBadge").textContent = r.problems.length;
  const cur = keep && $("#prWeek").value;
  $("#prWeek").innerHTML = r.weeks.map(w => `<option value="${esc(w.week)}">${esc(w.label)} (${esc(w.period)})${w.finished ? "" : " · 진행 중"}</option>`).join("") || '<option value="">아직 없음</option>';
  const fin = r.weeks.find(w => w.finished);
  $("#prWeek").value = cur && r.weeks.some(w => w.week === cur) ? cur : (fin ? fin.week : (r.weeks[0] || {}).week || "");
  const pc = r.pc || {}, c = r.command;
  const cmdTxt = !c ? "" : c.state === "wait" ? `⏳ <b>${esc(c.action)}</b> 명령 대기 중 (${esc(c.at)}, PC가 켜져 있으면 30분 안에 시작) <button class="btn sm" id="prCancel">취소</button>`
    : c.state === "run" ? `▶ <b>${esc(c.action)}</b> PC에서 실행 중 (${esc(c.started)} 시작)${c.stale ? " — 너무 오래 걸림" : ""}`
    : c.state === "done" ? `${c.ok ? "✅" : "❌"} 마지막 명령 <b>${esc(c.action)}</b> ${esc(c.done)} 끝${c.msg ? " · " + esc(c.msg) : ""}` : `마지막 명령 ${esc(c.action)} 취소됨`;
  $("#prInfo").innerHTML = `🖥 PC 마지막 연락 <b>${esc(prAgo(pc.seen))}</b>${pc.seen ? " (" + esc(pc.seen) + ")" : ""}` +
    ` · 네이버 로그인 ${pc.login === "need" ? '<span class="pill p-err">풀림</span>' : pc.login === "ok" ? '<span class="pill p-on">정상</span>' : "확인 전"}` +
    ` · 월요일 점검 알림 ${r.alert && r.alert.week ? esc(r.alert.at) + (r.alert.sent ? " 보냄" : " (텔레그램 안 됨)") : "아직"}` + (cmdTxt ? "<br>" + cmdTxt : "");
  $("#prProb").innerHTML = r.problems.map(p => `<div class="pi">⚠️ <span>${esc(p.text)}</span>${p.fix ? `<button class="btn sm" data-run="${esc(p.fix)}" data-force="${p.fix === "shorts" || p.fix === "cards" ? 1 : ""}">다시 실행</button>` : ""}</div>`).join("");
  const stepRow = s => { const x = r.steps[s]; return `<span>${esc(r.stepNames[s])}: ${x ? (x.ok ? "✅ " : "❌ ") + esc(x.at) : "기록 없음"}</span>`; };
  $("#prRuns").innerHTML = `<div class="prrow">${["blog", "shorts", "cards", "showcase", "upload"].map(stepRow).join(" · ")}</div>
    <div class="prruns">${r.runs.map(x => `<div>${x.ok ? "✅" : "❌"} ${esc(x.at)} <b>${esc(r.stepNames[x.step] || x.step)}</b>${x.week ? " [" + esc(x.week) + "]" : ""} ${esc(x.msg || "")}</div>`).join("") || '<div class="empty">아직 PC 보고가 없습니다 — PC의 auto.ps1 이 새 버전으로 한 번 돌면 채워집니다.</div>'}</div>`;
  renderPromo();
}
function renderPromo(){
  const w = PROMO && PROMO.weeks.find(x => x.week === $("#prWeek").value);
  if (!w) { ["#prBlog", "#prCards", "#prShorts"].forEach(s => $(s).innerHTML = '<div class="empty">주간 글이 없습니다</div>'); return; }
  const b = w.blog;
  $("#prBlog").innerHTML = `<div class="kstate"><span class="big">발행 ${b.posted}/${b.total}</span> · 임시저장 ${b.drafted}${w.finished ? "" : ' · <span class="pill p-wait">진행 중인 주 — 다 지난 뒤 자동 저장</span>'}</div>` +
    b.posts.map(p => `<div class="prrow"><b>${esc(p.sector)}</b>${p.posted ? `<span class="pill p-on">발행 ${esc(p.posted.slice(5))}</span>${p.url ? ` <a href="${esc(p.url)}" target="_blank" rel="noopener">보기</a>` : ""}` : p.drafted ? '<span class="pill p-wait">임시저장</span>' : '<span class="pill p-off">아직</span>'}</div>`).join("") +
    `<p class="hint">발행은 네이버 블로그 앱의 임시저장 목록에서 직접 → PC가 RSS로 확인해 자동 표시합니다.</p>`;
  const cap = w.caption ? `<a class="btn sm" href="${prFile(w.week, "글.txt")}" target="_blank" rel="noopener">글·해시태그</a>` : "";
  $("#prCards").innerHTML = w.cards.length ? `<div class="prcards">${w.cards.map(f => `<a href="${prFile(w.week, f)}" target="_blank" rel="noopener"><img loading="lazy" src="${prFile(w.week, f)}" alt="${esc(f)}"></a>`).join("")}</div>
      <div class="kbtns">${w.cards.map((f, i) => `<a class="btn sm" href="${prFile(w.week, f, 1)}">${i + 1}장</a>`).join("")} ${cap}</div>
      <label style="display:flex;gap:6px;align-items:center;margin-top:12px;cursor:pointer"><input type="checkbox" data-mark="insta" ${w.insta ? "checked" : ""}> 인스타그램에 올림 ${w.insta ? "(" + esc(w.insta) + ")" : ""}</label>`
    : `<div class="empty" style="padding:24px">${w.cardsMade ? "PC에서 " + w.cardsMade + "장 만들었지만 미리보기가 아직 안 올라왔습니다" : "아직 없습니다"}</div>`;
  const up = w.shorts.filter(s => s.uploaded).length, made = w.shorts.filter(s => s.mp4).length;
  $("#prShorts").innerHTML = `<div class="kstate"><span class="big">올림 ${up}/${made || w.shortsMade || 0}</span>${!made && w.shortsMade ? " · PC에서 " + w.shortsMade + "개 만듦(미리보기 아직)" : ""}</div><div class="prshorts">` +
    w.shorts.map(s => `<div class="prshort">${s.mp4 ? `<video controls preload="none" src="${prFile(w.week, s.name + ".mp4")}"></video>` : '<div class="nofile">영상 없음</div>'}
      <b>${esc(s.sector)}</b><div class="kbtns" style="margin-top:4px">${s.mp4 ? `<a class="btn sm" href="${prFile(w.week, s.name + ".mp4", 1)}">영상</a>` : ""}${s.txt ? `<a class="btn sm" href="${prFile(w.week, s.name + ".txt")}" target="_blank" rel="noopener">제목·설명</a>` : ""}</div>
      <label><input type="checkbox" data-mark="short" data-name="${esc(s.name)}" ${s.uploaded ? "checked" : ""} ${s.mp4 || s.uploaded ? "" : "disabled"}> 유튜브 올림</label></div>`).join("") + "</div>";
}
$("#prWeek").onchange = renderPromo;
$("#prReload").onclick = () => loadPromo(true);
$("#pPromo").addEventListener("click", async e => {
  const b = e.target.closest("[data-run]");
  if (b) {
    const names = {all: "전체(블로그→쇼츠→카드뉴스→낙찰 축하→미리보기)", blog: "블로그 임시저장", shorts: "쇼츠 새로 만들기", cards: "카드뉴스 새로 만들기", showcase: "낙찰 축하·월간 동향", upload: "미리보기 올리기"};
    if (!confirm(`PC에 '${names[b.dataset.run] || b.dataset.run}' 명령을 남길까요?\n켜져 있는 PC가 30분 안에 가져가 실행합니다.`)) return;
    const r = await post("api/admin/promo/run", {action: b.dataset.run, force: !!b.dataset.force});
    if (!r.ok) { alert(r.error || "남기지 못했습니다"); return; }
    toast("명령을 남겼습니다 — PC가 가져가면 여기 표시돼요"); loadPromo(true); return;
  }
  if (e.target.id === "prCancel") { await post("api/admin/promo/cancel"); toast("명령을 취소했습니다"); loadPromo(true); }
});
$("#pPromo").addEventListener("change", async e => {
  const m = e.target.dataset.mark; if (!m) return;
  const r = await post("api/admin/promo/mark", {week: $("#prWeek").value, kind: m, name: e.target.dataset.name || "", on: e.target.checked});
  if (!r.ok) { alert(r.error || "저장하지 못했습니다"); e.target.checked = !e.target.checked; return; }
  toast(e.target.checked ? "올림으로 표시했습니다" : "표시를 지웠습니다"); loadPromo(true);
});

/* ---------- 📢 공지 · 원문 사이트 상태 (notice.py) ---------- */
const NT_LV = {down: ["🔴 장애", "p-err"], maint: ["🟡 점검", "p-wait"], info: ["🔵 안내", "p-month"]};
let NOTICES = [];
function ntShow(r){
  NOTICES = r.items || [];
  const down = (r.sites || []).filter(s => s.down);
  $("#siteBadge").hidden = !down.length;
  $("#ntSites").innerHTML = `<div class="tablewrap" style="max-height:none"><table style="min-width:0"><thead><tr><th>사이트</th><th>상태</th><th>마지막 점검</th><th>결과</th><th>마지막 정상</th></tr></thead><tbody>${
    (r.sites || []).map(s => `<tr><td><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a></td>
      <td>${s.down ? `<span class="pill p-err">응답 없음</span> ${esc(s.since || "")}부터` : !s.checked ? '<span class="pill p-off">아직 점검 안 함</span>'
        : s.fails ? `<span class="pill p-wait">실패 ${s.fails}번</span>` : '<span class="pill p-on">정상</span>'}</td>
      <td>${esc(s.checked || "-")}</td><td>${esc(s.why || "-")}</td><td>${esc(s.lastOk || "-")}</td></tr>`).join("")}</tbody></table></div>`;
  $("#ntSiteHint").innerHTML = `앱이 상태를 물을 때(${r.checkEvery}분 간격)와 매시간 수집 뒤에 첫 화면 접속을 시험합니다. 연속 ${r.failN}번 실패하면 '응답 없음' → 앱 자동 안내 + 텔레그램.`;
  $("#ntList").innerHTML = NOTICES.length ? NOTICES.map(n => `<tr${n.active ? "" : ' style="opacity:.55"'}>
    <td>${n.active ? '<span class="pill p-on">보이는 중</span>' : (n.start > new Date().toISOString().slice(0, 16).replace("T", " ") ? '<span class="pill p-wait">예약</span>' : '<span class="pill p-off">끝남</span>')}</td>
    <td><span class="pill ${NT_LV[n.level][1]}">${NT_LV[n.level][0]}</span></td><td>${esc((r.siteNames || {})[n.site] || n.site)}</td>
    <td><b>${esc(n.title)}</b>${n.body ? `<div class="hint" style="margin:2px 0 0">${esc(n.body)}</div>` : ""}</td>
    <td>${esc(n.start)} ~ ${esc(n.end || "내릴 때까지")}</td><td>${esc(n.by || "")}</td>
    <td style="white-space:nowrap"><button class="btn sm" data-nt-edit="${esc(n.id)}">수정</button>
      ${n.active ? `<button class="btn sm" data-nt-end="${esc(n.id)}">지금 내리기</button>` : ""}
      <button class="btn sm" data-nt-del="${esc(n.id)}">삭제</button></td></tr>`).join("")
    : '<tr><td colspan="7" class="empty">아직 공지가 없습니다</td></tr>';
}
async function loadNotices(){
  const r = await get("api/admin/notices");
  if (!r.ok) { $("#ntSites").innerHTML = `<div class="empty">${esc(r.error || "불러오지 못했습니다")}</div>`; return; }
  ntShow(r);
}
const ntLocal = s => s ? s.replace(" ", "T") : "";
function ntReset(){
  $("#ntId").value = ""; $("#ntTitle").value = ""; $("#ntBody").value = ""; $("#ntStart").value = ""; $("#ntEnd").value = "";
  $("#ntLevel").value = "info"; $("#ntSite").value = "all";
  $("#ntFormTitle").textContent = "📢 새 공지"; $("#ntSave").textContent = "공지 올리기"; $("#ntCancel").hidden = true;
}
$("#ntCancel").onclick = ntReset;
$("#ntCheck").onclick = async () => {
  $("#ntCheck").disabled = true; $("#ntCheck").textContent = "점검 중…";
  const r = await post("api/admin/sites/check", {});
  $("#ntCheck").disabled = false; $("#ntCheck").textContent = "지금 점검";
  if (!r.ok) { alert(r.error || "점검하지 못했습니다"); return; }
  ntShow(r); toast("점검했습니다");
};
$("#ntSave").onclick = async () => {
  const title = $("#ntTitle").value.trim();
  if (!title) { $("#ntTitle").focus(); return; }
  const r = await post("api/admin/notices/save", {id: $("#ntId").value, level: $("#ntLevel").value, site: $("#ntSite").value, title,
    body: $("#ntBody").value, start: $("#ntStart").value.replace("T", " "), end: $("#ntEnd").value.replace("T", " ")});
  if (!r.ok) { alert(r.error || "저장하지 못했습니다"); return; }
  toast($("#ntId").value ? "공지를 고쳤어요" : "공지를 올렸어요 — 앱에 바로 보여요"); ntReset(); ntShow(r);
};
$("#pNotices").addEventListener("click", async e => {
  const ed = e.target.closest("[data-nt-edit]"), en = e.target.closest("[data-nt-end]"), dl = e.target.closest("[data-nt-del]");
  if (ed) {
    const n = NOTICES.find(x => x.id === ed.dataset.ntEdit); if (!n) return;
    $("#ntId").value = n.id; $("#ntLevel").value = n.level; $("#ntSite").value = n.site; $("#ntTitle").value = n.title; $("#ntBody").value = n.body || "";
    $("#ntStart").value = ntLocal(n.start); $("#ntEnd").value = ntLocal(n.end);
    $("#ntFormTitle").textContent = "✏️ 공지 고치기"; $("#ntSave").textContent = "고친 내용 저장"; $("#ntCancel").hidden = false;
    $("#ntTitle").focus(); return;
  }
  if (en || dl) {
    if (dl && !confirm("이 공지를 지울까요? (앱에서도 바로 사라집니다)")) return;
    const r = await post(en ? "api/admin/notices/end" : "api/admin/notices/delete", {id: (en || dl).dataset[en ? "ntEnd" : "ntDel"]});
    if (!r.ok) alert(r.error || "처리하지 못했습니다"); else { ntShow(r); toast(en ? "공지를 내렸어요" : "지웠어요"); }
  }
});

/* ---------- 💬 문의 · FAQ (support.py) ---------- */
let SUP = {qna: [], faq: [], cats: [], sel: null};
const SP_ST = {wait: ["답변 기다림", "p-wait"], answered: ["답변함", "p-on"], closed: ["닫힘", "p-off"]};
async function loadSupport(keep){
  const r = await get("api/admin/support");
  if (!r.ok) { $("#spList").innerHTML = `<div class="empty">${esc(r.error || "불러오지 못했습니다")}</div>`; return; }
  spSet(r, keep);
}
function spSet(r, keep){
  SUP.qna = r.qna || []; SUP.faq = r.faq || []; SUP.cats = r.cats || [];
  $("#supportBadge").textContent = r.waiting; $("#supportBadge").hidden = !r.waiting;
  if (!$("#fqCat").options.length) $("#fqCat").innerHTML = SUP.cats.map(c => `<option>${esc(c)}</option>`).join("");
  $("#spInfo").textContent = `답변 기다림 ${r.waiting}건 · 전체 ${SUP.qna.length}건`;
  spList(); fqList();
  if (keep && SUP.sel != null) spView(SUP.sel); else if (!keep) $("#spView").innerHTML = '<div class="empty">왼쪽에서 문의를 고르세요</div>';
}
function spList(){
  const f = $("#spFilter").value, q = $("#spQ").value.trim();
  const rows = SUP.qna.filter(x => (!f || x.status === f) && (!q || [x.company, x.name, x.code, ...x.msgs.map(m => m.text)].join(" ").includes(q)));
  $("#spList").innerHTML = rows.length ? rows.map(x => `<div class="sp-row" data-sp="${x.id}" style="padding:10px 12px;border-radius:10px;cursor:pointer;border-bottom:1px solid var(--line);${SUP.sel == x.id ? "background:var(--soft,#F1EFFF)" : ""}">
    <div style="display:flex;gap:6px;align-items:center"><span class="pill ${SP_ST[x.status][1]}">${SP_ST[x.status][0]}</span><b style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">#${x.id} ${esc(x.company)} · ${esc(x.name)}</b><small style="color:var(--muted)">${esc(x.updated.slice(5))}</small></div>
    <div class="hint" style="margin:4px 0 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">[${esc(x.cat)}] ${esc(x.msgs[x.msgs.length - 1].text)}</div></div>`).join("")
    : '<div class="empty">해당 문의가 없습니다</div>';
}
function spView(id){
  const x = SUP.qna.find(q => q.id == id); if (!x) { $("#spView").innerHTML = '<div class="empty">왼쪽에서 문의를 고르세요</div>'; return; }
  SUP.sel = x.id; spList();
  $("#spView").innerHTML = `<h3>#${x.id} · ${esc(x.cat)} <span class="pill ${SP_ST[x.status][1]}">${SP_ST[x.status][0]}</span></h3>
    <p class="hint" style="margin-top:0">${esc(x.company)} (${esc(x.code)}) · ${esc(x.name)} · ${esc(x.phone)} · ${esc(x.plan || "")} · 처음 ${esc(x.created)}</p>
    <div style="display:flex;flex-direction:column;gap:8px;max-height:380px;overflow:auto;margin-bottom:10px">${x.msgs.map(m => `<div style="align-self:${m.who === "admin" ? "flex-end" : "flex-start"};max-width:85%;background:${m.who === "admin" ? "var(--brand,#5B47F0)" : "#F4F3FA"};color:${m.who === "admin" ? "#fff" : "inherit"};padding:10px 12px;border-radius:12px;white-space:pre-wrap">${esc(m.text)}<div style="font-size:11px;opacity:.7;margin-top:4px">${m.who === "admin" ? "답변 " + esc(m.by || "") : "질문"} · ${esc(m.at)}</div></div>`).join("")}</div>
    <textarea id="spAnswer" rows="4" maxlength="2000" placeholder="답변을 적으면 질문한 분 휴대폰으로 알림이 가요" style="width:100%;box-sizing:border-box"></textarea>
    <div class="tools" style="margin-top:8px"><button class="btn sm" data-sp-faq="${x.id}">FAQ로 옮기기</button>
      ${x.status !== "closed" ? `<button class="btn sm" data-sp-close="${x.id}">닫기</button>` : ""}<button class="btn sm" data-sp-del="${x.id}">삭제</button>
      <span style="flex:1"></span><button class="btn primary" data-sp-answer="${x.id}">답변 보내기</button></div>`;
}
function fqList(){
  $("#fqList").innerHTML = SUP.faq.length ? SUP.faq.map(f => `<tr${f.on === false ? ' style="opacity:.55"' : ""}><td>${esc(f.cat)}</td><td>${f.order || 0}</td>
    <td><b>${esc(f.q)}</b><div class="hint" style="margin:2px 0 0;white-space:pre-wrap">${esc(f.a)}</div></td><td>${f.on === false ? "숨김" : "보임"}</td><td>${esc((f.updated || "").slice(0, 10))}</td>
    <td style="white-space:nowrap"><button class="btn sm" data-fq-edit="${f.id}">수정</button><button class="btn sm" data-fq-del="${f.id}">삭제</button></td></tr>`).join("")
    : '<tr><td colspan="6" class="empty">아직 FAQ 가 없습니다</td></tr>';
}
function fqReset(){
  $("#fqId").value = ""; $("#fqQ").value = ""; $("#fqA").value = ""; $("#fqOrder").value = 0; $("#fqOn").checked = true;
  $("#fqSave").textContent = "FAQ 추가"; $("#fqCancel").hidden = true;
}
$("#spFilter").onchange = spList; $("#spQ").oninput = spList; $("#spReload").onclick = () => loadSupport(true);
$("#fqCancel").onclick = fqReset;
$("#fqSave").onclick = async () => {
  const r = await post("api/admin/faq/save", {id: $("#fqId").value, cat: $("#fqCat").value, q: $("#fqQ").value, a: $("#fqA").value,
    order: +$("#fqOrder").value || 0, on: $("#fqOn").checked});
  if (!r.ok) { alert(r.error || "저장하지 못했습니다"); return; }
  toast($("#fqId").value ? "FAQ 를 고쳤어요" : "FAQ 를 넣었어요 — 앱에 바로 보여요"); fqReset(); spSet(r, true);
};
$("#pSupport").addEventListener("click", async e => {
  const row = e.target.closest("[data-sp]"); if (row) { spView(row.dataset.sp); return; }
  const an = e.target.closest("[data-sp-answer]");
  if (an) {
    const text = $("#spAnswer").value.trim(); if (!text) { $("#spAnswer").focus(); return; }
    an.disabled = true;
    const r = await post("api/admin/support/answer", {id: an.dataset.spAnswer, text});
    an.disabled = false;
    if (!r.ok) { alert(r.error || "보내지 못했습니다"); return; }
    const p = r.pushed || {};
    toast(p.sent ? `답변을 보냈어요 · 앱 알림 ${p.sent}대` : `답변을 저장했어요 (앱 알림 못 보냄${p.error ? ": " + p.error : ""} — 앱을 열면 보여요)`);
    spSet(r, true); return;
  }
  const cl = e.target.closest("[data-sp-close]"), dl = e.target.closest("[data-sp-del]");
  if (cl || dl) {
    if (dl && !confirm("이 문의를 지울까요? 질문한 분 앱에서도 사라집니다.")) return;
    const r = await post(cl ? "api/admin/support/close" : "api/admin/support/delete", {id: (cl || dl).dataset[cl ? "spClose" : "spDel"]});
    if (!r.ok) { alert(r.error || "처리하지 못했습니다"); return; }
    if (dl) SUP.sel = null;
    spSet(r, !dl); toast(cl ? "닫았어요" : "지웠어요"); return;
  }
  const fq = e.target.closest("[data-sp-faq]");
  if (fq) {
    const x = SUP.qna.find(q => q.id == fq.dataset.spFaq); if (!x) return;
    const ans = [...x.msgs].reverse().find(m => m.who === "admin");
    fqReset(); $("#fqCat").value = x.cat; $("#fqQ").value = x.msgs[0].text.slice(0, 120); $("#fqA").value = ans ? ans.text : ($("#spAnswer").value || "");
    $("#fqQ").scrollIntoView({behavior: "smooth", block: "center"}); $("#fqQ").focus(); toast("FAQ 칸에 채웠어요 — 다듬고 'FAQ 추가'를 누르세요"); return;
  }
  const fe = e.target.closest("[data-fq-edit]"), fd = e.target.closest("[data-fq-del]");
  if (fe) {
    const f = SUP.faq.find(x => x.id == fe.dataset.fqEdit); if (!f) return;
    $("#fqId").value = f.id; $("#fqCat").value = f.cat; $("#fqQ").value = f.q; $("#fqA").value = f.a; $("#fqOrder").value = f.order || 0; $("#fqOn").checked = f.on !== false;
    $("#fqSave").textContent = "고친 내용 저장"; $("#fqCancel").hidden = false; $("#fqQ").focus(); return;
  }
  if (fd) {
    if (!confirm("이 FAQ 를 지울까요?")) return;
    const r = await post("api/admin/faq/delete", {id: fd.dataset.fqDel});
    if (!r.ok) alert(r.error || "지우지 못했습니다"); else { spSet(r, true); toast("지웠어요"); }
  }
});

/* ---------- 홈페이지 방문 통계 (visits.py) ---------- */
async function loadVisits(){
  const r = await get("api/admin/visits?days=" + $("#vsDays").value);
  if (!r.ok) { $("#vsStats").innerHTML = `<div class="empty">${esc(r.error || "불러오지 못했습니다")}</div>`; return; }
  const t = r.total, ev = t.events || {}, n = x => (x || 0).toLocaleString("ko-KR");
  $("#vsStats").innerHTML = [["조회", n(t.views)], ["방문자(하루 기준 합)", n(t.visitors)], ["신청", n(t.signups) + (ev.signup_paid ? ` <small style="font-size:13px">(유료 ${ev.signup_paid})</small>` : "")],
    ["신청 전환율", t.rate == null ? "-" : t.rate + "%"], ["연장 · 성적표 조회", n(ev.renew) + " · " + n(ev.score)]]
    .map(([k, v]) => `<div class="stat"><span>${k}</span><b>${v}</b></div>`).join("");
  const max = Math.max(1, ...r.series.map(s => s.u));
  $("#vsChart").innerHTML = r.series.map(s => `<div title="${s.day.slice(4, 6)}.${s.day.slice(6)} · 방문자 ${s.u} · 조회 ${s.v} · 신청 ${s.signup}" style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;height:100%">
    ${s.signup ? '<span style="color:var(--hot);font-size:10px;line-height:1">●</span>' : ""}<div style="width:100%;max-width:22px;background:var(--brand,#5B47F0);border-radius:3px 3px 0 0;height:${Math.max(s.u ? 3 : 1, 100 * s.u / max)}%;opacity:${s.u ? 1 : .2}"></div></div>`).join("");
  const f = r.series[0].day, l = r.series[r.series.length - 1].day;
  $("#vsAxis").innerHTML = `<span>${f.slice(4, 6)}.${f.slice(6)}</span><span>${l.slice(4, 6)}.${l.slice(6)}</span>`;
  const list = (a, empty) => a.length ? `<table style="min-width:0;width:100%"><tbody>${a.map(x => `<tr><td>${esc(x.name)}</td><td style="text-align:right;font-variant-numeric:tabular-nums">${n(x.n)}</td></tr>`).join("")}</tbody></table>` : `<p class="hint">${empty}</p>`;
  $("#vsRefs").innerHTML = list(r.refs, "아직 기록이 없습니다");
  $("#vsPages").innerHTML = list(r.pages, "아직 기록이 없습니다");
  $("#vsUtm").innerHTML = list(r.utm, "utm_source 를 붙인 링크로 들어온 방문이 아직 없습니다");
}
$("#vsDays").onchange = loadVisits;
$("#vsReload").onclick = loadVisits;

/* ---------- 파트너 소개 코드 ---------- */
async function loadPartners(){
  const r = await get("api/admin/partners");
  if (!r.ok) { $("#ptList").innerHTML = `<div class="empty">${esc(r.error || "불러오지 못했습니다")}</div>`; return; }
  $("#ptList").innerHTML = r.partners.length ? r.partners.map(p => `<div class="kcard" style="margin-bottom:14px${p.off ? ";opacity:.55" : ""}">
    <h3>${esc(p.name)} <span class="pill ${p.off ? "p-off" : "p-on"}">${esc(p.code)}</span> ${p.off ? '<span class="pill p-off">중지</span>' : ""}</h3>
    <div class="kstate"><span class="big">가입 ${p.signups}</span> · 유료 사용 중 <b>${p.paid}</b>${p.contact ? " · " + esc(p.contact) : ""}${p.memo ? " · " + esc(p.memo) : ""} · 만든 날 ${esc(p.created)}</div>
    <div class="kbtns"><input readonly value="${esc(p.link)}" style="flex:1;min-width:260px" onclick="this.select()">
      <button class="btn sm" data-copy="${esc(p.link)}">링크 복사</button>
      <button class="btn sm" data-off="${esc(p.code)}" data-on="${p.off ? 1 : ""}">${p.off ? "다시 사용" : "사용 중지"}</button></div>
    ${p.members.length ? `<div class="tablewrap" style="max-height:260px;margin-top:10px"><table style="min-width:0"><thead><tr><th>사업명</th><th>사업자번호</th><th>요금제</th><th>소개 기록</th></tr></thead><tbody>${
      p.members.map(m => `<tr><td>${esc(m.name)}</td><td>${esc(m.bizno)}</td><td>${m.cancelled ? '<span class="pill p-off">해지</span>' : m.paid ? `<span class="pill p-on">${esc(m.plan)}</span>` : esc(m.plan)}</td><td>${esc(m.at)} · ${esc(m.via)}</td></tr>`).join("")
    }</tbody></table></div>` : '<p class="hint" style="margin-top:8px">아직 이 링크로 들어온 신청이 없습니다.</p>'}
  </div>`).join("") : '<div class="empty" style="padding:30px">아직 파트너가 없습니다 — 위에서 이름을 넣고 만들어 보세요.</div>';
}
$("#ptReload").onclick = loadPartners;
$("#ptAdd").onclick = async () => {
  const name = $("#ptName").value.trim();
  if (!name) { $("#ptName").focus(); return; }
  const r = await post("api/admin/partners/add", {name, contact: $("#ptContact").value, memo: $("#ptMemo").value});
  if (!r.ok) { alert(r.error || "만들지 못했습니다"); return; }
  ["#ptName", "#ptContact", "#ptMemo"].forEach(s => $(s).value = "");
  toast(`${r.partner.name} — 코드 ${r.partner.code} 만들었어요`); loadPartners();
};
$("#pPartners").addEventListener("click", async e => {
  const c = e.target.closest("[data-copy]");
  if (c) { try { await navigator.clipboard.writeText(c.dataset.copy); toast("소개 링크를 복사했어요"); } catch (_) { prompt("복사해 주세요", c.dataset.copy); } return; }
  const o = e.target.closest("[data-off]");
  if (o) {
    const on = !!o.dataset.on;
    if (!on && !confirm("이 코드를 사용 중지할까요? 이미 소개된 기록은 남습니다.")) return;
    const r = await post("api/admin/partners/off", {code: o.dataset.off, off: !on});
    if (!r.ok) alert(r.error || "바꾸지 못했습니다"); else loadPartners();
  }
});

/* ---------- 텔레그램 알림 ---------- */
async function loadTelegram(){
  const s = await get("api/admin/telegram");
  if (!s.ok) { $("#tState").textContent = s.error || "불러오지 못했습니다"; return; }
  $("#tTokNow").textContent = s.hasToken ? `(저장됨: @${s.bot})` : "(아직 없음)";
  $("#tState").innerHTML = (s.connected
      ? `<span class="big" style="color:var(--mint)">● 연결됨</span><br>봇 @${esc(s.bot)} → ${esc(s.chatName || "내 채팅")} · 연결: ${esc(s.connectedAt)}`
      : `<span class="big" style="color:var(--muted)">○ 연결 안 됨</span><br>${s.hasToken ? "① 버튼으로 봇을 열어 '시작'을 누른 뒤 ② 연결 확인을 누르세요." : "먼저 아래에 봇 토큰을 저장하세요."}`) +
    (s.lastSent ? `<br>마지막 알림: ${esc(s.lastSent)}` : "") + (s.lastError ? `<br><span class="msg err">⚠ ${esc(s.lastError)}</span>` : "");
  $("#tOpen").hidden = !(s.hasToken && !s.connected && s.link); if (s.link) $("#tOpen").href = s.link;
  $("#tConfirm").hidden = !(s.hasToken && !s.connected);
  $("#tTest").disabled = !s.connected; $("#tOff").disabled = !s.connected;
  $("#notifyBadge").hidden = !s.lastError;
  return s;
}
$("#tForm").onsubmit = async e => {
  e.preventDefault();
  $("#tMsg").textContent = "확인 중…"; $("#tMsg").className = "msg";
  const r = await post("api/admin/telegram/token", {token: $("#tToken").value.trim()});
  $("#tMsg").textContent = r.ok ? `@${r.bot} 봇을 확인했어요. 이제 ① 버튼을 누르세요.` : r.error; $("#tMsg").className = "msg" + (r.ok ? "" : " err");
  if (r.ok) { $("#tToken").value = ""; loadTelegram(); }
};
$("#tConfirm").onclick = async () => {
  $("#tConfirm").disabled = true;
  const r = await post("api/admin/telegram/confirm");
  $("#tConfirm").disabled = false;
  if (!r.ok) { alert(r.error); return; }
  toast("텔레그램이 연결됐어요"); loadTelegram();
};
$("#tTest").onclick = async () => {
  $("#tTest").disabled = true;
  const r = await post("api/admin/telegram/test");
  $("#tTest").disabled = false;
  if (!r.ok) alert(r.error); else toast("텔레그램으로 시험 메시지를 보냈어요");
  loadTelegram();
};
$("#tOff").onclick = async () => {
  if (!confirm("텔레그램 알림 연결을 끊을까요? (봇 토큰은 남겨 둡니다)")) return;
  await post("api/admin/telegram/disconnect"); toast("연결을 끊었습니다"); loadTelegram();
};

/* ---------- 메일 발송 ---------- */
async function loadMail(){
  const s = await get("api/admin/mail");
  if (!s.ok) { $("#eState").textContent = s.error || "불러오지 못했습니다"; return; }
  $("#eState").innerHTML = (s.configured
      ? `<span class="big" style="color:var(--mint)">● 설정됨</span><br>${esc(s.fromName || "원픽")} &lt;${esc(s.fromAddr)}&gt; · ${esc(s.host)}:${esc(s.port)}`
      : `<span class="big" style="color:var(--muted)">○ 설정 안 됨</span><br>앱 로그인 인증번호를 보내려면 아래를 채워 저장하세요.`) +
    (s.lastSent ? `<br>마지막 발송: ${esc(s.lastSent)}` : "") + (s.lastError ? `<br><span class="msg err">⚠ ${esc(s.lastError)}</span>` : "");
  if (!$("#eHost").value) {
    $("#eHost").value = s.host || ""; $("#ePort").value = s.port || 465; $("#eSec").value = s.security || "ssl";
    $("#eUser").value = s.user || ""; $("#eFrom").value = s.fromAddr || ""; $("#eName").value = s.fromName || "원픽";
  }
  $("#ePwNow").textContent = s.hasPassword ? "(저장됨)" : "(아직 없음)";
  $("#eTestBtn").disabled = !s.configured;
  $("#eDailyState").innerHTML = s.dailyOn ? '<b style="color:var(--mint)">● 켜짐</b> — 오늘 맞춤 공고가 있는 회원에게 저녁 수집 뒤 발송'
    : '<b style="color:var(--muted)">○ 꺼짐</b> — 회원에게 보내지 않음 (미리 받아 보고 켜세요)';
  $("#eDailyToggle").textContent = s.dailyOn ? "끄기" : "켜기";
  $("#eDailyToggle").disabled = !s.configured;
  $("#eDailyToggle").dataset.on = s.dailyOn ? "1" : "";
  $("#mailBadge").hidden = !(s.lastError || !s.configured);
}
$("#eForm").onsubmit = async e => {
  e.preventDefault();
  $("#eMsg").textContent = "저장 중…"; $("#eMsg").className = "msg";
  const r = await post("api/admin/mail/save", {host: $("#eHost").value.trim(), port: $("#ePort").value, security: $("#eSec").value,
    user: $("#eUser").value.trim(), password: $("#ePw").value, from_addr: $("#eFrom").value.trim(), from_name: $("#eName").value.trim()});
  $("#eMsg").textContent = r.ok ? "저장했어요. 시험 메일로 확인하세요." : r.error; $("#eMsg").className = "msg" + (r.ok ? "" : " err");
  if (r.ok) { $("#ePw").value = ""; loadMail(); }
};
$("#eTestForm").onsubmit = async e => {
  e.preventDefault();
  $("#eTestBtn").disabled = true; $("#eTestBtn").textContent = "보내는 중…";
  try {
    const r = await post("api/admin/mail/test", {to: $("#eTo").value.trim()});
    if (!r.ok) alert(r.error); else toast(`${r.to} 로 시험 메일을 보냈어요`);
  } finally { $("#eTestBtn").textContent = "시험 메일 보내기"; loadMail(); }
};
$("#eDailyToggle").onclick = async () => {
  const on = !$("#eDailyToggle").dataset.on;
  if (on && !confirm("매일 회원 메일을 켤까요?\n오늘 저녁 수집부터 맞춤 공고가 있는 회원들에게 실제로 메일이 나갑니다.")) return;
  const r = await post("api/admin/mail/daily", {on});
  if (!r.ok) alert(r.error); else toast(on ? "회원 메일을 켰어요" : "회원 메일을 껐어요");
  loadMail();
};
$("#eDailyForm").onsubmit = async e => {
  e.preventDefault();
  $("#eDailyBtn").disabled = true; $("#eDailyBtn").textContent = "보내는 중…";
  try {
    const r = await post("api/admin/mail/daily-test", {code: $("#eDailyCode").value.trim(), to: $("#eTo").value.trim()});
    if (!r.ok) alert(r.error); else toast(`${r.to} 로 보냈어요 — ${r.subject}`);
  } finally { $("#eDailyBtn").disabled = false; $("#eDailyBtn").textContent = "회원 메일 미리 받기"; loadMail(); }
};

/* ---------- 문자 발송 ---------- */
let SMS = {};
const smsBytes = s => [...s].reduce((n, c) => n + (c.charCodeAt(0) > 127 ? 2 : 1), 0);
function tplLen(){ const b = smsBytes($("#sTpl").value); $("#sTplLen").textContent = `${b}바이트 · ${b > 90 ? "장문(LMS)" : "단문(SMS)"} (이름 등을 채우면 늘어남)`; }
async function loadSms(){
  const s = await get("api/admin/sms");
  if (!s.ok) { $("#sState").textContent = s.error || "불러오지 못했습니다"; return; }
  SMS = s;
  $("#sState").innerHTML = (s.configured
      ? `<span class="big" style="color:var(--mint)">● 설정됨</span><br>발신번호 ${esc(s.sender)} · API Key ${esc(s.apiKey)}`
      : `<span class="big" style="color:var(--muted)">○ 설정 안 됨</span><br>솔라피 키와 발신번호를 저장하면 문자를 보낼 수 있어요.`) +
    (s.lastSent ? `<br>마지막 발송: ${esc(s.lastSent)}` : "") + (s.lastError ? `<br><span class="msg err">⚠ ${esc(s.lastError)}</span>` : "");
  if (!$("#sKey").value && !$("#sTpl").value) { $("#sSender").value = s.sender || ""; $("#sTpl").value = s.template || ""; }
  $("#sSecNow").textContent = s.hasSecret ? "(저장됨)" : "(아직 없음)";
  $("#sTestBtn").disabled = !s.configured;
  tplLen();
}
$("#sTpl").oninput = tplLen;
$("#sTplReset").onclick = () => { $("#sTpl").value = SMS.defaultTemplate || ""; tplLen(); };
$("#sForm").onsubmit = async e => {
  e.preventDefault();
  $("#sMsg").textContent = "저장 중…"; $("#sMsg").className = "msg";
  const r = await post("api/admin/sms/save", {api_key: $("#sKey").value.trim(), api_secret: $("#sSecret").value,
    sender: $("#sSender").value, template: $("#sTpl").value});
  $("#sMsg").textContent = r.ok ? "저장했어요. 시험 문자로 확인하세요." : r.error; $("#sMsg").className = "msg" + (r.ok ? "" : " err");
  if (r.ok) { $("#sSecret").value = ""; $("#sKey").value = ""; loadSms(); }
};
$("#sTestForm").onsubmit = async e => {
  e.preventDefault();
  $("#sTestBtn").disabled = true; $("#sTestBtn").textContent = "보내는 중…";
  try {
    const r = await post("api/admin/sms/test", {to: $("#sTo").value});
    if (!r.ok) alert(r.error); else toast("시험 문자를 보냈어요");
  } finally { $("#sTestBtn").textContent = "시험 문자 보내기"; loadSms(); }
};
async function sendSms(list){
  if (!SMS.configured) { alert("먼저 '💬 문자 발송' 탭에서 솔라피 설정을 저장하세요."); return false; }
  const sample = list[0], again = list.filter(m => m._smsAt).length;
  const preview = (SMS.template || "").replace(/\{사업명\}/g, sample.name || "").replace(/\{이름\}/g, sample.person || "")
    .replace(/\{중지일\}/g, sample._freeUntil || "").replace(/\{회원코드\}/g, sample.code || "");
  const who = list.length === 1 ? `${sample.name} ${sample.person || ""} (${sample.phone || "연락처 없음"})` : `${list.length}명 (${list.slice(0, 3).map(m => m.name).join(", ")}${list.length > 3 ? " 외" : ""})`;
  if (!confirm(`${who}에게 문자를 보낼까요?${again ? `\n※ 이미 문자를 받은 회원 ${again}명이 포함돼 있어요.` : ""}\n\n──── 내용 ────\n${preview}`)) return false;
  const r = await post("api/admin/members/sms", {codes: list.map(m => m.code)});
  const fails = (r.results || []).filter(x => !x.ok);
  if (!r.ok) alert(r.error || "보내지 못했습니다");
  else { toast(`문자 ${r.sent}건을 보냈어요`); if (fails.length) alert("못 보낸 회원:\n" + fails.map(x => `${x.name || x.code}: ${x.error}`).join("\n")); }
  loadMembers(); loadSms();
  return r.ok;
}
$("#smsBtn").onclick = async () => { if (CUR && await sendSms([CUR])) $("#dlg").close(); };
$("#smsAllBtn").onclick = () => { const list = MEMBERS.filter(m => state(m)[0] === "expired"); if (list.length) sendSms(list); };

/* ---------- 앱 푸시 ---------- */
async function loadPush(){
  const s = await get("api/admin/fcm");
  if (!s.ok) { $("#fState").textContent = s.error || "불러오지 못했습니다"; return; }
  const d = s.lastDaily || {};
  $("#fState").innerHTML = (s.configured
      ? `<span class="big" style="color:var(--mint)">● 설정됨</span><br>프로젝트 ${esc(s.projectId)} · 저장 ${esc(s.savedAt)}`
      : `<span class="big" style="color:var(--muted)">○ 설정 안 됨</span><br>아래에 Firebase 서비스 계정 키를 저장하세요.`) +
    `<br>앱 로그인 기기 ${s.devices}대 (회원 ${s.members}명) · 푸시 받는 기기 ${s.pushOn}대` +
    (d.day ? `<br>마지막 매일 알림: ${esc(d.day)} — ${d.sent}대 발송` + (d.gone ? `, 만료 ${d.gone}` : "") : "") +
    (s.lastSent ? `<br>마지막 발송: ${esc(s.lastSent)}` : "") + (s.lastError ? `<br><span class="msg err">⚠ ${esc(s.lastError)}</span>` : "");
  const f = s.fav || {}, k = f.kinds || {}, w = f.week || {};
  $("#favState").innerHTML = !f.people ? `<span class="hint">아직 앱에서 알림 받기로 찜한 사람이 없습니다.</span>` :
    `<span class="big">🔔 ${f.people}명</span> (회사 ${f.companies}곳) · 알림 받는 즐겨찾기 <b>${f.items}건</b>
     — 입찰공고 ${k.bid || 0} · 사전규격 ${k.pre || 0}` +
    `<br>최근 7일 보낸 소식: 정정 ${w.change || 0} · 취소 ${w.cancel || 0} · 본공고 ${w.main || 0} · 개찰결과 ${w.result || 0}` +
    `<table class="mini" style="margin-top:10px"><tr><th>회원</th><th>사람</th><th>즐겨찾기</th></tr>` +
    (f.top || []).map(t => `<tr><td>${esc(t.name || "-")} <span class="hint">${esc(t.code || "")}</span></td><td>${t.people}</td><td>${t.items}</td></tr>`).join("") +
    `</table>`;
  $("#fTestBtn").disabled = !s.configured;
  $("#pushBadge").hidden = !s.lastError;
}
$("#fFile").onchange = async () => { const f = $("#fFile").files[0]; if (f) $("#fKey").value = await f.text(); };
$("#fForm").onsubmit = async e => {
  e.preventDefault();
  $("#fMsg").textContent = "확인 중…"; $("#fMsg").className = "msg";
  const r = await post("api/admin/fcm/save", {key: $("#fKey").value.trim()});
  $("#fMsg").textContent = r.ok ? `저장했어요 (프로젝트 ${r.projectId}). 시험 푸시로 확인하세요.` : r.error; $("#fMsg").className = "msg" + (r.ok ? "" : " err");
  if (r.ok) { $("#fKey").value = ""; $("#fFile").value = ""; loadPush(); }
};
$("#fClear").onclick = async () => {
  if (!confirm("저장된 Firebase 서비스 계정 키를 지울까요? 앱 푸시가 멈춥니다.")) return;
  await post("api/admin/fcm/clear"); toast("키를 지웠습니다"); loadPush();
};
$("#fTestForm").onsubmit = async e => {
  e.preventDefault();
  $("#fTestBtn").disabled = true; $("#fTestBtn").textContent = "보내는 중…";
  try {
    const r = await post("api/admin/fcm/test", {code: $("#fCode").value.trim()});
    if (!r.ok) alert(r.error); else toast(`기기 ${r.sent}대로 시험 푸시를 보냈어요`);
  } finally { $("#fTestBtn").textContent = "시험 푸시 보내기"; loadPush(); }
};

/* ---------- 공통 ---------- */
function stats(){
  $("#sAll").textContent = MEMBERS.length;
  $("#sOn").textContent = MEMBERS.filter(m => state(m)[0] === "on").length;
  $("#sCancel").textContent = MEMBERS.filter(m => yes(m.cancelled)).length;
  $("#sExp").textContent = MEMBERS.filter(m => state(m)[0] === "expired").length;
  const w = CANCELS.filter(c => c.status === "대기").length;
  $("#sWait").textContent = w; $("#waitBadge").textContent = w; $("#waitBadge").hidden = !w;
  const rw = RENEWALS.filter(c => c.status === "대기").length;
  $("#renewBadge").textContent = rw; $("#renewBadge").hidden = !rw;
}
document.querySelectorAll(".tab").forEach(t => t.onclick = () => {
  document.querySelectorAll(".tab").forEach(x => x.setAttribute("aria-selected", x === t));
  const pid = "p" + t.dataset.tab[0].toUpperCase() + t.dataset.tab.slice(1);
  document.querySelectorAll("main > section").forEach(s => s.hidden = s.id !== pid);
  if (t.dataset.tab === "browse" && !BROWSE.loaded) bSearch(1);
  if (t.dataset.tab === "data") loadData();
  if (t.dataset.tab === "renewals") loadRenewals();
  if (t.dataset.tab === "push") loadPush();
  if (t.dataset.tab === "sms") loadSms();
  if (t.dataset.tab === "reports") loadReports();
  if (t.dataset.tab === "weekly") loadWeekly();
  if (t.dataset.tab === "promo") loadPromo(true);
  if (t.dataset.tab === "partners") loadPartners();
  if (t.dataset.tab === "visits") loadVisits();
  if (t.dataset.tab === "support") loadSupport(true);
  if (t.dataset.tab === "notices") loadNotices();
  if (t.dataset.tab === "notify") loadTelegram();
  if (t.dataset.tab === "mail") loadMail();
  $("#pgTitle").textContent = t.querySelector(".lbl").textContent; $("#pgDesc").textContent = t.dataset.desc || "";
  history.replaceState(null, "", "#" + t.dataset.tab);
});
loadTelegram(); loadMail(); loadSms(); loadPromo(); loadNotices(); loadSupport();
if (location.hash.length > 1) { const t = document.querySelector(`.tab[data-tab="${location.hash.slice(1)}"]`); if (t) t.click(); }
$("#logout").onclick = async () => { await post("api/logout"); location.href = "login"; };
get("api/me").then(r => { $("#me").textContent = r.user || ""; if ($("#acUser")) $("#acUser").value = r.user || ""; if (r.user) $("#meIcon").textContent = r.user.slice(0, 1).toUpperCase(); });
loadMembers(); loadCancels(); loadRenewals();
