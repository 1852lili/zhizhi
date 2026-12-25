"""Real LangGraph routing and checkpoint checks with model calls replaced."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from langgraph.checkpoint.postgres import PostgresSaver

from src.feature_02_literature_analysis.agent_graph import build_graph, run_chat, run_initial_report
from src.shared.workspace_store import append_chat, chat_context
from src.shared.pg_storage import connect, save_state, dsn
from src.shared.auth import register
from pg_test_util import configure_test_database


def handoff(agent, paper_id=''):
    return {'tool_calls': [{'function': {'name': 'handoff',
            'arguments': json.dumps({'agent': agent, 'paper_id': paper_id})}}]}


class AgentGraphTests(unittest.TestCase):
    def setUp(self):
        configure_test_database()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.owner = register(self.root,'测试','graph@example.com','strong-password-123')['id']
        self.paper_id = 'upload:' + 'a' * 24
        self.report = {'documents': [{'id': self.paper_id, 'title': '论文 A',
                                      'organizedAnalysis': {'sections': []}}]}

    def tearDown(self):
        self.temp.cleanup()

    def call_chat(self, question, session='session1'):
        return run_chat(question, self.report, [], root=self.root, user_id='user1', space_id='space1',
                        session_id=session, memories=[], summary='')

    def test_initial_analysis_is_automatic_and_does_not_call_master_model(self):
        with patch('src.feature_02_literature_analysis.agent_graph._complete') as model:
            output = run_initial_report(self.report, lambda report: {**report, 'analyzed': True})
        self.assertTrue(output['analyzed'])
        model.assert_not_called()

    def test_chat_handoff_does_not_run_organizer(self):
        with patch('src.feature_02_literature_analysis.agent_graph._complete', return_value=handoff('chat')), patch(
                'src.feature_02_literature_analysis.agent_graph.organize') as organizer, patch(
                'src.feature_02_literature_analysis.agent_graph.chat_agent', return_value={'answer': '你好', 'citations': []}) as chat:
            result = self.call_chat('你好')
        self.assertEqual(result['answer'], '你好')
        self.assertEqual(result['handoff'], 'chat')
        organizer.assert_not_called()
        chat.assert_called_once()

    def test_explicit_secondary_analysis_hands_off_then_returns_to_chat(self):
        focused = {'sections': [], 'url': '/api/parsed/' + 'a' * 24 + '/focus.json'}
        with patch('src.feature_02_literature_analysis.agent_graph._complete', return_value=handoff('paper_organizer', self.paper_id)), patch(
                'src.feature_02_literature_analysis.agent_graph.organize', return_value=focused) as organizer, patch(
                'src.feature_02_literature_analysis.agent_graph.chat_agent', return_value={'answer': '二次分析完成', 'citations': []}) as chat:
            result = self.call_chat('请重新深入分析这篇论文的方法')
        self.assertEqual(result['handoff'], 'paper_organizer')
        self.assertEqual(result['secondaryAnalysis']['paperId'], self.paper_id)
        organizer.assert_called_once()
        self.assertEqual(chat.call_args.args[1]['documents'][0]['organizedAnalysis'], focused)
        self.assertEqual(chat.call_args.kwargs['route_override']['action'], 'search_knowledge_base')
        self.assertEqual(self.report['documents'][0]['organizedAnalysis'], {'sections': []})

    def test_secondary_analysis_is_saved_without_replacing_initial_report(self):
        with connect() as db:
            save_state(db,self.owner,{'spaces': [
                {'id': 'space1', 'name': '空间', 'files': [], 'sessions': [
                    {'id': 'session1', 'title': '会话', 'report': self.report, 'messages': []}]}],
                'activeSpace':'space1','activeSession':'session1'})
        focused = {'sections': [], 'url': '/api/parsed/a/focus.json'}
        append_chat(self.root, 'space1', 'session1', '重新分析', '结果',
                    secondary_analysis=focused, secondary_paper_id=self.paper_id)
        stored = chat_context(self.root, 'space1', 'session1')[1]['report']['documents'][0]
        self.assertEqual(stored['organizedAnalysis'], {'sections': []})
        self.assertEqual(stored['secondaryAnalyses'], [focused])

    def test_invalid_paper_id_cannot_start_secondary_analysis(self):
        with patch('src.feature_02_literature_analysis.agent_graph._complete', return_value=handoff('paper_organizer', 'other')), patch(
                'src.feature_02_literature_analysis.agent_graph.organize') as organizer, patch(
                'src.feature_02_literature_analysis.agent_graph.chat_agent', return_value={'answer': '请明确论文', 'citations': []}):
            result = self.call_chat('重新分析')
        self.assertEqual(result['handoff'], 'chat')
        organizer.assert_not_called()

    def test_checkpoints_are_separated_by_session(self):
        with patch('src.feature_02_literature_analysis.agent_graph._complete', return_value=handoff('chat')), patch(
                'src.feature_02_literature_analysis.agent_graph.chat_agent', return_value={'answer': '收到', 'citations': []}):
            self.call_chat('第一会话问题', 'session1')
            self.call_chat('第二会话问题', 'session2')
        with PostgresSaver.from_conn_string(dsn()) as saver:
            graph = build_graph(checkpointer=saver)
            first = graph.get_state({'configurable': {'thread_id': 'user1:space1:session1'}})
            second = graph.get_state({'configurable': {'thread_id': 'user1:space1:session2'}})
        self.assertEqual(first.values['question'], '第一会话问题')
        self.assertEqual(second.values['question'], '第二会话问题')

    def test_same_space_and_session_ids_are_separated_by_user(self):
        with patch('src.feature_02_literature_analysis.agent_graph._complete', return_value=handoff('chat')), patch(
                'src.feature_02_literature_analysis.agent_graph.chat_agent', return_value={'answer': '收到', 'citations': []}) as chat:
            self.call_chat('用户一的问题')
            run_chat('用户二的问题', self.report, [], root=self.root, user_id='user2',
                     space_id='space1', session_id='session1', memories=[], summary='')
            self.assertEqual(chat.call_args.args[2], [])
        with PostgresSaver.from_conn_string(dsn()) as saver:
            graph = build_graph(checkpointer=saver)
            first = graph.get_state({'configurable': {'thread_id': 'user1:space1:session1'}})
            second = graph.get_state({'configurable': {'thread_id': 'user2:space1:session1'}})
        self.assertEqual(first.values['question'], '用户一的问题')
        self.assertEqual(second.values['question'], '用户二的问题')

    def test_next_turn_reads_checkpoint_memory_and_recovers_if_transcript_differs(self):
        with patch('src.feature_02_literature_analysis.agent_graph._complete', return_value=handoff('chat')), patch(
                'src.feature_02_literature_analysis.agent_graph.chat_agent', return_value={'answer': '第一答复', 'citations': []}) as chat:
            self.call_chat('第一问题')
            persisted = [{'role': 'user', 'text': '第一问题'},
                         {'role': 'assistant', 'text': '第一答复'}]
            run_chat('第二问题', self.report, persisted, root=self.root, user_id='user1', space_id='space1',
                     session_id='session1', memories=[], summary='')
            self.assertEqual(chat.call_args.args[2], persisted)
            # A failed workspace append leaves checkpoint and transcript out of
            # sync; the next invocation must recover from the durable transcript.
            run_chat('恢复问题', self.report, [], root=self.root, user_id='user1', space_id='space1',
                     session_id='session1', memories=[], summary='')
            self.assertEqual(chat.call_args.args[2], [])


if __name__ == '__main__':
    unittest.main()
