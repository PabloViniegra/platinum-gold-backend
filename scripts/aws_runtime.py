import asyncio
import os
import re
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, cast
from urllib.parse import urlsplit

import boto3
import uvicorn
from alembic.config import Config
from sqlalchemy import text

from alembic import command
from app.core.config import IngestionSettings
from app.core.database import create_database
from app.ingestion.loader import MAX_SNAPSHOT_BYTES
from scripts.ingest import run_ingestion

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_ssm import SSMClient


def parameter(name: str) -> str:
    path = f"/{os.environ['STACK_NAME']}/{name}"
    value = cast("SSMClient", boto3.client("ssm")).get_parameter(
        Name=path, WithDecryption=True
    )
    secret = value["Parameter"].get("Value")
    if not secret:
        raise ValueError(f"Missing parameter {name}")
    return secret


async def configure_reader() -> None:
    password = urlsplit(parameter("DATABASE_URL")).password
    if not password or not re.fullmatch(r"[A-Za-z0-9_-]{32,64}", password):
        raise ValueError("Invalid reader credentials")
    engine, _ = create_database(IngestionSettings.model_validate({}))
    try:
        async with engine.begin() as conn:
            if not await conn.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname = 'catalog_api'")
            ):
                await conn.execute(text("CREATE ROLE catalog_api LOGIN"))
            await conn.execute(text(f"ALTER ROLE catalog_api PASSWORD '{password}'"))
            await conn.execute(
                text("GRANT SELECT ON items, dataset_metadata TO catalog_api")
            )
            await conn.execute(
                text(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON rate_limits TO catalog_api"
                )
            )
    finally:
        await engine.dispose()


def handler(event: dict[str, object], context: object) -> None:
    try:
        os.environ["DATABASE_URL"] = parameter("INGEST_DATABASE_URL")
        if event.get("action") == "migrate":
            command.upgrade(Config("alembic.ini"), "head")
            asyncio.run(configure_reader())
            return
        if event.get("action") != "ingest":
            raise ValueError("Invalid action")
        snapshot = cast("S3Client", boto3.client("s3")).get_object(
            Bucket=os.environ["SNAPSHOT_BUCKET"], Key="items.json"
        )
        with closing(snapshot["Body"]) as body, TemporaryDirectory() as directory:
            if snapshot["ContentLength"] > MAX_SNAPSHOT_BYTES:
                raise ValueError("Snapshot too large")
            path = Path(directory) / "items.json"
            path.write_bytes(body.read(MAX_SNAPSHOT_BYTES + 1))
            asyncio.run(run_ingestion(path))
    except Exception as exc:
        raise RuntimeError(f"Batch failed ({type(exc).__name__})") from None


if __name__ == "__main__":
    os.environ["DATABASE_URL"] = parameter("DATABASE_URL")
    os.environ["CLERK_SECRET_KEY"] = parameter("CLERK_SECRET_KEY")
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080, access_log=False)
