# PageReflex · 识途

**A self-learning browser runtime for AI agents.** Learn from ordinary browsing, reuse verified actions, and help the host agent discover which sites can work together.

面向 AI Agent 的开源自学习浏览器运行时。一次成功的网页操作，应能在新任务中被自动发现、复用和验证。

> **Design stage · 设计阶段**　仓库当前提供设计原则、用例、实验计划生成器、离线评分器与交互原型。浏览器运行时、受控测试站、执行器和独立判分器尚未实现。下文没有生产能力声明或实测性能数字。

## What should work / 第一版要证明什么

让 Agent 分别学会查体验、核型号、查报价。在新对话里，给它一款从未查过的商品，要求找出常见问题和两家同规格报价。用户不必录制流程、指定来源或提醒它调用经验。若把问题改为只查官方净重，系统应跳过购物和评价页面。

PageReflex 提供可用能力、来源条件、结构化定位、会话管理和结果验证。主 Agent 决定目标、来源组合与取舍，可信宿主控制授权。公开信息足够时无需登录。掌握下单动作不会获得下单权限。

## Project map / 文档

| 入口 | 状态 |
|---|---|
| [产品边界与十条原则](docs/principles.md) | 已确认 |
| [登录、接管与人工确认](docs/auth.md) | 方向已确认，组件验收待评审 |
| [MVP 范围和里程碑](docs/mvp.md) | 已确认 B 方案（核心完整版）与核心门槛，里程碑待评审 |
| [Benchmark 与判分协议](benchmarks/README.md) | 已确认 B+C+B。均衡目标、分项过线与整批成本检查、学习成本强制报告 |
| [测试环境设计](docs/benchmark-environment.md) | 3.1 已确认。首批仅自建两座模拟商城，外部环境和真实网站后续独立评测 |
| [消融实验](docs/ablation.md) · [网页变化生成器](docs/web-variation.md) | 待评审。按策略验证收益，模拟商城改版并复查修复效果 |
| [24 个合成场景](benchmarks/cases.json) | 用例定义，包含评测答案，禁止发送给被测模型 |
| [人工确认示例](examples/confirm.html) | 本地浏览器打开，离线模拟，自定义 A2UI 1.0 组件子集 |

## Quick start / 检查评测工具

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
