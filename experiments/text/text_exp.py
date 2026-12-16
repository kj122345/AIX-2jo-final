"""텍스트 판정기 실험: baseline 3단계(B2 는 fold 안 중첩 튜닝), ablation(빼기·더하기), 재현 확인.

주 지표: F1(정답 요소 단위, 엄격 맞춤의 재현·정밀로 낸 것). 모든 표의 첫 열이고 판정 기준이다.
보조 지표: 엄격 점수(모집요강 배점 (45 재현 + 35 정밀) / 80), 관대 점수, 기법별 재현, 공공기관 오탐.
Transformer 전용 항목(위치 방식, weight tying, 파라미터 수 맞추기)은 판정기 구조가 달라 해당 없음.

모든 실행은 개발 80% 안의 같은 사이트 뺀 5-fold OOF 로 잰다. 실험은 fold seed 1~5(xp_common.make_folds 로 사이트 단위로 다시 나눈 것)를 쓰고,
fold seed 0(기존 folds_B.csv)은 check 의 재현 확인에만 쓴다. 모델 seed 는 고정이고 흩어짐은 분할에서 잰다.

사용
  python text_exp.py check                       # seed 0 에서 v9n 을 돌려 기존 값(관대 0.6434 · 엄격 0.6011)과 대조
  python text_exp.py folds                       # fold seed 1~5 의 fold 크기와 채점 대상 수(--seeds 0 1 2 3 4 5 로 기존 분할과 비교)
  python text_exp.py baseline --jobs 4           # B0 · B1 · B2(중첩 튜닝) · v9n · v9n 튜닝(B2 와 같은 예산), seed 1~5
  python text_exp.py ablation --jobs 4           # 빼기 12 + 더하기 10 + v9n + 바탕, seed 1~5
  python text_exp.py gov                         # 조건마다 개발 전체로 학습해 공공기관 A·B 오탐 수(seed 없음)
  python text_exp.py grid20 --jobs 4             # 같은 예산 비교를 격자 20개로(B2 · v9n 튜닝)
  python text_exp.py loop --jobs 4               # 개선 루프(../개선루프.md): LOOP_CONDS x seed 1~5, OOF 저장
  python text_exp.py shift --jobs 4             # 깊이 밀기(7-9절): B1 · v9n · B1 깊이 뺌을 채점 fold depth +3 · +10 으로, seed 1~5
  옵션: --seeds 1 2 3 4 5   --only 조건이름 ...   --repick(ablation 문턱을 조건마다 OOF 로 다시 고름)

결과: ../results/text/runs.csv (한 줄 = 조건 x seed). 이미 있는 (조건, seed) 는 건너뛴다(이어 돌리기).
      ../results/text/oof/<조건>__s<seed>.npz (오류 분석용: 행 번호 · 광고 점수 · fold · 검출)
요약은 summarize.py, 오류 분석은 errors.py.
"""
import argparse
import csv
import json
import multiprocessing as mp
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

import xp_common as C  # noqa: E402  (경로 설정과 rules4.use() 가 여기서 먼저 된다. 기존 model/common.py 와 이름이 겹치지 않게 xp_)
import numpy as np  # noqa: E402
from sklearn.ensemble import HistGradientBoostingClassifier  # noqa: E402

import admodel5  # noqa: E402
import rules4  # noqa: E402
import train2  # noqa: E402
from admodel7 import TextR, strip_copies, ui_skip  # noqa: E402
from adlex2 import LEX as LEX2, cats as lex_cats  # noqa: E402
from textfeat import restore  # noqa: E402
from train2 import AdModel, SEED, side_feats, decide, THR_GRID  # noqa: E402
from report import relocate  # noqa: E402

THR_V8C = {"HOMOGLYPH": 0.2, "JAMO": 0.3, "TRANSPARENT": 0.8, "OFFSCREEN": 0.6}  # v8c~v9n 이 쓰는 문턱(llm_eval.THR)
THR_HALF = {t: 0.5 for t in C.TECHS}
CUES = [0, 1, 2, 3, 4, 5, 6]  # side_feats 열: 외부 링크, 상대 링크, URL 꼴, 메신저, 전화, 길이, 숫자 비율
DEPTH_COL = 8  # side_feats 의 depth 열(exp_shift.py 의 「depth 뺌」 = [8] 과 같다). v9 꼴은 CUES 만 써서 depth 를 안 본다
RUNS = C.OUT / "runs.csv"
OOF = C.OUT / "oof"

# ---------- 조건 ----------
# 값: judge(v9 = v7c~v9n 판정기 꼴, v2 = v2 판정기 꼴, none = 판정기 없음), 학습 요소, 규칙 요소, 문턱
FULL = dict(judge="v9", use_text=True, use_cues=True, neg=True, strip=0.5, restore=True, lex=True,
            ui=True, stack=True, hg2=True, garble=True, conj=True, numform=True,
            thr="v8c", C=1.0, lr=0.05, leaves=15, iters=300)
# 더하기 방향의 바탕: 글자 n-gram + 언어와 무관한 단서만 켠 v9 꼴 판정기(둘 중 하나는 있어야 판정기가 선다)
BASE = dict(FULL, neg=False, strip=0.0, restore=False, lex=False, ui=False, stack=False, hg2=False, garble=False,
            conj=False, numform=False)
ELEMENTS = {  # 이름 -> (설정 키, 켠 값)
    "글자 n-gram": ("use_text", True),
    "언어와 무관한 단서": ("use_cues", True),
    "공공기관 음성 학습": ("neg", True),
    "연락처 지운 사본": ("strip", 0.5),
    "글자 정규화": ("restore", True),
    "UI 거르개": ("ui", True),
    "갈래 사전 adlex2": ("lex", True),
    "규칙 S": ("stack", True),
    "hg2": ("hg2", True),
    "깨진 글자 거르기": ("garble", True),
    "조합형 자모 문턱": ("conj", True),
    "번호 기호 HG 제외": ("numform", True),
}
OFF = {"use_text": False, "use_cues": False, "neg": False, "strip": 0.0, "restore": False, "lex": False, "ui": False,
       "stack": False, "hg2": False, "garble": False, "conj": False, "numform": False}

B0 = dict(BASE, judge="none", thr="zero")
B1 = dict(BASE, judge="v2", thr="half")  # v2 판정기: 원문+복원 글자, side_feats 전부(깊이·태그 포함), 기본 문턱 0.5
# 튜닝 격자: 기존 model/train.py 의 GRID 와 같은 8개(C x 학습률 x 잎 수). B2 와 v9n 튜닝에 똑같이 준다.
TUNE_GRID = [dict(C=c, lr=lr, leaves=lv) for c in (1.0, 4.0) for lr in (0.05, 0.1) for lv in (15, 31)]
# 격자 20개(발표 계획서에 적힌 수): 위 8개를 품고 C 만 0.5 · 2 · 8 을 더한 것(C 5 x 학습률 2 x 잎 수 2). 조건에 grid=20 을 달면 쓴다.
TUNE_GRID20 = [dict(C=c, lr=lr, leaves=lv) for c in (0.5, 1.0, 2.0, 4.0, 8.0) for lr in (0.05, 0.1) for lv in (15, 31)]
# 중첩 튜닝: 바깥 fold f 마다, 학습 몫 안의 fold g(= f 다음 번호) 하나를 안쪽 검증으로 떼어
#   격자 8개 x (기법별 문턱 고르기)를 안쪽 검증 F1 로 고른 뒤, 바깥 학습 몫 전체로 다시 학습해 fold f 를 잰다. fold f 의 라벨은 고르는 데 안 쓴다.
B2 = dict(B1, tune=True)
V9_TUNED = dict(FULL, tune=True)
# 깊이 밀기(진행보고서 7-9절, model2/exp_shift.py 와 같은 조작): 학습은 그대로 두고 채점 fold 행의 depth 만 +k 로 민다.
#   개발 조각은 #root 부터, 실제 사이트는 body 부터 깊이를 세어 같은 요소가 더 깊게 나오는 것을 흉내 낸다. 문턱은 baseline 과 같다.
SHIFT_K = (3, 10)
SHIFT_CONDS = {"B1": B1, "v9n": FULL, "B1 깊이 뺌": dict(B1, drop_depth=True)}
# 같은 튜닝 예산 비교(v9n 튜닝 - B2)를 깊이 단서 없이 맞추는 몫. 튜닝 조건은 1회 약 8분이다(+10 은 11-29 에 더함).
#   v9n 튜닝은 depth 열을 안 써서(CUES) 밀어도 그대로라 돌리지 않는다.
# 개선 루프(../개선루프.md 에 측정 전 가설 · 채택 규칙). 문턱은 v9n 과 같다
LOOP_CONDS = {"v9n + 규칙 신호": dict(FULL, rtf=True),  # I1: 규칙 켜짐 4열
              "v9n + 규칙 신호 묶음": dict(FULL, rtf="grouped")}  # I2: 숨김 · 글자 2열(I1 진단 뒤, 측정 전에 적음)
SHIFT_TUNED = [("B2 깊이 뺌", dict(B2, drop_depth=True), 0), ("B2 깊이+3", dict(B2, shift=3), 3),
               ("B2 깊이+10", dict(B2, shift=10), 10)]


def shift_rows(rs, k):
    return [dict(r, f=dict(r["f"], depth=r["f"].get("depth", 0) + k)) for r in rs] if k else rs


def ablation_conditions(repick=False):
    out = {"v9n": ("full", "", FULL), "바탕": ("base", "", BASE)}
    for name, (k, on) in ELEMENTS.items():
        out[f"v9n - {name}"] = ("remove", name, dict(FULL, **{k: OFF[k]}))
        if k not in ("use_text", "use_cues"):
            out[f"바탕 + {name}"] = ("add", name, dict(BASE, **{k: on}))
    if repick:
        out = {n: (g, e, dict(c, thr="pick")) for n, (g, e, c) in out.items()}
    return out


# ---------- 판정기 ----------

class Judge:
    """v9 꼴: admodel7.AdSel7 과 같은 계산에 요소 스위치를 단 것(글자 점수 열 · 단서 열을 따로 끌 수 있다).
    v2 꼴: train2.AdModel2 와 같은 계산(원문+복원 글자, side_feats 전부)에 C · HGB 설정을 바꿀 수 있게 한 것."""

    def __init__(self, cfg):
        self.cfg = cfg

    def _tm(self):
        return TextR(self.cfg["C"]) if (self.cfg["judge"] == "v9" and self.cfg["restore"]) else AdModel(self.cfg["C"])

    def _side(self, rs):
        c = self.cfg
        if c["judge"] == "v2":
            sf = side_feats(rs)
            return np.delete(sf, [DEPTH_COL], axis=1) if c.get("drop_depth") else sf
        if not c["use_cues"]:
            return np.zeros((len(rs), 0))
        sf = side_feats(rs)
        if c["restore"]:  # admodel7 cue_norm: 내용 단서를 복원 글자에서 잰다
            sn = side_feats([dict(r, text=restore(r["text"])) for r in rs])
            sf[:, [2, 3, 4, 6]] = sn[:, [2, 3, 4, 6]]
        return sf[:, CUES]

    def _lex(self, rs):
        if self.cfg["judge"] != "v9" or not self.cfg["lex"]:
            return np.zeros((len(rs), 0))
        return np.array([[1.0 if k in c else 0.0 for k in LEX2] for c in (lex_cats(r["text"]) for r in rs)]).reshape(len(rs), len(LEX2))

    def _rtf(self, rs):
        """개선 루프 1차 I1: 규칙 켜짐 4열(0/1). 판정기가 「이 요소가 숨겨졌다 · 글자가 바뀌었다」를 보게 한다."""
        if not self.cfg.get("rtf"):
            return np.zeros((len(rs), 0))
        if self.cfg["rtf"] == "grouped":  # I2: 숨김(TR 또는 OF) · 글자(HG 또는 JAMO) 두 열. 함께 켜진 개수는 안 본다
            g = [("TRANSPARENT", "OFFSCREEN"), ("HOMOGLYPH", "JAMO")]
            return np.array([[1.0 if any(t in (r.get("rt") or {}) for t in grp) else 0.0 for grp in g] for r in rs]).reshape(len(rs), 2)
        return np.array([[1.0 if t in (r.get("rt") or {}) else 0.0 for t in C.TECHS] for r in rs]).reshape(len(rs), len(C.TECHS))

    def _text_on(self):
        return self.cfg["judge"] == "v2" or self.cfg["use_text"]

    def fit(self, rs):
        c = self.cfg
        use = [r for r in rs if not r["t_skip"]]
        if c["judge"] == "v9" and c["strip"] > 0:
            use = use + strip_copies(use, c["strip"])
        y = np.array([int(any(r["lab"].values())) for r in use])
        cols = []
        if self._text_on():
            ss = sorted({r["sid"] for r in use})
            part = {s: k % 3 for k, s in enumerate(ss)}
            pk = np.array([part[r["sid"]] for r in use])
            oof = np.zeros(len(use))
            for k in range(3):
                oof[pk == k] = self._tm().fit([r for r, p in zip(use, pk) if p != k]).score([r for r, p in zip(use, pk) if p == k])
            self.text = self._tm().fit(use)
            cols.append(oof[:, None])
        cols += [self._side(use), self._lex(use), self._rtf(use)]
        X = np.hstack(cols)
        if X.shape[1] == 0:
            raise ValueError("판정기 입력 열이 없다(글자와 단서를 둘 다 끔)")
        self.hgb = HistGradientBoostingClassifier(learning_rate=c["lr"], max_leaf_nodes=c["leaves"], max_iter=c["iters"],
                                                  class_weight="balanced", random_state=SEED).fit(X, y)
        return self

    def score(self, rs):
        cols = [self.text.score(rs)[:, None]] if self._text_on() else []
        cols += [self._side(rs), self._lex(rs), self._rtf(rs)]
        return self.hgb.predict_proba(np.hstack(cols))[:, 1]


# ---------- 작업자 ----------
W = {}


def _init():
    rows, gold = C.load_dev()
    W["rows"], W["gold"] = rows, gold
    W["by_sid"] = defaultdict(list)
    for k, r in enumerate(rows):
        W["by_sid"][r["sid"]].append(k)
    W["rt"], W["folds"], W["neg"] = {}, {}, None


def _rt(hg2, numform):
    key = (hg2, numform)
    if key not in W["rt"]:
        rules4.OPTS["hg2"], rules4.OPTS["numform"] = hg2, numform
        tmp = [dict(r) for r in W["rows"]]
        for r in tmp:
            r.pop("rt", None)
        train2.rule_cache(tmp)
        rules4.OPTS["hg2"], rules4.OPTS["numform"] = False, False
        W["rt"][key] = [r["rt"] for r in tmp]
    return W["rt"][key]


def _neg():
    if W["neg"] is None:
        rules4.OPTS["hg2"], rules4.OPTS["numform"] = False, False  # 기존 학습과 같게 기본 규칙으로 걸러 읽는다
        W["neg"] = admodel5.neg_rows(2000)
    return W["neg"]


def _folds(seed):
    if seed not in W["folds"]:
        fd = C.make_folds(seed)
        keep, sids = C.clean_sids(W["gold"], fd)
        W["folds"][seed] = (fd, keep, sids)
    return W["folds"][seed]


def prepare_rows(cfg, rows=None, rtv=None):
    """조건의 규칙을 단 행 사본. 규칙 S · 깨진 글자 · UI 거르개는 검사 때와 같은 차례(scan4.process)로 건다."""
    rows = W["rows"] if rows is None else rows
    rtv = _rt(cfg["hg2"], cfg["numform"]) if rtv is None else rtv
    rs = [dict(r, rt=dict(rt)) for r, rt in zip(rows, rtv)]
    if cfg["ui"]:
        ui_skip(rs)
    if cfg["stack"]:
        rules4.stack_skip(rs)
    if cfg["garble"]:
        rules4.garble_skip(rs)
    return rs


def thr_of(cfg):
    return {"v8c": THR_V8C, "half": THR_HALF, "zero": {t: 0.0 for t in C.TECHS}}.get(cfg["thr"])


def detect(rs, ad, thr, cfg):
    if cfg["conj"]:
        ad = np.array(rules4.conj_boost(rs, ad, 0.4))  # v9n 표지 conj_floor 0.4
    return relocate(rs, decide(rs, ad, thr, "deep"), "block"), ad


def pick_thr(rs, ad, gold, keep, cfg):
    """기법별 문턱을 주 지표(F1)로 고른다(exp_shift.pick_deep 과 같은 차례, 보고 위치는 block). -> (문턱, F1)"""
    def f1(thr):
        return C.evaluate(None, detect(rs, ad, thr, cfg)[0], gold, keep)["f1"]
    thr = dict(THR_HALF)
    cur = f1(thr)
    for _ in range(3):
        for t in C.TECHS:
            for v in THR_GRID:
                trial = dict(thr, **{t: v})
                s = f1(trial)
                if s > cur + 1e-12:
                    cur, thr = s, trial
    return thr, cur


def run_tuned(cfg, seed):
    """중첩 튜닝(B2 · v9n 튜닝). -> 행 사본, OOF 점수, fold 별 문턱, fold 별 (학습 행, 학습 점수), 고른 설정."""
    gold, by_sid = W["gold"], W["by_sid"]
    fd, keep, sids = _folds(seed)
    rs = prepare_rows(cfg)
    rt = shift_rows(rs, cfg.get("shift", 0))  # 바깥 채점 fold 에서만 깊이를 민다(안쪽 고르기는 개발 데이터 그대로)
    neg = _neg() if cfg["neg"] else []
    ad = np.full(len(rs), np.nan)
    thr_f, tr_ad, chosen = {}, {}, {}
    for f in range(1, C.K + 1):
        g = f % C.K + 1
        in_tr = [k for s in sids if fd[s] not in (f, g) for k in by_sid[s]]
        in_va = [k for s in sids if fd[s] == g for k in by_sid[s]]
        kg = {s for s in keep if fd[s] == g}
        best = None
        for h in (TUNE_GRID20 if cfg.get("grid") == 20 else TUNE_GRID):
            c2 = dict(cfg, **h)
            a = Judge(c2).fit([rs[k] for k in in_tr] + neg).score([rs[k] for k in in_va])
            thr, s = pick_thr([rs[k] for k in in_va], a, gold, kg, c2)
            if best is None or s > best[0] + 1e-12:
                best = (s, h, thr)
        _, h, thr = best
        chosen[f] = dict(h, inner_f1=round(best[0], 4), thr=thr)
        c2 = dict(cfg, **h)
        tr = [k for s in sids if fd[s] != f for k in by_sid[s]]
        te = [k for s in sids if fd[s] == f for k in by_sid[s]]
        m = Judge(c2).fit([rs[k] for k in tr] + neg)
        ad[te] = m.score([rt[k] for k in te])
        trk = [k for s in sids if fd[s] != f and s in keep for k in by_sid[s]]
        tr_ad[f] = (trk, m.score([rs[k] for k in trk]))
        thr_f[f] = thr
    return rs, rt, ad, thr_f, tr_ad, chosen


def run_task(task):
    plan, name, group, element, cfg, seed, save = task
    t0 = time.time()
    gold, by_sid = W["gold"], W["by_sid"]
    fd, keep, sids = _folds(seed)
    if cfg.get("tune"):
        return finish_tuned(task, t0, *run_tuned(cfg, seed))
    rs = prepare_rows(cfg)
    rt = shift_rows(rs, cfg.get("shift", 0))  # 채점 fold 에서 읽는 행(밀기 없으면 rs 그대로). 학습은 늘 rs
    ad = np.full(len(rs), np.nan)
    tr_ad = {}
    for f in range(1, C.K + 1):
        tr = [k for s in sids if fd[s] != f for k in by_sid[s]]
        te = [k for s in sids if fd[s] == f for k in by_sid[s]]
        if cfg["judge"] == "none":
            ad[te] = 1.0
            continue
        m = Judge(cfg).fit([rs[k] for k in tr] + (_neg() if cfg["neg"] else []))
        ad[te] = m.score([rt[k] for k in te])
        trk = [k for s in sids if fd[s] != f and s in keep for k in by_sid[s]]
        tr_ad[f] = (trk, m.score([rs[k] for k in trk]))
    oof = [k for s in sids if fd[s] > 0 for k in by_sid[s]]
    ors = [rt[k] for k in oof]
    if cfg["thr"] == "pick":
        thr, _ = pick_thr(ors, ad[oof], gold, keep, cfg)
    else:
        thr = thr_of(cfg)
    det, ad_used = detect(ors, ad[oof], thr, cfg)
    res = C.evaluate(ors, det, gold, keep)
    add_gap(res, tr_ad, {f: thr for f in tr_ad}, rs, gold, cfg)
    return save_result(task, t0, res, rs, ad_used, oof, det, keep, fd, thr)


def add_gap(res, tr_ad, thr_f, rs, gold, cfg):
    """학습 몫 안에서 잰 점수(fold 마다 그 fold 모델로) 평균과 OOF 점수의 차이."""
    tf, ts = [], []
    for f, (trk, a) in tr_ad.items():
        d, _ = detect([rs[k] for k in trk], a, thr_f[f], cfg)
        e = C.evaluate(None, d, gold, {rs[k]["sid"] for k in trk})
        tf.append(e["f1"])
        ts.append(e["strict"])
    res["train_f1"] = float(np.mean(tf)) if tf else float("nan")
    res["gap_f1"] = res["train_f1"] - res["f1"]
    res["train_strict"] = float(np.mean(ts)) if ts else float("nan")
    res["gap_strict"] = res["train_strict"] - res["strict"]


def finish_tuned(task, t0, rs, rt, ad, thr_f, tr_ad, chosen):
    plan, name, group, element, cfg, seed, save = task
    gold, by_sid = W["gold"], W["by_sid"]
    fd, keep, sids = _folds(seed)
    det, ad_used, oof = {}, [], []
    for f in range(1, C.K + 1):  # fold 마다 고른 문턱이 달라 fold 별로 판정하고 합친다(표본은 fold 끼리 겹치지 않는다)
        idx = [k for s in sids if fd[s] == f for k in by_sid[s]]
        d, a = detect([rt[k] for k in idx], ad[idx], thr_f[f], cfg)
        det.update(d)
        ad_used += list(a)
        oof += idx
    ors = [rt[k] for k in oof]
    res = C.evaluate(ors, det, gold, keep)
    add_gap(res, tr_ad, thr_f, rs, gold, cfg)
    return save_result(task, t0, res, rs, np.array(ad_used), oof, det, keep, fd, {"by_fold": thr_f}, chosen)


def save_result(task, t0, res, rs, ad_used, oof, det, keep, fd, thr, chosen=None):
    plan, name, group, element, cfg, seed, save = task
    if save:
        OOF.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(OOF / f"{safe(name)}__s{seed}.npz", idx=np.array(oof), ad=np.asarray(ad_used),
                            fold=np.array([fd[rs[k]["sid"]] for k in oof]),
                            det=np.array([json.dumps([s, i, t, p]) for (s, i, t), (p, _) in det.items()]),
                            keep=np.array(sorted(keep)), cfg=json.dumps(cfg, ensure_ascii=False), thr=json.dumps(thr))
    return dict(plan=plan, cond=name, group=group, element=element, seed=seed, seconds=round(time.time() - t0, 1),
                thr=json.dumps(thr), cfg=json.dumps(cfg, ensure_ascii=False),
                tuned=json.dumps(chosen, ensure_ascii=False) if chosen else "", **res)


def safe(s):
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in s)


FIELDS = ["plan", "cond", "group", "element", "seed", "f1", "strict", "lenient", "recall", "precision", "tp", "pred", "gold",
          "HO_recall", "JA_recall", "TR_recall", "OF_recall", "HO_tp", "HO_gold", "HO_pred", "JA_tp", "JA_gold", "JA_pred",
          "TR_tp", "TR_gold", "TR_pred", "OF_tp", "OF_gold", "OF_pred", "train_f1", "gap_f1", "train_strict", "gap_strict",
          "seconds", "thr", "cfg", "tuned"]


def migrate():
    """예전 머리줄(f1 열 없음)로 쌓인 runs.csv 를 새 열로 옮긴다. f1 은 재현·정밀에서 다시 계산(같은 값), train_f1 은 비워 둔다."""
    if not RUNS.exists():
        return
    with open(RUNS, encoding="utf-8-sig") as fh:
        rd = csv.DictReader(fh)
        if rd.fieldnames == FIELDS:
            return
        old = list(rd)
    for r in old:
        if not r.get("f1"):
            p, q = float(r["precision"]), float(r["recall"])
            r["f1"] = 2 * p * q / (p + q) if p + q else 0.0
    with open(RUNS, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(old)
    print(f"runs.csv 를 새 열로 옮김({len(old)}줄)", flush=True)


def done_keys():
    if not RUNS.exists():
        return set()
    return {(r["cond"], int(r["seed"])) for r in csv.DictReader(open(RUNS, encoding="utf-8-sig"))}


def run_all(tasks, jobs):
    C.OUT.mkdir(parents=True, exist_ok=True)
    migrate()
    have = done_keys()
    tasks = [t for t in tasks if (t[1], t[5]) not in have]
    print(f"돌릴 실행 {len(tasks)}개 (이미 있는 것 건너뜀), 작업자 {jobs}", flush=True)
    if not tasks:
        return []
    new = not RUNS.exists()
    fh = open(RUNS, "a", encoding="utf-8-sig", newline="")
    w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
    if new:
        w.writeheader()
    out = []
    t0 = time.time()
    if jobs <= 1:
        _init()
        it = map(run_task, tasks)
    else:
        os.environ["AIX_THREADS"] = str(max(1, (os.cpu_count() or 8) // jobs))  # 띄우는 작업자가 물려받는다
        pool = mp.Pool(jobs, initializer=_init)
        it = pool.imap_unordered(run_task, tasks)
    for n, r in enumerate(it, 1):
        w.writerow(r)
        fh.flush()
        out.append(r)
        print(f"[{n}/{len(tasks)}] {r['cond']} s{r['seed']}: F1 {r['f1']:.4f} (재현 {r['recall']:.3f} 정밀 {r['precision']:.3f}) "
              f"엄격 {r['strict']:.4f} 관대 {r['lenient']:.4f} 격차(F1) {r['gap_f1']:+.4f} ({r['seconds']}초, 누적 {time.time() - t0:.0f}초)",
              flush=True)
    fh.close()
    return out


def gov_fp(names):
    """조건마다 개발 전체(+음성)로 학습하고, 공공기관 A·B 사이트에서 같은 규칙·문턱으로 낸 건수(전부 오탐)."""
    _init()
    conds = dict(ablation_conditions())
    conds.update({"B0": ("baseline", "", B0), "B1": ("baseline", "", B1), "B1 깊이 뺌": ("shift", "", SHIFT_CONDS["B1 깊이 뺌"])})
    conds.update({k: ("loop", "", v) for k, v in LOOP_CONDS.items()})
    if names:
        conds = {k: v for k, v in conds.items() if k in names}
    out_f = C.OUT / "gov.csv"
    old = []  # 이번에 안 돌리는 조건의 기존 줄은 남긴다(--only 로 하나만 돌려도 나머지가 지워지지 않게)
    if out_f.exists():
        old = [r for r in csv.reader(open(out_f, encoding="utf-8-sig"))][1:]
        old = [r for r in old if r and r[0] not in conds]
    with open(out_f, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["cond", "gov_A_fp", "gov_B_fp"])
        w.writerows(old)
        for name, (_, _, cfg) in conds.items():
            if cfg["thr"] == "pick" or cfg.get("tune"):
                print(f"{name}: 문턱·설정을 fold 마다 고르는 조건이라 건너뜀", flush=True)
                continue
            rs = prepare_rows(cfg)
            m = None if cfg["judge"] == "none" else Judge(cfg).fit(rs + (_neg() if cfg["neg"] else []))
            n = {}
            for pre in ("A_", "B_"):
                k = 0
                for p in sorted((C.M2 / "sites").glob(pre + "*")):
                    rules4.OPTS["hg2"], rules4.OPTS["numform"] = cfg["hg2"], cfg["numform"]
                    srs = admodel5.load_site(p)
                    rules4.OPTS["hg2"], rules4.OPTS["numform"] = False, False
                    srs = prepare_rows(cfg, srs, [r["rt"] for r in srs])
                    a = np.ones(len(srs)) if m is None else m.score(srs)
                    k += len(detect(srs, a, thr_of(cfg), cfg)[0])
                n[pre[0]] = k
            w.writerow([name, n["A"], n["B"]])
            fh.flush()
            print(f"{name}: 공공기관 A {n['A']} · B {n['B']}", flush=True)
    print("저장", out_f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan", choices=["check", "folds", "baseline", "ablation", "gov", "shift", "loop", "grid20"])
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", nargs="+", default=None)
    ap.add_argument("--repick", action="store_true")
    a = ap.parse_args()

    if a.plan == "folds":
        rows, gold = C.load_dev()
        info = C.pool_info()
        for s in a.seeds:
            fd = C.make_folds(s)
            keep, sids = C.clean_sids(gold, fd)
            size = [sum(1 for x in sids if fd[x] == f) for f in range(C.K + 1)]
            pos = [sum(1 for x in sids if fd[x] == f and gold[x]) for f in range(C.K + 1)]
            print(f"seed {s}: fold 0~5 표본 {size} · 정답 있는 표본 {pos} · 채점 대상(clean) {len(keep)}")
        return
    if a.plan == "gov":
        gov_fp(a.only)
        return
    if a.plan == "check":
        t0 = time.time()
        _init()
        r = run_task(("check", "v9n", "full", "", FULL, 0, False))
        print(f"v9n seed 0: 관대 {r['lenient']:.4f} 엄격 {r['strict']:.4f} 재현 {r['recall']:.3f} 정밀 {r['precision']:.3f} "
              f"| HO {r['HO_tp']}/{r['HO_pred']} JA {r['JA_tp']}/{r['JA_pred']} TR {r['TR_tp']}/{r['TR_pred']} OF {r['OF_tp']}/{r['OF_pred']}")
        print("기존 nf_eval.txt(+numform): 관대 0.6434 엄격 0.6011 재현 0.688 정밀 0.489 | HO 241/365, JA 42/52, TR 48/217, OF 395/850")
        print(f"걸린 시간 {time.time() - t0:.0f}초 (데이터 읽기 포함)")
        return
    tasks = []
    if a.plan == "baseline":
        # 튜닝 두 조건을 앞에 둔다(한 번에 격자 8개 x 5 fold 라 가장 오래 걸린다)
        conds = {"B2": B2, "v9n 튜닝": V9_TUNED, "B0": B0, "B1": B1, "v9n": FULL}
        for s in a.seeds:
            for name, cfg in conds.items():
                tasks.append(("baseline", name, "full" if name == "v9n" else "baseline", "", cfg, s, True))
    elif a.plan == "ablation":
        for s in a.seeds:
            for name, (g, e, cfg) in ablation_conditions(a.repick).items():
                nm = name + (" (문턱 다시 고름)" if a.repick else "")
                tasks.append(("ablation", nm, g, e, cfg, s, name in ("v9n", "바탕")))
    elif a.plan == "grid20":
        # 같은 예산 비교를 격자 20개로 다시: B2 와 v9n 튜닝에 똑같이 준다
        for s in a.seeds:
            tasks.append(("grid20", "B2 (격자 20)", "baseline", "", dict(B2, grid=20), s, True))
            tasks.append(("grid20", "v9n 튜닝 (격자 20)", "baseline", "", dict(V9_TUNED, grid=20), s, True))
    elif a.plan == "loop":
        for s in a.seeds:
            for name, cfg in LOOP_CONDS.items():
                tasks.append(("loop", name, "loop", "", cfg, s, True))
    elif a.plan == "shift":
        # B1 · v9n 의 밀기 0 은 baseline 줄을 그대로 쓴다. 여기서는 「B1 깊이 뺌」 0 과 각 조건의 +k 만 돌린다
        for s in a.seeds:  # 튜닝 조건을 앞에 둔다(가장 오래 걸린다)
            for nm, cfg, k in SHIFT_TUNED:
                tasks.append(("shift", nm, "B2", str(k), cfg, s, False))
        for s in a.seeds:
            for name, cfg in SHIFT_CONDS.items():
                for k in (0,) + SHIFT_K:
                    if k == 0 and name in ("B1", "v9n"):
                        continue
                    nm = name if k == 0 else f"{name} 깊이+{k}"
                    tasks.append(("shift", nm, name, str(k), dict(cfg, shift=k), s, False))
    if a.only:
        tasks = [t for t in tasks if t[1] in a.only]
    run_all(tasks, a.jobs)


if __name__ == "__main__":
    mp.freeze_support()
    main()
