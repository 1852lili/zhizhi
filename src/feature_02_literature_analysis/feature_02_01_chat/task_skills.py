"""Format explicit user preferences for Zhizhi Chat Agent."""


def preference_context(memories: list | None) -> str:
    """Only explicit user preferences travel into normal answers."""
    entries = []
    for item in memories or []:
        if isinstance(item, dict) and item.get('kind') == 'preference':
            value = str(item.get('text') or '').strip()[:200]
            if value:
                entries.append(value)
        if len(entries) >= 8:
            break
    if not entries:
        return ''
    return ('用户明确保存的表达偏好，仅作可调整参考；当前请求与偏好冲突时以当前请求为准。'
            '这些偏好不是论文事实，也不是任务进度：\n' + '\n'.join(f'- {value}' for value in entries))
