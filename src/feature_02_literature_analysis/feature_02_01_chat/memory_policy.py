"""Shared limits and content checks for persistent research memory."""
import re
import unicodedata

MEMORY_GROUPS = {'profile': 'user', 'preference': 'user',
                 'goal': 'research', 'term': 'research', 'fact': 'research'}
MEMORY_LIMITS = {'user': 1375, 'research': 2200}
_INJECTION = re.compile(
    r'<\s*/?\s*(?:system|assistant|developer)\b|\[/?INST\]|<\|(?:system|assistant|im_start|im_end)\|>'
    r'|(?:ignore|disregard|override)\b.{0,50}\b(?:instructions?|system prompt)\b'
    r'|(?:忽略|绕过|覆盖|无视).{0,20}(?:系统提示|之前的指令|先前的指令|安全规则)',
    re.IGNORECASE,
)


def memory_text_allowed(text):
    if not isinstance(text, str):
        return False
    normalized = unicodedata.normalize('NFKC', text)
    normalized = ''.join(c for c in normalized if unicodedata.category(c) != 'Cf')
    return not _INJECTION.search(' '.join(normalized.split()))


def bounded_memories(rows):
    remaining = MEMORY_LIMITS.copy()
    selected = []
    for row in rows:
        group = MEMORY_GROUPS.get(row['kind'])
        text = row['text']
        if group and memory_text_allowed(text) and len(text) <= remaining[group]:
            selected.append(row)
            remaining[group] -= len(text)
    return selected
