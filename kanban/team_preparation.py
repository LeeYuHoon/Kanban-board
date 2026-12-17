"""Validated, durable expertise brief; execution assignments stay within the task team."""
import json
from pathlib import PurePosixPath

PROMPT = '''작업 준비 단계입니다. 파일을 수정하지 마세요. 프로젝트 규칙과 관련 코드·테스트를 읽고 목표에 필요한 최소 전문 역할을 정하세요.
직군을 사용자에게 선택시키지 마세요. PM 조율은 설계 담당이 겸임합니다. 디자이너는 필요하면 설계와 구현 확인에 참여하고, DB 변경이 없으면 DBA를 추가하지 마세요.
전문 역할 수는 AI 동시 실행 수가 아닙니다. 검증 책임(test 또는 review)은 반드시 포함하세요. 관찰한 파일 경로 등 근거와 추측을 구분하세요.
명령 실행이나 추가 권한을 요청하는 대신 확인하지 못한 중요 요구사항을 questions에 기록하세요. questions가 있으면 설계 전에 사용자에게 먼저 묻고 답을 받아 전달합니다. 코드와 문서로 스스로 확인할 수 있는 것은 묻지 말고, 답에 따라 설계가 달라지는 결정만 물으세요.
questions 항목은 문자열이거나 {"question":"질문","options":["선택지 2~5개"],"reason":"이 결정이 필요한 이유"} 형식입니다. 선택지를 줄 수 있으면 객체 형식을 쓰세요.
도구는 기능을 먼저 정하고 전달된 설치·검증 완료 후보 중에서 선택하세요. 기본 파일 읽기·편집·검증 명령만으로 충분하면 tools를 빈 배열로 두세요.
tools 항목은 {"role":"code","role_ids":["frontend"],"capability":"필요 기능","reason":"사용 목적과 선정 이유","required":false} 형식입니다. role은 plan/code/test/review 중 하나이며 실행 단계입니다. role_ids는 이 도구를 사용할 전문 직군의 id 목록이며 해당 단계에 참여하는 직군만 지정하세요. 단계 공통 도구이면 빈 배열로 둡니다. 외부 도구 없이 기본 기능으로 대체 가능할 때만 required=false로 지정하세요. 필수 도구가 없으면 required=true로 기록하고 임의 설치·권한 확대하지 마세요.
JSON 객체 하나로만 응답하세요. 아래 형식을 정확히 사용하세요. evidence·excluded·questions·tools는 각각 16개 이하, roles는 1~8개, id는 서로 다른 짧은 문자열, depends_on은 다른 역할 id 배열이며 순환하면 안 됩니다.
code 단계에 참여하는 역할은 선택적으로 files(수정할 프로젝트 상대 경로·패턴 배열, 예: ["web/header.js","web/*.css"])를 지정하세요. 실제로 확인한 경로만 쓰고, 범위가 겹치는 역할은 한 담당이 함께 수행합니다. stage는 plan/code/test/review 중 하나이며 기존 기본 AI를 배정합니다. stages는 참여 단계 목록입니다. objective는 전체 목표, reason은 선정 이유, goal은 역할 목표, scope는 담당 범위, deliverable은 결과물, acceptance는 확인 가능한 완료 조건입니다.
{"objective":"목표","evidence":["실제로 확인한 파일과 관찰"],"questions":[],"tools":[],"excluded":["제외한 역할과 이유"],"roles":[{"id":"frontend","name":"프론트엔드","reason":"이유","goal":"목표","scope":"범위","deliverable":"결과물","acceptance":"완료 조건","stage":"code","stages":["plan","code"],"depends_on":[]},{"id":"qa","name":"QA","reason":"이유","goal":"목표","scope":"검증 범위","deliverable":"검증 기록","acceptance":"통과 조건","stage":"test","stages":["plan","test"],"depends_on":["frontend"]}]}
'''

def parse(raw, assignments):
    if len(raw)>24000:raise ValueError('작업 준비 응답이 너무 깁니다.')
    raw=raw.strip()
    if raw.startswith('```') and raw.endswith('```'):raw='\n'.join(raw.splitlines()[1:-1])
    try:data=json.loads(raw)
    except (TypeError,ValueError):raise ValueError('작업 준비 응답이 올바른 JSON이 아닙니다.') from None
    def text(value):
        if not isinstance(value,str) or not value.strip() or len(value)>2000:raise ValueError('작업 준비 항목에 구체적인 설명이 필요합니다.')
        return value.strip()
    def texts(value):
        if not isinstance(value,list) or len(value)>16:raise ValueError('작업 준비 목록 형식이 잘못되었습니다.')
        return [text(item) for item in value]
    if not isinstance(data,dict) or set(data)-{'tools'}!={'objective','evidence','questions','excluded','roles'}:raise ValueError('작업 준비 응답 필드를 확인하세요.')
    # Notes only: a longer list costs nothing to cut, while failing would stop the whole task.
    result={key:texts(data[key][:16] if isinstance(data[key],list) else data[key]) for key in ('evidence','excluded')}
    if not isinstance(data['questions'],list) or len(data['questions'])>16:raise ValueError('작업 준비 목록 형식이 잘못되었습니다.')
    details=[]
    for item in data['questions']:
        if isinstance(item,str):details.append(dict(question=text(item),options=[],reason=''))
        elif isinstance(item,dict) and set(item)-{'options','reason'}=={'question'}:
            options=texts(item.get('options',[]))
            if len(options)>6 or len(set(options))!=len(options) or any(len(option)>300 for option in options):raise ValueError('질문 선택지는 서로 다른 6개 이하의 짧은 문장이어야 합니다.')
            details.append(dict(question=text(item['question']),options=options,reason=text(item['reason']) if item.get('reason') else ''))
        else:raise ValueError('질문 형식을 확인하세요.')
    # `questions` stays a list of plain strings for everything that already reads it.
    result['questions']=[item['question'] for item in details];result['question_details']=details
    result['objective']=text(data['objective'])
    needs=data.get('tools',[])
    if not isinstance(needs,list) or len(needs)>16:raise ValueError('도구 요구사항은 16개 이하여야 합니다.')
    result['tools']=[]
    for need in needs:
        if not isinstance(need,dict) or set(need)-{'role_ids'}!={'role','capability','reason','required'} or need['role'] not in assignments or type(need['required']) is not bool:raise ValueError('도구 요구사항 형식을 확인하세요.')
        capability=text(need['capability'])
        if len(capability)>160:raise ValueError('필요 기능 이름이 너무 깁니다.')
        result['tools'].append(dict(role=need['role'],capability=capability,reason=text(need['reason']),required=need['required']))
        if 'role_ids' in need:
            owners=texts(need['role_ids'])
            if len(owners)!=len(set(owners)):raise ValueError('도구 적용 직군이 중복되었습니다.')
            result['tools'][-1]['role_ids']=owners
    if not result['evidence']:raise ValueError('프로젝트 확인 근거가 필요합니다.')
    if not isinstance(data['roles'],list) or not 1<=len(data['roles'])<=8:raise ValueError('전문 역할은 1~8개여야 합니다.')
    roles=[]
    for item in data['roles']:
        fields={'id','name','reason','goal','scope','deliverable','acceptance','stage','stages','depends_on'}
        if not isinstance(item,dict) or set(item)-{'files'}!=fields:raise ValueError('역할 구성 필드를 확인하세요.')
        role={key:text(item[key]) for key in fields-{'stages','depends_on'}}
        role['stages']=texts(item['stages']);role['depends_on']=texts(item['depends_on'])
        if 'files' in item:
            # Optional edit scope: lets independent roles run as separate sub-tasks.
            role['files']=texts(item['files'])
            if not role['files'] or len(role['files'])>30 or any(len(name)>200 or PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts or '\\' in name or '.git' in PurePosixPath(name).parts for name in role['files']):
                raise ValueError('역할 수정 범위는 프로젝트 안의 상대 경로·패턴으로 지정하세요.')
        if role['stage'] not in assignments or not role['stages'] or not set(role['stages'])<=set(assignments) or role['stage'] not in role['stages']:raise ValueError('지원하지 않는 담당 단계입니다.')
        role['assignment']=dict(assignments[role['stage']])
        roles.append(role)
    ids=[role['id'] for role in roles]
    if len(set(ids))!=len(ids):raise ValueError('역할 ID가 중복되었습니다.')
    for need in result['tools']:
        for owner in need.get('role_ids',[]):
            role=next((role for role in roles if role['id']==owner),None)
            if role is None or need['role'] not in role['stages']:raise ValueError('도구 적용 직군과 참여 단계가 일치하지 않습니다.')
    if not any(role['stage'] in ('test','review') for role in roles):raise ValueError('테스트·검수 책임을 배정해야 합니다.')
    pending={role['id']:set(role['depends_on']) for role in roles}
    if any(not deps<=set(ids) for deps in pending.values()):raise ValueError('존재하지 않는 선행 역할입니다.')
    while pending:
        ready={key for key,deps in pending.items() if not deps}
        if not ready:raise ValueError('역할 의존성이 순환합니다.')
        pending={key:deps-ready for key,deps in pending.items() if key not in ready}
    return dict(result,roles=roles,version=1)
