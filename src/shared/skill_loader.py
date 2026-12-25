"""Load explicitly named project-owned Agent Skills without exposing file paths."""
import json
from pathlib import Path
import re


_ROOT = Path(__file__).resolve().parents[1]
_ANALYSIS = _ROOT / 'feature_02_literature_analysis'
_FIELD = _ROOT / 'feature_03_field_landscape' / 'skills' / 'field-landscape'
_SKILLS = {
    'knowledge_use': _ANALYSIS / 'feature_02_01_chat' / 'skills' / 'zhizhi-knowledge-use' / 'SKILL.md',
    'paper_evidence_explanation': _ANALYSIS / 'skills' / 'paper-evidence-explanation' / 'SKILL.md',
    'paper_model_analysis': _ANALYSIS / 'skills' / 'paper-model-analysis' / 'SKILL.md',
    'field_discussion': _ANALYSIS / 'feature_02_03_multi_paper_discussion' / 'skills' / 'field-discussion' / 'SKILL.md',
    'field_landscape': _FIELD / 'SKILL.md',
    'field_paper_cards': _FIELD / 'references' / 'paper-cards.md',
    'field_graph_entities': _FIELD / 'references' / 'graph-entities.md',
    'field_research_trajectories': _FIELD / 'references' / 'research-trajectories.md',
    'field_innovation_candidates': _FIELD / 'references' / 'innovation-candidates.md',
    'field_innovation_review': _FIELD / 'references' / 'innovation-review.md',
    'field_landscape_overview': _FIELD / 'references' / 'overview.md',
    'field_search_scope': _FIELD / 'references' / 'search-scope.md',
    'field_lineage': _FIELD / 'references' / 'lineage.md',
    'field_lineage_taxonomy': _FIELD / 'references' / 'lineage-taxonomy.md',
    'experiment_comparability': _ANALYSIS / 'feature_02_03_multi_paper_discussion' / 'skills' / 'experiment-comparability' / 'SKILL.md',
}
_FIELD_REFERENCES = _SKILLS['field_discussion'].parent / 'references'


def load_task_skill(name: str) -> str:
    """Return a named skill body; arbitrary paths and user-supplied names are rejected."""
    try:
        path = _SKILLS[name]
    except (KeyError, TypeError) as exc:
        raise ValueError('未知任务技能') from exc
    content = path.read_text(encoding='utf-8').lstrip('\ufeff')
    body = re.sub(r'^---\s*\n.*?\n---\s*\n', '', content, count=1, flags=re.S).strip()
    if not body:
        raise RuntimeError(f'任务技能内容为空：{name}')
    return body


def load_field_discussion_skill(stage: str) -> str:
    """Load only the instructions for the active graph node."""
    path = _FIELD_REFERENCES / 'field-discussion-generation.md'
    sections = dict(re.findall(r'^## (\w+)\s*\n(.*?)(?=^## |\Z)',
                               path.read_text(encoding='utf-8'), re.M | re.S))
    return sections['shared'].strip() + '\n\n' + sections[stage].strip()


def load_field_matrix() -> dict:
    path = _FIELD_REFERENCES / 'matrix.json'
    return json.loads(path.read_text(encoding='utf-8'))


def load_research_scope_skill() -> str:
    path = _FIELD_REFERENCES / 'research-scope.md'
    return path.read_text(encoding='utf-8').split('## 提取协议', 1)[1].strip()


def load_research_scope_config() -> dict:
    path = _FIELD_REFERENCES / 'research-scope.json'
    return json.loads(path.read_text(encoding='utf-8'))


def load_model_comparison_skill(stage: str) -> str:
    path = _FIELD_REFERENCES / 'model-comparison.md'
    sections = dict(re.findall(r'^## (\w+)\s*\n(.*?)(?=^## |\Z)',
                               path.read_text(encoding='utf-8'), re.M | re.S))
    return sections['shared'].strip() + '\n\n' + sections[stage].strip()


def load_model_comparison_config() -> dict:
    return json.loads((_FIELD_REFERENCES / 'model-comparison.json').read_text(encoding='utf-8'))
