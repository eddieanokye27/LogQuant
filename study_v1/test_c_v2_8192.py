"""Synthetic profile checks; no provider calls or research predictions."""
from decimal import Decimal
import pytest
from study_v1 import c_v2_8192
from study_v1.budget import exclusive
from study_v1.option_one import load_protocol
from study_v1.test_live_safety import sample


def test_exact_single_authorized_configuration():
    _,old,_=load_protocol();new=c_v2_8192.budget()
    changes={k:(old.model_dump()[k],new.model_dump()[k]) for k in old.model_dump() if old.model_dump()[k]!=new.model_dump()[k]}
    assert changes=={'triage_output_tokens':(2048,8192),'triage_rca_reserve_tokens':(4096,24576)}
    assert new.rca_output_tokens==2048 and new.timeout_seconds==30 and new.max_repair_attempts==0


def test_reservation_accounts_for_full_rca_input(tmp_path):
    v=c_v2_8192.admit(tmp_path)
    assert v['reservation']['maximum_calls']==20
    assert Decimal(v['reservation']['triage_usd'])==Decimal('.336864')
    assert Decimal(v['reservation']['rca_usd'])==Decimal('.309216')
    assert Decimal(v['reservation']['gross_usd'])==Decimal('6.460800')
    exclusive(tmp_path/'reservation-old.json',{'client_request_id':'old','reserved_usd':'44'})
    with pytest.raises(ValueError,match='cumulative'):c_v2_8192.admit(tmp_path)


def handoff_probe(evidence,counter):
    import json
    from logquant.agents.contracts import TriageResponse
    from logquant.agents.prompts import _body,build_request
    # Synthetic escaping stress, never a diagnosis or a provider response.
    def value(n):return {'schema_version':1,'symptoms':[],'affected_services':[],'timeline':[],
        'uncertainties':['\\"'*n],'evidence_limitations':['Synthetic admission stress only']}
    lo,hi=1,20000
    while lo<hi:
        mid=(lo+hi+1)//2
        if counter.count_text(json.dumps(value(mid),separators=(',',':')))<=8192:lo=mid
        else:hi=mid-1
    text=json.dumps(value(lo),separators=(',',':'))
    triage=TriageResponse.model_validate_json(text)
    base=counter.count_request(_body('rca',evidence,None))
    request=build_request('rca',evidence,c_v2_8192.budget(),counter,triage=triage)
    return {'raw_output_tokens':counter.count_text(text),'rca_base_input':base,'actual_rca_input':request.input_count,
        'handoff_input_increment':request.input_count-base,'reservation':24576}


def test_wire_serialization_needs_more_than_8192(sample):
    from study_v1.development import evidence_for
    from logquant.agents.provider import ConservativeCounter,MODEL
    data,selection,*_=sample
    result=handoff_probe(evidence_for(data[0],selection,'triage-rca'),ConservativeCounter(MODEL))
    assert result['raw_output_tokens']<=8192
    assert 8192<result['handoff_input_increment']<=24576
