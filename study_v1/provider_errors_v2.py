"""Diagnostic-only OpenAI adapter revision; no execution CLI or provider retries.

Captures sanitized error metadata in sidecars; frozen ProviderOutcome remains
compatible. Never retains a body, exception string, request/header dump or key.
"""
import json,re
from pathlib import Path
from urllib.parse import quote
import httpx2
from pydantic import Field
from logquant.ingestion.models import Contract
from logquant.agents.provider import OpenAIAdapter,MODEL
from .budget import exclusive,safe_directory

VERSION='safe-provider-errors-v2'


class ProviderError(Contract):
    version: str=VERSION
    client_request_id: str
    http_status: int=Field(ge=400,le=599)
    error_type: str | None=None
    error_code: str | None=None
    message: str | None=None
    request_id: str | None=None
    redacted: bool=False
    message_truncated: bool=False
    parsed_json: bool=False


def safe_error(status,body,request_id,cid,secret):
    """Only explicit scalar fields; credential checks precede truncation."""
    sensitive=re.compile(r'(?i)(?:sk-[A-Za-z0-9_-]+|bearer\s+\S+|api[_ -]?key|authorization|password|secret|access[_ -]?token)')
    redacted=False
    def clean(value,symbolic=False):
        nonlocal redacted
        if not isinstance(value,str):return None
        if (secret and (secret in value or quote(secret,safe='') in value)) or (re.search(r'(?i)sk-[A-Za-z0-9_-]+|bearer\s+\S+',value) if symbolic else sensitive.search(value)):
            redacted=True;return None
        return value
    parsed=False;error={}
    try:
        raw=json.loads(body)
        if isinstance(raw,dict) and isinstance(raw.get('error'),dict):error=raw['error'];parsed=True
    except (ValueError,TypeError,UnicodeError):pass
    def symbol(name):
        value=clean(error.get(name),symbolic=True)
        return value if value is not None and re.fullmatch(r'[A-Za-z0-9_.-]{1,100}',value) else None
    kind=symbol('type');code=symbol('code');message=clean(error.get('message'))
    if status in (401,403):message=None;redacted=True
    rid=clean(request_id)
    rid=rid if rid is not None and re.fullmatch(r'req_[A-Za-z0-9_-]{1,180}',rid) else None
    truncated=message is not None and len(message)>1000
    return ProviderError(client_request_id=cid,http_status=status,error_type=kind,error_code=code,
        message=message[:1000] if message is not None else None,request_id=rid,
        redacted=redacted,message_truncated=truncated,parsed_json=parsed)


class ErrorTransport(httpx2.AsyncBaseTransport):
    def __init__(self,inner,capture):self.inner=inner;self.capture=capture
    async def handle_async_request(self,request):
        response=await self.inner.handle_async_request(request)
        if response.status_code>=400:
            await response.aread() # SDK receives the same buffered response afterward.
            self.capture(response.status_code,response.content,response.headers.get('x-request-id'),request.headers.get('X-Client-Request-Id'))
        return response
    async def aclose(self):await self.inner.aclose()


class SafeOpenAIAdapter(OpenAIAdapter):
    error_policy=VERSION
    def __init__(self,*,model,api_key,diagnostic_directory,transport=None):
        self._errors={};self._seen=set();self._secret=api_key;self.diagnostic_directory=Path(diagnostic_directory)
        super().__init__(model=model,api_key=api_key,transport=ErrorTransport(transport or httpx2.AsyncHTTPTransport(retries=0),self._capture))
    def _capture(self,status,body,rid,cid):
        if cid and re.fullmatch(r'[A-Za-z0-9-]+',cid):self._errors[cid]=safe_error(status,body,rid,cid,self._secret)
    async def generate(self,request,client_request_id):
        if not re.fullmatch(r'[A-Za-z0-9-]+',client_request_id):raise ValueError('Invalid client request identity')
        safe_directory(self.diagnostic_directory,create=False)
        if client_request_id in self._seen or (self.diagnostic_directory/f'provider-error-{client_request_id}.json').exists():raise FileExistsError('Provider attempt identity already used')
        self._seen.add(client_request_id)
        result=await super().generate(request,client_request_id)
        error=self._errors.pop(client_request_id,None)
        if error is not None:
            safe_directory(self.diagnostic_directory,create=True)
            # Exclusivity preserves prior records; diagnostic failures never retry API.
            exclusive(self.diagnostic_directory/f'provider-error-{client_request_id}.json',error.model_dump(mode='json'))
            result=result.model_copy(update={'request_id':error.request_id})
        return result
