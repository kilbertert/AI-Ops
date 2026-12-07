"""订单授权查询、充电状态读取与 C 端站点列表路由。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Response, status

from aiops_diagnostics.common.caller_location import (
    STATUS_PERMISSION_NOT_GRANTED,
    parse_caller_location_headers,
)
from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.gateway.dependencies import GatewayDeps
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.identity.scope_context import ScopeContext


def register(app: FastAPI, context: Any, deps: GatewayDeps, api: Any) -> None:
    selected_settings = context.settings

    @app.get("/v1/orders/{order_no}/access")
    def order_access(
        order_no: str,
        caller: ScopeContext = Depends(deps.authenticated_caller),  # noqa: B008
    ) -> dict[str, Any]:
        if not is_order_identifier(order_no):
            raise StandardAPIError(
                status.HTTP_400_BAD_REQUEST,
                "INVALID_ORDER_NO",
                "invalid order number",
            )
        verdict = api._order_authorization(context, caller, order_no)
        if verdict == api.UNAVAILABLE:
            raise StandardAPIError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "ORDER_AUTHORIZATION_UNAVAILABLE",
                "order authorization unavailable",
                retryable=True,
            )
        if verdict == api.NOT_OWNED:
            raise StandardAPIError(
                status.HTTP_404_NOT_FOUND,
                "ORDER_NOT_FOUND",
                "order not found",
            )
        return {
            "order_no": order_no,
            "accessible": True,
            "scope_fingerprint": caller.scope_fingerprint,
        }

    @app.get("/v1/orders/{order_no}/charging-status")
    def charging_status(
        order_no: str,
        response: Response,
        caller: ScopeContext = Depends(deps.authenticated_caller),  # noqa: B008
        business_entry: Annotated[str | None, Header(alias="X-Business-Entry")] = None,
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        if not selected_settings.charging_status_base_url:
            from aiops_diagnostics.consumer.knowledge_access import consumer_endpoint

            try:
                consumer_endpoint(selected_settings, caller.effective_tenant_id)
            except ValueError as exc:
                raise StandardAPIError(404, "CHARGING_STATUS_DISABLED", "route not found") from exc
        api._require_consumer_self_order(caller, business_entry, order_no)
        api._require_visible_order(context, caller, order_no)
        return api._charged_snapshot_response(selected_settings, context, caller, order_no)

    @app.get("/v1/sites")
    def consumer_sites(
        response: Response,
        name: str = "",
        address: str = "",
        limit: str = "",
        scope: str = "",
        radius_km: str = "",
        longitude: Annotated[str | None, Header()] = None,
        latitude: Annotated[str | None, Header()] = None,
        caller: ScopeContext = Depends(deps.authenticated_caller),  # noqa: B008
        business_entry: Annotated[str | None, Header(alias="X-Business-Entry")] = None,
    ) -> dict[str, Any]:
        """C 端只读站点列表：默认返回本人订单关联站点，nearby 返回定位附近的站点。"""
        from aiops_diagnostics.consumer import consumer_sites as consumer_sites_module
        from aiops_diagnostics.consumer.knowledge_access import consumer_endpoint

        response.headers["Cache-Control"] = "no-store"
        api._require_consumer_self(caller, business_entry)
        try:
            if consumer_sites_module.parse_scope(scope) == "nearby":
                location = parse_caller_location_headers(longitude, latitude)
                if location.status == STATUS_PERMISSION_NOT_GRANTED:
                    raise consumer_sites_module.ConsumerSitesRefused(
                        "LOCATION_PERMISSION_REQUIRED", "location permission is not granted"
                    )
                if not location.granted:
                    raise consumer_sites_module.ConsumerSitesRefused(
                        "INVALID_LOCATION", f"invalid caller location: {location.reason or 'malformed'}"
                    )
                consumer_sites_module.parse_keywords(name, address)
                parsed_limit = consumer_sites_module.parse_limit(limit)
                parsed_radius = consumer_sites_module.parse_radius_km(radius_km)
                diag_settings = getattr(context.runtime, "diagnostic_settings", None) or Settings.from_config(
                    selected_settings.server_config_file
                )
                return consumer_sites_module.nearby_sites_for_consumer(
                    caller,
                    diag_settings,
                    location,
                    name=name,
                    address=address,
                    limit=parsed_limit,
                    radius_km=parsed_radius,
                )
            try:
                base_url = consumer_endpoint(selected_settings, caller.effective_tenant_id)
            except ValueError as exc:
                raise StandardAPIError(
                    404, "TENANT_ENDPOINT_UNRESOLVED", "business endpoint is not registered"
                ) from exc
            return consumer_sites_module.sites_for_consumer(
                caller,
                base_url,
                name=name,
                address=address,
                limit=consumer_sites_module.parse_limit(limit),
            )
        except consumer_sites_module.ConsumerSitesRefused as exc:
            code_status = 403 if exc.code == "CONSUMER_SCOPE_REQUIRED" else 400
            if exc.code.endswith("UNAVAILABLE"):
                code_status = 502
            raise StandardAPIError(code_status, exc.code, str(exc)) from exc
