"""이미지 실험: baseline(B0 · B1 · TF-IDF(=B2) · M2 · M2 튜닝)과 M2 ablation, 오류·슬라이스 집계.

주 지표: F1(불법 클래스). 모든 표의 첫 열이고 판정 기준이다. PR-AUC 는 보조.
튜닝 예산: TF-IDF(B2)와 M2 튜닝 모두 C 후보 7개를 학습 fold 안 그룹 3겹 OOF 의 F1 로 고른다(fold f 의 라벨은 안 쓴다).

데이터: H4 train+val 7,001장 중 확실 라벨(unsure != 1) 6,782장. 평가(test) 몫은 쓰지 않는다(H4_trainval 에 없다).
분할: 출처 그룹(group_id) 단위 StratifiedGroupKFold 5겹, fold seed 1~5.
F1 문턱: fold f 의 문턱은 다른 4 fold 의 OOF 점수에서 F1 최대로 고른다(fold f 의 라벨을 쓰지 않는다).

M2 재구현(다영 README 의 계산): CLIP 512(L2 정규화) 와 글 임베딩을 갈래별 StandardScaler -> /sqrt(차원) -> 이어 붙여 로지스틱 회귀(C=10).
  글 갈래 klue : ../results/img/klue_oof.npz (image_id, emb[N,768]) 가 있어야 한다(Colab 에서 KLUE 5겹 OOF 로 만든다, README 참고).
  글 갈래 tfidf: 학습 fold 로 맞춘 글자 TF-IDF -> TruncatedSVD 256차원(지금 바로 돌릴 수 있는 대체).
  원본(m2_original/m2.py, 동결 해시 일치, 11-26 받음)과 맞춘 것: lbfgs, class_weight 없음(동결 검증 점수 평균 0.0373 = 양성 비율 0.0376 으로 확인,
  설정 yaml 은 받지 못함), 스케일러는 학습 몫만으로(내 임베딩으로 다시 맞춘 image_mean 이 동결값과 2.9e-6 안), C=10(동결 선택값).
  원본과 다른 것: 원본은 C 를 검증셋 PR-AUC 로 골랐다(검증 점수가 그만큼 낙관적). 여기서는 C 를 10 으로 두고 C 값은 ablation 으로 본다.
  seed 앙상블: 원본에서 seed 0·1·2 계수가 똑같다(lbfgs 결정적). 그래도 발표 계획대로 「M2 seed 앙상블 3」을 돌려 차이를 잰다.

사용(아나콘다 python)
  python img_exp.py check_embed            # 내 CLIP 임베딩 + 동결 M2 계수 + KLUE 검증 임베딩 -> 동결 검증 점수와 대조
  python img_exp.py baseline               # B0 · B1 · TF-IDF · M2, seed 1~5
  python img_exp.py ablation               # M2 빼기·바꾸기·더하기, seed 1~5
  python img_exp.py summary                # 평균 ± 95% CI, 같은 seed 짝 차이
  python img_exp.py errors --cond M2       # 세부 종류 · 출처 묶음 · 사이트 종류 · 여백 · OCR 글 유무 슬라이스
결과: ../results/img/runs.csv, ../results/img/oof/<조건>__s<seed>.npz
"""
import argparse
import csv
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, precision_recall_fscore_support
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import StandardScaler

H4 = Path(r"C:\Users\채현\OneDrive\바탕 화면\TUK\AI+X\img_20261104\h4\H4_trainval")
IMG_MODELS = Path(r"C:\Users\채현\OneDrive\바탕 화면\TUK\AI+X\project\image_models")
M2_DIR = Path(r"C:\Users\채현\aix_gradcam\m2\M2_inference_H7_20261116")
KLUE_VAL = Path(r"C:\Users\채현\aix_gradcam\준아_Drive공유_KLUE\check")
OUT = Path(__file__).resolve().parent.parent / "results" / "img"
RUNS, OOFD = OUT / "runs.csv", OUT / "oof"
SEED = 20261126
C_GRID = [0.1, 0.3, 1.0, 3.0, 10.0, 30.0, 100.0]  # B1+ TF-IDF 설정과 같은 격자


# ---------- 데이터 ----------

def load():
    sp = pd.read_csv(H4 / "split_v1_trainval.csv", dtype=str, keep_default_na=False)
    meta = pd.read_csv(H4 / "meta_trainval.csv", dtype=str, keep_default_na=False)
    ocr = pd.read_csv(H4 / "ocr_trainval.csv", dtype=str, keep_default_na=False)[["image_id", "text"]]
    meta = meta.drop(columns=[c for c in ("split", "group_id") if c in meta.columns])
    df = sp.merge(meta, on="image_id", how="left", validate="1:1").merge(ocr, on="image_id", how="left", validate="1:1")
    df["text"] = df["text"].fillna("")
    df = df[df["unsure"].replace("", "0") != "1"].reset_index(drop=True)
    df["y"] = (df["label"] == "illegal").astype(int)
    w, h = df["w"].astype(float), df["h"].astype(float)
    df["pad_ratio"] = 1 - np.minimum(w, h) / np.maximum(w, h)  # 정사각형으로 채울 때 여백이 차지하는 비율
    return df


def clip(df, mode):
    p = OUT / f"clip_{mode}.npz"
    if not p.exists():
        return None
    z = np.load(p, allow_pickle=False)
    look = {v: i for i, v in enumerate(z["image_id"].astype(str))}
    miss = [i for i in df.image_id if i not in look]
    if miss:
        sys.exit(f"{p.name} 에 없는 image_id {len(miss)}개")
    return z["embeddings"][[look[i] for i in df.image_id]].astype(np.float64)


def klue(df):
    p = OUT / "klue_oof.npz"
    if not p.exists():
        return None
    z = np.load(p, allow_pickle=False)
    look = {v: i for i, v in enumerate(z["image_id"].astype(str))}
    return z["emb"][[look[i] for i in df.image_id]].astype(np.float64)


def b1_scores(df):
    s = {}
    for f in ("pred_b1_train.csv", "pred_b1_val.csv"):
        for r in csv.DictReader(open(IMG_MODELS / "runs" / "b1" / f, encoding="utf-8")):
            s[r["image_id"]] = float(r["score"])
    miss = [i for i in df.image_id if i not in s]
    if miss:
        sys.exit(f"B1 점수가 없는 image_id {len(miss)}개")
    return np.array([s[i] for i in df.image_id])


# ---------- 모델 ----------

def fit_lr(X, y, C, cw, rs=0):
    return LogisticRegression(C=C, max_iter=5000, class_weight=cw, random_state=rs).fit(X, y)


def f1_best(y, s):
    """문턱을 F1 최대로 골랐을 때의 F1(안쪽 검증에서 설정을 고르는 기준, 주 지표와 같다)."""
    t = best_f1_thr(y, s)
    return precision_recall_fscore_support(y, (s >= t).astype(int), average="binary", zero_division=0)[2]


def tfidf_score(tr_t, tr_y, tr_g, te_t):
    """B1+ TF-IDF 와 같은 계산. C 는 학습 fold 안 그룹 3겹 OOF 의 F1(주 지표)로 고른다(C 후보 7개)."""
    def vec():
        return TfidfVectorizer(analyzer="char_wb", ngram_range=(1, 3), min_df=2, max_features=80000, sublinear_tf=True)
    inner = StratifiedGroupKFold(3, shuffle=True, random_state=SEED)
    best = (-1, 1.0)
    for C in C_GRID:
        oof = np.zeros(len(tr_y))
        for a, b in inner.split(tr_t, tr_y, tr_g):
            v = vec()
            m = fit_lr(v.fit_transform(tr_t[a]), tr_y[a], C, "balanced")
            oof[b] = m.predict_proba(v.transform(tr_t[b]))[:, 1]
        sc = f1_best(tr_y, oof)
        if sc > best[0]:
            best = (sc, C)
    v = vec()
    m = fit_lr(v.fit_transform(tr_t), tr_y, best[1], "balanced")
    return m.predict_proba(v.transform(te_t))[:, 1], m.predict_proba(v.transform(tr_t))[:, 1], {"C": best[1]}


def text_block(cfg, df, tr, te, data):
    if cfg["text"] == "none":
        return None, None
    if cfg["text"] == "klue":
        if data["klue"] is None:
            raise RuntimeError("klue_oof.npz 가 없다")
        return data["klue"][tr], data["klue"][te]
    v = TfidfVectorizer(analyzer="char_wb", ngram_range=(1, 3), min_df=2, max_features=80000, sublinear_tf=True)
    svd = TruncatedSVD(256, random_state=0)
    a = svd.fit_transform(v.fit_transform(df.text.values[tr]))
    return a, svd.transform(v.transform(df.text.values[te]))


def m2_score(cfg, df, tr, te, data):
    """M2 꼴 융합. cfg: image(pad/resize/none), text(klue/tfidf/none), C(숫자 또는 "tune"), cw, rhard(학습에 R_hard 포함 여부).
    C="tune" 이면 TF-IDF 와 같은 예산(C 후보 7개, 학습 fold 안 그룹 3겹 OOF 의 F1)으로 고른다. -> (te 점수, tr 점수, 쓴 tr, 고른 C)"""
    if not cfg["rhard"]:
        tr = tr[df.set.values[tr] != "R_hard"]
    y = df.y.values
    C = cfg["C"]
    if C == "tune":
        g = df.group_id.values
        inner = StratifiedGroupKFold(3, shuffle=True, random_state=SEED)
        splits = [(tr[a], tr[b], *m2_feats(cfg, df, tr[a], tr[b], data)) for a, b in inner.split(tr, y[tr], g[tr])]
        pos = {v: k for k, v in enumerate(tr)}
        best = (-1, 10.0)
        for c in C_GRID:  # 특징은 안쪽 나눔마다 한 번만 만들고 C 만 바꿔 다시 맞춘다
            oof = np.zeros(len(tr))
            for a, b, Xa, Xb in splits:
                oof[[pos[v] for v in b]] = fit_lr(Xa, y[a], c, cfg["cw"]).predict_proba(Xb)[:, 1]
            sc = f1_best(y[tr], oof)
            if sc > best[0]:
                best = (sc, c)
        C = best[1]
    Xtr, Xte = m2_feats(cfg, df, tr, te, data)
    if cfg.get("ens"):  # seed 앙상블: 원본 m2.py 처럼 random_state 0..n-1 로 맞춘 모델들의 확률 평균
        ms = [fit_lr(Xtr, y[tr], C, cfg["cw"], rs) for rs in range(cfg["ens"])]
        return (np.mean([m.predict_proba(Xte)[:, 1] for m in ms], axis=0), np.mean([m.predict_proba(Xtr)[:, 1] for m in ms], axis=0),
                tr, C)
    m = fit_lr(Xtr, y[tr], C, cfg["cw"])
    return m.predict_proba(Xte)[:, 1], m.predict_proba(Xtr)[:, 1], tr, C


def m2_feats(cfg, df, tr, te, data):
    """갈래별 StandardScaler(학습 몫으로만) -> /sqrt(차원) -> 이어 붙임(원본 m2.transform_features 와 같은 계산)."""
    blocks_tr, blocks_te = [], []
    if cfg["image"] != "none":
        e = data[f"clip_{cfg['image']}"]
        if e is None:
            raise RuntimeError(f"clip_{cfg['image']}.npz 가 없다(embed_clip.py)")
        sc = StandardScaler().fit(e[tr])
        blocks_tr.append(sc.transform(e[tr]) / np.sqrt(e.shape[1]))
        blocks_te.append(sc.transform(e[te]) / np.sqrt(e.shape[1]))
    t_tr, t_te = text_block(cfg, df, tr, te, data)
    if t_tr is not None:
        sc = StandardScaler().fit(t_tr)
        blocks_tr.append(sc.transform(t_tr) / np.sqrt(t_tr.shape[1]))
        blocks_te.append(sc.transform(t_te) / np.sqrt(t_tr.shape[1]))
    return np.hstack(blocks_tr), np.hstack(blocks_te)


def b0_score(df, tr, te):
    X = np.c_[np.log(df.w.astype(float)), np.log(df.h.astype(float)), np.log(df.w.astype(float) / df.h.astype(float))]
    sc = StandardScaler().fit(X[tr])
    m = fit_lr(sc.transform(X[tr]), df.y.values[tr], 1.0, "balanced")
    return m.predict_proba(sc.transform(X[te]))[:, 1], m.predict_proba(sc.transform(X[tr]))[:, 1]


# ---------- 조건 ----------
M2_FULL = dict(kind="m2", image="pad", text="klue", C=10.0, cw=None, rhard=True)
M2_BASE = dict(M2_FULL, text="none", image="resize", rhard=False)  # 더하기 방향 바탕: 늘린 이미지만, R_hard 없이


def baseline_conds(text):
    # B2 = TF-IDF(C 를 fold 안에서 고름). 「M2 튜닝」은 B2 와 같은 예산(C 후보 7개, fold 안 그룹 3겹 F1)이고, 「M2」는 동결 설정 C=10 그대로
    c = {"B0": dict(kind="b0"), "B1": dict(kind="b1"), "TF-IDF": dict(kind="tfidf"), "M2": dict(M2_FULL, text=text),
         "M2 튜닝": dict(M2_FULL, text=text, C="tune")}
    if text == "klue":  # B2 의 KLUE 판: 글 KLUE 임베딩만, TF-IDF 와 같은 설정(class_weight balanced · C 후보 7개 fold 안 고르기)
        c["KLUE (글만)"] = dict(M2_FULL, image="none", text="klue", C="tune", cw="balanced")
    return c


def ablation_conds(text):
    full = dict(M2_FULL, text=text)
    base = dict(M2_BASE)
    c = {"M2": ("full", "", full), "M2 바탕": ("base", "", base),
         "M2 - 글 갈래": ("remove", "글 갈래", dict(full, text="none")),
         "M2 - 이미지 갈래": ("remove", "이미지 갈래", dict(full, image="none")),
         "M2 - 여백 채우기(늘리기로)": ("remove", "여백 채우기", dict(full, image="resize")),
         "M2 - R_hard": ("remove", "R_hard 학습", dict(full, rhard=False)),
         "M2 바탕 + 글 갈래": ("add", "글 갈래", dict(base, text=text)),
         "M2 바탕 + 여백 채우기": ("add", "여백 채우기", dict(base, image="pad")),
         "M2 바탕 + R_hard": ("add", "R_hard 학습", dict(base, rhard=True))}
    for C in (0.1, 1.0, 100.0):
        c[f"M2 C={C}"] = ("swap", f"C 10 -> {C}", dict(full, C=C))
    c["M2 class_weight=balanced"] = ("swap", "class_weight None -> balanced", dict(full, cw="balanced"))
    c["M2 seed 앙상블 3"] = ("swap", "seed 앙상블 1 -> 3", dict(full, ens=3))
    if text == "klue":
        c["M2 글 KLUE -> TF-IDF"] = ("swap", "글 입력 KLUE -> TF-IDF", dict(full, text="tfidf"))
    return c


# ---------- 실행 ----------

def best_f1_thr(y, s):
    """F1 이 가장 큰 문턱(점수 값 중 하나, score >= 문턱 이면 양성). 같은 F1 이면 높은 문턱."""
    y, s = np.asarray(y), np.asarray(s, dtype=float)
    o = np.argsort(-s, kind="mergesort")
    ys, ss = y[o], s[o]
    tp, fp = np.cumsum(ys), np.cumsum(1 - ys)
    last = np.r_[ss[1:] != ss[:-1], True]  # 같은 점수 묶음의 마지막 자리에서만 자른다
    f1 = 2 * tp / np.maximum(tp + fp + ys.sum(), 1)
    f1 = np.where(last, f1, -1)
    return float(ss[int(np.argmax(f1))])


def run(name, group, element, cfg, seed, df, data, save):
    t0 = time.time()
    y, g = df.y.values, df.group_id.values
    oof, fold = np.zeros(len(df)), np.zeros(len(df), dtype=int)
    tr_ap, tr_f1, extra = [], [], []
    for k, (tr, te) in enumerate(StratifiedGroupKFold(5, shuffle=True, random_state=seed).split(df, y, g), 1):
        fold[te] = k
        if cfg["kind"] == "b1":
            oof[te] = data["b1"][te]
            tr_ap.append(average_precision_score(y[tr], data["b1"][tr]))
        elif cfg["kind"] == "b0":
            oof[te], s_tr = b0_score(df, tr, te)
            tr_ap.append(average_precision_score(y[tr], s_tr))
        elif cfg["kind"] == "tfidf":
            oof[te], s_tr, info = tfidf_score(df.text.values[tr], y[tr], g[tr], df.text.values[te])
            tr_ap.append(average_precision_score(y[tr], s_tr))
            extra.append(info["C"])
        else:
            oof[te], s_tr, tr_used, c_used = m2_score(cfg, df, tr, te, data)
            tr_ap.append(average_precision_score(y[tr_used], s_tr))
            tr_f1.append(f1_best(y[tr_used], s_tr))
            if cfg["C"] == "tune":
                extra.append(c_used)
            continue
        tr_f1.append(f1_best(y[tr], s_tr if cfg["kind"] != "b1" else data["b1"][tr]))
    pred = np.zeros(len(df), dtype=int)
    for k in range(1, 6):
        thr = best_f1_thr(y[fold != k], oof[fold != k])
        pred[fold == k] = (oof[fold == k] >= thr).astype(int)
    pr, rc, f1, _ = precision_recall_fscore_support(y, pred, average="binary", zero_division=0)
    ap = average_precision_score(y, oof)
    res = dict(cond=name, group=group, element=element, seed=seed, f1=f1, precision=pr, recall=rc, pr_auc=ap,
               train_f1=float(np.mean(tr_f1)), gap_f1=float(np.mean(tr_f1)) - f1,
               train_pr_auc=float(np.mean(tr_ap)), gap_pr_auc=float(np.mean(tr_ap)) - ap,
               tp=int(((pred == 1) & (y == 1)).sum()), fp=int(((pred == 1) & (y == 0)).sum()), n_pos=int(y.sum()), n=len(y),
               seconds=round(time.time() - t0, 1), cfg=json.dumps(cfg), note=json.dumps({"고른 C(fold 별)": extra}, ensure_ascii=False) if extra else "")
    if save:
        OOFD.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(OOFD / f"{safe(name)}__s{seed}.npz", image_id=df.image_id.to_numpy(dtype=str), score=oof, pred=pred, fold=fold)
    return res


def safe(s):
    return "".join(ch if ch.isalnum() or ch in "-_=." else "_" for ch in s)


FIELDS = ["cond", "group", "element", "seed", "f1", "precision", "recall", "pr_auc", "train_f1", "gap_f1", "train_pr_auc", "gap_pr_auc",
          "tp", "fp", "n_pos", "n", "seconds", "cfg", "note"]


def migrate():
    """예전 머리줄로 쌓인 runs.csv 는 열 순서가 달라 새 줄을 더하면 어긋난다. 예전 줄은 runs_old.csv 로 옮기고 새로 시작한다
    (이미지 실행은 조건 하나에 1분 안팎이라 다시 돌린다)."""
    if not RUNS.exists():
        return
    with open(RUNS, encoding="utf-8-sig") as fh:
        head = next(csv.reader(fh), None)
    if head != FIELDS:
        RUNS.replace(OUT / "runs_old.csv")
        print("[알림] 예전 열 순서의 runs.csv 를 runs_old.csv 로 옮기고 새로 쌓는다", flush=True)


def run_many(conds, seeds, save_names):
    df = load()
    data = {"b1": b1_scores(df), "clip_pad": clip(df, "pad"), "clip_resize": clip(df, "resize"), "klue": klue(df)}
    print(f"확실 라벨 {len(df)}장, 불법 {int(df.y.sum())}장 · CLIP pad {'있음' if data['clip_pad'] is not None else '없음'} · "
          f"resize {'있음' if data['clip_resize'] is not None else '없음'} · KLUE OOF {'있음' if data['klue'] is not None else '없음'}", flush=True)
    migrate()
    have = set()
    if RUNS.exists():
        have = {(r["cond"], int(r["seed"])) for r in csv.DictReader(open(RUNS, encoding="utf-8-sig"))}
    OUT.mkdir(parents=True, exist_ok=True)
    new = not RUNS.exists()
    fh = open(RUNS, "a", encoding="utf-8-sig", newline="")
    w = csv.DictWriter(fh, fieldnames=FIELDS)
    if new:
        w.writeheader()
    for s in seeds:
        for name, (group, element, cfg) in conds.items():
            if (name, s) in have:
                continue
            try:
                r = run(name, group, element, cfg, s, df, data, name in save_names)
            except RuntimeError as e:
                print(f"건너뜀 {name} s{s}: {e}", flush=True)
                continue
            w.writerow(r)
            fh.flush()
            print(f"{name} s{s}: F1 {r['f1']:.4f} (정밀 {r['precision']:.3f} 재현 {r['recall']:.3f}) PR-AUC {r['pr_auc']:.4f} "
                  f"격차(F1) {r['gap_f1']:+.4f} ({r['seconds']}초) {r['note']}", flush=True)
    fh.close()


def check_embed():
    """내 pad 임베딩으로 동결 M2 검증 점수를 다시 낸다. 동결 계수(params.npz)와 KLUE 검증 임베딩을 그대로 쓴다."""
    from scipy.special import expit
    sp = pd.read_csv(H4 / "split_v1_trainval.csv", dtype=str, keep_default_na=False)
    ids = sp.image_id[sp.split == "val"].to_numpy(dtype=str)
    z = np.load(OUT / "clip_pad.npz", allow_pickle=False)
    look = {v: i for i, v in enumerate(z["image_id"].astype(str))}
    img = z["embeddings"][[look[i] for i in ids]].astype(np.float64)
    tid = pd.read_csv(KLUE_VAL / "emb_b1plus_klue_val_ids.csv", dtype=str).image_id.to_numpy(dtype=str)
    temb = np.load(KLUE_VAL / "emb_b1plus_klue_val.npy")
    tl = {v: i for i, v in enumerate(tid)}
    text = temb[[tl[i] for i in ids]].astype(np.float64)
    with np.load(M2_DIR / "model" / "params.npz", allow_pickle=False) as p:
        X = np.concatenate([(img - p["image_mean"]) / p["image_scale"] / np.sqrt(512),
                            (text - p["text_mean"]) / p["text_scale"] / np.sqrt(768)], axis=1)
        s = expit(X @ p["coefficients"].T + p["intercepts"]).mean(axis=1)
    ref = pd.read_csv(M2_DIR / "M2_val_scores_reference.csv", dtype={"image_id": str})
    rl = dict(zip(ref.image_id, ref.score))
    d = np.array([abs(s[k] - rl[i]) for k, i in enumerate(ids) if i in rl])
    print(f"검증 {len(ids)}장 중 참조 점수 있는 {len(d)}장: 최대 절대 차이 {d.max():.3e}, 중앙값 {np.median(d):.3e}")
    print("다영 인계 점검의 최대 차이는 2.16e-07 이었다. 같은 자릿수면 내 임베딩이 M2 와 같은 전처리다.")


def summary():
    rs = list(csv.DictReader(open(RUNS, encoding="utf-8-sig")))
    by, meta = {}, {}
    for r in rs:
        by.setdefault(r["cond"], {})[int(r["seed"])] = r
        meta[r["cond"]] = (r["group"], r["element"])
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "text"))
    from xp_common import mean_ci  # noqa: E402

    def fmt(m, h):
        return "-" if m != m else (f"{m:.4f}" if h != h else f"{m:.4f} ± {h:.4f}")

    lines = ["| 조건 | seed 수 | F1(주 지표) | 정밀 | 재현 | PR-AUC | train-검증 격차(F1) |", "|---|---|---|---|---|---|---|"]
    for c in by:
        v = by[c]
        lines.append(f"| {c} | {len(v)} | " + " | ".join(fmt(*mean_ci([float(x[k]) for x in v.values()]))
                                                     for k in ("f1", "precision", "recall", "pr_auc", "gap_f1")) + " |")
    for ref, cond in (("TF-IDF", "M2 튜닝"), ("TF-IDF", "M2"), ("B1", "TF-IDF"), ("M2", "M3"), ("KLUE (글만)", "M2 튜닝"),
                      ("TF-IDF", "KLUE (글만)")):
        done = set()
        for tag in ("", " (글 TF-IDF)"):
            if (cond == "M3" or "KLUE" in ref + cond) and tag:  # M3 · KLUE 기준선은 KLUE 판에만 있다
                continue
            r_, c_ = (ref + tag if ref.startswith("M2") else ref), cond + tag if cond.startswith("M2") else cond
            if (r_, c_) in done:  # 둘 다 M2 가 아니면 꼬리표와 무관하게 같은 짝이 된다
                continue
            done.add((r_, c_))
            if r_ in by and c_ in by:
                seeds = sorted(set(by[r_]) & set(by[c_]))
                m, h = mean_ci([float(by[c_][s]["f1"]) - float(by[r_][s]["f1"]) for s in seeds])
                v = "seed 1개" if h != h else ("올림" if m - h > 0 else "내림" if m + h < 0 else "확인 못 함")
                lines.append(f"\n{c_} - {r_} F1 차이 {fmt(m, h)} ({v}, seed {len(seeds)})")
    lines.append("\n같은 튜닝 예산(C 후보 7개, fold 안 그룹 3겹)끼리의 비교는 「M2 튜닝 - TF-IDF」다. M2(C=10 고정)는 참고값.")
    lines += ["", "| 방향 | 요소 | 기준 | seed 수 | F1 차이(주 지표) | 판정 | PR-AUC 차이 |", "|---|---|---|---|---|---|---|"]
    for c, (grp, el) in meta.items():
        if grp not in ("remove", "add", "swap"):
            continue
        tag = " (글 TF-IDF)" if c.endswith(" (글 TF-IDF)") else ""
        ref = ("M2 바탕" if grp == "add" else "M2") + tag
        if ref not in by:
            continue
        seeds = sorted(set(by[ref]) & set(by[c]))
        dap = [float(by[c][s]["pr_auc"]) - float(by[ref][s]["pr_auc"]) for s in seeds]
        df1 = [float(by[c][s]["f1"]) - float(by[ref][s]["f1"]) for s in seeds]
        m, h = mean_ci(df1)
        v = "seed 1개" if h != h else ("올림" if m - h > 0 else "내림" if m + h < 0 else "확인 못 함")
        lines.append(f"| {dict(remove='빼기', add='더하기', swap='바꾸기')[grp]} | {el} | {ref} | {len(seeds)} | {fmt(m, h)} | {v} | {fmt(*mean_ci(dap))} |")
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def errors(cond):
    """조건 하나의 OOF 예측(seed 마다)으로 슬라이스별 재현·오탐률을 평균 ± CI 로."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "text"))
    from xp_common import mean_ci  # noqa: E402
    df = load()
    df["ocr_empty"] = np.where(df.text.str.strip() == "", "OCR 글 없음", "OCR 글 있음")
    df["pad_bin"] = pd.cut(df.pad_ratio, [-0.01, 0.0001, 0.3, 0.6, 1.0], labels=["정사각형", "여백 0~30%", "여백 30~60%", "여백 60% 이상"]).astype(str)
    gsize = df.groupby("group_id").image_id.transform("count")
    df["group_bin"] = pd.cut(gsize, [0, 1, 5, 20, 100, 10 ** 6], labels=["1장 그룹", "2~5장", "6~20장", "21~100장", "101장 이상"]).astype(str)
    files = sorted(OOFD.glob(f"{safe(cond)}__s*.npz"))
    if not files:
        sys.exit(f"{cond} 의 OOF 파일이 없다(baseline·ablation 에서 저장한 조건만)")
    rows = []
    for col in ("subtype", "set", "site_type", "label", "ocr_empty", "pad_bin", "group_bin"):
        for val in sorted(df[col].unique()):
            mask = (df[col] == val).values
            pos, neg = mask & (df.y.values == 1), mask & (df.y.values == 0)
            rec, fpr = [], []
            for f in files:
                z = np.load(f)
                p = z["pred"]
                if pos.sum():
                    rec.append(p[pos].mean())
                if neg.sum():
                    fpr.append(p[neg].mean())
            rows.append([col, val, int(pos.sum()), int(neg.sum()),
                         "-" if not rec else "%.3f ± %.3f" % mean_ci(rec) if len(rec) > 1 else f"{rec[0]:.3f}",
                         "-" if not fpr else "%.4f ± %.4f" % mean_ci(fpr) if len(fpr) > 1 else f"{fpr[0]:.4f}"])
    out = OUT / f"errors_{safe(cond)}.csv"
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["슬라이스", "값", "불법 수", "정상 수", "재현(불법 중 잡은 비율)", "오탐률(정상 중 불법으로 낸 비율)"])
        w.writerows(rows)
    for r in rows:
        print(" | ".join(str(x) for x in r))
    print("저장", out, f"(seed {len(files)}개)")
    # 출처 그룹별: 불법이 5장 이상인 그룹 중 재현이 낮은 순(seed 평균). 그룹 하나는 한 fold 에만 들어가 학습에 같은 출처가 없다
    preds = np.mean([np.load(f)["pred"] for f in files], axis=0)
    gr = []
    for gid, idx in df.groupby("group_id").indices.items():
        pos = idx[df.y.values[idx] == 1]
        if len(pos) >= 5:
            gr.append([gid, len(idx), len(pos), float(preds[pos].mean()), df.subtype.values[pos][0], df.site_type.values[pos][0]])
    gr.sort(key=lambda r: r[3])
    out2 = OUT / f"errors_{safe(cond)}_groups.csv"
    with open(out2, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["출처 그룹", "이미지 수", "불법 수", "재현(seed 평균)", "첫 불법 이미지의 세부 종류", "사이트 종류"])
        w.writerows([[g, n, p, f"{r:.3f}", s, t] for g, n, p, r, s, t in gr])
    print(f"불법 5장 이상 그룹 {len(gr)}개, 재현 낮은 다섯:", [(g, p, round(r, 3)) for g, n, p, r, s, t in gr[:5]])
    print("저장", out2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan", choices=["check_embed", "baseline", "ablation", "summary", "errors"])
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--text", choices=["klue", "tfidf"], default=None, help="M2 글 갈래. 빼면 klue_oof.npz 가 있으면 klue, 없으면 tfidf")
    ap.add_argument("--cond", default="M2")
    a = ap.parse_args()
    if a.plan == "check_embed":
        return check_embed()
    if a.plan == "summary":
        return summary()
    if a.plan == "errors":
        return errors(a.cond)
    text = a.text or ("klue" if (OUT / "klue_oof.npz").exists() else "tfidf")
    if text == "tfidf":
        print("[알림] KLUE OOF 임베딩이 없어 M2 글 갈래를 TF-IDF+SVD 로 둔다. 조건 이름에 (글 TF-IDF) 를 붙인다.", flush=True)
    tag = "" if text == "klue" else " (글 TF-IDF)"
    if a.plan == "baseline":
        conds = {(k + tag if k.startswith("M2") else k): ("baseline", "", v) for k, v in baseline_conds(text).items()}
        run_many(conds, a.seeds, set(conds))
    else:
        conds = {k + tag: v for k, v in ablation_conds(text).items()}
        run_many(conds, a.seeds, {"M2" + tag, "M2 바탕" + tag})


if __name__ == "__main__":
    main()
