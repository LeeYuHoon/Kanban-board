import copy
import json
import unittest
from kanban.team_preparation import parse

ASSIGNMENTS={stage:dict(tool='codex',model='qa',effort='medium') for stage in ('plan','code','test','review')}
BRIEF=dict(objective='Fix the answer',evidence=['app.py defines ANSWER=0'],questions=[],excluded=['No database changes'],roles=[
    dict(id='backend',name='Backend',reason='Calculation changes',goal='Return 42',scope='app.py',deliverable='Updated function',acceptance='ANSWER equals 42',stage='code',stages=['plan','code'],depends_on=[]),
    dict(id='qa',name='QA',reason='Prevent regressions',goal='Verify the answer',scope='test_app.py',deliverable='Test results',acceptance='Existing tests pass',stage='test',stages=['test'],depends_on=['backend'])])

class PreparationTests(unittest.TestCase):
    def test_assignments_are_from_existing_team(self):
        result=parse(json.dumps(BRIEF),ASSIGNMENTS)
        self.assertEqual(result['roles'][0]['assignment'],ASSIGNMENTS['code'])
        self.assertEqual(result['roles'][1]['depends_on'],['backend'])

    def test_questions_may_be_plain_text_or_carry_options_and_a_reason(self):
        brief=dict(BRIEF,questions=['로그인 방식은?',dict(question='저장소는?',options=['SQLite','Postgres'],reason='배포가 달라짐'),dict(question='기한은?')])
        result=parse(json.dumps(brief),ASSIGNMENTS)
        self.assertEqual(result['questions'],['로그인 방식은?','저장소는?','기한은?'])
        self.assertEqual(result['question_details'],[dict(question='로그인 방식은?',options=[],reason=''),
            dict(question='저장소는?',options=['SQLite','Postgres'],reason='배포가 달라짐'),dict(question='기한은?',options=[],reason='')])
        self.assertEqual(parse(json.dumps(BRIEF),ASSIGNMENTS)['question_details'],[])
        for invalid in ([dict(options=['a'])],[dict(question='q',options=['a','a'])],[dict(question='q',options=['a']*7)],[dict(question='q',command='x')],[7],'질문',[dict(question='')]):
            with self.assertRaises(ValueError):parse(json.dumps(dict(BRIEF,questions=invalid)),ASSIGNMENTS)

    def test_tool_requests_cannot_supply_commands_or_permissions(self):
        brief=copy.deepcopy(BRIEF)
        need=dict(role='test',capability='browser',reason='Check mobile interactions',required=False)
        brief['tools']=[need]
        self.assertEqual(parse(json.dumps(brief),ASSIGNMENTS)['tools'],[need])
        for invalid in [dict(need,command='install something'),dict(need,required='false'),dict(need,role='unknown')]:
            brief['tools']=[invalid]
            with self.assertRaises(ValueError):parse(json.dumps(brief),ASSIGNMENTS)

    def test_tool_ownership_must_match_existing_role_and_stage(self):
        brief=copy.deepcopy(BRIEF)
        need=dict(role='code',role_ids=['backend'],capability='editing',reason='Backend implementation',required=False)
        brief['tools']=[need]
        self.assertEqual(parse(json.dumps(brief),ASSIGNMENTS)['tools'],[need])
        for owners in [['unknown'],['qa'],['backend','backend'],'backend']:
            brief['tools']=[dict(need,role_ids=owners)]
            with self.subTest(owners=owners),self.assertRaises(ValueError):parse(json.dumps(brief),ASSIGNMENTS)
        brief['tools']=[dict(need,role_ids=[])]
        self.assertEqual(parse(json.dumps(brief),ASSIGNMENTS)['tools'][0]['role_ids'],[])

    def test_long_lists_of_notes_are_cut_instead_of_stopping_the_task(self):
        # A real brief once listed 17 pieces of evidence and stopped the task.
        brief=dict(BRIEF,evidence=['home.html line %d'%n for n in range(17)],excluded=['role %d'%n for n in range(20)])
        result=parse(json.dumps(brief),ASSIGNMENTS)
        self.assertEqual((len(result['evidence']),result['evidence'][-1],len(result['excluded'])),(16,'home.html line 15',16))
        with self.assertRaises(ValueError):parse(json.dumps(dict(BRIEF,evidence='app.py')),ASSIGNMENTS)

    def test_invalid_briefs_do_not_reach_design(self):
        cases=[]
        item=copy.deepcopy(BRIEF);item['roles'][0]['depends_on']=['qa'];cases.append(item)
        item=copy.deepcopy(BRIEF);item['roles'][1]['depends_on']=['unknown'];cases.append(item)
        item=copy.deepcopy(BRIEF);item['roles'][1]['id']='backend';cases.append(item)
        item=copy.deepcopy(BRIEF);item['roles']=item['roles'][:1];cases.append(item)
        item=copy.deepcopy(BRIEF);item['roles'][0]['acceptance']='';cases.append(item)
        item=copy.deepcopy(BRIEF);item['evidence']=[];cases.append(item)
        item=copy.deepcopy(BRIEF);item['roles'][0]['assignment']={'tool':'untrusted'};cases.append(item)
        for item in cases:
            with self.subTest(item=item),self.assertRaises(ValueError):parse(json.dumps(item),ASSIGNMENTS)
        with self.assertRaises(ValueError):parse('not JSON',ASSIGNMENTS)
