import uvicorn

from fakeprovider.app import create_app
from fakeprovider.config import FakeSettings


def main() -> None:
    settings = FakeSettings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
