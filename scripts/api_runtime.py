import os
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, cast

import boto3
import uvicorn

if TYPE_CHECKING:
    from mypy_boto3_ssm import SSMClient


def load_parameters(*names: str) -> dict[str, str]:
    if not names:
        return {}
    stack_name = os.environ["STACK_NAME"]
    ssm = cast("SSMClient", boto3.client("ssm"))

    def fetch(name: str) -> tuple[str, str]:
        path = f"/{stack_name}/{name}"
        response = ssm.get_parameter(Name=path, WithDecryption=True)
        secret = response["Parameter"].get("Value")
        if not secret:
            raise ValueError(f"Missing parameter {name}")
        return name, secret

    with ThreadPoolExecutor(max_workers=len(names)) as executor:
        return dict(executor.map(fetch, names))


def main() -> None:
    values = load_parameters("DATABASE_URL", "CLERK_SECRET_KEY")
    os.environ["DATABASE_URL"] = values["DATABASE_URL"]
    os.environ["CLERK_SECRET_KEY"] = values["CLERK_SECRET_KEY"]
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080, access_log=False)


if __name__ == "__main__":
    main()
