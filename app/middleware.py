import json
import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from ops.metrics import HTTP_IN_FLIGHT, HTTP_REQUESTS

logger = logging.getLogger("opsmind.access")


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = request.headers.get("x-request-id", str(uuid.uuid4()))
        request.state.request_id = request_id
        start = time.perf_counter()
        HTTP_IN_FLIGHT.inc()
        try:
            response = await call_next(request)
        finally:
            HTTP_IN_FLIGHT.dec()
        duration_ms = (time.perf_counter() - start) * 1000
        route = getattr(request.scope.get("route"), "path", "unmatched")
        HTTP_REQUESTS.labels(method=request.method, route=route, status=f"{response.status_code // 100}xx").inc()
        log = {
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round(duration_ms, 2),
        }
        logger.info(json.dumps(log))
        response.headers["x-request-id"] = request_id
        return response