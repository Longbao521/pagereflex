# 跨站冷启动实验

[实测结果与限制](../../docs/results/transfer-2026-12-28.md) · [训练轨迹和本机反例](fixtures.js) · [公开网站题库](public.json) · [执行](run.js) · [判分](score.js)

每轮先用两个独立端口的本机站点演示 12 条轨迹。训练只传普通浏览动作。程序在浏览器中验证页面、目标标题和请求序列，冻结临时路径库。每个试次都复制原始数据库并启动新访客配置。每站首次访问前，执行器检查该来源没有路径或停止记录。每题轮换四组的执行顺序。

| 组 | 允许的能力 |
|---|---|
| site | 允许页面复用和同来源迁移。在冷启动题上没有本站证据 |
| rule | 无需训练的手写规则。找唯一匹配 `input` 或目标标题的链接，点击后检查标题 |
| links | 从同一训练库的副本移除组合方法，只允许提炼出的单步链接方法 |
| shared | 保留所有提炼结果，允许组合步骤 |

只把入口、确切标题和可选输入传给导航层，不传标准网址、任务类别或请求清单。公开站点的 `expectedUrl` 在判分时比较，本机还检查独立的服务器请求日志。动作核验失败即停止，没有模型接管。输出 `steps` 取自核验步数或手写规则的点击次数，不能用来推断模型节省、全部点击次数或全部网络请求。

## 复算与重跑

在仓库根目录执行。离线复算只需要 Node，检查组别配对、训练来源隔离、结果状态、标题标记、最终网址与本机请求。没有保存网页正文或浏览器状态。复算无法重演当时的网页内容。

```sh
node benchmarks/transfer/score.js docs/results/transfer-public.json
node benchmarks/transfer/score.js docs/results/transfer-local.json
```

重跑需先安装项目依赖并备好 Chrome 或 Chromium，推荐 Node 24。输出文件必须尚不存在。第二条实验命令会访问题库中的公开站点，如需代理请设置 `PAGEREFLEX_PROXY`。本机试验只使用回环地址。两轮都使用临时目录，不会读写日常浏览经验。

```sh
node benchmarks/transfer/run.js local my-local.json
node benchmarks/transfer/run.js public my-public.json
```

运行器记录文件摘要、题目和每次返回。不同时间的网络条件和页面内容可能改变结果。模拟站点的端口也会变化。试验用例经过人工选择，精确标题和部分链接提示已提供。只衡量给定条件下的自动导航。
