"""개선 루프 슬라이스 분석(../개선루프.md). 저장된 OOF 로 슬라이스별 재현과 놓친 이유를 seed 마다 세고, 기준 대비 짝 차이를 낸다.

  python loop_slices.py                              # 기준 v9n 대 LOOP_CONDS 전부
  python loop_slices.py --ref v9n --conds "v9n + 규칙 신호"
결과: ../results/text/loop_slices.md
슬라이스: 갈래 낱말 없음(주) · 갈래 낱말 · 연락 단서 둘 다 없음(보조) · 갈래 낱말 있음(나머지)
"""
import argparse
import csv
import json
from collections import defaultdict

import numpy as np

import xp_common as C
import text_exp as X
from adlex2 import cats as lex_cats  # noqa: E402
from train2 import URL_RE, HANDLE_RE, PHONE_RE  # noqa: E402

SLICES = ["갈래 낱말 없음", "갈래 낱말 · 연락 단서 둘 다 없음", "갈래 낱말 있음", "전체"]


def slice_of(txt):
    out = ["전체"]
    if lex_cats(txt) != ["갈래 없음"]:  # 낱말이 없으면 빈 목록이 아니라 ["갈래 없음"] 을 돌려준다
        out.append("갈래 낱말 있음")
    else:
        out.append("갈래 낱말 없음")
        if not (URL_RE.search(txt) or HANDLE_RE.search(txt) or PHONE_RE.search(txt)):
            out.append("갈래 낱말 · 연락 단서 둘 다 없음")
    return out


def measure(cond):
    """-> seed -> 슬라이스 -> dict(n, hit, miss_ad(광고 문구 놓침), ad_med(정답 요소 광고 점수 중앙값))"""
    rows, gold = X.W["rows"], X.W["gold"]
    out = {}
    for f in sorted(X.OOF.glob(f"{X.safe(cond)}__s*.npz")):
        seed = int(f.stem.rsplit("__s", 1)[1])
        z = np.load(f, allow_pickle=False)
        cfg, thr = json.loads(str(z["cfg"])), json.loads(str(z["thr"]))
        keep = set(z["keep"].astype(str))
        rs = X.prepare_rows(cfg)
        cand = {(r["sid"], r["i"]): r for r in rs}
        ad = {(rs[k]["sid"], rs[k]["i"]): float(v) for k, v in zip(z["idx"], z["ad"])}
        D = {(s, i, t) for s, i, t, _ in (json.loads(x) for x in z["det"]) if s in keep}
        st = defaultdict(lambda: {"n": 0, "hit": 0, "miss_ad": 0, "ads": []})
        for s in keep:
            for i, t in gold[s]:
                r = cand.get((s, i))
                txt = r["text"] if r else ""
                hit = (s, i, t) in D
                rule_on = r is not None and t in (r.get("rt") or {})
                other_tech = any((s, i, t2) in D for t2 in C.TECHS if t2 != t)
                other_elem = any(x[0] == s and x[2] == t for x in D)
                miss_ad = (not hit) and rule_on and not other_tech and not other_elem and ad.get((s, i), 0.0) < float(thr[t])
                for k in slice_of(txt):
                    d = st[k]
                    d["n"] += 1
                    d["hit"] += int(hit)
                    d["miss_ad"] += int(miss_ad)
                    d["ads"].append(ad.get((s, i), 0.0))
        out[seed] = {k: dict(n=v["n"], hit=v["hit"], miss_ad=v["miss_ad"], ad_med=float(np.median(v["ads"]))) for k, v in st.items()}
    return out


def f1_by_seed(cond):
    return {int(r["seed"]): float(r["f1"]) for r in csv.DictReader(open(X.RUNS, encoding="utf-8-sig")) if r["cond"] == cond}


def fmt(xs, d=3):
    m, h = C.mean_ci(xs)
    return f"{m:.{d}f}" if h != h else f"{m:.{d}f} ± {h:.{d}f}"


def verdict(xs):
    m, h = C.mean_ci(xs)
    return "seed 1개" if h != h else ("올림" if m - h > 0 else "내림" if m + h < 0 else "확인 못 함")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="v9n")
    ap.add_argument("--conds", nargs="+", default=list(X.LOOP_CONDS))
    a = ap.parse_args()
    X._init()
    res = {c: measure(c) for c in [a.ref] + a.conds}
    lines = [f"# 개선 루프 슬라이스 (기준 {a.ref}, seed 마다 센 뒤 평균 ± 95% CI)", ""]
    lines += ["| 조건 | 슬라이스 | 정답 수 | 재현 | 광고 문구 놓침 비율(정답 중) | 정답 요소 광고 점수 중앙값 |", "|---|---|---|---|---|---|"]
    for c, by in res.items():
        for k in SLICES:
            ss = [s for s in by if k in by[s]]
            if not ss:
                continue
            lines.append(f"| {c} | {k} | {by[ss[0]][k]['n']} | {fmt([by[s][k]['hit'] / by[s][k]['n'] for s in ss])} | "
                         f"{fmt([by[s][k]['miss_ad'] / by[s][k]['n'] for s in ss])} | {fmt([by[s][k]['ad_med'] for s in ss])} |")
    lines += ["", "| 조건 - 기준 | 지표 | 짝 차이 | 판정 | seed 수 |", "|---|---|---|---|---|"]
    ref = res[a.ref]
    fr = f1_by_seed(a.ref)
    for c in a.conds:
        by = res[c]
        seeds = sorted(set(by) & set(ref))
        for k in SLICES:
            d = [by[s][k]["hit"] / by[s][k]["n"] - ref[s][k]["hit"] / ref[s][k]["n"] for s in seeds]
            lines.append(f"| {c} | {k} 재현 | {fmt(d, 4)} | {verdict(d)} | {len(d)} |")
        fc = f1_by_seed(c)
        d = [fc[s] - fr[s] for s in seeds if s in fc and s in fr]
        lines.append(f"| {c} | 전체 F1 | {fmt(d, 4)} | {verdict(d)} | {len(d)} |")
    text = "\n".join(lines) + "\n"
    (C.OUT / "loop_slices.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
