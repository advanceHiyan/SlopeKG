"""Verify the frozen recognition outputs locally, without rerunning any route."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'outputs/20261031_三路盲测_阶段1'


def run_probe(output):
    frozen = json.loads((output / 'predictions_frozen.json').read_text(encoding='utf-8-sig'))
    result = {}
    for route in ('basic', 'knowledge', 'visual'):
        info = frozen['predictions'][route]
        raw = (ROOT / info['path']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != info['sha256']:
            raise ValueError(f'{route} 识别结果与冻结版本不一致')
        data = json.loads(raw)
        if route == 'basic':
            result[route] = {'slope_targets': len(data['extracted']['slopes'])}
        else:
            result[route] = {'source_candidates': sum(len(d['facts']) for d in data['documents'])}
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUT)
    print(json.dumps(run_probe(parser.parse_args().output.resolve()), ensure_ascii=False))
