import logging
import sys

import uvicorn

from switchyard.app import create_app
from switchyard.config import Settings

EVENT_LOOP = "asyncio" if sys.platform == "win32" else "uvloop"


def main() -> None:
    settings = Settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        access_log=False,
        loop=EVENT_LOOP,
        http="httptools",
    )


if __name__ == "__main__":
    main()
