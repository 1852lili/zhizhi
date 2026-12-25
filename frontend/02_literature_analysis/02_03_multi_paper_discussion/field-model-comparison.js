(() => {
  'use strict';

  const SVG = 'http://www.w3.org/2000/svg';
  const edgeLabels = { flow: '数据流', branch: '分支', fusion: '融合', skip: '跳连' };

  function render(section, entry, { element, renderReferences, display, apiBase, start }) {
    const observers = [];
    const comparison = entry.result.modelComparison || {};
    const heading = element('h3', '3.4 模型结构对照');
    heading.id = 'field-model-heading';
    section.replaceChildren(heading);
    section.append(element('p', '从左到右读模型。每列可以包含多个模块，实际数据流看各篇图中的箭头。「—」表示该阶段待核对。', 'field-note'));
    if (comparison.status === 'running') {
      const notice = element('p', '正在逐篇提取并复核模型结构…', 'field-note');
      notice.setAttribute('role', 'status');
      section.append(notice);
    } else if (entry.status !== 'running' && comparison.status !== 'ready') {
      const notice = element('p', {
        partial: '已保留可核实的部分结构。', unavailable: '本轮暂未取得能复核的结构。',
        interrupted: '结构对照生成中断，可以重新生成。',
      }[comparison.status] || '', 'field-note');
      notice.setAttribute('role', 'status');
      if (notice.textContent) section.append(notice);
      const button = element('button', comparison.status ? '重新生成模型对照' : '生成模型结构对照', 'secondary-button');
      button.type = 'button';
      button.addEventListener('click', async () => {
        button.disabled = true;
        notice.textContent = '正在提交…';
        if (!notice.isConnected) button.after(notice);
        try {
          await start();
        } catch (error) {
          notice.textContent = error.message;
          button.disabled = false;
        }
      });
      section.append(button);
    } else if (entry.status === 'running') {
      section.append(element('p', '本轮研讨保存后，可生成模型结构对照。', 'field-note'));
    }
    if (!comparison.papers?.length) return () => {};

    const scroll = element('div', '', 'field-model-scroll');
    scroll.tabIndex = 0;
    scroll.setAttribute('aria-label', '按功能阶段横向查看各篇论文的模型图');
    const sheet = element('div', '', 'field-model-sheet');
    sheet.style.setProperty('--model-stages', comparison.stages.length);
    const guide = element('ol', '', 'field-model-stages');
    guide.setAttribute('aria-label', '模型流程及每列含义');
    for (const [index, stage] of comparison.stages.entries()) {
      const column = element('li', '', 'field-model-stage-key');
      column.dataset.stage = stage.id;
      column.append(element('small', String(index + 1).padStart(2, '0'), 'field-model-stage-number'),
        element('strong', stage.label, 'field-model-stage-name'));
      if (stage.description) column.append(element('p', stage.description, 'field-model-stage-description'));
      guide.append(column);
    }
    sheet.append(guide);

    for (const [index, paper] of comparison.papers.entries()) {
      const lane = element('article', '', 'field-model-lane');
      lane.append(element('h4', paper.title));
      const sources = new Map(paper.citations.map(item => [item.number, item]));
      const detail = element('div', '', 'field-model-detail');
      detail.setAttribute('aria-live', 'polite');
      const notes = element('div', '', 'field-model-notes');
      const actions = [];
      const lines = [];
      const select = (label, refs, selected) => {
        for (const button of actions) button.setAttribute('aria-pressed', String(button === selected));
        for (const line of lines) line.path.classList.toggle('is-selected', line.button === selected);
        for (const item of sheet.querySelectorAll('[data-stage]')) {
          item.classList.toggle('is-aligned', Boolean(selected?.dataset.stage)
            && item.dataset.stage === selected.dataset.stage);
        }
        const originals = renderReferences(refs, sources, display);
        originals.open = true;
        detail.replaceChildren(element('strong', label), originals);
      };
      const action = (label, evidence, className) => {
        const button = element('button', label, className);
        button.type = 'button';
        button.setAttribute('aria-pressed', 'false');
        button.addEventListener('click', () => select(label, evidence, button));
        actions.push(button);
        return button;
      };
      if (paper.baseline) {
        notes.append(action(`基线 · ${paper.baseline.text}`, paper.baseline.refs, 'field-model-note'));
      } else if (paper.nodes.length) {
        notes.append(element('p', '作者采用的结构基线待确认', 'field-note'));
      }
      for (const change of paper.changes) {
        const button = action(`${comparison.changeLabels[change.kind]} · ${change.text}`, change.refs, 'field-model-note');
        const node = paper.nodes.find(item => item.id === change.nodeId);
        if (node) button.dataset.stage = node.stage;
        notes.append(button);
      }
      if (notes.childElementCount) lane.append(notes);

      if (paper.nodes.length) {
        const board = element('div', '', 'field-model-graph');
        const svg = document.createElementNS(SVG, 'svg');
        svg.setAttribute('aria-hidden', 'true');
        const markerId = `model-flow-${index}`;
        const defs = document.createElementNS(SVG, 'defs');
        const arrow = document.createElementNS(SVG, 'marker');
        for (const [key, value] of Object.entries({
          id: markerId, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 5, markerHeight: 5, orient: 'auto',
        })) arrow.setAttribute(key, value);
        const tip = document.createElementNS(SVG, 'path');
        tip.setAttribute('d', 'M0 0 L10 5 L0 10 Z');
        arrow.append(tip);
        defs.append(arrow);
        svg.append(defs);
        board.append(svg);
        const nodeButtons = new Map();
        for (const stage of comparison.stages) {
          const cell = element('div', '', 'field-model-stage');
          for (const node of paper.nodes.filter(item => item.stage === stage.id)) {
            const button = action(node.label, node.refs, 'field-model-node');
            button.dataset.stage = node.stage;
            const changes = paper.changes.filter(change => change.nodeId === node.id);
            for (const change of changes) button.append(element('small', comparison.changeLabels[change.kind]));
            if (changes.length) button.classList.add('is-changed');
            nodeButtons.set(node.id, button);
            cell.append(button);
          }
          if (!cell.childElementCount) cell.append(element('span', '—', 'field-model-empty-stage'));
          board.append(cell);
        }
        const routes = element('details', '', 'field-model-edges');
        routes.append(element('summary', `查看连线依据（${paper.edges.length}）`));
        for (const edge of paper.edges) {
          const source = paper.nodes.find(node => node.id === edge.from);
          const target = paper.nodes.find(node => node.id === edge.to);
          const button = action(`${edgeLabels[edge.kind]} · ${source.label} → ${target.label}`, edge.refs, 'field-model-note');
          routes.append(button);
          const path = document.createElementNS(SVG, 'path');
          path.dataset.kind = edge.kind;
          path.setAttribute('marker-end', `url(#${markerId})`);
          path.addEventListener('click', () => select(button.textContent, edge.refs, button));
          svg.append(path);
          lines.push({ path, button, from: nodeButtons.get(edge.from), to: nodeButtons.get(edge.to) });
        }
        const draw = () => {
          const bounds = board.getBoundingClientRect();
          for (const { path, from, to } of lines) {
            const a = from.getBoundingClientRect(), b = to.getBoundingClientRect();
            const x1 = a.right - bounds.left, x2 = b.left - bounds.left;
            const y1 = a.top + a.height / 2 - bounds.top, y2 = b.top + b.height / 2 - bounds.top;
            if (b.left > a.right) {
              const middle = (x1 + x2) / 2;
              path.setAttribute('d', `M${x1},${y1} C${middle},${y1} ${middle},${y2} ${x2},${y2}`);
            } else {
              const end = b.right - bounds.left;
              const side = Math.max(x1, end) + 9;
              path.setAttribute('d', `M${x1},${y1} C${side},${y1} ${side},${y2} ${end},${y2}`);
            }
          }
        };
        const observer = new ResizeObserver(draw);
        observer.observe(board);
        for (const node of nodeButtons.values()) observer.observe(node);
        observers.push(observer);
        lane.append(board);
        if (lines.length) lane.append(routes);
        else lane.append(element('p', '模块可核对，模块之间的连接待确认。', 'field-note'));
      } else {
        lane.append(element('p', '当前材料不足以绘制可核对的模型结构。', 'field-note'));
      }
      if (paper.figures.length) {
        const figures = element('details', '', 'field-model-originals');
        figures.append(element('summary', `查看论文原始结构图（${paper.figures.length}）`));
        for (const id of paper.figures) {
          const source = sources.get(id);
          const figure = element('figure');
          const link = element('a');
          link.href = apiBase + source.imageUrl;
          link.target = '_blank';
          link.rel = 'noopener';
          const image = element('img');
          image.src = apiBase + source.imageUrl;
          image.alt = source.text;
          image.loading = 'lazy';
          link.append(image);
          const page = element('a', `PDF 第 ${source.page} 页`);
          page.href = apiBase + source.url;
          page.target = '_blank';
          page.rel = 'noopener';
          figure.append(link, element('figcaption', source.text), page);
          figures.append(figure);
        }
        lane.append(figures);
      }
      lane.append(detail);
      sheet.append(lane);
    }
    scroll.append(sheet);
    section.append(scroll);
    return () => observers.forEach(observer => observer.disconnect());
  }

  window.ZhizhiModelComparison = { render };
})();
