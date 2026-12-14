/**
 * 主世界（MAIN world）网络层拦截器。
 *
 * 在页面脚本之前注入，包装 fetch 与 XMLHttpRequest，截获扣子编辑器
 * 加载工作流定义的接口响应。只读响应体，不修改任何请求，不读取 Cookie。
 *
 * 只检查已知 Coze 域下工作流路径的结构化响应。
 *
 * 版本检测：URL 命中但字段形态不匹配 → 记录「版本不匹配」错误并停报，
 * 不默默抓错（编辑器改版时用户能立刻看到红色告警，而不是拿到坏数据）。
 *
 * 与隔离世界 content.js 的桥接：window.postMessage，source 固定为
 * "coze-migrator-main"，content.js 只认这个 source。
 */
(() => {
  if (window.__cozeMigratorMainInjected) return;
  window.__cozeMigratorMainInjected = true;

  const MESSAGE_SOURCE = "coze-migrator-main";

  // 候选接口路径：扣子编辑器加载/保存工作流定义的接口都带 workflow 字样。
  // 先按主机和路径缩小范围，再检查已知字段。
  const CANDIDATE_URL_RE = /workflow|work_flow|flow_canvas/i;
  const CANVAS_PATH = '/api/workflow_api/canvas';
  const DEPENDENCY_TREE_PATH = '/api/workflow_api/dependency_tree';

  // 编辑器版本指纹：抓到的 URL 形态已知但字段缺失时记入错误。
  const MAX_RESPONSE_BYTES = 10 * 1024 * 1024;
  const EXPECTED_NODE_FIELDS = [['id', 'node_id', 'key'], ['type', 'node_type']];
  const parser = window.__cozeMigrator;
  let requestSequence = 0;

  function requestScope() {
    return {navigationRevision: parser.navigationRevision(), address: location.href,
      pageWorkflowId: parser.pageWorkflowId(location), requestOrder: ++requestSequence};
  }

  function stillOnPage(scope) {
    return scope.navigationRevision === parser.navigationRevision() && scope.address === location.href;
  }

  function candidatePath(input) {
    if (typeof input !== 'string' && !(input instanceof URL)) return '';
    try {
      const url = new URL(input, location.href);
      const pathname = url.pathname.replace(/\/$/, '');
      // Dependency nodes describe workflow references rather than executable canvas nodes.
      if (pathname === DEPENDENCY_TREE_PATH) return '';
      if (url.protocol === 'https:' && /(^|\.)coze\.(cn|com)$/.test(url.hostname)
          && CANDIDATE_URL_RE.test(pathname)) return pathname;
    } catch (error) { /* Ignore invalid or foreign URLs. */ }
    return '';
  }

  function post(type, payload, scope) {
    try {
      if (scope) {
        const {navigationRevision, pageWorkflowId, requestOrder} = scope;
        payload = {...payload, navigationRevision, pageWorkflowId, requestOrder};
      }
      window.postMessage({ source: MESSAGE_SOURCE, type, payload }, location.origin);
    } catch (err) {
      // 页面 CSP 极端情况下 postMessage 可能失败；此时无能为力，静默跳过。
    }
  }

  function inspectCanvasResponse(json) {
    const workflow = json?.data?.workflow;
    if (json?.code !== 0 || !workflow || typeof workflow.workflow_id !== 'string' || !workflow.workflow_id.trim()) {
      throw new Error('画布接口未返回可确认的工作流，请在编辑器检查该工作流是否已加载');
    }
    if (workflow.flow_mode !== undefined && !Number.isSafeInteger(workflow.flow_mode)) {
      throw new Error('画布模式字段格式变化');
    }
    if (typeof workflow.schema_json !== 'string') {
      throw new Error('画布接口缺少 schema_json 字符串');
    }
    let graph;
    try {
      graph = JSON.parse(workflow.schema_json);
    } catch {
      throw new Error('画布 schema_json 不是有效 JSON');
    }
    if (!graph || !Array.isArray(graph.nodes) || !graph.nodes.length || !Array.isArray(graph.edges)) {
      throw new Error('画布缺少节点或连线数组');
    }
    return {match: true, body: workflow, nodes: graph.nodes, edges: graph.edges,
      versions: graph.versions, flowMode: workflow.flow_mode ?? 0, format: 'coze-studio-canvas-v1'};
  }

  function inspectWorkflowShape(json) {
    if (!json || typeof json !== "object") return { match: false };
    // 常见包裹：{data: {...}} / {data: {workflow: {...}}} / {result: {...}}
    const candidates = [json, json.data, json.result,
      json.data && json.data.workflow, json.data && json.data.data];
    for (const body of candidates) {
      if (!body || typeof body !== "object") continue;
      const nodes = body.nodes || body.node_list ||
        (body.schema && (body.schema.nodes || body.schema.node_list));
      if (nodes == null) continue;
      if (!Array.isArray(nodes) || nodes.length === 0) {
        return {match: false, versionMismatch: true, reason: '节点列表为空或格式变化', nodesFound: 0};
      }
      if (nodes.some((node) => !node || typeof node !== 'object' ||
          EXPECTED_NODE_FIELDS.some((aliases) => !aliases.some((key) => Object.hasOwn(node, key))))) {
        return {match: false, versionMismatch: true, reason: '节点缺少 ID 或类型', nodesFound: nodes.length};
      }
      const edges = body.edges ?? body.edge_list ?? body.schema?.edges ?? body.schema?.edge_list;
      if (!Array.isArray(edges) || edges.some((edge) => !edge || typeof edge !== 'object')) {
        return {match: false, versionMismatch: true, reason: '连线字段格式变化', nodesFound: nodes.length};
      }
      return {match: true, body, nodes, edges};
    }
    return { match: false };
  }

  function handleResponse(url, json, scope) {
    if (!url) return;
    const {pageWorkflowId} = scope;
    const isCanvas = url === CANVAS_PATH;
    const responseId = json?.data?.workflow?.workflow_id;
    if (isCanvas && responseId && pageWorkflowId && responseId !== pageWorkflowId) return;
    let shape;
    try {
      shape = isCanvas ? inspectCanvasResponse(json) : inspectWorkflowShape(json);
      if (shape.versionMismatch) throw new Error(shape.reason);
      if (!shape.match) return;
      const data = parser.normalizeCapture({
        ...shape, via: 'url+shape',
        workflowIdFromPage: pageWorkflowId,
        at: new Date().toISOString(),
      });
      post('workflow-candidate', {url, data}, scope);
    } catch (error) {
      post('version-mismatch', {url, reason: String(error.message),
        nodesFound: shape?.nodes?.length ?? shape?.nodesFound ?? 0}, scope);
    }
  }

  function tryParse(text, url, scope) {
    if (!stillOnPage(scope)) return;
    if (text === null || (typeof text === 'string' && text.length > MAX_RESPONSE_BYTES)) {
      if (url === CANVAS_PATH) post('version-mismatch', {url,
        reason: '画布响应超过 10 MiB，请使用工作流文件导入', nodesFound: 0}, scope);
      return;
    }
    if (typeof text !== 'string') return;
    try {
      handleResponse(url, JSON.parse(text), scope);
    } catch {
      if (url === CANVAS_PATH) handleResponse(url, null, scope);
    }
  }

  async function readBounded(response) {
    const reader = response.clone().body?.getReader();
    if (!reader) return '';
    const decoder = new TextDecoder();
    const parts = [];
    let size = 0;
    try {
      while (true) {
        const {done, value} = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > MAX_RESPONSE_BYTES) {
          reader.cancel().catch(() => {});
          return null;
        }
        parts.push(decoder.decode(value, {stream: true}));
      }
      parts.push(decoder.decode());
      return parts.join('');
    } finally {
      reader.releaseLock();
    }
  }

  // ---- fetch 包装 ----
  const originalFetch = window.fetch;
  if (typeof originalFetch === "function") {
    window.fetch = function (...args) {
      const url = candidatePath((() => {
        try {
          const input = args[0];
          return input instanceof Request ? input.url : input;
        } catch (e) { return ""; }
      })());
      const scope = url && requestScope();
      return originalFetch.apply(this, args).then((response) => {
        try {
          if (scope && candidatePath(response.url) === url && stillOnPage(scope)) {
            if (Number(response.headers.get('content-length')) > MAX_RESPONSE_BYTES) {
              tryParse(null, url, scope);
            } else {
              readBounded(response).then((text) => tryParse(text, url, scope)).catch(() => {});
            }
          }
        } catch (err) { /* 不影响页面自身流程 */ }
        return response;
      });
    };
  }

  // ---- XMLHttpRequest 包装 ----
  const OriginalXHR = window.XMLHttpRequest;
  if (typeof OriginalXHR === "function") {
    const xhrRequests = new WeakMap();
    const open = OriginalXHR.prototype.open;
    OriginalXHR.prototype.open = function (method, url, ...rest) {
      xhrRequests.set(this, candidatePath(url));
      return open.call(this, method, url, ...rest);
    };
    const send = OriginalXHR.prototype.send;
    OriginalXHR.prototype.send = function (...args) {
      const url = xhrRequests.get(this);
      if (!url) return send.apply(this, args);
      const scope = requestScope();
      this.addEventListener("load", function () {
        try {
          if (candidatePath(this.responseURL) !== url || !stillOnPage(scope)) return;
          const type = typeof this.responseType === "string" ? this.responseType : "";
          if (type === "" || type === "text") {
            tryParse(this.responseText, url, scope);
          } else if (type === "json" && this.response) {
            tryParse(JSON.stringify(this.response), url, scope);
          }
        } catch (err) { /* 不影响页面自身流程 */ }
      }, {once: true});
      return send.apply(this, args);
    };
  }

  const ready = () => post('interceptor-ready', { at: new Date().toISOString() });
  window.addEventListener('coze-migrator-isolated-ready', ready);
  ready();
})();
