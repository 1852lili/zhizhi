(function (root) {
  'use strict';
  const text = value => String(value ?? '').replace(/[\r\n]+/g, ' ').replace(/[\\`*_{}\[\]<>|]/g, '\\$&');
  const url = value => typeof value === 'string' && /^https?:\/\//i.test(value)
    ? value.replace(/[\s()<>"\\]/g, character => character === '(' ? '%28' : character === ')' ? '%29' : encodeURIComponent(character)) : '';
  const linked = (label, target) => url(target) ? `[${text(label)}](${url(target)})` : text(label);
  const percent = value => value == null ? '—' : `${value}%`;
  const fields = {problem: '研究问题', method: '技术方法', contribution: '创新贡献', datasets: '数据集', metrics: '评价指标', results: '实验发现', limitations: '研究局限', assumptions: '适用条件'};
  const stances = {overlap: '可能高度重合', partial: '部分重合', different: '机制存在差异'};

  function markdown(data, recordStatus = 'finished') {
    const papers = data.papers || [];
    const paperMap = new Map(papers.map((paper, index) => [paper.id, {paper, ref: `P${String(index + 1).padStart(3, '0')}`} ]));
    const refs = ids => (ids || []).map(id => paperMap.get(id)).filter(Boolean).map(item => linked(item.ref, item.paper.sourceUrl)).join('、') || '—';
    const lines = [`# 知之 · ${text(data.topic || '领域研讨')}报告`, '',
      `- 研讨状态：${recordStatus === 'finished' && !data.cardError ? '已结束' : '部分结果'}`,
      `- 检索日期：${text(data.retrievedAt || '未记录')}`,
      `- 检索词：${text(data.searchedAs || data.topic)}`,
      `- 文献来源：${text(data.source || '未记录')}`,
      `- 时间范围：${text(data.window?.fromYear)}–${text(data.window?.toYear)}`,
      `- 纳入论文：${papers.length} 篇；近两年 ${data.recentCount ?? '—'} 篇`,
      `- 知识卡片：${(data.paperCards || []).filter(card => card.status === 'ready').length} 篇已提取`, ''];
    if (data.unavailableSources?.length) lines.push(`暂不可用的文献来源：${text(data.unavailableSources.join('、'))}`, '');
    if (data.screening) {
      lines.push(`研究范围：${text(data.screening.scope)}`, `候选 ${data.screening.candidates} 篇，通过 ${data.screening.accepted} 篇，纳入 ${papers.length} 篇。`, '', '实际检索记录：', '');
      for (const entry of data.screening.queries || []) lines.push(`- ${text(entry.source)} · ${text(entry.query)} · ${entry.status === 'unavailable' ? '暂不可用' : `返回 ${entry.retrieved ?? '—'} 篇，累计通过 ${entry.acceptedSoFar ?? '—'} 篇`}`);
      lines.push('');
    }
    if (data.layers) {
      lines.push('## 核心论文与正文证据', '', refs(data.layers.coreIds), '');
      for (const [id, source] of Object.entries(data.coreEvidence || {})) {
        for (const item of source.passages) lines.push(`- ${refs([id])} · ${linked('第 ' + item.page + ' 页', source.url + '#page=' + item.page)}　${text(item.text)}`);
      }
      lines.push('', '## 技术分支与共现路径', '');
      for (const branch of data.graphAnalysis?.branches || []) lines.push(`- ${text(branch.name)} · ${refs(branch.paperIds)}`);
      for (const path of data.graphAnalysis?.paths || []) lines.push(`- ${text(path.labels.join(' ↔ '))} · ${refs(path.paperIds)}`);
    }
    if (data.scopeWarning) lines.push(text(data.scopeWarning), '');
    if (data.lineage) {
      lines.push('## 领域技术创新演进树', '', `按创新侧重点归类 ${data.lineage.classified} / ${data.lineage.total} 篇`, '');
      for (const branch of data.lineage.branches) {
        lines.push(`### ${text(branch.name)}（${branch.papers.length} 篇）`, '');
        for (const row of branch.papers) {
          const paper = paperMap.get(row.paperId)?.paper;
          if (!paper) continue;
          lines.push(`- ${paper.year} · ${linked(paper.title, paper.sourceUrl)} · ${text(row.focus || '待确认')}`);
          for (const item of row.innovations || []) lines.push(`  - 创新：${text(item.text)} · 原文：${text(item.quote)}`);
          if (row.baseline) lines.push(`  - 基线：${text(row.baseline.name)} · ${text(row.baseline.evidence.quote)}`);
        }
        lines.push('');
      }
    }
    if (data.cardError) lines.push(text(data.cardError), '');
    lines.push('## 一、领域观察', '', text(data.overview || '本轮未生成综合观察。'), '', text(data.methodNote || ''), '');
    lines.push('## 二、近五年论文趋势', '', text(data.trendBasis || ''), '', '| 年份 | 篇数 |', '| --- | ---: |');
    for (const row of data.trend || []) lines.push(`| ${row.year} | ${row.count} |`);
    lines.push('');
    const trends = data.researchTrends;
    if (trends) {
      lines.push(text(trends.basis), '', '| 年份 | 样本文献 | 有效知识卡片 |', '| --- | ---: | ---: |');
      for (const row of trends.coverage || []) lines.push(`| ${row.year} | ${row.papers} | ${row.analyzed} |`);
      lines.push('');
      for (const [title, rows] of [['技术方法', trends.methods], ['研究问题', trends.problems]]) {
        lines.push(`### ${title}`, '', '| 实体 | 样本数 | 近两年占比 | 占比变化 | 状态 | 来源 |', '| --- | ---: | ---: | ---: | --- | --- |');
        for (const row of rows || []) lines.push(`| ${text(row.name)} | ${row.count} | ${percent(row.recentShare)} | ${row.shareChange == null ? '—' : `${row.shareChange} pp`} | ${text(row.state)} | ${refs(row.paperIds)} |`);
        if (!rows?.length) lines.push('| 暂无足够证据 | — | — | — | — | — |');
        lines.push('');
      }
      lines.push('### 近期热点', '');
      for (const item of trends.frontiers || []) lines.push(`- ${text(item.name)}：${text(item.state)}，近两年 ${item.recentCount} 篇，${refs(item.paperIds)}`);
      if (!trends.frontiers?.length) lines.push('当前样本不足以支持明确的近期新出现或上升方向。');
      lines.push('', '## 三、研究脉络与技术演进', '');
      for (const thread of trends.threads || []) {
        lines.push(`### ${text(thread.name)}`, '', text(thread.description), '', `依据：${text(thread.basis)}`, '');
        for (const entry of thread.milestones || []) lines.push(`- ${entry.year} · ${refs([entry.paperId])}：${text(entry.text)}`, `  - 原文：${text(entry.quote)}`);
        lines.push('');
      }
      if (!trends.threads?.length) lines.push('暂无足够跨年证据的研究脉络。', '');
      lines.push('## 四、近两年会议与期刊', '');
      for (const item of trends.recentPublications || []) {
        const publicationRefs = item.links?.map(entry => linked(paperMap.get(entry.paperId)?.ref || entry.paperId, entry.url)).join('、') || refs(item.paperIds);
        lines.push(`- ${text(item.name)}（${item.type === 'conference' ? '会议' : '期刊'}）：${item.count} 篇，${publicationRefs}`);
      }
      if (!trends.recentPublications?.length) lines.push('暂无明确分类的会议或期刊记录。');
      lines.push('', `预印本或分类未明确：${trends.recentUnclassifiedCount || 0} 篇。`, '');
    } else {
      lines.push('## 三、研究脉络与技术演进', '', '尚未生成。', '', '## 四、近两年发表来源', '');
      for (const item of data.venues || []) lines.push(`- ${text(item.name)}：${item.count} 篇，${refs(item.paperIds)}`);
      lines.push('');
    }
    lines.push('## 五、科研本体与知识图谱', '', `节点 ${data.graph?.nodes?.length || 0} 个，关系 ${data.graph?.edges?.length || 0} 条。`, '');
    const entities = (data.graph?.nodes || []).filter(item => item.id.startsWith('entity:') && item.paperIds?.length > 1)
      .sort((a, b) => b.paperIds.length - a.paperIds.length).slice(0, 25);
    for (const item of entities) lines.push(`- ${text(data.ontology?.entities?.[item.type] || item.type)} · ${text(item.label)}：${refs(item.paperIds)}`);
    if (!entities.length) lines.push('暂无跨论文共享实体。');
    lines.push('', '完整图谱节点、关系与证据见同一研讨的 JSON 数据导出。', '', '## 六、研究缺口与创新机会', '');
    const innovation = data.innovation;
    if (innovation) {
      lines.push(text(innovation.basis), '');
      const innovationFields = {gap: '研究缺口', hypothesis: '研究假设', mechanism: '技术方案', contribution: '潜在贡献', experiment: '验证实验', failureConditions: '否证条件'};
      for (const item of innovation.candidates || []) {
        lines.push(`### ${text(item.title)}`, '', `核查状态：${text(item.status)}`, '');
        for (const [field, label] of Object.entries(innovationFields)) if (item[field]) lines.push(`- **${label}**：${text(item[field])}`);
        lines.push('', '证据依据：', '');
        for (const entry of item.evidence || []) lines.push(`- ${refs([entry.paperId])}：${text(entry.text)}`, `  - 原文：${text(entry.quote)}`);
        lines.push('', `外部核查：${item.externalSearchCount || 0}/3 组检索，外部摘要 ${item.externalAbstractCount || 0} 篇。`, '');
        for (const comparison of item.comparisons || []) lines.push(`- ${linked(comparison.title, comparison.sourceUrl)}（${text(stances[comparison.stance] || comparison.stance)}）：${text(comparison.discussion)}`, `  - 原文：${text(comparison.quote)}`);
        for (const issue of item.unresolved || []) lines.push(`- 待核对：${text(issue)}`);
        lines.push('', '检索记录：', '');
        for (const query of item.searchLog || []) lines.push(`- ${text(query.query)}：${(query.sources || []).map(source => `${text(source.source)} ${text(source.status)} (${source.count})`).join('；')}`);
        lines.push('');
      }
      if (!innovation.candidates?.length) lines.push('尚未生成具备充分证据的候选。', '');
    } else {
      for (const item of data.opportunities || []) lines.push(`- ${text(item.title)}：${text(item.basis)}；${text(item.nextStep)}（${refs(item.paperIds)}）`);
      if (!data.opportunities?.length) lines.push('尚未生成创新候选。');
      lines.push('');
    }
    lines.push('## 七、纳入文献', '');
    for (const {paper, ref} of paperMap.values()) lines.push(`- [${ref}] ${linked(paper.title, paper.sourceUrl)}（${paper.year}，${text(paper.venue || '来源未标注')}）`);
    lines.push('', '## 附录：论文知识卡片', '');
    for (const card of data.paperCards || []) {
      const item = paperMap.get(card.paperId);
      if (!item) continue;
      lines.push(`### ${item.ref} · ${text(item.paper.title)}`, '', card.status === 'ready' ? '摘要分析完成' : `分析未完成（${text(card.status)}）`, '');
      if (card.status === 'ready') for (const [field, label] of Object.entries(fields)) {
        for (const entry of card.facts?.[field] || []) lines.push(`- ${label}：${text(entry.text)}`, `  - 原文：${text(entry.quote)}`);
      }
      lines.push('');
    }
    return lines.join('\n') + '\n';
  }

  function download(data, format, recordStatus) {
    const filename = String(data.topic || '领域研讨').replace(/[<>:"/\\|?*\x00-\x1f]/g, ' ').trim().slice(0, 80) || '领域研讨';
    const json = format === 'json';
    const payload = json ? JSON.stringify({recordStatus, result: data}, null, 2) : markdown(data, recordStatus);
    const file = new Blob([payload], {type: json ? 'application/json;charset=utf-8' : 'text/markdown;charset=utf-8'});
    const objectUrl = URL.createObjectURL(file);
    const anchor = document.createElement('a'); anchor.href = objectUrl; anchor.download = `${filename}-领域研讨.${json ? 'json' : 'md'}`;
    document.body.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  }
  const api = {markdown, download};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ZhizhiLandscapeExport = api;
})(typeof window !== 'undefined' ? window : globalThis);
