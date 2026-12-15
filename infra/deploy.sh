#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export AWS_REGION="${AWS_REGION:-eu-west-1}" AWS_PAGER=""
stack=platinum-gold
snapshot=${1:?Supply the absolute path to the catalog snapshot or --ci}
schedule_state=DISABLED
validate_snapshot() {
    uv run --locked python - "$1" <<'PY'
import sys
from pathlib import Path
from app.ingestion.loader import (
    SnapshotLoadError, load_snapshot, validate_production_snapshot,
)

try:
    validate_production_snapshot(load_snapshot(Path(sys.argv[1])))
except SnapshotLoadError as exc:
    sys.exit(str(exc))
PY
}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
prev_docker_config="${DOCKER_CONFIG:-$HOME/.docker}"
export DOCKER_CONFIG="$work/docker"
mkdir "$DOCKER_CONFIG"
if [[ -d "$prev_docker_config/buildx" ]]; then
    ln -s "$prev_docker_config/buildx" "$DOCKER_CONFIG/buildx"
fi

output() {
    aws cloudformation describe-stacks --stack-name "$1" \
        --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue | [0]" --output text
}

secret() {
    aws ssm get-parameter --name "/$stack/$1" --with-decryption \
        --query Parameter.Value --output text
}

create_secret() {
    printf %s "$2" > "$work/value"
    aws ssm put-parameter --name "/$stack/$1" --type SecureString \
        --tier Standard --value "file://$work/value" >/dev/null
    rm "$work/value"
}

exists() {
    local type
    if type=$(aws ssm get-parameter --name "/$stack/$1" --query Parameter.Type \
        --output text 2>"$work/error"); then
        [[ $type == SecureString ]] || { echo "Expected SecureString" >&2; exit 1; }
        return 0
    fi
    grep -q ParameterNotFound "$work/error" || { cat "$work/error" >&2; exit 1; }
    return 1
}

deploy_app() {
    aws cloudformation deploy --stack-name "$stack" --template-file infra/aws.yaml \
        --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
        --parameter-overrides "ApiImage=$repo:api-$tag" "IngestImage=$repo:ingest-$tag" \
        "ScheduleState=$1" "Schedule=${SCHEDULE:-cron(0 4 * * ? *)}"
}

invoke() {
    local failure
    failure=$(aws lambda invoke --function-name "$batch" --cli-read-timeout 900 \
        --cli-binary-format raw-in-base64-out --payload "{\"action\":\"$1\"}" \
        --query FunctionError --output text "$work/result")
    [[ $failure == None ]] || { echo "Batch failed during $1. Check CloudWatch." >&2; exit 1; }
}

if [[ $snapshot == --ci ]]; then
    exists CLERK_SECRET_KEY || {
        echo "Missing /$stack/CLERK_SECRET_KEY SecureString in $AWS_REGION" >&2
        exit 1
    }
    snapshot="$work/items.json"
    if current_bucket=$(output "$stack" Bucket 2>"$work/stack-error"); then
        [[ -n $current_bucket && $current_bucket != None ]] || exit 1
        schedule_state=$(aws cloudformation describe-stacks --stack-name "$stack" \
            --query "Stacks[0].Parameters[?ParameterKey=='ScheduleState'].ParameterValue | [0]" --output text)
        if aws s3api head-object --bucket "$current_bucket" --key items.json \
            >/dev/null 2>"$work/object-error"; then
            snapshot=""
        else
            grep -q '(404)' "$work/object-error" || { cat "$work/object-error" >&2; exit 1; }
            schedule_state=DISABLED
        fi
    else
        grep -q 'does not exist' "$work/stack-error" || { cat "$work/stack-error" >&2; exit 1; }
    fi
    if [[ -n $snapshot ]]; then
        [[ ${AWS_INITIAL_SNAPSHOT_URI:-} == s3://*/* ]] || {
            echo "Set AWS_INITIAL_SNAPSHOT_URI to a private S3 object for the first deployment" >&2
            exit 1
        }
        aws s3 cp "$AWS_INITIAL_SNAPSHOT_URI" "$snapshot" --only-show-errors
        validate_snapshot "$snapshot"
    fi
else
    [[ $snapshot = /* ]] || { echo "Use an absolute snapshot path" >&2; exit 1; }
    validate_snapshot "$snapshot"
fi

if [[ $1 != --ci ]] && ! exists CLERK_SECRET_KEY; then
    read -rsp 'Clerk production secret: ' clerk
    echo
    [[ -n "$clerk" ]] || exit 1
    create_secret CLERK_SECRET_KEY "$clerk"
    unset clerk
fi
if ! exists MASTER_PASSWORD; then
    create_secret MASTER_PASSWORD "$(openssl rand -hex 24)"
fi
aws cloudformation deploy --stack-name "$stack-registry" --template-file infra/registry.yaml \
    --no-fail-on-empty-changeset
repo=$(output "$stack-registry" Repository)
tag=$(openssl rand -hex 10)
aws ecr get-login-password | docker login --username AWS --password-stdin "${repo%%/*}"
for target in api ingest; do
    docker buildx build --platform linux/arm64 --provenance=false --sbom=false \
        --target "$target" --push -t "$repo:$target-$tag" .
done
deploy_app "$schedule_state"
host=$(output "$stack" Host)
batch=$(output "$stack" Batch)
bucket=$(output "$stack" Bucket)
endpoint=$(output "$stack" Endpoint)
master=$(secret MASTER_PASSWORD)
create_url() {
    local name=$1 user=$2 password=$3
    if exists "$name"; then
        local current
        current=$(secret "$name")
        [[ $current == "postgresql+asyncpg://$user:"*"@$host:5432/platinumgold" ]] || {
            echo "Unexpected database target for $name" >&2
            exit 1
        }
    else
        create_secret "$name" "postgresql+asyncpg://$user:$password@$host:5432/platinumgold"
    fi
}
create_url INGEST_DATABASE_URL catalog_owner "$master"
unset master
create_url DATABASE_URL catalog_api "$(openssl rand -hex 24)"
invoke migrate
if [[ -n $snapshot ]]; then
    aws s3 cp "$snapshot" "s3://$bucket/items.json" --only-show-errors
fi
if [[ $schedule_state == DISABLED ]]; then
    invoke ingest
fi
curl --fail --retry 4 "$endpoint/health/ready"
if [[ $schedule_state == DISABLED ]]; then
    deploy_app ENABLED
fi
printf '\n%s\n' "$endpoint"
