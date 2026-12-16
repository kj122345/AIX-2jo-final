"""Offline image-classification pipeline check; not a B2/M1/M2 experiment."""
import argparse
import hashlib
import json
import random
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageEnhance, ImageOps
import torch
from torch import nn
from torch.utils.data import DataLoader, Dataset
import yaml
from sklearn.metrics import average_precision_score, precision_recall_fscore_support

ROOT = Path(__file__).resolve().parents[1]
LABELS = {'불법광고': 'illegal', '합법 광고': 'legal_ad', '계도': 'campaign'}
PRED_COLUMNS = ['image_id', 'score', 'pred', 'model_id', 'config_hash', 'commit']


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def read_csv(path):
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    if 'image_id' not in table or table.image_id.eq('').any() or table.image_id.duplicated().any():
        raise ValueError(f'Empty/missing/duplicate image_id: {path}')
    return table


def set_seed(seed, threads):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.set_num_threads(threads)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.use_deterministic_algorithms(True)
    torch.backends.cudnn.benchmark = False


class Images(Dataset):
    def __init__(self, table, root, size, augment=False):
        self.table = table.reset_index(drop=True)
        self.root, self.size, self.augment = Path(root), size, augment
        if 'file' not in table:
            raise ValueError('Image input requires file column')
        if any(not (self.root / f).is_file() for f in table.file):
            raise ValueError('Missing image file')

    def __len__(self):
        return len(self.table)

    def __getitem__(self, index):
        row = self.table.iloc[index]
        with Image.open(self.root / row.file) as original:
            im = ImageOps.exif_transpose(original).convert('RGB')
            im = ImageOps.pad(im, (self.size, self.size), method=Image.Resampling.BILINEAR, color=(255, 255, 255))
            if self.augment:
                # Keep text orientation; do not flip or crop away the ad message.
                im = ImageEnhance.Brightness(im).enhance(random.uniform(0.9, 1.1))
            array = np.array(im, dtype=np.float32, copy=True) / 255.0
        x = torch.from_numpy(array).permute(2, 0, 1)
        y = float(row.label == 'illegal') if 'label' in self.table else -1.0
        return x, torch.tensor(y, dtype=torch.float32)


class TinyCNN(nn.Module):
    def __init__(self):
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv2d(3, 12, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(12, 24, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
            nn.Conv2d(24, 32, 3, padding=1), nn.ReLU(), nn.AdaptiveAvgPool2d(1))
        self.head = nn.Linear(32, 1)

    def forward(self, x):
        return self.head(self.features(x).flatten(1)).squeeze(1)


def loader(table, image_root, size, batch_size, shuffle=False, augment=False):
    return DataLoader(Images(table, image_root, size, augment), batch_size=batch_size,
                      shuffle=shuffle, num_workers=0)


@torch.inference_mode()
def predict(model, data, device):
    model.eval()
    values = [torch.sigmoid(model(x.to(device))).cpu().numpy() for x, _ in data]
    if not values:
        raise ValueError('No images to predict')
    score = np.concatenate(values)
    if not np.isfinite(score).all():
        raise ValueError('Non-finite prediction')
    return score


def metrics(y, score, threshold):
    p, r, f, _ = precision_recall_fscore_support(y, score >= threshold, average='binary', zero_division=0)
    return {'n': len(y), 'n_positive': int(y.sum()), 'precision': float(p), 'recall': float(r),
            'f1': float(f), 'pr_auc': float(average_precision_score(y, score)), 'threshold': threshold}


def save_predictions(path, table, score, artifact):
    out = pd.DataFrame({'image_id': table.image_id, 'score': score,
                        'pred': (score >= artifact['threshold']).astype(int),
                        'model_id': artifact['model_id'], 'config_hash': artifact['config_hash'],
                        'commit': artifact['commit']})
    out.to_csv(path, index=False, float_format='%.10g')


def prepare(args):
    source_meta = Path(args.source_meta).resolve()
    source_root = Path(args.source_root).resolve()
    output = ROOT / 'data_smoke'
    if output.exists():
        raise ValueError('data_smoke already exists; keep it or choose a fresh project copy')
    table = read_csv(source_meta)
    table = table[table.label.isin(['불법광고', '합법 광고', '계도'])].copy()
    if 'family_id' not in table or table.family_id.eq('').any():
        raise ValueError('Synthetic family_id is required for this temporary split')
    counts = table.groupby(['family_id', 'label']).size().unstack(fill_value=0)
    eligible = sorted(counts.index[(counts.min(axis=1) >= 4) & (counts.gt(0).sum(axis=1) == 3)])
    if len(eligible) < 8:
        raise ValueError('Need at least 8 synthetic families with 4 images per label')
    rng = np.random.default_rng(42)
    groups = list(rng.choice(eligible, 8, replace=False))
    pieces = []
    for family in groups:
        for label in ['불법광고', '합법 광고', '계도']:
            candidates = table[(table.family_id == family) & (table.label == label)]
            pieces.append(candidates.sample(n=4, random_state=42))
    chosen = pd.concat(pieces).reset_index(drop=True)
    (output / 'images').mkdir(parents=True)
    rows = []
    for _, row in chosen.iterrows():
        source = source_root / row.file
        filename = row.image_id + source.suffix.lower()
        if Path(filename).name != filename:
            raise ValueError('Unsafe image_id')
        relative = 'images/' + filename
        shutil.copy2(source, output / relative)
        rows.append({'image_id': row.image_id, 'file': relative, 'label': LABELS[row.label],
                     'unsure': '0', 'subtype': '', 'site_type': 'synthetic_smoke',
                     'source_family': row.family_id,
                     'sha256': sha(source), 'source_file': str(source),
                     'label_status': 'temporary_original_synthetic_label_not_v1_adjudicated'})
    meta = pd.DataFrame(rows)
    split = meta[['image_id']].copy()
    split['group_id'] = 'family_' + meta.source_family
    split['split'] = np.where(chosen.family_id.isin(groups[:6]), 'train', 'val')
    split = split[['image_id', 'split', 'group_id']]
    meta.to_csv(output / 'meta.csv', index=False)
    split.to_csv(output / 'split_smoke.csv', index=False)
    val = meta[meta.image_id.isin(split.loc[split.split == 'val', 'image_id'])]
    val[['image_id', 'file']].to_csv(output / 'inference_input_unlabeled.csv', index=False)
    report = {'purpose': 'pipeline_check_only', 'official_h4_h5_data': False,
              'plan_ab': 'not_recorded_in_handoff', 'source_meta': str(source_meta),
              'source_meta_sha256': sha(source_meta), 'seed': 42,
              'n': len(meta), 'split_counts': split.split.value_counts().to_dict(),
              'label_counts': meta.label.value_counts().to_dict(),
              'train_families': groups[:6], 'val_families': groups[6:],
              'warning': 'Temporary synthetic labels are not official v1 ground truth. No test split is created.'}
    write_json(output / 'manifest.json', report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def train(args):
    config_path = Path(args.config).resolve()
    config = yaml.safe_load(config_path.read_text())
    if config.get('purpose') != 'pipeline_check_only':
        raise ValueError('This tiny CNN implementation is for pipeline checks only')
    set_seed(config['seed'], config['num_threads'])
    root = config_path.parent.parent
    meta, split = read_csv(root / config['meta']), read_csv(root / config['split'])
    if set(meta.image_id) != set(split.image_id):
        raise ValueError('Meta/split IDs must match exactly')
    if not set(split.split).issubset({'train', 'val'}):
        raise ValueError('Smoke training must not receive an evaluation/test split')
    if not set(meta.label).issubset({'illegal', 'legal_ad', 'campaign', 'normal'}):
        raise ValueError('Unknown label')
    table = meta.merge(split, on='image_id', suffixes=('_meta', ''))
    table = table[table.unsure != '1'].copy()
    tr, va = table[table.split == 'train'], table[table.split == 'val']
    if set(tr.group_id) & set(va.group_id):
        raise ValueError('Group leakage')
    if 'sha256' in table and set(tr.sha256) & set(va.sha256):
        raise ValueError('Identical image leakage')
    for name, part in [('train', tr), ('val', va)]:
        if part.empty or part.label.eq('illegal').nunique() != 2:
            raise ValueError(f'{name} requires positive and negative examples')
    image_root = root / config['image_root']
    for _, row in meta.iterrows():
        if 'sha256' in meta and sha(image_root / row.file) != row.sha256:
            raise ValueError(f'Image hash mismatch: {row.image_id}')
    output = root / config['output']
    if output.exists():
        raise ValueError(f'Run already exists: {output}; change output and experiment_id')
    output.mkdir(parents=True)
    shutil.copy2(config_path, output / 'config.yaml')
    source_hash = sha(__file__)
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    try:
        commit = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], stderr=subprocess.DEVNULL, text=True).strip()
        tracked = subprocess.run(['git', '-C', str(root), 'ls-files', '--error-unmatch', 'src/pipeline.py'], capture_output=True)
        if tracked.returncode:
            commit = 'unversioned'
    except (subprocess.CalledProcessError, FileNotFoundError):
        commit = 'unversioned'
    device = torch.device(config['device'])
    model = TinyCNN().to(device)
    n_pos = int(tr.label.eq('illegal').sum())
    loss_fn = nn.BCEWithLogitsLoss(pos_weight=torch.tensor([(len(tr) - n_pos) / n_pos], device=device))
    optimizer = torch.optim.Adam(model.parameters(), lr=config['learning_rate'])
    tr_loader = loader(tr, image_root, config['image_size'], config['batch_size'], True, config['augment'])
    va_loader = loader(va, image_root, config['image_size'], config['batch_size'])
    history = []
    for epoch in range(config['epochs']):
        model.train()
        total = 0.0
        for x, y in tr_loader:
            x, y = x.to(device), y.to(device)
            optimizer.zero_grad()
            loss = loss_fn(model(x), y)
            loss.backward()
            optimizer.step()
            total += float(loss.detach()) * len(x)
        score = predict(model, va_loader, device)
        history.append({'epoch': epoch + 1, 'train_loss': total / len(tr),
                        'val_pr_auc': float(average_precision_score(va.label.eq('illegal'), score))})
        print(json.dumps(history[-1]), flush=True)
    y = va.label.eq('illegal').to_numpy(dtype=int)
    candidates = np.unique(score)
    threshold = float(max(candidates, key=lambda t: (metrics(y, score, float(t))['f1'], float(t))))
    artifact = {'architecture': 'tiny_cnn_v1', 'model_id': config['model_id'], 'threshold': threshold,
                'image_size': config['image_size'], 'config_hash': config_hash, 'commit': commit,
                'source_sha256': source_hash, 'seed': config['seed'],
                'purpose': 'pipeline_check_only', 'preprocessing': 'exif_rgb_letterbox_white_div255',
                'state_dict': {k: v.cpu() for k, v in model.state_dict().items()}}
    torch.save(artifact, output / 'model.pt')
    save_predictions(output / f'pred_{config["model_id"]}_val.csv', va.reset_index(drop=True), score, artifact)
    report = {'purpose': 'pipeline_check_only', 'plan_ab': 'not_recorded_in_handoff',
              'train_n': len(tr), 'val': metrics(y, score, threshold), 'test_evaluated': False,
              'config_hash': config_hash, 'split_sha256': sha(root / config['split']),
              'meta_sha256': sha(root / config['meta']), 'source_sha256': source_hash,
              'commit': commit, 'device': str(device), 'torch_version': str(torch.__version__),
              'threshold_selection': 'validation F1 maximum, higher threshold on ties',
              'epoch_selection': 'fixed number of epochs from config; final epoch',
              'warning': 'Infrastructure check only; not evidence of illegal-ad detection performance.'}
    write_json(output / 'metrics.json', report)
    pd.DataFrame(history).to_csv(output / 'training_log.csv', index=False)
    # Freeze the exact executed implementation and runtime package versions.
    shutil.copy2(__file__, output / 'pipeline_snapshot.py')
    import importlib.metadata as md
    packages = ['torch', 'numpy', 'pandas', 'pillow', 'scikit-learn', 'pyyaml']
    (output / 'requirements-lock.txt').write_text('\n'.join(f'{p}=={md.version(p)}' for p in packages) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


def infer(args):
    artifact = torch.load(args.checkpoint, map_location='cpu', weights_only=True)
    if artifact['architecture'] != 'tiny_cnn_v1':
        raise ValueError('Unsupported architecture')
    set_seed(artifact['seed'], 2)
    model = TinyCNN()
    model.load_state_dict(artifact['state_dict'], strict=True)
    table = read_csv(args.meta)
    # Inference explicitly ignores all labels; input can have only image_id and file.
    table = table[['image_id', 'file']]
    score = predict(model, loader(table, args.image_root, artifact['image_size'], args.batch_size), torch.device('cpu'))
    output = Path(args.out)
    if output.exists():
        raise ValueError(f'Output already exists: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    save_predictions(output, table, score, artifact)
    print(f'Saved {len(table)} predictions: {output}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare')
    p.add_argument('--source-meta', required=True)
    p.add_argument('--source-root', required=True)
    p.set_defaults(run=prepare)
    p = sub.add_parser('train')
    p.add_argument('--config', required=True)
    p.set_defaults(run=train)
    p = sub.add_parser('infer')
    p.add_argument('--checkpoint', required=True)
    p.add_argument('--meta', required=True)
    p.add_argument('--image-root', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--batch-size', type=int, default=12)
    p.set_defaults(run=infer)
    args = parser.parse_args()
    args.run(args)


if __name__ == '__main__':
    main()
