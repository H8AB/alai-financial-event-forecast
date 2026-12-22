# 记录与计分边界

台账以自身目录为起点，只引用该目录下的 JSON 文件。以下为路径示意，实际使用时替换为事先登记的事件。as_of 使用带时区的复核截止时间。

```json
{
  "as_of": "2025-01-05T00:00:00Z",
  "candidates": [],
  "cases": [{
    "family": "policy",
    "canonical_id": "policy-example",
    "forecast": "cases/item-v1/forecast.json",
    "receipt": "cases/item-v1/pending.json",
    "observations": "cases/item-v1/observations.json"
  }]
}
```

- 同一事件只使用一个事先约定的预测截面，相关事件要分组。重复登记和别名会抬高样本量。
- 真实前瞻预测须在原输入标出 sample_origin 为 prospective。对每条 evidence 保留 source、cluster、available_at 和 retrieved_at。若有行情快照须记录 trade_time 和 available_at。若有 shock_rule，记录起始时刻 observation_start。仅记录当时已经取得的资料。
- 登记回执须与预测的字节摘要、事件 ID 相符，保留原始 pending 状态，登记在事件及有关观察开始之前。摘要只检测文件改动，无法替代独立的事前时间证明。缺少证据或事后补录的材料保持历史用途，不追补为事前样本。
- cases 以外的 candidates 用于筛选已有候选，可为空。每项含 candidate_id、available_at、window_end、source、priority（high、normal、low）、next_check、definition、transmission 和 next_evidence。程序不会自动采集候选。
- cohort_by_event 给出分组原因，groups 保留清点，forward_groups 为合格的本地登记子集，scored 为可评分事件数。有效分数为零条时均值留空。递交前仍需人工核对证据独立性、事件定义、样本选择和市场时区。

## 定性登记

仅在留档时需要结构化输入。助手可以整理，使用者应核对证据、日期和裁决口径。以下字段写在同一个 JSON 对象内。

- 标识与时间用 `event_id`、`as_of`、`window_start_inclusive`、`window_end_exclusive`。日期时间用带 T 和明确时区的 ISO 8601 格式，如 2025-01-01T00:00:00Z。秒后最多六位小数。前瞻材料另标 `sample_origin` 为 `prospective`。
- 设 `forecast_type` 为 `qualitative`，`event_probability` 为 `null`。写明 `question`、`event_definition`、`view`、`probability_reason`、`change_trigger`。方向 `direction` 用 yes、no 或 unknown。未知项 `unknowns` 是非空文本数组。
- `resolution_rule` 需有 source、yes、no、unresolved。提前写定哪个声明为准，怎样才算发生、未发生或不可裁决。
- `evidence` 每项含 id、source、url、cluster、finding、available_at、retrieved_at。可核实发布时间的另填 published_at。无法确认首次发布时写 null，保守使用取数时刻作为可用上界。
- `rationale` 各项含 statement 与来源编号数组 sources。`paths` 至少两项，每项含 interpretation 说明，可另加布尔条件。避免填写情景概率、产品收益预测或任何结果。
- 运行首页登记命令后，运行 `python3 -B scripts/event_review.py cases/item-v1/forecast.json cases/item-v1/pending.json` 检查。此时台账 observations 与 receipt 都指向 pending.json。前瞻定性记录归入 qualitative_before_window，仅计入清点。locally_preregistered 和 forward_groups 只统计通过条件的数值记录。

## 独立裁决记录

登记时保留 `forecast.json` 和 `pending.json` 的原始字节。到期后新建带日期的观察文件，台账中仅更新新版本的 `observations` 路径。`receipt` 一直指向原始回执。不要在同一本台账中为一件事加入多个版本。

定性观察文件只含以下五个顶层字段。可查阅 [完整虚构例子](../tests/test_qualitative.py) 中的 `observation` 函数。

| 字段 | 内容 |
|---|---|
| event_id、forecast_sha256 | 与原稿和回执一致 |
| reviewed_at | 实际复核时刻，不能早于登记或晚于当前时间和台账截止时刻 |
| evidence | 各项列出 id、cluster、url、published 日期、available_at 时刻。裁决所引记录还应含 supports 与 verified。发布或取数时刻如已知，另填 published_at、retrieved_at |
| resolution | status 和非空 reason。pending 或 disputed 时不填 outcome。yes 或 no 还须提供 reviewer 和不重复的 evidence_ids |

- 事件窗口含起点、不含终点。仅在窗口已关闭且原稿指定的 `review_after` 已到时才可对定性记录作正式裁决。至少两个独立来源簇和不同原文链接，核实方向一致。资料矛盾时保留 disputed。
- 发生填 yes、窗内的 occurred_at 和 definition_matched 为 true。未发生填 no、覆盖完整窗口的 coverage_from 和 coverage_to。可省略 outcome，若提供则必须与裁决相符且为整数 1 或 0。
- 复核只登记结果。没有概率就没有 Brier、参考差、校准分箱或资产预测分数。数值模式的概率 0 和 1 有效，布尔值、字符串、非有限数与越界数无效。

## 文件完整性

新回执内的 receipt_sha256 校验回执其余字段的规范化内容。早期回执可继续读取，不会追写摘要。需要逐字节核对时，可在台账案例行中保存 forecast_file_sha256、receipt_file_sha256、observations_file_sha256，对应原文件字节的 SHA-256。它们与回执内部的摘要用途不同。建议另存校验时的台账。

文件摘要可以发现与已留存记录不一致的改动。如果文件和所有摘要被一起重写，单机台账无法独立证实登记时间和原始内容。相同事件编号或统一编号会被拒绝，完全不同的别名仍需人工辨认。
