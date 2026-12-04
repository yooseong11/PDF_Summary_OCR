"""Compare current service with/without n-gram decoding on frozen source pages.

backend/.venv/bin/python bench/tune_summary_ngram.py NEW_DIRECTORY [--seed 42]
Uses fresh servers, no prompt cache, and the same model/prompts/output budget.
Loading is measured separately. OCR, embedding and DB are outside this benchmark.
Different outputs require source-grounded semantic review, never automatic approval.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'bench')]
from app import config
from app.services.ai import LocalAI
from app.services.summarize import summarize
from model_bench.llamacpp import manager

NGRAM_ARGS = ['--spec-type', 'ngram-simple', '--spec-ngram-simple-size-n', '4',
              '--spec-ngram-simple-size-m', '8', '--spec-draft-n-max', '8']


def run(dest: Path, seed: int):
    dest.mkdir(parents=True, exist_ok=False)
    cfg = deepcopy(config.load())
    cfg['ai']['mode'] = 'local'
    llm = cfg['ai']['llm']['local']
    llm.setdefault('options', {})['seed'] = seed
    args = llm.setdefault('args', [])
    if args[-len(NGRAM_ARGS):] == NGRAM_ARGS:
        del args[-len(NGRAM_ARGS):]
    if any(arg.startswith('--spec-') for arg in args):
        raise ValueError('Unexpected preexisting speculative configuration')
    results = {'revision': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
               'driver_source': Path(__file__).read_text(), 'experiment': 'current draft8 vs draft4/draft16; PRD only, one run each', 'seed': seed, 'mode': 'sections', 'platform': platform.platform(),
               'timing_scope': 'Summary pipeline with token preflight and streaming callback; excludes loading/OCR/embedding/DB',
               'baseline_settings': {k: cfg[k] for k in ('summary',)},
               'llm': llm, 'llamacpp': cfg['ai']['llamacpp'], 'candidate_args': NGRAM_ARGS,
               'code_sha256': {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in (
                   'backend/app/services/summarize.py', 'backend/app/services/ai.py',
                   'bench/model_bench/backends.py', 'bench/tune_summary_ngram.py')},
               'documents': {}}

    def save():
        (dest/'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')

    for index, name in enumerate(('architecture',)):
        source_path = ROOT/'bench/samples_summary_speed'/f'{name}.json'
        source = json.loads(source_path.read_text(encoding='utf-8'))
        document = results['documents'][name] = {
            'source_sha256': hashlib.sha256(source_path.read_bytes()).hexdigest()}
        for method in ('baseline', 'draft4'):
            run_cfg = deepcopy(cfg)
            variant_args = list(NGRAM_ARGS)
            length = 8 if method == 'baseline' else 4
            variant_args[variant_args.index('--spec-ngram-simple-size-m') + 1] = str(length)
            variant_args[variant_args.index('--spec-draft-n-max') + 1] = str(length)
            run_cfg['ai']['llm']['local']['args'] += variant_args
            ai = LocalAI(run_cfg)
            calls, streamed = [], []
            chat, call = ai.chat, ai._call

            def capture(what, spec, fn):
                generation = call(what, spec, fn)
                calls[-1]['generation'] = asdict(generation)
                if generation.output_tokens is not None and generation.output_tokens >= spec.options['max_tokens']:
                    raise ValueError('Output limit reached')
                return generation

            def recording_chat(llm_name, system, prompt, schema=None, on_text=None):
                record = {'system': system, 'prompt': prompt, 'schema': schema}
                calls.append(record)
                print(f'{name} {method} call {len(calls)}', flush=True)
                client = ai._client(ai.llm_specs['local'])
                url = client.server_port_url()
                response = client.http.post(url+'/apply-template', json={'messages': [
                    {'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}],
                    'add_generation_prompt': True})
                response.raise_for_status()
                response = client.http.post(url+'/tokenize', json={'content': response.json()['prompt'], 'add_special': True})
                response.raise_for_status()
                count = len(response.json()['tokens'])
                record['preflight_prompt_tokens'] = count
                if count + ai.llm_specs['local'].options['max_tokens'] > (ai.llm_specs['local'].ctx or run_cfg['ai']['llamacpp']['ctx']):
                    raise ValueError('Prompt plus reserved output exceeds context')
                raw, model = chat(llm_name, system, prompt, schema, on_text=on_text)
                record['output'] = raw
                return raw, model

            def progress(event):
                if event['step'] == 'final':
                    if 'delta' in event:
                        streamed.append(event['delta'])
                    else:
                        streamed.clear()

            ai._call, ai.chat = capture, recording_chat
            try:
                started = time.perf_counter()
                ai._client(ai.llm_specs['local']).start()
                load_s = time.perf_counter()-started
                servers = manager.status()
                summary, keywords, model, elapsed = summarize(source['pages'], 'local', ai, run_cfg, mode='sections', on_progress=progress)
                if ''.join(streamed) != calls[-1]['output']:
                    raise ValueError('Streaming callback lost or duplicated text')
                document[method] = {'summary': summary, 'keywords': keywords, 'model': model,
                    'elapsed_s': elapsed, 'load_s': load_s, 'calls': calls, 'servers': servers, 'args': run_cfg['ai']['llm']['local']['args'],
                    'stream_matches_response': True}
                print(f'DONE {name} {method} {elapsed:.2f}s', flush=True)
                save()
            except Exception as exc:
                document[method+'_failure'] = repr(exc)
                save()
                raise
            finally:
                ai.shutdown()
        before = document['baseline']
        document['comparison'] = {}
        for method in ('draft4',):
            after = document[method]
            document['comparison'][method] = {
                'reduction_pct': 100*(1-after['elapsed_s']/before['elapsed_s']),
                'same_summary': before['summary'] == after['summary'],
                'same_keywords': before['keywords'] == after['keywords'],
                'same_requests_and_raw_responses': len(before['calls']) == len(after['calls']) and all(
                    all(a[k] == b[k] for k in ('system','prompt','schema','output'))
                    for a,b in zip(before['calls'], after['calls'])),
            }
        save()
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dest', type=Path)
    parser.add_argument('--seed', type=int, default=42)
    cli = parser.parse_args()
    run(cli.dest, cli.seed)
