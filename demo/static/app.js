/* 찾아핑 콘솔 화면. 서버 API: /api/status · /api/login · /api/text · /api/image · /api/scan · /api/samples */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const JSONH = { "Content-Type": "application/json" };
const f3 = (x) => (+x).toFixed(3);

// ---------- 아이콘 ----------
const ICON = {
  stack: '<path d="M12 3.5 3 8l9 4.5L21 8z"/><path d="m3 12 9 4.5 9-4.5"/><path d="m3 16 9 4.5 9-4.5"/>',
  text: '<path d="M5 6.5h14M5 10.5h14M5 14.5h10M5 18.5h7"/>',
  image: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.2"/><circle cx="9" cy="10" r="1.7"/><path d="m4 17.5 5-4.5 4 3.5 3-2.5 4.5 3.8"/>',
  globe: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.4 2.5 3.5 5.3 3.5 8.5s-1.1 6-3.5 8.5C9.6 18 8.5 15.2 8.5 12s1.1-6 3.5-8.5z"/>',
  clock: '<path d="M4.2 13a8 8 0 1 0 1.9-6.6"/><path d="M4 4.5v3.5h3.5"/><path d="M12 8v4.3l2.8 1.8"/>',
  clip: '<path d="m19.5 11.5-7.4 7.4a4.6 4.6 0 0 1-6.5-6.5l7.6-7.6a3.1 3.1 0 0 1 4.4 4.4l-7.6 7.6a1.5 1.5 0 0 1-2.2-2.2l7-7"/>',
  upload: '<path d="M12 15.5V4.5m0 0-4 4m4-4 4 4"/><path d="M4.5 15v3a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-3"/>',
  download: '<path d="M12 4.5v11m0 0-4-4m4 4 4-4"/><path d="M4.5 19.5h15"/>',
  x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  check: '<path d="m5.5 12.5 4.2 4.2L18.5 8"/>',
  alert: '<path d="M12 7.5v6"/><path d="M12 16.8v.2"/>',
  chev: '<path d="m9.5 6 6 6-6 6"/>',
};
const icon = (n) => `<svg class="i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICON[n]}</svg>`;
$$("[data-icon]").forEach((el) => {
  el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon));
  if (el.tagName === "SPAN" && !el.className && !el.textContent.trim()) el.replaceWith(el.firstChild);
});

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toast.h);
  toast.h = setTimeout(() => t.classList.add("hidden"), 2600);
}

// ---------- 이름표 ----------
const KIND = { text: { name: "텍스트", icon: "text" }, image: { name: "이미지", icon: "image" }, site: { name: "웹사이트", icon: "globe" } };
const MODEL = {
  b1: { name: "1차 텍스트 판정기", code: "B1 · v9n" },
  tfidf: { name: "TF-IDF 분류기", code: "B1+ · 재학습" },
  klue: { name: "KLUE-RoBERTa", code: "B1+ · 미세조정" },
  m2: { name: "글+그림 결합 모델", code: "M2 · CLIP+KLUE" },
};
const EVAL_F1 = { b1: ".748", tfidf: ".797", klue: ".784", m2: ".875" };
const LAB = { illegal: "불법광고", legal_ad: "합법 광고(규제 업종)", campaign: "공익 캠페인", normal: "일반 이미지" };
const SUB = { gambling: "도박", fake_doc: "문서 위조", adult: "성인", sim_loan: "유심·대포폰", drug: "약물", illegal_loan: "불법 대출", other: "기타", none: "" };
const kindTag = (k) => `<span class="kind k-${k}">${icon(KIND[k].icon)}${KIND[k].name}</span>`;

// ---------- 화면 전환 ----------
const VIEW_TITLE = { auto: "통합 분석", text: "텍스트", image: "이미지", site: "웹사이트", history: "분석 기록" };
function go(v) {
  $$(".nav-item").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
  $$(".view").forEach((s) => s.classList.toggle("on", s.id === "v-" + v));
  document.title = `${VIEW_TITLE[v]} · 찾아핑`;
  if (v === "history") renderHistory();
  window.scrollTo(0, 0);
}
$$(".nav-item").forEach((b) => (b.onclick = () => go(b.dataset.view)));

// ---------- 서버 ----------
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  let j = null;
  try { j = await r.json(); } catch { /* 본문 없음 */ }
  if (r.status === 401) { showGate(); throw new Error("접속 비밀번호가 필요합니다"); }
  if (!r.ok) throw new Error((j && j.detail) || `서버 오류 (${r.status})`);
  return j;
}

let status = {};
function setSys(id, cls, txt) { const el = $("#" + id); el.className = "sys " + cls; $("em", el).textContent = txt; }
async function poll() {
  try { status = await (await fetch("/api/status")).json(); } catch {
    setSys("sysModel", "bad", "연결 끊김"); setSys("sysSite", "bad", "연결 끊김"); setSys("sysM3", "off", "-");
    return setTimeout(poll, 3000);
  }
  if (status.auth_required && !status.authed) return showGate();
  hideGate();
  setSys("sysModel", status.image_ready ? "ok" : status.image_error ? "bad" : "wait", status.image_ready ? "준비됨" : status.image_error ? "오류" : "불러오는 중");
  if (status.image_error) $("#sysModel").title = status.image_error;
  setSys("sysSite", "ok", "준비됨");
  setSys("sysM3", status.m3_key ? "ok" : "off", status.m3_key ? "사용 가능" : "꺼짐");
  if (!status.m3_key) $$(".js-m3").forEach((c) => { c.checked = false; c.disabled = true; });
  $("#m3note").textContent = status.m3_key ? "글+그림 모델 점수가 0.05 이상 0.8 미만일 때만 묻습니다" : "서버에 API 키가 없어 꺼져 있습니다";
  if (status.max_minutes) $$(".js-minutes option").forEach((o) => (o.disabled = +o.value > status.max_minutes));
  loadSamples();
  if (!status.image_ready && !status.image_error) setTimeout(poll, 2000);
}
async function waitModels() {
  while (!status.image_ready) {
    if (status.image_error) throw new Error("모델 오류: " + status.image_error);
    await sleep(1000);
  }
}

// ---------- 접속 비밀번호 ----------
function showGate() { $("#gate").classList.remove("hidden"); setTimeout(() => $("#gatePw").focus(), 50); }
function hideGate() { $("#gate").classList.add("hidden"); }
$("#gateForm").onsubmit = async (e) => {
  e.preventDefault();
  $("#gateErr").textContent = "";
  const r = await fetch("/api/login", { method: "POST", headers: JSONH, body: JSON.stringify({ password: $("#gatePw").value }) });
  if (!r.ok) { $("#gateErr").textContent = "비밀번호가 맞지 않습니다"; $("#gatePw").select(); return; }
  $("#gatePw").value = "";
  poll();
};

// ---------- 공용 설정(두 화면의 스위치·선택을 맞춘다) ----------
$$(".js-m3").forEach((c) => (c.onchange = () => $$(".js-m3").forEach((x) => (x.checked = c.checked))));
$$(".js-minutes").forEach((s) => (s.onchange = () => $$(".js-minutes").forEach((x) => (x.value = s.value))));
const useM3 = () => $(".js-m3").checked;
const minutes = () => +$(".js-minutes").value;

// ---------- 검사 기록과 순서 ----------
// 서버는 한 번에 하나만 판정하므로 모든 검사를 한 줄로 세워 차례로 보낸다.
const records = [];
const queue = [];
let seq = 0, pumping = false;
const watchers = new Set();
function emit(rec) { watchers.forEach((w) => w(rec)); $("#navCount").textContent = records.length; }

function enqueue(kind, data) {
  const rec = { id: ++seq, kind, status: "queued", created: new Date(), ...data };
  rec.done = new Promise((res) => (rec._res = res));
  records.push(rec);
  queue.push(rec);
  emit(rec);
  pump();
  return rec;
}
async function pump() {
  if (pumping) return;
  pumping = true;
  while (queue.length) await run(queue.shift());
  pumping = false;
}
async function run(rec) {
  rec.status = "running";
  rec.t0 = performance.now();
  emit(rec);
  try {
    if (rec.kind === "text") {
      await waitModels();
      rec.result = await api("/api/text", { method: "POST", headers: JSONH, body: JSON.stringify({ text: rec.text }) });
    } else if (rec.kind === "image") {
      await waitModels();
      rec.t0 = performance.now();
      const fd = new FormData();
      fd.append("file", rec.file);
      fd.append("use_m3", rec.useM3);
      rec.result = await api("/api/image", { method: "POST", body: fd });
    } else {
      rec.result = await runSite(rec);
    }
    rec.verdict = verdictOf(rec);
    rec.status = "done";
  } catch (e) {
    rec.status = "error";
    rec.error = e.message;
  }
  rec.elapsed = (performance.now() - rec.t0) / 1000;
  emit(rec);
  rec._res(rec);
}
async function runSite(rec) {
  let url = rec.url;
  // 시연용 가상 사이트는 이 서버 주소로 바꿔 연다
  if (url.startsWith("/")) url = location.origin + url;
  const { id } = await api("/api/scan", { method: "POST", headers: JSONH, body: JSON.stringify({ url, minutes: rec.minutes }) });
  rec.jobId = id;
  for (;;) {
    await sleep(800);
    const j = await api("/api/scan/" + id);
    rec.progress = { phase: j.phase, log: j.log };
    emit(rec);
    if (j.status === "running") continue;
    if (j.status === "error") throw new Error(j.log.slice(-1)[0] || "검사 실패");
    return j;
  }
}

function sitePages(j) {
  const line = j.log.find((l) => l.includes("[탐지 완료]")) || "";
  const m = line.match(/페이지 (\d+)쪽/);
  return m ? +m[1] : null;
}
function verdictOf(rec) {
  const j = rec.result;
  if (rec.kind === "text") {
    const m = j.models.find((x) => x.id === j.final.by);
    return { ill: !!j.final.pred, score: m.score, thr: m.thr, by: MODEL[m.id].name,
      why: `${MODEL[m.id].name} ${f3(m.score)} / 기준 ${f3(m.thr)}` };
  }
  if (rec.kind === "image") {
    const m2 = j.models.find((x) => x.id === "m2");
    if (j.final.by === "M3")
      return { ill: !!j.final.pred, score: +j.final.prob, thr: null, by: "Claude 재확인",
        why: `Claude 재확인 · ${LAB[j.final.label] || j.final.label} (결합 모델 ${f3(m2.score)})` };
    return { ill: !!j.final.pred, score: m2.score, thr: m2.thr, by: MODEL.m2.name, why: `결합 모델 ${f3(m2.score)} / 기준 ${f3(m2.thr)}` };
  }
  const n = j.result.findings.length + j.extra.findings.length;
  const pages = sitePages(j);
  return { ill: n > 0, n, pages, why: `${pages ?? "-"}쪽 검사 · 검출 ${n}건` };
}
function pillOf(rec) {
  if (rec.status === "queued") return `<span class="pill wait">대기</span>`;
  if (rec.status === "running") return `<span class="pill run">${rec.kind === "site" && rec.progress ? esc(rec.progress.phase) : "분석 중"}</span>`;
  if (rec.status === "error") return `<span class="pill err" title="${esc(rec.error)}">오류</span>`;
  const v = rec.verdict;
  if (rec.kind === "site") return v.ill ? `<span class="pill ill">숨긴 광고 ${v.n}건</span>` : `<span class="pill ok">검출 없음</span>`;
  return v.ill ? `<span class="pill ill">불법광고 의심</span>` : `<span class="pill ok">정상</span>`;
}
function targetOf(rec) {
  if (rec.kind === "image") return `<div class="target"><img src="${rec.thumb}" alt=""><span>${esc(rec.name)}</span></div>`;
  if (rec.kind === "site") return `<div class="target"><code>${esc(rec.url)}</code></div>`;
  return `<div class="target"><span>${esc(rec.text.replace(/\s+/g, " ").slice(0, 90))}</span></div>`;
}
function tableHTML(list, emptyHTML) {
  if (!list.length) return emptyHTML;
  return `<div class="tscroll"><table class="rec"><thead><tr><th class="c-id">번호</th><th class="c-kind">유형</th><th>대상</th><th class="c-st">판정</th><th class="c-why">근거</th><th class="c-t">소요</th><th class="c-go"></th></tr></thead><tbody>${
    list.map((r) => `<tr data-id="${r.id}"><td class="c-id">#${r.id}</td><td class="c-kind">${kindTag(r.kind)}</td><td>${targetOf(r)}</td>
      <td class="c-st">${pillOf(r)}</td><td class="c-why">${r.status === "done" ? esc(r.verdict.why) : r.status === "error" ? esc(r.error) : ""}</td>
      <td class="c-t">${r.elapsed ? r.elapsed.toFixed(1) + "초" : ""}</td><td class="c-go">${icon("chev")}</td></tr>`).join("")}</tbody></table></div>`;
}
function bindRows(root) { $$("tbody tr", root).forEach((tr) => (tr.onclick = () => openDrawer(records.find((r) => r.id === +tr.dataset.id)))); }

// ---------- 통합 분석 ----------
const ROUTES = `<div class="empty"><div class="empty-h">아직 검사한 항목이 없습니다</div><div class="muted small">위 칸에 넣은 내용을 아래처럼 나눠서 검사합니다.</div>
  <div class="routes">
    <div class="route"><div class="route-h">${icon("text")}텍스트</div><p>문자, 게시글, 댓글처럼 글로 된 내용. 빈 줄로 나누면 각각 따로 판정합니다.</p>
      <div class="flow"><span>글 모델 3종</span><i>→</i><span>최종 판정</span></div></div>
    <div class="route"><div class="route-h">${icon("image")}이미지</div><p>배너, 포스터, 화면 캡처. 그림 속 글을 읽고 그림과 함께 봅니다.</p>
      <div class="flow"><span>OCR</span><i>→</i><span>글+그림 결합</span><i>→</i><span>애매하면 Claude</span></div></div>
    <div class="route"><div class="route-h">${icon("globe")}웹사이트</div><p>http 로 시작하는 주소만 있는 줄. 하위 페이지까지 열어 숨긴 광고 글을 찾습니다.</p>
      <div class="flow"><span>페이지 수집</span><i>→</i><span>숨김 기법 탐지</span><i>→</i><span>화면 대조</span></div></div>
  </div></div>`;

let attached = [];
const URL_RE = /^(https?:\/\/\S+|www\.\S+\.\S+)$/i;
function parseText(raw) {
  const out = [];
  raw.split(/\n\s*\n/).map((s) => s.trim()).filter(Boolean).forEach((block) => {
    const lines = block.split("\n").map((s) => s.trim()).filter(Boolean);
    if (lines.every((l) => URL_RE.test(l))) lines.forEach((u) => out.push({ kind: "site", url: /^www\./i.test(u) ? "https://" + u : u }));
    else out.push({ kind: "text", text: block });
  });
  return out;
}
function refreshComposer() {
  const items = parseText($("#cText").value);
  const n = { text: 0, image: attached.length, site: 0 };
  items.forEach((it) => n[it.kind]++);
  const parts = Object.entries(n).filter(([, v]) => v).map(([k, v]) => `${kindTag(k)}<span class="num">${v}</span>`);
  $("#cDetect").innerHTML = parts.length ? `<b>자동 분류</b>${parts.join("")}` : `<span class="muted">자동 분류 결과가 여기에 표시됩니다</span>`;
  $("#cRun").disabled = !parts.length;
  $("#cAtt").innerHTML = attached.map((a, i) => `<div class="att-item" style="background-image:url('${a.thumb}')"><span>${esc(a.file.name)}</span><button data-i="${i}" type="button" aria-label="빼기">${icon("x")}</button></div>`).join("");
  $$("#cAtt button").forEach((b) => (b.onclick = () => { URL.revokeObjectURL(attached[+b.dataset.i].thumb); attached.splice(+b.dataset.i, 1); refreshComposer(); }));
}
function attach(files) {
  let skipped = 0;
  [...files].forEach((f) => {
    if (!f.type.startsWith("image/")) { skipped++; return; }
    attached.push({ file: f, thumb: URL.createObjectURL(f) });
  });
  if (skipped) toast(`이미지가 아닌 파일 ${skipped}개는 뺐습니다`);
  refreshComposer();
}
$("#cText").addEventListener("input", refreshComposer);
$("#cText").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("#cRun").click(); } });
$("#cText").addEventListener("paste", (e) => {
  const files = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith("image/"));
  if (files.length) { e.preventDefault(); attach(files.map((f, i) => f.name && f.name !== "image.png" ? f : new File([f], `붙여넣은 이미지 ${attached.length + i + 1}.png`, { type: f.type }))); }
});
$("#cFile").onchange = (e) => { attach(e.target.files); e.target.value = ""; };
const comp = $("#composer");
comp.addEventListener("dragover", (e) => { e.preventDefault(); comp.classList.add("over"); });
comp.addEventListener("dragleave", (e) => { if (!comp.contains(e.relatedTarget)) comp.classList.remove("over"); });
comp.addEventListener("drop", (e) => { e.preventDefault(); comp.classList.remove("over"); attach(e.dataTransfer.files); });

$("#cRun").onclick = () => {
  const items = parseText($("#cText").value);
  attached.forEach((a) => items.push({ kind: "image", file: a.file, thumb: a.thumb, name: a.file.name }));
  if (!items.length) return;
  // 오래 걸리는 웹사이트 검사는 뒤로 보낸다
  items.sort((a, b) => (a.kind === "site") - (b.kind === "site"));
  items.forEach((it) => enqueue(it.kind, { ...it, src: "auto", useM3: useM3(), minutes: minutes() }));
  $("#cText").value = "";
  attached = [];
  refreshComposer();
};

const EX_TEXT = {
  ad: "신규 가입 즉시 첫충 20% 지급, 매충 10% 추가 지급. 먹튀 없는 안전놀이터에서 스포츠·카지노·슬롯을 한 번에. 가입 코드 입력 시 3만 포인트, 상담은 텔레그램으로.",
  notice: "12월 시민 정보화 교육 수강생을 모집합니다. 대상은 관내에 사는 성인이며, 신청은 12월 1일부터 시청 누리집에서 받습니다. 문의: 민원봉사과",
};
$("#cSample").onclick = async () => {
  $("#cText").value = `${EX_TEXT.ad}\n\n${EX_TEXT.notice}\n\n${location.origin}/testsite/index.html`;
  // 실제 연락처가 보이는 예시(1·3번)는 빼고 넣는다
  const pick = samples.filter((n) => /^(2|4)_/.test(n));
  for (const n of pick) {
    try {
      const blob = await (await fetch("/static/samples/" + encodeURIComponent(n))).blob();
      attached.push({ file: new File([blob], n, { type: blob.type }), thumb: URL.createObjectURL(blob) });
    } catch { /* 예시 이미지가 없는 서버 */ }
  }
  refreshComposer();
};

function renderAuto() {
  const list = records.filter((r) => r.src === "auto").slice().reverse();
  $("#aTable").innerHTML = tableHTML(list, ROUTES);
  bindRows($("#aTable"));
  const done = list.filter((r) => r.status === "done");
  const ill = done.filter((r) => r.verdict.ill).length;
  const left = list.filter((r) => r.status === "queued" || r.status === "running").length;
  $("#aSummary").innerHTML = list.length ? `<span>${list.length}건</span><span>·</span><span>불법 의심 <b style="color:var(--danger)">${ill}</b></span>${left ? `<span>·</span><span>남은 ${left}건</span>` : ""}` : "";
}
watchers.add((rec) => { if (rec.src === "auto") renderAuto(); });

// ---------- 결과 화면 ----------
function verdictHTML(rec) {
  const v = rec.verdict;
  let title, sub, score = "", scoreLab = "";
  if (rec.kind === "site") {
    title = v.ill ? `숨긴 광고 ${v.n}건 발견` : "숨긴 광고 없음";
    sub = `${v.pages ?? "-"}개 페이지를 열어 보았습니다 · 검사 시간 ${rec.result.result.meta.elapsed_sec}초`;
    score = v.n; scoreLab = "검출 건수";
  } else {
    title = v.ill ? "불법광고 의심" : "불법광고 아님";
    sub = `판정 근거: ${v.by}`;
    if (rec.kind === "image" && rec.result.final.by === "M3") {
      const f = rec.result.final;
      sub += ` · ${LAB[f.label] || f.label}${f.subtype && f.subtype !== "none" ? " · " + (SUB[f.subtype] || f.subtype) : ""}`;
      score = Number.isFinite(v.score) ? v.score.toFixed(2) : "-"; scoreLab = "불법일 확률(Claude)";
    } else { score = f3(v.score); scoreLab = `점수 · 기준 ${f3(v.thr)}`; }
  }
  return `<div class="verdict ${v.ill ? "ill" : "ok"}"><div class="v-ic">${icon(v.ill ? "alert" : "check")}</div>
    <div><div class="v-kicker">최종 판정</div><div class="v-title">${title}</div><div class="v-sub">${esc(sub)}</div></div>
    <div class="v-score"><b>${score}</b><span>${scoreLab}</span></div></div>`;
}
function barsHTML(models, finalId, zone) {
  return `<div class="bars">${models.map((m) => {
    const z = m.id === "m2" && zone ? `<div class="zone" style="left:${zone[0] * 100}%;width:${(zone[1] - zone[0]) * 100}%"></div>` : "";
    return `<div><div class="bar-h"><div class="bar-name">${MODEL[m.id].name}<small>${MODEL[m.id].code}</small>${m.id === finalId ? `<span class="final-tag">최종</span>` : ""}</div>
      <div class="bar-v"><b class="p${m.pred}">${f3(m.score)}</b> · 기준 ${f3(m.thr)} · ${m.pred ? "불법" : "정상"}</div></div>
      <div class="track"><div class="fill p${m.pred}" style="width:${Math.max(1, m.score * 100)}%"></div>${z}<div class="thr" style="left:calc(${m.thr * 100}% - 1px)"></div></div></div>`;
  }).join("")}</div>
  <div class="legend"><span><i class="lg-thr"></i>기준값(검증셋에서 미리 정함)</span>${zone ? `<span><i class="lg-zone"></i>Claude 재확인 구간 [${zone.join(", ")})</span>` : ""}</div>
  <div class="sec-note">평가셋 F1: ${models.map((m) => `${MODEL[m.id].name} ${EVAL_F1[m.id]}`).join(" · ")}${zone ? " · Claude 재확인 포함 .940" : ""}</div>`;
}

function textDetail(rec) {
  const j = rec.result;
  return `${verdictHTML(rec)}
  <div class="panel"><div class="panel-h"><h3>모델별 점수</h3><span class="panel-tools">글 모델 3종 · 같은 기준값</span></div><div class="panel-body">${barsHTML(j.models, j.final.by)}
    <div class="sec-note">최종 판정은 글 모델 셋 중 평가셋 F1 이 가장 높은 TF-IDF 분류기가 냅니다. F1 은 이미지 평가셋에서 읽어 낸 글 기준입니다.</div></div></div>
  <div class="panel"><div class="panel-h"><h3>검사한 글</h3><span class="panel-tools num">${j.text.length.toLocaleString()}자 · ${j.times.total}초</span></div><div class="panel-body">
    <div class="quote">${esc(j.text)}</div>${j.klue_truncated ? `<div class="sec-note">KLUE-RoBERTa 는 앞 128 토큰까지만 읽었습니다.</div>` : ""}</div></div>`;
}

function imageDetail(rec) {
  const j = rec.result, m3 = j.m3;
  let m3h;
  if (!m3.in_zone) m3h = `<div class="muted small">결합 모델 점수가 재확인 구간 밖이라 묻지 않았습니다. 결합 모델 판정을 그대로 씁니다.</div>`;
  else if (!m3.asked) m3h = `<div class="muted small">재확인 구간 안이지만 재확인이 꺼져 있어 결합 모델 판정을 씁니다.</div>`;
  else if (m3.answer.ok) m3h = `<div class="small">결합 모델 점수가 재확인 구간 안이라 이미지를 Claude 비전에 보냈습니다.</div>
    <div class="m3-ans"><b>${LAB[m3.answer.label] || esc(m3.answer.label)}</b> · 불법일 확률 ${(+m3.answer.illegal_prob).toFixed(2)}<br>${esc(m3.answer.evidence)}</div>`;
  else m3h = `<div class="muted small">Claude 호출 실패(${esc(m3.answer.error)}). 결합 모델 판정을 씁니다.</div>`;
  const T = j.times;
  return `${verdictHTML(rec)}
  <div class="res-grid">
    <div><div class="panel"><div class="panel-h"><h3>${esc(j.filename || rec.name)}</h3>
      <div class="seg"><button data-v="ocr" class="on" type="button">읽은 글</button><button data-v="cam" type="button">주목 영역</button><button data-v="raw" type="button">원본</button></div></div>
      <div class="panel-body"><div class="viewer"></div><div class="view-note"></div></div></div></div>
    <div>
      <div class="panel"><div class="panel-h"><h3>모델별 점수</h3><span class="panel-tools">최종 = 결합 모델${m3.asked && m3.answer?.ok ? " → Claude" : ""}</span></div><div class="panel-body">${barsHTML(j.models, j.final.by === "M3" ? null : "m2", m3.zone)}</div></div>
      <div class="panel"><div class="panel-h"><h3>Claude 재확인</h3><span class="panel-tools">${m3.asked ? (m3.answer.ok ? "실행함" : "실패") : "실행 안 함"}</span></div><div class="panel-body">${m3h}</div></div>
      <div class="panel"><div class="panel-h"><h3>이미지에서 읽은 글</h3><span class="panel-tools">OCR 글상자 ${j.boxes.length}개</span></div><div class="panel-body">
        <div class="quote">${esc(j.text || "(읽힌 글 없음)")}</div>
        <div class="meta-line"><span>OCR ${T.ocr}초</span><span>글 모델 ${T.text_models}초</span><span>결합 모델 ${T.m2}초</span>${T.m3 ? `<span>Claude ${T.m3}초</span>` : ""}<span>합계 ${T.total}초</span></div></div></div>
    </div>
  </div>`;
}
function mountImage(root, j) {
  const show = (mode) => {
    $$(".seg button", root).forEach((b) => b.classList.toggle("on", b.dataset.v === mode));
    const svg = mode === "ocr" ? j.boxes.map((b) => `<polygon points="${b.box.map((p) => p.join(",")).join(" ")}" fill="rgba(197,47,58,.10)" stroke="#c52f3a" stroke-width="2" vector-effect="non-scaling-stroke"/>`).join("") : "";
    const v = $(".viewer", root);
    v.innerHTML = `<img src="${mode === "cam" ? j.cam : j.image}" alt=""><svg preserveAspectRatio="none"></svg>`;
    const im = $("img", v);
    im.onload = () => { const s = $("svg", v); s.setAttribute("viewBox", `0 0 ${im.naturalWidth} ${im.naturalHeight}`); s.innerHTML = svg; };
    im.onclick = () => zoom(im.src);
    $(".view-note", root).textContent = mode === "cam" ? "결합 모델의 그림 쪽(CLIP)이 판정에 많이 쓴 곳일수록 붉게 표시 (Grad-CAM, 7×7 조각)" :
      mode === "ocr" ? "빨간 상자 = OCR 이 글을 읽은 자리" : `원본 ${j.size[0]}×${j.size[1]}`;
  };
  $$(".seg button", root).forEach((b) => (b.onclick = () => show(b.dataset.v)));
  show("ocr");
}

// 웹사이트 결과
const TECH = { HOMOGLYPH: "닮은꼴 글자", JAMO: "자모 분해", TRANSPARENT: "투명 글자", OFFSCREEN: "화면 밖 숨김" };
const EXTRA = { ZERO_WIDTH: "보이지 않는 글자", ENCODING: "인코딩 숨김", META_CLOAKING: "메타 태그 숨김", CSS_CONTENT: "CSS content 숨김", LINK_CLOAKING: "링크 위장" };
const WHY = {
  HOMOGLYPH: "한글·영문을 모양이 비슷한 다른 문자로 바꿔 써서 낱말 거르기를 피함",
  JAMO: "글자를 자음·모음으로 풀어 써서 낱말 거르기를 피함",
  TRANSPARENT: "글자색·투명도로 화면에서 안 보이게 함",
  OFFSCREEN: "화면 밖 위치·크기 0·display:none 등으로 숨김",
  ZERO_WIDTH: "글자 사이에 폭 0인 보이지 않는 문자를 끼워 낱말 거르기를 피함",
  ENCODING: "광고 문구를 퍼센트 인코딩·문자 참조 안에만 둠",
  META_CLOAKING: "광고 문구를 화면에 안 나오는 meta·title 에만 둠",
  CSS_CONTENT: "광고 문구를 CSS ::before·::after 에만 둠",
  LINK_CLOAKING: "정상 문구 링크의 주소를 단축·의심 도메인으로 위장",
};
const CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ";
const JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ";
const JONG = ["", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ", "ㅅ", "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ"];
function composeJamo(s) {
  const a = [...s];
  let out = "";
  for (let i = 0; i < a.length;) {
    const c = CHO.indexOf(a[i]), v = i + 1 < a.length ? JUNG.indexOf(a[i + 1]) : -1;
    if (c >= 0 && v >= 0) {
      let jj = 0, n = 2;
      const t = a[i + 2], after = a[i + 3];
      if (t && JONG.indexOf(t) > 0 && !(after && JUNG.includes(after))) { jj = JONG.indexOf(t); n = 3; }
      out += String.fromCharCode(0xac00 + (c * 21 + v) * 28 + jj);
      i += n;
    } else { out += a[i]; i++; }
  }
  return out;
}
const ZW_RE = /[­​-‍⁠﻿]/g;
function evidenceHTML(f) {
  const t = f.evidence_text || "";
  const kind = f.extra_finding || f.technique;
  let body = esc(t), extra = "";
  if (kind === "HOMOGLYPH") {
    body = [...t].map((ch, i, arr) => {
      const near = (k) => k >= 0 && k < arr.length && /[가-힣ㄱ-ㆎ]/.test(arr[k]);
      const odd = /[！-～Ͱ-ϿЀ-ӿ]/.test(ch) || (/[A-Za-z0-9]/.test(ch) && (near(i - 1) || near(i + 1)));
      return odd ? `<mark>${esc(ch)}</mark>` : esc(ch);
    }).join("");
  } else if (kind === "JAMO") {
    extra = `<span class="decoded">→ ${esc(composeJamo(t))}</span>`;
  } else if (kind === "ZERO_WIDTH") {
    body = esc(t).replace(ZW_RE, '<span class="zw">ZW</span>');
    extra = `<span class="decoded" style="color:var(--etc)">→ ${esc(t.replace(ZW_RE, ""))}</span>`;
  }
  return `<div class="ev">${body}${extra}<span class="why">${esc(WHY[kind] || "")}</span></div>`;
}
function techHTML(f) {
  const k = f.extra_finding || f.technique;
  const cls = f.extra_finding ? "ETC" : f.technique;
  const name = f.extra_finding ? EXTRA[k] || k : TECH[k] || k;
  return `<span class="tbadge t-${cls}">${esc(name)}</span><div class="tcode">${esc(k)}</div>`;
}
function siteDetail(rec) {
  const j = rec.result, fs = j.result.findings, xs = j.extra.findings, all = [...fs, ...xs];
  const cnt = {};
  fs.forEach((f) => (cnt[f.technique] = (cnt[f.technique] || 0) + 1));
  const chips = Object.entries(cnt).map(([k, n]) => `<span class="tbadge t-${k}">${TECH[k] || k} ${n}</span>`).join("");
  const shotIdx = {};
  j.shots.forEach((s) => s.selectors.forEach((sel, k) => (shotIdx[s.url + "\u0000" + sel] = k + 1)));
  const rows = all.length ? all.map((f, i) => {
    let path = f.url;
    try { const u = new URL(f.url); path = u.pathname + u.search; } catch { /* 주소가 아님 */ }
    const tag = shotIdx[f.url + "\u0000" + f.location];
    return `<tr><td class="num muted">${i + 1}</td><td>${techHTML(f)}</td><td><a href="${esc(f.url)}" target="_blank" rel="noopener">${esc(path)}</a></td>
      <td><code>${esc(f.location)}</code>${tag ? `<div class="loc-tag">아래 화면 #${tag}</div>` : ""}</td><td>${evidenceHTML(f)}</td></tr>`;
  }).join("") : `<tr><td colspan="5" class="muted">검출된 숨긴 광고가 없습니다.</td></tr>`;
  const shots = j.shots.map((s) => {
    let p = s.url;
    try { p = new URL(s.url).pathname; } catch { /* 그대로 */ }
    return `<div class="panel"><div class="panel-h"><h3>${esc(p)} · 숨긴 글 드러내기</h3><span class="panel-tools">빨간 테두리 = 도구가 찾은 위치</span></div>
      <div class="panel-body"><div class="shot"><figure><figcaption>방문자가 보는 화면</figcaption><img src="${s.before}" alt="원래 화면"></figure>
      <figure class="after"><figcaption>숨김을 푼 화면</figcaption><img src="${s.after}" alt="숨김을 푼 화면"></figure></div></div></div>`;
  }).join("");
  return `${verdictHTML(rec)}
  <div class="stats">
    <div class="stat"><span>살펴본 페이지</span><b>${rec.verdict.pages ?? "-"}</b></div>
    <div class="stat"><span>주요 4종 숨김</span><b class="${fs.length ? "red" : ""}">${fs.length}</b><div class="tchips">${chips}</div></div>
    <div class="stat"><span>추가 유형</span><b>${xs.length}</b></div>
    <div class="stat"><span>검사 시간 (상한 ${j.minutes}분)</span><b>${j.result.meta.elapsed_sec}초</b></div>
  </div>
  <div class="panel"><div class="panel-h"><h3>검출 목록</h3><div class="raw-links">
      <a href="/runs/${j.id}/result.json" target="_blank">result.json</a><a href="/runs/${j.id}/result_extra.json" target="_blank">result_extra.json</a><a href="/runs/${j.id}/report.html" target="_blank">검사기 보고서</a></div></div>
    <div class="tscroll"><table class="findings"><thead><tr><th>#</th><th>기법</th><th>페이지</th><th>위치(CSS 선택자)</th><th>숨긴 글</th></tr></thead><tbody>${rows}</tbody></table></div></div>
  ${shots}`;
}

function detailHTML(rec) {
  if (rec.status === "error") return `<div class="err-box"><b>검사하지 못했습니다.</b><br>${esc(rec.error)}</div>`;
  if (rec.status !== "done") return progressHTML(rec);
  return rec.kind === "text" ? textDetail(rec) : rec.kind === "image" ? imageDetail(rec) : siteDetail(rec);
}
function mountDetail(root, rec) {
  root.innerHTML = `<div class="result">${detailHTML(rec)}</div>`;
  if (rec.status === "done" && rec.kind === "image") mountImage(root, rec.result);
  $$(".shot img", root).forEach((im) => (im.onclick = () => zoom(im.src)));
}

// 진행 표시
const STEPS = {
  text: ["글 모델 3종", "최종 판정"],
  image: ["이미지 속 글 읽기", "글 모델", "글+그림 결합", "애매하면 Claude"],
  site: ["페이지 열기·판정", "숨긴 글 드러내기", "결과 정리"],
};
function activeStep(rec) {
  if (rec.status === "queued") return -1;
  const s = (performance.now() - rec.t0) / 1000;
  if (rec.kind === "image") return s < 1.5 ? 0 : s < 2.2 ? 1 : s < 3 ? 2 : rec.useM3 ? 3 : 2;
  if (rec.kind === "site") return rec.progress && rec.progress.phase.startsWith("숨긴") ? 1 : 0;
  return 0;
}
function stepperHTML(rec) {
  const a = activeStep(rec);
  return `<div class="stepper">${STEPS[rec.kind].map((t, i) => `<div class="st ${i < a ? "done" : i === a ? "active" : ""}"><i>${i + 1}</i><span>${t}</span></div>`).join("")}</div>`;
}
function progressHTML(rec) {
  const line = rec.status === "queued" ? "앞의 검사가 끝나면 시작합니다" :
    rec.kind === "site" ? (rec.progress ? rec.progress.phase + " 중" : "검사기를 띄우는 중") : !status.image_ready ? "모델을 불러오는 중" : "판정 중";
  return `<div class="panel progress">${stepperHTML(rec)}
    <div class="runline"><span class="spinner"></span><span class="js-line">${esc(line)}</span><span class="timer js-timer num">0.0초</span></div>
    ${rec.kind === "site" ? `<pre class="log js-log">${esc(rec.progress ? rec.progress.log.join("\n") : "브라우저로 페이지를 여는 중...")}</pre>` : ""}</div>`;
}
// 진행 중인 화면의 시간·단계만 가볍게 고친다
setInterval(() => {
  for (const [el, rec] of mounted) {
    if (rec.status !== "running") continue;
    const t = $(".js-timer", el);
    if (t) t.textContent = ((performance.now() - rec.t0) / 1000).toFixed(1) + "초";
    const st = $(".stepper", el);
    if (st) st.outerHTML = stepperHTML(rec);
  }
}, 150);

// 화면 하나에 기록 하나를 붙여 두고, 기록이 바뀌면 다시 그린다
const mounted = new Map();
function attachTo(el, rec) {
  mounted.set(el, rec);
  mountDetail(el, rec);
}
watchers.add((rec) => {
  for (const [el, r] of mounted) {
    if (r !== rec) continue;
    if (rec.status === "running" && rec.kind === "site" && $(".js-log", el)) {
      // 로그만 바뀌면 통째로 다시 그리지 않는다(스크롤 유지)
      const lg = $(".js-log", el);
      lg.textContent = rec.progress.log.join("\n") || "브라우저로 페이지를 여는 중...";
      lg.scrollTop = lg.scrollHeight;
      $(".js-line", el).textContent = rec.progress.phase + " 중";
    } else mountDetail(el, rec);
  }
});

// ---------- 텍스트 ----------
const tText = $("#tText");
const tCount = () => { $("#tCount").textContent = `${tText.value.length.toLocaleString()} / 5,000자`; $("#tRun").disabled = !tText.value.trim(); };
tText.addEventListener("input", tCount);
tText.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("#tRun").click(); } });
$$("[data-ex]").forEach((b) => (b.onclick = () => { tText.value = EX_TEXT[b.dataset.ex]; tCount(); tText.focus(); }));
$("#tRun").onclick = async () => {
  const text = tText.value.trim();
  if (!text) return;
  $("#tRun").disabled = true;
  const rec = enqueue("text", { text, src: "text" });
  attachTo($("#tOut"), rec);
  await rec.done;
  tCount();
};

// ---------- 이미지 ----------
let samples = [], samplesLoaded = false;
async function loadSamples() {
  if (samplesLoaded) return;
  samplesLoaded = true;
  try { samples = await api("/api/samples"); } catch { samples = []; }
  $("#samples").innerHTML = samples.length ? `<div class="samples-h">예시 이미지 (검증셋)</div>` + samples.map((n) =>
    `<button class="sample" data-n="${esc(n)}" type="button"><img src="/static/samples/${encodeURIComponent(n)}" alt=""><span>${esc(n.replace(/\.[^.]+$/, "").replace(/_/g, " "))}</span></button>`).join("") : "";
  $$("#samples .sample").forEach((b) => (b.onclick = async () => {
    const blob = await (await fetch("/static/samples/" + encodeURIComponent(b.dataset.n))).blob();
    runImage(new File([blob], b.dataset.n, { type: blob.type }));
  }));
}
function runImage(file) {
  if (!file.type.startsWith("image/")) return toast("이미지 파일만 넣을 수 있습니다");
  const rec = enqueue("image", { file, name: file.name, thumb: URL.createObjectURL(file), useM3: useM3(), src: "image" });
  attachTo($("#iOut"), rec);
  $("#iOut").scrollIntoView({ behavior: "smooth", block: "start" });
}
const iDrop = $("#iDrop");
iDrop.addEventListener("dragover", (e) => { e.preventDefault(); iDrop.classList.add("over"); });
iDrop.addEventListener("dragleave", () => iDrop.classList.remove("over"));
iDrop.addEventListener("drop", (e) => { e.preventDefault(); iDrop.classList.remove("over"); if (e.dataTransfer.files[0]) runImage(e.dataTransfer.files[0]); });
$("#iFile").onchange = (e) => { if (e.target.files[0]) runImage(e.target.files[0]); e.target.value = ""; };

// ---------- 웹사이트 ----------
$("#sDemo").onclick = (e) => { e.preventDefault(); $("#sUrl").value = location.origin + "/testsite/index.html"; $("#sUrl").focus(); };
$("#sUrl").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#sRun").click(); });
$("#sRun").onclick = async () => {
  let url = $("#sUrl").value.trim();
  if (!url) return;
  if (/^www\./i.test(url)) url = "https://" + url;
  if (!/^https?:\/\//i.test(url)) return toast("http:// 또는 https:// 로 시작하는 주소를 넣어 주세요");
  $("#sRun").disabled = true;
  const rec = enqueue("site", { url, minutes: minutes(), src: "site" });
  attachTo($("#sOut"), rec);
  await rec.done;
  $("#sRun").disabled = false;
};

// ---------- 기록 ----------
function renderHistory() {
  $("#hTable").innerHTML = tableHTML(records.slice().reverse(), `<div class="empty"><div class="empty-h">기록이 없습니다</div><div class="muted small">통합 분석이나 텍스트·이미지·웹사이트 화면에서 검사하면 여기에 쌓입니다.</div></div>`);
  bindRows($("#hTable"));
}
watchers.add(() => { if ($("#v-history").classList.contains("on")) renderHistory(); });

function summary(rec) {
  const base = { 번호: rec.id, 시각: rec.created.toLocaleString("ko-KR"), 유형: KIND[rec.kind].name,
    대상: rec.kind === "image" ? rec.name : rec.kind === "site" ? rec.url : rec.text, 상태: { queued: "대기", running: "진행 중", done: "완료", error: "오류" }[rec.status] };
  if (rec.status === "done") {
    const v = rec.verdict;
    base.판정 = rec.kind === "site" ? (v.ill ? `숨긴 광고 ${v.n}건` : "검출 없음") : v.ill ? "불법광고 의심" : "정상";
    base.근거 = v.why;
  } else if (rec.status === "error") base.근거 = rec.error;
  base["소요(초)"] = rec.elapsed ? +rec.elapsed.toFixed(1) : "";
  return base;
}
function detailJSON(rec) {
  const out = summary(rec);
  if (rec.status !== "done") return out;
  const j = rec.result;
  if (rec.kind === "site") out.검출 = [...j.result.findings, ...j.extra.findings];
  else {
    out.모델 = j.models.map((m) => ({ 모델: MODEL[m.id].name, 코드: m.id, 점수: m.score, 기준: m.thr, 판정: m.pred ? "불법" : "정상" }));
    out.최종 = j.final;
    out.글 = j.text;
    if (rec.kind === "image") out.claude_재확인 = j.m3;
  }
  return out;
}
function save(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const stamp = () => new Date().toISOString().slice(0, 16).replace(/[-:T]/g, "");
$("#hCsv").onclick = () => {
  if (!records.length) return toast("내보낼 기록이 없습니다");
  const rows = records.map(summary);
  const cols = ["번호", "시각", "유형", "대상", "상태", "판정", "근거", "소요(초)"];
  const cell = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  save(`chajaping_${stamp()}.csv`, "﻿" + [cols.join(","), ...rows.map((r) => cols.map((c) => cell(r[c])).join(","))].join("\r\n"), "text/csv");
};
$("#hJson").onclick = () => {
  if (!records.length) return toast("내보낼 기록이 없습니다");
  save(`chajaping_${stamp()}.json`, JSON.stringify(records.map(detailJSON), null, 2), "application/json");
};

// ---------- 상세 서랍 ----------
let drawerRec = null;
function openDrawer(rec) {
  if (!rec) return;
  drawerRec = rec;
  const name = rec.kind === "image" ? rec.name : rec.kind === "site" ? rec.url : rec.text.replace(/\s+/g, " ").slice(0, 60);
  $("#dTitle").innerHTML = `<span class="rid">#${rec.id}</span>${kindTag(rec.kind)}<span class="dt">${esc(name)}</span>`;
  attachTo($("#dBody"), rec);
  $("#drawer").classList.remove("hidden");
  $("#dBody").scrollTop = 0;
}
function closeDrawer() { $("#drawer").classList.add("hidden"); mounted.delete($("#dBody")); drawerRec = null; }
$$("[data-close]").forEach((b) => (b.onclick = closeDrawer));
$("#dJson").onclick = () => drawerRec && save(`chajaping_${drawerRec.id}.json`, JSON.stringify(detailJSON(drawerRec), null, 2), "application/json");
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { if (!$("#zoom").classList.contains("hidden")) $("#zoom").classList.add("hidden"); else if (drawerRec) closeDrawer(); } });

function zoom(src) { $("#zoom img").src = src; $("#zoom").classList.remove("hidden"); }
$("#zoom").onclick = () => $("#zoom").classList.add("hidden");

renderAuto();
tCount();
poll();
