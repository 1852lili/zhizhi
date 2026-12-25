"""Project shared, evidence-backed concepts onto papers and group by modularity."""
from collections import Counter, defaultdict
from itertools import combinations


def _communities(weights):
    # Greedy modularity gain on the small abstract layer (at most 80 papers).
    degree = Counter()
    neighbors = defaultdict(Counter)
    for (a, b), weight in weights.items():
        neighbors[a][b] = neighbors[b][a] = weight
        degree[a] += weight
        degree[b] += weight
    volume = sum(degree.values())
    groups = {key: {key} for key in degree}
    while groups:
        gain, a, b = max(((weight - degree[a] * degree[b] / volume, a, b)
                          for a in groups for b, weight in neighbors[a].items() if a < b),
                         default=(0, '', ''))
        if gain <= 0:
            break
        groups[a].update(groups.pop(b))
        degree[a] += degree.pop(b)
        neighbors[a].pop(b)
        for other, weight in neighbors.pop(b).items():
            if other != a:
                neighbors[other].pop(b)
                neighbors[a][other] += weight
                neighbors[other][a] += weight
    return sorted(groups.values(), key=lambda ids: (-len(ids), min(ids)))


def analyze(report):
    years = {p['id']: p['year'] for p in report['papers']}
    weights = Counter()
    concepts = {}
    methods = defaultdict(set)
    problems = defaultdict(set)
    for node in report['graph']['nodes']:
        if node['type'] not in ('method', 'problem'):
            continue
        ids = {e['paperId'] for e in node.get('evidence', []) if e.get('quote')} & years.keys()
        for key in ids:
            (methods if node['type'] == 'method' else problems)[key].add(node['label'])
        if len(ids) >= 2:
            concepts[node['id']] = (node['label'], ids)
            for pair in combinations(sorted(ids), 2):
                weights[pair] += 1 / (len(ids) - 1)
    branches = []
    for group in _communities(weights):
        labels = sorted(((-len(ids & group), label) for label, ids in concepts.values()
                         if len(ids & group) >= 2))
        if labels:
            branches.append({'name': labels[0][1], 'terms': [label for _, label in labels[:6]],
                             'paperIds': sorted(group, key=lambda k: (years[k], k)),
                             'years': dict(sorted(Counter(years[k] for k in group).items()))})
    # Method → paper → shared problem → other paper → distinct method.
    paths = []
    seen = set()
    for (a, b), _ in weights.most_common():
        shared = problems[a] & problems[b]
        left, right = methods[a] - methods[b], methods[b] - methods[a]
        if not shared or not left or not right:
            continue
        path = (min(left), min(shared), min(right))
        if path in seen or path[::-1] in seen:
            continue
        seen.add(path)
        paths.append({'labels': list(path), 'paperIds': [a, b]})
        if len(paths) == 10:
            break
    return {'branches': branches, 'paths': paths}
