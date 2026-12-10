import json
import logging
import math
import re
from typing import Optional, Dict, Any

import requests

from config import DEVICE_INFO_LOGIN_URL, DEVICE_INFO_USER, DEVICE_INFO_PWD

# Chinese → English translation map for API-returned status/type values
CN_TO_EN = {
    # Status / state
    "在线": "Online",
    "离线": "Offline",
    "正常": "Normal",
    "异常": "Abnormal",
    "已连接": "Connected",
    "未连接": "Disconnected",
    "连接": "Connected",
    "断开": "Disconnected",
    "未知": "Unknown",
    "从未连接": "Never Connected",
    "已投放": "Deployed",
    "未投放": "Not Deployed",
    # Run / operating status
    "运行中": "Running",
    "已停止": "Stopped",
    "停止": "Stopped",
    "运行": "Running",
    # Network status
    "网络正常": "Network Normal",
    "网络异常": "Network Abnormal",
    "网络已连接": "Network Connected",
    "网络未连接": "Network Disconnected",
    # Power status
    "供电正常": "Power Normal",
    "供电异常": "Power Abnormal",
    # Memory status
    "内存正常": "Memory Normal",
    "内存异常": "Memory Abnormal",
    # Device / cabinet types
    "智能柜": "Smart Cabinet",
    "售货机": "Vending Machine",
    "智能售卖柜": "Smart Vending Cabinet",
    "格子柜": "Locker Cabinet",
}


def translate_status(value: Any) -> str:
    """Translate Chinese status/type values to English. Returns the original value
    unchanged if no translation is found."""
    if isinstance(value, str) and value in CN_TO_EN:
        return CN_TO_EN[value]
    return str(value) if value is not None else "-"


def _channel_value(status_map: Any, channel: str) -> Any:
    """Read a channel value from the several naming styles used by the portal."""
    if not isinstance(status_map, dict):
        return None
    aliases = {
        "Left": ("Left", "left", "L", "R1", "r1", 1, "1"),
        "Right": ("Right", "right", "R", "R2", "r2", 2, "2"),
    }
    for key in aliases[channel]:
        if key in status_map:
            return status_map[key]
    return None


def _channel_report(info: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    """Return only channels present in the run payload, without inventing faults."""
    result: Dict[str, Dict[str, str]] = {}
    source_names = {
        "Power": "powerStatus",
        "Door": "doorStatus",
        "Lock": "lockStatus",
        "Camera": "cameraStatus",
    }
    for channel in ("Left", "Right"):
        values: Dict[str, str] = {}
        for label, source in source_names.items():
            raw_map = info.get(source)
            # powerStatusName is normally a scalar; powerStatus is the optional
            # per-channel form used by dual cabinets.
            value = _channel_value(raw_map, channel)
            if value is not None:
                values[f"{label} Status"] = translate_status(
                    "Normal" if value == 1 else "Abnormal" if value == 0 else value
                )
        if values:
            result[channel] = values
    return result


def decode_network_info(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def run_identity_matches(info: dict, device_code: str, internal_id: int | str) -> bool:
    return (all(info.get(key) in (None, "", device_code) for key in ("machineCode", "code"))
            and (info.get("machineId") in (None, "")
                 or str(info["machineId"]) in (str(internal_id), device_code)))


def iot_control_board_info(info: dict) -> dict[str, str]:
    """Read only fields used by the portal's 主控上报信息 section."""
    result = {}
    model = info.get("mainBoardModel")
    if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._/()+-]{0,79}", model.strip()):
        result["controller_model"] = model.strip()
    mode = decode_network_info(info.get("networkInfo")).get("mode")
    if isinstance(mode, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", mode.strip()):
        result["network_mode"] = mode.strip().lower()

    # Portal setType: 1 = success, 2 = danger; 0 is not a fault.
    value = info.get("captureCameraStatus")
    enum = {"1": "normal", "2": "abnormal"}.get(str(value)) if type(value) in (str, int) else None
    label = info.get("captureCameraStatusName")
    if isinstance(label, str) and label.strip() not in ("", "-"):
        named = {"正常": "normal", "异常": "abnormal", "故障": "abnormal", "normal": "normal",
                 "abnormal": "abnormal", "fault": "abnormal"}.get(label.strip().casefold())
        camera = named if value in (None, "") or enum == named else None
    else:
        camera = enum if label is None or isinstance(label, str) else None
    if camera is not None:
        result["snapshot_camera_485_status"] = camera
    return result


# The portal interprets these integer flags strictly: 0 and 1 are valid states.
_TEMPERATURE_CONTROLLER_FLAGS = (
    ("isWarmup", "preheat_cooldown", "inactive", "active"),
    ("compressorState", "compressor", "off", "on"),
    ("fanState", "fan", "off", "on"),
    ("defrostRelayState", "defrost_relay", "off", "on"),
    ("powerState", "power", "off", "on"),
    ("cabinetProbeFault", "cabinet_probe_fault", "normal", "fault"),
    ("defrostProbeFault", "defrost_probe_fault", "normal", "fault"),
    ("lowTemperatureAlarm", "cabinet_low_temperature_alarm", "normal", "alarm"),
    ("highTemperatureAlarm", "cabinet_high_temperature_alarm", "normal", "alarm"),
    ("environmentProbeAlarm", "ambient_temperature_humidity_probe_alarm", "normal", "alarm"),
)


def run_detail_schema(info: dict) -> dict[str, dict]:
    """Bounded, values-free diagnostic for an authorized, identity-checked snapshot."""
    diagnostic = {}

    def inspect(parent: dict, prefix: str, keys: tuple[str, ...]) -> None:
        for key in keys:
            value = parent.get(key)
            diagnostic[prefix + key] = {
                "present": key in parent,
                "empty": value is None or (isinstance(value, str) and value.strip() in ("", "-"))
                or (isinstance(value, (list, dict)) and not value),
                "type": type(value).__name__ if key in parent else None,
            }

    inspect(info, "data.", ("machineCode", "machineId", "code", "imei", "iccid", "networkTypeName",
                            "extendReportTime", "networkInfo", "mainBoardModel", "captureCameraStatus",
                            "captureCameraStatusName", "temperature", "targetTemperature",
                            "temperatureReportTime", "temperatureCommunicationStatus",
                            "temperatureCommunicationStatusName",
                            *(key for key, *_ in _TEMPERATURE_CONTROLLER_FLAGS)))
    network = decode_network_info(info.get("networkInfo"))
    inspect(network, "data.networkInfo.", ("mode", "signal", "currentOperatorInfo"))
    signal = network.get("signal")
    operator = network.get("currentOperatorInfo")
    inspect(signal if isinstance(signal, dict) else {}, "data.networkInfo.signal.",
            ("dbm", "rsrp", "rsrq", "rssi", "rssnr"))
    operator = operator if isinstance(operator, dict) else {}
    inspect(operator, "data.networkInfo.currentOperatorInfo.", ("networkClass", "raw", "parsed"))
    parsed = operator.get("parsed")
    inspect(parsed if isinstance(parsed, dict) else {}, "data.networkInfo.currentOperatorInfo.parsed.",
            ("name", "operator", "band", "bandMode"))
    return diagnostic


def _temperature_report_time(info: dict) -> str | None:
    value = info.get("temperatureReportTime")
    if isinstance(value, str) and value.strip() not in ("", "-"):
        return value.strip()
    return None


def iot_temperature_controller_status(info: dict) -> dict[str, str] | None:
    """Normalize verified controller fields from the same checked IoT snapshot."""
    states = {}
    for provider_key, api_key, zero, one in _TEMPERATURE_CONTROLLER_FLAGS:
        value = info.get(provider_key)
        if type(value) is int and value in (0, 1):
            states[api_key] = (zero, one)[value]

    # The portal displays the name. The numeric communication enum has not
    # been verified for all states, so do not infer a state from it alone.
    label = info.get("temperatureCommunicationStatusName")
    if isinstance(label, str):
        status = {"正常": "normal", "异常": "abnormal", "normal": "normal", "abnormal": "abnormal"}
        if communication := status.get(label.strip().casefold()):
            states["communication"] = communication

    if not states:
        return None
    if report_time := _temperature_report_time(info):
        states["reported_at"] = report_time
    return states


def iot_temperature(info: dict) -> dict | None:
    """Normalize the 温控详情 snapshot without assuming units for bare values."""
    current = {}
    for field, prefix in (("temperature", ""), ("targetTemperature", "target")):
        value = info.get(field)
        if isinstance(value, str):
            value = value.strip()
        if type(value) not in (int, float, str) or (isinstance(value, float) and not math.isfinite(value)):
            continue
        match = re.fullmatch(r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*(?:°\s*([CF])|([℃℉]))?", str(value))
        if not match:
            continue
        unit = match[2] or {"℃": "C", "℉": "F"}.get(match[3])
        if unit:
            name = "celsius" if unit == "C" else "fahrenheit"
            current[prefix + name.title() if prefix else name] = match[1]
        else:
            current[field] = value
    if not current:
        return None
    if report_time := _temperature_report_time(info):
        current["updatedAt"] = report_time
    return {"source": "iot", "range_hours": 0, "current_temperature": current, "records": []}


class DeviceInfoFetcher:
    """Fetch device basic info and operating info"""

    def get_auth_token(self) -> Optional[str]:
        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": "https://iot-usa.zanbianli.cn",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        }
        login_data = {"username": DEVICE_INFO_USER, "password": DEVICE_INFO_PWD}

        try:
            response = requests.post(DEVICE_INFO_LOGIN_URL, json=login_data, headers=headers, timeout=10)
            response.raise_for_status()
            token = (
                response.headers.get("Octopus-Token")
                or response.json().get("data", {}).get("token")
                or response.json().get("token")
            )
            if token:
                logging.info("Device info module - Login successful, obtained Octopus-Token")
                return token
            logging.error("Device info module - Login succeeded but no Token obtained")
            return None
        except Exception as e:
            logging.error("IoT device login failed (%s)", type(e).__name__)
            return None

    def get_device_info(self, device_code: str, auth_token: str) -> Dict[str, Any]:
        details, _ = self.get_device_snapshot(device_code, auth_token)
        return details

    def get_device_snapshot(self, device_code: str, auth_token: str | None = None) -> tuple[dict, dict]:
        """Return display details and the identity-checked IoT run snapshot."""
        empty = {"Basic Info": {}, "Operating Info": {}}
        token = auth_token or self.get_auth_token()
        if not token:
            return empty, {}
        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "Octopus-Token": token,
            "Origin": "https://iot-usa.zanbianli.cn",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        }

        # Step 1: Query device basic info
        list_url = "https://iot-usa.vendera.ai/iot/machine/page"
        payload = {"pageSize": 10, "currPage": 1, "code": device_code}
        device_base_info = {}
        internal_id = None

        try:
            response = requests.post(list_url, json=payload, headers=headers, timeout=10)
            response.raise_for_status()
            data = response.json()
            if str(data.get("code")) != "200":
                logging.warning("IoT device lookup rejected")
                return empty, {}
            rows = data["data"]["list"]
            if not isinstance(rows, list):
                raise ValueError("Invalid IoT device list")
            matches = [row for row in rows if isinstance(row, dict) and row.get("code") == device_code]
            if len(matches) == 1:
                device_data = matches[0]
                internal_id = device_data.get("id")
                device_base_info = {
                    "Device Code": device_data.get("code", device_code),
                    "Device Type": translate_status(device_data.get("cabinetTypeName", "-")),
                    "Device Status": translate_status(device_data.get("statusName", "-")),
                    "Board Serial No": device_data.get("serialNo", "-"),
                    "Device Login Time": device_data.get("apiLoginTime", "-"),
                    "MQ Login Time": device_data.get("loginTime", "-"),
                    "Upgrade Version": device_data.get("version", "-"),
                    "Current Version": device_data.get("currentVersion", "-"),
                    "Run Status": translate_status(device_data.get("runStatusName", "-")),
                    "Network Status": translate_status(device_data.get("networkStatusName", "-")),
                    "Add Time": device_data.get("createTime", device_data.get("addTime", "-")),
                }
            else:
                logging.warning("IoT device lookup did not return a unique exact cabinet match")
                return empty, {}
        except Exception as e:
            logging.error("IoT device lookup failed (%s)", type(e).__name__)
            return empty, {}

        # Step 2: Query operating info and both telemetry sections together.
        device_run_info = {}
        run = {}
        if type(internal_id) in (int, str) and re.fullmatch(r"[0-9]+", str(internal_id)):
            detail_url = f"https://iot-usa.vendera.ai/iot/machine/run/{internal_id}"

            try:
                detail_response = requests.get(detail_url, headers=headers, timeout=10)
                detail_response.raise_for_status()
                detail_data = detail_response.json()
                if str(detail_data.get("code")) == "200":
                    info = detail_data.get("data")
                    if not isinstance(info, dict):
                        raise ValueError("Invalid IoT run detail")
                    if not run_identity_matches(info, device_code, internal_id):
                        raise ValueError("Conflicting IoT device identity")
                    run = info
                    device_run_info = {
                        "Operating Status": translate_status(info.get("operateStatusName", "-")),
                        "Network Status": translate_status(info.get("networkStatusName", "-")),
                        "Power Status": translate_status(info.get("powerStatusName", "-")),
                        "Memory Status": translate_status(info.get("memoryStatusName", "-")),
                        "Device Temperature": info.get("deviceTemperature", "-"),
                        "Channels": _channel_report(info),
                    }
                else:
                    logging.warning("IoT run detail request rejected")
            except Exception as e:
                logging.error("IoT run detail failed (%s)", type(e).__name__)

        return {"Basic Info": device_base_info, "Operating Info": device_run_info}, run
