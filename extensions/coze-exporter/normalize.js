/**
 * 归一化层：把截获的原始工作流定义映射为转换器约定的中间 JSON。
 *
 * 中间 JSON schema（与 skills/coze2skill/scripts/convert.py 的 read_intermediate 对齐）：
 *   source_workflow_id: string  源工作流 ID（必填）
 *   captured_at: string         抓取时间戳 ISO8601（必填）
 *   name: string                工作流名称
 *   nodes: [{id, type, name, ...类型特定字段}]（必填）
 *   edges: [{source, target, label?}]
 *   plugins: [{id, name, credential_type?}]
 *   knowledge: [{id?, name, content?}]
 *   variables: {name: {type, ...}}
 *   capture_warnings: [string]  抓取过程中的降级与存疑记录
 *
 * 节点类型映射：扣子原始类型（可能是数字枚举或 PascalCase 字符串）统一
 * 会映射已知字符串；其余值进入 unsupportedNodeTypes，导出时
 * 在 popup 黄色告警（转换器遇到未知类型会停报，属于预期行为）。
 */
(function () {
  const NS = (window.__cozeMigrator = window.__cozeMigrator || {});
  const CANVAS_FORMAT = 'coze-studio-canvas-v1';
  const CANVAS_TYPES = new Map(Object.entries({
    '1': 'start', '2': 'end', '3': 'llm', '4': 'plugin', '5': 'code', '6': 'knowledge_retrieval',
    '7': 'image_plugin', '8': 'condition', '9': 'sub_workflow', '11': 'variable', '12': 'database',
    '13': 'output', '14': 'image_flow', '15': 'text_process', '16': 'image_generate', '17': 'image_reference',
    '18': 'question', '19': 'break', '20': 'set_variable', '21': 'loop', '22': 'intent', '23': 'image_canvas',
    '24': 'scene_variable', '25': 'scene_chat', '26': 'long_term_memory', '27': 'knowledge_write', '28': 'batch',
    '29': 'continue', '30': 'input', '31': 'comment', '32': 'variable_merge', '37': 'query_message_list',
    '38': 'clear_context', '39': 'create_conversation', '40': 'assign_variable', '42': 'database_update',
    '43': 'database_query', '44': 'database_delete', '45': 'http', '46': 'database_create',
    '51': 'update_conversation', '52': 'delete_conversation', '53': 'query_conversation_list',
    '54': 'query_conversation_history', '55': 'create_message', '56': 'update_message', '57': 'delete_message',
    '58': 'json_stringify', '59': 'json_parser', '60': 'knowledge_delete',
  }));
  const FLOW_MODES = new Map(Object.entries({'1': '图像流', '2': '场景流', '3': '对话流'}));
  const CANVAS_LANGUAGES = new Map(Object.entries({
    '1': 'javascript', '2': 'go', '3': 'python', '4': 'java', '5': 'typescript',
  }));

  // 字符串类型名 → 规范类型（键已小写）
  const TYPE_NAME_MAP = Object.assign(Object.create(null), {
    start: "start",
    end: "end",
    llm: "llm",
    model: "llm",
    large_language_model: "llm",
    code: "code",
    condition: "condition",
    text_process: "text_process",
    json_stringify: "json_stringify",
    json_parser: "json_parser",
    variable_merge: "variable_merge",
    if: "condition",
    selector: "condition",
    loop: "loop",
    batch: "batch",
    plugin: "plugin",
    tool: "plugin",
    sub_workflow: "sub_workflow",
    subworkflow: "sub_workflow",
    workflow: "sub_workflow",
  });

  function canonicalType(rawType, warnings, nodeId) {
    if (typeof rawType === "number" || /^\d+$/.test(String(rawType || ""))) {
      warnings.push(`节点 ${nodeId}: 未识别的数字类型 ${rawType}`);
      return null;
    }
    const key = String(rawType || "").trim().toLowerCase().replace(/[\s-]+/g, "_");
    if (TYPE_NAME_MAP[key]) return TYPE_NAME_MAP[key];
    warnings.push(`节点 ${nodeId}: 未识别的类型 "${rawType}"`);
    return null;
  }

  function firstString(...values) {
    for (const v of values) {
      if (typeof v === "string" && v.trim()) return v.trim();
      if (Number.isSafeInteger(v)) return String(v);
    }
    return "";
  }

  const CREDENTIAL_TYPES = new Set([
    'api_key', 'oauth', 'oauth2', 'bearer', 'bearer_token', 'basic_auth', 'http_basic',
    'client_secret', 'service_account', 'database', 'webhook', 'ssh_key', 'username_password',
    'access_token', 'mcp', 'custom', 'none',
  ]);
  const VALUE_KEYS = new Set(['value', 'input', 'default', 'defaultValue', 'default_value', 'content', 'example']);

  function credentialKey(key) {
    const normalized = key.replace(/([a-z0-9])([A-Z])/g, '$1_$2').replace(/-/g, '_');
    return /(?:^|_)(?:token|secret|password|passwd|api_key|access_key|private_key|authorization|auth|credentials?|cookie|session_id|session_key)$/i.test(normalized);
  }

  function cleanReference(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
    if (value.type === 'ref') {
      const content = cleanReference(value.content);
      return content ? {type: 'ref', content} : undefined;
    }
    if (value.source === 'block-output' && typeof value.blockID === 'string' && typeof value.name === 'string') {
      return {source: value.source, blockID: value.blockID, name: value.name};
    }
    if (typeof value.ref_node === 'string' && typeof value.path === 'string') {
      return {ref_node: value.ref_node, path: value.path};
    }
    return undefined;
  }

  function credentialValues(record, values, inValue = false, depth = 0) {
    if (depth > 64) throw new Error('响应参数嵌套超过支持范围');
    if (inValue && cleanReference(record)) {
      for (const [key, value] of Object.entries(record)) {
        if (!['type', 'source', 'blockID', 'name', 'ref_node', 'path'].includes(key)) {
          credentialValues(value, values, true, depth + 1);
        }
      }
      return;
    }
    if (typeof record === 'string' && inValue && record) values.add(record);
    if (Array.isArray(record)) {
      for (const value of record) credentialValues(value, values, inValue, depth + 1);
    } else if (record && typeof record === 'object') {
      const name = firstString(record.name, record.key);
      for (const [key, value] of Object.entries(record)) {
        if (inValue && ['name', 'key', 'type', 'source', 'blockID', 'path'].includes(key)) continue;
        credentialValues(value, values, inValue || credentialKey(key) || (credentialKey(name) && VALUE_KEYS.has(key)), depth + 1);
      }
    }
  }

  function parameterReference(value) {
    const ref = cleanReference(value);
    if (ref) return ref;
    const nested = cleanReference(value?.value);
    return nested ? {type: value.type, value: nested} : undefined;
  }

  function scrubOutputs(data, values) {
    if (Array.isArray(data)) return data.map((item) => scrubOutputs(item, values));
    if (data && typeof data === 'object') {
      const name = firstString(data.name, data.key);
      const cleaned = Object.create(null);
      for (const [key, value] of Object.entries(data)) {
        const safe = credentialKey(key) ? cleanReference(value)
          : credentialKey(name) && VALUE_KEYS.has(key) ? parameterReference(value) : value;
        if (safe !== undefined) cleaned[scrubOutputs(key, values)] = scrubOutputs(safe, values);
      }
      return cleaned;
    }
    if (typeof data !== 'string') return data;
    let redacted = data;
    for (const secret of values) redacted = redacted.replaceAll(secret, '<REDACTED_CREDENTIAL>');
    const privateKey = /-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----[\s\S]*?-----END \1-----/g;
    const urlPassword = /(\b[a-z][a-z0-9+.-]*:\/\/)[^:/?#@\s<>"']+:[^/?#@\s<>"']+(@)/gi;
    const basicAuth = /(\bauthorization["']?\s*[:=]\s*["']?basic\s+)[a-z0-9+/]+={0,2}(?=["']|\s|$)/gi;
    return redacted.replace(privateKey, '<REDACTED_CREDENTIAL>')
      .replace(urlPassword, '$1<REDACTED_CREDENTIAL>$2')
      .replace(basicAuth, '$1<REDACTED_CREDENTIAL>')
      .replace(/(\bbearer\s+)[a-z0-9._~+/=-]+/gi, '$1<REDACTED_CREDENTIAL>')
      .replace(/([?&](?:api[_-]?key|access[_-]?token|token|secret|password|session[_-]?id)=)[^&#\s]+/gi, '$1<REDACTED_CREDENTIAL>')
      .replace(/((?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|secret|token)["']?\s*[=:]\s*)(["'])(.*?)\2/gi,
        '$1$2<REDACTED_CREDENTIAL>$2');
  }

  /** Read credential type declarations only. */
  function detectCredentialType(raw) {
    if (!raw || typeof raw !== 'object') return '';
    const auth = raw.auth || raw.authorization || raw.credentials;
    const declared = firstString(raw.credential_type, raw.credentials_type, auth?.type, auth?.auth_type,
      auth?.credential_type).toLowerCase();
    return CREDENTIAL_TYPES.has(declared) ? declared : declared && 'custom';
  }

  function normalizeNode(raw, warnings, studio) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('节点结构不匹配，已停止导出');
    const id = firstString(raw.id, raw.node_id, raw.key);
    const rawType = firstString(raw.type, raw.node_type);
    let sourceType = studio ? CANVAS_TYPES.get(rawType) : null;
    if (studio && !sourceType) {
      if (!/^\d+$/.test(rawType)) throw new Error(`节点 ${id || '?'} 的画布类型格式变化`);
      sourceType = `coze_type_${rawType}`;
      warnings.push(`节点 ${id}: 未识别的画布类型 ${rawType}，转换后交给运行 Skill 的 AI 执行`);
    }
    const type = studio ? (TYPE_NAME_MAP[sourceType] || 'source_review') : canonicalType(rawType, warnings, id || '?');
    const node = {
      id,
      type,
      name: firstString(raw.name, raw.title, raw.node_name, raw.data?.nodeMeta?.title) || id,
    };
    if (!type) return {...node, type: rawType || 'unknown'};

    const params = studio ? (raw.data?.inputs ?? {}) : (raw.parameters || raw.inputs || raw.param || raw.data?.inputs || raw.data || {});
    if (studio) {
      if (!raw.data || typeof raw.data !== 'object' || Array.isArray(raw.data)) {
        throw new Error(`节点 ${id} 缺少画布数据`);
      }
      if ((raw.data.inputs != null && (typeof raw.data.inputs !== 'object' || Array.isArray(raw.data.inputs))) ||
          (raw.data.outputs != null && !Array.isArray(raw.data.outputs))) {
        throw new Error(`节点 ${id} 的输入或输出形态不匹配`);
      }
      node.source_type = sourceType;
      if (raw.version !== undefined) node.source_version = raw.version;
      if (rawType === '1' && Array.isArray(raw.data.trigger_parameters) && raw.data.trigger_parameters.length) {
        node.triggers = raw.data.trigger_parameters;
      }
      if (raw.data.inputs != null) node.inputs = Object.fromEntries(
        Object.entries(raw.data.inputs).filter(([key]) => type !== 'code' || key !== 'code'));
      if (sourceType === 'http' && node.inputs) {
        node.inputs.http_auth_enabled = params.auth?.authOpen !== false;
        delete node.inputs.auth;
        if (params.body?.bodyType === 'EMPTY') {
          node.inputs.body = Object.fromEntries(Object.entries(params.body).filter(([key]) => key !== 'bodyData'));
        }
      }
      if (raw.data.outputs != null) node.outputs = raw.data.outputs;
    }
    const inputParameters = params.inputParameters || params.input_parameters;
    if (Array.isArray(inputParameters)) {
      node.input_parameters = inputParameters.filter((item) => item && typeof item === 'object')
        .map((item) => {
          const entry = {name: firstString(item.name), type: firstString(item.input?.type, item.type)};
          const ref = item.input?.value;
          if (ref?.type === 'ref' && ref.content && typeof ref.content === 'object') {
            entry.reference = {
              source: firstString(ref.content.source), node_id: firstString(ref.content.blockID),
              field: firstString(ref.content.name),
            };
          }
          return entry;
        }).filter((item) => item.name);
    }
    const outputs = raw.outputs || raw.data?.outputs;
    if (Array.isArray(outputs)) {
      node.output_parameters = outputs.filter((item) => item && typeof item === 'object')
        .map((item) => ({name: firstString(item.name), type: firstString(item.type, item.input?.type)}))
        .filter((item) => item.name);
    }
    if (type === "llm") {
      node.prompt = firstString(
        raw.prompt, raw.instruction, params.prompt, params.instruction,
        params.system_prompt, params.sp);
      if (studio) {
        node.system_prompt = firstString(canvasLiteral(params.llmParam, 'systemPrompt'), params.llmParam?.systemPrompt);
        node.user_prompt = firstString(canvasLiteral(params.llmParam, 'prompt'), params.llmParam?.prompt);
        node.prompt = [node.system_prompt, node.user_prompt].filter(Boolean).join('\n\n') || node.prompt;
      }
      if (params.model || raw.model) node.model = firstString(params.model, raw.model);
    } else if (type === "code") {
      node.language = studio ? (CANVAS_LANGUAGES.get(String(params.language)) || 'unknown') :
        firstString(raw.language, params.language, params.lang) || 'python';
      node.code = studio ? (typeof params.code === 'string' ? params.code : '') :
        firstString(raw.code, raw.source, params.code, params.source);
    } else if (type === "condition") {
      node.expression = firstString(
        raw.expression, raw.condition, params.expression, params.condition);
      if (Array.isArray(raw.branches || params.branches)) {
        node.branches = (raw.branches || params.branches).filter((branch) => branch && typeof branch === 'object')
          .map((branch) => ({ id: firstString(branch.id), expression: firstString(branch.expression, branch.condition) }));
      }
    } else if (type === "loop" || type === "batch") {
      node.items_source = firstString(
        params.items, params.array, params.input_array, raw.items_source);
      if (Number.isInteger(params.batch_size)) node.batch_size = params.batch_size;
    } else if (type === "plugin") {
      node.plugin_id = firstString(
        raw.plugin_id, raw.plugin, params.plugin_id, canvasLiteral(params.apiParam, 'pluginID'),
        studio ? '' : firstString(params.tool_id, raw.tool_id));
      const tool = firstString(raw.tool_id, params.tool_id, canvasLiteral(params.apiParam, 'apiID'));
      if (tool) node.tool_id = tool;
      const cred = detectCredentialType(raw) || detectCredentialType(params);
      if (cred) node.credential_type = cred;
      if (raw.mcp_server) node.mcp_server = firstString(raw.mcp_server);
      if (raw.mcp_tool) node.mcp_tool = firstString(raw.mcp_tool);
    } else if (type === "sub_workflow") {
      node.workflow_id = firstString(
        raw.workflow_id, raw.sub_workflow_id, params.workflow_id, params.workflowId);
      const version = params.workflowVersion ?? raw.workflow_version ?? params.workflow_version;
      if (typeof version === 'string' && version.trim()) node.workflow_version = version;
    }
    return node;
  }

  function normalizeEdge(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('连线结构不匹配，已停止导出');
    const source = firstString(raw.source, raw.from, raw.source_node_id, raw.sourceNodeID, raw.start);
    const target = firstString(raw.target, raw.to, raw.target_node_id, raw.targetNodeID, raw.end);
    if (!source || !target) throw new Error("连线缺少端点，已停止导出");
    const edge = { source, target };
    const label = firstString(raw.label, raw.condition, raw.branch, raw.port);
    if (label) edge.label = label;
    const sourcePort = firstString(raw.source_port, raw.sourcePortID);
    const targetPort = firstString(raw.target_port, raw.targetPortID);
    if (sourcePort) edge.source_port = sourcePort;
    if (targetPort) edge.target_port = targetPort;
    return edge;
  }

  function canvasLiteral(entries, name) {
    if (!Array.isArray(entries)) return undefined;
    const value = entries.find((entry) => entry?.name === name)?.input?.value;
    return value?.type === 'literal' ? value.content : undefined;
  }

  function normalizeGraph(rawNodes, rawEdges, context, parent = '', depth = 0) {
    if (depth > 16 || !Array.isArray(rawNodes) || (!parent && !rawNodes.length) || !Array.isArray(rawEdges)) {
      throw new Error('节点或连线结构不匹配，已停止导出');
    }
    const scope = new Set(parent ? [parent] : []);
    const nodes = rawNodes.map((raw) => {
      const node = normalizeNode(raw, context.warnings, context.studio);
      if (!node.id || scope.has(node.id)) throw new Error('发现空或重复节点 ID，已停止导出');
      scope.add(node.id);
      if (context.studio ? node.source_type.startsWith('coze_type_') : !Object.hasOwn(TYPE_NAME_MAP, node.type)) {
        context.unsupported.push(node.id);
      }
      if (raw.blocks !== undefined || raw.nodes !== undefined || raw.edges !== undefined) {
        if (raw.blocks !== undefined && raw.nodes !== undefined) throw new Error('内嵌节点字段存在歧义');
        const children = raw.blocks === undefined ? raw.nodes : raw.blocks;
        const nested = normalizeGraph(children ?? [], raw.edges ?? [], context, node.id, depth + 1);
        if (nested.nodes.length) node.blocks = nested.nodes;
        if (nested.edges.length) node.edges = nested.edges;
      }
      return node;
    });
    const edges = rawEdges.map(normalizeEdge);
    if (edges.some((edge) => !scope.has(edge.source) || !scope.has(edge.target))) {
      throw new Error('连线引用未知节点，已停止导出');
    }
    return {nodes, edges};
  }

  function collectCanvasReferences(nodes, plugins, knowledge, children) {
    function addKnowledge(value) {
      const id = firstString(value);
      if (id && !knowledge.some((entry) => entry.id === id)) knowledge.push({id, name: `Coze dataset ${id}`});
    }
    function addPlugin(id, tool, credential) {
      if (id && !plugins.some((entry) => entry.id === id && entry.tool_id === tool)) {
        plugins.push({id, ...(tool && {tool_id: tool}), ...(credential && {credential_type: credential})});
      }
    }
    for (const node of nodes) {
      if (node.type === 'plugin') addPlugin(node.plugin_id, node.tool_id, node.credential_type);
      if (node.type === 'sub_workflow' && node.workflow_id) {
        const {workflow_id: id, workflow_version: version} = node;
        if (!children.some((entry) => entry.id === id && entry.version === version)) {
          children.push({id, ...(version && {version})});
        }
      }
      const datasets = canvasLiteral(node.inputs?.datasetParam, 'datasetList');
      if (Array.isArray(datasets)) datasets.forEach(addKnowledge);
      const functions = node.inputs?.fcParam;
      const knList = functions?.knowledgeFCParam?.knowledgeList;
      if (Array.isArray(knList)) knList.forEach((entry) => addKnowledge(entry?.id));
      const pluginList = functions?.pluginFCParam?.pluginList;
      if (Array.isArray(pluginList)) {
        pluginList.forEach((entry) => addPlugin(firstString(entry?.plugin_id), firstString(entry?.api_id)));
      }
      if (node.blocks) collectCanvasReferences(node.blocks, plugins, knowledge, children);
    }
  }

  NS.pageWorkflowId = function (page) {
    const match = page.pathname.match(/workflow[s]?\/(\d{6,})/i)
      || page.search.match(/[?&]workflow[_-]?id=(\d{6,})(?:&|$)/i);
    return match ? match[1] : '';
  };

  // Both extension worlds start before page scripts and observe the same navigation events.
  let navigationRevision = 0;
  window.navigation?.addEventListener('currententrychange', () => { navigationRevision += 1; });

  NS.navigationRevision = () => navigationRevision;

  NS.normalizeCapture = function (candidate) {
    const warnings = [];
    const studio = candidate.format === CANVAS_FORMAT;
    const unsupported = [];
    const body = candidate.body || {};
    const meta = body.workflow || body;

    const workflowId = firstString(
      meta.workflow_id, meta.id, body.workflow_id, body.id,
      candidate.workflowIdFromPage);
    if (!workflowId) {
      throw new Error("响应中找不到工作流 ID，无法归档；可能是接口结构变化，请停报排查");
    }

    if (candidate.workflowIdFromPage && workflowId !== candidate.workflowIdFromPage) {
      throw new Error("响应与当前页面的工作流 ID 不一致，请刷新要导出的工作流");
    }
    const {nodes, edges} = normalizeGraph(candidate.nodes, candidate.edges, {studio, warnings, unsupported});
    const versions = candidate.versions;
    if (studio && versions != null && (Array.isArray(versions) || typeof versions !== 'object')) {
      throw new Error('画布版本字段格式变化，已停止导出');
    }
    if (studio && versions && Object.entries(versions).some(([name, version]) =>
      !['loop', 'batch'].includes(name) || version !== 'v2')) {
      warnings.push(`画布版本 ${JSON.stringify(versions)} 未经验证，请重点复核循环、批处理等节点`);
    }
    const flowMode = studio ? candidate.flowMode ?? 0 : 0;
    if (FLOW_MODES.has(String(flowMode))) {
      warnings.push(`这是${FLOW_MODES.get(String(flowMode))}，会话、图像等扣子专属能力转换后由运行 Skill 的 AI 执行，请核对结果`);
    } else if (flowMode !== 0) {
      warnings.push(`未识别的画布模式 ${flowMode}，请核对转换结果`);
    }

    const pluginsRaw = body.plugins || body.plugin_list || [];
    const plugins = (Array.isArray(pluginsRaw) ? pluginsRaw : [])
      .map((p) => {
        if (!p || typeof p !== "object") return null;
        const plugin = {
          id: firstString(p.id, p.plugin_id, p.tool_id),
          name: firstString(p.name, p.plugin_name, p.tool_name),
        };
        const cred = detectCredentialType(p);
        if (cred) plugin.credential_type = cred;
        const tool = firstString(p.tool_id, p.api_id);
        if (tool) plugin.tool_id = tool;
        return plugin.id || plugin.name ? plugin : null;
      })
      .filter(Boolean);

    // 知识库：官方不支持导出原文。这里只带走引用（id/name），
    // content 留空并在 capture_warnings 里说明，人工补齐后转换器才会打包。
    const knowledgeRaw = body.knowledge || body.knowledge_list || body.datasets || [];
    const knowledge = (Array.isArray(knowledgeRaw) ? knowledgeRaw : [])
      .map((k) => {
        if (!k || typeof k !== "object") return null;
        const entry = {
          id: firstString(k.id, k.dataset_id, k.knowledge_id),
          name: firstString(k.name, k.dataset_name, k.knowledge_name),
        };
        const content = firstString(k.content, k.text);
        if (content) entry.content = content;
        return entry.id || entry.name ? entry : null;
      })
      .filter(Boolean);
    const children = [];
    if (studio) collectCanvasReferences(nodes, plugins, knowledge, children);
    if (knowledge.some((k) => !k.content)) {
      warnings.push("知识库只抓到引用（id/name），原文需人工补齐到 knowledge[].content 后再转换");
    }

    const variables = Object.create(null);
    const varsRaw = body.variables || body.variable_list || meta.variables || [];
    if (Array.isArray(varsRaw)) {
      for (const v of varsRaw) {
        if (!v || typeof v !== "object") continue;
        const name = firstString(v.name, v.key);
        if (name) variables[name] = { type: firstString(v.type, v.value_type) || "string" };
      }
    } else if (varsRaw && typeof varsRaw === "object") {
      for (const [name, v] of Object.entries(varsRaw)) {
        variables[name] = { type: v && typeof v === "object"
          ? firstString(v.type, v.value_type) || "string" : typeof v };
      }
    }

    warnings.push("浏览器实验版：请在源编辑器逐节点复核参数、变量绑定和连线");
    const credentialStrings = new Set();
    credentialValues(Object.fromEntries(Object.entries(body).filter(([key]) => key !== 'schema_json')), credentialStrings);
    credentialValues(candidate.nodes, credentialStrings);
    credentialValues(candidate.edges, credentialStrings);
    const raw = {
      capture_version: 1,
      ...(studio && {source_format: CANVAS_FORMAT, source_versions: versions ?? {}, source_flow_mode: flowMode}),
      source_workflow_id: workflowId,
      captured_at: candidate.at || new Date().toISOString(),
      name: firstString(meta.name, body.name, meta.workflow_name) || workflowId,
      nodes,
      edges,
      plugins,
      knowledge,
      variables,
      ...(children.length > 0 && {child_workflows: children}),
      capture: {
        via: candidate.via,
        unsupported_node_types: unsupported,
      },
      capture_warnings: warnings,
    };
    const clean = scrubOutputs(raw, [...credentialStrings].sort((a, b) => b.length - a.length));
    if (JSON.stringify(clean) !== JSON.stringify(raw)) {
      clean.capture_warnings.push('已去除可能含凭据的值，请核对运行时参数和代码依赖');
    }
    return clean;
  };
})();
