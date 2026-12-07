# 管家清单发布与历史节点记录

Java 节点发布与回调已按 [ADR-0410](../adr/0410-retire-legacy-dify-and-java-node-chat-runtimes.md) 退役。旧清单和运行回执保留供审计，不能作为可激活版本。正式管家发布从受管目标的模型和工具模板冻结原生规范；草稿试用不推进正式指针。运维入口见[部署索引](../../deploy/README.md)。

## 成功样本的独立对照

用POST返回的qa_id查原GET和`agent_runs.qa_id`关联的唯一run，核对succeeded、
expected/observed摘要相等、matched以及快照订单号；不能取“最新run”。
在同一授权主体范围内另读该订单SQL，并独立请求CPMS的`chOrderInfo/chargingInfo/{order_no}`，
比较订单号与状态码；观察时间单独记录，不把两次读取时刻要求相等。
跨主体回读应无正文；撤回后验证原主体也读不到正文，保留路由行，不用删除记录伪装撤回。
原始业务证据仅落私有目录，仓库只记经编辑的结果、环境范围和未验证项。
