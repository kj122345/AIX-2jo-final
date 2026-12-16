"""텍스트 판정기 오류 유형 분류와 슬라이스 분석. text_exp.py 가 저장한 OOF(../results/text/oof/)를 쓴다.

  python errors.py --cond v9n            # baseline·ablation 에서 저장한 조건(v9n · 바탕 · B0 · B1 · B2)
결과: ../results/text/errors_<조건>_types.csv · _slices.csv (seed 마다 센 뒤 평균 ± 95% CI)

놓친 정답(FN) 유형, 위에서부터 먼저 맞는 것 하나:
  후보 없음      정답 요소가 후보 목록에 없다(추출 단계에서 놓침, 실제 사이트의 「크롤러 놓침」에 해당)
  글자 복원 실패 HG·JAMO 정답인데 글자 규칙이 안 켜졌다
  숨김 규칙 놓침 TR·OF 정답인데 숨김 규칙이 안 켜졌다
  기법 오판      같은 요소를 다른 기법으로 냈다
  보고 위치 오류 같은 표본에서 같은 기법을 다른 요소로 냈다(block 묶음에서 다른 요소를 고름 등)
  광고 문구 놓침 규칙은 켜졌는데 광고 점수가 문턱 아래
  기타           위에 안 맞음
잘못 낸 것(FP) 유형:
  정상 문구 오탐 정답이 없는 표본(DECOY · TR_NEG · OF_NEG 등)에서 냈다
  보고 위치 오류 정답 표본에서 같은 기법을 정답이 아닌 요소로 냈다
  기법 오판      정답 표본에서 정답에 없는 기법으로 냈다
"""
import argparse
import csv
import json
import re
from collections import Counter, defaultdict

import numpy as np

import xp_common as C
import text_exp as X
from train2 import URL_RE, HANDLE_RE, PHONE_RE  # noqa: E402

PUBLIC = (".go.kr", ".ac.kr", ".re.kr", ".mil.kr", "korea.kr", ".or.kr")
HANGUL, LATIN = re.compile(r"[가-힣]"), re.compile(r"[A-Za-z]")
FN_TYPES = ["후보 없음", "글자 복원 실패", "숨김 규칙 놓침", "기법 오판", "보고 위치 오류", "광고 문구 놓침", "기타"]
FP_TYPES = ["정상 문구 오탐", "보고 위치 오류", "기법 오판"]


def len_bin(n):
    return "20자 미만" if n < 20 else "20~99자" if n < 100 else "100~499자" if n < 500 else "500자 이상"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cond", default="v9n")
    a = ap.parse_args()
    files = sorted(X.OOF.glob(f"{X.safe(a.cond)}__s*.npz"))
    if not files:
        raise SystemExit(f"{a.cond} 의 OOF 파일이 없다. baseline 이나 ablation 을 먼저 돌린다")
    X._init()
    rows, gold = X.W["rows"], X.W["gold"]
    info = C.pool_info()
    types = defaultdict(list)  # 유형 -> seed 마다 개수
    sl = defaultdict(lambda: defaultdict(list))  # (슬라이스, 값) -> 지표 -> seed 마다 값
    for f in files:
        z = np.load(f, allow_pickle=False)
        cfg, thr = json.loads(str(z["cfg"])), json.loads(str(z["thr"]))
        keep = set(z["keep"].astype(str))
        rs = X.prepare_rows(cfg)
        cand = {(r["sid"], r["i"]): r for r in rs}
        ad = {(rs[k]["sid"], rs[k]["i"]): float(v) for k, v in zip(z["idx"], z["ad"])}
        fold_of = {rs[k]["sid"]: int(fv) for k, fv in zip(z["idx"], z["fold"])}
        thr_by = thr.get("by_fold")  # 중첩 튜닝 조건은 fold 마다 문턱이 다르다(json 이라 키가 문자열)

        def thr_t(s, t):
            return float(thr_by[str(fold_of[s])][t]) if thr_by else float(thr[t])
        D = {(s, i, t) for s, i, t, _ in (json.loads(x) for x in z["det"]) if s in keep}
        G = {(s, i, t) for s in keep for i, t in gold[s]}
        cnt = Counter()
        hit_by = defaultdict(lambda: [0, 0])  # 슬라이스 -> [맞힘, 정답]
        for s, i, t in G:
            r = cand.get((s, i))
            if (s, i, t) in D:
                kind = None
            elif r is None:
                kind = "후보 없음"
            elif t not in (r.get("rt") or {}):
                kind = "글자 복원 실패" if t in ("HOMOGLYPH", "JAMO") else "숨김 규칙 놓침"
            elif any((s, i, t2) in D for t2 in C.TECHS if t2 != t):
                kind = "기법 오판"
            elif any(x[0] == s and x[2] == t for x in D):
                kind = "보고 위치 오류"
            elif ad.get((s, i), 0.0) < thr_t(s, t):
                kind = "광고 문구 놓침"
            else:
                kind = "기타"
            if kind:
                cnt["FN " + kind] += 1
            txt = r["text"] if r else ""
            p = info.get(s, {})
            keys = [("기법", t), ("카테고리", p.get("category", "")), ("세부", p.get("subtype", "")),
                    ("공공 도메인", "공공" if p.get("site", "").endswith(PUBLIC) else "그 밖"),
                    ("정답 글 길이", len_bin(len(txt))),
                    ("한글·라틴 섞임", "섞임" if HANGUL.search(txt) and LATIN.search(txt) else "안 섞임"),
                    ("연락 단서", "있음" if (URL_RE.search(txt) or HANDLE_RE.search(txt) or PHONE_RE.search(txt)) else "없음")]
            for k in keys:
                hit_by[k][1] += 1
                hit_by[k][0] += int(kind is None)
        neg_fp = defaultdict(lambda: [0, 0])  # 정답 없는 표본 카테고리 -> [오탐 낸 표본, 표본]
        fp_s = Counter(s for s, i, t in D - G if not gold[s])
        for s in keep:
            if not gold[s]:
                c = info.get(s, {}).get("category", "")
                neg_fp[c][1] += 1
                neg_fp[c][0] += int(fp_s[s] > 0)
        for s, i, t in D - G:
            if not gold[s]:
                cnt["FP 정상 문구 오탐"] += 1
            elif any(gt == t for _, gt in gold[s]):
                cnt["FP 보고 위치 오류"] += 1
            else:
                cnt["FP 기법 오판"] += 1
        for k in [f"FN {x}" for x in FN_TYPES] + [f"FP {x}" for x in FP_TYPES]:
            types[k].append(cnt[k])
        types["정답 수"].append(len(G))
        types["낸 수"].append(len(D))
        for k, (h, n) in hit_by.items():
            sl[k]["n"].append(n)
            sl[k]["재현"].append(h / n if n else float("nan"))
        for c, (h, n) in neg_fp.items():
            sl[("정상 표본 오탐률", c)]["n"].append(n)
            sl[("정상 표본 오탐률", c)]["오탐률"].append(h / n if n else float("nan"))

    def f(xs, d=1):
        m, h = C.mean_ci(xs)
        return f"{m:.{d}f}" if h != h else f"{m:.{d}f} ± {h:.{d}f}"

    out1 = C.OUT / f"errors_{X.safe(a.cond)}_types.csv"
    with open(out1, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["유형", "seed 평균 개수 ± 95% CI", "seed 수"])
        for k, v in types.items():
            w.writerow([k, f(v), len(v)])
            print(f"{k}: {f(v)}")
    out2 = C.OUT / f"errors_{X.safe(a.cond)}_slices.csv"
    with open(out2, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["슬라이스", "값", "건수(seed 평균)", "재현", "오탐률"])
        for (k, val), d in sorted(sl.items()):
            w.writerow([k, val, f(d["n"], 0), f(d["재현"], 3) if "재현" in d else "-", f(d["오탐률"], 3) if "오탐률" in d else "-"])
    print("저장", out1, out2, f"(seed {len(files)}개)")


if __name__ == "__main__":
    main()
