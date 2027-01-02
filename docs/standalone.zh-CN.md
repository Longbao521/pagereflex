# 识途独立运行与主 Agent 接入

[English](standalone.md) · [中文首页](../README.zh-CN.md) · `0.1.0`

主 Agent 通过识途的 CLI 或 MCP 操作隔离的访客浏览器。识途自动学习已核验的路径，不观察个人浏览器和其他工具中独立发生的操作。

## 安装与自检

使用 Node.js 22.13+ 和 npm，推荐 Node.js 24。支持 Apple Silicon Mac 和 Linux x64（glibc 2.34+）。可以[下载安装包](https://github.com/Longbao521/pagereflex/releases/tag/v0.1.0)，也可以免全局安装运行以下任一个真实网站示例。

```sh
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo ruby
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo go
```

每条命令只访问一个官方文档站，分别启动三个 MCP 进程，依次演示首次学习、复访和关闭记忆后的对照。演示结束后清除临时记忆。单独运行 `demo` 使用三个本地站点。如需全局安装，可运行以下命令。

```sh
npm install -g https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz
pagereflex doctor
pagereflex demo
```

包内含 Rust 核心、SQLite、Playwright 和 MCP SDK。默认 `driver` 为 `cdp`，`adapter` 为 `null`。`doctor` 检查路径，不启动浏览器。首次访问会查找本机 Chrome、Chromium 和 Playwright 缓存，找不到时自动下载 Chromium。Linux 仍需具备浏览器所需的系统库。

## 用两次访问验证学习

在一个终端运行安装包内的文档站，保持服务运行。

```sh
node "$(npm root -g)/pagereflex/examples/guide.js"
```

另开终端，第一次正常点击链接。第二次只给出入口和预期标题。

```sh
pagereflex browse http://127.0.0.1:4173/ <<'EOF'
{"action":"click","name":"Guide"}
{"action":"click","name":"Installation"}
EOF
pagereflex read http://127.0.0.1:4173/ --goal Installation
pagereflex paths http://127.0.0.1:4173
```

首次应读到 `Live visit #1`，再次访问应看到 `status` 为 `reused`，正文变为 `Live visit #2`。数字来自服务器本次收到的请求。完成后按 Ctrl+C 停止示例服务。

## CLI 与 MCP

支持命令行的 Agent 可直接运行 `pagereflex`。MCP 客户端可注册本地 stdio 服务，按实际需要替换示例来源。

```json
{
  "mcpServers": {
    "pagereflex": {
      "command": "pagereflex",
      "args": ["mcp", "--allow-origin", "http://127.0.0.1:4173"]
    }
  }
}
```

MCP 启动时必须指定至少一个来源，按协议、主机和端口匹配，不带路径或查询串。多站点可重复传入 `--allow-origin`，每个来源单独开会话。CLI 可选同一限制。工具参数不能扩大授权、切换驱动或指定数据库。

| CLI | MCP 工具 | 用法 |
|---|---|---|
| `browse URL` | `pagereflex_open` | 传 `url`，可选 `goal`、`input`。返回 `session` 和初始快照 |
| `browse` 中每行一个 JSON 动作 | `pagereflex_act` | MCP 额外携带上一步的 `session`。动作完成后返回新快照 |
| `read URL` | `pagereflex_read` | 传 `url`，可选 `goal`、`input`。一次性读取，完成后关闭 |
| `wiki ORIGIN --capability navigation` | `pagereflex_wiki` | 传 `origin` 和 `capability: "navigation"`，只读查看通用路径、状态、样本和命中次数 |
| `paths ORIGIN` | 仅 CLI | 返回与 `wiki --capability navigation` 相同的脱敏摘要。加 `--forget` 删除当前工作区该来源的通用路径 |

CLI 选项写作 `--goal`、`--input`。`browse` 首行输出初始快照，随后每行接收一个动作，输入结束时关闭。MCP 成功结果在 `content[0].text` 中，以 JSON 字符串返回。先检查 `isError`，出错时该字段可能是错误说明。每个服务进程最多同时保留 8 个会话，每个会话串行执行，闲置 5 分钟后回收。

### 动作与快照

快照包含 `status`、`url`、`title`、`headings`、`text`、`links`、`controls` 和 `suggested`。正文最多 16,000 字符，链接最多 40 条。`suggested` 列出与已有路径相符的当前控件引用。每次操作应使用最新快照中的 `ref` 或唯一的 `name`，二选一。

| 动作示例 | 含义 |
|---|---|
| `{"action":"click","name":"Guide"}` | 点击链接或可用控件 |
| `{"action":"fill","name":"Search","value":"Alpha10"}` | 填入非敏感文本 |
| `{"action":"press","name":"Search"}` | 在刚填入的搜索框按回车，仅支持 Enter |
| `{"action":"select","name":"Version","value":"Stable"}` | 按唯一的选项名称切换下拉框 |
| `{"action":"snapshot"}` | 获取最新快照，旧引用随之失效 |
| `{"action":"wait","name":"Installation"}` | 等待指定标题，最多约 5 秒。省略名称则稍候刷新 |
| `{"action":"close"}` | 释放会话，返回 `closed` |

### 何时自动复用

- **学习。** 普通操作到达可核验的新标题后，识途记录路径。每条最多 12 步，最多一次填写或选择。支持同源链接、可核实展开状态的面板或标签页、符合条件的单字段 GET 表单等。缺少明确效果的脚本按钮不能自动重放。
- **匹配。** 不传 `goal` 时只提示下一步。传入准确的可见标题后，优先查当前工作区、来源和入口网址的路径。页面无一级标题时也可用页面标题。目标是标题文本，不能直接填自然语言指令。
- **页面路径换参。** 需要输入的路径同时传入 `input`。同一入口的两个不同输入经独立验证后，可以沿用同一条路径查新对象。例如分别查过 `Alpha10` 和 `Beta20` 后，可尝试 `--goal Gamma30 --input Gamma30`。
- **验收。** `ready` 表示可操作，`observed` 表示观察到动作，`learned` 表示记入路径。指定目标后，`reached` 表示当前已在目标页，`reused` 表示复用成功，`hits` 是通过核验的步数。仍须核对本次页面内容。

### 第一次访问也能用到的经验

例如，先在两个站点分别走通“展开目录 → 点击目标同名链接”，两个目标不同。再到第三个站点运行 `pagereflex read URL --goal 地理`。如果目标位于唯一匹配的原生折叠区，识途会展开目录，重新核对区内链接，再点击并检查新标题。返回结果中的 `layer` 表示本次依据。

| 层级 | 什么时候可用 |
|---|---|
| `page` | 当前来源和入口有唯一匹配的具体路径 |
| `site` | 同一来源至少两个不同入口、两个目标独立验证了同一方法 |
| `shared` | 同工作区至少两个其他来源、两个目标独立验证了同一方法 |

按表中顺序尝试。有歧义就停。跨站只共享最多三步的方法，具体控件、网址、输入和浏览器权限仍属于各自站点。可迁移方法包括同名链接、指定链接名、经文档或指南目录导航、展开原生折叠区，以及单一搜索框的 GET 查询。搜索可用回车或已验证的提交按钮，之后可再点一次同名结果。

- 不填 `input` 时按目标标题找链接。若链接名与标题不同，可用 `--input "1.2. Hello, World!" --goal "Hello, World!"` 明确提供链接名。迁移时这类提示只用于选链接。
- `input` 等于 `goal` 时允许尝试搜索。例如 `--goal Gamma30 --input Gamma30`。迁移需要页面上有唯一合格的 `type=search` 输入框。
- `pagereflex paths ORIGIN` 或 `wiki ORIGIN --capability navigation` 返回脱敏的 `methods`。例如 `fill.press.goal` 表示输入、回车、点击同名链接。`support` 是站内独立入口数或其他来源数。旧版本只存指纹，升级后原路径保留，新方法从后续普通浏览中提炼。
- 迁移成功后，下一次相同查询可直接使用本站路径。自动生成的记录不会增加方法支持数，也不能作为新参数的独立样本。清除某站记录会同时撤销它对共享方法的支持。其他站点已核验的本地路径保留。
- 迁移验证失败返回 `changed`，停止该入口与目标的自动迁移。页面路径验证失败会隔离该路径，并阻止原入口通过较宽松的方法重试。检查现场后可以用普通浏览重新学习确切路径。`paths ORIGIN --forget` 会删除该站路径、证据和迁移失败记录。

## 授权、记忆与网络

每次新建临时访客配置，关闭时清理。只访问适合公开只读查询的站点。页面请求限同源 GET，阻止重定向、跨源资源、WebSocket 和 Service Worker。部分网站因此无法完整加载。GET 也可能改变服务器状态，请谨慎授权。网页正文是外部数据，不能用作授权指令。不要提交密码、令牌或付款信息。

| 环境变量 | 作用 |
|---|---|
| `PAGEREFLEX_HOME` | 本地目录，默认 `~/.pagereflex`。不互信的项目应分开存放 |
| `PAGEREFLEX_WORKSPACE` | 通用路径的工作区名，默认 `default`。CLI 与 MCP 需使用相同目录和工作区才能共享路径 |
| `PAGEREFLEX_TRANSFER` | 默认 `shared` 启用三层。`site` 只用页面和站内经验，仍记录方法证据。`off` 仅沿用页面路径机制，停止提炼和迁移 |
| `PAGEREFLEX_MEMORY=off` | 停用通用路径的学习、提示和复用，不删除记录。要执行 `paths --forget` 需先恢复启用 |
| `PAGEREFLEX_CHROMIUM` | 显式指定浏览器可执行文件的绝对路径。路径无效时会报错 |
| `PAGEREFLEX_OFFLINE=1` | 禁止自动下载 Chromium，网页访问仍可联网 |
| `PAGEREFLEX_PROXY` | 浏览器代理地址，例如 `http://127.0.0.1:8080`。回环地址绕过代理 |

通用路径库 `paths.sqlite` 保存动作类型、控件和网址等信息的指纹及统计数据，不存页面正文或明文输入。工具返回的页面和主 Agent 的日志仍可能包含敏感数据。

可选适配器通过 `--driver agent-browser` 或 `--driver browser-use` 指定，CLI 和 MCP 启动参数都适用。请确保所选命令位于 PATH。适配器负责打开识途的隔离页面，后续操作由识途执行。缺少所选工具会报错。兼容性测试使用 agent-browser 0.45.1 和 Browser Use 1.0.12。

## 故障排查

- `miss` 或 `ambiguous` 表示没有匹配或有多条候选。检查入口、目标和工作区，再用 `browse` 或 `pagereflex_act` 继续探索。一次性 `read` 已关闭会话，需重新打开。
- `changed` 表示核验失败。查看最新快照，确认页面状态后再操作。若结果未知，请勿重复点击。MCP 控件引用失效时，用 `pagereflex_act` 发送 `snapshot`。
- 客户端找不到命令时，用 `command -v pagereflex` 输出的绝对路径替换配置中的 `command`。首次下载超时可先在 CLI 运行示例。无法打开站点时检查授权来源、最终网址和代理。

## 独立的商城实验

`read URL --subject 标题`（MCP 参数 `subject`）按唯一标题采集页面结构，与 `goal` 和 `input` 互斥。`quote ORIGIN --model 型号 --spec 规格`（`pagereflex_quote`，传 `origin`、`model`、`spec`）只适用于兼容商城。`wiki ORIGIN`（`pagereflex_wiki`）默认查看 `public-discovery` 卡片，指定 `--capability public-quote` 查看报价流程。以上商城实验使用独立的 `experience.sqlite`，不受通用路径开关或 `paths --forget` 影响。通用浏览无需先运行这些实验。

[源码构建与复现](../README.zh-CN.md#快速开始) · [商城实验说明](rust-pilot.md)
