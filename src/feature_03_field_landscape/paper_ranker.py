"""BM25, Aliyun text embeddings and reciprocal rank fusion."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import logging
import os
import re

from rank_bm25 import BM25Plus
import numpy as np
import requests
import psycopg

from src.shared import pg_storage

_log = logging.getLogger(__name__)
_DEFAULT_ENDPOINT = 'https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding'
_DIMENSIONS = 768


def _tokens(text):
    return re.findall(r'[a-z0-9]+|[\u3400-\u9fff]', text.casefold())


def _paper_text(paper):
    return paper['title'] + '\n' + (paper.get('abstract') or '')


class PaperRanker:
    def __init__(self, *, use_embeddings=True, http=requests):
        self.use_embeddings = use_embeddings
        self.http = http
        self.model = os.getenv('FIELD_EMBEDDING_MODEL') or 'text-embedding-v4'
        existing = os.getenv('EMBEDDING_BASE_URL', '')
        endpoint = existing.replace('/multimodal-embedding/multimodal-embedding', '/text-embedding/text-embedding')
        self.endpoint = os.getenv('FIELD_EMBEDDING_BASE_URL') or (endpoint if endpoint != existing else _DEFAULT_ENDPOINT)
        self.vectors = {}
        self.mode = 'bm25_rrf'
        self.warning = ''

    def _fingerprint(self, text):
        return hashlib.sha256(f'{self.endpoint}\n{self.model}\n{_DIMENSIONS}\n{text}'.encode('utf-8')).hexdigest()

    def _cached_papers(self, texts):
        hashes = {self._fingerprint(text): text for text in texts}
        try:
            with pg_storage.connect() as db:
                rows = db.execute('SELECT fingerprint, embedding FROM zz_field_embedding_cache WHERE fingerprint = ANY(%s)', (list(hashes),)).fetchall()
            for row in rows:
                vector = np.asarray(row['embedding'], dtype=np.float32)
                if vector.shape == (_DIMENSIONS,) and np.isfinite(vector).all() and np.linalg.norm(vector) > 0:
                    self.vectors['paper', hashes[row['fingerprint']]] = vector / np.linalg.norm(vector)
        except (psycopg.Error, RuntimeError):
            _log.warning('Field embedding cache unavailable; using in-memory cache.')

    def _save_papers(self, texts, vectors):
        try:
            with pg_storage.connect() as db:
                with db.cursor() as cursor:
                    cursor.executemany('INSERT INTO zz_field_embedding_cache(fingerprint, embedding) VALUES (%s, %s) ON CONFLICT DO NOTHING',
                        [(self._fingerprint(text), vector.tolist()) for text, vector in zip(texts, vectors)])
        except (psycopg.Error, RuntimeError):
            _log.warning('Could not persist field paper embeddings.')

    def _request_batch(self, texts, kind):
        key = os.getenv('EMBEDDING_API_KEY') or os.getenv('DASHSCOPE_API_KEY')
        if not key:
            raise RuntimeError('未配置 EMBEDDING_API_KEY')
        response = self.http.post(self.endpoint, headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
            json={'model': self.model, 'input': {'texts': texts}, 'parameters': {'text_type': 'query' if kind == 'query' else 'document', 'dimension': _DIMENSIONS}}, timeout=45)
        response.raise_for_status()
        items = response.json()['output']['embeddings']
        if sorted(item['text_index'] for item in items) != list(range(len(texts))):
            raise ValueError('Embedding result indices do not match the input batch')
        values = np.asarray([item['embedding'] for item in sorted(items, key=lambda item: item['text_index'])], dtype=np.float32)
        if values.shape != (len(texts), _DIMENSIONS) or not np.isfinite(values).all() or np.any(np.linalg.norm(values, axis=1) == 0):
            raise ValueError('Aliyun returned invalid embeddings')
        return values / np.linalg.norm(values, axis=1, keepdims=True)

    def _encode(self, texts, kind):
        missing = list(dict.fromkeys(text for text in texts if (kind, text) not in self.vectors))
        if missing and kind == 'paper':
            self._cached_papers(missing)
            missing = [text for text in missing if (kind, text) not in self.vectors]
        if missing:
            batches = [missing[offset:offset+10] for offset in range(0, len(missing), 10)]
            with ThreadPoolExecutor(max_workers=4) as executor:
                for batch, values in zip(batches, executor.map(lambda batch: self._request_batch(batch, kind), batches)):
                    self.vectors.update({(kind, text): value for text, value in zip(batch, values)})
                    if kind == 'paper':
                        self._save_papers(batch, values)
        return np.stack([self.vectors[kind, text] for text in texts])

    def rank(self, papers, queries):
        if not papers:
            return []
        queries = list(dict.fromkeys(query for query in queries if _tokens(query)))
        texts = [_paper_text(paper) for paper in papers]
        documents = [_tokens(paper['title']) * 2 + _tokens(paper.get('abstract') or '') for paper in papers]
        bm25 = BM25Plus(documents)
        lexical_scores = [bm25.get_scores(_tokens(query)) for query in queries]
        rankings = [np.argsort(-scores, kind='stable') for scores in lexical_scores if len(scores) and np.ptp(scores) > 0]
        if self.use_embeddings and queries and not self.warning:
            try:
                query_vectors = self._encode(queries, 'query')
                paper_vectors = self._encode(texts, 'paper')
                rankings.extend(np.argsort(-(query_vectors @ paper_vectors.T), axis=1, kind='stable'))
                self.mode = 'bm25_aliyun_rrf'
            except (RuntimeError, ValueError, TypeError, KeyError, requests.RequestException) as exc:
                self.warning = '阿里云文本向量接口暂不可用，使用 BM25 与多查询 RRF 排序。'
                self.mode = 'bm25_rrf'
                _log.warning('%s (%s)', self.warning, type(exc).__name__)
        scores = defaultdict(float)
        for ranking in rankings:
            for rank, index in enumerate(ranking, 1):
                scores[int(index)] += 1 / (60 + rank)
        return [{**papers[index], 'rankingScore': round(scores[index], 8)}
                for index in sorted(range(len(papers)), key=lambda index: (-scores[index], not bool(papers[index].get('abstract')), index))]


