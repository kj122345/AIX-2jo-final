"""이미지: M2(KLUE 판) 위에 M3(Claude 비전 재확인)를 얹은 판을 M2(API 없음)와 같은 fold seed 1~5 의 OOF 에서 짝지어 잰다.

M3 는 동결 설정 그대로다(image_models/configs/m3.yaml, prompts/m3_v1.txt, claude-opus-5-5, effort low, 구간 [0.05, 0.8)).
  - M2 OOF 점수가 구간 안인 이미지만 묻는다. 답이 있으면 판정 = (label == illegal), 점수 = lo + illegal_prob x (hi - lo).
  - 구간 밖, 또는 거절 · 실패한 이미지는 M2 의 판정 · 점수를 그대로 쓴다(m3_claude.apply_zone 과 같음).
  - 같은 이미지의 답은 seed 가 달라도 같으므로 한 번만 묻는다. 검증셋 M3 실행에서 같은 설정으로 이미 물은 답(runs/m3 · m3_route)도 다시 쓴다.
  - 구간은 동결 M2 점수에서 정한 것이다. 여기 M2 는 fold 마다 다시 학습한 것이라 점수 눈금이 같다고 보장할 수는 없다(한계).

  python img_m3.py --dry-run       # 물을 장수 · 예상 비용만
  python img_m3.py --limit 5       # 5장만 물어 키 · 장당 비용 확인
  python img_m3.py                 # 전부
결과: ../results/img/runs.csv 에 「M3」 줄, 답 캐시 ../results/img/m3_cache.jsonl
키: 환경변수 ANTHROPIC_API_KEY, 없으면 ~/aix_m3_key.txt 의 「opus=」 줄. 키는 출력 · 결과 파일에 남기지 않는다.
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, precision_recall_fscore_support

import img_exp as E

sys.path.insert(0, str(E.IMG_MODELS))
import imgcommon as IC  # noqa: E402
import m3_claude as M3  # noqa: E402

COND, BASE = "M3", "M2"
LO, HI = 0.05, 0.8  # 동결 M3 구간
CACHE = E.OUT / "m3_cache.jsonl"


def api_key(text_key=False):
    """text_key: M3 전용 키가 인증에 실패해(2026-11-28) 사용자 결정으로 공모전 텍스트 키(~/aix_api_key.txt, 「api_key=값」)를 쓴다."""
    k = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    p = Path.home() / ("aix_api_key.txt" if text_key else "aix_m3_key.txt")
    if not k and p.exists():
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "PASTE" in line:
                continue
            if text_key or line.startswith("opus="):
                k = line.split("=", 1)[1].strip() if "=" in line else line
                break
    return k


def setup():
    cfg, _ = IC.load_config(E.IMG_MODELS / "configs" / "m3.yaml")
    prompt = (E.IMG_MODELS / cfg["prompt"]).read_text(encoding="utf-8")
    key = M3.cache_key(cfg, hashlib.sha1(prompt.encode()).hexdigest()[:12])
    return cfg, prompt, key


def answers(key):
    """이미지 -> 끝난 답. 이 실험 캐시와 검증셋 M3 캐시(같은 설정 key 만)를 합친다."""
    done = {}
    for p in [E.IMG_MODELS / "runs" / "m3" / "claude_cache.jsonl", E.IMG_MODELS / "runs" / "m3_route" / "claude_cache.jsonl", CACHE]:
        d, _ = M3.read_cache(p, key)
        done.update(d)
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--text-key", action="store_true", help="M3 키 대신 공모전 텍스트 키(~/aix_api_key.txt)를 쓴다")
    a = ap.parse_args()
    cfg, prompt, key = setup()
    df = E.load()
    y = df.y.to_numpy()
    oof = {}
    for s in a.seeds:
        z = np.load(E.OOFD / f"{E.safe(BASE)}__s{s}.npz", allow_pickle=False)
        if list(z["image_id"].astype(str)) != list(df.image_id):
            sys.exit("OOF 의 이미지 순서가 지금 데이터와 다르다")
        oof[s] = (z["score"].astype(float), z["pred"].astype(int), z["fold"].astype(int))
    inzone = np.zeros(len(df), bool)
    for s, (sc, _, _) in oof.items():
        inzone |= (sc >= LO) & (sc < HI)
    done = answers(key)
    q = df[inzone & ~df.image_id.isin(list(done))]
    print(f"seed {a.seeds}: 구간 [{LO}, {HI}) 에 한 번이라도 든 이미지 {int(inzone.sum())}장(seed 마다 "
          f"{[int(((sc >= LO) & (sc < HI)).sum()) for sc, _, _ in oof.values()]}), 이미 답 있음 {int(inzone.sum()) - len(q)}, 새로 물을 것 {len(q)}")
    print(f"평가셋 실측(60장 $0.74) 비율로 어림: ${len(q) * 0.74 / 60:.2f}")
    if a.dry_run:
        return
    k = api_key(a.text_key)
    if not k:
        sys.exit("M3 키가 없다(ANTHROPIC_API_KEY 또는 ~/aix_m3_key.txt 의 opus= 줄)")
    os.environ["ANTHROPIC_API_KEY"] = k  # anthropic SDK 가 읽는다. 출력하지 않는다
    if a.limit is not None:
        q = q.sample(n=min(a.limit, len(q)), random_state=0)
    if len(q):
        recs = M3.run_queries(q, cfg, prompt, key, CACHE, str(E.H4))
        c = [M3.cost(r, cfg) for r in recs]
        bad = [r.get("error") for r in recs if not r.get("ok")]
        print(f"물음 {len(recs)}장, ${sum(c):.3f}(장당 ${np.mean(c):.4f}), 실패 · 거절 {len(bad)} {sorted(set(map(str, bad)))[:5]}")
    if a.limit is not None:
        return
    done = answers(key)
    ans = pd.DataFrame([done.get(i, {"ok": False}) for i in df.image_id])
    ans["ok"] = ans["ok"].fillna(False)
    rows = []
    have = set()
    if E.RUNS.exists():
        have = {(r["cond"], int(r["seed"])) for r in csv.DictReader(open(E.RUNS, encoding="utf-8-sig"))}
    for s, (sc, pr, fold) in oof.items():
        t0 = time.time()
        s3, p3, inz = M3.apply_zone(sc, pr, ans, LO, HI)
        p, r_, f, _ = precision_recall_fscore_support(y, p3, average="binary", zero_division=0)
        asked = int((inz & ans["ok"].map(lambda v: v is True).to_numpy()).sum())
        rows.append(dict(plan="api", cond=COND, group="api", element="", seed=s, f1=f, precision=p, recall=r_,
                         pr_auc=average_precision_score(y, s3), train_f1=float("nan"), gap_f1=float("nan"),
                         seconds=round(time.time() - t0, 1),
                         note=json.dumps({"구간 안": int(inz.sum()), "답 쓴 장수": asked}, ensure_ascii=False),
                         cfg=json.dumps({"base": BASE, "zone": [LO, HI], "model": cfg["claude_model"]}, ensure_ascii=False)))
        np.savez_compressed(E.OOFD / f"{E.safe(COND)}__s{s}.npz", image_id=df.image_id.to_numpy(dtype=str), score=s3, pred=p3, fold=fold)
        print(f"{COND} s{s}: F1 {f:.4f} (정밀 {p:.3f} 재현 {r_:.3f}) PR-AUC {rows[-1]['pr_auc']:.4f} · 구간 안 {int(inz.sum())}장 중 답 {asked}장")
    with open(E.RUNS, "a", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=E.FIELDS, extrasaction="ignore")
        for r in rows:
            if (r["cond"], r["seed"]) not in have:
                w.writerow(r)


if __name__ == "__main__":
    main()
