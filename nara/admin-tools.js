"use strict";
/* ---------- 도구·설정 (예전 조회기 /nara/ 의 기능을 합침): API 조회 · 자동 수집 · API·인증키 · 계정 ---------- */
(() => {
const q$ = s => document.querySelector(s);
const pad = n => String(n).padStart(2, "0");
let APIS = [], CUR_API = null, CUR_OP = null, LAST = null, VIEW = [], SORT = {col: null, dir: 1}, SHOW_ALL = false, SPECS = null, MY = "";

/* 검색조건별 입력 도우미 */
const SIDO = [["11","서울"],["26","부산"],["27","대구"],["28","인천"],["29","광주"],["30","대전"],["31","울산"],["36","세종"],["41","경기"],["42","강원"],["51","강원특별자치도"],["43","충북"],["44","충남"],["45","전북"],["52","전북특별자치도"],["46","전남"],["47","경북"],["48","경남"],["50","제주"]];
const HELP = {
  inqryDiv: p => (!["15129394","15129437"].includes(CUR_API.pk)
    ? {type:"list", opts:[["1","1"],["2","2"],["3","3"]], def:"1", hint:"조회구분 코드. 보통 1 = 기간(등록·게시일시) 조회입니다. 정확한 값은 data.go.kr 참고문서를 보세요."}
    : {type:"select", opts: CUR_API.pk === "15129437"
      ? [["1","1 : 등록일시 기준 (기간 조회)"],["2","2 : 사전규격등록번호 기준"]]
      : (CUR_OP.id.includes("PPSSrch")
          ? [["1","1 : 공고게시일시 기준"],["2","2 : 개찰일시 기준"]]
          : [["1","1 : 공고게시(등록)일시 기준 (기간 조회)"],["2","2 : 입찰공고번호 기준"],["3","3 : 변경일시 기준"]]),
      hint:"기간으로 찾을 땐 1, 번호로 찾을 땐 2를 고르고 번호 칸을 채우세요."}),
  bsnsDivCd: {type:"select", opts:[["","(전체)"],["1","1 : 물품"],["2","2 : 외자"],["3","3 : 공사"],["5","5 : 용역"]]},
  intrntnlDivCd: {type:"select", opts:[["","(전체)"],["1","1 : 국내입찰"],["2","2 : 국제입찰"]]},
  prtcptLmtRgnCd: {type:"list", opts:SIDO, hint:"참가제한지역 시도코드 (예: 42 강원)"},
  presmptPrceBgn: {type:"number", hint:"원 단위, 예) 100000000 = 1억"},
  presmptPrceEnd: {type:"number", hint:"원 단위"},
  bidNtceNm: {hint:"공고명 일부. 쉼표로 여러 개 넣으면 각각 조회해서 합쳐 보여줍니다. 예) 정보화,유지보수,시스템"},
  prdctClsfcNoNm: {hint:"품명 일부. 쉼표로 여러 개 넣으면 각각 조회해서 합칩니다. 예) 정보시스템,유지보수"},
  bidNtceNo: {hint:"예) R25BK00000001 (조회구분 2일 때 사용)"},
  bidNtceOrd: {hint:"공고차수, 예) 000"},
  bfSpecRgstNo: {hint:"사전규격등록번호 (조회구분 2일 때 사용)"},
  swBizObjYn: {hint:"SW사업 대상 여부 — 정보화사업만 보려면 Y"},
  orderBgnYm: {hint:"발주 예정 시작 연월. 시작~종료는 최대 2개월까지 가능합니다."},
  orderEndYm: {hint:"발주 예정 종료 연월 (시작 연월 포함 최대 2개월)"},
  bizNm: {hint:"정확한 사업명이 일치해야 검색됩니다. 단어로 찾으려면 비워 두고 조회한 뒤, 결과 위의 '결과 안에서 찾기'에 정보화,유지보수 처럼 넣으세요. (한 페이지 999건 + 전체 페이지 권장)"},
};
const KW_PARAMS = ["bidNtceNm","prdctClsfcNoNm","dtilPrdctClsfcNoNm","cntrctNm"];

// 날짜 형식: dt=YYYYMMDDHHMM, date=YYYYMMDD, ym=YYYYMM, year=YYYY
function dateKind(p){
  if (/Ym(Bgn|End)?$/.test(p.name)) return "ym";
  if (/(Year|Yr)$/.test(p.name)) return "year";
  if (/Date$/.test(p.name) || (/Dt$/.test(p.name) && /일자/.test(p.desc) && !/일시/.test(p.desc))) return "date";
  if (/Dt$/.test(p.name) && /일시/.test(p.desc)) return "dt";
  return null;
}
const isDateParam = p => { const k = dateKind(p); return k === "dt" || k === "date"; };
const toLocal = d => `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
const toApi = (v, kind) => v ? v.replace(/\D/g, "").slice(0, {dt:12, date:8, ym:6, year:4}[kind] || 12) : "";
const short = t => t.replace("조달청_", "");

/* ---------- 명세 ---------- */
async function loadSpecs(refresh){
  q$("#qApi").innerHTML = "<option>명세 불러오는 중…</option>";
  const r = await get("api/specs" + (refresh ? "?refresh=1" : ""));
  APIS = r.apis || [];
  if (r.errors && r.errors.length) alert("일부 API 명세를 읽지 못했습니다:\n" + r.errors.join("\n"));
  q$("#qApi").innerHTML = APIS.map((a, i) => `<option value="${i}">${esc(short(a.title))} (${a.ops.length}개 기능)</option>`).join("") || "<option>등록된 API 없음</option>";
  q$("#kApis").innerHTML = APIS.map(a => `<div><span>${esc(short(a.title))} <code>${esc(a.pk)}</code></span><button type="button" class="btn sm danger" data-rm="${esc(a.pk)}">빼기</button></div>`).join("") || `<div class="hint">등록된 API 없음</div>`;
  const saved = JSON.parse(localStorage.getItem("nara.sel") || "{}");
  if (APIS.length) { q$("#qApi").value = Math.max(0, APIS.findIndex(a => a.pk === saved.pk)); selectApi(saved.op); }
  return APIS;
}
const specs = refresh => (refresh || !SPECS) ? (SPECS = loadSpecs(refresh)) : SPECS;
const opt = o => `<option value="${esc(o.id)}">${esc(o.summary)}</option>`;
function selectApi(opId){
  CUR_API = APIS[+q$("#qApi").value]; if (!CUR_API) return;
  q$("#qOp").innerHTML =
    `<optgroup label="★ 나라장터 검색조건 조회 (키워드·기관·금액 등)">` + CUR_API.ops.filter(o => /PPSSrch/.test(o.id)).map(opt).join("") + `</optgroup>` +
    `<optgroup label="기본 목록·상세 조회">` + CUR_API.ops.filter(o => !/PPSSrch/.test(o.id)).map(opt).join("") + `</optgroup>`;
  if (opId && CUR_API.ops.some(o => o.id === opId)) q$("#qOp").value = opId;
  else { const sv = CUR_API.ops.find(o => /ServcPPSSrch|Servc.*PPSSrch/.test(o.id)); if (sv) q$("#qOp").value = sv.id; }
  selectOp();
}
function selectOp(){
  CUR_OP = CUR_API.ops.find(o => o.id === q$("#qOp").value); if (!CUR_OP) return;
  localStorage.setItem("nara.sel", JSON.stringify({pk: CUR_API.pk, op: CUR_OP.id}));
  q$("#qOpDesc").innerHTML = `<code>${esc(CUR_OP.id)}</code>${CUR_OP.description ? "<br>" + esc(CUR_OP.description) : ""}`;
  buildForm();
}
const formKey = () => "nara.form." + CUR_API.pk + "." + CUR_OP.id;
function buildForm(){
  const saved = JSON.parse(localStorage.getItem(formKey()) || "null");
  const f = q$("#qForm"); f.innerHTML = "";
  const dates = CUR_OP.params.filter(isDateParam);
  CUR_OP.params.forEach(p => {
    let h = HELP[p.name]; if (typeof h === "function") h = h(p); h = h || {};
    const wrap = document.createElement("div"); wrap.className = "qf";
    let html = `<label>${esc(p.desc || p.name)}${p.required ? ' <span class="req">*필수</span>' : ""} <code>${esc(p.name)}</code></label>`;
    const dk = dateKind(p);
    if (dk === "dt") html += `<input type="datetime-local" name="${p.name}" data-date="dt">`;
    else if (dk === "date") html += `<input type="date" name="${p.name}" data-date="date">`;
    else if (dk === "ym") html += `<input type="month" name="${p.name}" data-date="ym">`;
    else if (dk === "year") html += `<input type="number" min="2000" max="2100" name="${p.name}" value="${new Date().getFullYear()}">`;
    else if (/Yn$/.test(p.name)) html += `<select name="${p.name}"><option value="">(전체)</option><option value="Y">Y : 예</option><option value="N">N : 아니오</option></select>`;
    else if (h.type === "select") html += `<select name="${p.name}">${h.opts.map(o => `<option value="${o[0]}">${esc(o[1])}</option>`).join("")}</select>`;
    else if (h.type === "list") html += `<input name="${p.name}" list="qdl_${p.name}"><datalist id="qdl_${p.name}">${h.opts.map(o => `<option value="${o[0]}">${esc(o[1])}</option>`).join("")}</datalist>`;
    else html += `<input name="${p.name}" ${h.type === "number" ? 'type="number" min="0"' : ""}>`;
    if (h.hint) html += `<div class="hint">${esc(h.hint)}</div>`;
    wrap.innerHTML = html; f.appendChild(wrap);
    if (h.def && f.elements[p.name] && !f.elements[p.name].value) f.elements[p.name].value = h.def;
  });
  if (dates.length >= 2) setPeriod(7, false);          // 기본: 최근 7일
  const yms = CUR_OP.params.filter(p => dateKind(p) === "ym");
  if (yms.length >= 2) {                               // 통계는 지난 12개월, 발주계획은 이번 달~다음 달
    const past = /^srchBss/.test(yms[0].name), now = new Date();
    const n = past ? new Date(now.getFullYear(), now.getMonth() - 12, 1) : now;
    const e = past ? new Date(now.getFullYear(), now.getMonth() - 1, 1) : new Date(n.getFullYear(), n.getMonth() + 1, 1);
    f.elements[yms[0].name].value = `${n.getFullYear()}-${pad(n.getMonth()+1)}`; f.elements[yms[1].name].value = `${e.getFullYear()}-${pad(e.getMonth()+1)}`;
  }
  if (saved) for (const [k, v] of Object.entries(saved)) { const el = f.elements[k]; if (el) el.value = v; }
  q$("#qQuick").innerHTML = dates.length >= 2
    ? ["오늘:0","최근 3일:3","최근 7일:7","지난주:w"].map(s => { const [t, v] = s.split(":"); return `<button type="button" data-p="${v}">${t}</button>`; }).join("") : "";
  const kw = CUR_OP.params.find(p => KW_PARAMS.includes(p.name));
  q$("#qKwHint").textContent = kw ? `💡 '${kw.desc}' 칸에 쉼표로 키워드를 여러 개 넣으면 키워드마다 따로 조회해 합쳐 줍니다.` : "";
}
function setPeriod(v, save = true){
  const ds = CUR_OP.params.filter(isDateParam); if (ds.length < 2) return;
  const bgn = ds.find(p => /Bgn|Strt|Begin/i.test(p.name)) || ds[0];
  const end = ds.find(p => /End/i.test(p.name)) || ds[1];
  const now = new Date(); let b, e;
  if (v === "w") { const d = now.getDay() || 7; e = new Date(now); e.setDate(now.getDate() - d); e.setHours(23,59,0,0); b = new Date(e); b.setDate(e.getDate() - 6); b.setHours(0,0,0,0); }
  else { e = new Date(now); e.setHours(23,59,0,0); b = new Date(now); b.setDate(now.getDate() - (+v === 0 ? 0 : +v - 1)); b.setHours(0,0,0,0); }
  const f = q$("#qForm"), val = (p, d) => dateKind(p) === "date" ? toLocal(d).slice(0, 10) : toLocal(d);
  f.elements[bgn.name].value = val(bgn, b); f.elements[end.name].value = val(end, e);
  if (save) saveForm();
}
function formValues(){
  const out = {}, raw = {};
  for (const el of q$("#qForm").elements) { if (!el.name) continue; raw[el.name] = el.value; out[el.name] = el.dataset.date ? toApi(el.value, el.dataset.date) : el.value.trim(); }
  return {out, raw};
}
const saveForm = () => { if (CUR_OP) localStorage.setItem(formKey(), JSON.stringify(formValues().raw)); };

/* ---------- 조회 ---------- */
async function run(){
  if (!CUR_OP) return;
  const {out} = formValues(); saveForm();
  const miss = CUR_OP.params.filter(p => p.required && !out[p.name]).map(p => p.desc || p.name);
  if (miss.length) { alert("필수 조건을 입력하세요: " + miss.join(", ")); return; }
  const ds = CUR_OP.params.filter(isDateParam).map(p => out[p.name]).filter(Boolean);
  if (ds.length === 2) {
    const d = s => new Date(+s.slice(0,4), +s.slice(4,6)-1, +s.slice(6,8), +(s.slice(8,10) || 23), +(s.slice(10,12) || 59));
    const days = (d(ds[1]) - d(ds[0])) / 864e5;
    if (days < 0) { alert("조회 시작일시가 종료일시보다 늦습니다."); return; }
    if (days > 7.01 && !confirm("조회기간이 7일을 넘습니다. 나라장터 API는 최대 7일로 제한되어 오류가 날 수 있습니다. 그래도 조회할까요?")) return;
  }
  let kwParam = "", keywords = "";
  const kw = CUR_OP.params.find(p => KW_PARAMS.includes(p.name) && (out[p.name] || "").includes(","));
  if (kw) { kwParam = kw.name; keywords = out[kw.name]; delete out[kw.name]; }
  const btn = q$("#qRun"); btn.disabled = true; btn.textContent = "조회 중…";
  q$("#qResult").innerHTML = '<div class="empty"><b>조회 중…</b><br>나라장터 서버 응답을 기다리고 있어요.</div>';
  const t0 = performance.now();
  try {
    const r = await post("api/call", {pk: CUR_API.pk, op: CUR_OP.id, params: out, pageNo: q$("#qPage").value, numOfRows: q$("#qRows").value,
      allPages: q$("#qAll").checked, kwParam, keywords});
    r._ms = Math.round(performance.now() - t0);
    LAST = r; SORT = {col: null, dir: 1}; render(); usage();
  } catch (e) {
    q$("#qResult").innerHTML = `<div class="qerr">서버와 연결이 끊겼습니다: ${esc(String(e))}</div>`;
  } finally { btn.disabled = false; btn.textContent = "조회 실행"; }
}

/* ---------- 결과 표 ---------- */
const PREFER = ["_검색키워드","bidNtceNo","bidNtceOrd","bfSpecRgstNo","bidNtceNm","prdctClsfcNoNm","refNo","ntceKindNm","bsnsDivNm","ntceInsttNm","orderInsttNm","dminsttNm","rlDminsttNm","presmptPrce","asignBdgtAmt","bdgtAmt","bidNtceDt","rgstDt","rcptDt","bidBeginDt","bidClseDt","opninRgstClseDt","opengDt","cntrctCnclsMthdNm","swBizObjYn","bidNtceDtlUrl"];
function labelOf(k){ if (k === "_검색키워드") return "검색 키워드"; const c = (CUR_OP.cols || []).find(c => c[0] === k); return c ? c[1] : k; }
const isMoney = k => /(Prce|Amt|amt|Bdgt|Fee)$/i.test(k) || /Prce|Amt/.test(k);
function fmt(k, v){
  if (v === null || v === undefined) return "";
  v = String(v);
  return isMoney(k) && /^-?\d+(\.\d+)?$/.test(v) ? Number(v).toLocaleString("ko-KR") : v;
}
function columns(items){
  const keys = []; items.forEach(it => Object.keys(it).forEach(k => { if (!keys.includes(k)) keys.push(k); }));
  if (SHOW_ALL) return keys;
  const pick = PREFER.filter(k => keys.includes(k) && items.some(it => it[k] !== "" && it[k] != null));
  return pick.length >= 4 ? pick : keys.slice(0, 14);
}
function qcell(k, v){
  const s = fmt(k, v);
  if (/^https?:\/\//.test(s)) return `<td><a href="${esc(s)}" target="_blank" rel="noopener" data-ext="1">열기 ↗</a></td>`;
  if (/Nm$/.test(k) && s.length > 24) return `<td class="wrap">${esc(s)}</td>`;
  return `<td class="${isMoney(k) && s ? "num" : ""}">${esc(s)}</td>`;
}
function render(){
  const r = LAST, el = q$("#qResult");
  if (!r.ok) {
    el.innerHTML = `<div class="qstatus"><span class="pill p-err">호출 실패</span><span class="pill p-off">${r._ms}ms</span></div>
      <div class="qerr"><b>${esc(r.error || "알 수 없는 오류")}</b>${r.hint ? `<div class="h">💡 ${esc(r.hint)}</div>` : ""}</div>
      ${r.url ? `<details open><summary>요청 주소</summary><pre>${esc(r.url)}</pre></details>` : ""}
      ${r.raw ? `<details><summary>서버 원문 응답</summary><pre>${esc(r.raw)}</pre></details>` : ""}`;
    return;
  }
  const items = r.items || [];
  const fq = (q$("#qFlt") && q$("#qFlt").value) || "";
  const qs = fq.split(",").map(s => s.trim().toLowerCase()).filter(Boolean);   // 쉼표 = 여러 단어 중 하나라도
  VIEW = qs.length ? items.filter(it => Object.values(it).some(v => { const s = String(v).toLowerCase(); return qs.some(k => s.includes(k)); })) : items.slice();
  if (SORT.col) VIEW.sort((a, b) => { const x = a[SORT.col] ?? "", y = b[SORT.col] ?? ""; const nx = +x, ny = +y;
    return (x !== "" && y !== "" && !isNaN(nx) && !isNaN(ny) ? nx - ny : String(x).localeCompare(String(y), "ko")) * SORT.dir; });
  const cols = columns(items);
  const pages = r.numOfRows ? Math.max(1, Math.ceil(r.totalCount / r.numOfRows)) : 1;
  el.innerHTML = `
    <div class="qstatus">
      <span class="pill p-on">정상 응답</span>
      <span>검색 결과 <b class="qbig">${r.totalCount.toLocaleString()}</b>건 중 <b>${items.length.toLocaleString()}</b>건${items.length < r.totalCount ? ` <span class="qmuted">(나머지는 ${r.multi ? "" : "'다음' 또는 "}'전체 페이지 이어서 가져오기')</span>` : ""}</span>
      ${r.multi ? "" : `<span class="pill p-off">페이지 ${r.pageNo} / ${pages}</span>`}
      <span class="pill p-off">API 호출 ${r.calls}회 · ${r._ms}ms</span>
    </div>
    <div class="tools">
      <input type="search" id="qFlt" placeholder="결과 안에서 찾기 (예: 정보화,유지보수)" value="${esc(fq)}">
      <label class="qchk" style="margin:0"><input type="checkbox" id="qAllCols" ${SHOW_ALL ? "checked" : ""}> 모든 항목 보기</label>
      ${!r.multi && r.pageNo > 1 ? `<button type="button" class="btn sm" data-pg="${r.pageNo - 1}">◀ 이전</button>` : ""}
      ${!r.multi && r.pageNo < pages ? `<button type="button" class="btn sm" data-pg="${r.pageNo + 1}">다음 ▶</button>` : ""}
      <button type="button" class="btn sm" id="qCsv">CSV(엑셀) 저장</button>
    </div>
    ${items.length ? `<div class="tablewrap qtable"><table><thead><tr><th>#</th>${cols.map(c => `<th data-sort="${esc(c)}">${esc(labelOf(c))}${SORT.col === c ? (SORT.dir > 0 ? " ▲" : " ▼") : ""}<small>${esc(c)}</small></th>`).join("")}</tr></thead>
      <tbody>${VIEW.map((it, i) => `<tr data-i="${i}"><td class="num">${i + 1}</td>${cols.map(c => qcell(c, it[c])).join("")}</tr>`).join("")}</tbody></table></div>`
      : `<div class="empty"><b>조건에 맞는 결과가 없습니다</b><br>기간을 넓히거나(최대 7일) 키워드를 바꿔 보세요.</div>`}
    <details><summary>요청 주소 · 호출 기록</summary><pre>${esc((r.logs || []).map(l => `${l.keyword ? "[" + l.keyword + "] " : ""}p${l.page}: ${l.count}건 (전체 ${l.total})\n${l.url}`).join("\n\n") || r.url)}</pre></details>
    <details><summary>원본 데이터(JSON)</summary><pre>${esc(JSON.stringify(items.slice(0, 50), null, 1))}${items.length > 50 ? "\n… (앞 50건만 표시)" : ""}</pre></details>`;
  const f = q$("#qFlt"); f.oninput = () => { const pos = f.selectionStart; render(); const n = q$("#qFlt"); n.focus(); n.setSelectionRange(pos, pos); };
}
function showRow(it){
  q$("#qRowTitle").textContent = it.bidNtceNm || it.prdctClsfcNoNm || it.bidNtceNo || "상세";
  q$("#qRowBody").innerHTML = Object.keys(it).map(k => { const s = fmt(k, it[k]);
    const v = /^https?:\/\//.test(s) ? `<a href="${esc(s)}" target="_blank" rel="noopener">${esc(s)}</a>` : esc(s);
    return `<div class="kv ${s === "" ? "blank" : ""}"><div class="k">${esc(labelOf(k))}<code>${esc(k)}</code></div><div class="v">${v}</div></div>`; }).join("");
  q$("#qRowDlg").showModal();
}
function downloadCsv(){
  const items = VIEW; if (!items.length) return;
  const keys = []; items.forEach(it => Object.keys(it).forEach(k => { if (!keys.includes(k)) keys.push(k); }));
  const qt = v => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const csv = "﻿" + [keys.map(k => qt(labelOf(k))).join(","), ...items.map(it => keys.map(k => qt(it[k])).join(","))].join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], {type: "text/csv;charset=utf-8"}));
  const d = new Date(); a.download = `나라장터_${CUR_OP.id}_${d.getFullYear()}${pad(d.getMonth()+1)}${pad(d.getDate())}_${pad(d.getHours())}${pad(d.getMinutes())}.csv`;
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

/* ---------- 인증키·사용량 ---------- */
async function keyStatus(){
  const k = await get("api/key-status");
  q$("#kState").innerHTML = k.hasKey
    ? `<span class="pill p-on">사용 중</span> <b>${esc(k.source)}</b>의 키(${k.length}자)를 쓰고 있습니다.`
    : `<span class="pill p-err">없음</span> <b style="color:var(--hot)">등록된 인증키가 없습니다.</b>`;
  q$("#qKey").innerHTML = k.hasKey ? `🔑 인증키 사용 중 (${esc(k.source)})`
    : `<span style="color:var(--hot);font-weight:700">🔑 인증키 없음</span> — <a href="#keys" data-go="keys">API·인증키</a>에서 설정`;
}
async function usage(){
  const u = await get("api/usage");
  const parts = APIS.filter(a => u.api[a.pk]).map(a => `${a.title.replace(/조달청_|나라장터 |정보서비스|서비스/g, "")} ${u.api[a.pk]}`);
  q$("#qUsage").textContent = `오늘 내 호출 ${u.mine}건` + (parts.length ? ` · ${parts.join(" · ")} / ${u.limit}` : "");
  q$("#kUsage").innerHTML = APIS.map(a => { const n = u.api[a.pk] || 0, pct = Math.min(100, n / (u.limit || 1) * 100);
    return `<tr><td>${esc(short(a.title))}</td><td style="width:130px"><span class="bar" style="width:100%;margin:0"><i style="width:${pct}%;${pct > 80 ? "background:var(--hot)" : ""}"></i></span></td>
      <td class="num">${n.toLocaleString()} / ${u.limit.toLocaleString()}</td></tr>`; }).join("") || `<tr><td class="hint">등록된 API 없음</td></tr>`;
  return u;
}

/* ---------- 자동 수집 ---------- */
const fileUrl = (c, f, b) => `api/automate/file?c=${encodeURIComponent(c)}&f=${encodeURIComponent(f)}${b ? "&b=1" : ""}`;
const fmtDt = s => s ? `${s.slice(0,4)}-${s.slice(4,6)}-${s.slice(6,8)} ${s.slice(8,10)}:${s.slice(10,12)}` : "";
const kindsTxt = o => Object.entries(o || {}).map(([k, n]) => `${esc(k)} ${n.toLocaleString("ko-KR")}건`).join(" · ");
const perTxt = p => Object.entries(p || {}).map(([k, n]) => `${esc(k === "*" ? "전부" : k)} ${n}`).join(" · ") || "해당 없음";
async function autoFiles(){
  q$("#aOut").innerHTML = '<div class="empty">불러오는 중…</div>';
  const r = await get("api/automate/files");
  if (!r.ok) { q$("#aOut").innerHTML = `<div class="qerr">${esc(r.error || "목록을 못 읽었습니다")}</div>`; return; }
  const st = r.state && r.state.last ? `마지막 예약 실행: ~${esc(fmtDt(r.state.last))}` : "아직 예약 실행 기록 없음";
  q$("#aOut").innerHTML = `<div class="kcard"><h3>결과 파일 <small class="qmuted" style="font-weight:500">${st} · 지난 파일은 각 폴더 backup 에 보관</small></h3>
    ${r.hasMembersFile ? `<div class="files" style="margin-bottom:8px"><a href="${fileUrl("", "members.xlsx")}">회원목록(members.xlsx) 내려받기</a></div>` : ""}
    ${r.members.length ? `<table class="qut"><tbody>${r.members.map(c => `<tr><td style="white-space:nowrap"><b>${c.code === "_all" ? "" : esc(c.code) + " "}${esc(c.name)}</b></td>
      <td class="files">${c.files.map(f => `<a href="${fileUrl(c.code, f.name)}">${esc(f.name)}</a> <span class="qmuted">(${(f.size / 1024).toFixed(0)}KB, ${esc(f.mtime)})</span>`).join("<br>") || '<span class="qmuted">오늘 파일 없음</span>'}</td>
      <td class="qmuted" style="white-space:nowrap">${c.backup ? `backup ${c.backup}개` : ""}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">아직 결과가 없습니다.</div>`}</div>`;
}
async function autoRun(){
  if (!confirm("지난 예약 실행 이후 올라온 입찰공고·사전규격·낙찰정보 전체를 받아\n회원 조건으로 나눠 회원코드별 오늘 날짜 엑셀로 다시 만듭니다. 진행할까요?\n(지난 파일은 backup 폴더로 옮겨지고, 구분별로 API 호출 몇 건 사용)")) return;
  const btn = q$("#aRun"); btn.disabled = true; btn.textContent = "⚙ 수집 중…";
  q$("#aOut").innerHTML = '<div class="empty"><b>미리 돌려보는 중…</b><br>입찰공고·사전규격·낙찰정보를 받아 회원별로 나누고 있어요. (낙찰정보는 조금 오래 걸려요)</div>';
  const t0 = performance.now();
  try {
    const r = await post("api/automate");
    const sec = ((performance.now() - t0) / 1000).toFixed(1);
    const warn = (r.warnings || []).map(w => `<div class="qerr" style="margin-top:8px">${esc(w)}</div>`).join("");
    if (!r.ok) { q$("#aOut").innerHTML = `<div class="qerr">${esc(r.error || "자동 수집 실패")}</div>${warn}`; return; }
    const allLinks = ((r.all && r.all.files) || []).map(f => `<a href="${fileUrl("_all", f)}">${esc(f)}</a>`).join(" ");
    const line = (t, x) => x ? `<div>${t} ${x.count.toLocaleString("ko-KR")}건 → <span class="files"><a href="${fileUrl(x.code, x.file)}">${esc(x.file)}</a></span> <span class="qmuted">${perTxt(x.perKeyword)}</span></div>` : "";
    q$("#aOut").innerHTML = `<div class="kcard"><h3>미리 돌려보기 결과 <small class="qmuted" style="font-weight:500">${sec}초</small></h3>
      <div class="kstate" style="font-size:13.5px">기간 ${fmtDt(r.period[0])} ~ ${fmtDt(r.period[1])}<br>입찰공고: ${kindsTxt(r.kinds) || "조회 없음"}
      ${Object.keys(r.preKinds || {}).length ? `<br>사전규격: ${kindsTxt(r.preKinds)}` : ""}
      ${Object.keys(r.awardKinds || {}).length ? `<br>낙찰정보(개찰): ${kindsTxt(r.awardKinds)}` : ""}
      ${Object.keys(r.otherKinds || {}).length ? `<br>LH·방위사업청(오늘 새로 본 것): ${kindsTxt(r.otherKinds)}` : ""}
      <br>전체: <span class="files">${allLinks}</span>${r.moved ? ` · 지난 파일 ${r.moved}개 backup 으로 이동` : ""}</div>${warn}` +
      r.results.map(x => x.error
        ? `<div class="qerr" style="margin-top:8px"><b>${esc(x.code || "-")} ${esc(x.name)}</b> (${x.row}번째 회원): ${esc(x.error)}</div>`
        : `<div class="qmember"><b>${esc(x.code)}</b> ${esc(x.name)}${line("입찰공고", Object.assign({code: x.code}, x.bid))}${x.pre ? line("사전규격", Object.assign({code: x.code}, x.pre)) : ""}${x.award ? line("낙찰정보", Object.assign({code: x.code}, x.award)) : ""}</div>`).join("") + `</div>`;
    usage();
  } catch (e) {
    q$("#aOut").innerHTML = `<div class="qerr">서버와 연결이 끊겼습니다: ${esc(String(e))}</div>`;
  } finally { btn.disabled = false; btn.textContent = "⚙ 지금 미리 돌려보기"; }
}

/* ---------- 계정 ---------- */
async function accounts(){
  const [us, u] = await Promise.all([get("api/users"), get("api/usage")]);
  q$("#acRows").innerHTML = (us.users || []).map(x => `<tr><td><b>${esc(x.name)}</b></td><td>${x.admin ? '<span class="pill p-year">관리자</span>' : '<span class="pill p-off">사용자</span>'}</td>
    <td>${esc(x.created)}</td><td class="num">${(u.user || {})[x.name] || 0}</td>
    <td style="white-space:nowrap;text-align:right">${x.name === MY ? '<span class="qmuted">나</span>' : `<button type="button" class="btn sm" data-reset="${esc(x.name)}">비밀번호 재설정</button> <button type="button" class="btn sm danger" data-del="${esc(x.name)}">삭제</button>`}</td></tr>`).join("");
}

/* ---------- 이벤트 ---------- */
q$("#qApi").onchange = () => selectApi();
q$("#qOp").onchange = selectOp;
q$("#qForm").addEventListener("change", saveForm);
q$("#qForm").onsubmit = e => { e.preventDefault(); run(); };
q$("#qRun").onclick = run;
q$("#qReset").onclick = () => { if (!CUR_OP) return; localStorage.removeItem(formKey()); buildForm(); };
q$("#qQuick").onclick = e => { const v = e.target.dataset.p; if (v !== undefined) setPeriod(v); };
q$("#qKey").onclick = e => { const g = e.target.dataset.go; if (g) { e.preventDefault(); document.querySelector(`.tab[data-tab="${g}"]`).click(); } };
q$("#qResult").onclick = e => {
  if (e.target.dataset.ext) return;
  const th = e.target.closest("th[data-sort]"); if (th) { const c = th.dataset.sort; SORT = {col: c, dir: SORT.col === c ? -SORT.dir : 1}; render(); return; }
  const pg = e.target.dataset.pg; if (pg) { q$("#qPage").value = pg; run(); return; }
  if (e.target.id === "qCsv") { downloadCsv(); return; }
  if (e.target.id === "qAllCols") { SHOW_ALL = e.target.checked; render(); return; }
  const tr = e.target.closest("tr[data-i]"); if (tr) showRow(VIEW[+tr.dataset.i]);
};
q$("#qShowBlank").onchange = e => q$("#qRowBody").classList.toggle("showblank", e.target.checked);
q$("#qRowClose").onclick = () => q$("#qRowDlg").close();

q$("#aRun").onclick = autoRun;
q$("#aFiles").onclick = autoFiles;

q$("#kSave").onclick = async () => {
  const key = q$("#kInput").value.trim(); if (!key) return;
  const r = await post("api/key", {key}); q$("#kInput").value = "";
  if (r.ok === false) alert(r.error); else toast("인증키를 저장했어요");
  keyStatus();
};
q$("#kClear").onclick = async () => {
  if (!confirm("서버의 key.txt 인증키를 지울까요? (환경변수 키가 없으면 조회·예약 수집이 멈춥니다)")) return;
  await post("api/key", {}); keyStatus();
};
q$("#kAdd").onclick = async () => {
  const pk = q$("#kPk").value.trim(); if (!pk) return;
  const r = await post("api/add", {pk});
  if (!r.ok) { alert(r.error); return; } q$("#kPk").value = ""; await specs(true); usage(); toast("API를 추가했어요");
};
q$("#kApis").onclick = async e => {
  const pk = e.target.dataset.rm; if (!pk || !confirm(pk + " 을(를) 목록에서 뺄까요?")) return;
  await post("api/remove", {pk}); await specs(true); usage();
};
q$("#kRefresh").onclick = async () => { const b = q$("#kRefresh"); b.disabled = true; try { await specs(true); toast("명세를 다시 읽었어요"); } finally { b.disabled = false; } };

q$("#acRows").onclick = async e => {
  const del = e.target.dataset.del, reset = e.target.dataset.reset;
  if (del && confirm(`계정 '${del}'을(를) 삭제할까요? 바로 로그아웃됩니다.`)) { const r = await post("api/users/delete", {username: del}); if (!r.ok) alert(r.error); accounts(); }
  if (reset) { const pw = prompt(`'${reset}'의 새 비밀번호 (8자 이상, 문자+숫자)`); if (!pw) return;
    const r = await post("api/users/reset", {username: reset, password: pw}); alert(r.ok ? "변경했습니다. 새 비밀번호를 본인에게 전달하세요." : r.error); }
};
q$("#acAdd").onclick = async () => {
  const r = await post("api/users/add", {username: q$("#acName").value.trim(), password: q$("#acPw").value, admin: q$("#acAdmin").checked});
  if (!r.ok) { alert(r.error); return; }
  q$("#acName").value = ""; q$("#acPw").value = ""; q$("#acAdmin").checked = false; toast("계정을 추가했어요"); accounts();
};
q$("#acSave").onclick = async () => {
  if (q$("#acNew").value !== q$("#acNew2").value) { alert("새 비밀번호가 서로 다릅니다."); return; }
  const r = await post("api/password", {old: q$("#acOld").value, new: q$("#acNew").value});
  if (!r.ok) { alert(r.error); return; }
  ["#acOld", "#acNew", "#acNew2"].forEach(s => q$(s).value = ""); toast("비밀번호를 변경했어요");
};

/* 탭을 열 때 불러오기 */
function onTab(tab){
  if (tab === "api") specs().then(() => { keyStatus(); usage(); });
  if (tab === "auto") autoFiles();
  if (tab === "keys") { keyStatus(); specs().then(usage); }
  if (tab === "accounts") accounts();
}
document.querySelectorAll(".tab").forEach(t => t.addEventListener("click", () => onTab(t.dataset.tab)));
get("api/me").then(r => { MY = r.user || ""; });
const cur = document.querySelector('.tab[aria-selected="true"]'); if (cur) onTab(cur.dataset.tab);
})();
