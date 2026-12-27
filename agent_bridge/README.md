# Agent Bridge · 离线运行说明

把达人筛选、邀请计划、议价项数量校验和历史回执核对放到同一次可复现的运行中。无需联网、模型账号、数据库或任何凭据。所有项目、达人、地址、报价和故障均为模拟数据，程序不会入队或发送邮件。

[答卷与工具契约](../answer.md) · [默认报告](report.md) · [错误日志](errors.log) · [样例输入](fixtures/fixtures.json)

## 快速复现

使用 Python 3.10 或以上版本，运行和测试仅用标准库。以下命令从仓库根目录执行。

```sh
python -B agent_bridge/agent_bridge.py
python -B -m unittest discover -s agent_bridge -v
```

如果当前已经在 `agent_bridge/` 内，执行 `python -B agent_bridge.py` 和 `python -B -m unittest -v` 即可。Windows 终端若中文乱码，可在 `python` 后加 `-X utf8`。

本地实测环境为 Windows、Python 3.11.7。默认运行的标准输出如下。

```text
report.md: 141 decisions | errors.log: 6 isolated errors
```

**28 个测试全部通过。** 141 指五类判断的条数，包含逐行判断、任务摘要和独立回执。日志中的 6 条预置异常用于验证隔离，后续任务 `following` 仍正常查到 1 位达人。

## 从报告核对一个项目

默认任务 `pool` 要求在已有候选池内筛选美国地区、名称含 beauty、粉丝 10 万至 50 万的 TikTok 达人。目标为 100 个不同有效收件人。以下三行摘自本次运行的报告。

| 任务 | 轮次 | 累计输入 | 可邀请 | 仍缺 |
|---|---:|---:|---:|---:|
| pool | 1 | 100 | 85 | 15 |
| pool | 2 | 115 | 97 | 3 |
| pool | 3 | 118 | 100 | 0 |

- 在报告中搜索 `pool/P100/101/C101`。四段依次为任务、项目、输入行号和达人标识。C101 与 C008 邮箱相同，跨轮只计一次。展开“待审核名单”可查入选行。
- 这 118 行只含 P100 的计划，不含其他项目。完整报告另有 P101 的 2 个入选对象。报告中的 102 个待审行分属两个项目。
- `回执/P-HISTORY/B02/C004` 来自独立的历史批次。投递预算耗尽必须由投递端重试。不能据此推断 P100 已发送，或让 Agent 补发。

## 输入、配置和输出

默认读取脚本所在目录下的 `fixtures/fixtures.json`。用以下命令把复跑结果放在独立目录，避免改动默认输出。

```sh
python -B agent_bridge/agent_bridge.py --fixtures agent_bridge/fixtures/fixtures.json --out replay
```

| 数据 | 内容及可信边界 |
|---|---|
| `creators` | 模拟平台候选，含 `creatorId`、`platform`、布尔 `hasContact` 和业务字段。过滤保留原顺序。粉丝量和均播量字段为 `followers`、`avgViews`。 |
| `projects` | 按项目 ID 索引的可信快照。`expired` 为平台已判定的过期标记，`emails` 为内部解析结果，`history` 按达人 ID 记录项目内历史状态。模拟地址均使用 example.com。 |
| `threads` | 按线程 ID 查币种与交付项。CLI 只对比数量，无法据此认定金额合理、条款匹配或订单成立。 |
| `tasks` | 每条带 `id`、`tool`、`params`。筛选任务可另带 `plan`，包含 `projectId` 和本轮目标 `target`（1–200）。它是本地编排选项，不是工具输入字段。 |
| `receipts` | 由项目、批次、达人和状态组成的独立回执，按行解释。不按达人 ID 跨项目或跨批次关联。 |
| `faults` | 仅用于离线故障注入，按工具名和完整参数匹配。只将允许展示的状态及等待时间传回。 |

筛选默认 TikTok、Global、all、pro。数值区间包含端点，关键词在名称中进行不区分大小写的子串匹配。默认以平台返回顺序为排序依据，传入 `sort_key` 时用 `sorted` 稳定排序，同键保持平台顺序。首次命中同一达人标识优先，历史已排队或已发送的对象不再加入。邮箱只在可信端作去空白、大小写归一及基础格式检查，不验证真实可达性。

单次超过 1,000 行直接拒绝。符合条件的不同邮箱按稳定顺序保留前 200 个，超出部分为计划层 `skipped/batch_limit`。补筛每轮只取缺口数，旧行优先。达到目标、项目过期、触及输入边界或候选耗尽即停止，不额外发起付费搜索。

### 如何复核错误隔离

`errors.log` 为逐行 JSON，位置以 1 起算。查询 `tasks[7]` 时查看输入数组第 7 条。该条故意存为截断的 JSON 字符串，外层文件本身仍是合法 JSON。

| 位置 | 预置异常 | 处理 |
|---|---|---|
| 6、7 | 缺项目字段、单条 JSON 损坏 | 分别记录 `missing_field`、`invalid_json`，继续下一条 |
| 8 | 429 | 显示 `Retry-After` 12 秒，不自动重放 |
| 9、10 | 401、403 | 分别提示重新认证、停止并核查权限 |
| 11 | 指定自定义邮箱 | 拒绝越权参数，不调用工具，不回显地址 |

退出码 0 表示批任务运行完成，单项异常单独记账。整个文件不可读取、无法解析或顶层缺少任务集合时，CLI 会写入错误并返回 2。整份 JSON 破损时无法可靠恢复其中的记录。

### 真实接入位置

`run(data, call_tool=...)` 接收形如 `call_tool(tool_name, params)` 的可调用对象。默认绑定 `FixturePlatform.call_tool`。真实接入的替换位是 `HttpsPlatform`，用法为 `run(data, HttpsPlatform().call_tool)`。

| 环境变量 | 约束 |
|---|---|
| `AGENT_BRIDGE_BASE_URL` | 必填，必须以 `https://` 开头，否则记为 `insecure_endpoint` |
| `AGENT_BRIDGE_TIMEOUT` | 秒，0–60，默认 10 |

适配器只持有这两项配置，不读取密钥或会话，鉴权由受控网关注入。发请求前先做与模拟端相同的参数校验，越权参数在本地拦截。网络调用尚未实现，目前返回 `ToolError(501)`，在日志中记为 `tool_failure`，不会中断其他任务。实际接入时由服务端执行身份解析、归属校验、配额预检和服务端去重，并需先核实平台能否提供只读预检及可关联的逐行回执。

仓库根目录的 `.gitignore` 排除 `.env`、密钥文件、`__pycache__/` 和 `replay/`。

当前只实现离线规则和接入边界。未接入真实 MCP 服务、n8n 实例或付费搜索，未测试真实投递。Skill、MCP 与 n8n 的结构骨架、线上操作、队列重试与凭据管理见[第 4 题](../answer.md)。

## 输出一致性与自查

报告和日志使用 UTF-8 与 LF 换行，不插入时间戳。根目录文件是本次生成结果的原样副本，默认命令仅写入 `agent_bridge/`。自定义 `--out` 时仅写入指定目录。下面的命令可在复跑后逐字节核对，包括仓库根目录的两份副本。

```sh
python -c "from pathlib import Path as P; names=('report.md','errors.log'); assert all(P(n).read_bytes()==(P('agent_bridge')/n).read_bytes()==(P('replay')/n).read_bytes() for n in names); print('identical')"
```

本次在本地核对了筛选边界、逐行去重、异常隔离、投递状态、议价项数量及文件一致性。使用两次独立运行对照，报告和日志分别完全相同。新增 `HttpsPlatform` 与 `sort_key` 后重新生成，默认输出摘要与此前一致，完整文件摘要如下。

| 文件 | SHA-256 |
|---|---|
| report.md | `5f7ba6450edf9def55135aa6dca7ae7591b3e9f41d2ab85ba40191995eb9940f` |
| errors.log | `c906c8499df96e184c5489d753c19ca2fa4863c2979fa21f0faac1bb5f4f7527` |

首次集成运行时，单测中构造的数据已通过，默认文件却始终只得到 85 个不同有效地址。用 `python -B -m unittest test_agent_bridge.WorkflowTests.test_fixture_rounds`（在 `agent_bridge/` 下）定位并修正 15 条模拟地址后，三轮达到预期。此测试现直接读取随仓库交付的样例。运行输出由程序生成，没有手改报告或日志。
