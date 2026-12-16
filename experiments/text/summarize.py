"""runs.csv -> 조건별 평균 ± 95% CI 와 같은 seed 끼리 짝지은 차이.

  python summarize.py                 # baseline · ablation 요약 표(CSV + MD)를 ../results/text/ 에
  python summarize.py --pair A B      # 조건 A 대비 B 의 차이(개선 루프 검증용)

주 지표는 F1(첫 열, 판정 기준). 엄격·관대 점수와 기법별 재현은 보조.
판정: 짝지은 차이의 95% 구간이 0 을 포함하면 「확인 못 함」(이 반복 수로는 효과를 가를 수 없음). 「효과 없음」으로 쓰지 않는다.
"""
import argparse
import csv
from collections import defaultdict

import numpy as np

import xp_common as C

METRICS = [("f1", "F1(주 지표)"), ("recall", "재현"), ("precision", "정밀"), ("strict", "엄격"), ("lenient", "관대"),
           ("HO_recall", "HG 재현"), ("JA_recall", "JAMO 재현"), ("TR_recall", "TR 재현"), ("OF_recall", "OF 재현"),
           ("gap_f1", "train-검증 격차(F1)")]


def safe(s):
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in s)


def load():
    rs = list(csv.DictReader(open(C.OUT / "runs.csv", encoding="utf-8-sig")))
    by = defaultdict(dict)
    meta = {}
    for r in rs:
        by[r["cond"]][int(r["seed"])] = {k: float(r[k]) for k, _ in METRICS if r.get(k) not in (None, "", "nan")}
        meta[r["cond"]] = (r["plan"], r["group"], r["element"])
    return by, meta


def fmt(m, h, digits=4):
    if m != m:
        return "-"
    return f"{m:.{digits}f}" if h != h else f"{m:.{digits}f} ± {h:.{digits}f}"


def paired(by, ref, cond, key):
    seeds = sorted(set(by[ref]) & set(by[cond]))
    d = [by[cond][s][key] - by[ref][s][key] for s in seeds if key in by[cond][s] and key in by[ref][s]]
    m, h = C.mean_ci(d)
    if h != h:
        verdict = "seed 1개"
    elif m - h > 0:
        verdict = "올림"
    elif m + h < 0:
        verdict = "내림"
    else:
        verdict = "확인 못 함"
    return m, h, verdict, len(d)


def write(name, header, rows):
    C.OUT.mkdir(parents=True, exist_ok=True)
    with open(C.OUT / f"{name}.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    md = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)] + ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    (C.OUT / f"{name}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n[{name}]")
    print("\n".join(md))


def gov():
    p = C.OUT / "gov.csv"
    if not p.exists():
        return {}
    return {r["cond"]: (r["gov_A_fp"], r["gov_B_fp"]) for r in csv.DictReader(open(p, encoding="utf-8-sig"))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pair", nargs=2, metavar=("REF", "COND"))
    a = ap.parse_args()
    by, meta = load()
    g = gov()

    if a.pair:
        ref, cond = a.pair
        rows = []
        for k, lab in METRICS:
            m, h, v, n = paired(by, ref, cond, k)
            rows.append([lab, fmt(*C.mean_ci([by[ref][s][k] for s in by[ref] if k in by[ref][s]])),
                         fmt(*C.mean_ci([by[cond][s][k] for s in by[cond] if k in by[cond][s]])), fmt(m, h), v, n])
        write(f"pair_{safe(ref)}__{safe(cond)}", ["지표", ref, cond, "차이", "판정", "seed 수"], rows)
        return

    base = [c for c in ("B0", "B1", "B2", "v9n", "v9n 튜닝", "B2 (격자 20)", "v9n 튜닝 (격자 20)") if c in by]
    if base:
        rows = []
        for c in base:
            r = [c, len(by[c])]
            for k, _ in METRICS:
                r.append(fmt(*C.mean_ci([by[c][s][k] for s in by[c] if k in by[c][s]])))
            r += list(g.get(c, ("-", "-")))
            rows.append(r)
        write("summary_baseline", ["조건", "seed 수"] + [lab for _, lab in METRICS] + ["공공기관 A 오탐", "공공기관 B 오탐"], rows)
        for ref, cond in (("B2", "v9n 튜닝"), ("B1", "B2"), ("B2", "v9n")):
            if ref in by and cond in by:
                m, h, v, n = paired(by, ref, cond, "f1")
                print(f"{cond} - {ref} F1 차이 {fmt(m, h)} ({v}, seed {n})")
        print("같은 튜닝 예산(격자 8개, fold 안 중첩)끼리의 비교는 「v9n 튜닝 - B2」다. v9n(고정 설정)은 참고값.")

    abl = [c for c, (p, grp, e) in meta.items() if p == "ablation" and grp in ("remove", "add")]
    if abl:
        rows = []
        for c in sorted(abl, key=lambda c: (meta[c][1], meta[c][2])):
            grp, e = meta[c][1], meta[c][2]
            ref = ("v9n" if grp == "remove" else "바탕") + (" (문턱 다시 고름)" if "문턱 다시 고름" in c else "")
            if ref not in by:
                continue
            mf, hf, vf, n = paired(by, ref, c, "f1")
            mr, hr, _, _ = paired(by, ref, c, "recall")
            mp, hp, _, _ = paired(by, ref, c, "precision")
            ms, hs, vs, _ = paired(by, ref, c, "strict")
            rows.append(["빼기" if grp == "remove" else "더하기", e, ref, n, fmt(mf, hf), vf, fmt(mr, hr, 3), fmt(mp, hp, 3),
                         fmt(ms, hs), vs, *g.get(c, ("-", "-"))])
        write("summary_ablation", ["방향", "요소", "기준", "seed 수", "F1 차이(주 지표)", "판정", "재현 차이", "정밀 차이",
                                   "엄격 차이", "엄격 판정", "공공기관 A 오탐", "공공기관 B 오탐"], rows)
        k = len(rows)
        print(f"\n비교 {k}개를 95% 기준으로 보면 효과가 없어도 {k * 0.05:.1f}개 꼴로 「올림·내림」이 나온다.")

    shift_summary(by, g)


def shift_summary(by, g):
    """깊이 밀기(text_exp.py shift): 조건 x 밀기 값의 평균, 밀기 0 대비 짝 차이, 같은 밀기에서 v9n - 기준선 짝 차이."""
    names = ("B1", "B1 깊이 뺌", "v9n", "B2", "B2 깊이 뺌", "v9n 튜닝")
    ks = sorted({0} | {int(c.rsplit("+", 1)[1]) for c in by if "깊이+" in c})
    if len(ks) < 2:
        return
    cn = lambda n, k: n if k == 0 else f"{n} 깊이+{k}"  # noqa: E731
    keys = [("f1", "F1(주 지표)"), ("recall", "재현"), ("precision", "정밀"), ("strict", "엄격"), ("TR_recall", "TR 재현"),
            ("OF_recall", "OF 재현")]
    rows = []
    for n in names:
        for k in ks:
            c = cn(n, k)
            if c not in by:
                continue
            r = [n, f"+{k}", len(by[c])] + [fmt(*C.mean_ci([by[c][s][m] for s in by[c] if m in by[c][s]])) for m, _ in keys]
            if k == 0:
                r += ["-", "-"]
            else:
                m, h, v, _ = paired(by, cn(n, 0), c, "f1")
                r += [fmt(m, h), v]
            rows.append(r + list(g.get(c, ("-", "-")) if k == 0 else ("-", "-")))
    write("summary_shift", ["조건", "깊이 밀기", "seed 수"] + [lab for _, lab in keys] + ["밀기 0 대비 F1 차이", "판정",
                                                                                "공공기관 A 오탐", "공공기관 B 오탐"], rows)
    lines = []
    for k in ks:
        for prop, ref in (("v9n", "B1"), ("v9n", "B1 깊이 뺌"), ("v9n 튜닝", "B2"), ("v9n 튜닝", "B2 깊이 뺌")):
            # v9n · v9n 튜닝은 depth 열을 안 써서 밀어도 같다(위 표로 확인) -> 밀린 줄이 없으면 밀기 0 줄로 짝짓는다
            a = cn(ref, k)
            b = cn(prop, k) if cn(prop, k) in by else prop
            if a in by and b in by:
                m, h, v, n = paired(by, a, b, "f1")
                lines.append(f"깊이 +{k}: {prop} - {ref} F1 차이 {fmt(m, h)} ({v}, seed {n})")
    print("\n".join(lines))
    (C.OUT / "summary_shift.md").write_text((C.OUT / "summary_shift.md").read_text(encoding="utf-8") + "\n" +
                                            "\n\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
