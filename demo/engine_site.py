"""사이트 검사 엔진 (시연용). 공모전 제출 실행 파일(AdDetector.exe)을 그대로 돌리고,
끝나면 검출된 쪽을 Edge 로 열어 숨긴 글을 드러낸 화면(전/후)을 찍는다. 탐지 판정은 exe 결과 그대로다."""
import json
import subprocess
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXE = HERE / "models" / "AdDetector" / "AdDetector.exe"  # 배포 묶음
if not EXE.exists():
    EXE = Path(r"C:\Users\user\contest-illegal-ad\공모전_최종제출_20261023\개발산출물_찾아핑_광철이\1_구동파일\AdDetector_API\AdDetector.exe")
RUNS = HERE / "runs"

REVEAL_JS = r"""(sels) => {
  const hits = [];
  for (const [k, s] of sels.entries()) {
    let el = null;
    try { el = document.querySelector(s); } catch (e) {}
    if (!el) { hits.push(false); continue; }
    for (let a = el; a && a !== document.body; a = a.parentElement) {
      const cs = getComputedStyle(a);
      if (cs.display === 'none') a.style.setProperty('display', 'block', 'important');
      if (cs.visibility === 'hidden') a.style.setProperty('visibility', 'visible', 'important');
      if (parseFloat(cs.opacity) < 1) a.style.setProperty('opacity', '1', 'important');
      if (cs.position === 'absolute' || cs.position === 'fixed') {
        a.style.setProperty('position', 'static', 'important');
      }
      if (cs.overflow === 'hidden' && (a.clientHeight < 2 || a.clientWidth < 2)) {
        a.style.setProperty('overflow', 'visible', 'important');
        a.style.setProperty('height', 'auto', 'important');
        a.style.setProperty('width', 'auto', 'important');
      }
      a.style.setProperty('clip', 'auto', 'important');
      a.style.setProperty('clip-path', 'none', 'important');
      a.style.setProperty('transform', 'none', 'important');
      a.style.setProperty('text-indent', '0', 'important');
    }
    el.style.setProperty('color', '#d00000', 'important');
    el.style.setProperty('background', '#fff59d', 'important');
    el.style.setProperty('font-size', '16px', 'important');
    el.style.setProperty('line-height', '1.5', 'important');
    el.style.setProperty('outline', '3px solid #d00000', 'important');
    el.style.setProperty('outline-offset', '2px', 'important');
    el.style.setProperty('height', 'auto', 'important');
    el.style.setProperty('width', 'auto', 'important');
    const tag = document.createElement('span');
    tag.textContent = '#' + (k + 1);
    tag.style.cssText = 'background:#d00000;color:#fff;font:bold 12px sans-serif;padding:1px 5px;margin-right:6px;border-radius:3px';
    el.insertBefore(tag, el.firstChild);
    hits.push(true);
  }
  return hits;
}"""


class SiteJobs:
    def __init__(self):
        self.jobs = {}
        RUNS.mkdir(exist_ok=True)

    def start(self, url, minutes=5.0, max_pages=300, screenshots=True):
        jid = time.strftime("%m%d_%H%M%S_") + uuid.uuid4().hex[:4]
        out = RUNS / jid
        out.mkdir(parents=True)
        job = {"id": jid, "url": url, "status": "running", "phase": "크롤링·판정", "log": [], "t0": time.time(),
               "elapsed": 0, "result": None, "extra": None, "shots": [], "minutes": minutes}
        self.jobs[jid] = job
        threading.Thread(target=self._run, args=(job, out, minutes, max_pages, screenshots), daemon=True).start()
        return jid

    def _run(self, job, out, minutes, max_pages, screenshots):
        cmd = [str(EXE), job["url"], "--no-api", "--no-open", "--minutes", str(minutes),
               "--max-pages", str(max_pages), "--out", str(out)]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(EXE.parent),
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for raw in p.stdout:
                line = raw.decode("cp949", errors="replace").rstrip()
                if line:
                    job["log"].append(line)
            p.wait()
            job["scan_sec"] = round(time.time() - job["t0"], 1)
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            ext = out / "result_extra.json"
            job["result"] = res
            job["extra"] = json.loads(ext.read_text(encoding="utf-8")) if ext.exists() else {"findings": []}
            dbg = out / "debug.json"
            if dbg.exists():
                try:
                    d = json.loads(dbg.read_text(encoding="utf-8"))
                    job["pages"] = len(d.get("pages", [])) if isinstance(d, dict) else None
                except Exception:
                    pass
            if screenshots and (res["findings"] or job["extra"]["findings"]):
                job["phase"] = "숨긴 글 드러내기 화면 찍는 중"
                self._shots(job, out)
            job["status"] = "done"
        except Exception as e:
            job["status"] = "error"
            job["log"].append(f"[데모 오류] {type(e).__name__}: {e}")
        job["elapsed"] = round(time.time() - job["t0"], 1)

    def _shots(self, job, out):
        from playwright.sync_api import sync_playwright
        allf = job["result"]["findings"] + job["extra"]["findings"]
        by_url = {}
        for f in allf:
            loc = f["location"]
            if ">>>" in loc:
                continue
            lst = by_url.setdefault(f["url"], [])
            if loc not in lst:
                lst.append(loc)
        with sync_playwright() as pw:
            br = pw.chromium.launch(channel="msedge", headless=True)
            pg = br.new_page(viewport={"width": 1100, "height": 800})
            for k, (u, sels) in enumerate(by_url.items()):
                try:
                    pg.goto(u, wait_until="load", timeout=30000)
                    pg.wait_for_timeout(500)
                    before = f"shot_{k}_before.png"
                    pg.screenshot(path=str(out / before), full_page=True)
                    hits = pg.evaluate(REVEAL_JS, sels)
                    pg.wait_for_timeout(200)
                    after = f"shot_{k}_after.png"
                    pg.screenshot(path=str(out / after), full_page=True)
                    job["shots"].append({"url": u, "selectors": sels, "found": hits,
                                         "before": f"/runs/{job['id']}/{before}", "after": f"/runs/{job['id']}/{after}"})
                except Exception as e:
                    job["log"].append(f"[화면 찍기 실패] {u}: {type(e).__name__}")
            br.close()

    def get(self, jid):
        j = self.jobs.get(jid)
        if j and j["status"] == "running":
            j["elapsed"] = round(time.time() - j["t0"], 1)
        return j
