"""H4 train+val 이미지 7,001장의 CLIP 임베딩(M2 동결 인코더, 512차원 L2 정규화).

M2 추론 코드(infer_m2.extract)와 같은 전처리다: EXIF 방향 -> RGB -> 224 정사각형 -> CLIP processor.
  --mode pad    : 흰 여백으로 채워 정사각형(M2 원래 방식)
  --mode resize : 비율을 무시하고 늘려 정사각형(ablation 「여백 채우기 대 늘리기」)
라벨은 읽지 않는다. 평가(test) 몫은 H4_trainval 에 없다.

실행은 torch·transformers 가 든 가상환경으로:
  C:\\Users\\채현\\aix_gradcam\\.venv\\Scripts\\python.exe embed_clip.py --mode pad
  C:\\Users\\채현\\aix_gradcam\\.venv\\Scripts\\python.exe embed_clip.py --mode resize
결과: ../results/img/clip_<mode>.npz (image_id, embeddings[N,512] float32). 이미 있으면 멈춘다.
CPU 로 7,001장, 배치 16 기준 수십 분(처음 실행 때 장당 시간을 찍는다).
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

M2_DIR = Path(r"C:\Users\채현\aix_gradcam\m2\M2_inference_H7_20261116")
H4 = Path(r"C:\Users\채현\OneDrive\바탕 화면\TUK\AI+X\img_20261104\h4\H4_trainval")
OUT = Path(__file__).resolve().parent.parent / "results" / "img"


def image_path(root, file):
    """infer_m2.image_path 와 같다(그 파일은 이 가상환경에 없는 threadpoolctl 을 불러서 옮겨 적음)."""
    root = Path(root).resolve()
    rel = Path(file)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError("Image file must be a relative path without ..")
    cand = root / rel
    if not cand.is_file() and rel.parts and rel.parts[0] == root.name:
        cand = root.joinpath(*rel.parts[1:])
    if not cand.is_relative_to(root) or not cand.is_file():
        raise ValueError(f"Missing image: {cand}")
    return cand


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["pad", "resize"], required=True)
    ap.add_argument("--batch-size", type=int, default=16)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--limit", type=int, default=0, help="앞 N장만(시험용)")
    a = ap.parse_args()
    out = OUT / f"clip_{a.mode}{'_limit' + str(a.limit) if a.limit else ''}.npz"
    if out.exists():
        sys.exit(f"이미 있다: {out}")
    OUT.mkdir(parents=True, exist_ok=True)

    import torch
    from PIL import Image, ImageOps
    from transformers import CLIPImageProcessor, CLIPVisionModelWithProjection

    split = pd.read_csv(H4 / "split_v1_trainval.csv", dtype=str, keep_default_na=False, usecols=["image_id"])
    meta = pd.read_csv(H4 / "meta_trainval.csv", dtype=str, keep_default_na=False, usecols=["image_id", "file"])
    table = split.merge(meta, on="image_id", how="left", validate="one_to_one")
    if table.file.isna().any():
        sys.exit("meta 에 file 이 없는 image_id 가 있다")
    if a.limit:
        table = table.head(a.limit)
    enc = M2_DIR / "model" / "clip_encoder"
    torch.set_num_threads(a.threads)
    torch.manual_seed(0)
    model = CLIPVisionModelWithProjection.from_pretrained(enc, local_files_only=True).requires_grad_(False).eval().to(a.device)
    proc = CLIPImageProcessor.from_pretrained(enc, local_files_only=True)
    side = int(proc.crop_size["height"])
    res, t0 = [], time.time()
    with torch.inference_mode():
        for st in range(0, len(table), a.batch_size):
            ims = []
            for f in table.iloc[st:st + a.batch_size].file:
                with Image.open(image_path(H4, f)) as o:
                    im = ImageOps.exif_transpose(o).convert("RGB")
                    if a.mode == "pad":
                        ims.append(ImageOps.pad(im, (side, side), method=Image.Resampling.BICUBIC, color="white"))
                    else:
                        ims.append(im.resize((side, side), Image.Resampling.BICUBIC))
            px = proc(images=ims, return_tensors="pt")["pixel_values"].to(a.device)
            v = model(pixel_values=px).image_embeds
            v = v / v.norm(dim=-1, keepdim=True)
            res.append(v.cpu().numpy().astype(np.float32))
            n = min(st + a.batch_size, len(table))
            if n == a.batch_size or n % (a.batch_size * 25) == 0 or n == len(table):
                el = time.time() - t0
                print(f"{n}/{len(table)}  {el:.0f}초  장당 {el / n:.3f}초  남은 시간 {el / n * (len(table) - n) / 60:.1f}분", flush=True)
    emb = np.concatenate(res)
    np.savez_compressed(out, image_id=table.image_id.to_numpy(dtype=str), embeddings=emb, mode=np.array(a.mode))
    print("저장", out, emb.shape)


if __name__ == "__main__":
    main()
