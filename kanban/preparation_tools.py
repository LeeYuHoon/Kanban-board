"""Choose only installed, verified tools within existing workspace permissions."""
import json
from . import capabilities, task_routing, tool_registry
from .store import now

def inventory(store, task_id, assignments):
    manual=task_routing.get(store,task_id)
    installed=tool_registry.listing(store)
    if not installed:return []
    versions={}
    candidates=[]
    with store.connect() as db:
        combinations=[json.loads(row[0]) for row in db.execute('SELECT DISTINCT combination FROM tool_checks')]
    for stage,assignment in assignments.items():
        host=assignment['tool']
        # One stage manifest must not silently authorize a different reviewer model.
        if any((member['tool'],member['model'])!=(host,assignment['model']) for member in assignment.get('additional',[])):continue
        if host not in versions:versions[host]=capabilities.host_version(host)
        allowed={'project.read','project.write'} if stage=='code' else {'project.read'}
        for tool in installed:
            if not tool['enabled'] or tool['kind'] not in ('skill','plugin','mcp') or host not in tool['hosts']:continue
            if not set(tool['permissions'])<=allowed:continue
            if tool['kind']=='mcp' and 'project.read' not in tool['permissions']:continue
            if manual and not any(item['role']==stage and item['release_id']==tool['id'] for item in manual['selections']):continue
            for combo in combinations:
                if (combo['host']!=host or combo['host_version']!=versions[host] or combo['model']!=(assignment['model'] or 'default')
                    or combo['device']!='main' or combo['auth']=='missing' or not set(combo['permissions'])<=allowed
                    or not set(tool['permissions'])<=set(combo['permissions'])):continue
                checks=capabilities.status(store,tool['id'],combo)
                if any(checks[key]['status']!='passed' for key in ('metadata','connection','task')):continue
                try:tool_registry.verify(store,tool)
                except (ValueError,OSError):continue
                candidates.append(dict(role=stage,release_id=tool['id'],name=tool['name'],version=tool['version'],kind=tool['kind'],
                    capabilities=tool['capabilities'],permissions=tool['permissions'],combination=combo))
                break
    return candidates[:64]

def select(store,task_id,revision,assignments,needs,candidates):
    """Freeze a flow-only manifest; never rewrite the user's task manifest."""
    fresh=inventory(store,task_id,assignments)
    allowed={(item['role'],item['release_id']) for item in candidates}
    fresh=[item for item in fresh if (item['role'],item['release_id']) in allowed]
    manual=task_routing.get(store,task_id)
    selections=list(manual.get('selections',[])) if manual else []
    decisions=[];waiting=[]
    for need in needs:
        matching=sorted((item for item in fresh if item['role']==need['role'] and need['capability'] in item['capabilities']),key=lambda item:item['release_id'])
        # Preserve an already selected version of the same named tool.
        matching=[item for item in matching if not any(old['role']==item['role'] and old['name']==item['name'] and old['release_id']!=item['release_id'] for old in selections)]
        if not matching:
            status='required_unavailable' if need['required'] else 'builtin_fallback'
            decisions.append(dict(need,status=status,reason=need['reason'],selection=None,availability_reason='현재 담당·권한 범위에서 설치 및 검증을 완료한 후보가 없습니다.'))
            if need['required']:waiting.append(need)
            continue
        candidate=matching[0]
        document=task_routing.preview(store,dict(task_id=task_id,required=[dict(role=need['role'],capability=need['capability'])],preference='balanced',
            combinations={need['role']:candidate['combination']},allow_delegation=False,trial=False,release_ids=[candidate['release_id']]))
        if not document['ready']:raise ValueError('선정 중 도구 검증 상태가 변경되었습니다. 작업 준비를 다시 실행하세요.')
        choice=document['selections'][0]
        if not any(item['role']==choice['role'] and item['release_id']==choice['release_id'] for item in selections):selections.append(choice)
        decisions.append(dict(need,status='selected',selection={key:choice[key] for key in ('release_id','name','version','kind','role')},permissions=candidate['permissions']))
    if sum(len(item['body'].encode()) for item in selections)>256*1024:raise ValueError('선택한 도구 지침이 실행 한도를 초과합니다.')
    manifest=dict(task_id=task_id,revision=revision,selections=selections,ready=not waiting,trial=bool(manual and manual.get('trial')),created_at=now())
    return dict(decisions=decisions,manual_preserved=bool(manual),waiting=waiting,manifest=manifest)

def report(store,state):
    """Report assignment vs instruction delivery; never infer use from an AI claim."""
    manifest=state.get('tool_manifest') or {}
    result=[]
    with store.connect() as db:
        rows=db.execute('SELECT id,role,status,tool,manifest_snapshot FROM workspace_runs WHERE flow_id=? ORDER BY created_at',(state['id'],)).fetchall()
    for choice in manifest.get('selections',[]):
        assigned=[];delivered=[];observed=[]
        for row in rows:
            snapshot=json.loads(row['manifest_snapshot'] or '{}')
            if row['tool']=='validator' or row['role']!=choice['role'] or not any(item['release_id']==choice['release_id'] and item['role']==choice['role'] for item in snapshot.get('selections',[])):continue
            assigned.append(row['id'])
            if row['status']=='succeeded':delivered.append(row['id'])
            if choice['kind']=='mcp' and observed_call(store,row['id'],choice['release_id']):observed.append(row['id'])
        status='pending' if not assigned else 'assigned'
        if delivered:status='instructions_delivered' if choice['kind']!='mcp' else 'connected_for_run'
        if observed:status='call_observed'
        result.append(dict(name=choice['name'],version=choice['version'],role=choice['role'],kind=choice['kind'],release_id=choice['release_id'],status=status,runs=assigned,observed_runs=observed))
    return result

def observed_call(store,run_id,release_id):
    server='tool_'+release_id[:12]
    pending=''
    with store.connect() as db:
        for row in db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq",(run_id,)):
            pending+=row['text']
            while '\n' in pending:
                line,pending=pending.split('\n',1)
                try:event=json.loads(line)
                except ValueError:continue
                if not isinstance(event,dict):continue
                item=event.get('item') or {}
                if isinstance(item,dict) and event.get('type')=='item.completed':
                    if item.get('type')=='mcp_tool_call' and item.get('server')==server:return True
                    if item.get('type')=='tool_call' and str(item.get('name','')).startswith(server+'_'):return True
                if event.get('type')=='assistant':
                    message=event.get('message')
                    contents=message.get('content') if isinstance(message,dict) else None
                    for content in contents if isinstance(contents,list) else []:
                        if isinstance(content,dict) and content.get('type')=='tool_use' and str(content.get('name','')).startswith('mcp__'+server+'__'):return True
    return False
