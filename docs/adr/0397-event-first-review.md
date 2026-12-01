# ADR-0397：评审与 CI 按事件处理

Status: Accepted

[ADR-0392](0392-adopt-fleet-ci-sharding-and-preemptive-review-protocol.md) 的等候窗口来自串行 CI。采用六分片后，评审和检查可能以任何顺序抵达。从 Ready 起分别处理两者，以当前候选的必需检查作为合入条件。此决定只替代原先的固定时机，不替代原 CI、评审处置或高风险独验。执行步骤见[交付手册](../agents/actions-delivery.md)。

## Alternatives considered

把 150 秒缩短成另一固定时长实现简单，但仍会推迟已经到达的反馈。常驻轮询也能发现变化，却引入了维护成本。采用已有通知，缺通知或恢复会话时再限时补查。
