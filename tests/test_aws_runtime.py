import asyncio
import json
import os
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from app.ingestion.loader import MAX_SNAPSHOT_BYTES
from scripts import api_runtime, aws_runtime


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Mock:
    client = Mock()
    monkeypatch.setenv("STACK_NAME", "test")
    monkeypatch.setenv("SNAPSHOT_BUCKET", "catalog")
    monkeypatch.setenv("DATABASE_URL", "overridden")
    monkeypatch.setattr(aws_runtime.boto3, "client", Mock(return_value=client))
    client.get_parameter.return_value = {"Parameter": {"Value": "db-secret"}}
    return client


def test_batch_reads_fixed_object_and_removes_temporary_file(
    client: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = BytesIO(b"snapshot")
    client.get_object.return_value = {"Body": body, "ContentLength": 8}
    paths: list[Path] = []

    async def publish(path: Path) -> None:
        assert os.environ["DATABASE_URL"] == "db-secret"
        assert await asyncio.to_thread(path.read_bytes) == b"snapshot"
        paths.append(path)

    monkeypatch.setattr(aws_runtime, "run_ingestion", publish)
    aws_runtime.handler({"action": "ingest"}, None)
    client.get_parameter.assert_called_once_with(
        Name="/test/INGEST_DATABASE_URL", WithDecryption=True
    )
    client.get_object.assert_called_once_with(Bucket="catalog", Key="items.json")
    assert body.closed
    assert not paths[0].exists()


def test_batch_rejects_large_input_before_publication(
    client: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = BytesIO()
    client.get_object.return_value = {
        "Body": body,
        "ContentLength": MAX_SNAPSHOT_BYTES + 1,
    }
    publish = AsyncMock()
    monkeypatch.setattr(aws_runtime, "run_ingestion", publish)
    with pytest.raises(RuntimeError, match="Batch failed"):
        aws_runtime.handler({"action": "ingest"}, None)
    assert body.closed
    publish.assert_not_awaited()


def test_batch_sanitizes_errors(client: Mock) -> None:
    client.get_parameter.side_effect = ValueError("db-secret")
    with pytest.raises(RuntimeError) as raised:
        aws_runtime.handler({"action": "ingest"}, None)
    assert "db-secret" not in str(raised.value)
    client.get_object.assert_not_called()


def test_batch_rejects_reformatted_example_before_database(
    client: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    client.get_parameter.return_value = {
        "Parameter": {"Value": "postgresql+asyncpg://localhost/catalog"}
    }
    data = json.dumps(json.loads(Path("data/items.example.json").read_text())).encode()
    client.get_object.return_value = {"Body": BytesIO(data), "ContentLength": len(data)}
    database = Mock()
    monkeypatch.setattr("scripts.ingest.create_database", database)
    with pytest.raises(RuntimeError, match="SnapshotLoadError"):
        aws_runtime.handler({"action": "ingest"}, None)
    database.assert_not_called()


@pytest.mark.parametrize("exists", [False, True])
async def test_migration_creates_reader_only_when_missing(
    client: Mock, monkeypatch: pytest.MonkeyPatch, exists: bool
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/catalog")
    client.get_parameter.return_value = {
        "Parameter": {
            "Value": f"postgresql+asyncpg://catalog_api:{'a' * 48}@localhost/catalog"
        }
    }
    engine = MagicMock()
    engine.dispose = AsyncMock()
    connection = engine.begin.return_value.__aenter__.return_value
    connection.scalar = AsyncMock(return_value=1 if exists else None)
    connection.execute = AsyncMock()
    monkeypatch.setattr(
        aws_runtime, "create_database", Mock(return_value=(engine, None))
    )
    await aws_runtime.configure_reader()
    statements = [str(call.args[0]) for call in connection.execute.await_args_list]
    assert ("CREATE ROLE catalog_api LOGIN" in statements) is not exists
    assert "GRANT SELECT ON items, dataset_metadata TO catalog_api" in statements
    engine.dispose.assert_awaited_once()


def test_api_runtime_loads_parameters_with_single_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def get_parameter(
        *,
        Name: str,
        WithDecryption: bool,
    ) -> dict[str, dict[str, str]]:
        return {"Parameter": {"Value": f"value:{Name}:{WithDecryption}"}}

    ssm_client = Mock()
    ssm_client.get_parameter.side_effect = get_parameter
    client_factory = Mock(return_value=ssm_client)
    monkeypatch.setenv("STACK_NAME", "test")
    monkeypatch.setattr(api_runtime.boto3, "client", client_factory)

    values = api_runtime.load_parameters("DATABASE_URL", "CLERK_SECRET_KEY")

    assert values == {
        "DATABASE_URL": "value:/test/DATABASE_URL:True",
        "CLERK_SECRET_KEY": "value:/test/CLERK_SECRET_KEY:True",
    }
    client_factory.assert_called_once_with("ssm")
    assert ssm_client.get_parameter.call_count == 2
    assert api_runtime.load_parameters() == {}
