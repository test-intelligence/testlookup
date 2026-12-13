# Flaky Quarantine API

[Documentation home](../../README.md) · [Regeneration](../../maintainers/maintenance.md)

Generated from tracked source by `scripts/generate_reference.py`. Do not edit by hand. What the checks cover is recorded in [verification](../../maintainers/verification.md).

## GET `/api/v1/projects/{project_id}/quarantine/manifest`

Get Quarantine Manifest

CI-consumable manifest of currently-effective quarantines.

Returns only tests whose quarantine is active right now (QUARANTINED,
RECHECK_SCHEDULED, RE_QUARANTINED) — released / rejected / expired rows
and un-reviewed proposals are excluded. Each entry carries the identity
tuple a CI-side matcher needs: ``fingerprint`` (primary), plus
``test_name`` / ``suite_name`` / ``class_name`` for name-based fallback.

Sends a content-hash ``ETag`` and honours ``If-None-Match`` with 304 so
CI can poll cheaply. Empty when the ``flaky_auto_quarantine`` feature
flag is off (quarantine isn't enforced anywhere in that state).

Source: [backend/app/routers/flaky_quarantine.py:436](../../../backend/app/routers/flaky_quarantine.py#L436).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID, response: Response, if_none_match: Optional[str]=Header(None, alias='If-None-Match'), db: AsyncSession=Depends(get_db), _: User=Depends(require_project_access())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_quarantine_manifest_api_v1_projects__project_id__quarantine_manifest_get",
  "parameters": [
    {
      "in": "path",
      "name": "project_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Project Id",
        "type": "string"
      }
    },
    {
      "in": "header",
      "name": "If-None-Match",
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
        "title": "If-None-Match"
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
            "$ref": "#/components/schemas/QuarantineManifestResponse"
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

## GET `/api/v1/projects/{project_id}/quarantine/policy`

Get Quarantine Lifecycle Policy

The project's quarantine lifecycle policy. A missing row means the
code defaults apply (SLA 14d, no auto-defect, no auto-promote, promote
after 20 passes, detection floor 20% over 10 runs).

Source: [backend/app/routers/flaky_quarantine.py:525](../../../backend/app/routers/flaky_quarantine.py#L525).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID, db: AsyncSession=Depends(get_db), _: User=Depends(require_project_access())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_quarantine_lifecycle_policy_api_v1_projects__project_id__quarantine_policy_get",
  "parameters": [
    {
      "in": "path",
      "name": "project_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Project Id",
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
            "$ref": "#/components/schemas/QuarantineLifecyclePolicyResponse"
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

## PUT `/api/v1/projects/{project_id}/quarantine/policy`

Update Quarantine Lifecycle Policy

Create or replace the project's quarantine lifecycle policy.
QA_LEAD+ — flaky policy ownership is a QA Lead decision.

W09 FLK-02: records ``quarantine_policy.updated`` on this session
(committed with the policy) when a field changed or the PUT created the
project's row; a PUT that changes nothing on an existing row records
nothing. ``before`` is the stored row, or the effective defaults.

Source: [backend/app/routers/flaky_quarantine.py:564](../../../backend/app/routers/flaky_quarantine.py#L564).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID, payload: QuarantineLifecyclePolicyUpdate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)), _: User=Depends(require_project_access())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_quarantine_lifecycle_policy_api_v1_projects__project_id__quarantine_policy_put",
  "parameters": [
    {
      "in": "path",
      "name": "project_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Project Id",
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
          "$ref": "#/components/schemas/QuarantineLifecyclePolicyUpdate"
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
            "$ref": "#/components/schemas/QuarantineLifecyclePolicyResponse"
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

## GET `/api/v1/quarantine`

List Quarantine Requests

List quarantine requests visible to the caller.

The body stays a bare list, newest first, cut at ``limit`` (at most 500).
The number of requests matching the filters is the ``X-Total-Count``
header, so a caller can tell a full page from the whole list.

Non-admin callers see only projects they're members of. Admins see
everything. The ``status_filter`` parameter accepts any value from
``FlakyQuarantineStatus``.

Source: [backend/app/routers/flaky_quarantine.py:134](../../../backend/app/routers/flaky_quarantine.py#L134).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, status_filter: Optional[str]=None, live_only: bool=False, limit: int=200, response: Response=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail='status_filter must be one of ' + ', '.join((s.value for s in FlakyQuarantineStatus)) + '.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_quarantine_requests_api_v1_quarantine_get",
  "parameters": [
    {
      "in": "query",
      "name": "project_id",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "format": "uuid",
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
      "name": "status_filter",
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
        "title": "Status Filter"
      }
    },
    {
      "in": "query",
      "name": "live_only",
      "required": false,
      "schema": {
        "default": false,
        "title": "Live Only",
        "type": "boolean"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 200,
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
              "$ref": "#/components/schemas/FlakyQuarantineRead"
            },
            "title": "Response List Quarantine Requests Api V1 Quarantine Get",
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

## POST `/api/v1/quarantine`

Create Proposal

Manually propose a test for quarantine. QA_LEAD+ only.

Source: [backend/app/routers/flaky_quarantine.py:297](../../../backend/app/routers/flaky_quarantine.py#L297).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: QuarantineProposeRequest, current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Flaky auto-quarantine is disabled. Ask an admin to enable the 'flaky_auto_quarantine' feature flag.")
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_proposal_api_v1_quarantine_post",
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
          "$ref": "#/components/schemas/QuarantineProposeRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "201": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/FlakyQuarantineRead"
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

## POST `/api/v1/quarantine/promote-ready`

Promote Ready Quarantines

Atomically release one browser-approved batch of ready quarantines.

Source: [backend/app/routers/flaky_quarantine.py:234](../../../backend/app/routers/flaky_quarantine.py#L234).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
body: PromoteReadyRequest, current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)), db: AsyncSession=Depends(get_db), mcp_approval_id: uuid.UUID=Header(..., alias=mcp_approvals.EXECUTION_HEADER)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "promote_ready_quarantines_api_v1_quarantine_promote_ready_post",
  "parameters": [
    {
      "in": "header",
      "name": "X-MCP-Write-Approval",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "X-Mcp-Write-Approval",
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
          "$ref": "#/components/schemas/PromoteReadyRequest"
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
{'released_count': len(rows), 'results': [{'request_id': str(row.id), 'test_name': row.test_name, 'fingerprint': row.test_fingerprint, 'status': row.status, 'released': True} for row in rows]}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/quarantine/stats`

Get Quarantine Stats

Return status counts for the UI header.

Source: [backend/app/routers/flaky_quarantine.py:194](../../../backend/app/routers/flaky_quarantine.py#L194).

Dependency chain: `OAuth2PasswordBearer`, `analytics_scope.<locals>.dependency`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
scope: AnalyticsScope=Depends(analytics_scope(_STATS_SCOPE)), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_quarantine_stats_api_v1_quarantine_stats_get",
  "parameters": [
    {
      "description": "One project (single-valued). Omit for every project you can read.",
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
        "description": "One project (single-valued). Omit for every project you can read.",
        "title": "Project Id"
      }
    },
    {
      "description": "Repeatable (OR, at most 20): a release UUID or 'unattributed' for runs no release claims.",
      "in": "query",
      "name": "release_id",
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
        "description": "Repeatable (OR, at most 20): a release UUID or 'unattributed' for runs no release claims.",
        "title": "Release Id"
      }
    },
    {
      "description": "Repeatable (OR, at most 50), 1-500 characters; matched case-insensitively on the effective suite.",
      "in": "query",
      "name": "suite_name",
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
        "description": "Repeatable (OR, at most 50), 1-500 characters; matched case-insensitively on the effective suite.",
        "title": "Suite Name"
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
            "$ref": "#/components/schemas/QuarantineStatsResponse"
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

## GET `/api/v1/quarantine/{request_id}`

Get Quarantine Request



Source: [backend/app/routers/flaky_quarantine.py:280](../../../backend/app/routers/flaky_quarantine.py#L280).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
request_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Quarantine request not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_quarantine_request_api_v1_quarantine__request_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "request_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Request Id",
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
            "$ref": "#/components/schemas/FlakyQuarantineRead"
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

## POST `/api/v1/quarantine/{request_id}/approve`

Approve Quarantine



Source: [backend/app/routers/flaky_quarantine.py:335](../../../backend/app/routers/flaky_quarantine.py#L335).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `governance_by_a_person`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
request_id: uuid.UUID, payload: QuarantineDecisionRequest, current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)), db: AsyncSession=Depends(get_db), mcp_approval_id: Annotated[Optional[uuid.UUID], Header(alias=mcp_approvals.EXECUTION_HEADER)]=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=403, detail='This deployment requires a quarantine to be approved by someone other than the person who proposed it (QUARANTINE_APPROVER_MUST_DIFFER).')
HTTPException(status_code=404, detail='Quarantine request not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "approve_quarantine_api_v1_quarantine__request_id__approve_post",
  "parameters": [
    {
      "in": "path",
      "name": "request_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Request Id",
        "type": "string"
      }
    },
    {
      "in": "header",
      "name": "X-MCP-Write-Approval",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "format": "uuid",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Mcp-Write-Approval"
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
          "$ref": "#/components/schemas/QuarantineDecisionRequest"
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
            "$ref": "#/components/schemas/FlakyQuarantineRead"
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

## POST `/api/v1/quarantine/{request_id}/reject`

Reject Quarantine



Source: [backend/app/routers/flaky_quarantine.py:379](../../../backend/app/routers/flaky_quarantine.py#L379).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
request_id: uuid.UUID, payload: QuarantineDecisionRequest, current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)), db: AsyncSession=Depends(get_db), mcp_approval_id: Annotated[Optional[uuid.UUID], Header(alias=mcp_approvals.EXECUTION_HEADER)]=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Quarantine request not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "reject_quarantine_api_v1_quarantine__request_id__reject_post",
  "parameters": [
    {
      "in": "path",
      "name": "request_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Request Id",
        "type": "string"
      }
    },
    {
      "in": "header",
      "name": "X-MCP-Write-Approval",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "format": "uuid",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Mcp-Write-Approval"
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
          "$ref": "#/components/schemas/QuarantineDecisionRequest"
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
            "$ref": "#/components/schemas/FlakyQuarantineRead"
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

## POST `/api/v1/quarantine/{request_id}/release`

Release Quarantine



Source: [backend/app/routers/flaky_quarantine.py:631](../../../backend/app/routers/flaky_quarantine.py#L631).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
request_id: uuid.UUID, payload: QuarantineDecisionRequest, current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)), db: AsyncSession=Depends(get_db), mcp_approval_id: Annotated[Optional[uuid.UUID], Header(alias=mcp_approvals.EXECUTION_HEADER)]=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Quarantine request not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "release_quarantine_api_v1_quarantine__request_id__release_post",
  "parameters": [
    {
      "in": "path",
      "name": "request_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Request Id",
        "type": "string"
      }
    },
    {
      "in": "header",
      "name": "X-MCP-Write-Approval",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "format": "uuid",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Mcp-Write-Approval"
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
          "$ref": "#/components/schemas/QuarantineDecisionRequest"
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
            "$ref": "#/components/schemas/FlakyQuarantineRead"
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
