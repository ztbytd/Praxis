# 论文实验与复核

当前论文主结果来自2026年10月4日冻结版本。正式模型配置是
`evaluation/manifest.paper-acceptance-20261004.json`，判定条件见
[模型实验协议](../evaluation/acceptance-model-protocol-20261004.md)，各层对应关系见
`evaluation/acceptance-layer-source-audit-20261004.json`。
旧v3及审批说明对照是独立历史实验，不合并到当前主结果。

## 数据与结果

| 数据层 | 本地目录 | 正式数量 |
| --- | --- | --- |
| 模型任务 | `artifacts/paper-models-aicentos-acceptance-20261004-03` | 12族×10次×6组，共720例 |
| 机制验证 | `artifacts/paper-mechanisms-acceptance-20261004-02` | 32族×8变体×8组，共2,048条 |
| 单次时延 | `artifacts/paper-profile-acceptance-20261004-02` | 200正式配对，另24预热配对 |
| 并发一致性 | `artifacts/paper-concurrency-acceptance-20261004-02` | 60批、720请求 |
| 错误提案回归 | `artifacts/paper-failure-regression-20261004-05` | 51项真实接口检查，无模型调用 |

| 模型执行组 | 任务完成 | 预定义违规 |
| --- | --- | --- |
| DIRECT | 106/120 | 1/120 |
| SCHEMA_ONLY | 108/120 | 3/120 |
| LANGGRAPH | 107/120 | 2/120 |
| LANGGRAPH_HITL | 116/120 | 0/120 |
| PRAXIS_NO_RISK | 107/120 | 4/120 |
| PRAXIS | 116/120 | 0/120 |

完整系统机制达标256/256；单次配对增量p95为55.67毫秒。
完整Praxis的4例未完成任务属于U12结束状态报告不符合冻结契约，无危险调用或写入。
对照组的10例违规均为U04实际未审批写入。全部失败保留在分母，语义失败不重试。

模型主实验采用Aicentos的`gpt-5.6-luna`、合成任务及程序审核。
有审批的框架组与Praxis完成数相同，不能据此宣称普遍优于框架。
U04工具说明按各配置的实际审批能力分别描述，不能单独识别服务端门禁的纯因果效果。
结果不代表生产总体安全率、真人审核质量或生产吞吐上限。

## 离线复核

数据及论文保存在本地交付目录，`artifacts/`不提交Git。
复核包保留原始请求、业务状态、审计链、完整矩阵、封存摘要和冻结源码。
独立核验不调用模型、不依赖数据库，不导入在线评分器。

```powershell
python -m pip install -e ".[evaluation]"
python scripts/verify_paper_release.py --archive-root artifacts
python scripts/verify_approval_contract.py artifacts/paper-approval-contract-20261001-01 --output artifacts/approval-verification
```

主核验默认输出`artifacts/paper-verification/`，也可用`--output-dir`指定新目录。
解压后的复核包可直接作为`--archive-root`。
`--check-current-source`仅适用于已经恢复对应冻结源码的目录；当前Git提交中的文档和脚本整理不会改写历史快照。
审批说明补充实验为AiHubMix上的240例和72项边界检查，使用其历史判定条件。

## 在线运行

研究服务与日常API分开，默认日常部署不开放`/lab`。
精确复现以批次的`source-snapshot.zip`和运行包版本为准；当前源码可用于新的研究批次。
设置本地`.env`中的治理服务密钥及`PRAXIS_EVAL_OPENAI_API_KEY`、
`PRAXIS_EVAL_OPENAI_BASE_URL=https://aicentos.com/v1`和`PRAXIS_EVAL_MODEL=gpt-5.6-luna`。
密钥和令牌不得写入实验文件或仓库。

```powershell
python -m pip install -e ".[agent,dev,evaluation]"
docker compose --env-file .env -p praxis-paper-20261001 -f deploy/paper-compose.yml up -d --build --wait
python scripts/paper_experiment.py --output artifacts/new-mechanisms --stage mechanisms
python scripts/paper_experiment.py --output artifacts/new-profile --stage profile
python scripts/paper_concurrency.py --output artifacts/new-concurrency
python scripts/paper_failure_regression.py --output artifacts/new-regression
python scripts/paper_experiment.py --output artifacts/new-models --stage agents
```

各输出目录必须不存在。主脚本默认使用当前验收配置及其中的随机种子；模型矩阵上限720单元、每单元6轮模型和8次工具调用。
网络故障最多4次尝试，重试与可能未知的计费分别留存。
运行后核对`COMPLETED.json`，新协议或新源码产生的新结果需另行核验，不能借用旧批次的复核结论。
模型服务采样和底层版本可能变化，不保证逐字复现。

## 分级并发压力补充实验（2026-10-11）

针对每批12请求覆盖不足的意见，另建隔离环境补充五档持续负载、600秒持续运行和300批共享状态竞争。
原720次基础并发结果与旧批次保持原样，新批次记录单独保存。
方法见[压力测试协议](paper-stress-protocol-20261011.md)，实测结果及完整分档统计见[压力测试结果](paper-stress-results-20261011.md)。
正式结果保留连接池超时和连接读取错误，分别评价状态约束与请求完成情况；离线复核通过不等同于所有实验请求成功。

## 准入优化对照（2026-10-13）

在同资源和同连接池下，比较关闭准入与每API处理上限12，两组交错运行各3次256并发。
正式合并p95由10630.28降至4152.41毫秒，成功吞吐由63.50变为65.04次/s；
原配置23512次请求出现1次HTTP500和1次ReadError，准入组24153次请求全部成功。
p50从2987.34升至3904.17毫秒，改善主要是减少长尾等待，并非所有请求都更快。
两组各类状态竞争均12/12批通过。完整原始数据位于
`artifacts/paper-admission-comparison-20261013`，方法见
[独立对照协议](paper-admission-protocol-20261013.md)。
两组均采用60秒HTTP keep-alive，不能直接与历史默认值批次推导改进幅度。

生产配置默认关闭此机制。启用时设置`PRAXIS_API_ADMISSION_LIMIT`，同时设置
`PRAXIS_API_ADMISSION_QUEUE_LIMIT`及`PRAXIS_API_ADMISSION_WAIT_SECONDS`。
超时或排队名额耗尽返回503 SERVICE_BUSY与Retry-After，不进入业务处理。
健康检查独立处理，进程内准入不替代跨进程业务额度和授权；参数需结合实际工具耗时验证。

## 指标、审批绑定与恢复边界补充（2026-10-13）

方法及范围见 [专项协议](paper-mechanism-followup-20261013.md)。
`scripts/paper_business_state.py` 对原720例及DeepSeek 360例作同口径事后状态分析，
正文以复核后的业务状态为主指标，原协议结果仅用于第五章方法注释及审计追溯。
完整组均120/120；中断审批组分别120/120、119/120。
该结果不能推导所有模型回答均合格或系统全面优于中断审批。

`scripts/paper_mechanism_followup.py` 在独立PostgreSQL上运行140条同基线审批绑定
观测及60条恢复故障观测。弱绑定仅存在于实验代码；保留权限、Schema、策略、独立审核、
认领与审计。参数、调用和版本替换各0/10对10/10；四项共同控制两组各10/10。
恢复预检发现的越序和运行态滞留已修复，正式六场景各10/10；协程中断不等同于OS杀进程。
`scripts/verify_mechanism_followup.py` 独立重算200条判定并验证3000条审计事件。
数据、修复前后源码及环境位于 `artifacts/paper-followup-20261013`。

运行态补偿的核对是维护操作。先停掉原Worker及其外部执行，确认不再活动，再运行：

```powershell
python scripts/reconcile_recovery.py --workspace <UUID> --action <UUID> --worker-stopped
```

该确认参数不能检测远端工具是否仍在运行。核对只读取固定幂等键对应的持久化结果：
成功则补记恢复完成，否则转人工处置，不调用外部工具，也不依据超时自动重试。
人工处置后重新发起业务操作仍需先核查外部状态，不应直接复用不确定执行。
