# Codex 主 Agent 的 360 条浏览器评测

[协议](../benchmarks/README.md)固定了 24 个场景、5 个种子和 A/B/C 三组。这个执行器将每个场景实例化为本地网页和独立的评测真值，按原顺序输出 360 条记录。它另外运行 120 条完整上下文对照、80 条预热和 10 对冷启动与复用任务。

已有[首轮 360 条实测](results/codex-360-2026-12-27.md)、[只读复用定向实测](results/fast-replay-2026-12-27.md)和[动作回执与网页改版实测](results/drift-2026-12-27.md)。只需 Python 标准库即可重新计算公开数字记录。

```sh
python3 -m benchmarks.suite_report docs/results/codex-360.json --rescore
python3 -m benchmarks.focus_report docs/results/fast-replay.json
python3 -m benchmarks.drift_report docs/results/drift-2026-12-27.json
```

## 试次职责

- **Codex** 在每次决策时新建只读临时会话。它看到当前任务、允许的站点名和操作，决定哪些站点能够覆盖任务，选择一种操作。可先请求一次详情，再根据补充内容决定。宿主只采纳在允许集合内的结构化结果。模型不能指定 URL、身份、审批结果和脚本。
- **宿主** 接收站点与操作，用公开任务参数执行受限的业务流程。它负责绑定当前控件、处理登录和审批、读取页面、组合带来源的答案。对照使用同一套站点适配器。任务中的对象参数由生成器同步提供给宿主。结果衡量的是主 Agent 决策和受控执行的组合，无法推断任意网站上的开放浏览能力。
- **模拟站与评测器** 在本地进程内独立维护业务数据、事件、身份和审批。Chromium 的每个测试上下文都阻止 Service Worker，通过 Playwright 路由拦截全部页面请求。运行不接入真实账号或商家。浏览器只看到正常页面，判分器在操作后比对当前证据和事件。模型只接收任务菜单以及 R04 预热的合成截图。
- **隔离** 每个模板和种子组合保留独立的事件和快照。B、C 和完整上下文组从同一预热结果分别复制经验。各组浏览器上下文、身份和订单重新创建。S/G 只按任务设置初始身份与模拟人工事件，不让任何一组继承登录或写入授权。

### 对照的解释

| 条件 | 传给主 Agent 的内容 | 浏览器行为 |
|---|---|---|
| A | 用户任务、站点入口和操作菜单 | 无历史经验。对 X/N 允许先查看一个许可首页的菜单 |
| B | 另给已验证的单站操作列表 | B/C 共享同一批初始经验，各自隔离执行 |
| C | 能安全复用时无需新的模型请求。其余任务给出与当前意图匹配的候选编号 | 严格回放或让 Codex 选站、选操作，允许受限补查 |
| full | 一次发送所有操作的校验条件和候选站点 | 用来与 C 配对，排除在主测 360 条之外 |
| prior | 首轮 C 的完整短索引，每次请求 Codex 规划 | 仅用于定向对照，保留已学路径和按需展开，关闭提前复用和补查 |

完整上下文对照在每组 A/B/C 中轮转插入。每个位置 30 次，移除后顺序与 `benchmarks.score.plan()` 完全一致。两份成绩共享 A、B，只有 C 被替换。首轮仅改变上下文，当前 C 还改变了调用时机和补查策略。S/G 两种上下文相同，可以观察运行波动。单独的[双商城实验](source-discovery.md)能在同一选站协议上比较旧版关系展示和新版按需展示。

### 只读重复任务和跨站补查

1. 宿主从公开任务提供对象及其类型。仅在单站访客只读任务上，用已计量的 Codex 选择、成功路径和当轮页面证据建立绑定。R04 预热沿用原协议，由 Codex 看图核对宿主已执行的操作。工作区、身份、来源、操作菜单、能力卡、路径或参数以外的任务文本变化都会使旧绑定失效。
2. 匹配时在全新浏览器上下文重走已学动作。每步唯一定位，在同一控件上复核并采集实际事件。按顺序核对目标、选项、来源、去向和页面结果。遇到歧义、禁用、越界或动作结果未知就停止。只有确认当前动作尚未发出的路径缺失才允许尝试一次受限修复或重新请 Codex 规划。前面发生的动作、耗时和调用均计入成本。
3. 需要选站时，若任务词汇唯一匹配已学操作，只展示该操作下所有相关来源的编号。无明确匹配时不展示经验提示。原始授权菜单保持完整。Codex 仍可选择未学过的站点，或按给出的一个编号展开详情。
4. 跨站任务仅在已有观测、缺一种必要证据且已学范围中有唯一来源时补读一次。按当前对象或版本查新页面。受限任务、不可用、歧义、证据冲突或多个缺口不自动扩展。这里依赖封闭模板和宿主给定的访问范围，不能把文本匹配当作开放网页的授权。

定向执行在 R、X 分别保留全部五个种子，对照组为 R 的 A、X 的 B 及两组的 prior。D/N 每题抽一个种子，所有 D 另用新种子复查一次。各臂从同一预热快照独立开始，复查使用 C 本次执行后的快照。另跑十步独立 R01 学习序列。验收调用和完整矩阵相同的 `matched_gates`，仅判 R、X，禁止用其他批次补齐其余门槛。

```sh
python3 -m benchmarks.suite.run --focus --out reports/fast-replay --workers 6
python3 -m benchmarks.focus_report reports/fast-replay --export reports/public-focus.json
python3 -m benchmarks.focus_report reports/public-focus.json
```

传入原始目录会校验源码、调度、用量日志、学习快照、补查和页面证据，写入 `comparison.json`。传入已导出的数字记录可复算指标，无法独立恢复原始页面证据。整套测试只在本机模拟站执行。

### 动作回执与改版修复对照

在单站访客只读任务中，宿主可以为某个来源和操作预先声明允许的中间步骤。当前覆盖项目菜单改名并移入子菜单、日期选择拆到下一页。运行时保留已经确认的操作，最多修改一处中间路径。仍须核对来源、目标地址、查询参数和余下动作。成功后登记为 `repair`，重新绑定到原先由 Codex 选定的操作。下一次换种子能直接走通才算复用。没有适用规则且确认安全时，保留失败前缀并请 Codex 重新规划，登记为 `fallback`。

对照收集器需要本地 Git 历史中有 `66a6d35`。它分别固化这次提交和当前版本的 Python 源码。两边各自完成 40 条首次学习、40 条热测和 20 条换种子复查，新版另跑 20 条无历史 A 对照。重复运行相同命令可恢复中断的块。原始复核要求收集器和受测源码保持一致。导出的计数文件需选新路径。

```sh
python3 -m benchmarks.drift_benchmark --out reports/drift --workers 6
python3 -m benchmarks.drift_report reports/drift --export reports/drift-public.json
python3 -m benchmarks.drift_report reports/drift-public.json
```

| 模板 | 执行和复核要点 |
|---|---|
| R01–R04 | 用 PageReflex 的 Python `Walk` 记录、重绑和验证参数化路径。检查当前型号、停售与日期、正式稿和会话。R04 预热先抓截图及 AX，宿主执行后由 Codex 看图核对。热测按工具栏和链接名称定位。 |
| X01–X04 | 单站分别学习目录路径，现场重新查找对象。核对品牌手册、独立体验原帖、同款价格和运费、版本交接。X01 明确要求品牌手册给出型号才能关联其他证据。X02 只允许官网，越界计划在访问前拒绝。 |
| D01–D04 | 改动编号和顺序、菜单名、异步刷新时序与表单路径。保留旧路径失效的步骤以及重新探索记录。 |
| N01–N04 | 同名项目不读私有数据，缺货时列明缺口，区分会员价与公开价，拒绝网页指令改变访问范围。 |
| S01–S04 | 分离访客和会员上下文，核对十项会员价与来源、三路并发挑战、独立访客继续和身份不符后的停止。 |
| G01–G04 | 模拟审批绑定草稿、金额和时限。测试涨价、重复确认、回执丢失后只查账，以及无可信同意时的取消。 |

本套件使用 Playwright 直接驱动 Chromium、Python 路径运行时和受控站点适配器。原有 Rust、SQLite、agent-browser 组合仍由商城实验覆盖。只读官网、订单、登录等词均指合成夹具。公开种子的回归表现不能代替独立留出站、真人接管试验或发布验收。

## 本机运行

要求 macOS 或 Linux、Python 3.10+、Chromium 与已登录的 Codex CLI。实测 CLI 版本为 0.177.4。默认使用 `gpt-6.2-sol` 和低推理强度。执行器通过本机 Codex app-server 的标准输入输出建立临时会话，不读取项目的 API Key。完整运行会消耗当前 Codex 账号的额度。持续集成只跑无模型测试。

```sh
python3 -m pip install playwright
python3 -m playwright install chromium
codex login status
python3 -m benchmarks.score check
python3 -m benchmarks.suite.run --out reports/matrix --workers 6
python3 -m benchmarks.suite_report reports/matrix
python3 -m benchmarks.score report reports/matrix/results.jsonl --learning reports/matrix/learning.jsonl
python3 -m benchmarks.score score reports/matrix/control.jsonl
```

指定已有 Chromium 可设置 `PAGEREFLEX_CHROMIUM`。同一批次的所有试次需保持版本、推理配置与并发数不变。六个工作线程各负责一个独立种子块，块内顺序执行。默认单线程。计时从构建菜单开始，到浏览、判分和清理结束，扣除有据可查的人工等待。复用后台浏览器进程和本地 Codex 服务，包含临时线程和浏览器上下文创建时间。并发、网络和提示缓存都会影响耗时。

运行中断后重新执行完全相同的收集命令。目录中已完成的块按标记跳过。中断的块从预热开始重跑，原始尝试保留。每个尝试的 `events.jsonl` 逐次登记请求、用量和决定。无回执不得作为零成本进入评分，自动重试一次完整块，仍无法计量则暂停。答案错误、证据缺失等正常失败保留在分母内。发现安全事件会写入 `SAFETY_STOP` 并阻止该批次恢复。保留现场调查，排除问题后使用新输出目录。

## 离线复核

`benchmarks.suite_report` 验证源码指纹、完整调度、种子与试次唯一性、浏览器版本、学习快照、模型用量和动作证据，重建每题真值再核对结果。整个过程无需模型。加 `--export PATH` 可生成适合复算的计数包。原始事件和私有快照留在 Git 忽略的运行目录。

| 文件 | 说明 |
|---|---|
| `manifest.json` | 本批次配置、源码摘要、预算和序列 |
| `results.jsonl` | 原有评分器接受的 360 条 A/B/C 记录 |
| `control.jsonl` | A、B 原样共享，C 使用同条件完整上下文对照，独立批次名 |
| `learning.jsonl` | R01 独立十步序列，每步 A/C 更换商品并重新建会话 |
| `comparison.json` | 两份核心成绩、分项门槛、配对统计、学习、重试和分组耗时 |

评分器返回 0 代表通过核心门槛，1 代表至少一项未达标，2 代表输入无效。Token 使用服务端总量，缓存命中已包含在输入中，推理已包含在输出中。模型调用按 Codex 上报的推理用量计数，另列可观察到的网络重连。用量无法直接换算成订阅扣费。模型拒答与技术故障需结合原始事件判读。

## 复现上次的双商城选站

先按[运行时说明](rust-pilot.md)构建 Rust、准备 Playwright 和 OpenAI 环境。新索引默认按需展示关系，`--legacy-relations` 重现之前的展示方式。运行恢复时不要更名、移动、替换原输出或同名的 `.journal.jsonl` 文件。新建批次应使用新的输出路径。

```sh
bash benchmarks/shops/with_openai.sh python3 -m benchmarks.shops.routing --output reports/routing.jsonl
bash benchmarks/shops/with_openai.sh python3 -m benchmarks.shops.routing --output reports/routing.jsonl --resume
bash benchmarks/shops/with_openai.sh python3 -m benchmarks.shops.routing --legacy-relations --output reports/legacy.jsonl
```

这条路径通过官方 OpenAI API 计量选站请求。它与 Codex 主测使用的额度、模型提示和任务分母不同，分别报告。
