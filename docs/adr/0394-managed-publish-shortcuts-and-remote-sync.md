---
status: active
---

# ADR-0394：快捷指令按受管应用定位，在所属环境发布

## 决定

发布抽屉和工作台只提交应用标识与编辑内容。Gateway 的
`POST /v1/dify/management/shortcuts`、`/shortcuts/save`、`/shortcuts/action`
（后两条同属该管理前缀）先核验桥凭据和公司会话，再从受管应用登记行确定环境、租户和业务入口。
同租户同入口共享一组指令；应用标识不是新的存储分区。管理列表包含草稿和停用项，
三个语言字典均按原值返回，支持的语言由 `SUPPORTED_LANGUAGES` 声明，不替缺失译文填值。

本机直接调用 ShortcutManager。远端独立客户节点沿用 ADR-0380 的钉扎 SSH
与容器内标准输入通道，调用 `app-shortcuts` 的 list、save 或 action。
客户机按自身受管应用登记行复核租户和入口；未登记或归属不符则拒绝。客户机数据库是该环境唯一写入点，不异步复制、不回写控制面的同名租户。
客户机尚未升级时提示升级，不能退回本机写入。

## 备选方案

- **在控制面数据库写入后再异步同步至远端客户机（已否决）**：会导致双写漂移、版本乐观锁失效，且违反 ADR-0380「客户机数据库是该环境唯一写入点」原则。
- **直接放开公网暴露 `/v1/shortcuts` 写端点给浏览器（已否决）**：绕过同源桥双凭据与受管应用租户归属校验，扩大外部攻击面。
- **旧版客户节点不支持 `app-shortcuts` 时降级写控制面本机（已否决）**：会产生假成功并污染控制面数据，故必须 Fail-Closed 返回 `ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE`。

## 编辑契约

保存按钮或横幅时，新建传 code；编辑传 shortcut_id 和 expected_revision。code 与 kind 创建后不可变。可选地址缺省时保留，显式 null 清除；横幅始终需要跳转地址。
publish、fork_draft、disable、delete 按标识与修订操作；rollback 另需 version_no；
suppress、restore 按 code 操作本租户覆盖项，不改平台默认。浏览器向同源桥发送
`action: "shortcut-action"` 时用 `shortcut_action` 指定生命周期动作，桥转成 Gateway 的 `action`。
租户级角色不包含平台管理权限，按标识操作也必须核对业务入口。

## 影响

沿用现有发布模型、历史版本及乐观锁，不迁移 SQLite，也不改变客户端读取按钮和横幅的契约。
环境升级与现场验收分别进行；接口验证不代表客户机已部署。
