"""Run the field landscape search from a query to twenty verified papers."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
import logging
from xml.etree.ElementTree import ParseError

import requests

from src.feature_03_field_landscape import citation_expander, paper_sources, query_optimizer, relevance_screener
from src.feature_03_field_landscape.paper_ranker import PaperRanker
from . import abstract_recovery, specialist_sources

_log = logging.getLogger(__name__)
TARGET_PAPERS = 20
LANDSCAPE_ABSTRACT_TARGET = 80
LANDSCAPE_CANDIDATE_LIMIT = 500


class InsufficientPapers(ValueError):
    def __init__(self, message, screening, papers):
        super().__init__(message)
        self.screening = screening
        self.papers = papers


def collect(topic, *, session=requests, progress=lambda info: None, ranker=None,
            first_year=None, require_pdf=False, allow_partial=False, sort='relevance', layered=False):
    now = datetime.now(timezone.utc)
    if first_year is None:
        first_year = now.year - 4
    search_plan = query_optimizer.plan(topic)
    query = search_plan['query']
    queries = list(dict.fromkeys([query, *search_plan['variants']]))
    if query_optimizer.is_english_term(topic) and topic not in queries:
        queries.append(topic)
    ranker = ranker or PaperRanker()
    candidates, attempted, sources, failures = [], [], [], []
    cache = {}
    confirmed = {}
    def abstract_count():
        return sum(bool(p.get('abstract')) for p in confirmed.values())

    def analysis_target_met():
        if not layered:
            return len(confirmed) >= TARGET_PAPERS
        if search_plan['kind'] in ('tal', 'general_literal'):
            return len(confirmed) >= LANDSCAPE_CANDIDATE_LIMIT and abstract_count() >= LANDSCAPE_ABSTRACT_TARGET
        return abstract_count() >= LANDSCAPE_ABSTRACT_TARGET
    openaire_filters = []
    if require_pdf:
        openaire_filters.append('accessRight:Open Access')
    if layered:
        openaire_filters.append('hasAbstract:true')
    openaire_search = partial(paper_sources.openaire, filter_extra=','.join(openaire_filters)) if openaire_filters else paper_sources.openaire

    def notify(stage, source='', term=''):
        progress({'stage': stage, 'source': source or stage, 'query': term, 'accepted': len(confirmed),
                  'retrieved': len(candidates), 'abstracts': sum(bool(p.get('abstract')) for p in confirmed.values()),
                  'scope': search_plan['scope']})

    requested = set()

    def run_source(name, search, terms, lower=first_year, upper=now.year):
        records, rows = [], []
        for term in terms:
            record = {'source': name, 'query': term, 'firstYear': lower, 'lastYear': upper}
            records.append(record)
            try:
                papers = search(term, lower, upper, session)
                record['retrieved'] = len(papers)
                record['missingAbstracts'] = sum(abstract_recovery.needs_abstract(p) for p in papers)
                rows.extend(papers)
            except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, ParseError) as exc:
                record['status'] = 'unavailable'
                response = getattr(exc, 'response', None)
                if response is not None:
                    record['httpStatus'] = response.status_code
                else:
                    record['reason'] = ('连接超时' if isinstance(exc, requests.Timeout) else
                                        '证书或 TLS 连接异常' if isinstance(exc, requests.exceptions.SSLError) else
                                        '网络连接异常' if isinstance(exc, requests.RequestException) else '返回数据格式异常')
                _log.warning('%s field retrieval unavailable.', name)
                break
        return records, rows

    def accept(records, rows):
        attempted.extend(records)
        candidates.extend(rows)
        for record in records:
            name = record['source']
            if record.get('status') == 'unavailable':
                failures.append(name)
            elif record.get('retrieved') and name not in sources:
                sources.append(name)

    def retrieve(name, search, term, lower=first_year, upper=now.year):
        key = (name, term, lower, upper)
        if name in failures or key in requested:
            return
        requested.add(key)
        notify('retrieval', name, term)
        accept(*run_source(name, search, [term], lower, upper))

    def merged():
        papers = paper_sources.merge_papers(candidates, first_year, now.year)
        return [paper for paper in papers if paper.get('openAccessUrl')] if require_pdf else papers

    def rank(stage):
        notify(stage)
        ranked = ranker.rank(merged(), queries)
        confirmed.clear()
        for paper in ranked:
            decision = cache.get((paper['id'], paper['title'], paper.get('abstract', '')))
            if decision and decision.get('status') != 'uncertain':
                confirmed[paper['id']] = {**paper, 'relevance': decision}
        return ranked

    def screen_batch(papers):
        for paper in relevance_screener.screen(topic, search_plan, papers, cache):
            confirmed[paper['id']] = paper

    def unscreened(papers):
        return [p for p in papers if (p['id'], p['title'], p.get('abstract', '')) not in cache]

    fields = specialist_sources.disciplines(topic, search_plan)
    routes = [('OpenAIRE', openaire_search, queries),
              ('Crossref', paper_sources.crossref, queries),
              ('arXiv', paper_sources.arxiv, queries)]
    if 'vision' in fields:
        routes.append(('CVF', specialist_sources.cvf, ['|'.join(queries)]))
    for field, name, connector in [('nlp', 'ACL Anthology', specialist_sources.acl),
                                    ('medicine', 'PubMed', specialist_sources.pubmed),
                                    ('biology', 'Europe PMC', specialist_sources.europe_pmc)]:
        if field in fields:
            routes.append((name, connector, [query]))
    notify('retrieval', '、'.join(name for name, _, _ in routes), query)
    # Fetch providers in parallel but merge in stable order so IDs are repeatable.
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(run_source, *route) for route in routes]
        for job in jobs:
            accept(*job.result())
    # Fill a bounded set before seed selection, especially when missing evidence
    # would prevent a paper from passing a supervision constraint.
    base = merged()
    abstract_recovery.restore(base)
    incomplete = [p for p in base if abstract_recovery.needs_abstract(p)]
    recovery = {}
    if incomplete and (layered or allow_partial):
        priority = PaperRanker(use_embeddings=False).rank(incomplete, queries)
        recovery = abstract_recovery.recover(priority, lambda info: notify('abstract_recovery', info.get('source', ''), query),
                                             session=session, limit=12, quick=True)
        candidates.extend(p for p in priority[:12] if p.get('abstract'))
    initial = rank('initial_ranking')
    # Select and verify seed papers from a small high-ranked prefix, expanding
    # the prefix only when needed. Decisions are reused for final screening.
    seed_candidates = sorted(initial, key=lambda paper: (not bool(paper.get('abstract')),))
    for offset in range(0, min(80, len(seed_candidates)), 10):
        notify('seed_screening')
        screen_batch(seed_candidates[offset:offset+10])
        if len(confirmed) >= 5:
            break
    seeds = list(confirmed.values())[:10]
    expansion_records = []
    def expand_seeds(seeds):
        def expansion_progress(record):
            notify('citation_expansion', record['source'], record['query'])
        expanded, records = citation_expander.expand(seeds, first_year, now.year, session, progress=expansion_progress)
        expansion_records.extend(records)
        candidates.extend(expanded)
        for paper in expanded:
            for name in paper['sources']:
                if name not in sources:
                    sources.append(name)
    if seeds:
        expand_seeds(seeds)

    final_ranked = rank('final_ranking')
    # Re-evaluate only updated records and unscored candidates. A 40-paper
    # initial batch and subsequent 20-paper batches keep model usage bounded.
    def final_screen(ranked):
        if layered:
            # Preserve relevance order within each tier, with at least one
            # available-abstract candidate from each year considered early.
            abstracts = [p for p in ranked if p.get('abstract')]
            representatives = {}
            for paper in abstracts:
                representatives.setdefault(paper['year'], paper)
            prioritized = list({p['id']: p for p in [*representatives.values(), *abstracts, *ranked]}.values())
            pending = unscreened(prioritized)[:LANDSCAPE_CANDIDATE_LIMIT]
        else:
            pending = unscreened(ranked)
        offset, batch_size = 0, 40
        while offset < len(pending) and (allow_partial or not analysis_target_met()):
            notify('abstract_screening')
            screen_batch(pending[offset:offset+batch_size])
            offset += batch_size
            batch_size = 20

    final_screen(final_ranked)
    if len(seeds) < 5 and confirmed and (allow_partial or len(confirmed) < TARGET_PAPERS):
        extra_seeds = [p for p in confirmed.values() if p['id'] not in {seed['id'] for seed in seeds}][:10-len(seeds)]
        if extra_seeds:
            seeds.extend(extra_seeds)
            expand_seeds(extra_seeds)
            final_ranked = rank('final_ranking')
            final_screen(final_ranked)
    if len(confirmed) < TARGET_PAPERS or (layered and abstract_count() < LANDSCAPE_ABSTRACT_TARGET):
        # One extra targeted retrieval round distributes the broad task query
        # across years instead of repeating the same database result page.
        broad = search_plan['variants'][-1] if search_plan['variants'] else query
        covered_years = {p['year'] for p in confirmed.values() if p.get('abstract')}
        years = list(range(now.year, max(first_year, now.year-4)-1, -1))
        if layered:
            years.sort(key=lambda year: year in covered_years)
        for year in years:
            retrieve('OpenAIRE', openaire_search, broad, year, year)
        final_ranked = rank('supplemental_ranking')
        final_screen(final_ranked)

    if len(confirmed) < TARGET_PAPERS:
        for paper in relevance_screener.verify_uncertain(topic, search_plan, final_ranked, cache, session,
                desired=TARGET_PAPERS-len(confirmed), progress=lambda: notify('evidence_verification')):
            confirmed[paper['id']] = paper

    # Refresh decisions for merged records whose abstracts changed and use
    # the final ranking instead of the order in which screening was executed.
    ordered = []
    for paper in final_ranked:
        key = (paper['id'], paper['title'], paper.get('abstract', ''))
        decision = cache.get(key)
        if decision and decision.get('status') != 'uncertain':
            ordered.append({**paper, 'relevance': decision})
    uncertain = [{'id': paper['id'], 'title': paper['title'], 'year': paper['year'], 'sourceUrl': paper['sourceUrl'], 'reason': decision['reason']}
                 for paper in final_ranked if (decision := cache.get((paper['id'], paper['title'], paper.get('abstract', '')))) and decision.get('status') == 'uncertain']
    screened_count = sum((p['id'], p['title'], p.get('abstract', '')) in cache for p in final_ranked)
    diagnostics = {'originalQuery': topic, 'scope': search_plan['scope'], 'disciplines': fields, 'plannedQueries': queries, 'candidates': len(final_ranked),
                   'accepted': len(ordered), 'included': min(len(ordered), TARGET_PAPERS), 'screened': screened_count,
                   'rejected': screened_count-len(ordered)-len(uncertain), 'uncertain': len(uncertain),
                   'unscreened': len(final_ranked)-screened_count, 'uncertainPapers': uncertain,
                   'queries': attempted, 'abstractRecovery': recovery, 'rankingMode': ranker.mode, 'embeddingModel': ranker.model if ranker.mode == 'bm25_aliyun_rrf' else '', 'rankingWarning': ranker.warning,
                   'seedIds': [paper['id'] for paper in seeds], 'citationExpansion': expansion_records}
    if len(ordered) < TARGET_PAPERS and not allow_partial:
        diagnostics['included'] = 0
        detail = f"；部分请求失败：{'、'.join(failures)}" if failures else ''
        raise InsufficientPapers(f'对“{search_plan["scope"]}”检索到 {len(final_ranked)} 篇候选，仅 {len(ordered)} 篇通过范围筛选，至少需要 {TARGET_PAPERS} 篇{detail}。', diagnostics, ordered)

    if allow_partial:
        if sort == 'recent':
            ordered.sort(key=lambda p: (p['year'], p.get('date') or ''), reverse=True)
        papers = ordered
        diagnostics['included'] = len(papers)
        diagnostics['selectedIds'] = [p['id'] for p in papers]
        return {'query': query, 'retrievedAt': now.isoformat(), 'firstYear': first_year, 'lastYear': now.year,
                'papers': papers, 'yearlyCounts': {}, 'sources': sources, 'unavailableSources': failures, 'screening': diagnostics}

    if layered:
        # Retain the broader metadata sample while ensuring the analysis layer
        # cannot be displaced by abstract-less records at the candidate cutoff.
        eligible = [p for p in ordered if p.get('abstract')]
        representatives = {}
        for paper in eligible:
            representatives.setdefault(paper['year'], paper)
        preferred = list({p['id']: p for p in [*representatives.values(), *eligible]}.values())[:LANDSCAPE_ABSTRACT_TARGET]
        chosen = set(p['id'] for p in preferred)
        for paper in ordered:
            if len(chosen) >= LANDSCAPE_CANDIDATE_LIMIT:
                break
            chosen.add(paper['id'])
        metadata = [p for p in ordered if p['id'] in chosen]
        abstract_papers = [p for p in metadata if p.get('abstract')]
        # Cover every available year before filling the rest by relevance.
        representatives = {}
        for paper in abstract_papers:
            representatives.setdefault(paper['year'], paper)
        pool = {p['id']: p for p in [*representatives.values(), *abstract_papers]}
        analysis_papers = list(pool.values())[:LANDSCAPE_ABSTRACT_TARGET]
        core_pool = analysis_papers
        by_year = defaultdict(list)
        for paper in core_pool:
            by_year[paper['year']].append(paper)
        core_ids = list(dict.fromkeys([items[0]['id'] for items in by_year.values()] + [p['id'] for p in core_pool]))[:TARGET_PAPERS]
        candidate_sample = final_ranked[:LANDSCAPE_CANDIDATE_LIMIT]
        diagnostics['included'] = len(metadata)
        diagnostics['selectedIds'] = [p['id'] for p in metadata]
        return {'query': query, 'retrievedAt': now.isoformat(), 'firstYear': first_year, 'lastYear': now.year,
                'papers': metadata, 'yearlyCounts': {}, 'sources': sources, 'unavailableSources': failures,
                'screening': diagnostics, 'layers': {'candidateSampleSize': len(candidate_sample),
                    'metadataCount': len(metadata), 'abstractAvailable': len(abstract_papers),
                    'analysisIds': [p['id'] for p in analysis_papers], 'coreIds': core_ids,
                    'candidateYears': {year: sum(p['year'] == year for p in candidate_sample)
                                       for year in range(first_year, now.year + 1)}}}

    # Reserve one relevant paper per available year, then fill by relevance.
    by_year = defaultdict(list)
    for paper in ordered:
        by_year[paper['year']].append(paper)
    selected_ids = {items[0]['id'] for items in by_year.values()}
    recent_venues = [p for p in ordered if p['year'] >= now.year-1 and p.get('venueType') in ('conference', 'journal')]
    selected_ids.update(p['id'] for p in recent_venues[:3])
    for paper in ordered:
        if len(selected_ids) == TARGET_PAPERS:
            break
        selected_ids.add(paper['id'])
    papers = [p for p in ordered if p['id'] in selected_ids]
    diagnostics['included'] = len(papers)
    diagnostics['selectedIds'] = [p['id'] for p in papers]
    return {'query': query, 'retrievedAt': now.isoformat(), 'firstYear': first_year, 'lastYear': now.year,
            'papers': papers, 'yearlyCounts': {}, 'sources': sources, 'unavailableSources': failures, 'screening': diagnostics}
