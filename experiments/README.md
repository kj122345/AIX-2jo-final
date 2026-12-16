# 발표 실험 (2026-11)

텍스트 판정기 v9n 과 이미지 판정기 M2 를 기준선 셋(B0 · B1 · B2)과 비교하고, 요소를 하나씩 빼고 더하고(ablation), 오류를 유형 · 슬라이스로 나누고, 약점 하나에 개선 루프를 돌린 실험이다. 기존 탐지 코드와 데이터는 고치지 않고 불러 쓰기만 한다. 해석과 한계는 [`결과정리.md`](결과정리.md), 개선 루프는 [`개선루프.md`](개선루프.md), 지난 실패 8건의 정리는 [`실패기록.md`](실패기록.md) 에 있다.

## 결과 요약

값은 fold seed 5개의 평균이고, 차이는 같은 seed 끼리 짝지은 F1 차이와 95% 구간이다.

| 무엇 | 결과 |
|---|---|
| 이미지: M2 대 B2(TF-IDF), 같은 튜닝 예산 | F1 0.9129 대 0.8581, **+0.0548 ± 0.0154 (올림)** |
| 이미지: M2 대 글만 쓴 KLUE 기준선, 같은 튜닝 예산 | **+0.0534 ± 0.0131 (올림)**. KLUE 기준선 0.8595 와 TF-IDF 기준선 0.8581 은 가를 수 없음 |
| 이미지 ablation | 글 갈래 빼기 -0.059, 이미지 갈래 빼기 -0.053 (둘 다 내림). R_hard 학습 · 여백 채우기는 확인 못 함, seed 앙상블 3 은 차이 0 |
| 텍스트: v9n 대 B1(v2 꼴), 개발 데이터 그대로 | 0.6203 대 0.6411, -0.0208 ± 0.0082 (내림) |
| 텍스트: 격자 8개 -> 20개 | B2 -0.0041, v9n 튜닝 +0.0017 (둘 다 확인 못 함). v9n 튜닝 - B2 는 -0.0196 ± 0.0158 로 8개일 때와 방향이 같다 |
| 텍스트: 채점 fold 깊이 +3 · +10 | B1 0.4294 · 0.0902, B2 0.4108 · 0.1143, v9n 0.6203 그대로 (v9n 은 깊이 특징을 쓰지 않는다) |
| 텍스트: 깊이 단서를 뺀 기준선과 같은 예산 비교 | v9n 튜닝 - B2 깊이 뺌 = **+0.0221 ± 0.0108 (올림)** |
| 텍스트 개선 루프(갈래 낱말 없는 광고 문장) | 개입 둘 다 측정 전 채택 규칙(공공기관 오탐 상한)에 걸려 기각 |
| 텍스트: API 2차 판정 있음 대 없음(Haiku 5.5) | F1 0.6485 대 0.6203, **+0.0281 ± 0.0089 (올림)**. 갈래 낱말 없는 정답 재현 +0.100, 공공기관 오탐 17 -> 1 |
| 텍스트 개선 루프 2차(API 판의 화면 밖 숨김) | 놓친 OF 정답의 80% 가 보고 위치 오류. 동점 가르기 I3 는 TR 재현 -0.021 로 기각, OF 에만 쓴 I4 는 F1 +0.0067 ± 0.0022 로 규칙 통과(I3 결과를 보고 고른 개입이라 조건 있는 채택) |
| 이미지: M3(Opus 5.5 재확인) 대 M2 | F1 0.9667 대 0.9135, **+0.0532 ± 0.0135 (올림)**. 성인 광고 재현 0.454 -> 0.917 |

![깊이 밀기](figures/2_깊이_밀기.png)

![API 있음 없음](figures/9_API_있음_없음.png)

그림 10장은 [`figures/`](figures/) 에 있다. `python make_figures.py` 가 `results/` 의 CSV 에서 다시 그린다.

## 공통 규칙

| 항목 | 정한 것 |
|---|---|
| 주 지표 | **F1(불법 클래스)**. 텍스트는 정답 요소 단위(엄격 맞춤의 재현 · 정밀로 낸 F1), 이미지는 이미지 단위. 모든 표의 첫 열이고 「올림 · 내림 · 확인 못 함」 판정도 F1 로만 한다. 엄격 점수 · 관대 점수 · PR-AUC 는 보조 |
| 튜닝 예산 | 고르는 일은 전부 fold 안에서 한다. 텍스트: 바깥 fold 마다 학습 몫 안의 fold 하나를 떼어 격자 8개(`model/train.py` 의 GRID) x 기법별 문턱을 F1 로 고르고 다시 학습. B2 와 「v9n 튜닝」에 똑같이 준다. 이미지: TF-IDF(B2)와 「M2 튜닝」 모두 C 후보 7개를 학습 fold 안 그룹 3겹 F1 로 고른다 |
| 해당 없음 | 위치 방식(RoPE · ALiBi 등), weight tying, 파라미터 수 맞추기는 Transformer 전용이라 판정기 구조가 달라 해당 없음 |
| 반복 | fold seed 1\~5. 모델 seed 는 고정이고 흩어짐은 분할에서 잰다 |
| 텍스트 분할 | fold 0(HUB 업자 고정분 155건, 항상 학습)은 그대로, 나머지 5,139건을 「업자 · 문구 묶음 + 사이트」 단위로 5겹. 채점 대상 5,139건 |
| 이미지 분할 | 확실 라벨 6,782장을 출처 그룹(group_id) 단위 StratifiedGroupKFold 5겹 |
| 보고 | 평균 ± 95% 구간(t 분포). 조건 간 비교는 같은 seed 끼리 짝지은 차이 |
| 판정 | 차이의 구간이 0 을 포함하면 「확인 못 함」. 「효과 없음」으로 쓰지 않는다 |
| 재현 확인 | 기존 분할(folds_B, seed 0)에서 v9n 이 관대 0.6434 · 엄격 0.6011 로 기존 기록과 같게 나온다 |
| API | 기준선 · ablation · 개선 루프는 API 없는 판정기끼리 비교한다. API 는 있음 / 없음 비교 하나로 따로 잰다(판정기 학습 · 문턱은 그대로, 제출 설정 그대로: 텍스트 v2x Haiku 5.5, 이미지 M3 Opus 5.5 구간 [0.05, 0.8)). 같은 글 · 이미지의 답은 한 번만 묻고 모든 seed 에 같이 쓴다 |

## 데이터

> 제출 저장소에는 아래 파일 중 `dev_data/splits/`, `results/img/*.npz`, `image_models/runs/b1/` 만 들어 있다. 불법광고 원문이 든 `model/cache/features.jsonl` 과 Claude 답 캐시는 팀이 따로 보관한다. `AIX_V2_DIR` 는 저장소 루트로 준다. 이미지 원본과 M2 가중치는 없다.

- 텍스트: 공모전 개발 데이터(`v2_20261017/dev_data` 의 features.jsonl · folds_B.csv · pool.csv)와 `model` · `model2` 코드. 경로는 환경변수 `AIX_V2_DIR` 로 바꾼다. 평가 몫(봉인 시험셋)은 어느 코드도 읽지 않는다.
- 이미지: H4 학습 · 검증 7,001장(`H4_trainval`), M2 동결 모델, `image_models/runs/b1` 의 B1 점수. 이미지 평가셋은 읽지 않는다.
- 저장소 규칙대로 이미지 · 수집 원문 · 임베딩 · OOF 예측(`results/*/oof/`, `*.npz`)은 올리지 않았다. 올린 것은 조건별 지표(`runs.csv`)와 요약 표 · 오류 분석 집계다.

## 실행 순서

### 텍스트 (`text/`)

```
cd text
python text_exp.py check                 # 재현 확인(1회, 약 5분)
python text_exp.py folds                 # fold 크기 확인
python text_exp.py baseline --jobs 4     # B0 · B1 · B2(중첩 튜닝) · v9n · v9n 튜닝 x seed 5
python text_exp.py ablation --jobs 4     # 24조건 x seed 5 = 120회
python text_exp.py shift --jobs 4        # 깊이 밀기: B1 · B2 · v9n · 깊이 뺀 기준선, 채점 fold depth +3 · +10
python text_exp.py grid20 --jobs 4       # B2 · v9n 튜닝을 격자 20개(C 0.5~8 x 학습률 2 x 잎 수 2)로
python text_exp.py loop --jobs 4         # 개선 루프 개입(개선루프.md)
python text_exp.py gov                   # 조건마다 공공기관 A · B 오탐 수
python summarize.py                      # 요약 표(results/text/summary_*.md)
python errors.py --cond v9n              # 오류 유형 · 슬라이스
python loop_slices.py                    # 개선 루프 슬라이스 비교
python text_api.py --dry-run             # API 있음: 물을 글 수 · 예상 비용
python text_api.py                       # API 있음(제출 v2x, Haiku 5.5) x seed 5 + 공공기관 오탐
python loop2_diag.py                     # 개선 루프 2차 진단: API 판이 놓친 OF 정답의 행방
python loop2_diag.py position           # 보고 위치 오류의 묶음 관계
python loop2.py                          # 개입 I3(동점을 판정기 점수로, OF · TR)
python loop2.py --of-only                # 개입 I4(OF 만)
```

중간에 끊겨도 같은 명령을 다시 주면 이미 끝난 (조건, seed)는 건너뛴다. `run_all.ps1` 은 이미지 -> 텍스트 차례로 전부 돌린다.

텍스트 ablation 요소 12개: 글자 n-gram, 언어와 무관한 단서, 공공기관 음성 학습, 연락처 지운 사본, 글자 정규화, UI 거르개, 갈래 사전 adlex2, 규칙 S, hg2, 깨진 글자 거르기, 조합형 자모 문턱, 번호 기호 HG 제외.
- 빼기: v9n 에서 하나씩(12)
- 더하기: 「바탕」(글자 n-gram + 단서만 켠 판정기)에 하나씩(10, 바탕에 이미 있는 두 요소는 뺌)
- 문턱은 v8c\~v9n 문턱으로 고정한다. 조건마다 문턱을 다시 고르려면 `--repick`

### 이미지 (`img/`)

```
cd img
python embed_clip.py --mode pad          # CLIP 임베딩(torch 가 든 환경, 모드마다 약 20분)
python embed_clip.py --mode resize
python img_exp.py check_embed            # 내 임베딩이 M2 와 같은 전처리인지 대조
# KLUE 글 임베딩: colab/klue_oof.ipynb 를 Colab L4 에서 -> results/img/klue_oof.npz
python img_exp.py baseline
python img_exp.py ablation
python img_exp.py summary
python img_exp.py errors --cond M2
python img_m3.py --dry-run               # API 있음(M3): 물을 장수 · 예상 비용
python img_m3.py                         # M3(Opus 5.5) x seed 5
```

M2 의 글 갈래는 제출 모델과 같은 KLUE 임베딩이 주 결과다(`colab/klue_oof.ipynb` 로 만든 출처 그룹 5겹 OOF, 임베딩 파일은 올리지 않음). `klue_oof.npz` 가 없으면 글 갈래를 TF-IDF+SVD 로 두고 조건 이름에 「(글 TF-IDF)」를 붙인다. 이 판도 참고로 `results/img/` 에 같이 있다(`--text tfidf`).

이미지 기준선에는 글 KLUE 임베딩만 쓴 「KLUE (글만)」도 있다(TF-IDF 기준선과 같은 설정). 이미지 ablation: 글 갈래, 이미지 갈래, 여백 채우기(늘리기로 바꿈), R_hard 학습(빼기 · 더하기), C 값 0.1 · 1 · 100, class_weight, 글 입력 KLUE 대 TF-IDF, seed 앙상블 3.

## 재지 못한 것과 이유

| 항목 | 이유 |
|---|---|
| 이미지 「사이트당 100장 상한」 | 상한으로 뺀 이미지 5,025장을 11-06 에 지워 다시 잴 수 없다 |
| 텍스트 오류 유형 「크롤러 놓침」 | 개발 데이터는 표본마다 후보 요소가 이미 뽑혀 있어 생기지 않는다(0건). 실제 사이트 정답이 있어야 잴 수 있다 |

## 파일

| 경로 | 내용 |
|---|---|
| `text/xp_common.py` | 데이터 읽기, fold seed 분할, 채점(F1 · 엄격 · 관대), 평균 ± 구간 |
| `text/text_exp.py` | 조건 정의와 실행(baseline · ablation · shift · grid20 · loop · gov) |
| `text/loop2_diag.py` · `loop2.py` | 개선 루프 2차 진단과 개입(API 캐시만 쓰고 새로 묻지 않음) |
| `text/summarize.py` · `errors.py` · `loop_slices.py` | 요약 표, 오류 유형 · 슬라이스, 개선 루프 슬라이스 |
| `img/img_exp.py` | 이미지 조건 정의 · 실행 · 요약 · 오류 분석 |
| `img/embed_clip.py` · `klue_oof_colab.py` | CLIP 임베딩, KLUE OOF 임베딩(Colab) |
| `text/text_api.py` · `img/img_m3.py` | API 있음 / 없음(답 캐시는 광고 문구 · 판정 근거가 들어 있어 올리지 않음) |
| `results/text/runs.csv` · `results/img/runs.csv` | 한 줄 = 조건 x seed |
| `results/text/summary_*.md` · `pair_*.md` · `results/img/summary.md` | 요약 표, 두 조건 짝 비교 |
| `results/*/errors_*.csv` · `results/text/gov.csv` · `loop_slices.md` | 오류 분석 집계, 공공기관 오탐, 개선 루프 |
| `figures/*.png` | 발표 그림 10장 |
