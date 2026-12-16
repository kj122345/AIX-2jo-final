"""텍스트: v9n 에 API 2차 판정(제출 설정 v2x: Judge2, claude-haiku-5-5, wide=True, 재질문 없음)을 얹은 판을
v9n(API 없음)과 같은 fold seed 1~5 의 OOF 에서 짝지어 잰다.

차례는 제출판 scan4 와 같다: 판정기 점수 -> 조합형 자모 문턱(conj_boost) -> API 조정(judge.adjust) -> decide(deep) -> relocate(block).
v9n 의 OOF(../results/text/oof/v9n__s*.npz)에 저장한 점수가 conj_boost 뒤 점수라 그대로 API 조정에 넣는다.

  python text_api.py --dry-run          # 물을 글 수 · 예상 비용만(API 안 부름)
  python text_api.py --limit 30         # 30개만 물어 키 · 비용 확인
  python text_api.py                    # seed 1~5 전부 + 공공기관 A · B 오탐
결과: ../results/text/runs.csv 에 「v9n + API」 줄, 답 캐시 ../results/text/api_cache.jsonl(같은 글 · 방식은 한 번만 묻는다)
키: 환경변수 ANTHROPIC_API_KEY, 없으면 ~/aix_api_key.txt 첫 줄. 키는 출력 · 결과 파일에 남기지 않는다.
"""
import argparse
import csv
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import xp_common as C
import text_exp as X
import admodel5  # noqa: E402
import llm_judge  # noqa: E402
import rules4  # noqa: E402
from llm_judge import Judge2, LO, BAND, _ext_link  # noqa: E402
from textfeat import restore  # noqa: E402
from train2 import decide  # noqa: E402
from report import relocate  # noqa: E402

COND = "v9n + API"
CACHE = C.OUT / "api_cache.jsonl"
PRICE = {"input": 0.10, "output": 0.50}  # claude-haiku-5-5, 1M 토큰당 달러(프롬프트 100K 이하)
llm_judge.MAX_ITEMS = 10 ** 9  # 검사 하나의 상한(800개 · 8분)은 실제 사이트용. 개발 데이터 전체를 묻는다
llm_judge.BUDGET_SEC = 10 ** 9


def api_key():
    k = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not k:
        p = Path.home() / "aix_api_key.txt"  # 「api_key=값」 꼴 한 줄. 값만 쓴다
        for line in (p.read_text(encoding="utf-8-sig").splitlines() if p.exists() else []):
            line = line.strip()
            if line and not line.startswith("#"):
                k = line.split("=", 1)[1].strip().strip('"').strip("'") if "=" in line else line
                break
    return k


def items_of(rows, ad, thr, wide=True):
    """Judge2.adjust 가 묻는 것과 같은 항목(키 · 글 · 방식 · 링크)."""
    out = []
    for k, r in enumerate(rows):
        ts = list(r.get("rt") or {})
        if ts and (LO <= ad[k] < max(thr[t] for t in ts) + BAND or (wide and ad[k] < LO and _ext_link(r))):
            how = "; ".join(f"{t}: {', '.join(w[:3])}" for t, w in (r.get("rt") or {}).items())[:200]
            text = restore(r["text"]).strip()
            if text:
                out.append({"key": text + "\x00" + how, "text": text, "how": how, "link": (r.get("href") or "")[:120]})
    return out


def load_cache():
    c = {}
    if CACHE.exists():
        for line in CACHE.read_text(encoding="utf-8").splitlines():
            j = json.loads(line)
            c[j["key"]] = (j["ad"], j["sure"])
    return c


def ask_all(items, key, workers, log):
    """캐시에 없는 항목만 묻는다. 묶음(30개) 단위로 작업자마다 Judge2 를 따로 두고, 답은 받는 즉시 캐시 파일에 붙인다."""
    cache = load_cache()
    todo = list({it["key"]: it for it in items if it["key"] not in cache}.values())
    if not todo:
        return cache, {"calls": 0, "usage": {"input_tokens": 0, "output_tokens": 0}, "missing": 0, "dead": None}
    chunks = [todo[i:i + 300] for i in range(0, len(todo), 300)]
    stats = {"calls": 0, "usage": {"input_tokens": 0, "output_tokens": 0}, "missing": 0, "dead": None, "truncated": 0}
    t0 = time.time()
    done = [0]

    def run(chunk):
        j = Judge2(key=key, log=log, model="claude-haiku-5-5", wide=True, recheck=False)
        j.verdicts2(chunk)
        with open(CACHE, "a", encoding="utf-8") as f:
            for k, (a, s) in j.cache.items():
                f.write(json.dumps({"key": k, "ad": a, "sure": s}, ensure_ascii=False) + "\n")
        return j

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for j in ex.map(run, chunks):
            stats["calls"] += j.calls
            stats["missing"] += j.missing
            stats["truncated"] += j.truncated
            for k in stats["usage"]:
                stats["usage"][k] += j.usage[k]
            stats["dead"] = stats["dead"] or j.dead
            done[0] += 1
            u = stats["usage"]
            usd = (u["input_tokens"] * PRICE["input"] + u["output_tokens"] * PRICE["output"]) / 1e6
            log(f"  묶음 {done[0]}/{len(chunks)}: 호출 {stats['calls']}, 못 받은 답 {stats['missing']}, ${usd:.3f}, {time.time() - t0:.0f}초")
    return load_cache(), stats


def judge_from_cache(cache, key):
    j = Judge2(key=key or "cached", log=lambda *a: None, model="claude-haiku-5-5", wide=True, recheck=False)
    j.cache = dict(cache)
    j.dead = None
    j._ask2 = lambda items: {}  # 캐시에 없는 항목(묻다가 못 받은 답)은 제출판의 실패 처리처럼 점수를 바꾸지 않는다
    return j


def seed_rows(seed):
    z = np.load(X.OOF / f"{X.safe('v9n')}__s{seed}.npz", allow_pickle=False)
    cfg, thr = json.loads(str(z["cfg"])), json.loads(str(z["thr"]))
    rs = X.prepare_rows(cfg)
    idx = [int(k) for k in z["idx"]]
    return rs, idx, [rs[k] for k in idx], np.asarray(z["ad"], dtype=float), thr, cfg


def gov_rows(cfg, m):
    out = []
    for pre in ("A_", "B_"):
        for p in sorted((C.M2 / "sites").glob(pre + "*")):
            rules4.OPTS["hg2"], rules4.OPTS["numform"] = cfg["hg2"], cfg["numform"]
            srs = admodel5.load_site(p)
            rules4.OPTS["hg2"], rules4.OPTS["numform"] = False, False
            srs = X.prepare_rows(cfg, srs, [r["rt"] for r in srs])
            ad = np.array(rules4.conj_boost(srs, m.score(srs), 0.4))
            out.append((pre[0], srs, ad))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-gov", action="store_true")
    a = ap.parse_args()
    log = lambda *x: print(*x, flush=True)  # noqa: E731
    X._init()
    gold = X.W["gold"]
    per_seed, all_items = {}, {}
    for s in a.seeds:
        rs, idx, ors, ad, thr, cfg = seed_rows(s)
        its = items_of(ors, ad, thr)
        per_seed[s] = (rs, idx, ors, ad, thr, cfg)
        for it in its:
            all_items[it["key"]] = it
        log(f"seed {s}: 묻는 후보 {len(its)}(같은 글 · 방식 합치면 {len({i['key'] for i in its})})")
    gov = []
    if not a.no_gov:
        cfg = per_seed[a.seeds[0]][5]
        m = X.Judge(cfg).fit(X.prepare_rows(cfg) + X._neg())
        gov = gov_rows(cfg, m)
        thr = per_seed[a.seeds[0]][4]
        for site, srs, gad in gov:
            for it in items_of(srs, gad, thr):
                all_items[it["key"]] = it
    cache = load_cache()
    todo = [it for k, it in all_items.items() if k not in cache]
    est_in, est_out = 375 * len(todo), 184 * len(todo)  # 글 하나당 토큰: 진행보고서 실측 두 번 중 큰 값
    log(f"seed {a.seeds} + 공공기관: 묻는 글 전체 {len(all_items)}, 캐시에 있음 {len(all_items) - len(todo)}, 새로 물을 것 {len(todo)}")
    log(f"예상 비용(글당 입력 375 · 출력 184 토큰): ${(est_in * PRICE['input'] + est_out * PRICE['output']) / 1e6:.2f}")
    if a.dry_run:
        return
    key = api_key()
    if not key:
        sys.exit("API 키가 없다(ANTHROPIC_API_KEY 또는 ~/aix_api_key.txt)")
    if a.limit:
        cache, st = ask_all(todo[:a.limit], key, 1, log)
        u = st["usage"]
        n = a.limit
        log(f"시험 {n}개: 호출 {st['calls']}, 입력 {u['input_tokens']} · 출력 {u['output_tokens']} 토큰, 못 받은 답 {st['missing']}, 실패 {st['dead']}")
        if n:
            log(f"글당 입력 {u['input_tokens'] / n:.0f} · 출력 {u['output_tokens'] / n:.0f} 토큰 -> 남은 {len(todo) - n}개 예상 "
                f"${((u['input_tokens'] * PRICE['input'] + u['output_tokens'] * PRICE['output']) / n * (len(todo) - n)) / 1e6:.2f}")
        return
    cache, st = ask_all(todo, key, a.workers, log)
    log(f"API: {st}")
    j = judge_from_cache(cache, key)
    rows_out = []
    for s in a.seeds:
        t0 = time.time()
        rs, idx, ors, ad, thr, cfg = per_seed[s]
        fd, keep, sids = X._folds(s)
        n_un = j.unsure
        ad2 = np.array(j.adjust(ors, list(ad), thr))
        det = relocate(ors, decide(ors, ad2, thr, "deep"), "block")
        res = C.evaluate(ors, det, gold, keep)
        res.update(train_f1=float("nan"), gap_f1=float("nan"), train_strict=float("nan"), gap_strict=float("nan"))
        changed = int((np.abs(ad2 - ad) > 1e-12).sum())
        task = ("api", COND, "api", "", dict(cfg, api="v2x haiku-5-5"), s, True)
        r = X.save_result(task, t0, res, rs, ad2, idx, det, keep, fd, thr)
        r["tuned"] = json.dumps({"점수 바꾼 후보": changed, "확신 없음": j.unsure - n_un}, ensure_ascii=False)
        rows_out.append(r)
        log(f"{COND} s{s}: F1 {res['f1']:.4f} (재현 {res['recall']:.3f} 정밀 {res['precision']:.3f}) 엄격 {res['strict']:.4f} · 점수 바꾼 후보 {changed}")
    X.migrate()
    have = X.done_keys()
    new = not X.RUNS.exists()
    with open(X.RUNS, "a", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=X.FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        for r in rows_out:
            if (r["cond"], r["seed"]) not in have:
                w.writerow(r)
    if gov:
        n = {}
        for site, srs, gad in gov:
            g2 = j.adjust(srs, list(gad), per_seed[a.seeds[0]][4])
            n[site] = n.get(site, 0) + len(relocate(srs, decide(srs, np.array(g2), per_seed[a.seeds[0]][4], "deep"), "block"))
        out_f = C.OUT / "gov.csv"
        rows = [r for r in csv.reader(open(out_f, encoding="utf-8-sig"))] if out_f.exists() else [["cond", "gov_A_fp", "gov_B_fp"]]
        rows = [rows[0]] + [r for r in rows[1:] if r and r[0] != COND] + [[COND, n.get("A", 0), n.get("B", 0)]]
        with open(out_f, "w", encoding="utf-8-sig", newline="") as fh:
            csv.writer(fh).writerows(rows)
        log(f"{COND}: 공공기관 A {n.get('A', 0)} · B {n.get('B', 0)}")


if __name__ == "__main__":
    main()
