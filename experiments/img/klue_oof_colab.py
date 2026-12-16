"""Colab L4 에서 돌린다: H4 train+val 7,001장 전부의 KLUE 글 임베딩을 출처 그룹 5겹 OOF 로 만든다(M2 글 갈래용).

기존 b1plus_klue.py 의 train() · infer() 를 그대로 불러 쓴다(같은 설정 configs/b1plus_klue.yaml, 마지막 층 평균 풀링 768차원 float16).
각 이미지의 임베딩은 그 이미지의 출처 그룹을 학습에 안 쓴 모델에서 나온다. 학습은 확실 라벨(unsure != 1)만, 추출은 전부.
H6(11-13)는 train 몫만 OOF 였고 val 은 train 전체 모델에서 뽑았다. 여기서는 train+val 을 한데 섞어 5겹으로 다시 나누므로 그것과 다르다.

Colab 준비
  1. 런타임 L4 GPU
  2. 업로드: project/image_models 폴더 통째(코드·configs), H4_trainval 의 split_v1_trainval.csv · meta_trainval.csv · ocr_trainval.csv
  3. !pip install transformers==4.46.3
  4. !python klue_oof_colab.py --code /content/image_models --h4 /content/h4 --out /content/klue_oof.npz
  5. klue_oof.npz 를 내려받아 바탕화면 AI+X_발표실험/results/img/ 에 둔다
미세조정 5번, L4 에서 수십 분.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True, help="project/image_models 폴더")
    ap.add_argument("--h4", required=True, help="split_v1_trainval.csv 등 세 파일이 있는 폴더")
    ap.add_argument("--out", required=True)
    ap.add_argument("--folds", type=int, default=5)
    a = ap.parse_args()
    sys.path.insert(0, a.code)
    import torch
    from sklearn.model_selection import GroupKFold
    import imgcommon as C
    from b1plus_klue import train, infer

    cfg, _ = C.load_config(Path(a.code) / "configs" / "b1plus_klue.yaml")
    h = Path(a.h4)
    df = C.load(h / "split_v1_trainval.csv", [h / "meta_trainval.csv"], [h / "ocr_trainval.csv"])
    C.describe(df)
    emb = np.zeros((len(df), 768), dtype=np.float16)
    fold = np.zeros(len(df), dtype=int)
    for f, (tr, te) in enumerate(GroupKFold(n_splits=a.folds).split(df, groups=df["group_id"]), 1):
        fit = df.iloc[tr]
        fit = fit[fit["scored"]]
        print(f"OOF {f}/{a.folds}: 학습 {len(fit)}장(불법 {int(fit['y'].sum())}), 추출 {len(te)}장", flush=True)
        tok, model = train(cfg, fit["text"].tolist(), fit["y"].to_numpy(), cfg["seeds"][0])
        _, e = infer(tok, model, df["text"].iloc[te].tolist(), cfg)
        emb[te], fold[te] = e, f
        del model
        torch.cuda.empty_cache()
    np.savez_compressed(a.out, image_id=df["image_id"].to_numpy(dtype=str), emb=emb, fold=fold)
    print("저장", a.out, emb.shape)


if __name__ == "__main__":
    main()
