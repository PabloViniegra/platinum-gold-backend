# AWS deployment

## GitHub Actions

The workflow in [ci.yml](../.github/workflows/ci.yml) runs quality and PostgreSQL
checks on pull requests, pushes to `main` and manual runs. Only a successful
push or manual run on `main` can start the deployment job. New pushes wait for
an active deployment to finish.

Before the first push, configure the [GitHub OIDC provider in AWS](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws)
with issuer `https://token.actions.githubusercontent.com` and audience
`sts.amazonaws.com`. This repository uses immutable subject IDs. The deployment
role must trust the provider for `sts:AssumeRoleWithWebIdentity` with these
conditions under `StringEquals`.

```json
{
  "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
  "token.actions.githubusercontent.com:sub": "repo:PabloViniegra@57683831/platinum-gold-backend@1346681508:ref:refs/heads/main"
}
```

Create the customer-managed policy `PlatinumGoldRuntimeBoundary` before the
first deployment in a new account. All three application roles use it as their
permissions boundary. It must allow Lambda VPC networking and CloudWatch logs,
reading project parameters and the catalog snapshot, and invoking the ingestion
function. The role policies further restrict these permissions per workload.

Scope the deployment role to managing the `platinum-gold-registry` and
`platinum-gold` CloudFormation stacks and their resources in the two templates.
The script uses the caller's permissions for CloudFormation, including creation
and passing of the application roles. It also needs ECR login and push, SSM
parameter access under `/platinum-gold/`, access to the initial S3 object,
list and object access to the catalog bucket, and invocation of the batch Lambda.
Keep changes to `main` restricted to trusted maintainers.

Store the production Clerk secret in SSM as a Standard SecureString named
`/platinum-gold/CLERK_SECRET_KEY`. Set these **repository variables** under
Settings → Secrets and variables → Actions → Variables. Keep credentials and
signed URLs out of variables and the repository.

| Variable | Value |
|---|---|
| `AWS_ROLE_ARN` | Required deployment role ARN |
| `AWS_INITIAL_SNAPSHOT_URI` | Private `s3://bucket/key` for the first import, required until the stack has its own `items.json` |
| `AWS_REGION` | Optional, defaults to `eu-west-1` |
| `AWS_INGEST_SCHEDULE` | Optional Scheduler expression, defaults to daily at 04:00 UTC |

CI runs `bash infra/deploy.sh --ci` without prompts. It validates the initial
catalog before provisioning, migrates the database, ingests the snapshot and
checks readiness before enabling the schedule. Subsequent deployments keep
the managed S3 object and run migrations and readiness checks. A retry with
the stack's schedule still disabled repeats ingestion from the managed object.
After correcting a failed run, use **Run workflow** on `main` to retry.

## Local deployment

Run from the repository root with AWS CLI v2 authenticated to the intended
account, Bash, OpenSSL, Docker Buildx and uv. The script creates billable
resources in eu-west-1 by default. Confirm the account and region first.
Use a complete, validated export of the source catalog. This process imports
items and dataset metadata using the existing upsert contract. It does not
copy other PostgreSQL tables, change DNS or tear down the old service.

```bash
AWS_REGION=eu-west-1 bash infra/deploy.sh /absolute/path/to/items.json
```

The first run prompts privately for the production Clerk secret unless
`/platinum-gold/CLERK_SECRET_KEY` already exists. The script generates database
passwords and stores them and both connection URLs as Standard SecureString
parameters under `/platinum-gold/`. Keep shell tracing disabled. The API reads
only its own URL and the Clerk secret at cold start. Redeploy after rotation.
The batch owner applies Alembic migrations and grants the API role read access
to the catalog and write access to transient quota counters.

The registry stack holds immutable API and ingestion tags. The application
stack uses private dual-stack subnets, an IPv6 egress-only gateway and no NAT.
SSM, S3 and Clerk must remain reachable on IPv6. Incoming requests go through
CloudFront with signed origin access to the IAM-protected Function URL.
RDS runs PostgreSQL 17 on a single db.t4g.micro with 20 GiB encrypted gp3,
one day of automated backups and no Performance Insights. Single-AZ maintenance
or failures may interrupt the service. CloudWatch keeps logs for seven days.
Allow for usage charges including storage, requests, logs and transfer.

## Batch and verification

The local deployment disables scheduling, migrates, uploads the supplied snapshot
as private `items.json`, invokes ingestion and checks readiness before enabling
the daily 04:00 UTC run. Set `SCHEDULE` to override the Scheduler expression.
If a step fails, inspect CloudWatch and stack events before retrying. Scheduling
may still be disabled. The timeout is 840 seconds per invocation.

Use the stack outputs `Bucket`, `Batch` and `Endpoint` in the same AWS region.
To publish a replacement between deployments, validate it locally and upload
it to the same key. To run immediately, invoke the batch and check that the
response metadata has no `FunctionError`.

```bash
aws cloudformation describe-stacks --stack-name platinum-gold --query 'Stacks[0].Outputs'
aws s3 cp /absolute/path/to/items.json "s3://$BUCKET/items.json"
aws lambda invoke --function-name "$BATCH" --cli-read-timeout 900 \
  --cli-binary-format raw-in-base64-out --payload '{"action":"ingest"}' /dev/null
```

Before moving traffic, verify readiness and compare the item count and dataset
version with the export. Repeat the same authorized GET twice at one edge
location and check for a CloudFront hit. An omitted or invalid key must fail
even after that hit. Verify random results are uncached and unsigned access to
the Function URL fails. A revocation can take 30 seconds to propagate.

Keep the previous origin available until verification completes. To roll back,
restore traffic there and disable the schedule. Restore the prior image tags
through the application stack only with a compatible schema. Recover lost data
from a database snapshot. Replaying a previous S3 version does not remove new
items. Review retained ECR images, S3 versions, SSM parameters and final RDS
snapshots when retiring stacks. Retained storage can incur charges.
