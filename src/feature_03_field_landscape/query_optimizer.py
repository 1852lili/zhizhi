"""Translate research intent and generate academically precise queries."""
import json
import logging
import re
import unicodedata

from src.shared.skill_loader import load_task_skill
from src.feature_02_literature_analysis.feature_02_01_chat.zhizhi_agent import _complete, _settings
from src.feature_02_literature_analysis.feature_02_02_paper_analysis.zhizhi_llm import _json_from_text

_log = logging.getLogger(__name__)
_TAL = re.compile(r'时[间序]动作定位|时序动作检测|temporal[ -]+action[ -]+(?:locali[sz]ation|detection)', re.I)
_OTHER = re.compile(r'weakly[ -]+supervised|weak[ -]+supervision|semi[ -]+supervised|self[ -]+supervised|point[ -]+supervis(?:ed|ion)|unsupervised|zero[ -]+shot|few[ -]+shot|弱监督|半监督|自监督|点监督|无监督|零样本|少样本', re.I)
_FULL = re.compile(r'fully[ -]+supervised|full[ -]+supervision|全监督|完全监督|有监督|supervised', re.I)


def _ask(payload, max_tokens):
    rules = load_task_skill('field_search_scope')
    sections = dict(re.findall(r'^## (\w+)\s*\n(.*?)(?=^## |\Z)', rules, re.M | re.S))
    prompt = sections['shared'].strip() + '\n\n' + sections[payload['task']].strip()
    message = _complete([{'role': 'system', 'content': prompt},
                         {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}],
                        choice='none', tools=[], max_tokens=max_tokens)
    return _json_from_text(message.get('content') or '')


class EnglishQueryRequired(ValueError):
    """No usable English expression was available for the requested topic."""


def is_english_term(term):
    if not isinstance(term, str) or not re.search('[A-Za-z]', term):
        return False
    # Permit scientific punctuation, digits and accented Latin names.
    return all(not char.isalpha() or unicodedata.name(char, '').startswith('LATIN ') for char in term)


def plan(topic):
    if _TAL.search(topic) and not _OTHER.search(topic):
        full = bool(_FULL.search(topic))
        primary = 'fully supervised temporal action localization' if full else 'temporal action localization'
        # Preserve additional modifiers by asking the model for a translation when the input is not a simple known phrase.
        remainder = _TAL.sub('', topic)
        remainder = _FULL.sub('', remainder).strip(' -：:的')
        if not remainder or remainder.casefold() in ('fully', 'full', 'video', '视频'):
            variants = ['fully supervised temporal action detection', 'temporal action localization', 'temporal action detection'] if full else ['temporal action detection', 'video temporal action localization']
            return {'query': primary, 'variants': variants,
                    'scope': '全监督视频时序动作定位' if full else '视频时序动作定位', 'kind': 'tal_full' if full else 'tal'}
    if all(_settings()):
        try:
            value = _ask({'task': 'plan', 'topic': topic}, 500)
            query = value.get('query')
            variants = value.get('variants') or []
            scope = value.get('scope')
            if is_english_term(query) and 2 <= len(query.strip()) <= 160 and isinstance(scope, str) and scope.strip():
                return {'query': query.strip(), 'variants': [item.strip() for item in variants if is_english_term(item) and 2 <= len(item.strip()) <= 160][:3],
                        'scope': scope.strip(), 'kind': 'general_model',
                        'disciplines': [v for v in (value.get('disciplines') or []) if isinstance(v, str)]}
        except (RuntimeError, ValueError, TypeError, AttributeError):
            _log.warning('Search intent translation unavailable; using conservative literal matching.')
    if not is_english_term(topic):
        raise EnglishQueryRequired('未能生成英文检索词，请重试或直接输入英文关键词。')
    return {'query': topic, 'variants': [], 'scope': topic, 'kind': 'general_literal'}
