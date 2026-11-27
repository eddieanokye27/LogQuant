"""Explicitly authorized precollection recovery; scientific runner remains frozen.

Only admission/output linkage differs. Never accepts a predecessor with collection,
inference, or reservations, and never clears its consumed claim. One fixed recovery.
"""
import argparse,asyncio,json,os,subprocess
from datetime import datetime,timezone
from pathlib import Path
from types import FunctionType
from . import final_execute as original
from .final_study import ROOT,FREEZE,TEST,PREP,PROTOCOL,sha,require_final
from .live_checks import LEDGER
from .budget import exclusive,safe_directory
from .budget_v2 import summary

RECOVERY='precollection-recovery-v1'
OUTPUT=ROOT/'results/final-study-held-out-recovery-v1'
CLAIM=LEDGER/'final-study-v1-precollection-recovery-v1-claim.json'
COLLECTION=ROOT/'logquant-fixture/research-runs/final-study-held-out-v1'
SEAL_SHA='8db4a970c3acc204177ad97631229cf00b89cfd9bba40e1a7435fa4bc66608ae'


def predecessor():
    stop=json.loads((TEST/'stopped.json').read_bytes())
    claim=LEDGER/'final-study-v1-test-claim.json'
    old=json.loads(claim.read_bytes())
    if (stop.get('status')!='stopped' or stop.get('phase')!='test'
            or stop.get('protocol')!=PROTOCOL or stop.get('new_calls')!=0
            or stop.get('outcomes')!=0 or stop.get('gross_reservation_usd')!='0'
            or stop.get('proposal_sha256')!=sha(PREP/'proposal.json')
            or old.get('proposal_sha256')!=stop['proposal_sha256'] or old.get('phase')!='test'):
        raise ValueError('Predecessor was not an unexecuted sealed test launch')
    power=json.loads((TEST/'power-execution-context.json').read_bytes())
    if (len(power)!=2 or not all("'Battery Power'" in r.get('power','') for r in power.values())
            or (TEST/'collection-command.json').exists() or (TEST/'collection-console.txt').exists()
            or (TEST/'completed.json').exists() or (TEST/'metrics.json').exists()
            or (TEST/'prepared').exists() or list(TEST.glob('generation-*.json')) or COLLECTION.exists()):
        raise ValueError('Predecessor may have collected or generated; recovery forbidden')
    return {str(f.relative_to(ROOT)):sha(f) for f in TEST.iterdir() if f.is_file()}|{str(claim.relative_to(ROOT)):sha(claim)}


def admit():
    if OUTPUT.exists() or CLAIM.exists():raise FileExistsError('Recovery consumed; no rerun or alternative output')
    p,f,b=require_final()
    if sha(FREEZE)!=SEAL_SHA or b['test_maximum_calls']!=91 or b['test_reservation_usd']!='29.216928':
        raise ValueError('Recovery seal/bounds differ from authorization')
    if (LEDGER/'option-one-held-out-claim.json').exists():raise ValueError('Another test execution claimed')
    return p,b,predecessor()


def preflight(output):
    """Executed only in the actual private-credential launcher process, no generation."""
    from scripts.research_campaign import check_frozen,power_snapshot
    if not os.environ.get('OPENAI_API_KEY'):raise ValueError('Secure process credential unavailable')
    exclusive(output/'credential-presence.json',{'available':True,'value_recorded':False})
    check_frozen(ROOT)
    readings={'first':power_snapshot(),'second':power_snapshot()}
    exclusive(output/'recovery-power-execution-context.json',readings)
    if any("'AC Power'" not in r['power'] or r['lid']!='open' or not r['caffeinate_available'] for r in readings.values()):
        raise ValueError('Execution-context AC/open-lid/awake preflight failed')
    fixture=ROOT/'logquant-fixture';environment=json.loads((fixture/'environment.lock.json').read_bytes())
    identities={}
    for service in ('db','app','harness'):
        expected=environment['images'][service]['id']
        actual=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',expected],text=True,timeout=15).strip()
        if actual!=expected:raise ValueError('Frozen image identity mismatch')
        identities[service]=actual
    command=['docker','compose','-f','compose.yaml','-f','compose.lock.yaml','--profile','tools','config','--images']
    actual=set(subprocess.check_output(command,cwd=fixture,text=True,timeout=15).splitlines())
    if actual!={x['reference'] for x in environment['images'].values()}:raise ValueError('Frozen Compose image configuration mismatch')
    exclusive(output/'frozen-image-preflight.json',{'status':'passed','image_ids':identities,'rebuilt':False,'pulled':False})


async def run(*,authorize_live=False):
    if not authorize_live:raise ValueError('Explicit owner recovery authorization required')
    p,b,links=admit()
    safe_directory(OUTPUT,create=True)
    source_hash=sha(Path(__file__));record={'protocol':PROTOCOL,'recovery':RECOVERY,
        'authorized_at':datetime.now(timezone.utc).isoformat(),
        'authorization':'Owner explicitly authorizes one precollection launch recovery replacing the unused AC-power-stopped launch; no second experiment allowance.',
        'predecessor_sha256':links,'freeze_sha256':sha(FREEZE),'recovery_source_sha256':source_hash,
        'maximum_cumulative_test_calls':91,'maximum_additional_reservation_usd':'29.216928',
        'new_experiment_allowance':False,'ledger_before':summary(LEDGER),'repairs':0,'retries':0,'reruns':0,
        'human_ratings_completed':0}
    exclusive(OUTPUT/'recovery.json',record)
    # Record/OUTPUT itself consumes this sole recovery, including failed preflight.
    try:preflight(OUTPUT)
    except Exception as exc:
        result={'status':'preflight_failed','recovery':RECOVERY,'exception_type':type(exc).__name__,
            'reason':str(exc) if isinstance(exc,ValueError) else 'Execution-context readiness command failed; inspect retained stage records',
            'command_exit_code':getattr(exc,'returncode',None),'new_calls':0,'collection_attempts':0,
            'new_cost_usd':'0','budget_after':summary(LEDGER),'automatic_restart':False}
        exclusive(OUTPUT/'recovery-preflight-failed.json',result)
        return result
    def gate(phase):
        if phase!='test':raise ValueError('Recovery cannot run development')
        current,_,funds=require_final()
        if (sha(FREEZE)!=SEAL_SHA or sha(Path(__file__))!=source_hash or predecessor()!=links
                or current!=p or CLAIM.exists()):raise ValueError('Recovery provenance/admission changed')
        return p,funds,OUTPUT,CLAIM
    # Isolated dependency binding, as used by existing versioned workflows: same
    # frozen run bytecode, collection, inference, caps, cleanup and label ordering.
    frozen=original.run
    execute=FunctionType(frozen.__code__,{**frozen.__globals__,'phase_gate':gate},frozen.__name__,frozen.__defaults__,frozen.__closure__)
    execute.__kwdefaults__=frozen.__kwdefaults__
    result=await execute('test',authorize_live=True)
    exclusive(OUTPUT/'recovery-result.json',{'recovery':RECOVERY,'replaces_unexecuted_launch':str(TEST),**result})
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--live',action='store_true',required=True)
    parser.add_argument('--authorize-live',action='store_true');a=parser.parse_args()
    result=asyncio.run(run(authorize_live=a.authorize_live))
    print(json.dumps({k:result[k] for k in ('status','new_calls','collection_attempts','outcomes','stop','reason') if k in result}))


if __name__=='__main__':main()
