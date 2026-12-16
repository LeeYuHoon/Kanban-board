"""Read public release metadata and assess it locally; never install a candidate."""
import json
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kanban import discovery, candidate_assessment
from kanban.store import Store


def main():
    with tempfile.TemporaryDirectory(prefix='kanban-real-discovery-') as temp:
        store=Store(Path(temp)/'db.sqlite3')
        source=discovery.create(store,dict(kind='github',target='ollama/ollama',frequency='daily',timezone='Asia/Seoul',hour=9,keywords=['tools','local'],enabled=False))
        state=discovery.run(store,source['id'],manual=True)
        candidates=discovery.listing(store)['candidates']
        if not candidates:raise ValueError(state.get('error') or 'No public candidates')
        selected=next((c for c in candidates if c['status']=='released'),candidates[0])
        data=dict(source_id=source['id'],name=selected['name'],version=selected['version'],model='qwen3:4b',goal='Improve local model execution and structured tool calls in a desktop development workspace.',max_tokens=16384)
        result=candidate_assessment.assess(store,data)
        again=candidate_assessment.assess(store,data)
        report=dict(actual_network=True,actual_model=True,candidates=len(candidates),name=selected['name'],version=selected['version'],assessment=result,cached=again.get('cached',False),installed=False)
        report['passed']=result['status']=='completed' and report['cached'] and result['verified'] is False
    output=Path(__file__).resolve().parents[1]/'.local/real-discovery-check.json';output.write_text(json.dumps(report,indent=2))
    print(json.dumps(dict(passed=report['passed'],status=result['status'],error=result.get('error'),usage=result.get('usage'),cached=report['cached'])),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
