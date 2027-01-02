# PageReflex · 识途

[English](README.md) · **简体中文** · [免安装看实测](https://longbao521.github.io/pagereflex/zh/) · [MCP 接入](#接入主-agent) · [四组对比](#复访对比)

**让浏览器 Agent 记住怎么走，每次都打开网页读新内容。** 识途通过 CLI 或 MCP 在本机记录核验过的浏览步骤。

## 快速开始

用一条命令访问 Ruby 官网，无需全局安装或模型密钥。

```sh
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo ruby
```

第一次从 Ruby 首页点进 Docs，再打开 [To Ruby From Python](https://www.ruby-lang.org/en/documentation/ruby-from-other-languages/to-ruby-from-python/)。复访时，**一次 MCP 工具调用**就能走完这两步、核对目的地并重新读取网页。

| 真实网站 | 首次学习 | 开启记忆复访 | 关闭记忆对照 |
|---|---:|---:|---:|
| Ruby · Docs → To Ruby From Python | 3 次 | **1 次** | 3 次 |
| Go · Writing Web Applications | 2 次 | **1 次** | 2 次 |

三轮都用同一入口和准确标题，分别启动新的 MCP 进程和浏览器。没有匹配路径时，演示按预设的链接名点击。每轮都会核对最终网址和标题，结束后清除临时记忆。表中统计 MCP 工具调用次数。[查看逐步记录](docs/results/mcp-revisit.json)

Node.js 22.13+（推荐 24）和 npm · Apple Silicon Mac 或 Linux x64（glibc 2.34+）· [下载安装包](https://github.com/Longbao521/pagereflex/releases/tag/v0.1.0) · Apache-2.0

<details>
<summary>试用 Go 官网、运行本地演示或安装 CLI</summary>

```sh
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo go
npx --yes https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz demo
```

不带站点名的 `demo` 会启动三个本地文档站。可以看到复访时出现 `Live visit #2`，首次访问第三个站点出现 `layer: shared`。公网不通或站点改版时也可以用这个模式。所有演示优先使用已安装的 Chrome 或 Chromium，缺少时首次会下载 Chromium。

```sh
npm install -g https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz
pagereflex doctor
pagereflex demo ruby
```

在源码目录执行 `npm ci --ignore-scripts` 和 `npm run demo` 可直接运行本地演示。从源码运行真实网站演示或 MCP 需要先构建 Rust 核心。

</details>

**与 Browser Use 和 agent-browser 的对比。** 此前的六站实验中，两组基线每题都请求规划。同一个 agent-browser 接入识途后，18 次复访的规划调用从 18 次降至 3 次，两组都答对 18/18。[实验条件与 96 条记录](docs/results/revisit/README.md) · [为什么有三次没能复用](https://longbao521.github.io/pagereflex/zh/#mdn)

[![六站对比、本机演示与独立的 Ruby 跨站实验](docs/assets/pagereflex.zh-CN.gif)](https://longbao521.github.io/pagereflex/zh/)

## 复访对比

查完 Python 3.12.4 的发布日期，再查 3.12.5，还要让模型重新选链接和字段吗？我们在诺贝尔奖、Python、PEP、SQLite、Django 和 MDN 各查 4 次。四组都答对 **24/24**。下表只统计每站换输入后的 3 次复访。

| 18 道复访题 | 答对 | Codex 规划调用 | 平均 Token / 题 | 平均秒 / 题 |
|---|---:|---:|---:|---:|
| Browser Use CLI | 18/18 | 18 | 5,738 | 7.66 |
| agent-browser | 18/18 | 18 | 5,738 | 9.07 |
| **agent-browser + 识途** | **18/18** | **3** | **943** | **3.36** |
| 识途直连 Chromium（单独补测） | 18/18 | 3 | 943 | 3.60 |

同一个 agent-browser 接入识途后，复访总 Token 少 **83.6%**，计入六次首访后少 **62.8%**。三个需要重新规划的例子都在 MDN，状态码和链接文字同时改变，原查法不再匹配。

这组 Python Walk 实验使用相同的目录和字段读取脚本。基线每题调用 Codex，没有启用工具专用的回放脚本。识途先匹配历史步骤，未命中才请求规划。直连组另批运行。Token 含缓存输入。结果限于这些任务和规划方式，不能推算通用产品排名、费用或当前 CLI 的普遍提速幅度。

[详细协议及首次查询数据](docs/results/revisit/README.md) · [逐题 CSV](docs/results/revisit/trials.csv) · [离线复算](docs/results/revisit/score.py)

## 陌生网站挑战

**你想让 Agent 试哪个公开文档站？** [提交入口和准确的目标标题](https://github.com/Longbao521/pagereflex/issues/new?template=public-site.yml)，请勿包含登录信息、私人网址或密钥。如果这个项目对你有用，欢迎点个 Star。

在另一组独立的[跨站实验](docs/results/transfer-2026-12-28.md)中，识途从两个本机站点学习后，在 11 个公开网站的 12 道指定标题导航题上完成 9 道，单步规则完成 8 道。新增的一道是第一次访问 Ruby 官网，先进入 Docs，再找到 To Ruby From Python。

## 与其他工具的区别

| 你想做什么 | 可以从这里开始 |
|---|---|
| 生成能编辑、纳入版本管理的测试 | [Playwright Codegen](https://playwright.dev/docs/codegen) 根据浏览器操作生成测试代码，帮助选择定位方式。 |
| 让已有 Agent 逐步操作浏览器 | [agent-browser](https://agent-browser.dev/quick-start) 提供页面快照、控件引用、点击、填表和截图等命令。 |
| 把整项浏览任务交给模型 | [Browser Use Agent](https://docs.browser-use.com/open-source/agent) 规划并执行步骤，[Browser Use Cloud](https://docs.browser-use.com/cloud/agent/workspaces) 还支持把脚本保存在工作区，供后续任务再次运行。 |
| 让已有 Agent 在下次访问时用上这次的经验 | **识途** 让主 Agent 继续负责规划，把正常浏览时走通的路径保存在本地，再次使用时逐步核对当前页面。 |

默认驱动直接控制 Chromium。已有外部 CLI 时，可以用 `--driver agent-browser` 或 `--driver browser-use` 让它在识途的隔离浏览器中打开页面。后续核验和记忆由识途处理。

<details>
<summary>从源码构建并安装</summary>

准备好稳定版 Rust、Node.js 和 npm，在仓库根目录运行以下命令。

```sh
cargo build --release --locked
npm ci --ignore-scripts
archive=$(npm pack --silent)
npm install -g "./$archive"
pagereflex doctor
```

</details>

## 手动体验

### 用一个文档站看识途如何学习

安装包里自带一个[小型文档站](examples/guide.js)。在终端启动它。

```sh
node "$(npm root -g)/pagereflex/examples/guide.js"
```

**第一次访问。** 换一个终端，依次点击两个链接。`browse` 返回页面快照，每行接受一条 JSON 动作。输入结束时会话自动关闭。

```sh
pagereflex browse http://127.0.0.1:4173/ <<'EOF'
{"action":"click","name":"Guide"}
{"action":"click","name":"Installation"}
EOF
```

**第二次访问。** 保持示例服务运行，从相同网址重新出发。这次只告诉识途要找的页面标题。

```sh
pagereflex read http://127.0.0.1:4173/ --goal Installation
```

第一次到达安装页时会看到 **`Live visit #1`**，第二次是 **`Live visit #2`**。每次请求安装页，服务器才会把数字加一。第二次结果还会显示 `"status":"reused"`，说明识途在新进程里复用了路径。

**如果这次要找另一份文档呢？** [另一个可运行示例](tests/standalone/journey.test.js)在文档索引站点分别搜索 `Alpha10`、`Beta20`。两次都验证了相同的查找方式后，新会话可以把 `goal` 和 `input` 都设成 `Gamma30`。识途会查找新文档，再核对它的标题。

**第一次访问新站呢？** 在两个来源分别展开目录，点击不同的同名目标并核验标题后，识途会自动提炼出“展开目录 → 点击目标链接”。在新站给出目标标题，识途会核对该站的目录和链接。首次迁移成功返回 `"layer":"shared"`，再次从同一入口查询可返回 `"layer":"page"`。[三层经验与开关](docs/standalone.zh-CN.md#第一次访问也能用到的经验) · [跨站消融实验](docs/results/transfer-2026-12-28.md)

### 接入主 Agent

支持 `mcpServers` 的客户端可直接注册下面的 stdio 服务。示例只授权 `https://go.dev`。每多授权一个网站，就增加一组 `--allow-origin` 和来源地址。

```json
{
  "mcpServers": {
    "pagereflex": {
      "command": "npx",
      "args": [
        "--yes",
        "https://github.com/Longbao521/pagereflex/releases/download/v0.1.0/pagereflex.tgz",
        "mcp",
        "--allow-origin",
        "https://go.dev"
      ]
    }
  }
}
```

可让 Agent 从 `https://go.dev/doc/` 查找标题为 `Writing Web Applications` 的页面。第一次未命中时点击同名链接，在新会话重复请求并查看 `reused`。这份记忆与演示相互隔离。

- **探索。** `pagereflex_open` 返回会话、页面正文与控件。`pagereflex_act` 使用同一会话点击、填写、选择、按回车、查看页面或关闭会话。
- **再访。** 从相同入口打开，传入已知标题作为 `goal`。不传目标时，主 Agent 可以参考下一步提示，自行决定去哪。
- **核实。** 某一步无法核验时，先查看当前页面再决定怎么继续。抵达预期标题只能确认找到了目标页，正文是否可信仍由主 Agent 判断。

[安装与工具说明](docs/standalone.zh-CN.md) · [运行时代码](runtime/)

## 能力边界与隐私

- **能看到什么。** 识途只学习经它执行的动作。它不会监听个人浏览器或其他工具里独立发生的操作。
- **能复用什么。** 具体路径限定在当前工作区、来源和起始网址，最多 12 步、一次输入。找不到匹配路径时，识途可先用站内方法，再尝试从其他站学到的[通用方法](runtime/transfer.js)，最多 3 步。每一步都要重新匹配现场控件。`PAGEREFLEX_TRANSFER=site` 禁用跨站使用，`off` 只保留页面路径。`quote` 和商品相关的 `wiki` 实验有各自的页面要求。
- **什么时候会停。** 适合通过同源 GET 请求读取的公开访客页面。依赖登录、跨域资源或写入的网站可能无法完成操作。请勿在网址和输入中提供密钥等敏感信息。记住操作不会授予交易权限。
- **经验存在哪。** 默认保存在本机 `~/.pagereflex`。路径库记录动作类型，以及控件、网址和输入值的指纹。不同项目可以用 `PAGEREFLEX_HOME` 指定各自的目录。设置 `PAGEREFLEX_MEMORY=off` 可关闭通用路径的学习与复用。

用 `pagereflex paths http://127.0.0.1:4173` 查看示例站点的脱敏路径。追加 `--forget` 可删除这些路径。

## 实验结果

**公开文档实测。** 用同一个 CLI 从 [Python 文档](https://docs.python.org/3/) 进入 Tutorial，从 [SQLite 文档](https://www.sqlite.org/docs.html) 进入 Getting Started。新进程只提供入口和目标，两个站点都重新到达首次访问的页面。两条路径共用同一套控件识别和验证代码。这个检查只验证两条路径，不衡量提速或全站覆盖率。

[CLI 测试](tests/standalone/guide.test.js)核对两次访问文档站的实际请求。[MCP 测试](tests/standalone/journey.test.js)检查更换搜索词后的复用，也检查识途是否拒绝填写密码、提交 POST 表单和跳转到其他来源。

**独立的商城评测。** 一组[受控 Codex 实验](docs/results/fast-replay-2026-12-27.md)连续查了十款不同商品，每次都换一个浏览器会话。两组都答对了十次。把第一次学习也算进去，无记忆组共调用模型 **10 次，耗时 71.6 秒**。复用组只在首次调用模型，共 **1 次，耗时 22.4 秒**。

这组数据来自单独的 Python 评测程序和模拟商城。它无法预测通用浏览工具在真实网站的速度，也没有与其他项目直接比较。同一轮评测中，跨站发现的独立收益尚未证实。

[评测协议](benchmarks/README.md) · [首轮 360 条结果](docs/results/codex-360-2026-12-27.md) · [改版与异常](docs/results/drift-2026-12-27.md) · [复现步骤](docs/codex-suite.md)

## 我们想做到什么

我们希望 Agent 能自己发现并组合在不同访问中学到的方法。比如先从项目官网找到最新稳定版，去文档站核实兼容范围，再查问题追踪系统里尚未修复的回归问题。每条结论都应带有本次核实的依据和可供用户检查的来源。

[设计原则](docs/principles.md) · [站点经验](docs/knowledge.md) · [跨站发现](docs/source-discovery.md) · [代码地图](docs/file-tree.md) · [路线图](docs/mvp.md)

## 参与贡献

从源码构建后运行 `npm test`。Python 评测见[基准测试指南](benchmarks/README.md)。反馈问题时，请提供最小可复现页面、预期结果和绝不能发生的动作。分享前请移除凭据、私密页面和浏览器配置。

[Apache License 2.0](LICENSE)
