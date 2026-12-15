FROM public.ecr.aws/lambda/python:3.13 AS base
COPY --from=ghcr.io/astral-sh/uv:0.11.6 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --no-dev --no-emit-project -o /tmp/requirements.txt && \
    uv pip install --no-cache --target . -r /tmp/requirements.txt
ADD https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /tmp/rds.pem
RUN cat /tmp/rds.pem >> /etc/pki/tls/certs/ca-bundle.crt
COPY app app
COPY scripts/__init__.py scripts/
ENV AWS_USE_DUALSTACK_ENDPOINT=true PYTHONDONTWRITEBYTECODE=1

FROM base AS ingest
COPY scripts/ingest.py scripts/aws_runtime.py scripts/
COPY alembic alembic
COPY alembic.ini .
CMD ["scripts.aws_runtime.handler"]

FROM base AS api
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0 /lambda-adapter /opt/extensions/lambda-adapter
COPY scripts/api_runtime.py scripts/
ENV AWS_LWA_PORT=8080 AWS_LWA_READINESS_CHECK_PATH=/health
ENTRYPOINT ["python", "-m", "scripts.api_runtime"]
CMD []
