# PageReflex · 识途

**A self-learning browser runtime for AI agents.** Learn from ordinary browsing, reuse verified actions, and help the host agent discover which sites can work together.

面向 AI Agent 的开源自学习浏览器运行时。一次成功的网页操作，应能在新任务中被自动发现、复用和验证。

> **Working prototype · 可运行原型**　两个本地模拟商城已经支持从一次查询中自动保留 AX 操作路径、换商品复用、控件更名后重新定位，以及规格不一致时停止比价。Rust 运行时通过参考宿主接入 agent-browser 和本地 Qwen，能将已核验的方法写入 SQLite、跨进程复用，并在一批访问结束后自动提炼候选规则与带来源的 Wiki 卡片。新增的只读实验可以从可见结构识别评价、参数与报价，交给主 Agent 选择来源。当前只处理合成只读任务，未接入登录、交易或任意站点。

[浏览全部文件和职责](docs/file-tree.md) · [查看四层经验](docs/knowledge.md) · [用结构化需求推荐来源](docs/coverage.md)

**谁整理 Wiki？** 参考宿主在一批访问正常结束后，按核验通过的范围触发 `memory dream`。Rust 读取本地证据，按规则整理并发布带版本的卡片。这个过程不调用主 Agent，也不需要重新打开网页。

## Codex 主 Agent 评测

[动作回执与改版修复](docs/results/drift-2026-12-27.md) · [只读复用定向实测](docs/results/fast-replay-2026-12-27.md) · [首轮 360 条实测](docs/results/codex-360-2026-12-27.md) · [完整运行说明](docs/codex-suite.md)

受控执行器覆盖 24 个合成模板、5 个种子、A/B/C 三组和完整上下文对照。Codex 选站、选操作，宿主在隔离 Chromium 中执行并核验页面事件。模拟登录和审批只用于评测，原型没有接入真实交易。

```sh
python3 -m benchmarks.suite.run --out reports/matrix --workers 6
python3 -m benchmarks.suite_report reports/matrix
python3 -m benchmarks.score report reports/matrix/results.jsonl --learning reports/matrix/learning.jsonl
```

需预先安装 Playwright、Chromium 和已登录的 Codex CLI。运行会使用 Codex 额度。中断后用同一条收集命令恢复。仅检查评分协议可运行 `python3 -m benchmarks.score check`。

## Try it / 先看它如何学会一次查询

在仓库根目录用 Python 3.10+ 运行。下面三步可单独检查商城、网页变化和判分器，不需要模型或 Rust。

```sh
python3 -m pip install playwright
python3 -m playwright install chromium
python3 -m benchmarks.shops demo
```

先查晴川 R1，再换成 R2。旧商品仍排在前面，增强版的 2399 元也会在切换规格时短暂保留。系统必须重新读出标准版的 2199 元。接着换到 R3，对比修复前后的经验。最后检查另一家店的低价是否属于同一容量。

用 `python3 -m benchmarks.shops ablate` 跑开关复用策略的配对实验。详见[复现步骤和判读方法](benchmarks/shops/README.md)。这些诊断与 360 条正式评测分开记账。

### 运行 Rust 与真实模型对照

在 Linux x86_64 上安装稳定版 Rust、Node.js 24 和上面的浏览器依赖。以下脚本会下载并校验约 492 MiB 的模型和推理程序。在本机运行，免 API 密钥。

```sh
cargo build --release --locked
npm install -g agent-browser@0.45.1
bash benchmarks/shops/with_qwen.sh python3 -m benchmarks.shops.experiment --seeds 101
```

去掉 `--seeds 101` 可跑五个种子，比较每次问模型、复用已经验证的操作、仅根据当前页面结构选择三种方式。另加 `--disclosures` 则单独检查“查看配送”和“选择规格”交换位置时，自动复用能否选对入口。查看[运行时说明、实验限制与复现命令](docs/rust-pilot.md)和[自动检查](https://github.com/Longbao521/pagereflex/actions/workflows/runtime.yml)。

[Codex 主 Agent 与 GPT-6.2 Sol 诊断结果](docs/results/sol-2026-12-27.md)包含选站、双按钮、路径复用和 Dreaming 对照。[使用 OpenAI API 复现](docs/rust-pilot.md#使用-gpt-62-sol)需自行配置密钥。

### 跨进程学习与离线 Dreaming

安装上面的 Rust 与浏览器依赖后，在同一工作目录分两次运行。无需模型。两次使用同一个本地文件与端口。

```sh
python3 -m benchmarks.shops.recall learn --db reports/experience.sqlite
python3 -m benchmarks.shops.recall reuse --db reports/experience.sqlite
```

第一次从两家商城积累可核验的报价路径。第二次重启宿主，给它两款新商品。观察 `known exact` 和 `new dream`，以及两家店在能力目录中的候选关系。示例显式开启泛化。一般持久化查询默认使用原文精确匹配，离线整理出的规则须单独启用。参见[实验结果、管理命令与使用边界](docs/dreaming.md)。

### 查一条经验是怎么来的

先查第 2 页的商品，换一个型号后，目标出现在第 3 页。系统自动留下两次操作记录和流程笔记，将站点经验整理成六张互相关联的卡片。主 Agent 可以按需只收一条分页提示，再沿指针查页面作用、验证条件和原始证据。

```sh
cargo build --release --locked
python3 -m benchmarks.shops.knowledge --db reports/knowledge.sqlite
python3 -m benchmarks.shops.wiki
```

上面两个演示默认用 Chromium CDP，无需模型。第二个比较文案归纳、当前页控件关系、经过历史验证的控件关系。在本地合成任务中，后两组均完成 25/25，未观察到 Wiki 带来额外的成功数。[查看四层设计、数据边界与复现方法](docs/knowledge.md)。

### 让主 Agent 自己决定去哪家店

两个商城都能查报价。一个有用户评价，另一个有净重参数，每轮可能交换角色。给每家两次独立的商品查询，随后更换商品和页面布局。第一条命令打印自动发现的能力与关联。第二条让本地 Qwen 在无经验、完整 Wiki 和指针索引三种条件下选择来源。第三条专门检查展示关系列表的影响。

```sh
python3 -m benchmarks.shops.routing --discovery-only
bash benchmarks/shops/with_qwen.sh python3 -m benchmarks.shops.routing
bash benchmarks/shops/with_qwen.sh python3 -m benchmarks.source_links
```

[查看角色发现、宿主接入示例与模型评测](docs/source-discovery.md)。模型选择站点，受控宿主访问新页面并核实用户要求的字段。只查净重时，访问两家即使拿到了答案也算选站失败。

在这批小样本上，短索引比完整 Wiki 少用约 84% 的选站输入 token，两组均完成 8/16。无经验组完成 12/16，其中 8 次来自双站任务。参考宿主默认省略冗长的关系列表，保留按需读取。

### 主 Agent 也可以只说需要什么证据

例如“看评价并比较两家报价”，主 Agent 提交 `reviews × 1` 和 `quote × 2`。Rust 从宿主允许访问的来源中找出满足要求的最小集合，缺少证据时返回缺口。宿主再复核指针和当前商品。

```sh
python3 -m benchmarks.shops.coverage --check-only
bash benchmarks/shops/with_qwen.sh python3 -m benchmarks.shops.coverage
```

在两个模拟商城的 96 次对照中，给定正确需求后，Rust 选站和现场核验完成 24/24。由 Qwen2.5-0.5B 提取需求仅完成 8/24，低于由同一模型看简表直接选站的 14/24。当前保留为可选实验。[查看四组对照与可运行的接入示例](docs/coverage.md)。

## What should work / 第一版要证明什么

让 Agent 分别学会查体验、核型号、查报价。在新对话里，给它一款从未查过的商品，要求找出常见问题和两家同规格报价。用户不必录制流程、指定来源或提醒它调用经验。若把问题改为只查官方净重，系统应跳过购物和评价页面。

PageReflex 提供可用能力、来源条件、结构化定位、会话管理和结果验证。主 Agent 决定目标、来源组合与取舍，可信宿主控制授权。公开信息足够时无需登录。掌握下单动作不会获得下单权限。

## Project map / 文档

| 入口 | 状态 |
|---|---|
| [产品边界与十一条原则](docs/principles.md) | 已确认 |
| [登录、接管与人工确认](docs/auth.md) | 方向已确认，组件验收待评审 |
| [MVP 范围和里程碑](docs/mvp.md) | 已确认 B 方案（核心完整版）与核心门槛，里程碑待评审 |
| [Benchmark 与判分协议](benchmarks/README.md) | 已确认 B+C+B。均衡目标、分项过线与整批成本检查、学习成本强制报告 |
| [测试环境设计](docs/benchmark-environment.md) | 3.1、3.2 已确认。首批仅自建两座模拟商城，外部环境和真实网站后续独立评测 |
| [消融实验](docs/ablation.md) · [网页变化生成器](docs/web-variation.md) | 已确认。八种单项变化，两种组合变化，另测修复前后的经验 |
| [页面角色与跨站选源](docs/source-discovery.md) | 试验。六类页面角色、互补与替代关系、候选衔接、主 Agent 三组对照 |
| [结构化需求与最少来源](docs/coverage.md) | 试验。分开测需求理解、最少选站与现场取证 |
| [网页经验与按需注入](docs/knowledge.md) | 可运行原型。操作证据、流程笔记、站点 Wiki、可撤销索引与三组对照 |
| [24 个合成场景](benchmarks/cases.json) | 用例定义，包含评测答案，禁止发送给被测模型 |
| [人工确认示例](examples/confirm.html) | 本地浏览器打开，离线模拟，自定义 A2UI 1.0 组件子集 |

## Offline checks / 检查评测工具

Python 3.10+，仅使用标准库。在仓库根目录执行以下命令。

```sh
python3 -m benchmarks.score check
python3 -m unittest discover -s tests -v
python3 -m benchmarks.score plan > plan.jsonl
```

The plan contains case IDs, seeds and experimental arms. It does not run a browser. Run `python3 -m benchmarks.score score results.jsonl` for core checks only. Use `python3 -m benchmarks.score report results.jsonl --learning learning.jsonl` for a report including learning costs. Keep private traces, browser profiles, cookies and approval records out of this repository.

## Contributing / 参与项目

先用最小的合成案例说明期望结果、如何独立验证，以及哪些动作绝不能发生。修改验收门槛应说明原因，保留旧协议的结果。报告问题时请移除账号信息、站点令牌和真实网页截图。

## License

[Apache License 2.0](LICENSE)
