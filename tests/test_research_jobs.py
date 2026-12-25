"""PostgreSQL-backed research task lifecycle and mid-run revision checks."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from pg_test_util import configure_test_database
from src.shared.auth import register
from src.shared.pg_storage import connect, save_state
from src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs import control_job, create_job, public_job
from src.shared.workspace_store import chat_context


def wait_for(root, job_id, status, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = public_job(root, job_id)
        if job['status'] == status:
            return job
        time.sleep(.04)
    raise AssertionError(f'任务未进入 {status}，当前状态：{job}')


class ResearchJobTests(unittest.TestCase):
    def setUp(self):
        configure_test_database()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.owner = register(self.root, '测试', 'research-job@example.com', 'strong-password-123')['id']
        self.report = {'documents': [
            {'id': 'paper-a', 'title': '论文 A', 'sections': {}},
            {'id': 'paper-b', 'title': '论文 B', 'sections': {}},
            {'id': 'paper-c', 'title': '论文 C', 'sections': {}},
        ]}
        with connect() as db:
            save_state(db, self.owner, {'spaces': [{'id': 'space1', 'name': '空间', 'files': [],
                'sessions': [{'id': 'session1', 'title': '会话', 'report': self.report, 'messages': []}]}],
                'activeSpace': 'space1', 'activeSession': 'session1'})

    def tearDown(self):
        self.temp.cleanup()

    def test_plan_is_visible_and_can_be_edited_before_execution(self):
        plan = {'paperIds': ['paper-a', 'paper-b'], 'aspects': ['方法']}
        finding = lambda question, plan, paper_id, report, **kw: {
            'paperId': paper_id, 'title': paper_id, 'status': 'completed',
            'claims': [{'claim': '方法', 'evidenceRefs': [1]}], 'evidence': [
                {'paperId': paper_id, 'title': paper_id, 'text': '方法', 'page': 1}]}
        result = {'answer': 'A[1]和B[2]。', 'citations': [], 'agent': 'multi-paper-research'}
        with patch('src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.plan_research', return_value=plan), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.research_paper', side_effect=finding) as research, patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.synthesize_research', return_value=result) as synthesize:
            job_id = create_job(self.root, 'space1', 'session1', '比较 A 和 B')['id']
            ready = wait_for(self.root, job_id, 'ready')
            self.assertEqual(ready['plan']['paperIds'], ['paper-a', 'paper-b'])
            control_job(self.root, job_id, 'adjust',
                        paper_ids=['paper-a', 'paper-c'], aspects=['方法', '局限'])
            control_job(self.root, job_id, 'start')
            done = wait_for(self.root, job_id, 'completed')
        self.assertEqual(done['plan']['paperIds'], ['paper-a', 'paper-c'])
        self.assertEqual({call.args[2] for call in research.call_args_list}, {'paper-a', 'paper-c'})
        self.assertEqual(synthesize.call_args.args[1]['aspects'], ['方法', '局限'])
        messages = chat_context(self.root, 'space1', 'session1')[1]['messages']
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[1]['jobId'], job_id)

    def test_running_plan_adjustment_invalidates_stale_paper_result(self):
        entered, release = threading.Event(), threading.Event()
        plan = {'paperIds': ['paper-a', 'paper-b'], 'aspects': ['方法']}
        calls = []

        def research(question, current_plan, paper_id, report, **kw):
            calls.append((paper_id, tuple(current_plan['aspects'])))
            if len(calls) == 1:
                entered.set()
                release.wait(3)
            return {'paperId': paper_id, 'title': paper_id, 'status': 'completed',
                    'claims': [], 'evidence': []}

        with patch('src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.plan_research', return_value=plan), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.research_paper', side_effect=research), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.synthesize_research', return_value={
                    'answer': '结果', 'citations': [], 'agent': 'multi-paper-research'}):
            job_id = create_job(self.root, 'space1', 'session1', '比较论文')['id']
            wait_for(self.root, job_id, 'ready')
            control_job(self.root, job_id, 'start')
            self.assertTrue(entered.wait(3))
            control_job(self.root, job_id, 'adjust',
                        paper_ids=['paper-a', 'paper-b'], aspects=['实验条件'])
            release.set()
            done = wait_for(self.root, job_id, 'completed')
        self.assertEqual(done['revision'], 1)
        self.assertIn(('paper-a', ('实验条件',)), calls)
        self.assertIn(('paper-b', ('实验条件',)), calls)

    def test_pause_then_resume_keeps_finished_papers(self):
        entered, release = threading.Event(), threading.Event()
        calls = []

        def research(question, current_plan, paper_id, report, **kw):
            calls.append(paper_id)
            if paper_id == 'paper-a':
                entered.set()
                release.wait(3)
            return {'paperId': paper_id, 'title': paper_id, 'status': 'completed',
                    'claims': [], 'evidence': []}

        with patch('src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.plan_research', return_value={
                'paperIds': ['paper-a', 'paper-b'], 'aspects': []}), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.research_paper', side_effect=research), patch(
                'src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.synthesize_research', return_value={
                    'answer': '完成', 'citations': [], 'agent': 'multi-paper-research'}):
            job_id = create_job(self.root, 'space1', 'session1', '比较两篇')['id']
            wait_for(self.root, job_id, 'ready')
            control_job(self.root, job_id, 'start')
            self.assertTrue(entered.wait(3))
            control_job(self.root, job_id, 'pause')
            release.set()
            paused = wait_for(self.root, job_id, 'paused')
            self.assertTrue(paused['plan']['dependencies']['synthesis'])
            control_job(self.root, job_id, 'resume')
            wait_for(self.root, job_id, 'completed')
        self.assertEqual(sorted(calls), ['paper-a', 'paper-b'])

    def test_other_user_cannot_read_or_control_research_job(self):
        with patch('src.feature_02_literature_analysis.feature_02_03_multi_paper_discussion.research_jobs.plan_research', return_value={
                'paperIds': ['paper-a', 'paper-b'], 'aspects': []}):
            job_id = create_job(self.root, 'space1', 'session1', '比较两篇')['id']
            wait_for(self.root, job_id, 'ready')
        other_id = register(self.root, '另一人', 'other-research@example.com',
                            'strong-password-456')['id']
        other_root = self.root / 'data' / 'users' / other_id
        with self.assertRaises(ValueError):
            public_job(other_root, job_id)
        with self.assertRaises(ValueError):
            control_job(other_root, job_id, 'cancel')


if __name__ == '__main__':
    unittest.main()
