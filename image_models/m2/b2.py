"""B2: frozen pretrained CLIP image embeddings and train-only logistic regression."""
import argparse
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path
import shutil
import subprocess
import warnings

import numpy as np
import pandas as pd
from PIL import Image, ImageOps
from scipy.special import expit
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
import torch
from transformers import CLIPImageProcessor, CLIPVisionModelWithProjection
import yaml

from pipeline import metrics, read_csv, set_seed, write_json

ROOT = Path(__file__).resolve().parents[1]
PRED_COLUMNS = ['image_id', 'score', 'pred', 'model_id', 'config_hash', 'commit']
LABELS = {'illegal', 'legal_ad', 'campaign', 'normal'}


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def load_encoder(directory, device):
    directory = Path(directory).resolve()
    manifest = json.loads((directory / 'encoder_manifest.json').read_text())
    if not manifest.get('pretrained'):
        raise ValueError('A real pretrained encoder is required; random initialization is forbidden')
    for name, expected in manifest['files'].items():
        if Path(name).name != name or digest(directory / name) != expected:
            raise ValueError(f'Encoder hash mismatch: {name}')
    model = CLIPVisionModelWithProjection.from_pretrained(directory, local_files_only=True)
    model.requires_grad_(False).eval().to(device)
    processor = CLIPImageProcessor.from_pretrained(directory, local_files_only=True)
    return model, processor, manifest


@torch.inference_mode()
def embeddings(table, image_root, model, processor, batch_size, device):
    if table.empty or batch_size < 1:
        raise ValueError('Nonempty image inputs and positive batch size required')
    values = []
    side = int(processor.crop_size['height'])
    for start in range(0, len(table), batch_size):
        images = []
        for file in table.iloc[start:start + batch_size].file:
            with Image.open(Path(image_root) / file) as original:
                image = ImageOps.exif_transpose(original).convert('RGB')
                # Preserve the entire banner before CLIP's normal preprocessing.
                images.append(ImageOps.pad(image, (side, side), method=Image.Resampling.BICUBIC, color='white'))
        pixels = processor(images=images, return_tensors='pt')['pixel_values'].to(device)
        vectors = model(pixel_values=pixels).image_embeds
        norm = vectors.norm(dim=-1, keepdim=True)
        if torch.any(norm <= 0) or not torch.isfinite(vectors).all():
            raise ValueError('Invalid image embeddings')
        values.append((vectors / norm).cpu().numpy().astype(np.float32))
        print(f'embeddings {min(start + batch_size, len(table))}/{len(table)}', flush=True)
    return np.concatenate(values)


def load_training_inputs(meta_path, split_path, image_root):
    meta, split = read_csv(meta_path), read_csv(split_path)
    if not {'split', 'group_id'}.issubset(split.columns):
        raise ValueError('Split requires split and group_id')
    if not set(split.split).issubset({'train', 'val', 'test'}) or split.group_id.eq('').any():
        raise ValueError('Invalid split/group values')
    available = split[split.split.isin(['train', 'val'])].copy()
    # The official split may list held-out test IDs, but their images/labels must not be supplied.
    if set(meta.image_id) != set(available.image_id):
        raise ValueError('Provide exactly the train/val images and labels; no test inputs or missing IDs')
    if not {'file', 'label'}.issubset(meta.columns) or not set(meta.label).issubset(LABELS):
        raise ValueError('Require file and v1 labels: illegal/legal_ad/campaign/normal')
    if 'unsure' not in meta:
        meta['unsure'] = '0'
    if not set(meta.unsure).issubset({'0', '1'}):
        raise ValueError('unsure must be 0 or 1')
    # H4 meta_trainval already contains split/group_id. Validate redundant columns
    # by ID before dropping them; otherwise merge creates split_x/split_y.
    for column in ['split', 'group_id']:
        if column in meta:
            grouped = meta[['image_id', column]].merge(
                available[['image_id', column]], on='image_id',
                suffixes=('_meta', '_split'), validate='one_to_one')
            if not grouped[column + '_meta'].equals(grouped[column + '_split']):
                raise ValueError(f'Conflicting metadata and split {column}')
            meta = meta.drop(columns=column)
    table = meta.merge(available[['image_id', 'split', 'group_id']], on='image_id', validate='one_to_one')
    if set(table.loc[table.split == 'train', 'group_id']) & set(table.loc[table.split == 'val', 'group_id']):
        raise ValueError('Train/validation group leakage')
    hashes = []
    for _, row in table.iterrows():
        path = Path(image_root) / row.file
        actual = digest(path)
        if 'sha256' in table and row.sha256 and row.sha256 != actual:
            raise ValueError(f'Image hash mismatch: {row.image_id}')
        hashes.append(actual)
    table['actual_sha256'] = hashes
    if set(table.loc[table.split == 'train', 'actual_sha256']) & set(table.loc[table.split == 'val', 'actual_sha256']):
        raise ValueError('Identical image leakage')
    for name in ['train', 'val']:
        part = table[(table.split == name) & (table.unsure == '0')]
        if part.label.eq('illegal').nunique() != 2:
            raise ValueError(f'{name} requires both classes after unsure exclusion')
    return table


def choose_threshold(y, score):
    # Evaluate tied score blocks in one sort rather than calling sklearn once per
    # threshold. Store a cut between adjacent scores to avoid placing it exactly
    # on one prediction, where tiny inference rounding can flip a decision.
    y, score = np.asarray(y, dtype=int), np.asarray(score, dtype=np.float64)
    if y.ndim != 1 or score.shape != y.shape or not len(y) or not np.isfinite(score).all():
        raise ValueError('Invalid threshold inputs')
    if not set(np.unique(y)).issubset({0, 1}) or (score < 0).any() or (score > 1).any():
        raise ValueError('Expected binary labels and probability scores')
    order = np.argsort(-score, kind='stable')
    sorted_score, sorted_y = score[order], y[order]
    ends = np.r_[np.flatnonzero(np.diff(sorted_score)), len(score) - 1]
    tp = np.cumsum(sorted_y)[ends]
    denominator = (ends + 1) + y.sum()
    f1 = np.divide(2 * tp, denominator, out=np.zeros(len(ends), dtype=float), where=denominator != 0)
    end = int(ends[int(np.argmax(f1))])  # Highest decision cut wins an F1 tie.
    if end == len(score) - 1:
        return 0.0
    upper, lower = float(sorted_score[end]), float(sorted_score[end + 1])
    midpoint = lower + (upper - lower) / 2
    return midpoint if midpoint > lower else upper


def export_csv(path, ids, score, artifact, model_id=None, threshold=None):
    threshold = artifact['threshold'] if threshold is None else threshold
    out = pd.DataFrame({'image_id': np.asarray(ids, dtype=str), 'score': score,
                        'pred': (score >= threshold).astype(int),
                        'model_id': model_id or artifact['model_id'],
                        'config_hash': artifact['config_hash'], 'commit': artifact['commit']})
    out.to_csv(path, index=False, float_format='%.17g')


def classifier_scores(features, coefficients, intercepts):
    x = np.asarray(features, dtype=np.float64)
    return expit(x @ coefficients.T + intercepts).mean(axis=1)


def train(args):
    config_path = Path(args.config).resolve()
    root = config_path.parent.parent
    config = yaml.safe_load(config_path.read_text())
    if config.get('purpose') not in {'pipeline_check_only', 'formal_train_val'}:
        raise ValueError('Explicit purpose required')
    if config['preprocessing'] != 'letterbox_white_then_clip':
        raise ValueError('Unsupported preprocessing')
    seeds = config['seeds']
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError('Seeds must be nonempty and unique')
    set_seed(seeds[0], config['num_threads'])
    table = load_training_inputs(root / config['meta'], root / config['split'], root / config['image_root'])
    output = root / config['output']
    if output.exists():
        raise ValueError(f'Output already exists: {output}')
    device = torch.device(config['device'])
    encoder_path = root / config['encoder']
    encoder, processor, encoder_manifest = load_encoder(encoder_path, device)
    output.mkdir(parents=True)
    shutil.copy2(config_path, output / 'config.yaml')
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    encoder_hash = digest(encoder_path / 'encoder_manifest.json')
    feature = embeddings(table, root / config['image_root'], encoder, processor, config['batch_size'], device)
    if feature.shape[1] != encoder_manifest['embedding_dim']:
        raise ValueError('Unexpected embedding dimension')
    np.savez_compressed(output / 'embeddings.npz', image_id=table.image_id.to_numpy(dtype=str),
                        embeddings=feature, image_sha256=table.actual_sha256.to_numpy(dtype=str),
                        encoder_manifest_sha256=np.array(encoder_hash))
    table[['image_id', 'split', 'group_id', 'unsure', 'actual_sha256']].to_csv(output / 'feature_index.csv', index=False)
    tr = ((table.split == 'train') & (table.unsure == '0')).to_numpy()
    va = ((table.split == 'val') & (table.unsure == '0')).to_numpy()
    y = table.label.eq('illegal').to_numpy(dtype=int)
    x = feature.astype(np.float64)
    options = config['classifier']
    commit = 'unversioned'
    try:
        tracked = subprocess.run(['git', '-C', str(root), 'ls-files', '--error-unmatch', 'src/b2.py'], capture_output=True)
        dirty = subprocess.run(['git', '-C', str(root), 'diff', '--quiet', 'HEAD', '--', 'src/b2.py', 'src/pipeline.py'], capture_output=True)
        if tracked.returncode == dirty.returncode == 0:
            commit = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        pass
    artifact = {'schema_version': 1, 'model_id': config['model_id'], 'config_hash': config_hash,
                'commit': commit, 'purpose': config['purpose'], 'encoder_manifest_sha256': encoder_hash,
                'encoder': encoder_manifest, 'embedding_dim': feature.shape[1],
                'preprocessing': config['preprocessing'], 'normalization': 'L2',
                'threshold': 0.5, 'score_definition': 'mean of per-seed illegal predict_proba',
                'source_sha256': {name: digest(Path(__file__).parent / name) for name in ['b2.py', 'pipeline.py']}}
    records, coefficients, intercepts, seed_metrics = [], [], [], []
    for seed in seeds:
        best = None
        for c in options['C_candidates']:
            clf = LogisticRegression(C=float(c), solver='lbfgs', class_weight=options['class_weight'],
                                     max_iter=options['max_iter'], tol=options['tolerance'], random_state=seed)
            with warnings.catch_warnings():
                warnings.simplefilter('error', ConvergenceWarning)
                clf.fit(x[tr], y[tr])
            score = clf.predict_proba(x[va])[:, list(clf.classes_).index(1)]
            threshold = choose_threshold(y[va], score)
            result = metrics(y[va], score, threshold)
            records.append({'seed': seed, 'C': float(c), **result})
            rank = (result['pr_auc'], result['f1'], -float(c))
            if best is None or rank > best[0]:
                best = (rank, clf, score, result, float(c))
        _, clf, score, result, c = best
        coefficients.append(clf.coef_[0].copy())
        intercepts.append(float(clf.intercept_[0]))
        saved_score = classifier_scores(x[va], clf.coef_, clf.intercept_)
        if not np.allclose(score, saved_score, atol=1e-12, rtol=0):
            raise RuntimeError('Portable classifier does not match sklearn predict_proba')
        seed_metrics.append({'seed': seed, 'C': c, **result})
        export_csv(output / f'pred_B2_s{seed}_val.csv', table.loc[va, 'image_id'], score, artifact,
                   model_id=f'B2_s{seed}', threshold=result['threshold'])
    coefficients, intercepts = np.stack(coefficients), np.asarray(intercepts)
    mean_score = classifier_scores(feature[va], coefficients, intercepts)
    artifact['threshold'] = choose_threshold(y[va], mean_score)
    artifact['seeds'] = seeds
    artifact['selected_C'] = [row['C'] for row in seed_metrics]
    np.savez_compressed(output / 'classifier.npz', coefficients=coefficients, intercepts=intercepts)
    artifact['classifier_sha256'] = digest(output / 'classifier.npz')
    write_json(output / 'artifact.json', artifact)
    export_csv(output / f'pred_{config["model_id"]}_val.csv', table.loc[va, 'image_id'], mean_score, artifact)
    pd.DataFrame(records).to_csv(output / 'selection_log.csv', index=False)
    summary = {name: {'mean': float(np.mean([m[name] for m in seed_metrics])),
                      'std': float(np.std([m[name] for m in seed_metrics]))}
               for name in ['precision', 'recall', 'f1', 'pr_auc']}
    report = {'purpose': config['purpose'], 'train_n': int(tr.sum()), 'val_n': int(va.sum()),
              'unsure_excluded': int((table.unsure == '1').sum()), 'test_evaluated': False,
              'embedding_shape': list(feature.shape), 'encoder_frozen': all(not p.requires_grad for p in encoder.parameters()),
              'encoder_revision': encoder_manifest['revision'], 'per_seed': seed_metrics,
              'mean_std': summary, 'ensemble_val': metrics(y[va], mean_score, artifact['threshold']),
              'selection_rule': 'validation PR-AUC, then F1, then lower C; threshold by validation F1',
              'determinism_note': 'lbfgs is deterministic; changing random_state alone can yield identical fits and zero std',
              'config_hash': config_hash, 'split_sha256': digest(root / config['split']),
              'meta_sha256': digest(root / config['meta']), 'device': str(device),
              'plan_ab': 'not_recorded_in_handoff', 'source_sha256': artifact['source_sha256'],
              'warning': 'Temporary synthetic validation is not official performance.' if config['purpose'] == 'pipeline_check_only' else ''}
    write_json(output / 'metrics.json', report)
    (output / 'source').mkdir()
    for name in ['b2.py', 'pipeline.py']:
        shutil.copy2(Path(__file__).parent / name, output / 'source' / name)
    packages = ['torch', 'transformers', 'huggingface-hub', 'safetensors', 'numpy', 'pandas', 'Pillow', 'scipy', 'scikit-learn', 'PyYAML']
    (output / 'requirements-lock.txt').write_text('\n'.join(f'{p}=={metadata.version(p)}' for p in packages) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


def infer(args):
    artifact_dir, encoder_dir = Path(args.artifact).resolve(), Path(args.encoder).resolve()
    artifact = json.loads((artifact_dir / 'artifact.json').read_text())
    if digest(encoder_dir / 'encoder_manifest.json') != artifact['encoder_manifest_sha256']:
        raise ValueError('Encoder differs from the trained classifier')
    if digest(artifact_dir / 'classifier.npz') != artifact['classifier_sha256']:
        raise ValueError('Classifier hash mismatch')
    table = read_csv(args.meta)
    if 'file' not in table:
        raise ValueError('Inference input requires file')
    # Strip labels and metadata before any feature extraction.
    table = table[['image_id', 'file']]
    out = Path(args.out)
    if out.exists() or (args.features_out and Path(args.features_out).exists()):
        raise ValueError('Output exists; refusing overwrite')
    set_seed(0, args.num_threads)
    device = torch.device(args.device)
    encoder, processor, _ = load_encoder(encoder_dir, device)
    features = embeddings(table, args.image_root, encoder, processor, args.batch_size, device)
    with np.load(artifact_dir / 'classifier.npz', allow_pickle=False) as data:
        coefficients, intercepts = data['coefficients'], data['intercepts']
    if features.shape[1] != artifact['embedding_dim'] or coefficients.shape[1] != features.shape[1]:
        raise ValueError('Embedding dimensions differ')
    score = classifier_scores(features, coefficients, intercepts)
    if not np.isfinite(score).all():
        raise ValueError('Invalid scores')
    out.parent.mkdir(parents=True, exist_ok=True)
    export_csv(out, table.image_id, score, artifact)
    if args.features_out:
        feature_out = Path(args.features_out)
        feature_out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(feature_out, image_id=table.image_id.to_numpy(dtype=str), embeddings=features,
                            image_sha256=np.array([digest(Path(args.image_root) / f) for f in table.file]),
                            encoder_manifest_sha256=np.array(artifact['encoder_manifest_sha256']))
    print(f'Saved {len(table)} B2 predictions: {out}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('train')
    p.add_argument('--config', required=True)
    p.set_defaults(run=train)
    p = sub.add_parser('infer')
    for key in ['artifact', 'encoder', 'meta', 'image-root', 'out']:
        p.add_argument('--' + key, required=True)
    p.add_argument('--features-out')
    p.add_argument('--device', default='cpu')
    p.add_argument('--batch-size', type=int, default=8)
    p.add_argument('--num-threads', type=int, default=2)
    p.set_defaults(run=infer)
    args = parser.parse_args()
    args.run(args)


if __name__ == '__main__':
    main()
