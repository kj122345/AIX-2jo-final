"""이미지 판정 엔진 (시연용). 동결 모델을 그대로 불러 이미지 한 장을 판정한다.

순서(평가셋 추론 노트북과 같은 순서):
  OCR(PaddleOCR 3.7.0, 수집 때와 같은 설정) -> B1(v9n 그대로) / B1+ TF-IDF / B1+ KLUE(ckpt_s0, 점수+임베딩)
  -> M2(CLIP 이미지 + KLUE 임베딩, 3시드 평균) -> M3(M2 점수가 [0.05, 0.8) 일 때만 Claude 비전, 키가 있을 때)
문턱은 모두 동결값(검증셋에서 정한 값)이다. 이 파일은 모델을 학습하거나 고치지 않는다.
"""
import base64
import io
import json
import os
import pickle
import sys
import time
from pathlib import Path

import numpy as np

os.environ.setdefault("PADDLE_PDX_CACHE_HOME", r"C:\Users\Public\pdxcache")
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "4")

from PIL import Image, ImageOps  # noqa: E402

HERE = Path(__file__).resolve().parent
MODELS = HERE / "models"  # 배포 묶음은 모델을 이 폴더 안에 둔다. 없으면 원래 작업 PC 의 경로를 쓴다
if MODELS.exists():
    CONTEST_SRC = MODELS / "contest_src"
    IMG_REPO = MODELS / "image_models"
    OCR_TOOLS = MODELS / "image_models"
    M2_DIR = MODELS / "m2"
    TFIDF_PKL = MODELS / "model_b1plus_tfidf.pkl"
    KLUE_CKPT = MODELS / "klue_ckpt_s0"
else:
    CONTEST_SRC = Path(r"C:\Users\user\contest-illegal-ad\공모전_최종제출_20261023\개발산출물_찾아핑_광철이\2_소스코드")
    IMG_REPO = Path(r"C:\Users\user\aix_image_ad\posthoc_1119\m3_src\repo\image_models")
    OCR_TOOLS = IMG_REPO.parent / "image_collect" / "tools"
    M2_DIR = Path(r"C:\Users\user\aix_image_ad\H7_received\AIX_H7\models\m2\model")
    TFIDF_PKL = Path(r"C:\Users\user\aix_image_ad\H7_received\AIX_H7\models\model_b1plus_tfidf.pkl")
    KLUE_CKPT = Path(r"D:\models\models\ckpt_s0")

THR = {"b1": 0.922496, "tfidf": 0.296403, "klue": 0.953839, "m2": 0.5903098977202796}
M3_ZONE = (0.05, 0.8)
# 글만 넣었을 때 최종 판정에 쓰는 모델: 글 모델 셋 중 평가셋 F1 이 가장 높은 것(TF-IDF .797 > KLUE .784 > B1 .748)
TEXT_FINAL = "tfidf"
SIDE = 224


def _b64png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _jet(v):
    """0~1 값을 파랑-초록-노랑-빨강 색으로."""
    v = np.clip(v, 0, 1)
    r = np.clip(1.5 - np.abs(4 * v - 3), 0, 1)
    g = np.clip(1.5 - np.abs(4 * v - 2), 0, 1)
    b = np.clip(1.5 - np.abs(4 * v - 1), 0, 1)
    return (np.stack([r, g, b], -1) * 255).astype(np.uint8)


class ImageEngine:
    def __init__(self, log=print):
        self.log = log
        self.ready = False
        self.err = None

    # ---------- 불러오기 ----------
    def load(self):
        t0 = time.time()
        import torch
        from transformers import (AutoModelForSequenceClassification, AutoTokenizer, CLIPImageProcessor,
                                  CLIPVisionModelWithProjection)
        torch.set_num_threads(4)
        self.torch = torch
        # B1: v9n 그대로 (공모전 제출 소스의 판정기)
        sys.path[:0] = [str(CONTEST_SRC / "model2"), str(CONTEST_SRC / "model")]
        import rules4
        self.rules4 = rules4
        self.v9n = pickle.load(open(CONTEST_SRC / "package" / "model_v9n" / "model.pkl", "rb"))
        # B1+ TF-IDF
        self.tfidf = pickle.load(open(TFIDF_PKL, "rb"))
        # B1+ KLUE (ckpt_s0)
        self.tok = AutoTokenizer.from_pretrained(str(KLUE_CKPT))
        self.klue = AutoModelForSequenceClassification.from_pretrained(str(KLUE_CKPT)).eval()
        # M2
        enc = M2_DIR / "clip_encoder"
        self.clip = CLIPVisionModelWithProjection.from_pretrained(str(enc), local_files_only=True).eval()
        self.clip.requires_grad_(False)
        self.proc = CLIPImageProcessor.from_pretrained(str(enc), local_files_only=True)
        p = np.load(M2_DIR / "params.npz")
        self.p = {k: p[k] for k in p.files}
        store = {}

        def hook(_m, _i, o):
            if o.requires_grad:
                o.retain_grad()
                store["a"] = o
        self.clip.vision_model.encoder.layers[-1].layer_norm1.register_forward_hook(hook)
        self.store = store
        # OCR
        sys.path.insert(0, str(OCR_TOOLS))
        import ocr_engines
        self.ocr = ocr_engines.Paddle()
        # M3 (선택)
        self.m3_prompt = (IMG_REPO / "prompts" / "m3_v1.txt").read_text(encoding="utf-8")
        self.ready = True
        self.log(f"이미지 모델 준비 완료 ({time.time() - t0:.1f}초)")

    # ---------- 단계 ----------
    def run_ocr(self, path):
        return self.ocr.run(str(path))

    def score_b1(self, text):
        rows = [{"sid": "img", "i": 0, "parent": -1, "tag": "img", "text": text, "href": "", "f": {}, "lab": {}, "t_skip": 0}]
        ad = self.v9n.ad.score(rows)
        if getattr(self.v9n, "conj_strong", False):
            ad = self.rules4.conj_boost(rows, ad, getattr(self.v9n, "conj_floor", 0.99))
        return float(np.asarray(ad, dtype=float)[0])

    def score_tfidf(self, text):
        s = self.tfidf
        return float(s["lr"].predict_proba(s["vectorizer"].transform([text]))[:, 1][0])

    def score_klue(self, text):
        torch = self.torch
        enc = self.tok([text], truncation=True, max_length=128, return_tensors="pt")
        with torch.no_grad():
            out = self.klue(**enc, output_hidden_states=True)
        prob = float(torch.softmax(out.logits.float(), -1)[0, 1])
        h, m = out.hidden_states[-1].float(), enc["attention_mask"].unsqueeze(-1).float()
        emb = ((h * m).sum(1) / m.sum(1).clamp(min=1)).numpy().astype(np.float16)[0]
        return prob, emb

    def score_m2(self, im, text_emb):
        """M2 점수와 Grad-CAM(7x7, 마지막 CLIP 블록 입력 토큰). infer_m2.py 와 같은 전처리."""
        torch, p = self.torch, self.p
        padded = ImageOps.pad(im, (SIDE, SIDE), method=Image.Resampling.BICUBIC, color="white")
        pix = self.proc(images=[padded], return_tensors="pt")["pixel_values"].requires_grad_(True)
        e = self.clip(pixel_values=pix).image_embeds.double()
        e = e / e.norm(dim=-1, keepdim=True)
        W = torch.tensor(p["coefficients"])
        fi = (e - torch.tensor(p["image_mean"])) / torch.tensor(p["image_scale"]) / np.sqrt(512)
        ft = (text_emb.astype(np.float64) - p["text_mean"]) / p["text_scale"] / np.sqrt(768)
        img_part = fi @ W[:, :512].T
        txt_part = torch.tensor(ft @ p["coefficients"][:, 512:].T + p["intercepts"])
        logit = img_part + txt_part
        score = float(torch.sigmoid(logit).mean())
        logit.mean().backward()
        A = self.store["a"][:, 1:, :].detach().double()
        G = self.store["a"].grad[:, 1:, :].double()
        cam = torch.relu((A * G.mean(1, keepdim=True)).sum(-1))[0].numpy().reshape(7, 7)
        self.clip.zero_grad(set_to_none=True)
        # 그림 쪽·글 쪽 기여(시드 평균 logit)
        contrib = {"image": float(img_part.mean()), "text": float((ft @ p["coefficients"][:, 512:].T).mean()),
                   "bias": float(np.mean(p["intercepts"]))}
        return score, cam, contrib

    def cam_overlay(self, im, cam):
        w, h = im.size
        if w / h >= 1:
            nw, nh = SIDE, max(1, round(SIDE * h / w))
        else:
            nw, nh = max(1, round(SIDE * w / h)), SIDE
        l, t = (SIDE - nw) // 2, (SIDE - nh) // 2
        c = cam / cam.max() if cam.max() > 0 else cam
        big = Image.fromarray((c * 255).astype(np.uint8)).resize((SIDE, SIDE), Image.BILINEAR)
        big = big.crop((l, t, l + nw, t + nh))
        disp = im.copy()
        disp.thumbnail((720, 720))
        heat = np.asarray(big.resize(disp.size, Image.BILINEAR), dtype=float) / 255
        col = _jet(heat)
        base = np.asarray(disp.convert("RGB"), dtype=float)
        a = 0.75 * np.power(heat, 0.8)[..., None] + 0.05
        out = (base * (1 - a) + col * a).astype(np.uint8)
        return _b64png(Image.fromarray(out))

    def ask_m3(self, path, text):
        key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not key:
            return {"ok": False, "error": "no_key"}
        sys.path.insert(0, str(IMG_REPO))
        import yaml
        import m3_claude
        cfg = yaml.safe_load((IMG_REPO / "configs" / "m3.yaml").read_text(encoding="utf-8"))
        media, data, _, _ = m3_claude.encode_image(path, int(cfg.get("max_side", 1568)))
        client = m3_claude.make_client(cfg)
        try:
            return m3_claude.ask(client, cfg, self.m3_prompt, media, data, text)
        except SystemExit as e:
            return {"ok": False, "error": str(e)}

    # ---------- 전체 ----------
    def _text_models(self, text):
        b1 = self.score_b1(text)
        tf = self.score_tfidf(text)
        kl, emb = self.score_klue(text)
        models = [
            {"id": "b1", "name": "B1 · 1차 텍스트 판정기(v9n) 그대로", "input": "글", "score": b1, "thr": THR["b1"]},
            {"id": "tfidf", "name": "B1+ · TF-IDF 재학습", "input": "글", "score": tf, "thr": THR["tfidf"]},
            {"id": "klue", "name": "B1+ · KLUE-RoBERTa 미세조정", "input": "글", "score": kl, "thr": THR["klue"]},
        ]
        return models, emb

    def predict_text(self, text):
        """글만 판정한다(OCR·M2 없이). 이미지 판정과 같은 글 모델 셋·같은 동결 문턱."""
        t0 = time.time()
        models, _ = self._text_models(text)
        for m in models:
            m["pred"] = int(m["score"] >= m["thr"])
        fin = next(m for m in models if m["id"] == TEXT_FINAL)
        n_tok = len(self.tok(text, truncation=False)["input_ids"])
        return {"text": text, "models": models,
                "final": {"pred": fin["pred"], "by": fin["id"], "score": fin["score"], "thr": fin["thr"]},
                "klue_truncated": n_tok > 128, "times": {"total": round(time.time() - t0, 2)}}

    def predict(self, path, use_m3=True):
        t = {}
        t0 = time.time()
        with Image.open(path) as o:
            o.seek(0)
            im = ImageOps.exif_transpose(o).convert("RGB")
        o_res = self.run_ocr(path)
        text = o_res["text"]
        t["ocr"] = time.time() - t0
        t1 = time.time()
        models, emb = self._text_models(text)
        t["text_models"] = time.time() - t1
        t2 = time.time()
        m2, cam, contrib = self.score_m2(im, emb)
        t["m2"] = time.time() - t2
        models.append({"id": "m2", "name": "M2 · 그림(CLIP)+글(KLUE) 결합", "input": "글+그림", "score": m2, "thr": THR["m2"]})
        for m in models:
            m["pred"] = int(m["score"] >= m["thr"])
        lo, hi = M3_ZONE
        in_zone = lo <= m2 < hi
        m3 = {"in_zone": in_zone, "zone": [lo, hi], "asked": False}
        final = {"pred": int(m2 >= THR["m2"]), "by": "M2"}
        if in_zone and use_m3:
            t3 = time.time()
            ans = self.ask_m3(path, text)
            t["m3"] = time.time() - t3
            m3.update(asked=True, answer=ans)
            if ans.get("ok"):
                final = {"pred": int(ans["label"] == "illegal"), "by": "M3", "label": ans["label"],
                         "subtype": ans.get("subtype"), "evidence": ans.get("evidence"), "prob": ans.get("illegal_prob")}
        elif in_zone:
            m3["skipped"] = "M3 꺼짐"
        w, h = im.size
        disp = im.copy()
        disp.thumbnail((720, 720))
        sc = disp.size[0] / w
        boxes = [{"box": [[x * sc, y * sc] for x, y in b["box"]], "text": b["text"], "conf": b["conf"]} for b in o_res["boxes"]]
        t["total"] = time.time() - t0
        return {"text": text, "boxes": boxes, "image": _b64png(disp), "size": [w, h],
                "cam": self.cam_overlay(im, cam), "m2_contrib": contrib, "models": models, "m3": m3,
                "final": final, "times": {k: round(v, 2) for k, v in t.items()}}
