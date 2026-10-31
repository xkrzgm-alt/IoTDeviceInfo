from unittest.mock import Mock, patch
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
import hologram_reporting as module
from hologram_reporting import HologramReportingClient, ReportingError
from backend.routers.sim_usage import router


def response(data, **extra):
    return Mock(status_code=200, json=Mock(return_value={'success':True,'data':data,'continues':False,**extra}))


def test_inventory_scope_and_sensitive_field_stripping():
    body=response([{'id':100,'name':' 原始 Name ','orgid':module.HOLOGRAM_ORG_ID,
                    'lastsession':{'active':True,'linkid':1,'imei':'private'},
                    'links':{'cellular':[{'id':1,'sim':'8900000000000000001','state':'LIVE','pin':'secret','puk':'secret'}]}}],continues=False)
    with patch('hologram_reporting.requests.get',return_value=body) as get:
        page=HologramReportingClient().page('inventory')
    assert 'pin' not in page['rows'][0] and 'puk' not in page['rows'][0]
    assert get.call_args.kwargs['params']['orgid']==module.HOLOGRAM_ORG_ID
    assert get.call_args.kwargs['allow_redirects'] is False
    assert get.call_args.args[0].endswith('/devices')
    assert page['rows'][0]['name']==' 原始 Name '
    assert page['rows'][0]['connection'] is True
    assert 'lastsession' not in page['rows'][0] and 'imei' not in page['rows'][0]
    with patch('hologram_reporting.requests.get',return_value=response([{'orgid':'wrong'}])):
        with pytest.raises(ReportingError,match='scope_mismatch'): HologramReportingClient().page('inventory')


def test_connection_is_dashboard_session_not_live_and_matches_exact_sim_link():
    device={'id':100,'orgid':module.HOLOGRAM_ORG_ID,'name':'test',
            'lastsession':{'active':True,'linkid':2},
            'links':{'cellular':[{'id':1,'state':'LIVE','sim':'1'},{'id':2,'state':'PAUSED-USER','sim':'2'}]}}
    with patch('hologram_reporting.requests.get',return_value=response([device])):
        page=HologramReportingClient().page('inventory',limit=1)
    assert len(page['rows'])==2 and page['source_rows']==1
    assert page['rows'][0]['connection'] is False
    assert page['rows'][1]['connection'] is True


@pytest.mark.parametrize('active',[False,None,'true','false',1,0])
def test_false_or_unknown_connection_does_not_fall_back_to_live(active):
    device={'orgid':module.HOLOGRAM_ORG_ID,'name':'  ','lastsession':{'active':active,'linkid':1},
            'links':{'cellular':[{'id':1,'state':'LIVE','sim':'1'}]}}
    with patch('hologram_reporting.requests.get',return_value=response([device])):
        row=HologramReportingClient().page('inventory')['rows'][0]
    assert row['connection'] is (False if active is False else None)
    assert row['name'] is None


def test_active_session_without_link_identity_is_unknown():
    device={'orgid':module.HOLOGRAM_ORG_ID,'lastsession':{'active':True},
            'links':{'cellular':[{'id':1,'state':'LIVE','sim':'1'}]}}
    with patch('hologram_reporting.requests.get',return_value=response([device])):
        assert HologramReportingClient().page('inventory')['rows'][0]['connection'] is None


@pytest.mark.parametrize('links',[{},None,{'cellular':None}])
def test_noncellular_page_keeps_device_cursor_without_fake_sim_rows(links):
    with patch('hologram_reporting.requests.get',return_value=response([{'orgid':module.HOLOGRAM_ORG_ID,'links':links}],continues=True,lastid=100)):
        page=HologramReportingClient().page('inventory')
    assert page['rows']==[] and page['source_rows']==1 and page['cursor']=='100'


def test_scoped_session_pages_and_request_bounds():
    body=response([{'record_id':1,'linkid':5,'bytes':100,'imei':'private'}],continues=True,lastid=1)
    with patch('hologram_reporting.requests.get',return_value=body):
        page=HologramReportingClient().page('sessions',5,100,200)
    assert page['cursor']=='1' and 'imei' not in page['rows'][0]
    for args in [('bad',),('sessions',5,200,100),('sessions',5,1,100*86400),('history',None)]:
        with pytest.raises(ReportingError): HologramReportingClient().page(*args)
    with patch('hologram_reporting.requests.get',return_value=response([{'linkid':6}])):
        with pytest.raises(ReportingError,match='scope_mismatch'): HologramReportingClient().page('history',5)


def test_bulk_organization_aggregates_omit_link_filter_and_allow_longer_timeout():
    for resource in ('monthly','billing'):
        body=response([{'record_id':1,'linkid':5,'bytes':100},{'record_id':2,'linkid':6,'bytes':200}],continues=True,lastid=2)
        kwargs={'start':100,'end':200} if resource=='monthly' else {}
        with patch('hologram_reporting.requests.get',return_value=body) as get:
            page=HologramReportingClient().page(resource,**kwargs)
        assert len(page['rows'])==2 and page['cursor']=='2'
        assert 'linkid' not in get.call_args.kwargs['params']
        assert get.call_args.kwargs['params']['orgid']==module.HOLOGRAM_ORG_ID
        assert get.call_args.kwargs['timeout']==(5,150)
    with patch('hologram_reporting.requests.get',return_value=response([{'record_id':1,'bytes':100}])):
        with pytest.raises(ReportingError,match='invalid_provider_data'):HologramReportingClient().page('billing')


def test_error_and_repeated_cursor_are_not_empty_success():
    with patch('hologram_reporting.requests.get',return_value=response([],continues=True,lastid=1)):
        with pytest.raises(ReportingError,match='invalid_pagination'): HologramReportingClient().page('history',5)
    with patch('hologram_reporting.requests.get',return_value=response([{'linkid':5}],continues=True,lastid=1)):
        with pytest.raises(ReportingError,match='invalid_pagination'): HologramReportingClient().page('history',5,cursor='1')
    with patch('hologram_reporting.requests.get',return_value=Mock(status_code=429)):
        with pytest.raises(ReportingError,match='rate_limited'): HologramReportingClient().page('history',5)


def test_reporting_route_requires_service_token_not_user_token(monkeypatch):
    app=FastAPI();app.include_router(router)
    client=TestClient(app)
    monkeypatch.setenv('BACKEND_SERVICE_TOKEN','test-secret')
    assert client.get('/api/sim-usage/inventory').status_code==401
    assert client.get('/api/sim-usage/inventory',headers={'Octopus-Token':'user-token'}).status_code==401
    assert client.get('/api/sim-usage/inventory',headers={'X-Service-Token':'wrong'}).status_code==401
    with patch.object(HologramReportingClient,'page',return_value={'rows':[],'continues':False,'cursor':None}):
        assert client.get('/api/sim-usage/inventory',headers={'X-Service-Token':'test-secret'}).status_code==200
        assert client.get('/api/sim-usage/history?link_id=-1',headers={'X-Service-Token':'test-secret'}).status_code==422
    monkeypatch.setenv('BACKEND_SERVICE_TOKEN','')
    assert client.get('/api/sim-usage/inventory',headers={'X-Service-Token':'test-secret'}).status_code==401
