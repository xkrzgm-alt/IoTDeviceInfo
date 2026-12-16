import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.routers import query
from device_info import iot_control_board_info, run_detail_schema


@pytest.mark.parametrize('wire_json', [False, True])
def test_board_portal_paths(wire_json):
    network = {'mode': ' Ethernet ', 'ip': 'example-private-value'}
    run = {'mainBoardModel': ' DEMO-B1 ', 'networkTypeName': 'LTE',
           'networkInfo': json.dumps(network) if wire_json else network,
           'captureCameraStatus': 1, 'captureCameraStatusName': '正常'}
    assert iot_control_board_info(run) == {'controller_model': 'DEMO-B1', 'network_mode': 'ethernet',
                                            'snapshot_camera_485_status': 'normal'}
    diag = run_detail_schema(run)
    assert diag['data.networkInfo.mode']['present']
    assert diag['data.captureCameraStatusName']['present']
    assert 'DEMO-B1' not in repr(diag) and 'example-private-value' not in repr(diag)


@pytest.mark.parametrize('code,label,expected', [
    ('2', '异常', 'abnormal'), (2, None, 'abnormal'), (None, '故障', 'abnormal'),
    (0, '未配置', None), (2, '未配置', None), (2, '正常', None), (True, '正常', None),
    (None, None, None),
])
def test_camera_does_not_use_ordinary_channels_or_manufacture_status(code, label, expected):
    assert iot_control_board_info({'captureCameraStatus': code, 'captureCameraStatusName': label,
                                  'cameraStatus': {'R1': 2}, 'networkInfo': '{',
                                  'networkTypeName': 'LTE'}).get('snapshot_camera_485_status') == expected


def test_service_only_single_read_identity_and_rate_limit(monkeypatch):
    monkeypatch.setenv('BACKEND_SERVICE_TOKEN', 'test-service')
    http = TestClient(app)
    body = {'device_id': 'HBTEST', 'internal_id': '42'}
    auth = {'X-Service-Token': 'test-service', 'Octopus-Token': 'test-iot'}
    run = {'machineCode': 'HBTEST', 'machineId': 42, 'networkStatus': 1,
           'cameraStatus': {'R1': 2}, 'powerStatus': 1, 'captureCameraStatus': 2,
           'temperatureCommunicationStatusName': '异常', 'cabinetProbeFault': 1,
           'mainBoardModel': ' DEMO-B1 ', 'networkInfo': {'ip': 'not-returned'}, 'imei': 'not-returned'}
    response = Mock(status_code=200, json=Mock(return_value={'code': '200', 'data': run}))
    get = Mock(return_value=response)
    monkeypatch.setattr(query.requests, 'get', get)
    assert http.post('/api/hardware-run', json=body, headers={'Octopus-Token': 'test-iot'}).status_code == 401
    assert http.post('/api/hardware-run', json=body, headers={'X-Service-Token': 'test-service'}).status_code == 400
    assert http.post('/api/hardware-run', json={**body, 'internal_id': '../edit'}, headers=auth).status_code == 422
    get.assert_not_called()
    result = http.post('/api/hardware-run', json=body, headers=auth)
    assert result.status_code == 200
    assert result.json() == {**body, 'data': {'networkStatus': 1, 'powerStatus': 1,
        'cameraStatus': {'R1': 2}, 'snapshot_camera_485_status': 'abnormal', 'controller_model': 'DEMO-B1',
        'controller_status': {'communication': 'abnormal', 'cabinet_probe_fault': 'fault'}}}
    get.assert_called_once()
    assert get.call_args.args[0].endswith('/run/42')
    assert not get.call_args.kwargs['allow_redirects']
    run['machineId'] = 21
    assert http.post('/api/hardware-run', json=body, headers=auth).status_code == 502
    response.json.side_effect = ValueError
    assert http.post('/api/hardware-run', json=body, headers=auth).status_code == 502
    response.status_code = 429
    response.headers = {'Retry-After': '15'}
    denied = http.post('/api/hardware-run', json=body, headers=auth)
    assert denied.status_code == 429 and denied.headers['Retry-After'] == '15'
