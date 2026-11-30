"""Gateway 入站调用者鉴权协议、多路径解析器组合及本人订单范围授权器。"""

from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from typing import Any, Protocol
from urllib.parse import urlsplit

from aiops_diagnostics.common.bounded_http import (
    FORM_CONTENT_TYPE,
    JSON_CONTENT_TYPE,
    ErrorMapping,
    HttpFailure,
    RequestSpec,
    basic_auth_header,
    form_body,
    parse_raw_envelope,
    request_json,
)
from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.common.endpoint_policy import is_loopback_host
from aiops_diagnostics.data.sources import mysql_site_mapper, scoped_live_sources
from aiops_diagnostics.identity.capability import (
    CAPABILITY_ASSERTED,
    CAPABILITY_UNASSERTED,
    VERDICT_REFUSE,
    capability_verdict,
)
from aiops_diagnostics.identity.query_scope import (
    QueryScope,
    ShopDirectory,
    SiteScopeMapper,
    operator_site_scope_from_shops,
    resolve_query_scope,
)
from aiops_diagnostics.identity.scope_context import (
    SCOPE_ERROR_AUTH_FAILED,
    SCOPE_TYPE_ALL,
    SCOPE_TYPE_ORGAN,
    DataScope,
    ScopeContext,
    ScopeError,
    ScopeRequest,
    ScopeResolver,
    SubjectRecord,
    UpmsDirectory,
    is_operator_entry,
    is_tenant_level_account,
)

_LOGGER = logging.getLogger(__name__)

CALLER_AUTH_INVALID = "caller_auth.invalid"
CALLER_AUTH_FORBIDDEN = "caller_auth.forbidden"
CALLER_AUTH_UNAVAILABLE = "caller_auth.unavailable"
CALLER_AUTH_CONFIG_MISSING = "caller_auth.config_missing"

#: 入站来源密钥的请求头（#444 / ADR-0009 D8）。由**可信的那一跳**（未来是公司网关）覆盖式注入，
#: 前端不持有 —— 因此它是**调用方自报不了**的判据，也是两条信任模式之间唯一的分派依据。
#: 与 ``http_auth.INTERNAL_TOKEN_HEADER`` 同一条形状：AI-Ops 自己的入站秘密走独立的头，
#: 不复用 ``Authorization``（那一个装的是被校验的凭据，不是「这一跳可信」的断言）。
SOURCE_KEY_HEADER = "X-AIOps-Source-Key"


def _is_safe_bearer_token(token: str) -> bool:
    return bool(token) and not token.startswith("aops_") and all(33 <= ord(c) <= 126 for c in token)


def source_key_accepted(configured: str, presented: str | None) -> bool:
    """来源密钥这道门：**未配置即不启用**，带且验过才认（#444 / ADR-0009 D9）。

    三条判据各有理由，都不是「顺手写的比较」：

    - ``configured`` 为空 ⇒ 一律 ``False``。这是 D8「未配置密钥时该路径整体不启用」的落点：
      fail closed 指的是**新链路不参与**，而不是「没有密钥就放行」。
    - ``presented`` 为空/缺失 ⇒ ``False``。不带这个头是**正常请求**（既有客户端与会话链
      就是这样），必须继续按既有链处理，所以这里返回 ``False`` 而不是抛错。
    - 比较走 ``hmac.compare_digest``：这道门对着可达的入口，逐字节比较会把「猜中几个字符」
      暴露成可用的时间侧信道，使枚举密钥成为可能。编码成 ``bytes`` 再比较是因为
      ``compare_digest`` 对含非 ASCII 的 ``str`` 会抛 ``TypeError`` —— 那会让一个畸形请求头
      变成 500，等于把「拒绝」写成了「崩」。

    这里**不做**任何规范化（不去空白、不折叠大小写、不剥前缀）：密钥是本侧生成的定长随机串，
    任何「宽容比较」都只会缩短有效密钥空间。运维配置进来时已被 ``_env`` 去掉两侧空白。
    """
    if not configured or not presented:
        return False
    return secrets.compare_digest(configured.encode("utf-8"), presented.encode("utf-8"))


class CallerAuthError(RuntimeError):
    def __init__(self, message: str, *, code: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class CallerContextResolver(Protocol):
    def resolve(
        self,
        token: str,
        *,
        required_scope: str,
        third_session: str | None = None,
        platform_entry: str | None = None,
        source_key: str | None = None,
    ) -> ScopeContext: ...


class RegisteredCallerResolver:
    """先完成原公司身份验证，再按本环境登记检查有效租户。"""

    def __init__(self, resolver: CallerContextResolver, registry) -> None:
        self.resolver = resolver
        self.registry = registry

    def resolve(self, token: str, **kwargs) -> ScopeContext:
        from aiops_diagnostics.common.environment_registry import EnvironmentRegistryError

        context = self.resolver.resolve(token, **kwargs)
        try:
            self.registry.require(context.effective_tenant_id)
        except EnvironmentRegistryError as exc:
            unavailable = str(exc) == "ENVIRONMENT_REGISTRY_UNAVAILABLE"
            raise CallerAuthError(
                "business environment admission refused",
                code=CALLER_AUTH_UNAVAILABLE if unavailable else CALLER_AUTH_FORBIDDEN,
                retryable=unavailable,
            ) from exc
        return context


class OrderAuthorizer(Protocol):
    def can_access(self, context: ScopeContext, order_no: str) -> bool: ...


class DisabledOrderAuthorizer:
    def can_access(self, context: ScopeContext, order_no: str) -> bool:
        del context, order_no
        raise CallerAuthError(
            "standard order authorization is not configured",
            code=CALLER_AUTH_CONFIG_MISSING,
        )


@dataclass(frozen=True, slots=True)
class IntrospectionSettings:
    url: str
    client_id: str
    client_secret: str = field(repr=False)
    audience: str
    timeout_seconds: int = 5

    def validate(self) -> None:
        parsed = urlsplit(self.url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("introspection URL must be a complete HTTP or HTTPS URL")
        if parsed.scheme == "http" and not is_loopback_host(parsed.hostname):
            raise ValueError("remote introspection URL must use HTTPS")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("introspection URL must not contain credentials, query, or fragment")
        if not self.client_id or not self.client_secret or not self.audience:
            raise ValueError("introspection client credentials and audience are required")
        if not 1 <= self.timeout_seconds <= 30:
            raise ValueError("introspection timeout must be between 1 and 30 seconds")


class DisabledCallerResolver:
    def resolve(
        self,
        token: str,
        *,
        required_scope: str,
        third_session: str | None = None,
        platform_entry: str | None = None,
        source_key: str | None = None,
    ) -> ScopeContext:
        del token, required_scope, third_session, platform_entry, source_key
        raise CallerAuthError(
            "standard access-token validation is not configured",
            code=CALLER_AUTH_CONFIG_MISSING,
        )


class SourceKeyCallerResolver:
    """按**入站来源密钥**在两条信任模式之间分派（#444 / ADR-0009 D8–D9）。

    同一个入口上并存两条凭据路径：既有链（会话 / introspection / UPMS）与新链（公司
    OAuth2 令牌）。分派依据是**来源密钥**，而不是「令牌长什么样」或「试出来哪个解析器不报错」：

    - 按令牌形态分派要靠试错，顺序错了就是**静默降级**（先问会话、被拒，再问令牌路径），
      而两条路径的身份来源不同，降级的落点也就无法预期。
    - 来源密钥是**调用方自报不了**的判据：它由可信的那一跳（未来是公司网关）覆盖式注入，
      前端不持有，因此「带着正确密钥」等价于「这一跳被信任过」。

    三条边界：

    1. **未配置密钥时本类根本不构造**（见 ``gateway_api._caller_resolver``）—— 新链路整体不
       参与，请求仍按既有链处理或拒绝。fail closed 指的是**门不开**，不是「没门就放行」。
    2. **密钥验过才走新链，否则一律走既有链**，且既有链的输入（``third_session`` /
       ``platform_entry``）原样透传 —— 分派只决定「谁来解析」，不改解析结果。
    3. **带密钥的请求不再看 ``third_session``**：两条路径的凭据是两种东西（会话值 vs 公司令牌），
       同时带齐也由密钥定夺，避免「同一个请求因为多带一个头而换了身份来源」。
    """

    def __init__(
        self,
        source_key: str,
        company: CallerContextResolver,
        fallback: CallerContextResolver,
    ) -> None:
        if not source_key:
            raise ValueError("a source key is required to route between trust modes")
        self._source_key = source_key
        self._company = company
        self._fallback = fallback

    def resolve(
        self,
        token: str,
        *,
        required_scope: str,
        third_session: str | None = None,
        platform_entry: str | None = None,
        source_key: str | None = None,
    ) -> ScopeContext:
        if source_key_accepted(self._source_key, source_key):
            # 不传 ``third_session``：这条路径的凭据是公司令牌，会话值对它没有意义
            # （``CompanyTokenCallerResolver`` 也是 ``del third_session``）。
            return self._company.resolve(token, required_scope=required_scope, platform_entry=platform_entry)
        return self._fallback.resolve(
            token,
            required_scope=required_scope,
            third_session=third_session,
            platform_entry=platform_entry,
        )


class EntryCallerResolver:
    """按申报入口在本环境两条凭据链之间分派（登记表部署，ADR-0320）。

    与 ``SourceKeyCallerResolver`` 同一形状、不同判据：来源密钥证明的是「这一跳
    可信」，``X-Business-Entry`` 只回答「这个请求落在哪个内容域」。同一个入口上
    并存的两条本环境链——``operator`` 入口的个人 Bearer 走 ``UpmsCallerResolver``
    （``GET /user/info`` 上游验证），其余入口（``consumer``、缺失、非法值）原样
    落到既有链——分派只决定**谁来解析**，两条链各自全量验证身份。

    三条边界：

    1. 入口判据复用 ``is_operator_entry``（strip+lower，与上游入口的规范化
       ``~* ^\\s*operator\\s*$`` 同口径）——入口怎么判只有一份实现，漂移的方向
       就是某条链收不到请求。
    2. **UPMS 的拒绝不落回会话链**：入口声明 operator 就是把凭据交给 UPMS 验证，
       被拒后改试会话链等于「同一份凭据换一条链再猜一遍」——两条链的身份来源
       不同，错投的落点无法预期（密钥门 docstring 里写明的同一种错）。
    3. ``third_session`` 不越过入口：operator 链只收到令牌（``UpmsCallerResolver``
       本来就不读会话/入口参数），会话值只在落到既有链时透传——一个请求不能
       同时是两种凭据。

    本类只在装配层判定「登记表 + 会话链 + 本环境 UPMS」三者都成立时构造；不满足
    时构造方返回既有链——未配登记表（旧 41 形状）的行为逐字不变。
    """

    def __init__(
        self,
        upms: CallerContextResolver,
        fallback: CallerContextResolver,
        *,
        site_scope: Callable[[str, str], QueryScope] | None = None,
        token_site_scope: Callable[[str, str, str], QueryScope] | None = None,
    ) -> None:
        self._upms = upms
        self._fallback = fallback
        self._site_scope = site_scope
        self._token_site_scope = token_site_scope

    def resolve(
        self,
        token: str,
        *,
        required_scope: str,
        third_session: str | None = None,
        platform_entry: str | None = None,
        source_key: str | None = None,
    ) -> ScopeContext:
        # 来源密钥决定的是「密钥门要不要拦在更前面」——走到这里说明那一级已经分派
        # 完成；本层不再读它（``del`` 与两条链上的同款写法一致）。
        del source_key
        if is_operator_entry(platform_entry):
            context = self._upms.resolve(token, required_scope=required_scope)
            return self._normalize_operator_scope(context, token=token)
        return self._fallback.resolve(
            token,
            required_scope=required_scope,
            third_session=third_session,
            platform_entry=platform_entry,
        )

    def _normalize_operator_scope(self, context: ScopeContext, *, token: str = "") -> ScopeContext:
        """UPMS 混合断言（org/shop/site）规范化到**实时站点集合**（ADR-0320 后续）。

        与 ``OperatorCpms.refresh_scope`` 同一种权威口径：账号的站点集合由 UPMS
        店铺归属 + 充电库站点映射**此刻**给出。不规范化时，首次鉴权的范围指纹带
        ``/user/ds`` 断言的 organ/shop ID，复核/回读换成纯站点集合——同一组站点
        被指纹判成「权限已变」而误拒；纯店铺断言更会在复核前就被当成空站点拒绝。
        ``all``/``self`` 与接缝未注入时原样透传：前者由
        ``refresh_scope`` 同样放行，后者按复核既有 fail closed 处理。
        目录答复跨租户或不可达：不落回会话链，按本链真实分类拒绝。

        ``/user/ds`` 断言的 ``siteIds``（直授站点）**不并入**授权集合：本条链上
        站点权威只有实时店铺→站点映射一份，并集等于拿登录快照给自己加授权。
        仅持有直授站点、映射为空者在此被收窄为空集合——这与 ``refresh_scope``
        对同一账号本就会做的事相同（复核/回读同样替换），是把既有拒绝**提前**
        到首鉴并保持三段口径一致，不是本接缝新增的收窄；下游 ``operator_scope``
        按既有 OPERATOR_SITE_SCOPE 判拒。

        租户顶层主账号（``is_tenant_level_account(user_type)`` 且非代查）不受公司
        店铺隔离门约束（与 ``data_scope_rule.py`` / ``build_trial_scope`` 同口径）：
        当公司 UPMS ``/user/ds`` 故障降级到角色 ``dsType`` 推导并返回 ``organ`` +
        空店铺集合时，若不按租户顶层归一到 ``SCOPE_TYPE_ALL``，本链会在首鉴或
        ``operator_scope`` 误报 ``OPERATOR_SITE_SCOPE_REQUIRED``（2026-11-25
        95 正式 HTTPS 窗口实证）。归一化后租户边界仍由 ``effective_tenant_id`` 与
        ``RegisteredCallerResolver`` 强制收口，不会跨租户。
        """
        scope = context.data_scope
        if (
            context.subject.b_user_id
            and not context.delegated
            and is_tenant_level_account(context.subject.user_type)
        ):
            target_scope = DataScope(type=SCOPE_TYPE_ALL)
            if scope == target_scope:
                return context
            return replace(
                context,
                data_scope=target_scope,
                scope_fingerprint="",
            )
        if scope.type != SCOPE_TYPE_ORGAN:
            return context
        lookup = self._site_scope
        if lookup is None:
            if self._token_site_scope is None:
                return context
            if not _is_safe_bearer_token(token):
                raise CallerAuthError("invalid operator bearer token", code=CALLER_AUTH_INVALID)
            lookup = partial(self._token_site_scope, token)
        try:
            resolved = lookup(context.subject.b_user_id, context.effective_tenant_id)
        except Exception as exc:
            if (
                self._site_scope is None
                and isinstance(exc, ScopeError)
                and exc.code == SCOPE_ERROR_AUTH_FAILED
            ):
                raise CallerAuthError(
                    "operator bearer rejected by shop lookup", code=CALLER_AUTH_INVALID
                ) from exc
            raise CallerAuthError(
                "operator site scope is unavailable",
                code=CALLER_AUTH_UNAVAILABLE,
                retryable=True,
            ) from exc
        if resolved.tenant_id != context.effective_tenant_id:
            raise CallerAuthError("operator site scope tenant mismatch", code=CALLER_AUTH_INVALID)
        return replace(
            context,
            data_scope=DataScope(type=SCOPE_TYPE_ORGAN, site_ids=tuple(resolved.site_ids or ())),
            scope_fingerprint="",
        )


class UpmsCallerResolver:
    """Validate company Bearer tokens through the existing UPMS boundary."""

    def __init__(self, settings: Settings) -> None:
        if not settings.upms.base_url:
            raise ValueError("UPMS caller validation requires AIOPS_UPMS_BASE_URL")
        self.resolver = ScopeResolver(UpmsDirectory(settings.upms))

    def resolve(
        self,
        token: str,
        *,
        required_scope: str,
        third_session: str | None = None,
        platform_entry: str | None = None,
        source_key: str | None = None,
    ) -> ScopeContext:
        # #644：平台凭据路径**不读**入口头 —— 范围由 UPMS 目录按令牌断言，会话/令牌链上
        # 那条「入口绑定数据范围」的判定（``entry_data_scope``）不属于这里。写成 ``del``
        # 是有意的：谁后来真读它会直接 NameError，而不是悄悄拿到一个没人决定过含义的值。
        # #1040：``required_scope`` 同理 —— 本链是 UNASSERTED 档，请求的 scope 不被
        # 读取；读它就是给「有任意权限就放行」的错配检查复活。
        del third_session, source_key, platform_entry, required_scope
        if not _is_safe_bearer_token(token):
            raise CallerAuthError("invalid platform access token", code=CALLER_AUTH_INVALID)
        try:
            context = self.resolver.resolve(ScopeRequest(credential=token))
        except ScopeError as exc:
            raise CallerAuthError("platform access token rejected", code=CALLER_AUTH_INVALID) from exc
        # UNASSERTED（#1040）：cloud-auth 暴露的是**平台权限**（有没有任何一项），
        # 不是资源 scope —— 拿它判「有没有 required_scope」是错配（原「有任意权限
        # 就放行」检查对同一份权限集与自省链给出相反答案）。本链只判身份与租户，
        # 能力由角色门另行拒绝；``permissions`` 记空集即如实标注「没有断言」。
        return replace(
            context,
            permissions=frozenset(),
            capability_source=CAPABILITY_UNASSERTED,
        )


class IntrospectionCallerResolver:
    def __init__(self, settings: IntrospectionSettings) -> None:
        settings.validate()
        self.settings = settings

    def resolve(
        self,
        token: str,
        *,
        required_scope: str,
        third_session: str | None = None,
        platform_entry: str | None = None,
        source_key: str | None = None,
    ) -> ScopeContext:
        # #644：与 ``UpmsCallerResolver`` 同一决定 —— 自省路径的范围由令牌载荷
        # （``data_scope`` 声明）断言，入口头不被读取；``del`` 保证后来真读它的人
        # 撞上 NameError 而不是沉默语义。
        del third_session, source_key, platform_entry
        if not token or token.startswith("aops_"):
            raise CallerAuthError("invalid access token", code=CALLER_AUTH_INVALID)
        payload = self._introspect(token)
        if payload.get("active") is not True:
            raise CallerAuthError("inactive access token", code=CALLER_AUTH_INVALID)

        subject_id = _text(payload.get("sub"))
        tenant_id = _text(payload.get("tenant_id") or payload.get("tenantId"))
        if not subject_id or not tenant_id:
            raise CallerAuthError("access token is missing subject or tenant", code=CALLER_AUTH_INVALID)

        audience = _values(payload.get("aud"))
        if self.settings.audience not in audience:
            raise CallerAuthError("access token audience is not accepted", code=CALLER_AUTH_INVALID)

        scopes = frozenset(_scope_values(payload.get("scope")))
        # ASSERTED（#1040）：凭据自身断言了 scope 集合，成员判定走唯一的那张表。
        if capability_verdict(CAPABILITY_ASSERTED, required_scope, scopes) == VERDICT_REFUSE:
            raise CallerAuthError("access token scope is insufficient", code=CALLER_AUTH_FORBIDDEN)

        expires_at = payload.get("exp")
        if not isinstance(expires_at, (int, float)) or expires_at <= datetime.now(UTC).timestamp():
            raise CallerAuthError("access token is expired", code=CALLER_AUTH_INVALID)

        try:
            data_scope = _data_scope(payload.get("data_scope") or payload.get("dataScope"))
        except ValueError as exc:
            raise CallerAuthError("invalid access-token data scope", code=CALLER_AUTH_INVALID) from exc
        subject = SubjectRecord(
            b_user_id=subject_id,
            c_user_id=_text(payload.get("c_user_id") or payload.get("cUserId")) or None,
            username=_text(payload.get("username")),
            tenant_id=tenant_id,
            organ_id=_text(payload.get("organ_id") or payload.get("organId")) or None,
            shop_id=_text(payload.get("shop_id") or payload.get("shopId")) or None,
        )
        roles = frozenset(_values(payload.get("roles")))
        permissions = frozenset(_values(payload.get("permissions"))) | scopes
        return ScopeContext.build(
            caller=subject,
            subject=subject,
            delegated=False,
            effective_tenant_id=tenant_id,
            data_scope=data_scope,
            roles=roles,
            permissions=permissions,
            capability_source=CAPABILITY_ASSERTED,
        )

    def _introspect(self, token: str) -> Mapping[str, Any]:
        # The transport skeleton owns request assembly, the failure capture set
        # and the status-code table. This client only declares how its own
        # domain errors are built -- including the one deliberate difference
        # from the default table: introspection treats 400 as a rejected token
        # (a malformed token), not just 401/403.
        def _rejected(_failure: HttpFailure) -> Exception:
            return CallerAuthError("introspection rejected the token", code=CALLER_AUTH_INVALID)

        def _unavailable(_failure: HttpFailure) -> Exception:
            return CallerAuthError(
                "introspection service is unavailable",
                code=CALLER_AUTH_UNAVAILABLE,
                retryable=True,
            )

        def _invalid_body(_failure: HttpFailure) -> Exception:
            # A body that is not valid UTF-8/JSON is a transport-level fault of
            # the same family as an unreachable service, and must stay retryable
            # rather than escaping as an unmapped exception.
            return CallerAuthError(
                "introspection service is unavailable",
                code=CALLER_AUTH_UNAVAILABLE,
                retryable=True,
            )

        payload = request_json(
            RequestSpec(
                url=self.settings.url,
                method="POST",
                headers={
                    "Authorization": basic_auth_header(self.settings.client_id, self.settings.client_secret),
                    "Accept": JSON_CONTENT_TYPE,
                    "Content-Type": FORM_CONTENT_TYPE,
                },
                body=form_body({"token": token}),
                timeout=self.settings.timeout_seconds,
            ),
            mapping=ErrorMapping(
                auth_rejected=_rejected,
                http_error=_unavailable,
                unavailable=_unavailable,
                invalid_body=_invalid_body,
                invalid_envelope=_rejected,
                auth_rejected_statuses=frozenset({400, 401, 403}),
            ),
            envelope=parse_raw_envelope,
        )
        if not isinstance(payload, Mapping):
            raise CallerAuthError("invalid introspection response", code=CALLER_AUTH_INVALID)
        return payload


class ScopedOrderAuthorizer:
    """订单授权判定：某身份能否查某订单。

    范围一律来自 ``resolve_query_scope(context)``，因此管家端会话的运营商维度
    （#426：会话身份带上该 B 端主体的运营商站点集合）与平台 Bearer 调用者的数据
    范围走同一个判定。判定只回答「能查 / 被拒绝」，订单不存在与无权查看得到同一个
    ``False``——订单号不能用来探测他人业务。

    **判定为不可见时的第二意见（2026-10-22）**：公司令牌里的 ``shop_ids`` 是
    **登录那一刻**的快照，而公司列表接口 ``/chOrderInfo/page`` 每次请求都实时查
    ``/shopuser/getShops``（``@ShopDataScope(realTime = true)``）。登录后店铺绑定若被
    修改，列表里会出现新店铺的订单，而这里按旧快照判成「不属于」——用户看到的正是
    「这个订单不属于当前账户」。

    ADR-0009 决定 2 要求**正常路径**不要为用不上的答案打公司内部端点，所以不能在
    解析时一律实时查（那会让每个管家端请求多一跳，并把该端点的故障引进所有请求）。
    这里改成：**快照说「能看」就直接返回**（正常路径零成本）；**快照说「不能看」时
    才向公司权威端点确认一次**，确认能看就放行并记一行可区分日志。

    为什么这个方向是安全的：回退只可能把 ``False`` 变成 ``True``，而那次查询问的
    正是「公司此刻认为这个账号拥有哪些店铺」——与列表接口同一个来源。判定用的仍是
    同一套 ``QueryScope`` 机制，没有放宽租户边界，也没有绕过站点映射。
    """

    def __init__(
        self,
        settings: Settings,
        *,
        shop_directory: ShopDirectory | None = None,
        scope_mapper: Callable[[Settings], AbstractContextManager[SiteScopeMapper]] | None = None,
    ) -> None:
        self.settings = settings
        self.shop_directory = shop_directory
        self.scope_mapper = scope_mapper or mysql_site_mapper

    def can_access(self, context: ScopeContext, order_no: str) -> bool:
        query_scope = resolve_query_scope(context)
        with scoped_live_sources(self.settings, scope=query_scope) as sources:
            if sources.get_orders(order_no):
                return True
        refreshed = self._refresh_operator_sites(context)
        if refreshed is None:
            return False
        with scoped_live_sources(self.settings, scope=refreshed) as sources:
            allowed = bool(sources.get_orders(order_no))
        if allowed:
            _LOGGER.info(
                "order_authorization_stale_shop_snapshot tenant_hash=%s",
                hashlib.sha256(context.effective_tenant_id.encode("utf-8")).hexdigest()[:16],
            )
        return allowed

    def _refresh_operator_sites(self, context: ScopeContext) -> QueryScope | None:
        """按**公司实时店铺集合**重算一次运营商站点范围；不适用时返回 ``None``。

        只对「管家端入口 + 运营商站点口径」生效。以下情况一律返回 ``None``（不回退）：

        - 范围不是 ``organ``（``self`` / ``all`` 与店铺绑定无关，快照差异不存在）；
        - 令牌里没有 B 端主体（消费者路径，本就没有店铺概念）；
        - 公司权威端点未配置或不可用 —— **失败关闭，不把故障变成放行**。
        """
        scope = context.data_scope
        if scope.type != SCOPE_TYPE_ORGAN:
            return None
        b_user_id = context.subject.b_user_id or ""
        if not b_user_id:
            return None
        directory = self.shop_directory
        mapper_factory = self.scope_mapper
        if directory is None or mapper_factory is None:
            return None
        try:
            shop_ids = directory.shop_ids_by_b_user_id(b_user_id)
            with mapper_factory(self.settings) as mapper:
                refreshed = operator_site_scope_from_shops(
                    shop_ids, context.effective_tenant_id, mapper=mapper
                )
        except Exception as exc:  # noqa: BLE001 - 回退是**可选**步骤，不能让它把请求炸掉
            # 公司端点或充电库不可用：保持原判定（拒绝），不把一次上游故障变成放行。
            #
            # ``except Exception`` 是有意的（2026-10-22 部署验收发现）：这里此前只列了
            # ``(ScopeError, SourceError, ValueError)``，于是一个**编程错误**（例如装配时
            # 传进来的目录类型不对，抛 ``AttributeError``）会逃出 ``can_access``，把一个
            # 本该「拒绝」的判定变成 500。回退是锦上添花，它的任何失败都不该改变
            # 「拒绝」这个结论 —— 真正的判定已经在上面那次查询里做完了。
            #
            # 只记异常**类型名**，不记消息：与其它授权日志同一口径（消息可能带上游细节）。
            _LOGGER.warning("order_authorization_refresh_failed error=%s", type(exc).__name__)
            return None
        return refreshed


def _data_scope(value: object) -> DataScope:
    if not isinstance(value, Mapping):
        raise CallerAuthError("access token is missing data scope", code=CALLER_AUTH_INVALID)
    return DataScope(
        type=_text(value.get("type")) or "organ",
        organ_ids=tuple(_values(value.get("organ_ids") or value.get("organIds"))),
        shop_ids=tuple(_values(value.get("shop_ids") or value.get("shopIds"))),
        site_ids=tuple(_values(value.get("site_ids") or value.get("siteIds"))),
    )


def _scope_values(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return tuple(item for item in value.split() if item)
    return _values(value)


def _values(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(text for item in value if (text := _text(item)))
    return ()


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""
