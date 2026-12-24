# 013 - DeerFlow 不同启动模式下的 Nginx 配置生成脚本与配置文件详解

> 面向“没怎么用过 Nginx”的读者：先补 Nginx 基础概念，再讲清楚 `make dev` / `make start` / `make nginx` / `make stop` / `make dev-multi` / Docker Compose / Helm 各自用哪份配置、配置从哪里生成、每一段 directive 在做什么。

---

## 全文总结（速览版）

### 1. 不同启动模式用哪份 Nginx 配置

| 启动方式 | 启动脚本/入口 | Nginx 配置文件 | 生成方式 | 前缀 `-p` |
| --- | --- | --- | --- | --- |
| `make dev` / `make dev-daemon` | `scripts/serve.sh --dev [--daemon]` | 默认 `docker/nginx/nginx.local.conf`；`BIND_HOST != 127.0.0.1` 时为 `temp/nginx.local.conf` | `scripts/nginx-local-conf.sh` 选择/渲染 | 仓库根目录 |
| `make start` / `make start-daemon` | `scripts/serve.sh --prod [--daemon]` | 同 `make dev`，仍是本地 `nginx.local.conf` | 同上 | 仓库根目录 |
| `make nginx` | `scripts/nginx.sh` | 同 `make dev` | 同上 | 仓库根目录 |
| `make stop` | `scripts/serve.sh --stop` | 直接用 `docker/nginx/nginx.local.conf` 发 `-s quit`，并清理进程/端口 | 不渲染 | 仓库根目录 |
| `make docker-start` / `make up` | Docker Compose (`docker/docker-compose-dev.yaml` / `docker/docker-compose.yaml`) | `docker/nginx/nginx.conf`，容器内挂载为 `/etc/nginx/nginx.conf.template`，启动时复制为 `/etc/nginx/nginx.conf` | 容器 entrypoint 的 `sh -c` 命令复制 + 可选删除 IPv6 listen | 容器内 |
| `make dev-multi` | `scripts/dev_multi_instance.sh up` | `$STATE_DIR/nginx/nginx.conf`（例如 `.dev-multi/nginx/nginx.conf`） | `scripts/dev_multi_instance.py::render_nginx_conf()` 动态生成 | `$STATE_DIR/nginx` |
| Kubernetes / Helm | `deploy/helm/deer-flow/` | `templates/configmap-nginx.yaml` 中的 `nginx.conf` | Helm 模板渲染 ConfigMap，不是上面这些脚本生成 | 容器内 |

### 2. 一句话理解差异

- **本地开发（make dev/start/nginx）**：Nginx 直接跑在宿主机上，读取 `docker/nginx/nginx.local.conf`，监听 `127.0.0.1:2026` / `[::1]:2026`，上游固定为 `127.0.0.1:8001`（Gateway）和 `127.0.0.1:3000`（Frontend）。
- **BIND_HOST**：只改变 Nginx 的监听地址，生成 `temp/nginx.local.conf`；Gateway 和 Frontend 仍然只监听回环地址，由 Nginx 作为唯一外部入口。
- **Docker**：Nginx 在容器里，读取 `docker/nginx/nginx.conf`，上游是服务名 `gateway:8001` / `frontend:3000`，通过 Docker DNS `127.0.0.11` 动态解析；日志输出到容器 stdout/stderr；支持上游 TLS 代理传进来的 `X-Forwarded-Proto`。
- **dev-multi**：Nginx 在宿主机，读取动态生成的 `$STATE_DIR/nginx/nginx.conf`，用 `upstream` 对两个 Gateway 做轮询负载均衡，并用响应头 `X-DeerFlow-Upstream` 暴露实际命中的上游。
- **Helm**：Nginx 作为 Pod 运行，读取 ConfigMap 中的静态 `nginx.conf`，上游是 Kubernetes Service 名称（`gateway:8001`、`frontend:3000`）。

---

## 1. 先补 Nginx 基础：读配置前必须知道的 12 个概念

### 1.1 进程模型

- **master process**：读取并解析配置文件，绑定监听端口，管理 worker；`nginx -s quit/reload` 发给 master。
- **worker process**：真正处理请求、转发到上游；`worker_connections 1024` 表示每个 worker 的最大并发连接数。
- **pid 文件**：master 把自己的 PID 写入 `pid ...` 指定的文件，`nginx -s quit` 和脚本里的停止逻辑靠它找到 master。
- 日志：
  - `access_log`：每个请求一行；
  - `error_log`：启动/运行错误；
  - `error_log` 写在 `http` 外面（main context）时，nginx 启动早期（还没进入 `http` 块）就能写错误日志，避免非 root 用户默认写 `/var/log/nginx/error.log` 权限失败。

### 1.2 配置文件的块结构

```nginx
# main context
error_log logs/nginx-error.log warn;
events { ... }

http {
    upstream backend { server 127.0.0.1:8001; }
    server {
        listen 2026;
        location /api/ { proxy_pass http://backend; }
        location / { proxy_pass http://frontend; }
    }
}
```

- **directive**：每条以 `;` 结尾，例如 `proxy_pass http://gateway;`；
- **block**：以 `{ ... }` 包裹的一组指令，例如 `http {}`、`server {}`、`location {}`；
- 配置有上下文限制：`events` 只能在 main；`upstream` 只能在 `http`；`location` 只能在 `server`。

### 1.3 `listen`、`server_name`、`server`

- `listen 127.0.0.1:2026;`：监听地址和端口；`default_server` 表示该地址/端口上未匹配 `server_name` 时使用这个 server。
- `listen [::1]:2026;`：IPv6 回环监听；`listen [::]:2026 default_server;`：IPv6 所有地址。
- `server_name _;`：通配匹配任意 Host（因为我们只按端口/路径区分，不做多域名虚拟主机）。
- 一个 `http {}` 里可以有多个 `server`，但 DeerFlow 只用一个 server + 多个 `location`。

### 1.4 `location`：路径匹配规则（很容易踩坑）

DeerFlow 用了四类写法：

```nginx
location /api/ { ... }                      # 普通前缀匹配
location ~ ^/api/threads/[^/]+/uploads { }  # 正则匹配（~ 区分大小写，~* 不区分）
location = /api/skills/install/upload { }  # 精确匹配
location /api/langgraph/ { ... }           # 普通前缀
```

Nginx 的匹配优先级要点：

1. **精确匹配 `=`** 一旦命中，立即停止，不再看其它 location；
2. 普通前缀匹配会选**最长前缀**；如果最长前缀带 `^~`，则不再检查正则；
3. 正则 location 按配置文件中出现的顺序匹配，**第一个匹配的正则生效**；
4. 若没有正则命中，则使用之前最长前缀的普通 location。

因此 DeerFlow 的规则是：

- `location ~ ^/api/threads/[^/]+/browser/stream`、`computer/stream` **必须写在** `location ~ ^/api/threads` 之前，否则会被后者抢先匹配，导致 WebSocket 的 `Upgrade`/`Connection` 头没转发，降级成普通 HTTP；
- `location = /api/skills/install/upload` 用精确匹配，避免被 `location /api/skills` 或 `location /api/` 抢走，确保 101M 上传限制生效。

### 1.5 `upstream`：把请求转给一组后端

```nginx
upstream gateway {
    server 127.0.0.1:8001;
}
```

`proxy_pass http://gateway;` 会把请求代理到该 upstream。dev-multi 里一个 upstream 有多个 `server`，默认就是**轮询（round-robin）**负载均衡。

Docker 配置则没有用 `upstream`，而是：

```nginx
set $gateway_upstream gateway:8001;
proxy_pass http://$gateway_upstream;
```

原因：Docker 服务名在容器重启后 IP 可能变化；`set` + 变量形式的 `proxy_pass` 让 nginx 在每次请求时借助 `resolver` 重新解析 DNS，避免缓存旧 IP。`resolver 127.0.0.11 valid=10s ipv6=off;` 是 Docker 内置 DNS 地址，`valid=10s` 表示解析结果缓存 10 秒。

### 1.6 `proxy_pass`、`proxy_set_header` 与反代头

```nginx
proxy_pass http://gateway;
proxy_http_version 1.1;
proxy_set_header Host $http_host;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;
```

- `proxy_pass`：目标上游地址；
- `Host $http_host`：保留浏览器发来的 Host（含端口），后端据此判断站点/生成 URL；
- `X-Real-IP`：真实客户端 IP；
- `X-Forwarded-For`：代理链，`$proxy_add_x_forwarded_for` 会把当前客户端 IP 追加到已有头后；
- `X-Forwarded-Proto`：原始请求协议（http/https），Gateway 用它判断 Cookie 是否该加 `Secure`、CSRF Origin 是否匹配；Docker 配置用 `map $http_x_forwarded_proto $forwarded_proto` 保留上游 TLS 代理传进来的 https，本地配置直接 `$scheme`。

### 1.7 `rewrite`：改写 URI

```nginx
location /api/langgraph/ {
    rewrite ^/api/langgraph/(.*) /api/$1 break;
    proxy_pass http://gateway;
}
```

- `rewrite 正则 替换 break;`：把 `/api/langgraph/threads/xxx/runs/stream` 改成 `/api/threads/xxx/runs/stream`；
- `break`：改写后停止当前 rewrite 模块处理，继续执行本 location 的 `proxy_pass`；
- 这样前端 LangGraph SDK 看到的是 `.../api/langgraph` 风格 URL，而 Gateway 实际路由是 `/api/...`，不需要运行独立 LangGraph Server。

### 1.8 代理缓冲、SSE 与 WebSocket

- **SSE（Server-Sent Events）**：Chat 的 `/runs/stream` 响应是长连接的 `text/event-stream`。如果 Nginx 开启 `proxy_buffering on`，会攒够缓冲区才发给浏览器，token 流式输出会“卡住一次性出来”，所以需要：
  - `proxy_buffering off;`
  - `proxy_cache off;`
  - `proxy_set_header X-Accel-Buffering no;`
  - 关闭请求缓冲 `proxy_request_buffering off;`（对大请求/流式请求）
  - 长超时：`proxy_read_timeout 600s;` 等，避免 60s 默认超时把长 run 杀掉；
- **WebSocket**（browser stream / computer stream）：需要 HTTP/1.1 升级：
  - `proxy_http_version 1.1;`
  - `proxy_set_header Upgrade $http_upgrade;`
  - `proxy_set_header Connection "upgrade";`
  - 注意普通 `location /api/langgraph/` 里设置 `Connection ''` 是为了禁用 keep-alive/升级，保证普通 HTTP 请求行为；WebSocket 用单独的 location 设置 `Connection 'upgrade'`；
  - `map $http_upgrade $connection_upgrade` 让普通前端请求不被强制 `Connection: upgrade`（Next.js dev HMR 也会用长连接，强制 upgrade 会让 nginx 把它当非法握手）。

### 1.9 请求体大小与超时

- `client_max_body_size 20M;`：`/api/langgraph/` 的 prompt 请求上限（防止长文本超 nginx 默认 1m）；
- `client_max_body_size 101M;`：文件上传（uploads、queued inputs、project documents、skills 上传）留出 multipart 开销；
- `proxy_read_timeout 600s`：等待上游响应的时间；`/runs/wait`、`/compact`、长模型调用、上传安全检查都需要大于默认 60s；
- `proxy_connect_timeout` / `proxy_send_timeout`：连接上游和向上游发送请求的超时。

### 1.10 `map`：运行时变量映射

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      '';
}
```

- `$http_upgrade` 是请求头 `Upgrade`；
- 如果请求有 `Upgrade`，`$connection_upgrade` 变成 `upgrade`；否则为空字符串；
- `proxy_set_header Connection $connection_upgrade;` 就能做到“按需升级”。

Docker 里还有：

```nginx
map $http_x_forwarded_proto $forwarded_proto {
    default    $scheme;
    "~*^https" https;
}
```

如果 nginx 本身是 TLS 终点（`$scheme` 为 https），或者它前面还有一层 TLS 代理（请求头 `X-Forwarded-Proto: https`），都让上游看到 https。

### 1.11 常用命令行参数

- `nginx -c <file> -p <prefix>`：指定配置文件和 prefix；配置里相对路径（日志、pid、temp）相对于 prefix；
- `nginx -g 'daemon off;'`：前台运行（容器/脚本托管的常见做法），不要后台 fork；
- `nginx -t -c ... -p ...`：只测试配置语法；
- `nginx -T -c ... -p ...`：测试并打印完整生效配置；
- `nginx -s quit`：优雅退出；`-s reload` 重载配置；`-s reopen` 重开日志；
- `nginx -e <error_log>`：额外指定启动期错误日志路径（dev-multi 用到）。

### 1.12 prefix 与相对路径

本地配置里的：

```nginx
error_log logs/nginx-error.log warn;
pid logs/nginx.pid;
client_body_temp_path temp/client_body_temp;
```

都是相对路径。使用 `-p "$REPO_ROOT"` 时，实际解析为：

- `<repo>/logs/nginx-error.log`
- `<repo>/logs/nginx.pid`
- `<repo>/temp/client_body_temp`

如果直接 `nginx -c docker/nginx/nginx.local.conf` 不加 `-p`，相对路径会相对于 nginx 编译时的默认 prefix（可能是 `/usr/local/nginx` 或 `/etc/nginx`），容易出现 permission denied 或找不到 pid/log，所以脚本必须带 `-p`。

---

## 2. 不同启动模式下 Nginx 配置的来源

### 2.1 本地模式：`make dev` / `make start` / `make nginx`

这三个入口最终都走：

```text
scripts/serve.sh（或者 scripts/nginx.sh）
  → scripts/nginx-local-conf.sh
      ├─ BIND_HOST 默认 127.0.0.1 → 输出 docker/nginx/nginx.local.conf
      └─ BIND_HOST 非 127.0.0.1 → 生成 temp/nginx.local.conf 并输出该路径
  → nginx -g 'daemon off;' -c "$NGINX_CONF" -p "$REPO_ROOT"
```

- `make dev` 和 `make start` 的区别只在 Gateway/Frontend 的启动命令（dev 带 uvicorn `--reload`、Next `dev`；prod 是 `next build/preview` 或 `next start`、Gateway 无 reload），Nginx 配置相同；
- `make dev-daemon` / `make start-daemon` 只是把服务用 `nohup` 放后台，Nginx 配置和参数不变；
- `make nginx` 只启动 Nginx 本身，使用与 `serve.sh` 相同的 prefix 和配置文件。

### 2.2 `make stop`

`serve.sh --stop` 的停止逻辑：

```bash
nginx -c "$REPO_ROOT/docker/nginx/nginx.local.conf" -p "$REPO_ROOT" -s quit 2>/dev/null || true
```

- 特意使用 tracked 配置 `docker/nginx/nginx.local.conf`，因为 `-s quit` 只是通过配置里的 `pid logs/nginx.pid` 找 master；BIND_HOST 生成的 `temp/nginx.local.conf` 保持相同的 pid 路径，所以也能被找到；
- 之后再 `_kill_repo_nginx` 清理残留 master/worker，并强制回收 8001/3000/2026 端口。

### 2.3 `make docker-start` / `make up`（Docker Compose）

Compose 中 nginx 服务：

```yaml
nginx:
  image: nginx:1.31.2-alpine
  ports:
    - "${BIND_HOST:-127.0.0.1}:${PORT:-2026}:2026"
  volumes:
    - ./nginx/nginx.conf:/etc/nginx/nginx.conf.template:ro
  command:
    - sh
    - -c
    - |
      set -e
      cp /etc/nginx/nginx.conf.template /etc/nginx/nginx.conf
      test -e /proc/net/if_inet6 || sed -i '/^[[:space:]]*listen[[:space:]]\+\[::\]:2026[[:space:]]/d' /etc/nginx/nginx.conf
      exec nginx -g 'daemon off;'
```

要点：

1. 挂载 `docker/nginx/nginx.conf` 为容器内模板，不直接挂载到 `/etc/nginx/nginx.conf`；
2. 启动命令先复制为 `/etc/nginx/nginx.conf`；
3. 如果宿主机/内核没启用 IPv6（`/proc/net/if_inet6` 不存在），删掉 `listen [::]:2026`，否则 nginx 会因 `socket() ... Address family not supported` 直接退出并重启循环；
4. `exec nginx -g 'daemon off;'` 让 nginx 成为容器 PID 1，能正确接收 Docker 的 `SIGTERM`；
5. 端口发布用 `${BIND_HOST:-127.0.0.1}:${PORT:-2026}:2026`，默认只发布到宿主机回环，和本地模式的安全默认一致。

### 2.4 `make dev-multi`（双 Gateway + 轮询 Nginx）

启动脚本 `scripts/dev_multi_instance.sh up`：

```bash
start_nginx() {
    local conf="$STATE_DIR/nginx/nginx.conf"
    ...
    run_helper nginx-conf --out "$conf" --state-dir "$STATE_DIR" --listen-port "$NGINX_PORT" \
        --gateway-port "$GATEWAY_A_PORT" --gateway-port "$GATEWAY_B_PORT" --frontend-port "$FRONTEND_PORT"
    nginx -e "$LOG_DIR/nginx-error.log" -p "$STATE_DIR/nginx" -c "$conf" >> "$LOG_DIR/nginx.log" 2>&1
}
```

- 默认监听 `DEERFLOW_MI_NGINX_PORT`（2027），避免与本地 2026 冲突；
- 配置每次 `up` 都重新生成到 `$STATE_DIR/nginx/nginx.conf`；
- 生成器是 Python 函数 `scripts/dev_multi_instance.py::render_nginx_conf(...)`。

### 2.5 Kubernetes / Helm（补充）

`deploy/helm/deer-flow/templates/configmap-nginx.yaml` 内嵌一份静态 `nginx.conf`，由 Helm 渲染成 ConfigMap 挂给 nginx Deployment；上游是 K8s Service 名：

```nginx
upstream gateway_upstream {
    server gateway:8001;
    keepalive 32;
}
upstream frontend_upstream {
    server frontend:3000;
    keepalive 32;
}
```

它的职责与 Docker 配置类似（`/api/langgraph` rewrite、SSE/WebSocket 支持、日志 stdout），但上游解析由 K8s Service/DNS 完成，不由本文这些本地脚本生成。

---

## 3. 生成/选择脚本逐段解读

### 3.1 `scripts/nginx-local-conf.sh`

这是本地模式最核心的“配置选择器 + 渲染器”。完整逻辑按块拆开：

```bash
#!/usr/bin/env bash
set -e

REPO_ROOT="$(builtin cd "$(dirname "${BASH_SOURCE[0]}")/.." >/dev/null 2>&1 && pwd -P)"
SOURCE_CONF="$REPO_ROOT/docker/nginx/nginx.local.conf"
RENDERED_CONF="$REPO_ROOT/temp/nginx.local.conf"
```

- `set -e`：任何命令失败立即退出；
- `REPO_ROOT`：从脚本路径向上取仓库根，`pwd -P` 解析符号链接；
- 源配置固定为 `docker/nginx/nginx.local.conf`；
- 需要动态渲染时的输出固定为 `temp/nginx.local.conf`。

#### 默认分支：直接返回源配置

```bash
bind_host="${BIND_HOST:-127.0.0.1}"
if [ "$bind_host" = "127.0.0.1" ]; then
    rm -f "$RENDERED_CONF"
    printf '%s\n' "$SOURCE_CONF"
    exit 0
fi
```

- `BIND_HOST` 未设置时默认 `127.0.0.1`；
- 默认情况下清理之前可能残留的 `temp/nginx.local.conf`，直接打印 `docker/nginx/nginx.local.conf` 的绝对路径；
- `serve.sh` 用 `NGINX_CONF="$(bash ...)"` 捕获这个路径和退出码。

#### 地址校验函数：`is_ipv4` / `is_ipv6` / `is_hostname`

```bash
is_ipv4() { ... }   # 点分四段、每段 0-255、不允许前导零
is_ipv6() { ... }   # 最多一个 ::、可选嵌入 IPv4、不允许 zone index
is_hostname() { ... } # RFC 1123 主机名，1-63 字符 label，总长 ≤253，全数字不算 hostname
invalid_bind_host() { echo "BIND_HOST must be an IP address or hostname: ${BIND_HOST}" >&2; exit 1; }
```

为什么要这么严格？

- `BIND_HOST` 最终要拼进 nginx 的 `listen` 指令，不能允许空格、`;`、`{`、`}`、换行等字符，否则可能注入畸形配置；
- nginx 自身对 IPv4/IPv6 简写（`0`、`1.2.3`）有隐式解析，容易产生非预期绑定；脚本希望只接受明确的 IP 或主机名；
- IPv6 用 `[addr]` 形式写入 listen，不允许 `%eth0` zone index（nginx listen 不接受），并检查 `::` 数量。

#### 处理 `[::1]` 括号形式与分派

```bash
case "$bind_host" in
    \[*\]) bind_host="${bind_host#\[}"; bind_host="${bind_host%\]}"; is_ipv6 "$bind_host" || invalid_bind_host ;;
    *[][]*) invalid_bind_host ;;
    *:*) is_ipv6 "$bind_host" || invalid_bind_host ;;
    *) is_ipv4 "$bind_host" || is_hostname "$bind_host" || invalid_bind_host ;;
esac
```

- 如果用户传 `[::1]`：去掉方括号，再按 IPv6 校验；
- 含有方括号但不符合完整包裹形式：非法；
- 含冒号按 IPv6；
- 否则先试 IPv4，再试 hostname。

#### 构造 `listen` 行

```bash
case "$bind_host" in
    0.0.0.0) listen_lines='listen 2026;\nlisten [::]:2026;' ;;
    *:*) listen_lines="listen [$bind_host]:2026;" ;;
    *) listen_lines="listen $bind_host:2026;" ;;
esac
```

- `0.0.0.0`：同时监听 IPv4 所有地址的 2026 和 IPv6 所有地址的 2026；
- 其他 IPv6：`listen [addr]:2026;`；
- 其他 IPv4/主机名：`listen addr:2026;`。

#### awk 替换 listen 并删除原 IPv6 行

```bash
mkdir -p "$REPO_ROOT/temp"
awk -v listen_lines="$listen_lines" '
    /^[[:space:]]*listen 127\.0\.0\.1:2026;[[:space:]]*$/ {
        match($0, /^[[:space:]]*/)
        indent = substr($0, 1, RLENGTH)
        n = split(listen_lines, lines, "\n")
        for (i = 1; i <= n; i++) print indent lines[i]
        replaced++
        next
    }
    /^[[:space:]]*listen \[::1\]:2026;[[:space:]]*$/ { next }
    { print }
    END { if (replaced != 1) exit 1 }
' "$SOURCE_CONF" > "$RENDERED_CONF.tmp" || { rm -f "$RENDERED_CONF.tmp"; ... }
mv "$RENDERED_CONF.tmp" "$RENDERED_CONF"
printf '%s\n' "$RENDERED_CONF"
```

- 找出源配置中带缩进的 `listen 127.0.0.1:2026;`，按相同缩进替换成 `listen_lines`；
- 删除原来的 `listen [::1]:2026;` 行；
- `END` 检查恰好替换了 1 处，否则失败（防止源配置结构变化后静默生成错误配置）；
- 先写 `.tmp` 再 `mv`，避免半写文件污染最终路径；
- 输出渲染后的路径给 `serve.sh`。

> 注意：`BIND_HOST` 只影响 Nginx 直接暴露的监听地址；Gateway 和 Frontend 进程仍绑定 127.0.0.1（见 `serve.sh` 的 `uvicorn --host 127.0.0.1` 与 `next --hostname 127.0.0.1`）。因此外部机器访问 `http://<BIND_HOST>:2026` 时，请求先到 Nginx，再由 Nginx 转发到本机回环上的 Gateway 和 Frontend。

### 3.2 `scripts/nginx.sh`

`make nginx` 的入口：

```bash
REPO_ROOT="$(builtin cd "$(dirname "${BASH_SOURCE[0]}")/.." >/dev/null 2>&1 && pwd -P)"
cd "$REPO_ROOT"

mkdir -p logs
mkdir -p temp/client_body_temp temp/proxy_temp temp/fastcgi_temp temp/uwsgi_temp temp/scgi_temp

NGINX_CONF="$(bash "$REPO_ROOT/scripts/nginx-local-conf.sh")"
exec nginx -g 'daemon off;' -c "$NGINX_CONF" -p "$REPO_ROOT"
```

- 必须先在仓库根创建 `logs/` 和 `temp/*` 目录，因为 `nginx.local.conf` 把日志和 temp 路径都指向这里；
- `NGINX_CONF` 复用 `nginx-local-conf.sh`，与 `serve.sh` 完全一致；
- `exec` 把当前 shell 进程替换为 nginx 前台进程，方便 Ctrl+C 直接停，也方便 systemd/容器托管；
- 文件注释特别强调“keep the two in sync”，`serve.sh` 也做同样的目录准备和启动参数。

### 3.3 `scripts/serve.sh` 中的 Nginx 部分

关键流程：

1. `--stop` 分支之外的任何启动，都会先解析配置：

   ```bash
   if [ "$ACTION" != "stop" ]; then
       ...
       NGINX_CONF="$(bash "$REPO_ROOT/scripts/nginx-local-conf.sh")" || exit 1
   fi
   ```

   放在 `stop_all` 之前（`ACTION=restart` 也解析），避免无效的 `BIND_HOST` 先把已有服务停掉再失败。

2. `stop_all()` 中：

   ```bash
   nginx -c "$REPO_ROOT/docker/nginx/nginx.local.conf" -p "$REPO_ROOT" -s quit 2>/dev/null || true
   sleep 1
   _kill_repo_nginx
   _kill_repo_port 8001 3000 2026
   ```

   `-s quit` 是优雅停止；`_kill_repo_nginx` 通过 `ps`/`pgrep` 匹配本仓库启动的 nginx 进程，处理 `-s quit` 没退干净的情况。

3. 启动阶段准备目录：

   ```bash
   mkdir -p logs
   mkdir -p temp/client_body_temp temp/proxy_temp temp/fastcgi_temp temp/uwsgi_temp temp/scgi_temp
   ```

4. 按顺序启动三个服务并等待端口：

   ```bash
   run_service "Gateway"  "... uvicorn ... --host 127.0.0.1 --port 8001 ..." 8001 "$GATEWAY_STARTUP_TIMEOUT"
   run_service "Frontend" "cd frontend && $FRONTEND_CMD ..." 3000 300
   run_service "Nginx"    "nginx -g 'daemon off;' -c '$NGINX_CONF' -p '$REPO_ROOT' > logs/nginx.log 2>&1" 2026 10
   ```

   - `run_service` 先检查端口是否已被占用，启动后 `wait-for-port.sh` 等待端口就绪；
   - Nginx 的 stdout/stderr 重定向到 `logs/nginx.log`；
   - `--daemon` 模式通过 `nohup env DEERFLOW_DAEMON_ROOT=... sh -c "$cmd"` 后台运行，但不改变 nginx 的配置或参数。

### 3.4 `scripts/dev_multi_instance.sh` + `render_nginx_conf`

#### `start_nginx`

```bash
start_nginx() {
    local conf="$STATE_DIR/nginx/nginx.conf" waited=0
    if ! command -v nginx >/dev/null 2>&1; then
        echo "  nginx not found; skipping the round-robin front ..."
        return 0
    fi
    if port_in_use "$NGINX_PORT"; then
        echo "  ! port $NGINX_PORT is in use; skipping nginx ..."
        return 0
    fi
    mkdir -p "$STATE_DIR/nginx/temp"
    run_helper nginx-conf --out "$conf" --state-dir "$STATE_DIR" --listen-port "$NGINX_PORT" \
        --gateway-port "$GATEWAY_A_PORT" --gateway-port "$GATEWAY_B_PORT" --frontend-port "$FRONTEND_PORT" || return 1
    nginx -e "$LOG_DIR/nginx-error.log" -p "$STATE_DIR/nginx" -c "$conf" >>"$LOG_DIR/nginx.log" 2>&1
    until nginx_pid >/dev/null; do ... done
}
```

- 找不到 nginx / 端口占用时**跳过**而不是失败（两个 Gateway 仍可直连）；
- `run_helper nginx-conf` 调 `scripts/dev_multi_instance.py` 的 `render_nginx_conf(...)`，生成到 `$STATE_DIR/nginx/nginx.conf`；
- 启动时 `-e` 指定启动期 error_log，`-p "$STATE_DIR/nginx"` 让相对路径/临时目录落在 state 目录，`-c` 指向刚生成的文件；
- 轮询 `nginx_pid` 读取 state 目录里的 pid 文件确认启动成功。

#### `render_nginx_conf`

关键代码（[`scripts/dev_multi_instance.py`](../scripts/dev_multi_instance.py)）：

```python
def _nginx_path(path: Path) -> str:
    text = str(path)
    if "$" in text or any(ord(char) < 32 for char in text):
        raise ValueError("nginx cannot reference ...")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

def render_nginx_conf(*, listen_port, gateway_ports, frontend_port, state_dir):
    ...
    servers = "\n".join(f"        server 127.0.0.1:{port};" for port in gateway_ports)
    return f"""# Generated by scripts/dev_multi_instance.sh; regenerated on every `up`.
worker_processes 1;
pid {_nginx_path(run_dir / "nginx.pid")};
error_log {_nginx_path(log_dir / "nginx-error.log")} warn;
events {{ worker_connections 1024; }}
http {{
    access_log {_nginx_path(log_dir / "nginx-access.log")};
    client_body_temp_path {_nginx_path(temp_dir / "client_body")};
    ...
    upstream deerflow_gateways {{
{servers}
    }}
    upstream deerflow_frontend {{ server 127.0.0.1:{frontend_port}; }}
    map $http_upgrade $connection_upgrade {{ default upgrade; '' ''; }}
    server {{
        listen 127.0.0.1:{listen_port};
        server_name _;
        add_header X-DeerFlow-Upstream $upstream_addr always;
        ...
        location /api/langgraph/ {{ rewrite ^/api/langgraph/(.*) /api/$1 break; ... proxy_pass http://deerflow_gateways; }}
        location /api/ {{ ... proxy_pass http://deerflow_gateways; }}
        location /health {{ ... proxy_pass http://deerflow_gateways; }}
        location / {{ ... proxy_pass http://deerflow_frontend; }}
    }}
}}
"""
```

要点：

- **路径引用安全**：state_dir 路径要写进 `access_log`/`pid` 等指令，`$` 会被 nginx 当变量插值，控制字符无法在配置中正确表示，所以 `_nginx_path` 拒绝这类路径并用双引号包裹、转义 `\`/`"`；
- **轮询负载均衡**：`upstream deerflow_gateways` 有 `GATEWAY_A_PORT`、`GATEWAY_B_PORT` 两个 `server`，默认 round-robin；
- **观测响应头**：`add_header X-DeerFlow-Upstream $upstream_addr always;` 让 `check` 和开发者能看出这次请求落到哪个 Gateway；
- **只保留主干路由**：dev-multi 只关心 `/api/langgraph/`、`/api/`、`/health`、`/`，没有本地配置里的细粒度上传/技能/浏览器 stream location；
- **统一超时/缓冲**：`proxy_buffering off`、`proxy_cache off`、`proxy_request_buffering off`、`client_max_body_size 101M`、`proxy_send_timeout 600s`、`proxy_read_timeout 600s` 放在 `server` 级别，所有 location 继承；
- **prefix 隔离**：输出目录是 `$STATE_DIR/nginx/`，启动参数 `-p "$STATE_DIR/nginx"`；配置里用绝对路径（`_nginx_path`）进一步避免相对路径歧义。

---

## 4. 逐段解读 `docker/nginx/nginx.local.conf`

这是本地 `make dev` 默认使用的配置。下面按文件顺序解释。

### 4.1 main context 与 events

```nginx
error_log logs/nginx-error.log warn;

events {
    worker_connections 1024;
}

pid logs/nginx.pid;
```

- `error_log ... warn;` 在最外层：确保 nginx 在读取 `http` 块之前就能写启动错误，避免默认路径权限问题；
- `events`：`worker_connections 1024` 每个 worker 最多 1024 个连接；
- `pid`：master PID 写到 `<repo>/logs/nginx.pid`，`make stop` 和脚本据此停止。

> 注意这里没有写 `worker_processes`，Nginx 默认通常是 auto（按 CPU 核数）或编译默认值；本地开发不关心。

### 4.2 `http` 基础设置与临时目录

```nginx
http {
    client_body_temp_path temp/client_body_temp;
    proxy_temp_path temp/proxy_temp;
    fastcgi_temp_path temp/fastcgi_temp;
    uwsgi_temp_path temp/uwsgi_temp;
    scgi_temp_path temp/scgi_temp;
```

- 把 Nginx 上传缓冲区/代理临时文件放到 `<repo>/temp/...`，避免非 root 本地用户无法写系统默认 `/var/lib/nginx/...` 或 `/var/cache/nginx/...`；
- `serve.sh` / `nginx.sh` 启动前会 `mkdir -p temp/client_body_temp ...` 预先创建这些目录。

```nginx
    sendfile on;
    tcp_nopush on;
    tcp_nodelay on;
    keepalive_timeout 65;
    types_hash_max_size 2048;
```

- `sendfile`/`tcp_nopush`/`tcp_nodelay`：静态文件传输优化；`keepalive_timeout 65` 长连接保活 65 秒；`types_hash_max_size` MIME 类型表大小。

### 4.3 gzip 与日志

```nginx
    gzip on;
    gzip_vary on;
    gzip_proxied any;
    gzip_min_length 1024;
    gzip_comp_level 5;
    gzip_types
        text/css
        text/javascript
        application/javascript
        application/json
        application/xml
        image/svg+xml;
```

- 只压缩文本类静态资源；**故意不包含 `text/event-stream`**：SSE 需要逐帧低延迟，压缩/缓冲会让 token 不能及时到达；
- `gzip_min_length 1024`：太小的响应不压；
- `gzip_proxied any`：即使上游响应头带 `Via` 等代理标记也压缩（适用于反代场景）。

```nginx
    access_log logs/nginx-access.log;
    error_log logs/nginx-error.log;
```

- 请求访问日志和错误日志都写到 `<repo>/logs/`，与 `serve.sh` 的 `logs/nginx.log` 区分：`nginx.log` 是 nginx 进程 stdout/stderr（启动输出/警告），`nginx-access.log` / `nginx-error.log` 是 nginx 自己写的运行日志。

### 4.4 upstream

```nginx
    upstream gateway {
        server 127.0.0.1:8001;
    }

    upstream frontend {
        server 127.0.0.1:3000;
    }
```

- 本地固定端口：Gateway `127.0.0.1:8001`、Frontend `127.0.0.1:3000`；
- 没有使用变量 `set $gateway_upstream ...`，因为本地进程地址固定，不需要处理容器重启后 DNS 变化。

### 4.5 `map` 块：升级、回环规范化

#### 连接升级

```nginx
    map $http_upgrade $connection_upgrade {
        default upgrade;
        ''      '';
    }
```

- 请求带 `Upgrade` 头时输出 `upgrade`，否则空字符串；
- 避免 Next.js dev HMR 的长连接被强制标记为 `Connection: upgrade`（会导致 nginx 认为上游响应是非法 WebSocket 握手）。

#### 回环主机名规范化

```nginx
    map $http_host $loopback_canonical_host {
        default                                  "";
        "127.0.0.1"                              "localhost";
        "~*^127\.0\.0\.1:(?<loopback_port>\d+)$" "localhost:$loopback_port";
        "[::1]"                                  "localhost";
        "~*^\[::1\]:(?<loopback_port>\d+)$"      "localhost:$loopback_port";
    }

    map $request_method:$http_upgrade:$loopback_canonical_host $loopback_origin {
        default      "";
        "~*^GET::."  $loopback_canonical_host;
        "~*^HEAD::." $loopback_canonical_host;
    }
```

- 浏览器把 `localhost` 和 `127.0.0.1` 当成不同 host，Cookie 不共享，会在不同写法下出现“登录状态丢失”；
- 这里把 `127.0.0.1` / `[::1]` 的请求映射为 `localhost`；
- 第二个 `map` 只对 `GET`/`HEAD` 且没有 `Upgrade` 的请求生成 `$loopback_origin`，用于 301 重定向到 `localhost`，避免 POST 被 301 后丢 body、WebSocket 握手被重定向破坏。

### 4.6 `server` 块

```nginx
    server {
        listen 127.0.0.1:2026;
        listen [::1]:2026;
        server_name _;

        if ($loopback_origin != "") {
            return 301 $scheme://$loopback_origin$request_uri;
        }
```

- 只监听本地回环 IPv4/IPv6 2026 端口（安全默认，避免局域网直接访问 Agent 执行环境）；
- `$loopback_origin != ""` 时 301 到 `localhost` 等价形式；
- 之后是一堆 `location`。

### 4.7 `/api/langgraph/`：LangGraph 兼容入口

```nginx
        location /api/langgraph/ {
            rewrite ^/api/langgraph/(.*) /api/$1 break;
            proxy_pass http://gateway;
            proxy_http_version 1.1;

            proxy_set_header Host $http_host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            proxy_set_header Connection '';

            proxy_buffering off;
            proxy_cache off;
            proxy_set_header X-Accel-Buffering no;

            client_max_body_size 20M;
            proxy_request_buffering off;

            proxy_connect_timeout 600s;
            proxy_send_timeout 600s;
            proxy_read_timeout 600s;

            chunked_transfer_encoding on;
        }
```

逐条：

- `rewrite`：`/api/langgraph/threads/xxx/runs/stream` → `/api/threads/xxx/runs/stream`，Gateway 不需要知道 `/api/langgraph` 前缀；
- `proxy_pass http://gateway`：转到 `127.0.0.1:8001`；
- `Connection ''`：清空 hop-by-hop 的 `Connection` 头，普通 HTTP 不升级；
- `proxy_buffering off` + `proxy_cache off` + `X-Accel-Buffering no`：SSE 帧实时透传，不缓存；`X-Accel-Buffering no` 也让上游（或其它代理）知道不要缓冲；
- `client_max_body_size 20M` + `proxy_request_buffering off`：长 prompt 不触发 nginx 1m 默认上限，也不把请求体先整块缓冲到临时文件；
- `600s` 超时：`/runs/stream`、`/runs/wait` 等长连接；
- `chunked_transfer_encoding on`：保持分块传输。

### 4.8 逐个 API location 的用途

| location | 代理目标 | 关键配置 | 为什么单独写 |
| --- | --- | --- | --- |
| `/api/models` | gateway | 关缓冲/缓存 | 普通 REST |
| `/api/memory` | gateway | 关缓冲/缓存 | 普通 REST |
| `/api/mcp` | gateway | 关缓冲/缓存 | 普通 REST |
| `= /api/skills/install/upload` | gateway | `client_max_body_size 101M`、`proxy_request_buffering off`、`proxy_read_timeout 600s` | `.skill` 压缩包上传 + LLM 安全扫描耗时长 |
| `/api/skills` | gateway | `proxy_read_timeout 600s` | 安装/编辑/回滚技能会调用 LLM 安全扫描 |
| `/api/agents` | gateway | 关缓冲/缓存 | Agent CRUD |
| `~ ^/api/threads/[^/]+/uploads` | gateway | `101M`、关请求/响应缓冲 | 线程文件上传，multipart 需要额外空间 |
| `~ ^/api/threads/[^/]+/runs/[^/]+/inputs$` | gateway | `101M`、`600s` | 队列输入可带附件，同上传上限 |
| `~ ^/api/projects/[^/]+/documents` | gateway | `101M`、`600s` | 项目文档 shelf 上传/下载 |
| `~ ^/api/threads/[^/]+/browser/stream` | gateway | `Upgrade`/`Connection upgrade`、`proxy_cache_bypass`、600s | Browser 实时画面是 WebSocket，需在通用 `/api/threads` 之前匹配 |
| `~ ^/api/threads/[^/]+/computer/stream` | gateway | 同上 | Computer Use 实时流也是 WebSocket |
| `~ ^/api/threads` | gateway | `proxy_read_timeout 600s` | `/compact`、`/suggestions`、`/runs/wait` 会等模型/整轮 run，默认 60s 会 504 |
| `/api/docs` | `gateway/docs` | `proxy_buffering off` | Swagger UI |
| `/api/redoc` | `gateway/redoc` | 同上 | ReDoc |
| `/openapi.json` | gateway | 同上 | OpenAPI schema |
| `/health` | gateway | 同上 | 健康检查 |
| `= /api/voice-input/transcribe` | gateway | `25M`、`150s` | 语音录音上传和转写需要较大 body 与稍长超时 |
| `/api/` | gateway | `proxy_pass_header Set-Cookie`、`600s` | 兜底所有其它 API，如 `/api/v1/auth/*`、feedback、token-usage；确保 Cookie 不被 nginx 吞掉 |
| `/` | frontend | `Upgrade`/`$connection_upgrade`、600s、关缓冲 | 其它请求全部给 Next.js；关闭响应缓冲防止大静态资源写系统 temp 失败/分块编码中断 |

### 4.9 `location /`：前端代理

```nginx
        location / {
            proxy_pass http://frontend;
            proxy_http_version 1.1;

            proxy_set_header Host $http_host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            proxy_set_header Upgrade $http_upgrade;
            proxy_set_header Connection $connection_upgrade;
            proxy_cache_bypass $http_upgrade;

            proxy_buffering off;
            proxy_request_buffering off;

            proxy_connect_timeout 600s;
            proxy_send_timeout 600s;
            proxy_read_timeout 600s;
        }
```

- 前端页面、`/_next/*` 静态资源、Next dev HMR 全部走这里；
- WebSocket/长连接用 `$connection_upgrade` 自适应；
- 关闭响应缓冲，避免 Nginx 把 Next.js 大 chunk 写系统 temp 目录失败，导致 `ERR_INCOMPLETE_CHUNKED_ENCODING`/`ChunkLoadError`；
- 长超时匹配 Next.js 开发服务器/SSE 场景。

---

## 5. 逐段解读 `docker/nginx/nginx.conf`（Docker / Compose 用）

`docker/nginx/nginx.conf` 与 `nginx.local.conf` 结构高度相似，但面向容器环境做了几处关键调整。

### 5.1 main + http 顶部

```nginx
events {
    worker_connections 1024;
}
pid /tmp/nginx.pid;
http {
    sendfile on;
    tcp_nopush on;
    tcp_nodelay on;
    keepalive_timeout 65;
    types_hash_max_size 2048;
```

- `pid /tmp/nginx.pid`：容器内 `/tmp` 可写，不依赖宿主机相对路径；
- 没有 main 级 `error_log`，因为在 `http` 里统一用 `/dev/stderr`；容器内默认错误日志可以写标准错误；
- 没有 `client_body_temp_path` 等自定义，因为容器内默认临时目录可写。

### 5.2 gzip 与容器日志

```nginx
    gzip on;
    ...
    access_log /dev/stdout;
    error_log /dev/stderr;
```

- 日志直接输出到容器 stdout/stderr，交给 Docker 日志驱动（`docker logs` / `make logs` 查看）；
- gzip 配置与本地一致，仍然不压 `text/event-stream`。

### 5.3 Docker DNS `resolver`

```nginx
    resolver 127.0.0.11 valid=10s ipv6=off;
```

- `127.0.0.11` 是 Docker 嵌入式 DNS；
- `valid=10s`：服务名解析结果缓存 10 秒，容器重启 IP 变化后最多 10s 自动生效；
- `ipv6=off`：禁用 AAAA 解析，避免某些 Docker 网络 IPv6 不可用导致连接失败；
- 配合下面的 `set $gateway_upstream gateway:8001;` 使用变量形式 `proxy_pass`，使 nginx 在请求时（而不是启动时）解析上游，避免启动时 gateway 未就绪/重启后 IP 陈旧。

### 5.4 `X-Forwarded-Proto` 保留

```nginx
    map $http_x_forwarded_proto $forwarded_proto {
        default    $scheme;
        "~*^https" https;
    }
```

- 如果 DeerFlow 的 nginx 前面还有一层 TLS 终止代理（Cloudflare/Traefik/Pangolin/Caddy 等），客户端到前一层是 https，到 nginx 是 http；`$scheme` 会是 http，Gateway 会误判原始协议，导致登录 Origin 校验 403、Cookie 缺少 `Secure`；
- 这个 map 让上游传来的 `X-Forwarded-Proto: https` 覆盖 `$scheme`；没有外层代理时回落到 `$scheme`，默认部署不受影响；
- 所有 `proxy_set_header X-Forwarded-Proto $forwarded_proto;` 使用这个变量。

### 5.5 连接升级与回环规范化

```nginx
    map $http_upgrade $connection_upgrade { ... }
    map $http_host $loopback_canonical_host { ... }
    map $request_method:$http_upgrade:$loopback_canonical_host $loopback_origin { ... }
```

与本地配置几乎相同（注释也相同），处理前端 HMR/WebSocket 升级和 `localhost` vs `127.0.0.1` 的 Cookie 分裂。

### 5.6 server 与上游

```nginx
    server {
        listen 2026 default_server;
        listen [::]:2026 default_server;
        server_name _;
        ...
        set $gateway_upstream gateway:8001;
        set $frontend_upstream frontend:3000;

        proxy_buffering off;
        proxy_cache off;
```

差异：

- `listen 2026 default_server;` 不写 IP，容器内监听所有网卡；宿主机侧由 Compose 的 `ports: "${BIND_HOST:-127.0.0.1}:${PORT:-2026}:2026"` 控制是否暴露；
- `listen [::]:2026 default_server;`：容器内监听 IPv6；Compose 启动命令会在无 IPv6 内核上删除这一行；
- `gateway` / `frontend` 是 Compose 服务名；`set $...` + `resolver` 动态解析；
- `proxy_buffering off; proxy_cache off;` 放在 `server` 级别，所有 location 继承，所以各个 location 不必重复写（本地配置在每个 location 里重复写）；
- 没有 `proxy_pass_header Set-Cookie`？Docker 配置的 `/api/` 没有显式写；Nginx 默认会透传 `Set-Cookie`（除非 `proxy_hide_header`），本地配置额外写是防御性/明确化。

### 5.7 locations 对比本地配置

Docker 配置中的 location 结构基本与本地一致：

- `/api/langgraph/`：同样 rewrite + 关缓冲 + SSE 头 + 600s；
- `/api/models`、`/api/memory`、`/api/mcp`、`/api/skills/install/upload`、`/api/skills`、`/api/agents`；
- `~ ^/api/threads/[^/]+/uploads`、`~ ^/api/threads/[^/]+/runs/[^/]+/inputs$`、`~ ^/api/projects/[^/]+/documents`；
- `~ ^/api/threads/[^/]+/browser/stream`、`~ ^/api/threads/[^/]+/computer/stream`，且在通用 `~ ^/api/threads` 之前；
- `~ ^/api/threads` 通用；
- `/docs`、`/redoc`、`/openapi.json`、`/health`；
- `= /api/voice-input/transcribe`；
- `/api/` 兜底；
- `/` 前端。

与本地配置的主要区别：

| 项 | `nginx.local.conf` | `nginx.conf`（Docker） |
| --- | --- | --- |
| 上游地址 | 固定 `127.0.0.1:8001/3000` | 变量 `gateway:8001` / `frontend:3000` + Docker DNS |
| 监听 | 仅回环 `127.0.0.1:2026` / `[::1]:2026` | 容器内所有地址 `2026` + `[::]:2026 default_server` |
| 日志 | `logs/nginx-error.log`、`logs/nginx-access.log` | `/dev/stderr`、`/dev/stdout` |
| 临时目录 | `temp/...` | 使用容器默认可写路径 |
| `X-Forwarded-Proto` | `$scheme` | `$forwarded_proto`（兼容外层 TLS 代理） |
| 缓冲关闭位置 | 每个 location 重复写 | `server` 级别统一设置 |
| 文档路径 | `/api/docs` → `gateway/docs` | `/docs` → `gateway` |
| PID | `logs/nginx.pid`（prefix 仓库根） | `/tmp/nginx.pid` |
| IPv6 监听 | 宿主机回环 `[::1]` | 容器 `[::]`，无 IPv6 内核时 Compose 启动脚本删掉 |

---

## 6. dev-multi 动态生成的 `nginx.conf` 解读

`render_nginx_conf()` 的输出可以理解为“最小化的轮询前端”：

```nginx
# Generated by scripts/dev_multi_instance.sh; regenerated on every `up`.
worker_processes 1;
pid "/.../state/run/nginx.pid";
error_log "/.../state/logs/nginx-error.log" warn;

events { worker_connections 1024; }

http {
    access_log "/.../state/logs/nginx-access.log";
    client_body_temp_path "/.../state/nginx/temp/client_body";
    proxy_temp_path "/.../state/nginx/temp/proxy";
    fastcgi_temp_path "/.../state/nginx/temp/fastcgi";
    uwsgi_temp_path "/.../state/nginx/temp/uwsgi";
    scgi_temp_path "/.../state/nginx/temp/scgi";

    upstream deerflow_gateways {
        server 127.0.0.1:8011;
        server 127.0.0.1:8012;
    }

    upstream deerflow_frontend {
        server 127.0.0.1:3000;
    }

    map $http_upgrade $connection_upgrade {
        default upgrade;
        ''      '';
    }

    server {
        listen 127.0.0.1:2027;
        server_name _;

        add_header X-DeerFlow-Upstream $upstream_addr always;

        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_cache off;
        proxy_request_buffering off;
        client_max_body_size 101M;
        proxy_connect_timeout 10s;
        proxy_send_timeout 600s;
        proxy_read_timeout 600s;

        location /api/langgraph/ {
            rewrite ^/api/langgraph/(.*) /api/$1 break;
            proxy_set_header Host $http_host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;
            proxy_set_header Connection '';
            proxy_pass http://deerflow_gateways;
        }

        location /api/ {
            ...
            proxy_pass http://deerflow_gateways;
        }

        location /health {
            ...
            proxy_pass http://deerflow_gateways;
        }

        location / {
            ...
            proxy_set_header Upgrade $http_upgrade;
            proxy_set_header Connection $connection_upgrade;
            proxy_pass http://deerflow_frontend;
        }
    }
}
```

- **`upstream deerflow_gateways`** 有两个 server，默认轮询，`/api/langgraph/`、`/api/`、`/health` 都走两个 Gateway，实现跨实例验证；
- **`X-DeerFlow-Upstream $upstream_addr always`**：`$upstream_addr` 是 nginx 实际上游地址（如 `127.0.0.1:8011`），`always` 让 4xx/5xx 响应也带该响应头；`make dev-multi-check` 用它断言请求在两个 Gateway 间均衡；
- **没有细粒度 location**：dev-multi 的意图是验证多实例行为（StreamBridge/Redis/租约），不是完整生产路径，所以只保留 `/api/langgraph/`、`/api/`、`/health`、`/`；
- **server 级默认值**：缓冲、超时、body size 统一写在 `server`，比本地配置简洁；
- **所有路径用绝对路径**：因为 `-p "$STATE_DIR/nginx"`，且 `run_dir`/`log_dir`/`temp_dir` 都在 state 目录；`_nginx_path` 用双引号转义并拒绝 `$`/控制字符，确保路径安全。

---

## 7. 本地/部署排查命令与常见问题

### 7.1 查看当前使用哪份配置

```bash
# 默认本地配置（Git Bash）
bash ./scripts/nginx-local-conf.sh
# 设置 BIND_HOST 后
BIND_HOST=0.0.0.0 bash ./scripts/nginx-local-conf.sh
```

### 7.2 检查配置语法与完整生效配置

```bash
# 本地配置（以仓库为 prefix）
nginx -t -c docker/nginx/nginx.local.conf -p "$(pwd)"
nginx -T -c docker/nginx/nginx.local.conf -p "$(pwd)" | less

# 如果 BIND_HOST 生成了 temp 配置
nginx -t -c temp/nginx.local.conf -p "$(pwd)"
```

- `-t` 只检查语法/路径；
- `-T` 打印合并后完整配置并检查，用来确认实际 listen/upstream/路径解析结果。

### 7.3 重载/停止/查看进程

```bash
# 本地重载（配置文件语法通过后）
nginx -c docker/nginx/nginx.local.conf -p "$(pwd)" -s reload

# 优雅停止
nginx -c docker/nginx/nginx.local.conf -p "$(pwd)" -s quit

# 看进程和参数（确认 -c/-p 是否正确）
ps aux | grep nginx

# 查看日志
Get-Content logs/nginx.log -Tail 50
Get-Content logs/nginx-error.log -Tail 50
Get-Content logs/nginx-access.log -Tail 50
```

### 7.4 常见问题对照

| 现象 | 可能原因 | 排查点 |
| --- | --- | --- |
| `nginx: [emerg] open() ... failed (13: Permission denied)` | nginx 用了默认系统日志/临时目录，未用仓库 prefix 或非 root 用户 | 确认脚本使用 `-p "$REPO_ROOT"`；检查 `logs/`、`temp/*` 目录存在且可写 |
| `502 Bad Gateway` | Gateway/Frontend 未启动或端口不对 | 检查 `logs/gateway.log`/`logs/frontend.log`；`curl http://127.0.0.1:8001/health`、`curl http://127.0.0.1:3000` |
| `504 Gateway Timeout` | 代理 `proxy_read_timeout` 不够，或后端卡住 | `/runs/wait`、`/compact`、上传安全扫描等是否用了 600s；看 `logs/nginx-error.log` |
| `413 Request Entity Too Large` | 上传路径没有匹配到 101M 的 location，落到默认 1m 的 `/api/` | 检查 URL 是否匹配 uploads/inputs/project documents/skills 的正则/精确 location |
| SSE 聊天不流式、一次性出现 | 某层代理开启了 buffering | 检查 `proxy_buffering off`、`X-Accel-Buffering no`；确认访问的是 nginx 2026 而不是直连 8001 的其它代理 |
| WebSocket 连不上、浏览器/computer 流断开 | WebSocket location 被通用 `/api/threads` 抢先匹配 | 确认 `browser/stream`、`computer/stream` 的 `location ~` 写在 `location ~ ^/api/threads` 之前 |
| 登录后 403 `Cross-site auth request denied`/Cookie 无 Secure | 外层 TLS 代理的 `X-Forwarded-Proto` 没透传 | Docker 配置的 `$forwarded_proto` map 是否生效；外层代理是否正确发送 `X-Forwarded-Proto: https` |
| 同一台机器 `localhost` 登录后 `127.0.0.1` 又未登录 | Cookie 按 host 隔离，回环规范化未生效 | 检查 `$loopback_canonical_host` / `$loopback_origin` map 与 301 逻辑 |
| `make dev` 启动失败说 2026 端口占用 | 旧 nginx 残留或其它进程占用 | `make stop`；`ps` 查 nginx；查看 `logs/nginx.pid` |

---

## 8. 自测题（附简答）

1. **`make dev` 默认读取哪个 nginx 配置文件？**  
   `scripts/serve.sh` 调 `scripts/nginx-local-conf.sh`，默认 `BIND_HOST=127.0.0.1`，返回 `docker/nginx/nginx.local.conf`。
2. **设置 `BIND_HOST=0.0.0.0` 后发生了什么？**  
   `nginx-local-conf.sh` 校验地址，生成 `temp/nginx.local.conf`，把 listen 替换为 `listen 2026;` + `listen [::]:2026;`，删除原 `[::1]` 行，并返回临时路径；Gateway/Frontend 仍监听回环，由 nginx 对外。
3. **为什么本地 `nginx.local.conf` 把 `error_log` 写在 `events` 之前？**  
   避免 nginx 启动早期用编译默认路径写错误日志，非 root 用户权限失败。
4. **`/api/langgraph/` 的 rewrite 做了什么？**  
   `^/api/langgraph/(.*)` → `/api/$1`，让 LangGraph SDK 的 `/api/langgraph` 前缀在 Gateway 侧变成 `/api`，无需单独 LangGraph Server。
5. **为什么 `/api/langgraph/` 要关闭 `proxy_buffering` 并设置 `X-Accel-Buffering no`？**  
   这是 SSE 长连接，缓冲会延迟 token 帧，必须无缓冲直通。
6. **为什么 `browser/stream`、`computer/stream` 的 location 必须在 `~ ^/api/threads` 前面？**  
   Nginx 正则 location 按配置顺序第一个匹配生效；通用 threads 正则不转发 `Upgrade`/`Connection`，会破坏 WebSocket 升级。
7. **Docker 的 `nginx.conf` 与本地 `nginx.local.conf` 的 upstream 有何不同？**  
   Docker 用 `set $gateway_upstream gateway:8001` + `resolver 127.0.0.11` 动态解析 Compose 服务名，避免容器重启后 IP 变化；本地用固定 `127.0.0.1:8001` 的 upstream。
8. **Docker Compose 启动 nginx 时为什么先 `cp` 模板并 `sed`？**  
   挂载的是 `/etc/nginx/nginx.conf.template`，需要复制到实际配置路径；无 IPv6 内核时删除 `listen [::]:2026` 防止 nginx 启动即退出；最后 `exec nginx -g 'daemon off;'` 让 nginx 作为 PID 1 接收信号。
9. **`-p`（prefix）为什么重要？**  
   配置里的 `logs/nginx-error.log`、`pid logs/nginx.pid`、`temp/...` 是相对路径，`-p "$REPO_ROOT"` 让它们落在仓库目录；不加 `-p` 会相对 nginx 编译默认路径，容易权限错误或找不到 pid。
10. **dev-multi 的 `X-DeerFlow-Upstream` 有什么用？**  
    `add_header X-DeerFlow-Upstream $upstream_addr always;` 让调用方/检查脚本看到实际命中的 Gateway 地址，用于验证 round-robin 负载均衡。
11. **`$loopback_origin` 的 map 为什么只对 GET/HEAD 生效？**  
    301 重定向 POST 会导致浏览器丢失请求体；WebSocket 握手（带 Upgrade）也不能被 301，所以只规范化安全的 GET/HEAD。
12. **`proxy_set_header Host $http_host` 和 `X-Forwarded-Proto` 为什么重要？**  
    后端需要原始 Host 和协议判断站点 URL、Cookie 的 Secure、CSRF Origin 校验；漏掉可能导致登录/Cookie/重定向异常。
