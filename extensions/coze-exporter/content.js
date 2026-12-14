/**
 * 隔离世界 content script：
 *  1. 接收主世界 interceptor.js 发来的候选/版本不匹配事件；
 *  2. 响应 popup 的状态查询与导出请求（归一化中间 JSON）。
 */
(function () {
  const MESSAGE_SOURCE = 'coze-migrator-main';
  const state = {ready: false, revision: 0, results: new Map()};

  // Keep the isolated listener independent of the main-world capture script.
  // The main world tracks the same navigation events for in-flight responses.
  window.navigation?.addEventListener('currententrychange', () => {
    state.revision += 1;
    state.results.clear();
  });

  function pageWorkflowId() {
    const match = location.pathname.match(/workflow[s]?\/(\d{6,})/i)
      || location.search.match(/[?&]workflow[_-]?id=(\d{6,})(?:&|$)/i);
    return match ? match[1] : '';
  }

  window.addEventListener('message', (event) => {
    if (event.source !== window || event.origin !== location.origin) return;
    const data = event.data;
    if (!data || data.source !== MESSAGE_SOURCE) return;
    if (data.type === 'interceptor-ready') {
      state.ready = true;
      return;
    }
    if (data.type !== 'workflow-candidate' && data.type !== 'version-mismatch') return;
    const payload = data.payload;
    if (!payload || payload.navigationRevision !== state.revision
        || payload.pageWorkflowId !== pageWorkflowId()
        || typeof payload.url !== 'string' || !Number.isSafeInteger(payload.requestOrder)) return;
    const incoming = payload.data;
    if (data.type === 'workflow-candidate' && (!incoming || typeof incoming.source_workflow_id !== 'string'
        || !Array.isArray(incoming.nodes) || !Array.isArray(incoming.edges))) return;
    const last = state.results.get(payload.url);
    if (last && payload.requestOrder <= last.requestOrder) return;
    state.results.delete(payload.url);
    state.results.set(payload.url, {...payload, data: data.type === 'workflow-candidate' ? incoming : undefined});
    if (state.results.size > 10) state.results.delete(state.results.keys().next().value);
  });

  window.dispatchEvent(new Event('coze-migrator-isolated-ready'));

  function currentResults(workflowId) {
    return [...state.results.values()].filter((item) => item.pageWorkflowId === workflowId);
  }

  chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    if (!request || request.target !== "coze-migrator") return false;

    if (request.command === "getStatus") {
      const workflowId = pageWorkflowId();
      const results = currentResults(workflowId);
      sendResponse({
        ready: state.ready,
        candidates: results.filter((item) => item.data && (!workflowId || item.data.source_workflow_id === workflowId))
          .map((c) => ({
            index: c.requestOrder,
            url: c.url,
            workflowId: c.data.source_workflow_id,
            via: c.data.capture?.via,
            at: c.data.captured_at,
            nodeCount: c.data.nodes.length,
            edgeCount: c.data.edges.length,
          })),
        versionMismatches: results.filter((item) => !item.data)
          .map(({url, reason, nodesFound}) => ({url, reason, nodesFound})),
        workflowIdFromPage: workflowId,
      });
      return false;
    }

    if (request.command === "export") {
      const id = pageWorkflowId();
      const results = currentResults(id);
      if (results.some((item) => !item.data)) {
        sendResponse({ ok: false, reason: '检测到接口结构不一致，请点插件右上角「刷新页面」后重试' });
        return false;
      }
      const candidate = results.find((item) => item.requestOrder === request.index);
      if (!candidate) {
        sendResponse({ ok: false, reason: "候选已更新，请重新打开插件面板并选择工作流" });
        return false;
      }
      if (id && candidate.data.source_workflow_id !== id) {
        sendResponse({ok: false, reason: '所选工作流与当前页面不一致，请点插件右上角「刷新页面」后重试', halted: true});
        return false;
      }
      sendResponse({ok: true, data: candidate.data});
      return false;
    }

    return false;
  });
})();
