(() => {
  'use strict';
  async function request(base, params, signal) {
    const response = await fetch(`${base}/api/search?${params}`, {signal});
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) throw Object.assign(new Error(data?.error || `HTTP ${response.status}，服务返回异常`), {status: response.status});
    return data;
  }
  async function search(base, params, signal, onProgress = () => {}) {
    const query = new URLSearchParams(params);
    query.set('async', '1');
    const started = await request(base, query, signal);
    if (!started.jobId) return started;
    while (!signal.aborted) {
      const data = await request(base, new URLSearchParams({jobId: started.jobId}), signal);
      if (data.status === 'finished') return {...data.result, jobId: started.jobId};
      if (data.status === 'failed') throw new Error(data.error || '检索失败');
      onProgress(data.progress || {});
      await new Promise(resolve => setTimeout(resolve, 1800));
    }
    throw new DOMException('Search cancelled', 'AbortError');
  }
  const abstracts = (base, jobId, indexes, signal) =>
    request(base, new URLSearchParams({jobId, abstracts: indexes.join(',')}), signal);
  window.ZhizhiTechnicalSearch = {search, abstracts};
})();
