window.renderPaperReaders = function (list, report, apiUrl) {
  const el = (tag, text, cls) => { const n = document.createElement(tag); if (text) n.textContent = text; if (cls) n.className = cls; return n; };
  const titles = ['研究问题', '方法路线', '创新点与思路来源', '实验结果与结论', '局限与研究启发'];
  const safeLink = (url, label) => {
    const a = el('a', label);
    if (/^\/api\/(parsed|uploads)\//.test(url || '')) a.href = apiUrl(url);
    a.target = '_blank'; a.rel = 'noopener'; return a;
  };
  const translationCache = new Map();
  async function translatePanel(panel) {
    const targets = [...panel.querySelectorAll('[data-translate-source]')];
    const missing = [...new Set(targets.map(n => n.dataset.translateSource).filter(t => t && !translationCache.has(t)))];
    for (let i = 0; i < missing.length; i += 6) {
      const chunk = missing.slice(i, i + 6);
      try {
        const response = await fetch(apiUrl('/api/translate-texts'), {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({texts: chunk})});
        if (!response.ok) throw new Error((await response.json()).error || '翻译失败');
        const result = await response.json();
        chunk.forEach((source, index) => {
          const translation = result.translations?.[index];
          translationCache.set(source, typeof translation === 'string' && translation.trim()
            && !/z\s*z\s*t\s*e\s*r\s*m/i.test(translation)
            ? translation : '暂未生成可读的中文译文，请查看上方原文。');
        });
      } catch (error) {
        chunk.forEach(source => translationCache.set(source, '译文暂不可用：' + error.message));
      }
    }
    targets.forEach(node => { node.textContent = translationCache.get(node.dataset.translateSource) || ''; });
  }
  function mediaView(m, pdfUrl) {
    const box = el('figure', '', 'reader-media');
    const imageUrl = m.verification?.status === 'verified_crop' ? m.url : (m.originalUrl || m.url);
    if (imageUrl && /^\/api\/parsed\//.test(imageUrl)) {
      const link = safeLink(m.originalUrl || imageUrl, ''); const img = el('img'); img.src = apiUrl(imageUrl); img.alt = m.caption || '论文图表'; img.loading = 'lazy'; link.append(img); box.append(link);
    }
    if (m.type === 'table' && !imageUrl && m.text && !/^\s*<table[\s>]/i.test(m.text)) {
      const scroll = el('div', '', 'reader-table-scroll');
      const lines = m.text.trim().split('\n').filter(x => x.trim().startsWith('|'));
      if (lines.length > 1) {
        const table = el('table');
        lines.filter(x => !/^\s*\|[\s:|\-]+\|?\s*$/.test(x)).forEach((line, i) => {
          const tr = el('tr'); line.replace(/^\s*\||\|\s*$/g, '').split('|').forEach(value => tr.append(el(i === 0 ? 'th' : 'td', value.trim()))); table.append(tr);
        }); scroll.append(table);
      } else scroll.append(el('pre', m.text));
      box.append(scroll);
    }
    if (m.type === 'table' && !imageUrl && /^\s*<table[\s>]/i.test(m.text || '')) {
      const note = el('p', '表格图片暂不可用，请查看 PDF 原页。');
      if (pdfUrl) note.append(' ', safeLink(`${pdfUrl}#page=${m.page}`, '打开原文'));
      box.append(note);
    }
    const caption = el('figcaption'); caption.append(el('span', `PDF 第 ${m.page} 页`));
    if (m.caption && !m.groupId) {
      const reviewed = m.captionReview?.status !== 'needs_review' && m.captionZh;
      caption.append(el('span', reviewed ? m.captionZh : m.caption, reviewed ? 'reader-translation' : 'reader-original-caption'));
    }
    if (!m.caption && !m.groupId) caption.append(el('span', m.type === 'table' ? '表格说明未识别，请查看原文' : '图片说明未识别，请查看原文'));
    box.append(caption); return box;
  }
  function appendMedia(panel, media, pdfUrl) {
    const done = new Set();
    for (const item of media || []) {
      if (!item.groupId) { panel.append(mediaView(item, pdfUrl)); continue; }
      if (done.has(item.groupId)) continue;
      done.add(item.groupId);
      const members = media.filter(m => m.groupId === item.groupId).sort((a, b) => (a.groupOrder || 0) - (b.groupOrder || 0));
      const group = el('section', '', 'reader-table-group');
      const reviewed = item.captionReview?.status !== 'needs_review' && item.captionZh;
      const heading = el('div', reviewed ? item.captionZh : (item.groupCaption || '表题未识别'), 'reader-group-caption');
      group.append(heading);
      const grid = el('div', '', 'reader-table-group-grid');
      members.forEach(m => { const cell = el('div', '', 'reader-table-group-cell');
        if (m.subCaption) {
          const sub = el('div', m.subCaptionReview?.status !== 'needs_review' && m.subCaptionZh ? m.subCaptionZh : m.subCaption, 'reader-subcaption');
          cell.append(sub);
        }
        cell.append(mediaView(m, pdfUrl)); grid.append(cell); });
      group.append(grid); panel.append(group);
    }
  }
  function renderGuidedPoints(panel, section, pdfUrl) {
    const layout = el('div', '', 'reader-guided-layout');
    const notes = el('div', '', 'reader-guided-notes');
    const detail = el('aside', '', 'reader-guided-source');
    detail.setAttribute('aria-label', '引用原文');
    detail.hidden = true;
    layout.append(notes, detail);
    panel.append(layout);
    let activeButton = null;

    function showSource(ref, button) {
      activeButton?.setAttribute('aria-expanded', 'false');
      activeButton = button;
      button.setAttribute('aria-expanded', 'true');
      const title = el('h4', `PDF 第 ${ref.page} 页 · ${ref.type === 'table' ? '表格' : ref.type === 'image' ? '插图' : '原文片段'}`);
      title.tabIndex = -1;
      const close = el('button', '收起原文', 'reader-source-close');
      close.type = 'button';
      close.onclick = () => {
        detail.hidden = true;
        button.setAttribute('aria-expanded', 'false');
        button.focus();
      };
      const header = el('header');
      header.append(title, close);
      detail.replaceChildren(header);
      if (ref.type === 'text') {
        const passage = el('blockquote', '', 'reader-guided-excerpt');
        if (ref.quote) passage.append(ref.before || '', el('mark', ref.quote), ref.after || '');
        else passage.textContent = ref.excerpt || '';
        detail.append(passage);
      } else {
        const list = section.media || [];
        const item = list.find(m => m.id === ref.id);
        if (item) appendMedia(detail, item.groupId ? list.filter(m => m.groupId === item.groupId) : [item], pdfUrl);
      }
      if (pdfUrl) detail.append(safeLink(`${pdfUrl}#page=${ref.page}`, '打开 PDF 原页'));
      detail.hidden = false;
      title.focus({ preventScroll: true });
      detail.scrollIntoView({ block: 'nearest' });
    }

    for (const point of section.guidedPoints) {
      const card = el('article', '', 'reader-guided-point');
      card.append(el('h4', point.heading), el('p', point.observation, 'reader-prose'));
      const refs = el('div', '', 'reader-guided-refs');
      (point.references || []).forEach((ref, index) => {
        const type = {table: '表格', image: '插图', text: ref.quote ? '原句' : '原文片段'}[ref.type];
        const button = el('button', `第 ${ref.page} 页 · ${type}`);
        button.type = 'button';
        button.setAttribute('aria-expanded', 'false');
        button.setAttribute('aria-label', `查看证据 ${index + 1}，第 ${ref.page} 页${type}`);
        button.onclick = () => showSource(ref, button);
        refs.append(button);
      });
      card.append(refs, el('p', point.interpretation, 'reader-prose'));
      if (point.nextCheck) {
        const next = el('p', '', 'reader-guided-next');
        next.append(el('strong', '接下来核对'), document.createTextNode(' ' + point.nextCheck));
        card.append(next);
      }
      notes.append(card);
    }
  }

  for (const paper of report.documents || []) {
    const data = paper.organizedAnalysis;
    const shell = el('article', '', 'paper-reader');
    const head = el('header', '', 'reader-head'); const name = el('div'); name.append(el('small', '论文分析'), el('h2', paper.title)); head.append(name, el('span', data ? `论文整理 Agent · ${data.model}` : '等待整理', 'reader-model')); shell.append(head);
    const layout = el('div', '', 'reader-layout'); const nav = el('nav', '', 'reader-directory'); nav.setAttribute('aria-label', '论文分析目录'); const main = el('div', '', 'reader-content'); layout.append(nav, main); shell.append(layout);
    const sections = data?.sections || titles.map((title, i) => ({title, id: String(i), text: paper.organizerError ? `整理失败：${paper.organizerError}` : '这份分析尚未由论文整理 Agent 整理，请点击“开始分析”。'}));
    sections.forEach((section, index) => {
      const b = el('button', `${String(index + 1).padStart(2, '0')}　${section.title}`); b.type = 'button';
      const panel = el('section'); panel.hidden = index !== 0; panel.append(el('h3', section.title));
      const guided = Array.isArray(section.guidedPoints) && section.guidedPoints.length > 0;
      if (!guided && data?.guidedStatus === 'unavailable' && ['problem', 'experiment'].includes(section.id)) {
        panel.append(el('p', '逐条引用的重点解读未生成。下方仍可查看基础分析和可用原文，重新分析可重试。', 'reader-coverage'));
      }
      if (guided && data.evidenceTruncated) panel.append(el('p', '这次解读基于已选取的原文片段，涉及全文的判断请结合 PDF 核对。', 'reader-coverage'));
      panel.append(el('p', section.text, 'reader-prose'));
      if (guided) renderGuidedPoints(panel, section, paper.localPdfUrl);
      const referenced = new Set(guided ? section.guidedPoints.flatMap(p => p.references.map(r => r.id)) : []);
      const referencedGroups = new Set((section.media || []).filter(m => referenced.has(m.id) && m.groupId).map(m => m.groupId));
      appendMedia(panel, (section.media || []).filter(m => !referenced.has(m.id) && !referencedGroups.has(m.groupId)), paper.localPdfUrl);
      const textEvidence = (section.evidence || []).filter(e => e.type !== 'table' && e.type !== 'image' && !referenced.has(e.id));
      if (textEvidence.length) {
        const details = el('details'); details.append(el('summary', `原文证据（${textEvidence.length}）`));
        textEvidence.forEach(e => { const block = el('div', '', 'reader-evidence'); const original = e.text || e.caption; block.append(el('strong', `PDF 第 ${e.page} 页`), el('p', original)); if (original) { const chinese = el('p', '中文翻译中…', 'reader-translation'); chinese.dataset.translateSource = original; block.append(chinese); } if (paper.localPdfUrl) block.append(safeLink(`${paper.localPdfUrl}#page=${e.page}`, '打开原文')); details.append(block); }); panel.append(details);
      }
      b.setAttribute('aria-pressed', String(index === 0)); b.onclick = () => { [...main.children].forEach(x => x.hidden = x !== panel); [...nav.children].forEach(x => x.setAttribute('aria-pressed', String(x === b))); translatePanel(panel); }; nav.append(b); main.append(panel); if (index === 0) translatePanel(panel);
    });
    if (data?.unassignedMediaIds?.length) {
      const pending = el('details', '', 'reader-pending'); pending.append(el('summary', `待确认图表（${data.unassignedMediaIds.length}）`)); appendMedia(pending, data.media.filter(m => data.unassignedMediaIds.includes(m.id)), paper.localPdfUrl); pending.addEventListener('toggle', () => { if (pending.open) translatePanel(pending); }); shell.append(pending);
    }
    if (data?.url) { const foot = el('footer'); foot.append(safeLink(data.url, '下载整理结果 JSON')); if (data.evidenceTruncated) foot.append(el('span', '长文按页截取部分内容，结论请结合原文核对。')); shell.append(foot); }
    list.append(shell);
  }
};
