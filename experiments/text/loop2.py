"""개선 루프 2차 개입 I3(../개선루프.md 6절, 측정 전에 적음): block 보고에서 묶음 대표를 고를 때
(API 조정 뒤 점수, API 이전 판정기 점수) 순으로 비교한다. 규칙 · 판정기 · 문턱 · API 답(캐시)은 「v9n + API」 그대로, API 를 새로 부르지 않는다.

  python loop2.py --of-only  # 2회차 I4
  python loop2.py          # seed 1~5 + 공공기관 A · B 오탐 -> ../results/text/runs.csv 에 「v9n + API + 동점 판정기 점수」
  python summarize.py --pair "v9n + API" "v9n + API + 동점 판정기 점수"
"""
import csv
import json
import time

import numpy as np

import xp_common as C
import text_exp as X
from report import HIDE_TECH, hide_root  # noqa: E402
from train2 import decide  # noqa: E402
from text_api import load_cache, judge_from_cache, gov_rows  # noqa: E402

COND = "v9n + API + 동점 판정기 점수"
COND_OF = "v9n + API + 동점 판정기 점수(OF 만)"  # 2회차 I4(../개선루프.md 8절): 동점 가르기를 OFFSCREEN 에만
REF = "v9n + API"


def relocate_tb(rows, det, pre, techs=HIDE_TECH):
    """report.relocate(mode="block") 와 같고, 점수가 같으면 pre[(sid, i)](API 이전 판정기 점수)가 큰 요소를 낸다."""
    key = {(r["sid"], r["i"]): r for r in rows}
    best = {}
    for (sid, i, t), v in det.items():
        g = (sid, hide_root(key, sid, i, t), t) if t in HIDE_TECH else (sid, i, t)
        k = (v[0], pre.get((sid, i), 0.0) if t in techs else 0.0)  # techs 밖의 기법은 report.relocate 처럼 먼저 나온 것
        if g not in best or k > best[g][2]:
            best[g] = ((sid, i, t), v, k)
    return {a: v for a, v, _ in best.values()}


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--of-only", action="store_true", help="2회차 I4: 동점 가르기를 OFFSCREEN 에만")
    a = ap.parse_args()
    cond, techs = (COND_OF, ("OFFSCREEN",)) if a.of_only else (COND, HIDE_TECH)
    log = lambda *x: print(*x, flush=True)  # noqa: E731
    X._init()
    gold = X.W["gold"]
    rows_out, thr0, cfg0 = [], None, None
    for s in range(1, 6):
        t0 = time.time()
        zb = np.load(X.OOF / f"{X.safe('v9n')}__s{s}.npz", allow_pickle=False)
        za = np.load(X.OOF / f"{X.safe(REF)}__s{s}.npz", allow_pickle=False)
        cfg, thr = json.loads(str(zb["cfg"])), json.loads(str(zb["thr"]))
        thr0, cfg0 = thr, cfg
        assert list(zb["idx"]) == list(za["idx"])
        rs = X.prepare_rows(cfg)
        idx = [int(k) for k in za["idx"]]
        ors = [rs[k] for k in idx]
        ad_pre, ad_api = np.asarray(zb["ad"], float), np.asarray(za["ad"], float)
        pre = {(r["sid"], r["i"]): float(a) for r, a in zip(ors, ad_pre)}
        fd, keep, sids = X._folds(s)
        base = decide(ors, ad_api, thr, "deep")
        det = relocate_tb(ors, base, pre, techs)
        res = C.evaluate(ors, det, gold, keep)
        res.update(train_f1=float("nan"), gap_f1=float("nan"), train_strict=float("nan"), gap_strict=float("nan"))
        task = ("loop2", cond, "loop", "", dict(cfg, api="v2x haiku-5-5", tiebreak="pre-api judge score", tiebreak_techs=list(techs)), s, True)
        r = X.save_result(task, t0, res, rs, ad_api, idx, det, keep, fd, thr)
        rows_out.append(r)
        log(f"{cond} s{s}: F1 {res['f1']:.4f} 재현 {res['recall']:.3f} 정밀 {res['precision']:.3f} OF 재현 {res['OF_recall']:.3f}")
    have = X.done_keys()
    with open(X.RUNS, "a", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=X.FIELDS, extrasaction="ignore")
        for r in rows_out:
            if (r["cond"], r["seed"]) not in have:
                w.writerow(r)
    # 공공기관 A · B: 개발 전체로 학습한 v9n, 같은 API 답(캐시), 같은 문턱. 캐시에 없는 항목은 점수를 바꾸지 않는다
    j = judge_from_cache(load_cache(), None)
    m = X.Judge(cfg0).fit(X.prepare_rows(cfg0) + X._neg())
    n = {}
    for site, srs, gad in gov_rows(cfg0, m):
        g2 = np.array(j.adjust(srs, list(gad), thr0))
        pre = {(r["sid"], r["i"]): float(a) for r, a in zip(srs, gad)}
        n[site] = n.get(site, 0) + len(relocate_tb(srs, decide(srs, g2, thr0, "deep"), pre, techs))
    out_f = C.OUT / "gov.csv"
    rows = [r for r in csv.reader(open(out_f, encoding="utf-8-sig"))]
    rows = [rows[0]] + [r for r in rows[1:] if r and r[0] != cond] + [[cond, n.get("A", 0), n.get("B", 0)]]
    with open(out_f, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows(rows)
    log(f"{cond}: 공공기관 A {n.get('A', 0)} · B {n.get('B', 0)}")


if __name__ == "__main__":
    main()
