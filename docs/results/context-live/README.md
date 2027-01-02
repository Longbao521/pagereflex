# 2026-12-29 · PageReflex 真实模型证据读取消融

基于 fecf4f1 的 TaskContext，Codex CLI 0.172.0-alpha.2，GPT-6.2 Sol，low，Node 24.24，Linux x64，Chromium 158，dev.4 原生核心。运行使用已登录的 Codex app-server，未读取 API 密钥。调用真实模型会消耗配额。

## 如何复核

从仓库根目录运行下面的命令。前两条只读取随附数据或在本地测试。重新采集需要完成原生核心构建、npm ci、Chromium 和 Codex 登录。两条采集命令分别启动临时站点，生成相同的九条记录，端口可不同。

```sh
python -m benchmarks.context_live_report docs/results/context-live/requests.ndjson
python -m unittest tests.test_context_live
node benchmarks/context_live.js > stress.ndjson
node benchmarks/context_live.js --baseline > baseline.ndjson
cat stress.ndjson baseline.ndjson > combined.ndjson
python -m benchmarks.context_live_report combined.ndjson
```

## 任务与适用范围

- 每批先用 PageReflex MCP 和 Chromium 读取九个本地页面，固定轨迹，向同一个批次的各策略回放相同的工具输出。第一批七种压力配置按题轮换顺序，第二批两种基线单独轮换。本次两批运行时间有重叠。每种配置每题一次。
- 每题在第 1、2 步分别询问当前记录的 Label，第 9 步分成三题。current 查第 9 条的 Label，past 查第 3 条的 Label，tail 查第 3 条正文第 1500 字符之后的 Seal。每项均须四位数字精确匹配，三个回答全部正确才算一题成功。末次允许模型请求一次历史恢复，宿主提供目标编号和首个 2048 字符片段，再问同一问题。取回与回答均计费。记录里没有模型输出正文。
- 这是固定浏览轨迹上的问答和找回证据测试。导航已给定，不测自主选择网站、点击、账号授权或下单。三个任务共用前两问，样本彼此关联。无重复抽样，不能推断线上总体成功率或延迟显著性。
- Codex 通道将工具定义和观察序列化为文本，按受限 JSON 输出答案或请求历史。未直接测试 Responses 的原生 allowed_tools 解码，也未开启浏览器控制权限。历史前缀逐项相同时仅发增量，沿用同一线程，此时模型能看到自己的前一次答复。工具定义改变或压缩改写历史时以完整上下文重建线程。重建后仍可能命中供应商公共缓存。结果包含 Codex 固定提示、会话路由与重建行为，无法把全部差异归因于工具列表。
- rawDynamic 与 rawStable 关闭压缩和归档，前者按阶段变更目录，后者固定。default48k 使用适配器原有默认值。full 将历史软预算从 48000 降到 6500 个 UTF-16 代码单元以触发压缩。dynamic、noPreview、noMask、noCheckpoint 分别从 full 改为动态目录、保留完整正文、禁用旧结果遮蔽、禁用摘要。noRecovery 在 noPreview 基础上再移除原文归档和恢复工具。所有组都保留相同的受控网页内容和读取限制。
- 计量取每个线程 thread/tokenUsage/updated.total 相邻差值，含 reasoning 的输出不重复计费。缓存占比是读取缓存的输入 Token 总和除以全部输入 Token，另列有读缓存的请求数。首轮、重建、失败和取回均保留。TTFT 从发送 turn/start 至首个非空 agentMessage/delta，含网络，不含建线程、浏览器采集与本地组装。setup 单列在原始记录中。没有服务端首个内部推理 Token 时间。
- 美元为按 [GPT-6.2 Sol 标准短上下文价格](https://developers.openai.com/api/docs/models/gpt-6.2-sol) 折算的 API 等价成本。每百万普通输入 2 美元、缓存读取 0.1 美元、30 分钟缓存写入 2.5 美元、输出 10 美元。普通输入扣除读写部分。Codex 订阅没有返回实际扣费。表中仅含正式试次，不含通道探针。

## 本轮结果

| 策略 | 请求 | 读缓存请求 | 缓存占比 | 输入 | 输出 | TTFT 中位 ms | 成功 | 估算 USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| rawDynamic | 9 | 4 | 24.2% | 97206 | 144 | 2957 | 3/3 | 0.1511 |
| rawStable | 9 | 8 | 63.1% | 103341 | 144 | 1883 | 3/3 | 0.0842 |
| default48k | 10 | 7 | 62.5% | 98866 | 159 | 1757.5 | 3/3 | 0.0820 |
| full | 11 | 9 | 62.8% | 94390 | 174 | 3072 | 3/3 | 0.0779 |
| dynamic | 11 | 5 | 33.8% | 87215 | 174 | 3238 | 3/3 | 0.1202 |
| noPreview | 11 | 3 | 18.7% | 94500 | 174 | 3436 | 3/3 | 0.1572 |
| noMask | 11 | 6 | 44.5% | 93369 | 174 | 2834 | 3/3 | 0.1094 |
| noCheckpoint | 11 | 6 | 44.1% | 94390 | 174 | 3055 | 3/3 | 0.1115 |
| noRecovery | 9 | 4 | 30.8% | 76455 | 142 | 3352 | 1/3 | 0.1096 |

### 敏感性分析

把新建线程命中的缓存按普通输入计价，其余用量和回答保持不变。最后一列是反事实估算，供检查公共缓存对排序的影响。

| 策略 | 新线程请求 | 新线程缓存读取 | 延续线程缓存读取 | 新线程按冷启动估算 USD |
|---|---:|---:|---:|---:|
| rawDynamic | 9 | 23552 | 0 | 0.1959 |
| rawStable | 3 | 11776 | 53427 | 0.1066 |
| default48k | 3 | 0 | 61746 | 0.0820 |
| full | 8 | 35328 | 23931 | 0.1451 |
| dynamic | 11 | 29440 | 0 | 0.1762 |
| noPreview | 11 | 17664 | 0 | 0.1907 |
| noMask | 8 | 17664 | 23931 | 0.1430 |
| noCheckpoint | 8 | 17664 | 23931 | 0.1451 |
| noRecovery | 9 | 23552 | 0 | 0.1543 |

## 默认值建议

正式试次共 92 次模型请求，841191 Token，按标准价格合计约 1.0032 美元。缓存写入字段均为 0。保留现有适配器默认值，CLI 和 MCP 的默认行为不变。

1. 固定目录，按阶段限制允许动作。对比 rawStable 与 rawDynamic，固定目录用了更多输入，但有更多缓存读取。新线程按冷启动计价后方向仍相同。
2. 保留 1500 字符预览及可恢复原文。默认组比 rawStable 少用 4475 输入 Token，但多一次补读，二者计价很接近。noRecovery 在两道历史题上失败，不能单靠低输入量选策略。
3. 保留 48000 字符软阈值，不把压力配置推广为默认。full 的实测折算价最低，但 8 次新线程合计读了 35328 缓存 Token，默认组 3 次新线程均未命中。按冷启动估价后排名反转。默认组首个可见文本响应也更快。
4. 旧结果遮蔽、摘要仅在预算压力下触发。full 与 noCheckpoint 的输入量和续线程缓存读取完全一致，差价来自新线程命中，不能证明摘要有独立收益。noMask 也没有稳定劣势。更长任务需要单独验证。
