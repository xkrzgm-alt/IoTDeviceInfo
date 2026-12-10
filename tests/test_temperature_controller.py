from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import device_info
from backend.main import app
from backend.routers import query
from temperature_client import DashTemperatureClient, get_device_temperature


REPORT_TIME = "2026-01-01T10:01:00+00:00"


def test_query_exposes_typed_controller_details_from_one_iot_snapshot(monkeypatch):
    monkeypatch.setenv("BACKEND_SERVICE_TOKEN", "fixture-token")
    monkeypatch.setattr(query, "IOT_RUN_TELEMETRY_ENABLED", True)
    monkeypatch.setattr(query, "_resolve_ids", lambda device, _: (device, None, {}))
    monkeypatch.setattr(query, "_fetch_pos", lambda _: None)
    monkeypatch.setattr(device_info.DeviceInfoFetcher, "get_auth_token", lambda _: "fixture-token")
    list_request = Mock(return_value=Mock(json=lambda: {"code": "200", "data": {"list": [
        {"id": 42, "code": "DEMO"},
    ]}}))
    run_request = Mock(return_value=Mock(json=lambda: {"code": "200", "data": {
        "temperature": "-11.0°F", "targetTemperature": "0°F", "temperatureReportTime": REPORT_TIME,
        "isWarmup": 0, "temperatureCommunicationStatus": 1, "temperatureCommunicationStatusName": "正常",
        "compressorState": 0, "fanState": 1, "defrostRelayState": 0, "powerState": 1,
        "cabinetProbeFault": 0, "defrostProbeFault": 1, "lowTemperatureAlarm": 1,
        "highTemperatureAlarm": 0, "environmentProbeAlarm": 1,
    }}))
    monkeypatch.setattr(device_info.requests, "post", list_request)
    monkeypatch.setattr(device_info.requests, "get", run_request)
    dash = Mock(side_effect=AssertionError("IoT readings should not trigger Dash"))
    monkeypatch.setattr(DashTemperatureClient, "get_temperature", dash)

    with TestClient(app) as client:
        response = client.post("/api/query", json={"device_id": "DEMO"}, headers={"X-Service-Token": "fixture-token"})
    assert response.status_code == 200
    result = response.json()["temperature_info"]
    assert result["source"] == "iot"
    assert result["current_temperature"] == {
        "fahrenheit": "-11.0", "targetFahrenheit": "0", "updatedAt": REPORT_TIME,
    }
    assert result["controller_status"] == {
        "reported_at": REPORT_TIME, "preheat_cooldown": "inactive", "communication": "normal",
        "compressor": "off", "fan": "on", "defrost_relay": "off", "power": "on",
        "cabinet_probe_fault": "normal", "defrost_probe_fault": "fault",
        "cabinet_low_temperature_alarm": "alarm", "cabinet_high_temperature_alarm": "normal",
        "ambient_temperature_humidity_probe_alarm": "alarm",
    }
    list_request.assert_called_once()
    run_request.assert_called_once()
    dash.assert_not_called()


def test_controller_status_does_not_infer_unknown_states_or_read_other_locations():
    info = {
        "temperatureCommunicationStatus": 1, "temperatureCommunicationStatusName": "-",
        "temperatureReportTime": "-", "isWarmup": True, "compressorState": "0",
        "fanState": 1.0, "defrostRelayState": 2, "powerState": None,
        "cabinetProbeFault": {}, "extendReportTime": REPORT_TIME, "other": {"fanState": 1},
    }
    assert device_info.iot_temperature_controller_status(info) is None
    info.update(isWarmup=1, temperatureCommunicationStatusName=" 异常 ")
    assert device_info.iot_temperature_controller_status(info) == {"preheat_cooldown": "active", "communication": "abnormal"}


@pytest.mark.parametrize("dash_available", (True, False))
def test_partial_controller_report_is_independent_of_dash_reading(monkeypatch, dash_available):
    dash_sample = {"range_hours": 24, "current_temperature": {"celsius": 4, "updatedAt": "2026-01-01T10:02:00Z"},
                   "records": [{"celsius": 4}]}
    dash = Mock(return_value=dash_sample if dash_available else None)
    monkeypatch.setattr(DashTemperatureClient, "get_temperature", dash)
    result = get_device_temperature("DEMO", {"fanState": 0, "temperatureReportTime": REPORT_TIME})
    dash.assert_called_once_with("DEMO")
    assert result["controller_status"] == {"fan": "off", "reported_at": REPORT_TIME}
    if dash_available:
        assert result == {**dash_sample, "source": "dash", "controller_status": result["controller_status"]}
        assert "controller_status" not in dash_sample
    else:
        assert result["source"] == "iot"
        assert "current_temperature" not in result


def test_schema_diagnostic_contains_only_reviewed_paths_and_type_flags():
    result = device_info.run_detail_schema({
        "fanState": 0, "temperatureCommunicationStatusName": "private-label", "private-key": "private-value",
    })
    assert result["data.fanState"] == {"present": True, "empty": False, "type": "int"}
    assert result["data.temperatureCommunicationStatusName"]["present"]
    assert not result["data.compressorState"]["present"]
    assert "private-" not in str(result)
