# Rust 运行时与真实模型对照

这里要回答两个问题。一次正常操作能否留下可用的经验？当网页已经提供足够清晰的结构时，历史经验还能多省多少成本？

## 如何复现

在 Linux x86_64 的独立工作目录中运行。需要稳定版 Rust、Node.js 24、Python 3.10+、Bash、curl 和 GNU coreutils。建议使用独立的 Python 环境。下列命令假定系统已具备 Chromium 所需的动态库。

```sh
cargo build --locked --release
cargo test --locked
python3 -m pip install playwright
python3 -m playwright install chromium
npm install -g agent-browser@0.45.1
bash benchmarks/shops/with_qwen.sh python3 -m benchmarks.shops.experiment --output reports/local-qwen.jsonl
```

- [启动脚本](../benchmarks/shops/with_qwen.sh)首次下载约 492 MiB 的 [Qwen2.5-0.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF) 和 [llama.cpp b13721](https://github.com/ggml-org/llama.cpp/releases/tag/b13721)。它校验固定版本和 SHA-256，在用户缓存目录保留下载文件，推理服务只监听回环地址。以单线程 CPU 运行，关闭提示缓存。命令结束后停止模型服务。
- 只想检查流程时加 `--seeds 101`。若当地环境不支持 agent-browser 的守护进程，可加 `--driver cdp` 直接操作 Chromium。两个驱动的结果单独报告。指定 `PAGEREFLEX_CHROMIUM` 可使用已有的 Chromium 可执行文件。
- 使用自己的本地模型时直接运行 `python3 -m benchmarks.shops.experiment --model NAME --endpoint http://127.0.0.1:8080/v1/chat/completions`。要求服务兼容 Chat Completions 并返回实际用量。本地模式下评测器只向回环地址发送模型请求。自带的本地服务没有鉴权功能，仅在隔离环境内使用合成数据。
- `--output` 需要新文件名。输出包含模拟站点真值、试次记录和复查证据，保留在评测端。单元测试可用 `python3 -m unittest discover -s tests` 运行。实时结果见 [GitHub Actions](https://github.com/Longbao521/pagereflex/actions/workflows/runtime.yml)。

### 使用 GPT-6.2 Sol

完成 Rust 构建并安装 Chromium 和 agent-browser 后，可用 OpenAI API 跑同一批合成任务。将
`OPENAI_API_KEY` 放在本地环境中。仓库的 `.gitignore` 已忽略 `.env.*`，也可以在
`.env.pagereflex` 中写入 `export OPENAI_API_KEY=''`，填入密钥后在本地运行
`source .env.pagereflex`。

```sh
bash benchmarks/shops/with_openai.sh python3 -m benchmarks.shops.experiment --seeds 101
bash benchmarks/shops/with_openai.sh python3 -m benchmarks.shops.routing
bash benchmarks/shops/with_openai.sh python3 -m benchmarks.source_links
bash benchmarks/shops/with_openai.sh python3 -m benchmarks.shops.dream
```

使用模型 `gpt-6.2-sol`、低推理强度和 JSON 枚举输出。实验以同一模型和设置比较各组，
记录 API 返回的实际 Token 用量。API 延迟与 Token 口径会受远程推理和结构化输出影响。
该入口仅面向这里的合成诊断，模型请求会发往 OpenAI。

## 运行时和宿主分工

| 部分 | 职责 |
|---|---|
| [Rust 库](../src/lib.rs) | 匹配工作区、身份、来源和能力，解析当前 AX 控件，选择是否需要重新判断，校验目标与结果，生成候选经验 |
| [Rust CLI](../src/main.rs) | 通过标准输入输出的逐行 JSON 与宿主交互。一个调用只处理一个站点的一项查询 |
| [Python 参考宿主](../benchmarks/shops/host.py) | 启动独立浏览器，限制动作、模型调用和次数，提供页面可见信息。识别商品详情、可展开区域和在售规格 |
| [驱动](../benchmarks/shops/agent_browser.py) | agent-browser 模式连接专用 Chromium 并打开页面。两种模式都由同一标签页的 CDP 会话取得 AX 节点、复核和操作。按试次丢弃浏览器资料、守护进程与临时配置 |
| [模型适配器](../benchmarks/shops/planner.py) | 将语义意图和当前按钮名称提交给本地模型。要求模型返回唯一可见的按钮文字。失败不静默重试 |
| [评测器](../benchmarks/shops/experiment.py) | 准备环境、预热、复制经验、安排对照、独立核对服务端事实和页面观察，计入失败开销 |

### 动作协议 v2

宿主首条任务包含 `binding_protocol: 2`。参考宿主另报 `action_driver: "cdp"`。运行时先发送 `{"op":"bind","version":2}`，宿主回复布尔值 `true` 才能继续。缺少协商或旧宿主只能按名称派发时停止。两端需要一起升级。

[节点绑定](../benchmarks/shops/controls.py)从当前文档获取 AX 节点，在同一个 DOM 对象上核对角色、文案、区域、启用状态、当前商品和目标关系。`view.targets[].handle` 与同一轮 `controls[].ref` 对应。`act` 携带 `ref`、`step` 和输入值或 `null`。引用一次消费，失效后不能按名称、位置或 CLI 编号重找。模型只接收已通过检查的候选，按零基序号返回选择。它不能放宽授权。

动作回复包含原 `ref`、`step` 和 `state`。只有 `sent` 允许继续核验。未发出为 `rejected`，已发出但无法核验为 `sent_unverified`，不确定为 `unknown`。回执缺失或不对应时按未知停止。禁止对结果未知的动作自动重试。展开后区分规格区、容量中间态和误开的配送区。选择规格须观察本轮忙碌状态和新报价，持久模式再由宿主独立核验，最终以 `done` 或 `stop` 结束。见 [P0 对照结果](results/binding-p0-2026-12-27.md)。

例如首次在甲站查 R1。运行时保存的步骤依次为填入型号、搜索、打开目标商品、展开选项、选择目标规格。展开入口的文字从通过验证的控件上提取。下次查 R2 时，使用新快照重新定位。型号、规格、价格、浏览器内部编号、Cookie 和模型密钥均不写入步骤。返回的候选在独立验证通过后才进入下一次试验。

若旧入口消失，运行时丢弃该步骤和后续匹配，用当前控件重新选择。若只有别的容量，保留有效来源，说明缺少第二个可比报价。出现歧义、错误商品、旧报价或不符合许可的模型选择时停止。本实验沿用试验内的经验副本以保持原口径。需要跨批次学习时，使用[SQLite 与离线 Dreaming](dreaming.md)。

## 读懂实验

五个种子分别在 R01 换商品和 N02 跨站规格不一致上预热，测量原版与只改变搜索框 DOM 编号的 M03。每种条件执行三次，顺序轮换。主对照两边使用同一份预热经验的独立副本，额外的结构对照从空经验开始。

| 组 | 选规格入口的方式 | 用途 |
|---|---|---|
| off | 禁用历史复用。出现多个候选按钮时向模型请求一次选择 | 测量逐次询问的成本 |
| on | 自动匹配已验证的控件名称。失效时才询问模型 | 与 off 配对检验省下的推理 |
| structure | 仅根据当前商品面板内唯一可见、启用且折叠的展开按钮定位。如果不唯一就停止 | 判断这些简单网页是否需要学习 |

默认共 75 次。10 次独立预热，20 对 on/off 共 40 次，20 次结构对照。其余 5 次用于额外诊断，分别为甲站按钮更名叠加延迟报价、甲站 R3 原版、R3 改版上的旧经验 K1 和更新经验 K2、乙站增加一步叠加缺货置灰。必须在新对象上验证 K1 仍需恢复且 K2 直接命中，才标记修复有效。

配对耗时降幅按同条件共同成功的 `(off - on) / off` 取中位数。结构对照使用相同口径，将分母换成 structure。负值表示经验组较慢。各组总耗时包含浏览器启动、运行时、服务调用、观察、判分和清理。下载、编译和共用模型服务的启动时间不包含在内。预热、改版和复查独立记录。缺失用量不会填成零。

**解释限制**　模型仅负责一项控件选择。搜索、商品和规格精确匹配、比较规则、等待和结果验证都有现成实现。相同提示在公开合成按钮上调试过。复用后该步骤可能完全免推理。整次用户对话仍会包含目标理解、来源选择、总结等额外模型成本。当前结果只适用于这两个模板，不能直接用于 [360 条正式评测](../benchmarks/README.md) 或外推真实电商平台性能。

## 公开记录

[首次完整通过的运行](https://github.com/Longbao521/pagereflex/actions/runs/51963791697)使用 [fa0c74a](https://github.com/Longbao521/pagereflex/commit/fa0c74a2d4ecf225976c9c7a041668dffefcab42)、agent-browser 0.45.1、Chromium 和上述 Qwen 模型。75 次都符合预期，N02 在两家店规格不一致时停止比价也计为成功。5 次额外诊断通过了改版与修复检查。

| 条件 | 符合预期 | 总耗时 | 模型调用 | 入口选择 token |
|---|---:|---:|---:|---:|
| 首次学习 | 10/10 | 23.95 秒 | 15 | 945 |
| off | 20/20 | 42.60 秒 | 30 | 1,890 |
| on | 20/20 | 24.84 秒 | 0 | 0 |
| structure | 20/20 | 20.63 秒 | 0 | 0 |

20 对共同成功的 on 相对 off，逐对耗时降幅的中位数为 **50.74%**。相对 structure，on 的配对耗时中位降幅为 **−0.99%**。表内为累计耗时，容易受个别慢调用影响，不能用两列总和之比还原配对中位数。三组使用相同的 Rust 二进制文件，这项对照无法判断语言本身对速度的影响。

这些页面只有一个可展开的规格入口。仅依据当前结构就可以避免这一步的推理，无法据此证明历史经验有额外提速。保留三组独立对照，以后页面变化时也要检查最简单的可行策略。

## 追加诊断 · 同级入口换位

Rust 的默认 `selection=auto` 在每次操作前都读取当前页面。已验证的历史入口必须仍属于本页允许的展开按钮。没有可用经验时，面板内有唯一可信关联就可按结构定位，证据不足则停止。原三组对照显式使用 `model` 或 `structure`，继续按原口径测量。

```sh
bash benchmarks/shops/with_qwen.sh python3 -m benchmarks.shops.experiment --disclosures --seeds 101 --output reports/disclosures.jsonl
```

先在只有一个入口的晴川 R1 上自动学习。再查晴川 R2，在商品面板添加可实际展开的“查看配送”，分别放在“选择规格”之前与之后。每个排列比较四种策略，共 1 次学习和 8 次查询。显式模型组仅能看到通过检查的规格入口。测试记录面板顺序、模型实际收到的候选列表、选择结果、打开过的面板、模型用量和判分。没有模型调用时，候选列表记为空。两种排列都必须保留，不因模型表现而筛选。

- `structure` 只认唯一可展开的按钮，遇到两个应停止。这算一次未完成的查询。
- `auto_empty` 每次从空经验开始，使用当前控件的唯一正向关联。
- `model` 使用过滤后的候选列表，记录模型的选择或拒绝。
- `auto` 只带入 R1 上验证过的路径。两种顺序都必须只打开规格面板，重新读出 R2 的报价，且无需调用模型。

`mechanism_verified` 检查实验条件、复用和停止行为是否符合预期。每组实际成功数单列在 `groups` 中。此项只比较两个同级按钮的顺序，不计入上述 75 次，也没有排除更强的控件文案匹配规则能取得相同结果。
