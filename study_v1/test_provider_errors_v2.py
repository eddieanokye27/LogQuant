"""Mock HTTP beneath real SDK; no credentials/files from the user's environment."""
import asyncio,json
from types import SimpleNamespace
import httpx2,pytest
from study_v1.provider_errors_v2 import SafeOpenAIAdapter,safe_error
from study_v1.test_live_safety import sample
from study_v1.development import evidence_for
from logquant.agents.prompts import preflight
from logquant.agents.provider import MODEL,ConservativeCounter
from study_v1.c_v2_8192 import budget


@pytest.mark.parametrize('status',[400,401,403,429,500])
def test_safe_fields_real_sdk_no_hidden_retry(sample,tmp_path,status):
    data,selection,*_=sample;secret='synthetic-credential-DO-NOT-RETAIN';calls=[]
    async def handle(request):
        calls.append(request)
        return httpx2.Response(status,json={'error':{'type':'invalid_request_error','code':'example_code',
            'message':'Synthetic diagnostic detail','ignored':secret}},headers={'x-request-id':'req_synthetic'})
    async def go():
        a=SafeOpenAIAdapter(model=MODEL,api_key=secret,diagnostic_directory=tmp_path,transport=httpx2.MockTransport(handle))
        req=preflight(evidence_for(data[0],selection,'triage-rca'),budget(),ConservativeCounter(MODEL))
        try:return await a.generate(req,'mock-cid')
        finally:await a.close()
    result=asyncio.run(go());assert len(calls)==1 and result.http_status==status and result.request_id=='req_synthetic'
    record=json.loads((tmp_path/'provider-error-mock-cid.json').read_bytes())
    assert record['error_type']=='invalid_request_error' and record['error_code']=='example_code'
    assert record['message']==(None if status in (401,403) else 'Synthetic diagnostic detail')
    assert secret not in ''.join(p.read_text() for p in tmp_path.glob('provider-error-*.json'))
    assert result.usage.input_tokens is None and result.usage.output_tokens is None


@pytest.mark.parametrize('message',['key=sk-proj-SYNTHETIC_TEST_123','Authorization: Bearer synthetic123','password=synthetic123','synthetic-credential-DO-NOT-RETAIN','prefix '+'x'*1200+' synthetic-credential-DO-NOT-RETAIN'])
def test_credentials_redacted_before_truncation(message):
    v=safe_error(400,json.dumps({'error':{'type':'invalid_request_error','code':'example','message':message}}).encode(),'req_synthetic','cid','synthetic-credential-DO-NOT-RETAIN')
    assert v.message is None and v.redacted


def test_nonjson_nested_fields_large_message_and_invalid_ids():
    v=safe_error(400,b'<html>not JSON</html>','other-header-content','cid','synthetic-key')
    assert not v.parsed_json and v.message is None and v.request_id is None
    v=safe_error(400,json.dumps({'error':{'type':{},'code':['bad'],'message':'x'*1100}}).encode(),'req_ok','cid','synthetic-key')
    assert v.error_type is None and v.error_code is None and len(v.message)==1000 and v.message_truncated


def test_sensitive_code_type_and_request_id_are_not_logged():
    body=json.dumps({'error':{'type':'sk-proj-SYNTHETIC','code':'synthetic-key','message':'safe'}}).encode()
    v=safe_error(400,body,'req_synthetic-key','cid','synthetic-key')
    assert v.error_type is None and v.error_code is None and v.request_id is None and v.redacted


def test_auth_identifier_retained_but_message_redacted():
    v=safe_error(401,json.dumps({'error':{'type':'authentication_error','code':'invalid_api_key','message':'Never retain auth text'}}).encode(),'req_ok','cid','synthetic-key')
    assert v.error_code=='invalid_api_key' and v.error_type=='authentication_error' and v.message is None


def test_success_does_not_capture_response_and_repeat_id_never_calls_again(sample,tmp_path):
    from logquant.agents.transport_mock import MockHTTP,HTTPEvent
    data,selection,triage,*_=sample;h=MockHTTP({'triage':(HTTPEvent(output=json.dumps(triage)),)})
    async def go():
        a=SafeOpenAIAdapter(model=MODEL,api_key='mock-only',diagnostic_directory=tmp_path,transport=httpx2.MockTransport(h))
        req=preflight(evidence_for(data[0],selection,'triage-rca'),budget(),ConservativeCounter(MODEL))
        try:
            result=await a.generate(req,'one')
            with pytest.raises(FileExistsError):await a.generate(req,'one')
            return result
        finally:await a.close()
    assert asyncio.run(go()).status=='completed' and len(h.calls)==1 and not list(tmp_path.glob('provider-error-*.json'))
