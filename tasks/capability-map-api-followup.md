# Capability Map: API follow-up hardening

| Module id | Responsibility | Depends on |
|---|---|---|
| `auth-abuse-protection` | Limit presented API keys before Clerk verification; require Clerk configuration in production; fail closed on Redis rate-limit failure in production | — |
| `conditional-item-response` | Add private conditional GET support to `GET /v1/items/{item_id}` | Existing item response contract |

Implementation order: `auth-abuse-protection`, then `conditional-item-response`.
The modules are independently testable.
