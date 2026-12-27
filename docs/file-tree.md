# PageReflex 文件树与职责

## 谁整理 Wiki

**PageReflex 的 Rust 运行时负责整理和发布 Wiki。** 主 Agent 负责理解任务、决定来源要求和使用结果。它可以自己选站，也可以请 Rust 按需求推荐最少的站点。可信宿主负责浏览器访问、授权和结果核验，并决定何时整理经验。

1. 浏览期间，Rust 记录脱敏操作证据。页面角色发现还会接收宿主采集的可见节点，保留结构特征和核验结果。
2. Python 参考宿主在 `Memory` 批次正常结束时，通过 `Memory.__exit__` 为有已核验成果的每个范围调用一次 `pagereflex memory dream`。自定义宿主可以在合适的空闲时段发起同一命令。
3. Rust 的 `Store::manage` 按范围分流。`public-quote` 归纳入口文案规则并生成流程卡片，`public-discovery` 要求至少两个不同商品的连续有效观测支持同一组页面角色，再发布角色卡片。这一步按预设规则从本地证据归纳，无需打开网页或调用模型。参考宿主没有常驻定时任务。
4. Wiki 以带版本的结构化卡片保存在本地 SQLite 中。查询目录时计算跨站候选关系。宿主可将简短索引交给主 Agent，按当前身份和版本解析指针。下方 `docs/` 收录项目说明，用户的个人经验保存在运行时数据库中。

### 从哪读起

| 想追踪的问题 | 按调用顺序阅读 |
|---|---|
| 批次结束谁发起整理 | `benchmarks/shops/memory.py` 的 `Memory.__exit__` → `src/main.rs` 的 `run` → `src/memory.rs` 的 `Store::manage` |
| 翻页、搜索、规格等经验从哪来 | `src/lib.rs` 和 `src/evidence.rs` 记录执行与状态变化 → `src/memory/knowledge.rs` 的 `Book::publish` 按已核验的操作生成卡片 |
| 为什么这个站能查评价 | `benchmarks/shops/surface.py` 采集可见节点 → `src/discovery.rs` 识别角色 → `src/memory/knowledge/observed.rs` 的 `History::publish_observed` 汇总独立证据 |
| 这次要访问几家店 | 主 Agent 给出需求 → `src/memory/coverage.rs` 的 `Store::plan` 给出来源和指针 → `benchmarks/shops/memory.py` 的 `Memory.confirm_sources` 复核 → 宿主访问并核验当前页面 |

`src/dream.rs` 专门归纳入口文案。即使没有学到可泛化的文案，符合发布条件的页面卡片依旧能进入 Wiki。网页角色和用途使用预定义词表，当前不会自动发明新的角色。

例如运行 `python3 -m benchmarks.shops.knowledge --db reports/example.sqlite` 时，参考宿主禁用模型。两次查询分别翻页 1 次和 2 次。两份流程笔记记录实际步骤，Wiki 里只有一张分页卡片，指向两次查询的证据。第二次访问按 `next_page` 标签取得分组、用途与指针。执行时再看当前结果中有没有目标，历史翻页次数不决定这次翻几页。

## 仓库文件树

下列文件从仓库根目录展开。点击文件名可直接查看内容。构建产物、浏览器配置、个人数据库和本地报告不纳入本表。

- **pagereflex/**
  - [README.md](../README.md)　项目入口、运行示例、当前能力和实验限制。
  - [package.json](../package.json) 与 [package-lock.json](../package-lock.json)　独立 npm 包的入口与依赖。
  - [runtime/](../runtime/)　主 Agent 的 CLI、MCP、浏览器驱动、可选适配器与 Rust 宿主。参阅[安装说明](standalone.zh-CN.md)。
  - [scripts/stage-native.js](../scripts/stage-native.js)　打包前按平台放入预编译的 Rust 程序。
  - [tests/standalone/](../tests/standalone/)　安装包的 MCP 与跨适配器验收。
  - [Cargo.toml](../Cargo.toml)　声明 Rust 包、语言版本和直接依赖。
  - [Cargo.lock](../Cargo.lock)　锁定 Cargo 解析出的依赖版本和校验信息。
  - [LICENSE](../LICENSE)　Apache-2.0 许可证全文。
  - [.gitignore](../.gitignore)　排除构建产物、本地经验、配置、凭据和评测轨迹。
  - **.github/**
    - **workflows/**
      - [checks.yml](../.github/workflows/checks.yml)　校验评分协议，运行 Python 测试、双店演示和路径复用配对实验。
      - [standalone.yml](../.github/workflows/standalone.yml)　构建并离线安装 npm 包，使用临时站点验收。
      - [runtime.yml](../.github/workflows/runtime.yml)　编译和检查 Rust，分组运行浏览器、Wiki、角色发现和结构化选站四组实验。
  - **src/**　Rust 运行时
    - [main.rs](../src/main.rs)　解析命令行，用逐行 JSON 与宿主交互，分发执行和记忆管理请求。
    - [lib.rs](../src/lib.rs)　定义只读动作与宿主接口，执行搜索、翻页、商品定位、规格选择和报价核验。
    - [evidence.rs](../src/evidence.rs)　记录脱敏事件、动作回执、页面状态差异和终止原因。
    - [discovery.rs](../src/discovery.rs)　根据可见节点的分组和字段特征识别页面角色，证据不足时放弃判断。
    - [dream.rs](../src/dream.rs)　归纳控件文案的共同前后缀，用后续独立样本和干扰项检验规则。
    - [memory.rs](../src/memory.rs)　按范围读写 SQLite，管理路径版本、复用策略、隔离、离线整理与能力目录。
    - **memory/**
      - [coverage.rs](../src/memory/coverage.rs)　按证据类型、字段和不同来源数求最少站点，返回版本指针或缺口。
      - [knowledge.rs](../src/memory/knowledge.rs)　管理证据留存、流程笔记、Wiki 版本、索引预算、指针解析和注入回执。
      - **knowledge/**
        - [observed.rs](../src/memory/knowledge/observed.rs)　接收页面观测，核对目标，发布角色卡片，推导互补、替代与衔接关系。
  - **pagereflex/**　独立的 Python 操作复用原型
    - [\_\_init\_\_.py](../pagereflex/__init__.py)　声明原型包。
    - [ax.py](../pagereflex/ax.py)　通过 Chromium 调试协议读取无障碍树，定位当前节点、执行动作并等待页面就绪。
    - [paths.py](../pagereflex/paths.py)　定义带作用域的参数化路径，处理唯一匹配、失效和核验后写回。
    - [catalog.py](../pagereflex/catalog.py)　按允许目录生成候选索引，校验临时编号、作用域和展开后的操作计划。
  - **benchmarks/**　评分协议与实验
    - [README.md](../benchmarks/README.md)　定义正式评测的对照组、验收门槛、证据和报告格式。
    - [\_\_init\_\_.py](../benchmarks/__init__.py)　声明离线评测工具包。
    - [cases.json](../benchmarks/cases.json)　保存正式用例、条件、判分依据和禁止行为，仅供评测端使用。
    - [score.py](../benchmarks/score.py)　校验用例、生成试次计划、检查配对完整性并应用核心门槛。
    - [learning.py](../benchmarks/learning.py)　根据连续配对记录计算重复任务的成本曲线和首次收回学习成本的时点。
    - [source_links.py](../benchmarks/source_links.py)　固定能力索引和模型，单独比较展示与省略关系列表时的选站表现。
    - [suite_report.py](../benchmarks/suite_report.py)　独立验证记录、恢复已发生的用量，导出完整评分和公开复算材料。
    - **suite/**　Codex 与 24 个受控模板
      - [初始化](../benchmarks/suite/__init__.py) · [run.py](../benchmarks/suite/run.py)　安排三组试次、完整上下文对照、学习和断点。
      - [codex.py](../benchmarks/suite/codex.py)　隔离 Codex 对话，校验模型、输出与用量回执。
      - [measure.py](../benchmarks/suite/measure.py)　控制主 Agent 的输入、展开入口、计时和预算。
      - [repeat.py](../benchmarks/suite/repeat.py)　重复与页面变化的模拟站、浏览器和证据判定。
      - [compose.py](../benchmarks/suite/compose.py)　跨站组合与证据不足场景。
      - [guarded.py](../benchmarks/suite/guarded.py)　内存身份、接管、审批、受控订单与独立判分。
    - **shops/**　两座模拟商城、参考宿主与独立诊断
      - [README.md](../benchmarks/shops/README.md)　说明本地商城的启动、诊断步骤和结果判读。
      - [\_\_init\_\_.py](../benchmarks/shops/__init__.py)　声明双店诊断包，标明与正式评分的边界。
      - [\_\_main\_\_.py](../benchmarks/shops/__main__.py)　提供 `plan`、`serve`、`demo`、`ablate` 四个命令入口。
      - [scenario.py](../benchmarks/shops/scenario.py)　按种子、阶段和变体生成商品、库存、报价及改版条件。
      - [server.py](../benchmarks/shops/server.py)　启动本机双站服务，处理搜索和报价请求，隔离每次试验的服务端事件。
      - [pages.py](../benchmarks/shops/pages.py)　生成可见的商品列表、详情、分页和规格面板 HTML。
      - [reader.py](../benchmarks/shops/reader.py)　实现 Python 原型的商城读取策略，按当前网页查询商品和规格。
      - [runner.py](../benchmarks/shops/runner.py)　为 Python 原型隔离浏览器和经验副本，执行学习、改版、修复与复查。
      - [observe.py](../benchmarks/shops/observe.py)　从浏览器独立采集页面状态和时间线，检查指定变化是否实际发生。
      - [grade.py](../benchmarks/shops/grade.py)　对照商品事实、服务端事件和浏览器证据，独立判定 R01、N02 的答案。
      - [agent_browser.py](../benchmarks/shops/agent_browser.py)　隔离 agent-browser 会话，封装连接、快照、点击、输入与读取操作。
      - [host.py](../benchmarks/shops/host.py)　连接 Rust 与 Chromium，处理受限动作、模型请求、上下文交付和宿主核验。
      - [with_openai.sh](../benchmarks/shops/with_openai.sh)　为单次合成实验显式开启 Sol。
      - [routing_journal.py](../benchmarks/shops/routing_journal.py)　记录各次请求、故障与成本，校验可恢复的种子。
      - [planner.py](../benchmarks/shops/planner.py)　请求本地模型或显式配置的 Sol 选择当前控件，检查返回值并记录用量和耗时。
      - [memory.py](../benchmarks/shops/memory.py)　封装记忆命令，登记核验通过的范围，在批次结束时触发整理，执行前复核选站方案和指针。
      - [experiment.py](../benchmarks/shops/experiment.py)　比较 Rust 路径复用、模型选择和页面结构策略，单测同级按钮换位。
      - [recall.py](../benchmarks/shops/recall.py)　分两次进程演示学习、重启后复用和双店目录发现。
      - [dream.py](../benchmarks/shops/dream.py)　冻结训练经验，执行文案归纳四组实验及误导入口反例。
      - [dream_report.py](../benchmarks/shops/dream_report.py)　校验文案实验矩阵，按策略和场景统计成功、模型成本和配对降幅。
      - [knowledge.py](../benchmarks/shops/knowledge.py)　用分页查询串起证据、笔记、Wiki 和索引，检查来源与实际字节数。
      - [wiki.py](../benchmarks/shops/wiki.py)　关闭模型，比较文案、当前控件关联和历史验证三条路径，统计拒绝与误点。
      - [surface.py](../benchmarks/shops/surface.py)　把可见 DOM 投影成临时节点，提供角色、名称和局部分组。
      - [portals.py](../benchmarks/shops/portals.py)　生成可交换角色的商城页面，执行独立访问并核对目标、当前字段和服务端事件。
      - [source_agent.py](../benchmarks/shops/source_agent.py)　组装选站上下文，将临时编号绑定到卡片，调用模型选站并按请求展开。
      - [routing.py](../benchmarks/shops/routing.py)　隔离学习和留出商品，运行三组选站任务，核验所选站点能否提供所需证据。
      - [routing_report.py](../benchmarks/shops/routing_report.py)　区分精确选站、额外访问与任务成功，统计展开、用量、耗时和配对结果。
      - [intent.py](../benchmarks/shops/intent.py)　约束模型输出证据类型，将类别转换为证据字段和所需来源数。
      - [coverage.py](../benchmarks/shops/coverage.py)　执行四组选站对照，按本次绑定内容取证，检查撤销后的指针与缺口。
      - [coverage_report.py](../benchmarks/shops/coverage_report.py)　校验试次齐全性，分别计算需求、选站、实际取证和共同成功配对成本。
      - [with_qwen.sh](../benchmarks/shops/with_qwen.sh)　下载并校验固定版本的推理程序和模型，临时启动本地服务，运行指定实验。
      - **static/**
        - [cards.js](../benchmarks/shops/static/cards.js)　驱动乙店的异步搜索、商品卡片和详情弹窗。
        - [offer.js](../benchmarks/shops/static/offer.js)　处理配送面板、规格切换、库存状态和异步报价刷新。
        - [store.css](../benchmarks/shops/static/store.css)　定义商城界面样式和布局变体。
  - **docs/**　产品决策、架构与实验记录
    - [file-tree.md](file-tree.md)　当前文件树、各文件职责和 Wiki 整理调用链。
    - [principles.md](principles.md)　记录十一条原则及 PageReflex、主 Agent、可信宿主的职责分工。
    - [mvp.md](mvp.md)　界定首版范围、延后事项、里程碑和待评审决策。
    - [auth.md](auth.md)　说明登录复用、身份隔离、人工接管和授权确认设计。
    - [benchmark-environment.md](benchmark-environment.md)　规划模拟网站、经验隔离与外部环境复核。
    - [web-variation.md](web-variation.md)　定义网页变化维度、触发条件与有效性验证。
    - [ablation.md](ablation.md)　规定模块消融的比较方式、统计口径和保留条件。
    - [codex-suite.md](codex-suite.md)　主 Agent 评测范围、执行、断点恢复和复算。
    - **results/**　公开的合成实验记录
      - [360 条成绩和门槛](results/codex-360-2026-12-27.md) · [可复算数字包](results/codex-360.json) · [新版选站汇总](results/sol-p0.json)
      - [双商城结果](results/sol-2026-12-27.md) · [选站记录](results/codex-host.json) · [模型连通](results/sol-smoke.json) · [汇总](results/sol-summary.json)
    - [rust-pilot.md](rust-pilot.md)　说明 Rust 运行时接入、浏览器与模型实验及其限制。
    - [dreaming.md](dreaming.md)　记录离线文案归纳、跨进程学习、反例隔离和使用命令。
    - [knowledge.md](knowledge.md)　解释四层经验结构、动态分页、版本指针和控件关系实验。
    - [source-discovery.md](source-discovery.md)　说明页面角色发现、跨站关系、主 Agent 选站和实测结果。
    - [coverage.md](coverage.md)　说明证据需求与最小选站的接口、接入示例、配对协议和结果。
  - **examples/**
    - [confirm.html](../examples/confirm.html)　离线模拟人工确认卡片、接管与异常处理，无真实交易。
  - **tests/**　协议、行为和评分回归
    - [\_\_init\_\_.py](../tests/__init__.py)　声明 Python 测试包。
    - [runtime.rs](../tests/runtime.rs)　验证只读执行、路径修复、持久化、证据追溯、指针撤销和分页停止条件。
    - [discovery.rs](../tests/discovery.rs)　验证角色发布门槛、跨站关系、改版撤回、身份隔离、推荐商品干扰、最小选站和缺口。
    - [test_agent_browser.py](../tests/test_agent_browser.py)　验证驱动命令、会话隔离、异常清理与错误脱敏。
    - [test_coverage.py](../tests/test_coverage.py)　检查放弃、未授权范围、残缺方案和未经绑定的字段。
    - [test_coverage_report.py](../tests/test_coverage_report.py)　检查四组配对、可替代报价来源、无效试次和成本分母。
    - [test_dream_fixtures.py](../tests/test_dream_fixtures.py)　检查训练样本、留出对象、按钮顺序和误导入口的构造。
    - [test_dream_report.py](../tests/test_dream_report.py)　验证文案实验的完整性、配对分母和失败成本。
    - [test_experiment.py](../tests/test_experiment.py)　验证调试端口发现、学习成本拆分和同级入口判分。
    - [test_intent.py](../tests/test_intent.py)　检验模型可见信息、需求转换、异常响应与调用计量。
    - [test_learning.py](../tests/test_learning.py)　验证学习成本曲线、失败计费和未收回成本的处理。
    - [test_pagination.py](../tests/test_pagination.py)　验证翻页参数、终页停止、控件目标及页面跳转期间的只读重试。
    - [test_paths.py](../tests/test_paths.py)　验证 Python 路径的参数重绑、访问范围隔离和改版后重新核验。
    - [test_planner.py](../tests/test_planner.py)　验证模型请求的本机限制、异常选择处理与 Token 计量。
    - [test_portals.py](../tests/test_portals.py)　验证角色对调、新页面结构、价格口径和实际访问证据。
    - [test_routing.py](../tests/test_routing.py)　验证上下文隔离、编号展开、关系开关及选站后的证据要求。
    - [test_routing_journal.py](../tests/test_routing_journal.py)　测试选站成本、故障、配置匹配与整组恢复。
    - [test_suite_run.py](../tests/test_suite_run.py)　测试临时对话、调用成本、独立审计和异常处理。
    - [test_suite_repeat.py](../tests/test_suite_repeat.py) · [test_suite_compose.py](../tests/test_suite_compose.py) · [test_suite_guarded.py](../tests/test_suite_guarded.py)　验证六类场景、反例和浏览器证据。
    - [test_routing_report.py](../tests/test_routing_report.py)　验证额外访问、放弃、无效试次和共同成功配对的计分。
    - [test_score.py](../tests/test_score.py)　验证正式评分门槛、安全事件、正确停止与整批成本计算。
    - [test_shop_diagnostics.py](../tests/test_shop_diagnostics.py)　验证实际网页变化、旧价过渡和无效配对的识别。
    - [test_shop_scenario.py](../tests/test_shop_scenario.py)　检查场景确定性和可达性，排除错商品、错规格与错来源答案。
    - [test_shop_server.py](../tests/test_shop_server.py)　验证 HTTP 路由、主机限制、报价延迟和试次重置隔离。
    - [test_wiki_report.py](../tests/test_wiki_report.py)　验证控件实验的拒绝、误点、回退和缺少证据时的计分。
