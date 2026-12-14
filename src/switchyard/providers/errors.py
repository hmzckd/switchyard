class UpstreamError(Exception):
    def __init__(self, provider: str, message: str) -> None:
        super().__init__(message)
        self.provider = provider
        self.message = message


class UpstreamStatusError(UpstreamError):
    def __init__(self, provider: str, status: int, message: str) -> None:
        super().__init__(provider, message)
        self.status = status


class UpstreamTimeoutError(UpstreamError):
    pass


class UpstreamUnavailableError(UpstreamError):
    pass


class UpstreamProtocolError(UpstreamError):
    pass


class UpstreamStreamError(UpstreamError):
    pass
