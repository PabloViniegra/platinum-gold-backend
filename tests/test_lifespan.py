from collections.abc import Callable
from typing import cast

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.main import create_app


class FakeEngine:
    def __init__(self) -> None:
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


def build_database_factory(
    engine: FakeEngine,
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[[Settings], tuple[AsyncEngine, async_sessionmaker[AsyncSession]]]:
    def create_database(
        _settings: Settings,
    ) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
        return cast(AsyncEngine, engine), session_factory

    return create_database


@pytest.mark.asyncio
async def test_lifespan_creates_and_closes_runtime_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = FakeEngine()
    session_factory = cast(async_sessionmaker[AsyncSession], object())
    settings = Settings.model_validate(
        {
            "database_url": "postgresql+asyncpg://localhost/isaac_api",
            "clerk_secret_key": None,
            "app_version": "9.8.7",
        }
    )
    database_factory = build_database_factory(engine, session_factory)
    monkeypatch.setattr("app.main.create_database", database_factory)
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        assert app.state.database_engine is engine
        assert app.state.session_factory is session_factory
        assert app.version == "9.8.7"

    assert engine.disposed is True
