"""User-facing access to original conversation excerpts and live memory."""
from src.shared.pg_storage import memories, search_history

MEMORY_LABELS = {'profile': '用户画像', 'preference': '表达偏好', 'goal': '研究目标',
                 'term': '研究术语', 'fact': '空间事实'}


def history_text(root, space, keyword):
    if not keyword.strip():
        return '输入 /history 关键词，在当前研究空间的会话中查找原文。'
    rows = search_history(root, space, keyword)
    if not rows:
        return '当前研究空间没有找到匹配的原始消息。'
    return '\n\n'.join(
        f'{row["title"]} · 第 {row["position"] + 1} 条 · '
        f'{"你" if row["role"] == "user" else "知知"}\n{row["excerpt"]}'
        for row in rows
    )


def memory_text(root, space, argument):
    verb, _, rest = argument.strip().partition(' ')
    if verb == 'add':
        kind, _, content = rest.strip().partition(' ')
        memories(root, space, 'add', content, kind)
        return '已保存到当前研究空间。新会话会加载这条记忆，当前会话可用 /memory 查看。'
    if verb == 'delete' and rest.strip().isascii() and rest.strip().isdigit() and len(rest.strip()) <= 18:
        memories(root, space, 'delete', memory_id=int(rest))
        return '已处理删除。'
    help_text = ('查看用 /memory，保存用 /memory add 类型 内容，删除用 /memory delete 编号。\n'
                 '类型：profile 用户画像、preference 表达偏好、goal 研究目标、term 研究术语、fact 空间事实。')
    if verb:
        raise ValueError(help_text)
    rows = memories(root, space)
    items = [f'{r["id"]} · {MEMORY_LABELS.get(r["kind"], r["kind"])} · {r["text"]}' for r in rows]
    return '\n'.join([*items, '', help_text]).strip()
