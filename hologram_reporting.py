"""Strict, read-only Hologram reporting pages, separate from device-search fallbacks."""
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timezone
import requests
from config import HOLOGRAM_API_KEY, HOLOGRAM_BASE_URL, HOLOGRAM_ORG_ID


class ReportingError(Exception):
    pass


class HologramReportingClient:
    RESOURCES = {'inventory', 'history', 'sessions', 'billing', 'monthly'}

    @staticmethod
    def _device_inventory(devices):
        """Dashboard Connection comes from lastsession.active, never cellular state.

        A device can expose multiple cellular links: only the matching lastsession
        link may be connected. Missing/ambiguous flags remain unknown, not LIVE.
        """
        rows=[]
        sampled=datetime.now(timezone.utc).isoformat(timespec='seconds')
        for device in devices:
            if not isinstance(device,dict):
                raise ReportingError('invalid_provider_data')
            if str(device.get('orgid'))!=str(HOLOGRAM_ORG_ID):
                raise ReportingError('scope_mismatch')
            name=device.get('name')
            if name is not None and not isinstance(name,str):
                raise ReportingError('invalid_provider_data')
            name=name if name and name.strip() else None
            links=device.get('links') or {}
            if not isinstance(links,dict):
                raise ReportingError('invalid_provider_data')
            cellular=links.get('cellular')
            cellular=[] if cellular is None else cellular
            if not isinstance(cellular,list):
                raise ReportingError('invalid_provider_data')
            session=device.get('lastsession') or device.get('last_session') or {}
            session=session if isinstance(session,dict) else {}
            active=session.get('active')
            for link in cellular:
                if not isinstance(link,dict):
                    raise ReportingError('invalid_provider_data')
                connection=None
                if active is False:
                    connection=False
                elif active is True and session.get('linkid') is not None:
                    connection=str(session['linkid'])==str(link.get('id'))
                rows.append({'id':link.get('id'),'sim':link.get('sim'),'state':link.get('state'),
                             'whencreated':device.get('whencreated'),'whenclaimed':link.get('whenclaimed'),
                             'whenexpires':link.get('whenexpires'),'orgid':device.get('orgid'),
                             'name':name,'connection':connection,'connection_sampled_at':sampled})
        return rows

    def page(self, resource, link_id=None, start=None, end=None, cursor=None, limit=500):
        if resource not in self.RESOURCES or not 1 <= limit <= 500:
            raise ReportingError('invalid_request')
        if link_id is not None and (type(link_id) is not int or link_id <= 0):
            raise ReportingError('invalid_request')
        if resource in ('history','sessions') and link_id is None:
            raise ReportingError('invalid_request')
        paths = {'inventory': '/devices', 'history': f'/links/cellular/{link_id}/history',
                 'sessions': '/usage/data', 'billing': '/usage/data/billing', 'monthly': '/usage/data/monthly'}
        params = {'orgid': HOLOGRAM_ORG_ID, 'limit': limit}
        if resource not in ('inventory', 'history') and link_id is not None:
            params['linkid'] = link_id
        if cursor is not None:
            params['startafter'] = cursor
        if resource in ('sessions', 'monthly'):
            if not isinstance(start, int) or not isinstance(end, int) or not 0 < end - start <= 94 * 86400:
                raise ReportingError('invalid_request')
            params.update(timestart=start, timeend=end)
        try:
            response = requests.get(HOLOGRAM_BASE_URL.rstrip('/') + paths[resource],
                                    auth=('apikey', HOLOGRAM_API_KEY), params=params,
                                    timeout=(5, 150 if resource in ('monthly','billing') and link_id is None else 30),
                                    allow_redirects=False)
            if response.status_code == 429:
                raise ReportingError('rate_limited')
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError):
            raise ReportingError('provider_unavailable') from None
        if (not isinstance(payload, dict) or payload.get('success') is not True
                or not isinstance(payload.get('data'), list) or len(payload['data']) > limit):
            raise ReportingError('invalid_provider_data')
        rows = []
        fields = {
            'inventory': {'id', 'sim', 'state', 'whencreated', 'whenclaimed', 'whenexpires', 'orgid', 'name', 'connection', 'connection_sampled_at'},
            'history': {'id', 'linkid', 'timestamp', 'end_timestamp', 'oldstate', 'newstate'},
            'sessions': {'record_id', 'linkid', 'bytes', 'session_begin', 'timestamp', 'is_reporting_window_with_usage'},
            'billing': {'record_id', 'linkid', 'bytes', 'periods_back', 'cur_period_end'},
            'monthly': {'record_id', 'linkid', 'bytes', 'month', 'year'},
        }[resource]
        source = self._device_inventory(payload['data']) if resource=='inventory' else payload['data']
        for row in source:
            if not isinstance(row, dict):
                raise ReportingError('invalid_provider_data')
            if resource == 'inventory':
                if str(row.get('orgid')) != str(HOLOGRAM_ORG_ID):
                    raise ReportingError('scope_mismatch')
            elif link_id is not None and str(row.get('linkid')) != str(link_id):
                raise ReportingError('scope_mismatch')
            elif link_id is None and (not str(row.get('linkid','')).isdigit() or int(row['linkid']) <= 0):
                raise ReportingError('invalid_provider_data')
            cleaned = {k: row[k] for k in fields if k in row}
            if any(isinstance(v, (dict, list)) for v in cleaned.values()):
                raise ReportingError('invalid_provider_data')
            rows.append(cleaned)
        continues = payload.get('continues')
        if not isinstance(continues, bool):
            raise ReportingError('invalid_provider_data')
        next_cursor = payload.get('lastid')
        # Some endpoints expose the next cursor only in links.next.
        if continues and next_cursor is None and isinstance(payload.get('links'), dict):
            next_url = payload['links'].get('next')
            if isinstance(next_url, str):
                next_cursor = parse_qs(urlparse(next_url).query).get('startafter', [None])[0]
        if continues and (not payload['data'] or next_cursor is None or str(next_cursor) == str(cursor)):
            raise ReportingError('invalid_pagination')
        return {'rows': rows, 'source_rows':len(payload['data']), 'continues': continues, 'cursor': str(next_cursor) if continues else None}
