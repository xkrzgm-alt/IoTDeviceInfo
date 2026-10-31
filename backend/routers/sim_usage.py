"""Server-to-server only reporting API; user Octopus tokens are not accepted."""
import hmac
import os
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from hologram_reporting import HologramReportingClient, ReportingError

router = APIRouter()


def authorize_reporting(x_service_token: str | None = Header(default=None)):
    expected = os.environ.get('BACKEND_SERVICE_TOKEN', '')
    if not expected or not x_service_token or not hmac.compare_digest(expected, x_service_token):
        raise HTTPException(status_code=401, detail='service_auth_required')


@router.get('/api/sim-usage/{resource}', dependencies=[Depends(authorize_reporting)])
def reporting_page(resource: str, link_id: int | None = Query(default=None, gt=0),
                   start: int | None = None, end: int | None = None,
                   cursor: str | None = Query(default=None, max_length=128),
                   limit: int = Query(default=500, ge=1, le=500)):
    try:
        return HologramReportingClient().page(resource, link_id, start, end, cursor, limit)
    except ReportingError as exc:
        code = str(exc)
        raise HTTPException(status_code=429 if code == 'rate_limited' else 502, detail=code) from None
