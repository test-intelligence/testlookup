# Deep Investigation API

[Documentation home](../../README.md) · [Regeneration](../../maintainers/maintenance.md)

Generated from tracked source by `scripts/generate_reference.py`. Do not edit by hand. What the checks cover is recorded in [verification](../../maintainers/verification.md).

## GET `/api/v1/deep-investigate/defects/pending-review`

List Pending Defects

List defects awaiting approval in the caller's projects (QA Lead+, paginated).

``require_role(QA_LEAD)`` gates by ROLE, not by project membership, and this
query previously had no project filter at all — so a QA lead of one project
received the titles, components and owner teams of pending defects belonging
to every OTHER project on the deployment.

``get_accessible_project_ids()`` returning ``None`` means ADMIN, who is
legitimately unscoped; the defect was that non-admins were unscoped too.
``defects.project_id`` is indexed (``ix_defects_project_id``), so the schema
already anticipated this filter.

DEF-06: ``{items, total, page, page_size}``. ``total`` is a COUNT over the
same scope, not the page length, so the Inbox badge never reads
``min(n, page_size)``. ``project_id`` pins one project (400 malformed, 403
not accessible); soft-deleted projects' defects never wait for anyone.

Source: [backend/app/routers/deep_investigation.py:739](../../../backend/app/routers/deep_investigation.py#L739).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
page: int=Query(1, ge=1, description='Page number'), page_size: int=Query(50, ge=1, le=100, description='Items per page'), project_id: Optional[str]=Query(None, description="Only this project's queue (must be accessible)"), current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_pending_defects_api_v1_deep_investigate_defects_pending_review_get",
  "parameters": [
    {
      "description": "Page number",
      "in": "query",
      "name": "page",
      "required": false,
      "schema": {
        "default": 1,
        "description": "Page number",
        "minimum": 1,
        "title": "Page",
        "type": "integer"
      }
    },
    {
      "description": "Items per page",
      "in": "query",
      "name": "page_size",
      "required": false,
      "schema": {
        "default": 50,
        "description": "Items per page",
        "maximum": 100,
        "minimum": 1,
        "title": "Page Size",
        "type": "integer"
      }
    },
    {
      "description": "Only this project's queue (must be accessible)",
      "in": "query",
      "name": "project_id",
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
        "description": "Only this project's queue (must be accessible)",
        "title": "Project Id"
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
            "$ref": "#/components/schemas/PendingDefectList"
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

## POST `/api/v1/deep-investigate/defects/{defect_id}/review`

Review Defect

Approve or reject a defect that is pending review (QA Lead+ only).

Approve (DEF-06): the approval is committed FIRST, so a slow or failing
Jira never undoes it. Then, when a Jira project key was given at
promotion, the ticket is filed ON this defect (or linked to the open issue
already filed for the same failure) and committed; offline it says so.
``defect.promoted`` (ledger + webhook) covers cluster promotions only, the
webhook after the last commit.

Reject (D-11): the defect is also closed as ``INVALID`` with the reason in
the activity ledger, so a rejected suggestion stops blocking the gate.

The two rules for quarantine approvals hold here too, each off by default:
``GOVERNANCE_REQUIRES_INTERACTIVE_SESSION`` refuses an API key, and
``QUARANTINE_APPROVER_MUST_DIFFER`` refuses an approval by the person who
raised the defect.

Source: [backend/app/routers/deep_investigation.py:536](../../../backend/app/routers/deep_investigation.py#L536).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `governance_by_a_person`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
defect_id: uuid.UUID, body: DefectApprovalRequest, current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='This deployment requires a defect to be approved by someone other than the person who raised it (QUARANTINE_APPROVER_MUST_DIFFER).')
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Defect not found or not in pending_review status.')
HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="action must be 'approve' or 'reject'")
HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Rejection reason is required.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "review_defect_api_v1_deep_investigate_defects__defect_id__review_post",
  "parameters": [
    {
      "in": "path",
      "name": "defect_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Defect Id",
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
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/DefectApprovalRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/DefectApprovalResponse"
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

## GET `/api/v1/deep-investigate/history`

Get Deep History

Per run of ONE project, its latest deep pipeline (VIEWER may read).

Source: [backend/app/routers/deep_investigation.py:267](../../../backend/app/routers/deep_investigation.py#L267).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[str]=Query(None), page: int=Query(1, ge=1), size: int=Query(HISTORY_SIZE_DEFAULT, ge=1, le=HISTORY_SIZE_MAX), current_user: User=Depends(get_current_active_user), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=HISTORY_NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_deep_history_api_v1_deep_investigate_history_get",
  "parameters": [
    {
      "in": "query",
      "name": "project_id",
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
        "title": "Project Id"
      }
    },
    {
      "in": "query",
      "name": "page",
      "required": false,
      "schema": {
        "default": 1,
        "minimum": 1,
        "title": "Page",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "size",
      "required": false,
      "schema": {
        "default": 10,
        "maximum": 50,
        "minimum": 1,
        "title": "Size",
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
            "$ref": "#/components/schemas/DeepHistoryResponse"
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

## POST `/api/v1/deep-investigate/{run_id}`

Trigger Deep Investigation

Trigger the deep investigation pipeline for a completed test run.
Uses workflow_type="deep" which adds failure clustering, flaky sentinel,
test health analysis, and release risk on top of the standard 5-stage pipeline.

Source: [backend/app/routers/deep_investigation.py:126](../../../backend/app/routers/deep_investigation.py#L126).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, body: TriggerDeepRequest, current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), _: User=Depends(require_run_access()), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Test run not found')
HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=RUN_CONFIG_DEEP_ONLY)
HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail='The analysis queue is unavailable, so the investigation was not started. Check that the worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "trigger_deep_investigation_api_v1_deep_investigate__run_id__post",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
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
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/TriggerDeepRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/TriggerDeepResponse"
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

## GET `/api/v1/deep-investigate/{run_id}/clusters`

Get Failure Clusters

Return semantic failure clusters for a test run.

Source: [backend/app/routers/deep_investigation.py:321](../../../backend/app/routers/deep_investigation.py#L321).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, current_user: User=Depends(require_run_access()), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_failure_clusters_api_v1_deep_investigate__run_id__clusters_get",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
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
            "items": {
              "$ref": "#/components/schemas/ClusterResponse"
            },
            "title": "Response Get Failure Clusters Api V1 Deep Investigate  Run Id  Clusters Get",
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

## GET `/api/v1/deep-investigate/{run_id}/clusters/ranked`

Get Ranked Clusters

Return failure clusters ranked by impact score for triage prioritization.

Source: [backend/app/routers/deep_investigation.py:465](../../../backend/app/routers/deep_investigation.py#L465).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, current_user: User=Depends(require_run_access()), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_ranked_clusters_api_v1_deep_investigate__run_id__clusters_ranked_get",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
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
{'items': [], 'total': 0, 'truncated': False}
{'items': ranked, 'total': total, 'truncated': total > len(ranked)}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/deep-investigate/{run_id}/clusters/{cluster_id}/defect-candidate`

Get Cluster Defect Candidate

Get a pre-assembled defect candidate for a failure cluster.

Source: [backend/app/routers/deep_investigation.py:385](../../../backend/app/routers/deep_investigation.py#L385).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, cluster_id: str, current_user: User=Depends(require_run_access()), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_cluster_defect_candidate_api_v1_deep_investigate__run_id__clusters__cluster_id__defect_candidate_get",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "cluster_id",
      "required": true,
      "schema": {
        "title": "Cluster Id",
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
            "$ref": "#/components/schemas/DefectCandidateResponse"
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

## GET `/api/v1/deep-investigate/{run_id}/clusters/{cluster_id}/duplicate-check`

Check Cluster Duplicate

Check if a cluster likely duplicates an existing open defect.
Returns duplicate info without creating anything.
P3-9: Business logic extracted to cluster_service.

Source: [backend/app/routers/deep_investigation.py:513](../../../backend/app/routers/deep_investigation.py#L513).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, cluster_id: str, current_user: User=Depends(require_run_access()), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "check_cluster_duplicate_api_v1_deep_investigate__run_id__clusters__cluster_id__duplicate_check_get",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "cluster_id",
      "required": true,
      "schema": {
        "title": "Cluster Id",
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
await check_duplicate(str(run_id), cluster_id, db)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/deep-investigate/{run_id}/clusters/{cluster_id}/promote`

Promote Cluster To Defect

Promote a failure cluster to a defect record (optionally with Jira ticket).

Source: [backend/app/routers/deep_investigation.py:403](../../../backend/app/routers/deep_investigation.py#L403).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, cluster_id: str, body: DefectPromotionRequest, current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), db: AsyncSession=Depends(get_db), _: User=Depends(require_run_access())
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Test run not found')
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "promote_cluster_to_defect_api_v1_deep_investigate__run_id__clusters__cluster_id__promote_post",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "cluster_id",
      "required": true,
      "schema": {
        "title": "Cluster Id",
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
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/DefectPromotionRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/DefectPromotionResponse"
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

## GET `/api/v1/deep-investigate/{run_id}/estimate`

Get Deep Estimate

The measured time / cost of a deep run of this configuration, and the server's gate.

The gate is DATA here (``gate.allowed``), never a 422: the page decides
whether to offer Run from it.

Source: [backend/app/routers/deep_investigation.py:296](../../../backend/app/routers/deep_investigation.py#L296).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, selected_failures: Optional[int]=Query(None, ge=1), max_failures_analyzed: Optional[int]=Query(None, ge=1), model_tier: Optional[str]=Query(None), evidence_sources: Optional[list[str]]=Query(None), _: User=Depends(require_run_access()), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_deep_estimate_api_v1_deep_investigate__run_id__estimate_get",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "selected_failures",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "minimum": 1,
            "type": "integer"
          },
          {
            "type": "null"
          }
        ],
        "title": "Selected Failures"
      }
    },
    {
      "in": "query",
      "name": "max_failures_analyzed",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "minimum": 1,
            "type": "integer"
          },
          {
            "type": "null"
          }
        ],
        "title": "Max Failures Analyzed"
      }
    },
    {
      "in": "query",
      "name": "model_tier",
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
        "title": "Model Tier"
      }
    },
    {
      "in": "query",
      "name": "evidence_sources",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "items": {
              "type": "string"
            },
            "type": "array"
          },
          {
            "type": "null"
          }
        ],
        "title": "Evidence Sources"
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
            "$ref": "#/components/schemas/DeepEstimateResponse"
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

## GET `/api/v1/deep-investigate/{run_id}/findings`

Get Deep Findings

Return deep investigation findings per failure cluster for a test run.

Source: [backend/app/routers/deep_investigation.py:349](../../../backend/app/routers/deep_investigation.py#L349).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, current_user: User=Depends(require_run_access()), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_deep_findings_api_v1_deep_investigate__run_id__findings_get",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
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
            "items": {
              "$ref": "#/components/schemas/DeepFindingResponse"
            },
            "title": "Response Get Deep Findings Api V1 Deep Investigate  Run Id  Findings Get",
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

## GET `/api/v1/deep-investigate/{run_id}/pre-scan`

Get Deep Pre Scan

The run's failing results grouped by error signature (offline; no ChromaDB).

Source: [backend/app/routers/deep_investigation.py:284](../../../backend/app/routers/deep_investigation.py#L284).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_run_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
run_id: uuid.UUID, limit: int=Query(PRESCAN_LIMIT_DEFAULT, ge=1, le=PRESCAN_LIMIT_MAX), _: User=Depends(require_run_access()), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_deep_pre_scan_api_v1_deep_investigate__run_id__pre_scan_get",
  "parameters": [
    {
      "in": "path",
      "name": "run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 10,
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
            "$ref": "#/components/schemas/DeepPreScanResponse"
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
