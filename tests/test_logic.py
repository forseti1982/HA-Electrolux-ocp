"""Tests der reinen Logik (ohne laufenden Home Assistant)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.electrolux_ocp import _async_update_listener
from custom_components.electrolux_ocp import config_flow
from custom_components.electrolux_ocp.binary_sensor import (
    ElectroluxAnyAlertSensor,
    ElectroluxAlertSensor,
    ElectroluxStateSensor,
)
from custom_components.electrolux_ocp.const import (
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    PAUSED_APPLIANCE_STATES,
    RUNNING_APPLIANCE_STATES,
)
from custom_components.electrolux_ocp.coordinator import _sicherer_takt
from custom_components.electrolux_ocp.entity import (
    alert_codes,
    build_command,
    enum_state,
    get_nested,
)
from custom_components.electrolux_ocp.sensor import ElectroluxAlertSummarySensor
from custom_components.electrolux_ocp.util import scrub_secrets


def _appliance(reported):
    return SimpleNamespace(
        state_data={"properties": {"reported": reported}, "connectionState": "Connected"}
    )


def _coord(appliance):
    c = MagicMock()
    c.data = {"A1": appliance}
    c.last_update_success = True
    return c


# --- util ---------------------------------------------------------------
def test_scrub_removes_jwt_bearer_and_long_keys():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJl"
    text = f"fail Bearer {jwt} key=" + "A" * 40
    out = scrub_secrets(text)
    assert jwt not in out and "A" * 40 not in out


# --- entity helpers -------------------------------------------------------
def test_build_command_nests_slash_keys():
    assert build_command("userSelections/extraSilentOption", True) == {
        "userSelections": {"extraSilentOption": True}
    }
    assert build_command("executeCommand", "PAUSE") == {"executeCommand": "PAUSE"}


def test_get_nested():
    data = {"a": {"b": 1}}
    assert get_nested(data, "a/b") == 1
    assert get_nested(data, "a/x") is None


def test_enum_state_never_reserved():
    assert enum_state("UNAVAILABLE") == "device_unavailable"
    assert enum_state("READY_TO_START") == "ready_to_start"
    assert enum_state(5) == 5


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, set()),
        ("x", set()),
        (["DISH_ALARM_SALT_MISSING"], {"DISH_ALARM_SALT_MISSING"}),
        ([{"code": "A"}, {"alert": "B"}, {"name": "C"}, {"foo": 1}, 7], {"A", "B", "C"}),
    ],
)
def test_alert_codes(raw, expected):
    assert alert_codes(_appliance({"alerts": raw})) == expected


# --- eindeutige Status ---------------------------------------------------
def test_alert_sensors_are_unambiguous():
    app = _appliance({"alerts": ["DISH_ALARM_SALT_MISSING"]})
    c = _coord(app)
    salt = ElectroluxAlertSensor(c, "A1", "salt_missing", "alert_salt_missing", "DISH_ALARM_SALT_MISSING")
    rinse = ElectroluxAlertSensor(c, "A1", "rinse_aid_low", "alert_rinse_aid_low", "DISH_ALARM_RINSE_AID_LOW")
    anyalert = ElectroluxAnyAlertSensor(c, "A1")
    summary = ElectroluxAlertSummarySensor(c, "A1")
    assert salt.is_on is True and rinse.is_on is False
    assert anyalert.is_on is True
    assert summary.native_value == 1
    assert summary.extra_state_attributes["codes"] == ["DISH_ALARM_SALT_MISSING"]


def test_no_alert_is_zero_not_unknown():
    c = _coord(_appliance({"alerts": []}))
    assert ElectroluxAnyAlertSensor(c, "A1").is_on is False
    assert ElectroluxAlertSummarySensor(c, "A1").native_value == 0


@pytest.mark.parametrize(
    "state,run,pause",
    [("RUNNING", True, False), ("PAUSED", False, True), ("IDLE", False, False), (None, None, None)],
)
def test_program_state_sensors(state, run, pause):
    rep = {} if state is None else {"applianceState": state}
    c = _coord(_appliance(rep))
    r = ElectroluxStateSensor(c, "A1", "program_running", "state_running", RUNNING_APPLIANCE_STATES)
    p = ElectroluxStateSensor(c, "A1", "program_paused", "state_paused", PAUSED_APPLIANCE_STATES)
    assert r.is_on is run and p.is_on is pause


# --- Takt-Grenzen --------------------------------------------------------
@pytest.mark.parametrize(
    "wert,erwartet",
    [(0, MIN_SCAN_INTERVAL), (-5, MIN_SCAN_INTERVAL), ("x", 120), (None, 120),
     (99999, MAX_SCAN_INTERVAL), (300, 300), ("300", 300)],
)
def test_sicherer_takt(wert, erwartet):
    assert _sicherer_takt(wert) == erwartet


# --- Update-Listener: kein Neuladen bei Token-Rotation -------------------
def test_listener_reloads_only_on_option_change():
    reload_calls = []

    async def _reload(entry_id):
        reload_calls.append(entry_id)

    hass = SimpleNamespace(config_entries=SimpleNamespace(async_reload=_reload))
    entry = SimpleNamespace(
        entry_id="E1",
        options={"scan_interval": 120},
        runtime_data=SimpleNamespace(options_snapshot={"scan_interval": 120}),
    )
    asyncio.run(_async_update_listener(hass, entry))
    assert reload_calls == []  # Token-Rotation (nur data) -> kein Reload
    entry.options = {"scan_interval": 300}
    asyncio.run(_async_update_listener(hass, entry))
    assert reload_calls == ["E1"]


# --- Config-Flow: rotierte Tokens bleiben erhalten -------------------------
def test_validation_returns_rotated_tokens(monkeypatch):
    class FakeAppliance:
        id = "SERIAL1"

    class FakeAPI:
        def __init__(self, session, tm):
            self.tm = tm

        async def async_get_appliances(self):
            # wie die echte Bibliothek: Refresh rotiert beide Tokens
            self.tm.update("NEW_ACCESS", "NEW_REFRESH")
            return [FakeAppliance()]

    monkeypatch.setattr(config_flow, "ElectroluxHubAPI", FakeAPI)
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
    fp, access, refresh = asyncio.run(
        config_flow._validate_credentials(None, "KEY", "OLD_ACCESS", "OLD_REFRESH")
    )
    assert (fp, access, refresh) == ("SERIAL1", "NEW_ACCESS", "NEW_REFRESH")


def test_validation_times_out(monkeypatch):
    class SlowAPI:
        def __init__(self, session, tm):
            pass

        async def async_get_appliances(self):
            await asyncio.sleep(5)

    monkeypatch.setattr(config_flow, "ElectroluxHubAPI", SlowAPI)
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(config_flow, "VALIDATION_TIMEOUT", 0.05)
    with pytest.raises(TimeoutError):
        asyncio.run(config_flow._validate_credentials(None, "K", "A", "R"))


# --- Serielle API-Zugriffe ------------------------------------------------
def test_send_command_is_serialized_and_times_out():
    from custom_components.electrolux_ocp import coordinator as co

    coord = object.__new__(co.ElectroluxDataUpdateCoordinator)
    coord._api_lock = asyncio.Lock()
    events: list[str] = []

    class Slow:
        def __init__(self, name):
            self.name = name

        async def send_command(self, command):
            events.append(f"start {self.name}")
            await asyncio.sleep(0.05)
            events.append(f"end {self.name}")

    async def run():
        await asyncio.gather(
            coord.async_send_command(Slow("a"), {}),
            coord.async_send_command(Slow("b"), {}),
        )

    asyncio.run(run())
    # nie verschränkt: erst a komplett, dann b
    assert events == ["start a", "end a", "start b", "end b"]


def test_send_command_timeout(monkeypatch):
    from custom_components.electrolux_ocp import coordinator as co

    monkeypatch.setattr(co, "API_TIMEOUT", 0.05)
    coord = object.__new__(co.ElectroluxDataUpdateCoordinator)
    coord._api_lock = asyncio.Lock()

    class Hang:
        async def send_command(self, command):
            await asyncio.sleep(5)

    with pytest.raises(TimeoutError):
        asyncio.run(coord.async_send_command(Hang(), {}))


# --- Frontend-Registrierung ------------------------------------------------
def test_frontend_registers_in_order_and_skips_missing_optional(monkeypatch, tmp_path):
    from custom_components.electrolux_ocp import frontend

    (tmp_path / "electrolux-ocp-card.js").write_text("//")
    (tmp_path / "electrolux-ocp-guides.js").write_text("//")  # coffee fehlt
    monkeypatch.setattr(frontend, "_FRONTEND_DIR", tmp_path)

    registered: list[str] = []
    js_urls: list[str] = []

    async def reg(configs):
        registered.extend(c.url_path for c in configs)

    async def exe(fn, *a):
        return fn(*a)

    hass = SimpleNamespace(
        data={},
        http=SimpleNamespace(async_register_static_paths=reg),
        async_add_executor_job=exe,
    )
    import homeassistant.components.frontend as fe

    monkeypatch.setattr(fe, "add_extra_js_url", lambda h, url: js_urls.append(url))
    asyncio.run(frontend.async_register_card(hass))
    assert registered == [
        "/electrolux_ocp/electrolux-ocp-guides.js",
        "/electrolux_ocp/electrolux-ocp-card.js",
    ]
    assert len(js_urls) == 2 and all("?v=" in u for u in js_urls)
    # zweiter Aufruf: idempotent
    asyncio.run(frontend.async_register_card(hass))
    assert len(registered) == 2


def test_frontend_without_main_card_registers_nothing(monkeypatch, tmp_path):
    from custom_components.electrolux_ocp import frontend

    monkeypatch.setattr(frontend, "_FRONTEND_DIR", tmp_path)

    async def exe(fn, *a):
        return fn(*a)

    hass = SimpleNamespace(data={}, http=None, async_add_executor_job=exe)
    asyncio.run(frontend.async_register_card(hass))
    assert hass.data == {}


# --- Diagnose schwärzt Secrets ----------------------------------------------
def test_diagnostics_redacts_secrets_and_ids():
    from homeassistant.components.diagnostics import async_redact_data

    from custom_components.electrolux_ocp.diagnostics import TO_REDACT

    data = {
        "entry_data": {"api_key": "K", "access_token": "A", "refresh_token": "R"},
        "appliances": {"appliance_0": {"info": {
            "serialNumber": "S1", "applianceName": "Küche", "ssid": "Heimnetz",
            "model": "GA60GLV"}}},
    }
    out = async_redact_data(data, TO_REDACT)
    flat = str(out)
    for secret in ("'K'", "'A'", "'R'", "S1", "Küche", "Heimnetz"):
        assert secret not in flat, secret
    assert "GA60GLV" in flat  # Modell bleibt für die Fehlersuche


# --- Token-Manager ignoriert leere Tokens ---------------------------------------
def test_token_manager_ignores_empty_tokens():
    from custom_components.electrolux_ocp.token_manager import ConfigEntryTokenManager

    tm = object.__new__(ConfigEntryTokenManager)
    tm._api_key, tm._access_token, tm._refresh_token, tm._ts = "K", "A", "R", 1.0
    tm.update("", "NEU")  # leerer Access-Token -> ignorieren
    tm.update("NEU", "")  # leerer Refresh-Token -> ignorieren
    assert (tm._access_token, tm._refresh_token, tm._ts) == ("A", "R", 1.0)
