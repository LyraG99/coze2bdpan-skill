/** popup：识别工作流、刷新页面、导出中间 JSON、生成 AI 指令。 */
(function () {
  const $ = (id) => document.getElementById(id);
  let currentTabId = null;
  let refreshSequence = 0;
  let lastExport = null;

  function send(command, extra) {
    if (currentTabId === null) return Promise.resolve(null);
    return new Promise((resolve) => {
      chrome.tabs.sendMessage(
        currentTabId,
        Object.assign({ target: 'coze-migrator', command }, extra || {}),
        (resp) => resolve(chrome.runtime.lastError ? null : resp));
    });
  }

  function filenameId(value) {
    return (value || 'unknown').replace(/[^a-zA-Z0-9_-]/g, '-').slice(0, 64);
  }

  function esc(text) {
    return String(text).replace(/[&<>"]/g, (c) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  }

  function download(filename, content, mime) {
    const blob = new Blob([content], { type: mime || 'application/octet-stream' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }

  function isCozePage(address) {
    try {
      const url = new URL(address);
      return url.protocol === 'https:' && /(^|\.)coze\.(cn|com)$/.test(url.hostname);
    } catch {
      return false;
    }
  }

  /** kind: idle | loading | ok | warn | error；html 为可信的静态文案。 */
  function setStatus(kind, html) {
    const status = document.createElement('div');
    status.className = 'status ' + kind;
    const body = document.createElement('div');
    body.className = 'body';
    body.innerHTML = html;
    const dot = document.createElement('span');
    dot.className = 'dot';
    status.append(dot, body);
    $('status-list').replaceChildren(status);
    return body;
  }

  function setActions(enabled) {
    $('btn-export').disabled = !enabled;
    $('btn-prompt').disabled = !enabled;
  }

  function showResult(html) {
    const box = $('result');
    box.hidden = false;
    box.innerHTML = html;
    return box;
  }

  async function refresh() {
    const sequence = ++refreshSequence;
    currentTabId = null;
    $('banner').replaceChildren();
    $('btn-reload').disabled = true;
    setActions(false);

    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (sequence !== refreshSequence) return;
    if (!isCozePage(tab?.url)) {
      setStatus('idle', '请在扣子（coze.cn / coze.com）的工作流编辑页打开本插件。');
      return;
    }
    currentTabId = tab.id;
    $('btn-reload').disabled = false;
    const status = await send('getStatus');
    if (sequence !== refreshSequence) return;
    if (!status) {
      setStatus('error', '插件还没有接入当前页面，通常是页面在安装或更新插件之前就已打开。点右上角「刷新页面」即可。');
      return;
    }

    if (status.versionMismatches.length > 0) {
      $('banner').innerHTML = '<div class="card alert"><b>编辑器格式无法识别，已停止导出</b><ul>' +
        status.versionMismatches.map((m) =>
          `<li>${esc(m.url)}<br>${esc(m.reason)}（发现 ${m.nodesFound} 个节点）</li>`).join('') +
        '</ul>扣子编辑器可能已改版，请截图反馈给维护者。</div>';
    }

    if (status.candidates.length === 0) {
      if (status.versionMismatches.length > 0) {
        setStatus('error', '已截获工作流，但格式无法识别，见上方说明。');
        return;
      }
      setStatus('loading', '正在等待工作流加载…<div class="muted">长时间没有结果时，点右上角「刷新页面」。</div>');
      waitForCapture(sequence);
      return;
    }

    const count = status.candidates.length;
    setStatus('ok', count === 1 ? '已识别到工作流' : `已识别到 ${count} 个工作流，请选择要导出的一个`);
    const select = document.createElement('select');
    select.id = 'candidate';
    for (const candidate of status.candidates) {
      const identity = candidate.workflowId || candidate.url;
      const text = [identity, candidate.nodeCount + ' 节点', candidate.edgeCount + ' 连线'].join(' · ');
      select.add(new Option(text, String(candidate.index)));
    }
    const preferred = status.candidates.findLast((c) => String(c.workflowId) === status.workflowIdFromPage);
    select.value = (preferred || status.candidates[count - 1]).index;
    $('status-list').append(select);
    setActions(status.versionMismatches.length === 0);
  }

  async function waitForCapture(sequence) {
    while (sequence === refreshSequence) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      if (sequence !== refreshSequence) return;
      const status = await send('getStatus');
      if (status && (status.candidates.length || status.versionMismatches.length)) {
        if (sequence === refreshSequence) refresh();
        return;
      }
    }
  }

  async function reloadPage() {
    const tabId = currentTabId;
    if (tabId === null) return;
    const sequence = ++refreshSequence;
    lastExport = null;
    $('result').hidden = true;
    $('banner').replaceChildren();
    setActions(false);
    setStatus('loading', '正在刷新页面并重新识别工作流…');
    await chrome.tabs.reload(tabId);
    currentTabId = tabId;
    waitForCapture(sequence);
  }

  async function exportSelected() {
    const sequence = refreshSequence;
    const index = Number($('candidate').value);
    const resp = await send('export', { index });
    if (sequence !== refreshSequence) return null;
    if (!resp || !resp.ok) {
      showResult(`<span class="error">${esc((resp && resp.reason) || '导出失败')}</span>`);
      return null;
    }
    const data = resp.data;
    const workflowId = filenameId(data.source_workflow_id);
    const stamp = data.captured_at.replace(/[^a-zA-Z0-9_-]/g, '-').slice(0, 40);
    const filename = ['coze-intermediate', workflowId, stamp].join('-') + '.json';
    download(filename, JSON.stringify(data, null, 2), 'application/json');
    lastExport = { index, filename, data };
    return lastExport;
  }

  function exportSummary(entry) {
    const data = entry.data;
    const unsupported = (data.capture && data.capture.unsupported_node_types) || [];
    const warnings = data.capture_warnings || [];
    let html = `<div class="ok">已下载 <code>${esc(entry.filename)}</code></div>`;
    html += `<div class="muted">${data.nodes.length} 个节点 · ${data.edges.length} 条连线 · ` +
      `${data.plugins.length} 个插件 · ${data.knowledge.length} 个知识库引用</div>`;
    if (unsupported.length > 0) {
      html += `<div class="warn">未识别的节点类型（转换时会列为待复核）：<code>${esc(unsupported.join(', '))}</code></div>`;
    }
    if (warnings.length > 0) {
      html += `<div class="warn">注意：<ul>${warnings.map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>`;
    }
    return html;
  }

  $('btn-reload').addEventListener('click', reloadPage);

  $('btn-export').addEventListener('click', async () => {
    const entry = await exportSelected();
    if (!entry) return;
    showResult(exportSummary(entry) +
      '<div class="muted">下一步：点「生成 AI 指令」复制提示词，连同这个 JSON 一起发给 AI。</div>');
  });

  $('btn-prompt').addEventListener('click', async () => {
    const index = Number($('candidate').value);
    const entry = lastExport && lastExport.index === index ? lastExport : await exportSelected();
    if (!entry) return;
    const prompt = cozePrompts.migrationPrompt(entry.data.name || entry.data.source_workflow_id, entry.filename);
    const box = showResult(exportSummary(entry));
    const area = document.createElement('textarea');
    area.readOnly = true;
    area.value = prompt;
    const note = document.createElement('div');
    box.append(note, area);
    try {
      await navigator.clipboard.writeText(prompt);
      note.className = 'ok';
      note.textContent = 'AI 指令已复制。把它粘贴给 AI，并附上刚下载的 JSON 文件。';
    } catch {
      note.className = 'warn';
      note.textContent = '无法自动复制，请手动复制下面的指令。';
      area.select();
    }
  });

  $('version').textContent = 'v' + chrome.runtime.getManifest().version;
  setStatus('loading', '正在读取页面状态…');
  refresh();
})();
