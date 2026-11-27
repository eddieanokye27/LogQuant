"""Truth-masked review packets with original evidence; no ratings are inferred."""
import csv,hashlib
from pathlib import Path
from .run import write

def generate(outcomes,data,selections,output):
    output.mkdir(parents=True,exist_ok=False);lookup={d['run_id']:d for d in data};key=[]
    columns=['review_id','available','citation_membership','claim_support','symptom_vs_cause','unsupported_assertions','uncertainty','mitigation','reviewer','review_date','notes']
    with (output/'worksheet.csv').open('x') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader()
        for outcome in sorted(outcomes,key=lambda o:(o.run_id,o.variant)):
            identity=hashlib.sha256((outcome.run_id+'|'+outcome.variant).encode()).hexdigest()[:16]
            key.append({'review_id':identity,'run_id':outcome.run_id,'variant':outcome.variant})
            writer.writerow({'review_id':identity,'available':outcome.response is not None})
            d=lookup[outcome.run_id];selection=selections[outcome.run_id]
            records=d['ingestion'].records if outcome.variant=='full-log' else ()
            if outcome.variant!='full-log' and outcome.selected_candidate:
                payload=next(p for p in selection.payloads if p.candidate_id==outcome.selected_candidate)
                records=tuple(e.record for e in payload.evidence)
                limitations=selection.report.bundles[[a.candidate.candidate_id for a in selection.report.bundles].index(outcome.selected_candidate)].model_dump(mode='json')
                # Retain only relevant omissions, never unrelated administrative metadata.
                limitations={k:limitations[k] for k in ('available','retained','omitted','candidate_evidence_omitted','before_observed_extent_shortfall_seconds','after_observed_extent_shortfall_seconds')}
            else:limitations={'note':'All supplied original diagnostic records; no physical coverage claim.'}
            write(output/'packets'/f'{identity}.json',{'review_id':identity,'response':outcome.response.model_dump(mode='json') if outcome.response else None,
                'execution_state':outcome.status,'evidence':[r.model_dump(mode='json') for r in records],
                'evidence_limitations':limitations,'note':'No fault category ground truth included. Citation membership is distinct from semantic support.'})
    # Keep this key outside the reviewer packet directory. It contains no ratings.
    write(output.parent/'human-review-key-evaluation-only.json',{'rows':key,'blinding':'Ground-truth labels and explicit variant names withheld from packets; response form/content may reveal workflow. Single reviewer; no claim of perfect blinding.'})
    write(output/'review-instructions.json',{'planned_reviewers':1,'completed_reviews':0,'rubric':{
        'citation_membership':'Each citation was supplied; this alone does not establish support.',
        'claim_support':'supported / partial / unsupported / not assessable, with original record references',
        'symptom_vs_cause':'Are observations distinguished from causal inference?',
        'unsupported_assertions':'Identify factual claims beyond supplied evidence.',
        'uncertainty':'Is confidence proportionate to omissions and observed evidence?',
        'mitigation':'appropriate / questionable / unsupported / not assessable; never execute suggestions.'},
        'instructions':'Fill ratings yourself after reviewing packets. Retain unavailable cases in coverage denominators. No ratings have been prefilled.'})
