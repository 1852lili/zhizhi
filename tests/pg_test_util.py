"""Isolate integration tests in a dedicated PostgreSQL database."""
import os
from urllib.parse import urlsplit, urlunsplit

import psycopg
from dotenv import load_dotenv


def configure_test_database():
    load_dotenv('.env')
    raw = os.environ['DATABASE_URL'].replace('postgresql+psycopg://','postgresql://',1)
    parsed = urlsplit(raw)
    name = 'zhizhi_test'
    admin_url = urlunsplit((parsed.scheme,parsed.netloc,'/postgres','',''))
    with psycopg.connect(admin_url,autocommit=True) as db:
        if not db.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone():
            db.execute('CREATE DATABASE zhizhi_test')
    os.environ['DATABASE_URL'] = urlunsplit((parsed.scheme,parsed.netloc,'/'+name,'',''))
    from src.shared import pg_storage
    pg_storage._schema_ready = False
    with pg_storage.connect() as db:
        db.execute('TRUNCATE zz_users,zz_login_attempts,zz_chunks,zz_indexed_docs RESTART IDENTITY CASCADE')
        if db.execute("SELECT to_regclass('public.checkpoints')").fetchone()['to_regclass']:
            db.execute('TRUNCATE checkpoints,checkpoint_blobs,checkpoint_writes CASCADE')

