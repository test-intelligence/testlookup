# Admin Maintenance API

[Documentation home](../../README.md) · [Regeneration](../../maintainers/maintenance.md)

Generated from tracked source by `scripts/generate_reference.py`. Do not edit by hand. What the checks cover is recorded in [verification](../../maintainers/verification.md).

## GET `/api/v1/admin/maintenance/ai-cache`

Read Ai Cache Stats

The AI similarity cache's health, and what the pre-M15 shared collection holds.

Re-audit M15, code review: ``legacy_unscoped_documents`` -- entries written
to the old collection every tenant shared, which may belong to any tenant --
was computed by ``get_semantic_cache_stats`` and returned by nothing, so
the signal to purge that collection could not be seen. Instance admins
only: the counts span tenants. A cache that cannot be read is a 503, never
a page of zeros.

Source: [backend/app/routers/admin_maintenance.py:624](../../../backend/app/routers/admin_maintenance.py#L624).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail={'message': 'The AI similarity cache could not be read. That is not the same as an empty cache.', 'hint': 'ChromaDB is optional. If this deployment does not run it, there is no AI similarity cache and nothing to purge.', **stats})
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "read_ai_cache_stats_api_v1_admin_maintenance_ai_cache_get",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
stats
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/admin/maintenance/audit-integrity`

Get Audit Integrity

What the last check of the audit records against their signed checkpoints found (TM-4 A4).

``running``: a check is at work now. ``last``: the newest finished one, with every stretch of each audit
table that no longer matches. Reads only; ``POST /audit-integrity/check`` starts a new one.

Source: [backend/app/routers/admin_maintenance.py:475](../../../backend/app/routers/admin_maintenance.py#L475).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_audit_integrity_api_v1_admin_maintenance_audit_integrity_get",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/AuditIntegrityRead"
          }
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

## POST `/api/v1/admin/maintenance/audit-integrity/check`

Trigger Audit Integrity Check

Check every audit record against the signed checkpoints, in the worker. Reads the records only.

While a check is at work the answer describes that one and no second one starts.

Source: [backend/app/routers/admin_maintenance.py:490](../../../backend/app/routers/admin_maintenance.py#L490).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the check was not started. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_audit_integrity_check_api_v1_admin_maintenance_audit_integrity_check_post",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/AuditIntegrityRead"
          }
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

## POST `/api/v1/admin/maintenance/backfill-placeholder-test-cases`

Trigger Placeholder Backfill

Fire ``worker.tasks.backfill_placeholder_test_cases`` immediately.

Synthesizes placeholder ``TestCase`` rows for every historical
``TestRun`` where ``failed_tests + broken_tests > 0`` but no
``test_cases`` exist (the Phase 4.5 live-stream buffer-eviction
scenario). Beat schedule fires this hourly at :10 — use this
endpoint right after a deploy if you don't want to wait.

Idempotent — subsequent calls produce zero rows once the first run
has filled the gaps. Returns the Celery task id so the caller can
correlate with worker logs.

Source: [backend/app/routers/admin_maintenance.py:76](../../../backend/app/routers/admin_maintenance.py#L76).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
max_runs_per_project: int=500, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_placeholder_backfill_api_v1_admin_maintenance_backfill_placeholder_test_cases_post",
  "parameters": [
    {
      "in": "query",
      "name": "max_runs_per_project",
      "required": false,
      "schema": {
        "default": 500,
        "title": "Max Runs Per Project",
        "type": "integer"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'queued': True, 'task_id': result.id, 'task_name': 'backfill_placeholder_test_cases', 'actor_user_id': str(current_user.id), 'note': 'Synthesizing placeholder rows for runs whose live-stream buffer was evicted before persistence. Re-run ``backfill-unassigned-failures`` (also under this prefix) once this finishes to assign the new rows to QA Leads.'}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/backfill-requirements`

Trigger Requirement Backfill

Give every requirement key that test cases already link a record (TM-7, TM-9 B4).

One record per key and project, with the title of its oldest link; the
links then point to it. No requirement count changes. With ``dry_run`` (the
default) nothing is queued and nothing is written: the answer says how many
links have no record yet.

Idempotent and safe to stop: a link with a record is never selected again.
Nothing waits for this. A key it has not reached works as before, and gets
its record when somebody adds it or links it again.

Source: [backend/app/routers/admin_maintenance.py:307](../../../backend/app/routers/admin_maintenance.py#L307).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
dry_run: bool=True, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_requirement_backfill_api_v1_admin_maintenance_backfill_requirements_post",
  "parameters": [
    {
      "in": "query",
      "name": "dry_run",
      "required": false,
      "schema": {
        "default": true,
        "title": "Dry Run",
        "type": "boolean"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'queued': False, 'dry_run': True, **counts}
{'queued': True, 'dry_run': False, 'task_id': result.id, 'task_name': 'backfill_requirements', 'actor_user_id': str(current_user.id), **counts}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/backfill-test-plan-baselines`

Trigger Test Plan Baseline Backfill

Give every test plan from before plan history its first version (TM-3 V1).

A plan created before migration 0284 has no history row. The task writes
one per plan, from the plan as it stands (``change_type`` ``baseline``),
in batches of 500. With ``dry_run`` (the default) nothing is queued and
nothing is written: the answer says how many plans have no history yet.

Idempotent and safe to stop: a plan with a version is never selected
again, and a plan the task has not reached gets the same row just before
its next change.

Source: [backend/app/routers/admin_maintenance.py:190](../../../backend/app/routers/admin_maintenance.py#L190).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
dry_run: bool=True, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_test_plan_baseline_backfill_api_v1_admin_maintenance_backfill_test_plan_baselines_post",
  "parameters": [
    {
      "in": "query",
      "name": "dry_run",
      "required": false,
      "schema": {
        "default": true,
        "title": "Dry Run",
        "type": "boolean"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'queued': False, 'dry_run': True, **counts}
{'queued': True, 'dry_run': False, 'task_id': result.id, 'task_name': 'backfill_test_plan_baselines', 'actor_user_id': str(current_user.id), **counts}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/backfill-test-plan-runs`

Trigger Test Plan Run Backfill

Put the plan results recorded before test plan runs into runs (TM-5, TM-9 B1).

A plan with results gets one run named "Imported results", with every
result its audit trail holds. The plan itself reads as before. With
``dry_run`` (the default) nothing is queued and nothing is written: the
answer says how many plans and recorded results are waiting.

Idempotent and safe to stop: a result is imported once, and the task goes
on where it stopped. A plan it has not reached is imported just before its
next result. ``GET /data-backfills`` shows the report.

Source: [backend/app/routers/admin_maintenance.py:360](../../../backend/app/routers/admin_maintenance.py#L360).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
dry_run: bool=True, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_test_plan_run_backfill_api_v1_admin_maintenance_backfill_test_plan_runs_post",
  "parameters": [
    {
      "in": "query",
      "name": "dry_run",
      "required": false,
      "schema": {
        "default": true,
        "title": "Dry Run",
        "type": "boolean"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'queued': False, 'dry_run': True, **counts}
{'queued': True, 'dry_run': False, 'task_id': result.id, 'task_name': 'backfill_test_plan_runs', 'actor_user_id': str(current_user.id), **counts}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/backfill-test-strategy-baselines`

Trigger Test Strategy Baseline Backfill

Give every test strategy from before strategy history its first version (TM-3 V2).

A strategy created before migration 0285 has no history row. The task
writes one per strategy, from the strategy as it stands (``change_type``
``baseline``), in batches of 500. With ``dry_run`` (the default) nothing is
queued and nothing is written: the answer says how many strategies have no
history yet.

Idempotent and safe to stop: a strategy with a version is never selected
again, and one the task has not reached gets the same row just before its
next change.

Source: [backend/app/routers/admin_maintenance.py:248](../../../backend/app/routers/admin_maintenance.py#L248).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
dry_run: bool=True, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_test_strategy_baseline_backfill_api_v1_admin_maintenance_backfill_test_strategy_baselines_post",
  "parameters": [
    {
      "in": "query",
      "name": "dry_run",
      "required": false,
      "schema": {
        "default": true,
        "title": "Dry Run",
        "type": "boolean"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'queued': False, 'dry_run': True, **counts}
{'queued': True, 'dry_run': False, 'task_id': result.id, 'task_name': 'backfill_test_strategy_baselines', 'actor_user_id': str(current_user.id), **counts}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/backfill-unassigned-failures`

Trigger Unassigned Failures Backfill

Fire ``worker.tasks.backfill_unassigned_failures`` immediately.

Pass 1 provisions a default QA-lead user on every project missing
one (see ``default_qa_lead_service``). Pass 2 walks recent
FAILED/BROKEN ``TestCase`` rows whose ``assigned_to_user_id`` is
NULL and runs the suite-owner resolver across them. The result is
that ``/my-failures`` populates without having to wait for the
next 15-minute beat tick.

Idempotent — only writes to NULL rows, only provisions missing
leads, never over-writes a manual reassignment.

Source: [backend/app/routers/admin_maintenance.py:136](../../../backend/app/routers/admin_maintenance.py#L136).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
max_runs_per_project: int=200, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_unassigned_failures_backfill_api_v1_admin_maintenance_backfill_unassigned_failures_post",
  "parameters": [
    {
      "in": "query",
      "name": "max_runs_per_project",
      "required": false,
      "schema": {
        "default": 200,
        "title": "Max Runs Per Project",
        "type": "integer"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'queued': True, 'task_id': result.id, 'task_name': 'backfill_unassigned_failures', 'actor_user_id': str(current_user.id)}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/admin/maintenance/data-backfills`

List Data Backfills

Backfills and nightly comparisons with their reports, newest first. ``name`` narrows to one.

Backfills: ``test_plan_runs``, ``test_plan_history``, ``test_strategy_history``, ``requirements``.
Comparisons: ``test_plan_run_parity``, ``test_plan_history_parity``, ``test_strategy_history_parity``,
``requirement_parity``.

Source: [backend/app/routers/admin_maintenance.py:411](../../../backend/app/routers/admin_maintenance.py#L411).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
name: Optional[str]=Query(None, max_length=80), limit: int=Query(20, ge=1, le=50), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_data_backfills_api_v1_admin_maintenance_data_backfills_get",
  "parameters": [
    {
      "in": "query",
      "name": "name",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 80,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Name"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 20,
        "maximum": 50,
        "minimum": 1,
        "title": "Limit",
        "type": "integer"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "items": {
              "$ref": "#/components/schemas/DataBackfillResponse"
            },
            "title": "Response List Data Backfills Api V1 Admin Maintenance Data Backfills Get",
            "type": "array"
          }
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

## GET `/api/v1/admin/maintenance/data-upgrades`

List Data Upgrades

What an upgrade left to bring into the newer tables, per kind of data (TM-9).

For each kind: how many records there are, how many the backfill has not reached, its newest backfill and its
newest comparison of old and new. ``running``: a backfill is at work now; ``stopped``: one was cut off, and
starting it again goes on where it was.

Source: [backend/app/routers/admin_maintenance.py:431](../../../backend/app/routers/admin_maintenance.py#L431).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_data_upgrades_api_v1_admin_maintenance_data_upgrades_get",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "items": {
              "$ref": "#/components/schemas/DataUpgradeRead"
            },
            "title": "Response List Data Upgrades Api V1 Admin Maintenance Data Upgrades Get",
            "type": "array"
          }
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

## POST `/api/v1/admin/maintenance/data-upgrades/check`

Trigger Data Upgrade Check

Compare the older test management data with the newer tables now, instead of tonight at 04:40 UTC.

Reads only, apart from the four answers it stores. ``GET /data-upgrades`` shows them.

Source: [backend/app/routers/admin_maintenance.py:447](../../../backend/app/routers/admin_maintenance.py#L447).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_data_upgrade_check_api_v1_admin_maintenance_data_upgrades_check_post",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'queued': True, 'task_id': result.id, 'task_name': 'check_test_management_data'}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/admin/maintenance/dlq`

Read Dead Letters

Newest entries of both dead-letter stores (re-audit M2).

Both stores were write-only: ``/health/ingestion`` counted one and nothing
counted the other, so an operator could learn that work had permanently
failed, but never what. Instance admins only -- the entries are
cross-tenant (run and project ids, error text, sanitized event payloads).
A store that cannot be read is a 503, never an empty list.

Source: [backend/app/routers/admin_maintenance.py:570](../../../backend/app/routers/admin_maintenance.py#L570).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
limit: int=Query(50, ge=1, le=500), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The dead-letter stores could not be read (Redis unavailable). That is not the same as having no failures.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "read_dead_letters_api_v1_admin_maintenance_dlq_get",
  "parameters": [
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 50,
        "maximum": 500,
        "minimum": 1,
        "title": "Limit",
        "type": "integer"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'limit': limit, 'sources': {'persist_live_session': {'count': await get_dlq_count('persist_live_session'), 'entries': persist}, 'stream': {'count': await get_stream_dlq_count(), 'entries': stream}}}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/drain-active-live-sessions`

Trigger Drain Active Sessions

Fire ``worker.tasks.drain_active_live_sessions`` immediately.

Normally runs every 30s. Useful when an operator wants to confirm
the drain is functional after a deploy without waiting for the
next tick.

Source: [backend/app/routers/admin_maintenance.py:529](../../../backend/app/routers/admin_maintenance.py#L529).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=503, detail='The task queue is unavailable, so the task was not queued. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_drain_active_sessions_api_v1_admin_maintenance_drain_active_live_sessions_post",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'queued': True, 'task_id': result.id, 'task_name': 'drain_active_live_sessions', 'actor_user_id': str(current_user.id)}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/outbox/dismiss`

Dismiss Failed Outbox Operations

Mark failed post-ingestion work as not to be run again.

A requeue sends the notifications and starts the AI pipelines of runs that
may be months old. This keeps each row as ``failed``, takes it out of the
failed-work metric and its alert, and out of what a requeue matches. It takes
the filters of ``/outbox/requeue``, is a dry run unless ``dry_run`` is false,
and writes the reason to the access audit log.

Source: [backend/app/routers/admin_maintenance.py:807](../../../backend/app/routers/admin_maintenance.py#L807).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
body: OutboxDismissRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "dismiss_failed_outbox_operations_api_v1_admin_maintenance_outbox_dismiss_post",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/OutboxDismissRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'operation': body.operation, 'dry_run': body.dry_run, 'matched': len(rows), 'dismissed': done, 'rows': rows}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/outbox/requeue`

Requeue Failed Outbox Operations

Put failed post-ingestion work back in the run outbox (re-audit N23).

A finished run's follow-up work -- notifications, the completion webhook,
suite comparisons, the AI pipeline -- is published from a durable outbox,
and an intent that keeps failing is marked ``failed`` and never retried.
Until N23 every ``agent_pipeline`` intent failed that way with
``broker_TypeError``, so the fix alone would not have analysed one of those
runs. List them with this call (it is a dry run unless ``dry_run`` is
false), then requeue them in slices of at most 500, oldest first. Each
requeued ``agent_pipeline`` intent starts one AI pipeline.

Requeue a stranded N27 intent only after its pipeline is marked failed: a
pipeline left ``running`` refuses the retry until the stale-pipeline reaper
(every 10 minutes, after 30) has failed it.

Source: [backend/app/routers/admin_maintenance.py:717](../../../backend/app/routers/admin_maintenance.py#L717).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
body: OutboxRequeueRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "requeue_failed_outbox_operations_api_v1_admin_maintenance_outbox_requeue_post",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/OutboxRequeueRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'operation': body.operation, 'dry_run': body.dry_run, 'matched': len(rows), 'requeued': 0 if body.dry_run else len(rows), 'rows': rows}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/admin/maintenance/suite-membership-cutover`

Cut Over Suite Membership

Stop writing (and reading) the legacy suite-membership tables: turn ``suite_membership_legacy_writes`` OFF.

Refused (409, fixed sentences, never an exception text) when it is already
off, while a fresh comparison is running, or unless the SAME readiness the
history GET shows says ``cutover_ready`` (seven clean UTC days). Under the
flag service's own lock the row is re-read, so two clicks make one change.
The flag's ``settings_audit_log`` row (actor + reason, no names in the
reason) is the record; ONE commit; then the flag cache is dropped and every
project's analytics epoch is bumped (the coverage map's ``needs_review``
source changes) — best effort, a Redis error is logged by TYPE and never
fails the POST. The body is ignored. Reversible until F-W25-2: turning the
flag back ON at /settings/feature-flags resumes legacy reads and writes.

Source: [backend/app/routers/admin_maintenance.py:1037](../../../backend/app/routers/admin_maintenance.py#L1037).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=409, detail=suite_cutover.ALREADY_CUT_OVER_SENTENCE)
HTTPException(status_code=409, detail=suite_cutover.COMPARISON_RUNNING_SENTENCE)
HTTPException(status_code=409, detail=suite_cutover.NOT_READY_SENTENCE.format(streak=streak, required=parity_vocab.REQUIRED_CLEAN_DAYS))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "cut_over_suite_membership_api_v1_admin_maintenance_suite_membership_cutover_post",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/SuiteParityCutoverResult"
          }
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

## GET `/api/v1/admin/maintenance/suite-membership-parity`

Read Suite Membership Parity

The comparisons started in the last 14 UTC days (newest first) and the clean-day streak.

``cutover_ready`` is true on the 7th consecutive UTC day whose LAST finished
comparison is clean. A day with no finished comparison breaks the streak
(absence is not health); today without one does not, until it is over. An
empty ``runs`` list means no comparison has run yet — never "0 differences".

W25d: ``cutover`` is the derived cut-over state. After a cutover the window
ENDS at ``cutover.cut_over_at`` (the 14 UTC days ending on that date, runs
started before it), so the evidence stays readable and the dates after the
cutover never read as missed days. Before it the answer is today's.

Source: [backend/app/routers/admin_maintenance.py:898](../../../backend/app/routers/admin_maintenance.py#L898).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "read_suite_membership_parity_api_v1_admin_maintenance_suite_membership_parity_get",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/SuiteParityHistory"
          }
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

## POST `/api/v1/admin/maintenance/suite-membership-parity`

Trigger Suite Membership Parity

"Compare now": enqueue one read-only comparison on the worker.

409 once cut over (W25d: the old tables are no longer written, so the
comparison is retired — checked first). 409 while a comparison started less
than ``RUN_STALE_MINUTES`` ago is still running (read before enqueueing;
the runner's unique claim is the real guard). 503 when the broker refuses
the task — its exception TYPE is logged, never echoed.

Source: [backend/app/routers/admin_maintenance.py:995](../../../backend/app/routers/admin_maintenance.py#L995).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=409, detail=parity_vocab.ALREADY_RUNNING_SENTENCE)
HTTPException(status_code=409, detail=suite_cutover.COMPARISON_RETIRED_SENTENCE)
HTTPException(status_code=503, detail=parity_vocab.DISPATCH_FAILED_SENTENCE)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_suite_membership_parity_api_v1_admin_maintenance_suite_membership_parity_post",
  "parameters": [
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "additionalProperties": true,
            "title": "Response Trigger Suite Membership Parity Api V1 Admin Maintenance Suite Membership Parity Post",
            "type": "object"
          }
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```

## GET `/api/v1/admin/maintenance/suite-membership-parity/{parity_run_id}`

Read Suite Membership Parity Run

One comparison: its counts per reason, the projects with differences and the sample.

Project names are resolved at read time (None for a project deleted since).

Source: [backend/app/routers/admin_maintenance.py:936](../../../backend/app/routers/admin_maintenance.py#L936).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
parity_run_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail=parity_vocab.NOT_FOUND_SENTENCE)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "read_suite_membership_parity_run_api_v1_admin_maintenance_suite_membership_parity__parity_run_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "parity_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Parity Run Id",
        "type": "string"
      }
    },
    {
      "in": "header",
      "name": "X-API-Key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Api-Key"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/SuiteParityRunDetail"
          }
        }
      },
      "description": "Successful Response"
    },
    "422": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/HTTPValidationError"
          }
        }
      },
      "description": "Validation Error"
    }
  },
  "security": [
    {
      "JWT": []
    }
  ]
}
```
