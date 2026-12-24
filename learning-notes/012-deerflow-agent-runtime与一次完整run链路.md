# 012 - DeerFlow Agent Runtime 与一次完整 Run 链路（前后端走读版）

> 目标：把“用户在页面输入一句话 → 模型返回并流式显示”这条链路从 React 前端、Nginx、Gateway、RunManager、Worker、Agent 组装、Middleware、模型调用、SSE 到前端渲染完整串起来，给出文件/函数级走读路线。基于当前仓库源码整理，行号与函数名以当前代码为准。

---

## 全文总结（面试/走读速览）

### 1. 一句话概括

一次 Run 的本质是：

```text
浏览器提交 HumanMessage + RunCreateRequest
  → Nginx 转发 /api/langgraph/* → Gateway /api/*
  → Gateway 校验、构造 config/context、RunManager 持久化准入并启动后台 asyncio Task
  → Worker run_agent：装配 runtime context → assemble_lead_agent 构建图
  → agent.astream()：Middleware 链 → 模型/工具循环 → checkpoint 写入
  → 每个 chunk 序列化后 publish 到 StreamBridge
  → Gateway sse_consumer 从 Bridge 订阅并写成 SSE 帧
  → 浏览器 LangGraph SDK/useStream 消费 SSE，更新 messages/state
  → React 渲染消息、工具步骤、引用、产物
```

### 2. 关键文件/函数地图

| 层 | 文件 | 关键函数/位置 | 作用 |
| --- | --- | --- | --- |
| 前端路由/状态 | [`use-thread-chat.ts`](../frontend/src/components/workspace/chats/use-thread-chat.ts) | `useThreadChat` | 生成/读取 threadId，区分新对话与已有对话 |
| 前端输入框 | [`input-box.tsx`](../frontend/src/components/workspace/input-box.tsx) | `InputBox`、`submitThreadMessage`、`handleSubmit` | 校验输入/附件/引用，构造 `additionalKwargs`，回调 `onSubmit` |
| 聊天页 | [`chat-page.tsx`](../frontend/src/components/workspace/chats/chat-page.tsx) | `ChatPage`、`useThreadStream` 调用、`handleSubmit` | 模型选择、项目预创建、知识 scope、调用 `sendMessage`，提供 `ThreadContext` |
| 流式 Hook | [`hooks.ts`](../frontend/src/core/threads/hooks.ts) | `useThreadStream`、`sendMessage`、`buildRunContext`、`buildThreadSubmitMessages` | 乐观消息、上传附件、`thread.submit`、SSE 状态合并、断线恢复、`onFinish` |
| 前端 API Client | [`api-client.ts`](../frontend/src/core/api/api-client.ts) | `createCompatibleClient`、`client.runs.stream`、`client.runs.joinStream` | 配置 LangGraph SDK baseURL `/api/langgraph`、注入 Cookie、强制 chat stream modes、gap 恢复 |
| 流模式 | [`stream-mode.ts`](../frontend/src/core/api/stream-mode.ts) | `CHAT_RUN_STREAM_MODES`、`forceChatRunStreamOptions` | 聊天流只请求 `messages-tuple`/`updates`/`custom`，去掉 `values` |
| 反向代理 | [`nginx.conf`](../docker/nginx/nginx.conf) | `location /api/langgraph/` | `/api/langgraph/*` rewrite 为 `/api/*`，关闭 buffering 支持 SSE |
| Gateway 应用 | [`app.py`](../backend/app/gateway/app.py) | `create_app`、`lifespan`、`_gateway_lifespan` | 构建 FastAPI、挂 Auth/CSRF/Trace 中间件、加载扩展、启动 runtime |
| Runtime 初始化 | [`deps.py`](../backend/app/gateway/deps.py) | `langgraph_runtime`、`get_run_context`、`get_stream_bridge`、`get_run_manager` | 创建 StreamBridge/Checkpointer/Store/RunEventStore/RunManager，启动租约心跳 |
| Run 路由 | [`thread_runs.py`](../backend/app/gateway/routers/thread_runs.py) | `stream_run`、`create_run`、`wait_run`、`join_run`、`cancel_run` | `/api/threads/{id}/runs/*`，返回 `StreamingResponse` |
| 无状态 Run 路由 | [`runs.py`](../backend/app/gateway/routers/runs.py) | `stateless_stream`、`stateless_wait` | `/api/runs/stream`、`/api/runs/wait` |
| Run 创建服务 | [`services.py`](../backend/app/gateway/services.py) | `start_run_reporting_reuse`、`normalize_input`、`build_run_config`、`inject_authenticated_user_context`、`sse_consumer`、`format_sse` | Run 准入、请求校验、配置合并、错误脱敏、SSE 消费与断开语义 |
| Run 管理器 | [`manager.py`](../backend/packages/harness/deerflow/runtime/runs/manager.py) | `RunManager.create_or_reject`、`try_start`、`reserve_thread_operation`、`set_status_if_not_cancelled`、`start_heartbeat` | 线程级单写者准入、RunRecord 生命周期、租约/恢复 |
| Worker | [`worker.py`](../backend/packages/harness/deerflow/runtime/runs/worker.py) | `run_agent`、`_stream_once`、`_publish_stream_item`、`finalize` | 后台执行 graph、publish 事件、最终状态与证据落盘 |
| Agent 组装 | [`agent.py`](../backend/packages/harness/deerflow/agents/lead_agent/agent.py) | `assemble_lead_agent`、`_assemble_lead_agent`、`build_middlewares` | 解析模型、装配工具、构建 middleware 链、`create_agent` 编译图 |
| 工具装配 | [`tools.py`](../backend/packages/harness/deerflow/tools/tools.py) | `get_available_tools` | 合并配置工具、内置工具、MCP、subagent 工具、授权后的工具列表 |
| 模型工厂 | [`factory.py`](../backend/packages/harness/deerflow/models/factory.py) | `create_chat_model` | 按 `config.yaml` 解析模型类、思考/推理参数，返回 LangChain ChatModel |
| 序列化 | [`serialization.py`](../backend/packages/harness/deerflow/runtime/serialization.py) | `serialize`、`serialize_channel_values_for_api` | 把 LangChain 对象转成 SSE/REST JSON |
| 流桥 | [`stream_bridge/base.py`](../backend/packages/harness/deerflow/runtime/stream_bridge/base.py)、[`memory.py`](../backend/packages/harness/deerflow/runtime/stream_bridge/memory.py) | `StreamBridge`、`MemoryStreamBridge`、`StreamEvent`、`StreamGap` | 生产者/消费者解耦、事件缓冲、Last-Event-ID 重放、heartbeat/END |
| 持久化事件 | [`RUN_EVENT_STREAM.md`](../backend/docs/RUN_EVENT_STREAM.md) | `RunJournal`、`run.start`/`run.end`/`run.terminal` | 事件流记录与审计、token usage 等 |

### 3. 五条必须记住的不变式

1. **一个线程同一时刻只能有一个写者**：`RunManager._admit_thread_operation` 先在本地 `_lock` 下检查 inflight，再通过 `RunStore.create_thread_operation_atomic` 的唯一约束跨进程仲裁；`multitask_strategy` 支持 `reject`/`interrupt`/`rollback`。
2. **创建 run 的请求不能重试**：SDK 对创建 run 的客户端 `maxRetries: 0`；只有读 SSE/join 可以重试。否则网络歧义会创建两个 run。
3. **Run 在后台 Task 执行，HTTP 连接只消费事件**：`stream_run` 通过 `asyncio.create_task` 启动 `run_agent()`，`sse_consumer` 从 `StreamBridge` 订阅；连接断开是否取消 run 由 `on_disconnect`（默认 `cancel`）与 `apply_on_disconnect` 决定。
4. **运行时上下文由服务端权威合并**：`build_run_config` 构造基础 config，`inject_authenticated_user_context` 清理客户端伪造的 `user_id`/内部 key 并写入真实身份；`worker._build_runtime_context` 再合并 `app_config`/扩展快照/项目快照/知识 scope 等，工具与中间件从 `ToolRuntime.context` 读取。
5. **模型看到的文本与前端状态都来自同一串事件/状态**：`messages-tuple` → SDK 按 message id 累积文本；`updates` → `reduceThreadStateUpdates` 只合并 artifacts/todos/goal 等非 messages 字段；`custom` → 子任务/进度事件；`RunJournal` 则独立做可审计持久化。

---

## 1. 先看全局：进程、端口、目录

### 1.1 服务拓扑

```text
浏览器 (localhost:2026)
  │
  ▼
Nginx :2026
  ├─ /api/langgraph/*  → rewrite 成 /api/* → Gateway :8001（LangGraph-compatible routes）
  ├─ /api/*            → Gateway :8001（REST：models/skills/mcp/threads...）
  └─ /*                → Frontend :3000（Next.js）
                            │
                            ▼
                     Gateway :8001（FastAPI + 内嵌 Agent Runtime）
                       ├─ AuthMiddleware / CSRFMiddleware / TraceMiddleware
                       ├─ app.state.stream_bridge（Memory/Redis）
                       ├─ app.state.checkpointer / store / run_store / run_event_store
                       ├─ app.state.run_manager（RunManager）
                       └─ 后台 asyncio.Task → run_agent → LangGraph agent.astream
```

- 前端 `NEXT_PUBLIC_LANGGRAPH_BASE_URL` 留空时，`getLangGraphBaseURL()` 返回 `${window.location.origin}/api/langgraph`（[`frontend/src/core/config/index.ts`](../frontend/src/core/config/index.ts)）。
- Nginx 把 `/api/langgraph/threads/...` rewrite 成 `/api/threads/...`，所以 SDK 看到的是 LangGraph Platform 风格 URL，Gateway 实际路由是 `thread_runs.py` 的 `/api/threads/...`。
- 本地默认：SQLite + 内存 `MemoryStreamBridge` + `LocalSandbox`；多 worker/生产模式使用 PostgreSQL + Redis bridge + DB event store。

### 1.2 Gateway 启动时准备了什么

入口在 [`app.py`](../backend/app/gateway/app.py)：

1. `create_app()`：
   - 创建 FastAPI，`lifespan=lifespan`；
   - `add_middleware(AuthMiddleware)`、`CSRFMiddleware`、可选 `CORSMiddleware`、`TraceMiddleware`；
   - `load_extensions(configured_plugins)` 加载 Python 扩展并放到进程单例 + `app.state.extensions`；
   - 注册全部 router，包括 `thread_runs.router`（prefix `/api/threads`）和 `runs.router`（prefix `/api/runs`）。
2. `lifespan()` → `_gateway_lifespan()`：
   - 读取 `AppConfig`、初始化日志/Monocle/内存索引预热；
   - 进入 `_runtime_with_mcp_pool_shutdown` 与 `langgraph_runtime(app, startup_config)`。
3. `langgraph_runtime()`（[`deps.py`](../backend/app/gateway/deps.py)）：
   - `app.state.stream_bridge = await make_stream_bridge(config)`；
   - 初始化持久化 engine → `make_checkpointer(config)` → `make_store(config)`；
   - 构造 `run_store`（数据库或 `MemoryRunStore`）、`run_event_store`；
   - 构造 `RunManager(store=run_store, event_store=run_event_store, ...)` 并执行启动孤儿恢复 `reconcile_orphaned_inflight_runs()`；
   - 调用 `run_manager.start_heartbeat()`（多 worker/租约模式）；
   - 注册关闭时 drain in-flight runs 的清理逻辑。

> 走读提示：理解 Run 链路前，先看 `deps.py::langgraph_runtime` 和 `get_run_context`，它把后面 worker 用到的所有 runtime 依赖都装进了 `app.state`。

---

## 2. 前端链路：从用户输入到发出 HTTP 请求

### 2.1 页面状态：`useThreadChat` 与 `ChatPage`

- [`use-thread-chat.ts`](../frontend/src/components/workspace/chats/use-thread-chat.ts) 的 `useThreadChat()`：
  - 路由 `/workspace/chats/new`：用 `uuid()` 生成一个客户端 `threadId`，`isNewThread=true`；
  - 路由 `/workspace/chats/{thread_id}`：直接使用路径中的 `threadId`，`isNewThread=false`。
- [`chat-page.tsx`](../frontend/src/components/workspace/chats/chat-page.tsx) 的 `ChatPage()`：
  - 调用 `useThreadStream({ threadId: isNewThread ? undefined : threadId, displayThreadId: threadId, assistantId: "lead_agent", context: settings.context, ... })`；
  - 拿到 `thread`（消息/状态/加载态）、`sendMessage`、`activeRunId`、`approvalRequests` 等；
  - 用 `<ThreadContext.Provider value={{ thread, isMock }}>` 把 thread 提供给子树；
  - 渲染 `<MessageList thread={thread} ... />` 与 `<InputBox onSubmit={handleSubmit} ... />`。

### 2.2 `InputBox`：输入校验与元数据组装

文件：[`input-box.tsx`](../frontend/src/components/workspace/input-box.tsx)

用户点击发送（或回车）时：

1. `InputBox.handleSubmit`（约 1865 行）：
   - 处理语音/mention 未完成、流式中 busy input（`steer`/`queue`）、`/goal`、`/compact` 等命令；
   - `classifySubmit(...)` 分类输入；
   - 权限门禁：`canCreateRuns`、`agentModelUnavailable` 等；
   - 普通消息调用 `submitThreadMessage(message)`。
2. `InputBox.submitThreadMessage`（约 1646 行）：
   - 校验附件大小/数量限制（`validateUploadLimits`）；
   - 读取侧栏引用 `sidecar.conversationQuotes`、行内 `@` references（文件/技能/会话/worker）；
   - 计算 `skillReferences`、`extensionMetadata`；
   - 组装 `additionalKwargs`：
     - `skill_references`
     - `files`（项目文档 staged files）
     - `reference` / `conversation_references` 元数据
     - `worker` 引用等
   - 构造 `submitOptions`（`attachmentUploads`、`resolvedSelection`、`additionalKwargs`、`additionalInputMessages`、`onSent`）；
   - 调用父组件传入的 `onSubmit(message, submitOptions)` —— 即 `ChatPage.handleSubmit`。

> 注意：**知识库 scope** 不是在这里组装，而是在 `ChatPage.handleSubmit` 里作为 `additionalKwargs[KNOWLEDGE_SCOPE_KEY]` 加入，随 HumanMessage 的 `additional_kwargs` 走。

### 2.3 `ChatPage.handleSubmit`：项目、模型、知识 scope

文件：[`chat-page.tsx`](../frontend/src/components/workspace/chats/chat-page.tsx)

`handleSubmit`（约 523 行）的关键步骤：

1. `prepareModelControl(message.text)`：解析模型选择（`/model` 等），得到 `modelInput` 和 `runModelContext`（`model_name` / `subagent_model_name` / `model_selection_requested`）；
2. `ensureProjectThread()`：如果新对话带项目 `?project=`，先 `POST /api/threads` 预创建/绑定项目，避免首个 run 未归属项目；
3. 对 conversation 默认模型执行 `selectThreadModel`（浏览器本地存储）；
4. 组装 `scopedOptions`：把当前 `KnowledgeScopeSnapshot` 写入 `additionalKwargs[KNOWLEDGE_SCOPE_KEY]`；
5. 调用 `sendMessage(threadId, { ...message, text: modelInput.text }, runModelContext, executionOptions)`。

### 2.4 `useThreadStream.sendMessage`：乐观消息、上传、`thread.submit`

文件：[`hooks.ts`](../frontend/src/core/threads/hooks.ts)

`sendMessage`（约 3387 行）流程：

1. **并发保护**：`sendInFlightRef` 防止重复提交；
2. **记录本地 turn anchor**：`localTurnAnchorRef` 记录 `humanMessageId`（`local-human-<uuid>`）、基线消息 id、pre-submit history 等，用于后续把乐观消息和服务端回显按 identity 对齐；
3. **设置乐观消息**：
   - 先插入一条 `type: "human"` 的本地消息（共用的 `humanMessageId`）；
   - 有文件时再插入一条 `uploadingFiles` 占位 AI 消息；
   - `setOptimisticThreadId` / `setLiveMessagesThreadId` 指向当前 thread。
4. **上传附件**（如有）：
   - `options.attachmentUploads.uploadAll(...)` 或 `uploadFiles(threadId, files)`；
   - 上传完成把 `virtual_path` 写回乐观 human 消息的 `additional_kwargs.files`。
5. **构造提交消息**：`buildThreadSubmitMessages({ text, additionalKwargs, additionalInputMessages, filesForSubmit, humanMessageId })`：
   - 额外输入消息（例如隐藏的 conversation quote 消息）在前；
   - 一条 `type: "human"` 的消息，`content: [{ type: "text", text }]`，`additional_kwargs` 带 files/quotes/skill refs/knowledge_scope 等。
6. **调用 `thread.submit`**：

   ```ts
   await thread.submit(
     { messages: buildThreadSubmitMessages(...) },
     {
       threadId,
       streamResumable: true,          // 注意：SDK wrapper 会 sanitize 掉这个不支持字段
       config: { recursion_limit: THREAD_RUN_RECURSION_LIMIT },
       context: buildRunContext({
         settings: { ...context, ...options?.resolvedSelection },
         threadId,
         locale,
         extraContext,
         conversationReferences,
       }),
     }
   );
   ```

   - `buildRunContext`（hooks.ts 约 419 行）产出：
     - `mode_default_fields`、`thinking_enabled`、`is_plan_mode`、`subagent_enabled`、`reasoning_effort`；
     - `thread_id`、`locale`、`client_timezone`；
     - `model_name`（如有显式选择）、`conversation_references`（如有）；
     - 其它 `extraContext`。
7. **请求后刷新列表缓存**：`invalidateQueries(["threads", "search"])` 等。

`thread.submit` 是 `@langchain/langgraph-sdk/react` 的 `useStream` hook 提供的 API：它创建一次 run，消费 SSE，并通过 React 状态暴露 `thread.messages/values/isLoading/interrupt`。

### 2.5 `api-client.ts`：SDK 客户端、stream mode、gap 恢复，以及 POST 真正在哪发出

文件：[`api-client.ts`](../frontend/src/core/api/api-client.ts)

#### 2.5.1 业务源码一路调用到 `thread.submit`（此时还没有真正发请求）

```text
frontend/src/components/workspace/input-box.tsx
  InputBox.handleSubmit
    → submitThreadMessage
      → props.onSubmit(message, submitOptions)
frontend/src/components/workspace/chats/chat-page.tsx
  ChatPage.handleSubmit
    → sendMessage(threadId, message, runModelContext, executionOptions)
frontend/src/core/threads/hooks.ts
  useThreadStream 内的 sendMessage
    → thread.submit({ messages }, { threadId, config, context, ... })
```

其中 `thread` 是 `useThreadStream` 中下面这行 `useStream(...)` 的返回值：

```ts
const thread = useStream<AgentThreadState>({
  client: streamClient,
  assistantId,
  threadId: onStreamThreadId,
  ...
});
```

`thread.submit` 不是 DeerFlow 自己定义的函数，而是 LangGraph SDK 的 `useStream` hook 暴露的方法。因此，在 `frontend/src` 中搜索 `fetch` 或 `POST /runs/stream`，找不到是正常的。

#### 2.5.2 `thread.submit` 内部：SDK 的 React Hook

文件：`frontend/node_modules/@langchain/langgraph-sdk/dist/react/stream.lgp.js`

关键逻辑（约 252–301 行）：

```js
if (!usableThreadId) {
  usableThreadId = (await client.threads.create({
    threadId: submitOptions?.threadId,
    metadata: submitOptions?.metadata,
    signal
  })).thread_id;
}

return client.runs.stream(usableThreadId, options.assistantId, {
  input: values,
  config: submitOptions?.config,
  context: submitOptions?.context,
  command: submitOptions?.command,
  ...
  streamMode,
  streamSubgraphs: submitOptions?.streamSubgraphs,
  ...
  onRunCreated(params) { ... }
});
```

因此分两种场景：

- **新对话**：`usableThreadId` 为空，会先发出 `POST /api/langgraph/threads` 创建 thread；拿到 threadId 后，再发出 `POST /api/langgraph/threads/{threadId}/runs/stream`；
- **已有对话**：`usableThreadId` 已存在，直接发出 `POST /api/langgraph/threads/{threadId}/runs/stream`。

`onCreated` 回调之后会走：`useThreadStream.handleStreamStart` → `listeners.current.onStart(threadId, runId)` → `ChatPage.onStart(threadId)`，它用 `history.replaceState` 把地址从 `/workspace/chats/new` 改成 `/workspace/chats/{threadId}`。

#### 2.5.3 `client.runs.stream`：DeerFlow 包装层

`api-client.ts` 的 `createCompatibleClient()`（约 506 行）：

```ts
const apiUrl = getLangGraphBaseURL();
const client = new LangGraphClient({
  apiUrl,
  onRequest: withGatewaySession,
});
```

默认 `apiUrl` 是 `http://localhost:2026/api/langgraph`（`getLangGraphBaseURL()` 在 [`frontend/src/core/config/index.ts`](../frontend/src/core/config/index.ts) 中，默认 `${window.location.origin}/api/langgraph`；只有显式设置 `NEXT_PUBLIC_LANGGRAPH_BASE_URL` 才覆盖）。

`api-client.ts` 还对 `client.runs.stream` 做了包装：

```ts
const originalRunStream = runCreationClient.stream.bind(runCreationClient);

client.runs.stream = async function* (threadId, assistantId, payload) {
  const sanitizedPayload = forceChatRunStreamOptions(payload);
  ...
  const initialStream = originalRunStream(threadId, assistantId, {
    ...sanitizedPayload,
    onRunCreated(meta) { ... }
  });
  ...
};
```

它的职责：

1. **base URL 与 Cookie**：
   - `apiUrl = getLangGraphBaseURL()`（默认 `${origin}/api/langgraph`）；
   - `new LangGraphClient({ apiUrl, onRequest: withGatewaySession })`；`withGatewaySession` 真正设置的是 `credentials: "include"`，并给状态变更请求加 `X-CSRF-Token`；
2. **创建 run 不重试**：
   - `runCreationClient = new RunsClient({ ..., callerOptions: { maxRetries: 0, fetch: ... } })`；
   - GET（恢复/读取）走 `streamRecoveryClient.fetchWithRetries`；
   - 只有创建 run 的 POST 禁用重试，避免重复创建 run；
3. **包装 `client.runs.stream`**：
   - 先 `forceChatRunStreamOptions(payload)`：设置 `streamMode` 为 `["messages-tuple","updates","custom"]` 并删除 `values`（SDK 默认 lazy message tracking 会请求 values，造成全量状态重发）；
   - 传入 `onRunCreated` 捕获 `run_id`；
   - 用 `recoverStreamReplayGaps(...)` 包一层：遇到 `StreamReplayGapError`/`gap` 时重载 durable state 并通过 `joinStream` 恢复（最多 5 次）；
   - `handleInactiveRunStream`：对已终止/不可流式 run 做短路；
4. **包装 `client.runs.joinStream`**：
   - 重连前先 `runs.get` 看 run 是否 terminal，terminal 则直接结束，避免对已清理 bridge 永久阻塞；
   - 重新连接前若有 `reconnectSnapshot`，先生产一个内部 `values` hydration 帧；
   - 同样包 `recoverStreamReplayGaps`；
5. **包装 `client.runs.cancel`**：吞掉“已完成 run 不可取消”的 409。

#### 2.5.4 SDK HTTP 层：真正调用 `fetch` 的地方

文件：`frontend/node_modules/@langchain/langgraph-sdk/dist/client.js`

**`RunsClient.stream`（约 724–759 行）** 构造请求 body 和 endpoint：

```js
async *stream(threadId, assistantId, payload) {
  const json = {
    input: payload?.input,
    command: payload?.command,
    config: payload?.config,
    context: payload?.context,
    metadata: payload?.metadata,
    stream_mode: payload?.streamMode,
    stream_subgraphs: payload?.streamSubgraphs,
    stream_resumable: payload?.streamResumable,
    assistant_id: assistantId,
    interrupt_before: payload?.interruptBefore,
    interrupt_after: payload?.interruptAfter,
    multitask_strategy: payload?.multitaskStrategy,
    on_disconnect: payload?.onDisconnect,
    ...
  };

  yield* this.streamWithRetry({
    endpoint: threadId == null ? `/runs/stream` : `/threads/${threadId}/runs/stream`,
    method: "POST",
    json,
    signal: payload?.signal,
    onInitialResponse: (response) => {
      const runMetadata = getRunMetadataFromResponse(response);
      if (runMetadata) payload?.onRunCreated?.(runMetadata);
    }
  });
}
```

**`ThreadsClient.create`（约 516–539 行）**：

```js
async create(payload) {
  return this.fetch(`/threads`, {
    method: "POST",
    json: {
      metadata: { ...payload?.metadata, graph_id: payload?.graphId },
      thread_id: payload?.threadId,
      ...
    },
    signal: payload?.signal
  });
}
```

**`BaseClient.prepareFetchOptions`（约 112–138 行）与 `streamWithRetry`（约 155–185 行）**：

```js
prepareFetchOptions(path, options) {
  ...
  if (mutatedOptions.json) {
    mutatedOptions.body = JSON.stringify(mutatedOptions.json);
    mutatedOptions.headers = mergeHeaders(mutatedOptions.headers, {
      "content-type": "application/json"
    });
    delete mutatedOptions.json;
  }
  const targetUrl = new URL(`${this.apiUrl}${path}`);
  return [targetUrl, mutatedOptions];
}

async *streamWithRetry(config) {
  const makeRequest = async (reconnectParams) => {
    ...
    let [url, init] = this.prepareFetchOptions(requestEndpoint, {
      method,
      ...
      json: isReconnect ? undefined : config.json
    });
    if (this.onRequest != null) init = await this.onRequest(url, init);
    const response = await this.asyncCaller.fetch(url.toString(), init);
    ...
    return {
      response,
      stream: response.body
        .pipeThrough(BytesLineDecoder())
        .pipeThrough(SSEDecoder())
    };
  };
}
```

`this.onRequest` 就是 [`api-client.ts`](../frontend/src/core/api/api-client.ts) 传入的 `withGatewaySession`：

```ts
function withGatewaySession(_url: URL, init: RequestInit): RequestInit {
  const prepared: RequestInit = { ...init, credentials: "include" };
  if (!isStateChangingMethod(init.method ?? "GET")) return prepared;
  const token = readCsrfCookie();
  if (!token) return prepared;
  const headers = new Headers(init.headers);
  if (!headers.has("X-CSRF-Token")) {
    headers.set("X-CSRF-Token", token);
  }
  return { ...prepared, headers };
}
```

所以**最终真正发出 `fetch` 的位置**是：

```text
@langchain/langgraph-sdk/dist/client.js 里的
this.asyncCaller.fetch(url.toString(), init)
```

最终浏览器发出的请求示例：

```http
POST http://localhost:2026/api/langgraph/threads/{threadId}/runs/stream
Content-Type: application/json

{
  "input": { "messages": [...] },
  "config": { "recursion_limit": 1000, "configurable": {...} },
  "context": { ... },
  "stream_mode": ["messages-tuple", "updates", "custom"],
  "assistant_id": "lead_agent",
  ...
}
```

新对话会先多一步：

```http
POST http://localhost:2026/api/langgraph/threads
Content-Type: application/json

{ "thread_id": "...", "metadata": {...} }
```

#### 2.5.5 关键源码位置对照表

| 步骤 | 文件 | 函数/位置 |
| --- | --- | --- |
| 输入框提交 | `frontend/src/components/workspace/input-box.tsx` | `InputBox.handleSubmit` / `submitThreadMessage` |
| 聊天页提交 | `frontend/src/components/workspace/chats/chat-page.tsx` | `ChatPage.handleSubmit` → `sendMessage` |
| 流式 Hook 提交 | `frontend/src/core/threads/hooks.ts` | `useThreadStream` → `sendMessage` → `thread.submit`（约 3387、3577 行） |
| SDK React submit | `frontend/node_modules/@langchain/langgraph-sdk/dist/react/stream.lgp.js` | `submit`（约 252-301 行；新 thread 先 `threads.create`，再 `runs.stream`） |
| SDK 客户端注册 | `frontend/src/core/api/api-client.ts` | `createCompatibleClient`（约 506 行；`LangGraphClient`、`RunsClient`、`withGatewaySession`、`client.runs.stream` 包装） |
| SDK HTTP 层 | `frontend/node_modules/@langchain/langgraph-sdk/dist/client.js` | `ThreadsClient.create`（约 516 行）、`RunsClient.stream`（约 724 行，构造 POST endpoint/JSON）、`BaseClient.streamWithRetry`（约 155 行）、`BaseClient.fetch`（约 139 行）、`prepareFetchOptions`（约 112 行） |
| SDK SSE 解码 | `frontend/node_modules/@langchain/langgraph-sdk/dist/utils/stream.js` | `streamWithRetry`（`response.body.pipeThrough(BytesLineDecoder()).pipeThrough(SSEDecoder())`） |

> 为什么在业务源码里搜不到 `fetch("/api/langgraph/...")`？因为 `useThreadStream` 只负责调用 `useStream` 暴露的 `thread.submit`，真正把 URL、method、JSON body、headers 组装成 HTTP 请求并调用 `fetch` 的是 LangGraph SDK；DeerFlow 只在 `api-client.ts` 里给 SDK 注入 `apiUrl`、`onRequest`（Cookie/CSRF）以及包装 `runs.stream`/`joinStream` 的 gap 恢复逻辑。若使用静态 demo/mock 模式，`getAPIClient` 返回 `createStaticClient()`，不会发真实网络请求。

#### 2.5.6 走读时怎么验证

1. 打开 DevTools → Network，过滤 `runs/stream`：
   - 新对话应看到两条请求：
     - `POST /api/langgraph/threads`
     - `POST /api/langgraph/threads/{threadId}/runs/stream`
   - 已有对话只看到 `POST /api/langgraph/threads/{threadId}/runs/stream`；
   - Response Headers 里应有 `Content-Location: /api/threads/{threadId}/runs/{runId}`；
   - Response 是 `text/event-stream`，能看到 `event: metadata`、`event: messages`、`event: end` 等帧。
2. 在浏览器 Console 里给 `withGatewaySession` 打断点，或在 `api-client.ts` 的 `client.runs.stream` 包装函数里 `console.log(threadId, payload)`，可以确认最终 payload；
3. 在 `frontend/src/core/threads/hooks.ts::sendMessage` 的 `thread.submit(...)` 前后打断点，可以观察提交前 payload/options；
4. 如果要断在真正 `fetch` 上，需要在 `node_modules/@langchain/langgraph-sdk/dist/client.js` 的 `asyncCaller.fetch` 附近下断点（DevTools Sources 里搜索 `asyncCaller.fetch` 或 `prepareFetchOptions`）。

### 2.6 前端如何消费返回的 SSE

`useThreadStream` 内部 `const thread = useStream<AgentThreadState>({ client: streamClient, assistantId, threadId: onStreamThreadId, reconnectOnMount: true, throttle: true, onCreated, onUpdateEvent, onError, onFinish, ... })`（[`hooks.ts`](../frontend/src/core/threads/hooks.ts) 约 2652 行）：

- **`messages-tuple`**：由 LangGraph SDK 的 StreamManager 按 message id 累积/替换消息，最终体现在 `thread.messages`；
- **`updates`**：`onUpdateEvent(data, { mutate })` 调 `hasRenderedThreadStateUpdate(data)`，再 `mutate(previous => reduceThreadStateUpdates(previous, data) ?? {})`（[`stream-state.ts`](../frontend/src/core/threads/stream-state.ts)）：
  - 只合并渲染相关的 state 字段（如 artifacts、todos、goal、promoted 等）；
  - `messages` 字段**故意排除**：消息由 SDK 的 messages-tuple 管理器负责，避免重复插入；
- **`custom`**：SDK 会把 `custom` 事件传给回调/任务上下文，DeerFlow 用 `task_*` 事件驱动子任务卡片/进度；
- **`values`**：默认聊天流不请求，但重连 hydration 或其它读取会使用；`serialize` 会去掉 `__pregel_*` 和 base64 图片等；
- **`metadata`**：`{run_id, thread_id}`；
- **`error`**：运行失败时由 worker 发布；
- **`end`**：run 结束，SDK 触发 `onFinish(state, run)`；
- **`onCreated`**：run 创建成功回调，记录 `run_id`、乐观 thread、`onStart(threadId)` 更新 URL；
- **`onError`**：清理乐观状态、重试 active run 的重连、toast 错误并刷新缓存；
- **`onFinish`**：`listeners.current.onFinish?.(state.values)` → `chat-page` 标记已读、触发通知/刷新 worker 状态；随后失效缓存。

渲染阶段：

```text
ChatPage
  ├─ <ThreadContext.Provider value={{ thread, isMock }}>
  ├─ <SearchableMessageList thread={thread} activeRunId=... />
  │     └─ <MessageList>
  │           ├─ deriveStableMessageGroups(messages, isLoading)
  │           ├─ <VirtualMessageList>
  │           ├─ <MessageListItem> / <MessageGroup>
  │           │     ├─ <MarkdownContent>（用户/AI 文本）
  │           │     ├─ <MessageReasoning>（thinking）
  │           │     ├─ <ToolCallDetails>（工具调用步骤）
  │           │     ├─ <KnowledgeCitation>（知识引用）
  │           │     └─ <SubtaskCard> / <HumanInputCard> / artifact ...
  └─ <InputBox status={thread.error ? "error" : thread.isLoading ? "streaming" : "ready"} onSubmit={handleSubmit} />
```

`useThreadStream` 最后用 `mergeMessages(effectiveHistory, renderMessages, visibleOptimisticMessages)` 合并：
- REST 分页加载的历史（`useThreadHistory` 调 `GET /api/threads/{id}/messages/page`）；
- SDK 实时流消息（`renderMessages`，经过 `useCoalescedStreamMessages` 节流）；
- 乐观消息；
并做 local turn / 重连 turn 的顺序修复（`restoreLocalTurnMessageOrder`、`restoreReconnectedTurnMessageOrder`），最终通过 `displayMessages` 返回给 `ThreadContext`。

> 走读前端建议顺序：`use-thread-chat.ts` → `chat-page.tsx` → `input-box.tsx` → `hooks.ts`（`sendMessage` / `useStream`）→ `api-client.ts` → `stream-state.ts` → `message-list.tsx`。

---

## 3. Nginx 与 Gateway HTTP 入口

### 3.1 Nginx

[`docker/nginx/nginx.conf`](../docker/nginx/nginx.conf) 中：

```nginx
location /api/langgraph/ {
    rewrite ^/api/langgraph/(.*) /api/$1 break;
    proxy_pass http://$gateway_upstream;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $forwarded_proto;
    proxy_set_header Connection '';
    proxy_set_header X-Accel-Buffering no;   # SSE 不缓冲
    client_max_body_size 20M;
    proxy_request_buffering off;
    proxy_connect_timeout 600s;
    proxy_send_timeout 600s;
    proxy_read_timeout 600s;
    chunked_transfer_encoding on;
}
```

所以浏览器请求 `POST /api/langgraph/threads/t1/runs/stream` 到达 Gateway 时是 `POST /api/threads/t1/runs/stream`。

### 3.2 Gateway 请求进入顺序

`create_app()` 中注册了多个 ASGI middleware。Starlette 的 `add_middleware` 是“后 add 的包在外层”，因此一个请求实际大致经过：

```text
TraceMiddleware（绑定 trace id）
  → CORS（若配置了跨域）
  → CSRFMiddleware（Double Submit Cookie / Origin 校验）
  → AuthMiddleware（认证、设置 request.state.user/auth_source）
  → FastAPI 路由 + @require_permission(...)
  → router handler
```

具体认证与权限细节见 [005 笔记](005-deer-flow-auth与OIDC配置详解.md)。

### 3.3 Run 请求模型

`RunCreateRequest`（[`backend/app/gateway/run_models.py`](../backend/app/gateway/run_models.py)）主要字段：

| 字段 | 含义 |
| --- | --- |
| `assistant_id` | Agent 路由标识；`lead_agent` 或自定义 agent 名 |
| `input` | Graph input，例如 `{"messages":[{"type":"human","content":"...","additional_kwargs":{...}}]}` |
| `command` | HITL resume 等 `Command` |
| `metadata` | Run 元数据（服务端会清理/重写部分字段） |
| `config` | `RunnableConfig` overrides（`configurable`/`context`/`recursion_limit` 等） |
| `context` | DeerFlow 扩展上下文（`model_name`、`thinking_enabled`、`is_plan_mode`、`subagent_enabled`、`locale`、`client_timezone` 等） |
| `stream_mode` | `values`/`messages-tuple`/`updates`/`custom`/... |
| `stream_subgraphs` | 是否流式输出子图 |
| `on_disconnect` | `cancel`（默认）或 `continue` |
| `multitask_strategy` | `reject`（默认）/`interrupt`/`rollback` |
| `interrupt_before`/`interrupt_after` | 静态中断节点 |

前端通过 `thread.submit` 发出的就是包装好的 `RunCreateRequest`。

---

## 4. Gateway 创建 Run：`stream_run` → `start_run_reporting_reuse`

### 4.1 路由：`thread_runs.stream_run`

[`backend/app/gateway/routers/thread_runs.py`](../backend/app/gateway/routers/thread_runs.py)：

```python
@router.post("/{thread_id}/runs/stream")
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def stream_run(thread_id, body: RunCreateRequest, request, idempotency_key=None):
    bridge = get_stream_bridge(request)
    run_mgr = get_run_manager(request)
    started = await start_run_reporting_reuse(body, thread_id, request, idempotency_key=...)
    record = started.record
    ...
    return StreamingResponse(
        sse_consumer(bridge, record, request, run_mgr,
                     apply_on_disconnect=started.created,
                     emit_gap_on_missing_stream=started.reused),
        media_type="text/event-stream",
        headers=sse_response_headers(content_location=f"/api/threads/{thread_id}/runs/{record.run_id}"),
    )
```

关键点：

- `@require_permission("runs", "create", owner_check=True, require_existing=True)`：校验登录身份、run 创建权限、thread 所有权；
- 同一个入口有 `create_run`（POST `/runs`，立即返回）、`stream_run`（POST `/runs/stream`）、`wait_run`（POST `/runs/wait`，等待完成返回最终 state），内部都调用 `start_run_reporting_reuse`；
- `StreamingResponse` 的 `Content-Location` 头包含 `run_id`，SDK `useStream` 用它提取 run 元数据。

### 4.1.1 从浏览器 POST 到 Gateway 路由的完整映射

#### 1. 先看两个关键 POST 的整体转向

```text
① 新对话建 thread（SDK useStream.submit 内部先调 client.threads.create）
浏览器 POST /api/langgraph/threads
  → Nginx location /api/langgraph/  rewrite: /api/langgraph/(.*) → /api/$1
  → Gateway POST /api/threads
  → app/gateway/routers/threads.py::create_thread
      @router.post("")  (router prefix="/api/threads")
      ThreadCreateRequest（body: thread_id / metadata / ...）
      → goal_thread_lock(thread_id)
      → _create_thread_locked
          → _get_or_create_thread_record（thread_store.create，写 thread_meta）
          → run_manager.reserve_thread_operation(thread_id, kind=checkpoint_write)
          → write_initial_thread_checkpoint（写空 checkpoint）
      → 返回 ThreadResponse
  → SDK 拿到 usableThreadId（就是客户端生成的 threadId）

② 创建 run 并开始 SSE
浏览器 POST /api/langgraph/threads/{thread_id}/runs/stream
  → Nginx rewrite: /api/langgraph/threads/{id}/runs/stream → /api/threads/{id}/runs/stream
  → Gateway POST /api/threads/{thread_id}/runs/stream
  → app/gateway/routers/thread_runs.py::stream_run
      @router.post("/{thread_id}/runs/stream")  (router prefix="/api/threads")
      @require_permission("runs", "create", owner_check=True, require_existing=True)
      → start_run_reporting_reuse(body, thread_id, request, ...)
          → 校验/归一化/构造 config+context/RunManager.create_or_reject
          → asyncio.create_task(run_after_metadata(record))
          → worker.run_agent(...) 在后台执行
      → return StreamingResponse(
            sse_consumer(bridge, record, request, run_mgr, ...),
            media_type="text/event-stream"
        )
```

#### 2. Nginx 如何把 `/api/langgraph/...` 变成 Gateway 路由

本地 `make dev` 使用 `docker/nginx/nginx.local.conf`，关键片段：

```nginx
location /api/langgraph/ {
    rewrite ^/api/langgraph/(.*) /api/$1 break;
    proxy_pass http://gateway;
    ...
}

upstream gateway {
    server 127.0.0.1:8001;
}
```

所以：

```text
POST http://localhost:2026/api/langgraph/threads/{threadId}/runs/stream
  → rewrite 成 /api/threads/{threadId}/runs/stream
  → proxy_pass 到 127.0.0.1:8001
```

同时：

```text
POST /api/langgraph/threads
  → rewrite 成 /api/threads
  → proxy_pass 到 127.0.0.1:8001
```

Docker Compose 下 `nginx.conf` 的 upstream 是 `gateway:8001`，逻辑相同。

#### 3. Gateway 如何接收创建 thread 的请求

文件：[`backend/app/gateway/routers/threads.py`](../backend/app/gateway/routers/threads.py)（router 定义 `APIRouter(prefix="/api/threads", tags=["threads"])`）

约 1115 行：

```python
@router.post("", response_model=ThreadResponse)
@require_permission("threads", "write")
async def create_thread(body: ThreadCreateRequest, request: Request) -> ThreadResponse:
    thread_id = resolve_thread_id(body.thread_id)
    async with goal_thread_lock(thread_id):
        return await _create_thread_locked(body, request, thread_id)
```

`_create_thread_locked` 的主要动作：

1. `get_checkpointer(request)`、`get_thread_store(request)`；
2. `_get_or_create_thread_record(...)` 写 `thread_meta`（让 thread 出现在列表/search 中）；
3. 若 checkpointer 里已有该 thread 的 checkpoint，直接幂等返回；
4. 否则 `run_manager.reserve_thread_operation(thread_id, kind=ThreadOperationKind.checkpoint_write, ...)` 抢占线程写权限；
5. `write_initial_thread_checkpoint(...)` 写空 checkpoint；
6. 返回 `ThreadResponse`。

`threads.py` 的 `create_thread` 是幂等的：如果同一 `thread_id` 的 thread/checkpoint 已存在，直接返回已有记录。

#### 4. Gateway 如何接收创建 run / SSE 的请求

文件：[`backend/app/gateway/routers/thread_runs.py`](../backend/app/gateway/routers/thread_runs.py)（router 定义 `APIRouter(prefix="/api/threads", tags=["runs"])`）

约 1398 行：

```python
@router.post("/{thread_id}/runs/stream")
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def stream_run(thread_id: ThreadId, body: RunCreateRequest, request: Request, idempotency_key=None) -> StreamingResponse:
    bridge = get_stream_bridge(request)
    run_mgr = get_run_manager(request)
    started = await start_run_reporting_reuse(
        body, thread_id, request,
        idempotency_key=_scope_http_run_idempotency_key(request, thread_id, idempotency_key),
    )
    record = started.record

    ...
    return StreamingResponse(
        sse_consumer(
            bridge, record, request, run_mgr,
            apply_on_disconnect=started.created,
            emit_gap_on_missing_stream=started.reused,
        ),
        media_type="text/event-stream",
        headers=sse_response_headers(content_location=f"/api/threads/{thread_id}/runs/{record.run_id}"),
    )
```

它内部调用 `start_run_reporting_reuse`（[`backend/app/gateway/services.py`](../backend/app/gateway/services.py) 约 2696 行），完成：

- `normalize_input` 校验输入；
- 读取 `get_run_context(request)` 获取 `app_config`/checkpointer/store/run_manager；
- 构造 `config` 和 `context`；
- 身份注入、知识库 scope 准入、项目上下文、conversation references 等；
- `run_mgr.create_or_reject(...)` 持久化准入；
- `record.task = asyncio.create_task(run_after_metadata(record))` 启动后台 worker；
- worker 执行 `run_agent()`，通过 `StreamBridge` 发布事件；`sse_consumer` 把这些事件变成 SSE 返回给浏览器。

#### 5. 中间件、权限与 CSRF

请求进入 `stream_run` / `create_thread` 之前，还会经过：

```text
TraceMiddleware
  → CORS（若配置）
  → CSRFMiddleware（校验 X-CSRF-Token / Origin）
  → AuthMiddleware（认证，填充 request.state.user）
  → FastAPI router + @require_permission(...)
```

前端 `withGatewaySession` 会自动带：

- `credentials: "include"`：浏览器发送 session cookie；
- `POST` 请求带 `X-CSRF-Token`（从 `csrf_token` cookie 读取）。

`@require_permission("runs", "create", owner_check=True, require_existing=True)` 做的是：登录身份、`runs:create` 权限、thread 所有权检查（`require_existing=True` 要求 thread 已存在）；`create_thread` 用 `threads:write` 权限。

#### 6. 不同路径的补充说明

- FastAPI 的 router prefix 决定最终路径：`threads.router` 和 `thread_runs.router` 都是 `prefix="/api/threads"`，所以 `@router.post("")` 是 `/api/threads`，`@router.post("/{thread_id}/runs/stream")` 是 `/api/threads/{thread_id}/runs/stream`；
- 如果直接调 stateless API（没有 threadId），SDK endpoint 是 `/runs/stream`（`client.js` 中 `threadId == null ? "/runs/stream" : ...`），对应 Gateway `app/gateway/routers/runs.py::stateless_stream`（router prefix `/api/runs`），其内部同样调用 `start_run_reporting_reuse`；
- 创建 thread 的 `POST /api/threads` 与 `ChatPage.ensureProjectThread`（带 `?project=` 的新对话预创建）可能都调用同一个 `create_thread` 路由；后者是前端业务主动调 `createThread(threadId, projectParam)`，SDK 的 `threads.create` 是 `thread.submit` 内部为了确保 thread 存在而调用；
- `POST /api/threads/{thread_id}/runs`（非 stream）由 `thread_runs.create_run` 处理，立即返回 `RunResponse`；`POST /api/threads/{thread_id}/runs/wait` 由 `wait_run` 处理，阻塞到完成返回最终 state；三者内部都调用 `start_run_reporting_reuse`；
- `Content-Location` 响应头包含 `run_id`，SDK `useStream` 用正则从响应头提取 run 元数据，触发 `onRunCreated`。

#### 7. 走读验证：把这两条 POST 对上号

1. 在浏览器 DevTools → Network 过滤 `runs/stream`：
   - 新对话应看到两条请求：
     - `POST /api/langgraph/threads`
     - `POST /api/langgraph/threads/{threadId}/runs/stream`
   - 已有对话只看到 `POST /api/langgraph/threads/{threadId}/runs/stream`；
   - Response Headers 里应有 `Content-Location: /api/threads/{threadId}/runs/{runId}`；
   - Response 是 `text/event-stream`，能看到 `event: metadata`、`event: messages`、`event: end` 等帧。
2. 在后端 `thread_runs.py::stream_run`、`services.py::start_run_reporting_reuse` 打断点，就能看到前端 POST 进入 Gateway 的入口；
3. 在 `threads.py::create_thread` 打断点，可以看到新对话先建 thread 的流程；
4. 在 `services.py` 里 `await run_mgr.create_or_reject(...)`、`record.task = asyncio.create_task(worker)` 处打断点，可以确认后台 worker 的创建；
5. 在 `sse_consumer` 里 `async for entry in bridge.subscribe(...)` 打断点，可以看到 SSE 帧如何被消费并输出。

### 4.2 `start_run_reporting_reuse`：准入前处理

[`backend/app/gateway/services.py`](../backend/app/gateway/services.py) 约 2696 行。按顺序：

1. **权限与校验**：
   - 若 `multitask_strategy != "reject"`，需要 `runs:cancel` 权限（interrupt/rollback 会终止已有 run）；
   - 校验 `thread_id` 格式、metadata 中不能有 legacy secret；
   - 校验请求 `stream_mode`（`normalize_stream_modes`），支持 `values/messages-tuple/updates/debug/tasks/checkpoints/custom`；
   - 取得 `bridge = get_stream_bridge(request)`、`run_mgr = get_run_manager(request)`；
   - `run_ctx = await asyncio.to_thread(get_run_context, request)`：获取当前 `app_config`（live，可热更新）以及 checkpointer/store/event_store/run event config/thread_store 等运行时单例。
2. **Model 与线程访问校验**：
   - 请求 `context.model_name` 必须在 `app_config` 的模型 allowlist 中（`ModelNotConfigured` 422）；
   - `thread_store.check_access` 校验 owner；内部 channel 调用可用受信任的 `X-DeerFlow-Owner-User-Id` 对应 owner；
   - 特殊协调 worker thread（`coord-worker-`）会走 `direct_worker_run`。
3. **输入标准化**：
   - `normalize_input(body.input, trusted_internal=...)`：
     - 只保留合法 channel；对 messages 做结构校验，剥离/标记不可信字段（如伪造的 `deerflow_*` 元数据、delegation verdict 等）；
     - `_assign_missing_run_input_message_ids` 给缺少 id 的消息补稳定 ID（便于幂等和回放）；
   - 若 `command.resume` 非空：`Command(resume=...)`，并校验 HITL approval 的 resume 请求。
4. **幂等（Idempotency-Key）**：
   - `_find_admitted_run_for_idempotency_key` 查已有 run；
   - 后续 `admit_run` 里 `create_or_reject` 也处理 key 复用；同一 key 但请求内容不同会 409；
   - managed input/queued input 有单独 hash 校验。
5. **agent factory 解析**：
   - `run_assembly(resolve_agent_factory, body.assistant_id)`；
   - `resolve_agent_factory` 返回 `assemble_lead_agent`；`assistant_id` 的自定义 agent 名会通过 `build_run_config` 注入到 `configurable.agent_name`/`context.agent_name`；
   - 放在 admission 前，确保 import/工厂解析失败不会创建 pending run。
6. **元数据与 config 构造**：
   - `resolve_request_origin(request, body.metadata)` 判断 origin（interactive / scheduled / extension_evaluation / internal）；
   - 清理/重写服务端字段：`deerflow_origin`、`deerflow_trace_id`（`ensure_trace_id()` 服务端生成）、协调 worker 专属 metadata；
   - `build_run_config(thread_id, body.config, run_metadata, assistant_id=body.assistant_id, app_config=app_config)`：
     - `recursion_limit` 夹在 server default/max 范围（见 `_clamp_recursion_limit`）；
     - 处理 `config.configurable` / `config.context`（LangGraph >=0.6 优先 `context`）；
     - 把 `thread_id` 强制设为 URL path 的 thread_id；
     - 删除客户端 `__` 前缀的私有 context 通道；
     - 自定义 agent 时写入 `agent_name` 到两处并设置 `run_name`；
     - 合并 metadata（trace id 等）。
   - `apply_checkpoint_to_run_config(...)`：处理分支/重放/checkpoint 选择（编辑重跑、regenerate 等）。
   - `merge_run_context_overrides(config, body.context, internal=...)`：把 `context` 中允许的模型/模式参数合入 `configurable` 与 `context`。
   - 校验 `hitl_approval` 的 approval mode；
   - 非内部调用执行 `strip_internal_context_keys(config)`，防止客户端伪造内部 key。
7. **知识库 scope 准入**：
   - 取当前 HumanMessage 的 `knowledge_scope`（或 recovery 场景从 checkpoint 恢复）；
   - `admit_message_knowledge_scope(...)` 校验/规范化 scope，并检查当前知识工具能力；
   - 必要时 `_validate_scope_thread_binding` 校验 thread 的 agent binding；
   - 最终写入 `admitted_knowledge_scope`，`worker.run_agent` 会再以 `execution_scope` 写入 runtime context（见 007/010）。
8. **身份注入**：
   - `inject_authenticated_user_context(config, request, internal_owner_user=..., request_context=body.context)`：
     - 清除客户端伪造的 `user_id`/server-owned keys；
     - 写入 `is_internal`、真实 `user_id`、`user_role`、`oauth_provider`、`oauth_id` 等；
     - 内部调度/渠道调用按受信任 owner 归因。
9. **项目上下文 / 会话引用 / 调度能力**：
   - `resolve_project_context(...)` 解析项目 membership 与文档 shelf，写入服务端 `PROJECT_CONTEXT_KEY`；
   - conversation references 通过 `prepare_conversation_reader` 转成受权 reader，并追加隐藏 HumanMessage "Read-only conversation references..."；
   - `prepare_scheduler_capability`（若启用 scheduler 工具）准备当前 run 的调度能力；
   - 扩展 artifact imports 校验、queued attachments 发布逻辑等（若适用）。
10. **checkpoint 准备与准入**：
    - `ensure_checkpoint_history_seeded`（确保 thread 初始 checkpoint）；
    - `ensure_share_import_history_marked`；
    - 再次检查 `require_existing_thread`（防并发删除）；
    - 启动 stream producer lease（跨进程 Redis bridge 时）；
    - 构造 `admit_run()`，调用 `run_mgr.create_or_reject(...)`（见 4.3）；
    - 若 `record.idempotency_reused` 则校验存储的请求/input/hash 与本次一致，返回 reused；否则继续。
11. **启动 worker Task**：
    - `worker = run_after_metadata(record)`；
    - `record.task = asyncio.create_task(worker)`；
    - `transfer_producer_lease(record.run_id, record.task)`（如有）；
    - 返回 `RunStart(record, created=True, reused=False)`。

### 4.3 `RunManager.create_or_reject`：线程级单写者准入

[`backend/packages/harness/deerflow/runtime/runs/manager.py`](../backend/packages/harness/deerflow/runtime/runs/manager.py) 约 2446 行：

1. 构造 pending 的 `RunRecord`（`run_id/thread_id/assistant_id/on_disconnect/metadata/kwargs/user_id/lease` 等）；
2. `async with self._admission_scope(thread_id, run_id)`：同线程的 admission gate（`_admission_locks.hold(thread_id)`）；
3. 本地 `_lock` 下：
   - 若 idempotency key 命中本地 run → 返回已有 record（`idempotency_reused=True`）；
   - 检查本线程活跃 run（`pending`/`running`/`finalizing`/`scheduled_goal_cleanup_pending`）：
     - `multitask_strategy == "reject"` → 有 inflight 则 `ConflictError`（HTTP 409）；
     - `interrupt`/`rollback` → 准备取消已有 run；
4. 持久化到 `RunStore`：
   - `create_thread_operation_atomic(...)` 在事务里插入新 run；
   - DB schema 有 `(thread_id) WHERE status IN ('pending','running')` 的唯一约束，跨进程防并发；
   - key 冲突 → 读取已有 row 生成 `store_only` handle（`idempotency_reused=True`），不会重复执行；
   - `interrupt`/`rollback` 在同一事务里标记旧 run 为 interrupted。
5. 注册本地 `_runs[run_id]`、`_index_run_locked`、arm lease deadline；若单 worker 无 store，取消本地 inflight；
6. 返回 `RunRecord`。

非 run 的线程操作（删除、checkpoint write、artifact write/archive、branch）也复用同一套 `_admit_thread_operation`，只是 `operation_kind` 不同；`reserve_thread_operation()` 为它们提供上下文管理器。核心思想：**所有会写 thread 的操作都要拿同一把线程级 admission 锁**。

### 4.4 `sse_consumer`：把 Bridge 事件写成 SSE

[`services.py`](../backend/app/gateway/services.py) 约 3816 行：

```python
async def sse_consumer(bridge, record, request, run_mgr, *, apply_on_disconnect=True, emit_gap_on_missing_stream=False):
    last_event_id = request.headers.get("Last-Event-ID")
    ...
    async for entry in bridge.subscribe(record.run_id, last_event_id=last_event_id):
        if await request.is_disconnected(): break
        if isinstance(entry, StreamGap): yield format_sse("gap", {...}); return
        if entry is HEARTBEAT_SENTINEL: ... yield ": heartbeat\n\n"; continue
        if entry is END_SENTINEL: yield format_sse("end", None, event_id=entry.id or None); return
        yield format_sse(entry.event, entry.data, event_id=entry.id or None)
    finally:
        if disconnect_observed and apply_on_disconnect and ...:
            if record.on_disconnect == DisconnectMode.cancel:
                await await_drained(run_mgr.cancel(record.run_id))
```

`format_sse`（[`services.py`](../backend/app/gateway/services.py) 约 263 行）：

```python
def format_sse(event, data, *, event_id=None):
    payload = json.dumps(data, default=str, ensure_ascii=False)
    parts = [f"event: {event}", f"data: {payload}"]
    if event_id:
        parts.append(f"id: {event_id}")
    parts.append(""); parts.append("")
    return "\n".join(parts)
```

注意：

- `apply_on_disconnect=True` 只用于创建者的原始请求；`join_run`/join stream 传 `False`，观察者断开不会触发 cancel；
- `gap` 帧没有 SSE `id:`，也不是正常 `end`，前端会把它当恢复边界而不是 run 结束；
- `end` 帧可能带 `event_id`（bridge 的 END 哨兵 id）；
- `heartbeat` 是 SSE 注释帧 `: heartbeat\n\n`，用于保活/触发孤儿检查。

---

## 5. Worker：`run_agent` 真正执行

[`backend/packages/harness/deerflow/runtime/runs/worker.py`](../backend/packages/harness/deerflow/runtime/runs/worker.py) 约 1154 行。

### 5.1 启动前 preflight

1. **解包 `RunContext`**：`ctx.checkpointer/store/event_store/run_events_config/thread_store/...`；从 `ctx.extensions` 或全局取扩展快照；
2. **模式归一化**：
   - `normalize_stream_modes(stream_modes)`（`messages-tuple` 等）；
   - `to_langgraph_stream_modes(...)`：把 `messages-tuple` 映射成 LangGraph 的 `messages`，其余原样；去重。
3. **创建 `RunJournal`**（若有 event_store）：记录 `run.start`、`llm.human.input`、`llm.ai.response`、`llm.tool.result`、`llm.error`、`context:memory`、`middleware:*` 等；
4. **MCP task 状态投影**（如有 mcp_task_repo）；
5. `await run_manager.wait_for_prior_finalizing(thread_id, run_id, abort_event=...)`：等待同线程前一个 run 完成 finalize；
6. `start_outcome = await run_manager.try_start(run_id)`：
   - pending → running 的启动屏障；如果期间被取消（`abort_event`）则 `_finish_cancellation`；
   - DB 模式下 `RunStore.start_run(run_id)` 做 CAS，若已被其他写者取消则返回 cancelled；
7. 扩展任务生命周期：`extensions.needs_task_store` / `notify_task_start`（task_id = `lead_task_id(run_id)`）；
8. `thread_store.update_status(thread_id, "running")`（非致命）；
9. checkpoint channel mode 兼容检查（full/delta 模式，`inject_checkpoint_mode`）；
10. 截 workspace 前快照（用于 workspace changes 事件），发布 `metadata` 事件：

    ```python
    await bridge.publish(run_id, "metadata", {"run_id": run_id, "thread_id": thread_id})
    ```

### 5.2 构建 runtime context 与安装

1. `_build_runtime_context(thread_id, run_id, config.get("context"), agent_app_config, task_store, extensions, ...)`：
   - 始终有 `thread_id`、`run_id`；
   - 合并调用方 `config["context"]` 的非服务端字段；
   - 写入 `app_config`、`agent_runs`、`conversation_reader`、`scheduler_capability`、`agent_mcp_authority`、`mcp_browser_user`、扩展 task store、扩展快照等；
   - `_SERVER_OWNED_RUNTIME_CONTEXT_KEYS` 里的 key 不会被调用方覆盖；
   - 从 admission 的 `PROJECT_CONTEXT_KEY` hoist 项目快照；
2. 知识 scope：`runtime_ctx[KNOWLEDGE_SCOPE_RUNTIME_KEY] = execution_scope(knowledge_scope)`（去 display）；
3. `_bind_trace_id`：写入/确保 `deerflow_trace_id`；
4. `journal` 挂到 `runtime_ctx["__run_journal"]`（供 middleware 记录审计事件）；
5. 若启用 `input_control`：创建 `RunInputControl`（steer/queue 的运行时输入控制）；
6. 若 HITL approval 启用：创建 `ApprovalRuntime` 并写入 `__tool_approval_runtime`；
7. `_install_runtime_context(config, runtime_ctx)`：把 runtime context 同步到 `config["context"]` 和 LangGraph 的 `config["configurable"]["__pregel_runtime"] = Runtime(context=runtime_ctx, store=store)`；
8. 将 `RunJournal` 加入 `config["callbacks"]`（LangChain 回调）；
9. 设置 `config["run_name"]`（`resolve_root_run_name`）。

> 后续模型节点/工具/中间件通过 `ToolRuntime.context` 读取的就是这个 `runtime_ctx`。例如知识库工具 `knowledge_search` 会从这里读取 `__knowledge_scope_execution`、`app_config`、扩展快照、`user_id`。

### 5.3 Agent 组装：`run_assembly(agent_factory, ...)` → `assemble_lead_agent`

`run_agent()` 约 1653-1665 行：

```python
with bind_agent_build_extensions(extensions), capture_assembly():
    agent_result = await run_assembly(agent_factory, **agent_factory_kwargs)
    agent = _agent_graph(agent_result)
```

`agent_factory` 是 `assemble_lead_agent`（`resolve_agent_factory` 返回）：

1. `assemble_lead_agent(config)`：
   - 解析 `AppConfig`（优先传入的 `app_config`，否则 `get_app_config()`）；
   - 冻结 checkpoint channel mode / snapshot frequency（`freeze_checkpoint_channel_mode` / `freeze_checkpoint_snapshot_frequency`）；
   - `inject_checkpoint_mode(config, mode)`；
   - 调 `_assemble_lead_agent(config, app_config=..., skill_storage=...)`。
2. `_assemble_lead_agent`：
   - 解析运行配置 `cfg = _get_runtime_config(config)`（`configurable`/`context` 中的 `model_name`、`is_plan_mode`、`subagent_enabled`、`agent_name`、`thinking_enabled`、`reasoning_effort` 等）；
   - `resolve_config_user_id(config)` 得到唯一身份；
   - 解析 agent config（自定义 agent 的 `SOUL.md`/工具配置/记忆策略等）；
   - 解析模型：
     - `_resolve_model_name(requested_model_name or agent_model_name, ...)`；
     - `_authorize_model_name(...)` / `authorize_selected_model(...)`（模型权限）；
     - `resolve_reasoning_contract(model_config)`、`resolve_reasoning_request(...)`、`resolve_model_fallbacks(...)`；
   - `chat_model = create_chat_model(name=model_name, thinking_enabled=..., reasoning_effort=..., app_config=..., attach_tracing=False, model_overrides=...)`；
   - `raw_tools = get_available_tools(...)`（见 5.4）；
   - 授权与延迟工具装配：
     - `apply_tool_authorization(authorization_candidates, context=cfg, app_config=...)`；
     - `assemble_deferred_tools(configured_tools, enabled=...)`；
     - `build_mcp_routing_middleware(...)`；
     - `get_mcp_routing_hints_prompt_section(...)`；
   - `middlewares = build_middlewares(...)`（见 5.5）；
   - `narrow_declared_tools(...)`：按 Layer1 授权结果裁剪模型可见工具声明；
   - `_insert_hitl_approval_middleware(middlewares, final_tools, ...)`：在 `ArtifactResolutionMiddleware` 之后或最前插入 `ToolApprovalMiddleware`；
   - `system_prompt = apply_prompt_template(...)`：生成系统提示词（技能索引、subagent 配置、memory、plan/capabilities、MCP routing hints 等）；
   - `bound_middlewares = normalize_middleware_state_schemas(middlewares, mode)`；
   - `verify_declared_tool_view(bound_middlewares, authorized_names=...)`；
   - `graph = create_agent(model=chat_model, tools=final_tools, middleware=bound_middlewares, system_prompt=system_prompt, state_schema=get_thread_state_schema(mode), context_schema=dict)`；
   - 返回 `LeadAgentAssembly(graph, descriptor, effective_model)`。

#### `create_chat_model`（模型工厂）

[`backend/packages/harness/deerflow/models/factory.py`](../backend/packages/harness/deerflow/models/factory.py) 约 621 行：

- `resolve_class(model_config.use, BaseChatModel)` 按 `config.yaml` 的 `use` 反射出模型类；
- 对 `ChatOpenAI` → `GuardedChatOpenAI`；`langchain_deepseek:ChatDeepSeek` → `GuardedChatDeepSeek`；`ChatAnthropic` → `GuardedChatAnthropic`；
- 合并模型 profile 的 `model`/`api_key`/`timeout`/`max_retries`/`max_tokens`/reasoning 配置；
- 处理 thinking / reasoning_effort contract、Codex 特殊逻辑；
- 实例化 `BaseChatModel` 子类返回。实际 HTTP 请求由 langchain-deepseek / OpenAI SDK 在 `astream` 时发出。

#### `get_available_tools`（工具装配）

[`backend/packages/harness/deerflow/tools/tools.py`](../backend/packages/harness/deerflow/tools/tools.py) 约 163 行：

1. `_select_tool_configs(config, groups, include_conversation_reader)` 按 `config.yaml` 的 `tools:` 选配置；
2. 对每个配置 `resolve_variable(cfg.use, BaseTool)` 实例化工具，做名称一致性检查与 sync 包装；
3. 追加内置工具 `BUILTIN_TOOLS`、scheduler 工具、MCP task 工具、`list_uploaded_files`、skill manage、subagent 工具（`task`/`task_status`/batch）、vision 工具、computer 工具等；
4. 加载 MCP 缓存工具与个人 MCP 工具；
5. 合并/去重后返回 `raw_tools`。

### 5.4 `build_middlewares`：中间件链

[`backend/packages/harness/deerflow/agents/lead_agent/agent.py`](../backend/packages/harness/deerflow/agents/lead_agent/agent.py) 约 486 行。

执行顺序规则（LangChain `create_agent`）：

- **`before_agent` / `before_model`**：列表正序（0 → N）；
- **`after_model` / `after_agent`**：列表反序（N → 0）；
- **`wrap_model_call` / `wrap_tool_call`**：列表第一项是最外层 wrapper（外 → 内）；
- 列表末尾的 `ClarificationMiddleware` 的 `after_model` 反而最早看到模型输出（详情见 [`middleware-execution-flow.md`](../backend/docs/middleware-execution-flow.md)）。

`build_middlewares` 的实际组成（按代码顺序，条件项以配置为准）：

1. **`build_lead_runtime_middlewares(...)` 返回的共享基础链**：
   - Layer 1（外→内 `wrap_model_call`）：
     - `InputSanitizationMiddleware`（最外层，净化用户/外部输入，防提示注入）
     - `KnowledgeScopeMiddleware`（把本轮知识 scope 传递给工具/模型边界）
     - `ToolOutputBudgetMiddleware`（工具输出预算/外置）
     - `ToolResultSanitizationMiddleware`（工具结果标签净化）
     - `PiiRedactionMiddleware`（若启用，最内层，先脱敏再被预算/外置）
   - Layer 2（`before_agent`/`after_agent` 线程级）：
     - `ThreadDataMiddleware`（建 workspace/uploads/outputs 目录）
     - `UploadsMiddleware`（主 Agent 才有，扫描/注入上传文件）
     - `SandboxMiddleware`（获取/释放沙箱、技能投影）
   - Layer 3（尾部/工具包装链）：
     - `DanglingToolCallMiddleware`（修补悬空 tool call/缺 ToolMessage）
     - `LLMErrorHandlingMiddleware`（模型错误/空回复兜底、fallback）
     - `ToolReceiptMiddleware`（若启用，最外层工具收据）
     - `ArtifactResolutionMiddleware`（工具 artifact handle 解析）
     - `GuardrailMiddleware`（授权/护栏，若配置）
     - `SandboxAuditMiddleware`
     - `ReadBeforeWriteMiddleware`（若启用，写前必须读）
     - `HarnessGuardMiddleware`（若启用）
     - `ToolProgressMiddleware`（若启用）
     - `ToolErrorHandlingMiddleware`（最内层工具包装，统一 tool 错误/元数据）
     - `ArtifactCaptureMiddleware`（若启用）
2. **Lead 专属中间件**（按 `build_middlewares` 追加顺序）：
   - `DynamicContextMiddleware`：把日期（以及可选记忆）作为 `<system-reminder>` 注入首条 HumanMessage，保持 system prompt 静态利于 prefix cache；
   - `SkillActivationMiddleware`：处理 `/skill-name` 显式激活、技能上下文；
   - `DeferredToolPromotionAuditMiddleware`（若 deferred MCP 工具）；
   - `DurableContextMiddleware`：管理压缩后的持久上下文（summary、技能、task continuity、tool artifacts）；
   - `DeerFlowSummarizationMiddleware`（若启用）：上下文摘要压缩；
   - `TodoMiddleware`（plan_mode 时启用）；
   - `TokenUsageMiddleware`（若启用）；
   - `TitleMiddleware`：`after_model` 生成/更新标题；
   - `MemoryMiddleware`（若启用）：记忆读取/写入策略；
   - `ViewImageMiddleware`（模型支持 vision 时）；
   - `ComputerObservationMiddleware`（若 computer use 启用）；
   - `mcp_routing_middleware`（MCP 路由提示/自动提升）；
   - `DeferredToolFilterMiddleware`（隐藏 defer 工具 schema 直到 `tool_search` 提升）；
   - `ContextUsageMiddleware`（若启用，记录 context 组成）；
   - `SystemMessageCoalescingMiddleware`（合并多个 SystemMessage 为开头一条，兼容严格 provider）；
   - `LoopDetectionMiddleware`（若启用）；
   - `SubagentLimitMiddleware`（若启用 subagent）；
   - `RunInputReplanMiddleware`（若启用 run input steer/queue）；
   - `TokenBudgetMiddleware`（若启用）；
   - `CompletedSubagentUsageMiddleware`（条件启用）；
   - `ModelContentCompatibilityMiddleware`（降级不兼容内容块）；
   - `ContextBudgetMiddleware`（请求副本的 context window 兜底裁剪）；
   - 自定义 `custom_middlewares` 与 `load_configured_extension_middlewares`；
   - `TerminalResponseMiddleware`、`ModelLengthFinishReasonMiddleware`、`SafetyFinishReasonMiddleware`（若启用）、`ComputerTakeoverMiddleware`（若启用）；
   - `ClarificationMiddleware`（代码中近乎最后）；
   - `RunInputMiddleware`（若启用 run input）；
   - `compose_with_extensions(...)` 合并扩展贡献的 middleware（按扩展 API 的 scope/ordering 规则）；
   - 若有 run input control，`RunInputAdmissionMiddleware` 插到最前。
3. 之后 `narrow_declared_tools`、`_insert_hitl_approval_middleware` 再插入 `ToolApprovalMiddleware`。

> 走读建议：不要一开始背完整列表。先读 `InputSanitizationMiddleware`、`ThreadDataMiddleware`、`SandboxMiddleware`、`DynamicContextMiddleware`、`SummarizationMiddleware`、`TitleMiddleware`、`MemoryMiddleware`、`ClarificationMiddleware`、`ToolApprovalMiddleware`、`LLMErrorHandlingMiddleware` 这几个主干，再按需展开其它。

### 5.5 组装完后的收尾

`run_agent` 在 `run_assembly` 之后：

- 记录 `LeadAgentAssembly` 的 assembly evidence（`record_assembly_evidence`）；
- 解析 `effective_model = _assembled_model_name(agent_result) or record.model_name`，若和 `record.model_name` 不同则 `run_manager.update_model_name(...)`；
- 给 `config`/`initial_runnable_config` 注入 Langfuse/LangSmith 元数据（trace id、user id、assistant、model）；
- `agent.checkpointer = checkpointer`、`agent.store = store`；
- 设置 `interrupt_before` / `interrupt_after`（若请求指定）；
- 捕获 pre-run rollback point（`_capture_rollback_point`）并读取 `pre_existing_message_ids`（用于回滚和错误 fallback 去重）；
- 若当前是 delta checkpoint 的旧 checkpoint resume，`_linearize_delta_checkpoint_resume` 做线性化；
- 设置 scheduled goal（定时任务场景）、清理 stale goal；
- 更新 `runtime_ctx`（`CURRENT_RUN_PRE_EXISTING_MESSAGE_IDS_KEY` 等）并重新 `_install_runtime_context`。

### 5.6 `_stream_once`：调用 `agent.astream` 并发布事件

`_stream_once(input_payload, stream_config)`（约 1903 行）：

1. 生成 invocation id（`uuid4().hex`），写入 `stream_config["metadata"]["__graph_invocation_id"]`；
2. 对每个 invocation 设置 root run id（`stream_config["run_id"]`、`journal.step_limit_root`）；
3. `async with _checkpoint_thread_lock(thread_id):` 持有线程级 checkpoint 锁；
4. 调用 LangGraph：

   - **单 mode 且不 stream subgraphs**：
     ```python
     stream = agent.astream(input_payload, config=stream_config, stream_mode=single_mode)
     async for chunk in _graph_stream_events(stream, ...):
         ...
         single_payload = serialize(chunk, mode=single_mode)
         await bridge.publish(run_id, sse_event, single_payload)
     ```
   - **多 mode 或 subgraphs**：
     ```python
     stream = agent.astream(input_payload, config=stream_config, stream_mode=lg_modes, subgraphs=stream_subgraphs)
     async for item in ...:
         mode, chunk, namespace = _unpack_stream_item(item, lg_modes, stream_subgraphs)
         ...
         await _publish_stream_item(bridge=..., run_id=..., mode=mode, chunk=chunk, namespace=namespace, ...)
     ```
5. 处理每个 chunk：
   - 检查 `record.abort_event`，若取消则 break 并关闭 stream；
   - 检测 LLM error fallback 标记（`llm_error_fallback_message`，只扫描 root namespace）；
   - `observe_stream_pause(mode, chunk, namespace)` 记录 interrupt/待澄清状态；
   - `_publish_stream_item`：
     - `_lg_mode_to_sse_event(mode)`（目前 1:1）；
     - `_compose_sse_event(event, namespace)`：非 root namespace 变成 `mode|ns1|ns2`（防止 subgraph 的 values/messages 污染父线程视图）；
     - `serialize(chunk, mode=mode)`；
     - `values` 帧用 `seq_stamper.stamp(payload)` 附加 message seq（便于前端把历史/实时消息排序）；
     - `file_tool_chunk_batcher` 对大文件工具消息做合批；
     - `subagent_events.add(chunk)` 收集 `task_*` custom 事件以批量落盘；
   - `partial_assistant_response.observe(chunk)` 记录中断时已生成的 AI 文本；
6. 多层 `finally` 确保 `close_agent_stream(stream)`，避免泄漏；
7. 关闭后若 `file_tool_chunk_batcher` 还有 pending chunk，flush 发布。

### 5.7 最终状态与 `finalize()`

`run_agent` 在流结束后（约 2108 行起）：

1. **取消**：`record.abort_event.is_set()` → `_finish_cancellation(record.abort_action)`：
   - `interrupt`：`set_status(interrupted)`，保留 checkpoint；
   - `rollback`：`set_status(error, "Rolled back by user")`，并按 rollback point 恢复 checkpoint；
2. **LLM fallback**：若存在 provider 失败 fallback 标记 → `set_status_if_not_cancelled(error, error=...)`；
3. **正常完成**：
   - 若有 delivery error（例如需要交付但没产物）→ `error`；
   - 若 `pending_pause`（interrupt/human input 等待）→ `waiting_for_input`；
   - 否则 `success`；
   - `set_status_if_not_cancelled(...)` 支持与并发 cancel 竞争（取消优先）；
4. **异常**：`except Exception` → 记录日志、`set_status_if_not_cancelled(error)`，发布 `error` 帧（或延迟到 finalize 发布）；
5. **finally → `finalize()`**（约 2310 行）：
   - 关闭 input control、确认 checkpoint receipt；
   - 编辑重跑失败回滚；
   - flush subagent step events；
   - 记录 workspace changes；
   - `journal.flush()`（把回调事件写入 `RunEventStore`）；`_persist_delivery_receipt`；
   - 写入 completion data（token usage/cost 等）；
   - 记录 run duration 到 checkpoint；
   - scheduled goal 清理；
   - title 回写（读取 checkpoint title 更新 thread_meta display name）；
   - 扩展 task stop 通知；
   - `journal.finish_evidence(before_receipt=confirm_terminal)`：确认 `run.terminal`、发布 `run.end`、封存证据；
   - `set_finalizing(false)`；
   - `bridge.publish_end(run_id)`：通知 `sse_consumer` 发送 `end`；
   - 异常路径在 `deferred_finalization_interrupt` 中重抛，但保证收尾完成。

`sse_consumer` 收到 `END_SENTINEL` 后输出 `event: end`，HTTP 连接结束；前端 SDK 触发 `onFinish`。

---

## 6. `create_agent` 内部：模型与工具循环

DeerFlow 把实际的 agent loop 委托给 LangChain `create_agent`（[`backend/packages/harness/deerflow/agents/lead_agent/agent.py`](../backend/packages/harness/deerflow/agents/lead_agent/agent.py) 中 `create_agent(...)` 调用）。可以按下面的心智模型理解一次模型调用：

```text
agent.astream(input={"messages": [HumanMessage...]}, config=stream_config, stream_mode=["messages","updates","custom"])
  │
  ▼
LangGraph 编译图（create_agent 生成）
  ├─ before_agent hooks（ThreadData / Uploads / Sandbox / ...）
  ├─ 模型循环：
  │    ├─ before_model hooks（Summarization / 其它）
  │    ├─ wrap_model_call（InputSanitization → KnowledgeScope → ToolOutputBudget → ToolResultSanitization → PII → ...）
  │    ├─ chat_model.ainvoke/astream（GuardedChatDeepSeek / ChatDeepSeek → DeepSeek API）
  │    ├─ after_model hooks（反序：Clarification / Safety / ModelLength / Terminal / Title / LoopDetection / ...）
  │    └─ 若 AIMessage 含 tool_calls → 工具节点：
  │          wrap_tool_call（ToolReceipt → Guardrail/SandboxAudit/ReadBeforeWrite → ToolProgress → ToolErrorHandling → ...）
  │          → 执行对应工具 → ToolMessage → 回到模型循环
  ╰─ 无 tool_calls 或硬停止 → 结束
  ▼
每个节点/流式 chunk 通过 agent.astream 产出：
  ("messages", (AIMessageChunk/ToolMessage, metadata))
  ("updates", {node_name: {...}})
  ("custom", {...})
  ("values", {完整状态...})  # 若请求
  ▼
worker._stream_once → serialize → bridge.publish → sse_consumer → 浏览器
```

几个关键点：

1. **模型绑定**：`create_agent(model=chat_model, tools=final_tools, ...)` 在模型请求时把 `final_tools` 的 schema（经 `narrow_declared_tools`/deferred filter 后的可见工具）绑定给 ChatModel；
2. **system prompt**：`apply_prompt_template(...)` 生成的基础 system prompt 与 middleware 动态注入的 `<system-reminder>`/memory/durable context 分离；`SystemMessageCoalescingMiddleware` 负责合并 SystemMessage；
3. **state**：`state_schema=get_thread_state_schema(mode)` 是 `ThreadState`（继承 LangGraph `AgentState`），字段包括 `messages`、`title`、`artifacts`、`todos`、`goal`、`viewed_images`、`promoted`、`delegations`、`skill_context`、`tool_artifacts`、`summary_text` 等，各有 reducer（见 [`thread_state.py`](../backend/packages/harness/deerflow/agents/thread_state.py)）；
4. **checkpoint**：`agent.checkpointer = checkpointer` 让 LangGraph 在每个 super-step 保存 checkpoint，线程状态按 `thread_id` 隔离；
5. **流式 token**：模型 `astream` 产出的 `AIMessageChunk` 通过 LangGraph `stream_mode="messages"`（前端协议叫 `messages-tuple`）进入 `worker`；
6. **工具调用**：`AIMessage.tool_calls` 触发 LangGraph ToolNode，调用工具函数（如 `bash`、`web_search`、`knowledge_search`、`task` 等）；工具返回 `ToolMessage` 后下一轮模型调用。工具的运行时依赖从 `ToolRuntime.context`（即 worker 注入的 `runtime_ctx`）获取；
7. **turn 结束后**：checkpoint 保存到 `thread_id`，`run_agent` 通过 `RunJournal` 将 LLM/tool 事件写入 `RunEventStore`，并最终发布 `end`。

---

## 7. SSE 事件、StreamBridge 与前端状态对应

### 7.1 事件流类型

| SSE event | 来源 | 典型 payload | 前端处理 |
| --- | --- | --- | --- |
| `metadata` | worker 启动时发布 | `{run_id, thread_id}` | SDK `onCreated` / run 元数据 |
| `messages`（前端请求 `messages-tuple`） | LangGraph `stream_mode="messages"`，`serialize_messages_tuple` | `[message_chunk_dict, metadata_dict]` | SDK 按 message id 累积 `AIMessageChunk`、替换完整消息；`thread.messages` |
| `updates` | LangGraph `stream_mode="updates"` | `{node_name: state_update}` | `onUpdateEvent` → `reduceThreadStateUpdates`（artifacts/todos/goal 等；不含 messages） |
| `custom` | `StreamWriter` / `dispatch_custom_event`（`deerflow.utils.custom_events`） | 任意 dict，常含 `type`（如 `task_started`/`task_running`/`task_completed`） | 子任务卡片、进度、自定义扩展 |
| `values` | LangGraph `stream_mode="values"`（可选；重连 hydration 会用） | 完整 `ThreadState` 快照（经 `serialize_channel_values_for_api`） | SDK 合并/覆盖 state；聊天默认不请求以免全量重发 |
| `error` | worker 异常/交付失败 | `{name, message}` | SDK `onError`、toast、缓存刷新 |
| `end` | `bridge.publish_end` → `sse_consumer` | `null` | SDK 触发 `onFinish`，关闭流 |
| `gap` | `StreamGap`（保留窗口被裁剪/流已清理） | `{code:"stream_replay_gap", run_id, requested_event_id, earliest_available_event_id, latest_available_event_id, recovery:"reload_durable_state"}` | `api-client.ts` `recoverStreamReplayGaps` 重载 durable state 并重新 join |
| `: heartbeat` | SSE 注释帧 | 空 | 保活/触发孤儿检查 |

### 7.2 断线、重连与 gap

- `StreamBridge`（Memory/Redis）保留 `queue_maxsize`（默认 256）条数据事件；每个事件有递增 `id`（SSE `id:`）；
- 浏览器断线重连带 `Last-Event-ID`；若 cursor 仍在窗口内，从下一条事件继续；若已被裁剪，bridge 返回 `StreamGap`，`sse_consumer` 发 `gap` 帧并关闭订阅；
- 前端 `recoverStreamReplayGaps`（[`api-client.ts`](../frontend/src/core/api/api-client.ts) 约 400-480 行）：
  - 收到 `gap` 后不把 run 当结束、不取消 run；
  - 重新加载 durable state（thread checkpoint / history），再用 `latest_available_event_id` 或空 cursor `joinStream`；
  - 最多连续恢复 5 次，超过抛 `StreamReplayGapError`；
- `useThreadStream` 还有 `reconnectOnMount: true`，页面刷新后自动尝试 join 当前活跃 run；
- 若 run 已 terminal，`joinStream` 先 `runs.get` 短路返回，不会卡死。

### 7.3 `RunJournal` 与 Run Event Stream

- `RunJournal` 是 LangChain callback handler，注册在 `config["callbacks"]`；
- 产生的持久事件（节选）：`run.start`、`llm.human.input`、`llm.ai.response`、`llm.tool.result`、`llm.error`、`context:memory`、`middleware:*`、`subagent.start/step/end`、`run.end`、`run.terminal`；
- `RunEventStore` 后端：`memory`/`db`/`jsonl` 或扩展注册的后端（`run_events.backend`）；
- `run_events` 与 SSE 是两条平行通道：SSE 面向实时消费，RunEventStore 面向审计、历史回放、token usage 聚合、Workspace changes；
- 可见性：`category="message"` 只代表可进入消息投影，历史接口还会过滤 middleware 消息、subagent AI 响应、被 regenerate 替代的 run 等。

---

## 8. 用两个例子把链路串起来

### 8.1 例 1：无工具调用的“你好”

1. `InputBox.handleSubmit` → `submitThreadMessage` 组装 human message → `ChatPage.handleSubmit` 调 `sendMessage`；
2. `sendMessage` 设置 optimistic human message，`thread.submit` 发 `POST /api/langgraph/threads/{threadId}/runs/stream`，body 含 `input.messages`、`context`（mode/model 等）、`config.recursion_limit`、`stream_mode: ["messages-tuple","updates","custom"]`；
3. Nginx rewrite → `thread_runs.stream_run` → `start_run_reporting_reuse` 校验/构造 config/context → `RunManager.create_or_reject` 写 pending run → `asyncio.create_task(run_after_metadata)`；
4. `stream_run` 返回 `StreamingResponse(sse_consumer)`；客户端保持连接；
5. worker `run_agent`：
   - `try_start` → running；
   - `assemble_lead_agent` 创建 `chat_model`、`tools`、`middlewares`、`create_agent` graph；
   - `_stream_once` 调 `agent.astream()`；
   - middleware 链把 system prompt + human message + 动态 context 发给 `GuardedChatDeepSeek`；
   - DeepSeek 流式返回 `AIMessageChunk` → LangGraph `messages` mode → `serialize` → `bridge.publish(run_id, "messages", [chunk, metadata])`；
   - 若干 token 后模型结束（无 tool_calls）→ checkpoint 保存；
   - `set_status_if_not_cancelled(success)` → finalize：journal flush、evidence seal、`bridge.publish_end`；
6. `sse_consumer` 持续从 `bridge.subscribe` 读事件并输出 `event: metadata`、多条 `event: messages`、`event: end`；
7. 浏览器 SDK 累积 `messages-tuple` 到 `thread.messages`；`onFinish` 触发 `chat-page` 的 `onFinish`（标记已读/通知）并刷新 thread 缓存；`MessageList` 渲染 AI 回答。

### 8.2 例 2：带工具调用的“帮我查一下今天的北京天气”

前半段与例 1 相同，直到模型第一次返回：

1. `GuardedChatDeepSeek` 的流式 `AIMessageChunk` 带 `tool_calls`（例如调用 `web_search`/某个 MCP 工具/`bash`）；
2. LangGraph 将该 `AIMessage` 写入 state，路由到 tools 节点；
3. 工具调用经过 middleware 链（`wrap_tool_call`：`ToolReceiptMiddleware` → `GuardrailMiddleware`/`SandboxAuditMiddleware`/`ReadBeforeWriteMiddleware` → `ToolProgressMiddleware` → `ToolErrorHandlingMiddleware` 等）；
4. 工具执行：例如 `web_search` 调用外部搜索服务，或 `bash` 通过 `SandboxMiddleware` 获取的沙箱执行命令，或 `knowledge_search` 调 `providers.search_provider` 检索知识库；返回 `ToolMessage`；
5. `ToolMessage` 经过 `ToolOutputBudgetMiddleware`/`ToolResultSanitizationMiddleware` 等（可能外部化成文件、预算裁剪、知识 citation 处理）；
6. 工具结果写入 state 后，LangGraph 再次进入模型节点，模型基于 `ToolMessage` 生成最终 `AIMessage`；
7. 最终 `AIMessage` 无 tool_calls → graph 结束；
8. 整个过程：
   - `messages` 事件持续流出（AI chunks + ToolMessage）；
   - `updates` 事件流节点更新（中间件/状态变化）；
   - 若有子代理，`task_*` custom 事件流到前端（`SubtaskCard`）；
   - `RunJournal` 记录 `llm.ai.response`、`llm.tool.result`、`middleware:*` 等持久事件；
9. `run_agent` 完成 `success`、finalize、`publish_end`，前端渲染工具步骤与最终回答。

---

## 9. 自己完整走读一遍的建议

### 9.1 断点/日志清单

| 位置 | 建议断点/日志 | 观察什么 |
| --- | --- | --- |
| 浏览器 Network | `POST /api/langgraph/threads/{id}/runs/stream` | 请求体 `input/models/context/stream_mode`；响应 SSE 帧 |
| 浏览器 Console | `withGatewaySession` / gap recovery 日志 | Cookie 是否带上、是否触发 gap |
| `frontend/src/components/workspace/input-box.tsx` | `submitThreadMessage`、`handleSubmit` | 最终 `message`、`submitOptions.additionalKwargs` |
| `frontend/src/components/workspace/chats/chat-page.tsx` | `handleSubmit`、`onStart`、`onFinish` | `currentKnowledgeScopeSnapshot`、`runModelContext`、threadId 更新 |
| `frontend/src/core/threads/hooks.ts` | `sendMessage`、`buildRunContext`、`onUpdateEvent`、`onFinish` | 提交 payload、context、乐观消息、state 合并 |
| `frontend/src/core/api/api-client.ts` | `client.runs.stream`、`recoverStreamReplayGaps` | stream modes、gap 恢复 |
| `backend/app/gateway/routers/thread_runs.py` | `stream_run` | `start_run_reporting_reuse` 返回值、record、StreamingResponse |
| `backend/app/gateway/services.py` | `start_run_reporting_reuse`、`sse_consumer`、`format_sse` | 准入步骤、SSE 帧、disconnect 行为 |
| `backend/packages/harness/deerflow/runtime/runs/manager.py` | `create_or_reject`、`try_start`、`set_status_if_not_cancelled` | 本地 inflight 检查、store 写入、状态流转 |
| `backend/packages/harness/deerflow/runtime/runs/worker.py` | `run_agent`、`_stream_once`、`_publish_stream_item`、`finalize` | `runtime_ctx`、astream chunk、publish、终态 |
| `backend/packages/harness/deerflow/agents/lead_agent/agent.py` | `assemble_lead_agent`、`build_middlewares`、`get_available_tools`、`create_chat_model`、`create_agent` | model/tools/middleware/system_prompt |
| `backend/packages/harness/deerflow/models/factory.py` | `create_chat_model` | 模型类解析与实例化 |
| `backend/packages/harness/deerflow/agents/middlewares/*` | 各 middleware 的 `before_model`/`wrap_model_call`/`after_model`/`wrap_tool_call` | 请求如何被改写/拦截 |

### 9.2 建议的阅读顺序（避免一开始陷入细节）

1. `docs`：`backend/docs/ARCHITECTURE.md`、`STREAMING.md`、`RUN_EVENT_STREAM.md`、`middleware-execution-flow.md`；
2. 前端主链：`use-thread-chat.ts` → `chat-page.tsx` → `input-box.tsx` → `hooks.ts`（`useThreadStream`/`sendMessage`）→ `api-client.ts` → `stream-state.ts`；
3. 网关入口：`thread_runs.py::stream_run` → `services.py::start_run_reporting_reuse` → `manager.py::create_or_reject` → `services.py::sse_consumer`；
4. Worker：`worker.py::run_agent`（按 5.1 → 5.2 → 5.3 → 5.6 → 5.7 分段读）→ `lead_agent/agent.py`（`assemble_lead_agent` / `build_middlewares`）→ `models/factory.py` → `tools/tools.py`；
5. 回看事件与前端消费：`runtime/serialization.py` → `runtime/stream_bridge/memory.py` → `hooks.ts` 的 `onUpdateEvent`/`onFinish` → `message-list.tsx`。

### 9.3 建议亲手做的实验

1. 发一条普通消息，在浏览器 Network 选中 `/runs/stream` 请求，查看 Response 中的 `event:`/`data:`/`id:` 序列；
2. 在 `thread_runs.stream_run`、`RunManager.create_or_reject`、`worker.run_agent`、`_stream_once`、`_publish_stream_item`、`sse_consumer` 打断点，完整走一次；
3. 在 `build_middlewares` 中选几个 middleware（`InputSanitizationMiddleware`、`DynamicContextMiddleware`、`SummarizationMiddleware`、`TitleMiddleware`、`ClarificationMiddleware`）打断点，观察 `ModelRequest` 在 `wrap_model_call` 前后的变化；
4. 让模型调用一个工具（如 `web_search` 或 `bash`），观察 `messages` 事件里的 `ToolMessage`、`updates` 事件与 RunJournal 的 `llm.tool.result`；
5. 刷新页面或断网重连，观察 `Last-Event-ID`、`join`/`joinStream` 与 `gap` 逻辑；
6. 用 `make dev-daemon` 启动后查看 `logs/gateway.log` 和 `logs/frontend.log`，对照日志时间线。

---

## 10. 自测题（附简答）

1. **从 `InputBox` 提交到真正发 HTTP 请求，中间经过哪些函数？**  
   `InputBox.handleSubmit` → `InputBox.submitThreadMessage` → `ChatPage.handleSubmit` → `useThreadStream.sendMessage` → `thread.submit`（LangGraph SDK `useStream`）→ `client.runs.stream`（`api-client.ts` 包装）→ `POST /api/langgraph/threads/{thread_id}/runs/stream`（或 stateless `/api/langgraph/runs/stream`）。
2. **Nginx 如何把 `/api/langgraph/...` 变成 Gateway 路由？**  
   `location /api/langgraph/` 用 `rewrite ^/api/langgraph/(.*) /api/$1 break;` 重写后 `proxy_pass` 到 Gateway :8001，并关闭 `X-Accel-Buffering`、设置长超时支持 SSE。
3. **`stream_run` 为什么先返回 `StreamingResponse`，run 却能在后台跑？**  
   `start_run_reporting_reuse` 内 `record.task = asyncio.create_task(run_after_metadata(record))` 创建后台 task；`stream_run` 只返回 `sse_consumer` 作为响应体，生产者和 HTTP 消费者通过 `StreamBridge` 解耦。
4. **为什么一个线程不能同时有两个 run？靠什么保证？**  
   `RunManager._admit_thread_operation` 在本地 `_admission_locks`/`_lock` 下检查 inflight，再通过 `RunStore.create_thread_operation_atomic` 的数据库唯一约束跨进程仲裁；默认 `multitask_strategy="reject"` 冲突时 HTTP 409。
5. **前端默认请求哪些 stream mode？为什么去掉 `values`？**  
   `CHAT_RUN_STREAM_MODES = ["messages-tuple","updates","custom"]`，`forceChatRunStreamOptions` 删除 `values`；因为 SDK 默认 lazy message tracking 会请求 values 重发完整 thread state，聊天只需要增量事件。
6. **`messages-tuple` 和后端 `stream_mode="messages"` 的关系？**  
   它们表示同一类 LLM token/tool message delta，但位于不同协议层：HTTP SDK 叫 `messages-tuple`；LangGraph `agent.astream` 叫 `messages`；worker 用 `to_langgraph_stream_modes` 把前者映射成后者。
7. **`onUpdateEvent` 为什么不在 `reduceThreadStateUpdates` 里处理 `messages`？**  
   因为 `messages-tuple` 事件已经由 SDK 的 StreamManager 按 message id 累积/替换；如果再通过 `updates` 的 messages 更新合入，会重复消息并绕过 chunk 合并逻辑。
8. **`run_agent` 如何让工具/中间件拿到 `app_config`、user_id、知识 scope？**  
   通过 `_build_runtime_context` + `_install_runtime_context` 把 `Runtime(context=runtime_ctx, store=store)` 挂到 `config["configurable"]["__pregel_runtime"]`；LangGraph 把它暴露成 `ToolRuntime.context`。
9. **`authenticated_user_id` 与 `user_id` 的区别在 run 链路哪里体现？**  
   `inject_authenticated_user_context` 从 `request.state.user` 写入 `config.context.user_id`；`authenticated_user_id` 是认证边界 ContextVar（`bind_authenticated_user`/`get_authenticated_user_id`），由 `search_provider` 读取，不从 run context 读取；工具/Provider 不能把 `user_id` 当授权证明。
10. **SSE 断线会发生什么？`Last-Event-ID` 和 `gap` 各起什么作用？**  
    `sse_consumer` 从 `request.headers["Last-Event-ID"]` 传给 `bridge.subscribe`；如果游标在保留窗口内则重放，否则桥返回 `StreamGap`，SSE 发送 `gap` 事件并关闭订阅；前端 `recoverStreamReplayGaps` 重新加载 durable state 并 join，不把 gap 当 run 结束。`on_disconnect="cancel"` 且创建者断线时才会取消后台 run，observer join 不会。
11. **`run_agent` 最终状态如何决定？`success`/`waiting_for_input`/`error`/`interrupted` 分别从哪里来？**  
    abort_event → `_finish_cancellation`（interrupt 或 rollback）；LLM fallback/未捕获异常/delivery error → `error`；正常流转但有 pending_pause/interrupt → `waiting_for_input`；否则 `success`。`finalize()` 之后 `bridge.publish_end` 结束 SSE。
12. **`RunJournal` 与 SSE 的关系是什么？**  
    两者并行：SSE 是实时事件流（`StreamBridge` → `sse_consumer`），`RunJournal` 是 LangChain callback 驱动并写入 `RunEventStore` 的可审计事件流（`run.start`/`llm.ai.response`/`llm.tool.result`/`run.end`等）；SSE 丢失不影响持久事件，事件存储也可用于历史/调试/usage 聚合。

---

## 11. 源码索引

| 主题 | 源码 |
| --- | --- |
| 前端聊天入口 | [`chat-page.tsx`](../frontend/src/components/workspace/chats/chat-page.tsx)、[`use-thread-chat.ts`](../frontend/src/components/workspace/chats/use-thread-chat.ts) |
| 输入框 | [`input-box.tsx`](../frontend/src/components/workspace/input-box.tsx) |
| 流式 Hook | [`hooks.ts`](../frontend/src/core/threads/hooks.ts) |
| API Client / 重连 | [`api-client.ts`](../frontend/src/core/api/api-client.ts)、[`stream-mode.ts`](../frontend/src/core/api/stream-mode.ts) |
| 状态归并 | [`stream-state.ts`](../frontend/src/core/threads/stream-state.ts) |
| 消息渲染 | [`message-list.tsx`](../frontend/src/components/workspace/messages/message-list.tsx)、[`message-list-item.tsx`](../frontend/src/components/workspace/messages/message-list-item.tsx)、[`message-group.tsx`](../frontend/src/components/workspace/messages/message-group.tsx) |
| Nginx | [`docker/nginx/nginx.conf`](../docker/nginx/nginx.conf) |
| Gateway 创建/路由 | [`app.py`](../backend/app/gateway/app.py)、[`thread_runs.py`](../backend/app/gateway/routers/thread_runs.py)、[`runs.py`](../backend/app/gateway/routers/runs.py) |
| Run 准入/SSE | [`services.py`](../backend/app/gateway/services.py)、[`run_models.py`](../backend/app/gateway/run_models.py) |
| Runtime 单例 | [`deps.py`](../backend/app/gateway/deps.py) |
| RunManager | [`manager.py`](../backend/packages/harness/deerflow/runtime/runs/manager.py)、[`schemas.py`](../backend/packages/harness/deerflow/runtime/runs/schemas.py) |
| Worker | [`worker.py`](../backend/packages/harness/deerflow/runtime/runs/worker.py) |
| Agent 组装 | [`agent.py`](../backend/packages/harness/deerflow/agents/lead_agent/agent.py)、[`prompt.py`](../backend/packages/harness/deerflow/agents/lead_agent/prompt.py) |
| Middleware 执行说明 | [`middleware-execution-flow.md`](../backend/docs/middleware-execution-flow.md) |
| 工具装配 | [`tools.py`](../backend/packages/harness/deerflow/tools/tools.py) |
| 模型工厂 | [`factory.py`](../backend/packages/harness/deerflow/models/factory.py) |
| 流桥 | [`stream_bridge/base.py`](../backend/packages/harness/deerflow/runtime/stream_bridge/base.py)、[`stream_bridge/memory.py`](../backend/packages/harness/deerflow/runtime/stream_bridge/memory.py) |
| 序列化 | [`serialization.py`](../backend/packages/harness/deerflow/runtime/serialization.py) |
| 流模式 | [`stream_modes.py`](../backend/packages/harness/deerflow/runtime/stream_modes.py) |
| ThreadState | [`thread_state.py`](../backend/packages/harness/deerflow/agents/thread_state.py) |
| 运行事件规范 | [`RUN_EVENT_STREAM.md`](../backend/docs/RUN_EVENT_STREAM.md)、[`STREAMING.md`](../backend/docs/STREAMING.md) |
| 线程生命周期 | [`THREAD_LIFECYCLE.md`](../backend/docs/THREAD_LIFECYCLE.md) |
