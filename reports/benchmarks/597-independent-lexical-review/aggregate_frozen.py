"""Blind contextual review aggregation. No raw source, spans, or rationales in output.

Pre-review rule: both reviewers must agree on the broad equivalence class. Any
unresolved response or broad-class disagreement remains unresolved (never a pass).
False-known predictions are non-equivalent by status, separate from adjudicated
known-known pairs. Only diagnostic bounds are emitted, not an accepted score.
"""
from __future__ import annotations
import argparse, collections, hashlib, json
from pathlib import Path

EQUIVALENT = {'equivalent_harmless_morphology', 'equivalent_contextual_synonym', 'equivalent_same_assertion'}
NON_EQ = {'non_equivalent_malformed_boundary','non_equivalent_value_truncation','non_equivalent_value_bleed','non_equivalent_embedded_request','non_equivalent_material_distinction'}
DECISIONS = EQUIVALENT | NON_EQ | {'unresolved'}
MAP_SHA = '0708641ce60950f0b1f646645c3521d0a2fc02d51bef3a8c6f4ee477fcc6daeb'

def sha(b): return hashlib.sha256(b).hexdigest()
def read(p): return json.loads(p.read_bytes())
def broad(decision):
    assert decision in DECISIONS
    return 'equivalent' if decision in EQUIVALENT else 'non_equivalent' if decision in NON_EQ else 'unresolved'
def consensus(a,b):
    a,b=broad(a),broad(b)
    return a if a == b else 'unresolved'

def validated(root, reviewer, mapping):
    d=root/reviewer
    pins=mapping['reviewer_packet_digests'][reviewer]
    for name,key in [('packet.json','packet_sha256'),('rubric.md','rubric_sha256'),('response-template.json','response_template_sha256')]:
        assert sha((d/name).read_bytes())==pins[key]
    packet=read(d/'packet.json'); template=read(d/'response-template.json'); response=read(d/'response.json')
    assert response['format_version']==template['format_version']
    assert set(response['reviewer_attestation'])==set(template['reviewer_attestation']) and all(v is True for v in response['reviewer_attestation'].values())
    expected={x['judgment_id']:x for c in packet['cases'] for x in [{'judgment_id':p['judgment_id'],'source':c['source_utterance'],'context_status':c['context_status']} for p in c['anonymous_predictions']]}
    mp={x['judgment_id']:x for x in mapping['reviewer_id_mappings'][reviewer]}
    actual=response['judgments']; ids=[j['judgment_id'] for j in actual]
    assert len(ids)==len(set(ids))==len(mp)==len(expected)==50 and set(ids)==set(mp)==set(expected)
    assert set(ids)=={j['judgment_id'] for j in template['judgments']}
    out={}
    for j in actual:
        i=j['judgment_id']; dct=expected[i]; ref=mp[i]; decision=j['decision']; assert decision in DECISIONS
        assert j['confidence'] in {'high','medium','low'} and isinstance(j['rationale'],str) and j['rationale'].strip()
        assert isinstance(j['material_fields'],list) and isinstance(j['evidence_spans'],list)
        if decision=='unresolved': assert j['uncertainty_or_missing_context']
        else: assert j['evidence_spans']
        for span in j['evidence_spans']:
            quote=span['quote']; assert isinstance(quote,str) and quote and quote in dct['source']
            assert isinstance(span['supports'],str) and span['supports'].strip()
            if 'start' in span or 'end' in span:
                assert type(span['start']) is int and type(span['end']) is int and dct['source'][span['start']:span['end']]==quote
        key=(ref['run'],ref['item_id']); assert key not in out
        out[key]={'decision':decision,'confidence':j['confidence']}
    return out, sha((d/'response.json').read_bytes())

def main():
    p=argparse.ArgumentParser();p.add_argument('private_root',type=Path); a=p.parse_args(); root=a.private_root
    map_path=root/'coordinator-only/mapping-and-selection.json'; assert sha(map_path.read_bytes())==MAP_SHA
    m=read(map_path); review_a,sha_a=validated(root,'reviewer-a',m); review_b,sha_b=validated(root,'reviewer-b',m)
    assert set(review_a)==set(review_b) and len(review_a)==50
    rows=[]
    for (run,item),v in sorted(review_a.items()):
        w=review_b[(run,item)]; rows.append({'run':run,'item_id':item,'a':v,'b':w,'consensus':consensus(v['decision'],w['decision'])})
    out={}
    for run,den in m['per_run_denominators_and_coverage'].items():
        rs=[r for r in rows if r['run']==run]; counts=collections.Counter(r['consensus'] for r in rs); n=len(rs)
        assert n==den['known_known'] and den['observed_predicted_known']==n+den['false_known'] and den['missing_prediction']==0
        eq=counts['equivalent']; un=counts['unresolved']; gold_known=m['part_R_gold_status_counts']['known']
        out[run]={'selected_known_known':n,'observed_predicted_known':den['observed_predicted_known'],'false_known_non_equivalent_status':den['false_known'],'gold_known':gold_known,'consensus_counts':{k:counts[k] for k in ('equivalent','non_equivalent','unresolved')},'exact_category_agreement':sum(r['a']['decision']==r['b']['decision'] for r in rs),'broad_class_agreement':sum(broad(r['a']['decision'])==broad(r['b']['decision']) for r in rs),'contextual_precision_bounds':[eq/den['observed_predicted_known'],(eq+un)/den['observed_predicted_known']],'contextual_recall_bounds':[eq/gold_known,(eq+un)/gold_known]}
    assert len({r['item_id'] for r in rows})==25
    print(json.dumps({'evidence_class':'two independently blinded model reviewers; diagnostic only, not independently human-adjudicated or accepted gold','aggregation_rule':'both equivalent -> equivalent; both non-equivalent -> non-equivalent; any unresolved or disagreement -> unresolved; false-known status counted separately as non-equivalent','mapping_sha256':MAP_SHA,'response_sha256':{'reviewer-a':sha_a,'reviewer-b':sha_b},'packet_provenance':m['reviewer_packet_digests'],'selection':m['per_run_denominators_and_coverage'],'prediction_provenance':m['prediction_provenance'],'source_provenance':m['source_provenance'],'run_summary':out,'rows_without_source_or_rationale':rows,'authority_effect':'none','acceptance':'not_granted'},sort_keys=True,indent=2))

if __name__=='__main__': main()
