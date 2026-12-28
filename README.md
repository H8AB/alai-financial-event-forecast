# 阿来金融事件预测

**给助手的研究指令和本地复算工具。** 仓库没有聊天入口，不自动获取新闻或行情、估计概率或交易。仅完成本地检查，平台调用和真实预测表现未验证。

**问自己的问题**　把 [研究指令](SKILL.md) 和可用材料交给能读取它们的助手，说「根据这份公告，下次议息会议若加息，短债 ETF 一定会跌吗？」先看结论、反证和情景，缺依据的概率留空。阅读无需安装，冻结记录另需结构化输入。定性预测可以留档，到期核对是否发生，始终不参与概率评分。

### 直接看虚构例子

> 如果下周出台新政策，供应就一定会受影响吗？

**未必。** 在示例设定中，即使政策出台，仍有 60% 的条件概率没有新增冲击。对资产的影响还取决于执行力度和市场定价。

<details><summary>60% 怎么算？</summary>

| 虚构情景 | 无冲击 | 有冲击 |
|---|---:|---:|
| 出台 | 15% | 10% |
| 未出台 | 65% | 10% |

出台概率假设为 25%。15% ÷ 25% = 60%。这些条件来自同一组假设，未做实证校准。依据见 [示例输入](assets/synthetic-forecast.json)。

</details>

<details><summary>到期后怎么检验？</summary>

分开核实政策有没有出台、供应有没有超出事前门槛，以及产品价格是否有可比较的起点。未决留空，事后选择的价格只作对照。[虚构观察](assets/synthetic-observations.json) 和 [复盘规则](references/method.md) 可供核对。

</details>

## 可选复算 · v4.1.5

先用 `--summary` 看中文结果，去掉该选项再查详细记录。新版会检查材料发布时间、可见时间及常见的重复引用。独立性和同日先后仍需人工核实。

需 Python 3.9 及以上版本，系统需可用的 IANA 时区数据。脚本使用标准库，在项目根目录运行。示例完全虚构，未连接行情、账户或下单服务。

```sh
python3 -B scripts/decision_boundaries.py assets/synthetic-forecast.json
python3 -B scripts/event_review.py assets/synthetic-forecast.json assets/synthetic-observations.json --summary
python3 -B -m unittest discover -s tests
```

第三条命令运行本地测试，覆盖材料时间和重复来源。[定性与边界测试](tests/test_qualitative.py) 用虚构数据演示登记、裁决、汇总和纠错。

先读第一条命令的四种情景权重和成本后均值，再比较第二条命令的模拟观察。虚构情景 S2 代表事件和冲击都发生。示例中的概率、价格和收费都由人为设定。此仓库不包含真实事件、账户、行情档案或历史业绩。

## 新事件如何记录

1. 只有定性依据时按照 [定性登记](references/ledger.md#定性登记) 建立输入。已有数值假设时按虚构样例结构另建输入，注明时间、来源、反证、参考概率和成本。若缺少预设观察条件，省略相应规则。所有权重、收益及成本均用小数表示。
2. 用 `python3 -B scripts/freeze.py input.json cases/item-v1` 保存新目录。命令写入 forecast.json 与 pending.json，拒绝覆盖同名目录。保留登记回执。定性登记可用 pending.json 检查待决状态，日后另存人工裁决。不要回填原始版本。
3. 按 [独立裁决记录](references/ledger.md#独立裁决记录) 另建 observations.json，复核后执行 `python3 -B scripts/event_review.py cases/item-v1/forecast.json cases/item-v1/observations.json`。默认输出到终端。`--save` 仅创建新文件。单条评分只用于复算诊断。
4. 需要汇总时，按 [台账约定](references/ledger.md) 准备 ledger.json，执行 `python3 -B scripts/research_log.py ledger.json`。只有符合登记条件的数值记录进入前瞻评分组，定性登记只在总清单中显示。

## 能力边界

计算器采用给定概率和条件收益，无法自动估计可靠概率、核实信息真实性或保证投资回报。资产映射只支持显式参数的简单因子与久期近似。没有自动新闻采集、实时行情或交易功能。只处理有权使用的本地材料。请勿加入私人研究记录、账户资料、密钥或未经授权的第三方内容。
