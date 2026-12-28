# DeerFlow 学习笔记索引

> 按编号倒序排列。部分笔记包含公司业务接口示例、人员/客户信息或内部部署资料，对外分享前请按公司要求脱敏。

| 编号 | 笔记 | 内容摘要 |
| --- | --- | --- |
| 021 | [021 - DeerFlow Sandbox 面试题与回答](021-deerflow-sandbox面试题与回答.md) | Sandbox 面试专项：60 秒介绍稿与白板架构图；62 道分类面试题（基础概念、配置选型、生命周期并发、安全隔离、可靠性恢复、AIO/BoxLite 细节、自定义开发、测试排障）逐题给出考什么/参考回答/加分追问；连环追问压力测试、源码速查表、项目亮点、模拟练习清单与反问问题；第十二节专项：什么情况下会启动/获取 Sandbox（懒加载、预热、上传同步、验收、外置、子代理等触发场景、不触发场景与答题模板）；第十三节专项：执行 Python 代码用哪个 Tool（统一用 `bash` 工具，完整调用链、venv/依赖、超时/输出/脱敏、各 provider 差异与追问）；第十四节专项：输出的 Excel/图片如何返回给用户——Artifact 机制详解（present_files、ThreadState.artifacts、run.delivery 交付校验、Gateway artifact 路由、前端预览/编辑、远程 provider mirror、IM 渠道、与 tool_artifacts 的区别） |
| 020 | [020 - AIO Sandbox Provider 深读（生产级实现）](020-aio-provider深读.md) | 概念先导（ownership 租约、take/claim、grace、quarantine、代际、实例恢复、受限网络）；AIO 代码地图；Provider 生命周期（三级查找 acquire、预热池、续期线程、跨实例租约与心跳、孤儿对账、恢复/隔离区、get/release/destroy/shutdown）；LocalContainerBackend 与 RemoteSandboxBackend；AioSandbox 会话/执行/文件 API；测试地图、与 BoxLite 对照、可运行 ownership 示例与自测题 |
| 019 | [019 - BoxLite Sandbox Provider 深读](019-boxlite-provider深读.md) | 选型建议（为什么先 BoxLite 再 AIO）；BoxLite 代码地图；`BoxliteProvider` 逐段走读（私有 asyncio loop 桥接、确定性 ID、acquire/预热池认领与健康检查、release、终态失败失活、启动接管、reset/shutdown）；`BoxliteBox` 8 个 Sandbox 方法实现；测试地图、设计亮点、假 SDK 可运行示例与自测题 |
| 018 | [018 - DeerFlow Sandbox Provider 实现与配置详解](018-deerflow-sandbox-provider实现与配置详解.md) | sandbox 概念先导；各 provider 基础组件与底层 SDK/API（`agent-sandbox` 等）；抽象层/8 个内置 provider 实现与源码索引；`config.yaml` 中 `sandbox:` 公共字段与 9 种配置示例（local/aio 本地与 provisioner/boxlite/tenki/opensandbox/boxd/vefaas/e2b）；选择建议、常见坑、可运行 catalog 示例与自测题；补充 Provider 实现机制、工具调用链路与自定义 Provider 开发指南（最小可运行骨架、进主仓库步骤、常见陷阱） |
| 017 | [017 - 评测集、Middleware/Guardrail 与项目 README/面试链路图](017-评测集与middleware-guardrail及项目README链路图.md) | 20 条政策/问数/无覆盖/缺参/失败评测样例与 6 项指标；`AllowlistProvider`/自定义只读 Guardrail、最小审计 Middleware；项目 README 模板；面试链路图、90 秒讲解稿与追问回答；第 11–14 天执行清单 |
| 016 | [016 - 百炼 Knowledge Provider 与“政策问答”Vertical Slice](016-百炼provider与政策问答vertical-slice.md) | 百炼单库 Retrieve 接口字段/响应/约束；完整 `deerflow-extension-bailian` provider 代码与 MockTransport 单测；`knowledge_search` 接入配置；`pv-policy-qa` SKILL.md；端到端验证、验收清单、排错与自测题 |
| 015 | [015 - MCP 与 Subagents 概览与实验](015-mcp与subagents概览与实验.md) | MCP 配置/传输/FastMCP 最小 server/`tool_search`/凭据与缓存；`task` 与 `batch_task` 参数、内置与自定义 subagent、隔离/并发/验收检查；实验步骤、常见坑与自测题 |
| 014 | [014 - Tools 与 Skills 实战：经营问数/政策工具 + 光伏业务问答 Skill](014-tools与skills实战-经营问数与政策工具及Skill.md) | Tools 调用链与 `get_available_tools` 装配；config/Plugin ModelTool/MCP 对比；`ModelTool` schema、输入输出/超时限制、`ToolContext`；完整插件代码（`pv_stats_query`、`policy_fetch_recent`）；`pv-business-qa` SKILL.md 规范与校验；安装/配置/测试/常见坑与自测题；2026-12-28 补充：Tools 目录地图（`tools/builtins` vs `sandbox/tools.py`）、`get_available_tools` 装配与去重、配置/权限/deferred/排查、Tools 方向面试问答；Skills 补充（目录地图、frontmatter 校验、存放与用户隔离、加载/延迟发现/斜杠激活、沙箱投影、required-secrets、管理/安装/安全扫描/历史与回滚、缓存刷新、常见排查与 10 道 Skills 面试问答） |
| 013 | [013 - DeerFlow 不同启动模式下的 Nginx 配置生成脚本与配置文件详解](013-nginx配置生成脚本与配置文件详解.md) | Nginx 基础概念（server/location/upstream/map/proxy/SSE/WebSocket/prefix）；`make dev/start/nginx/stop`、Docker Compose、`make dev-multi`、Helm 各自使用哪份配置；`nginx-local-conf.sh`、`nginx.sh`、`serve.sh`、`dev_multi_instance.py::render_nginx_conf` 逐段解读；`nginx.local.conf` 与 `nginx.conf` 逐块解释、差异对比、排查表与自测题 |
| 012 | [012 - DeerFlow Agent Runtime 与一次完整 Run 链路（前后端走读版）](012-deerflow-agent-runtime与一次完整run链路.md) | 从 InputBox/ChatPage/useThreadStream/SDK 到 Nginx、Gateway stream_run、start_run_reporting_reuse、RunManager、worker.run_agent、assemble_lead_agent、middleware 链、create_agent、StreamBridge/SSE、前端状态合并与渲染的完整链路；断点清单、阅读顺序、自测题与源码索引 |
| 011 | [011 - Python 基础：包、`__init__.py` 与 re-export](011-python基础-包与__init__的re-export.md) | `__init__.py` 包入口与 re-export 含义；不是复制而是别名；`__all__` 作用；为什么要 re-export；模块/包/命名空间与导入缓存；相对导入与常见误区；以 `deerflow.knowledge` 为例的可运行验证 |
| 010 | [010 - knowledge 包其余脚本详解：providers.py / tools.py / sources.py](010-deerflow-knowledge其余脚本详解-providers-tools-sources.md) | 文首「脚本作用与整体设计意图」（各层定位、为什么拆文件、设计原则）；`providers.py`（能力投影/交集、Provider 解析、scope 校验、search_provider 不降级）；`tools.py`（三个 StructuredTool、runtime scope/身份、错误脱敏）；`sources.py`（content/artifact 配对、format_result 预算、layout 重投影、prune/forward/来源回收）；可运行端到端示例与测试清单 |
| 009 | [009 - DeerFlow 知识检索契约 contract.py 与 Python Protocol 详解](009-deerflow知识检索契约contract与Protocol详解.md) | 文首面试速览总结；`KnowledgeCapabilities` / `KnowledgeSource` / `RetrievalHit` / `RetrievalResult` / `KnowledgeRequestContext` / 目录分页与各 Provider Protocol；Pydantic `BaseModel` / `Field` 用法与可运行示例；`typing.Protocol` 与 `ABC` 对比、语法细节与常见坑；对照源码核对与可运行验证代码 |
| 008 | [008 - RAGFlow 与 LightRAG 知识库接入实现详解](008-ragflow与lightrag知识库接入实现详解.md) | 从零讲解 RAGFlow / LightRAG 接入实现（HTTP 接口、配置、结果规范化、引用、scope、错误处理、排错）；示例定位、provider/tool 区别、扩展 install/加载机制、百炼扩展放置与完整补充、WeKnora 扩展示例 |
| 007 | [007 - DeerFlow Knowledge / RAG 体系与阿里云百炼知识库接入（核对版）](007-deerflow-knowledge-rag与百炼知识库接入.md) | DeerFlow knowledge 契约与 DeerMem 核对；知识库与 RAG 区别；阿里云百炼 Knowledge API / OpenAPI / MCP 真实接口核对；bailian provider 设计；Harness 接检索不接问答、公司统一 DeerFlow 入口方案 |
| 006 | [006 - 光伏/电力交易 AI 业务助手：接口说明、需求明细与 DeerFlow 落地方案](006-光伏AI业务助手落地方案.md) | 经营问数/政策爬虫接口说明；六模块 AI 需求；基于 DeerFlow 的分期落地方案；售后考核指标日清分析与企微推送（定时任务 + HTML 截图 + webhook）；待确认清单与风险 |
| 005 | [005 - DeerFlow Auth 与 OIDC 配置详解](005-deer-flow-auth与OIDC配置详解.md) | Auth 基础（认证/授权、Cookie/JWT、OAuth2/OIDC）；DeerFlow 认证设计与 `config.yaml` 全量字段；OIDC 流程；公司 trina SSO 接入与排错；自测题与答案 |
| 004 | [004 - DeerFlow 学习计划：从资深 Agent 开发者视角掌握项目](004-deer-flow-资深agent开发者学习计划.md) | 能力目标；模块地图与设计思路；一次对话完整调用链路；测试体系、生产部署、第三方认证、特殊场景二次开发；六周排期、自测题与参考索引；补充知识库/Auth 之后的学习路线与四周节奏 |
| 003 | [003 - DeerFlow AGENTS.md 中文速查表（65 篇导航）](003-deer-flow-AGENTS-中文导航.md) | 全部 65 个 `AGENTS.md` 的中文导航与关键约束速记；按任务快速定位；跨模块红线与验证命令 |
| 002 | [002 - DeerFlow 本地二次开发环境配置指南](002-deer-flow-本地二次开发环境配置.md) | Windows + miniconda + uv 环境配置；uv 镜像与 `--locked` 问题；启动/热重载/二次开发能力清单；winget/PortableGit/DeepSeek 配置；IDEA 切换 uv 解释器；知识库问答补充 |
| 001 | [001 - Makefile 入门与实战（以 deer-flow 为例）](001-makefile-入门与实战.md) | Make 安装、概念、变量/自动变量/模式规则/函数/条件；可运行示例；Windows 注意事项；deer-flow Makefile 解读；练习建议 |

## 配套资料

- [企业微信图片.png](企业微信图片.png)：售后考核日清报表示例图片（对应 006 第 3.1/5.7 节）
- [售后AI支持_考核指标.xlsx](售后AI支持_考核指标.xlsx)：售后考核指标示例数据（对应 006 第 3.1/5.7 节）
- [deerflow部署.docx](deerflow部署.docx)：同事整理的 DeerFlow 公司部署笔记
