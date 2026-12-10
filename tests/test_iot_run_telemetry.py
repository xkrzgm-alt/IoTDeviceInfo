import json
from unittest.mock import Mock

import pytest

import device_info
import main
from backend.routers import query
from backend.models.schemas import QueryRequest
from jc_module_client import JCModuleClient
from temperature_client import DashTemperatureClient, get_device_temperature


CABINET = "DEMO-DEMO-01"
ROUTER = "JC-DEMO-01"
RUN = {
    "machineCode": CABINET,
    "machineId": 42,
    "imei": "000000000000001",
    "iccid": "00000000000000000001",
    "networkTypeName": "LTE",
    "extendReportTime": "2026-01-01 10:00:00",
    "temperature": 0,
    "targetTemperature": "-2.5 °C",
    "temperatureReportTime": "2026-01-01 10:01:00",
    "networkInfo": {
        "currentOperatorInfo": {"parsed": {"name": "Example Carrier", "bandMode": "LTE B2"}},
        "signal": {"dbm": 0},
    },
}


def reply(data, code="200"):
    return Mock(json=Mock(return_value={"code": code, "data": data}))


@pytest.fixture
def mock_iot(monkeypatch):
    monkeypatch.setattr(device_info.DeviceInfoFetcher, "get_auth_token", lambda self: "fake-token")
    lookup = Mock(return_value=reply({"list": [{"id": 41, "code": "OTHER"}, {"id": 42, "code": CABINET}]}))
    detail = Mock(return_value=reply(RUN, code=200))
    monkeypatch.setattr(device_info.requests, "post", lookup)
    monkeypatch.setattr(device_info.requests, "get", detail)
    return lookup, detail


def test_exact_cabinet_match_and_conflicting_run_identity(mock_iot):
    lookup, detail = mock_iot
    fetcher = device_info.DeviceInfoFetcher()
    display, raw = fetcher.get_device_snapshot(CABINET)
    assert display["Basic Info"]["Device Code"] == CABINET
    assert raw == RUN
    assert detail.call_args.args[0].endswith("/iot/machine/run/42")
    detail.return_value = reply({**RUN, "machineId": 41})
    display, raw = fetcher.get_device_snapshot(CABINET)
    assert display["Basic Info"] and not display["Operating Info"]
    assert not raw

    lookup.return_value = reply({"list": [{"id": 42, "code": CABINET}, {"id": 43, "code": CABINET}]})
    detail.reset_mock()
    assert not fetcher.get_device_snapshot(CABINET)[1]
    detail.assert_not_called()


@pytest.mark.parametrize("wire_json", [False, True])
def test_board_report_is_primary_and_does_not_rename_generic_dbm(monkeypatch, wire_json):
    client = JCModuleClient()
    fallback = Mock(side_effect=AssertionError("unexpected legacy modem lookup"))
    monkeypatch.setattr(client, "_query_network_status", fallback)
    network = {
        **RUN["networkInfo"],
        "currentOperatorInfo": {
            "raw": "[name]：Example Attached | [bandMode]: - | [unused]: ignored",
            "parsed": {"operator": "Example Parsed", "bandMode": "LTE B2"},
        },
    }
    modem, signal = client.get_4g_module_info(
        ROUTER, CABINET, {**RUN, "networkInfo": json.dumps(network) if wire_json else network},
    )
    assert modem["ICCID"] == RUN["iccid"]
    assert modem["SIM Carrier"] == "Example Attached"
    assert modem["Online Status"] == "[Unknown]"
    assert signal == {"Latest Signal Time": RUN["extendReportTime"], "4G Band": "LTE B2", "Signal Strength (dBm)": "0"}
    fallback.assert_not_called()


def test_verified_wire_layout_uses_raw_operator_and_explicit_fahrenheit():
    run = {
        "networkInfo": json.dumps({
            "currentOperatorInfo": {"raw": "[name]: Example Carrier | [bandMode]: LTE B2"},
            "signal": {"dbm": -90},
        }),
        "temperature": "38.5°F",
        "targetTemperature": "36 ℉",
    }
    modem, signal = JCModuleClient().get_4g_module_info(ROUTER, CABINET, run)
    assert modem["SIM Carrier"] == "Example Carrier"
    assert signal["4G Band"] == "LTE B2"
    assert signal["Signal Strength (dBm)"] == "-90"
    assert device_info.iot_temperature(run)["current_temperature"] == {
        "fahrenheit": "38.5", "targetFahrenheit": "36",
    }


def test_each_source_falls_back_independently(monkeypatch):
    client = JCModuleClient()
    modem_fallback = Mock(return_value={"networkDbm": -100, "simOperatorName": "Legacy"})
    temp_fallback = Mock(return_value={"range_hours": 24, "current_temperature": {"celsius": -3}})
    monkeypatch.setattr(client, "_query_network_status", modem_fallback)
    monkeypatch.setattr(DashTemperatureClient, "get_temperature", temp_fallback)
    thermal_only = {"networkInfo": "{", "temperature": -4, "targetTemperature": 0}
    router, signal = client.get_4g_module_info(ROUTER, CABINET, thermal_only)
    assert router["SIM Carrier"] == "Legacy"
    assert signal["RSRP (dBm)"] == -100
    assert get_device_temperature(CABINET, thermal_only)["current_temperature"] == {
        "temperature": -4, "targetTemperature": 0,
    }
    temp_fallback.assert_not_called()
    assert get_device_temperature(CABINET, {"temperature": True, "targetTemperature": "-"})["source"] == "dash"
    temp_fallback.assert_called_once_with(CABINET)


def test_schema_diagnostic_is_bounded_and_values_free():
    diagnostic = device_info.run_detail_schema({**RUN, "private-dynamic-key": "private-value"})
    text = json.dumps(diagnostic)
    assert diagnostic["data.temperature"] == {"present": True, "empty": False, "type": "int"}
    assert diagnostic["data.networkInfo.signal.dbm"]["present"]
    assert not any(value in text for value in (CABINET, RUN["iccid"], "Example Carrier", "private-"))


def test_fastapi_serializes_a_shared_snapshot(mock_iot, monkeypatch):
    lookup, detail = mock_iot
    monkeypatch.setattr(query, "IOT_RUN_TELEMETRY_ENABLED", True)
    monkeypatch.setattr(query, "_resolve_ids", lambda *_: (CABINET, ROUTER, {"machineId": CABINET, "code": ROUTER}))
    sim = Mock(return_value=None)
    monkeypatch.setattr(query, "_fetch_sim", sim)
    monkeypatch.setattr(query, "_fetch_pos", lambda *_: None)
    result = query.handle_query(QueryRequest(device_id=CABINET)).model_dump()
    assert result["signal_info"]["band"] == "LTE B2"
    assert result["signal_info"]["signal_dbm"] == "0"
    assert result["signal_info"]["rsrp"] == "Not reported"
    assert result["router_info"]["sim_carrier"] == "Example Carrier"
    assert result["temperature_info"]["current_temperature"] == {
        "temperature": 0, "targetCelsius": "-2.5", "updatedAt": RUN["temperatureReportTime"],
    }
    assert result["temperature_info"]["records"] == []
    assert sim.call_args.args[0]["ICCID"] == RUN["iccid"]
    lookup.assert_called_once()
    detail.assert_called_once()


def test_feature_disabled_keeps_existing_backend_source(mock_iot, monkeypatch):
    lookup, detail = mock_iot
    monkeypatch.setattr(query, "IOT_RUN_TELEMETRY_ENABLED", False)
    monkeypatch.setattr(query, "_resolve_ids", lambda *_: (CABINET, None, {}))
    monkeypatch.setattr(query, "_fetch_pos", lambda *_: None)
    monkeypatch.setattr(DashTemperatureClient, "get_temperature", lambda *_: {"range_hours": 24})
    result = query.handle_query(QueryRequest(device_id=CABINET))
    assert result.temperature_info.source == "dash"
    lookup.assert_not_called()
    detail.assert_not_called()


def test_fastapi_does_not_attach_board_to_conflicting_router(mock_iot, monkeypatch):
    monkeypatch.setattr(query, "IOT_RUN_TELEMETRY_ENABLED", True)
    monkeypatch.setattr(query, "_resolve_ids", lambda *_: (CABINET, ROUTER, {"machineId": "OTHER", "code": ROUTER}))
    sim = Mock(return_value=None)
    monkeypatch.setattr(query, "_fetch_sim", sim)
    monkeypatch.setattr(query, "_fetch_pos", lambda *_: None)
    result = query.handle_query(QueryRequest(device_id=CABINET, router_sn=ROUTER))
    assert result.signal_info is None
    assert result.router_info.iccid == "Not Found"
    assert sim.call_args.args[0]["ICCID"] == "Not Found"
    assert result.temperature_info.source == "iot"


@pytest.mark.parametrize("sn, client_name", [("RF-DEMO", "InHandApiClient"), ("HD-DEMO", "HongdianApiClient")])
def test_external_router_uses_its_provider(monkeypatch, sn, client_name):
    client = Mock()
    client.get_router_by_sn.return_value = ({"Router SN": sn}, {}) if sn.startswith("HD") else {"Router SN": sn}
    monkeypatch.setattr(query, client_name, lambda: client)
    modem, _, platform = query._fetch_router(sn, CABINET, RUN)
    assert modem["Router SN"] == sn
    assert platform in ("inhand", "hongdian")
    client.get_router_by_sn.assert_called_once_with(sn)


def test_desktop_renders_iot_temperature_and_generic_signal(mock_iot, monkeypatch):
    monkeypatch.setattr(main.config, "IOT_RUN_TELEMETRY_ENABLED", True)
    monkeypatch.setattr(main, "_fetch_router_record", lambda *_: {"machineId": CABINET, "code": ROUTER})
    monkeypatch.setattr(main, "_fetch_pos_info", lambda *_: {})
    monkeypatch.setattr(main, "_fetch_sim_info", lambda *_: {})
    data = main.collect_device_data(CABINET, "")
    assert "_run_detail" not in data
    output = main.format_results(data)
    assert "Current: 0 (unit not reported)" in output
    assert "Target: -2.5 °C" in output
    assert "Signal Strength (dBm): 0" in output
    mock_iot[1].assert_called_once()
