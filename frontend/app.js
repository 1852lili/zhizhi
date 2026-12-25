(() => {
  'use strict';

  const API_BASE = window.location.protocol === 'file:' ? 'http://127.0.0.1:8502' : '';
  const apiUrl = path => `${API_BASE}${path}`;
  const pages = new Set(['home', 'search', 'chat', 'analysis', 'overview', 'landscape', 'projects', 'library']);
  const workspacePages = { chat: '聊天', analysis: '论文分析', overview: '自选多篇研讨' };
  const views = [...document.querySelectorAll('.view')];
  const navLinks = [...document.querySelectorAll('[data-nav]')];
  const uploadInput = document.getElementById('pdf-upload');
  const uploadList = document.getElementById('upload-list');
  const analysisStart = document.getElementById('analysis-start');
  const analysisHint = document.getElementById('analysis-hint');
  const countSelect = document.getElementById('analysis-count');
  const searchState = document.getElementById('search-state');
  const files = new Map();
  let papers = [];
  let searchDataset = [];
  let currentResults = [];
  let visibleSearchResults = [], searchPage = 1;
  const SEARCH_PAGE_SIZE = 30;
  let savedPaperIds = new Set();
  let savedPaperRecords = new Map();
  let resultOrigin = 'idle';
  let searchedAs = '';
  let searchSource = '', searchScreening = null;
  let searchRequest;
  let searchJobId = '', recoveryController;
  const recoveryStatus = document.createElement('p');
  recoveryStatus.className = 'translation-status';
  recoveryStatus.setAttribute('role', 'status');
  recoveryStatus.hidden = true;
  document.getElementById('translation-status').before(recoveryStatus);
  const searchDetails = document.createElement('details');
  searchDetails.className = 'search-details';
  searchDetails.hidden = true;
  recoveryStatus.before(searchDetails);
  const completeOnly = document.createElement('input');
  completeOnly.type = 'checkbox';
  const completeLabel = document.createElement('label');
  completeLabel.append(completeOnly, ' 仅看已有完整摘要');
  document.querySelector('#search-form .filters').append(completeLabel);
  completeOnly.addEventListener('change', () => { searchPage = 1; renderSearch(); });
  const hasAbstract = p => Boolean(p.abstract?.trim()) && !/(?:…|\.\.\.|\[truncated\])\s*$|^暂无摘要/i.test(p.abstract);

  function updateSearchDetails() {
    const s = searchScreening;
    searchDetails.hidden = !s;
    if (!s) return;
    const line = (tag, value) => {
      const el = document.createElement(tag);
      el.textContent = value;
      return el;
    };
    const count = searchDataset.filter(hasAbstract).length;
    searchDetails.replaceChildren(line('summary', '检索详情 · 完整摘要 ' + count + ' / ' + searchDataset.length + ' 篇'),
      line('p', '原始输入：' + (s.originalQuery || '未记录') + ' · 去重候选 ' + (s.candidates ?? '—') + ' 篇'),
      line('p', '计划检索式：' + (s.plannedQueries || []).join(' ｜ ')),
      line('p', '各次请求的返回量可能重复，缺摘要数按补全前统计。'));
    const list = document.createElement('ol');
    for (const r of s.queries || []) {
      const result = r.status === 'unavailable'
        ? (r.httpStatus ? 'HTTP ' + r.httpStatus : r.reason || '请求失败')
        : '返回 ' + r.retrieved + ' 篇' + (r.missingAbstracts != null ? '，缺摘要 ' + r.missingAbstracts + ' 篇' : '');
      list.append(line('li', r.source + ' · ' + r.query + ' · ' + result));
    }
    searchDetails.append(list);
  }
  document.getElementById('search-form').querySelector('.filters').append(
    makeLink('科研通扩展检索 ↗', 'https://www.ablesci.com/so'));
  let sourceMode = 'upload';
  let displayLanguage = 'en';
  let translationGeneration = 0;
  const translations = new Map();
  const translationRequests = new Map();
  let currentReport = null;
  let reportHistory = [];
  let analysisBusy = false;
  let researchWorkspace = null;
  let materialBar = null;
  let workspaceState = null;
  let workspaceQueue = Promise.resolve();
  let parseStatus = null;
  let pdfJobPanel = null;
  let pdfJob = null;
  let pdfPoll = 0;
  let currentUser = null;
  let chatUserReadingHistory = false;
  const expandedMaterials = { chat: false, analysis: false };
  const storageKey = name => `${name}:${currentUser?.id || 'anonymous'}`;

  function restoreLastSearch() {
    try {
      const saved = JSON.parse(sessionStorage.getItem(storageKey('zhizhi-last-search-v2')) || 'null');
      if (!saved || !Array.isArray(saved.papers) || typeof saved.query !== 'string') return;
      resultOrigin = 'live';
      searchDataset = saved.papers;
      searchJobId = saved.jobId || '';
      searchSource = saved.source || '';
      searchedAs = saved.searchedAs || '';
      searchScreening = saved.screening || null;
      document.getElementById('search-query').value = saved.query;
      document.getElementById('search-year').value = saved.year || 'all';
      document.getElementById('search-access').value = saved.access || 'all';
    } catch (_) { /* optional session persistence */ }
  }

  function loadUserStorage() {
    try {
      for (const key of ['zhizhi-paper-ids', 'zhizhi-paper-records', 'zhizhi-research-history', 'zhizhi-analysis-count']) {
        if (currentUser.legacyOwner && localStorage.getItem(storageKey(key)) === null) {
          const legacy = localStorage.getItem(key);
          if (legacy !== null) localStorage.setItem(storageKey(key), legacy);
        }
      }
      const saved = JSON.parse(localStorage.getItem(storageKey('zhizhi-paper-ids')) || '[]');
      if (Array.isArray(saved)) savedPaperIds = new Set(saved.filter(id => typeof id === 'string'));
      const records = JSON.parse(localStorage.getItem(storageKey('zhizhi-paper-records')) || '[]');
      if (Array.isArray(records)) savedPaperRecords = new Map(records.filter(paper => paper && typeof paper.id === 'string').map(paper => [paper.id, paper]));
      const history = JSON.parse(localStorage.getItem(storageKey('zhizhi-research-history')) || '[]');
      if (Array.isArray(history)) reportHistory = history.filter(item => item && item.report && Array.isArray(item.report.documents)).slice(0, 8);
      const savedCount = localStorage.getItem(storageKey('zhizhi-analysis-count'));
      if (savedCount === '10' || savedCount === '20') countSelect.value = savedCount;
    } catch (_) { /* optional local collection */ }
  }

  function makeLink(label, href) {
    const link = document.createElement('a');
    link.textContent = label;
    try {
      const url = new URL(href, window.location.href);
      if (!['http:', 'https:'].includes(url.protocol)) throw new Error('invalid link');
      link.href = url.href;
    } catch (_) {
      return document.createTextNode(label);
    }
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
  }

  function firstAuthor(paper) {
    return paper.firstAuthor || paper.authors?.split(',')[0]?.trim() || '作者未注明';
  }

  function applyCardLanguage(card, paper, useLanguage) {
    const translated = useLanguage && displayLanguage === 'zh' ? translations.get(paper.id) : null;
    card.querySelector('h3').textContent = translated?.title || paper.title;
    card.querySelector('.paper-summary').textContent = translated?.summary || paper.summary || '暂无内容，请打开论文页面查看。';
    const fullAbstract = card.querySelector('.paper-full-abstract-text');
    if (fullAbstract) fullAbstract.textContent = translated?.abstract || paper.abstract || '暂无摘要，请打开论文页面查看。';
    const keywordSection = card.querySelector('.paper-keywords');
    const label = keywordSection.querySelector('.paper-field-label');
    keywordSection.replaceChildren(label);
    const keywords = (translated?.keywords || paper.keywords || []).slice(0, 6);
    if (keywords.length) {
      for (const keyword of keywords) {
        const tag = document.createElement('span');
        tag.className = 'paper-keyword';
        tag.textContent = keyword;
        keywordSection.append(tag);
      }
    } else {
      const missing = document.createElement('span');
      missing.className = 'paper-field-empty';
      missing.textContent = '来源未提供';
      keywordSection.append(missing);
    }
  }

  function makePaperCard(paper, useLanguage = false) {
    const card = document.createElement('article');
    card.className = 'paper-card';
    card.dataset.paperId = paper.id;
    const top = document.createElement('div');
    top.className = 'paper-card-top';
    const venueName = (paper.venue || '来源未注明').replace(new RegExp(`\\s+${paper.year}$`), '');
    const shortVenue = venueName.length > 44 ? `${venueName.slice(0, 44).trimEnd()}…` : venueName;
    top.textContent = `${paper.year} · ${shortVenue} · 第一作者 ${firstAuthor(paper)}`;
    if (shortVenue !== venueName) top.title = venueName;
    const title = document.createElement('h3');
    const isOnline = paper.topic === '在线检索';
    if (isOnline && paper.sources?.length) top.textContent += ' · 来源 ' + paper.sources.join('、');
    if (isOnline && !hasAbstract(paper) && paper.abstractIssue) top.textContent += ' · ' + paper.abstractIssue;
    const keywordSection = document.createElement('div');
    keywordSection.className = 'paper-keywords';
    const keywordLabel = document.createElement('span');
    keywordLabel.className = 'paper-field-label';
    keywordLabel.textContent = isOnline ? '主题词' : '精选标签';
    keywordSection.append(keywordLabel);
    const abstractSection = document.createElement('div');
    abstractSection.className = 'paper-abstract';
    const abstractLabel = document.createElement('span');
    abstractLabel.className = 'paper-field-label';
    abstractLabel.textContent = isOnline ? '摘要节选' : '内容概述';
    const summary = document.createElement('p');
    summary.className = 'paper-summary';
    abstractSection.append(abstractLabel, summary);
    const fullAbstractSection = document.createElement('div');
    fullAbstractSection.className = 'paper-abstract paper-full-abstract';
    const fullAbstractLabel = document.createElement('span');
    fullAbstractLabel.className = 'paper-field-label';
    fullAbstractLabel.textContent = '摘要';
    const fullAbstract = document.createElement('p');
    fullAbstract.className = 'paper-full-abstract-text';
    fullAbstractSection.append(fullAbstractLabel, fullAbstract);
    if (isOnline && paper.abstract) abstractSection.hidden = true;
    if (isOnline && !paper.abstract && paper.summary) fullAbstractSection.hidden = true;
    const actions = document.createElement('div');
    actions.className = 'paper-actions';
    const save = document.createElement('button');
    save.type = 'button';
    save.textContent = savedPaperIds.has(paper.id) ? '✓ 已加入文献集' : '+ 加入文献集';
    save.addEventListener('click', () => {
      if (savedPaperIds.has(paper.id)) {
        savedPaperIds.delete(paper.id);
        savedPaperRecords.delete(paper.id);
      } else {
        savedPaperIds.add(paper.id);
        savedPaperRecords.set(paper.id, paper);
      }
      try {
        localStorage.setItem(storageKey('zhizhi-paper-ids'), JSON.stringify([...savedPaperIds]));
        localStorage.setItem(storageKey('zhizhi-paper-records'), JSON.stringify([...savedPaperRecords.values()]));
      } catch (_) { /* optional persistence */ }
      renderSearch();
      renderLibrary();
      renderAnalysisPaperList();
    });
    actions.append(save, makeLink('论文页面 ↗', paper.sourceUrl));
    if (paper.abstractSourceUrl && paper.abstractSourceUrl !== paper.sourceUrl) {
      actions.append(makeLink('摘要来源 ↗', paper.abstractSourceUrl));
    }
    if (paper.pdfUrl) actions.append(makeLink('打开开放 PDF ↗', paper.pdfUrl));
    else {
      const missing = document.createElement('span');
      missing.className = 'paper-no-pdf';
      missing.textContent = '未发现开放 PDF';
      actions.append(missing);
    }
    card.append(top, title, abstractSection, fullAbstractSection, keywordSection, actions);
    applyCardLanguage(card, paper, useLanguage);
    return card;
  }

  function renderAnalysisPaperList() {
    const list = document.getElementById('analysis-paper-list');
    list.replaceChildren();
    const selected = currentResults.filter(paper => savedPaperIds.has(paper.id));
    const candidates = selected.length ? selected : currentResults;
    const shown = candidates.slice(0, Number(countSelect.value));
    const note = document.getElementById('selected-paper-note');
    note.textContent = `当前${selected.length ? '已选' : '检索结果'} ${candidates.length} 篇；设置上限 ${countSelect.value} 篇，本次将分析 ${shown.length} 篇。检索结果先依据摘要分析，上传 PDF 则依据可提取的原文。`;
    for (const paper of shown) {
      const row = document.createElement('div');
      row.className = 'analysis-paper-item';
      const label = document.createElement('span');
      label.textContent = `${paper.year} · ${paper.title}`;
      row.append(label);
      if (paper.pdfUrl) row.append(makeLink('开放 PDF ↗', paper.pdfUrl));
      list.append(row);
    }
    updateAnalysisAction();
    refreshMaterialBar();
  }

  function renderLibrary() {
    const list = document.getElementById('library-papers');
    list.replaceChildren(...papers.map(paper => makePaperCard(paper)));
    let enriched = false;
    for (const paper of papers) {
      if (!savedPaperIds.has(paper.id)) continue;
      const existing = savedPaperRecords.get(paper.id);
      if (!existing || (!existing.abstract && paper.abstract)) {
        savedPaperRecords.set(paper.id, {...paper, ...existing, abstract: existing?.abstract || paper.abstract, abstractSourceUrl: existing?.abstractSourceUrl || paper.abstractSourceUrl});
        enriched = true;
      }
    }
    if (enriched && currentUser) {
      try { localStorage.setItem(storageKey('zhizhi-paper-records'), JSON.stringify([...savedPaperRecords.values()])); } catch (_) { /* optional persistence */ }
    }
    const saved = [...savedPaperRecords.values()];
    document.getElementById('saved-papers').replaceChildren(...saved.map(paper => makePaperCard(paper)));
    document.getElementById('saved-papers-empty').hidden = saved.length > 0;
    document.getElementById('saved-paper-count').textContent = `${saved.length} 篇已加入`;
  }

  async function postJson(path, payload) {
    const response = await fetch(apiUrl(path), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || '请求失败，请稍后重试。');
    return data;
  }

  async function askAssistant(payload, onProgress) {
    const response = await fetch(apiUrl('/api/assistant'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson, application/json' },
      body: JSON.stringify(payload),
    });
    if (!response.headers.get('Content-Type')?.includes('application/x-ndjson')) {
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '知知暂时不可用。');
      return data;
    }
    if (!response.body) throw new Error('浏览器未能读取处理进度。');
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let result = null;
    function receive(line) {
      if (!line.trim()) return;
      const event = JSON.parse(line);
      if (event.type === 'progress') onProgress(event.message);
      if (event.type === 'result') result = event;
      if (event.type === 'error') throw new Error(event.error || '知知暂时不可用。');
    }
    try {
      while (!result) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value, { stream: !done });
        const lines = buffer.split('\n');
        buffer = lines.pop();
        for (const line of lines) receive(line);
        if (done) {
          receive(buffer);
          break;
        }
      }
      if (!result) throw new Error('连接已中断。可刷新查看结果，或重新发送。');
      return result;
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }

  function renderAnalysisResults() {
    const list = document.getElementById('analysis-results');
    const empty = document.getElementById('analysis-empty');
    list.replaceChildren();
    empty.hidden = Boolean(currentReport);
    list.hidden = !currentReport;
    const reportLink = materialBar?.querySelector('[data-material-report]');
    if (reportLink) reportLink.hidden = !currentReport;
    if (!currentReport) {
      refreshResearchSpace();
      return;
    }
    window.renderPaperReaders(list, currentReport, apiUrl);
    refreshResearchSpace();
  }

  function renderProjects() {
    const list = document.getElementById('project-list');
    list.replaceChildren();
    document.getElementById('projects-empty').hidden = reportHistory.length > 0;
    document.getElementById('projects-list-heading').hidden = reportHistory.length === 0;
    document.getElementById('projects-count').textContent = `${reportHistory.length} 条分析记录`;
    for (const entry of reportHistory) {
      const card = document.createElement('article');
      card.className = 'project-card';
      const label = document.createElement('div');
      label.className = 'project-card-info';
      const title = document.createElement('h2');
      title.textContent = entry.title;
      const meta = document.createElement('p');
      meta.className = 'project-card-meta';
      const time = document.createElement('time');
      const createdAt = new Date(entry.createdAt);
      time.textContent = Number.isNaN(createdAt.getTime()) ? '日期未注明' : createdAt.toLocaleString('zh-CN', {year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
      if (!Number.isNaN(createdAt.getTime())) time.dateTime = createdAt.toISOString();
      const papersCount = document.createElement('span');
      papersCount.className = 'project-card-tag';
      papersCount.textContent = `${entry.report.count ?? entry.report.documents?.length ?? 0} 篇论文`;
      const pdfCount = document.createElement('span');
      pdfCount.className = 'project-card-tag';
      pdfCount.textContent = `${entry.report.fulltextCount ?? 0} 篇 PDF 文本`;
      meta.append(time, papersCount, pdfCount);
      label.append(title, meta);
      const actions = document.createElement('div');
      actions.className = 'project-card-actions';
      const read = document.createElement('button');
      read.type = 'button';
      read.className = 'secondary-button';
      read.textContent = '查看分析 ↗';
      read.addEventListener('click', () => { currentReport = entry.report; renderAnalysisResults(); navigate('analysis'); });
      actions.append(read);
      card.append(label, actions);
      list.append(card);
    }
  }

  function saveReport(report, title) {
    currentReport = report;
    persistCurrentSession({ report, title });
    if (workspaceState) {
      const content = JSON.stringify(report, null, 2);
      storeWorkspaceFile(new File([content], '分析结果.json', { type: 'application/json' }), '产出文件').catch(error => workspaceNotice(error.message));
      for (const paper of report.documents || []) {
        const organized = paper.organizedAnalysis;
        if (!organized) continue;
        const name = paper.title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 80);
        const markdown = `# ${paper.title}\n\n` + organized.sections.map(s => `## ${s.title}\n\n${s.text}`).join('\n\n');
        storeWorkspaceFile(new File([JSON.stringify(organized, null, 2)], `${name}__整理结果.json`), '产出文件').catch(error => workspaceNotice(error.message));
        storeWorkspaceFile(new File([markdown], `${name}__论文精读.md`), '产出文件').catch(error => workspaceNotice(error.message));
      }
      const markdown = `# ${title}\n\n${report.review?.abstract || ''}\n\n${report.review?.methodSummary || ''}`;
      storeWorkspaceFile(new File([markdown], '研究综述.md', { type: 'text/markdown' }), '产出文件').catch(error => workspaceNotice(error.message));
    }
    reportHistory.unshift({ id: String(Date.now()), title: title || '未命名研究', createdAt: new Date().toISOString(), report });
    reportHistory = reportHistory.slice(0, 8);
    let persisted = true;
    try { localStorage.setItem(storageKey('zhizhi-research-history'), JSON.stringify(reportHistory)); } catch (_) { persisted = false; }
    renderAnalysisResults();
    renderProjects();
    return persisted;
  }

  function requestPaperTranslation(paper) {
    const originalAbstract = paper.abstract;
    if (translations.has(paper.id)) return Promise.resolve(translations.get(paper.id));
    if (translationRequests.has(paper.id)) return translationRequests.get(paper.id);
    const promise = fetch(apiUrl('/api/translate'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: paper.title, summary: paper.topic === '在线检索' && paper.abstract ? '' : paper.summary || '', abstract: paper.abstract || '', keywords: (paper.keywords || []).slice(0, 6) }),
    }).then(async response => {
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '翻译服务不可用');
      if (originalAbstract === paper.abstract) translations.set(paper.id, data);
      return data;
    }).finally(() => translationRequests.delete(paper.id));
    translationRequests.set(paper.id, promise);
    return promise;
  }

  async function translateCurrentResults() {
    const generation = ++translationGeneration;
    const status = document.getElementById('translation-status');
    if (displayLanguage !== 'zh') {
      status.hidden = true;
      return;
    }
    status.hidden = false;
    const missing = visibleSearchResults.filter(paper => !translations.has(paper.id));
    if (!missing.length) {
      status.textContent = '本地机器译文仅供阅读，请以论文原文为准。';
      return;
    }
    status.textContent = `正在翻译 ${missing.length} 篇论文；已译内容会逐篇显示。`;
    for (let index = 0; index < missing.length; index++) {
      if (generation !== translationGeneration || displayLanguage !== 'zh') return;
      const paper = missing[index];
      try {
        await requestPaperTranslation(paper);
      } catch (error) {
        if (generation === translationGeneration) status.textContent = `${error.message} 当前保留论文原文。`;
        return;
      }
      if (generation !== translationGeneration || displayLanguage !== 'zh') return;
      for (const card of document.querySelectorAll('#paper-results .paper-card')) {
        if (card.dataset.paperId === paper.id) applyCardLanguage(card, paper, true);
      }
      status.textContent = index + 1 === missing.length
        ? '本地机器译文仅供阅读，请以论文原文为准。'
        : `正在翻译：${index + 1} / ${missing.length} 篇；已译内容会逐篇显示。`;
    }
  }

  async function recoverVisibleAbstracts() {
    recoveryController?.abort();
    recoveryStatus.hidden = true;
    if (!searchJobId || !visibleSearchResults.length) return;
    const controller = new AbortController();
    recoveryController = controller;
    const indexes = visibleSearchResults.filter(p => !hasAbstract(p))
      .map(p => searchDataset.indexOf(p));
    if (!indexes.length) return;
    recoveryStatus.hidden = false;
    recoveryStatus.textContent = '正在跨库补全本页摘要…';
    try {
      while (!controller.signal.aborted) {
        const data = await window.ZhizhiTechnicalSearch.abstracts(API_BASE, searchJobId, indexes, controller.signal);
        if (controller.signal.aborted) return;
        let changed = false;
        for (const item of data.papers) {
          const paper = visibleSearchResults.find(p => p.id === item.id);
          if (!paper || (paper.abstract === item.abstract && paper.abstractIssue === item.abstractIssue)) continue;
          Object.assign(paper, item);
          translations.delete(item.id);
          const card = document.getElementById('paper-results').children[visibleSearchResults.indexOf(paper)];
          card?.replaceWith(makePaperCard(paper, true));
          if (savedPaperIds.has(item.id)) savedPaperRecords.set(item.id, paper);
          changed = true;
        }
        if (changed) {
          try {
            const key = storageKey('zhizhi-last-search-v2');
            const saved = JSON.parse(sessionStorage.getItem(key) || 'null');
            if (saved?.jobId === searchJobId) sessionStorage.setItem(key, JSON.stringify({...saved, papers: searchDataset}));
            localStorage.setItem(storageKey('zhizhi-paper-records'), JSON.stringify([...savedPaperRecords.values()]));
          } catch (_) { /* Browser storage can be full. */ }
          updateSearchDetails();
          renderAnalysisPaperList();
          translateCurrentResults();
        }
        const count = visibleSearchResults.filter(hasAbstract).length;
        recoveryStatus.textContent = '本页 ' + count + '/' + visibleSearchResults.length + ' 篇有摘要' +
          (data.pending ? ' · 正在核对 ' + data.pending + ' 篇' : ' · 已完成跨库查询');
        if (!data.pending) break;
        await new Promise(resolve => setTimeout(resolve, 2500));
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        console.warn('摘要补全失败', error);
        recoveryStatus.textContent = '摘要补全中断 · ' + (error.status ? error.message : '请检查网络连接或刷新页面重试。');
      }
    }
  }

  function renderSearch() {
    const yearFilter = document.getElementById('search-year').value;
    const pdfOnly = document.getElementById('search-access').value === 'oa';
    const currentYear = new Date().getFullYear();
    currentResults = searchDataset.filter(paper => {
      const recent = yearFilter === 'all' || paper.year >= currentYear - Number(yearFilter) + 1;
      return recent && (!pdfOnly || Boolean(paper.pdfUrl)) && (!completeOnly.checked || hasAbstract(paper));
    });
    if (document.getElementById('search-sort').value === 'recent') currentResults.sort((a, b) => b.year - a.year || (b.date || '').localeCompare(a.date || ''));
    const pageCount = Math.max(1, Math.ceil(currentResults.length / SEARCH_PAGE_SIZE));
    searchPage = Math.min(Math.max(searchPage, 1), pageCount);
    const offset = (searchPage - 1) * SEARCH_PAGE_SIZE;
    visibleSearchResults = currentResults.slice(offset, offset + SEARCH_PAGE_SIZE);
    const list = document.getElementById('paper-results');
    list.replaceChildren(...visibleSearchResults.map(paper => makePaperCard(paper, true)));
    const pagination = document.getElementById('search-pagination');
    pagination.hidden = pageCount <= 1;
    document.getElementById('search-page-label').textContent = `第 ${searchPage} / ${pageCount} 页 · ${offset + 1}–${offset + visibleSearchResults.length} / ${currentResults.length} 篇`;
    document.getElementById('search-page-prev').disabled = searchPage === 1;
    document.getElementById('search-page-next').disabled = searchPage === pageCount;
    searchState.hidden = currentResults.length > 0;
    if (!currentResults.length) {
      searchState.querySelector('h3').textContent = resultOrigin === 'live' ? '没有找到匹配论文' : '请输入研究主题或关键词';
      searchState.querySelector('p').textContent = resultOrigin === 'live' ? '可以换一组关键词或放宽筛选条件。' : '点击“搜索论文”获取在线检索结果。';
    }
    document.getElementById('search-results-title').textContent = '在线检索结果';
    document.getElementById('search-count').textContent = resultOrigin === 'live'
      ? `${currentResults.length} 篇 · 来源：${searchSource || '学术数据库'}${searchedAs ? ` · 主检索词：${searchedAs}` : ''}${searchScreening?.uncertain ? ` · ${searchScreening.uncertain} 篇待核验` : ''}`
      : '';
    document.querySelector('#search-sort option[value="curated"]').textContent = '相关度';
    renderAnalysisPaperList();
    translateCurrentResults();
    updateSearchDetails();
    recoverVisibleAbstracts();
  }

  async function runLiveSearch(query) {
    searchRequest?.abort();
    recoveryController?.abort();
    recoveryStatus.hidden = true;
    searchJobId = '';
    const controller = new AbortController();
    searchRequest = controller;
    translationGeneration++;
    document.getElementById('translation-status').hidden = true;
    resultOrigin = 'live';
    searchedAs = '';
    searchSource = ''; searchScreening = null;
    searchDetails.hidden = true;
    searchDataset = [];
    visibleSearchResults = []; searchPage = 1;
    document.getElementById('search-pagination').hidden = true;
    document.getElementById('paper-results').replaceChildren();
    searchState.hidden = false;
    searchState.querySelector('h3').textContent = '正在检索论文…';
    searchState.querySelector('p').textContent = '正在规划检索词并从学术数据库召回论文。';
    document.getElementById('search-results-title').textContent = '在线检索结果';
    document.getElementById('search-count').textContent = '检索中';
    const params = new URLSearchParams({
      q: query,
      year: document.getElementById('search-year').value,
      access: document.getElementById('search-access').value,
      sort: 'relevance',
    });
    const timeout = setTimeout(() => controller.abort(), 20 * 60 * 1000);
    try {
      const data = await window.ZhizhiTechnicalSearch.search(API_BASE, params, controller.signal, info => {
        if (searchRequest !== controller) return;
        const labels = {retrieval:'联邦检索',abstract_recovery:'跨库补全摘要',initial_ranking:'第一轮混合排序',seed_screening:'确认种子论文',citation_expansion:'引用扩展',final_ranking:'第二轮混合排序',abstract_screening:'摘要相关性筛选',supplemental_ranking:'补充检索与排序',evidence_verification:'监督证据核验'};
        searchState.querySelector('p').textContent = `${labels[info.stage] || '正在检索'}${info.query ? ' · ' + info.query : ''} · 已确认 ${info.accepted ?? 0} 篇`;
      });
      if (searchRequest !== controller) return;
      searchJobId = data.jobId || '';
      searchDataset = data.papers;
      searchSource = data.source || '';
      if (data.unavailableSources?.length) searchSource += ' · 部分请求失败：' + data.unavailableSources.join('、');
      searchScreening = data.screening || null;
      searchedAs = data.searchedAs !== query ? data.searchedAs : '';
      try {
        const screening = searchScreening && Object.fromEntries(['originalQuery','plannedQueries','queries','candidates','uncertain'].map(key => [key, searchScreening[key]]));
        sessionStorage.setItem(storageKey('zhizhi-last-search-v2'), JSON.stringify({query, jobId: searchJobId, year: params.get('year'), access: params.get('access'), papers: searchDataset, source: searchSource, searchedAs, screening}));
      } catch (_) { /* optional session persistence */ }
      renderSearch();
    } catch (error) {
      if (searchRequest !== controller) return;
      searchState.hidden = false;
      searchState.querySelector('h3').textContent = '在线检索暂时不可用';
      searchState.querySelector('p').textContent = error.name === 'AbortError'
        ? '检索超时，请稍后重试。'
        : '请确认使用“python serve_zhizhi.py”启动网站，再重试检索。';
      document.getElementById('search-count').textContent = '检索失败';
    } finally {
      clearTimeout(timeout);
    }
  }

  fetch('./01_technical_search/papers.json')
    .then(response => { if (!response.ok) throw new Error(`HTTP ${response.status}`); return response.json(); })
    .then(data => {
      papers = data;
      for (const paper of papers) {
        if (savedPaperIds.has(paper.id) && !savedPaperRecords.has(paper.id)) savedPaperRecords.set(paper.id, paper);
      }
      renderLibrary();
    })
    .catch(() => { /* library's optional catalogue is unavailable */ });

  function navigate(page) {
    if (!pages.has(page)) page = 'home';
    if (location.hash !== `#${page}`) location.hash = page;
    const workspacePage = Object.hasOwn(workspacePages, page);
    const viewId = workspacePage ? 'view-analysis' : `view-${page}`;
    views.forEach(view => {
      if (view.id !== 'view-overview') view.hidden = view.id !== viewId;
    });
    navLinks.forEach(link => {
      const active = link.dataset.nav === page;
      link.classList.toggle('active', active);
      if (active) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    const title = workspacePage ? workspacePages[page] : document.querySelector(`#${viewId} h1`)?.textContent;
    document.title = page === 'home' ? '知之 · 论文研究工作台' : `${title || '知之'} · 知之`;
    const wasInWorkspace = document.body.classList.contains('analysis-mode');
    document.body.classList.toggle('analysis-mode', workspacePage);
    document.body.classList.toggle('home-mode', page === 'home');
    if (workspacePage) {
      const main = document.querySelector('#view-analysis .analysis-main');
      const changed = !wasInWorkspace || main.dataset.workspacePage !== page;
      const materials = main.querySelector('.analysis-materials');
      if (changed && Object.hasOwn(expandedMaterials, main.dataset.workspacePage)) {
        expandedMaterials[main.dataset.workspacePage] = materials.open;
      }
      main.dataset.workspacePage = page;
      document.querySelectorAll('[data-workspace-view]').forEach(panel => { panel.hidden = panel.dataset.workspaceView !== page; });
      document.querySelectorAll('[data-workspace-nav]').forEach(link => {
        if (link.dataset.workspaceNav === page) link.setAttribute('aria-current', 'page');
        else link.removeAttribute('aria-current');
      });
      main.querySelector('.analysis-chat-title h1').textContent = title;
      materials.hidden = page === 'overview';
      if (changed) materials.open = expandedMaterials[page] ?? false;
      if (page === 'overview' && changed) refreshFieldDiscussion();
      if (changed) {
        main.scrollTop = 0;
        if (page === 'chat') {
          chatUserReadingHistory = false;
          requestAnimationFrame(resizeAssistantInput);
          scheduleChatAtBottom();
        }
      }
    }
    window.scrollTo(0, 0);
  }

  function scheduleChatAtBottom() {
    requestAnimationFrame(() => {
      if (!document.body.classList.contains('analysis-mode') || chatUserReadingHistory) return;
      const main = document.querySelector('#view-analysis .analysis-main');
      const form = document.querySelector('#view-analysis .analysis-chat-panel .assistant-form');
      if (!main || main.dataset.workspacePage !== 'chat' || !form) return;
      main.scrollTop += form.getBoundingClientRect().bottom - main.getBoundingClientRect().bottom + 16;
    });
  }

  function followChatImages(messages) {
    for (const image of messages.querySelectorAll('img')) {
      if (!image.complete) image.addEventListener('load', scheduleChatAtBottom, { once: true });
    }
  }

  function buildResearchSidebar() {
    const sidebar = document.createElement('aside');
    sidebar.className = 'research-sidebar';
    const sidebarTop = document.createElement('div');
    sidebarTop.className = 'research-sidebar-top';
    const home = document.createElement('button');
    home.type = 'button';
    home.className = 'research-home-button';
    home.textContent = '⌂ 首页';
    home.addEventListener('click', () => navigate('home'));
    const collapse = document.createElement('button');
    collapse.type = 'button';
    collapse.className = 'research-sidebar-collapse';
    collapse.dataset.sidebarCollapse = 'true';
    collapse.title = '隐藏左侧栏';
    collapse.setAttribute('aria-label', '隐藏左侧栏');
    collapse.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M10 5v14M7 12h-3M6 10l-2 2 2 2"/></svg>';
    sidebarTop.append(home, collapse);
    sidebar.append(sidebarTop);
    const spaceLabel = document.createElement('div');
    spaceLabel.className = 'research-sidebar-heading research-space-label';
    spaceLabel.textContent = '当前研究空间';
    sidebar.append(spaceLabel);
    const spacePicker = document.createElement('div');
    spacePicker.className = 'research-space-picker';
    const spaceTrigger = document.createElement('button');
    spaceTrigger.type = 'button';
    spaceTrigger.className = 'research-space-trigger';
    spaceTrigger.setAttribute('aria-expanded', 'false');
    spaceTrigger.innerHTML = '<span>▣</span><strong>论文方法研究</strong><i>⌄</i>';
    const spaceMenu = document.createElement('div');
    spaceMenu.className = 'research-space-menu';
    spaceMenu.hidden = true;
    spaceMenu.innerHTML = '<div class="research-space-menu-title">切换研究空间</div>';
    const spaces = ['论文方法研究', '动力电池专利', '视频理解综述'];
    spaces.forEach((name, index) => {
      const option = document.createElement('button');
      option.type = 'button';
      option.className = `research-space-option${index === 0 ? ' active' : ''}`;
      option.textContent = name;
      option.addEventListener('click', () => {
        spaceMenu.querySelectorAll('.research-space-option').forEach(item => item.classList.remove('active'));
        option.classList.add('active');
        spaceTrigger.querySelector('strong').textContent = name;
        spaceMenu.hidden = true;
        spaceTrigger.setAttribute('aria-expanded', 'false');
      });
      spaceMenu.append(option);
    });
    const addSpace = document.createElement('button');
    addSpace.type = 'button';
    addSpace.className = 'research-space-option research-space-create';
    addSpace.textContent = '＋ 新建研究空间';
    addSpace.addEventListener('click', () => {
      spaceMenu.hidden = true;
      spaceTrigger.setAttribute('aria-expanded', 'false');
      const notice = sidebar.querySelector('.research-space-status');
      if (notice) notice.textContent = '新建研究空间功能已准备。';
    });
    spaceMenu.append(addSpace);
    spaceTrigger.addEventListener('click', () => {
      spaceMenu.hidden = !spaceMenu.hidden;
      spaceTrigger.setAttribute('aria-expanded', String(!spaceMenu.hidden));
      spaceTrigger.querySelector('i').textContent = spaceMenu.hidden ? '⌄' : '⌃';
    });
    spacePicker.append(spaceTrigger, spaceMenu);
    sidebar.append(spacePicker);
    sidebar.insertAdjacentHTML('beforeend', '<div class="research-sidebar-heading">功能入口</div>');
    const topic = document.createElement('button');
    topic.className = 'research-action';
    topic.textContent = '文献检索';
    topic.addEventListener('click', () => navigate('search'));
    const upload = document.createElement('button');
    upload.className = 'research-action research-action-light';
    upload.textContent = '上传 PDF';
    upload.addEventListener('click', () => { navigate('analysis'); setMode('upload'); uploadInput.click(); });
    sidebar.append(topic, upload);
    const historyTitle = document.createElement('div');
    historyTitle.className = 'research-sidebar-heading research-history-heading';
    historyTitle.textContent = '当前空间会话';
    sidebar.append(historyTitle);
    const history = document.createElement('div');
    history.className = 'research-history-list';
    history.textContent = '正在加载会话…';
    sidebar.append(history);
    const status = document.createElement('div');
    status.className = 'research-space-status';
    status.textContent = '当前空间资料与产出文件共享。';
    sidebar.append(status);
    return sidebar;
  }

  function downloadResearchFile(file) {
    if (file.url) {
      const href = `${apiUrl(file.url)}${file.url.includes('?') ? '&' : '?'}download=1`;
      window.open(href, '_blank', 'noopener');
      return;
    }
    const blob = new Blob([file.preview || ''], { type: file.name.endsWith('.json') ? 'application/json' : file.name.endsWith('.png') ? 'image/png' : 'text/markdown' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = file.name;
    link.click();
    URL.revokeObjectURL(link.href);
  }

  function closeResearchContextMenu() {
    document.querySelector('.research-context-menu')?.remove();
  }

  function showResearchContextMenu(event, file, folderLabel = '', folderTarget = null) {
    event.preventDefault();
    closeResearchContextMenu();
    const menu = document.createElement('div');
    menu.className = 'research-context-menu';
    const title = document.createElement('div');
    title.className = 'research-context-title';
    title.textContent = file ? file.name : folderLabel;
    menu.append(title);
    const actions = file ? [
      ['打开 / 预览', () => openResearchFile(file)],
      ['下载文件', () => downloadResearchFile(file)],
      ['复制文件名', async () => { try { await navigator.clipboard.writeText(file.name); } catch (_) {} }],
    ] : [
      ['新建文件', () => showResearchCreateNotice('新建文件')],
      ['刷新文件夹', () => refreshResearchSpace()],
      ['收起文件夹', () => folderTarget?.click()],
    ];
    if (file?.id) actions.push(['删除文件', async () => {
      if (analysisBusy || pdfJob?.status === 'running') return workspaceNotice('请等待解析完成后删除');
      if (!window.confirm(`从研究空间删除“${file.name}”？删除原始资料后需重新分析。`)) return;
      try {
        await workspaceAction('deleteFile', { fileId: file.id });
        restoreStoredSession();
      } catch (error) { workspaceNotice(`删除失败：${error.message}`); }
    }]);
    actions.forEach(([label, handler]) => {
      const item = document.createElement('button');
      item.type = 'button';
      item.textContent = label;
      item.addEventListener('click', () => { handler(); closeResearchContextMenu(); });
      menu.append(item);
    });
    document.body.append(menu);
    const rect = menu.getBoundingClientRect();
    menu.style.left = `${Math.min(event.clientX, window.innerWidth - rect.width - 8)}px`;
    menu.style.top = `${Math.min(event.clientY, window.innerHeight - rect.height - 8)}px`;
    setTimeout(() => document.addEventListener('click', closeResearchContextMenu, { once: true }), 0);
  }

  function showResearchCreateNotice(kind) {
    const status = researchWorkspace?.querySelector('.research-space-editor-status');
    if (status) status.textContent = `${kind}功能已就绪，下一步可将文件保存到当前研究空间。`;
  }

  let researchPreviewVersion = 0;
  function openResearchFile(file) {
    if (!researchWorkspace) return;
    const version = ++researchPreviewVersion;
    const editor = researchWorkspace.querySelector('.research-space-editor');
    const title = researchWorkspace.querySelector('.research-space-editor-title');
    const content = researchWorkspace.querySelector('.research-space-editor-content');
    const status = researchWorkspace.querySelector('.research-space-editor-status');
    title.textContent = file.path;
    if (file.imageData) {
      content.replaceChildren();
      const image = document.createElement('img');
      image.src = file.imageData;
      image.alt = file.name;
      image.className = 'research-preview-image';
      content.append(image);
    } else content.textContent = file.preview || '该文件可以下载或打开原文查看。';
    status.textContent = file.evidence || '研究空间文件';
    editor.dataset.file = file.name;
    if (file.previewUrl) {
      fetch(apiUrl(file.previewUrl)).then(response => {
        if (!response.ok) throw new Error();
        return response.text();
      }).then(text => {
        if (version === researchPreviewVersion) content.textContent = text;
      }).catch(() => {
        if (version === researchPreviewVersion) content.textContent = '暂时无法预览，请重试或下载文件。';
      });
    }
  }

  function refreshResearchSpace() {
    if (!researchWorkspace) return;
    if (workspaceState) { renderStoredFiles(); return; }
    const tree = researchWorkspace.querySelector('.research-space-tree');
    tree.replaceChildren();
    const selectedSearchMaterials = currentResults
      .filter(paper => savedPaperIds.has(paper.id))
      .slice(0, Number(countSelect.value));
    const hasReport = Boolean(currentReport?.documents?.length);
    const pendingMaterials = sourceMode === 'search'
      ? selectedSearchMaterials
      : [...files.values()];
    if (!hasReport && !pendingMaterials.length) {
      const empty = document.createElement('div');
      empty.className = 'research-space-empty';
      empty.innerHTML = '<strong>研究空间为空</strong><span>添加论文后，解析文件和产出文件会显示在这里。</span>';
      tree.append(empty);
      openResearchFile({ path: '研究空间 / 未选择文件', preview: '请从左侧上传 PDF，或从文献检索中加入论文。', evidence: '等待添加分析材料' });
      return;
    }
    const paper = currentReport?.documents?.[0] || {};
    const parsed = paper.parsedDocument || {};
    const review = currentReport?.review || {};
    const method = paper.sections?.method?.text || review.methodSummary || '等待论文分析结果。';
    const spaceFiles = {
      source: hasReport
        ? [{ name: 'paper.pdf', path: '原始资料 / paper.pdf', url: paper.localPdfUrl, preview: '原始 PDF 文件', evidence: '原始上传资料' }]
        : pendingMaterials.map(item => ({
          name: item.name || item.title || '待分析论文',
          path: `待分析材料 / ${item.name || item.title || '论文'}`,
          url: item.pdfUrl,
          preview: '论文已加入当前分析，点击“开始分析”后生成解析文件。',
          evidence: '待分析材料',
        })),
      parsed: hasReport ? [
        { name: 'markdown.md', path: '解析文件 / markdown.md', url: parsed.markdownUrl, preview: 'MinerU Markdown 解析文件', evidence: 'PDF 解析产出' },
        { name: 'structured_content.json', path: '解析文件 / structured_content.json', url: parsed.structuredContentUrl, preview: 'MinerU Structured Content JSON', evidence: '结构化解析产出' },
        { name: 'middle_json.json', path: '解析文件 / middle_json.json', url: parsed.middleJsonUrl, preview: 'MinerU Middle JSON：版面、坐标和证据关系', evidence: '布局解析产出' },
      ] : [],
      output: hasReport ? [
        { name: '方法路线.md', path: '产出文件 / 方法路线.md', preview: `# 方法路线\n\n${method}\n\n## 原文证据\n请结合 PDF 页码核对。`, evidence: '知知整理 · 待用户确认' },
        { name: '创新点研讨.md', path: '产出文件 / 创新点研讨.md', preview: '# 创新点研讨\n\n等待继续核对模型图、作者贡献和消融实验。', evidence: '知知建议文件' },
        { name: '研究综述.md', path: '产出文件 / 研究综述.md', preview: review.abstract || '# 研究综述\n\n等待更多论文。', evidence: '跨论文研究报告' },
      ] : [],
      figures: hasReport ? (paper.modelFigures || []).map((item, index) => ({ name: `figure-${String(index + 1).padStart(2, '0')}.png`, path: `图片与图表 / figure-${String(index + 1).padStart(2, '0')}.png`, url: item.url, preview: item.label, evidence: 'PDF 模型图候选' })) : [],
    };
    const addGroup = (label, key, collapsed = false) => {
      const folder = document.createElement('button');
      folder.type = 'button';
      folder.className = 'research-space-folder';
      folder.textContent = `${collapsed ? '›' : '⌄'} ${label}`;
      const group = document.createElement('div');
      group.className = `research-space-group${collapsed ? ' is-collapsed' : ''}`;
      folder.addEventListener('click', () => { group.classList.toggle('is-collapsed'); folder.textContent = `${group.classList.contains('is-collapsed') ? '›' : '⌄'} ${label}`; });
      folder.addEventListener('contextmenu', event => showResearchContextMenu(event, null, label, folder));
      for (const file of spaceFiles[key]) {
        const row = document.createElement('button');
        row.type = 'button';
        row.className = 'research-space-file';
        row.innerHTML = `<span class="research-file-icon">${file.name.endsWith('.pdf') || file.name.endsWith('.png') ? '▧' : '▤'}</span>${file.name}`;
        row.addEventListener('click', () => { tree.querySelectorAll('.research-space-file').forEach(item => item.classList.remove('selected')); row.classList.add('selected'); openResearchFile(file); });
        row.addEventListener('contextmenu', event => showResearchContextMenu(event, file));
        group.append(row);
      }
      tree.append(folder, group);
    };
    addGroup(hasReport ? '原始资料' : '待分析材料', 'source');
    if (hasReport) {
      addGroup('解析文件', 'parsed');
      addGroup('产出文件', 'output');
      addGroup('图片与图表', 'figures', !spaceFiles.figures.length);
      if (spaceFiles.output.length) openResearchFile(spaceFiles.output[0]);
    } else {
      openResearchFile(spaceFiles.source[0]);
    }
  }

  function buildResearchSpace() {
    const panel = document.createElement('aside');
    panel.className = 'research-space-panel';
    panel.innerHTML = '<div class="research-space-head"><strong>研究空间</strong><div class="research-space-toolbar" aria-label="研究空间工具栏"><button class="research-toolbar-button research-toolbar-file" type="button" data-space-new-file title="新建文件" aria-label="新建文件"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 2.8h8l4 4V21H6zM14 2.8V7h4M12 10v8M8 14h8"/></svg></button><button class="research-toolbar-button" type="button" data-space-new-folder title="新建文件夹" aria-label="新建文件夹"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7.5h7l2 2h9v9.7H3zM3 7.5V5.8h7l2 2"/><path d="M16.5 13v5M14 15.5h5"/></svg></button><button class="research-toolbar-button" type="button" data-space-refresh title="刷新" aria-label="刷新"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19.5 8.5A7.5 7.5 0 1 0 20 14"/><path d="M19.5 4.5v4h-4"/></svg></button><button class="research-toolbar-button" type="button" data-space-toggle-tree title="隐藏或显示文件树" aria-label="隐藏或显示文件树"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M15 5v14"/></svg></button><button class="research-toolbar-button research-toolbar-panel" type="button" data-space-toggle-panel title="隐藏或显示研究空间" aria-label="隐藏或显示研究空间"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M10 5v14M7 12h-3M6 10l-2 2 2 2"/></svg></button></div></div><div class="research-space-body"><nav class="research-space-tree"></nav><section class="research-space-editor"><div class="research-space-editor-title">产出文件 / 方法路线.md</div><pre class="research-space-editor-content"></pre><div class="research-space-editor-status"></div></section></div>';
    panel.querySelector('[data-space-new-file]').addEventListener('click', () => showResearchCreateNotice('新建文件'));
    panel.querySelector('[data-space-new-folder]').addEventListener('click', () => showResearchCreateNotice('新建文件夹'));
    panel.querySelector('[data-space-refresh]').addEventListener('click', () => refreshResearchSpace());
    panel.querySelector('[data-space-toggle-tree]').addEventListener('click', () => panel.classList.toggle('tree-collapsed'));
    researchWorkspace = panel;
    refreshResearchSpace();
    return panel;
  }

  function setupAnalysisWorkspace() {
    const view = document.getElementById('view-analysis');
    if (view.dataset.workspaceReady) return;
    view.classList.add('analysis-fullscreen');
    const legacyHead = view.querySelector('.page-head');
    if (legacyHead) legacyHead.hidden = true;
    const workspace = document.createElement('div');
    workspace.className = 'analysis-workspace';
    const navigation = document.createElement('header');
    navigation.className = 'workbench-header';
    navigation.innerHTML = '<a class="workbench-brand" href="#home">知知</a><nav aria-label="工作台导航">' +
      Object.entries(workspacePages).map(([page, label]) => `<a href="#${page}" data-workspace-nav="${page}">${label}</a>`).join('') +
      '</nav>';
    const sidebar = buildResearchSidebar();
    const main = document.createElement('div');
    main.className = 'analysis-main';
    main.addEventListener('wheel', event => { if (event.deltaY < 0) chatUserReadingHistory = true; }, { passive: true });
    main.addEventListener('touchstart', () => { chatUserReadingHistory = true; }, { passive: true });
    main.addEventListener('pointerdown', event => {
      if (event.clientX >= main.getBoundingClientRect().right - 20) chatUserReadingHistory = true;
    });
    document.addEventListener('keydown', event => {
      if (document.body.classList.contains('analysis-mode') &&
          !['TEXTAREA', 'INPUT'].includes(document.activeElement?.tagName) &&
          ['ArrowUp', 'PageUp', 'Home'].includes(event.key)) chatUserReadingHistory = true;
    });
    view.querySelector('.content-panel').hidden = true;
    view.querySelector('.results-heading').hidden = true;
    const paperStage = document.createElement('section');
    paperStage.className = 'analysis-paper-stage';
    paperStage.dataset.workspaceView = 'analysis';
    paperStage.append(view.querySelector('#analysis-empty'), view.querySelector('#analysis-results'));
    const discussion = document.getElementById('view-overview');
    discussion.dataset.workspaceView = 'overview';
    discussion.querySelector('.page-head').hidden = true;
    discussion.setAttribute('aria-label', '自选多篇研讨');
    discussion.removeAttribute('aria-labelledby');
    const drawer = document.getElementById('assistant-drawer');
    drawer.classList.add('analysis-chat-panel');
    drawer.hidden = false;
    drawer.setAttribute('aria-hidden', 'false');
    drawer.querySelector('.drawer-intro')?.remove();
    document.getElementById('assistant-open').hidden = true;
    const chatHeader = document.createElement('header');
    chatHeader.className = 'analysis-chat-header';
    chatHeader.innerHTML = '<div class="analysis-chat-title"><h1>论文分析</h1></div><div class="analysis-panel-actions"><button type="button" data-toggle-left title="显示或隐藏左侧栏">左栏</button><button type="button" data-toggle-right title="显示或隐藏研究空间">研究空间</button></div>';
    materialBar = document.createElement('div');
    materialBar.className = 'analysis-material-bar';
    materialBar.innerHTML = '<span class="analysis-material-label">当前分析材料</span><div class="analysis-material-list"></div><button type="button" class="analysis-material-add">＋ 添加材料</button><a class="analysis-material-report" href="#analysis" data-material-report hidden>查看分析</a><button type="button" class="analysis-material-start" data-material-start>开始分析</button>';
    materialBar.querySelector('.analysis-material-add').addEventListener('click', () => { if (sourceMode === 'upload') uploadInput.click(); else navigate('search'); });
    materialBar.querySelector('[data-material-start]').addEventListener('click', () => analysisStart.click());
    parseStatus = document.createElement('div');
    parseStatus.className = 'analysis-parse-status';
    parseStatus.setAttribute('role', 'status');
    parseStatus.innerHTML = '<span></span><progress max="100" aria-label="PDF 解析进度"></progress>';
    parseStatus.hidden = true;
    pdfJobPanel = document.createElement('div');
    pdfJobPanel.className = 'analysis-paper-progress';
    pdfJobPanel.hidden = true;
    const chatStage = document.createElement('div');
    chatStage.className = 'analysis-chat-stage';
    chatStage.dataset.workspaceView = 'chat';
    chatStage.append(drawer);
    const materials = document.createElement('details');
    materials.className = 'analysis-materials';
    const materialSummary = document.createElement('summary');
    materialSummary.innerHTML = '<span class="analysis-material-summary-label">分析材料</span><span data-material-count>0 篇</span><span class="analysis-material-summary-status" data-material-status role="status"></span>';
    materials.append(materialSummary, materialBar, pdfJobPanel, parseStatus);
    main.append(chatHeader, materials, chatStage, paperStage, discussion);
    const leftResizer = document.createElement('button');
    leftResizer.type = 'button';
    leftResizer.className = 'analysis-resizer analysis-resizer-left';
    leftResizer.setAttribute('aria-label', '拖动调整左侧栏宽度');
    leftResizer.addEventListener('click', () => workspace.classList.toggle('left-collapsed'));
    const rightResizer = document.createElement('button');
    rightResizer.type = 'button';
    rightResizer.className = 'analysis-resizer analysis-resizer-right';
    rightResizer.setAttribute('aria-label', '拖动调整研究空间宽度');
    const researchPanel = buildResearchSpace();
    workspace.append(sidebar, leftResizer, main, rightResizer, researchPanel);
    [chatStage, paperStage, discussion].forEach(panel => { panel.hidden = true; });
    view.append(navigation, workspace);
    view.dataset.workspaceReady = 'true';
    const compactLayout = window.matchMedia('(max-width: 56rem)');
    const phoneLayout = window.matchMedia('(max-width: 42rem)');
    const syncPanels = () => {
      workspace.classList.toggle('left-collapsed', phoneLayout.matches);
      workspace.classList.toggle('right-collapsed', compactLayout.matches);
    };
    compactLayout.addEventListener('change', syncPanels);
    phoneLayout.addEventListener('change', syncPanels);
    syncPanels();
    chatHeader.querySelector('[data-toggle-left]').addEventListener('click', () => {
      const closed = workspace.classList.toggle('left-collapsed');
      if (phoneLayout.matches && !closed) workspace.classList.add('right-collapsed');
    });
    chatHeader.querySelector('[data-toggle-right]').addEventListener('click', () => {
      const closed = workspace.classList.toggle('right-collapsed');
      if (phoneLayout.matches && !closed) workspace.classList.add('left-collapsed');
    });
    sidebar.querySelector('[data-sidebar-collapse]').addEventListener('click', () => workspace.classList.add('left-collapsed'));
    researchPanel.querySelector('[data-space-toggle-panel]').addEventListener('click', () => workspace.classList.toggle('right-collapsed'));
    const beginResize = (event, side) => {
      if (window.matchMedia('(max-width: 56rem)').matches) return;
      event.preventDefault();
      const startX = event.clientX;
      const startWidth = side === 'left' ? sidebar.getBoundingClientRect().width : researchPanel.getBoundingClientRect().width;
      const onMove = moveEvent => {
        const delta = moveEvent.clientX - startX;
        const width = side === 'left' ? startWidth + delta : startWidth - delta;
        const min = Math.min(startWidth, side === 'left' ? 210 : 280);
        const max = Math.max(startWidth, side === 'left' ? 420 : 560);
        workspace.style.setProperty(side === 'left' ? '--analysis-left' : '--analysis-right', `${Math.max(min, Math.min(max, width))}px`);
      };
      const stop = () => { document.removeEventListener('pointermove', onMove); document.removeEventListener('pointerup', stop); document.body.classList.remove('is-resizing-analysis'); };
      document.body.classList.add('is-resizing-analysis');
      document.addEventListener('pointermove', onMove);
      document.addEventListener('pointerup', stop, { once: true });
    };
    leftResizer.addEventListener('pointerdown', event => {
      leftResizer.dataset.dragged = 'false';
      const startX = event.clientX;
      const markDrag = moveEvent => { if (Math.abs(moveEvent.clientX - startX) > 4) leftResizer.dataset.dragged = 'true'; };
      document.addEventListener('pointermove', markDrag);
      document.addEventListener('pointerup', () => document.removeEventListener('pointermove', markDrag), { once: true });
      beginResize(event, 'left');
    });
    leftResizer.addEventListener('click', event => {
      if (leftResizer.dataset.dragged === 'true') { event.stopImmediatePropagation(); leftResizer.dataset.dragged = 'false'; }
    }, true);
    rightResizer.addEventListener('pointerdown', event => beginResize(event, 'right'));
    refreshMaterialBar();
  }

  function setMode(mode) {
    sourceMode = mode === 'search' ? 'search' : 'upload';
    for (const value of ['upload', 'search']) {
      const selected = value === sourceMode;
      document.getElementById(`mode-${value}`).setAttribute('aria-selected', String(selected));
      document.getElementById(`source-${value}`).hidden = !selected;
    }
    updateAnalysisAction();
    refreshMaterialBar();
  }

  function updateAnalysisAction(showHint = true) {
    if (analysisBusy || pdfJob?.status === 'running') { analysisStart.disabled = true; return; }
    if (sourceMode === 'search') {
      const selected = currentResults.filter(paper => savedPaperIds.has(paper.id));
      const candidates = selected.length ? selected : currentResults;
      const count = Math.min(candidates.length, Number(countSelect.value));
      analysisStart.disabled = count === 0;
      if (showHint) analysisHint.textContent = count ? `将分析 ${count} 篇检索结果；当前依据摘要和元数据` : '请先检索论文，或返回搜索页查看结果';
    } else {
      analysisStart.disabled = files.size === 0;
      if (showHint) analysisHint.textContent = files.size ? `将上传并分析 ${files.size} 篇 PDF` : '请先选择 PDF 文件';
    }
  }

  async function removeMaterial(item) {
    if (analysisBusy || pdfJob?.status === 'running') return;
    try {
      await ensureSession();
      const sessionId = workspaceState.activeSession;
      await workspaceAction('removeSessionMaterial', { sessionId, name: item.name || item.title, paperId: item.id });
      if (workspaceState.activeSession !== sessionId) return;
      for (const [key, file] of files) if (file === item || file.name === item.name) files.delete(key);
      if (item.id) savedPaperIds.delete(item.id);
      currentReport = currentSession()?.report || null;
      if (parseStatus) parseStatus.hidden = true;
      renderFiles();
      renderAnalysisResults();
      refreshFieldDiscussion();
    } catch (error) { workspaceNotice(`移除失败：${error.message}`); }
  }

  function refreshMaterialBar() {
    if (!materialBar) return;
    const list = materialBar.querySelector('.analysis-material-list');
    list.replaceChildren();
    const materials = sourceMode === 'search'
      ? currentResults.filter(paper => savedPaperIds.has(paper.id)).slice(0, Number(countSelect.value))
      : [...files.values()];
    materialBar.parentElement.querySelector('[data-material-count]').textContent = `${materials.length} 篇`;
    if (!materials.length) {
      const empty = document.createElement('span');
      empty.className = 'analysis-material-empty';
      empty.textContent = '尚未添加材料，请从左侧上传 PDF 或从文献检索中加入论文';
      list.append(empty);
    } else {
      materials.forEach(item => {
        const chip = document.createElement('span');
        chip.className = 'analysis-material-chip';
        const materialName = item.name || item.title;
        chip.title = materialName;
        const name = document.createElement('span');
        name.className = 'analysis-material-name';
        name.textContent = `▧ ${materialName}`;
        chip.append(name);
        {
          const remove = document.createElement('button');
          remove.type = 'button';
          remove.textContent = '×';
          remove.title = '从当前会话移除';
          remove.setAttribute('aria-label', `移除 ${item.name || item.title}`);
          remove.addEventListener('click', () => removeMaterial(item));
          chip.append(remove);
        }
        list.append(chip);
      });
    }
    const start = materialBar.querySelector('[data-material-start]');
    start.disabled = !materials.length || analysisBusy || pdfJob?.status === 'running';
    materialBar.querySelector('.analysis-material-add').disabled = analysisBusy || pdfJob?.status === 'running';
    renderPaperProgress();
  }

  function renderPaperProgress() {
    if (!pdfJobPanel) return;
    const selected = new Set([...files.values()].map(file => file.name));
    const papers = sourceMode === 'upload' ? (pdfJob?.papers || []).filter(p => selected.has(p.name)) : [];
    pdfJobPanel.hidden = !papers.length;
    pdfJobPanel.replaceChildren();
    const labels = {
      queued: '已保存 PDF · 等待解析', opening: '正在读取已保存的 PDF', extracting: '正在提取正文、图片和表格',
      parsed: '结构解析完成', analyzing: '正在整理论文和图表', guiding: '正在生成有原文引用的重点解读',
      checking: '正在核对原文引用和图表', saving: '正在保存分析结果', done: '分析完成',
      failed: '处理失败', interrupted: '处理已中断',
    };
    const summaryStatus = pdfJobPanel.parentElement.querySelector('[data-material-status]');
    if (papers.length === 1) {
      summaryStatus.textContent = labels[papers[0].stage] || '';
    } else if (papers.length > 1) {
      const done = papers.filter(paper => paper.stage === 'done').length;
      const trouble = papers.filter(paper => ['failed', 'interrupted'].includes(paper.stage) || paper.notice).length;
      summaryStatus.textContent = done === papers.length && !trouble ? '分析完成'
        : `已完成 ${done}/${papers.length} 篇${trouble ? ` · ${trouble} 篇待重试` : ''}`;
    } else {
      summaryStatus.textContent = !parseStatus.hidden ? parseStatus.querySelector('span').textContent : '';
    }
    for (const paper of papers) {
      const row = document.createElement('div');
      row.className = 'analysis-paper-progress-row';
      row.dataset.stage = paper.stage;
      const process = document.createElement('div');
      process.className = 'analysis-paper-process';
      const name = document.createElement('strong');
      name.textContent = paper.name;
      name.title = paper.name;
      const description = document.createElement('span');
      description.className = 'analysis-paper-stage-label';
      description.textContent = labels[paper.stage] || paper.stage;
      const canRetry = ['failed', 'interrupted'].includes(paper.stage) || Boolean(paper.notice);
      process.append(name, description);
      const note = paper.notice || (paper.parsed && canRetry ? '可复用已解析材料' : '');
      if (note) {
        const hint = document.createElement('span');
        hint.className = 'analysis-paper-stage-note';
        hint.textContent = note === paper.notice ? '重点解读暂缺' : note;
        hint.title = note;
        process.append(hint);
      }
      const actions = document.createElement('div');
      actions.className = 'analysis-paper-actions';
      actions.setAttribute('role', 'group');
      actions.setAttribute('aria-label', `${paper.name} 的操作`);
      row.append(process, actions);
      if (canRetry) {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'analysis-paper-retry';
        retry.textContent = '仅重试此篇';
        retry.setAttribute('aria-label', `仅重试此篇：${paper.name}`);
        retry.disabled = analysisBusy || pdfJob?.status === 'running';
        if (retry.disabled) retry.title = '当前任务结束后可重试';
        retry.addEventListener('click', () => runAnalysis(paper.name));
        actions.append(retry);
      }
      for (const [url, text] of [[paper.pdfUrl, 'PDF 原文'], [paper.packageUrl, '解析文件'], [paper.resultUrl, '整理结果']]) {
        if (!/^\/api\/(?:uploads|parsed)\//.test(url || '')) continue;
        actions.append(makeLink(text, apiUrl(url)));
      }
      if (/^\/api\/pdf-analysis\/log\?batch=[0-9a-f]{32}&paper=(?:[1-9]|10)$/.test(paper.logUrl || '')) {
        actions.append(makeLink('解析日志', apiUrl(paper.logUrl)), makeLink('下载日志', apiUrl(paper.logUrl + '&download=1')));
      }
      if (paper.steps?.length > 1 && ['done', 'failed', 'interrupted'].includes(paper.stage)) {
        const toggle = document.createElement('button');
        toggle.type = 'button';
        toggle.textContent = '处理记录';
        const history = document.createElement('div');
        history.id = `analysis-paper-record-${pdfJobPanel.childElementCount}`;
        history.className = 'analysis-paper-record';
        history.hidden = true;
        toggle.setAttribute('aria-controls', history.id);
        toggle.setAttribute('aria-expanded', 'false');
        toggle.addEventListener('click', () => {
          history.hidden = !history.hidden;
          toggle.setAttribute('aria-expanded', String(!history.hidden));
        });
        history.append(progressList(paper.steps.map(step => labels[step] || step)));
        if (paper.error || paper.notice) {
          const detail = document.createElement('p');
          detail.textContent = paper.error || paper.notice;
          history.append(detail);
        }
        actions.append(toggle);
        row.append(history);
      }
      pdfJobPanel.append(row);
    }
  }

  function followPdfAnalysis(initial) {
    const token = ++pdfPoll;
    const sessionId = workspaceState?.activeSession;
    const spaceId = workspaceState?.activeSpace;
    if (!sessionId || !spaceId) return;
    const stillCurrent = () => token === pdfPoll && workspaceState?.activeSession === sessionId
      && workspaceState?.activeSpace === spaceId;
    function apply(update) {
      if (!stillCurrent()) return;
      const changed = JSON.stringify(pdfJob) !== JSON.stringify(update.job);
      pdfJob = update.job;
      if (update.report && currentReport?.pdfBatchId !== update.report.pdfBatchId) {
        currentSession().report = update.report;
        currentReport = update.report;
        renderAnalysisResults();
        refreshFieldDiscussion();
      }
      if (changed) {
        updateAnalysisAction(false);
        refreshMaterialBar();
        renderStoredFiles();
      }
      if (pdfJob?.status === 'running') setTimeout(poll, 1300);
    }
    async function poll() {
      if (!stillCurrent()) return;
      const query = new URLSearchParams({ spaceId, sessionId, seen: currentReport?.pdfBatchId || '' });
      try {
        const response = await fetch(apiUrl('/api/pdf-analysis?' + query));
        if (!response.ok) throw new Error('无法获取论文进度');
        apply(await response.json());
      } catch (_) {
        if (stillCurrent()) setTimeout(poll, 4000);
      }
    }
    if (initial) apply(initial);
    else poll();
  }

  document.querySelectorAll('[data-go]').forEach(button => button.addEventListener('click', () => {
    if (button.dataset.mode) setMode(button.dataset.mode);
    navigate(button.dataset.go);
  }));
  window.addEventListener('hashchange', () => navigate(location.hash.slice(1)));
  setupAnalysisWorkspace();
  navigate(location.hash.slice(1) || 'home');

  document.getElementById('search-form').addEventListener('submit', event => {
    event.preventDefault();
    const query = document.getElementById('search-query').value.trim();
    if (query) runLiveSearch(query);
    else document.getElementById('search-query').focus();
  });
  for (const id of ['search-year', 'search-access', 'search-sort']) {
    document.getElementById(id).addEventListener('change', () => {
      searchPage = 1;
      if (id === 'search-sort') { renderSearch(); return; }
      if (resultOrigin === 'live') {
        const query = document.getElementById('search-query').value.trim();
        if (query) runLiveSearch(query);
      } else renderSearch();
    });
  }
  for (const [id, direction] of [['search-page-prev', -1], ['search-page-next', 1]]) {
    document.getElementById(id).addEventListener('click', () => {
      searchPage += direction;
      renderSearch();
      document.getElementById('search-results-title').scrollIntoView({block: 'start', behavior: 'smooth'});
    });
  }
  for (const language of ['en', 'zh']) {
    document.getElementById(`result-language-${language}`).addEventListener('click', () => {
      displayLanguage = language;
      document.getElementById('result-language-en').setAttribute('aria-pressed', String(language === 'en'));
      document.getElementById('result-language-zh').setAttribute('aria-pressed', String(language === 'zh'));
      renderSearch();
    });
  }
  for (const mode of ['upload', 'search']) {
    document.getElementById(`mode-${mode}`).addEventListener('click', () => setMode(mode));
  }
  countSelect.addEventListener('change', () => {
    try { localStorage.setItem(storageKey('zhizhi-analysis-count'), countSelect.value); } catch (_) { /* optional preference */ }
    renderAnalysisPaperList();
  });

  function renderFiles() {
    uploadList.replaceChildren();
    files.forEach((file, key) => {
      const item = document.createElement('li');
      const label = document.createElement('span');
      label.textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(1)} MB`;
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = '移除';
      remove.setAttribute('aria-label', `移除 ${file.name}`);
      remove.addEventListener('click', () => removeMaterial(file));
      item.append(label, remove);
      uploadList.append(item);
    });
    updateAnalysisAction();
    const library = document.getElementById('library-state');
    if (files.size) {
      library.textContent = `本次会话已选择 ${files.size} 篇 PDF：${[...files.values()].map(file => file.name).join('、')}。文件尚未上传服务器。`;
    } else {
      library.textContent = '尚未选择本地 PDF。可到“文献分析”上传自己的文件。';
    }
    refreshMaterialBar();
    refreshResearchSpace();
  }
  uploadInput.addEventListener('change', async () => {
    if (analysisBusy) { uploadInput.value = ''; return; }
    const rejected = [];
    const accepted = [];
    for (const file of uploadInput.files) {
      if (!file.name.toLowerCase().endsWith('.pdf')) { rejected.push(`${file.name} 不是 PDF`); continue; }
      if (file.size > 15 * 1024 * 1024) { rejected.push(`${file.name} 超过 15 MB`); continue; }
      if (files.size >= 10) { rejected.push('最多选择 10 篇'); break; }
      files.set(`${file.name}:${file.size}:${file.lastModified}`, file);
      accepted.push(file);
    }
    uploadInput.value = '';
    renderFiles();
    if (rejected.length) analysisHint.textContent = rejected.join('；');
    if (!accepted.length) return;
    await uploadAndAnalyze(accepted);
  });
  async function uploadAndAnalyze(accepted) {
    if (analysisBusy) return;
    analysisBusy = true;
    updateAnalysisAction(false);
    refreshMaterialBar();
    let saved = false;
    try {
      await workspaceReady;
      for (const file of accepted) {
        try {
          await storeWorkspaceFile(file);
          saved = true;
        } catch (error) { setParseProgress(`${file.name} 保存失败：${error.message}`, 'error'); }
      }
    } finally {
      analysisBusy = false;
      updateAnalysisAction(false);
      refreshMaterialBar();
    }
    if (saved) { setMode('upload'); await runAnalysis(); }
  }

  analysisStart.addEventListener('click', () => runAnalysis());
  async function runAnalysis(retryName) {
    if ((!retryName && analysisStart.disabled) || analysisBusy || pdfJob?.status === 'running') return;
    analysisBusy = true;
    analysisStart.disabled = true;
    refreshMaterialBar();
    try {
      if (sourceMode === 'upload') {
        await ensureSession();
        await workspaceQueue;
        const payload = {
          spaceId: workspaceState.activeSpace,
          sessionId: workspaceState.activeSession,
          filenames: retryName ? [retryName] : [...new Set([...files.values()].map(file => file.name))],
          retry: Boolean(retryName),
        };
        const update = await postJson('/api/pdf-analysis', payload);
        if (parseStatus) parseStatus.hidden = true;
        followPdfAnalysis(update);
        return;
      }
      setParseProgress('正在分析已选的检索结果…');
      const selected = currentResults.filter(paper => savedPaperIds.has(paper.id));
      const candidates = selected.length ? selected : currentResults;
      const query = document.getElementById('search-query').value.trim();
      const { report } = await postJson('/api/analyze', {
        papers: candidates.slice(0, Number(countSelect.value)), query, useLLM: true,
      });
      saveReport(report, query || '检索结果文献分析');
      setParseProgress(`分析完成：${report.count} 篇。`, 'done');
      navigate('analysis');
    } catch (error) {
      setParseProgress(error.message || '分析失败，请稍后重试。', 'error');
    } finally {
      analysisBusy = false;
      updateAnalysisAction(false);
      refreshMaterialBar();
    }
  }

  const drawer = document.getElementById('assistant-drawer');
  const backdrop = document.getElementById('assistant-backdrop');
  const assistantOpen = document.getElementById('assistant-open');
  const assistantInput = document.getElementById('assistant-input');
  const assistantSubmit = document.querySelector('#assistant-form button[type="submit"]');
  function resizeAssistantInput() {
    const style = getComputedStyle(assistantInput);
    const line = parseFloat(style.lineHeight) || 22;
    const padding = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
    const minimum = line * 3 + padding;
    const maximum = line * 8 + padding;
    assistantInput.style.height = 'auto';
    assistantInput.style.height = `${Math.max(minimum, Math.min(maximum, assistantInput.scrollHeight))}px`;
    assistantInput.style.overflowY = assistantInput.scrollHeight > maximum ? 'auto' : 'hidden';
  }
  assistantInput.addEventListener('input', resizeAssistantInput);
  assistantInput.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    if (!assistantSubmit.disabled && assistantInput.value.trim()) document.getElementById('assistant-form').requestSubmit();
  });
  resizeAssistantInput();
  const {renderChatAnswer} = window.ZhizhiChatRenderer;
  function renderChatCitations(node, citations) {
    if (!citations?.length) return;
    const media = citations.filter(item => item.mediaType === 'image' || item.mediaType === 'table');
    if (media.length) {
      const gallery = document.createElement('div');
      gallery.className = 'chat-media';
      for (const item of media) {
        const figure = document.createElement('figure');
        if (item.mediaUrl?.startsWith('/api/parsed/')) {
          const link = makeLink('', apiUrl(item.mediaUrl));
          const img = document.createElement('img');
          img.src = apiUrl(item.mediaUrl);
          img.alt = item.caption || '论文图表';
          img.loading = 'lazy';
          link.append(img);
          figure.append(link);
        }
        const caption = document.createElement('figcaption');
        caption.textContent = `${item.mediaType === 'table' ? '表' : '图'} · PDF 第 ${item.page || '?'} 页：${item.caption || '原文说明未识别'}`;
        figure.append(caption);
        gallery.append(figure);
      }
      node.append(gallery);
    }
    const sources = document.createElement('div');
    sources.className = 'chat-sources';
    for (const citation of citations || []) {
      const row = document.createElement('div');
      row.append(`证据${citation.number ? ` [${citation.number}]` : ''}：${citation.title}${citation.page ? ` · PDF 第 ${citation.page} 页` : ''}`);
      if (citation.sourceUrl) row.append(' ', makeLink('打开来源 ↗', citation.sourceUrl.startsWith('/api/') ? `${apiUrl(citation.sourceUrl)}${citation.page ? `#page=${citation.page}` : ''}` : citation.sourceUrl));
      sources.append(row);
    }
    node.append(sources);
  }
  function toggleAssistant(open) {
    if (drawer.classList.contains('analysis-chat-panel')) return;
    drawer.hidden = !open;
    backdrop.hidden = !open;
    drawer.setAttribute('aria-hidden', String(!open));
    if (open) assistantInput.focus();
    else assistantOpen.focus();
  }
  assistantOpen.addEventListener('click', () => toggleAssistant(true));
  document.getElementById('assistant-close').addEventListener('click', () => toggleAssistant(false));
  backdrop.addEventListener('click', () => toggleAssistant(false));
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && !drawer.hidden) toggleAssistant(false); });
  document.querySelectorAll('[data-prompt]').forEach(button => button.addEventListener('click', () => {
    assistantInput.value = button.dataset.prompt;
    resizeAssistantInput();
    assistantInput.focus();
  }));
  const completedResearchJobs = new Set();
  const researchJobFollowers = new Map();
  async function fetchResearchJob(id) {
    const response = await fetch(apiUrl('/api/research/job?id=' + encodeURIComponent(id)), { credentials: 'same-origin' });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || '无法读取研究进度。');
    return data.job;
  }
  async function controlResearchJob(id, action, fields = {}) {
    return (await postJson('/api/research/control', { id, action, ...fields })).job;
  }
  function renderResearchProgress(reply, job, refresh) {
    let panel = reply.querySelector('.research-progress');
    if (!panel) {
      reply.replaceChildren();
      panel = document.createElement('section');
      panel.className = 'research-progress';
      panel.dataset.jobId = job.id;
      const heading = document.createElement('h3');
      heading.textContent = '研究进度';
      panel.append(heading);
      for (const className of ['research-stage', 'research-plan', 'research-steps', 'research-actions']) {
        const element = document.createElement(className === 'research-stage' ? 'p' : 'div');
        element.className = className;
        panel.append(element);
      }
      reply.append(panel);
    }
    panel.querySelector('.research-stage').textContent = job.stage || '正在处理';
    const planArea = panel.querySelector('.research-plan');
    if (job.plan?.paperIds?.length && planArea.dataset.revision !== String(job.revision)) {
      planArea.replaceChildren();
      const lead = document.createElement('p');
      lead.textContent = '本轮分析论文与维度（调整会在当前批次完成后生效）：';
      planArea.append(lead);
      for (const paper of job.papers || []) {
        const label = document.createElement('label');
        label.className = 'research-paper-choice';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.value = paper.id;
        checkbox.checked = job.plan.paperIds.includes(paper.id);
        label.append(checkbox, document.createTextNode(paper.title));
        planArea.append(label);
      }
      const label = document.createElement('label');
      label.className = 'research-aspects';
      label.textContent = '比较维度（每行一项，最多四项）';
      const input = document.createElement('textarea');
      input.rows = 2;
      input.value = (job.plan.aspects || []).join('\n');
      label.append(input);
      planArea.append(label);
      planArea.dataset.revision = String(job.revision);
    }
    const steps = panel.querySelector('.research-steps');
    steps.replaceChildren();
    for (const item of job.progress || []) {
      const line = document.createElement('div');
      const names = { pending: '待分析', completed: '已完成', failed: '失败', insufficient_evidence: '证据不足' };
      line.textContent = (names[item.status] || item.status) + ' · ' + item.title +
        (item.evidenceCount ? ' · ' + item.evidenceCount + ' 条证据' : '');
      steps.append(line);
    }
    const actions = panel.querySelector('.research-actions');
    actions.replaceChildren();
    const addAction = (label, action, fields) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      button.addEventListener('click', async () => {
        button.disabled = true;
        try { refresh(await controlResearchJob(job.id, action, fields?.())); }
        catch (error) { panel.querySelector('.research-stage').textContent = error.message; button.disabled = false; }
      });
      actions.append(button);
    };
    if (['ready', 'running', 'paused'].includes(job.status)) {
      addAction('保存调整', 'adjust', () => ({
        paperIds: [...planArea.querySelectorAll('input:checked')].map(input => input.value),
        aspects: (planArea.querySelector('textarea')?.value || '').split('\n').map(x => x.trim()).filter(Boolean),
      }));
    }
    if (job.status === 'ready') addAction('开始分析', 'start');
    if (job.status === 'running') addAction('暂停', 'pause');
    if (job.status === 'paused') {
      addAction('继续', 'resume');
      addAction('重试失败论文', 'retry');
    }
    if (job.status === 'failed') addAction('重试规划', 'retry');
    if (!['completed', 'cancelled', 'finishing'].includes(job.status)) addAction('取消任务', 'cancel');
    if (job.error) {
      const error = document.createElement('p');
      error.className = 'research-error';
      error.textContent = job.error;
      actions.append(error);
    }
  }
  function followResearchJob(initial, reply, question, target) {
    let job = initial;
    let currentReply = reply;
    let stopped = false;
    const releaseSubmit = () => {
      if (workspaceState?.activeSpace === target.spaceId && workspaceState?.activeSession === target.sessionId)
        assistantSubmit.disabled = false;
    };
    const refresh = updated => {
      job = updated;
      renderResearchProgress(currentReply, job, refresh);
      if (stopped && !['completed', 'failed', 'cancelled'].includes(job.status)) {
        stopped = false;
        setTimeout(poll, 100);
      }
    };
    researchJobFollowers.set(job.id, {
      attach(node) { currentReply = node; refresh(job); },
    });
    const poll = async () => {
      try {
        job = await fetchResearchJob(job.id);
        if (job.status === 'completed' && job.result) {
          renderChatAnswer(currentReply, job.result.answer);
          renderChatCitations(currentReply, job.result.citations);
          if (!completedResearchJobs.has(job.id)) {
            completedResearchJobs.add(job.id);
            const session = workspaceState?.spaces.find(space => space.id === target.spaceId)
              ?.sessions.find(item => item.id === target.sessionId);
            if (session) {
              session.messages ||= [];
              if (question) session.messages.push({ role: 'user', text: question });
              session.messages.push({ role: 'assistant', text: job.result.answer || '', citations: job.result.citations || [],
                agent: job.result.agent, decision: job.result.decision, taskStage: 'completed' });
            }
          }
          followChatImages(currentReply);
          researchJobFollowers.delete(job.id);
          releaseSubmit();
          if (currentReply.isConnected && document.body.classList.contains('analysis-mode')) scheduleChatAtBottom();
          return;
        }
        refresh(job);
        if (['cancelled', 'failed'].includes(job.status)) {
          stopped = true;
          releaseSubmit();
          return;
        }
      } catch (error) {
        currentReply.textContent = '读取研究进度失败：' + error.message;
        researchJobFollowers.delete(job.id);
        releaseSubmit();
        return;
      }
      setTimeout(poll, 1200);
    };
    refresh(job);
    setTimeout(poll, 1200);
  }
  const assistantForm = document.getElementById('assistant-form');
  assistantInput.placeholder = '向知知提问，或输入 /history、/memory、/goal、/learn';
  const goalStatus = document.createElement('div');
  goalStatus.className = 'assistant-goal-status';
  goalStatus.setAttribute('role', 'status');
  goalStatus.hidden = true;
  assistantForm.before(goalStatus);
  let goalPoll = 0;

  function renderGoalStatus(goal) {
    goalStatus.replaceChildren();
    goalStatus.hidden = !goal;
    if (!goal) return;
    const label = { running: '执行中', paused: '已暂停', done: '已完成' };
    goalStatus.textContent = `目标${label[goal.state]} · ${goal.turns}/${goal.limit} 轮 · ${goal.objective}`
      + (goal.reason ? ` · ${goal.reason}` : '');
    const command = goal.state === 'running' ? 'stop'
      : goal.state === 'paused' && goal.turns < goal.limit ? 'resume' : '';
    if (command) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = command === 'stop' ? '暂停' : '恢复';
      button.addEventListener('click', () => {
        if (assistantSubmit.disabled) return;
        assistantInput.value = '/goal ' + command;
        assistantForm.requestSubmit();
      });
      goalStatus.append(' ', button);
    }
  }

  function appendStoredChatMessage(container, message) {
    const node = document.createElement('div');
    node.className = message.role === 'user' ? 'question' : 'reply';
    if (message.agent === 'zhizhi-history') {
      node.style.whiteSpace = 'pre-wrap';
      node.textContent = message.text;
    } else if (message.role === 'assistant') {
      renderChatAnswer(node, message.text);
      renderChatCitations(node, message.citations);
    } else node.textContent = message.text;
    if (message.role === 'assistant') addChatProgress(node, message.decision?.progress);
    container.append(node);
  }

  function progressList(steps) {
    const list = document.createElement('ol');
    list.className = 'chat-progress-steps';
    for (const step of steps) {
      const item = document.createElement('li');
      item.textContent = step;
      list.append(item);
    }
    return list;
  }

  function showChatActivity(reply, message) {
    const label = document.createElement('span');
    label.className = 'chat-activity-label';
    label.textContent = message;
    reply.replaceChildren(label);
  }

  function addChatProgress(reply, steps) {
    if (!Array.isArray(steps) || !steps.length) return;
    const details = document.createElement('details');
    details.className = 'chat-progress-details';
    const summary = document.createElement('summary');
    summary.textContent = '查看处理过程';
    details.append(summary, progressList(steps));
    reply.prepend(details);
  }

  function followSessionGoal() {
    const token = ++goalPoll;
    const session = currentSession();
    const spaceId = workspaceState?.activeSpace;
    renderGoalStatus(null);
    if (!spaceId || !session) return;
    async function poll() {
      if (token !== goalPoll || currentSession()?.id !== session.id) return;
      const query = new URLSearchParams({ spaceId, sessionId: session.id, cursor: (session.messages || []).length });
      try {
        const response = await fetch(apiUrl('/api/goal?' + query), { credentials: 'same-origin' });
        if (!response.ok) throw new Error('目标状态暂不可用');
        const { goal, messages } = await response.json();
        if (token !== goalPoll || currentSession()?.id !== session.id) return;
        renderGoalStatus(goal);
        if (messages?.length) {
          session.messages ||= [];
          session.messages.push(...messages);
          const container = document.getElementById('assistant-messages');
          for (const message of messages) appendStoredChatMessage(container, message);
          followChatImages(container);
          scheduleChatAtBottom();
        }
        if (goal?.state === 'running') setTimeout(poll, 1500);
      } catch (_) {
        if (token === goalPoll) setTimeout(poll, 5000);
      }
    }
    poll();
  }

  assistantForm.addEventListener('submit', async event => {
    event.preventDefault();
    const question = assistantInput.value.trim();
    if (!question || assistantSubmit.disabled) return;
    assistantSubmit.disabled = true;
    try { await workspaceReady; await ensureSession(); await workspaceQueue; }
    catch (error) { assistantSubmit.disabled = false; workspaceNotice(`会话未准备好：${error.message}`); return; }
    const chatTarget = { spaceId: workspaceState.activeSpace, sessionId: workspaceState.activeSession };
    ++goalPoll;
    const messages = document.getElementById('assistant-messages');
    const user = document.createElement('div');
    user.className = 'question';
    user.textContent = question;
    const reply = document.createElement('div');
    reply.className = 'reply';
    showChatActivity(reply, '正在思考');
    messages.append(user, reply);
    assistantInput.value = '';
    resizeAssistantInput();
    chatUserReadingHistory = false;
    if (document.body.classList.contains('analysis-mode')) scheduleChatAtBottom();
    else messages.scrollTop = messages.scrollHeight;
    let isResearchJob = false;
    const steps = [];
    askAssistant({ question, ...chatTarget }, message => {
      if (typeof message !== 'string') return;
      steps.push(message);
      showChatActivity(reply, message);
      if (reply.isConnected && document.body.classList.contains('analysis-mode')) scheduleChatAtBottom();
    })
      .then(result => {
        if (result.job) {
          isResearchJob = true;
          followResearchJob(result.job, reply, question, chatTarget);
          return;
        }
        if (result.plainText || result.agent === 'zhizhi-history') {
          reply.style.whiteSpace = 'pre-wrap';
          reply.textContent = result.answer;
        } else renderChatAnswer(reply, result.answer);
        renderChatCitations(reply, result.citations);
        addChatProgress(reply, result.decision?.progress);
        if (document.body.classList.contains('analysis-mode')) {
          scheduleChatAtBottom();
          followChatImages(reply);
        }
        const session = currentSession();
        if (!result.control && session && session.id === chatTarget.sessionId) {
          session.messages ||= [];
          if (result.messageCount > session.messages.length + 2) {
            // A goal saved a turn just before the user's message paused it. Fetch both in order.
            user.remove();
            reply.remove();
          } else {
            session.messages.push({ role: 'user', text: question }, { role: 'assistant', text: result.answer || '', citations: result.citations || [], agent: result.agent, decision: result.decision });
          }
        }
      })
      .catch(error => {
        reply.textContent = error.message || '知知暂时不可用。';
        addChatProgress(reply, steps);
      })
      .finally(() => {
        if (!isResearchJob) assistantSubmit.disabled = false;
        if (currentSession()?.id === chatTarget.sessionId) followSessionGoal();
      });
  });
  function currentSpace() {
    return workspaceState?.spaces.find(space => space.id === workspaceState.activeSpace);
  }

  function refreshFieldDiscussion() {
    if (location.hash === '#overview') window.ZhizhiFieldDiscussion.show(currentSpace()?.id);
  }

  function currentSession() {
    return currentSpace()?.sessions.find(session => session.id === workspaceState.activeSession);
  }

  function workspaceNotice(text) {
    const status = document.querySelector('.research-space-status');
    if (status) status.textContent = text;
  }

  function workspaceAction(action, fields = {}) {
    const payload = { action, spaceId: workspaceState?.activeSpace, ...fields };
    const task = workspaceQueue.then(async () => {
      workspaceState = await postJson('/api/workspace', payload);
      renderStoredSidebar();
      renderStoredFiles();
      refreshFieldDiscussion();
      return workspaceState;
    });
    workspaceQueue = task.catch(error => workspaceNotice(`保存失败：${error.message}`));
    return task;
  }

  async function ensureSession() {
    if (!currentSpace()) await workspaceAction('createSpace', { name: '我的研究空间' });
    if (!currentSession()) await workspaceAction('createSession');
  }

  async function persistCurrentSession(extra = {}) {
    if (!workspaceState) return;
    try {
      await ensureSession();
      await workspaceAction('saveSession', { sessionId: workspaceState.activeSession, ...extra });
      workspaceNotice('资料和会话已保存到本机');
    } catch (error) { workspaceNotice(`保存失败：${error.message}`); }
  }

  function restoreStoredSession() {
    const session = currentSession();
    files.clear();
    pdfJob = null;
    for (const entry of currentSpace()?.files || []) {
      if (entry.folder !== '原始资料' || !entry.name.toLowerCase().endsWith('.pdf') || (session?.excludedMaterials || []).includes(entry.name)) continue;
      const bytes = Uint8Array.from(atob(entry.data), char => char.charCodeAt(0));
      const file = new File([bytes], entry.name, { type: 'application/pdf', lastModified: 0 });
      files.set(`${file.name}:${file.size}:0`, file);
    }
    currentReport = session?.report || null;
    const messages = document.getElementById('assistant-messages');
    messages.replaceChildren();
    const storedMessages = session?.messages || [];
    for (const message of storedMessages) appendStoredChatMessage(messages, message);
    chatUserReadingHistory = false;
    scheduleChatAtBottom();
    followChatImages(messages);
    restoreActiveResearchJob();
    followPdfAnalysis();
    followSessionGoal();
    renderFiles();
    renderAnalysisResults();
    refreshMaterialBar();
    refreshFieldDiscussion();
  }

  async function restoreActiveResearchJob() {
    const target = { spaceId: workspaceState?.activeSpace, sessionId: workspaceState?.activeSession };
    if (!target.spaceId || !target.sessionId) return;
    assistantSubmit.disabled = false;
    try {
      const query = '?spaceId=' + encodeURIComponent(target.spaceId) + '&sessionId=' + encodeURIComponent(target.sessionId);
      const response = await fetch(apiUrl('/api/research/active' + query), { credentials: 'same-origin' });
      if (!response.ok) return;
      const { job } = await response.json();
      if (!job || workspaceState.activeSpace !== target.spaceId || workspaceState.activeSession !== target.sessionId) return;
      const messages = document.getElementById('assistant-messages');
      if (messages.querySelector('.research-progress')) return;
      const reply = document.createElement('div');
      reply.className = 'reply';
      messages.append(reply);
      const follower = researchJobFollowers.get(job.id);
      if (follower) follower.attach(reply);
      else followResearchJob(job, reply, job.question || '', target);
      assistantSubmit.disabled = true;
      scheduleChatAtBottom();
    } catch (_) { /* A disconnected progress endpoint must not block regular chat. */ }
  }

  function renderStoredSidebar() {
    const sidebar = document.querySelector('.research-sidebar');
    if (!sidebar || !workspaceState) return;
    const trigger = sidebar.querySelector('.research-space-trigger');
    trigger.querySelector('strong').textContent = currentSpace()?.name || '选择研究空间';
    const menu = sidebar.querySelector('.research-space-menu');
    menu.replaceChildren();
    for (const space of workspaceState.spaces) {
      const button = document.createElement('button');
      button.className = `research-space-option${space.id === workspaceState.activeSpace ? ' active' : ''}`;
      button.textContent = space.name;
      button.onclick = async () => {
        if (analysisBusy) return workspaceNotice('分析期间请等待完成后切换空间');
        await workspaceAction('selectSpace', { spaceId: space.id });
        menu.hidden = true;
        trigger.setAttribute('aria-expanded', 'false');
        restoreStoredSession();
      };
      menu.append(button);
    }
    const create = document.createElement('button');
    create.className = 'research-space-option research-space-create';
    create.textContent = '＋ 新建研究空间';
    create.onclick = async () => {
      if (analysisBusy) return;
      const name = window.prompt('研究空间名称');
      if (!name?.trim()) return;
      await workspaceAction('createSpace', { name: name.trim() });
      await workspaceAction('createSession');
      restoreStoredSession();
    };
    menu.append(create);
    const history = sidebar.querySelector('.research-history-list');
    history.replaceChildren();
    const allSessions = currentSpace()?.sessions || [];
    const activeSessions = allSessions.filter(session => !session.archived)
      .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)));
    const archivedSessions = allSessions.filter(session => session.archived);
    const sessionRow = (session, archived = false) => {
      const row = document.createElement('div');
      row.className = `research-history-row${session.id === workspaceState.activeSession ? ' active' : ''}`;
      const open = document.createElement('button');
      open.type = 'button';
      open.className = 'research-history-item';
      open.textContent = session.title;
      open.title = session.title;
      open.onclick = async () => {
        if (analysisBusy) return workspaceNotice('分析期间请等待完成后切换会话');
        try {
          if (archived) await workspaceAction('unarchiveSession', { sessionId: session.id });
          else await workspaceAction('selectSession', { sessionId: session.id });
          restoreStoredSession();
          navigate('chat');
        } catch (error) { workspaceNotice(`切换会话失败：${error.message}`); }
      };
      row.append(open);
      if (!archived) {
        const pin = document.createElement('button');
        pin.type = 'button';
        pin.className = `research-history-icon${session.pinned ? ' is-pinned' : ''}`;
        pin.title = session.pinned ? '取消置顶' : '置顶会话';
        pin.setAttribute('aria-label', `${session.pinned ? '取消置顶' : '置顶'} ${session.title}`);
        pin.setAttribute('aria-pressed', String(Boolean(session.pinned)));
        pin.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m8 3 8 2-1.5 4 3.5 3.5v2l-5 1-2.5 5-1.5-1.5L8 14l-5-1v-2l4-3.5L8 3Z"/><path d="m3 21 6-6"/></svg>';
        pin.onclick = async () => {
          if (analysisBusy) return workspaceNotice('分析期间请等待完成后操作会话');
          try { await workspaceAction('pinSession', { sessionId: session.id, pinned: !session.pinned }); }
          catch (error) { workspaceNotice(`置顶失败：${error.message}`); }
        };
        row.append(pin);
      }
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'research-history-icon research-history-more';
      more.title = '更多操作';
      more.setAttribute('aria-label', `${session.title} 更多操作`);
      more.setAttribute('aria-expanded', 'false');
      more.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="5" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="12" cy="19" r="1.5"/></svg>';
      const menu = document.createElement('div');
      menu.className = 'research-history-menu';
      menu.hidden = true;
      more.onclick = () => {
        const willOpen = menu.hidden;
        for (const other of history.querySelectorAll('.research-history-menu')) other.hidden = true;
        for (const button of history.querySelectorAll('.research-history-more')) button.setAttribute('aria-expanded', 'false');
        menu.hidden = !willOpen;
        more.setAttribute('aria-expanded', String(!menu.hidden));
      };
      const addAction = (label, action) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = label;
        button.onclick = async () => {
          menu.hidden = true;
          more.setAttribute('aria-expanded', 'false');
          if (analysisBusy) return workspaceNotice('分析期间请等待完成后操作会话');
          try {
            const wasActive = session.id === workspaceState.activeSession;
            if (action === 'renameSession') {
              const title = window.prompt('重命名会话', session.title);
              if (title === null || !title.trim()) return;
              await workspaceAction(action, { sessionId: session.id, title: title.trim() });
            } else if (action === 'deleteSession') {
              if (!window.confirm(`确定删除“${session.title}”？删除后无法恢复。`)) return;
              await workspaceAction(action, { sessionId: session.id });
            } else {
              await workspaceAction(action, { sessionId: session.id });
            }
            if (wasActive || action === 'unarchiveSession') restoreStoredSession();
          } catch (error) { workspaceNotice(`${label}失败：${error.message}`); }
        };
        menu.append(button);
      };
      addAction('重命名', 'renameSession');
      addAction('删除', 'deleteSession');
      addAction(archived ? '恢复' : '归档', archived ? 'unarchiveSession' : 'archiveSession');
      row.append(more, menu);
      return row;
    };
    for (const session of activeSessions) history.append(sessionRow(session));
    const createSession = document.createElement('button');
    createSession.className = 'research-history-item research-new-chat';
    createSession.textContent = '＋ 新建当前会话';
    createSession.onclick = async () => {
      if (analysisBusy) return;
      const title = window.prompt('会话名称', '新建研究对话');
      if (!title?.trim()) return;
      if (!currentSpace()) await workspaceAction('createSpace', { name: '我的研究空间' });
      await workspaceAction('createSession', { title: title.trim() });
      restoreStoredSession();
    };
    history.append(createSession);
    if (archivedSessions.length) {
      const archived = document.createElement('details');
      archived.className = 'research-archived-sessions';
      const summary = document.createElement('summary');
      summary.textContent = `已归档会话（${archivedSessions.length}）`;
      archived.append(summary);
      for (const session of archivedSessions) archived.append(sessionRow(session, true));
      history.append(archived);
    }
  }

  document.addEventListener('click', event => {
    if (event.target.closest('.research-history-row')) return;
    document.querySelectorAll('.research-history-menu').forEach(menu => { menu.hidden = true; });
    document.querySelectorAll('.research-history-more').forEach(button => button.setAttribute('aria-expanded', 'false'));
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    document.querySelectorAll('.research-history-menu').forEach(menu => { menu.hidden = true; });
    document.querySelectorAll('.research-history-more').forEach(button => button.setAttribute('aria-expanded', 'false'));
  });

  async function storeWorkspaceFile(file, folder = '原始资料') {
    await ensureSession();
    const data = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = reject;
      reader.onload = () => resolve(String(reader.result).split(',')[1]);
      reader.readAsDataURL(file);
    });
    await workspaceAction('addFile', { name: file.name, folder, data });
    if (folder === '原始资料' && file.name.toLowerCase().endsWith('.pdf')) {
      const excluded = (currentSession()?.excludedMaterials || []).filter(name => name !== file.name);
      await workspaceAction('saveSession', { sessionId: workspaceState.activeSession, excludedMaterials: excluded });
      files.set(`${file.name}:${file.size}:${file.lastModified}`, file);
      renderFiles();
    }
  }

  function setParseProgress(message, state = 'working', percent = null) {
    analysisHint.textContent = message;
    workspaceNotice(message);
    if (parseStatus) {
      parseStatus.hidden = false;
      parseStatus.dataset.state = state;
      parseStatus.querySelector('span').textContent = message;
      const bar = parseStatus.querySelector('progress');
      bar.hidden = state !== 'working';
      if (percent === null) bar.removeAttribute('value');
      else bar.value = percent;
      renderPaperProgress();
    }
  }

  function generatedResearchFiles() {
    const output = [];
    const urls = new Set();
    const materialNames = new Set([...files.values()].map(file => file.name));
    function add(name, preview, url, previewText = false) {
      if (url && (!/^\/api\/(?:parsed\/|pdf-analysis\/log\?batch=[0-9a-f]{32}&paper=(?:[1-9]|10)$)/.test(url)
          || urls.has(url))) return;
      if (url) urls.add(url);
      output.push({ name, path: `产出文件 / ${name}`, preview, url,
        previewUrl: previewText ? url : null, evidence: '当前会话生成的文件 · 右键可下载' });
    }
    for (const paper of currentReport?.documents || []) {
      if (!paper.parsedDocument) continue;
      const name = String(paper.title || '论文').slice(0, 70);
      const analysis = paper.organizedAnalysis;
      if (analysis?.sections?.length) {
        const summary = analysis.sections.map(section => {
          const points = (section.guidedPoints || []).map(point => {
            const pages = [...new Set((point.references || []).map(ref => ref.page).filter(Boolean))];
            return [`### ${point.heading}`, point.observation, point.interpretation,
              point.nextCheck && `接下来核对：${point.nextCheck}`,
              pages.length ? `原文出处：PDF 第 ${pages.join('、')} 页` : ''].filter(Boolean).join('\n\n');
          });
          return [`## ${section.title}`, section.text, ...points].filter(Boolean).join('\n\n');
        });
        add(`${name} · 论文精读.md`, [`# ${paper.title}`, ...summary].join('\n\n'));
      }
      if (analysis?.url) add(`${name} · 整理结果.json`, '正在加载结构化整理结果…', analysis.url, true);
      if (paper.parsedDocument.packageUrl) add(`${name} · 解析包.zip`, '包含 PDF 正文、结构化数据及可用图表，右键可下载。', paper.parsedDocument.packageUrl);
      if (paper.analysisLogUrl) add(`${name} · 解析日志.log`, '正在加载解析日志…', paper.analysisLogUrl, true);
    }
    for (const paper of pdfJob?.papers || []) {
      if (!materialNames.has(paper.name)) continue;
      if (paper.packageUrl) add(`${paper.name} · 解析包.zip`, '包含 PDF 正文、结构化数据及可用图表，右键可下载。', paper.packageUrl);
      if (paper.logUrl) add(`${paper.name} · 解析日志.log`, '正在加载解析日志…', paper.logUrl, true);
    }
    return output;
  }

  function renderStoredFiles() {
    if (!researchWorkspace || !workspaceState) return;
    const space = currentSpace();
    const tree = researchWorkspace.querySelector('.research-space-tree');
    tree.replaceChildren();
    const folders = new Set(['原始资料', '产出文件', ...(space?.folders || []), ...(space?.files || []).map(file => file.folder)]);
    const generated = generatedResearchFiles();
    let firstFile;
    function addFileRow(group, file) {
      firstFile ||= file;
      const row = document.createElement('button');
      row.className = 'research-space-file';
      row.textContent = `▤ ${file.name}`;
      row.title = file.path;
      row.onclick = () => openResearchFile(file);
      row.oncontextmenu = event => showResearchContextMenu(event, file);
      group.append(row);
    }
    for (const folder of folders) {
      const heading = document.createElement('button');
      heading.className = 'research-space-folder';
      heading.textContent = `⌄ ${folder}`;
      const group = document.createElement('div');
      group.className = 'research-space-group';
      heading.onclick = () => { group.hidden = !group.hidden; heading.textContent = `${group.hidden ? '›' : '⌄'} ${folder}`; };
      for (const entry of (space?.files || []).filter(file => file.folder === folder)) {
        const binary = atob(entry.data);
        const preview = /\.(md|json|txt|py|js|css|html|csv)$/i.test(entry.name) ? new TextDecoder().decode(Uint8Array.from(binary, char => char.charCodeAt(0))) : `文件大小：${entry.size} 字节。右键可下载。`;
        const imageData = /\.(png|jpe?g|webp)$/i.test(entry.name) ? `data:image/${entry.name.toLowerCase().endsWith('.png') ? 'png' : entry.name.toLowerCase().endsWith('.webp') ? 'webp' : 'jpeg'};base64,${entry.data}` : null;
        const file = { id: entry.id, name: entry.name, path: `${folder} / ${entry.name}`, url: `/api/workspace/file?id=${entry.id}`, preview, imageData, evidence: '已保存到当前研究空间' };
        addFileRow(group, file);
      }
      if (folder === '产出文件') {
        for (const file of generated) addFileRow(group, file);
        if (!group.children.length) {
          const empty = document.createElement('p');
          empty.className = 'research-output-empty';
          empty.textContent = '开始分析后，报告和解析日志会出现在这里。';
          group.append(empty);
        }
      }
      tree.append(heading, group);
    }
    openResearchFile(firstFile || { path: '研究空间', preview: '上传文件后可在这里预览；右键文件可以下载。', evidence: '研究空间已连接本机存储' });
  }

  async function initializeWorkspaceStore() {
    try {
      const response = await fetch(apiUrl('/api/workspace'));
      if (!response.ok) throw new Error('研究空间存储服务未启动，请重启后端');
      workspaceState = await response.json();
      if (!workspaceState.spaces.length && reportHistory.length) {
        await workspaceAction('createSpace', { name: '历史研究' });
        for (const entry of [...reportHistory].reverse()) {
          await workspaceAction('createSession', { title: entry.title });
          await workspaceAction('saveSession', { sessionId: workspaceState.activeSession, report: entry.report });
        }
      }
      await ensureSession();
      renderStoredSidebar();
      restoreStoredSession();
      const replaceAction = (selector, handler) => {
        const old = researchWorkspace.querySelector(selector);
        const replacement = old.cloneNode(true);
        old.replaceWith(replacement);
        replacement.onclick = handler;
      };
      replaceAction('[data-space-new-file]', async () => {
        const input = document.createElement('input');
        input.type = 'file';
        input.multiple = true;
        input.onchange = async () => {
          await uploadAndAnalyze([...input.files]);
        };
        input.click();
      });
      replaceAction('[data-space-new-folder]', async () => {
        const name = window.prompt('新建文件夹名称');
        if (name?.trim()) await workspaceAction('createFolder', { name: name.trim() });
      });
      replaceAction('[data-space-refresh]', async () => {
        const response = await fetch(apiUrl('/api/workspace'));
        workspaceState = await response.json();
        renderStoredSidebar();
        renderStoredFiles();
      });
      workspaceNotice('研究空间已连接：资料和会话自动保存到本机');
    } catch (error) { workspaceNotice(error.message); }
  }
  const workspaceReady = window.ZhizhiAuth.ready.then(user => {
    currentUser = user;
    loadUserStorage();
    restoreLastSearch();
    renderSearch();
    renderLibrary();
    renderAnalysisPaperList();
    renderProjects();
    return initializeWorkspaceStore();
  });
  renderAnalysisResults();
  renderProjects();
})();
