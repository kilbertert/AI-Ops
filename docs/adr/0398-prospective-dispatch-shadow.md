# ADR-0398：首批 20 个需求只观测分流，不改变派单

Status: Accepted

[ADR-0388](0388-adopt-fleet-domain-topology-and-four-wave-dispatch.md) 的写集归属保持不变。同步另一域的一份操作手册可能使分类结果升为四波次，却并未产生第二份能独立验收的工作。本仓在[事件优先评审](0397-event-first-review.md)落地后启用通用治理套件的影子观测；按[试点手册](../agents/sdlc-pilot-workflow.md#分流影子试点)取连续 20 个新需求，而非 20 个 PR。真实派单仍用原规则，高风险独验照旧，样本满额不自动转正。

## Alternatives considered

直接替换分类器可以立即减少一部分交接，但会在取得证据前改变执行。只回放已合并 PR 更快，却无法还原派工前已知的依赖和实际交接，也遗漏撤回的需求。前瞻观测需要等待真实需求；未执行路线的耗时不能由此推算。
