"""발표 그림(PNG, 200 dpi) -> figures/. runs.csv 와 오류 분석 CSV 에서 다시 계산한다.

  python make_figures.py
"""
import csv
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "text"))
from xp_common import mean_ci  # noqa: E402

OUT = ROOT / "figures"
OUT.mkdir(exist_ok=True)
plt.rcParams.update({"font.family": "Malgun Gothic", "axes.unicode_minus": False, "font.size": 11,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#8a8a8a",
                     "axes.labelcolor": "#333333", "xtick.color": "#555555", "ytick.color": "#333333"})
PROP, BASE, NA, WARN = "#257de0", "#9a9a9a", "#cfcfcf", "#f47230"  # 제안 · 기준선 · 판정 안 남 · 깊이 단서를 쓰는 기준선
INK, INK2 = "#191919", "#666666"


def runs(kind):
    by = defaultdict(dict)
    for r in csv.DictReader(open(ROOT / "results" / kind / "runs.csv", encoding="utf-8-sig")):
        by[r["cond"]][int(r["seed"])] = r
    return by


def stat(by, c, k="f1"):
    return mean_ci([float(by[c][s][k]) for s in by[c]])


def pair(by, ref, c, k="f1"):
    ss = sorted(set(by[ref]) & set(by[c]))
    m, h = mean_ci([float(by[c][s][k]) - float(by[ref][s][k]) for s in ss])
    return m, h, ("올림" if m - h > 0 else "내림" if m + h < 0 else "확인 못 함")


def save(fig, name):
    fig.savefig(OUT / name, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("저장", OUT / name)


def hbars(items, title, xlabel, name, xlim=None, fmt="{:.3f}"):
    """items: (이름, 값, 반폭, 색). 위에서 아래로 그린다."""
    fig, ax = plt.subplots(figsize=(8, 0.48 * len(items) + 1.2))
    y = np.arange(len(items))[::-1]
    for yi, (lab, m, h, col) in zip(y, items):
        ax.barh(yi, m, height=0.58, color=col, edgecolor="white", linewidth=2)
        ax.errorbar(m, yi, xerr=h, color=INK, capsize=3, lw=1)
        ax.text(m + h + 0.004 if m >= 0 else m - h - 0.004, yi, fmt.format(m), va="center",
                ha="left" if m >= 0 else "right", color=INK, fontsize=10)
    ax.set_yticks(y, [i[0] for i in items])
    ax.set_xlabel(xlabel)
    ax.set_title(title, loc="left", color=INK, fontsize=12.5)
    ax.axvline(0, color="#8a8a8a", lw=0.8)
    ax.grid(axis="x", color="#e6e6e6", lw=0.8)
    ax.set_axisbelow(True)
    if xlim:
        ax.set_xlim(*xlim)
    save(fig, name)


def text_baseline(T):
    rows = [("B0 규칙만", "B0", BASE), ("B1 v2 꼴", "B1", WARN), ("B2 v2 꼴 튜닝", "B2", WARN),
            ("B1 깊이 뺌", "B1 깊이 뺌", BASE), ("B2 깊이 뺌", "B2 깊이 뺌", BASE),
            ("v9n 제출 설정", "v9n", PROP), ("v9n 튜닝", "v9n 튜닝", PROP),
            ("B2 v2 꼴 튜닝 (격자 20)", "B2 (격자 20)", WARN), ("v9n 튜닝 (격자 20)", "v9n 튜닝 (격자 20)", PROP)]
    rows = [x for x in rows if len(T.get(x[1], {})) >= 5]
    hbars([(lab, *stat(T, c), col) for lab, c, col in rows],
          "텍스트 기준선 비교 (주황 = 깊이 단서를 쓰는 기준선)", "F1 (fold seed 5개 평균, 막대 끝 = 95% 구간)",
          "1_텍스트_기준선.png", xlim=(0, 0.75))


def depth_shift(T):
    fig, ax = plt.subplots(figsize=(8, 4.4))
    ks = [0, 3, 10]
    lines = [("B1", "B1", WARN, ks, "-"), ("B2", "B2", "#b85a24", [0, 3, 10] if len(T.get("B2 깊이+10", {})) >= 5 else [0, 3], "-"),
             ("v9n", "v9n", PROP, ks, "-"), ("B1 깊이 뺌", "B1 깊이 뺌", BASE, ks, "--")]
    nudge = {"v9n": 0.022, "B1 깊이 뺌": -0.022}  # 끝 값이 0.018 차이라 이름표를 위아래로 벌린다
    for lab, c, col, kk, ls in lines:
        ys = [stat(T, c if k == 0 else f"{c} 깊이+{k}")[0] for k in kk]
        ax.plot(kk, ys, color=col, lw=2, ls=ls, marker="o", ms=7, markeredgecolor="white", markeredgewidth=1.5)
        ax.text(kk[-1] + 0.25, ys[-1] + nudge.get(lab, 0), f"{lab} {ys[-1]:.3f}", va="center", color=INK, fontsize=10)
    ax.set_xticks(ks, ["+0 (개발 그대로)", "+3", "+10"])
    ax.set_xlim(-0.5, 12.8)
    ax.set_ylim(0, 0.72)
    ax.set_xlabel("채점 fold 의 깊이를 민 겹 수 (학습은 그대로)")
    ax.set_ylabel("F1")
    ax.grid(axis="y", color="#e6e6e6", lw=0.8)
    ax.set_axisbelow(True)
    ax.set_title("깊이 밀기: B1 · B2 는 무너지고 v9n 은 그대로", loc="left", color=INK, fontsize=12.5)
    save(fig, "2_깊이_밀기.png")


def text_ablation(T):
    items = []
    for c in T:
        if c.startswith("v9n - "):
            m, h, v = pair(T, "v9n", c)
            items.append((c[len("v9n - "):], m, h, v))
    items.sort(key=lambda x: x[1])
    hbars([(f"{e} 빼기", m, h, PROP if v != "확인 못 함" else NA) for e, m, h, v in items],
          "텍스트 ablation: v9n 에서 하나씩 뺀 F1 변화 (회색 = 확인 못 함)", "F1 차이 (같은 seed 짝, 95% 구간)",
          "3_텍스트_ablation.png", xlim=(-0.175, 0.04), fmt="{:+.4f}")


def img_tag(I):
    """KLUE 판(꼬리표 없음)이 seed 5개 다 있으면 그것을, 없으면 글 TF-IDF 판을 그린다."""
    return "" if len(I.get("M2", {})) >= 5 else " (글 TF-IDF)"


def img_baseline(I):
    tag = img_tag(I)
    rows = [("B0 크기 · 비율만", "B0", BASE), ("B1 기존 B1 모델", "B1", BASE), ("B2 TF-IDF 튜닝", "TF-IDF", BASE),
            ("B2 KLUE 글만 튜닝", "KLUE (글만)", BASE), ("M2 (C=10 고정)", "M2" + tag, PROP), ("M2 튜닝", "M2 튜닝" + tag, PROP)]
    rows = [x for x in rows if x[1] in I]
    title = "이미지 기준선 비교" + (" (M2 글 갈래 = KLUE)" if not tag else " (M2 글 갈래 = TF-IDF)")
    hbars([(lab, *stat(I, c), col) for lab, c, col in rows], title, "F1 (fold seed 5개 평균, 막대 끝 = 95% 구간)",
          "4_이미지_기준선.png", xlim=(0, 1.0))


def img_ablation(I):
    tag = img_tag(I)
    ref = "M2" + tag
    names = [("글 갈래 빼기", "M2 - 글 갈래"), ("이미지 갈래 빼기", "M2 - 이미지 갈래"), ("여백 채우기 -> 늘리기", "M2 - 여백 채우기(늘리기로)"),
             ("R_hard 학습 빼기", "M2 - R_hard"), ("C 10 -> 0.1", "M2 C=0.1"), ("C 10 -> 1", "M2 C=1.0"), ("C 10 -> 100", "M2 C=100.0"),
             ("class_weight balanced", "M2 class_weight=balanced"), ("seed 앙상블 1 -> 3", "M2 seed 앙상블 3")]
    if not tag:
        names.append(("글 입력 KLUE -> TF-IDF", "M2 글 KLUE -> TF-IDF"))
    items = []
    for lab, c in names:
        if c + tag not in I:
            continue
        m, h, v = pair(I, ref, c + tag)
        items.append((lab, m, h, PROP if v != "확인 못 함" else NA))
    items.sort(key=lambda x: x[1])
    lo = min(m - h for _, m, h, _ in items) - 0.03  # 막대 끝 값 이름표 자리
    hi = max(m + h for _, m, h, _ in items) + 0.025
    hbars(items, "이미지 ablation: M2 에서 하나씩 바꾼 F1 변화 (회색 = 확인 못 함)", "F1 차이 (같은 seed 짝, 95% 구간)",
          "5_이미지_ablation.png", xlim=(lo, hi), fmt="{:+.4f}")


def text_errors():
    rows = list(csv.reader(open(ROOT / "results/text/errors_v9n_types.csv", encoding="utf-8-sig")))[1:]
    val = {r[0]: float(r[1].split(" ")[0]) for r in rows}
    fn = [(k[3:], v) for k, v in val.items() if k.startswith("FN ") and v > 0]
    fp = [(k[3:], v) for k, v in val.items() if k.startswith("FP ") and v > 0]
    fig, axs = plt.subplots(1, 2, figsize=(10, 3.6), gridspec_kw={"width_ratios": [len(fn), len(fp)]})
    for ax, data, title in ((axs[0], sorted(fn, key=lambda x: -x[1]), "놓친 정답 (FN)"), (axs[1], sorted(fp, key=lambda x: -x[1]), "잘못 낸 것 (FP)")):
        x = np.arange(len(data))
        ax.bar(x, [d[1] for d in data], color=[PROP if d[0] == "보고 위치 오류" else BASE for d in data], width=0.62,
               edgecolor="white", linewidth=2)
        for xi, d in zip(x, data):
            ax.text(xi, d[1] + 5, f"{d[1]:.0f}", ha="center", color=INK, fontsize=10)
        ax.set_xticks(x, [d[0].replace(" ", "\n", 1) for d in data], fontsize=9.5)
        ax.set_title(title, loc="left", color=INK)
        ax.set_ylim(0, 380)
        ax.grid(axis="y", color="#e6e6e6", lw=0.8)
        ax.set_axisbelow(True)
    axs[0].set_ylabel("개수 (seed 5개 평균)")
    fig.suptitle("텍스트 v9n 오류 유형 (정답 1,758개 · 낸 것 2,083개, 파랑 = 보고 위치 오류)", x=0.02, ha="left", color=INK, fontsize=12.5)
    fig.tight_layout()
    save(fig, "6_텍스트_오류유형.png")


def img_slices():
    p = ROOT / "results/img/errors_M2.csv"  # KLUE 판이 있으면 그것, 없으면 글 TF-IDF 판
    if not p.exists():
        p = ROOT / "results/img/errors_M2__글_TF-IDF_.csv"
    rows = list(csv.reader(open(p, encoding="utf-8-sig")))[1:]
    lab = {"gambling": "도박", "illegal_loan": "불법 대출", "sim_loan": "유사 대출", "other": "기타", "adult": "성인",
           "drug": "마약", "fake_doc": "위조 문서"}
    items = []
    for r in rows:
        if r[0] == "subtype" and r[1] in lab:
            m, h = (float(x) for x in r[4].split(" ± "))
            items.append((f"{lab[r[1]]} ({r[2]}장)", m, h, PROP if int(r[2]) >= 40 else BASE))
    items.sort(key=lambda x: -x[1])
    hbars(items, "이미지 M2 불법 세부 종류별 재현 (회색 = 40장 미만)", "재현 (seed 5개 평균, 막대 끝 = 95% 구간)",
          "7_이미지_세부종류_재현.png", xlim=(0, 1.15))


def loop(T):
    """개선 루프 전후: loop_slices.md 를 만든 뒤에 그린다."""
    p = ROOT / "results/text/loop_slices.md"
    if not p.exists():
        return
    rows = [r.strip("|").split("|") for r in p.read_text(encoding="utf-8").splitlines() if r.startswith("| ") and " 재현 " not in r[:4]]
    data = defaultdict(dict)
    for r in rows:
        r = [x.strip() for x in r]
        if len(r) == 6 and r[0] != "조건" and r[3][:1].isdigit():
            data[r[0]][r[1]] = [float(x) for x in r[3].split(" ± ")]
    conds = list(data)
    gov = {r["cond"]: int(r["gov_A_fp"]) + int(r["gov_B_fp"])
           for r in csv.DictReader(open(ROOT / "results/text/gov.csv", encoding="utf-8-sig"))}
    short = {"v9n": "v9n", "v9n + 규칙 신호": "I1 규칙 4열", "v9n + 규칙 신호 묶음": "I2 규칙 2열"}
    sl = ["갈래 낱말 없음", "갈래 낱말 있음", "전체"]
    fig, ax = plt.subplots(figsize=(8, 4))
    w = 0.8 / len(conds)
    cols = [BASE, PROP, "#00b894"]
    for j, c in enumerate(conds):
        x = np.arange(len(sl)) + (j - (len(conds) - 1) / 2) * w
        ms = [data[c].get(s, [np.nan, 0]) for s in sl]
        ax.bar(x, [m[0] for m in ms], width=w * 0.9, color=cols[j % 3], edgecolor="white", linewidth=2,
               label=f"{short.get(c, c)} (공공기관 오탐 {gov.get(c, '-')})")
        ax.errorbar(x, [m[0] for m in ms], yerr=[m[1] if len(m) > 1 else 0 for m in ms], fmt="none", color=INK, capsize=3, lw=1)
        for xi, m in zip(x, ms):
            ax.text(xi, m[0] + 0.02, f"{m[0]:.3f}", ha="center", color=INK, fontsize=9.5)
    n = {s: next(r[2] for r in ([x.strip() for x in rr] for rr in rows) if len(r) == 6 and r[1] == s) for s in sl}
    ax.set_xticks(np.arange(len(sl)), [f"{s}\n(정답 {n[s]}개)" for s in sl])
    ax.set_ylim(0, 1.0)
    ax.set_ylabel("재현 (seed 5개 평균)")
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=3, fontsize=10)
    ax.grid(axis="y", color="#e6e6e6", lw=0.8)
    ax.set_axisbelow(True)
    ax.set_title("개선 루프 1차: 재현은 I1 만 올랐고(+0.021), 공공기관 오탐 상한 17 은 둘 다 넘어 기각", loc="left", color=INK, fontsize=12)
    save(fig, "8_개선루프_전후.png")


def api_fig(T, I):
    """API 있음/없음: 텍스트 v9n 대 v9n + API(Haiku 5.5), 이미지 M2 대 M3(Opus 5.5). 같은 seed 짝."""
    panels = []
    if "v9n + API" in T:
        panels.append(("텍스트 (v9n)", [("F1", "f1"), ("재현", "recall"), ("정밀", "precision"), ("TR 재현", "TR_recall")],
                       T, "v9n", "v9n + API", "API 없음", "API 있음(Haiku 5.5)"))
    if "M3" in I:
        panels.append(("이미지 (M2)", [("F1", "f1"), ("재현", "recall"), ("정밀", "precision")],
                       I, "M2", "M3", "API 없음(M2)", "API 있음(M3, Opus 5.5)"))
    if not panels:
        return
    fig, axs = plt.subplots(1, len(panels), figsize=(5.2 * len(panels), 4), squeeze=False,
                            gridspec_kw={"width_ratios": [len(p[1]) for p in panels]})
    for ax, (title, mets, R, a, b, la, lb) in zip(axs[0], panels):
        x = np.arange(len(mets))
        for j, (c, lab, col) in enumerate(((a, la, BASE), (b, lb, PROP))):
            ms = [stat(R, c, k) for _, k in mets]
            xx = x + (j - 0.5) * 0.38
            ax.bar(xx, [m for m, _ in ms], width=0.36, color=col, edgecolor="white", linewidth=2, label=lab)
            ax.errorbar(xx, [m for m, _ in ms], yerr=[h for _, h in ms], fmt="none", color=INK, capsize=3, lw=1)
            for xi, (m, _) in zip(xx, ms):
                ax.text(xi, m + 0.02, f"{m:.3f}", ha="center", color=INK, fontsize=9)
        ticks = []
        for n, k in mets:
            m, h, v = pair(R, a, b, k)
            ticks.append(f"{n}\n{m:+.3f} ({v})")
        ax.set_xticks(x, ticks, fontsize=9.5)
        ax.set_ylim(0, 1.08)
        ax.set_title(title, loc="left", color=INK)
        ax.grid(axis="y", color="#e6e6e6", lw=0.8)
        ax.set_axisbelow(True)
        ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=2, fontsize=9.5)
    axs[0][0].set_ylabel("값 (seed 5개 평균, 막대 끝 = 95% 구간)")
    fig.suptitle("API 2차 판정 있음 / 없음 (축 이름 아래 = 같은 seed 짝 차이와 판정)", x=0.01, ha="left", color=INK, fontsize=12.5)
    fig.tight_layout()
    save(fig, "9_API_있음_없음.png")


def loop2_fig(T):
    """개선 루프 2차: API 판 대 I3(동점 가르기, 숨김 기법 둘) · I4(OF 만). 같은 seed 짝."""
    a = "v9n + API"
    conds = [(a, "API 판", BASE), ("v9n + API + 동점 판정기 점수", "I3 동점 가르기(OF · TR)", NA),
             ("v9n + API + 동점 판정기 점수(OF 만)", "I4 동점 가르기(OF 만)", PROP)]
    conds = [c for c in conds if c[0] in T]
    if len(conds) < 2:
        return
    gov = {r["cond"]: int(r["gov_A_fp"]) + int(r["gov_B_fp"])
           for r in csv.DictReader(open(ROOT / "results/text/gov.csv", encoding="utf-8-sig"))}
    mets = [("OF 재현", "OF_recall"), ("TR 재현", "TR_recall"), ("F1", "f1")]
    fig, ax = plt.subplots(figsize=(8.4, 4.2))
    x = np.arange(len(mets))
    w = 0.8 / len(conds)
    for j, (c, lab, col) in enumerate(conds):
        xx = x + (j - (len(conds) - 1) / 2) * w
        ms = [stat(T, c, k) for _, k in mets]
        ax.bar(xx, [m for m, _ in ms], width=w * 0.9, color=col, edgecolor="white", linewidth=2,
               label=f"{lab} (공공기관 오탐 {gov.get(c, '-')})")
        ax.errorbar(xx, [m for m, _ in ms], yerr=[h for _, h in ms], fmt="none", color=INK, capsize=3, lw=1)
        for xi, (m, _) in zip(xx, ms):
            ax.text(xi, m + 0.02, f"{m:.3f}", ha="center", color=INK, fontsize=9)
    ticks = []
    for n, k in mets:
        parts = [f"{'I3' if '(OF 만)' not in c else 'I4'} {pair(T, a, c, k)[0]:+.3f}({pair(T, a, c, k)[2]})" for c, _, _ in conds[1:]]
        ticks.append(n + "\n" + "\n".join(parts))
    ax.set_xticks(x, ticks, fontsize=9.5)
    ax.set_ylim(0, 1.0)
    ax.set_ylabel("값 (seed 5개 평균, 막대 끝 = 95% 구간)")
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.3), ncol=2, fontsize=9.5)
    ax.grid(axis="y", color="#e6e6e6", lw=0.8)
    ax.set_axisbelow(True)
    ax.set_title("개선 루프 2차: 동점을 판정기 점수로 가르면 OF +0.015, TR 까지 바꾸면 TR 이 내려가 기각(I3)", loc="left",
                 color=INK, fontsize=11.5)
    save(fig, "10_개선루프2_전후.png")


if __name__ == "__main__":
    T, I = runs("text"), runs("img")
    text_baseline(T)
    depth_shift(T)
    text_ablation(T)
    img_baseline(I)
    img_ablation(I)
    text_errors()
    img_slices()
    loop(T)
    api_fig(T, I)
    loop2_fig(T)
