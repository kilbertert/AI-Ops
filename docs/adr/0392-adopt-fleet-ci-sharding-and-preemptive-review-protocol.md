# ADR-0392: 接入 fleet-kit@v1 三分片并发 CI、前端管理台 PR 门禁与抢占式评审协议

Status: Accepted
Date: 2026-11-30

固定等候窗口已由 [ADR-0397](0397-event-first-review.md) 的事件优先规则替代。以下保留当时测量与决策；分片和必需 CI 继续生效。

## Context

截至 `#1884` 的近 300 次 GitHub Actions 遥测与 JUnit XML 剖析表明，即使在 [ADR-0355](0355-tier-pytest-markers-and-ci-heavy-paths.md) 与 [ADR-0357](0357-converge-p2-test-markers-ci-gating-and-hotspots.md) 之后，PR 合入主干的同步阻塞依然严重制约多智能体并发研发（[ADR-0388](0388-adopt-fleet-domain-topology-and-four-wave-dispatch.md)）：

1. **单机串行执行瓶颈**：`ci.yml` 将 5,759 条测试（累计 ~1,389 CPU 秒）与静态检查、打包、Gateway Docker 镜像构建全部塞进 1 台 4 核 `ubuntu-latest`，导致常规 PR 墙钟耗时中位数 306s、P90 378s、峰值 427s，其中 `Run tests` 占 88%–91%。
2. **两点 diff 误升级与白名单盲区**：`git diff "$base" "$head"` 在 `main` 前进时把无关提交带入在途 PR，同时 `llmdoc/**/*.mdx` 与 `.spec/**` 未入文档档白名单，导致纯文档 PR 落入全量测试与镜像构建；任何 `tests/dify/*` 纯 Python 单测改动也会触发 `run_docker=true` 冷拉上游 `langgenius/dify-api` 镜像（单用例 78s）。
3. **前端管理台 PR 门禁漏检**：`services/aiops-console/**` 高频变更时，`ci.yml` 未执行 `npm run typecheck` 与 `npm test`，编译或组件回归只能等到合入 `main` 后在 `release-dify-edge-image.yml` 才暴露。
4. **串行盲等导致每 PR 2.33 轮 CI**：近 100 次 CI 中 `cancelled=0`，大量提交在 PR 开 Ready 后盲等 6 分钟 CI 结束才处理 2.5 分钟即到达的 Devin Review 意见并同步 `main`，形成连续多轮全量重跑。
5. **跨域运行期耦合排除“仅跑单域单测直通 main”**：AST 全仓分析证实 `.fleet-kit.json` 的正交五域隔离的是 Git 写集冲突面，而非无环运行期导入图（`L0` 存在 154 条指向 `S1a/S1b/S2/P1` 的装配导入，业务流之间存在 34 条横向导入），因此合入 `main` 前必须维持全量测试覆盖与 `passed >= 4000` / `skipped <= 10` 基线。

## Decision

将可跨仓复用的确定性分档、LPT 分片、多 XML 聚合门禁与抢占式评审协议提炼至 `kilbertert/fleet-kit@v1`（`v1.4.0` / `ADR 0017`），本仓以薄壳方式接入：

1. **在 `.fleet-kit.json` 声明 `ci_gate` 机器真源**：
   - `docs_globs` 纳入 `docs/**/*.md`、`*.md`、`llmdoc/**/*.mdx`、`.spec/**`，并同步扩展 `docs_test_pattern` 覆盖 `llmdoc/` 与 `.spec/` 读取单测；
   - `routes` 收紧 `docker` 仅覆盖 Dify 部署/补丁与 3 个 `docker` 标记测试文件本身，新增 `console` 路由守护 `services/aiops-console/**` 与 `deploy/dify-36/edge/**`；
   - `sharding` 配置 6 分片（结合按实测 JUnit 缩放的 Top 40 慢测权重，`6 × 4 vCPU` 测试分片 + 1 路构建检查，兼顾单 PR 极速反馈与 2–3 PR 并发不撞 Public 仓 20 并发上限），`junit_gate` 保持 `full_floor=4000`、`docs_floor=400`、`max_skipped=10`。
2. **将 `.github/workflows/ci.yml` 重构为 4 作业薄壳 DAG（并令 `ci.yml` 与 `afk-policy.yml` 兼容 `merge_group`）**：
   - `plan`：调用 `kilbertert/fleet-kit/actions/ci-plan@v1`（三点 merge-base diff + `--no-renames` + fail-closed 回退）；
   - `test`（Matrix `[1, 2, 3]`，文档档仅 `[1]`）：调用 `actions/ci-shard@v1` 做 LPT 均分，执行 `uv run pytest -rs -n 4 --dist loadfile`；
   - `package-and-console`（与 `test` 并行）：执行 `ruff`、`compileall`、`uv pip check`、`uv build`，在 `route_console == 'true'` 时执行 `services/aiops-console` `typecheck` 与 `npm test`，非文档档构建校验 Gateway 镜像；
   - `verify`（保持 Ruleset 必需检查名 `verify` 零变更）：通过 `if: always() && needs.plan.result != 'skipped'` 跳过草稿并在任何上游失败或手动取消时通过首步 `if: cancelled()` fast-fail 转红（防止手动取消将必需检查标为 `skipped` 绕过 Ruleset），自动选取各分片最新 attempt 制品（兼容 `gh run rerun --failed`），调用 `actions/ci-verify@v1` 校验 `upstream_ok`、`expected_reports == total_shards`、聚合 `passed >= floor` 与 `skipped <= 10`。
3. **升级本地结果校验工具与 P1 慢测**：
   - `tools/verification/ci_results.py` 兼容单文件与多文件/目录聚合校验；
   - `tests/operations/test_onboarding_wizard_validation.py` 通过将 `public_smoke.run_post_publish_https_smoke` 的 `sleep_fn` 注入为空操作（消除 4.0s 纯假 HTTP 轮询空等），同时保留有意校验 SQLite C 层 5 秒 `busy_timeout=5000` 的底层契约测试不动。
4. **落地 Agent 预检与 2.5m 抢占式评审协同规约**：
   - 更新 `docs/agents/actions-delivery.md` 与 `docs/agents/domain-dispatch-playbook.md`（同步引用 `fleet-kit` `domain-dispatch` skill）：推送前强制完成 <15s 本地预检与定向 `-n 0` 单测（高风险先过 V1 再标 Ready）；PR Ready 后 2.5m 并发核对 Devin Review 与 `origin/main` 漂移，一次性合并推送利用 `cancel-in-progress: true` 掐断旧跑。

## Alternatives considered

### 1. 按 `.fleet-kit.json` 五域在 PR 上仅跑改动域单测并直接合入 `main`
- **最强论点**：单域 PR 可直接削减 70% 以上测试算力。
- **否决原因**：AST 导入分析已证伪“写集互斥 = 运行期无跨域依赖”；在无分层合并队列前置兜底时直接删减跨域单测会让回归静默进入 `main`。采用 6 分片水平并发可在保留 100% 覆盖的前提下达到近似墙钟提速。

### 2. 在本仓 `tools/verification/` 编写专属分片脚本而非提炼到 `fleet-kit@v1`
- **最强论点**：改动集中在单仓内，无需发版上游套件。
- **否决原因**：违反 `fleet-kit` 零拷贝薄壳契约（`ADR 0015`/`ADR 0016`），会导致舰队其他仓库重复拷贝分档/分片/XML 门禁脚本并产生漂移。

### 3. 直接在 Ruleset 开启 GitHub Merge Queue 替代分片提速
- **最强论点**：消除多 PR 并发时的手动 `Merge main` 同步。
- **否决原因**：本仓 `allow_auto_merge=false` 且约 75% 日常 PR 为单会话变更；未分层前开 Merge Queue 会让单个 PR 跑两遍完整 CI。本轮先通过 `merge_group` 兼容做好前置准备并把单轮 CI 压进 ~75–90s。

## Consequences

- 常规全量 PR 墙钟耗时由 5–7 分钟降至 ~1.5 分钟量级，且 `llmdoc/**/*.mdx` / `.spec/**` 文档 PR 精准走 ~40s 文档档；
- `services/aiops-console/**` 具备 PR 阶段必跑 TypeScript 与 Vitest 门禁，并行隐藏在测试分片窗口内无额外墙钟开销；
- `verify` 与 `Workflow policy` 两个 GitHub Ruleset 必需检查名与 `passed >= 4000` / `skipped <= 10` 基线 100% 保持不变。
