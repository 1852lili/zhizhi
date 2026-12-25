"""Research workspace API backed by PostgreSQL."""
from src.shared import pg_storage


def chat_context(root, space_id, session_id):
    return pg_storage.chat_context(root, space_id, session_id)


def append_chat(root, space_id, session_id, question, answer, summary=None, through=None,
                citations=None, agent='zhizhi-chat', decision=None,
                secondary_analysis=None, secondary_paper_id=None, job_id=None, task_stage=None):
    return pg_storage.append_chat(root, space_id, session_id, question, answer, summary, through,
                                  citations, agent, decision, secondary_analysis, secondary_paper_id,
                                  job_id=job_id, task_stage=task_stage)


def handle(handler, root):
    return pg_storage.handle(handler, root)
