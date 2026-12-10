from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    device_id: Optional[str] = None
    router_sn: Optional[str] = None
    iccid: Optional[str] = None


class RouterInfoOut(BaseModel):
    platform: str  # "inhand" | "hongdian" | "jc_module"
    router_sn: str
    online_status: str
    imei: str
    iccid: str
    device_model: str
    firmware_version: str
    signal_quality_csq: Optional[str] = None  # Hongdian only
    address: Optional[str] = None  # InHand only
    last_active_time: Optional[str] = None
    network_type: Optional[str] = None  # Hongdian only (e.g. "4G", "LTE")
    network_latency: Optional[str] = None  # JC module only
    sim_carrier: Optional[str] = None  # JC module only
    module_serial_no: Optional[str] = None  # JC module only
    metadata: dict[str, Any] = Field(default_factory=dict)  # dash/app-boss router association metadata


class TemperatureControllerStatusOut(BaseModel):
    reported_at: Optional[str] = None
    preheat_cooldown: Optional[Literal["inactive", "active"]] = None
    communication: Optional[Literal["normal", "abnormal"]] = None
    compressor: Optional[Literal["off", "on"]] = None
    fan: Optional[Literal["off", "on"]] = None
    defrost_relay: Optional[Literal["off", "on"]] = None
    power: Optional[Literal["off", "on"]] = None
    cabinet_probe_fault: Optional[Literal["normal", "fault"]] = None
    defrost_probe_fault: Optional[Literal["normal", "fault"]] = None
    cabinet_low_temperature_alarm: Optional[Literal["normal", "alarm"]] = None
    cabinet_high_temperature_alarm: Optional[Literal["normal", "alarm"]] = None
    ambient_temperature_humidity_probe_alarm: Optional[Literal["normal", "alarm"]] = None


class TemperatureInfoOut(BaseModel):
    range_hours: int
    source: Optional[str] = None
    binding: Optional[dict[str, Any]] = None
    policy: Optional[dict[str, Any]] = None
    current_temperature: Optional[dict[str, Any]] = None
    records: list[dict[str, Any]] = Field(default_factory=list)
    controller_status: Optional[TemperatureControllerStatusOut] = Field(
        default=None,
        description="IoT controller states only. reported_at refers to the IoT report, "
        "even when source is dash for the temperature readings.",
    )


class SignalInfoOut(BaseModel):
    latest_signal_time: str
    rsrp: str
    rsrq: str
    snr: str
    rssi: str
    band: str
    signal_dbm: Optional[str] = None


class SimInfoOut(BaseModel):
    device_name: str
    sim_status: str
    iccid: str
    imsi: str
    network: str
    data_plan: str
    monthly_data_bytes: int
    monthly_data_gb: float
    last_active_time: str
    billing_period_data_bytes: int
    billing_period_data_gb: float
    billing_period_start: str
    billing_period_end: str
    session_start_time: str
    session_end_time: str
    session_active: str


class PosInfoOut(BaseModel):
    pos_sn: str
    pos_type: str
    merchant_id: str
    app_version: str
    machine_id: str
    commercial_use_status: str
    pre_auth_amount: str
    pos_status: str
    pos_net_status: str
    cancelled: str
    created: str


class ControlBoardInfoOut(BaseModel):
    controller_model: Optional[str] = None
    network_mode: Optional[str] = None
    snapshot_camera_485_status: Optional[Literal["normal", "abnormal"]] = None


class HardwareRunRequest(BaseModel):
    device_id: str = Field(pattern=r"^HB[A-Za-z0-9_-]+$", max_length=100)
    internal_id: str = Field(pattern=r"^[0-9]+$", max_length=20)


class QueryResponse(BaseModel):
    control_board_info: Optional[ControlBoardInfoOut] = None
    device_id: Optional[str] = None
    router_sn: Optional[str] = None
    router_info: Optional[RouterInfoOut] = None
    signal_info: Optional[SignalInfoOut] = None
    temperature_info: Optional[TemperatureInfoOut] = None
    sim_info: Optional[SimInfoOut] = None
    pos_info: Optional[PosInfoOut] = None
