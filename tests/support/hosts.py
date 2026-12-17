import httpx2
from fastapi import FastAPI
from httpx2 import ASGITransport


class Hosts(httpx2.AsyncBaseTransport):
    def __init__(self, **apps: FastAPI) -> None:
        self.transports = {host: ASGITransport(app=app) for host, app in apps.items()}
        self.unreachable: set[str] = set()

    def serve(self, host: str, app: FastAPI) -> None:
        self.transports[host] = ASGITransport(app=app)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        host = request.url.host
        if host in self.unreachable or host not in self.transports:
            raise httpx2.ConnectError(f"cannot reach {host}", request=request)
        return await self.transports[host].handle_async_request(request)
