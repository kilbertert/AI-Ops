# Dify自助开通验收

范围：41已接入的Java管家；普通Dify应用不变。业务账号与原始证据仅保存在私有目录。

| ID | 前提与动作 | 可观察判据 | 清理 |
|---|---|---|---|
| SS-01 | 平台正常登录，从已发布模板选择未开通客户，一次创建 | UI进度、可进入工作区、真实V1、原App使用入口；无逐租户服务器操作 | 保留授权开通资源 |
| SS-02 | 两次提交相同幂等键；依赖响应丢失后重试 | 同一操作和app，无重复workspace/provider，能够恢复 | 清隔离fixture |
| SS-03 | 目标已有正式管家，复制新副本 | 副本可预览，旧入口保持原版本；显式发布才切换 | 清隔离fixture |
| SS-04 | 修改当前草稿并原生预览、发布 | 同一prompt/tools，实际模型清晰，版本回读一致 | 不改真实资料 |
| SS-05 | 非平台跨租户、伪造环境/路径/凭据、来源无访问权 | 403/400，无外部写入、无敏感信息 | 无 |
| SS-06 | 空站点账号；合法A/B租户订单与QA交叉读取 | 空范围说明/无Java派发；跨租户无正文 | QA按生命周期留存 |
| SS-07 | 源修改、并发发布/撤回、节点配置漂移 | 冲突可见，旧正式状态保留，不覆盖其他操作 | 清隔离fixture |
| SS-08 | 迁移现有登记，再运行旧清单收敛 | app/版本/路由不变；冲突被拒绝，页面管理数据不被覆写 | 保存迁移回执 |

Gateway在一次性数据根真启动，Dify桥及页面驱动真实HTTP；远端模型/CPMS为合成时单列。
真实正例必须有有权公司账号和明确订单；未取得样本写“未完成业务验收”，不伪造登录。


## 依赖收敛回归

- SS-D1：旧全局插件env指0.0.1、发布图固定0.0.2，走SelfService.create/run；只安装来源版本，
  完成副本且选库属于目标。依据ADR0232与实际旧包not found故障。
- SS-D2：同Gateway的旧cpms-node → 开通收敛 → 重试；回读完整声明，第二次零目录写入。
  额外路径、外部地址、共享鉴权、更新回执成功但回读旧内容分别拒绝。
- SS-D3：插件all_installed但缺精确版本、同插件旧版本、依赖通过后创建中断；前两者阻止创建，
  后者重试重新核对依赖，已创建对象按原确定性ID复用。清理一次性数据库/目录。
- SS-D4：部署后正常平台账号重试原优链充失败任务；两端完成、原正式指针不变、目标库不含来源客户资料。
  本地替身不能证明SS-D4，生产操作仍需本任务交付授权。

## KEY-01：存储拒绝与部分完成续跑

环境：隔离SelfService夹具、已部署Gateway与原Dify页面。前提：来源有效；真实入口需平台账号。
数据：只读/满盘受控异常；生产使用原任务，不制造故障。
步骤：隔离开通在写探针失败时断言固定错误码及零客户库/app/key创建；恢复目录后原任务完成。
生产先备份、保留旧key引用，将运行密钥放入服务可写数据根，在服务mount namespace下执行探针，
页面点击原partial任务重试，确认原app/key复用、两端draft及正式路由完全不变。
清理：隔离根自动删除；生产保留用户请求创建的草稿和新凭据、旧文件及备份供回退。

## PUB-RT：编辑保存和受管发布

环境：Dify1.17.1隔离表单与临时Gateway；生产原客服草稿。
前提：正常租户登录，开始节点三项输入，受控query，手动grant，授权对客库。
1. 对既有三节点图打开工具参数表单，读回不应产生grant空值保存；修改指令/选库后仍保留引用。
2. 固定Dify运行时代码分别处理constant/mixed受控query，输出问题/语言/历史应一致。
3. 隔离删除grant/输入，走management/publish，断言409、具体本地原因、固定码、拒绝审计；正式指针不变。
4. 生产只读保存原草稿/正式图/路由，确认仅修复已识别的grant损坏；使用正常Dify保存，
   再开面板确认不被改回空值。点击受管发布，核HTTP成功、版本递增及应用/租户/库一致。
清理：保留用户原业务配置与旧版本回退点，关闭本次临时进程/隧道，不整库恢复。

## PUB-VER：恢复版本保留已迁移引擎

在临时数据根运行 `uv run pytest tests/execution/test_scoped_agent_runner.py -k 'management_version_http or operator_version_selection'`。分别用已登录的客服和管家管理会话选择双格式版本、撤回并恢复同一版，检查请求结果、实际路由及版本。未指定引擎时保留 native；明确选择兼容旧引擎时按选择执行。仅含旧格式的版本仍能恢复。普通重发不能撤销撤回；临时根由测试清理。

## PUB-EDGE：版本发布不能代替能力授权

在隔离数据根运行 `uv run pytest tests/operations/test_app_bundle.py`。先读态再收紧订单读取或撤回所选知识库。分别用旧格式和带原生规范的格式发布：前者返回路由冲突，后者拒绝未授权选库，均不写入版本或路由。随后用既有控制面原本可发布的受限版本连续发布两次：指针按修订号推进，登记完好。使用临时目录，不接触真实 Dify 或客户数据库。

客服 `app-state` 的整数 `native_consumer_publish_contract: 2` 表示边缘还会核对**本应用**登记的知识库；旧布尔标记不能证明这一点。先发布一个选择已授权库的版本，再仅将该库从应用登记中移除，保留租户分发授权。用上次读态和同一修订号再次提交带规范的版本，期望 `CONSUMER_FLOW_INVALID`，回读可见原路由、原版本和收紧后的登记；选库登记缺失或形状错误同样拒绝。无规范的旧格式仍沿用原租户授权合同。

## PUB-NATIVE：本地管家发布按引擎校验

隔离数据根运行 `uv run pytest tests/execution/test_node_capabilities.py`。分别从两个管理入口重发已迁移应用：删除 Java 心跳后新版本仍应保持 native；恢复旧节点版本应被拒；使用原生不能接受的模型名发布时，版本列表和路由均不变。未迁移的节点仍受心跳新鲜度和协议校验。临时根由 pytest 回收，不操作生产节点。

## PUB-EDGE-NATIVE：准备双端原生版本

临时根运行 `uv run pytest tests/dify/test_remote_app_management.py tests/publication/test_environment_release.py tests/operations/test_onboarding_v21_wizard_worker.py tests/operations/test_container_registry_distribution.py`。检查日常发布的草稿/正式内容漂移、实际落库的工具与知识范围、提交前撤权、重复种库与撤回、未批准模型、按目标制品选择旧空机/已有数据/新制品三个组合。旧接收器的负向只允许读态请求；不使用生产案例、真实模型或生产注册表。首次开通或导入不直接切 `native`。

使用临时根追加 `uv run pytest tests/operations/test_app_bundle.py tests/dify/test_remote_app_management.py tests/operations/test_container_registry_distribution.py`：在 `app-state` 与 `app-publish` 之间修改实际管家模板模型或移除工具，确认目标返回拒绝且既有版本不变。旧生产者不识别 `prepare_checked_bundle` 时不得执行旧 `prepare_bundle`；种子包协议或范围与选择不符时不得开始主机写入。现役目录不是冷装恢复入口，分别检查已有正式 unit/密钥/配置/数据库拒绝。原 Dify 管理和未迁移的旧格式发布继续使用原路由。

## PUB-EDGE-ROLLBACK：远端原生续发与显式回退

临时根运行 `uv run pytest tests/operations/test_app_bundle.py tests/dify/test_remote_app_management.py`。从活动 native、可用的双格式版本和原执行器开始，分别驱动客服和管家普通发布与显式恢复，核对两次真实接收后的路由、版本、修订、密钥或节点配置引用。去掉节点心跳或应用私钥，覆盖错误修订、跨工作区、已撤回、无规范与失联，核对事务回滚或单次已提交的明确未确认结果。检查仅本应用同修订可交付的在途原生回合被撤销，已过期、已完成、不同应用或规范保持原样；不接触真实模型或生产。

历史版本不能恢复已撤的照片、实时查询或静态文件选库许可。未指定引擎选择历史版也先读远端状态；active/native 只使用 `app-restore-native`，恢复的模型须仍在中心许可清单。旧端或 retracted/native 的缺省恢复不发写命令。以两个实际历史接收器及已更新目标分别验证，不把普通 `app-change-version` 成功回执当成新动作的证据。
