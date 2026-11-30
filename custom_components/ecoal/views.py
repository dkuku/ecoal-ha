"""HTTP Views, WebSocket API, and custom panel registration for eCoal integration."""
from __future__ import annotations

import logging
from pathlib import Path
import re
import time
from typing import Any

from aiohttp import web
import voluptuous as vol
from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import EcoalCoordinator

_LOGGER = logging.getLogger(__name__)


VIEWS_REGISTERED = "ecoal_views_registered"


def _get_coordinator(hass: HomeAssistant, entry_id: str | None = None) -> EcoalCoordinator | None:
    coordinators = hass.data.get(DOMAIN, {})
    if not coordinators:
        return None
    if entry_id and entry_id in coordinators:
        return coordinators[entry_id]
    return next(iter(coordinators.values()), None)


async def _async_execute_control_action(
    coordinator: EcoalCoordinator,
    body: dict[str, Any],
) -> tuple[bool, str | None, int]:
    """Validate and execute a high-level control action on the coordinator.

    Returns (success, error_message, http_status_code).
    """
    action = body.get("action")
    value = body.get("value")

    try:
        if action == "set_boiler_temp":
            if value is None:
                return False, "Missing value", 400
            temp = int(value)
            if not (30 <= temp <= 85):
                return False, f"Boiler temperature {temp}°C out of range [30..85]", 400
            success = await coordinator.client.set_target_boiler_temp(temp)
        elif action == "set_dhw_temp":
            if value is None:
                return False, "Missing value", 400
            temp = int(value)
            if not (30 <= temp <= 70):
                return False, f"DHW temperature {temp}°C out of range [30..70]", 400
            success = await coordinator.client.set_target_dhw_temp(temp)
        elif action == "set_room_day_temp":
            temp_val = body.get("value", body.get("temp"))
            if temp_val is None:
                return False, "Missing value", 400
            try:
                temp = float(temp_val)
            except (ValueError, TypeError):
                return False, "Invalid room temperature value", 400
            if not (10.0 <= temp <= 35.0):
                return False, f"Room day temp {temp}°C out of range [10..35]", 400
            success = await coordinator.async_set_room_day_temp(temp)
        elif action == "set_room_night_temp":
            temp_val = body.get("value", body.get("temp"))
            if temp_val is None:
                return False, "Missing value", 400
            try:
                temp = float(temp_val)
            except (ValueError, TypeError):
                return False, "Invalid room temperature value", 400
            if not (10.0 <= temp <= 35.0):
                return False, f"Room night temp {temp}°C out of range [10..35]", 400
            success = await coordinator.async_set_room_night_temp(temp)
        elif action == "refill_hopper":
            kg_raw = body.get("kg", coordinator.hopper_capacity_kg)
            kg = int(kg_raw)
            if not (10 <= kg <= 1000):
                return False, f"Hopper capacity {kg} kg out of range [10..1000]", 400
            success = await coordinator.async_refill_hopper(kg)
        elif action == "set_feeder_mode":
            if value is None:
                return False, "Missing value", 400
            mode = int(value)
            if mode not in (0, 1, 2, 3):
                return False, f"Invalid feeder mode {mode}. Expected 0, 1, 2, or 3", 400
            success = await coordinator.async_set_feeder_mode(mode)
        elif action == "set_dhw_priority":
            if value is None:
                return False, "Missing value", 400
            success = await coordinator.async_set_dhw_priority(bool(value))
        elif action == "set_blower_correction":
            if value is None:
                return False, "Missing value", 400
            corr = int(value)
            if not (-6 <= corr <= 6):
                return False, f"Blower correction {corr}% out of range [-6..6]", 400
            success = await coordinator.async_set_blower_correction(corr)
        elif action == "set_exhaust_temp_regulator":
            if value is None:
                return False, "Missing value", 400
            success = await coordinator.async_set_exhaust_temp_regulator(bool(value))
        elif action == "set_mixer_mode":
            if value is None:
                return False, "Missing value", 400
            mode = int(value)
            if mode not in (0, 1, 2):
                return False, f"Invalid mixer mode {mode}. Expected 0, 1, or 2", 400
            success = await coordinator.async_set_mixer_mode(mode)
        elif action == "ack_alarm":
            success = await coordinator.client.ack_alarms()
        elif action == "force_co_mode":
            lowered = bool(body.get("lowered", True))
            hours = int(body.get("hours", 2))
            success = await coordinator.async_force_co_mode(lowered=lowered, hours=hours)
        elif action == "force_schedule_mode":
            schedule_id = int(body.get("schedule_id", 24))
            lowered = bool(body.get("lowered", True))
            hours = int(body.get("hours", 2))
            if hasattr(coordinator, "async_force_schedule_mode"):
                success = await coordinator.async_force_schedule_mode(
                    schedule_id=schedule_id, lowered=lowered, hours=hours
                )
            else:
                success = await coordinator.async_force_co_mode(lowered=lowered, hours=hours)
        elif action == "start_legionella":
            duration = int(body.get("duration", 30))
            target_dhw = int(body.get("target_dhw", 60))
            target_co = int(body.get("target_co", 65))
            success = await coordinator.async_start_legionella(
                target_dhw=target_dhw,
                target_co=target_co,
                duration_mins=duration,
            )
        elif action == "stop_legionella":
            success = await coordinator.async_stop_legionella(reason="manual_cancel")
        elif action == "record_cleaning":
            success = await coordinator.async_record_cleaning()
        elif action == "set_cleaning_date":
            cleaned_at = body.get("last_cleaned_at") or body.get("date") or value
            coal_burned = body.get("coal_burned_kg")
            if coal_burned is not None:
                try:
                    coal_burned = float(coal_burned)
                except (ValueError, TypeError):
                    coal_burned = None
            success = await coordinator.async_set_cleaning_data(
                last_cleaned_at=str(cleaned_at) if cleaned_at else None,
                coal_burned_kg=coal_burned,
            )
        elif action == "set_legionella_date":
            last_run = body.get("last_run") or body.get("date") or value
            success = await coordinator.async_set_legionella_date(
                str(last_run) if last_run else None
            )
        elif action == "extinguish":
            success = await coordinator.async_extinguish_furnace()
        elif action == "set_auto_mode":
            if value is None:
                return False, "Missing value", 400
            success = await coordinator.client.set_auto_mode(bool(value))
        elif action == "sync_clock":
            success = await coordinator.client.sync_clock()
        else:
            return False, f"Unknown action: {action}", 400
    except (ValueError, TypeError) as err:
        return False, f"Invalid parameter format: {err}", 400

    if success:
        await coordinator.async_request_refresh()
        return True, None, 200
    return False, "Furnace rejected command", 500


class EcoalComProxyView(HomeAssistantView):
    """Proxy view tunneling binary eCoal hex frames to/from furnace."""

    url = "/api/ecoal/com"
    name = "api:ecoal:com"
    cors_allowed = False

    async def get(self, request: web.Request) -> web.Response:
        return await self._handle(request)

    async def post(self, request: web.Request) -> web.Response:
        return await self._handle(request)

    async def _handle(self, request: web.Request) -> web.Response:
        com = request.query.get("com")
        if not com and request.method == "POST":
            try:
                body = await request.json()
                com = body.get("com")
            except Exception:
                pass

        if not com:
            return web.Response(text="Missing 'com' parameter", status=400)

        entry_id = request.query.get("entry_id")
        coordinator = _get_coordinator(request.app["hass"], entry_id)
        if coordinator is None or coordinator.client is None:
            return web.Response(text="eCoal coordinator not available", status=503)

        response_text = await coordinator.client.send_raw_command(com)
        if response_text is None:
            return web.Response(text="Failed to communicate with furnace", status=502)

        return web.Response(text=response_text, content_type="text/plain")


class EcoalStatusView(HomeAssistantView):
    """View providing instant JSON cached status from coordinator."""

    url = "/api/ecoal/status"
    name = "api:ecoal:status"
    cors_allowed = False

    async def get(self, request: web.Request) -> web.Response:
        entry_id = request.query.get("entry_id")
        coordinator = _get_coordinator(request.app["hass"], entry_id)
        if coordinator is None or coordinator.data is None:
            return web.Response(text="eCoal status not available", status=503)

        return self.json(coordinator.data)


class EcoalControlView(HomeAssistantView):
    """High-level REST control endpoint for quick furnace operations."""

    url = "/api/ecoal/control"
    name = "api:ecoal:control"
    cors_allowed = False

    async def post(self, request: web.Request) -> web.Response:
        entry_id = request.query.get("entry_id")
        coordinator = _get_coordinator(request.app["hass"], entry_id)
        if coordinator is None:
            return self.json({"error": "eCoal coordinator not available"}, status_code=503)

        try:
            body = await request.json()
        except Exception:
            return self.json({"error": "Invalid JSON body"}, status_code=400)

        ok, error, status_code = await _async_execute_control_action(coordinator, body)
        if ok:
            return self.json({"success": True})
        return self.json({"error": error}, status_code=status_code)


class EcoalIndexView(HomeAssistantView):
    """Serve index.html with strict anti-cache headers and dynamic asset versioning."""

    url = "/ecoal_ui/index.html"
    extra_urls = ["/ecoal_ui", "/ecoal_ui/"]
    name = "ecoal_ui:index"
    requires_auth = False
    cors_allowed = True

    async def get(self, request: web.Request) -> web.Response:
        return await self._serve(request)

    async def head(self, request: web.Request) -> web.Response:
        return await self._serve(request)

    async def _serve(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        index_path = Path(__file__).parent / "www" / "index.html"
        try:
            content = await hass.async_add_executor_job(index_path.read_text, "utf-8")
        except OSError:
            return web.Response(status=404, text="index.html not found")

        ts = int(time.time())
        content = re.sub(r'bundle\.js(\?v=[^"\'\s>]+)?', f'bundle.js?v={ts}', content)
        content = re.sub(r'bundle\.css(\?v=[^"\'\s>]+)?', f'bundle.css?v={ts}', content)

        return web.Response(
            text=content,
            content_type="text/html",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "ecoal/status",
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_ecoal_status(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return cached furnace status over the authenticated WebSocket connection."""
    coordinator = _get_coordinator(hass, msg.get("entry_id"))
    if coordinator is None or coordinator.data is None:
        connection.send_error(msg["id"], "not_available", "eCoal status not available")
        return
    connection.send_result(msg["id"], coordinator.data)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "ecoal/com",
        vol.Required("com"): str,
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.async_response
async def ws_ecoal_com(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Proxy a raw eCoal hex frame over the authenticated WebSocket connection."""
    coordinator = _get_coordinator(hass, msg.get("entry_id"))
    if coordinator is None or coordinator.client is None:
        connection.send_error(msg["id"], "not_available", "eCoal coordinator not available")
        return

    response_text = await coordinator.client.send_raw_command(msg["com"])
    if response_text is None:
        connection.send_error(
            msg["id"], "communication_failed", "Failed to communicate with furnace"
        )
        return
    connection.send_result(msg["id"], {"response": response_text})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "ecoal/control",
        vol.Required("action"): str,
        vol.Optional("entry_id"): str,
        vol.Optional("value"): vol.Any(int, float, bool, str, None),
        vol.Optional("temp"): vol.Any(int, float, str),
        vol.Optional("kg"): vol.Any(int, float, str),
        vol.Optional("lowered"): bool,
        vol.Optional("hours"): int,
        vol.Optional("schedule_id"): int,
        vol.Optional("duration"): int,
        vol.Optional("target_dhw"): int,
        vol.Optional("target_co"): int,
        vol.Optional("last_cleaned_at"): vol.Any(str, None),
        vol.Optional("coal_burned_kg"): vol.Any(int, float, str, None),
        vol.Optional("last_run"): vol.Any(str, None),
        vol.Optional("date"): vol.Any(str, None),
    }
)
@websocket_api.async_response
async def ws_ecoal_control(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Execute a high-level furnace control action over WebSocket."""
    coordinator = _get_coordinator(hass, msg.get("entry_id"))
    if coordinator is None:
        connection.send_error(msg["id"], "not_available", "eCoal coordinator not available")
        return

    ok, error, status_code = await _async_execute_control_action(coordinator, msg)
    if not ok:
        code = "invalid_format" if status_code == 400 else "command_failed"
        connection.send_error(msg["id"], code, error or "Furnace rejected command")
        return
    connection.send_result(msg["id"], {"success": True})


async def async_setup_views(hass: HomeAssistant) -> None:
    """Register HTTP views, WebSocket API commands, and custom sidebar panel for eCoal UI."""
    if hass.data.get(VIEWS_REGISTERED):
        return
    hass.data[VIEWS_REGISTERED] = True

    www_dir = str(Path(__file__).parent / "www")
    if hasattr(hass, "http") and hass.http is not None:
        try:
            await hass.http.async_register_static_paths([
                StaticPathConfig("/ecoal_ui", www_dir, cache_headers=False)
            ])
        except Exception as err:
            _LOGGER.debug("Could not register static path /ecoal_ui: %s", err)

        try:
            hass.http.register_view(EcoalIndexView)
            hass.http.register_view(EcoalComProxyView)
            hass.http.register_view(EcoalStatusView)
            hass.http.register_view(EcoalControlView)
        except Exception as err:
            _LOGGER.debug("Could not register HTTP views: %s", err)

    try:
        websocket_api.async_register_command(hass, ws_ecoal_status)
        websocket_api.async_register_command(hass, ws_ecoal_com)
        websocket_api.async_register_command(hass, ws_ecoal_control)
    except Exception as err:
        _LOGGER.debug("Could not register WebSocket commands: %s", err)

    # Register HA Custom Sidebar Panel communicating over authenticated websocket_api
    ts = int(time.time())
    if hasattr(frontend, "async_register_built_in_panel") and "frontend" in hass.config.components:
        try:
            frontend.async_register_built_in_panel(
                hass,
                component_name="custom",
                sidebar_title="Kocioł eCoal",
                sidebar_icon="mdi:fire",
                frontend_url_path="ecoal_panel",
                config={
                    "_panel_custom": {
                        "name": "ecoal-panel",
                        "module_url": f"/ecoal_ui/bundle.js?v={ts}",
                    }
                },
                require_admin=False,
                update=True,
            )
        except Exception as err:
            _LOGGER.debug("Could not register sidebar panel: %s", err)


async def async_unload_views(hass: HomeAssistant) -> None:
    """Unregister HA sidebar panel if no entries remain."""
    hass.data.pop(VIEWS_REGISTERED, None)
    if hasattr(frontend, "async_remove_panel") and "frontend" in hass.config.components:
        try:
            frontend.async_remove_panel(hass, "ecoal_panel")
        except Exception as err:
            _LOGGER.debug("Could not remove sidebar panel: %s", err)
