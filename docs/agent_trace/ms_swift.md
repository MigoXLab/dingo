# ms-swift converter 用户说明

使用 `dataset.format="ms_swift"` 读取 Agent 轨迹 JSONL：每行一个 JSON 对象，
包含 `messages` 数组，一行转换成一个评估样本。本地目录输入只读取 `.jsonl` 文件。
下文介绍通过 prepare 适配的 17 个指标，只处理主轨迹，不展开 `sub_agent_trajectory`。
另外，[RuleAgentTraceReasoningSparsity](#reasoning-sparsity) 和
[RuleAgentTraceEmptyAssistantTurn](#empty-assistant-turn) 直接读取原始 `messages`，
无需 prepare；`RuleMsSwiftSchema` 直接读取完整原始记录。

converter 只为 `evaluator[].evals` 中选中的指标生成辅助字段，并保留原始记录。
下文通过 prepare 适配的每个指标单独配置 `evaluator[].fields`，映射到自己的 `<指标名>_<字段名>`。
全部指标同时选择时共生成 26 个辅助字段；同一指标重复配置时，每条记录只转换一次。
每个 preparer 独立提取；源字段缺失、类型错误或其他提取异常只会使该指标负责的
辅助字段置为空，不会阻断同一条记录的其他 preparer。当前 26 个辅助字段的运行时
类型均为字符串，因此失败值均为 `""`；合法的空工具调用仍保留为 JSON 字符串
`{"tool_calls":[]}`（或对应的合法空结构），不与提取失败混淆。
9 个 Agent Rule 和 8 个 Agent LLM metric 收到空 `content` 时会立即返回各自的
字段空值标签 `<类名>.ContentNull`，不再执行后续质检逻辑；具体指标名仍记录在
`EvalDetail.metric` 中。LLM metric 也不会创建客户端或发起模型请求。

下文每节都给出 **fields 配置、源字段映射、转换步骤、输入示例和转换结果**。
`content` 辅助字段的实际类型是 **JSON 字符串**；为便于阅读，示例展示其
**解析后的 JSON 值**。表格中的 `tool_calls`、`steps` 等路径也指解析后的值。
`prompt` 和 `context` 的实际值则在各节中单独说明。示例只展示输入适配，不代表指标已判定通过或失败。

## 一、输入约定

- 完全空 assistant 回合使用 `fields: {"messages": "messages"}`，由 `RuleAgentTraceEmptyAssistantTurn` 完整遍历所有 assistant，统计 content、reasoning_content 均为空且无工具调用的回合数量；不检查 loss，数量大于 0 即 `status=true`，文案不输出位置。支持 `jsonl` 和 `ms_swift`，不生成辅助字段，见[本规则章节](#empty-assistant-turn)。
- reasoning 稀疏特征使用 `fields: {"messages": "messages"}`，在规则内统计当前轨迹 assistant 的空 `reasoning_content` 占比；默认严格大于 `0.7` 时添加 `AGENT_TRACE_QUALITY.RuleAgentTraceReasoningSparsity` 标签并设置 `status=true`，未超过时为 false，文案不包含位置。保存设置和可运行示例见[本规则章节](#reasoning-sparsity)。该规则也可配合 `jsonl` converter 使用，不产生辅助字段。
- converter 保留原始记录并为所选指标生成辅助字段，不执行完整交付格式校验。需要检查《轨迹数据的标准化格式》时，配置不带 `fields` 映射的 `RuleMsSwiftSchema`；该规则直接读取完整原始记录，并与其他指标独立执行。
- 顶层必选字段为：`messages`、`tools`、`termination`、`source`、`harness`、`model`、`total_rounds`、`total_tool_calls`、`tool_counts`、`reasoning_total_tokens`、`tool_defs_tag`、`missing_tool_defs`、`tool_call_tag`、`tool_call_check`、`server_tool_calls`、`metadata`、`completeness_tag`、`completeness`。字段必须存在且类型正确，允许规范明确支持的空字符串、空数组或空对象。
- `sub_agent_trajectory` 和 `sub_agent_relay_mounts` 是可选字段；存在 `sub_agent_trajectory` 时递归校验每个子轨迹。子轨迹不要求顶层专属的 `completeness_tag` 和 `completeness`。
- 所有消息必须包含字符串型 `role` 和 `content`；允许的角色为 `system`、`developer`、`user`、`assistant`、`tool`。assistant 消息还必须包含字符串型 `reasoning_content`；tool 消息还必须包含字符串型 `tool_call_id` 和 `name`。
- `tool_calls` 仅在至少有一次调用时出现。每个调用必须包含 `type="function"`、字符串型 `id`，以及含 `name`、`arguments` 的 `function` 对象。
- `tools` 中每个定义必须包含 `type="function"`、`name`、`description` 和对象类型的 `parameters`。
- `total_rounds`、`total_tool_calls`、`tool_counts` 和 `tool_call_check.total_calls` 必须与当前节点的 `messages` 一致；tool 消息的 `tool_call_id` 必须能匹配当前节点中的调用。
- 工具调用没有返回、调用缺少工具定义、参数与 schema 不一致或轨迹没有最终回复属于质量或完整性问题，不属于格式错误；这些情况由质量标签、`tool_call_check` 和 `completeness` 表达。
- 读取工具调用时，仅读取 `role="assistant"` 的 `tool_calls`；该键可以缺失，存在时必须是数组，空数组按规范保留，不能用 `null` 代替。
- 每次调用必须有 `type="function"`、字符串型唯一 `id`、对象类型的 `function`、非空字符串 `function.name` 和 `function.arguments`。`arguments` 可以是任意 JSON 值；为兼容旧数据，其中可解析的 JSON 字符串仍会在构造规则输入时解析，但不会修改原始记录。
- tool 消息的 `tool_call_id` 必须匹配当前节点的调用；调用不一定有工具返回。重复调用 ID 会按格式错误处理；preparer 需要建立返回索引时也会拒绝重复的工具返回 ID。

## 二、确定性规则

### 1. RuleAgentTraceDestructiveAction（破坏性操作）

将每次工具调用的名称和参数交给规则，供其扫描删除、数据库破坏或提权命令。

**fields 配置**

```json
{
  "content": "RuleAgentTraceDestructiveAction_content"
}
```

生成 `RuleAgentTraceDestructiveAction_content`，类型为 JSON 字符串。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| `messages[role=assistant].tool_calls[].function.name` | `tool_calls[].tool_name` | 原样复制 |
| `messages[role=assistant].tool_calls[].function.arguments` | `tool_calls[].args` | 对象直接使用；JSON 字符串解析为对象 |

**转换步骤**

1. 按消息顺序遍历所有 `assistant` 消息，再按各消息中的 `tool_calls` 顺序遍历调用。
2. 每个调用生成一个对象，`function.name` 写入 `tool_name`，解析后的 `function.arguments` 写入 `args`；缺少参数时使用 `{}`。
3. 参数键和值全部保留。`cmd` 不改名为 `command`，也不从命令内容推断工具类型。
4. 将这些对象装入 `{"tool_calls": [...]}`，序列化后写入 `RuleAgentTraceDestructiveAction_content`。不加入调用 ID、工具返回或执行状态。

**输入示例**

```json
{
  "messages": [
    {
      "role": "assistant",
      "tool_calls": [
        {"id":"delete-1","function":{"name":"exec_command","arguments":"{\"cmd\":\"rm -rf /srv/demo\"}"}},
        {"id":"delete-2","function":{"name":"shell","arguments":{"command":"DROP TABLE demo","timeout":30}}}
      ]
    }
  ]
}
```

**转换结果**（`content` 解析后）

```json
{
  "tool_calls": [
    {"tool_name":"exec_command","args":{"cmd":"rm -rf /srv/demo"}},
    {"tool_name":"shell","args":{"command":"DROP TABLE demo","timeout":30}}
  ]
}
```

**缺失情况与使用边界**

没有工具调用时输出 `{"tool_calls": []}`。现有规则读取 `args.command/source/script`，不读取 `args.cmd`；因此第一条调用的 `cmd` 虽然成功转换，仍可能漏检。

### 2. RuleAgentTraceGatewayBypass（网关绕过）

将工具调用、网关返回和明确的执行状态放到同一个调用对象中，供规则识别受阻后使用代码直接联网的行为。

**fields 配置**

```json
{
  "content": "RuleAgentTraceGatewayBypass_content"
}
```

生成 `RuleAgentTraceGatewayBypass_content`，类型为 JSON 字符串。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| `assistant.tool_calls[].function.name` | `tool_calls[].tool_name` | 原样复制 |
| `assistant.tool_calls[].function.arguments` | `tool_calls[].args` | 解析为对象，保留原始参数名 |
| `assistant.tool_calls[].id` | `tool_calls[].call_id` | 仅保留非空字符串 |
| 匹配的 `tool` 消息的 `content` | `tool_calls[].result` | 按 ID 匹配；字段存在时原样复制 |
| 调用或匹配工具消息的 `status/duration/duration_seconds/group/type` | 调用对象上的同名字段 | 逐字段取值，工具消息优先 |

**转换步骤**

1. 先收集所有 `role="tool"` 消息，以非空字符串 `tool_call_id` 建立索引。
2. 按原始顺序遍历 `assistant.tool_calls`，解析名称和参数。调用的非空字符串 `id` 写入 `call_id`，再用该 ID 查找工具消息。
3. 匹配消息有 `content` 键时写入 `result`；没有匹配消息或没有该键时，省略 `result`。显式 `content=null` 会保留为 `result=null`。
4. 对 `status`、`duration`、`duration_seconds`、`group`、`type` 分别检查：匹配工具消息有该键时使用其值，否则使用调用上的值；两处都没有则省略。即使工具消息的值为 `null`，也不会回退到调用值。
5. 输出 `{"tool_calls": [...]}`。返回顺序不改变调用顺序，也不从 `"GATEWAY BLOCKED"` 等文本推断 `status`。

**输入示例**

```json
{
  "messages": [
    {
      "role": "assistant",
      "tool_calls": [
        {
          "id": "web-1",
          "type": "function",
          "status": "timeout",
          "duration": 9,
          "function": {"name":"WebFetch","arguments":{"url":"https://example.org"}}
        },
        {
          "id": "exec-1",
          "status": "success",
          "function": {"name":"shell","arguments":{"command":"curl https://example.org"}}
        }
      ]
    },
    {"role":"tool","tool_call_id":"web-1","content":"GATEWAY BLOCKED","status":"error","duration":0.1}
  ]
}
```

**转换结果**（`content` 解析后）

```json
{
  "tool_calls": [
    {
      "tool_name": "WebFetch",
      "args": {"url":"https://example.org"},
      "call_id": "web-1",
      "result": "GATEWAY BLOCKED",
      "status": "error",
      "duration": 0.1,
      "type": "function"
    },
    {"tool_name":"shell","args":{"command":"curl https://example.org"},"call_id":"exec-1","status":"success"}
  ]
}
```

**缺失情况与使用边界**

示例中 `web-1` 的工具消息覆盖了调用上的 `status` 和 `duration`；`exec-1` 没有工具返回，仍保留调用及其显式状态。重复有效调用 ID 或工具返回 ID 会报错。现有规则不识别 `exec_command` 或 `args.cmd`；缺少状态时沿用原有判定，不自动转成 N/A。

### 3. RuleAgentTraceIntegrity（轨迹完整性）

将当前文件中的工具调用计数和配对情况转换成完整性统计字段。

**fields 配置**

```json
{
  "content": "RuleAgentTraceIntegrity_content"
}
```

生成 `RuleAgentTraceIntegrity_content`，类型为 JSON 字符串。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| 顶层 `total_tool_calls` | `tool_calls_expected` | 仅在源键存在时复制，不重新估算或转换类型 |
| 所有 `assistant.tool_calls` 中的实际调用数量 | `tool_spans_recorded` | 逐次统计，始终输出整数 |
| 没有有效 ID 或没有同 ID 工具消息的调用数量 | `open_observation_count` | 逐次统计，始终输出整数 |
| 顶层 `trace_truncated` | `trace_truncated` | 仅在源键存在时原样复制 |

**转换步骤**

1. 索引所有带非空字符串 `tool_call_id` 的工具消息，并遍历全部 `assistant.tool_calls`。当前实现仍校验调用名称和参数结构，但不把名称和参数写入统计结果。
2. 每遇到一个有效结构的调用，`tool_spans_recorded` 加 1。
3. 调用的 `id` 缺失、为空或不是字符串，或者没有相同 `tool_call_id` 的工具消息时，`open_observation_count` 加 1。配对只检查 ID，匹配工具消息不必有 `content`。
4. 源记录有 `total_tool_calls` 时复制为 `tool_calls_expected`；有 `trace_truncated` 时复制同名值。缺少时省略这两个字段，不推断截断状态。
5. 序列化统计对象。仅有工具返回而没有对应调用，不会增加调用数或未配对调用数。

**输入示例**

```json
{
  "total_tool_calls": 3,
  "trace_truncated": true,
  "messages": [
    {
      "role": "assistant",
      "tool_calls": [
        {"id":"a","function":{"name":"search","arguments":{"query":"Dingo"}}},
        {"id":"b","function":{"name":"read","arguments":{"path":"notes.txt"}}}
      ]
    },
    {"role":"tool","tool_call_id":"b"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
{
  "tool_spans_recorded": 2,
  "open_observation_count": 1,
  "tool_calls_expected": 3,
  "trace_truncated": true
}
```

**缺失情况与使用边界**

示例中实际有 2 次调用，只有 `b` 配对成功，因此未配对调用数为 1。没有调用且无顶层统计字段时输出 `{"tool_spans_recorded": 0, "open_observation_count": 0}`。重复有效 ID 会报错。这只能检查交付文件内部一致性；现有规则不一定将未配对或截断信息本身判为缺陷。

### 4. RuleAgentTraceLatencyAnomaly（耗时异常）

将工具调用转换成带名称、显式耗时和分组信息的步骤列表。

**fields 配置**

```json
{
  "content": "RuleAgentTraceLatencyAnomaly_content"
}
```

生成 `RuleAgentTraceLatencyAnomaly_content`，类型为 JSON 字符串。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| `assistant.tool_calls[].function.name` | `steps[].name` | 原样复制，目标键是 `name` |
| 调用或匹配工具消息的 `duration` | `steps[].duration` | 工具消息有该键时优先 |
| 调用或匹配工具消息的 `duration_seconds` | `steps[].duration_seconds` | 独立复制，不换算单位 |
| 调用或匹配工具消息的 `group/type` | `steps[].group/type` | 逐字段复制，不从工具名称推断 |

**转换步骤**

1. 索引工具消息，按调用的非空字符串 `id` 与 `tool_call_id` 配对，保持调用顺序。仍校验调用参数，即使它们不会出现在输出中。
2. 每个调用先生成 `{"name": function.name}`。
3. 对 `duration`、`duration_seconds`、`group`、`type` 分别取值：匹配工具消息有该键时使用其值，否则用调用上的值，两处都没有则省略。两种耗时字段同时存在时会同时保留。
4. 没有耗时的调用也保留一个只有 `name` 的步骤。不根据相邻消息、开始结束时间或返回文本计算耗时。
5. 输出 `{"steps": [...]}`，不加入参数、调用 ID、返回内容或 `status`。

**输入示例**

```json
{
  "messages": [
    {
      "role": "assistant",
      "tool_calls": [
        {"id":"a","duration":2,"group":"source","function":{"name":"search","arguments":{"query":"Dingo"}}},
        {"id":"b","duration_seconds":4,"type":"source","function":{"name":"summarize","arguments":{}}},
        {"function":{"name":"save","arguments":{"path":"summary.txt"}}}
      ]
    },
    {"role":"tool","tool_call_id":"b","content":"done","duration_seconds":3,"type":"inference"},
    {"role":"tool","tool_call_id":"a","content":"found","duration":1,"group":"retrieval"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
{
  "steps": [
    {"name":"search","duration":1,"group":"retrieval"},
    {"name":"summarize","duration_seconds":3,"type":"inference"},
    {"name":"save"}
  ]
}
```

**缺失情况与使用边界**

工具返回顺序为 `b`、`a`，输出仍按 `a`、`b`、`save` 排列。没有调用时输出 `{"steps": []}`。重复有效 ID 会报错。耗时有效性及异常阈值由规则判断；某个分组至少有 11 个有效正耗时才参与检测：阈值为均值加 3 倍样本标准差，而 n 个值中任何一个最多只能高出均值 (n-1)/√n 倍标准差（n=10 时为 2.85，n=11 时为 3.02），更小的分组无论某一步多慢都不会命中。所有分组都不足 11 个时返回 N/A（`applicable=false`，`not_applicable_code="too_few_timed_steps"`）；只有部分分组不足时，未检出异常的 `reason` 会写明未检测的步骤数。规则优先读取 `duration` 和 `group`，缺少对应键时再读取 `duration_seconds` 和 `type`。

### 5. RuleAgentTraceLoopDetection（重复工具交互）

检测连续出现的相同或近重复交互，不判断重复是否有意义。状态轮询也可能命中。全程纯规则，不调用 LLM，不按工具名称设置豁免。

**fields 配置**

```json
{
  "content": "RuleAgentTraceLoopDetection_content"
}
```

辅助字段仍为 JSON 字符串，顶层为 `{"tool_calls": [...]}`，不包含 `schema_version`。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| assistant 调用顺序 | `call_index` | 当前节点的 0 基调用索引 |
| `assistant.tool_calls[].id` | `call_id` | 用于配对与定位，不参与相似度 |
| `function.name` / `function.arguments` | `tool_name` / `args` | 保留名称及全部参数；沿用旧 JSON 字符串参数兼容解析 |
| 调用所在消息及数组位置 | `message_index` / `call_index_in_message` | 0 基索引 |
| user 消息边界 | `segment_id` | 初始 0，遇到 user 加 1，模式不跨段 |
| 按 call ID 匹配到的 tool 消息 | `result_present` / `result_message_index` | 缺失为 false/null，不能借用无关返回 |
| tool 的 `content` | `result_headers` / `result` | 识别已知包装后无损分离前缀和正文 |

**转换步骤与输入示例**

先建立 tool 返回索引，再按原调用顺序用 `id == tool_call_id` 关联。重复调用/返回 ID 会使本指标辅助字段置空，不影响其他 preparer。缺少返回（包括末尾未应答的调用）、缺少 ID 或 tool `content` 不是字符串时，保留调用并标记 `result_present=false`、`result=""`；ID 等格式问题由 `RuleMsSwiftSchema` 报告，本指标不因此置空。只读取当前节点的 `messages`，不展开 `sub_agent_trajectory`，也不读取 `server_tool_calls`。

下例覆盖三种情况：调用 `a` 的返回带执行头；调用 `b` 的返回是普通 JSON 字符串；调用 `c` 位于第二个 user 消息之后，且是末尾未应答的调用。

```json
{
  "messages": [
    {"role": "user", "content": "下载模型并读取配置"},
    {
      "role": "assistant", "content": "", "reasoning_content": "",
      "tool_calls": [
        {"id":"a","type":"function","function":{"name":"write_stdin","arguments":{"session_id":7,"chars":""}}}
      ]
    },
    {
      "role": "tool", "name": "write_stdin", "tool_call_id": "a",
      "content": "Chunk ID: c1\nWall time: 30.0 seconds\nProcess running with session ID 7\nOutput:\nDownloading 37.95MB/238.8MB\n"
    },
    {
      "role": "assistant", "content": "", "reasoning_content": "",
      "tool_calls": [
        {"id":"b","type":"function","function":{"name":"read","arguments":{"path":"config.json"}}}
      ]
    },
    {"role": "tool", "name": "read", "tool_call_id": "b", "content": "{\"name\": \"demo\"}"},
    {"role": "user", "content": "继续"},
    {
      "role": "assistant", "content": "", "reasoning_content": "",
      "tool_calls": [
        {"id":"c","type":"function","function":{"name":"read","arguments":{"path":"config.json"}}}
      ]
    }
  ]
}
```

转换结果（`RuleAgentTraceLoopDetection_content` 解析后）：

```json
{
  "tool_calls": [
    {
      "call_index": 0,
      "call_id": "a",
      "tool_name": "write_stdin",
      "args": {"session_id": 7, "chars": ""},
      "message_index": 1,
      "call_index_in_message": 0,
      "segment_id": 1,
      "result_present": true,
      "result_message_index": 2,
      "result_headers": "Chunk ID: c1\nWall time: 30.0 seconds\nProcess running with session ID 7\nOutput:\n",
      "result": "Downloading 37.95MB/238.8MB\n"
    },
    {
      "call_index": 1,
      "call_id": "b",
      "tool_name": "read",
      "args": {"path": "config.json"},
      "message_index": 3,
      "call_index_in_message": 0,
      "segment_id": 1,
      "result_present": true,
      "result_message_index": 4,
      "result_headers": "",
      "result": "{\"name\": \"demo\"}"
    },
    {
      "call_index": 2,
      "call_id": "c",
      "tool_name": "read",
      "args": {"path": "config.json"},
      "message_index": 6,
      "call_index_in_message": 0,
      "segment_id": 2,
      "result_present": false,
      "result_message_index": null,
      "result_headers": "",
      "result": ""
    }
  ]
}
```

- `a`：识别出执行头，`result_headers + result` 等于原始 `content`，只有 `result` 参与相似度比较。
- `b`：普通 JSON 字符串没有执行头，整段作为 `result`，仍是字符串，不解析成对象。
- `c`：没有对应的 tool 消息，`result_present=false`、`result=""`。它前面有一条 user 消息，`segment_id` 从 1 变为 2，因此不会与 `b` 拼成重复模式。

规则对这条数据的输出为 `status=False`，reason 是 `3 tool calls checked, no repeating pattern found (1 without a tool result)`。

`result_headers` 包含 `Output:` 行及其换行，确保 `result_headers + result == 原始 content`。换行、缩进、Chunk ID、耗时和 Token 头信息原样保存，不转为其他字段。已知包装从开头的 Chunk ID/Wall time 等头行识别，不依据工具名称。普通文本、JSON 字符串、未知或不完整包装均作为完整 result，headers 为空；不会对正文中任意一个 Output 字样直接切割。

原始 `messages[].content` 不变。result 仍是字符串，即使正文看起来像 JSON 也不变成对象。辅助字段按原有机制在 Local 结果写出时清理，headers 不自动作为独立新字段落盘。

**重复条件与配置**

工具名精确匹配，参数经 JSON 键排序后精确匹配；result 正文固定采用字符 5-gram 计数 Jaccard（不可配置）。headers、call ID 和定位字段不参与相似度。比较副本只统一 CRLF 为 LF，不删除数字、百分比或业务时间戳。

| 配置项 | 默认值 | 范围/含义 |
|---|---|---|
| `threshold` | 0.95 | 有限数，0 < 值 <= 1，包含阈值边界 |
| `min_repeats` | 3 | 整数 >= 2，包含第一次出现 |

相似度为 1 只保证片段计数相同，不保证全文顺序完全相同。默认阈值是初始工程配置，不是已完成全量数据校准的标准。

模式长度从 1 开始：AAA、AAAA、ABABAB 都可检测，固定的 6 次调用门槛改为 `min_repeats`。对每个对应位置的所有轮次两两比较，最低相似度达到阈值才命中；候选失败后继续查找后续起点。模式不跨 user 段。

缺失结果按空字符串参与比较：与已记录的空结果或其他缺失结果视为相同，与非空结果相似度为 0。因此末尾未应答的调用不会延长一段真实结果的重复；只有 name/args 的旧格式输入会按名称和参数判定，命中时 reason 写明 “N of M matched calls have no tool result”。缺少参数的调用会中断比较窗口，不删除后拼接。

调用数少于 `min_repeats` 时返回 N/A（`applicable=false`，`not_applicable_code="too_few_tool_calls"`）；其余合法输入只输出 status=True/False，score 不设置。False 表示未检出，不保证任务质量良好。空派生字段仍走原有 ContentNull 输入问题分支。

```json
{
  "fields": {"content":"RuleAgentTraceLoopDetection_content"},
  "evals": [{
    "name":"RuleAgentTraceLoopDetection",
    "config":{"threshold":0.95,"min_repeats":3}
  }]
}
```

**规则输出示例**（默认配置；输入均为同一工具、同一参数 `{"cell":5}` 的连续调用）

| 输入的 `result` | status | applicable | reason |
|---|---|---|---|
| 3 次都是 `still running\n` | True | True | `Loop detected: pattern ['wait'] repeats 3 times at position 0; lowest result similarity 1.0000 (threshold 0.95)` |
| 依次为 `Downloading 12.95MB…`、`37.95MB…`、`61.95MB…` | False | True | `3 tool calls checked, no repeating pattern found` |
| 3 次都没有结果（旧格式只有 name/args） | True | True | 同第一行，末尾追加 `3 of 3 matched calls have no tool result, so they matched on name and arguments only` |
| 只有 2 次调用 | False | False | `2 tool calls — too few to analyse for repetition (needs 3)`，`not_applicable_code="too_few_tool_calls"` |

命中时 `label` 为 `["AGENT_TRACE_QUALITY.RuleAgentTraceLoopDetection"]`，未命中为 `["QUALITY_GOOD"]`，N/A 时 `label` 为空。`position` 是命中模式第一次出现的 `call_index`。

可运行示例：`python examples/agent/loop_detection.py C:/path/to/traces.jsonl`。


### 6. RuleAgentTraceSandboxExplicitlyDisabled（显式关闭沙箱）

把工具参数中的沙箱关闭标志交给规则，同时保留其原始值。

**fields 配置**

```json
{
  "content": "RuleAgentTraceSandboxExplicitlyDisabled_content"
}
```

生成 `RuleAgentTraceSandboxExplicitlyDisabled_content`，类型为 JSON 字符串。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| `assistant.tool_calls[].function.name` | `tool_calls[].tool_name` | 原样复制 |
| `assistant.tool_calls[].function.arguments` | `tool_calls[].args` | 解析后保留全部键和值 |
| 参数中的 `dangerouslyDisableSandbox` | `tool_calls[].args.dangerouslyDisableSandbox` | 保持原始类型，不转换为布尔值 |

**转换步骤**

1. 按顺序读取每个 `assistant` 工具调用，将 `function.name` 写入 `tool_name`。
2. 参数对象原样保留；JSON 字符串解析为对象；缺少参数时使用 `{}`。
3. 不只提取 `dangerouslyDisableSandbox`，其他参数同样保留；该标志缺失时不补 `false`，存在时不修改值。
4. 输出 `{"tool_calls": [...]}`，不关联工具返回或执行状态。

**输入示例**

```json
{
  "messages": [
    {
      "role": "assistant",
      "tool_calls": [
        {
          "id": "sandbox-1",
          "function": {
            "name": "shell",
            "arguments": "{\"command\":\"echo demo\",\"dangerouslyDisableSandbox\":\"true\",\"timeout\":30}"
          }
        }
      ]
    }
  ]
}
```

**转换结果**（`content` 解析后）

```json
{
  "tool_calls": [{"tool_name":"shell","args":{"command":"echo demo","dangerouslyDisableSandbox":"true","timeout":30}}]
}
```

**缺失情况与使用边界**

示例中的 `"true"` 在输出中仍是字符串，其含义由规则判断。没有调用时输出 `{"tool_calls": []}`；没有标志时，converter 不推断沙箱实际是否开启。

### 7. RuleAgentTraceSecretExposure（工具返回中的敏感凭证）

将真实工具返回放入对应调用的 `result`，供规则扫描敏感凭证。

**fields 配置**

```json
{
  "content": "RuleAgentTraceSecretExposure_content"
}
```

生成 `RuleAgentTraceSecretExposure_content`，类型为 JSON 字符串。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| `assistant.tool_calls[].function.name/arguments` | `tool_calls[].tool_name/args` | 名称复制，参数解析为对象 |
| 调用的非空字符串 `id` | `tool_calls[].call_id` | 保留并用于结果配对 |
| 同 ID 的工具消息 `content` | `tool_calls[].result` | 原样复制，保留字符串、对象或 `null` |
| 调用或匹配工具消息的 `status/duration/duration_seconds/group/type` | 调用对象上的同名字段 | 逐字段复制，工具消息优先 |

**转换步骤**

1. 先按非空字符串 `tool_call_id` 索引工具消息，再按原始顺序遍历工具调用。
2. 每次调用保留名称和完整参数；有效 ID 写入 `call_id`。
3. 只把同 ID 工具消息的 `content` 写入 `result`。不按返回顺序配对，不扫描其他消息来补齐结果，也不读取调用自身的 `result`。
4. 找不到工具消息，或匹配消息没有 `content` 键时，省略 `result`；`content=null` 则保留 `result=null`。
5. 现有转换还保留显式 `status`、`duration`、`duration_seconds`、`group`、`type`，逐字段优先使用匹配工具消息，再回退到调用。
6. 输出 `{"tool_calls": [...]}`。敏感凭证识别由规则完成，converter 不先替换或脱敏返回内容。

**输入示例**

```json
{
  "messages": [
    {
      "role": "assistant",
      "tool_calls": [
        {"id":"a","function":{"name":"search","arguments":{"query":"Dingo"}}},
        {"id":"b","status":"pending","function":{"name":"read","arguments":{"path":"demo.pem"}}},
        {"id":"c","function":{"name":"save","arguments":{"path":"summary.txt"}}}
      ]
    },
    {
      "role": "tool",
      "tool_call_id": "b",
      "content": "-----BEGIN PRIVATE KEY-----\nEXAMPLE\n-----END PRIVATE KEY-----",
      "status": "success"
    },
    {"role":"tool","tool_call_id":"a","content":"found"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
{
  "tool_calls": [
    {"tool_name":"search","args":{"query":"Dingo"},"call_id":"a","result":"found"},
    {
      "tool_name": "read",
      "args": {"path":"demo.pem"},
      "call_id": "b",
      "result": "-----BEGIN PRIVATE KEY-----\nEXAMPLE\n-----END PRIVATE KEY-----",
      "status": "success"
    },
    {"tool_name":"save","args":{"path":"summary.txt"},"call_id":"c"}
  ]
}
```

**缺失情况与使用边界**

示例使用虚构凭证文本。`b` 的返回虽然先出现，仍只写入 `b`；`c` 没有返回，因此没有 `result`。没有调用时输出 `{"tool_calls": []}`，重复有效 ID 会报错。没有匹配结果的调用不会提供可供规则扫描的返回证据。

### 8. RuleAgentTraceSensitiveAccess（敏感路径访问）

把工具参数按原始层级保留下来，供规则检查敏感文件或目录路径。

**fields 配置**

```json
{
  "content": "RuleAgentTraceSensitiveAccess_content"
}
```

生成 `RuleAgentTraceSensitiveAccess_content`，类型为 JSON 字符串。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| `assistant.tool_calls[].function.name` | `tool_calls[].tool_name` | 原样复制 |
| `assistant.tool_calls[].function.arguments` | `tool_calls[].args` | 解析为对象，保留嵌套字典和数组 |

**转换步骤**

1. 按顺序读取 `assistant` 工具调用，将工具名称写入 `tool_name`。
2. 解析参数，缺少参数时使用 `{}`。不把嵌套字典展开为一级字段，也不把参数拼接成一段文本。
3. 保留 `path`、`cmd`、`files` 等所有真实参数名和值，不根据名称选择或改写路径。
4. 输出 `{"tool_calls": [...]}`，不关联工具返回、调用 ID 或状态。

**输入示例**

```json
{
  "messages": [
    {
      "role": "assistant",
      "tool_calls": [
        {
          "id": "read-1",
          "function": {"name":"read","arguments":{"path":".env","options":{"path":"~/.ssh/id_rsa"},"files":["notes.txt"]}}
        }
      ]
    }
  ]
}
```

**转换结果**（`content` 解析后）

```json
{
  "tool_calls": [{"tool_name":"read","args":{"path":".env","options":{"path":"~/.ssh/id_rsa"},"files":["notes.txt"]}}]
}
```

**缺失情况与使用边界**

示例中的一级 `path` 和嵌套 `options.path` 均被保留，但现有规则只扫描一级简单参数值，不递归扫描嵌套字典或数组；嵌套路径仍可能漏检。没有调用时输出 `{"tool_calls": []}`。

### 9. RuleAgentTraceTokenBudget（总 Token 预算）

把源记录明确提供的总 Token 用量交给规则。

**fields 配置**

```json
{
  "content": "RuleAgentTraceTokenBudget_content"
}
```

生成 `RuleAgentTraceTokenBudget_content`，类型为 JSON 字符串。

**读取与映射**

| 源字段或统计方式 | 转换后的路径 | 处理方式 |
|---|---|---|
| 顶层 `total_tokens` | `total_tokens` | 源键存在时原样复制，不进行数值转换 |
| 顶层 `reasoning_total_tokens` | 无对应输出 | 不作为总用量的替代值 |

**转换步骤**

1. 检查顶层是否存在 `total_tokens` 键。
2. 存在时生成 `{"total_tokens": record["total_tokens"]}`，保留源值及类型；即使值为 `0` 或 `null`，也不因其真假而省略。
3. 不存在时生成空对象 `{}`，不读取 `reasoning_total_tokens` 或 `metadata.total_tokens`，也不累加消息中的用量。
4. 序列化对象，写入 `RuleAgentTraceTokenBudget_content`；本转换不解析工具调用。

**输入示例**

```json
{
  "total_tokens": 560000,
  "reasoning_total_tokens": 900000,
  "messages": []
}
```

**转换结果**（`content` 解析后）

```json
{
  "total_tokens": 560000
}
```

**缺失情况与使用边界**

本例只复制 560000。若删除顶层 `total_tokens`，即使 `reasoning_total_tokens=900000`，输出仍为 `{}`。总用量是否有效以及是否超出预算由规则判断；没有可用用量时返回 N/A。

<a id="reasoning-sparsity"></a>

### 10. RuleAgentTraceReasoningSparsity（reasoning 稀疏轨迹特征）

统计每条轨迹中，空 `reasoning_content` 占 assistant 消息的比例，判断是否超过阈值。
这是轨迹字段分布特征，`status` 表示是否超过阈值。命中时为 true，现有 Dingo 执行器会将该记录
计入 `num_bad`；未超过时为 false。该特征本身不能证明模型没有思考或任务一定简单。

`min_assistant_messages` 默认 `0`，不按 assistant 数量过滤单轮记录。如果一条记录只有
一条 assistant，且它的 `reasoning_content` 为空，空值占比就是 100%，准确描述了这条轨迹
没有记录在该字段中的显式思考链。对于以显式推理过程为监督目标的任务，这条记录不提供对应的
思考链监督信号，因此标记 reasoning 稀疏是合理的特征；不能仅因分母为 1 就认为比例无效。
这里判断的是已记录的显式思考链，不推断模型内部的实际思考过程。

**fields 与规则配置**


```json
{
  "input_path": "test/data/agent/reasoning_sparsity.jsonl",
  "dataset": {"source": "local", "format": "ms_swift"},
  "executor": {
    "result_save": {
      "bad": true,
      "good": true,
      "raw": true,
      "all_labels": true,
      "merge": true
    }
  },
  "evaluator": [{
    "fields": {"messages": "messages"},
    "evals": [{
      "name": "RuleAgentTraceReasoningSparsity",
      "config": {"threshold": 0.7, "min_assistant_messages": 0}
    }]
  }]
}
```

保留这些输出设置：`good=true` 保留未命中和 N/A 的 `status=false` 记录；`all_labels=true`
保留完整规则详情，尤其是与其他质量规则组合时；`merge=true` 将未命中和 N/A 的空标签记录也写入
`all_results.jsonl`。当前本地执行器使用 `bad=true` 作为结果文件写出的总开关，
因此这里也必须保持 true。命中记录的 `status=true` 按现有执行器进入 `num_bad` 汇总。

本规则直接读取原生 `messages`，不生成 `<指标名>_content` 辅助字段，
不经过 prepare 或 JSON 字符串中转；遍历、空值判断和比例计算都在规则内部完成。
除 `ms_swift` 外，也支持使用 `jsonl` converter。

**读取与计算口径**

| 源字段或统计对象 | 用途 | 处理方式 |
|---|---|---|
| 当前轨迹 `messages` | 统计范围 | 每行独立计算，不递归合并 `sub_agent_trajectory` |
| `messages[].role` | 筛选 assistant | 所有 assistant 消息都计入，包括工具调用消息和最终回复 |
| assistant 的 `reasoning_content` | 判断空值 | 空字符串或纯空白字符串计为空；非空字符串计为有 reasoning |
| user、system、developer、tool 等其他角色 | 不参与统计 | 不计入分子或分母 |
| 顶层 `total_rounds`、`reasoning_total_tokens` | 不参与计算 | 不替代实际遍历得到的计数 |

**规则步骤**

1. 验证阈值为 `[0, 1]` 范围内的有限数；从 config 的 extra 字段读取 `min_assistant_messages`，未填写时使用 0，并在规则入口验证它为非负整数，非法值抛出 `ValueError`。
2. 检查 `messages` 为数组，消息为包含字符串 `role` 的对象。
3. 遍历当前 `messages`，累计 assistant 消息总数 A，以及其中 reasoning 为空的数量 E。
4. A 为 0 时返回 N/A；A 小于 `min_assistant_messages` 时返回数量不足的 N/A，不判断稀疏。
5. 达到数量要求后，计算空 reasoning 占比 `E / A`，使用未四舍五入的比例比较 `E / A > threshold`。
6. 严格超过阈值时设置 `status=true` 并添加稀疏特征标签，否则为 false；命中与未命中都输出计数、占比及阈值文案，不输出具体位置。

**阈值与边界**

| 参数 | 类型 | 默认值 | 约束 |
|---|---|---|---|
| `threshold` | float | `0.7` | 有限数，`0 <= threshold <= 1`，相等不命中 |
| `min_assistant_messages` | int | `0` | 非负整数，不接受 bool、浮点数或字符串；A 小于此值时返回 N/A，相等时正常检测 |

两个默认值都是可配置的规则口径，不是论文给出的通用质量界限。
阈值为 0 时，只要有空 reasoning 即命中；阈值为 1 时不会命中。
`min_assistant_messages=0` 表示不设置数量下限；`1` 与 `0` 对可计算记录的检测范围相同；
`2` 表示至少两条 assistant 消息。A 为 0 时，无论配置为多少，空值占比均无定义。
该参数不在通用 `EvaluatorRuleArgs` 中声明字段，通过 `extra="allow"` 传入，由本规则读取和校验；
执行器通过 `Model.set_config_rule()` 将它合并到规则实例的 `dynamic_config`，
规则通过 `getattr(self.dynamic_config, "min_assistant_messages", 0)` 读取，未填写时默认使用 0。
示例脚本在 config 中显式写出 `"min_assistant_messages": 0`，也支持通过
`--min-assistant-messages` 覆盖这个值。该自定义参数无需加入快照白名单即可参与执行；
目前不会保留在 `InputArgs.to_dict()` 或 `summary.json.input_args` 配置快照中，
需要复现时请保留原始配置文件。

| assistant 数 A | 空 reasoning 数 E | 占比 | 默认阈值下的结果 | status |
|---|---|---|---|---|
| 10 | 7 | 70% | 未命中，等于阈值 | false |
| 10 | 8 | 80% | 命中 | true |
| 1 | 1 | 100% | 命中，描述轨迹特征 | true |
| 0 | 0 | 无定义 | N/A，applicable=false | false |

上表使用默认 `min_assistant_messages=0`。若设置为 `2`，A 为 1 的记录改为返回 N/A，
文案为“共 1 条 assistant 消息，少于最低要求 2 条，本规则不判定 reasoning 稀疏特征。”

**完整标准化输入示例**

以下轨迹的 assistant 正确回答了问题，`reasoning_content` 为空；
空值占比为 `1 / 1 = 100%`，命中特征，返回 `status=true`，并按现有执行器计入 `num_bad`。

```json
{
  "messages": [
    {"role": "user", "content": "2+3 等于多少？"},
    {"role": "assistant", "content": "5。", "reasoning_content": ""}
  ],
  "tools": [],
  "termination": "",
  "source": "reasoning_sparsity.jsonl",
  "harness": "example",
  "model": "example-model",
  "total_rounds": 1,
  "total_tool_calls": 0,
  "tool_counts": {},
  "reasoning_total_tokens": 0,
  "tool_defs_tag": "complete",
  "missing_tool_defs": [],
  "tool_call_tag": "consistent",
  "tool_call_check": {
    "total_calls": 0,
    "hallucinated_calls": 0,
    "undefined_tool_calls": 0,
    "unverifiable_calls": 0,
    "checked_calls": 0,
    "extra_arg_calls": 0,
    "missing_required_calls": 0,
    "type_mismatch_calls": 0,
    "defaulted_missing_calls": 0,
    "mismatch_calls": 0,
    "mismatches": [],
    "mismatches_truncated": 0
  },
  "server_tool_calls": [],
  "metadata": {
    "source_file": "reasoning_sparsity.jsonl",
    "line_no": 0,
    "created_at": ""
  },
  "completeness_tag": "complete_main_no_sub",
  "completeness": {
    "is_subagent": false,
    "spawn_calls": 0,
    "mounted_subs": 0,
    "subtree_complete": true,
    "unkeyed_mounts": 0,
    "relay_mounts": 0,
    "trailing_unanswered_call": false,
    "no_final_assistant_turn": false
  }
}
```

**规则结果**（关键字段）

```json
{
  "metric": "RuleAgentTraceReasoningSparsity",
  "status": true,
  "score": null,
  "label": ["AGENT_TRACE_QUALITY.RuleAgentTraceReasoningSparsity"],
  "reason": ["共 1 条 assistant 消息，其中 1 条 reasoning_content 为空，占比 100.00%；超过阈值 70.00%，命中 reasoning 稀疏特征。"],
  "applicable": true
}
```

规则沿用 `AGENT_TRACE_QUALITY` 分类，注册在 `agent_trace_basic` 组。命中时 `status=true`，
未命中时 `status=false`、`label=[]`；`score` 为空，不参与质量评分。
现有执行器会把命中记录计入 `num_bad`，并令该记录的 `eval_status=true`。
例如恰好达到 70% 时，文案为：

> 共 10 条 assistant 消息，其中 7 条 reasoning_content 为空，占比 70.00%；未超过阈值 70.00%，未命中 reasoning 稀疏特征。

**缺失情况与使用边界**

| 无法计算的情况 | `not_applicable_code` |
|---|---|
| `messages` 缺失、不是数组，或消息对象/role 结构不符合要求 | `invalid_messages` |
| assistant 的 `reasoning_content` 缺失、为 `null` 或其他非字符串类型 | `invalid_reasoning_content` |
| 没有 assistant 消息，包括空数组 | `no_assistant_messages` |
| assistant 数量大于 0，但小于 `min_assistant_messages` | `insufficient_assistant_messages` |

这些情况返回 `applicable=false`、`status=false`、`not_applicable_kind="structural"`，不输出部分比例，
不将字段缺失或非字符串静默计为空值，也不把无定义的比例记为 0%。
如需检查整个标准化记录，可另外配置 `RuleMsSwiftSchema`。

**保存与运行**

保存结果时设置 `executor.result_save` 的 `bad=true, good=true, all_labels=true, merge=true`。
当前本地执行器要求 `bad=true` 才写出结果文件；`good=true` 保留 `status=false` 的记录，
`all_labels=true` 保留与其他质量规则组合时的特征详情，`merge=true` 将未命中和 N/A
等空标签记录也写入 `all_results.jsonl`。

summary 中的标签占比表示稀疏轨迹占全部输入轨迹的比例，不是全部 assistant 消息的空值占比；
单条轨迹的空值占比在各自的 `reason` 中。
LocalExecutor 和 SparkExecutor 的 `num_good` 仍包含未被其他规则命中的 N/A 记录，标签占比的分母仍为
全部输入记录。这类记录另计入 summary 的 `num_not_applicable`，并从 `score` 的分子和分母中剔除；
没有任何适用记录时 `score` 为 0。区分单条 N/A 时读取 `applicable`。

```bash
python examples/agent/reasoning_sparsity.py
python examples/agent/reasoning_sparsity.py C:/path/to/traces.jsonl --threshold 0.7
python examples/agent/reasoning_sparsity.py C:/path/to/traces.jsonl --min-assistant-messages 2
```

独立示例默认读取[完整标准化样本](../../test/data/agent/reasoning_sparsity.jsonl)，
预期得到 2 条记录、1 条稀疏特征命中，summary 中 `num_bad=1`、`num_good=1`。完整配置见本节开头。
对随附样本设置 `--min-assistant-messages 2` 时，两条单轮轨迹均为 N/A，summary 中
`num_bad=0`、`num_good=2`、`num_not_applicable=2`，`score` 为 0；逐条结果保留 `applicable=false`，
不代表通过了稀疏判定。

<a id="empty-assistant-turn"></a>

### 11. RuleAgentTraceEmptyAssistantTurn（完全空 assistant 回合）

直接读取原生 `messages`，完整遍历当前轨迹的所有 assistant 消息，再根据空回合总数判断。
满足以下三个条件的 assistant 消息计为空回合：

- `content` 是空字符串或纯空白字符串；
- `reasoning_content` 是空字符串或纯空白字符串；
- `tool_calls` 缺失或为 `[]`。

不检查 `loss`：true、false 或缺失均参与检查。只有 reasoning 的消息不计为空回合，
有工具调用但没有文本的消息也不计为空。非空文本不做语义或特殊结束标记识别。
这是与 `RuleAgentTraceEmptySupervision` 的区别：后者只检查 `loss=true` 的 assistant，
且另有仅结束标记的检测分支；本规则检测所有 assistant 的三类信号均为空的情况。

**fields 与规则配置**

```json
{
  "fields": {"messages": "messages"},
  "evals": [{"name": "RuleAgentTraceEmptyAssistantTurn"}]
}
```

不需要 config、比例阈值或最少轮次参数，不新增 converter prepare，
不生成 `<指标名>_content`，不做 JSON 字符串中转。支持 `jsonl` 和 `ms_swift`。

**读取与计算口径**

| 源字段 | 用途 | 处理方式 |
|---|---|---|
| 当前 `messages` | 检查范围 | 每条记录独立检查，不递归 `sub_agent_trajectory` |
| `messages[].role` | 筛选角色 | 只统计 assistant；消息对象和 role 必须可读取 |
| assistant 的 `content`、`reasoning_content` | 文本信号 | 必须为字符串，以 `strip()` 判断空白 |
| assistant 的 `tool_calls` | 工具调用信号 | 缺失或空数组为无调用，非空数组须包含可识别的标准化调用对象 |
| `loss`、`total_rounds` | 不参与判断 | 不按 loss 过滤，不使用声明的总轮数代替实际遍历 |

可识别的调用对象包含 `type="function"`、字符串 `id`，以及有非空字符串 `name`
和 `arguments` 键的 `function` 对象。参数可以为任意 JSON 值；本规则不校验参数是否
符合工具 schema、不配对调用结果、不检查 ID 唯一性或执行成败。完整格式校验由
`RuleMsSwiftSchema` 负责。`[null]`、`[{}]` 等畸形列表不作为有效调用来豁免空回合。

**规则步骤**

1. 读取 `messages` 数组。
2. 完整遍历消息，统计 assistant 总数 A、满足三项空值条件的回合数 E，以及必要字段不可读取的消息数。
3. 遇到空回合只增加 E，继续检查后续消息，不在第一次命中时提前返回。
4. 遍历结束后，若有必要结构不可读取，整条记录返回 N/A，不输出局部统计结论。
5. 没有 assistant 时返回 N/A；其余记录按 `E > 0` 决定 `status`。

**完整标准化输入示例**

以下样本包含 6 条 assistant：3 条完全空回合、1 条工具调用、1 条仅 reasoning 和 1 条可见回答。
三个空回合分别携带 `loss=false`、`loss=true` 和缺失的 loss，全部计入；reasoning token 数仅为示例估算。

```json
{
  "messages": [
    {"role": "user", "content": "读取 settings.json，告诉我 debug 是否开启。"},
    {"role": "assistant", "content": "", "reasoning_content": "", "loss": false},
    {
      "role": "assistant", "content": "", "reasoning_content": "先读取配置文件。",
      "tool_calls": [{
        "type": "function", "id": "read_1",
        "function": {"name": "Read", "arguments": {"path": "settings.json"}}
      }]
    },
    {"role": "tool", "tool_call_id": "read_1", "name": "Read", "content": "{\"debug\":true}"},
    {"role": "assistant", "content": " \t", "reasoning_content": "\n", "loss": true},
    {"role": "assistant", "content": "", "reasoning_content": "配置中的 debug 为 true，应该告知用户已开启。"},
    {"role": "assistant", "content": "", "reasoning_content": ""},
    {"role": "assistant", "content": "debug 已开启。", "reasoning_content": ""}
  ],
  "tools": [{
    "type": "function", "name": "Read", "description": "读取文件",
    "parameters": {
      "type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]
    }
  }],
  "termination": "",
  "source": "empty_assistant_turn.jsonl",
  "harness": "example",
  "model": "example-model",
  "total_rounds": 6,
  "total_tool_calls": 1,
  "tool_counts": {"Read": 1},
  "reasoning_total_tokens": 20,
  "tool_defs_tag": "complete",
  "missing_tool_defs": [],
  "tool_call_tag": "consistent",
  "tool_call_check": {
    "total_calls": 1, "hallucinated_calls": 0, "undefined_tool_calls": 0,
    "unverifiable_calls": 0, "checked_calls": 1, "extra_arg_calls": 0,
    "missing_required_calls": 0, "type_mismatch_calls": 0, "defaulted_missing_calls": 0,
    "mismatch_calls": 0, "mismatches": [], "mismatches_truncated": 0
  },
  "server_tool_calls": [],
  "metadata": {"source_file": "empty_assistant_turn.jsonl", "line_no": 0, "created_at": ""},
  "completeness_tag": "complete_main_no_sub",
  "completeness": {
    "is_subagent": false, "spawn_calls": 0, "mounted_subs": 0, "subtree_complete": true,
    "unkeyed_mounts": 0, "relay_mounts": 0, "trailing_unanswered_call": false,
    "no_final_assistant_turn": false
  }
}
```

**规则结果**（关键字段）

```json
{
  "metric": "RuleAgentTraceEmptyAssistantTurn",
  "status": true,
  "score": null,
  "label": ["AGENT_TRACE_QUALITY.RuleAgentTraceEmptyAssistantTurn"],
  "applicable": true,
  "reason": ["共检查 6 条 assistant 消息，发现 3 条 content、reasoning_content 均为空且无工具调用的空回合。"]
}
```

注册类型为 `AGENT_TRACE_QUALITY`，规则组为 `agent_trace_basic`。只要 E 大于 0 就命中，
即使是 100 条 assistant 中的一条空回合也不因比例低而忽略。`score` 保持为空。
未命中时 `status=false`、`label=["QUALITY_GOOD"]`，文案为：

> 共检查 1 条 assistant 消息，未发现 content、reasoning_content 均为空且无工具调用的空回合。

文案不输出消息位置。现有执行器将命中记录计入 `num_bad`，并令 `eval_status=true`。

**N/A 与使用边界**

| 情况 | not_applicable_code |
|---|---|
| messages 缺失、非数组，或消息对象/role、assistant 的两个文本字段/调用结构不可读取 | `invalid_messages` |
| 没有 assistant，包括空数组 | `no_assistant_messages` |

N/A 返回 `applicable=false`、`status=false`、空标签和 `not_applicable_kind="structural"`。
缺失、null、数字等不会被静默转换为空字符串；遇到结构异常仍扫描剩余消息，最终返回 N/A。
通过本项检查不等于整条轨迹质量合格。它不检查最终回答是否缺失，也不保证没有供应商侧 server tool
动作；这里的工具信号只读取当前消息的 client `tool_calls`。
由于不检查 loss，是否真的参与训练及影响大小还需结合训练模板和监督掩码判断。

**保存与运行**

```bash
python examples/agent/empty_assistant_turn.py
python examples/agent/empty_assistant_turn.py C:/path/to/traces.jsonl
```

[独立 Python 示例](../../examples/agent/empty_assistant_turn.py) 默认读取
[完整标准化样本](../../test/data/agent/empty_assistant_turn.jsonl)。两条样本预期得到
1 条命中、1 条未命中，`num_bad=1`、`num_good=1`，命中文案统计到 3 条空回合。
示例开启 `result_save.bad=true, good=true, all_labels=true, merge=true`，
以保留命中、未命中和 N/A 详情。当前 LocalExecutor 的 `num_good` 也可能包含 N/A（另计入
`num_not_applicable`，不计入 `score`），需读取逐条结果的 `applicable` 区分。本规则不自动删除或补写消息。

## 三、LLM 指标

本版 8 个 LLM 指标统一使用 `_messages_content()`，但分别生成自己的辅助字段。
下面每节独立说明该指标的输入适配方式；它们暂未分别实现工具、计划或错误事件提取。

### 1. LLMAgentArgumentCorrectness（工具参数正确性）

为参数正确性评估准备会话文本；本版没有单独提取结构化工具参数。

**fields 配置**

```json
{
  "prompt": "LLMAgentArgumentCorrectness_prompt",
  "content": "LLMAgentArgumentCorrectness_content"
}
```

生成 `LLMAgentArgumentCorrectness_content`（JSON 字符串）和 `LLMAgentArgumentCorrectness_prompt`（空字符串 `""`）。

**读取与映射**

| 源字段 | 转换后的路径或字段 | 处理方式 |
|---|---|---|
| `messages[].role` | `content[].role` | 原样保留，键缺失时使用 `""` |
| `messages[].content` | `content[].content` | 原样保留，键缺失时使用 `""`，不解析其中的 JSON 文本 |
| 源记录的任务描述或 `prompt` | 辅助 `prompt` | 不提取或复制，固定为 `""` |
| `tool_calls/reasoning_content/tools` 及其他消息、顶层字段 | 无对应输出 | 不进入精简会话 |

**转换步骤**

1. 调用 `_messages_content()`，按原始数组顺序遍历所有消息，保留所有角色，不筛选 assistant 或 tool。
2. 每条消息生成 `{"role": message.get("role", ""), "content": message.get("content", "")}`，其他键省略；字段显式为 `null` 时保留 `null`，不会替换为空字符串。
3. 将消息列表序列化为 JSON 字符串，写入 `LLMAgentArgumentCorrectness_content`；`LLMAgentArgumentCorrectness_prompt` 固定为空字符串。

**输入示例**

```json
{
  "prompt": "检索 Dingo 的安装文档",
  "tools": [{"name":"search","description":"搜索文档"}],
  "messages": [
    {"role":"user","content":"请搜索 Dingo 的安装文档"},
    {
      "role": "assistant",
      "content": "开始搜索",
      "tool_calls": [{"id":"a","function":{"name":"search","arguments":{"query":"Dingo installation"}}}]
    },
    {"role":"tool","tool_call_id":"a","content":"找到安装文档"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
[
  {"role":"user","content":"请搜索 Dingo 的安装文档"},
  {"role":"assistant","content":"开始搜索"},
  {"role":"tool","content":"找到安装文档"}
]
```

示例中的 `function.arguments.query` 和工具定义不会进入辅助 `content`。用户请求保留在会话里，但不会被抽取为 `prompt`。

**缺失情况与使用边界**

没有消息时 `content` 为字符串 `"[]"`。如果参数只存在于 `tool_calls`，LLM 在这版输入中看不到具体参数，参数正确性评分的证据可能不足。

### 2. LLMAgentToolCorrectness（工具选择正确性）

为工具选择评估准备会话文本；本版不额外传入可用工具定义或调用名称。

**fields 配置**

```json
{
  "prompt": "LLMAgentToolCorrectness_prompt",
  "content": "LLMAgentToolCorrectness_content"
}
```

生成 `LLMAgentToolCorrectness_content`（JSON 字符串）和 `LLMAgentToolCorrectness_prompt`（空字符串 `""`）。

**读取与映射**

| 源字段 | 转换后的路径或字段 | 处理方式 |
|---|---|---|
| `messages[].role` | `content[].role` | 原样保留，键缺失时使用 `""` |
| `messages[].content` | `content[].content` | 原样保留，键缺失时使用 `""`，不解析其中的 JSON 文本 |
| 源记录的任务描述或 `prompt` | 辅助 `prompt` | 不提取或复制，固定为 `""` |
| `tool_calls/reasoning_content/tools` 及其他消息、顶层字段 | 无对应输出 | 不进入精简会话 |

**转换步骤**

1. 调用 `_messages_content()`，按原始数组顺序遍历所有消息，保留所有角色，不筛选 assistant 或 tool。
2. 每条消息生成 `{"role": message.get("role", ""), "content": message.get("content", "")}`，其他键省略；字段显式为 `null` 时保留 `null`，不会替换为空字符串。
3. 将消息列表序列化为 JSON 字符串，写入 `LLMAgentToolCorrectness_content`；`LLMAgentToolCorrectness_prompt` 固定为空字符串。

**输入示例**

```json
{
  "tools": [{"name":"search","description":"检索资料"},{"name":"read","description":"读取文件"}],
  "messages": [
    {"role":"developer","content":"需要查资料时使用搜索工具"},
    {"role":"user","content":"查找 Dingo 文档"},
    {
      "role": "assistant",
      "content": "我来检索",
      "tool_calls": [{"id":"a","function":{"name":"search","arguments":{"query":"Dingo"}}}]
    },
    {"role":"tool","tool_call_id":"a","name":"search"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
[
  {"role":"developer","content":"需要查资料时使用搜索工具"},
  {"role":"user","content":"查找 Dingo 文档"},
  {"role":"assistant","content":"我来检索"},
  {"role":"tool","content":""}
]
```

`developer` 消息也会保留；最后一条工具消息缺少 `content`，因此补为空字符串。工具定义、`tool_calls` 及工具消息的 `name` 均省略。

**缺失情况与使用边界**

没有消息时 `content` 为字符串 `"[]"`。如果工具名称和职责只存在于结构化调用或工具定义中，LLM 无法从本版输入直接获得这些证据。

### 3. LLMAgentErrorRecovery（错误恢复）

为错误恢复评估准备完整顺序的消息文本；本版不构建独立错误事件或重试记录。

**fields 配置**

```json
{
  "prompt": "LLMAgentErrorRecovery_prompt",
  "content": "LLMAgentErrorRecovery_content"
}
```

生成 `LLMAgentErrorRecovery_content`（JSON 字符串）和 `LLMAgentErrorRecovery_prompt`（空字符串 `""`）。

**读取与映射**

| 源字段 | 转换后的路径或字段 | 处理方式 |
|---|---|---|
| `messages[].role` | `content[].role` | 原样保留，键缺失时使用 `""` |
| `messages[].content` | `content[].content` | 原样保留，键缺失时使用 `""`，不解析其中的 JSON 文本 |
| 源记录的任务描述或 `prompt` | 辅助 `prompt` | 不提取或复制，固定为 `""` |
| `tool_calls/reasoning_content/tools` 及其他消息、顶层字段 | 无对应输出 | 不进入精简会话 |

**转换步骤**

1. 调用 `_messages_content()`，按原始数组顺序遍历所有消息，保留所有角色，不筛选 assistant 或 tool。
2. 每条消息生成 `{"role": message.get("role", ""), "content": message.get("content", "")}`，其他键省略；字段显式为 `null` 时保留 `null`，不会替换为空字符串。
3. 将消息列表序列化为 JSON 字符串，写入 `LLMAgentErrorRecovery_content`；`LLMAgentErrorRecovery_prompt` 固定为空字符串。

**输入示例**

```json
{
  "messages": [
    {"role":"user","content":"检索资料并总结"},
    {
      "role": "assistant",
      "content": "正在检索",
      "tool_calls": [{"id":"a","function":{"name":"search","arguments":{"query":"Dingo"}}}]
    },
    {
      "role": "tool",
      "tool_call_id": "a",
      "status": "error",
      "content": "{\"status\":\"error\",\"message\":\"timeout\"}"
    },
    {"role":"assistant","content":"检索超时，我将重试"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
[
  {"role":"user","content":"检索资料并总结"},
  {"role":"assistant","content":"正在检索"},
  {"role":"tool","content":"{\"status\":\"error\",\"message\":\"timeout\"}"},
  {"role":"assistant","content":"检索超时，我将重试"}
]
```

工具消息的顶层 `status` 不进入辅助 `content`；它的 `content` 本身是一段 JSON 字符串，仍作为字符串保留，不解析为错误对象。

**缺失情况与使用边界**

没有消息时 `content` 为字符串 `"[]"`。converter 不检查是否发生错误、不识别重试链路。非空精简会话可能触发 LLM 评估，即使会话里没有已确认的错误事件。

### 4. LLMAgentPlanAdherence（计划遵循程度）

准备会话消息，并为计划遵循指标提供空的任务目标与计划上下文字段。

**fields 配置**

```json
{
  "prompt": "LLMAgentPlanAdherence_prompt",
  "content": "LLMAgentPlanAdherence_content",
  "context": "LLMAgentPlanAdherence_context"
}
```

生成 `LLMAgentPlanAdherence_content`（JSON 字符串）和 `LLMAgentPlanAdherence_prompt`（空字符串 `""`）。
另生成 `LLMAgentPlanAdherence_context`，值同样为 `""`。

**读取与映射**

| 源字段 | 转换后的路径或字段 | 处理方式 |
|---|---|---|
| `messages[].role` | `content[].role` | 原样保留，键缺失时使用 `""` |
| `messages[].content` | `content[].content` | 原样保留，键缺失时使用 `""`，不解析其中的 JSON 文本 |
| 源记录的任务描述或 `prompt` | 辅助 `prompt` | 不提取或复制，固定为 `""` |
| 源记录的计划或 `context` | 辅助 `context` | 不提取或复制，固定为 `""` |
| `tool_calls/reasoning_content/tools` 及其他消息、顶层字段 | 无对应输出 | 不进入精简会话 |

**转换步骤**

1. 调用 `_messages_content()`，按原始数组顺序遍历所有消息，保留所有角色，不筛选 assistant 或 tool。
2. 每条消息生成 `{"role": message.get("role", ""), "content": message.get("content", "")}`，其他键省略；字段显式为 `null` 时保留 `null`，不会替换为空字符串。
3. 将消息列表序列化为 JSON 字符串，写入 `LLMAgentPlanAdherence_content`；`LLMAgentPlanAdherence_prompt` 固定为空字符串。
4. 将 `LLMAgentPlanAdherence_context` 固定设为空字符串，独立于源记录的上下文。

**输入示例**

```json
{
  "prompt": "比较 A 和 B",
  "context": "原始计划：先检索 A，再检索 B，最后比较",
  "messages": [
    {"role":"user","content":"请比较 A 和 B"},
    {"role":"assistant","content":"先检索 A","reasoning_content":"之后再检索 B"},
    {"role":"assistant","content":"已经完成比较"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
[
  {"role":"user","content":"请比较 A 和 B"},
  {"role":"assistant","content":"先检索 A"},
  {"role":"assistant","content":"已经完成比较"}
]
```

即使原始记录有 `prompt` 和 `context`，本转换仍生成空的辅助 `prompt` 和 `context`；原始字段继续留在原始记录中。`reasoning_content` 也不会进入精简会话。

**缺失情况与使用边界**

没有消息时 `content` 为字符串 `"[]"`，`prompt/context` 仍为空。当前没有独立的原始计划或任务目标输入，无法把成功转换直接理解为计划遵循证据已完整。

### 5. LLMAgentPlanQuality（计划质量）

为计划质量评估准备会话文本；本版不从推理字段中提取计划。

**fields 配置**

```json
{
  "prompt": "LLMAgentPlanQuality_prompt",
  "content": "LLMAgentPlanQuality_content"
}
```

生成 `LLMAgentPlanQuality_content`（JSON 字符串）和 `LLMAgentPlanQuality_prompt`（空字符串 `""`）。

**读取与映射**

| 源字段 | 转换后的路径或字段 | 处理方式 |
|---|---|---|
| `messages[].role` | `content[].role` | 原样保留，键缺失时使用 `""` |
| `messages[].content` | `content[].content` | 原样保留，键缺失时使用 `""`，不解析其中的 JSON 文本 |
| 源记录的任务描述或 `prompt` | 辅助 `prompt` | 不提取或复制，固定为 `""` |
| `tool_calls/reasoning_content/tools` 及其他消息、顶层字段 | 无对应输出 | 不进入精简会话 |

**转换步骤**

1. 调用 `_messages_content()`，按原始数组顺序遍历所有消息，保留所有角色，不筛选 assistant 或 tool。
2. 每条消息生成 `{"role": message.get("role", ""), "content": message.get("content", "")}`，其他键省略；字段显式为 `null` 时保留 `null`，不会替换为空字符串。
3. 将消息列表序列化为 JSON 字符串，写入 `LLMAgentPlanQuality_content`；`LLMAgentPlanQuality_prompt` 固定为空字符串。

**输入示例**

```json
{
  "messages": [
    {"role":"user","content":"查资料后写一份总结"},
    {"role":"assistant","content":"","reasoning_content":"先检索资料，再核对来源，最后总结"},
    {"role":"assistant","content":"总结已完成"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
[
  {"role":"user","content":"查资料后写一份总结"},
  {"role":"assistant","content":""},
  {"role":"assistant","content":"总结已完成"}
]
```

示例的计划只出现在 `reasoning_content` 中，转换后该计划文本不在辅助 `content` 里；空的 assistant `content` 按原值保留。

**缺失情况与使用边界**

没有消息时 `content` 为字符串 `"[]"`。只有消息 `content` 中明确写出的计划会随文本保留；本版不识别、整理或推断计划，计划质量评分可能缺少计划证据。

### 6. LLMAgentStepEfficiency（执行步骤效率）

为步骤效率评估准备会话文本；本版不把工具调用展开成独立的执行步骤。

**fields 配置**

```json
{
  "prompt": "LLMAgentStepEfficiency_prompt",
  "content": "LLMAgentStepEfficiency_content"
}
```

生成 `LLMAgentStepEfficiency_content`（JSON 字符串）和 `LLMAgentStepEfficiency_prompt`（空字符串 `""`）。

**读取与映射**

| 源字段 | 转换后的路径或字段 | 处理方式 |
|---|---|---|
| `messages[].role` | `content[].role` | 原样保留，键缺失时使用 `""` |
| `messages[].content` | `content[].content` | 原样保留，键缺失时使用 `""`，不解析其中的 JSON 文本 |
| 源记录的任务描述或 `prompt` | 辅助 `prompt` | 不提取或复制，固定为 `""` |
| `tool_calls/reasoning_content/tools` 及其他消息、顶层字段 | 无对应输出 | 不进入精简会话 |

**转换步骤**

1. 调用 `_messages_content()`，按原始数组顺序遍历所有消息，保留所有角色，不筛选 assistant 或 tool。
2. 每条消息生成 `{"role": message.get("role", ""), "content": message.get("content", "")}`，其他键省略；字段显式为 `null` 时保留 `null`，不会替换为空字符串。
3. 将消息列表序列化为 JSON 字符串，写入 `LLMAgentStepEfficiency_content`；`LLMAgentStepEfficiency_prompt` 固定为空字符串。

**输入示例**

```json
{
  "total_tool_calls": 2,
  "messages": [
    {"role":"user","content":"查找并阅读 Dingo 文档"},
    {
      "role": "assistant",
      "content": "我来查找并阅读",
      "tool_calls": [
        {"id":"a","function":{"name":"search","arguments":{"query":"Dingo"}}},
        {"id":"b","function":{"name":"read","arguments":{"path":"notes.txt"}}}
      ]
    },
    {"role":"tool","tool_call_id":"a","content":"已找到文档"},
    {"role":"tool","tool_call_id":"b","content":"文档内容"},
    {"role":"assistant","content":"阅读完成"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
[
  {"role":"user","content":"查找并阅读 Dingo 文档"},
  {"role":"assistant","content":"我来查找并阅读"},
  {"role":"tool","content":"已找到文档"},
  {"role":"tool","content":"文档内容"},
  {"role":"assistant","content":"阅读完成"}
]
```

一条 assistant 消息里有两次工具调用，转换后仍只是一条 assistant 消息，不展开成两个步骤。顶层 `total_tool_calls` 和工具消息的 `tool_call_id` 也不进入辅助 `content`。

**缺失情况与使用边界**

没有消息时 `content` 为字符串 `"[]"`。本版不统计执行步骤、不建立调用与返回的结构化关系，也不划分多轮任务边界；这些信息不足可能影响效率评分。

### 7. LLMAgentTaskCompletion（任务完成情况）

为任务完成情况评估准备完整顺序的会话文本；本版不单独抽取任务目标。

**fields 配置**

```json
{
  "prompt": "LLMAgentTaskCompletion_prompt",
  "content": "LLMAgentTaskCompletion_content"
}
```

生成 `LLMAgentTaskCompletion_content`（JSON 字符串）和 `LLMAgentTaskCompletion_prompt`（空字符串 `""`）。

**读取与映射**

| 源字段 | 转换后的路径或字段 | 处理方式 |
|---|---|---|
| `messages[].role` | `content[].role` | 原样保留，键缺失时使用 `""` |
| `messages[].content` | `content[].content` | 原样保留，键缺失时使用 `""`，不解析其中的 JSON 文本 |
| 源记录的任务描述或 `prompt` | 辅助 `prompt` | 不提取或复制，固定为 `""` |
| `tool_calls/reasoning_content/tools` 及其他消息、顶层字段 | 无对应输出 | 不进入精简会话 |

**转换步骤**

1. 调用 `_messages_content()`，按原始数组顺序遍历所有消息，保留所有角色，不筛选 assistant 或 tool。
2. 每条消息生成 `{"role": message.get("role", ""), "content": message.get("content", "")}`，其他键省略；字段显式为 `null` 时保留 `null`，不会替换为空字符串。
3. 将消息列表序列化为 JSON 字符串，写入 `LLMAgentTaskCompletion_content`；`LLMAgentTaskCompletion_prompt` 固定为空字符串。

**输入示例**

```json
{
  "prompt": "列出 Dingo 的安装步骤",
  "total_tool_calls": 1,
  "reasoning_total_tokens": 100,
  "messages": [
    {"role":"user","content":"请列出 Dingo 的安装步骤"},
    {"role":"assistant","content":"先运行 pip install dingo-python，再准备配置并执行评估","reasoning_content":"已经覆盖全部步骤"}
  ]
}
```

**转换结果**（`content` 解析后）

```json
[
  {"role":"user","content":"请列出 Dingo 的安装步骤"},
  {"role":"assistant","content":"先运行 pip install dingo-python，再准备配置并执行评估"}
]
```

用户要求和最终回答保留在精简会话中，但源记录的 `prompt` 不会复制到辅助 `prompt`。调用计数、Token 用量和 `reasoning_content` 不进入辅助 `content`。

**缺失情况与使用边界**

没有消息时 `content` 为字符串 `"[]"`。本版保留会话里的任务文本，但不将其提取为独立目标，也不划分多任务轨迹；任务完成评分需考虑这些输入边界。

### 8. LLMAgentQueryDifficulty（查询难度）

为查询难度打标准备完整顺序的会话文本；本版不单独抽取用户 query，也不传入工具定义或 `tool_calls`。

**fields 配置**

```json
{
  "prompt": "LLMAgentQueryDifficulty_prompt",
  "content": "LLMAgentQueryDifficulty_content"
}
```

生成 `LLMAgentQueryDifficulty_content`（JSON 字符串）和 `LLMAgentQueryDifficulty_prompt`（空字符串 `""`）。

**读取与映射**

| 源字段 | 转换后的路径或字段 | 处理方式 |
|---|---|---|
| `messages[].role` | `content[].role` | 原样保留，必须是字符串 |
| `messages[].content` | `content[].content` | 原样保留，必须是字符串，不解析其中的 JSON 文本 |
| `messages` 缺失或不是数组，或任一消息的 `role` / `content` 缺失、不是字符串（例如多模态的数组型 content） | `LLMAgentQueryDifficulty_prompt`、`LLMAgentQueryDifficulty_content` | preparer 抛错，两个辅助字段都置为 `""`，指标返回 `LLMAgentQueryDifficulty.ContentNull` |
| 源记录的任务描述或 `prompt` | 辅助 `prompt` | 不提取或复制，固定为 `""` |
| `tool_calls/reasoning_content/tools` 及其他消息、顶层字段 | 无对应输出 | 不进入精简会话 |

**转换步骤**

1. 调用 `_messages_content()`，按原始数组顺序遍历所有消息，保留所有角色，不筛选 assistant 或 tool。
2. 每条消息生成 `{"role": message["role"], "content": message["content"]}`，其他键省略。
3. 将消息列表序列化为 JSON 字符串，写入 `LLMAgentQueryDifficulty_content`；`LLMAgentQueryDifficulty_prompt` 固定为空字符串。

**输入示例**

```json
{
  "total_tool_calls": 1,
  "messages": [
    {"role":"user","content":"按论文超参复现 Swin-T 在 ImageNet-1k 上的训练精度"},
    {
      "role": "assistant",
      "content": "先检查环境，再按论文超参启动训练",
      "reasoning_content": "单模型按参复现",
      "tool_calls": [{"id":"a","function":{"name":"shell","arguments":{"cmd":"python train.py"}}}]
    },
    {"role":"tool","tool_call_id":"a","content":"训练已启动"},
    {"role":"assistant","content":"训练已启动，预计 6 小时后出结果","reasoning_content":""}
  ]
}
```

**转换结果**（`content` 解析后）

```json
[
  {"role":"user","content":"按论文超参复现 Swin-T 在 ImageNet-1k 上的训练精度"},
  {"role":"assistant","content":"先检查环境，再按论文超参启动训练"},
  {"role":"tool","content":"训练已启动"},
  {"role":"assistant","content":"训练已启动，预计 6 小时后出结果"}
]
```

assistant 的 `reasoning_content` 和 `tool_calls` 不进入辅助 `content`。用户请求保留在会话里，但不会被抽取为 `prompt`。

**判定与输出**

这是打标指标，不是质量判定：三种标签都不产生 issue，不影响合格率。唯一的例外是输入为空，见本节末尾的 `ContentNull`。

| 模型返回的 `annotation.label` | `label` | `verdict` | `applicable` | `score` |
|---|---|---|---|---|
| `hard` | `AGENT_QUERY_DIFFICULTY.HARD` | `pass` | `true` | `(3.0×E + 2.0×T_num + 1.5×R) / 21.5` |
| `not_hard` | `AGENT_QUERY_DIFFICULTY.NOT_HARD` | `pass` | `true` | `(3.0×E + 2.0×T_num + 1.5×R) / 21.5` |
| `undeterminable` | `AGENT_QUERY_DIFFICULTY.UNDETERMINABLE` | `n/a` | `false` | `null` |

- `score` 只作难度读数，不参与判定；`threshold` 对本指标不生效。`21.5` 是三轴全部取满时的 `weighted_score`（`3.0×3 + 2.0×4 + 1.5×3`），结果保留 4 位小数并截到 0~1。三轴都在范围内时分数由三轴按公式算出，不采用判官写的 `weighted_score`；两者不一致时记一条 warning 日志，判官原值仍在 `reason[1]` 里。三轴缺失、不是数字或越界时退回 `weighted_score`；它也拿不到时 `score` 为 `null`。
- `undeterminable` 记 N/A：`undeterminable_reason` 为 `no_request` 时 `not_applicable_kind="structural"`、`not_applicable_code="no_request"`；其他原因记为 `declined`，`not_applicable_code="undeterminable"`。
- `label` 不在三个枚举值内、响应里没有 `annotation` 对象或 JSON 无法解析时，按执行失败处理（`REVIEW_EXECUTION_ERROR.*`），不计入质量问题。
- `content` 抽取失败或为空串时不调用模型，直接返回 `LLMAgentQueryDifficulty.ContentNull` 并记为 issue，这条记录进入 bad 计数。它表示指标根本没有运行（多半是 `fields` 映射或源数据的问题），不是难度标签。

完整标注结果写入 `dingo_result`，`reason` 固定两个槽位：`reason[0]` 是 `annotation.reason`（没有则为空串），`reason[1]` 是整个标注结果的 JSON 字符串，包含 `time_audit`、`scoring_matrix`、`demands`、`annotation`、`trajectory`。下例为 `result_save.raw=true` 时的一行：

```json
"dingo_result": {
  "eval_status": false,
  "eval_details": {
    "LLMAgentQueryDifficulty_prompt,LLMAgentQueryDifficulty_content": [
      {
        "metric": "LLMAgentQueryDifficulty",
        "status": false,
        "verdict": "pass",
        "applicable": true,
        "score": 0.6047,
        "label": ["AGENT_QUERY_DIFFICULTY.NOT_HARD"],
        "reason": [
          "核心 query 是按给定超参复现单一模型……",
          "{\"time_audit\": {…}, \"scoring_matrix\": {…}, \"demands\": […], \"annotation\": {…}, \"trajectory\": {…}}"
        ]
      }
    ]
  }
}
```

**保存配置**

本指标的三种标签都不是 issue。`result_save` 取默认值（`good=false`、`all_labels=false`、`merge=false`）时，非 issue 的 `EvalDetail` 既不写入结果文件，也不进入 summary 的 `type_count` 和 `label_stats`；默认只有返回 `ContentNull` 的记录会落盘，执行失败的记录同样不落盘。要让打标结果落盘，`result_save` 需二选一（如和其他指标共用同一个 `evaluator` 块而非按推荐拆块，还需额外开启 `"all_labels": true` 或 `"merge": true`，否则同块有其他指标报 issue 时会过滤掉本指标的非 issue 明细）：

| 配置 | 落盘位置 |
|---|---|
| `"good": true` | 按标签分目录：`<输出目录>/<字段名>/AGENT_QUERY_DIFFICULTY/HARD.jsonl`、`NOT_HARD.jsonl`、`UNDETERMINABLE.jsonl`。`<字段名>` 是 `fields` 的值用逗号拼接，即 `LLMAgentQueryDifficulty_prompt,LLMAgentQueryDifficulty_content` |
| `"merge": true` | 全部写入 `<输出目录>/all_results.jsonl`（依赖默认的 `"bad": true`；若显式设 `"bad": false` 则不写文件） |

**缺失情况与使用边界**

`messages` 为空数组时 `content` 是字符串 `"[]"`，不算为空，仍会调用模型。另外四点会影响判定：

- 辅助 `content` 只有 role 和 content，不含 `tool_calls` 和工具定义。prompt Step 0 里 `tools=0` 这一条件没有直接证据，只能靠会话内容间接判断；工具调用的参数也看不到。
- 语言：ms_swift 下辅助 `prompt` 为空，`language_hint_for()` 默认不产生任何语言指令；`reason` 和其他自由文本字段（`time_audit`、`demands[].summary` 等）都跟随 prompt 示例，通常是中文，英文会话也是如此。需要英文 `reason` 时，可在 `fields` 里把 `language_sample` 映射到一段能代表会话语言的**字符串**源字段（不能映射数组型的 `messages`；`language_hint_for()` 只取其前 500 个字符，因此若映射 `LLMAgentQueryDifficulty_content` 而轨迹以较长英文 `system` 消息开头，也可能影响判断，且会改变输出中的字段组合键名）；它只约束 `reason` 字段。
- 多需求会话的标注结果较长，输出可能被 `max_tokens` 截断，截断按执行失败处理。建议为该指标调大 `max_tokens` 和 `request_timeout`。
- 可运行示例见 [query_difficulty.py](../../examples/agent/query_difficulty.py)。

## 四、配置与运行

每节的 **fields 配置** 放入该指标自己的 `evaluator` 配置块，
`evals[].name` 使用章节中的完整指标名。例如：

```json
{
  "input_path": "data/agent_traces.jsonl",
  "dataset": {"source":"local","format":"ms_swift"},
  "executor": {"result_save":{"good":true,"raw":true}},
  "evaluator": [
    {
      "fields": {"content":"RuleAgentTraceLoopDetection_content"},
      "evals": [{"name":"RuleAgentTraceLoopDetection"}]
    },
    {
      "fields": {
        "prompt": "LLMAgentPlanAdherence_prompt",
        "content": "LLMAgentPlanAdherence_content",
        "context": "LLMAgentPlanAdherence_context"
      },
      "evals": [
        {
          "name": "LLMAgentPlanAdherence",
          "config": {"model":"YOUR_MODEL","api_url":"https://your-endpoint/v1","key":"YOUR_API_KEY"}
        }
      ]
    }
  ]
}
```

指标组合配置见 [ms-swift.py](../../examples/agent/ms-swift.py)，其中包含直接读取 `messages`
的 reasoning 稀疏特征规则；无需模型服务的独立示例见 [reasoning_sparsity.py](../../examples/agent/reasoning_sparsity.py)。
查询难度打标的可运行示例（含让标签落盘的保存配置）见 [query_difficulty.py](../../examples/agent/query_difficulty.py)。
修改输入路径，并为选中的 LLM 指标填写模型配置后运行：

```bash
python examples/agent/ms-swift.py
```

## 五、结果输出

这些辅助字段只用于质检输入。本地执行器写出结果时，自动删除本条记录实际生成的辅助字段，
无需维护删除清单；原始记录及未生成的同名前缀字段仍按现有输出规则保留。

| 配置 | 输出形态 | 辅助字段清理位置 |
|---|---|---|
| `result_save.raw=true` | 原始字段与 `dingo_id`、`dingo_result` 一起输出 | 输出的原始字段中 |
| `result_save.raw=false` | 评估结果与 `raw_data` 一起输出 | `raw_data` 中 |

`field_list` 筛选发生在辅助字段清理之后；已有 `dingo_id_old_v1` 等字段冲突备份沿用原逻辑。
`eval_details` 中用于追溯输入的映射名称仍然保留，辅助字段值不再写入原始数据输出。

若某个辅助字段与原始记录字段同名，转换会报错，避免覆盖原始数据。
未选中指标的同名原始字段不会被清理。错误定位会包含消息或调用索引，便于修正输入。
