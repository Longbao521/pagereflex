# 让模型提需求，让 Rust 查来源覆盖

主 Agent 收到“看一下晴川 R3 的用户评价，并比较两家店标准版含税价格”。它需要表达两项要求，一份评价、两份不同来源的报价。哪家店有评价、哪些店能报价，由 PageReflex 依据当前身份可读的 Wiki 计算。宿主负责批准访问和核对实时结果。

## 四层经验在这里如何使用

- 训练阶段，宿主记录两家店的独立访问，Rust 根据底层证据和流程笔记整理 Wiki。`Memory.__exit__` 在正常结束的批次中触发离线整理。代码入口见[文件树](file-tree.md)。这一步不使用模型。
- 选站阶段，主 Agent 可以通过现有的工具调用接口提交需求。实验里的 [IntentPlanner](../benchmarks/shops/intent.py) 只是用一次本地模型调用模拟这项工作。模型看不到站点、卡片、授权范围和判分答案。已有结构化需求的宿主可以跳过这次推理。
- Rust 仅从已发布的卡片读取能力。返回值只列出这次建议使用的来源、证据类型、字段和指针。它不向模型注入整份 Wiki。`memory plan` 是一次查询，不产生“主 Agent 已收到卡片”的回执。
- 宿主在执行前按原始需求复算，逐个解析指针，检查当前版本、只读权限和字段。中途撤销或计划被删改时停止。后续网页可能继续变化，宿主仍要在访问时检查权限、商品身份和实际内容。

## 复现

在仓库根目录，安装稳定版 Rust、Python 3.10+ 和 Playwright。最后一行需要 Linux x86_64，首次下载本地推理服务和模型约 492 MiB。输出路径必须是新文件。

```sh
python3 -m pip install playwright
python3 -m playwright install chromium
cargo build --release --locked
python3 -m benchmarks.shops.coverage --check-only
bash benchmarks/shops/with_qwen.sh python3 -m benchmarks.shops.coverage --output reports/coverage.jsonl
```

`--check-only` 只测给定正确需求的 24 次规划、浏览和核验。每个种子还会在一次规划后停用一个站点，检查旧方案被拒绝、重新规划返回少一家报价的缺口。完整对照额外测量模型行为。

## 在参考宿主中调用

下面的示例可以独立运行。它模拟主 Agent 已经明确需求的情况，以两个历史商品生成卡片，再对新型号发起只读访问。示例固定商品、标准版与含税口径。实际宿主需从已授权的任务上下文中绑定这些条件。

```python
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from playwright.sync_api import sync_playwright
from benchmarks.shops.memory import Memory
from benchmarks.shops.portals import Portals
from benchmarks.shops.routing import train

binary = Path("target/release/pagereflex")
task = dict(product="晴川 R3", requirements=[
    dict(type="reviews", sources=1),
    dict(type="quote", sources=2),
])
with TemporaryDirectory() as tmp, sync_playwright() as pw, Portals(4101) as shops:
    db = Path(tmp) / "wiki.sqlite"
    browser = pw.chromium.launch(executable_path=os.getenv("PAGEREFLEX_CHROMIUM"))
    try:
        scopes, _ = train(browser, shops, binary, db)
        memory = Memory(binary, db)
        plan = memory.plan_sources(scopes, **task)
        if plan["status"] == "gap":
            print(plan["gaps"])
        else:
            sites = memory.confirm_sources(scopes, plan, **task)
            for site, row in zip(sites, plan["selected"], strict=True):
                result = shops.visit(browser, site, task["product"])
                if not result["verified"]:
                    raise RuntimeError("当前页面未通过核验")
                print(site, {b["type"]: result["observed"][b["type"]] for b in row["bindings"]})
    finally:
        browser.close()
```

在这个种子中，A 店提供评价和报价，B 店只需提供报价。换成 4102，评价随站点角色一起换到 B 店。只要一家报价时，两家都合格，由宿主给定的顺序决定优先级。

## Rust 接口和边界

`pagereflex memory plan DB` 从标准输入读取一行 JSON。以下示例需要先在相同身份和来源下生成卡片。用新数据库执行即可观察缺口。

```sh
mkdir -p reports
echo '{"scope":{"workspace":"shops","identity":"guest","origin":"https://a.test","capability":"public-discovery"},"allowed_origins":["https://a.test","https://b.test"],"task":{"product":"晴川 R3","requirements":[{"type":"reviews","sources":1},{"type":"quote","sources":2}]}}' | target/release/pagereflex memory plan reports/plan.sqlite
```

- 宿主构造 `scope` 和 `allowed_origins`。仅查询同一工作区、身份下的 `public-discovery`，限 64 个不同来源。禁用的站点和未发布的观测不参与。显式和隐式默认端口视为同一来源，重复输入报错。不同来源可能属于同一商家，商业独立性仍由宿主判断。
- `requirements` 允许一至三种不重复的类型，限定为 `reviews`、`specs`、`quote`。每项 `sources` 默认 1，最多 8。每个来源都必须具有该项的全部 `fields` 标签，例如 `{"type":"specs","fields":["weight"]}` 会按 `mass` 匹配。`product` 必填，仅作输入校验，规划不保存该值，也不会凭旧卡片断言新商品存在。
- [选站器](../src/memory/coverage.rs)逐个处理允许的来源，以每项已覆盖的数量作为状态，最多有 9³ 个状态。同一站能提供不同证据，每种只计一次。保留每个状态的最短站点列表，长度相同按输入顺序择优。四站三类能力的所有 4,096 种组合分别测两套需求，与枚举子集的最优解逐一核对。
- `covered` 返回 `selected[].origin` 和 `bindings[]`。每个绑定含 `type`、`fields` 和 `pointer`。`gap` 返回空的 `selected` 和每项缺口的 `required`、`available`、`missing`。缺口只表示当前已授权、可核验的经验不足。主 Agent 可决定是否另外探索。原型不自动扩大授权范围。
- 最少站点数是唯一优化目标。来源质量、费用、时效、品牌偏好与操作次序需要单独处理。页面彼此关联也不意味着可以跨站传递用户信息。

## 配对实验协议

目标是判断换成结构化需求后，是否能在同样的页面、模型和可访问来源下减少漏查与多查。主对照为 `structured` 对 `direct`。额外保留无记忆基线和给定正确需求的诊断上限。

| 组别 | 模型可见信息 | 谁选站 |
|---|---|---|
| none | 问题、两个匿名店名 | Qwen 直接选择一家、两家或放弃 |
| direct | 同一问题、两店能力简表和编号，可额外展开一张卡片 | Qwen 直接选择，沿用前轮较精简的展示方式 |
| structured | 同一问题、允许的证据类型，站名和能力目录留在宿主端 | Qwen 提取需求，Rust 计算覆盖，宿主重新检查指针 |
| oracle | 无模型，评测端提供正确的需求类型和份数，不指定站点 | 同一个 Rust 选站器和相同的核验流程 |

- 每个种子各自用 R1、R2 学习，两店四次访问后冻结 SQLite。测试只使用新商品 R3。种子 4101 至 4104，两套提问措辞各遇到两种相反的角色分配。每轮按种子与任务轮换组序。所有试次从独立数据库副本开始，每次浏览有独立上下文。
- 问题涉及用户评价、净重、两家比价、评价与净重、任一单店价格、评价与两店比价。每组 24 次、四组共 96 次。任一单店价格允许任选一家。商品由宿主绑定，模型只提取需要哪些信息。没有从评测答案补全模型漏掉的需求。
- 单列三项结果。需求完全一致要求类型、字段与份数匹配。选站正确要求使用足够且最少的来源。任务成功还要求当前页面证据通过独立核验。直接选站接口返回整页可用事实，结构化接口只计入本次绑定的证据类型。核对型号、规格、计价口径、当前页面值与服务端记录。额外访问、放弃、缺口与漏查均计入分母。
- 每组报告选站模型输入、输出、耗时、成功数和每成功一次总成本。配对降幅只看两组都成功的任务。计时包含生成上下文、推理、规划与指针复核、浏览器访问和结果核验。先期学习单列，浏览器与模型服务启动、数据库副本复制不计入。技术故障、无完整用量或缺少配对均不能用于收益判断。
- 完整矩阵和零错误的 `oracle` 是实验有效性的前提。结构化组须至少保持直接选站组的任务成功数且不增加多余访问，再看共同成功样本是否节省资源。达不到就保留为试验接口。该诊断独立于正式的 360 次评测。

## 实测结果与决定

[GitHub Actions 的 96 条记录和汇总](https://github.com/Longbao521/pagereflex/actions/runs/52050198067/job/160939175148) 来自 [c9da1bb](https://github.com/Longbao521/pagereflex/commit/c9da1bb29e9617ac751252cf27a8a95a33237b17)。模型为 Qwen2.5-0.5B-Instruct Q4_K_M，浏览器为 Chromium。没有无效试次。每组分母为 24，多查按任务计。

| 组别 | 需求完全一致 | 最少选站正确 | 实际取证成功 | 多查 | 输入 / 输出 token 总计 | 每成功一次 token | 每成功一次耗时 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 无记忆直接选 | 未提取 | 17 | 17 | 6 | 2,066 / 48 | 124.35 | 1.55 秒 |
| 看简表直接选 | 未提取 | 14 | 14 | 9 | 3,602 / 48 | 260.71 | 2.73 秒 |
| 模型提需求，Rust 选站 | 8 | 8 | 8 | 0 | 1,634 / 70 | 213.00 | 2.45 秒 |
| 给定正确需求，Rust 选站 | 24（给定） | 24 | 24 | 0 | 0 / 0 | 0 | 0.31 秒 |

三组模型各调用 24 次。四个种子合计先期学习 16 次访问，共 3.36 秒，含离线整理约 12.6 毫秒，模型调用为零。给定需求组没有计入理解自然语言的成本，其耗时只能用来观察规划和取证部分。

| 任务（每行各 4 次） | 无记忆直接选 | 看简表直接选 | 模型提需求 | 给定需求 |
|---|---:|---:|---:|---:|
| 只查评价 | 0 | 1 | 4 | 4 |
| 只查净重 | 1 | 2 | 2 | 4 |
| 两家比价 | 4 | 4 | 0 | 4 |
| 评价和净重 | 4 | 4 | 2 | 4 |
| 一家报价 | 4 | 0 | 0 | 4 |
| 评价和两家比价 | 4 | 3 | 0 | 4 |

**结构化组没有达到默认启用条件。** 与看简表直接选站相比，4 对共同成功，10 对只有直接选择成功，4 对只有结构化成功，6 对都失败。共同成功的 4 对中，输入 token 的降幅中位数为 54.86%，耗时降幅中位数为 30.97%。成功任务少了 6 个，不能据此推断整体提速。

具体问题出在需求提取。结构化组共 8 次放弃，另有 8 次要求提错或遗漏。比如“我想比较两家店晴川 R3 标准版的含税价格”被识别成查净重。“看看晴川 R3 的用户评价，再比较两家店标准版的含税价格”只保留了评价。全部 12 个涉价任务都没有得到所需报价。零多查也伴随着漏查。

本地开发预跑的成功数依次为 14、14、8、24。随后加强了执行前的计划复核，在 GitHub 上得到上表的 17、14、8、24。无记忆组不经过新增复核，两次模型选择仍有差异。应保留独立运行结果，不能把固定种子视为模型逐项复现的保证。两家合成店、两个问题措辞和固定商品口径也不足以代表开放网页。

**接入建议**　已有主 Agent 能表达结构化需求时，可显式调用 `memory plan`，再由宿主核验。暂不默认开启这个小模型提取器。下一次验证应冻结这批结果，另用新问题测试单店与多店、报价口径和复合要求，避免根据当前答案改写规则后在同一批题目上宣布提升。
