(() => {
  'use strict';
  function appendChatInline(node, value) {
    const source = String(value || '');
    const pattern = /\*\*([^*]+)\*\*|`([^`]+)`/g;
    let start = 0;
    for (const match of source.matchAll(pattern)) {
      node.append(document.createTextNode(source.slice(start, match.index)));
      const marked = document.createElement(match[1] ? 'strong' : 'code');
      marked.textContent = match[1] || match[2];
      node.append(marked);
      start = match.index + match[0].length;
    }
    node.append(document.createTextNode(source.slice(start)));
  }
  function renderChatAnswer(node, value) {
    node.replaceChildren();
    const source = String(value || '当前没有找到可用回答。').replace(/\r\n?/g, '\n')
      .replace(/([^\n])\s+(#{2,3})\s+/g, '$1\n\n$2 ');
    let paragraph = [];
    let list = null;
    let nestedList = null;
    let lastListItem = null;
    const flush = () => {
      if (!paragraph.length) return;
      const p = document.createElement('p');
      appendChatInline(p, paragraph.join(' '));
      node.append(p);
      paragraph = [];
    };
    const lines = source.split('\n');
    const cells = line => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
    for (let lineIndex = 0; lineIndex < lines.length; lineIndex++) {
      const rawLine = lines[lineIndex];
      const line = rawLine.trim();
      if (!line) { flush(); list = null; nestedList = null; lastListItem = null; continue; }
      const separator = lines[lineIndex + 1]?.trim() || '';
      if (line.includes('|') && separator.includes('|') &&
          cells(separator).every(cell => /^:?-{3,}:?$/.test(cell)) &&
          cells(line).length === cells(separator).length) {
        flush(); list = null; nestedList = null; lastListItem = null;
        const wrap = document.createElement('div');
        wrap.className = 'chat-table-wrap';
        const table = document.createElement('table');
        const head = document.createElement('thead');
        const headRow = document.createElement('tr');
        for (const value of cells(line)) {
          const cell = document.createElement('th');
          appendChatInline(cell, value);
          headRow.append(cell);
        }
        head.append(headRow);
        const body = document.createElement('tbody');
        lineIndex++;
        while (lineIndex + 1 < lines.length && lines[lineIndex + 1].includes('|') &&
               cells(lines[lineIndex + 1]).length === headRow.children.length) {
          const values = cells(lines[++lineIndex]);
          const row = document.createElement('tr');
          for (const value of values) {
            const cell = document.createElement('td');
            appendChatInline(cell, value);
            row.append(cell);
          }
          body.append(row);
        }
        table.append(head, body);
        wrap.append(table);
        node.append(wrap);
        continue;
      }
      const heading = line.match(/^#{1,3}\s+(.+)$/);
      const bullet = line.match(/^[-*]\s+(.+)$/);
      const numbered = line.match(/^\d+[.)]\s+(.+)$/);
      if (heading) {
        flush(); list = null; nestedList = null; lastListItem = null;
        const h = document.createElement('h3');
        appendChatInline(h, heading[1]);
        node.append(h);
      } else if (bullet || numbered) {
        flush();
        const tag = numbered ? 'ol' : 'ul';
        const isNested = /^\s{2,}(?:[-*]|\d+[.)])\s/.test(rawLine) && lastListItem;
        let target;
        if (isNested) {
          if (!nestedList || nestedList.tagName.toLowerCase() !== tag) {
            nestedList = document.createElement(tag);
            lastListItem.append(nestedList);
          }
          target = nestedList;
        } else {
          if (!list || list.tagName.toLowerCase() !== tag) {
            list = document.createElement(tag);
            node.append(list);
          }
          target = list;
          nestedList = null;
        }
        const item = document.createElement('li');
        appendChatInline(item, (bullet || numbered)[1]);
        target.append(item);
        if (!isNested) lastListItem = item;
      } else if (/^---+$/.test(line)) {
        flush(); list = null; nestedList = null; lastListItem = null; node.append(document.createElement('hr'));
      } else {
        list = null; nestedList = null; lastListItem = null;
        paragraph.push(line);
      }
    }
    flush();
  }
  window.ZhizhiChatRenderer = {renderChatAnswer};
})();

