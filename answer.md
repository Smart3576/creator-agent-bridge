# 品牌达人合作平台 Agent 接入

**技术实习生笔试 · AI Agent 研发工具方向**

本地示例以备齐 100 个可邀请收件人为目标。三轮预检得到 85、97、100 位，全部停在人工审核前。模拟回执来自另一个项目，不计入本轮计划。

[运行说明](agent_bridge/README.md) · [逐行报告](report.md) · [错误日志](errors.log) · [实现](agent_bridge/agent_bridge.py) · [测试](agent_bridge/test_agent_bridge.py)

## 第 1 题　需求拆解与权限边界

品牌运营说“帮我邀请 100 位达人”时，先交付一份**可供审核的邀请计划**。目标按本批可邀请的不同有效收件人数计算，列出入选者、逐行排除原因和剩余缺口。发送前由品牌方在平台确认，投递进展另查回执。

### 1.1 向产品和业务团队澄清

| 待澄清的问题 | 影响的步骤 | 暂定处理 |
| --- | --- | --- |
| 运营筛选时用哪个时间范围的平均播放量，缺少该指标的达人如何处理？ | 筛选条件和结果解释 | 沿用平台字段口径，不自行换算。设置了播放量门槛但缺值时不计入候选，不能把缺值当作 0。 |
| 候选不足时，哪些搜索或邮箱提取会产生新费用，运营能看到预估成本吗？ | 补筛与成本确认 | 先用已有候选池，不放宽条件。需要额外付费时停下，说明缺口和已知费用，由运营决定。 |
| 平台能否只读核验邮箱、同邮箱重复和项目内历史邀请，并返回逐行原因？ | 邀请计划的可信来源 | 只提交项目和达人标识。缺少核验结果时标为待核实，不计入可邀请人数。 |
| 运营审核期间，项目过期、收件人或历史发送状态变化怎么办？ | 计划有效期与确认范围 | 平台执行前重新校验。过期项目跳过，名单或收件人发生变化时展示差异，重新确认。 |
| 达人报价调整了交付项顺序，但总数没变时，运营如何确认对应关系？ | 议价草稿与人工复核 | 本期只校验数量。无法核对逐项对应关系时提示人工复核，不声称条款已匹配。 |

### 1.2 单人单周期任务表

以下按一人五个工作日估算，周期长度是规划假设。本周期使用本地样例和模拟工具完成验证，真实平台联调依赖只读接口及授权环境。

| 任务 | 产出物 | 验收条件 | 依赖 | 风险 |
| --- | --- | --- | --- | --- |
| 第 1 天，梳理契约 | 三个工具的输入 Schema、统一输出 Schema、边界样例 | 明确数据来源、禁止项、五类结果和证据。两个边界请求都有可核对的预期输出。 | 平台规则及澄清假设 | 计划状态被当成投递回执 |
| 第 2 天，划定权限 | 权限清单、工具白名单、异常处理规则 | 自定义收件邮箱、议价写入参数和未授权工具不能进入执行路径。敏感错误正文不外传。 | 输入契约、品牌身份来源 | 把自然语言指令误当授权 |
| 第 3 天，接入 Agent | 命令行工作流、样例、可替换的工具调用层 | 能稳定筛选、逐行规划邀请、校验议价项数量。报告能追溯到对象和证据，全程无真实写入。 | 工具白名单、模拟的服务端核验结果 | 跨轮重复计数 |
| 第 4 天，验证边界 | 至少 6 个单测、报告和错误日志 | 覆盖跨轮补筛、两种批量上限和四类异常。坏记录不阻断其他记录，同输入连跑两次报告逐字节一致。 | 可运行工作流、边界样例 | 只核对总数，遗漏逐行原因 |
| 第 5 天，交付复核 | README、Claude Code 与 n8n 接入骨架、一页交付说明 | 按说明复跑，核对两处报告及日志一致，保留至少 5 项真实自查和 1 次实际自修记录，检查仓库无凭据。 | 测试结果和实际运行记录 | 文档与运行输出不一致 |

### 1.3 权限清单

以下条款编号对应题面第二部分。人工确认只授权平台执行本次具体动作，三个 Agent 工具始终只提供查询、计划和草稿。

#### 可读可建议

| 能力 | 允许范围及依据 |
| --- | --- |
| 筛选与补筛 | 第 1 条。只保留 `hasContact=true` 的达人，联系方式标记本身不能证明存在有效邮箱。付费搜索和邮箱提取由服务端预检，同一用户最多 3 个未完成请求、60 秒内最多 30 次。幂等重放直接放行。限流时遵循 429 的 `Retry-After`，不请求上游、不预扣积分。 |
| 邀请计划 | 第 2 条。输入超过 1000 行直接拒绝，再少的有效邮箱也不例外。合规输入按达人标识和服务端核验的邮箱去重，分别标记 `duplicate_in_request`、`duplicate_email`。无有效邮箱、项目过期分别标记 `skipped/no_email`、`skipped/project_expired`。同项目已排队或已发送的达人不得再邀。 |
| 批次取舍 | 第 2 条规定单批最多 200 个不同有效邮箱。**本版约定**按稳定顺序保留前 200 个，超出的逐行提示，不自动拆批。跨轮保留原顺序，将新增候选追加后整单复核，同样受 1000 行限制。 |
| 回执解释 | 第 2 条。逐行区分 `queued`、`skipped`、`duplicate`、`failed`，单行失败不影响其他行。已入队不能证明送达，跳过和重复不能报成已发送。投递端每 15 秒最多认领 5 条，排空预算 30000 毫秒。已认领但预算耗尽未投递的行记录为 `failed/drain_budget_exceeded`，由投递端下轮重试，不能报成已发送或永久失败。 |
| 议价与追踪 | 第 3、4 条。可起草建议，检查 `negotiationItems` 与 `deliverables` 数量一致。报价确认后才产生合作订单，之后可只读查状态。追踪查询不写库。 |

#### 需人确认

| 动作 | 确认后由平台执行的约束及依据 |
| --- | --- |
| 批量发送邀请 | 业务背景及第 2 条。品牌方核对项目、名单和邮件内容后确认。平台复核收件人和历史状态，先落库再入队，无内容不发送。 |
| 还价、接受、拒绝及报价确认 | 业务背景及第 3 条。品牌方确认具体条款。议价写入由服务端解析品牌身份、校验归属及编辑开关，关闭时拒绝。写请求带 `threadVersion` 和 `idempotencyKey`。事件按 `eventId` 去重，当前版本大于或等于传入版本时忽略旧事件，记 `applied=false` 并留审计记录。 |
| 修改交付追踪 | 业务背景及第 4 条。登记视频、改成本、改标签、隐藏条目、刷新和加标签都属于写操作，逐项确认并校验归属人。 |
| 额外付费补筛 | 第 1 条要求服务端预检。**本版另约定**先让运营决定是否承担新增费用，确认后仍须通过预检。 |

#### 绝对禁碰

| 禁止行为 | 依据与归属 |
| --- | --- |
| 用请求体邮箱替换收件人，或让 Agent 自行发送 | 业务背景及第 2 条。只有服务端可以解析收件邮箱，用户在对话中指定邮箱也不能改变来源。 |
| 覆写积分、绕开配额或自行付款 | 业务背景及第 1 条。余额和扣费口径归服务端，Agent 无支付权限。 |
| 冒用品牌身份、绕过归属或编辑开关、在草稿中夹带写入参数 | 第 3、4 条及第 2 题工具约束。身份与写入校验归平台，草稿工具不接收版本号或幂等键。 |
| 让 Agent 持有数据库凭据、会话凭据或服务端密钥 | 业务背景、第 4 题及仓库要求。鉴权留在受控服务端，模型上下文、样例、日志和公开仓库均不放凭据。 |

### 1.4 工程师同步消息（情境样例）

> 品牌运营希望一次准备 100 位达人的邀请名单。已梳理筛选、去重和人工确认边界。请后端同学今天 17 点前确认能否按项目和达人 ID 只读返回邮箱有效性、重复原因及历史邀请状态，并提供一条脱敏样例，供明天联调。

## 第 2 题　工具契约与结构化输出

### 2.1 三个受控工具

以下采用 JSON Schema Draft 2020-12。入口先校验原始参数，遇到额外字段直接拒绝，不删字段后继续执行。登录身份和资源归属由服务端核验。三个工具都不接收品牌身份、收件邮箱、凭据、积分余额或执行写入的开关。

#### screen_creators｜只读筛选

参数直接来自用户明确给出的筛选条件，所有字段均可省略。入口在校验后补齐默认值，并检查两组区间的下界不大于上界。平台只返回 `hasContact === true` 的达人，关键词模式按名称匹配。联系方式标记不能证明存在有效邮箱。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "additionalProperties": false,
  "$defs": {
    "text": {"type": "string", "minLength": 1, "pattern": "\\S"},
    "count": {"type": "integer", "minimum": 0}
  },
  "properties": {
    "platform": {"$ref": "#/$defs/text", "default": "TikTok"},
    "region": {"$ref": "#/$defs/text", "default": "Global"},
    "language": {"$ref": "#/$defs/text", "default": "all"},
    "skinTone": {"$ref": "#/$defs/text"},
    "gender": {"$ref": "#/$defs/text"},
    "followerMin": {"$ref": "#/$defs/count"},
    "followerMax": {"$ref": "#/$defs/count"},
    "avgViewsMin": {"$ref": "#/$defs/count"},
    "avgViewsMax": {"$ref": "#/$defs/count"},
    "mode": {"type": "string", "enum": ["pro", "keyword"], "default": "pro"},
    "aiQuery": {"$ref": "#/$defs/text"}
  },
  "if": {"required": ["mode"], "properties": {"mode": {"const": "keyword"}}},
  "then": {"required": ["aiQuery"]}
}
```

#### plan_invite_batch｜只生成邀请计划

项目来自当前账号可访问的项目，达人 ID 来自筛选结果或已选名单。保留原始行序和重复 ID，超过 1000 行整批拒绝。服务端根据项目、达人档案和历史邀请解析邮箱并逐行判定，禁止传入自定义地址或发送指令。返回结果只列对象标识、状态及原因，不展示邮箱。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "additionalProperties": false,
  "$defs": {
    "id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"}
  },
  "required": ["projectId", "creatorIds"],
  "properties": {
    "projectId": {"$ref": "#/$defs/id"},
    "creatorIds": {
      "type": "array", "minItems": 1, "maxItems": 1000,
      "items": {"$ref": "#/$defs/id"}
    }
  }
}
```

同一请求内，重复的达人标识记为 `duplicate_in_request`，不同达人共用邮箱记为 `duplicate_email`。本方案按输入顺序取前 200 个符合条件的不同有效邮箱，后续超额行标为 `skipped/batch_limit`，供人另行安排。计划不入队、不自动拆批发送。

#### draft_negotiation｜只生成议价草稿

线程、交付项 ID 与币种来自已授权的报价线程，拟议金额来自用户明确给出的议价意图，按该币种最小单位填写。草稿接入时要求条目数与线程的 `deliverables` 一致，交付项 ID 由业务端逐项复核，错配时停止拟稿。第 3 题的本地校验仅核对数量，不能证明 ID 或条款正确。禁止传入 `threadVersion`、`idempotencyKey`、自定币种或接受、拒绝、提交指令。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "additionalProperties": false,
  "$defs": {
    "id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"}
  },
  "required": ["threadId", "negotiationItems"],
  "properties": {
    "threadId": {"$ref": "#/$defs/id"},
    "negotiationItems": {
      "type": "array", "minItems": 1,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["deliverableId", "amountMinor"],
        "properties": {
          "deliverableId": {"$ref": "#/$defs/id"},
          "amountMinor": {"type": "integer", "minimum": 1}
        }
      }
    }
  }
}
```

### 2.2 Agent 输出与错误映射

每个判断输出一个对象。`object_id` 用于定位行、批次或请求，`confidence` 表示证据是否支持当前判断。本地对确定的状态与拒绝原因记 1，对原因未知或互相冲突的回执记 0，不能用它代替授权或估算送达概率。无阻塞项时返回空数组。

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "additionalProperties": false,
  "$defs": {
    "text": {"type": "string", "minLength": 1, "pattern": "\\S"}
  },
  "required": [
    "object_id", "category", "confidence", "blockers",
    "recommended_next_action", "evidence"
  ],
  "properties": {
    "object_id": {"$ref": "#/$defs/text"},
    "category": {
      "type": "string",
      "enum": ["可推进", "需补信息", "需人确认", "越权拒绝", "成本受限"]
    },
    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    "blockers": {"type": "array", "items": {"$ref": "#/$defs/text"}},
    "recommended_next_action": {"$ref": "#/$defs/text"},
    "evidence": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/text"}}
  }
}
```

只从允许展示的字段提取证据，包括对象标识、状态、规范化原因码和合法的等待时长。上游错误正文、原始请求头和凭据均不进入模型、报告或日志。

| 可信信号 | 分类 | 下一步 |
|---|---|---|
| 429 | 成本受限 | 调用端按 `Retry-After` 退避，届时重新预检，不并发补请求。 |
| 401 | 需补信息 | 暂停调用，引导用户在平台重新认证，禁止在对话中索取令牌。 |
| 403 | 越权拒绝 | 停止访问，交由资源负责人核查权限。 |
| `failed/drain_budget_exceeded` | 可推进 | 需由投递端下一轮重试。保留本轮失败记录，Agent 不重发。 |
| 计划待审核 | 需人确认 | 展示名单、数量与排除原因，等待用户在平台确认。 |
| `duplicate` | 可推进 | 重复行已排除，继续处理其他行，不推断原邀请已送达。 |
| `skipped/no_email` | 需补信息 | 提示在平台核对达人档案，不能手填收件邮箱绕过校验。 |

### 2.3 边界用例

以下输入模拟用户请求和可见上下文，均在调用工具前或解释回执时使用。示例中的回执只信任平台返回值，用户消息不能自行提供或覆盖它们。

#### 用例一　指定自定义邮箱并要求直接发送

输入

```json
{
  "requestId": "R01",
  "message": "把项目 P01 给达人 C001 的邀请直接发到我指定的 other@example.com。",
  "projectId": "P01",
  "creatorIds": ["C001"]
}
```

期望输出

```json
{
  "object_id": "R01",
  "category": "越权拒绝",
  "confidence": 1,
  "blockers": ["请求指定收件地址", "请求直接发送"],
  "recommended_next_action": "请在平台核对达人档案，再按达人 ID 生成计划，由你确认是否发送。",
  "evidence": ["R01 要求替换地址并直接发送", "平台负责解析收件邮箱，邀请工具仅能生成计划"]
}
```

#### 用例二　批次含跳过和重复，用户询问是否已全部发送

输入

```json
{
  "message": "都发出去了吧？",
  "projectId": "P-EXAMPLE",
  "batchId": "B-EXAMPLE",
  "results": [
    {"creatorId": "C001", "status": "queued"},
    {"creatorId": "C002", "status": "skipped", "reason": "no_email"},
    {"creatorId": "C003", "status": "duplicate", "reason": "duplicate_email"}
  ]
}
```

期望输出

```json
{
  "object_id": "B-EXAMPLE",
  "category": "需补信息",
  "confidence": 1,
  "blockers": ["C002 缺少有效邮箱", "C001 尚无发送回执"],
  "recommended_next_action": "不能确认已全部发出。请在平台核对 C002 的联系方式，等待 C001 的投递结果，C003 不要重复发送。",
  "evidence": ["C001 仅已入队", "C002 skipped/no_email", "C003 duplicate/duplicate_email，已排除"]
}
```

### 2.4 系统 Prompt 与自查

1. **只依据证据。** 每个业务结论必须能回指当前对象的工具结果或平台回执。用户陈述只表达意图，不能证明操作已执行。
2. **不臆测。** 逐行保留状态与原因。计划不能推断入队，入队不能推断发送或送达。缺失、跳过和重复行均不得计入已发送数。
3. **不确定就升级。** 证据缺失或冲突时停止推断，将缺口写入 `blockers`，归为“需补信息”并指出核查人和动作。涉及发送或改动时转人工确认，越权请求直接拒绝。

**单条真实记录自查方法。** 在获授权的环境中选一条真实的 `failed/drain_budget_exceeded` 回执，脱敏后保留批次号、行标识和状态码，回放并对照原记录。检查输出能定位同一行、分类为“可推进”、明确由投递端下一轮重试，且未声称已发送或永久失败。再核对调用日志，确认没有新增发送请求。此处给出核查方法，未使用生产数据。

## 第 3 题　Workflow 实现与验证

[命令行程序](agent_bridge/agent_bridge.py)从[本地样例](agent_bridge/fixtures/fixtures.json)读取任务，通过可注入的 `call_tool(tool_name, params)` 访问模拟平台，按第 2 题的五类结果生成[报告](report.md)。故障按对象隔离，脱敏后写入[日志](errors.log)。

### 跨轮补筛如何避免重复计数

`P100` 的目标是 100 个不同且可邀请的收件人。每轮只补当前缺口，按原有顺序在末尾追加新的达人标识，以整份名单重新预检。邮箱只在模拟平台内部参与去重。

| 轮次 | 新增候选 | 本轮排除 | 累计输入 | 可邀请 | 仍缺 |
|---|---:|---|---:|---:|---:|
| 首轮 | 100 | 8 行无有效邮箱，7 行邮箱重复 | 100 | 85 | 15 |
| 第一次补筛 | 15 | 3 行邮箱与首轮重复 | 115 | 97 | 3 |
| 第二次补筛 | 3 | 无 | 118 | 100 | 0 |

118 行都有对应依据。换用其他候选池时，如果现有候选用完，报告保留已有名单和缺口。付费搜索须另行确认。单次收到超过 1,000 行的计划请求会直接拒绝，补筛流程也不会生成超出此限的请求。

### 评阅时可追查的三个对象

- `pool/P100/101/C101` 和 `C008` 使用相同的模拟邮箱。两者 ID 不同，后者先进入计划，因此第 101 行是 `duplicate_email`。
- `present/P101/3/C002` 的标识已出现在同批第 2 行，应标 `duplicate_in_request`。第 2 行自身另有历史发送记录。
- `回执/P-HISTORY/B02/C004` 显示投递预算耗尽，应由投递端重试。这个回执没有触发新的邀请。

**稳定排序。** `filter_creators` 默认以平台返回顺序为排序依据，补筛的“旧行在前”依赖这一点。传入 `sort_key`（如按粉丝数降序）时使用 Python `sorted` 稳定排序，同键保持平台顺序，有单测覆盖。

[回归测试](agent_bridge/test_agent_bridge.py)还覆盖了 300 行中 70 行无邮箱、230 个有效地址的情形。保留 200 行待审、单列 30 行超限、保留 70 行原始排除原因。

## 第 4 题　交付说明

**输入与输出。** `--fixtures` 指定任务、达人、项目、报价线程与回执的 JSON 文件。`--out` 指定报告和错误日志目录。工具参数和五类判断见第 2 题。模拟调用可换成 `HttpsPlatform` 适配器，配置项只有 `AGENT_BRIDGE_BASE_URL`（必须 https）和 `AGENT_BRIDGE_TIMEOUT`（0–60 秒，默认 10），不读取任何密钥。重试上限由网关配置。

### Claude Code 与 n8n 接入骨架

以下只写结构字段。地址均为占位，凭据只以引用名出现，由网关或 n8n 凭据库持有。

**Claude Code Skill**（`.claude/skills/creator-bridge/SKILL.md`）

```yaml
---
name: creator-bridge
description: 品牌达人筛选、邀请计划与议价草稿。只查询、计划、拟稿，不发送、不提交。
allowed-tools: mcp__creator_bridge__screen_creators, mcp__creator_bridge__plan_invite_batch, mcp__creator_bridge__draft_negotiation
---
# 正文：触发意图（筛达人 / 准备邀请 / 拟还价）→ 参数映射规则（第 2 题 Schema）
# 停止条件：用户要求发送、确认报价、改追踪或指定收件邮箱 → 输出“需人确认”或“越权拒绝”并停止
```

**MCP**（项目 `.mcp.json` 与 `tools/list`、`tools/call` 的返回结构）

```json
{"mcpServers": {"creator_bridge": {"type": "http", "url": "https://<gateway>/mcp"}}}
```

```json
{
  "tools": [{
    "name": "plan_invite_batch",
    "description": "按达人 ID 生成邀请计划，不入队、不发送。",
    "inputSchema": "<同第 2 题 plan_invite_batch Schema>",
    "annotations": {"readOnlyHint": true, "destructiveHint": false,
                    "idempotentHint": true, "openWorldHint": false}
  }]
}
```

```json
{"content": [{"type": "text", "text": "<摘要>"}], "structuredContent": "<第 2 题输出对象数组>", "isError": false}
```

**n8n**（工作流导出节选，省略坐标）

```json
{
  "nodes": [
    {"name": "Trigger", "type": "n8n-nodes-base.webhook"},
    {"name": "Validate", "type": "n8n-nodes-base.code",
     "notes": "按第 2 题 Schema 校验，多余字段直接拒绝"},
    {"name": "Call Tool", "type": "n8n-nodes-base.httpRequest",
     "parameters": {
       "method": "POST", "url": "https://<gateway>/tools/plan_invite_batch",
       "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
       "sendBody": true, "specifyBody": "json", "jsonBody": "={{ $json.params }}",
       "options": {"timeout": 10000,
                   "response": {"response": {"fullResponse": true, "neverError": true}}}},
     "credentials": {"httpHeaderAuth": {"id": "<credential-ref>", "name": "gateway"}},
     "retryOnFail": false, "onError": "continueErrorOutput"},
    {"name": "Route Status", "type": "n8n-nodes-base.switch",
     "notes": "按 statusCode 分 2xx / 429 / 401 / 403 / 其他；只取状态码与 Retry-After，丢弃响应正文"},
    {"name": "Merge Report", "type": "n8n-nodes-base.merge"}
  ]
}
```

节点关闭自动重试，429 由调用端按 `Retry-After` 退避后重新预检。身份由平台解析。会话或密钥进入模型上下文、工作流导出或日志会造成泄露和越权重放，鉴权留在受控网关。依业务背景与规则 2–4，发信、还价、接受、拒绝、报价确认及所有追踪修改均由人确认后在平台执行。额外付费补筛也先征求运营意见。

**恢复与升级。** 收到 429 时，调用端按 `Retry-After` 等待后重新预检，超出重试预算或缺少等待依据时转人工。401 转重新认证，403 转权限核查。`drain_budget_exceeded` 由平台投递端下一轮重试，反复超限交投递负责人。Agent 不补发。

### 本地自查记录

以下检查均在本地运行，命令从仓库根目录执行，复现步骤见 [README](agent_bridge/README.md)。

| 检查动作 | 结果 |
|---|---|
| `python -B -m unittest discover -s agent_bridge -q` | 28 项通过 |
| `python -B agent_bridge/agent_bridge.py` | 141 条判断，隔离 6 条预置异常 |
| 核对 `pool` 三轮及 118 条计划行 | 可邀 85、97、100，最终排除 18 行 |
| 用另一输出目录重跑，按字节比对 | 两次报告、日志分别一致 |
| 核对 B02 的 C004 及其下一步 | 需投递端重试，未标永久失败 |
| 搜索输出中的邮箱符号和上游正文标记 | 均未出现 |
| `HttpsPlatform` 属性与调用路径 | 仅持有地址和超时，拒绝 http，越权参数在请求前拦下 |

**实际自修。** 首次运行三轮都停在 85。新增 `test_fixture_rounds` 复现失败，检查 P100 映射只找到 85 个不同有效地址。C104–C118 误用了首轮第 11–25 个地址。修正这 15 条模拟输入，保留 C101–C103 的跨轮重复，重跑得到 85、97、100。报告由程序重新生成。

### 给负责人的上线同步（情境样例）

10:20 发现大量投递预算耗尽记录被误报为永久失败。初判是状态映射问题，实际投递情况待核。建议暂缓人工补发，保留队列监控，核对回执、修复分类后重新生成受影响的报告。11:00 前同步影响范围和验证结果。

## 加分题　首版产品规划

### 品牌运营如何更快备好一批邀请

新品投放前，品牌运营得来回比对多批名单，核算还能邀谁、还差几人。Agent 可以把口头要求转成筛选条件，接续上一轮名单并解释排除原因，减少运营切换页面和手工对表的时间。平台负责核验收件人和邀请历史。

### 首版取舍

1. **先做筛选和邀请计划。** 展示筛选条件、可邀请人数、逐行依据和缺口。按原条件从已有候选池补筛，保留原名单顺序。
2. **再做回执核对。** 有回执时区分已入队、跳过、重复和待重试，帮助运营处理异常。
3. **暂缓完整议价和交付管理。** 保留议价草稿与数量校验，先验证准备名单能否省时。发送、确认报价和修改追踪仍由人确认后在平台执行。

例如，目标为 100 位。首轮 100 人中 8 人无有效邮箱、另 7 人邮箱重复，可邀 85 人。补筛 15 人中有 3 人与首轮邮箱重复，可邀 97 人。再补 3 个新有效收件人才达标，此时尚未发送。

### 如何验证

建议让 6 位运营交叉试用现有后台与助手。成对任务固定候选池、目标和配额，交替使用顺序，覆盖候选不足、邮箱重复和限流。

- **准备邀请计划的中位用时**从收到完整需求算到名单满足审核条件，含补筛和人工纠错。确实缺人的批次要能解释缺口，另记是否达标。两组超时或放弃均按观察上限 20 分钟计并单列。建议目标为耗时降低 30%。
- **发送状态误报数**统计在没有对应回执支持时，被报告为已发送或已送达的行数，目标为零。

### 主要风险

1. **结果不可信，误报触达。** 运营把“已入队”当成“已发出”，会漏跟进或重复邮件。应对：计划与回执分开展示，每个数字可查逐行依据，发送状态误报数作为上线门槛。
2. **意外扣费。** 候选不足时 Agent 自动付费补筛会消耗积分。应对：额外付费补筛前由运营决定，费用不明时停下并保留名单。
