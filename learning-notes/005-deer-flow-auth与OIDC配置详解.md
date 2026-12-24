# 005 - DeerFlow Auth 与 OIDC 配置详解（含公司内部认证接入）

> 整理日期：2026-12-23。面向「只听过 auth 这个词」的读者，先从认证基础概念讲起，再讲 DeerFlow 的认证体系、`config.yaml`/`.env` 全部 auth 配置项、OIDC 登录全流程，最后结合「天合富家统一认证 + trina-oidc-provider 桥接」的部署方案逐项解释 7.1–7.6 改动点与排错方法。参考文档：[backend/docs/AUTH_DESIGN.md](../backend/docs/AUTH_DESIGN.md)、[backend/docs/SSO.md(有案例可以参考一下)](../backend/docs/SSO.md)、[docs/guide/security.md](../docs/guide/security.md)。

---

## 0. 先用一句话纠正一个理解

你的理解：「配置了 auth 后端之后，每个请求前都要先去请求这个后端拿 token 才能调业务接口。」

更准确的理解是：

> **登录（认证）只在「登录那一下」走第三方认证服务；登录成功后，DeerFlow Gateway 给浏览器发一个自己的会话凭证（HttpOnly Cookie 里的 JWT）。后续每个请求浏览器自动带这个 Cookie，Gateway 自己校验签名、有效期、用户状态即可，不需要每次请求都去问认证服务器。auth 后端只在登录阶段参与。**

类比：去公司前台（认证服务）刷工牌换临时门禁卡（DeerFlow 的 session cookie）；之后进每道门只需要刷门禁卡，门禁系统本地校验，不用每次都回前台。OIDC/OAuth2 就是「前台换卡」这一套标准协议。

---

## 1. Auth 基础概念（零基础速成）

### 1.1 认证 vs 授权

| 概念 | 英文 | 回答的问题 | DeerFlow 中的体现 |
| --- | --- | --- | --- |
| 认证 | Authentication | 你是谁？ | 登录成功、拿到有效 session cookie/JWT/PAT/内部 token |
| 授权 | Authorization | 你能做什么？ | `users.system_role`（admin/user）、`authz.py` 路由权限/模型使用/技能可见性、thread 是否属于当前用户、PAT scope |

### 1.2 Session / Cookie / JWT

- **Session（会话）**：用户登录后到退出前的一段已认证状态。
- **Cookie**：浏览器会自动随请求发送的小段数据。DeerFlow 把会话 token 放在 **HttpOnly Cookie**（`access_token`）里，JavaScript 读不到，降低 XSS 窃取风险。
- **JWT（JSON Web Token）**：一种带签名的自包含 token，`header.payload.signature` 三段；payload 中通常有 `sub`（用户 ID）、过期时间 `exp`、`token_version` 等。Gateway 用密钥验证签名即可确认它没被篡改，不必查库（但仍会检查用户存在、`token_version` 等）。
- **CSRF（跨站请求伪造）**：利用浏览器自动带 Cookie 的特性诱导用户发请求。DeerFlow 采用 **Double Submit Cookie**：服务端下发 `csrf_token` cookie，前端在 POST/PUT/PATCH/DELETE 请求里带同名 `X-CSRF-Token` header，服务端比较两者一致才放行。

### 1.3 OAuth2 与 OIDC：角色和术语

**OAuth2** 是「授权委托」协议（第三方应用在用户同意下访问资源）；**OIDC（OpenID Connect）** 是构建在 OAuth2 之上的**身份认证层**，增加了一个 `id_token`，用来告诉应用「用户是谁」。

OIDC 的四个角色：

| 角色 | 是谁 | 在本项目/公司接入中的对应 |
| --- | --- | --- |
| Resource Owner | 用户 | 输公司用户名密码的员工 |
| Client / Relying Party (RP) | 要登录的应用 | **DeerFlow Gateway** |
| Authorization Server / Identity Provider (IdP) | 负责登录的认证服务 | **trina-oidc-provider 桥接**（对外表现为 OIDC IdP），它再调用公司 OAuth 平台 |
| Resource Server | 提供用户信息的服务 | OIDC 的 UserInfo/ID Token；业务 API 是 DeerFlow 自己的 Gateway |

核心术语：

| 术语 | 含义 | 易错点 |
| --- | --- | --- |
| `issuer` | IdP 的唯一标识 URL，同时是 discovery 文档的基地址（`{issuer}/.well-known/openid-configuration`） | **必须与 IdP 返回的 `issuer` 字段逐字节一致**（DeerFlow 在 `oidc.py` 强制校验）；公司原认证地址不等于桥接的 issuer |
| `client_id` / `client_secret` | 应用在 IdP 注册的客户端凭证（相当于应用的用户名/密码） | secret 是机密，放 `.env`，不要写在 `config.yaml`/文档/git |
| `redirect_uri` | IdP 登录完成后把浏览器跳回的地址 | 必须在 IdP 的允许列表里**精确匹配**（协议、主机、端口、路径都要一致）；DeerFlow 回调路径是 `/api/v1/auth/callback/{provider_id}` |
| `authorization code` | 授权码模式下 IdP 跳回时带的一次性 code | 由 DeerFlow 后端拿 code + client_secret 去 token endpoint 换 token，浏览器拿不到最终 token |
| `access_token` | 访问资源 API 的令牌 | OIDC 流程里用于调 userinfo 等 |
| `id_token` | 证明用户身份的 JWT（含 `sub`、`email`、`email_verified`、`nonce` 等 claims） | DeerFlow 校验签名（JWKS）、`iss`、`aud`（client_id）、`exp`、`nonce`，拒绝 `alg=none` |
| `scope` | 申请的权限范围 | 必须含 `openid`；常用 `openid email profile` |
| `state` | 防 CSRF 的随机串 | DeerFlow 用签名的 HttpOnly Cookie 保存 state/nonce/code_verifier（300 秒有效），回调时校验 |
| `PKCE`（code_verifier / code_challenge） | 授权码拦截防护，S256 方式 | DeerFlow 默认 `pkce_enabled: true`，IdP 必须支持 |
| `nonce` | 防 ID Token 重放 | DeerFlow 默认 `nonce_enabled: true` |
| discovery | `GET {issuer}/.well-known/openid-configuration` 返回 `authorization_endpoint`、`token_endpoint`、`jwks_uri`、`userinfo_endpoint` 等 | IdP 必须提供，或通过 endpoint overrides 手动指定 |
| JWKS | IdP 公钥集合，用于验 ID Token 签名 | `jwks_uri` 不可用会导致回调失败 |
| `token_endpoint_auth_method` | 客户端在 token endpoint 的认证方式 | `client_secret_post`（secret 放表单，常见）、`client_secret_basic`（HTTP Basic）、`none`（公共客户端）；必须与 IdP 注册类型一致 |

### 1.4 一次 OIDC「授权码模式」的简化流程

```text
用户浏览器                  DeerFlow（RP）                 IdP（OIDC 提供方）
   │  1. 点登录按钮           │                                │
   │ ───────────────────────> │ /api/v1/auth/oauth/{provider}  │
   │  2. 302 到 IdP authorize │ 生成 state/nonce/PKCE，存签名Cookie
   │ <─────────────────────── │                                │
   │  3. 浏览器访问 IdP authorize（带 client_id、redirect_uri、scope、state、nonce、code_challenge）
   │ ────────────────────────────────────────────────────────> │
   │  4. 用户在 IdP 登录                                      │
   │  5. IdP 302 回 DeerFlow 的 redirect_uri?code=...&state=...
   │ <─────────────────────────────────────────────────────── │
   │  6. 浏览器访问 DeerFlow /api/v1/auth/callback/{provider}?code&state
   │ ───────────────────────> │ 校验 state cookie、用 code+client_secret(+code_verifier) 换 id_token
   │                          │ ──────────────────────────────> │ token endpoint
   │                          │ <────────────────────────────── │ 返回 id_token/access_token
   │                          │ 验签(JWKS)、iss/aud/exp/nonce，按 sub/email 建/找本地用户
   │  7. 302 到 /auth/callback  签发 DeerFlow JWT Cookie + CSRF Cookie
   │ <─────────────────────── │                                │
   │  8. 前端 /auth/callback 调 /api/v1/auth/me → 进入工作区    │
```

### 1.5 常见误解澄清

- **不是每次 API 请求都去换 token**：OIDC 只在登录；后续用 DeerFlow 自签的会话 Cookie。
- **不是 Octopus/微信式把 OAuth access_token 原样存进浏览器**：DeerFlow 的 OIDC provider token 只留在 Gateway 侧；浏览器只拿到 DeerFlow 自己的 HttpOnly Cookie。
- **不是拿到 `access_token` 就能访问公司所有接口**：OIDC 这里只用来证明「这个人是谁」，业务权限仍由 DeerFlow 的 `authz`/角色/owner 隔离控制。
- **不是按邮箱自动合并账号**：DeerFlow 明确禁止按 email 自动关联已有本地密码账号；邮箱冲突会 409 阻止 SSO 登录，防止 SSO 身份夺取本地账号。

---

## 2. DeerFlow 内置认证体系设计

详细设计见 [AUTH_DESIGN.md](../backend/docs/AUTH_DESIGN.md)，这里只提炼必须掌握的结构。

### 2.1 中间件与请求门禁

- **`AuthMiddleware`（`app/gateway/auth_middleware.py`）**：fail-closed 全局门禁。除以下公开路径外（`/health`、`/docs`、`/redoc`、`/openapi.json`、`/api/v1/auth/login/local`、`/api/v1/auth/register`、`/api/v1/auth/logout`、`/api/v1/auth/setup-status`、`/api/v1/auth/initialize`、`/api/v1/auth/providers`、`/api/v1/auth/oauth/*`、`/api/v1/auth/callback/*`），所有 HTTP 路由都需要有效 `access_token` cookie。
- **`CSRFMiddleware`（`csrf_middleware.py`）**：Double Submit Cookie + Origin 校验；Bearer/PAT 请求跳过 CSRF，但前提是无效 Bearer 一律 401 不回退 Cookie。
- **身份注入**：认证成功后把用户写入 `request.state.user`、`request.state.auth` 以及 `deerflow.runtime.user_context` 的 `ContextVar`。下层 repository/文件路径/memory 默认从上下文解析用户（`AUTO`），不反向依赖 `app.gateway.auth`。

### 2.2 用户、会话与数据隔离

- `users` 表：`id`（JWT `sub`）、`email`（唯一）、`password_hash`（bcrypt，OAuth 用户可空）、`system_role`（`admin` / `user`）、`oauth_provider`、`oauth_id`（对应 IdP 的 `sub`）、`token_version`（改密码/reset 时递增使旧 JWT 失效）、`needs_setup` 等。
- 文件/数据按用户隔离：`.deer-flow/users/{user_id}/threads/{thread_id}/user-data/...`、`users/{user_id}/memory.json`、agents 等；客户端 metadata 里的 `user_id`/`owner_id` 会被剥离，身份只来自服务端认证结果。
- 登录 cookie：`access_token`（HttpOnly）+ `csrf_token`；响应体不返回 JWT。

### 2.3 本地账号与初始化

- **首次初始化**：数据库中没有 admin 时，服务不会自动建号，只提示访问 `/setup`；前端调用 `GET /api/v1/auth/setup-status` 判断 `needs_setup`，提交 `POST /api/v1/auth/initialize` 创建首个 `admin` 并登录。并发初始化由事务/锁保证只有一个成功（另一个 409）。首次 admin 始终可以通过 `/setup` 创建，即使设置了 `allow_registration: false`。
- **本地登录**：`POST /api/v1/auth/login/local`（OAuth2PasswordRequestForm：`username`=邮箱、`password`），成功设置 HttpOnly session cookie。
- **本地注册**：`POST /api/v1/auth/register` 创建普通 `user`；`auth.local.allow_registration` 控制是否开放（见下节）。
- **改密码**：`POST /api/v1/auth/change-password`，校验旧密码、更新 bcrypt、`token_version += 1`；OAuth/SSO 用户调用会被拒绝（`OAuth users cannot change password`）。
- **登录限流**：按客户端 IP 计数，`auth.local.max_login_attempts`（默认 5，最小 2）与 `lockout_seconds`（默认 300s）；IP 来自受信代理（`AUTH_TRUSTED_PROXIES`，如 Docker 的 nginx 服务）覆盖的 `X-Real-IP`，否则用 TCP 对端地址；失败计数存 `login_throttle` 表（`throttle_storage: auto` 时 sqlite/postgres 共享，多副本一致）。
- **重置 admin**：`python -m app.gateway.auth.reset_admin` 生成随机密码并写 `.deer-flow/admin_initial_credentials.txt`（0600），命令行不输出明文密码。

### 2.4 其他认证/接入方式总览

| 方式 | 凭证 | 用户来源 | 典型用途 |
| --- | --- | --- | --- |
| 本地账号（邮箱+密码） | `access_token` HttpOnly Cookie + CSRF Cookie | `users` 表 | 浏览器登录 |
| OIDC / SSO | 授权码 → DeerFlow JWT Cookie | `users` 表（按 `(provider, sub)` 关联/自动创建） | 企业 IdP 单点登录 |
| Personal Access Token (PAT) | `Authorization: Bearer <PAT>` / header | `users` 表（token 属于某用户） | 脚本/外部客户端，受 allowlist 与 scope 限制 |
| Internal Auth（平台信任） | `X-DeerFlow-Internal-Token` 共享密钥 + `X-DeerFlow-Owner-User-Id` | 合成 `internal` 用户（不写 `users` 表） | 合作方后端 server-to-server 代理终端用户 |
| IM Channel 绑定 | 机器人凭据 + connect code 绑定 | `users` 表真实账号 | 飞书/Slack/Telegram/Discord/钉钉/企微等 |
| LangGraph-compatible 直连 | 同本地 JWT Cookie | `users` 表 | 只在使用独立 LangGraph Server 直连时；Gateway 内嵌 runtime 由 AuthMiddleware 保护 |
| 本地免认证 | — | 默认用户（`DEER_FLOW_AUTH_DISABLED=1`） | 仅本地可信开发环境；禁止暴露公网 |

### 2.5 与 OIDC 直接相关的接口

| 接口 | 作用 |
| --- | --- |
| `GET /api/v1/auth/providers` | 返回启用的 SSO provider 安全元数据（`id`、`display_name`、`type`），登录页据此渲染按钮 |
| `GET /api/v1/auth/oauth/{provider}` | 发起 SSO 登录，302 到 IdP（`next` 指定登录后去向）；provider 不可达/响应异常返回 502 |
| `GET /api/v1/auth/callback/{provider}` | OIDC 回调：校验 state、换 token、验 ID token、provision 用户、签发 DeerFlow Cookie，302 到 `{frontend_base_url}/auth/callback?next=...` |
| 前端 `/auth/callback` | 调 `GET /api/v1/auth/me` 确认会话，成功跳工作区，失败跳 `/login?error=sso_failed` |
| `GET /api/v1/auth/me` | 返回当前用户信息（含 `oauth_provider`，SSO 用户设置页据此隐藏改密码表单） |

---

## 3. `config.yaml` 中 Auth 全量配置说明（对应 config.example.yaml 注释）

`config.example.yaml` 的 SSO/OIDC 注释位于文件尾部「SSO / OIDC Authentication (optional)」段（当前仓库约 3912–4006 行）。以下是全部字段及含义。

### 3.1 `auth.local`（本地邮箱/密码认证）

```yaml
auth:
  local:
    allow_registration: false      # 是否开放 POST /api/v1/auth/register 自注册（默认 true）
    max_login_attempts: 5          # 同一 IP 连续登录失败多少次后锁定（默认 5，最小 2）
    lockout_seconds: 300           # 锁定时长秒数（默认 300）
    throttle_storage: auto         # auto | memory | db；失败计数存哪里（启动时解析，修改需重启）
```

- `allow_registration: false`：走公司 SSO 时应关闭本地自注册。注意它**只管** `/register`，**不影响** OIDC 自己的 provisioning（`auto_create_users`、`allowed_email_domains`、`require_verified_email`）——本地注册不受这些 SSO 策略约束，所以不开 SSO 策略又开放注册会有缺口。
- 首个 admin 仍可通过 `/setup` 创建（`/initialize`），不会被 `allow_registration: false` 锁死。
- `max_login_attempts` / `lockout_seconds` 是登录时实时读取的（热改无需重启）；`throttle_storage` 启动时解析，改动要重启。
- `throttle_storage`: `auto`（默认；数据库为 sqlite/postgres 时用共享 `login_throttle` 表，多副本一致；`memory` 数据库则退化为进程内）、`memory`（仅进程内，多副本不安全）、`db`（强制共享表，`memory` 数据库时降级并告警，引擎不可用则拒绝启动）。
- 登录限速按 IP；若多人共用一个出口 IP（公司 NAT/代理），要适当调大 `max_login_attempts` 或把 `AUTH_TRUSTED_PROXIES` 配好，避免误锁全公司。

### 3.2 `auth.oidc` 顶层

```yaml
auth:
  oidc:
    enabled: true                  # 总开关；false 时 /providers 返回空，登录页不显示 SSO 按钮
    frontend_base_url: $FRONTEND_BASE_URL  # 可选；回调处理后把浏览器重定向到的前端公网地址
    providers:
      <provider-id>:               # 任意唯一 ID，会出现在 /api/v1/auth/oauth/{id} 与回调路径中
        ...
```

- `frontend_base_url`：生产/反向代理场景应设为浏览器可访问的前端入口（如 `https://deerflow.example.com` 或本方案 `http://10.60.102.196:2026`）。不设时从请求推导；经前端代理/多主机访问时容易推错（比如变成 `localhost:3000`），所以建议显式配置。回调完成后 Gateway 重定向到 `{frontend_base_url}/auth/callback?next=...`。
- `providers` 的值是一个字典（provider-id → 配置），同一个部署可同时接多个 IdP（例如公司 SSO + 另一个测试 IdP）。provider id 只允许 `[a-zA-Z0-9_-]`。

### 3.3 `providers.<id>` 每个字段

| 字段 | 必填 | 默认 | 说明与注意点 |
| --- | --- | --- | --- |
| `display_name` | 是 | — | 登录页按钮文案，如「天合富家统一认证」 |
| `issuer` | 是 | — | OIDC Issuer URL。DeerFlow 会请求 `{issuer}/.well-known/openid-configuration`，并校验 discovery 返回的 `issuer` 与配置一致（去掉末尾 `/` 后比较）。**必须与 IdP（桥接）的 issuer 一致**，不能填公司原 OAuth 授权地址 |
| `client_id` | 是 | — | IdP 注册的客户端 ID |
| `client_secret` | 视情况 | `null` | 客户端密钥；支持 `$ENV_VAR` 引用。公共客户端可空（`token_endpoint_auth_method: none`）；机密客户端必填；**不要写明文进 config.yaml**（见安全建议） |
| `redirect_uri` | 否 | 自动推导 | 显式回调地址，必须与 IdP 允许列表完全一致。强烈建议显式写：`<公网入口>/api/v1/auth/callback/<provider-id>`。不写时按请求推导（受前端代理影响可能推错） |
| `scopes` | 否 | `[openid, email, profile]` | 必须包含 `openid` |
| `token_endpoint_auth_method` | 否 | `client_secret_post` | `client_secret_post`（表单带 secret）、`client_secret_basic`（Basic 认证头）或 `none`（公共客户端）。要和 IdP 客户端注册类型匹配 |
| `auto_create_users` | 否 | `true` | 首次 SSO 登录时自动创建 DeerFlow 用户 |
| `require_verified_email` | 否 | `true` | IdP 未返回 `email_verified: true` 时拒绝登录（要求布尔 true，不是字符串/缺省） |
| `allowed_email_domains` | 否 | `[]` | 非空时只允许这些邮箱域，如 `[trinapower.com]`（匹配时忽略大小写与 `@` 前缀） |
| `admin_emails` | 否 | `[]` | 首次登录时这些邮箱自动获得 `admin` 角色（谨慎配置） |
| `pkce_enabled` | 否 | `true` | 启用 PKCE（S256）；IdP 不支持时需关闭，但降低安全性 |
| `nonce_enabled` | 否 | `true` | 在授权请求带 nonce 并在 ID Token 校验；IdP 不返回/不校验时需关闭 |
| `authorization_endpoint` | 否 | discovery 获取 | 覆盖 discovery 的授权端点（IdP discovery 缺字段或非标准时用；可带 `prompt=login` 等已有 query 参数） |
| `token_endpoint` | 否 | discovery 获取 | 覆盖 token 端点 |
| `userinfo_endpoint` | 否 | discovery 获取 | 覆盖 userinfo 端点；可选。返回的 `sub` 缺失或与 ID Token 不一致会被跳过（用 ID Token claims 继续）；若 email 只在 userinfo 且 `sub` 不匹配，首次登录会 403 |
| `jwks_uri` | 否 | discovery 获取 | 覆盖验签公钥端点 |

附加规则（来自 `oidc.py` / `auth.py`）：

- 不要在自己的 endpoint override 的 query 里写 DeerFlow 自动生成的参数（`response_type`、`client_id`、`redirect_uri`、`scope`、`state`、`nonce`、`code_challenge`、`code_challenge_method`），否则可能重复参数。
- Discovery 失败 / 文档不是 JSON / 缺少可用的 authorization/token/JWKS 端点（且无 override）都会失败；启动 OAuth 返回 502，回调跳 `/login?error=sso_failed`；原因看 Gateway 日志。Discovery/JWKS 在进程内缓存（JWKS TTL 300 秒）。
- 用户开通（`user_provisioning.py`）：先按 `(provider_id, subject)` 查已关联 SSO 用户；新用户依次校验 `require_verified_email`、`allowed_email_domains`、邮箱是否与已有本地账号冲突（冲突返回 **409**，不自动合并）、`auto_create_users`（false 时拒绝）；创建时按 `admin_emails` 决定 admin 角色，`oauth_provider=provider_id`、`oauth_id=sub`，无本地密码。
- SSO 账号与本地账号是两套身份；已存在的本地同邮箱账号不会被 SSO 登录接管。

### 3.4 相关 `.env` 变量与配置解析

- `config.yaml` 中 `$VAR` 在**配置加载时**从环境变量解析一次（`web serve` 的 `scripts/serve.sh` 会解析根 `.env` 并 `export`；Compose 的 `env_file: ../.env` 也会注入；Gateway 自身也会用 python-dotenv 读取但不覆盖已导出变量）。
- 所以像 `client_secret: $TRINA_CLIENT_SECRET`、`issuer: $ISSUER`、`redirect_uri: $REDIRECT_URI`、`frontend_base_url: $FRONTEND_BASE_URL` 的环境变量值应该写在根目录 `.env`（gitignore）或部署环境变量里。
- **`$VAR` 的变量名大小写敏感，且必须与实际环境变量名完全一致**；`REDRICT_URI`（例子中的拼写）本身只是普通变量名，能用但容易看错，建议统一改成 `REDIRECT_URI` 并同步配置。配置键名 `redirect_uri` 是固定的，不能拼错。
- 其他相关环境变量：
  - `AUTH_TRUSTED_PROXIES`：信任哪些代理的 `X-Real-IP`（Docker 默认 `nginx`；本地直连模式忽略 `X-Real-IP`）。
  - `DEER_FLOW_AUTH_DISABLED=1`：仅本地可信环境关闭认证（生产禁止）。
  - `DEER_FLOW_INTERNAL_AUTH_TOKEN`：Internal Auth 平台共享密钥。
  - `DEER_FLOW_DEV_ALLOWED_ORIGINS`：前端 Next.js 开发服务器允许的来源主机（见第 5 节）。
  - `DEER_FLOW_CREDENTIALS_KEY`：存储凭据的静态加密密钥（不是登录密码；单实例未设时自动生成在 `DEER_FLOW_HOME/.credentials_key`，多实例必须共享且备份）。
  - `BETTER_AUTH_SECRET`：`make start/up` 等生成/传递，用于会话相关签名（生产持久化）。
- 修改 `auth` 配置后，最稳妥是重启 Gateway（`make stop && make dev` 或 `make up`）；部分字段（如 `auth.local.max_login_attempts/lockout_seconds`）是登录时实时读取的，不必重启。

---

## 4. DeerFlow OIDC 登录的详细流程（代码对应）

1. **登录页加载**：`frontend/src/app/(auth)/login/page.tsx` 调 `GET /api/v1/auth/providers`。只有 `auth.oidc.enabled=true` 且有 providers 时才显示 SSO 按钮；按钮文案取 `display_name`。
2. **点击按钮**：前端执行 `window.location.href = /api/v1/auth/oauth/{provider.id}?next=...&remember_me=...`。
3. **发起登录**（`app/gateway/routers/auth.py::oauth_login`）：
   - 读取 live config（`asyncio.to_thread`，不阻塞事件循环）；
   - 校验 provider id；生成 `state`、`nonce`、PKCE `code_verifier`，把（provider、nonce、code_verifier、next）写入 **签名 Cookie**（HttpOnly, SameSite=Lax, Max-Age 300s，用 JWT secret 签名）；
   - 调 `OIDCService.discover(issuer, overrides)`（带缓存，校验 discovery `issuer` 与配置一致）；
   - 组装 authorization URL 并 302 到 IdP。
4. **用户在 IdP 登录**（公司场景下：桥接再跳公司 OAuth 页，见第 5 节）。
5. **回调**（`oauth_callback`）：
   - 校验 `state` 与 state cookie（消费后删除），防 CSRF；
   - `OIDCService.authenticate_callback`：在 token endpoint 用 `code` + `code_verifier` + `client_secret`（按 `token_endpoint_auth_method`）换 token；校验 ID Token 签名（JWKS）、`iss`、`aud`、`exp`、`nonce`（启用时），拒绝 `alg=none`；视情况调 userinfo 并校验 `sub` 一致；
   - `get_or_provision_oidc_user`：按 `(provider_id, subject)` 找用户或按策略创建；邮箱与本地账号冲突 → 409；
   - 签发 DeerFlow 自己的 JWT 会话 Cookie（`access_token`）并设置 CSRF Cookie，302 到 `{frontend_base_url}/auth/callback?next=...`。
6. **前端回调页** `/auth/callback`：调用 `GET /api/v1/auth/me`，成功进工作区（或 `next`），失败 1.5 秒后跳 `/login?error=sso_failed`。
7. **后续请求**：浏览器自动带 `access_token` Cookie；`AuthMiddleware` 验签/校验用户与 `token_version`；写 ContextVar；`CSRFMiddleware` 对写请求校验 Double Submit；业务层按 `user_id` 隔离数据。**全程不再访问 IdP 或桥接**。

---

## 5. 公司内部认证接入方案详解（trina + trina-oidc-provider 桥接）

### 5.1 为什么要有一个「桥接」服务？

公司内部认证平台是自定义的 OAuth2 风格授权服务（例如 `https://oauth-test.trinapower.com/oauthserver/oauth/authorize?...`），只返回授权码/令牌，**不是标准 OIDC**（不提供 `/.well-known/openid-configuration`、ID Token、JWKS 等）。

而 DeerFlow 只对接标准 OIDC。因此在两者之间部署一个 **OIDC 桥接服务** `trina-oidc-provider`：

- 对 DeerFlow 来说：它是一个标准 OIDC IdP，`issuer=http://10.60.102.196:9000`，提供 discovery、authorize、token、jwks、userinfo。
- 对浏览器来说：用户点登录后，DeerFlow 跳到桥接的 authorize，桥接再 302 到公司登录页；用户在公司页输账号密码；公司回调桥接 `/callback`；桥接换取用户信息后，再以 OIDC 授权码形式跳回 DeerFlow 回调。

整体拓扑：

```text
浏览器 ──> Nginx :2026 (DeerFlow 入口)
  │            ├─ 前端 /login、/auth/callback
  │            └─ /api/v1/auth/oauth/trina、/api/v1/auth/callback/trina
  │                       │
  │                       ▼
  │               trina-oidc-provider（桥接）：http://10.60.102.196:9000
  │                  ├─ /.well-known/openid-configuration
  │                  ├─ /authorize (OIDC) ──302──> 公司 OAuth 平台 https://oauth-test.trinapower.com/oauthserver/oauth/authorize
  │                  ├─ /callback  <──公司回调（code）
  │                  ├─ /token、/jwks、/userinfo
  │                  └─ server.issuer 必须 = http://10.60.102.196:9000
  └─ 登录后：DeerFlow Gateway 签发自己的会话 Cookie，后续访问 Gateway :8001
```

你的 OSS（应为 SSO）演示步骤对应的真实跳转链：

```text
1. 无痕窗口打开 http://10.60.102.196:2026/login
   → 前端调 /api/v1/auth/providers，拿到 { id: "trina", display_name: "天合富家统一认证" }

2. 点按钮
   → 浏览器访问 http://10.60.102.196:2026/api/v1/auth/oauth/trina?next=...
   → Gateway 302 到桥接 authorize（来自 discovery，如 http://10.60.102.196:9000/authorize?...）
   → 桥接 302 到公司认证页：
     https://oauth-test.trinapower.com/oauthserver/oauth/authorize
        ?response_type=code&client_id=...&redirect_uri=http://10.60.102.196:9000/callback&state=...

3. 用户输入公司用户名密码，登录
   → 公司平台回调桥接 http://10.60.102.196:9000/callback?code=...&state=...
   → 桥接换取用户信息、完成自身 OIDC 登录，再 302 回 DeerFlow：
     http://10.60.102.196:2026/api/v1/auth/callback/trina?code=...&state=...

4. Gateway 回调处理：
   → 校验 state Cookie；用 code 向桥接 token endpoint 换 id_token
   → 验签/校验 iss、aud、nonce；取回 email / email_verified / sub
   → 创建或关联 DeerFlow 用户，签发 access_token Cookie + csrf_token Cookie
   → 302 到 http://10.60.102.196:2026/auth/callback?next=...

5. 前端 /auth/callback 调 /api/v1/auth/me 确认登录
   → 自动进入首页，已登录
```

### 5.2 逐项解释你的改动点（7.1–7.6）

#### 7.1 `config.yaml` 的 auth 配置

推荐写法（**密钥用环境变量，不写明文**；修正注释与变量名拼写）：

```yaml
auth:
  local:
    allow_registration: false      # 走公司 SSO，关闭本地自注册（/setup 建首个 admin 不受影响）
  oidc:
    enabled: true
    frontend_base_url: $FRONTEND_BASE_URL
    providers:
      trina:                       # provider-id，决定回调路径 /api/v1/auth/callback/trina
        display_name: 天合富家统一认证
        # 必须与桥接 server.issuer 逐字节一致；桥接当前是 http://10.60.102.196:9000
        issuer: $ISSUER
        client_id: deerflow
        # 不要写明文！放到 .env 并在这里用 $变量引用
        client_secret: $TRINA_CLIENT_SECRET
        # 显式写死回调地址（已在桥接的 allowed_redirect_uris 白名单里）
        # 不写时 DeerFlow 从请求推导，经 nginx/前端代理时可能推导出错误主机
        redirect_uri: $REDIRECT_URI
        scopes: [openid, email, profile]
        token_endpoint_auth_method: client_secret_post
        # 用户开通策略
        auto_create_users: true          # 首次 SSO 登录自动建 DeerFlow 账号
        require_verified_email: true     # 桥接需保证 ID Token/userinfo 里 email_verified 为布尔 true
        # allowed_email_domains: [trinapower.com]   # 可选：限制邮箱域
        # admin_emails: [你的邮箱@trinapower.com]    # 可选：首次登录自动授予 admin
        pkce_enabled: true               # 桥接需支持 PKCE S256
        nonce_enabled: true              # 桥接需支持/返回 nonce
```

对应你的原始写法说明：

- 原配置里的 `client_secret` 直接写了明文密钥：**不要在 `config.yaml` 里写明文**，改放 `.env` 用 `$TRINA_CLIENT_SECRET` 引用；并且该密钥已经出现在聊天/笔记里，**建议立即联系桥接/认证平台重新生成**，生产环境按你的第 7.5 条重新申请。
- 原注释 `# IODC` 是笔误，应为 `OIDC`（YAML 注释不影响运行）。
- 原 `.env` 变量名 `REDRICT_URI` 是 typo（少了个 `E`），作为自定义环境变量名本身可以工作，但建议统一改成 `REDIRECT_URI` 避免后续误解；只需保证 `config.yaml` 里的 `$变量名` 与 `.env` 键名完全一致。
- `issuer` 必须是**桥接**的 issuer（`http://10.60.102.196:9000`），不是公司认证 URL `https://oauth-test.trinapower.com/...`。DeerFlow 会请求 `http://10.60.102.196:9000/.well-known/openid-configuration` 并比对其中的 `issuer` 字段。
- `frontend_base_url` 是浏览器可见的 DeerFlow 入口（协议+主机+端口），本方案是 `http://10.60.102.196:2026`（不是 3000/8001）。设错会导致登录成功后被跳到 `localhost` 或不可达地址。
- `redirect_uri` 必须与桥接配置里登记的 `allowed_redirect_uris` 完全一致（本方案 `http://10.60.102.196:2026/api/v1/auth/callback/trina`），且必须经过 nginx 公网入口，而不是直连 Gateway 8001（除非桥接白名单就是 8001）。
- `require_verified_email: true` 要求桥接把 `email_verified` 放进 ID Token 或 userinfo 且值为布尔 `true`；如果桥接没提供/为 `false`/为字符串 `"true"`，SSO 会拒绝登录。
- `pkce_enabled` / `nonce_enabled`：要确认桥接实现了对应能力；如果桥接不支持 PKCE 或 nonce，需要与桥接维护者确认后关闭对应开关（会降低安全性）。
- `admin_emails`：如果没有已经存在的本地 admin，又关闭了本地注册，首次用 SSO 登录的用户默认是 `user` 角色。需要管理员时可加 `admin_emails: [xxx@trinapower.com]` 或先通过 `/setup` 创建本地 admin。
- `allow_registration: false` 只关闭 `/register`；不限制 OIDC 的 `auto_create_users`。

#### 7.2 `.env` 配置

```dotenv
# 部署/测试环境
FRONTEND_BASE_URL=http://10.60.102.196:2026
ISSUER=http://10.60.102.196:9000
# 回调完整 URL，经 nginx 2026 进入 Gateway
REDIRECT_URI=http://10.60.102.196:2026/api/v1/auth/callback/trina
# 桥接注册给 DeerFlow 的 client_secret（不要提交 .env）
TRINA_CLIENT_SECRET=<由桥接/认证平台分配的密钥>

# 若用 docker-compose-dev 或本地 make dev 通过非 localhost 主机名访问前端：
DEER_FLOW_DEV_ALLOWED_ORIGINS=10.60.102.196,127.0.0.1,::1
```

- 根目录 `.env` 被 `.gitignore` 忽略；`scripts/serve.sh` 启动时会把它解析并导出给 Gateway/前端；Compose dev/prod 通过 `env_file` 注入 Gateway。改动后需重启服务（`make stop && make dev` 或 `make up`）。
- 生产环境域名/HTTPS 场景要把 `FRONTEND_BASE_URL`、`REDIRECT_URI` 改成公网 HTTPS 地址，并在桥接白名单与认证平台重新登记对应回调。

#### 7.3 配置 checkpointer / 持久化（修正：优先用统一的 `database`）

你的第 7.3 条：

```yaml
checkpointer:
  type: postgres
  connection_string: $DATABASE_URL
```

- 这**能工作**，但仓库中该段标注为 **DEPRECATED**（保留兼容）：`checkpointer` 只影响 LangGraph checkpointer 和 Store，并且当 `checkpointer` 与 `database` 同时存在时，`checkpointer` 会覆盖 checkpointer/Store 的配置；DeerFlow 应用数据（`threads_meta`、`runs`、`run_events`、`users`、`feedback` 等）仍由 `database` 段决定（默认 sqlite）。
- 当前仓库生成的 `config.yaml` 默认 `database.backend: sqlite`，会话/线程数据存在 `backend/.deer-flow/data/deerflow.db` 里，**本地运行时重启不会丢**。但在 Docker 容器里重建容器/未挂载卷时容器内 SQLite 会丢；如果你的部署要求会话数据持久化到 Postgres，推荐改用统一的 `database` 段（同时覆盖 checkpointer、Store 与应用数据）：

```yaml
database:
  backend: postgres
  postgres_url: $DATABASE_URL
  # postgres_schema: deerflow   # 可选：独立 schema
```

- 依赖安装：需要 `postgres` extra（驱动）。
  - 本地：`cd backend && uv sync --all-packages --extra postgres`；或根 `.env` 设置 `UV_EXTRAS=postgres`（`make dev`/`make docker-start` 会自动识别并带上）。
  - Docker 生产 `make up`：本地构建时需要可在根 `.env` 设置 `UV_EXTRAS=postgres`（若显式设置 UV_EXTRAS，要包含所有需要的 extras，如 `postgres,redis` 等）；官方 nightly 镜像已内置 `postgres`/`opensandbox`/`redis` extras。
- `DATABASE_URL` 放 `.env`：
  - 外部 PostgreSQL：`DATABASE_URL=postgresql://user:password@host:5432/deerflow`（地址填**Gateway 容器内部**能访问到的主机）。
  - 生产 Compose 自带 PostgreSQL（`make up`）：按 `docs/guide/deployment.md#bundled-postgresql-on-one-host`：
    ```dotenv
    DEER_FLOW_COMPOSE_POSTGRES=1
    DEER_FLOW_POSTGRES_PASSWORD=<openssl rand -hex 32 生成>
    DATABASE_URL=postgresql://deerflow:${DEER_FLOW_POSTGRES_PASSWORD}@postgres:5432/deerflow
    ```
    并在 `config.yaml` 设 `database.backend: postgres` + `postgres_url: $DATABASE_URL`（或按你原方案 `checkpointer`）。
- 迁移限制：现有 SQLite 里的历史数据切换到 Postgres 不会自动搬迁，需要单独的迁移方案（先备份 `DEER_FLOW_HOME` 与 db 文件）。部署文档建议生产共享使用 Postgres，并同时备份 PostgreSQL 与 `DEER_FLOW_HOME`（uploads、threads、memory、managed-models 的加密目录等）。
- 如果只用 `checkpointer: postgres` 而不改 `database`：会话 checkpoint 进 PG，但用户/线程元数据仍在 SQLite —— 对单实例可运行；多实例/生产不推荐，建议统一 `database`。

#### 7.4 `docker/docker-compose-dev.yaml` 的 `DEER_FLOW_DEV_ALLOWED_ORIGINS`

```yaml
- DEER_FLOW_DEV_ALLOWED_ORIGINS=${DEER_FLOW_DEV_ALLOWED_ORIGINS:-10.60.102.196,127.0.0.1,::1}
```

- 为什么需要：Next.js 开发服务器对非 localhost 的 Host 有跨源保护，不在允许列表里的主机访问 `/_next/*`、字体、HMR 会返回 **403**。表现为页面 HTML 能出来但不会 hydrate，点登录按钮没反应/看起来登录坏了。
- 格式：逗号分隔主机名（IP 或域名），完整 URL 会自动取主机部分；`10.60.102.196,127.0.0.1,::1` 同时覆盖局域网 IP 和本机回环。
- 只在**开发模式**生效，生产构建忽略该设置。
- 如果本地用 `make dev`（不走 Docker）而从 `http://10.60.102.196:2026` 访问，也要在根 `.env` 里设置同样的值（`serve.sh` 会把根 `.env` 导出给前端 dev server）。

#### 7.5 部署桥接服务 trina-oidc-provider

- 启动命令：`python -m oidc_provider -c config.yaml`（保持进程常驻，可用 systemd/supervisor/容器）。
- 桥接自身 `config.yaml` 要点：
  - `server.issuer` 必须与 DeerFlow 的 `$ISSUER` 完全一致（如 `http://10.60.102.196:9000`）；
  - client（`client_id`/`client_secret`）与 `allowed_redirect_uris` 要包含 DeerFlow 的 `redirect_uri`（`http://10.60.102.196:2026/api/v1/auth/callback/trina`）；
  - 对接公司认证平台的 `client_id`/`client_secret` 按你们平台规范配置，**生产环境重新申请**，不要复用测试/泄露的密钥；
  - 公司认证平台注册的回调地址应为桥接的 `http://10.60.102.196:9000/callback`（按你第 7.5 条）。
- 网络连通性：
  - **浏览器**要能访问 `http://10.60.102.196:2026`、`http://10.60.102.196:9000`（或跳转到的地址）以及公司登录页；
  - **DeerFlow Gateway** 要能访问桥接的 discovery/token/jwks/userinfo（即 `$ISSUER` 对应的地址）；如果 Gateway 跑在 Docker 容器里，容器里的 `localhost` 是容器自己，不能填 `localhost:9000`，要填宿主机可达 IP（如 `10.60.102.196`）或 `host.docker.internal`（并确保容器能解析/路由）。
  - 如果桥接在另一台机器/容器，注意防火墙、端口暴露、反向代理与 HTTPS。
- 验证 discovery：

```powershell
Invoke-WebRequest -Uri 'http://10.60.102.196:9000/.well-known/openid-configuration' -UseBasicParsing | Select-Object -ExpandProperty Content
```

返回的 JSON 中 `issuer` 必须等于 `http://10.60.102.196:9000`（结尾斜杠差异会被忽略，但建议保持一致），并包含可用的 `authorization_endpoint`、`token_endpoint`、`jwks_uri`。

#### 7.6 生产启动 `make up`

生产部署前检查清单：

1. `.env` / Compose 环境：`FRONTEND_BASE_URL`、`ISSUER`、`REDIRECT_URI`（或你们的变量名）、`TRINA_CLIENT_SECRET`、`DATABASE_URL`、`DEER_FLOW_CREDENTIALS_KEY`（如启用需持久化的凭据存储）、`UV_EXTRAS=postgres`（如用 Postgres）。
2. `config.yaml`：`auth.oidc.enabled: true`、`auth.local.allow_registration: false`、`auth.oidc.providers.trina` 全部字段正确；`database.backend: postgres`（或你的 `checkpointer` 方案）；不要把密钥写死。
3. 桥接服务已运行、issuer 可被 Gateway 容器访问、回调地址已在桥接与公司平台登记。
4. 公网入口（nginx 2026）与 `frontend_base_url`/`redirect_uri` 一致；生产走 HTTPS 时所有 URL 都改 HTTPS，并确认 TLS 证书；`AUTH_TRUSTED_PROXIES` 按代理拓扑设置。
5. `make up` 会构建镜像并启动生产服务；首次登录前确认 admin 账号：可通过 `/setup` 创建首个本地 admin，或在 SSO 配置里用 `admin_emails` 让指定邮箱在首次 SSO 登录时成为 admin。
6. 用无痕窗口按第 5.1 节步骤验证：打开 `http://10.60.102.196:2026/login` → 按钮 → 公司登录 → 桥接 `/callback` → DeerFlow 首页已登录。
7. 访问后验证：`GET /api/v1/auth/me` 返回当前用户（`oauth_provider: "trina"`）；重启 Gateway 后会话仍有效（取决于 cookie 有效期/JWT secret 稳定）；数据库里用户/线程正常。

### 5.3 本方案排错对照表

| 现象 | 可能原因 | 排查 / 处理 |
| --- | --- | --- |
| 登录页没有「天合富家统一认证」按钮 | `auth.oidc.enabled` 不是 true；providers 配置未解析；Gateway 未加载新配置；`/api/v1/auth/providers` 返回空 | 看 `logs/gateway.log` 配置错误；浏览器访问 `/api/v1/auth/providers`；`config.yaml` 缩进/层级检查；重启 Gateway |
| 点击按钮立刻 502 / `sso_failed` | Gateway 无法访问 `$ISSUER` discovery；issuer 与桥接返回不一致；discovery 缺少 endpoint；桥接未启动/网络不通 | 在 Gateway 所在环境（含容器内）`curl $ISSUER/.well-known/openid-configuration`；核对 `issuer` 字段逐字节一致；看 `logs/gateway.log` 的 `OIDC discovery failed` |
| 跳公司页面后提示 redirect_uri 不合法 | 公司平台登记的回调是桥接 `/callback` 但实际跳了别的地址；或桥接的白名单未包含 DeerFlow 的 `redirect_uri` | 核对公司平台注册的 `redirect_uri=http://10.60.102.196:9000/callback`；核对桥接 `allowed_redirect_uris` 包含 `http://10.60.102.196:2026/api/v1/auth/callback/trina` |
| 回调后跳 `/login?error=sso_failed` | state 过期/不匹配（Cookie 没带上、超过 300s、跨域/主机不一致）；token 交换失败（client_id/secret 或 `token_endpoint_auth_method` 不匹配）；ID Token 验签失败（JWKS/时钟偏差）；nonce 不匹配；PKCE 不支持；`email_verified` 不为布尔 true；userinfo `sub` 不一致；用户 409 邮箱冲突 | 看 `logs/gateway.log`（`OIDC`/`callback` 关键字）；确认浏览器允许 Cookie 且访问地址与 `redirect_uri` 主机一致；核对桥接的 client_secret/认证方式/PKCE/nonce 支持、桥接返回的 claims；检查系统时钟 |
| 登录成功但跳到 `localhost` / `localhost:3000` / 无法访问的地址 | `FRONTEND_BASE_URL` 未设置或设置成了 3000/内部地址；`frontend_base_url` 未生效 | 设置 `FRONTEND_BASE_URL=http://10.60.102.196:2026` 并重启；确认 `.env` 被该部署方式加载（Compose `env_file` / `serve.sh`） |
| 页面能打开但无法 hydrate、点击按钮无反应 | Next.js 开发服务器拒绝非 localhost 主机（`/_next/*` 403） | 设置 `DEER_FLOW_DEV_ALLOWED_ORIGINS` 包含 `10.60.102.196`（dev compose 或根 .env），重启 dev 服务；生产构建不受此限制 |
| 首次 SSO 登录 409 | 该邮箱已存在本地账号（如之前本地注册/`/setup` 创建过，或另一 provider 绑定） | DeerFlow 不自动按邮箱合并；换用 SSO 账号或删除/修改本地账号，或规划统一使用 SSO 账号；检查 `users` 表 |
| 登录后很快 401 / 需要重登 | Cookie 未持久（无痕/HOST 变化/HTTPS 混用）、`remember_me` 选项、Gateway 重启导致签名密钥变化（多实例未共享 `BETTER_AUTH_SECRET`/密钥）、`token_version` 失效 | 检查部署 secret 是否稳定共享；同一域名/协议/IP+端口访问；查看 cookie 的 Secure/SameSite 属性与请求是否带 `access_token` |
| Docker 内 Gateway 访问桥接失败 | 容器内 `localhost` 是容器自身；桥接监听仅 `127.0.0.1`；Docker 网络隔离 | 用宿主 IP（`10.60.102.196`）或 `host.docker.internal`；确认桥接监听 `0.0.0.0` 或容器网络可达；检查防火墙 |
| 重启后会话/聊天记录丢失 | 容器重建导致容器内 SQLite 丢失；或用了 `database.backend: memory`；未配 Postgres/持久卷 | 配置 `database.backend: postgres` + `DATABASE_URL`，或用持久卷保存 `DEER_FLOW_HOME`；参考第 5.2 节 7.3 |

### 5.4 安全建议（务必遵守）

1. **密钥不落仓库、不落文档**：`client_secret` 只放 `.env`/Secret 管理；`config.yaml` 用 `$VAR`；`.env`、`config.yaml` 都已 gitignore。**本次对话中出现的客户端密钥应视为已暴露，尽快重新申请/轮换**（你的 7.5 已说明生产要重新申请）。
2. **生产使用 HTTPS**：Cookie 的 Secure/SameSite、OAuth 回调安全依赖 HTTPS；内网测试用 HTTP 可以，但要限制网络可达范围。
3. **严格配置 `redirect_uri` 白名单**：桥接和公司平台都只登记必要回调；避免通配符。
4. **限制登录人群**：`allowed_email_domains: [trinapower.com]`；`require_verified_email: true`；`allow_registration: false`；必要时 `admin_emails` 只给少数人。
5. **首次初始化保护**：在没有 admin 前，任何能访问 `/setup` 的人都能创建管理员；部署完成后立即初始化，不要把未初始化的实例暴露到公网。按 `docs/guide/security.md`，Gateway admin 等价于宿主机代码执行权限。
6. **代理可信边界**：`AUTH_TRUSTED_PROXIES` 只填你的 nginx/代理；nginx 上确保用 `$remote_addr` 覆盖 `X-Real-IP`；不要信任客户端直传的 `X-Forwarded-For`。
7. **桥接服务安全**：桥接持有公司 OAuth 客户端密钥和对内网络访问权限，应只在内网暴露必要端口、限制来源 IP、使用独立账号运行；生产重新申请 client_id/client_secret 并配置最小权限。
8. **会话/密钥持久化**：多实例部署要共享稳定的签名密钥（`BETTER_AUTH_SECRET` 等）与 `DEER_FLOW_CREDENTIALS_KEY`，并备份；否则重启/切实例会让会话失效或凭据无法解密。
9. **不要对公网开放 `DEER_FLOW_AUTH_DISABLED`**；不要绕过 `AuthMiddleware` 或放宽 CSRF。

---

## 6. 其它认证相关配置与本地测试

### 6.1 本地 Keycloak 实测（推荐用来先练手）

在接入公司桥接前，可用 [backend/docs/SSO.md](../backend/docs/SSO.md) 的 Keycloak 示例在本机演练：

```bash
# Docker/Podman 启动 Keycloak（8080）
docker run -d --name keycloak -p 8080:8080 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=admin \
  quay.io/keycloak/keycloak:26.1 start-dev
```

Keycloak 里建 realm `deerflow`、confidential client `deerflow`（client authentication on、Standard flow、Valid redirect URI `http://localhost:2026/api/v1/auth/callback/keycloak`）、创建 email verified 的测试用户；`config.yaml` 加：

```yaml
auth:
  oidc:
    enabled: true
    providers:
      keycloak:
        display_name: Keycloak
        issuer: http://localhost:8080/realms/deerflow
        client_id: deerflow
        client_secret: $KEYCLOAK_CLIENT_SECRET
        redirect_uri: http://localhost:2026/api/v1/auth/callback/keycloak
        scopes: [openid, email, profile]
```

`.env` 加 `KEYCLOAK_CLIENT_SECRET=...`，重启 `make dev`，打开 `http://localhost:2026/login` 点 Continue with Keycloak 验证。理解后再迁移到公司桥接，排查思路完全一致。

### 6.2 调试方法

- 浏览器 DevTools → Network 勾选 Preserve log，观察 `/api/v1/auth/oauth/trina` 的 302 跳转链、`/api/v1/auth/callback/trina` 的响应、Cookie 设置（`access_token`、`csrf_token`、state cookie）。
- 查 `/api/v1/auth/providers`、`/api/v1/auth/me`、`/api/v1/auth/setup-status` 的 JSON 响应。
- `logs/gateway.log` 搜 `OIDC`、`callback`、`discovery`、`invalid_grant`、`userinfo` 等关键字。
- 用 `Invoke-WebRequest`/`curl -i` 直接请求 discovery 文档检查 `issuer` 与各 endpoint。

### 6.3 自测题（附参考答案）

**1. DeerFlow 的默认门禁是白名单还是黑名单？未登录时哪些路径可以访问？**

答：是**白名单（fail-closed / 默认拒绝）**。`AuthMiddleware` 只放行明确列出的公开路径：`/health`、`/docs`、`/redoc`、`/openapi.json`、`/api/v1/auth/login/local`、`/api/v1/auth/register`、`/api/v1/auth/logout`、`/api/v1/auth/setup-status`、`/api/v1/auth/initialize`、`/api/v1/auth/providers`、`/api/v1/auth/oauth/*`（OIDC 发起登录）、`/api/v1/auth/callback/*`（OIDC 回调）；其余全部路由都要求有效 `access_token` Cookie。存在 Cookie 但 JWT 无效、过期、用户不存在或 `token_version` 不匹配时直接 401，不会穿透到业务路由。注意 `/api/v1/auth/logout` 公开只是为了让清理 Cookie 的请求总能执行。

**2. 为什么 `issuer` 与桥接返回的 `issuer` 必须一致？不一致会在哪个环节报错？**

答：`issuer` 是 OIDC 的身份锚点。DeerFlow 会访问 `{配置的 issuer}/.well-known/openid-configuration`，然后按 RFC 8414 §4 比对 discovery 文档返回的 `issuer` 与配置值（去尾部 `/` 后比较）。不一致时 `OIDCService.discover()` 抛 `OIDCError("OIDC discovered issuer ... does not match configured issuer ...")`，防止被篡改/错误的 discovery 文档把后续验收的 `iss` 引到伪造值上（否则可能放宽 ID Token 伪造面）。报错环节在 discovery 阶段：发起登录 `/api/v1/auth/oauth/{provider}` 时返回 502（或已进入回调时回调重定向 `/login?error=sso_failed`），具体原因写 Gateway 日志。另外该值也必须与桥接 `server.issuer` 一模一样，否则桥接签发的 ID Token 的 `iss` 校验也会失败。

**3. 为什么 `redirect_uri` 建议显式写在 `config.yaml`，而不是让 DeerFlow 自动推导？**

答：不写 `redirect_uri` 时，DeerFlow 会基于请求的 Host/来源自动拼 `{origin}/api/v1/auth/callback/{provider_id}`。经过 nginx、反向代理、多主机名或 IP 访问时，推导结果可能是 `localhost:3000`、`localhost:8001` 等与 IdP 白名单不一致的地址；而且 redirect_uri 必须与 IdP/桥接登记的允许列表**精确匹配**（协议、主机、端口、路径）。显式配置成公网入口（本方案 `http://10.60.102.196:2026/api/v1/auth/callback/trina`）最稳定，避免 Host 头部差异/代理改写导致登录跳转失败。即使配置了显式地址，也仍要确保 nginx 将该路径转发到 Gateway。

**4. SSO 登录时报 409 是什么原因？为什么不做邮箱自动关联？**

答：表示 SSO 身份对应的邮箱已经属于另一个已有账号（通常是之前本地注册或 `/setup` 创建的密码账号，或已绑定到另一个 provider/身份）。`user_provisioning.py` 先按 `(provider_id, subject)` 关联已有 SSO 用户；首次登录创建时若邮箱与已有本地账号冲突，返回 409。不做邮箱自动关联是安全设计：IdP 侧邮箱可能被修改/未验证，如果自动把 SSO 身份合并到已有本地账号，攻击者可能通过控制 IdP 邮箱接管本地密码账号；因此 SSO 账号与本地账号保持独立身份，冲突时 fail closed（失败即拒绝），由管理员处理（换邮箱/删除或迁移本地账号）。

**5. 登录后每个 API 请求会再次请求桥接/公司认证平台吗？为什么？**

答：不会。登录回调成功后 DeerFlow 给自己签发 JWT 放进 HttpOnly `access_token` Cookie（以及 `csrf_token` Cookie）。后续请求浏览器自动带 Cookie，`AuthMiddleware` 本地验证签名、有效期、用户存在性和 `token_version`，写入 `request.state` 和 `ContextVar`；写请求由 `CSRFMiddleware` 做 Double Submit 校验。只有登录（以及可能的 token 刷新策略）才与 IdP 交互；Per-request 去问 IdP 既慢又没必要。桥接的 OIDC access/id token 也不会暴露给浏览器或用于后续业务 API。

**6. `auth.local.allow_registration: false` 与 OIDC `auto_create_users: true` 是否冲突？首个管理员如何创建？**

答：不冲突。两者控制不同入口：`auth.local.allow_registration` 只控制本地邮箱/密码注册接口 `POST /api/v1/auth/register`；`auto_create_users` 只控制 OIDC 回调里的用户开通（SSO 账号按 `provider_id+sub` 创建，并受 `require_verified_email`、`allowed_email_domains` 等策略约束）。SSO-only 部署推荐 `allow_registration: false` 防外部用户绕开 SSO 策略自注册。首个管理员有两种方式：① 在还没有 admin 时访问 `/setup`（提交 `/api/v1/auth/initialize`）创建本地 admin——该入口不受 `allow_registration` 影响；② 在 provider 配 `admin_emails: [xxx@trinapower.com]`，指定邮箱首次 SSO 登录时自动获得 `admin` 角色。注意已有本地 admin 后 `/setup` 的 initialize 会 409/不可用；如果走方案②且系统尚未初始化，前端 `setup-status` 仍可能提示需要 setup，需要先初始化或按团队流程处理。

**7. 生产多实例部署时，`checkpointer`、`database`、`DEER_FLOW_CREDENTIALS_KEY`、`ACCESS/会话签名密钥` 各自要注意什么？**

答：
- **`checkpointer` 与 `database`**：`checkpointer` 已标记 deprecated；仅配它时只管 LangGraph checkpointer/Store，应用数据仍走 `database`（默认 sqlite）。当前推荐统一用 `database: {backend: postgres, postgres_url: $DATABASE_URL}`，一次覆盖 checkpointer、Store、threads/runs/users 等；两者同时存在时 `checkpointer` 会覆盖 checkpointer/Store 部分。多实例/多 worker 必须 Postgres（启动门禁强制 `database.backend: postgres` + `run_events.backend: db` + `run_ownership.heartbeat_enabled: true` + Redis stream bridge + `multi_instance` 声明），并安装 `postgres` extra（如 `UV_EXTRAS=postgres`）；SQLite 忽略行级锁、文件在容器重建时可能丢失；已有 SQLite 数据迁移到 PG 需单独方案；备份要同时覆盖 PG 和 `DEER_FLOW_HOME`。
- **`DEER_FLOW_CREDENTIALS_KEY`**：存储敏感凭据（MCP OAuth refresh token、IM channel 运行时配置等）的静态加密 Fernet 密钥；多实例/多副本必须共享同一值（否则 A 写入的密文 B 无法解密），未设置时单实例会自动生成在 `DEER_FLOW_HOME/.credentials_key`；支持逗号分隔多把密钥轮换（第一把加密、全部可解密）；丢失/不匹配会导致已存凭据不可读；必须安全备份、不进 git。
- **会话/JWT 签名密钥（如 `BETTER_AUTH_SECRET` 及相关密钥）**：所有实例必须共享同一个稳定值，否则一个实例签发的 `access_token`/OIDC state Cookie 在另一个实例验签失败，表现为登录后随机 401、登录回调反复 `sso_failed`；生产部署脚本/Helm 会持久化或生成它，需要纳入备份/密钥管理，不要每次启动随机生成。另外多实例还要求 Cookie 的域名/HTTPS 配置一致、`token_version` 存在共享数据库里（改密码/停用才能全实例生效）。
- 补充：浏览器会话/浏览器控制等进程内能力要求单 Gateway worker；多实例还要注意 Redis stream bridge 的 gap/replay 语义与 IM channel leader lease。

**8. 页面能打开但点了登录没反应、控制台出现 `/_next` 403，是什么原因？怎么修？**

答：开发模式下通过非 `localhost` 主机名/IP（如 `http://10.60.102.196:2026`）访问 Next.js dev server 时，Next.js 对 `/_next/*` 等资源做跨源 Host 校验，不在允许列表就返回 403。结果是 HTML 首屏能出来但 JS/CSS 资源 403，页面没有 hydrate，按钮事件未绑定，看起来像「登录按钮失效/页面卡住」。修复：设置环境变量 `DEER_FLOW_DEV_ALLOWED_ORIGINS=10.60.102.196,127.0.0.1,::1`（逗号分隔主机名；完整 URL 会被取 host），然后重启 dev 服务：
- Docker 开发：在 `docker/docker-compose-dev.yaml` 的 frontend `environment` 中设置（你的 7.4 已做）；
- 本地 `make dev`：写入根目录 `.env`（`serve.sh` 会导出给前端 dev server）并重启 `make stop && make dev`。
该设置只在开发模式生效，生产构建忽略；同时确认访问地址与 `frontend_base_url`、`redirect_uri` 的主机端口一致，避免登录后跳回错误地址。

---

## 7. 参考文件

- [backend/docs/AUTH_DESIGN.md](../backend/docs/AUTH_DESIGN.md)：认证体系设计、中间件、CSRF、用户隔离、Internal Auth、PAT 等
- [backend/docs/SSO.md](../backend/docs/SSO.md)：OIDC / SSO 配置、Keycloak 示例、端点、安全说明
- [backend/packages/harness/deerflow/config/auth_config.py](../backend/packages/harness/deerflow/config/auth_config.py)：全部 auth/OIDC 配置字段与默认值
- [backend/app/gateway/routers/auth.py](../backend/app/gateway/routers/auth.py)、[backend/app/gateway/auth/](../backend/app/gateway/auth/)：登录、OIDC 端点、JWT、state、用户开通实现
- [frontend/src/app/(auth)/login/page.tsx](<../frontend/src/app/(auth)/login/page.tsx>)、[(auth)/auth/callback/page.tsx](<../frontend/src/app/(auth)/auth/callback/page.tsx>)：登录页与回调页
- [docs/guide/deployment.md](../docs/guide/deployment.md)：生产部署、bundled PostgreSQL、make up、`UV_EXTRAS`
- [docs/guide/security.md](../docs/guide/security.md)：安全默认值与上线建议
- [config.example.yaml](../config.example.yaml)「SSO / OIDC Authentication」「Local (email/password) authentication」「Checkpointer」「Database」注释段
- [config/checkpointer_config.py](../backend/packages/harness/deerflow/config/checkpointer_config.py)、[config/database_config.py](../backend/packages/harness/deerflow/config/database_config.py)
