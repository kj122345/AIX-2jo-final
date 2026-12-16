"""M2: train-only scaled image/text feature fusion with external text embeddings."""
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
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits
import yaml

from b2 import choose_threshold, classifier_scores, digest, export_csv, load_training_inputs
from pipeline import metrics, read_csv, write_json

ROOT = Path(__file__).resolve().parents[1]
MODEL_IDS = {'image_only': 'B2_control', 'text_only': 'TEXT_LR', 'fusion': 'M2'}


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def validate_ids(values, name):
    values = np.asarray(values).astype(str)
    if values.ndim != 1 or len(values) == 0 or np.any(values == '') or len(set(values)) != len(values):
        raise ValueError(f'Empty or duplicate IDs: {name}')
    return values


def read_image_features(path, required_encoder_hash=None):
    with np.load(path, allow_pickle=False) as saved:
        ids = validate_ids(saved['image_id'], path)
        vectors = saved['embeddings'].astype(np.float64)
        encoder = str(saved['encoder_manifest_sha256'])
        hashes = saved['image_sha256'].astype(str) if 'image_sha256' in saved else None
    if vectors.shape != (len(ids), 512) or not np.isfinite(vectors).all():
        raise ValueError('Invalid CLIP image feature shape/values')
    if not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-6):
        raise ValueError('CLIP features must be L2 normalized')
    if required_encoder_hash is not None and encoder != required_encoder_hash:
        raise ValueError('Image encoder provenance differs')
    if hashes is not None and hashes.shape != ids.shape:
        raise ValueError('Image hashes and IDs differ in size')
    return ids, vectors, encoder, hashes


def read_text_features(path, ids_path):
    frame = read_csv(ids_path)
    ids = validate_ids(frame.image_id, ids_path)
    if 'row' in frame:
        try:
            rows = frame.row.to_numpy(dtype=int)
        except ValueError as error:
            raise ValueError('Text row mapping is not integer') from error
        if not np.array_equal(rows, np.arange(len(ids))):
            raise ValueError('Text row mapping must match actual NPY row order')
    saved = np.load(path, allow_pickle=False)
    if saved.shape != (len(ids), 768) or not np.issubdtype(saved.dtype, np.floating) or not np.isfinite(saved).all():
        raise ValueError('Invalid text feature shape/values')
    return ids, saved.astype(np.float64), str(saved.dtype)


def align_features(expected_ids, feature_ids, vectors, name, exact=False):
    expected_ids = validate_ids(expected_ids, 'requested IDs')
    feature_ids = validate_ids(feature_ids, name)
    missing = set(expected_ids) - set(feature_ids)
    extra = set(feature_ids) - set(expected_ids)
    if missing or (exact and extra):
        raise ValueError(f'{name} ID mismatch: missing={len(missing)}, extra={len(extra)}')
    lookup = {image_id: i for i, image_id in enumerate(feature_ids)}
    order = np.array([lookup[image_id] for image_id in expected_ids])
    return vectors[order], order


def load_inputs(root, config):
    table = load_training_inputs(root / config['meta'], root / config['split'], root / config['image_root'])
    encoder_hash = digest(root / config['image_encoder_manifest'])
    image_ids, images, _, hashes = read_image_features(root / config['image_features'], encoder_hash)
    images, image_order = align_features(table.image_id, image_ids, images, 'image features', exact=True)
    if hashes is None or not np.array_equal(hashes[image_order], table.actual_sha256.to_numpy()):
        raise ValueError('Cached image hashes differ from H4 images')
    text = np.empty((len(table), 768), dtype=np.float64)
    for part in ['train', 'val']:
        ids, vectors, dtype = read_text_features(root / config['text_' + part], root / config['text_' + part + '_ids'])
        if dtype != 'float16':
            raise ValueError('H6 training handoff must retain float16 source arrays')
        mask = (table.split == part).to_numpy()
        text[mask], _ = align_features(table.loc[mask, 'image_id'], ids, vectors, part + ' text', exact=True)
    return table, images, text, encoder_hash


def fit_scalers(images, text, train):
    image_scaler = StandardScaler().fit(images[train])
    text_scaler = StandardScaler().fit(text[train])
    return {'image_mean': image_scaler.mean_, 'image_scale': image_scaler.scale_,
            'text_mean': text_scaler.mean_, 'text_scale': text_scaler.scale_}


def transform_features(images, text, params, mode):
    if mode not in MODEL_IDS:
        raise ValueError('Unknown modality mode')
    blocks = []
    if mode in ['image_only', 'fusion']:
        blocks.append((np.asarray(images, dtype=np.float64) - params['image_mean']) / params['image_scale'] / np.sqrt(512))
    if mode in ['text_only', 'fusion']:
        blocks.append((np.asarray(text, dtype=np.float64) - params['text_mean']) / params['text_scale'] / np.sqrt(768))
    out = np.concatenate(blocks, axis=1)
    if not np.isfinite(out).all():
        raise ValueError('Non-finite transformed features')
    return out


def current_commit(root):
    names = ['src/m2.py', 'src/b2.py', 'src/pipeline.py']
    try:
        tracked = subprocess.run(['git', '-C', str(root), 'ls-files', '--error-unmatch', *names], capture_output=True)
        dirty = subprocess.run(['git', '-C', str(root), 'diff', '--quiet', 'HEAD', '--', *names], capture_output=True)
        if tracked.returncode == dirty.returncode == 0:
            return subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        pass
    return 'unversioned'


def train(args):
    config_path = Path(args.config).resolve()
    root = config_path.parent.parent
    config = yaml.safe_load(config_path.read_text())
    if config.get('purpose') != 'formal_train_val':
        raise ValueError('Formal H4/H6 purpose required')
    if config['preprocessing'] != 'train_standard_scaler_per_modality_then_divide_sqrt_dimension':
        raise ValueError('Unsupported preprocessing')
    if config['text_protocol'] != 'train_group_5fold_OOF_val_full_train_seed0':
        raise ValueError('Use supplied OOF training text and seed-0 validation text')
    if not config['seeds'] or len(set(config['seeds'])) != len(config['seeds']):
        raise ValueError('Seeds must be nonempty and unique')
    if set(config['modes']) != set(MODEL_IDS):
        raise ValueError('Image-only, text-only and fusion controls are required')
    output = root / config['output']
    if output.exists():
        raise ValueError('Output already exists')
    table, images, text, encoder_hash = load_inputs(root, config)
    tr = ((table.split == 'train') & (table.unsure == '0')).to_numpy()
    va = ((table.split == 'val') & (table.unsure == '0')).to_numpy()
    y = table.label.eq('illegal').to_numpy(dtype=int)
    params = fit_scalers(images, text, tr)
    output.mkdir(parents=True)
    shutil.copy2(config_path, output / 'config.yaml')
    source_hashes = {}
    (output / 'source').mkdir()
    for name in ['m2.py', 'b2.py', 'pipeline.py']:
        source = Path(__file__).parent / name
        source_hashes[name] = digest(source)
        shutil.copy2(source, output / 'source' / name)
    source_keys = ['meta','split','image_features','image_encoder_manifest','text_train','text_train_ids','text_val','text_val_ids']
    source_files = {key: {'path': config[key], 'sha256': digest(root / config[key])} for key in source_keys}
    write_json(output / 'input_manifest.json', {'files': source_files, 'text_protocol_declared_by_sender': config['text_protocol'],
                'oof_construction_independently_retrained': False, 'encoder_manifest_sha256': encoder_hash})
    table[['image_id','split','group_id','unsure','actual_sha256']].to_csv(output / 'feature_index.csv', index=False)
    table.loc[va, ['image_id']].to_csv(output / 'inference_ids_unlabeled.csv', index=False)
    image_idx = {value: i for i, value in enumerate(table.image_id)}
    alignment = table[['image_id','split','group_id','unsure']].copy()
    alignment['aligned_row'] = [image_idx[value] for value in alignment.image_id]
    alignment.to_csv(output / 'alignment.csv', index=False)
    np.savez_compressed(output / 'scalers.npz', **params)
    options, commit = config['classifier'], current_commit(root)
    summaries, selection_log = {}, []
    with threadpool_limits(limits=config['num_threads']):
        for mode in config['modes']:
            model_id = MODEL_IDS[mode]
            directory = output / mode
            directory.mkdir()
            x = transform_features(images, text, params, mode)
            seed_results, coefficients, intercepts = [], [], []
            for seed in config['seeds']:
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
                    selection_log.append({'mode': mode, 'seed': seed, 'C': float(c), **result})
                    print(json.dumps({'mode': mode, 'seed': seed, 'C': float(c), 'val_pr_auc': result['pr_auc'], 'val_f1': result['f1']}), flush=True)
                    rank = (result['pr_auc'], result['f1'], -float(c))
                    if best is None or rank > best[0]:
                        best = (rank, clf, score, result, float(c))
                _, clf, score, result, c = best
                coefficients.append(clf.coef_[0].copy())
                intercepts.append(float(clf.intercept_[0]))
                seed_results.append({'seed': seed, 'C': c, **result})
                provenance = {'threshold': result['threshold'], 'model_id': f'{model_id}_s{seed}',
                              'config_hash': canonical_hash({**config, 'mode': mode, 'seed': seed}), 'commit': commit}
                export_csv(directory / f'pred_{model_id}_s{seed}_val.csv', table.loc[va, 'image_id'], score, provenance)
                saved_score = classifier_scores(x[va], clf.coef_, clf.intercept_)
                if not np.allclose(score, saved_score, atol=1e-12, rtol=0):
                    raise RuntimeError('Portable coefficients differ from sklearn probabilities')
            coefficients, intercepts = np.stack(coefficients), np.asarray(intercepts)
            mean_score = classifier_scores(x[va], coefficients, intercepts)
            np.savez_compressed(directory / 'params.npz', **params, coefficients=coefficients, intercepts=intercepts)
            artifact = {'schema_version': 1, 'model_id': model_id, 'mode': mode,
                        'purpose': 'formal_train_val', 'image_dim': 512, 'text_dim': 768,
                        'preprocessing': config['preprocessing'], 'scaler_fit_n': int(tr.sum()),
                        'threshold': choose_threshold(y[va], mean_score), 'seeds': config['seeds'],
                        'selected_C': [r['C'] for r in seed_results], 'commit': commit,
                        'config_hash': canonical_hash({**config, 'mode': mode}),
                        'image_encoder_manifest_sha256': encoder_hash,
                        'source_sha256': source_hashes, 'params_sha256': digest(directory / 'params.npz'),
                        'text_training_protocol': config['text_protocol'],
                        'text_test_input': 'external emb_b1plus_klue_test.npy from ckpt_s0 plus matching image_id CSV; no text extraction here',
                        'score_definition': 'mean of seed-specific illegal probabilities'}
            write_json(directory / 'artifact.json', artifact)
            export_csv(directory / f'pred_{model_id}_val.csv', table.loc[va, 'image_id'], mean_score, artifact)
            if mode == 'fusion':
                pd.DataFrame({'image_id': table.loc[va, 'image_id'].to_numpy(), 'score': mean_score}).to_csv(
                    directory / 'M2_val_scores_for_chaehyun.csv', index=False, float_format='%.17g')
            mean_std = {key: {'mean': float(np.mean([row[key] for row in seed_results])),
                              'std': float(np.std([row[key] for row in seed_results]))}
                        for key in ['precision','recall','f1','pr_auc']}
            summaries[mode] = {'model_id': model_id, 'per_seed': seed_results, 'mean_std': mean_std,
                               'ensemble_val': metrics(y[va], mean_score, artifact['threshold'])}
            write_json(directory / 'metrics.json', summaries[mode])
    pd.DataFrame(selection_log).to_csv(output / 'selection_log.csv', index=False)
    summary = {'purpose': 'formal_train_val', 'train_n': int(tr.sum()), 'val_n': int(va.sum()),
               'unsure_excluded_train': int(((table.split == 'train') & (table.unsure == '1')).sum()),
               'unsure_excluded_val': int(((table.split == 'val') & (table.unsure == '1')).sum()),
               'image_dimension': 512, 'text_dimension': 768, 'fusion_dimension': 1280,
               'modes': summaries, 'scaler_fit_only_train': True, 'oof_train_vectors_used': True,
               'alignment_by_image_id': True, 'test_evaluated': False,
               'text_space_caveat': 'OOF fold encoders and full-train seed0 encoder have different coordinates; no validation alignment is fitted',
               'determinism_note': 'lbfgs is deterministic; seed-only changes can give identical fits',
               'source_sha256': source_hashes}
    write_json(output / 'metrics.json', summary)
    packages = ['torch','transformers','numpy','pandas','scipy','scikit-learn','PyYAML','threadpoolctl']
    (output / 'requirements-lock.txt').write_text('\n'.join(f'{p}=={metadata.version(p)}' for p in packages)+'\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def infer(args):
    directory = Path(args.artifact).resolve()
    artifact = json.loads((directory / 'artifact.json').read_text())
    if digest(directory / 'params.npz') != artifact['params_sha256']:
        raise ValueError('Frozen parameter hash mismatch')
    requested = read_csv(args.input_ids).image_id.to_numpy(dtype=str)
    image_ids, images, _, _ = read_image_features(args.image_features, artifact['image_encoder_manifest_sha256'])
    text_ids, text, _ = read_text_features(args.text_embeddings, args.text_ids)
    images, _ = align_features(requested, image_ids, images, 'inference images')
    text, _ = align_features(requested, text_ids, text, 'inference text')
    output = Path(args.out)
    if output.exists() or (args.scores_out and Path(args.scores_out).exists()):
        raise ValueError('Output exists; refusing overwrite')
    with np.load(directory / 'params.npz', allow_pickle=False) as saved:
        params = {key: saved[key].copy() for key in saved.files}
    transformed = transform_features(images, text, params, artifact['mode'])
    if transformed.shape[1] != params['coefficients'].shape[1]:
        raise ValueError('Frozen feature dimensions differ')
    with threadpool_limits(limits=args.num_threads):
        score = classifier_scores(transformed, params['coefficients'], params['intercepts'])
    output.parent.mkdir(parents=True, exist_ok=True)
    export_csv(output, requested, score, artifact)
    if args.scores_out:
        scores_output = Path(args.scores_out)
        scores_output.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({'image_id': requested, 'score': score}).to_csv(scores_output,index=False,float_format='%.17g')
    write_json(output.with_suffix('.provenance.json'), {
        'model_id': artifact['model_id'], 'n': len(requested), 'artifact_sha256': digest(directory/'artifact.json'),
        'image_features_sha256': digest(args.image_features), 'text_embeddings_sha256': digest(args.text_embeddings),
        'text_ids_sha256': digest(args.text_ids), 'input_ids_sha256': digest(args.input_ids),
        'text_extractor_run': False, 'labels_used': False, 'model_updated': False})
    print(f'Saved {len(requested)} {artifact["model_id"]} predictions: {output}')


def extract_images(args):
    # This command extracts images only. It never loads an OCR/text model.
    import torch
    from b2 import embeddings, load_encoder
    from pipeline import set_seed
    output = Path(args.out)
    if output.exists():
        raise ValueError('Output already exists')
    table = read_csv(args.meta)[['image_id','file']]
    set_seed(0,args.num_threads)
    encoder,processor,_ = load_encoder(args.encoder,torch.device(args.device))
    features = embeddings(table,args.image_root,encoder,processor,args.batch_size,torch.device(args.device))
    output.parent.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(output,image_id=table.image_id.to_numpy(dtype=str),embeddings=features,
                        image_sha256=np.array([digest(Path(args.image_root)/f) for f in table.file]),
                        encoder_manifest_sha256=np.array(digest(Path(args.encoder)/'encoder_manifest.json')))
    print(f'Saved {len(table)} frozen CLIP image vectors: {output}')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('train'); p.add_argument('--config',required=True); p.set_defaults(run=train)
    p=sub.add_parser('infer')
    for key in ['artifact','input-ids','image-features','text-embeddings','text-ids','out']:
        p.add_argument('--'+key,required=True)
    p.add_argument('--scores-out'); p.add_argument('--num-threads',type=int,default=2); p.set_defaults(run=infer)
    p=sub.add_parser('extract-images')
    for key in ['meta','image-root','encoder','out']:
        p.add_argument('--'+key,required=True)
    p.add_argument('--device',default='cpu'); p.add_argument('--batch-size',type=int,default=8)
    p.add_argument('--num-threads',type=int,default=2); p.set_defaults(run=extract_images)
    args=parser.parse_args(); args.run(args)


if __name__=='__main__':
    main()
