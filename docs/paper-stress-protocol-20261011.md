# 双进程分级压力补充实验（预先固定方案）

本批次回应“每批12请求不足以评价高负载性能”的意见，独立于2026-10-04冻结批次。
保留原720次一致性测试及其结果；新数据不回填旧批次，不运行模型或计费接口。

## 实现核对

- 当前88个服务端Python文件与原并发批次源码快照逐文件摘要一致。
- 正式路径为 `/v1/tool-calls`，两个API进程共享PostgreSQL。
- 独立调用链仍共享工作空间、主体、工具的分钟计数器，属于单工作空间持续负载。
- 同键重投可以返回尚未结束的调用，验收以数据库最终状态和业务写入次数为准。
- 额度拒绝使用HTTP 429和 `TRACE_BUDGET_EXCEEDED`；仅在额度竞争场景视为预期结果。
- 参数校验、认证、策略、资源保护、审计、执行均保持开启，不调大服务端连接池。

## 环境

使用 `deploy/stress-compose.yml` 新建独立网络、数据库及数据卷，无宿主机开放端口。
两个API各限制1 CPU/1 GiB，PostgreSQL限制2 CPU/2 GiB，压测端2 CPU/2 GiB。
共享宿主机的其他服务保持原状，记录Docker环境和容器资源，结论限于该资源配置。
复用既有实验镜像及同版本依赖，记录镜像ID、Python/库/数据库版本和SQLAlchemy池参数。
只对新建 `praxis_stress` 库执行清空：每个持续负载试次、每档竞争测试前恢复相同初始数据规模。
PostgreSQL启用锁等待日志，deadlock_timeout=100ms；该值为死锁检查/等待日志阈值，
不等同于锁等待取消时限。记录lock_timeout、statement_timeout等实际配置。

## 持续负载

候选并发12、32、64、128、256，每档预热30秒、正式120秒，重复3次。
各轮使用固定种子打乱档位顺序，减少按档位递增带来的顺序影响。
闭环无思考时间，每个请求结束后发送下一个，两端口均匀分担；同一工作空间、主体及回显工具，
每次独立幂等键和调用链，无模型和人工等待。各速率额度调至100万/分钟。
40秒客户端超时，失败不重试；全部错误和超时留在分母。
计时从客户端发送前到响应或异常结束，包含客户端连接获取等待；保存目标发送时长及尾部排空后的实际时长。
吞吐量按实际时长计算，分别报告全部请求完成数/秒与业务成功数/秒。
时延统计包含失败请求（超时为观测到的客户端等待时长），不将仅成功样本作为总体分位数。
本闭环实验不等同于固定到达率生产容量测试，不据此宣称普遍吞吐上限。

三次正式试次均无请求失败、死锁和审计异常的最高已测档位，再持续运行600秒。
若无档位符合条件，保留失败并另行诊断，不自动降级后宣称稳定。

## 共享状态竞争

每档分别对同键重投、额度3的共享调用链、同工作空间配置审计发起20批同步请求。
每批请求数等于该档并发数，每批新建幂等业务键/调用链。预期为：

1. 同键重投：所有响应指向唯一调用，最终成功且模拟HTTP工具只写入一次。
2. 额度竞争：恰好3次执行成功，其余通过预期额度理由拒绝，计数器最终为3。
3. 配置审计：每个成功更新对应一条新增事件，事件序号、前序摘要以及重新计算的摘要全部吻合。

同时报告批次通过率与请求错误。若出现网络错误，即使安全约束未被破坏，也不计整批完全通过；
分别报告安全性和可用性，避免把安全拒绝与服务故障混为一谈。

## 监测与封存

数据库每250ms采样pg_stat_activity（排除采集连接），记录状态、等待类型和查询年龄；
查询年龄不能直接当作锁等待时长。记录每阶段死锁计数增量，结合锁等待日志诊断。
外部Docker采集器记录CPU和内存；若压测端饱和，应先扩容压测端再启动独立批次。
保存逐请求结果、最终调用记录、全量审计链、监测记录、源代码快照、参数及文件摘要。
预试验单独保存，不与正式统计混合；预试验发现的连接错误保留，不通过重试删除。

正式结果由独立离线脚本复算，请求计数、分位数、专项状态、审计摘要与源文件摘要逐项核对。
论文采用一张性能表、一张曲线图及简要竞争结果，讨论饱和现象与证据支持的瓶颈。
未观察到死锁只能表述为所测条件下未观察到，不能证明任意负载下无死锁。

## 执行与复核入口

准备隔离环境使用的 `PRAXIS_STRESS_ADMIN_KEY`、`PRAXIS_STRESS_JWT_SECRET` 和
`PRAXIS_STRESS_ENCRYPTION_KEYS`，保存在不提交仓库的本地环境文件。
加密密钥配置使用 `stress-v1` 标识和32字节密钥的Base64表示。
本批次使用已有的 `praxis-paper:20261001` 镜像，实际镜像摘要及安装版本另行封存；
重新构建时应记录新镜像与依赖版本，生成独立批次。

```powershell
docker compose --env-file work/stress-20261011/credentials.env.local -p praxis-stress-20261011 -f deploy/stress-compose.yml up -d --wait
docker exec praxis-stress-20261011-runner-1 python scripts/paper_stress.py --output artifacts/paper-stress-formal-20261011-01
python scripts/verify_paper_stress.py artifacts/paper-stress-formal-20261011-01 --output work/stress-20261011/verified-summary.json
```

输出目录必须不存在。复核运行源码以批次中的 `source-snapshot.zip` 为准，最终离线分析脚本随复核包提供。
容器统计采样程序、完整依赖列表和时间戳日志作为补充证据保存；采样不读取或输出运行凭据。

## 失败诊断与绘图

`paper_failure_probe_server.py` 和 `paper_failure_probe_client.py` 仅用于独立诊断，
通过当前依赖版本的内部接口记录连接池等待、请求标识、TCP连接及异常链，不用于正式性能计时。
使用 `deploy/stress-diagnostic-compose.yml` 覆盖压测配置，指定新的Compose项目和输出目录；
两个API与客户端共享该目录，已有服务端或客户端记录时拒绝覆盖。诊断运行也会清空其隔离数据库，
不能与同一数据库上的正式测试同时运行。以下目录和项目名应按每次新批次更换：

```powershell
$env:PRAXIS_PROBE_OUTPUT = '/app/artifacts/paper-failure-probe-new-run'
docker compose --env-file work/stress-20261011/credentials.env.local -p praxis-stress-diag-new-run -f deploy/stress-compose.yml -f deploy/stress-diagnostic-compose.yml up -d --wait
docker exec praxis-stress-diag-new-run-runner-1 python scripts/paper_failure_probe_client.py --output /app/artifacts/paper-failure-probe-new-run --repeats 3
docker compose --env-file work/stress-20261011/credentials.env.local -p praxis-stress-diag-new-run -f deploy/stress-compose.yml -f deploy/stress-diagnostic-compose.yml stop
```

服务端在正常退出时写入诊断记录，应待停止命令完成后收集文件；强制终止可能丢失内存中的记录。
历史实验以已封存的源码快照为准；当前脚本包含格式整理和防覆盖检查，不回写旧快照。

`plot_paper_stress.py` 读取离线复核生成的摘要，需要额外安装 `matplotlib`，
通过 `--font` 指定本机中文字体，生成PDF和PNG。绘图和资源汇总在测试结束后执行。
