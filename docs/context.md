# 主 Agent 上下文设计

PageReflex 的 stdio 服务不拥有模型窗口。主程序为每个任务、身份和授权范围新建一个适配器，绑定已连接的 MCP Client。默认 CLI、工具注册和 SQLite 经验库保持原样。

1. 固定 Responses 工具定义、目标和约束。每轮由宿主指定授权子集，生成 allowed_tools，同时在派发前重新检查。串行调用，保留完整调用与结果对。
2. 先缩短大段 text，保留可操作的控件和会话。原文保存在任务内存，用局部编号分页取回。恢复的是历史证据，实际操作前需看最新页面。
3. 按序列化字符预算触发批量压缩。先替换旧结果，再用结构化检查点合并旧轮次，保留最近一轮。进度和失败来自实际返回，决策与下一步由宿主提供。敏感页面不自动写盘。
4. 对同一条轨迹比较原始请求、完整策略和逐项移除。分开记录输入长度、连续公共前缀、证据可取回性与执行限制。无供应商遥测时不推断缓存、费用或答题质量。

## 接入与回退

从源码或已安装包导入 runtime/context.js。下面的 client 是已经连接、按 origin 授权的 PageReflex MCP 客户端。宿主提供 Responses 兼容的模型、策略和任务步数上限。每轮只处理一个函数调用，适用于无需回传 reasoning item 的模型。

```js
import { TaskContext } from 'pagereflex/runtime/context.js';

const ctx = await TaskContext.connect(client, {goal, constraints});
for (let i = 0; i < 32; i++) {
  const {allowed, plan} = policy.current(); // 完整工具名，按需包含 pagereflex_history
  const step = await ctx.turn({
    allowed, plan, // 例如 {decisions, progress, next}，每轮传当前版本
    authorize: (name, args) => policy.check(name, args),
  }, request => openai.responses.create({model, store: false, ...request}));
  recordUsage(step.usage); // 供应商实际返回值，缺失时不要填零
  if (step.done) { handleOutput(step.output); break; }
  policy.observe(step);
}
```

- allowed 仅控制工具名。必须由 authorize 检查动作、参数、目标、会话归属和当前授权，MCP 原有校验继续生效。多个并行调用、非法参数和越权请求会抛错。断流或工具执行状态不明时先核查现场。
- 默认 budget 为 48000 个 UTF-16 代码单元，只计检查点与历史，属于软阈值。最新调用对、控件、目录和计划可能超过预算。preview 仅截取 text 前 1500 个代码单元。按 step 和 offset 读取原始 MCP 结果的 JSON，每次 2048 个代码单元，拼接后解析。无法恢复浏览器服务在返回前已省略的内容。
- 宿主可在轮次间保存 ctx.checkpoint()，同一身份与授权下用 await TaskContext.resume(client, saved) 重建摘要。仅加载宿主可信记录。记录含原始页面、参数和会话标识，默认仅在内存保留，随任务增长。若需持久化，由宿主实施隔离、访问控制、加密与过期清理。重启后重新打开页面并验证。恢复记录不能重建现场或证明上次动作成功。
- 不支持 allowed_tools 时传第三个参数 {stable: false}，将按白名单筛选定义。mask 和 summarize 可独立关闭。restore: false 同时关闭原文预览和历史读取，若还开启压缩就可能永久丢失细节，仅建议诊断使用。完全回退时直接使用原 MCP 客户端。
- 测试用 node --test tests/standalone/context.test.js。下方实验还需安装原生核心和 Chromium，与 npm test 条件相同。

## 配对消融记录

运行 `node benchmarks/context.js`。基于 9aeced1，Node 24.24、Linux x64、预览版 dev.4 原生核心、Chromium 158。先用真实 MCP read 检查适配器，再对三张受控网页分别采集 open 和 23 次 snapshot。每条轨迹回放八组，交替改变允许的工具，保持相同授权和动作。预算调至 7500 以触发压缩。每组累计 24 次动作请求和一次证据探测。raw 为模拟动态工具且不压缩的宿主，rawStable 仅改为固定工具。仓库原 MCP 自身不构造模型请求。

下表来自一次运行。输入按 JSON 序列化的 instructions、tools、input 统计 UTF-16 长度，未匹配量为每轮长度减去和紧邻上轮的连续公共前缀，再求和。没有计入 tool_choice，也没有模拟供应商模板、路由和缓存分块。三列输入对应正文重复 20、300、1000 次。其余列只列长页。

| 策略 | 短页输入 | 中页输入 | 长页输入 | 未匹配量 | 检查点 | 第一步原文 | 取回额外输入 |
|---|---:|---:|---:|---:|---:|---|---:|
| raw |289996|1466320|4406644|4382090|0|可见|0|
| rawStable |343043|1519367|4459691|353268|0|可见|0|
| full |216196|236448|236496|61136|2|7 页|75617|
| noPreview |216196|252381|468495|369560|23|7 页|86787|
| dynamic |162644|182896|182944|158324|2|7 页|48641|
| noPreviewOrRecovery |203703|239893|455979|369164|23|丢失|—|
| noMask |194692|216897|216948|58682|11|7 页|68055|
| noCheckpoint |257838|282663|282717|59621|0|7 页|143062|

- 长页 full 比 dynamic 未匹配量低 61.4%，输入却多 29.3%。短页 rawStable 未匹配量甚至低于 full。缓存不明或页面很短时，先测宿主实际开销。
- 关闭旧结果遮蔽减少了输入，同时更频繁地重写摘要。关闭检查点后未匹配量略降，取回额外输入上升。当前数据不支持所有策略都有独立收益。
- noPreview 保留归档。与其对比，noPreviewOrRecovery 再移除归档和恢复工具，三条轨迹均无法找回第一步原文。恢复探针在宿主拼接并逐项核对原始 JSON，额外输入包括取回请求和最后一次读取。不能据此推断模型会主动取回或理解证据。
- 每种长度仅一条重复观察轨迹，端口、会话和返回内容可能随环境变化。未调用付费模型。上线前应在相同任务、模型和权限下记录实际 cached_tokens、总费用、延迟、正确率及历史证据使用情况。原有 A/B/C 评分不变。

## 真实模型验证

[查看实测、原始请求计量和复现步骤](results/context-live/README.md)。这组实验通过 Codex 读取固定网页轨迹，包含历史证据取回与失败成本，和上面纯字符回放的任务及指标不同。

[双商城自主浏览消融](results/autonomous/README.md)进一步比较真实浏览器动作、失败成本及每次成功的折算成本。
