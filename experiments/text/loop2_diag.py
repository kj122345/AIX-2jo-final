"""개선 루프 2차 진단: API 판(v9n + API)이 놓친 OFFSCREEN 정답을 어디서 놓쳤나 나눈다(측정 전 가설을 적기 위한 진단, 새 학습 없음).

나누는 칸(errors.py 와 같은 차례, 마지막 칸만 API 단계로 더 나눔):
  숨김 규칙 놓침 / 기법 오판 / 보고 위치 오류 /
  점수 문턱 아래 - 묻지 않음(점수 < LO 이고 외부 링크 아님) / 묻지 않음(점수가 묻는 구간 위) / 물음 - 광고 아님 · 확신 없음
  python loop2_diag.py
"""
import json
from collections import Counter, defaultdict

import numpy as np

import xp_common as C
import text_exp as X
from llm_judge import LO, BAND, _ext_link  # noqa: E402
from text_api import load_cache, items_of  # noqa: E402

T = "OFFSCREEN"


def main():
    X._init()
    gold = X.W["gold"]
    cache = load_cache()
    out = defaultdict(list)
    extra = defaultdict(list)
    for s in range(1, 6):
        zb = np.load(X.OOF / f"{X.safe('v9n')}__s{s}.npz", allow_pickle=False)
        za = np.load(X.OOF / f"{X.safe('v9n + API')}__s{s}.npz", allow_pickle=False)
        cfg, thr = json.loads(str(zb["cfg"])), json.loads(str(zb["thr"]))
        keep = set(zb["keep"].astype(str))
        rs = X.prepare_rows(cfg)
        cand = {(r["sid"], r["i"]): r for r in rs}
        ad0 = {(rs[k]["sid"], rs[k]["i"]): float(v) for k, v in zip(zb["idx"], zb["ad"])}
        ad1 = {(rs[k]["sid"], rs[k]["i"]): float(v) for k, v in zip(za["idx"], za["ad"])}
        D = {(a, i, t) for a, i, t, _ in (json.loads(x) for x in za["det"]) if a in keep}
        G = [(a, i, t) for a in keep for i, t in gold[a] if t == T]
        cnt = Counter()
        for a, i, t in G:
            r = cand.get((a, i))
            if (a, i, t) in D:
                k = "맞힘"
            elif r is None:
                k = "후보 없음"
            elif t not in (r.get("rt") or {}):
                k = "숨김 규칙 놓침"
            elif any((a, i, t2) in D for t2 in C.TECHS if t2 != t):
                k = "기법 오판"
            elif any(x[0] == a and x[2] == t for x in D):
                k = "보고 위치 오류"
            else:
                v0 = ad0.get((a, i), 0.0)
                ts = list(r.get("rt") or {})
                asked = bool(items_of([r], np.array([v0]), thr))
                if asked:
                    it = items_of([r], np.array([v0]), thr)[0]
                    ans = cache.get(it["key"])
                    k = "물음 - 답 없음" if ans is None else ("물음 - 광고 아님(확신)" if ans[1] and ans[0] < 0.5
                                                         else "물음 - 확신 없음" if not ans[1] else "물음 - 광고(점수 올렸는데 못 냄)")
                elif v0 < LO:
                    k = "묻지 않음 - 점수 < 0.03, 외부 링크 아님"
                    extra["링크 있음(같은 호스트)"].append(int(bool(r.get("href"))))
                else:
                    k = "묻지 않음 - 점수가 묻는 구간 위"
            cnt[k] += 1
        out["OF 정답"].append(len(G))
        for k, v in cnt.items():
            out[k].append(v)
        for k in list(out):
            if k not in cnt and k != "OF 정답":
                out[k].append(0)
    print("API 판 OFFSCREEN 정답의 행방(seed 1~5 평균):")
    for k, v in sorted(out.items(), key=lambda kv: -np.mean(kv[1])):
        print(f"  {k}: {np.mean(v):.1f}  (seed 별 {v})")
    for k, v in extra.items():
        print(f"  [묻지 않은 것 중] {k}: {np.mean(v):.3f}")


if __name__ == "__main__" and not __import__("sys").argv[1:]:
    main()


def position():
    """보고 위치 오류로 놓친 OF 정답이 낸 요소와 어떤 관계인가(같은 숨김 묶음 안 · 밖, 정답이 묶음 뿌리인가, 묶음당 정답 수)."""
    from report import hide_root  # noqa: E402
    X._init()
    gold = X.W["gold"]
    agg = defaultdict(list)
    for s in range(1, 6):
        za = np.load(X.OOF / f"{X.safe('v9n + API')}__s{s}.npz", allow_pickle=False)
        cfg = json.loads(str(za["cfg"]))
        keep = set(za["keep"].astype(str))
        rs = X.prepare_rows(cfg)
        key = {(r["sid"], r["i"]): r for r in rs}
        D = {(a, i, t) for a, i, t, _ in (json.loads(x) for x in za["det"]) if a in keep}
        cnt = Counter()
        gold_per_root = Counter()
        for a in keep:
            for i, t in gold[a]:
                if t == T and (a, i) in key and T in (key[(a, i)].get("rt") or {}):
                    gold_per_root[(a, hide_root(key, a, i, T))] += 1
        for a in keep:
            for i, t in gold[a]:
                if t != T or (a, i, t) in D or (a, i) not in key or T not in (key[(a, i)].get("rt") or {}):
                    continue
                if any((a, i, t2) in D for t2 in C.TECHS if t2 != t):
                    continue
                dets = [x for x in D if x[0] == a and x[2] == T]
                if not dets:
                    continue
                root = hide_root(key, a, i, T)
                same = [x for x in dets if hide_root(key, a, x[1], T) == root]
                n_g = gold_per_root[(a, root)]
                if same:
                    d = same[0][1]
                    rel = ("정답이 묶음 뿌리, 안쪽 요소를 냄" if i == root else
                           "묶음 뿌리를 냄, 정답은 안쪽" if d == root else "같은 묶음의 다른 안쪽 요소를 냄")
                    cnt[f"같은 숨김 묶음: {rel}"] += 1
                    cnt[f"  그 묶음의 OF 정답 수 {'1' if n_g == 1 else '2~4' if n_g < 5 else '5 이상'}"] += 1
                else:
                    cnt["다른 숨김 묶음의 요소만 냄"] += 1
        for k, v in cnt.items():
            agg[k].append(v)
    print("보고 위치 오류로 놓친 OF 정답(seed 평균):")
    for k in sorted(agg):
        print(f"  {k}: {np.mean(agg[k]):.1f}")


if __name__ == "__main__" and __import__("sys").argv[1:] == ["position"]:
    position()
