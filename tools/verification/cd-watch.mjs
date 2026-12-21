#!/usr/bin/env node
/**
 * CD 状态守望：#407 的信号端。取数 → 判定 → 有异常时**开一张票**。
 *
 * 判定在 `deploy-state.mjs`（纯函数、可自检）；本文件只负责 GitHub API 与告警投递。
 *
 * ## 为什么用「开票」而不是「失败」
 *
 * 判据是**状态**（有没有待处理的发布、最近几次成功没有），不是**动作**。定时任务失败
 * 只会让红色出现在一个没人天天看的页面上 —— 那正是本票要修的病（静默失效）。
 * 开票会出现在 issue 列表里，且**一张未关的票就是未处理的告警**。
 *
 * ## 为什么直接调 `gh` 而不走 workflow cache
 *
 * 本仓的 AFK 工作流把 runner HOME 当缓存、只在需要时 `npm ci`。本脚本只用 `gh`，
 * 不引入依赖解析的失败面 —— 一个「检查部署状态」的脚本自己因为依赖装不上而静默，
 * 就复现了它要修的形态。
 *
 * 用法：`gh auth login` 之后 `node .sandcastle/cd-watch.mjs [--dry-run] [--limit N]`
 */

import { fetchRunnerSummary } from "./runner-status.mjs";
import { execFileSync } from "node:child_process";
import {
  DEFAULT_STRAIGHT_FAILURES,
  DEFAULT_STUCK_MINUTES,
  assess,
  recoveryOutcome,
} from "./deploy-state.mjs";

export const ALARM_LABEL = "cd:needs-attention";
const ALARM_TITLE = "CD 状态：已发起的发布卡住或连续未成功";

function gh(args) {
  return execFileSync("gh", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
}

function enrich(runs) {
  // 两个只有 job/部署层面才知道的量：等批准的**部署记录**与作业数。
  // 它们正是「死锁 vs 等批准」的唯一区分点，值得每次多两次调用。
  return runs.map((run) => {
    let totalCount = null;
    let pendingCount = null;
    let deploymentConclusion = null;
    let deploymentStatus;
    try {
      const jobs = JSON.parse(gh(["api", `repos/{owner}/{repo}/actions/runs/${run.databaseId}/jobs`]));
      totalCount = jobs.total_count;
      const deployment = jobs.jobs?.find((job) => job.name === "deploy-41");
      deploymentConclusion = deployment?.conclusion ?? null;
      deploymentStatus = deployment?.status;
      pendingCount = JSON.parse(
        gh([
          "api",
          `repos/{owner}/{repo}/actions/runs/${run.databaseId}/pending_deployments`,
          "--jq",
          "length",
        ]),
      );
    } catch {
      // 取不到就是 null（未知），判定侧按「不知道」处理，不按「没有」处理。
    }
    // workflow 的结果包含发布说明；部署结果单独保留，避免把说明失败解释为需要回滚。
    return { ...run, totalCount, pendingCount, deploymentStatus, deploymentConclusion };
  });
}

/**
 * 取每个 run 的**获批时刻** —— 从部署账本读，不是从 run 猜。
 *
 * 🔴 为什么必须要它：`pending_deployments` 只回答「**现在**有没有部署在等批准」，
 * 一旦获批就变成空 —— 而那恰恰是"排队"开始的那一刻。于是「已获批、在等并发锁」
 * 这个状态下拿不到任何时间锚，只能退回**创建时刻**，而创建时刻在"等批准等了很久
 * 才获批"的 run 上会给出假阳性（评审三次指出，见 `classifyRun` 的注释）。
 *
 * **唯一来源是部署账本的状态时间线**（`waiting → queued → in_progress`）：
 *   · `queued` 只出现在**首次批准**的那一刻（后续状态推送不会退回 `queued`），
 *     所以它是"获批时刻"的代理；实测它与 `in_progress` 只隔 0.5 分钟；
 *   · 取两者的**最早**时刻；两者都没有（尚未获批）⇒ 该 sha 不入表 ⇒ 判定侧不判。
 *
 * ⚠️ 两条曾经的写法与其问题（都按实测改掉了）：
 *   · 曾以为 `actions/runs/<id>/deployments` 能按 run 取 —— 该端点**不存在**（404），
 *     账本挂在**仓库级**，与 run 的关联只有 `sha`；
 *   · 曾把 `pending_deployments.current_user` 当首选来源 —— 实测那个字段是 **null**，
 *     本仓没有任何一次部署带过它。注释里写过"最准"，**实现从没这么做过**，已删。
 */
export function approvedStamps({ repo, environment = "production-41", limit = 20 } = {}) {
  const args = [
    "api",
    `repos/{owner}/{repo}/deployments?per_page=${limit}`,
    "--jq",
    `[.[] | select(.environment == "${environment}") | {id, sha, created_at}]`,
  ];
  if (repo) args.splice(2, 0, "--repo", repo);
  const deployments = JSON.parse(gh(args));
  // 🔴 **同一个 sha 可能有多条 deployment**（重跑一次就是新的一条）：必须取**最新**
  //    那条的时间线，否则一条早已失败的旧记录会把新记录的获批时刻覆盖成旧的 ——
  //    而那正好会让"刚获批"看起来像"排了很久"（评审指出）。
  //    判据用 `created_at`（deployment 自己的创建时刻，与 run 的创建时刻同源）。
  const latestBySha = new Map();
  for (const item of Array.isArray(deployments) ? deployments : []) {
    const created = Date.parse(item.created_at ?? 0);
    const known = latestBySha.get(item.sha);
    if (known === undefined || created > Date.parse(known.created_at ?? 0)) {
      latestBySha.set(item.sha, item);
    }
  }
  const bySha = new Map();
  for (const item of latestBySha.values()) {
    const statuses = JSON.parse(
      gh([
        "api",
        `repos/{owner}/{repo}/deployments/${item.id}/statuses`,
        "--jq",
        "[.[] | {state, created_at}]",
      ]),
    );
    let approved = null;
    for (const entry of Array.isArray(statuses) ? statuses : []) {
      if (entry.state === "in_progress" || entry.state === "queued") {
        const t = Date.parse(entry.created_at);
        if (Number.isFinite(t) && (approved === null || t < approved)) approved = t;
      }
    }
    if (approved !== null) bySha.set(item.sha, new Date(approved).toISOString());
  }
  return bySha;
}

/**
 * 给每个未完成的 run 补上**获批时刻** —— 从部署账本按 `sha` 找，不是从 run 猜。
 *
 * 🔴 为什么必须要它：`pending_deployments` 只回答「**现在**有没有部署在等批准」，
 * 一旦获批就变成空 —— 而那恰恰是"排队"开始的那一刻。于是「已获批、在等并发锁」
 * 这个状态下拿不到任何时间锚，只能退回**创建时刻**，而创建时刻在"等批准等了很久
 * 才获批"的 run 上会给出假阳性（评审三次指出，见 `classifyRun` 的注释）。
 */
export function attachApprovedAt(runs, options = {}, readStamps = approvedStamps) {
  let stamps;
  try {
    stamps = readStamps(options);
  } catch {
    // 读取失败与成功读取但没有时间戳不同：需要账本的排队判据不能确认恢复。
    return runs.map((run) => ({ ...run, approvedAt: null, approvalLedgerReadFailed: true }));
  }
  return runs.map((run) => ({ ...run, approvedAt: stamps.get(run.headSha) ?? null }));
}

/** 取最近若干次 CD run 的形态；取不到返回 `fetchedOk: false`（不抛）。 */
export function fetchRuns({ repo, workflow = "cd.yml", limit = 10 } = {}) {
  const args = [
    "run",
    "list",
    "--workflow",
    workflow,
    "--limit",
    String(limit),
    "--json",
    "databaseId,status,conclusion,createdAt,headSha",
  ];
  if (repo) args.push("--repo", repo);
  let runs;
  try {
    runs = JSON.parse(gh(args));
  } catch (error) {
    return { runs: [], fetchedOk: false, error: String(error.message ?? error) };
  }
  return { runs: enrich(runs), fetchedOk: true };
}

/**
 * 取**全部未完成**的 run —— 不受「最近 N 次」窗口限制。
 *
 * 🔴 为什么必须单独取：上限为 N 的窗口会让一个旧的卡住 run **在 N 次更新的 run
 * 之后从视野里消失**（评审指出）。而"卡住"的定义恰恰是"它一直没结束" ——
 * 用「最近 N 次」去找它，等于用一个会随时间收窄的窗口去找一个**随时间变得更该被
 * 看见**的东西。
 *
 * ⚠️ 判据靠这条的**完整性**：`jobs=0` ⇒ 死锁这条只有在拿到该 run 的**完整**列表时
 * 才成立。所以这里按**每个状态**分别取（`--status` 是精确过滤，不做窗口截断），
 * 任一状态取不到就整体报「取数失败」—— **宁可报未知，也不返回部分结果**。
 */
export function fetchUnfinished({ repo, workflow = "cd.yml", limit = 100 } = {}) {
  const statuses = ["queued", "in_progress", "waiting", "requested", "pending"];
  const collected = [];
  for (const status of statuses) {
    const args = [
      "run",
      "list",
      "--workflow",
      workflow,
      "--status",
      status,
      "--limit",
      String(limit),
      "--json",
      "databaseId,status,conclusion,createdAt,headSha",
    ];
    if (repo) args.push("--repo", repo);
    let runs;
    try {
      runs = JSON.parse(gh(args));
    } catch (error) {
      return { runs: [], fetchedOk: false, error: `status=${status}: ${error.message ?? error}` };
    }
    // 取满上限说明可能还有更多 ⇒ **不完整**，不能拿它判 jobs=0。
    if (runs.length >= limit) {
      return { runs: [], fetchedOk: false, error: `status=${status} 命中上限 ${limit}，结果可能不完整` };
    }
    collected.push(...runs);
  }
  // 未完成的 run 才需要「获批时刻」——判定"排队多久"要用它作锚，不能用创建时刻。
  return { runs: attachApprovedAt(enrich(collected), { repo, workflow, limit }), fetchedOk: true };
}

/** The bodies of every open ticket on this label, used by the healthy path. */
function openAlarmNumbers(label) {
  return JSON.parse(
    gh(["issue", "list", "--state", "open", "--label", label, "--json", "number", "--limit", "10"]),
  ).map((issue) => issue.number);
}

function closeAlarms(numbers, body) {
  for (const number of numbers) {
    // Comment first: closing alone leaves a reader guessing what fixed it, and
    // the comment is what a person searching the tracker will find.
    gh(["issue", "comment", String(number), "--body", body]);
    gh(["issue", "close", String(number), "--reason", "completed"]);
  }
  return { kind: "closed", numbers };
}

function announce(title, body, label) {
  try {
    gh(["label", "create", label, "--color", "d93f0b", "--description", "CD 未按预期发生"]);
  } catch {
    // 标签已存在即成功；这里不因它失败而中断。
  }
  const open = JSON.parse(
    gh(["issue", "list", "--state", "open", "--label", label, "--json", "number", "--limit", "10"]),
  );
  if (open.length > 0) {
    // 已有未关的票 ⇒ 追加一条评论，不重复开票。一张未关的票本身就是「还没处理」。
    gh(["issue", "comment", String(open[0].number), "--body", body]);
    return { kind: "commented", number: open[0].number };
  }
  const url = gh(["issue", "create", "--title", title, "--body", body, "--label", label]).trim();
  return { kind: "created", url };
}

function main() {
  const dryRun = process.argv.includes("--dry-run");
  const limitArg = process.argv.indexOf("--limit");
  const limit = limitArg > -1 ? Number(process.argv[limitArg + 1]) : 10;
  // 两条取数各司其职，都失败才算取数失败：
  //   · `fetchUnfinished` —— **全部**未完成的 run（判「有没有谁卡住」；不受窗口截断）；
  //   · `fetchRuns` —— 最近 N 次（判「连续多少次没成功」；这条本来就只看最近）。
  const unfinished = fetchUnfinished({ limit: 100 });
  const recent = fetchRuns({ limit });
  // 🔴 **两份取数必须都成功才算取数成功** —— 它们服务两条**独立**判据，任何一份失败
  // 都意味着有一条判据无法成立。用 `||` 合并会让「最近取数失败 + 未完成取数成功」
  // 变成「一切正常」：那时连续失败计数喂的是未完成列表（全是未完成 ⇒ 计数恒为 0），
  // 恰好把「连续 N 次没成功」这条判据变成永远不响（评审指出）。
  const fetchedOk = unfinished.fetchedOk && recent.fetchedOk;
  const error = unfinished.error ?? recent.error;
  // 「有没有谁卡住」吃**全部未完成**的 run；「连续多少次没成功」吃**最近 N 次**。
  // 两份数据不能互换 —— 用窗口去找卡住的 run 等于用一个随时间收窄的窗口去找一个
  // 随时间更该被看见的东西。
  const result = assess({
    runs: recent.runs,
    // `null` = 这份取数失败（**不是**「没有未完成的 run」）—— 空数组与 null 含义不同。
    unfinishedRuns: unfinished.fetchedOk ? unfinished.runs : null,
    fetchedOk,
    stuckMinutes: DEFAULT_STUCK_MINUTES,
    straightFailures: DEFAULT_STRAIGHT_FAILURES,
  });

  const releasePending = unfinished.fetchedOk && unfinished.runs.length > 0;
  if (releasePending) {
    const runner = fetchRunnerSummary();
    delete process.env.RUNNER_READ_TOKEN;
    console.log(runner.message);

    if (["unknown", "missing", "shared", "offline"].includes(runner.kind)) {
      result.alarms.push({ kind: `runner-${runner.kind}`, reason: runner.message });
      result.ok = false;
    }
    for (const run of unfinished.runs) {
      const queued = (Date.now() - Date.parse(run.approvedAt ?? "")) / 60000;
      if (run.status !== "completed" && run.status !== "in_progress" && queued >= 2) {
        console.log(`CD ${run.databaseId}: 已等待${Math.round(queued)}分钟；${runner.message}；继续核对并发锁`);
      }
    }
  } else if (result.notes.some((note) => note.kind === "no-releases")) {
    console.log("尚无待处理版本发布；main 合并不会部署生产");
  }
  if (result.ok) {
    // Healthy — but `ok` on its own leaves no trace. Close whatever alarm is
    // open, so "recovered" stops looking identical to "still broken". The
    // decision is a pure function so it can be tested without the API.
    // Query even in `--dry-run`: the whole point of a dry run here is to see
    // *whether a ticket would be closed*. Skipping the query made the preview
    // print "CD 状态正常" for a repository that had an open alarm — measured
    // 2026-10-23, when issue #792 was open while `--dry-run` reported nothing.
    const openNumbers = openAlarmNumbers(ALARM_LABEL);
    const outcome = recoveryOutcome({
      fetchedOk,
      alarms: result.alarms,
      openNumbers,
    });
    if (outcome.kind === "close") {
      // Say what `result.ok` actually establishes, not what it suggests.
      // `assess()` only requires "fewer than N consecutive failures" and "no
      // overdue unfinished run" — a window of `[failure, success, failure, …]`
      // is `ok: true` while most runs failed. Writing "all N succeeded" would
      // put a claim in the issue timeline that this run never checked
      // (review, 2026-10-23).
      const lines = [
        "## CD 告警条件不再成立",
        "",
        `最近 ${limit} 次 CD 中，开头连续未成功 ${result.straight} 次（阈值 ${DEFAULT_STRAIGHT_FAILURES}），`,
        "且没有超时未完成的 run。告警判据不再成立，因此自动关闭本票。",
        "",
        "**这不是「最近 N 次全部成功」** —— 判据只看连续失败次数与卡住的 run；",
        "若要确认每一次的结果，看 `gh run list --workflow=cd.yml`。",
        "",
        "自动关闭：本票由 `cd-watch` 在告警条件不再成立时关闭。",
      ];
      if (dryRun) {
        console.log(lines.join("\n"));
        return;
      }
      console.log(JSON.stringify(closeAlarms(outcome.numbers, lines.join("\n"))));
      return;
    }
    console.log(
      outcome.kind === "nothing-to-close" ? "CD 状态正常" : `CD 状态正常（${outcome.kind}）`,
    );
    return;
  }
  // 取数失败也算异常，但**不冒充**成上面两种 —— 报「未知」比报「正常」诚实。
  const lines = ["## CD 状态异常", ""];
  for (const alarm of result.alarms) lines.push(`- **${alarm.kind}**：${alarm.reason}`);
  if (!fetchedOk) lines.push(`- 取数失败：${error ?? "unknown"}`);
  if (result.latest) {
    lines.push("");
    lines.push(
      `最近一次：\`${result.latest.kind}\`（${result.latest.reason}）` +
        `，最近**已完成**的 CD 里开头连续 ${result.straight} 次不是 success。`,
    );
    if (result.latest.deploymentConclusion === "success" && result.latest.kind === "failed") {
      lines.push("Gateway部署已成功；版本发布未完成。只补发布说明，不据此回滚或重启服务。");
    }
  }
  lines.push(
    "",
    "CD 由发布负责人显式发起；本告警检查已启动任务的卡住、失败与取数状态。",
    "卡住时检查部署 runner、并发锁与访问链路，见 `docs/agents/env-41-runbook.md` 的 CD 一节。",
  );
  const body = lines.join("\n");
  if (dryRun) {
    console.log(body);
    return;
  }
  const outcome = announce(ALARM_TITLE, body, ALARM_LABEL);
  console.log(JSON.stringify(outcome));
}

if (process.argv[1] && process.argv[1].endsWith("cd-watch.mjs")) main();
