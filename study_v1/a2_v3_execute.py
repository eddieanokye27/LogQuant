"""A2-v3 fixed development-only plan, read-only admission and one-shot execution.

Live execution requires separate authorization; this module never sources keys.
"""
import argparse
import asyncio
import hashlib
import json
import os
import platform
from importlib.metadata import version
from decimal import Decimal
from pathlib import Path
from time import perf_counter

from evaluation_suite.contracts import Outcome, Truth
from evaluation_suite.runners import full_evidence
from evaluation_suite.scoring import score
from logquant.agents.prompts import canonical
from logquant.agents.provider import MODEL, ConservativeCounter
from . import a2_v3 as workflow
from .budget import exclusive, safe_directory
from .budget_v2 import SpendingAdapter, admit, summary
from .data import ROOT, load_data
from .live_checks import LEDGER
from .option_one import require_release
from .option_one_freeze import development_outcomes
from .provider_errors_v2 import SafeOpenAIAdapter

PROFILE = 'a2-v3-development-v1'
PREP = ROOT/'results/a2-v3-preparation-v1'
OUTPUT = ROOT/'results/research-a2-v3-development-v1'
CLAIM = PROFILE+'-claim.json'
SLOTS = tuple(f's{i:03d}' for i in range(7, 20))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_hash(path):
    path = Path(path)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Symlink input/source')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sources():
    from . import a2_v2_execute as original
    previous=json.loads((ROOT/'results/a2-v2-preparation-v1/plan.json').read_bytes())['source_sha256']
    if original.sources()!=previous:
        raise ValueError('Frozen A2-v2 source changed')
    names=set(previous)|{'study_v1/a2_v3.py','study_v1/a2_v3_execute.py','study_v1/test_a2_v3.py'}
    return {name:file_hash(ROOT/name) for name in sorted(names)}


def roster():
    data = [d for d in load_data() if d['split'] == 'development']
    if (tuple(d['slot'] for d in data) != SLOTS or len({d['run_id'] for d in data}) != 13
            or sum(d['category'] is not None for d in data) != 10):
        raise ValueError('Exact thirteen-case development roster required')
    return data


def build_plan():
    source = sources(); _, previous = development_outcomes()
    data = roster(); counter = workflow.Counter(MODEL); rows = []
    for d in data:
        evidence = full_evidence(d['ingestion'], d['run_id'])
        parts = workflow.chunks(evidence, counter)
        requests = [workflow.map_request(part, counter) for part in parts]
        rows.append({'slot':d['slot'], 'run_id':d['run_id'], 'source_sha256':d['hashes'],
                     'records':len(evidence.payload.evidence), 'maps':len(parts),
                     'reducers':int(len(parts)>1), 'maximum_calls':len(parts)+int(len(parts)>1),
                     'line_ids_by_chunk':[[e.citation.line_id for e in p.payload.evidence] for p in parts],
                     'map_input_estimates':[r.input_count for r in requests],
                     'map_measurements':[counter.measure(r.body) for r in requests],
                     'output_limit_per_call':workflow.OUTPUT_TOKENS,
                     'map_request_sha256':[digest(r.model_dump(mode='json')) for r in requests]})
    calls = sum(r['maximum_calls'] for r in rows)
    admission = admit([4096]*calls)
    predecessors = {**previous}
    for name in ['started.json', 'stopped.json', 'hard-stop.json']:
        path = ROOT/'results/research-workflow-v3-A2-development-v1'/name
        predecessors[str(path.relative_to(ROOT))] = file_hash(path)
    for name in ['results/research-study-live-development-option-one-v1/metrics-development.json',
                 'results/research-workflow-v3-A2-development-v1/metrics.json',
                 'results/research-study-prepared-v1/component-label-policy.json']:
        predecessors[name]=file_hash(ROOT/name)
    for name in ['results/a2-v2-preparation-v1/plan.json',
                 'results/research-a2-v2-development-v1/started.json',
                 'results/research-a2-v2-development-v1/stopped.json',
                 'results/research-a2-v2-development-v1/provider-errors/provider-error-25342a1b-033d-4132-9664-1ab76ea752dc.json']:
        predecessors[name]=file_hash(ROOT/name)
    # Preserve existing shared journals, not just a mutable total.
    ledger_hashes = {p.name:file_hash(p) for pattern in ('reservation-*.json','request-*.json','outcome-*.json','*-claim.json')
                     for p in LEDGER.glob(pattern)}
    return {'status':'PREPARED_REQUIRES_SEPARATE_LIVE_AUTHORIZATION', 'profile':PROFILE,
            'model':MODEL, 'settings':{'input_cap':workflow.MAX_INPUT,'context':400000,'output':4096,
                                     'timeout_seconds':30,'repairs':0,'sdk_retries':0,'http_retries':0,
                                     'provider_input_limit':workflow.PROVIDER_INPUT_LIMIT,
                                     'input_safety_margin':workflow.INPUT_MARGIN,
                                     'response_policy':'concise-prompts-original-schema-v1'},
            'runtime_versions':{'python':platform.python_version(),
                                **{name:version(name) for name in ('openai','httpx2','pydantic','tiktoken')}},
            'source_sha256':source,'predecessor_sha256':predecessors,'ledger_baseline_sha256':ledger_hashes,
            'cases':rows,'maximum_maps':sum(r['maps'] for r in rows),
            'maximum_reducers':sum(r['reducers'] for r in rows),'admission':admission,
            'reduction_admission':'Conditional: recount complete actual map responses plus all cited original records. '
                                   'Reject overflow; never truncate handoff. No guaranteed reducer fit before responses exist.',
            'input_limit_evidence':'A2-v2 s011:303375>272000; old A2 cause still unrecorded','output':str(OUTPUT.relative_to(ROOT))}, data, counter


def preflight():
    if OUTPUT.exists() or (LEDGER/CLAIM).exists():
        raise FileExistsError('A2-v3 already claimed/output exists; no resume or renamed rerun')
    plan_path = PREP/'plan.json'; file_hash(plan_path)
    expected = json.loads(plan_path.read_bytes())
    actual, data, counter = build_plan()
    for key in ('status','profile','model','settings','runtime_versions','source_sha256','predecessor_sha256','cases',
                'maximum_maps','maximum_reducers','reduction_admission','input_limit_evidence','output'):
        if actual[key] != expected[key]:
            raise ValueError('Prepared plan mismatch: '+key)
    for name, h in expected['ledger_baseline_sha256'].items():
        if file_hash(LEDGER/name) != h:
            raise ValueError('Historical ledger changed')
    for key in ('maximum_calls','gross_reservation_usd'):
        if expected['admission'][key]!=actual['admission'][key]:
            raise ValueError('Prepared call/reservation limit changed')
    return expected, data, counter, actual['admission']


class Adapter(SpendingAdapter):
    """Exact safe adapter and planned map requests; shared atomic $50 journal."""
    def __init__(self, sdk, ledger, output, plan, counter):
        if type(sdk) is not SafeOpenAIAdapter or sdk.model != MODEL or type(counter) is not workflow.Counter:
            raise ValueError('Exact safe-error adapter required; historical fallback forbidden')
        super().__init__(sdk, ledger)
        self.journal_output=output; self.plan=plan; self.counter=counter
        self.calls=0; self.gross=Decimal(0); self.seen=set(); self.row=None
        self.hard_failure=False; self.stages=0

    def bind(self, row):
        if row not in self.plan['cases'] or row['run_id'] in self.seen:
            raise ValueError('Unknown/repeated case')
        self.row=row; self.stages=0; self.seen.add(row['run_id'])

    async def generate(self, request, cid):
        row=self.row; index=self.stages
        if row is None:
            raise ValueError('No bound case')
        expected_version=workflow.MAP if index<row['maps'] else workflow.REDUCE
        if (type(request) is not workflow.Request or request.prompt_version!=expected_version
                or request.stage!='rca' or request.max_output_tokens!=4096 or request.timeout_seconds!=30
                or request.repair or request.input_count!=self.counter.count_request(request.body)
                or request.input_count>workflow.MAX_INPUT or request.input_count+4096>400000
                or self.calls>=self.plan['admission']['maximum_calls'] or index>=row['maximum_calls']):
            self.hard_failure=True; raise ValueError('A2-v3 profile/call admission failed')
        if index<row['maps'] and digest(request.model_dump(mode='json'))!=row['map_request_sha256'][index]:
            self.hard_failure=True; raise ValueError('Map input differs from prepared request')
        self.calls+=1; self.stages+=1; self.gross+=Decimal('0.318432')
        exclusive(self.journal_output/f'generation-{self.calls:03d}.json',
                  {'profile':PROFILE,'run_id':row['run_id'],'slot':row['slot'],'client_request_id':cid,
                   'stage':expected_version,'request_sha256':digest(request.model_dump(mode='json')),
                   'cumulative_gross_reservation_usd':str(self.gross)})
        value=await super().generate(request,cid)
        if (value.http_status in (400,401,403,404,422) or value.status in ('cancelled','model_mismatch')
                or value.error_code=='local_spending_cap'):
            self.hard_failure=True
        return value


def save_prediction(output, d, value, elapsed):
    response=value['response']
    raw={**value,'response':response.model_dump(mode='json') if response else None}
    case=output/d['run_id']; safe_directory(case,create=True)
    exclusive(case/'workflow.json',raw)
    prediction=Outcome(run_id=d['run_id'],variant='full-log',status=value['status'],response=response,
                       attempts=tuple(value['attempts']),reason=value['reason'],elapsed_seconds=elapsed,
                       timing_status=d['timing_status'],usage_is_mocked=False)
    exclusive(case/'prediction.json',prediction.model_dump(mode='json'))
    return prediction


def evaluate(output, data, predictions):
    # Mandatory persisted-prediction check before *any* evaluation label output.
    for p in predictions:
        if not (output/p.run_id/'prediction.json').is_file():
            raise ValueError('Prediction must be saved before label join')
    mapping=json.loads((ROOT/'results/research-study-prepared-v1/component-label-policy.json').read_bytes())['mapping']
    truths=[Truth.model_validate_json(json.dumps({'run_id':d['run_id'],'category':d['category'],
             'component':mapping.get(d['category'])})) for d in data]
    exclusive(output/'labels-evaluation-only.json',[t.model_dump(mode='json') for t in truths])
    pending=[d['slot'] for d in data if d['run_id'] not in {p.run_id for p in predictions}]
    exclusive(output/'coverage-evaluation-only.json',{'pending':pending,'attempted':len(predictions),
              'faulty_denominator':10,'healthy_denominator':3,'complete':not pending})
    if not pending:
        # Reuse the strict three-variant scorer without inventing missing outcomes.
        # Original B/C-v1 predictions are read-only; their generation is never repeated.
        previous,_=development_outcomes()
        scored=score(predictions+[o for o in previous if o.variant!='full-log'],truths)
        exclusive(output/'metrics-A2-v3.json',{'policy':scored['policy'],
                  'results':{'A2-v3':scored['results']['full-log']},'limits':scored['limits'],
                  'note':'Original B/C-v1 saved outcomes satisfy the existing scorer roster; no new B/C calls.'})
    exclusive(output/'comparison-references.json',{'A_B_saved_metrics':'results/research-study-live-development-option-one-v1/metrics-development.json',
             'original_A2_partial_metrics':'results/research-workflow-v3-A2-development-v1/metrics.json',
             'note':'Original A2 is incomplete: five attempted/eight pending. Compare all10 faulty/3healthy; '
                    'no partial metric is a completed benchmark. Different prompts/chunking prevent causal attribution.'})
    from .worksheets import generate
    generate(predictions,data,{d['run_id']:None for d in data},output/'human-review')


async def run(*, authorize_live=False, accept_estimation_risk=False):
    if not authorize_live or not accept_estimation_risk:
        raise ValueError('Separate live authorization and explicit local-estimator-risk acceptance required')
    plan,data,counter,funds=preflight()
    key=os.environ.get('OPENAI_API_KEY')
    if not key:
        raise ValueError('OPENAI_API_KEY missing from execution process; never paste it into chat')
    # Exclusive claim is global to this profile, independent of output names.
    exclusive(LEDGER/CLAIM,{'profile':PROFILE,'plan_sha256':file_hash(PREP/'plan.json'),
                          'output':str(OUTPUT),'admission':funds})
    safe_directory(OUTPUT,create=True); exclusive(OUTPUT/'started.json',plan)
    sdk=None; adapter=None; predictions=[]; stop=None; active=None
    try:
        sdk=SafeOpenAIAdapter(model=MODEL,api_key=key,diagnostic_directory=OUTPUT/'provider-errors')
        adapter=Adapter(sdk,LEDGER,OUTPUT,plan,counter)
        for d,row in zip(data,plan['cases']):
            active={'slot':d['slot'],'run_id':d['run_id']}
            if sources()!=plan['source_sha256']:
                raise ValueError('Source changed during execution')
            adapter.bind(row); began=perf_counter()
            value=await workflow.execute(full_evidence(d['ingestion'],d['run_id']),counter,adapter)
            predictions.append(save_prediction(OUTPUT,d,value,perf_counter()-began))
            if adapter.hard_failure:
                raise ValueError('Terminal provider/budget/integrity gate')
    except BaseException as exc:
        stop=type(exc).__name__
        exclusive(OUTPUT/'stop-reason.json',{'exception_type':stop,'active_case':active,
                  'reason':'Terminal execution/integrity interruption; inspect saved journals/sidecars; no rerun'})
    finally:
        if sdk is not None:
            await sdk.close()
    evaluate(OUTPUT,data,predictions)
    result={'status':'completed' if len(predictions)==13 and stop is None else 'stopped',
            'attempted':len(predictions),'validated':sum(p.status=='validated' for p in predictions),
            'calls':adapter.calls if adapter else 0,'gross_reservation_usd':str(adapter.gross) if adapter else '0',
            'stop':stop,'ledger':summary()}
    exclusive(OUTPUT/('completed.json' if result['status']=='completed' else 'stopped.json'),result)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--prepare-plan',action='store_true');g.add_argument('--check-only',action='store_true')
    g.add_argument('--live',action='store_true')
    p.add_argument('--authorize-live',action='store_true');p.add_argument('--accept-estimation-risk',action='store_true')
    args=p.parse_args()
    if args.prepare_plan:
        if OUTPUT.exists() or (LEDGER/CLAIM).exists():
            raise FileExistsError('Claim/output already exists')
        plan,_,_=build_plan();safe_directory(PREP,create=True);exclusive(PREP/'plan.json',plan)
        print(json.dumps({'status':plan['status'],'admission':plan['admission']}))
    elif args.check_only:
        plan,_,_,funds=preflight()
        print(json.dumps({'status':'local-preflight-passed-NO-LIVE-AUTHORIZATION','cases':len(plan['cases']),
                          'maps':plan['maximum_maps'],'reducers':plan['maximum_reducers'],'admission':funds}))
    else:
        print(json.dumps(asyncio.run(run(authorize_live=args.authorize_live,
                                         accept_estimation_risk=args.accept_estimation_risk))))


if __name__=='__main__':
    main()
