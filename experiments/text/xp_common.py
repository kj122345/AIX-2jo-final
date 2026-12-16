"""텍스트 실험 공통: 경로, 데이터 읽기, fold seed, 채점.

기존 코드(v2_20261017/model2, model)는 고치지 않고 불러 쓰기만 한다.
평가 몫(봉인 시험셋 20%)은 이 코드가 읽는 파일에 들어 있지 않다. 개발 80%(features.jsonl · folds_B.csv · pool.csv)만 쓴다.
"""
import csv
import os
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

# 작업자 하나가 쓸 스레드 수. run_all 이 작업자를 띄우기 전에 AIX_THREADS 를 정해 둔다(논리 스레드 수 / 작업자 수).
_th = os.environ.get("AIX_THREADS", "8")
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "LOKY_MAX_CPU_COUNT"):
    os.environ.setdefault(_k, _th)

V2 = Path(os.environ.get("AIX_V2_DIR", r"C:\Users\채현\OneDrive\바탕 화면\TUK\AI+X\v2_20261017"))
M2 = V2 / "model2"
sys.path[:0] = [str(M2), str(V2 / "model")]

import numpy as np  # noqa: E402
import rules4  # noqa: E402

rules4.use()  # rule_cache 가 v9 계열 규칙(rules4.techniques)을 쓰게 한다. 다른 모듈보다 먼저 불러야 한다.
import train2  # noqa: E402
from train import load_rows, score as strict_score  # noqa: E402
from train2 import decide, lenient  # noqa: E402
from report import relocate  # noqa: E402

FEATURES = V2 / "model" / "cache" / "features.jsonl"
SPLITS = V2 / "dev_data" / "splits"
HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "results" / "text"
TECHS = ("HOMOGLYPH", "JAMO", "TRANSPARENT", "OFFSCREEN")
K = 5


# ---------- 데이터 ----------

def load_dev():
    """-> rows, gold. rows 에는 아직 규칙(rt)을 달지 않는다(조건마다 규칙 선택이 달라서)."""
    rows, gold, _ = load_rows(FEATURES)
    return rows, gold


def base_folds():
    """id -> fold(0 = 항상 학습, 1~5). 기존 개발 지표와 같은 분할(folds_B.csv, seed 20261019)."""
    return {r["id"]: int(r["fold"]) for r in csv.DictReader(open(SPLITS / "folds_B.csv", encoding="utf-8"))}


def pool_info():
    rows = list(csv.DictReader(open(SPLITS / "pool.csv", encoding="utf-8")))
    return {r["id"]: r for r in rows}


def make_folds(seed):
    """fold seed 하나의 분할.
    seed 0 = 기존 folds_B.csv 그대로. 재현 확인(check)에만 쓴다. 큰 사이트 56곳(898건)을 업자·문구 묶음으로 쪼개 여러 fold 에 걸쳐 두고
      그 표본은 채점에서 뺀다(채점 대상 4,241).
    seed 1 이상(실험에 쓰는 것): fold 0(HUB 업자 · OF-128~150 고정분, 항상 학습)은 그대로 두고, 나머지를
      site_group(시험 몫을 뗄 때 쓴 업자·문구 묶음)과 사이트를 이어 붙인 묶음 단위로 5겹에 나눈다(878묶음, 가장 큰 것 6.4%).
      같은 사이트·같은 업자는 한 fold 에만 들어가 채점 대상이 fold 0 과 겹친 사이트를 빼고 전부가 된다.
      큰 묶음부터(같은 크기 안에서는 seed 로 섞은 순서), 카테고리별 목표 건수와의 상대 편차 제곱합이 가장 적게 느는 fold 에 넣는다.
    -> id -> fold"""
    fb = base_folds()
    if seed == 0:
        return fb
    info = pool_info()
    out = {i: 0 for i, f in fb.items() if f == 0}
    par = {}

    def find(x):
        par.setdefault(x, x)
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    free = [i for i, f in fb.items() if f != 0]
    for i in free:
        par[find("g:" + info[i]["site_group"])] = find("s:" + info[i]["site"])
    groups = defaultdict(list)
    for i in free:
        groups[find("s:" + info[i]["site"])].append(i)
    cat = {i: info[i]["category"] for i in fb}
    tot = Counter(cat[i] for g in groups.values() for i in g)
    target = {c: n / K for c, n in tot.items()}
    n = defaultdict(float)
    rng = random.Random(1000 + seed)
    order = list(groups)
    rng.shuffle(order)
    order.sort(key=lambda g: -len(groups[g]))  # 안정 정렬이라 같은 크기 안에서는 섞인 순서가 남는다

    def cost(g, f):
        d = 0.0
        for c, v in Counter(cat[i] for i in groups[g]).items():
            t = max(target[c], 1.0)
            d += ((n[(c, f)] + v - target[c]) / t) ** 2 - ((n[(c, f)] - target[c]) / t) ** 2
        return d

    for g in order:
        f = min(range(1, K + 1), key=lambda f: (cost(g, f), rng.random()))
        for i in groups[g]:
            out[i] = f
            n[(cat[i], f)] += 1
    return out


def clean_sids(gold, fd):
    """채점 대상: fold 1~5 이고 같은 사이트가 다른 fold(1~5)에 없는 표본(기존 개발 지표와 같은 정의)."""
    info = pool_info()
    sids = sorted(s for s in gold if s in fd)
    sf = defaultdict(set)
    for s in sids:
        sf[info[s]["site"]].add(fd[s])
    return {s for s in sids if fd[s] > 0 and not (sf[info[s]["site"]] - {fd[s], 0})}, sids


# ---------- 채점 ----------

def evaluate(rs, det, gold, keep):
    """-> 지표 dict. det 는 보고 위치 적용(block)이 끝난 검출."""
    d = set(det)
    L, S = lenient(d, gold, keep), strict_score(d, gold, keep)
    p, q = S["precision"], S["recall"]
    out = {"f1": 2 * p * q / (p + q) if p + q else 0.0,  # 주 지표
           "lenient": L["score"], "strict": S["score"], "recall": S["recall"], "precision": S["precision"],
           "tp": S["tp"], "pred": S["pred"], "gold": S["gold"]}
    for t in TECHS:
        p = S["per"][t]
        out[f"{t[:2]}_recall"] = p["recall"] if p["recall"] is not None else float("nan")
        out[f"{t[:2]}_tp"], out[f"{t[:2]}_gold"], out[f"{t[:2]}_pred"] = p["tp"], p["gold"], p["pred"]
    return out


def t975(df):
    """양쪽 95% 구간의 t 값(scipy 없이). df 1~30."""
    tab = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
           11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086,
           25: 2.060, 30: 2.042}
    if df in tab:
        return tab[df]
    return tab[min(tab, key=lambda k: abs(k - df))]


def mean_ci(xs):
    xs = np.asarray([x for x in xs if x == x], dtype=float)
    if len(xs) == 0:
        return float("nan"), float("nan")
    if len(xs) == 1:
        return float(xs[0]), float("nan")
    return float(xs.mean()), float(t975(len(xs) - 1) * xs.std(ddof=1) / np.sqrt(len(xs)))
