/** cd-watch 的判定分支自检（不联网）：用第 407 号票记录的真实形态驱动。 */
import { readFileSync } from "node:fs";
import { attachApprovedAt } from "./cd-watch.mjs";
import {
  assess,
  classifyRun,
  overdueUnfinished,
  recoveryOutcome,
  straightFailures,
} from "./deploy-state.mjs";

const now = new Date("2026-09-30T15:30:00Z");
const cases = [];

// 1. 真实：run 36678842333（58dc271）—— waiting + 有 pending deployment
cases.push([
  "等批准超阈值 ⇒ stuck",
  classifyRun({ status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: 1, pendingCount: 1 }, { now }).kind,
  "stuck",
]);

// 2. 票里记录的**死锁**形态：run 存在、waiting、jobs=0、已超时
//    （曾判成 indeterminate ⇒ assess 报正常 ⇒ 把本票要修的静默又做了一遍）
cases.push([
  "超时仍 jobs=0 ⇒ deadlocked",
  classifyRun({ status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: 0, pendingCount: 0 }, { now }).kind,
  "deadlocked",
]);

// 2b. 详情**取不到**（null）⇒ 未知，不是死锁、更不是正常
cases.push([
  "详情取不到 ⇒ indeterminate",
  classifyRun({ status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: null, pendingCount: null }, { now }).kind,
  "indeterminate",
]);
cases.push([
  "indeterminate ⇒ 报异常（未知不是正常）",
  assess({
    runs: [{ status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: null, pendingCount: null }],
    unfinishedRuns: [{ status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: null, pendingCount: null }],
    fetchedOk: true,
  }).ok,
  false,
]);

// 3. 有作业、无人等批准、**已获批** ⇒ 在等并发锁。这一段被两个方向各纠过一次：
//      · 判 `deadlocked` ⇒ 假阳性（合法排队被说成"卡死了"）；
//      · 改成"不看时长" ⇒ 另一个洞（运行器离线时会永远显示健康）。
//    ⇒ 结论是「**要判，但不是死锁**」：给它一个说得出成因的类别。
cases.push([
  "已获批却在阈值内 ⇒ in-flight（合法排队）",
  classifyRun({ status: "waiting", createdAt: "2026-09-30T15:25:00Z", totalCount: 1, pendingCount: 0 }, { now }).kind,
  "in-flight",
]);
cases.push([
  "已获批**后**排队超阈值 ⇒ queued-too-long（运行器可能离线）",
  classifyRun(
    {
      status: "waiting",
      createdAt: "2026-09-30T06:33:29Z",
      totalCount: 1,
      pendingCount: 0,
      approvedAt: "2026-09-30T06:35:00Z", // 获批于 ~9 小时前
    },
    { now },
  ).kind,
  "queued-too-long",
]);

// 3b. 🔴 **等批准等超了阈值、刚获批** —— 创建时刻已经很老，但"排队"才刚开始。
//     这是第三次被指出同一个根因：判据挂错了时刻。用获批时刻算就不会误报。
cases.push([
  "等批准很久、刚获批 ⇒ in-flight（不得按创建时刻判）",
  classifyRun(
    {
      status: "waiting",
      createdAt: "2026-09-30T06:33:29Z", // 创建于 ~9 小时前
      totalCount: 1,
      pendingCount: 0,
      approvedAt: "2026-09-30T15:25:00Z", // 5 分钟前刚获批
    },
    { now },
  ).kind,
  "in-flight",
]);

// 3c. 拿不到获批时刻 ⇒ **不判**（宁可漏报也不凭创建时刻开假票）
cases.push([
  "拿不到获批时刻 ⇒ in-flight（不猜）",
  classifyRun(
    { status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: 1, pendingCount: 0, approvedAt: null },
    { now },
  ).kind,
  "in-flight",
]);

// 4. 刚创建 5 分钟 ⇒ 不报警
cases.push([
  "阈值内 ⇒ in-flight",
  classifyRun(
    { status: "waiting", createdAt: "2026-09-30T15:25:00Z", totalCount: 1, pendingCount: 1 },
    { now },
  ).kind,
  "in-flight",
]);

// 5. 连续 6 次 cancelled（票里那段的形态）：数到第一个 success 为止，只在已完成的里数
cases.push([
  "连续失败计数（跳过未完成的）",
  straightFailures([
    { status: "waiting", conclusion: null },
    { status: "completed", conclusion: "cancelled" },
    { status: "completed", conclusion: "cancelled" },
    { status: "completed", conclusion: "success" },
  ]),
  2,
]);

// 6. 取数失败 ⇒ 不报正常
cases.push(["取数失败 ⇒ ok=false", assess({ runs: [], fetchedOk: false }).ok, false]);

// 6b. 空发布历史是正常状态：版本发布由人显式发起，main 合并不会产生run。
cases.push(["没有计划发布 ⇒ ok=true", assess({ runs: [], unfinishedRuns: [], fetchedOk: true }).ok, true]);
cases.push([
  "无发布历史说明",
  assess({ runs: [], unfinishedRuns: [], fetchedOk: true }).notes[0]?.kind,
  "no-releases",
]);
cases.push([
  "发布历史取数失败仍报警",
  assess({ runs: [], fetchedOk: false }).alarms[0]?.kind,
  "unavailable",
]);
cases.push([
  "最近列表为空但未完成集合取数失败 ⇒ 报警",
  assess({ runs: [], unfinishedRuns: null, fetchedOk: true }).alarms[0]?.kind,
  "unavailable",
]);
cases.push([
  "最近列表为空但仍有未完成发布 ⇒ 不当作空闲",
  assess({ runs: [], unfinishedRuns: [{ status: "waiting" }], fetchedOk: true }).alarms[0]?.kind,
  "unavailable",
]);

// 6c. 🔴 **卡住的旧 run 被新 run 挤出视野 ⇒ 故障"自愈"**（上线当天实测撞到：
//     一个等了 84 分钟的在等批准，而 assess 说「正常」，因为 runs[0] 是那个刚 push 的）。
cases.push([
  "旧 run 卡住、新 run 在后 ⇒ 仍要报警",
  assess({
    runs: [
      { status: "pending", createdAt: "2026-09-30T15:28:00Z", totalCount: 1, pendingCount: 1 },
      { status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: 1, pendingCount: 1 },
    ],
    unfinishedRuns: [
      { status: "pending", createdAt: "2026-09-30T15:28:00Z", totalCount: 1, pendingCount: 1 },
      { status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: 1, pendingCount: 1 },
    ],
    fetchedOk: true,
    now,
  }).ok,
  false,
]);

// 6d. **但排队不是卡住**：并发锁只保证串行，等着接替前一个的 run 本来就该等。
cases.push([
  "正常排队（最早那个没超期）⇒ 不报警",
  assess({
    runs: [
      { status: "pending", createdAt: "2026-09-30T15:28:00Z", totalCount: 1, pendingCount: 1 },
      { status: "waiting", createdAt: "2026-09-30T15:26:00Z", totalCount: 1, pendingCount: 1 },
    ],
    unfinishedRuns: [
      { status: "pending", createdAt: "2026-09-30T15:28:00Z", totalCount: 1, pendingCount: 1 },
      { status: "waiting", createdAt: "2026-09-30T15:26:00Z", totalCount: 1, pendingCount: 1 },
    ],
    fetchedOk: true,
    now,
  }).ok,
  true,
]);

// 7. 连续 3 次失败 ⇒ 报警。**没有未完成的 run 是正常状态**（`[]`），
//    与「未完成集合取不到」（`null`）不同 —— 两者混同会让每次正常运行都报 unavailable。
const many = assess({
  runs: [
    { status: "completed", conclusion: "cancelled" },
    { status: "completed", conclusion: "cancelled" },
    { status: "completed", conclusion: "cancelled" },
  ],
  unfinishedRuns: [],
  fetchedOk: true,
  straightFailures: 3,
});
cases.push(["连续 3 次失败 ⇒ 报警", many.ok, false]);
cases.push(["告警种类正确", many.alarms.map((a) => a.kind).join(","), "straight-failures"]);

cases.push([
  "版本发布失败时保留Gateway部署成功的分诊依据",
  assess({ runs: [{ status: "completed", conclusion: "failure", deploymentConclusion: "success" }],
    unfinishedRuns: [], fetchedOk: true }).latest.deploymentConclusion,
  "success",
]);

// 7b. 🔴 **未完成集合取不到 ⇒ 未知**（不能用最近列表代替：那个窗口不完整，
//     而「jobs=0 ⇒ 死锁」这条判据恰恰依赖完整性）。
cases.push([
  "未完成集合取不到 ⇒ 报 unavailable",
  assess({
    runs: [{ status: "completed", conclusion: "success" }],
    unfinishedRuns: null,
    fetchedOk: true,
  }).alarms.map((a) => a.kind).join(","),
  "unavailable",
]);

// 7c. **一条 indeterminate 的旧 run 不得挡住后面一条确凿的 stuck** ——
//     这曾经是「只看最早那条」的另一个投影（评审指出）。
cases.push([
  "旧 run 未知、新 run 确凿卡住 ⇒ 两者都报",
  assess({
    runs: [
      { status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: 1, pendingCount: 1 },
    ],
    unfinishedRuns: [
      { status: "waiting", createdAt: "2026-09-30T06:33:29Z", totalCount: 1, pendingCount: 1 },
      { status: "waiting", createdAt: "2026-09-30T08:00:00Z", totalCount: null, pendingCount: null },
    ],
    fetchedOk: true,
    now,
  }).alarms.map((a) => a.kind).sort().join(","),
  "indeterminate,stuck",
]);

// 8. 🔴 **枚举 `overdueUnfinished` 到底把哪些判成要报警** —— 断言**它返回的类别**，
//    不是 `assess().ok`。上一轮我断言 `ok`，而「两条 run 组成的队列恰好仍为 true」
//    让一个真 bug（把普通排队当异常）**通过了用例**。
//
//    ⚠️ 这一条还犯过一次更蠢的错：曾经写成把同一个常量同时当实测值与期望值
//    （`["stuck",...]` vs 同样的字面量），**那个断言永远不会失败**（评审指出）。
//    现在它真的喂进三类输入、读回类别。
const alarmingKinds = [
  ["等批准超阈值", { status: "waiting", totalCount: 1, pendingCount: 1, createdAt: "2026-09-30T06:33:29Z" }, "stuck"],
  ["jobs=0 超阈值", { status: "waiting", totalCount: 0, pendingCount: 0, createdAt: "2026-09-30T06:33:29Z" }, "deadlocked"],
  [
    "详情取不到",
    { status: "waiting", totalCount: null, pendingCount: null, createdAt: "2026-09-30T06:33:29Z" },
    "indeterminate",
  ],
  [
    "已获批却开不了工",
    {
      status: "waiting",
      totalCount: 1,
      pendingCount: 0,
      createdAt: "2026-09-30T06:33:29Z",
      approvedAt: "2026-09-30T06:35:00Z",
    },
    "queued-too-long",
  ],
];
const gotKinds = alarmingKinds.map(([, run]) => {
  const overdue = overdueUnfinished([run], { now });
  return overdue.length === 1 ? overdue[0].verdict.kind : `(none:${overdue.length})`;
});
cases.push(["算卡住的那 4 类（真喂进去再读回）", gotKinds.join(","), "stuck,deadlocked,indeterminate,queued-too-long"]);

// 8b. **不算卡住的那些必须仍然不算**：把三类之外的所有 kind 都过一遍 —— 排队
//     （已获批、等锁）、正在部署、阈值内、已完成、未知状态，一个都不许进 overdue。
for (const [label, run, want] of [
  ["已获批、刚开始排队", { status: "waiting", totalCount: 1, pendingCount: 0, createdAt: "2026-09-30T15:25:00Z" }, 0],
  [
    "已获批、排队超阈值（运行器可能离线）",
    {
      status: "waiting",
      totalCount: 1,
      pendingCount: 0,
      createdAt: "2026-09-30T06:33:29Z",
      approvedAt: "2026-09-30T06:35:00Z",
    },
    1,
  ],
  [
    "等批准很久、刚获批",
    {
      status: "waiting",
      totalCount: 1,
      pendingCount: 0,
      createdAt: "2026-09-30T06:33:29Z",
      approvedAt: "2026-09-30T15:25:00Z",
    },
    0,
  ],
  ["正在部署", { status: "in_progress", totalCount: 1, pendingCount: 0, createdAt: "2026-09-30T06:33:29Z" }, 0],
  ["阈值内", { status: "waiting", totalCount: 1, pendingCount: 1, createdAt: "2026-09-30T15:25:00Z" }, 0],
  ["已完成", { status: "completed", conclusion: "success", createdAt: "2026-09-30T06:33:29Z" }, 0],
  ["未知状态", { status: "something-new", createdAt: "2026-09-30T06:33:29Z" }, 0],
  ["等批准超阈值", { status: "waiting", totalCount: 1, pendingCount: 1, createdAt: "2026-09-30T06:33:29Z" }, 1],
  ["jobs=0 超阈值", { status: "waiting", totalCount: 0, pendingCount: 0, createdAt: "2026-09-30T06:33:29Z" }, 1],
]) {
  cases.push([`overdueUnfinished · ${label}`, overdueUnfinished([run], { now }).length, want]);
}

// 恢复时必须关闭告警票 —— 否则「已恢复」与「还在坏」在 issue 列表上长得一样。
// 实测 2026-10-23：CD 自 12:17 起连续 7 次 success，而 10-14 开的告警票仍开着，
// 8 天没有任何收尾记录。
for (const [label, input, want] of [
  ["健康且有开着的票 → 关闭", { fetchedOk: true, alarms: [], openNumbers: [792] }, "close"],
  ["健康但没有票 → 无事可做", { fetchedOk: true, alarms: [], openNumbers: [] }, "nothing-to-close"],
  ["仍在告警 → 不关", { fetchedOk: true, alarms: [{ kind: "straight-failures" }], openNumbers: [792] }, "still-alarmed"],
  ["取数失败 → 不关", { fetchedOk: false, alarms: [], openNumbers: [792] }, "unknown-keep-open"],
]) {
  cases.push([`recoveryOutcome · ${label}`, recoveryOutcome(input).kind, want]);
}

// 同一次排队发布：审批账本临时不可读，不等于告警已经恢复。
{
  const headSha = "synthetic-release";
  const queued = {
    headSha,
    status: "queued",
    createdAt: "2026-09-30T15:00:00Z",
    totalCount: 1,
    pendingCount: 0,
  };
  const recent = [{ status: "completed", conclusion: "success", createdAt: "2026-09-30T14:30:00Z" }];
  const readFailed = () => { throw new Error("synthetic ledger read failure"); };
  const stamps = (time) => () => new Map(time ? [[headSha, time]] : []);
  for (const [label, runs, readStamps, wantAlarm, wantRecovery] of [
    ["获批后排队 20 分钟", [queued], stamps("2026-09-30T15:10:00Z"), "queued-too-long", "still-alarmed"],
    ["同一 run 的账本读取失败", [queued], readFailed, "indeterminate", "still-alarmed"],
    ["账本读取成功但没有时刻", [queued], stamps(null), null, "close"],
    ["刚获批 1 分钟", [queued], stamps("2026-09-30T15:29:00Z"), null, "close"],
    ["已经开始部署", [{ ...queued, status: "in_progress" }], readFailed, null, "close"],
    ["没有待处理的发布", [], readFailed, null, "close"],
  ]) {
    const unfinishedRuns = attachApprovedAt(runs, {}, readStamps);
    const { alarms } = assess({ runs: recent, unfinishedRuns, fetchedOk: true, now });
    cases.push([`审批账本 · ${label} · 告警`, alarms[0]?.kind ?? null, wantAlarm]);
    cases.push([
      `审批账本 · ${label} · 恢复`,
      recoveryOutcome({ fetchedOk: true, alarms, openNumbers: [792] }).kind,
      wantRecovery,
    ]);
  }
}

// 关闭评论必须陈述**实际成立的判据**。
//
// `assess()` 的 ok 只要求「连续失败 < N」且「无超时未完成」——`[failure, success,
// failure, …]` 这种窗口也是 ok。第一版把它写成「最近 N 次全部 success」，等于在
// issue 时间线上留下一条这次运行从未检查过的断言（评审指出，2026-10-23）。
{
  const source = readFileSync(new URL("./cd-watch.mjs", import.meta.url), "utf8");
  const block = source.slice(
    source.indexOf("const lines = ["),
    source.indexOf("if (dryRun)"),
  );
  cases.push([
    "关闭评论不说「全部 success」",
    /全部\s*success/.test(block) && !/这不是「最近 N 次全部成功」/.test(block) ? "claims" : "honest",
    "honest",
  ]);
  cases.push([
    "关闭评论说明真实判据",
    block.includes("告警判据不再成立") ? "states" : "missing",
    "states",
  ]);
}

let failed = 0;
for (const [name, got, want] of cases) {
  const ok = got === want;
  if (!ok) failed += 1;
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}: ${JSON.stringify(got)}${ok ? "" : ` (want ${JSON.stringify(want)})`}`);
}
if (failed) {
  console.error(`\n${failed} 条未通过`);
  process.exit(1);
}
console.log(`\nwatchdog 自检通过（${cases.length} 条）`);
