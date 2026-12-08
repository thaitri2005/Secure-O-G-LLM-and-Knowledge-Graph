"""Display completed scan results or replay RapidOCR on the registered permit pages."""
import argparse
from importlib.metadata import version
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'src'))
from ingest_prototype.evaluate import annotation_path, evaluate, transcription
from ingest_prototype.runtime import ROOT, digest, read


def replay_rapidocr(raw: Path, models: Path) -> dict:
    import numpy as np
    import pypdfium2
    from rapidocr import RapidOCR

    from graph_builder.corpus.ocr_engines import engine_fingerprint, model_files, ocr_config

    registration = read(BASE / 'configs/experiments.json')['scanned-page-ocr']
    gold = read(BASE / 'annotations/development/scanned-pages/transcriptions.json')
    source = raw / (registration['document'] + '.pdf')
    source_hash = digest(source)
    annotations = {row['page']: row for row in gold if row['doc_id'] == registration['document']}
    for page in registration['pages']:
        if annotations[page]['source_sha256'] != source_hash:
            raise ValueError(f'PDF hash differs from the transcription source on page {page}')

    settings = ocr_config({'engine': 'rapidocr', 'languages': ['en'], 'model_size': 'small'})
    det, rec, cls = model_files(models, settings)
    fingerprint = engine_fingerprint(models, settings)
    engine = RapidOCR(params={'Det.model_path': str(det), 'Rec.model_path': str(rec), 'Cls.model_path': str(cls),
                              'Global.text_score': settings['confidence_threshold']})
    dpi = 200
    records = []
    with pypdfium2.PdfDocument(source) as document:
        for number in registration['pages']:
            row = annotations[number]
            page = document[number - 1]
            bitmap = page.render(scale=dpi / 72)
            try:
                result = engine(np.array(bitmap.to_pil().convert('RGB'))[:, :, ::-1].copy())
            finally:
                bitmap.close()
                page.close()
            if not result.txts:
                raise RuntimeError(f'RapidOCR returned no text on page {number}')
            predicted = '\n'.join(result.txts)
            reference = annotation_path(row['text'])
            score = transcription(reference.read_text(encoding='utf-8'), predicted, row['critical_tokens'])
            records.append(dict(score, page=number, reference_sha256=digest(reference), text=predicted))
    return {
        'engine': 'RapidOCR', 'version': version('rapidocr'), 'render_dpi': dpi, 'models': fingerprint['models'],
        'settings': settings, 'source': source.name, 'source_sha256': source_hash, 'records': records,
        'critical_matches': sum(row['critical_matches'] for row in records),
        'critical_count': sum(row['critical_count'] for row in records),
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rapidocr-out', type=Path, help='write the RapidOCR permit replay here')
    parser.add_argument('--raw', type=Path, default=ROOT / 'data/raw')
    parser.add_argument('--models', type=Path, default=ROOT / 'data/interim/ocr_models')
    args = parser.parse_args()
    if args.rapidocr_out:
        result = replay_rapidocr(args.raw, args.models)
        args.rapidocr_out.parent.mkdir(parents=True, exist_ok=True)
        args.rapidocr_out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        print(f"{result['critical_matches']}/{result['critical_count']} critical tokens")
    else:
        result = evaluate([BASE / 'runs/prototype/ak3', BASE / 'runs/prototype/reports'])
        print(result['scanned_pages'])
