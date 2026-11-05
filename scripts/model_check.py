"""Real gated-model compatibility, cache and performance evidence; never mocked."""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import resource
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from translation import TranslationService, MODEL, REVISION, VERSION, validate_text


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--benchmark', action='store_true')
    p.add_argument('--output', default='reports/model-check.json')
    args = p.parse_args()
    service = TranslationService()
    started = time.perf_counter()
    engine = service.engine
    examples = [
        'The government announced a new education policy.',
        'RBI kept the policy rate at 6.5% on 5 November 2026.',
        'Parliament discussed the Union Budget and Fundamental Rights.',
        json.loads((Path(__file__).resolve().parents[1]/'tests/fixtures/placeholder_diagnostic.json').read_text())['source'],
    ]
    result = {'model': MODEL, 'revision': REVISION, 'pipeline': VERSION,
              'python': sys.version.split()[0], 'batch': engine.batch_size, 'beams': engine.beams,
              'packages': {k: importlib.metadata.version(k) for k in ('torch','transformers','huggingface-hub','IndicTransToolkit','sentencepiece','firebase-admin')},
              'examples': [], 'benchmarks': []}
    for source in examples:
        tick = time.perf_counter()
        try:
            target = service.translate(source)
            validate_text(source, target)
            row = dict(source=source, hindi=target, validation='passed')
        except Exception as exc:
            row = dict(source=source, validation='failed', error=type(exc).__name__ + ':' + str(exc))
        row['seconds'] = time.perf_counter() - tick
        result['examples'].append(row)
    if args.benchmark:
        fixture = json.loads((Path(__file__).resolve().parents[1]/'tests/fixtures/benchmark.json').read_text())
        for name, texts in fixture.items():
            tick = time.perf_counter(); passed = failed = characters = 0
            for text in texts:
                characters += len(text)
                try: service.translate(text); passed += 1
                except ValueError: failed += 1
            result['benchmarks'].append(dict(name=name, records=len(texts), characters=characters,
                passed=passed, failed=failed, seconds=time.perf_counter()-tick))
    result.update(engine_stats=dict(engine.stats), cache_stats=dict(service.stats),
                  total_seconds=time.perf_counter()-started,
                  peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024 if sys.platform!='darwin' else 1024*1024),
                  model_asset_bytes=sum((Path(engine.snapshot)/name).stat().st_size for name in os.listdir(engine.snapshot) if (Path(engine.snapshot)/name).is_file()))
    dest=Path(args.output); dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if any(row['validation']!='passed' for row in result['examples']): raise SystemExit(1)


if __name__ == '__main__': main()
