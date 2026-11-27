"""Self-contained synthetic comparison. No arbitrary input paths or live option."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import runpy
from importlib.metadata import version
import httpx2
from logquant.ingestion import load_diagnostic_directory
from logquant.evidence import EvidenceConfig, select_evidence
from logquant.evidence.cli import load_alert_export
from logquant.agents.contracts import ExecutionBudget, Category
from logquant.agents.provider import MODEL, ConservativeCounter, OpenAIAdapter
from logquant.agents.transport_mock import MockHTTP, HTTPEvent
from .contracts import VARIANTS, Truth
from .runners import run_variant
from .scoring import score
from .reporting import render
from .experiment import ExperimentPlan, SyntheticCase, run_experiment

ROOT=Path(__file__).resolve().parents[1]


def write(path, value):
    with path.open('x') as stream:
        json.dump(value,stream,indent=2,ensure_ascii=False,allow_nan=False);stream.write('\n')


async def demonstrate(output: Path):
    # Exclusive root is the attempt claim. A failed invocation remains retained.
    if any(p.is_symlink() for p in (output,*output.parents)): raise ValueError('Symlink output rejected')
    output.mkdir(parents=True,exist_ok=False)
    write(output/'started.json',{'purpose':'synthetic-test-only','model':MODEL,'variants':VARIANTS,
        'generation_calls_maximum':8,'research_execution':False,'automatic_reruns':False})
    source=runpy.run_path(str(ROOT/'scripts/make_synthetic_evidence_example.py'))['create_example'](output/'fixture')
    ingestion=load_diagnostic_directory(source)
    alerts,hashes,ah=load_alert_export(source.parent/'two-candidate-alerts')
    selection=select_evidence(ingestion,run_id=alerts.coverage.run_id,alerts=alerts,
        diagnostic_sha256=hashes,config=EvidenceConfig(max_records=9),alert_input_sha256=ah)
    write(output/'selection.json',selection.model_dump(mode='json'))
    payload=min(selection.payloads,key=lambda p:(p.candidate_start,p.candidate_id))
    triage,rca=runpy.run_path(str(ROOT/'scripts/make_mock_agent_responses.py'))['example_responses'](payload)
    counter=ConservativeCounter(MODEL);budget=ExecutionBudget()
    events={'triage':(HTTPEvent(output=json.dumps(triage)),), 'rca':(HTTPEvent(output=json.dumps(rca)),)}
    plan=ExperimentPlan(purpose='synthetic-test-only',run_ids=(selection.report.run_id,),budget=budget,max_total_attempts=8)
    outcomes=await run_experiment(plan,{selection.report.run_id:SyntheticCase(ingestion,selection,events)},output/'predictions')
    # Labels are introduced only after all predictions have been saved.
    truth=Truth(run_id=selection.report.run_id,category=Category.LOCK_CONTENTION,component='postgresql')
    write(output/'labels-synthetic.json',[truth.model_dump(mode='json')])
    metrics=score(outcomes,[truth]);write(output/'metrics-synthetic.json',metrics)
    with (output/'report.md').open('x') as stream: stream.write(render(outcomes,[truth]))
    write(output/'completed.json',{'purpose':'synthetic-test-only','status':'completed',
        'actual_calls':sum(len(o.attempts) for o in outcomes),'budget':budget.model_dump(mode='json'),
        'counter':counter.identity,'versions':{p:version(p) for p in ('pydantic','openai','langgraph')},
        'source_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in sorted((ROOT/'evaluation_suite').glob('*.py'))},
        'interpretation':'Canned abstentions test wiring, not diagnosis performance.'})
    return outcomes


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['synthetic-demo'])
    parser.add_argument('--output-dir',required=True,type=Path)
    args=parser.parse_args()
    try: outcomes=asyncio.run(demonstrate(args.output_dir))
    except (ValueError,OSError) as exc: parser.exit(1,f'Rejected: {exc}\n')
    print(json.dumps({'purpose':'synthetic-test-only','outcomes':[o.status for o in outcomes],
                      'attempts':sum(len(o.attempts) for o in outcomes)}))

if __name__=='__main__': main()
