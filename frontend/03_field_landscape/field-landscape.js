(() => {
  'use strict';
  const base = location.protocol === 'file:' ? 'http://127.0.0.1:8502' : '';
  const form = document.getElementById('landscape-form');
  const topic = document.getElementById('landscape-topic');
  const spaceNote = document.getElementById('landscape-space');
  const records = document.getElementById('landscape-records');
  const status = document.getElementById('landscape-status');
  const result = document.getElementById('landscape-result');
  const progress = document.getElementById('landscape-progress');
  // Draw the decorative orbital mesh once. CSS animates its glow only.
  const sky = document.createElement('canvas');
  sky.width = 1240;
  sky.height = 360;
  sky.setAttribute('aria-hidden', 'true');
  sky.className = 'landscape-sky';
  document.querySelector('.landscape-head').append(sky);
  const ctx = sky.getContext('2d');
  function star(x, y, size, color) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x, y, size, 0, Math.PI * 2);
    ctx.fill();
  }
  function drawSky() {
    ctx.translate(805, 195);
    ctx.rotate(-0.32);
    for (let i = 0; i < 320; i++) {
      star(690 * Math.sin(i * 73), 360 * Math.cos(i * 29), 0.6 + i % 4 * 0.35, '#bdffff80');
    }
    const points = [];
    for (let i = 0; i < 270; i++) {
      const z = 1 - 2 * (i + 0.5) / 270;
      const radius = Math.sqrt(1 - z * z);
      const angle = i * 2.39996;
      const x = radius * Math.cos(angle);
      const y = radius * Math.sin(angle);
      for (const other of points) {
        if (Math.hypot(x - other.x, y - other.y, z - other.z) > 0.305) continue;
        ctx.strokeStyle = z > 0 ? '#86ffe66b' : '#91baff30';
        ctx.beginPath();
        ctx.moveTo(x * 149, y * 149);
        ctx.lineTo(other.x * 149, other.y * 149);
        ctx.stroke();
      }
      points.push({x, y, z});
      star(x * 149, y * 149, z > 0 ? 2.3 : 1.3, z > 0 ? '#c6fffa' : '#99dfff90');
    }
    for (let ring = 0; ring < 4; ring++) {
      const radius = 255 + ring * 72;
      ctx.strokeStyle = ['#8fffffaf', '#71fbd25c', '#adc6ff70', '#89fafa40'][ring];
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.ellipse(0, 0, radius, 45 + 24 * ring, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.shadowColor = '#68ffea';
      ctx.shadowBlur = 18;
      for (const angle of [ring * 1.8 + 0.45, ring * 2.1 + 3.3]) {
        star(radius * Math.cos(angle), (45 + 24 * ring) * Math.sin(angle), 5, '#d4fffc');
      }
      ctx.shadowBlur = 0;
    }
  }
  if (ctx) drawSky();
  let spaceId = '', currentId = '', timer = 0, activeTab = 'overview', renderedSignature = '', currentRunning = false, submitting = false;
  let reportGroups = {};
  const themeTranslations = new Map();
  const themeTranslationRequests = new Map();
  const node = (tag, text = '', className = '') => {
    const item = document.createElement(tag);
    item.textContent = text;
    if (className) item.className = className;
    return item;
  };
  const safeUrl = value => typeof value === 'string' && /^https?:\/\//.test(value) ? value : '';
  const link = (label, url) => {
    const anchor = node('a', label);
    anchor.href = safeUrl(url) || '#';
    anchor.target = '_blank';
    anchor.rel = 'noopener noreferrer';
    return anchor;
  };
  async function request(path, body) {
    const response = await fetch(base + path, body ? {
      method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    } : {credentials: 'same-origin'});
    if (response.status === 401) {
      // The session can expire while this page remains open. Refresh so auth.js
      // checks the current session and displays the login screen.
      clearTimeout(timer);
      location.reload();
      throw new Error('登录状态已失效，请重新登录。');
    }
    if (response.status === 404) throw new Error('当前知之服务版本过旧，请重启服务后刷新页面。');
    const data = await response.json().catch(() => { throw new Error('领域研讨接口返回异常，请刷新页面重试。'); });
    if (!response.ok) throw new Error(data.error || '领域研讨暂时不可用。');
    return data;
  }
  async function translateThemes(labels) {
    const missing = [...new Set(labels)].filter(label => !themeTranslations.has(label) && !themeTranslationRequests.has(label));
    for (let offset = 0; offset < missing.length; offset += 30) {
      const texts = missing.slice(offset, offset + 30);
      const pending = request('/api/translate-texts', {texts}).then(data => {
        texts.forEach((label, index) => {
          const translated = data.translations?.[index];
          if (typeof translated === 'string' && translated.trim()) themeTranslations.set(label, translated.trim());
        });
      }).catch(() => {}).finally(() => texts.forEach(label => themeTranslationRequests.delete(label)));
      texts.forEach(label => themeTranslationRequests.set(label, pending));
    }
    await Promise.all([...new Set(labels.map(label => themeTranslationRequests.get(label)).filter(Boolean))]);
  }
  async function refreshSpace() {
    const workspace = await request('/api/workspace');
    const nextSpace = workspace.activeSpace || '';
    if (nextSpace !== spaceId) { currentId = ''; resetResult(); }
    spaceId = nextSpace;
    const active = (workspace.spaces || []).find(item => item.id === spaceId);
    spaceNote.textContent = active ? `保存到研究空间：${active.name}` : '请先创建研究空间。';
    form.querySelector('button').disabled = !spaceId || submitting;
  }
  async function refreshRecords() {
    if (!spaceId) { records.replaceChildren(node('option', '暂无记录')); records.firstChild.value = ''; return; }
    const requestedSpace = spaceId;
    const data = await request('/api/field-landscape?spaceId=' + encodeURIComponent(requestedSpace));
    if (requestedSpace !== spaceId) return;
    records.replaceChildren(node('option', '选择历史研讨'));
    records.firstChild.value = '';
    for (const item of data.records || []) {
      const state = item.status === 'finished' ? (item.error ? '部分完成' : '已完成') : item.status === 'running' ? '生成中' : item.status === 'interrupted' ? '已中断' : '失败';
      const option = node('option', `${item.topic} · ${state}`);
      option.value = item.id;
      records.append(option);
    }
    if (currentId) records.value = currentId;
    else if (data.records?.length) {
      currentId = data.records[0].id;
      records.value = currentId;
    }
  }
  function resetResult() {
    clearTimeout(timer); renderedSignature = ''; currentRunning = false; activeTab = 'overview';
    reportGroups = {}; result.replaceChildren(); progress.replaceChildren(); progress.hidden = true;
  }
  function searchDetails(diagnostic) {
    const details = node('details', '', 'landscape-thread');
    details.append(node('summary', '查看检索、排序及筛选记录'));
    if (diagnostic.rankingMode) {
      const ranking = diagnostic.rankingMode === 'bm25_aliyun_rrf' ? `BM25 + ${diagnostic.embeddingModel || '阿里云文本向量'} + RRF` : diagnostic.rankingMode === 'bm25_specter2_rrf' ? 'BM25 + SPECTER2 + RRF' : 'BM25 + RRF';
      details.append(node('p', `排序方式：${ranking} · 种子论文 ${diagnostic.seedIds?.length || 0} 篇 · 已评分 ${diagnostic.screened ?? '—'} 篇 · 待核验 ${diagnostic.uncertain || 0} 篇`));
    }
    const recovery = diagnostic.abstractRecovery;
    if (recovery?.target) details.append(node('p', '排序前核对 ' + recovery.target + ' 篇，补回 ' + recovery.recovered + ' 篇摘要。'));
    if (diagnostic.rankingWarning) details.append(node('p', diagnostic.rankingWarning, 'landscape-result-warning'));
    for (const entry of [...(diagnostic.queries || []), ...(diagnostic.citationExpansion || [])]) {
      const count = entry.status === 'unavailable' ? '暂不可用' : `返回 ${entry.retrieved ?? '—'} 篇`;
      const accepted = entry.acceptedSoFar == null ? '' : ` · 累计通过 ${entry.acceptedSoFar} 篇`;
      details.append(node('p', `${entry.source} · ${entry.query} · ${count}${accepted}`));
    }
    return details;
  }
  function searchStatus(info) {
    if (!info) return '正在检索与整理论文，结果会自动更新…';
    const labels = {retrieval: '正在检索数据库', initial_ranking: '正在进行第一轮混合排序', seed_screening: '正在确认种子论文', citation_expansion: '正在扩展引用关系', final_ranking: '正在进行第二轮混合排序', abstract_screening: '正在筛选论文摘要', supplemental_ranking: '正在补充检索并排序', evidence_verification: '正在核验待确认论文的监督方式'};
    return `${labels[info.stage] || '正在检索'}${info.query ? ` · ${info.source} · ${info.query}` : ''} · 返回 ${info.retrieved ?? '—'} 条 · 已确认 ${info.accepted} 篇 · 含摘要 ${info.abstracts ?? '—'} 篇`;
  }
  function panel(title, group = 'overview') {
    const section = node('section', '', 'landscape-panel');
    section.append(node('h2', title));
    (reportGroups[group] || result).append(section);
    return section;
  }
  function paperLinks(ids, paperMap) {
    const wrap = node('div', '', 'landscape-sources');
    for (const id of ids || []) {
      const paper = paperMap.get(id);
      if (paper) wrap.append(link(`${paper.year} · ${paper.title.slice(0, 65)}`, paper.sourceUrl));
    }
    return wrap;
  }
  function graph(svg, field, theme, papers) {
    const ns = 'http://www.w3.org/2000/svg';
    const add = (tag, attributes, text) => {
      const item = document.createElementNS(ns, tag);
      for (const [key, value] of Object.entries(attributes)) item.setAttribute(key, value);
      if (text) item.textContent = text;
      svg.append(item);
      return item;
    };
    const shown = papers.slice(0, 10);
    const height = Math.max(250, shown.length * 34 + 40);
    svg.replaceChildren();
    svg.setAttribute('viewBox', `0 0 900 ${height}`);
    const middle = height / 2;
    add('line', {x1: 180, y1: middle, x2: 295, y2: middle});
    shown.forEach((paper, index) => {
      const y = 34 + index * 34;
      add('line', {x1: 540, y1: middle, x2: 600, y2: y});
    });
    add('rect', {x: 20, y: middle - 25, width: 160, height: 50, rx: 6, fill: '#bceee3'});
    add('text', {x: 30, y: middle + 5}, field.slice(0, 12));
    add('rect', {x: 295, y: middle - 25, width: 245, height: 50, rx: 6, fill: '#c7edfb'});
    add('text', {x: 305, y: middle + 5}, theme.slice(0, 23));
    shown.forEach((paper, index) => {
      const y = 34 + index * 34;
      const anchor = document.createElementNS(ns, 'a');
      anchor.setAttribute('href', safeUrl(paper.sourceUrl) || '#');
      anchor.setAttribute('target', '_blank');
      svg.append(anchor);
      const rect = document.createElementNS(ns, 'rect');
      for (const [key, value] of Object.entries({x: 600, y: y - 17, width: 285, height: 28, rx: 4, fill: '#fff', stroke: '#a9d4e2'})) rect.setAttribute(key, value);
      const label = document.createElementNS(ns, 'text');
      label.setAttribute('x', 608); label.setAttribute('y', y + 2);
      label.textContent = `${paper.year} · ${paper.title.slice(0, 31)}`;
      anchor.append(rect, label);
    });
  }
  function renderLineage(section, data, paperMap, recordStatus) {
    const lineage = data.lineage;
    if (!lineage) {
      section.append(node('p', '技术创新树将在论文知识归类完成后展示。'));
      return;
    }
    const controls = node('div', '', 'lineage-controls');
    const search = node('input'); search.placeholder = '搜索创新方法、论文标题或年份';
    search.setAttribute('aria-label', search.placeholder);
    const expand = node('button', '展开全部分支');
    const collapse = node('button', '折叠全部分支');
    const minus = node('button', '−'); minus.setAttribute('aria-label', '缩小图谱');
    const plus = node('button', '+'); plus.setAttribute('aria-label', '放大图谱');
    const fit = node('button', '适应窗口');
    const lineStyle = node('select'); lineStyle.setAttribute('aria-label', '连线样式');
    lineStyle.append(new Option('曲线连线', 'curve'), new Option('直线连线', 'straight'));
    const fullscreen = node('button', '全屏');
    fullscreen.setAttribute('aria-pressed', 'false');
    for (const button of [expand, collapse, minus, plus, fit, fullscreen]) button.type = 'button';
    controls.append(search, expand, collapse, minus, plus, fit, lineStyle, fullscreen);
    if (recordStatus === 'finished') {
      const rebuild = node('button', lineage.mode === 'existing_cards' ? '按创新方法重新归类' : '重新归类'); rebuild.type = 'button';
      rebuild.addEventListener('click', async () => {
        rebuild.disabled = true;
        const id = currentId, activeSpace = spaceId;
        try {
          await request('/api/field-landscape', {spaceId: activeSpace, id, action: 'rebuild_lineage'});
          if (id === currentId && activeSpace === spaceId) await loadRecord();
        } catch (error) {
          rebuild.disabled = false;
          status.textContent = error.message;
        }
      });
      controls.append(rebuild);
    }
    if (lineage.mode === 'existing_cards') section.append(node('p', '当前使用已有知识卡片归类。点击“按创新方法重新归类”可提取技术类别和基线。', 'landscape-method'));
    if (lineage.mode === 'keyword_fallback') section.append(node('p', '模型分类暂不可用，当前根据标题、数据库关键词及已有知识卡片初步归类。', 'landscape-method'));
    if (lineage.taxonomy?.length) {
      const taxonomy = node('details', '', 'lineage-taxonomy');
      taxonomy.append(node('summary', `统一技术分类体系 · ${lineage.taxonomy.length} 类`));
      for (const category of lineage.taxonomy) taxonomy.append(node('p', `${category.name} · ${category.definition}`));
      section.append(taxonomy);
    }
    const workspace = node('div', '', 'lineage-workspace');
    const viewport = node('div', '', 'lineage-viewport');
    viewport.tabIndex = 0;
    viewport.setAttribute('aria-label', '技术演进树，可滚动浏览');
    const stage = node('div', '', 'lineage-stage');
    const canvas = node('div', '', 'lineage-canvas');
    const detail = node('aside', '', 'lineage-detail');
    detail.hidden = true; detail.setAttribute('aria-label', '论文节点详情');
    viewport.append(stage); stage.append(canvas);
    workspace.append(viewport, detail); section.append(controls, workspace);
    const root = {id: 'root', type: 'root', title: data.topic || '领域研讨',
      subtitle: `${lineage.total} 篇论文 · ${lineage.classified} 篇已归类 · ${lineage.branches.length} 个分支`, children: []};
    function paperOrder(a, b) {
      const left = paperMap.get(a.paperId), right = paperMap.get(b.paperId);
      return left.year - right.year || left.title.localeCompare(right.title);
    }
    const groups = [];
    for (const [index, branch] of lineage.branches.entries()) {
      const group = {id: 'branch:' + index, type: 'branch', title: branch.name,
        subtitle: `${branch.papers.length} 篇`, children: []};
      const members = new Map();
      for (const row of branch.papers.filter(row => paperMap.has(row.paperId)).sort(paperOrder)) {
        const paper = paperMap.get(row.paperId);
        members.set(row.paperId, {id: 'paper:' + row.paperId, type: 'paper', title: paper.title,
          subtitle: String(paper.year), row, paper, children: [],
          searchText: [paper.title, paper.year, branch.name, row.focus, ...(row.innovations || []).map(i => i.text)].join(' ').toLowerCase()});
      }
      for (const item of members.values()) {
        const baseline = item.row.baseline;
        const parent = members.get(baseline?.paperId);
        if (parent && parent !== item) parent.children.push(item);
        else if (baseline) {
          const baselinePaper = paperMap.get(baseline.paperId);
          group.children.push({id: 'baseline:' + item.id, type: 'baseline', title: baselinePaper?.title || baseline.name,
            subtitle: baselinePaper ? '跨分支基线 · ' + baselinePaper.year : '原文提到的基线', children: [item], row: item.row});
        } else group.children.push(item);
      }
      root.children.push(group);
      groups.push(group);
    }
    const opened = new Set();
    let zoom = 1, logicalWidth = 0, logicalHeight = 0, selected = '', positions = [];
    function showDetail(item) {
      detail.hidden = false;
      selected = item.id;
      detail.replaceChildren();
      const close = node('button', '关闭'); close.type = 'button'; close.className = 'lineage-detail-close';
      close.addEventListener('click', () => { detail.hidden = true; selected = ''; draw(); });
      detail.append(close, node('small', item.subtitle), node('h3', item.title));
      const row = item.row;
      if (!row) return;
      if (item.paper) {
        detail.append(link('论文原文 ↗', item.paper.sourceUrl));
        if (safeUrl(item.paper.openAccessUrl)) detail.append(link('开放 PDF ↗', item.paper.openAccessUrl));
        const keywords = item.paper.keywords || [];
        const topics = item.paper.topics || [];
        if (keywords.length || topics.length) {
          detail.append(node('h4', keywords.length ? '数据库关键词' : '数据库主题标签'),
            node('p', (keywords.length ? keywords : topics).join(' · ')));
        }
      }
      if (row.focus) detail.append(node('h4', '技术侧重点'), node('p', row.focus));
      detail.append(node('h4', '作者提出的创新'));
      for (const fact of row.innovations || []) {
        const evidence = node('details'); evidence.open = true;
        evidence.append(node('summary', fact.text), node('blockquote', fact.quote));
        if (fact.url) evidence.append(link('查看原文证据 ↗', fact.url));
        detail.append(evidence);
      }
      if (!row.innovations?.length) detail.append(node('p', '暂无明确的创新贡献证据。'));
      if (row.focusEvidence) {
        const evidence = node('details');
        const sourceNames = {keyword: '关键词', topic: '研究主题', title: '论文标题', abstract: '摘要', fulltext: '正文'};
        evidence.append(node('summary', '技术分类依据 · ' + (sourceNames[row.focusEvidence.kind] || '原文')), node('blockquote', row.focusEvidence.quote),
          link('查看原文证据 ↗', row.focusEvidence.url || item.paper?.sourceUrl));
        detail.append(evidence);
      }
      if (row.baseline) {
        const baseline = node('details'); baseline.open = true;
        baseline.append(node('summary', (row.baseline.relation || '基线关系') + ' · ' + row.baseline.name),
          node('blockquote', row.baseline.evidence.quote), link('查看原文证据 ↗', row.baseline.evidence.url));
        detail.append(baseline);
      }
      draw();
    }
    function visibleTree(item, term) {
      if (!term) return {...item, children: item.type === 'root' || opened.has(item.id)
        ? item.children.map(child => visibleTree(child, term)) : []};
      const matching = (item.searchText || item.title.toLowerCase()).includes(term);
      const children = item.children.map(child => visibleTree(child, term)).filter(Boolean);
      if (item.type !== 'root' && !matching && !children.length) return null;
      return {...item, children: matching && item.type === 'branch'
        ? item.children.map(child => visibleTree(child, '')).filter(Boolean) : children};
    }
    function updateScale(value) {
      zoom = Math.max(0.08, Math.min(2, value));
      stage.style.width = `${logicalWidth * zoom}px`;
      stage.style.height = `${logicalHeight * zoom}px`;
      stage.style.marginTop = `${Math.max(0, (viewport.clientHeight - logicalHeight * zoom) / 2)}px`;
      canvas.style.transform = `scale(${zoom})`;
    }
    function centerNode(id) {
      const position = positions.find(entry => entry.item.id === id);
      if (position) {
        viewport.scrollLeft = Math.max(0, stage.offsetLeft + position.x * zoom - viewport.clientWidth / 2);
        viewport.scrollTop = Math.max(0, stage.offsetTop + position.y * zoom - viewport.clientHeight / 2);
      }
    }
    function draw() {
      const term = search.value.trim().toLowerCase();
      const visible = visibleTree(root, term);
      positions = [];
      const width = 196, height = 88, gap = 18, pad = 24, aspect = 1.8;
      const levels = [];
      // Give each primary branch an equal angular sector; descendants stay
      // within that sector, with separate rings for each generation.
      function layout(item, depth, parent, start, span) {
        const angle = start + span / 2;
        const position = {item, parent, angle, x: 0, y: 0};
        if (!levels[depth]) levels[depth] = [];
        levels[depth].push(position);
        positions.push(position);
        const childSpan = span / Math.max(1, item.children.length);
        item.children.forEach((child, index) => layout(child, depth + 1, position, start + index * childSpan, childSpan));
      }
      const firstSpan = 2 * Math.PI / Math.max(1, visible.children.length);
      layout(visible, 0, null, -Math.PI / 2 - firstSpan / 2, 2 * Math.PI);
      let radius = 0;
      for (const [depth, ring] of levels.entries()) {
        if (!depth) continue;
        // Increase the ring radius to prevent overlapping rectangular labels.
        let required = radius + Math.hypot(width / aspect, height) + gap;
        for (let i = 0; i < ring.length; i++) {
          for (let j = i + 1; j < ring.length; j++) {
            const dx = aspect * Math.abs(Math.cos(ring[i].angle) - Math.cos(ring[j].angle));
            const dy = Math.abs(Math.sin(ring[i].angle) - Math.sin(ring[j].angle));
            required = Math.max(required, Math.min((width + gap) / Math.max(dx, 1e-9),
              (height + gap) / Math.max(dy, 1e-9)));
          }
        }
        radius = required;
        for (const position of ring) {
          position.x = aspect * radius * Math.cos(position.angle);
          position.y = radius * Math.sin(position.angle);
        }
      }
      const left = Math.min(...positions.map(p => p.x)) - width / 2 - pad;
      const top = Math.min(...positions.map(p => p.y)) - height / 2 - pad;
      logicalWidth = Math.max(...positions.map(p => p.x)) + width / 2 + pad - left;
      logicalHeight = Math.max(...positions.map(p => p.y)) + height / 2 + pad - top;
      for (const position of positions) { position.x -= left; position.y -= top; }
      canvas.replaceChildren();
      const ns = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(ns, 'svg');
      svg.setAttribute('width', String(logicalWidth)); svg.setAttribute('height', String(logicalHeight));
      svg.setAttribute('aria-hidden', 'true'); svg.classList.add('lineage-edges');
      for (const position of positions) {
        if (!position.parent) continue;
        const parent = position.parent;
        const dx = position.x - parent.x, dy = position.y - parent.y;
        // Attach both ends to the rectangle perimeter, pointing toward
        // the related node regardless of its position around the center.
        const inset = Math.min(width / 2 / Math.max(Math.abs(dx), 1e-9), height / 2 / Math.max(Math.abs(dy), 1e-9));
        const startX = parent.x + dx * inset, startY = parent.y + dy * inset;
        const endX = position.x - dx * inset, endY = position.y - dy * inset;
        const distance = Math.hypot(endX - startX, endY - startY);
        const startAngle = parent.item.type === 'root' ? Math.atan2(dy, dx) : parent.angle;
        const endAngle = position.angle;
        const controlDistance = distance * 0.32;
        const path = document.createElementNS(ns, 'path');
        path.setAttribute('d', lineStyle.value === 'straight' ? `M ${startX} ${startY} L ${endX} ${endY}` :
          `M ${startX} ${startY} C ${startX + Math.cos(startAngle) * controlDistance} ${startY + Math.sin(startAngle) * controlDistance} ${endX - Math.cos(endAngle) * controlDistance} ${endY - Math.sin(endAngle) * controlDistance} ${endX} ${endY}`);
        path.setAttribute('class', position.parent.item.type === 'paper' || position.parent.item.type === 'baseline' ? 'lineage-edge baseline-edge' : 'lineage-edge');
        svg.append(path);
      }
      canvas.append(svg);
      const actualById = new Map();
      function index(item) { actualById.set(item.id, item); item.children.forEach(index); }
      index(root);
      for (const position of positions) {
        const item = actualById.get(position.item.id);
        const card = node('div', '', 'lineage-node lineage-' + item.type);
        card.style.left = `${position.x - width / 2}px`;
        card.style.top = `${position.y - height / 2}px`;
        card.style.width = `${width}px`; card.style.height = `${height}px`;
        if (selected === item.id) card.classList.add('selected');
        const main = node('button', '', 'lineage-node-main');
        main.type = 'button'; main.title = item.title;
        main.append(node('small', item.type === 'root' ? '研究领域' : item.subtitle),
          node('strong', item.title));
        if (item.type === 'root') main.append(node('small', item.subtitle));
        if (item.type === 'paper') {
          main.classList.add('lineage-paper-title');
          main.append(node('small', item.row.innovations?.[0]?.text || item.row.focus || '创新证据待确认'));
        }
        if (item.type === 'branch') main.classList.add('lineage-branch-heading');
        main.addEventListener('click', () => {
          if (item.type === 'root') { collapse.click(); return; }
          if (item.type === 'branch') {
            if (opened.has(item.id)) opened.delete(item.id); else opened.add(item.id);
            draw();
            centerNode(item.id);
          } else showDetail(item);
        });
        card.append(main);
        if (item.children.length && item.type !== 'root') {
          const toggle = node('button', `${opened.has(item.id) ? '−' : '+'} ${item.children.length}`, 'lineage-toggle');
          toggle.type = 'button';
          toggle.setAttribute('aria-label', (opened.has(item.id) ? '折叠后续节点 ' : '展开后续节点 ') + item.title);
          toggle.addEventListener('click', () => {
            if (opened.has(item.id)) opened.delete(item.id); else opened.add(item.id);
            draw();
            centerNode(item.id);
          });
          card.append(toggle);
        }
        canvas.append(card);
      }
      canvas.style.width = `${logicalWidth}px`; canvas.style.height = `${logicalHeight}px`;
      updateScale(zoom);
    }
    function openAll(item) {
      if (item.children.length) opened.add(item.id);
      item.children.forEach(openAll);
    }
    function fitView() {
      updateScale(Math.min(1, (viewport.clientWidth - 12) / logicalWidth, (viewport.clientHeight - 12) / logicalHeight));
      viewport.scrollLeft = 0; viewport.scrollTop = 0;
    }
    expand.addEventListener('click', () => { openAll(root); draw(); });
    collapse.addEventListener('click', () => { opened.clear(); draw(); fitView(); });
    plus.addEventListener('click', () => updateScale(zoom * 1.2));
    minus.addEventListener('click', () => updateScale(zoom / 1.2));
    fit.addEventListener('click', fitView);
    lineStyle.addEventListener('change', draw);
    search.addEventListener('input', () => { draw(); fitView(); });
    function syncFullscreen() {
      const active = document.fullscreenElement === section || section.classList.contains('lineage-expanded');
      fullscreen.textContent = active ? '退出全屏' : '全屏';
      fullscreen.setAttribute('aria-pressed', String(active));
      if (active && !opened.size && !search.value) fitView();
    }
    section.addEventListener('fullscreenchange', syncFullscreen);
    fullscreen.addEventListener('click', async () => {
      if (section.classList.contains('lineage-expanded')) {
        section.classList.remove('lineage-expanded');
      } else if (document.fullscreenElement === section) {
        await document.exitFullscreen();
      } else {
        try {
          await section.requestFullscreen();
        } catch (_) {
          section.classList.add('lineage-expanded');
          fullscreen.focus();
        }
      }
      syncFullscreen();
    });
    section.addEventListener('keydown', event => {
      if (event.key === 'Escape' && section.classList.contains('lineage-expanded')) {
        section.classList.remove('lineage-expanded');
        syncFullscreen();
        fullscreen.focus();
      }
    });
    // Drag the blank graph background, preserving normal clicks on nodes.
    let drag = null;
    viewport.addEventListener('pointerdown', event => {
      if (event.button !== 0 || event.target.closest('button')) return;
      drag = [event.clientX, event.clientY, viewport.scrollLeft, viewport.scrollTop];
      viewport.setPointerCapture(event.pointerId); viewport.classList.add('dragging');
    });
    viewport.addEventListener('pointermove', event => {
      if (!drag) return;
      viewport.scrollLeft = drag[2] + drag[0] - event.clientX;
      viewport.scrollTop = drag[3] + drag[1] - event.clientY;
    });
    for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) {
      viewport.addEventListener(name, () => { drag = null; viewport.classList.remove('dragging'); });
    }
    if (groups.length === 1 && groups[0].children.length <= 5) openAll(groups[0]);
    draw();
    // When the tab becomes visible, scale the top-level view to the available width.
    const observer = new ResizeObserver(() => {
      if (!viewport.isConnected) { observer.disconnect(); return; }
      if (viewport.clientWidth && !opened.size && !search.value) fitView();
    });
    observer.observe(viewport);
  }

  function researchGraph(section, data, paperMap) {
    const schema = data.ontology, graphData = data.graph;
    const allNodes = graphData.nodes || [], edges = graphData.edges || [];
    const byId = new Map(allNodes.map(item => [item.id, item]));
    const knowledge = allNodes.filter(item => item.id.startsWith('entity:'));
    const displayLabel = item => item.type === 'theme' ? themeTranslations.get(item.label) || item.label : item.label;
    function entityLabel(tag, item) {
      const label = node(tag, displayLabel(item));
      if (item.type === 'theme') label.dataset.themeLabel = item.label;
      label.title = item.label;
      return label;
    }
    section.append(node('p', `知识图谱：${knowledge.length} 个科研实体，${edges.length} 条关系 · ${data.graphCoverage?.papersWithFacts || 0} 篇论文有摘要知识证据。`));
    if (!knowledge.length) section.append(node('p', '当前没有可用的知识卡片实体，可先浏览论文及发表来源。'));
    const controls = node('div', '', 'landscape-graph-controls');
    const type = node('select'); type.setAttribute('aria-label', '实体类型');
    const query = node('input'); query.placeholder = '搜索科研实体'; query.setAttribute('aria-label', '搜索科研实体');
    const select = node('select'); select.setAttribute('aria-label', '选择图谱实体');
    for (const [key, label] of Object.entries(schema.entities || {})) {
      if (!allNodes.some(item => item.type === key)) continue;
      const option = node('option', label); option.value = key; type.append(option);
    }
    type.value = knowledge.find(item => item.type === 'method')?.type || knowledge[0]?.type || 'paper';
    const lineStyle = node('select'); lineStyle.setAttribute('aria-label', '科研关系连线样式');
    lineStyle.append(new Option('曲线连线', 'curve'), new Option('直线连线', 'straight'));
    controls.append(type, query, select, lineStyle);
    section.append(controls);
    const canvas = node('div', '', 'landscape-network');
    const evidence = node('div', '', 'landscape-graph-evidence');
    const pager = node('div', '', 'landscape-graph-controls');
    const previous = node('button', '上一组'); previous.type = 'button';
    const next = node('button', '下一组'); next.type = 'button';
    const count = node('span'); pager.append(previous, count, next);
    const legend = node('div', '', 'research-network-legend');
    legend.append(node('span', '进入中心的关系', 'network-incoming'), node('span', '指向其他实体的关系', 'network-outgoing'));
    section.append(legend, canvas, pager, evidence);
    let selectedId = '', offset = 0;
    function showEvidence(item, edge) {
      evidence.replaceChildren(node('h3', edge ? `${schema.relations[edge.type]?.label || edge.type} · 依据` : `${schema.entities[item.type] || item.type} · ${displayLabel(item)}`));
      if (item.type === 'theme') evidence.append(node('small', '主题原名 · ' + item.label));
      const entries = (edge?.evidence || item.evidence || []);
      if (!entries.length) evidence.append(node('p', '此关系来自论文检索元数据。'));
      for (const entry of entries) {
        const source = paperMap.get(entry.paperId);
        const card = node('article', '', 'landscape-paper');
        if (source) card.append(link(`${source.year} · ${source.title}`, entry.sourceUrl || source.sourceUrl));
        card.append(node('p', entry.text || ''), node('small', `原文摘要：${entry.quote}`));
        evidence.append(card);
      }
      if (!entries.length) evidence.append(paperLinks(edge?.paperIds || item.paperIds || (item.type === 'paper' ? [item.id] : []), paperMap));
    }
    function fillOptions(preferred) {
      const term = query.value.trim().toLocaleLowerCase();
      const matches = allNodes.filter(item => item.type === type.value &&
        [item.label, displayLabel(item)].some(label => label.toLocaleLowerCase().includes(term)))
        .sort((a, b) => (b.paperIds?.length || 0) - (a.paperIds?.length || 0) || a.label.localeCompare(b.label));
      select.replaceChildren();
      for (const item of matches) {
        const option = node('option', `${displayLabel(item)}${item.paperIds?.length ? ` (${item.paperIds.length} 篇)` : ''}`);
        option.title = item.label;
        option.value = item.id; select.append(option);
      }
      if (preferred && matches.some(item => item.id === preferred)) select.value = preferred;
      selectedId = select.value; offset = 0; draw();
    }
    function openNode(item) {
      type.value = item.type; query.value = ''; fillOptions(item.id);
    }
    function draw() {
      canvas.replaceChildren(); evidence.replaceChildren();
      const item = byId.get(selectedId);
      if (!item) { canvas.append(node('p', '暂无匹配的实体。')); previous.disabled = next.disabled = true; count.textContent = ''; return; }
      const adjacent = edges.filter(edge => edge.from === selectedId || edge.to === selectedId);
      const groups = new Map();
      for (const edge of adjacent) {
        const otherId = edge.to === selectedId ? edge.from : edge.to;
        if (!byId.has(otherId) || otherId === selectedId) continue;
        if (!groups.has(otherId)) groups.set(otherId, []);
        groups.get(otherId).push(edge);
      }
      const neighbors = [...groups.entries()];
      const pageSize = 12, visible = neighbors.slice(offset, offset + pageSize);
      const stage = node('div', '', 'research-network-stage');
      const ns = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(ns, 'svg');
      svg.setAttribute('viewBox', '0 0 1000 600');
      svg.setAttribute('preserveAspectRatio', 'none');
      svg.classList.add('research-network-lines');
      const defs = document.createElementNS(ns, 'defs');
      for (const direction of ['incoming', 'outgoing']) {
        const marker = document.createElementNS(ns, 'marker');
        marker.setAttribute('id', 'research-arrow-' + direction);
        marker.setAttribute('viewBox', '0 0 10 10');
        marker.setAttribute('refX', '9'); marker.setAttribute('refY', '5');
        marker.setAttribute('markerWidth', '7'); marker.setAttribute('markerHeight', '7');
        marker.setAttribute('orient', 'auto-start-reverse');
        const arrow = document.createElementNS(ns, 'path');
        arrow.setAttribute('d', 'M0 0 L10 5 L0 10 Z');
        arrow.setAttribute('fill', direction === 'incoming' ? '#9677bf' : '#3b9da0');
        marker.append(arrow); defs.append(marker);
      }
      svg.append(defs); stage.append(svg);
      const center = node('button', '', 'research-network-focus');
      center.type = 'button'; center.title = item.label;
      center.append(node('small', schema.entities[item.type] || item.type), entityLabel('strong', item));
      center.addEventListener('click', () => showEvidence(item));
      stage.append(center);
      for (const [index, [otherId, relationships]] of visible.entries()) {
        const other = byId.get(otherId);
        const angle = -Math.PI / 2 + index * 2 * Math.PI / visible.length;
        const x = 500 + 390 * Math.cos(angle), y = 300 + 240 * Math.sin(angle);
        const dx = x - 500, dy = y - 300;
        const card = node('div', '', 'research-network-card');
        card.dataset.kind = other.type;
        card.style.left = `${x / 10}%`; card.style.top = `${y / 6}%`;
        const target = node('button', '', 'research-network-node');
        target.type = 'button'; target.title = other.label;
        target.append(node('small', schema.entities[other.type] || other.type), entityLabel('strong', other));
        target.addEventListener('click', () => openNode(other));
        card.append(target);
        const relationList = node('div', '', 'research-network-relations');
        for (const [edgeIndex, edge] of relationships.entries()) {
          const incoming = edge.to === selectedId, direction = incoming ? 'incoming' : 'outgoing';
          const distance = Math.hypot(dx, dy);
          const middleOffset = (edgeIndex - (relationships.length - 1) / 2) * 17;
          const centerInset = Math.min(95 / Math.max(Math.abs(dx), 1e-9), 44 / Math.max(Math.abs(dy), 1e-9));
          const outerInset = Math.min(86 / Math.max(Math.abs(dx), 1e-9), 40 / Math.max(Math.abs(dy), 1e-9));
          const start = [500 + dx * centerInset, 300 + dy * centerInset];
          const end = [x - dx * outerInset, y - dy * outerInset];
          const bend = middleOffset + (lineStyle.value === 'curve' ? 15 : 0);
          const middle = [(start[0] + end[0]) / 2 - dy / distance * bend,
                          (start[1] + end[1]) / 2 + dx / distance * bend];
          const from = incoming ? end : start, to = incoming ? start : end;
          const path = document.createElementNS(ns, 'path');
          path.setAttribute('d', lineStyle.value === 'straight' ? `M ${from.join(' ')} L ${to.join(' ')}`
            : `M ${from.join(' ')} Q ${middle.join(' ')} ${to.join(' ')}`);
          path.setAttribute('class', 'research-network-edge network-' + direction);
          path.setAttribute('marker-end', `url(#research-arrow-${direction})`);
          const label = schema.relations[edge.type]?.label || edge.type;
          const title = document.createElementNS(ns, 'title'); title.textContent = label; path.append(title);
          const relation = node('button', (incoming ? '← ' : '→ ') + label, 'research-network-relation network-' + direction);
          relation.type = 'button'; relation.title = incoming ? `${other.label} → ${item.label}` : `${item.label} → ${other.label}`;
          const activate = () => {
            svg.querySelectorAll('.active').forEach(el => el.classList.remove('active'));
            stage.querySelectorAll('.active').forEach(el => el.classList.remove('active'));
            path.classList.add('active'); relation.classList.add('active');
            showEvidence(other, edge);
          };
          path.addEventListener('click', activate); relation.addEventListener('click', activate);
          svg.append(path); relationList.append(relation);
        }
        card.append(relationList); stage.append(card);
      }
      if (!visible.length) stage.append(node('p', '该实体暂无关联节点。', 'research-network-empty'));
      canvas.append(stage);
      previous.disabled = offset === 0; next.disabled = offset + pageSize >= neighbors.length;
      count.textContent = neighbors.length ? `${offset + 1}–${Math.min(offset + pageSize, neighbors.length)} / ${neighbors.length} 个关联实体 · ${adjacent.length} 条关系` : '0 条关系';
      showEvidence(item);
    }
    type.addEventListener('change', () => fillOptions()); query.addEventListener('input', () => fillOptions());
    select.addEventListener('change', () => { selectedId = select.value; offset = 0; draw(); });
    lineStyle.addEventListener('change', draw);
    previous.addEventListener('click', () => { offset = Math.max(0, offset - 12); draw(); });
    next.addEventListener('click', () => { offset += 12; draw(); });
    fillOptions();
    const themes = allNodes.filter(item => item.type === 'theme').map(item => item.label);
    if (themes.length) translateThemes(themes).then(() => {
      if (!section.isConnected) return;
      for (const label of section.querySelectorAll('[data-theme-label]')) {
        label.textContent = themeTranslations.get(label.dataset.themeLabel) || label.dataset.themeLabel;
      }
      if (type.value === 'theme') {
        const current = byId.get(selectedId);
        if (query.value.trim()) fillOptions(selectedId);
        else {
          for (const option of select.options) {
            const item = byId.get(option.value);
            option.textContent = `${displayLabel(item)}${item.paperIds?.length ? ` (${item.paperIds.length} 篇)` : ''}`;
          }
          if (current && evidence.querySelector('h3')?.textContent.startsWith('研究主题 · ')) {
            evidence.querySelector('h3').textContent = '研究主题 · ' + displayLabel(current);
          }
        }
      }
    });
  }
  function renderResearchTrends(trends, paperMap, data, recordStatus) {
    const coverage = panel('领域知识覆盖', 'trends');
    coverage.append(node('p', trends.basis));
    const totals = node('div', '', 'landscape-summary');
    for (const year of trends.coverage || []) totals.append(node('span', `${year.year} · ${year.analyzed}/${year.papers} 篇已分析`));
    coverage.append(totals);
    const missing = (data.papers || []).filter(paper => !paper.abstract).length;
    const readyCount = (data.paperCards || []).filter(card => card.status === 'ready').length;
    coverage.append(node('p', `缺少摘要 ${missing} 篇 · 已有有效知识卡片 ${readyCount} 篇`, 'landscape-method'));
    if (data.abstractRecovery) {
      coverage.append(node('p', `跨数据库补全：尝试 ${data.abstractRecovery.target} 篇，成功补齐 ${data.abstractRecovery.recovered} 篇。`, 'landscape-method'));
    }
    if (recordStatus === 'finished' && readyCount < (data.papers || []).length) {
      const retry = node('button', '补全摘要并继续分析', 'landscape-jump'); retry.type = 'button';
      retry.addEventListener('click', async () => {
        retry.disabled = true;
        const id = currentId, activeSpace = spaceId;
        try {
          await request('/api/field-landscape', {spaceId: activeSpace, id, action: 'rebuild_analysis'});
          if (id === currentId && activeSpace === spaceId) await loadRecord();
        } catch (error) { retry.disabled = false; status.textContent = error.message; }
      });
      coverage.append(retry);
    }
    const section = panel('近五年技术与问题趋势', 'trends');
    const tabs = node('div', '', 'landscape-theme-picker');
    const table = node('div', '', 'landscape-trend-table-wrap');
    const sources = node('div', '', 'landscape-graph-evidence');
    section.append(tabs, table, sources);
    function showRows(rows, name) {
      table.replaceChildren(); sources.replaceChildren();
      if (!rows?.length) { table.append(node('p', '有效知识卡片中的相关实体不足。')); return; }
      const grid = node('table', '', 'landscape-trend-table');
      const header = node('tr');
      for (const label of [name, ...trends.coverage.map(item => String(item.year)), '近两年占比', '占比变化']) header.append(node('th', label));
      const head = node('thead'); head.append(header); grid.append(head);
      const body = node('tbody');
      const percent = value => value == null ? '—' : `${value}%`;
      for (const row of rows) {
        const record = node('tr');
        const title = node('td'); title.append(node('strong', row.name), node('small', row.state)); record.append(title);
        for (const year of row.years) {
          const cell = node('td');
          const button = node('button', `${year.count}/${year.denominator}`, 'landscape-trend-cell'); button.type = 'button';
          button.style.backgroundColor = year.denominator ? `rgba(62, 159, 181, ${.08 + .55 * year.count / year.denominator})` : '#f5f7f7';
          button.disabled = !year.count;
          button.addEventListener('click', () => { sources.replaceChildren(node('h3', `${row.name} · ${year.year} · ${year.count} 篇`), paperLinks(year.paperIds, paperMap)); });
          cell.append(button); record.append(cell);
        }
        record.append(node('td', percent(row.recentShare)), node('td', row.shareChange == null ? '—' : `${row.shareChange > 0 ? '+' : ''}${row.shareChange} pp`)); body.append(record);
      }
      grid.append(body); table.append(grid);
    }
    for (const [name, rows] of [['技术方法', trends.methods], ['研究问题', trends.problems]]) {
      const button = node('button', name); button.type = 'button'; button.setAttribute('aria-pressed', 'false');
      button.addEventListener('click', () => { tabs.querySelectorAll('button').forEach(item => item.setAttribute('aria-pressed', String(item === button))); showRows(rows, name); });
      tabs.append(button);
    }
    tabs.firstChild.click();
    const frontiers = panel('近期样本热点变化', 'trends');
    for (const item of trends.frontiers || []) {
      const card = node('article', '', 'landscape-opportunity');
      card.append(node('h3', item.name), node('strong', item.state), node('p', `近两年样本 ${item.recentCount} 篇 · 占比 ${item.recentShare}% · 较前三年 ${item.shareChange > 0 ? '+' : ''}${item.shareChange} 个百分点`),
                  paperLinks(item.paperIds, paperMap));
      frontiers.append(card);
    }
    if (!trends.frontiers?.length) frontiers.append(node('p', '当前样本不足以支持明确的近期上升或新出现方向。'));
    const trajectory = panel('研究脉络与技术演进', 'trends');
    if (trends.threadSampleSize) trajectory.append(node('p', `模型归纳覆盖 ${trends.threadSampleSize} 篇代表性论文。`));
    for (const thread of trends.threads || []) {
      const details = node('details', '', 'landscape-thread');
      details.append(node('summary', thread.name), node('p', thread.description), node('small', thread.basis));
      const timeline = node('ol', '', 'landscape-timeline');
      for (const milestone of thread.milestones || []) {
        const item = node('li'); const paper = paperMap.get(milestone.paperId);
        item.append(node('strong', String(milestone.year)), node('p', milestone.text));
        if (paper) item.append(link(paper.title, milestone.sourceUrl || paper.sourceUrl));
        item.append(node('small', `摘要证据：${milestone.quote}`)); timeline.append(item);
      }
      details.append(timeline); trajectory.append(details);
    }
    if (!trends.threads?.length) trajectory.append(node('p', '当前样本未形成有跨年论文支持的研究脉络。'));
    const publications = panel('近两年会议与期刊', 'trends');
    for (const [type, title] of [['conference', '会议'], ['journal', '期刊']]) {
      publications.append(node('h3', title));
      const items = (trends.recentPublications || []).filter(row => row.type === type);
      if (!items.length) publications.append(node('p', '暂未检索到可明确归类的发表来源。'));
      for (const item of items) {
        const row = node('div', '', 'landscape-venue');
        const links = node('div', '', 'landscape-sources');
        for (const entry of item.links || []) {
          const paper = paperMap.get(entry.paperId);
          if (paper) links.append(link(`${entry.year} · ${paper.title.slice(0, 65)}`, entry.url || paper.sourceUrl));
        }
        row.append(node('strong', `${item.name} · ${item.count} 篇`), item.links ? links : paperLinks(item.paperIds, paperMap)); publications.append(row);
      }
    }
    if (trends.recentUnclassifiedCount) publications.append(node('p', `另有 ${trends.recentUnclassifiedCount} 篇为预印本或发表来源类别未明确。`));
  }
  function renderInnovation(section, innovation, paperMap) {
    section.append(node('p', innovation.basis || '候选研究方向仍需全文及实验验证。'));
    if (innovation.analyzedPaperCount) section.append(node('small', `候选生成使用 ${innovation.analyzedPaperCount} 篇代表性论文的知识卡片。`));
    const fields = {gap: '研究缺口', hypothesis: '研究假设', mechanism: '技术方案', contribution: '潜在贡献', experiment: '验证实验', failureConditions: '否证条件'};
    const stances = {overlap: '可能高度重合', partial: '部分重合', different: '机制存在差异'};
    const sourceStates = {ok: '已检索', unavailable: '暂不可用', skipped_unavailable: '跳过不可用来源'};
    for (const item of innovation.candidates || []) {
      const card = node('article', '', 'landscape-opportunity landscape-innovation');
      card.append(node('h3', item.title), node('strong', item.status));
      for (const [key, label] of Object.entries(fields)) {
        if (item[key]) card.append(node('h4', label), node('p', item[key]));
      }
      const evidence = node('details', '', 'landscape-thread'); evidence.append(node('summary', `研究缺口依据（${item.evidence?.length || 0} 条）`));
      for (const entry of item.evidence || []) {
        const row = node('div', '', 'landscape-paper');
        const paper = paperMap.get(entry.paperId);
        row.append(link(`${entry.year} · ${entry.title}`, entry.sourceUrl || paper?.sourceUrl), node('p', entry.text), node('small', `原文证据：${entry.quote}`));
        evidence.append(row);
      }
      card.append(evidence);
      const review = node('details', '', 'landscape-thread');
      review.append(node('summary', `相近工作核查（${item.comparisons?.length || 0} 条）`));
      review.append(node('p', `已完成 ${item.externalSearchCount || 0}/3 组外部检索，获得 ${item.externalAbstractCount || 0} 篇外部摘要。`));
      for (const comparison of item.comparisons || []) {
        const row = node('div', '', 'landscape-paper');
        row.append(link(`${comparison.year} · ${comparison.title}`, comparison.sourceUrl), node('strong', `${stances[comparison.stance] || comparison.stance} · ${comparison.retrievedExternally ? '外部检索' : '本轮语料'}`),
                   node('p', comparison.discussion), node('small', `摘要证据：${comparison.quote}`)); review.append(row);
      }
      if (!item.comparisons?.length) review.append(node('p', '尚未获得可核对的机制比较证据。'));
      if (item.unresolved?.length) { review.append(node('h4', '仍需核对')); for (const issue of item.unresolved) review.append(node('p', issue)); }
      review.append(node('h4', '实际检索记录'));
      for (const entry of item.searchLog || []) {
        const line = node('div', '', 'landscape-paper'); line.append(node('strong', entry.query));
        for (const source of entry.sources || []) line.append(node('small', `${source.source} · ${sourceStates[source.status] || source.status} · ${source.count} 篇`));
        review.append(line);
      }
      card.append(review); section.append(card);
    }
    if (!innovation.candidates?.length) section.append(node('p', innovation.status === 'model_unavailable' ? '模型尚未配置，暂时无法生成潜在创新方向。' : innovation.status === 'model_failed' ? '创新候选生成失败，可重新研讨补齐。' : '当前论文证据不足以形成有依据的创新候选。'));
  }
  function render(data, recordStatus = 'finished') {
    result.replaceChildren();
    const papers = data.papers || [];
    const paperMap = new Map(papers.map(paper => [paper.id, paper]));
    const ready = (data.paperCards || []).filter(card => card.status === 'ready').length;
    const heading = node('div', '', 'landscape-report-heading');
    const titleBlock = node('div'); titleBlock.append(node('h2', data.topic || '领域研讨报告'));
    titleBlock.append(node('small', `${data.window?.fromYear || '—'}–${data.window?.toYear || '—'} · ${recordStatus === 'running' ? '研讨进行中' : recordStatus === 'finished' && !data.cardError ? '研讨结果' : '部分研讨结果'}`));
    const actions = node('div', '', 'landscape-report-actions');
    for (const [label, format] of [['导出研讨报告', 'md'], ['导出完整数据', 'json']]) {
      const button = node('button', label); button.type = 'button';
      button.addEventListener('click', () => window.ZhizhiLandscapeExport.download(data, format, recordStatus)); actions.append(button);
    }
    heading.append(titleBlock, actions); result.append(heading);
    const summary = node('div', '', 'landscape-report-stats');
    const layers = data.layers;
    const stats = layers ? [['统计样本', papers.length], ['有效知识卡片', ready + '/' + layers.analysisIds.length],
      ['核心论文', layers.coreIds.length], ['技术分支', data.graphAnalysis?.branches.length ?? '—'],
      ['创新候选', data.innovation?.candidates?.length ?? '—']] : [['纳入论文', papers.length], ['近两年论文', data.recentCount ?? '—'], ['知识卡片', `${ready}/${papers.length}`], ['图谱实体', (data.graph?.nodes || []).filter(item => item.id.startsWith('entity:')).length], ['创新候选', data.innovation?.candidates?.length ?? '—']];
    for (const [label, value] of stats) {
      const stat = node('div'); stat.append(node('strong', String(value)), node('small', label)); summary.append(stat);
    }
    result.append(summary);
    if (data.source) {
      const unavailable = data.unavailableSources?.length ? `；暂不可用：${data.unavailableSources.join('、')}` : '';
      result.append(node('p', `检索来源：${data.source}${unavailable}`, 'landscape-method'));
    }
    if (data.screening) {
      result.append(node('p', `实际检索词：${data.searchedAs} · 研究范围：${data.screening.scope} · ${data.screening.accepted}/${data.screening.candidates} 篇通过相关性筛选`, 'landscape-method'));
      result.append(searchDetails(data.screening));
    }
    if (data.scopeWarning) result.append(node('p', data.scopeWarning, 'landscape-result-warning'));
    if (data.cardError) result.append(node('p', data.cardError, 'landscape-result-warning'));
    const tabs = node('div', '', 'landscape-report-tabs'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', '研讨报告栏目');
    reportGroups = {};
    const tabItems = [['overview', '领域概况'], ['trends', '趋势与脉络'], ['branches', '技术分支'], ['graph', '知识图谱'], ['innovation', '创新机会'], ['papers', layers ? '核心文献' : '论文及证据']];
    const buttons = [];
    function selectTab(group) {
      activeTab = group;
      for (const button of buttons) {
        const selected = button.dataset.group === group;
        button.setAttribute('aria-selected', String(selected)); button.tabIndex = selected ? 0 : -1;
        reportGroups[button.dataset.group].hidden = !selected;
      }
    }
    result.append(tabs);
    for (const [group, label] of tabItems) {
      const button = node('button', label); button.type = 'button'; button.dataset.group = group; button.id = `landscape-tab-${group}`;
      button.setAttribute('role', 'tab'); button.setAttribute('aria-controls', `landscape-group-${group}`);
      button.addEventListener('click', () => selectTab(group)); buttons.push(button); tabs.append(button);
      const area = node('div', '', 'landscape-report-group'); area.id = `landscape-group-${group}`;
      area.setAttribute('role', 'tabpanel'); area.setAttribute('aria-labelledby', button.id); area.tabIndex = 0;
      reportGroups[group] = area; result.append(area);
    }
    tabs.addEventListener('keydown', event => {
      const index = buttons.indexOf(document.activeElement);
      if (index < 0 || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
      event.preventDefault(); selectTab(buttons[next].dataset.group); buttons[next].focus();
    });
    if (layers) {
      const coverage = panel('证据覆盖');
      coverage.append(node('p', `候选样本 ${layers.candidateSampleSize} 篇 · 通过筛选并纳入 ${papers.length} 篇 · 含摘要 ${layers.abstractAvailable} 篇 · 取得正文片段 ${Object.keys(data.coreEvidence || {}).length} 篇`));
      if (ready < 50 && recordStatus === 'finished') coverage.append(node('p', '有效知识卡片少于 50 篇，技术分支和趋势的覆盖有限。', 'landscape-result-warning'));
      const core = panel(`核心论文 · ${layers.coreIds.length} 篇`, 'papers');
      for (const id of layers.coreIds) {
        const paper = paperMap.get(id);
        if (!paper) continue;
        const evidence = data.coreEvidence?.[id];
        const row = node('details', '', 'landscape-thread');
        row.append(node('summary', `${paper.year} · ${paper.title}`), link('论文来源', paper.sourceUrl), node('p', paper.abstract));
        if (!evidence) row.append(node('small', '暂无补充正文片段'));
        for (const item of evidence?.passages || []) {
          row.append(link(`PDF 第 ${item.page} 页`, evidence.url + '#page=' + item.page), node('p', item.text));
        }
        core.append(row);
      }
    }
    const branches = panel('技术分支', 'branches');
    branches.append(node('p', '按论文共享的方法和研究问题聚类。展开分支可查看年份分布与相关论文。'));
    for (const branch of data.graphAnalysis?.branches || []) {
      const row = node('details', '', 'landscape-thread');
      row.append(node('summary', `${branch.name} · ${branch.paperIds.length} 篇`),
        node('p', branch.terms.join(' · ')), node('small', Object.entries(branch.years).map(([year, count]) => `${year} 年 ${count} 篇`).join('　')),
        paperLinks(branch.paperIds, paperMap));
      branches.append(row);
    }
    if (!data.graphAnalysis?.branches.length) branches.append(node('p', '本轮暂无可展示的跨论文聚类。'));
    if (data.graphAnalysis?.paths.length) {
      const paths = panel('同一问题的不同方法', 'branches');
      paths.append(node('p', '关联来自论文共现记录，性能差异需要对照实验验证。'));
      for (const path of data.graphAnalysis.paths) {
        paths.append(node('div', path.labels.join('　↔　'), 'landscape-overview-row'), paperLinks(path.paperIds, paperMap));
      }
    }
    if (data.overview) panel('领域观察').append(node('p', data.overview));
    else panel('领域观察').append(node('p', recordStatus === 'running' ? '领域概况将在分析后更新。' : '当前没有综合观察，以下统计和文献可以独立查看。'));
    if (data.researchTrends) {
      const overview = panel('研究重点');
      const top = (data.researchTrends.methods || []).slice(0, 5);
      if (top.length) for (const item of top) overview.append(node('div', `${item.name} · ${item.count} 篇 · ${item.state}`, 'landscape-overview-row'));
      else overview.append(node('p', '当前知识卡片不足以归纳代表性方法。'));
      const jump = node('button', '查看趋势与脉络', 'landscape-jump'); jump.type = 'button'; jump.addEventListener('click', () => selectTab('trends')); overview.append(jump);
    }
    if (data.innovation?.candidates?.length) {
      const overview = panel('待验证研究方向');
      for (const item of data.innovation.candidates) overview.append(node('div', `${item.title} · ${item.status}`, 'landscape-overview-row'));
      const jump = node('button', '查看创新机会', 'landscape-jump'); jump.type = 'button'; jump.addEventListener('click', () => selectTab('innovation')); overview.append(jump);
    }
    if (Array.isArray(data.paperCards)) {
      const section = panel('论文知识卡片', 'papers');
      section.append(node('p', `已提取 ${ready} / ${data.paperCards.length} 篇 · 摘要证据`));
      if (ready < data.paperCards.length) section.append(node('p', '未完成的卡片可重新生成研讨以补齐，已完成的卡片会复用。'));
      if (data.cardError) section.append(node('p', data.cardError));
      const fields = {problem: '研究问题', method: '技术方法', contribution: '创新贡献', datasets: '数据集', metrics: '评价指标', results: '实验发现', limitations: '研究局限', assumptions: '适用条件'};
      const states = {missing_abstract: '缺少摘要', failed: '提取失败', model_unavailable: '模型未配置', pending: '待提取'};
      const filter = node('input', '', 'landscape-paper-search'); filter.placeholder = '搜索论文标题'; filter.setAttribute('aria-label', '搜索论文知识卡片');
      const cardsList = node('div', '', 'landscape-paper-list'); section.append(filter, cardsList);
      for (const card of data.paperCards) {
        const paper = paperMap.get(card.paperId);
        if (!paper) continue;
        const details = node('details', '', 'landscape-paper');
        details.dataset.title = paper.title.toLocaleLowerCase();
        details.append(node('summary', `${paper.year} · ${paper.title} · ${card.status === 'ready' ? '已提取' : states[card.status] || '未完成'}`));
        if (card.status === 'ready') {
          for (const [key, label] of Object.entries(fields)) {
            const facts = card.facts?.[key] || [];
            if (!facts.length) continue;
            details.append(node('strong', label));
            for (const fact of facts) {
              details.append(node('p', fact.text), node('small', `原文摘要：${fact.quote}`));
            }
          }
          details.append(link('查看摘要来源', card.sourceUrl));
        }
        cardsList.append(details);
      }
      filter.addEventListener('input', () => { const query = filter.value.trim().toLocaleLowerCase(); for (const item of cardsList.children) item.hidden = !item.dataset.title.includes(query); });
    }
    const trends = panel('近五年论文趋势', 'trends');
    trends.append(node('p', data.trendBasis));
    const bars = node('div', '', 'landscape-bars');
    const maximum = Math.max(1, ...(data.trend || []).map(item => item.count));
    for (const item of data.trend || []) {
      const row = node('div', '', 'landscape-bar');
      row.append(node('span', String(item.year)));
      const bar = node('i'); bar.style.width = `${Math.max(1, item.count / maximum * 100)}%`;
      row.append(bar, node('strong', String(item.count))); bars.append(row);
    }
    trends.append(bars);
    if (data.researchTrends) renderResearchTrends(data.researchTrends, paperMap, data, recordStatus);
    else {
    const venues = panel('近两年样本的会议与期刊来源', 'trends');
    const venueList = node('div', '', 'landscape-venue-list');
    if (!data.venues.length) venueList.append(node('p', '当前样本的来源信息不足。'));
    for (const item of data.venues) {
      const row = node('div', '', 'landscape-venue');
      row.append(node('strong', `${item.name}（${item.type}）· ${item.count} 篇`), paperLinks(item.paperIds.slice(0, 4), paperMap));
      venueList.append(row);
    }
    venues.append(venueList);
    }
    renderLineage(panel('领域技术创新演进树', 'graph'), data, paperMap, recordStatus);
    const ontology = panel('探索论文与研究概念的关系', 'graph');
    if (data.graphStatus && data.ontology?.entities) {
      researchGraph(ontology, data, paperMap);
    } else {
    ontology.append(node('p', '本体包含研究方向、主题、论文、发表来源与年份。下图展示“方向 → 主题 → 论文”子图；点击主题切换，点击论文打开来源。'));
    const picker = node('div', '', 'landscape-theme-picker');
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.classList.add('landscape-graph');
    for (const theme of data.themes || []) {
      const button = node('button', `${theme.name}（${theme.count}）`);
      button.type = 'button'; button.setAttribute('aria-pressed', 'false');
      button.addEventListener('click', () => {
        picker.querySelectorAll('button').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
        graph(svg, data.topic, theme.name, theme.paperIds.map(id => paperMap.get(id)).filter(Boolean));
      });
      picker.append(button);
    }
    ontology.append(picker, svg);
    if (picker.firstChild) picker.firstChild.click();
    else ontology.append(node('p', '当前来源未提供足够的主题元数据。'));
    }
    const opportunities = panel('值得进一步验证的方向', 'innovation');
    if (data.innovation) renderInnovation(opportunities, data.innovation, paperMap);
    else {
    for (const item of data.opportunities || []) {
      const card = node('article', '', 'landscape-opportunity');
      card.append(node('h3', item.title), node('strong', item.status), node('p', item.basis),
                  node('p', item.nextStep), paperLinks(item.paperIds, paperMap));
      opportunities.append(card);
    }
    if (!data.opportunities?.length) opportunities.append(node('p', recordStatus === 'running' ? '创新机会将在前序分析之后生成。' : '当前样本不足以形成有依据的候选方向。'));
    }
    const sources = panel(`本次纳入的 ${papers.length} 篇论文`, 'papers');
    const list = node('div', '', 'landscape-paper-list');
    const search = node('input', '', 'landscape-paper-search'); search.placeholder = '搜索标题、年份或发表来源'; search.setAttribute('aria-label', '搜索纳入论文'); sources.append(search);
    for (const paper of papers) {
      const row = node('div', '', 'landscape-paper');
      row.dataset.search = `${paper.title} ${paper.year} ${paper.venue}`.toLocaleLowerCase();
      row.append(link(paper.title, paper.sourceUrl), node('small', `${paper.year} · ${paper.venue} · ${paper.topics.join(' / ') || '主题未标注'}${paper.sources?.length ? ' · ' + paper.sources.join(' / ') : ''}`));
      list.append(row);
    }
    sources.append(list);
    search.addEventListener('input', () => { const term = search.value.trim().toLocaleLowerCase(); for (const item of list.children) item.hidden = !item.dataset.search.includes(term); });
    const analysisNote = data.innovation ? '创新候选依据知识卡片生成，外部相近工作核查及证据覆盖情况见每项结果。' : data.synthesisStatus === 'abstract_based' ? '领域观察与候选方向依据代表论文摘要综合，仍需全文复核。' : '当前候选方向仅依据主题计数生成。';
    reportGroups.overview.append(node('p', `${data.methodNote || ''} ${analysisNote}`, 'landscape-method'));
    selectTab(reportGroups[activeTab] ? activeTab : 'overview');
  }
  function renderProgress(row) {
    const data = row.result || {}, cards = data.paperCards || [];
    const ready = cards.filter(card => card.status === 'ready').length;
    const processed = cards.filter(card => card.status !== 'pending').length;
    const running = row.status === 'running';
    const complete = [Boolean(data.papers?.length), Boolean(cards.length && processed === cards.length),
                      Boolean(data.graphStatus), Boolean(data.researchTrends), Boolean(data.innovation && data.innovation.status !== 'checking'),
                      row.status === 'finished' && Boolean(data.papers?.length)];
    const partial = [false, complete[1] && ready < cards.length, complete[2] && data.graphStatus === 'metadata_only',
                     complete[3] && !data.researchTrends.coverage?.some(item => item.analyzed),
                     complete[4] && data.innovation.status !== 'completed', Boolean(data.cardError)];
    const labels = ['文献检索', '知识卡片', '知识图谱', '研究趋势', '创新机会', '研讨报告'];
    let current = complete.findIndex(value => !value);
    if (data.innovationProgress) current = 4;
    else if (data.trendProgress) current = 3;
    else if (data.graphProgress) current = 2;
    else if (data.lineageProgress) current = 2;
    progress.replaceChildren(); progress.hidden = false;
    for (let index = 0; index < labels.length; index++) {
      const state = running && index === current ? 'running' : complete[index] ? (partial[index] ? 'partial' : 'done') : 'pending';
      const item = node('li', '', `landscape-step-${state}`);
      const count = index === 1 && cards.length ? ` · ${processed}/${cards.length}` : index === 4 && data.innovationProgress?.total ? ` · ${data.innovationProgress.done}/${data.innovationProgress.total}` : '';
      item.append(node('span', state === 'done' ? '✓' : String(index + 1)), node('strong', labels[index]), node('small', `${{done: '已完成', partial: '部分完成', running: '进行中', pending: '待处理'}[state]}${count}`));
      progress.append(item);
    }
  }
  async function loadRecord() {
    if (!currentId || !spaceId) return;
    clearTimeout(timer);
    const recordId = currentId, requestedSpace = spaceId;
    const isCurrent = () => recordId === currentId && requestedSpace === spaceId && location.hash === '#landscape';
    try {
      const row = await request('/api/field-landscape?' + new URLSearchParams({spaceId: requestedSpace, id: recordId}));
      if (!isCurrent() || row.id !== recordId) return;
      renderProgress(row);
      currentRunning = row.status === 'running';
      if (row.status === 'running') {
        const cards = row.result?.paperCards;
        const processed = cards?.filter(card => card.status !== 'pending').length;
        status.textContent = Array.isArray(cards)
          ? row.result?.innovationProgress ? (row.result.innovationProgress.total ? `正在核查创新假设与相近文献 · ${row.result.innovationProgress.done} / ${row.result.innovationProgress.total} 项` : '正在识别研究缺口与创新机会…') : row.result?.trendProgress ? '正在分析领域趋势与研究脉络…' : row.result?.graphProgress ? `正在构建领域知识图谱 · ${row.result.graphProgress.done} / ${row.result.graphProgress.total} 篇已处理…` : processed === cards.length ? '知识卡片处理结束，正在综合领域观察…' : `正在提取论文知识卡片 · ${processed} / ${cards.length} 篇已处理…`
          : searchStatus(row.result?.searchProgress);
        if (row.result?.coreProgress) status.textContent = `正在核对核心论文正文 · ${row.result.coreProgress.done} / ${row.result.coreProgress.total} 篇`;
        if (row.result?.lineageProgress) status.textContent = `正在归类论文创新方法与基线 · ${row.result.lineageProgress.done} / ${row.result.lineageProgress.total} 篇`;
        if (row.result?.abstractProgress) status.textContent = `正在跨数据库补充摘要 · ${row.result.abstractProgress.source || ''} · 已补齐 ${row.result.abstractProgress.recovered || 0} / ${row.result.abstractProgress.target || row.result.abstractProgress.total || 0} 篇`;
        timer = setTimeout(loadRecord, 2500);
      } else if (row.status === 'finished') {
        status.textContent = `${row.error ? '部分完成' : '已完成'} · 检索时间 ${new Date(row.result.retrievedAt).toLocaleString('zh-CN')}`;
        refreshRecords().catch(() => {});
      } else { status.textContent = row.error || '研讨失败，请重试。'; refreshRecords().catch(() => {}); }
      if (!isCurrent()) return;
      if (row.result?.papers?.length) {
        const data = row.result;
        const signature = [recordId, row.status, data.paperCards?.filter(card => card.status !== 'pending').length, data.graphStatus,
                           !!data.lineage, data.lineage?.modelClassified, !!data.researchTrends, !!data.overview, data.innovation?.candidates?.length, data.innovation?.status].join('|');
        if (signature !== renderedSignature) { renderedSignature = signature; render(data, row.status); }
      } else if (!currentRunning) {
        result.replaceChildren(); renderedSignature = '';
        if (row.result?.screening) {
          const diagnostic = row.result.screening;
          const section = node('section', '', 'landscape-panel');
          section.append(node('h2', '检索范围与筛选结果'), node('p', `${diagnostic.scope} · ${diagnostic.accepted}/${diagnostic.candidates} 篇通过筛选，未启动领域研讨。`));
          for (const paper of row.result.retrievedPapers || []) {
            const entry = node('div', '', 'landscape-paper');
            entry.append(link(`${paper.year} · ${paper.title}`, paper.sourceUrl), node('small', paper.relevance?.reason || '通过范围筛选'));
            section.append(entry);
          }
          section.append(searchDetails(diagnostic)); result.append(section);
        }
      }
    } catch (error) {
      if (!isCurrent()) return;
      status.textContent = error.message;
      if (currentRunning) timer = setTimeout(loadRecord, 5000);
    }
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submitting) return;
    submitting = true; form.querySelector('button').disabled = true;
    resetResult();
    status.textContent = '正在启动领域研讨…';
    try {
      await refreshSpace();
      const started = await request('/api/field-landscape', {spaceId, topic: topic.value.trim()});
      currentId = started.id;
      await refreshRecords();
      await loadRecord();
    } catch (error) { status.textContent = error.message; }
    finally { submitting = false; form.querySelector('button').disabled = !spaceId; }
  });
  records.addEventListener('change', () => { resetResult(); currentId = records.value; status.textContent = ''; if (currentId) loadRecord(); });
  async function show() {
    if (location.hash !== '#landscape') { clearTimeout(timer); return; }
    try { await refreshSpace(); await refreshRecords(); if (currentId) await loadRecord(); else status.textContent = ''; }
    catch (error) { status.textContent = error.message; }
  }
  window.addEventListener('hashchange', show);
  window.ZhizhiAuth?.ready.then(show);
})();
