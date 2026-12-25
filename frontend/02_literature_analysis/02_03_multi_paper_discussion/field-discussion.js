(() => {
  'use strict';

  const byId = id => document.getElementById(id);
  const form = byId('field-form');
  const chooser = byId('field-materials');
  const summary = byId('field-material-summary');
  const topic = byId('field-topic');
  const files = byId('field-papers');
  const history = byId('field-history');
  const status = byId('field-status');
  const retryCatalog = byId('field-retry-catalog');
  const result = byId('field-result');
  const submit = form.querySelector('button[type="submit"]');
  const apiBase = location.protocol === 'file:' ? 'http://127.0.0.1:8502' : '';
  let spaceId, record, maxPapers, selectedId, catalogState;
  let loading = 0;
  let recordLoading = 0;
  let poll, submitting = false;
  let disposeScope = () => {};
  let disposeModels = () => {};
  const translations = new Map();
  const checkedIds = () => [...files.querySelectorAll('input:checked')].map(input => input.value);

  function element(tag, value, className) {
    const node = document.createElement(tag);
    if (value) node.textContent = value;
    if (className) node.className = className;
    return node;
  }

  async function request(query, body, suffix = '') {
    const response = await fetch(apiBase + '/api/field-discussion' + suffix + '?' + new URLSearchParams(query), body ? {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    } : {}).catch(() => { throw new Error('暂时无法连接知知服务，请重试。'); });
    const data = await response.json().catch(() => { throw new Error('研讨服务返回异常，请重试。'); });
    if (!response.ok) throw new Error(data.error || '暂时无法读取领域研讨。');
    return data;
  }

  function updateChooser() {
    if (catalogState !== 'ready') {
      summary.textContent = { loading: '加载研讨材料…', failed: '材料加载失败' }[catalogState] || '请先选择研究空间';
      submit.disabled = true;
      return;
    }
    const count = checkedIds().length;
    const ready = files.querySelectorAll('input:not(:disabled)').length;
    const state = { running: '正在综合研讨', finished: '已保存研讨结果', interrupted: '生成中断' }[record?.status];
    summary.textContent = (count ? `已选 ${count} 篇` : `${ready} 篇可选`) + (state ? ` · ${state}` : '');
    submit.disabled = submitting || record?.status === 'running' || count < 2 || count > maxPapers;
  }

  function renderCatalog(data) {
    const checked = new Set(checkedIds());
    maxPapers = data.maxPapers;
    byId('field-paper-legend').textContent = `「${data.spaceName}」 · 选择 2–${maxPapers} 篇论文`;
    files.replaceChildren();
    let hasPendingPaper = false;
    for (const paper of data.papers) {
      const label = element('label', '', 'field-paper-choice');
      const input = element('input');
      input.type = 'checkbox';
      input.value = paper.id;
      input.name = 'paper';
      input.disabled = !paper.ready;
      input.checked = paper.ready && checked.has(paper.id);
      hasPendingPaper ||= !paper.ready;
      const name = element('span', paper.title);
      if (!paper.ready) name.append(element('small', '需先完成 PDF 分析'));
      label.append(input, name);
      files.append(label);
    }
    if (data.papers.length < 2 || hasPendingPaper) {
      const hint = element('p', '在论文分析中上传并分析 PDF，取得带页码的原文后即可选择。', 'field-note');
      const link = element('a', '打开论文分析');
      link.href = '#analysis';
      hint.append(' ', link);
      files.append(hint);
    }
    history.replaceChildren(...data.discussions.map(entry => {
      const option = element('option', entry.topic + (entry.status === 'running' ? ' · 生成中' : ''));
      option.value = entry.id;
      return option;
    }));
    history.parentElement.hidden = !data.discussions.length;
    const active = data.discussions.find(item => item.id === selectedId)
      || data.discussions.find(item => item.status === 'running') || data.discussions[0];
    if (active) {
      history.value = active.id;
      loadRecord(active.id);
    } else {
      status.textContent = '展开「研讨材料」，从当前研究空间选论文并输入研究议题。';
    }
    updateChooser();
  }

  async function translateEvidence(nodes, display) {
    if (!nodes.length) return true;
    const missing = [...new Set(nodes.map(node => node.dataset.source))].filter(text => !translations.has(text));
    for (let offset = 0; offset < missing.length; offset += 8) {
      const texts = missing.slice(offset, offset + 8);
      const batch = fetch(apiBase + '/api/translate-texts', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ texts }),
      }).then(response => {
        if (!response.ok) throw new Error('译文加载失败');
        return response.json();
      });
      texts.forEach((text, index) => translations.set(text, batch.then(data => {
        const value = data.translations?.[index];
        return typeof value === 'string' && /[\u3400-\u9fff]/.test(value) && !/z\s*z\s*t\s*e\s*r\s*m/i.test(value)
          ? value : '';
      }).catch(() => '')));
    }
    await Promise.all(nodes.map(async node => {
      const preview = node.classList.contains('field-cell-excerpt');
      node.textContent = display.translationPending;
      const source = node.dataset.source;
      const pending = translations.get(source);
      const text = await pending;
      if (text) {
        node.textContent = text;
        node.lang = 'zh-CN';
        node.dataset.translated = 'true';
      } else {
        node.textContent = preview ? display.matrixTranslationUnavailable : display.translationUnavailable;
        if (translations.get(source) === pending) translations.delete(source);
      }
    }));
    return nodes.every(node => node.dataset.translated);
  }

  function previewSource(text, maxLength) {
    const clean = text.replace(/<\/?(?:sub|sup)>|\*\*/gi, '').trim();
    const parts = [...new Intl.Segmenter('en', { granularity: 'sentence' }).segment(clean)];
    const first = parts[0]?.segment.trim() || clean;
    const sentence = first.length < 40 && parts[1] ? first + ' ' + parts[1].segment.trim() : first;
    if (sentence.length <= maxLength) return sentence;
    const shortened = sentence.slice(0, maxLength);
    return (shortened.replace(/\s+\S*$/, '').trim() || shortened) + '…';
  }

  function renderReferences(numbers, citations, display) {
    const details = element('details', '', 'field-citations');
    details.append(element('summary', `${display.evidenceLabel}（${numbers.length}）`));
    for (const number of numbers) {
      const item = citations.get(number);
      if (!item) continue;
      const label = element('a', `[${number}] ${item.title} · PDF 第 ${item.page} 页`);
      label.href = apiBase + item.url;
      label.target = '_blank';
      label.rel = 'noopener';
      const translated = element('p', '', 'field-translation');
      translated.dataset.source = item.text;
      const original = element('blockquote', item.text);
      original.lang = 'en';
      details.append(label, element('small', display.originalLabel), original, element('small', display.translationLabel), translated);
    }
    details.addEventListener('toggle', () => {
      if (details.open) translateEvidence([...details.querySelectorAll('[data-source]:not([data-translated])')], display);
    });
    return details;
  }

  function renderScope(scope, papers, display, matrixRows) {
    const block = element('div', '', 'field-section field-scope');
    const heading = element('h3', '3.1 研究范围');
    heading.id = 'field-scope-heading';
    block.setAttribute('role', 'region');
    block.setAttribute('aria-labelledby', heading.id);
    block.append(heading);
    if (scope.status !== 'ready') {
      block.append(element('p', scope.status === 'pending' ? '正在核对研究任务、监督方式与数据集。'
        : scope.status === 'legacy' ? '此记录生成于研究范围图上线前。重新生成研讨可补齐。'
          : '当前材料未提取到可核对的研究范围。', 'field-note'));
      return block;
    }

    const sources = new Map(scope.citations.map(item => [item.number, item]));
    const within = nums => renderReferences([...new Set(nums)], sources, display);
    const paperNames = new Map(papers.map((paper, index) => [paper.id, {
      title: paper.title, label: String.fromCharCode(65 + index),
    }]));
    if (scope.path.length) block.append(element('p', scope.path.join('  ›  '), 'field-scope-path'));
    if (scope.paths.length) {
      const paths = element('details', '', 'field-scope-paths');
      paths.append(element('summary', '查看各篇论文的任务范围'));
      for (const paper of scope.paths) {
        paths.append(element('p', `${paper.title} · ${paper.path.join(' › ')}`), within([paper.ref]));
      }
      block.append(paths);
    }
    const groups = [...scope.groups];
    if (scope.unknown.length) groups.push({ id: 'unknown', label: '归属待确认', entries: scope.unknown });
    const records = groups.flatMap((group, tone) => group.entries.map(entry => ({ group, tone, entry })));
    const datasets = new Map();
    for (const { entry } of records) {
      for (const dataset of entry.datasets) datasets.set(dataset.key, dataset.name);
    }
    const canvas = element('div', '', 'field-scope-network');
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('aria-hidden', 'true');
    canvas.append(svg);
    block.append(canvas);

    const nodeMaps = { group: new Map(), paper: new Map(), dataset: new Map() };
    const links = new Map();
    let active = null;
    const selection = element('div', '', 'field-scope-selection');
    const detail = element('p', '点分类、论文或数据集，可追踪对应连线和原文。', 'field-note');
    detail.setAttribute('aria-live', 'polite');
    selection.append(detail);
    block.append(selection);

    function connect(from, to, tone) {
      const key = JSON.stringify([from, to, tone]);
      if (links.has(key)) return key;
      const path = document.createElementNS(svg.namespaceURI, 'path');
      path.dataset.tone = String(tone % 5);
      path.dataset.target = to[0];
      svg.append(path);
      links.set(key, { from, to, path, tone });
      return key;
    }
    for (const record of records) {
      const { group, tone, entry } = record;
      record.upper = connect(['group', group.id], ['paper', entry.paperId], tone);
      record.lower = new Map(entry.datasets.map(dataset => [dataset.key,
        connect(['paper', entry.paperId], ['dataset', dataset.key], tone)]));
    }

    function layer(type, label, items) {
      const container = element('div', '', 'field-scope-layer');
      const list = element('div', '', 'field-scope-nodes');
      container.append(element('h4', label), list);
      for (const { id, name, caption, tone, tooltip } of items) {
        const button = element('button', '', 'field-scope-button field-scope-node');
        button.type = 'button';
        button.dataset.kind = type;
        if (tone !== undefined) button.dataset.tone = String(tone % 5);
        if (tooltip) button.title = tooltip;
        button.append(element('span', name));
        if (caption) button.append(element('small', caption));
        button.setAttribute('aria-pressed', 'false');
        button.addEventListener('click', () => select(type, id));
        list.append(button);
        nodeMaps[type].set(id, button);
      }
      if (!items.length) list.append(element('p', '暂无可核对的使用记录', 'field-note'));
      canvas.append(container);
      return container;
    }
    const tiers = [
      layer('group', scope.dimension === '训练监督' ? '监督方式' : scope.dimension,
        groups.map((group, tone) => ({ id: group.id, name: group.label, tone }))),
      layer('paper', '论文', papers.map(paper => {
        const models = [...new Set(records.filter(record => record.entry.paperId === paper.id)
          .map(record => record.entry.model).filter(Boolean))];
        const { label } = paperNames.get(paper.id);
        return { id: paper.id, name: models.length ? `${label} · ${models.join(' / ')}` : `论文 ${label}`,
          caption: paper.title, tooltip: paper.title };
      })),
      layer('dataset', '数据集', [...datasets.entries()].map(([id, name]) => ({ id, name }))),
    ];

    function select(type, id) {
      active = active?.type === type && active.id === id ? null : { type, id };
      const chosenLinks = new Set();
      const related = { group: new Set(), paper: new Set(), dataset: new Set() };
      const summarized = new Map();
      const refs = new Set();
      for (const { group, entry, upper, lower } of records) {
        if (!active) break;
        if ((type === 'group' && group.id !== id) || (type === 'paper' && entry.paperId !== id)
            || (type === 'dataset' && !lower.has(id))) continue;
        const shown = type === 'dataset' ? entry.datasets.filter(dataset => dataset.key === id) : entry.datasets;
        related.group.add(group.id);
        related.paper.add(entry.paperId);
        chosenLinks.add(upper);
        entry.refs.forEach(ref => refs.add(ref));
        const key = JSON.stringify([group.id, entry.paperId]);
        if (!summarized.has(key)) summarized.set(key, { group, entry, names: new Set() });
        for (const dataset of shown) {
          related.dataset.add(dataset.key);
          chosenLinks.add(lower.get(dataset.key));
          summarized.get(key).names.add(dataset.name);
          dataset.refs.forEach(ref => refs.add(ref));
        }
      }
      for (const [key, link] of links) link.path.classList.toggle('is-muted', Boolean(active) && !chosenLinks.has(key));
      for (const [kind, nodes] of Object.entries(nodeMaps)) {
        for (const [key, button] of nodes) {
          const pressed = active?.type === kind && active.id === key;
          button.setAttribute('aria-pressed', String(Boolean(pressed)));
          button.classList.toggle('is-muted', Boolean(active) && !pressed && !related[kind].has(key));
        }
      }
      if (!active) {
        detail.textContent = '点分类、论文或数据集，可追踪对应连线和原文。';
        selection.replaceChildren(detail);
        return;
      }
      detail.textContent = type === 'paper' ? paperNames.get(id).title : nodeMaps[type].get(id).textContent;
      const entries = element('ul', '', 'field-scope-records');
      for (const { group, entry, names } of summarized.values()) {
        const paper = paperNames.get(entry.paperId);
        const item = element('li', '', 'field-scope-record');
        item.append(element('span', `${group.label} · ${paper.label} ${entry.model || entry.title}`),
          element('span', [...names].join('、') || '数据集待确认', 'field-note'));
        entries.append(item);
      }
      const actions = element('div', '', 'field-scope-links');
      const actionPapers = type === 'paper' ? [id] : related.paper;
      for (const paperId of actionPapers) {
        const button = element('button', `查看论文 ${paperNames.get(paperId).label} 的矩阵行`, 'field-scope-button');
        button.type = 'button';
        button.addEventListener('click', () => {
          const row = matrixRows.get(paperId);
          row?.focus({ preventScroll: true });
          row?.scrollIntoView({ block: 'nearest' });
        });
        actions.append(button);
      }
      selection.replaceChildren(detail, entries, actions);
      if (refs.size) selection.append(within([...refs]));
    }

    const nodeRect = ([type, id]) => nodeMaps[type].get(id).getBoundingClientRect();
    const draw = () => {
      const bounds = canvas.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      for (const { from, to, tone, path } of links.values()) {
        const start = nodeRect(from), end = nodeRect(to);
        const offset = (tone % 5 - 2) * 3;
        const x1 = start.left + start.width / 2 + offset - bounds.left;
        const x2 = end.left + end.width / 2 + offset - bounds.left;
        const y1 = start.bottom - bounds.top, y2 = end.top - bounds.top;
        const middle = (y1 + y2) / 2;
        path.setAttribute('d', `M${x1},${y1} C${x1},${middle} ${x2},${middle} ${x2},${y2}`);
      }
    };
    const observer = new ResizeObserver(draw);
    for (const tier of tiers) observer.observe(tier);
    observer.observe(canvas);
    disposeScope = () => observer.disconnect();
    return block;
  }
  function renderModels(entry, display) {
    disposeModels();
    const requestSpace = spaceId;
    disposeModels = window.ZhizhiModelComparison.render(byId('field-model-comparison'), entry, {
      element, renderReferences, display, apiBase,
      start: async () => {
        await request({}, { spaceId: requestSpace, id: entry.id }, '/models');
        if (requestSpace === spaceId && selectedId === entry.id) await loadRecord(entry.id);
      },
    });
  }

  function renderResult(entry) {
    const report = entry.result;
    const { display, columns, rows, coverage } = entry.matrix;
    const citations = new Map((entry.matrix.citations || report.citations).map(item => [item.number, item]));
    const references = numbers => renderReferences(numbers, citations, display);
    const title = element('header', '', 'field-result-title');
    title.append(element('h2', entry.topic), element('p', `${report.papers.length} 篇论文 · 当前材料范围`));
    disposeScope();
    result.replaceChildren(title);
    const matrixRows = new Map();
    const scope = report.researchScope || { status: 'legacy' };
    result.append(renderScope(entry.status === 'interrupted' && scope.status === 'pending'
      ? { status: 'unavailable' } : scope, report.papers, display, matrixRows));

    const chart = element('section', '', 'field-section');
    chart.append(element('h3', '证据覆盖图'), element('p', '同一维度中，可找到原文证据的论文数量。'));
    for (const item of coverage) {
      const row = element('div', '', 'field-chart-row');
      const bar = element('meter');
      bar.max = report.papers.length;
      bar.value = item.count;
      bar.setAttribute('aria-label', `${item.label}覆盖篇数`);
      row.append(element('span', item.label), bar, element('span', `${item.count}/${report.papers.length}`));
      chart.append(row);
    }

    const matrix = element('section', '', 'field-section');
    matrix.append(element('h3', `3.2 ${display.title}`));
    const scroll = element('div', '', 'field-table-scroll');
    scroll.tabIndex = 0;
    scroll.setAttribute('aria-label', display.scrollLabel);
    const table = element('table');
    const headings = table.createTHead().insertRow();
    for (const label of [display.paperLabel, ...columns.map(column => column.label)]) {
      const cell = element('th', label);
      cell.scope = 'col';
      headings.append(cell);
    }
    const tableBody = table.createTBody();
    for (const paper of rows) {
      const row = tableBody.insertRow();
      row.tabIndex = -1;
      matrixRows.set(paper.id, row);
      const titleCell = element('th', paper.title);
      titleCell.scope = 'row';
      row.append(titleCell);
      for (const { kind, text, refs } of paper.cells) {
        const cell = row.insertCell();
        const content = element('p', text);
        if (kind === 'excerpt') {
          content.className = 'field-cell-excerpt';
          content.style.setProperty('--preview-lines', display.previewLines);
          content.dataset.source = previewSource(text, display.previewTranslationMaxChars);
          content.textContent = display.translationPending;
          content.lang = 'zh-CN';
          cell.append(element('small', display.translationExcerptLabel, 'field-cell-caption'));
        } else if (kind === 'single-paper') {
          cell.append(element('small', display.singlePaperLabel, 'field-cell-caption'));
        }
        cell.append(content);
        if (refs.length) cell.append(references(refs));
      }
    }
    scroll.append(table);
    matrix.append(scroll);
    const supporting = element('details', '', 'field-section field-support');
    supporting.append(element('summary', '查看证据覆盖'), chart);
    const retryTranslations = element('button', display.retryTranslationLabel, 'secondary-button field-retry-translations');
    retryTranslations.type = 'button';
    retryTranslations.hidden = true;
    const loadMatrixTranslations = async () => {
      retryTranslations.hidden = true;
      const pending = [...matrix.querySelectorAll('.field-cell-excerpt:not([data-translated])')];
      retryTranslations.hidden = await translateEvidence(pending, display);
    };
    retryTranslations.addEventListener('click', loadMatrixTranslations);
    matrix.append(retryTranslations, supporting);
    result.append(matrix);
    loadMatrixTranslations();

    const section = element('section', '', 'field-section');
    const heading = element('h3', '3.3 议题分析');
    heading.id = 'field-answer-heading';
    heading.tabIndex = -1;
    section.append(heading);
    result.append(section);
    const modelSection = element('section', '', 'field-section');
    modelSection.id = 'field-model-comparison';
    modelSection.setAttribute('aria-labelledby', 'field-model-heading');
    result.append(modelSection);
    renderModels(entry, display);
    if (report.deepDiscussion || report.synthesisStatus === 'checked') {
      const jump = element('button', '跳到议题分析 ↓', 'secondary-button field-answer-jump');
      jump.type = 'button';
      jump.addEventListener('click', () => {
        heading.focus({ preventScroll: true });
        heading.scrollIntoView({ block: 'start' });
      });
      title.after(jump);
    }
    if (report.deepDiscussion) {
      const { answer, findings, gaps, omittedClaims } = report.deepDiscussion;
      const renderClaim = (claim, direct = false) => {
        const point = element('article', '', 'field-point');
        const kind = { inference: '证据推断', proposal: '待验证方案' }[claim.kind];
        if (!direct) point.append(element('h4', claim.title));
        if (kind) point.append(element('small', kind, 'field-note'));
        point.append(element('p', claim.finding), element('p', `证据边界：${claim.boundary}`, 'field-note'),
          references(claim.refs));
        return point;
      };
      if (answer) section.append(renderClaim(answer, true));
      else section.append(element('p', '当前证据还无法支持对这项议题的直接回答。'));
      if (findings.length) {
        section.append(element('h4', '相关判断'));
        for (const claim of findings) section.append(renderClaim(claim));
      }
      if (gaps.length) {
        section.append(element('h4', '待核查'));
        const names = new Map(report.papers.map(paper => [paper.id, paper.title]));
        for (const gap of gaps) {
          const point = element('article', '', 'field-point');
          point.append(element('h4', gap.question), element('p', gap.needed),
            element('p', gap.paperIds.map(id => names.get(id)).join('、'), 'field-note'));
          section.append(point);
        }
      }
      if (omittedClaims) {
        section.append(element('p', `${omittedClaims} 条候选判断未通过原文检查。`, 'field-note'));
      }
      return;
    }
    if (report.synthesisStatus !== 'checked') {
      if (entry.status !== 'running') {
        const retry = element('button', '沿用原议题和论文', 'secondary-button');
        retry.type = 'button';
        retry.addEventListener('click', () => {
          const paperIds = new Set(report.papers.map(paper => paper.id));
          topic.value = entry.topic;
          files.querySelectorAll('input').forEach(input => {
            input.checked = !input.disabled && paperIds.has(input.value);
          });
          chooser.open = true;
          updateChooser();
          topic.focus();
        });
        section.append(retry);
      } else {
        section.append(element('p', '完成原文复核后将在这里显示结果。', 'field-note'));
      }
      return;
    }
    const findings = (heading, items, empty) => {
      const section = element('section', '', 'field-section');
      section.append(element('h4', heading));
      if (!items.length) section.append(element('p', empty));
      for (const item of items) {
        const point = element('article', '', 'field-point');
        point.append(element('h4', item.title), element('p', item.finding),
          element('p', `证据边界：${item.boundary}`, 'field-note'), references(item.refs));
        section.append(point);
      }
      return section;
    };
    const common = findings('这些论文共同解决了什么？', report.commonProblems || [],
      '当前证据未确认所有入选论文解决了同一个具体问题。');
    const gaps = findings('哪些问题还缺少共同验证？', report.sharedGaps || [],
      '现有摘录不足以确认所有论文都留下了同一个技术缺口。');
    const landscape = findings('各篇论文的任务和证据边界', report.landscape || [],
      '当前材料不足以形成可核对的跨论文现状判断。');
    const opportunities = element('section', '', 'field-section');
    opportunities.append(element('h4', '值得验证的突破口'));
    if (!report.opportunities.length) opportunities.append(element('p', '当前原文证据不足，暂未得到可提出的验证方向。'));
    for (const item of report.opportunities) {
      const point = element('article', '', 'field-point');
      point.append(element('h4', item.question));
      const properties = element('dl');
      for (const [label, key] of [['原文依据', 'basis'], ['待验证假设', 'hypothesis'],
        ['对照实验', 'experiment'], ['观察指标', 'metric']]) {
        properties.append(element('dt', label), element('dd', item[key]));
      }
      point.append(properties, references(item.refs));
      opportunities.append(point);
    }
    section.append(common, gaps, opportunities, landscape);
    if (report.modelDiagrams?.length) {
      const diagrams = element('section', '', 'field-section field-models');
      diagrams.append(element('h4', '基线与模型改动'));
      const comparison = element('div', '', 'field-model-comparison');
      const names = new Map(report.papers.map(paper => [paper.id, paper.title]));
      for (const diagram of report.modelDiagrams) {
        const card = element('article', '', 'field-point');
        card.append(element('h4', names.get(diagram.paperId)),
          element('p', `作者采用的基线：${diagram.baseline?.text || '当前原文摘录未确认'}`, 'field-note'));
        const flow = element('ol', '', 'field-model-flow');
        flow.setAttribute('aria-label', '论文模型的局部数据流，按顺序排列');
        for (const step of diagram.steps) flow.append(element('li', step.text));
        card.append(flow, element('p', `改动：${diagram.change.text}`));
        const refs = [...new Set([...(diagram.baseline?.refs || []), ...diagram.steps.flatMap(step => step.refs), ...diagram.change.refs])];
        card.append(references(refs));
        comparison.append(card);
      }
      diagrams.append(comparison);
      section.append(diagrams);
    }
  }

  async function loadRecord(id) {
    const token = ++recordLoading;
    if (selectedId !== id) record = null;
    selectedId = id;
    const requestSpace = spaceId;
    clearTimeout(poll);
    const current = () => token === recordLoading && spaceId === requestSpace && selectedId === id;
    try {
      const entry = await request({ spaceId: requestSpace, id });
      if (!current()) return;
      const changed = !record || record.id !== entry.id || record.status !== entry.status
        || record.result.researchScope?.status !== entry.result.researchScope?.status;
      const modelChanged = record?.result.modelComparison?.status !== entry.result.modelComparison?.status;
      record = entry;
      const option = [...history.options].find(item => item.value === entry.id);
      if (option) option.textContent = entry.topic + (entry.status === 'running' ? ' · 生成中' : '');
      if (changed) renderResult(entry);
      else if (modelChanged) renderModels(entry, entry.matrix.display);
      if (entry.status === 'running') {
        const stages = { queued: '等待开始研讨', scope: '正在核对研究范围', planning: '正在制定议题取证计划',
          gathering: '正在逐篇查找原文', synthesizing: '正在形成议题回答',
          reviewing: '正在逐条复核判断与原文', saving: '正在保存研讨结果' };
        status.textContent = `${stages[entry.result.stage] || '正在综合研讨'}。对比矩阵已可查看。`;
        poll = setTimeout(() => loadRecord(id), 2000);
      } else if (entry.status === 'interrupted') {
        status.textContent = '综合研讨已中断。对比图表仍可查看，展开研讨材料可重新生成。';
      } else {
        const failed = { queued: '准备研讨', scope: '核对研究范围', planning: '制定取证计划', gathering: '查找原文',
          synthesizing: '生成议题回答', reviewing: '复核判断', saving: '保存研讨结果' };
        if (entry.result.synthesisStatus === 'checked') {
          status.textContent = '研讨结果已保存到当前研究空间。';
        } else if (entry.result.synthesisStatus === 'partial') {
          status.textContent = '已保存本轮研讨，回答包含证据边界和未完成的核查。';
        } else {
          status.textContent = `${failed[entry.result.failedStage] || '生成研讨'}时出错。对比矩阵仍可查看，可按原议题重新生成。`;
        }
      }
      if (entry.status !== 'running' && entry.result.modelComparison?.status === 'running') {
        poll = setTimeout(() => loadRecord(id), 2000);
      }
      updateChooser();
    } catch (error) {
      if (!current()) return;
      status.textContent = error.message;
      if (record?.status === 'running' || record?.result.modelComparison?.status === 'running') {
        poll = setTimeout(() => loadRecord(id), 4000);
      }
    }
  }

  async function show(id) {
    const token = ++loading;
    if (spaceId !== id) {
      spaceId = id;
      record = selectedId = null;
      submitting = false;
      clearTimeout(poll);
      form.reset();
      chooser.open = false;
      history.parentElement.hidden = true;
      files.replaceChildren();
      disposeScope();
      disposeModels();
      result.replaceChildren();
      submit.disabled = true;
      status.textContent = '';
    }
    const retrying = catalogState === 'failed';
    catalogState = id ? 'loading' : '';
    retryCatalog.hidden = true;
    if (retrying) status.textContent = '';
    updateChooser();
    if (!id) return;
    try {
      const data = await request({ spaceId: id });
      if (token !== loading) return;
      catalogState = 'ready';
      renderCatalog(data);
    } catch (error) {
      if (token !== loading) return;
      catalogState = 'failed';
      updateChooser();
      status.textContent = error.message;
      retryCatalog.hidden = false;
    }
  }

  retryCatalog.addEventListener('click', () => show(spaceId));
  form.addEventListener('change', updateChooser);
  history.addEventListener('change', () => loadRecord(history.value));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const requestSpace = spaceId;
    submitting = true;
    updateChooser();
    status.textContent = '正在准备研讨…';
    try {
      const created = await request({}, { spaceId: requestSpace, topic: topic.value, paperIds: checkedIds() });
      if (requestSpace !== spaceId) return;
      selectedId = created.id;
      chooser.open = false;
      await show(requestSpace);
    } catch (error) {
      if (requestSpace === spaceId) status.textContent = error.message;
    } finally {
      if (requestSpace === spaceId) {
        submitting = false;
        updateChooser();
      }
    }
  });

  window.ZhizhiFieldDiscussion = { show };
})();
