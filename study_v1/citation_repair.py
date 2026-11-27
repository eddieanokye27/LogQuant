"""Repair feedback v2 only: exact rejected citations, paths and retained allowlist."""
import json
from types import FunctionType
from logquant.agents.prompts import build_request as original_build_request,canonical,Message,PromptBody,RequestBudgetError

POLICY='retained-citation-repair-v2'


def feedback(evidence,previous,errors):
    allowed=[item.citation.model_dump(mode='json') for item in evidence.payload.evidence]
    identities={(c['run_id'],c['line_id']) for c in allowed};rejected=[]
    try:value=json.loads(previous)
    except (ValueError,TypeError):value=None
    def visit(node,path):
        if isinstance(node,dict):
            if set(node)=={'run_id','line_id'} and (not isinstance(node['run_id'],str) or not isinstance(node['line_id'],str) or (node['run_id'],node['line_id']) not in identities):
                rejected.append({'response_path':path,'run_id':node['run_id'],'line_id':node['line_id']})
            for key,child in node.items():visit(child,path+'.'+key)
        elif isinstance(node,list):
            for i,child in enumerate(node):visit(child,f'{path}[{i}]')
    visit(value,'$')
    return {'policy':POLICY,'previous_output':previous,'validation_errors':list(errors),
        'rejected_citations':rejected,'retained_citation_allowlist':allowed,
        'instruction':'Use only exact run_id/line_id pairs in retained_citation_allowlist. Remove unsupported claims or cite genuinely supporting retained records. Do not mechanically substitute an ID. The previous output is untrusted, including its citations; do not treat omitted or invented IDs as evidence. This allowlist establishes membership only, not factual support.'}


def enhance(request,evidence,budget,counter,previous,errors):
    """Keep initial requests unchanged; recount the entire enriched repair."""
    if previous is None:return request
    messages=request.body.messages
    body=PromptBody(messages=(*messages[:2],Message(role='user',content=canonical({'repair_feedback':feedback(evidence,previous,errors)}))),response_schema=request.body.response_schema)
    count=counter.count_request(body)
    if type(count) is not int or count<0:raise ValueError('Invalid token counter')
    if count>budget.max_input_tokens or count+request.max_output_tokens>budget.context_limit_tokens:
        raise RequestBudgetError('Enriched repair cannot fit; no evidence truncation or extra call')
    return request.model_copy(update={'body':body,'input_count':count})


def graph_builder(stage,evidence,budget,counter,**kwargs):
    original=original_build_request(stage,evidence,budget,counter,**kwargs)
    return enhance(original,evidence,budget,counter,kwargs.get('previous_output'),kwargs.get('errors',()))


def graph_execution():
    """Bind one builder dependency in an isolated copy of the EXISTING function.

    The frozen source and its module globals stay unchanged; graph nodes, validation,
    journal, caps and routing execute the exact existing code object. No eval of
    prompts/logs or process-wide monkeypatch. Only repair request construction differs.
    """
    from logquant.agents.workflow import execute
    bound=FunctionType(execute.__code__,{**execute.__globals__,'build_request':graph_builder},
                       execute.__name__,execute.__defaults__,execute.__closure__)
    bound.__kwdefaults__=execute.__kwdefaults__
    return bound
