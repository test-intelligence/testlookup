# Test Management API

[Documentation home](../../README.md) · [Regeneration](../../maintainers/maintenance.md)

Generated from tracked source by `scripts/generate_reference.py`. Do not edit by hand. What the checks cover is recorded in [verification](../../maintainers/verification.md).

## GET `/api/v1/test-management-downloads/{job_id}`

Download Case Export By Ticket

Stream the export the ticket opens, as the credentialed download does, plus ``Referrer-Policy:
no-referrer``. Every refusal is the 404 ``LINK_GONE`` text; a storage fault before the first byte is a 502
text. Writes one audit row (the account the ticket was issued to) before the first byte.

Source: [backend/app/routers/test_case_export_jobs.py:469](../../../backend/app/routers/test_case_export_jobs.py#L469).

Dependency chain: `get_db`, `require_case_export_ticket.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
job_id: uuid.UUID, request: Request, db: AsyncSession=Depends(get_db), job: TestCaseExportJob=Depends(require_case_export_ticket())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "download_case_export_by_ticket_api_v1_test_management_downloads__job_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "job_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Job Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "ticket",
      "required": true,
      "schema": {
        "maxLength": 128,
        "minLength": 16,
        "title": "Ticket",
        "type": "string"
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
  }
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_plain(vocab.sentence('file_unreadable'), status.HTTP_502_BAD_GATEWAY)
response
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/audit`

Get Audit Log

The audit trail, newest first, with the old and new values of every change.

Read it by page (``page`` and ``size``) or from one answer's
``next_cursor`` to the next, which never repeats or skips a row while new
ones are written. ``subject_name`` is what the row is about today, and
``link_kind`` / ``link_id`` where the Test cases page opens it; all three
are empty for something that no longer exists.

Source: [backend/app/routers/test_management_audit.py:54](../../../backend/app/routers/test_management_audit.py#L54).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, entity_type: str | None=None, action: Optional[List[str]]=Query(None), actor_id: Optional[uuid.UUID]=None, entity_id: Optional[uuid.UUID]=None, created_from: Optional[datetime]=Query(None, alias='from'), created_to: Optional[datetime]=Query(None, alias='to'), page: int=Query(1, ge=1), size: int=Query(50, ge=1, le=200), cursor: Optional[str]=Query(None, max_length=300, description='`next_cursor` of the answer before: the rows that follow it. `page` is not read with it.'), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_audit_log_api_v1_test_management_audit_get",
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
      "name": "entity_type",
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
        "title": "Entity Type"
      }
    },
    {
      "in": "query",
      "name": "action",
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
        "title": "Action"
      }
    },
    {
      "in": "query",
      "name": "actor_id",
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
        "title": "Actor Id"
      }
    },
    {
      "in": "query",
      "name": "entity_id",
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
        "title": "Entity Id"
      }
    },
    {
      "in": "query",
      "name": "from",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "format": "date-time",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "From"
      }
    },
    {
      "in": "query",
      "name": "to",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "format": "date-time",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "To"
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
        "default": 50,
        "maximum": 200,
        "minimum": 1,
        "title": "Size",
        "type": "integer"
      }
    },
    {
      "description": "`next_cursor` of the answer before: the rows that follow it. `page` is not read with it.",
      "in": "query",
      "name": "cursor",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 300,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "description": "`next_cursor` of the answer before: the rows that follow it. `page` is not read with it.",
        "title": "Cursor"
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
            "$ref": "#/components/schemas/AuditLogListResponse"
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

## GET `/api/v1/test-management/audit/export`

Export Audit Log

The filtered audit trail of ONE project as ``csv`` or ``json`` (``QA_LEAD`` or higher).

The file's manifest (row count, SHA-256 of the entries, the newest signed
checkpoint) is in the JSON document, with the deployment's signature over
it, and in ``X-Audit-Export-*`` headers for either format. More than 50,000
matching entries is a 422 ``export_too_large`` with the count, never a
shortened file: ``POST /case-exports/audit`` writes it in the background.
The download is recorded before it is sent.

Source: [backend/app/routers/test_management_audit.py:124](../../../backend/app/routers/test_management_audit.py#L124).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, format: str=Query('csv'), entity_type: str | None=None, action: Optional[List[str]]=Query(None), actor_id: Optional[uuid.UUID]=None, entity_id: Optional[uuid.UUID]=None, created_from: Optional[datetime]=Query(None, alias='from'), created_to: Optional[datetime]=Query(None, alias='to'), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=export.AUDIT_EXPORT_FORMAT_INVALID)
HTTPException(status_code=422, detail=export.AUDIT_EXPORT_NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_audit_log_api_v1_test_management_audit_export_get",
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
      "name": "format",
      "required": false,
      "schema": {
        "default": "csv",
        "title": "Format",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "entity_type",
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
        "title": "Entity Type"
      }
    },
    {
      "in": "query",
      "name": "action",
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
        "title": "Action"
      }
    },
    {
      "in": "query",
      "name": "actor_id",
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
        "title": "Actor Id"
      }
    },
    {
      "in": "query",
      "name": "entity_id",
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
        "title": "Entity Id"
      }
    },
    {
      "in": "query",
      "name": "from",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "format": "date-time",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "From"
      }
    },
    {
      "in": "query",
      "name": "to",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "format": "date-time",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "To"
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
Response(content=body, media_type=export.MEDIA_TYPES[fmt], headers={'Content-Disposition': f'attachment; filename=test-management-audit.{fmt}', **export.headers(file.manifest)})
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/baselines`

List Test Baselines

The project's baselines, newest first; ``release_id`` keeps those of one release.

Source: [backend/app/routers/test_management_baselines.py:59](../../../backend/app/routers/test_management_baselines.py#L59).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, release_id: Optional[uuid.UUID]=None, page: int=Query(1, ge=1), size: int=Query(20, ge=1, le=vocab.PAGE_SIZE_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=vocab.NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_baselines_api_v1_test_management_baselines_get",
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
      "name": "release_id",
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
        "title": "Release Id"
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
        "default": 20,
        "maximum": 200,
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
            "$ref": "#/components/schemas/TestBaselineListResponse"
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

## POST `/api/v1/test-management/baselines`

Create Test Baseline

Freeze the cases the source selects, each at one version: a pinned plan item at its pinned
version, any other case at its current one.

422 when nothing matches or more than 20,000 cases do; 409 when the name is
taken, ``supersedes_id`` names a baseline that was already replaced, or the
cases are no longer those of ``expected_digest``; 403 ``signature_required``
when the project requires a ``signature`` and none was sent.

Source: [backend/app/routers/test_management_baselines.py:91](../../../backend/app/routers/test_management_baselines.py#L91).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestBaselineCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), request: Request=None
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_test_baseline_api_v1_test_management_baselines_post",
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
          "$ref": "#/components/schemas/TestBaselineCreate"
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
            "$ref": "#/components/schemas/TestBaselineDetailResponse"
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

## GET `/api/v1/test-management/baselines/compare`

Compare Test Baselines

What differs from one baseline to another: cases added, removed and at another version.

``change`` keeps one kind (``added``, ``removed``, ``changed`` or
``unchanged``); without it the page lists every difference. For a changed
case, ``GET /cases/{id}/diff?from=&to=`` says what changed in it.

Source: [backend/app/routers/test_management_baselines.py:123](../../../backend/app/routers/test_management_baselines.py#L123).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
from_id: uuid.UUID=Query(..., alias='from'), to_id: uuid.UUID=Query(..., alias='to'), change: Optional[str]=None, page: int=Query(1, ge=1), size: int=Query(50, ge=1, le=vocab.PAGE_SIZE_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "compare_test_baselines_api_v1_test_management_baselines_compare_get",
  "parameters": [
    {
      "in": "query",
      "name": "from",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "From",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "to",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "To",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "change",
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
        "title": "Change"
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
        "default": 50,
        "maximum": 200,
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
            "$ref": "#/components/schemas/TestBaselineCompareResponse"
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

## POST `/api/v1/test-management/baselines/preview`

Preview Test Baseline

How many cases a baseline taken now would hold, by status. Saves nothing.

Source: [backend/app/routers/test_management_baselines.py:78](../../../backend/app/routers/test_management_baselines.py#L78).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestBaselinePreviewRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "preview_test_baseline_api_v1_test_management_baselines_preview_post",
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
          "$ref": "#/components/schemas/TestBaselinePreviewRequest"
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
            "$ref": "#/components/schemas/TestBaselinePreviewResponse"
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

## DELETE `/api/v1/test-management/baselines/{baseline_id}`

Delete Test Baseline

Delete a baseline, with a reason. The audit trail keeps its name, size, digest and the reason.

Source: [backend/app/routers/test_management_baselines.py:172](../../../backend/app/routers/test_management_baselines.py#L172).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_baseline_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
baseline_id: uuid.UUID, payload: TestBaselineDelete, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD)), baseline: TestBaseline=Depends(require_baseline_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_test_baseline_api_v1_test_management_baselines__baseline_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "baseline_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Baseline Id",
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
          "$ref": "#/components/schemas/TestBaselineDelete"
        }
      }
    },
    "required": true
  },
  "responses": {
    "204": {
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

## GET `/api/v1/test-management/baselines/{baseline_id}`

Get Test Baseline

One baseline, how many of its cases changed since, and whether its content still matches its digest.

Source: [backend/app/routers/test_management_baselines.py:144](../../../backend/app/routers/test_management_baselines.py#L144).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_baseline_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
baseline_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), baseline: TestBaseline=Depends(require_baseline_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_baseline_api_v1_test_management_baselines__baseline_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "baseline_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Baseline Id",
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
            "$ref": "#/components/schemas/TestBaselineDetailResponse"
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

## GET `/api/v1/test-management/baselines/{baseline_id}/export`

Export Test Baseline

A baseline's cases: one row each with the frozen version, how it read and what became of it since.

``format`` is ``csv``, ``xlsx`` or ``json``; the JSON document also carries
the baseline's name, release, source and content digest.

Source: [backend/app/routers/test_management_data_exports.py:254](../../../backend/app/routers/test_management_data_exports.py#L254).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_baseline_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
baseline_id: uuid.UUID, format: str=Query('csv'), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), baseline: TestBaseline=Depends(require_baseline_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_baseline_api_v1_test_management_baselines__baseline_id__export_get",
  "parameters": [
    {
      "in": "path",
      "name": "baseline_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Baseline Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "format",
      "required": false,
      "schema": {
        "default": "csv",
        "title": "Format",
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
await _send(db, table, fmt, action=download_audit.TEST_BASELINE_DOWNLOADED, project_id=baseline.project_id, actor=current_user, subject=f'baseline:{baseline.id}')
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/baselines/{baseline_id}/items`

List Test Baseline Items

The frozen cases by title, each with its frozen version and the live case's version and status.

Source: [backend/app/routers/test_management_baselines.py:155](../../../backend/app/routers/test_management_baselines.py#L155).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_baseline_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
baseline_id: uuid.UUID, search: Optional[str]=Query(None, max_length=200), state: Optional[str]=None, page: int=Query(1, ge=1), size: int=Query(50, ge=1, le=vocab.PAGE_SIZE_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), baseline: TestBaseline=Depends(require_baseline_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_baseline_items_api_v1_test_management_baselines__baseline_id__items_get",
  "parameters": [
    {
      "in": "path",
      "name": "baseline_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Baseline Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "search",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 200,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Search"
      }
    },
    {
      "in": "query",
      "name": "state",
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
        "title": "State"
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
        "default": 50,
        "maximum": 200,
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
            "$ref": "#/components/schemas/TestBaselineItemListResponse"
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

## GET `/api/v1/test-management/baselines/{baseline_id}/signatures`

List Test Baseline Signatures

The electronic signature the baseline was created with, if there is one.

Source: [backend/app/routers/test_management_signatures.py:85](../../../backend/app/routers/test_management_signatures.py#L85).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_baseline_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
baseline_id: uuid.UUID, limit: Limit=vocab.LIST_LIMIT, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), baseline: TestBaseline=Depends(require_baseline_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_baseline_signatures_api_v1_test_management_baselines__baseline_id__signatures_get",
  "parameters": [
    {
      "in": "path",
      "name": "baseline_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Baseline Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 50,
        "maximum": 200,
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
              "$ref": "#/components/schemas/TestSignatureResponse"
            },
            "title": "Response List Test Baseline Signatures Api V1 Test Management Baselines  Baseline Id  Signatures Get",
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

## GET `/api/v1/test-management/case-exports`

List Case Exports

This account's ten newest background exports of the project, newest first.

Source: [backend/app/routers/test_case_export_jobs.py:274](../../../backend/app/routers/test_case_export_jobs.py#L274).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_case_exports_api_v1_test_management_case_exports_get",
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
            "$ref": "#/components/schemas/CaseExportJobList"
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

## POST `/api/v1/test-management/case-exports/audit`

Start Audit Trail Export

Export the audit entries the filters of ``GET /audit`` select, in the background (``QA_LEAD`` or higher;
``csv`` or ``json``). The file is the one ``GET /audit/export`` writes, for up to 100,000 entries, and the
finished export answers its ``manifest``. The refusals of ``POST /case-exports/cases``.

Source: [backend/app/routers/test_case_export_jobs.py:236](../../../backend/app/routers/test_case_export_jobs.py#L236).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: AuditTrailExportRequest, project_id: Optional[uuid.UUID]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "start_audit_trail_export_api_v1_test_management_case_exports_audit_post",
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
          "$ref": "#/components/schemas/AuditTrailExportRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/CaseExportJobRead"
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

## POST `/api/v1/test-management/case-exports/cases`

Start Case Export

Export the cases the list's filters select, in the background (``xlsx-v2``, ``csv`` or ``json``).

Open to every member of the project, like the direct export (the role is stated, as every write route's
is: ``VIEWER``, the lowest). 409 ``export_running`` while this account
has another export of the project in progress; 422 ``job_too_large`` above 100,000 cases.

Source: [backend/app/routers/test_case_export_jobs.py:199](../../../backend/app/routers/test_case_export_jobs.py#L199).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: CaseExportRequest, project_id: Optional[uuid.UUID]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.VIEWER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "start_case_export_api_v1_test_management_case_exports_cases_post",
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
          "$ref": "#/components/schemas/CaseExportRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/CaseExportJobRead"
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

## POST `/api/v1/test-management/case-exports/history`

Start Case History Export

Export every saved version of the cases the list's filters select, in the background (``QA_LEAD`` or
higher; ``csv``, ``xlsx`` or ``json``). The refusals of ``POST /case-exports/cases``, counted in versions.

Open to an API key limited to one project, for that project only, like the direct export
(``GET /cases/history/export``).

Source: [backend/app/routers/test_case_export_jobs.py:218](../../../backend/app/routers/test_case_export_jobs.py#L218).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: CaseExportRequest, project_id: Optional[uuid.UUID]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "start_case_history_export_api_v1_test_management_case_exports_history_post",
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
          "$ref": "#/components/schemas/CaseExportRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/CaseExportJobRead"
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

## GET `/api/v1/test-management/case-exports/{job_id}`

Get Case Export

One background export: its status, and its size and file name once it has succeeded.

Source: [backend/app/routers/test_case_export_jobs.py:288](../../../backend/app/routers/test_case_export_jobs.py#L288).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_export_job.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
job: TestCaseExportJob=Depends(require_case_export_job())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_case_export_api_v1_test_management_case_exports__job_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "job_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Job Id",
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
            "$ref": "#/components/schemas/CaseExportJobRead"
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

## GET `/api/v1/test-management/case-exports/{job_id}/download`

Download Case Export

The export's file, for a client that sends its credential. 409 while it is not ready or after it failed,
410 once it has expired, 502 when the stored file cannot be read.

Source: [backend/app/routers/test_case_export_jobs.py:345](../../../backend/app/routers/test_case_export_jobs.py#L345).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_export_job.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), job: TestCaseExportJob=Depends(require_case_export_job())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "download_case_export_api_v1_test_management_case_exports__job_id__download_get",
  "parameters": [
    {
      "in": "path",
      "name": "job_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Job Id",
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
response
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/test-management/case-exports/{job_id}/download-ticket`

Issue Case Export Download Ticket

A single-use ticket for ``GET /api/v1/test-management-downloads/{job_id}``. Refuses exactly as the
download does; 503 ``ticket_unavailable`` when the ticket store cannot be reached.

Source: [backend/app/routers/test_case_export_jobs.py:367](../../../backend/app/routers/test_case_export_jobs.py#L367).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_export_job.<locals>._check`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
response: Response, current_user: User=Depends(require_role(UserRole.VIEWER)), job: TestCaseExportJob=Depends(require_case_export_job())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "issue_case_export_download_ticket_api_v1_test_management_case_exports__job_id__download_ticket_post",
  "parameters": [
    {
      "in": "path",
      "name": "job_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Job Id",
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
            "$ref": "#/components/schemas/CaseExportDownloadTicket"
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

## GET `/api/v1/test-management/case-fields`

List Case Fields

The project's own test case fields in the forms' order, removed ones included.

Source: [backend/app/routers/test_management_fields.py:53](../../../backend/app/routers/test_management_fields.py#L53).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), usage: bool=Query(False, description='Also count the test cases that have a value of each field.'), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_case_fields_api_v1_test_management_case_fields_get",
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
      "description": "Also count the test cases that have a value of each field.",
      "in": "query",
      "name": "usage",
      "required": false,
      "schema": {
        "default": false,
        "description": "Also count the test cases that have a value of each field.",
        "title": "Usage",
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
          "schema": {
            "$ref": "#/components/schemas/TestCaseFieldListResponse"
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

## POST `/api/v1/test-management/case-fields`

Create Case Field

Add a field: text, number, date, single_choice, multi_choice or user. At most 30 in use.

A ``required`` field asks for a value when a case is created. The cases
there are stay as they are.

Source: [backend/app/routers/test_management_fields.py:66](../../../backend/app/routers/test_management_fields.py#L66).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseFieldCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_case_field_api_v1_test_management_case_fields_post",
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
          "$ref": "#/components/schemas/TestCaseFieldCreate"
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
            "$ref": "#/components/schemas/TestCaseFieldResponse"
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

## PUT `/api/v1/test-management/case-fields/order`

Order Case Fields

Set the order the forms show the fields in: every field in use, once.

Source: [backend/app/routers/test_management_fields.py:88](../../../backend/app/routers/test_management_fields.py#L88).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseFieldOrderRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "order_case_fields_api_v1_test_management_case_fields_order_put",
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
          "$ref": "#/components/schemas/TestCaseFieldOrderRequest"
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
            "$ref": "#/components/schemas/TestCaseFieldListResponse"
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

## DELETE `/api/v1/test-management/case-fields/{field_id}`

Delete Case Field

Take a field out of the forms, filters and exports.

A field no saved version has a value of is deleted. Any other is kept as
removed: the values stay in the cases' history, and it can be brought back.

Source: [backend/app/routers/test_management_fields.py:122](../../../backend/app/routers/test_management_fields.py#L122).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_field_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
field: TestCaseFieldDefinition=Depends(require_field_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_case_field_api_v1_test_management_case_fields__field_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "field_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Field Id",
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
            "$ref": "#/components/schemas/TestCaseFieldDeleteResponse"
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

## PATCH `/api/v1/test-management/case-fields/{field_id}`

Update Case Field

Rename a field, change its options, help text or whether it is required. ``removed: false`` brings one back.

No test case changes: a case keeps a value whose option is gone until
somebody edits it.

Source: [backend/app/routers/test_management_fields.py:103](../../../backend/app/routers/test_management_fields.py#L103).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_field_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseFieldUpdate, field: TestCaseFieldDefinition=Depends(require_field_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_case_field_api_v1_test_management_case_fields__field_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "field_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Field Id",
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
          "$ref": "#/components/schemas/TestCaseFieldUpdate"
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
            "$ref": "#/components/schemas/TestCaseFieldResponse"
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

## POST `/api/v1/test-management/case-files`

Upload Case File

Send one file for a test case: an image, a video, a PDF, a ZIP or a text file.

Save the test case with its id in ``file_ids``; a file that no test case names is removed after a day.
413 over the size limit, 422 for another type or when the malware scanner found something, 502 / 503 when
the storage or the scanner does not answer.

Source: [backend/app/routers/test_management_case_files.py:62](../../../backend/app/routers/test_management_case_files.py#L62).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID=Form(...), file: UploadFile=File(...), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "upload_case_file_api_v1_test_management_case_files_post",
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
      "multipart/form-data": {
        "schema": {
          "$ref": "#/components/schemas/Body_upload_case_file_api_v1_test_management_case_files_post"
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
            "$ref": "#/components/schemas/TestCaseFileResponse"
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

## GET `/api/v1/test-management/case-files/rules`

Get Case File Rules

The types and the size a file may have, and how many a test case takes.

Source: [backend/app/routers/test_management_case_files.py:50](../../../backend/app/routers/test_management_case_files.py#L50).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_case_file_rules_api_v1_test_management_case_files_rules_get",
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
            "$ref": "#/components/schemas/TestCaseFileRules"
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

## GET `/api/v1/test-management/case-files/{file_id}`

Download Case File

One file of a test case. 502 when the stored file cannot be read.

Source: [backend/app/routers/test_management_case_files.py:90](../../../backend/app/routers/test_management_case_files.py#L90).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_file_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
row: TestCaseFile=Depends(require_case_file_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "download_case_file_api_v1_test_management_case_files__file_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "file_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "File Id",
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

## GET `/api/v1/test-management/case-imports`

List Case Imports

The imports that changed a test case of the project, newest first, each with its latest undo.

``check`` is the caller's own check that is in progress or waits to be applied, so a page that was closed
can go on with it.

Source: [backend/app/routers/test_case_imports.py:252](../../../backend/app/routers/test_case_imports.py#L252).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID=Query(...), limit: int=Query(vocab.LIST_LIMIT_DEFAULT, ge=1, le=vocab.LIST_LIMIT_MAX), offset: int=Query(0, ge=0), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_case_imports_api_v1_test_management_case_imports_get",
  "parameters": [
    {
      "in": "query",
      "name": "project_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Project Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 20,
        "maximum": 100,
        "minimum": 1,
        "title": "Limit",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "offset",
      "required": false,
      "schema": {
        "default": 0,
        "minimum": 0,
        "title": "Offset",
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
            "$ref": "#/components/schemas/CaseImportList"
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

## POST `/api/v1/test-management/case-imports`

Start Case Import

Check a file of up to 50 MB and 50,000 rows in the background; no test case is written.

The columns, ``mode``, ``apply_status`` and ``mapping`` are those of ``POST /cases/import``;
the import that follows the check uses the same mapping. A Gherkin file can be at most 5 MB, and
the feature files of a ``.zip`` at most 20 MB together. An XML export of TestRail, Zephyr Scale or Xray and a
qTest workbook are read as there; an ``.xml`` file that is something else is refused at once (422).
The answer is the check. Read it until ``status`` is ``checked``, look at its
rows, then apply it. A check that nobody applies is removed after 24 hours.

Source: [backend/app/routers/test_case_imports.py:173](../../../backend/app/routers/test_case_imports.py#L173).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID=Query(...), mode: str=Query('create'), apply_status: bool=Query(False), file: UploadFile=File(...), mapping: Optional[str]=Form(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail=IMPORT_NOT_A_FILE)
HTTPException(status_code=422, detail=IMPORT_MODE_INVALID)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "start_case_import_api_v1_test_management_case_imports_post",
  "parameters": [
    {
      "in": "query",
      "name": "project_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Project Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "mode",
      "required": false,
      "schema": {
        "default": "create",
        "title": "Mode",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "apply_status",
      "required": false,
      "schema": {
        "default": false,
        "title": "Apply Status",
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
  "requestBody": {
    "content": {
      "multipart/form-data": {
        "schema": {
          "$ref": "#/components/schemas/Body_start_case_import_api_v1_test_management_case_imports_post"
        }
      }
    },
    "required": true
  },
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/CaseImportRead"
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

## GET `/api/v1/test-management/case-imports/{import_id}`

Get Case Import

One import or the caller's own check: how far it is, and what came of it.

Source: [backend/app/routers/test_case_imports.py:271](../../../backend/app/routers/test_case_imports.py#L271).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_import`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), job: TestCaseImport=Depends(require_case_import)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_case_import_api_v1_test_management_case_imports__import_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "import_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Import Id",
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
            "$ref": "#/components/schemas/CaseImportRead"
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

## POST `/api/v1/test-management/case-imports/{import_id}/apply`

Apply Case Import

Import the checked file. Each row is judged again as its turn comes, against the library as it is then.

Source: [backend/app/routers/test_case_imports.py:317](../../../backend/app/routers/test_case_imports.py#L317).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_import`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), job: TestCaseImport=Depends(require_case_import)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "apply_case_import_api_v1_test_management_case_imports__import_id__apply_post",
  "parameters": [
    {
      "in": "path",
      "name": "import_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Import Id",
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
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/CaseImportRead"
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

## POST `/api/v1/test-management/case-imports/{import_id}/cancel`

Cancel Case Import

Stop a check, an import or the undo of one. A running one stops after the rows it is on; what it did stays.

Source: [backend/app/routers/test_case_imports.py:336](../../../backend/app/routers/test_case_imports.py#L336).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_import`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), job: TestCaseImport=Depends(require_case_import)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "cancel_case_import_api_v1_test_management_case_imports__import_id__cancel_post",
  "parameters": [
    {
      "in": "path",
      "name": "import_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Import Id",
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
            "$ref": "#/components/schemas/CaseImportRead"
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

## GET `/api/v1/test-management/case-imports/{import_id}/report`

Download Case Import Report

The import's report as CSV: one line per row of the file, with why a row was left out.

Source: [backend/app/routers/test_case_imports.py:296](../../../backend/app/routers/test_case_imports.py#L296).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_import`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), job: TestCaseImport=Depends(require_case_import)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "download_case_import_report_api_v1_test_management_case_imports__import_id__report_get",
  "parameters": [
    {
      "in": "path",
      "name": "import_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Import Id",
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
Response(content=text.encode('utf-8'), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="import-report-{stem}.csv"'})
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/case-imports/{import_id}/rows`

Get Case Import Rows

What became of each row of the file, in its order; ``after`` is the last row number of the page before.

Source: [backend/app/routers/test_case_imports.py:280](../../../backend/app/routers/test_case_imports.py#L280).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_import`.

Declared Python handler arguments (includes exact role/guard options):

```python
outcome: Optional[str]=Query(None, max_length=20), after: int=Query(0, ge=0), limit: int=Query(vocab.ROWS_LIMIT_DEFAULT, ge=1, le=vocab.ROWS_LIMIT_MAX), db: AsyncSession=Depends(get_db), job: TestCaseImport=Depends(require_case_import)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_case_import_rows_api_v1_test_management_case_imports__import_id__rows_get",
  "parameters": [
    {
      "in": "path",
      "name": "import_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Import Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "outcome",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 20,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Outcome"
      }
    },
    {
      "in": "query",
      "name": "after",
      "required": false,
      "schema": {
        "default": 0,
        "minimum": 0,
        "title": "After",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 100,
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
          "schema": {
            "$ref": "#/components/schemas/CaseImportRows"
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

## POST `/api/v1/test-management/case-imports/{import_id}/undo`

Undo Case Import

Take an import back: the cases it created are deprecated and the cases it changed get their earlier version.

A case that was changed after the import stays as it is; the report says which. An undo that was
cancelled can be started again and goes on with the cases that are left.

Source: [backend/app/routers/test_case_imports.py:357](../../../backend/app/routers/test_case_imports.py#L357).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_import`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD)), job: TestCaseImport=Depends(require_case_import)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "undo_case_import_api_v1_test_management_case_imports__import_id__undo_post",
  "parameters": [
    {
      "in": "path",
      "name": "import_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Import Id",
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
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/CaseImportRead"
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

## GET `/api/v1/test-management/case-templates`

List Case Templates

The project's test case templates, by name.

Source: [backend/app/routers/test_management_fields.py:142](../../../backend/app/routers/test_management_fields.py#L142).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_case_templates_api_v1_test_management_case_templates_get",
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
            "$ref": "#/components/schemas/TestCaseTemplateListResponse"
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

## POST `/api/v1/test-management/case-templates`

Create Case Template

Add a template: what a new test case starts from. At most 50 per project.

Source: [backend/app/routers/test_management_fields.py:155](../../../backend/app/routers/test_management_fields.py#L155).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseTemplateCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_case_template_api_v1_test_management_case_templates_post",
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
          "$ref": "#/components/schemas/TestCaseTemplateCreate"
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
            "$ref": "#/components/schemas/TestCaseTemplateResponse"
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

## DELETE `/api/v1/test-management/case-templates/{template_id}`

Delete Case Template

Delete a template. The test cases made from it stay as they are.

Source: [backend/app/routers/test_management_fields.py:188](../../../backend/app/routers/test_management_fields.py#L188).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `require_template_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
template: TestCaseTemplate=Depends(require_template_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_case_template_api_v1_test_management_case_templates__template_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "template_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Template Id",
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
    "204": {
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

## PATCH `/api/v1/test-management/case-templates/{template_id}`

Update Case Template

Change a template. What is left out stays; ``custom_fields`` replaces all of its values.

Source: [backend/app/routers/test_management_fields.py:173](../../../backend/app/routers/test_management_fields.py#L173).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `require_template_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseTemplateUpdate, template: TestCaseTemplate=Depends(require_template_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_case_template_api_v1_test_management_case_templates__template_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "template_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Template Id",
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
          "$ref": "#/components/schemas/TestCaseTemplateUpdate"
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
            "$ref": "#/components/schemas/TestCaseTemplateResponse"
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

## GET `/api/v1/test-management/cases`

List Test Cases



Source: [backend/app/routers/test_management_cases.py:309](../../../backend/app/routers/test_management_cases.py#L309).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, status: Optional[List[TestCaseLifecycleState]]=Query(None), test_type: Optional[List[str]]=Query(None), priority: Optional[List[str]]=Query(None), feature_area: str | None=None, ai_generated: bool | None=None, search: str | None=None, suite_name: str | None=None, owner: Optional[str]=None, automation: Optional[str]=None, requirement: Optional[str]=Query(None, max_length=200), folder: Optional[str]=Query(None, max_length=40, description="A folder's id, or none for the cases that are in no folder. Needs project_id."), subfolders: bool=Query(True, description='With folder: also the cases in the folders below it.'), custom_field: Optional[List[str]]=Query(None, description="A custom field's key and a value, as browser:Chrome. Repeatable: one of the values of a field, and every field named. A number or a date also takes a range (1..5, 2026-01-01..), text is searched for, and nothing after the colon is no value. Needs project_id."), include_automation: bool=Query(False, description='When true, merge synthesised rows derived from per-run test_cases into the response so the Test Management page can surface automation-ingested tests alongside authored ones. Deduped by test_fingerprint — any fingerprint already linked to a managed_test_cases row is skipped.'), include_archived: bool=Query(False, description='Include archived authored cases when no exact status filter is set.'), page: int=Query(1, ge=1), size: int=Query(25, ge=1, le=200), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_cases_api_v1_test_management_cases_get",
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
      "name": "status",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "items": {
              "$ref": "#/components/schemas/TestCaseLifecycleState"
            },
            "type": "array"
          },
          {
            "type": "null"
          }
        ],
        "title": "Status"
      }
    },
    {
      "in": "query",
      "name": "test_type",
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
        "title": "Test Type"
      }
    },
    {
      "in": "query",
      "name": "priority",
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
        "title": "Priority"
      }
    },
    {
      "in": "query",
      "name": "feature_area",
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
        "title": "Feature Area"
      }
    },
    {
      "in": "query",
      "name": "ai_generated",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "boolean"
          },
          {
            "type": "null"
          }
        ],
        "title": "Ai Generated"
      }
    },
    {
      "in": "query",
      "name": "search",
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
        "title": "Search"
      }
    },
    {
      "in": "query",
      "name": "suite_name",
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
        "title": "Suite Name"
      }
    },
    {
      "in": "query",
      "name": "owner",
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
        "title": "Owner"
      }
    },
    {
      "in": "query",
      "name": "automation",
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
        "title": "Automation"
      }
    },
    {
      "in": "query",
      "name": "requirement",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 200,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Requirement"
      }
    },
    {
      "description": "A folder's id, or none for the cases that are in no folder. Needs project_id.",
      "in": "query",
      "name": "folder",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 40,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "description": "A folder's id, or none for the cases that are in no folder. Needs project_id.",
        "title": "Folder"
      }
    },
    {
      "description": "With folder: also the cases in the folders below it.",
      "in": "query",
      "name": "subfolders",
      "required": false,
      "schema": {
        "default": true,
        "description": "With folder: also the cases in the folders below it.",
        "title": "Subfolders",
        "type": "boolean"
      }
    },
    {
      "description": "A custom field's key and a value, as browser:Chrome. Repeatable: one of the values of a field, and every field named. A number or a date also takes a range (1..5, 2026-01-01..), text is searched for, and nothing after the colon is no value. Needs project_id.",
      "in": "query",
      "name": "custom_field",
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
        "description": "A custom field's key and a value, as browser:Chrome. Repeatable: one of the values of a field, and every field named. A number or a date also takes a range (1..5, 2026-01-01..), text is searched for, and nothing after the colon is no value. Needs project_id.",
        "title": "Custom Field"
      }
    },
    {
      "description": "When true, merge synthesised rows derived from per-run test_cases into the response so the Test Management page can surface automation-ingested tests alongside authored ones. Deduped by test_fingerprint — any fingerprint already linked to a managed_test_cases row is skipped.",
      "in": "query",
      "name": "include_automation",
      "required": false,
      "schema": {
        "default": false,
        "description": "When true, merge synthesised rows derived from per-run test_cases into the response so the Test Management page can surface automation-ingested tests alongside authored ones. Deduped by test_fingerprint — any fingerprint already linked to a managed_test_cases row is skipped.",
        "title": "Include Automation",
        "type": "boolean"
      }
    },
    {
      "description": "Include archived authored cases when no exact status filter is set.",
      "in": "query",
      "name": "include_archived",
      "required": false,
      "schema": {
        "default": false,
        "description": "Include archived authored cases when no exact status filter is set.",
        "title": "Include Archived",
        "type": "boolean"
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
        "default": 25,
        "maximum": 200,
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
            "$ref": "#/components/schemas/ManagedTestCaseListResponse"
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

## POST `/api/v1/test-management/cases`

Create Test Case



Source: [backend/app/routers/test_management_cases.py:500](../../../backend/app/routers/test_management_cases.py#L500).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: ManagedTestCaseCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), mcp_approval_id: ApprovalHeader=None
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_test_case_api_v1_test_management_cases_post",
  "parameters": [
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
          "$ref": "#/components/schemas/ManagedTestCaseCreate"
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
            "$ref": "#/components/schemas/ManagedTestCaseResponse"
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

## POST `/api/v1/test-management/cases/ai-coverage`

Ai Coverage Analysis



Source: [backend/app/routers/test_management_ai.py:122](../../../backend/app/routers/test_management_ai.py#L122).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: AICoverageAnalysisRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_coverage_analysis_api_v1_test_management_cases_ai_coverage_post",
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
          "$ref": "#/components/schemas/AICoverageAnalysisRequest"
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
            "$ref": "#/components/schemas/AICoverageAnalysisResponse"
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

## POST `/api/v1/test-management/cases/ai-generate`

Ai Generate Cases



Source: [backend/app/routers/test_management_ai.py:41](../../../backend/app/routers/test_management_ai.py#L41).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: AIGenerateTestCasesRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_generate_cases_api_v1_test_management_cases_ai_generate_post",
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
          "$ref": "#/components/schemas/AIGenerateTestCasesRequest"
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
            "$ref": "#/components/schemas/AIGenerateTestCasesResponse"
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

## POST `/api/v1/test-management/cases/ai-generate/async`

Ai Generate Cases Async



Source: [backend/app/routers/test_management_ai.py:85](../../../backend/app/routers/test_management_ai.py#L85).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: AIGenerateTestCasesRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_generate_cases_async_api_v1_test_management_cases_ai_generate_async_post",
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
          "$ref": "#/components/schemas/AIGenerateTestCasesRequest"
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
            "$ref": "#/components/schemas/AITaskEnqueueResponse"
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

## POST `/api/v1/test-management/cases/ai-missing/async`

Ai Missing Cases Async



Source: [backend/app/routers/test_management_ai.py:58](../../../backend/app/routers/test_management_ai.py#L58).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: CaseGapReviewRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_missing_cases_async_api_v1_test_management_cases_ai_missing_async_post",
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
          "$ref": "#/components/schemas/CaseGapReviewRequest"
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
            "$ref": "#/components/schemas/AITaskEnqueueResponse"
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

## POST `/api/v1/test-management/cases/ai-requirements/async`

Ai Requirements Async



Source: [backend/app/routers/test_management_ai.py:73](../../../backend/app/routers/test_management_ai.py#L73).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: CaseDescription, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_requirements_async_api_v1_test_management_cases_ai_requirements_async_post",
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
          "$ref": "#/components/schemas/CaseDescription"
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
            "$ref": "#/components/schemas/AITaskEnqueueResponse"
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

## GET `/api/v1/test-management/cases/ai-task/{task_id}`

Get Ai Task Status



Source: [backend/app/routers/test_management_ai.py:98](../../../backend/app/routers/test_management_ai.py#L98).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
task_id: str, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_ai_task_status_api_v1_test_management_cases_ai_task__task_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "task_id",
      "required": true,
      "schema": {
        "title": "Task Id",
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
            "$ref": "#/components/schemas/AITaskStatusResponse"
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

## POST `/api/v1/test-management/cases/bulk`

Bulk Edit Test Cases

Change the status, owner, priority, tags or suite of selected cases of ONE project.

The body's ``project_id`` is authorised FIRST (403 before anything is
loaded); ``case_ids`` are then loaded only within that project, so another
project's id is ``not_found`` in the per-case results, like an unknown one.
One 200 answers per case; a refused case never fails the request.

Source: [backend/app/routers/test_management_editing.py:47](../../../backend/app/routers/test_management_editing.py#L47).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseBulkRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "bulk_edit_test_cases_api_v1_test_management_cases_bulk_post",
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
          "$ref": "#/components/schemas/TestCaseBulkRequest"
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
            "$ref": "#/components/schemas/TestCaseBulkResponse"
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

## GET `/api/v1/test-management/cases/evidence-gaps`

Get Test Case Evidence Gaps



Source: [backend/app/routers/test_management_cases.py:545](../../../backend/app/routers/test_management_cases.py#L545).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
kind: str=Query(..., pattern=EVIDENCE_GAP_KIND_PATTERN), project_id: Optional[uuid.UUID]=Query(None), page: int=Query(1, ge=1), size: int=Query(25, ge=1, le=200), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_case_evidence_gaps_api_v1_test_management_cases_evidence_gaps_get",
  "parameters": [
    {
      "in": "query",
      "name": "kind",
      "required": true,
      "schema": {
        "pattern": "^(never_executed|automation_vanished|flaky_active|no_owner)$",
        "title": "Kind",
        "type": "string"
      }
    },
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
        "default": 25,
        "maximum": 200,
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
            "$ref": "#/components/schemas/EvidenceGapListResponse"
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

## GET `/api/v1/test-management/cases/export/excel`

Export Test Cases Excel

Export test cases to an Excel (.xlsx) file.

Honours the case list's filters (``status`` / ``test_type`` / ``priority``
repeatable, ``owner``, ``automation``, ``requirement``, ``folder``,
``suite_name``, ``ai_generated``, the list's search) and keeps its own
default of every status. Columns 1-18 are unchanged;
``ID``, ``Suite`` and ``Description`` are appended as 19-21 (an import
reads them back; prepending would renumber the pinned columns).

Holds at most 10,000 cases: more is ``422`` ``export_too_large`` (TM-2 E4;
``POST /case-exports/cases`` exports them in the background).

Source: [backend/app/routers/test_management_exports.py:101](../../../backend/app/routers/test_management_exports.py#L101).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, status: Optional[List[str]]=Query(None), test_type: Optional[List[str]]=Query(None), priority: Optional[List[str]]=Query(None), search: Optional[str]=None, owner: Optional[str]=None, automation: Optional[str]=None, requirement: Optional[str]=None, folder: Optional[str]=None, subfolders: bool=True, custom_field: Optional[List[str]]=Query(None), suite_name: Optional[str]=None, ai_generated: Optional[bool]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_cases_excel_api_v1_test_management_cases_export_excel_get",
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
      "name": "status",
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
        "title": "Status"
      }
    },
    {
      "in": "query",
      "name": "test_type",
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
        "title": "Test Type"
      }
    },
    {
      "in": "query",
      "name": "priority",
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
        "title": "Priority"
      }
    },
    {
      "in": "query",
      "name": "search",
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
        "title": "Search"
      }
    },
    {
      "in": "query",
      "name": "owner",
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
        "title": "Owner"
      }
    },
    {
      "in": "query",
      "name": "automation",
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
        "title": "Automation"
      }
    },
    {
      "in": "query",
      "name": "requirement",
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
        "title": "Requirement"
      }
    },
    {
      "in": "query",
      "name": "folder",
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
        "title": "Folder"
      }
    },
    {
      "in": "query",
      "name": "subfolders",
      "required": false,
      "schema": {
        "default": true,
        "title": "Subfolders",
        "type": "boolean"
      }
    },
    {
      "in": "query",
      "name": "custom_field",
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
        "title": "Custom Field"
      }
    },
    {
      "in": "query",
      "name": "suite_name",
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
        "title": "Suite Name"
      }
    },
    {
      "in": "query",
      "name": "ai_generated",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "boolean"
          },
          {
            "type": "null"
          }
        ],
        "title": "Ai Generated"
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
Response(content=b'', media_type='application/octet-stream')
Response(content=buf.getvalue(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': 'attachment; filename=test-cases.xlsx'})
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/cases/export/v2`

Export Test Cases V2

Export test cases without losing step detail: ``format`` is ``xlsx-v2``, ``csv`` or ``json``.

The same rows and filters as ``/cases/export/excel``. Columns 1-21 are that
workbook's; ``Test Data``, ``Steps JSON`` (every step's action AND expected
result), ``Parameters JSON`` (a masked value is never written), ``Owner``
(a username) and ``External Ref`` follow. The import reads them all back.
The requirements, the folder and the project's own fields come last, while
the project has them on. The workbook has a second sheet with one step per
row, to read.

Holds at most 10,000 cases: more is ``422`` ``export_too_large`` (TM-2 E4;
``POST /case-exports/cases`` exports them in the background).

Source: [backend/app/routers/test_management_exports.py:277](../../../backend/app/routers/test_management_exports.py#L277).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
format: str=Query('xlsx-v2'), project_id: Optional[uuid.UUID]=None, status: Optional[List[str]]=Query(None), test_type: Optional[List[str]]=Query(None), priority: Optional[List[str]]=Query(None), search: Optional[str]=None, owner: Optional[str]=None, automation: Optional[str]=None, requirement: Optional[str]=None, folder: Optional[str]=None, subfolders: bool=True, custom_field: Optional[List[str]]=Query(None), suite_name: Optional[str]=None, ai_generated: Optional[bool]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=EXPORT_V2_FORMAT_INVALID)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_cases_v2_api_v1_test_management_cases_export_v2_get",
  "parameters": [
    {
      "in": "query",
      "name": "format",
      "required": false,
      "schema": {
        "default": "xlsx-v2",
        "title": "Format",
        "type": "string"
      }
    },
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
      "name": "status",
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
        "title": "Status"
      }
    },
    {
      "in": "query",
      "name": "test_type",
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
        "title": "Test Type"
      }
    },
    {
      "in": "query",
      "name": "priority",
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
        "title": "Priority"
      }
    },
    {
      "in": "query",
      "name": "search",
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
        "title": "Search"
      }
    },
    {
      "in": "query",
      "name": "owner",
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
        "title": "Owner"
      }
    },
    {
      "in": "query",
      "name": "automation",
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
        "title": "Automation"
      }
    },
    {
      "in": "query",
      "name": "requirement",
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
        "title": "Requirement"
      }
    },
    {
      "in": "query",
      "name": "folder",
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
        "title": "Folder"
      }
    },
    {
      "in": "query",
      "name": "subfolders",
      "required": false,
      "schema": {
        "default": true,
        "title": "Subfolders",
        "type": "boolean"
      }
    },
    {
      "in": "query",
      "name": "custom_field",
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
        "title": "Custom Field"
      }
    },
    {
      "in": "query",
      "name": "suite_name",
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
        "title": "Suite Name"
      }
    },
    {
      "in": "query",
      "name": "ai_generated",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "boolean"
          },
          {
            "type": "null"
          }
        ],
        "title": "Ai Generated"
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
Response(content=b'', media_type='application/octet-stream')
Response(content=export_service.render(fmt, records, project_id=project_id), media_type=export_service.MEDIA_TYPES[fmt], headers={'Content-Disposition': f'attachment; filename={export_service.FILE_NAMES[fmt]}'})
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/cases/history/export`

Export Test Case History Bulk

Every saved version of the cases the list's filters select, one row per version (``QA_LEAD`` or higher).

One project per file (422 without ``project_id``). ``format`` is ``csv``,
``xlsx`` or ``json``. More than 50,000 versions is ``422``
``export_too_large`` with the count, never a shortened file (TM-2 E4:
``POST /case-exports/history`` exports them in the background).

An API key limited to one project exports that project's history and is
refused any other project (403). A key with a scope list still needs
``project:admin``, as on every ``QA_LEAD`` route.

Source: [backend/app/routers/test_management_data_exports.py:71](../../../backend/app/routers/test_management_data_exports.py#L71).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, format: str=Query('csv'), status: Optional[List[str]]=Query(None), test_type: Optional[List[str]]=Query(None), priority: Optional[List[str]]=Query(None), search: Optional[str]=None, owner: Optional[str]=None, automation: Optional[str]=None, requirement: Optional[str]=None, folder: Optional[str]=None, subfolders: bool=True, custom_field: Optional[List[str]]=Query(None), suite_name: Optional[str]=None, ai_generated: Optional[bool]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD, allow_project_key=True))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=data_export.HISTORY_NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_case_history_bulk_api_v1_test_management_cases_history_export_get",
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
      "name": "format",
      "required": false,
      "schema": {
        "default": "csv",
        "title": "Format",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "status",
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
        "title": "Status"
      }
    },
    {
      "in": "query",
      "name": "test_type",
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
        "title": "Test Type"
      }
    },
    {
      "in": "query",
      "name": "priority",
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
        "title": "Priority"
      }
    },
    {
      "in": "query",
      "name": "search",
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
        "title": "Search"
      }
    },
    {
      "in": "query",
      "name": "owner",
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
        "title": "Owner"
      }
    },
    {
      "in": "query",
      "name": "automation",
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
        "title": "Automation"
      }
    },
    {
      "in": "query",
      "name": "requirement",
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
        "title": "Requirement"
      }
    },
    {
      "in": "query",
      "name": "folder",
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
        "title": "Folder"
      }
    },
    {
      "in": "query",
      "name": "subfolders",
      "required": false,
      "schema": {
        "default": true,
        "title": "Subfolders",
        "type": "boolean"
      }
    },
    {
      "in": "query",
      "name": "custom_field",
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
        "title": "Custom Field"
      }
    },
    {
      "in": "query",
      "name": "suite_name",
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
        "title": "Suite Name"
      }
    },
    {
      "in": "query",
      "name": "ai_generated",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "boolean"
          },
          {
            "type": "null"
          }
        ],
        "title": "Ai Generated"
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
await _send(db, table, fmt, action=download_audit.TEST_HISTORY_DOWNLOADED, project_id=project_id, actor=current_user)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/test-management/cases/import`

Import Test Cases

A dry run by default (nothing written); ``dry_run=false`` creates every valid row as a Draft.

``mode=upsert`` (TM-1 I1) also updates the case of THIS project that a row's
``ID`` names, when the row's ``Version`` is the case's current version; a
row without an ``ID`` is created as before. The default ``mode=create``
ignores ``ID`` and ``Version``. A row that reads as an export would write its
case now is ``unchanged``; every other one lists both sides of each change.

``Status`` is reported and not applied. ``apply_status=true`` applies it
too, for a move from another tool: an administrator only, one version and
one audit row per case, and nobody becomes the approver. A status that a
review or a signature decides stays as it is, and the row says so.

``Owner`` (a username or an email address) and ``External Ref``
(``testrail:C1234``, one case of a project has it) are set in both modes,
and ``Requirements`` (``REQ-1; REQ-2 (related)``) while requirement links are on.

With folders on, the ``Folder path`` column (``Checkout/Payments``) puts each
case in its folder. The dry run lists the folders the project does not have
as ``new_folders``; the import adds them. A ``Field: <name>`` column sets
that custom field, and a new case needs a value for the required ones.
Steps that ``Steps JSON`` says are shared stay so where they read as the
project's shared steps do, and become the case's own elsewhere.

``mapping`` (TM-1 I4), a JSON object in the form, says what the file's own
names are read as: ``{"columns": {"Case name": "Title", "Reviewer": null},
"values": {"Priority": {"Must have": "high"}, "Type": {"Automated check":
"regression"}}}``. ``null`` leaves a column out. ``mapping_report`` in the
answer lists the file's columns, its priorities and types, and the columns
one can be read as. A file without a Title column is a 422
``import_no_title_column`` with that report, so that one can be chosen.

A Gherkin file (``.feature``, TM-1 I6) has no columns: each scenario is a
row, and its number is the line it starts on. Its lines become steps, a
``Background`` the preconditions, tags the tags, the examples of a scenario
outline parameters and test data, the feature the suite and a rule the
objective. ``mapping`` and ``apply_status`` have nothing to act on in it.

Several feature files come as one ``.zip``: every ``.feature`` file in it is
read, whatever folder it is in (not those in ``node_modules`` or in a folder
whose name starts with a dot). Rows are then numbered over all the files,
and ``source_file`` and ``source_line`` say where each is from. A file that
cannot be read is a row of its own (``invalid``); the others are imported.

A scenario is found again by the names of its feature, rule and scenario,
kept as the case's External Ref (``gherkin:Checkout / Pay by card``). With
``mode=create`` a scenario that has a case is a ``duplicate``. With
``mode=upsert`` its case is updated: title, suite, objective, preconditions,
description, steps, parameters, test data and tags are what the file says
now, and everything else on the case stays.

A TestRail XML export (``.xml``, TM-1 I5; what TestRail's Export to XML
writes) is read as a sheet with TestRail's own columns, a row for each
case. ``Title``, ``Type``, ``Priority``, ``Preconditions`` and ``Expected
Result`` are read by their names. ``TestRail ID`` is read as External Ref
(``testrail:C3863``), ``Section`` (the path of the case's sections,
``Administration/Users``) as Folder path with folders on and as Suite
without them, ``Suite`` as Suite, ``Steps`` as Steps JSON (separated steps
with their expected results, or a step for each line of steps written as
one text), ``Mission`` as Objective, ``Goals`` as Description and
``References`` as Requirements while requirement links are on. A field of
the TestRail project comes as ``Field: <name>`` and is read when the project
has a custom field of that name. Every other column is listed as unknown,
and ``mapping`` can say what to read it as, as for any file. Only a column
that some case has something in is there. A type TestLookup cannot keep as
written is read without the characters that stop it (``Smoke & Sanity`` as
``smoke and sanity``); a priority it does not know needs ``mapping``.
Section descriptions are not imported, and the answer says so.

A Zephyr Scale XML export (what Export to XML writes on its list of test
cases) is read the same way, with Zephyr Scale's own columns. ``Priority``,
``Objective`` and ``Test Data`` are read by their names. ``Key`` is read as
External Ref (``zephyr-scale:SHOP-T12``), ``Name`` as Title, ``Folder`` as
Folder path with folders on and as Suite without them, ``Component`` as
Feature Area, ``Labels`` as Tags, ``Precondition`` as Preconditions,
``Steps`` as Steps JSON (the steps with their expected results, or a step
for each line of a script written as one text) and ``Coverage`` (the keys of
the issues a case covers) as Requirements while requirement links are on.
The data of the steps comes as one text in ``Test Data``. A custom field
comes as ``Field: <name>``; anything else a case holds is a column of its
own, listed as unknown. Zephyr Scale keeps its texts as HTML: they are read
as plain text, and a picture is left out with a warning on its row. Its
priority ``Normal`` is read as ``medium`` unless ``mapping`` says otherwise.

Xray's tests (Jira Server and Data Center) are read from Jira's own XML
export of issues (Export, XML on a list of issues). ``Key`` is read as
External Ref (``jira:SHOP-12``), ``Summary`` as Title, ``Test Repository
Path`` as Folder path with folders on and as Suite without them, ``Test
Type`` as Type, ``Component`` as Feature Area, ``Labels`` as Tags,
``Steps`` as Steps JSON (Xray's manual steps, or a step for each line of a
Cucumber scenario) and ``Coverage`` (the keys of the issues a test is
linked to as testing) as Requirements while requirement links are on.
``Description`` and ``Priority`` are read by their names, and Jira's
priorities ``Highest``, ``Lowest``, ``Blocker``, ``Major``, ``Minor`` and
``Trivial`` as ``critical``, ``low``, ``critical``, ``high``, ``low`` and
``low`` unless ``mapping`` says otherwise. An issue of the file that is no
test is left out, and the answer says so. The steps of Zephyr Squad are
read from the same export. Xray for Jira Cloud keeps its steps outside
Jira's issues: a file from there gives the cases without steps, and the
answer says that it has none.

A qTest workbook of test cases (``.xlsx``; Export test cases in qTest
Manager, saved as an Excel workbook when the download is ``.xls``) is told
by what it holds: a ``Name`` column and no ``Title`` column, with a column
of test steps, ids like ``TC-7`` or a sheet for each module. Its rows are
folded: a case's own fields are on its first row and each further row is a
step. Every sheet that names a ``Name`` column is read. ``Id`` is read as
External Ref (``qtest:TC-7``), ``Name`` as Title, the module (the name of
the sheet, ``MD-2 Homepage``) as Folder path with folders on and as Suite
without them, ``Precondition`` as Preconditions, ``Requirements`` (or
``Requirement Ids``) as Requirements while requirement links are on and
the step columns as Steps JSON. ``Type``, ``Description`` and ``Priority``
are read by their names, and qTest's priorities ``Urgent`` and
``Undecided`` as ``critical`` and ``medium`` unless ``mapping`` says
otherwise. qTest's ``Version`` comes as ``Version (qTest)`` and is never
the version an update compares. A row of the answer says which sheet and
row its case starts on. An ``.xls`` file is refused (400) with the way on.

A case of any of these tools is found again by its ID there. With ``mode=create``
a case that was imported before is a ``duplicate``. With ``mode=upsert`` its
test case is updated with what the file says now, in the columns the file
has; it needs no ``ID`` or ``Version``. ``mapping_report.tool`` says whose
export the file is.

Source: [backend/app/routers/test_management_library.py:131](../../../backend/app/routers/test_management_library.py#L131).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID=Query(...), dry_run: bool=Query(True), mode: str=Query('create'), apply_status: bool=Query(False), file: UploadFile=File(...), mapping: Optional[str]=Form(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=IMPORT_MODE_INVALID)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "import_test_cases_api_v1_test_management_cases_import_post",
  "parameters": [
    {
      "in": "query",
      "name": "project_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Project Id",
        "type": "string"
      }
    },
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
      "in": "query",
      "name": "mode",
      "required": false,
      "schema": {
        "default": "create",
        "title": "Mode",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "apply_status",
      "required": false,
      "schema": {
        "default": false,
        "title": "Apply Status",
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
  "requestBody": {
    "content": {
      "multipart/form-data": {
        "schema": {
          "$ref": "#/components/schemas/Body_import_test_cases_api_v1_test_management_cases_import_post"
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
            "$ref": "#/components/schemas/TestCaseImportResponse"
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

## DELETE `/api/v1/test-management/cases/{case_id}`

Deprecate Test Case



Source: [backend/app/routers/test_management_cases.py:610](../../../backend/app/routers/test_management_cases.py#L610).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, payload: Optional[TestCaseDeprecateRequest]=Body(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), _case=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "deprecate_test_case_api_v1_test_management_cases__case_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "anyOf": [
            {
              "$ref": "#/components/schemas/TestCaseDeprecateRequest"
            },
            {
              "type": "null"
            }
          ],
          "title": "Payload"
        }
      }
    }
  },
  "responses": {
    "204": {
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

## GET `/api/v1/test-management/cases/{case_id}`

Get Test Case



Source: [backend/app/routers/test_management_cases.py:577](../../../backend/app/routers/test_management_cases.py#L577).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _case=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_case_api_v1_test_management_cases__case_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
            "$ref": "#/components/schemas/ManagedTestCaseResponse"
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

## PATCH `/api/v1/test-management/cases/{case_id}`

Update Test Case



Source: [backend/app/routers/test_management_cases.py:588](../../../backend/app/routers/test_management_cases.py#L588).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, payload: ManagedTestCaseUpdate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _case=Depends(require_case_access), mcp_approval_id: ApprovalHeader=None
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_test_case_api_v1_test_management_cases__case_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/ManagedTestCaseUpdate"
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
            "$ref": "#/components/schemas/ManagedTestCaseResponse"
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

## POST `/api/v1/test-management/cases/{case_id}/ai-review`

Ai Review Case



Source: [backend/app/routers/test_management_ai.py:109](../../../backend/app/routers/test_management_ai.py#L109).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_review_case_api_v1_test_management_cases__case_id__ai_review_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
            "$ref": "#/components/schemas/AIReviewTestCaseResponse"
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

## GET `/api/v1/test-management/cases/{case_id}/allowed-transitions`

Get Allowed Transitions



Source: [backend/app/routers/test_management_cases.py:722](../../../backend/app/routers/test_management_cases.py#L722).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_allowed_transitions_api_v1_test_management_cases__case_id__allowed_transitions_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
              "$ref": "#/components/schemas/AllowedTransitionResponse"
            },
            "title": "Response Get Allowed Transitions Api V1 Test Management Cases  Case Id  Allowed Transitions Get",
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

## POST `/api/v1/test-management/cases/{case_id}/clone`

Clone Test Case

A new Draft with this case's content, in the same suite and folder.

Its status, owner, requirement links, automation and results are not
copied. ``cloned_from_id`` and ``cloned_from_version`` say what it was made
from.

Source: [backend/app/routers/test_management_cases.py:521](../../../backend/app/routers/test_management_cases.py#L521).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, payload: Optional[TestCaseCloneRequest]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "clone_test_case_api_v1_test_management_cases__case_id__clone_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "anyOf": [
            {
              "$ref": "#/components/schemas/TestCaseCloneRequest"
            },
            {
              "type": "null"
            }
          ],
          "title": "Payload"
        }
      }
    }
  },
  "responses": {
    "201": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/ManagedTestCaseResponse"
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

## GET `/api/v1/test-management/cases/{case_id}/comments`

List Comments



Source: [backend/app/routers/test_management_cases.py:770](../../../backend/app/routers/test_management_cases.py#L770).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _case=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_comments_api_v1_test_management_cases__case_id__comments_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
              "$ref": "#/components/schemas/TestCaseCommentResponse"
            },
            "title": "Response List Comments Api V1 Test Management Cases  Case Id  Comments Get",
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

## POST `/api/v1/test-management/cases/{case_id}/comments`

Add Comment



Source: [backend/app/routers/test_management_cases.py:781](../../../backend/app/routers/test_management_cases.py#L781).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, payload: TestCaseCommentCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _case=Depends(require_case_access)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Parent comment not found on this test case.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "add_comment_api_v1_test_management_cases__case_id__comments_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/TestCaseCommentCreate"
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
            "$ref": "#/components/schemas/TestCaseCommentResponse"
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

## GET `/api/v1/test-management/cases/{case_id}/diff`

Get Test Case Version Diff

What changed from one saved version to another: fields, steps, parameters and requirement links (TM-3 V6).

``from`` may be the newer one. A masked parameter's value is never sent.

Source: [backend/app/routers/test_management_cases.py:642](../../../backend/app/routers/test_management_cases.py#L642).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, from_version: int=Query(..., alias='from', ge=1), to_version: int=Query(..., alias='to', ge=1), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _case=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_case_version_diff_api_v1_test_management_cases__case_id__diff_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "from",
      "required": true,
      "schema": {
        "minimum": 1,
        "title": "From",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "to",
      "required": true,
      "schema": {
        "minimum": 1,
        "title": "To",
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
            "$ref": "#/components/schemas/TestCaseVersionDiffResponse"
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

## GET `/api/v1/test-management/cases/{case_id}/generated-tests`

Read Generated Tests



Source: [backend/app/routers/generated_test_files.py:22](../../../backend/app/routers/generated_test_files.py#L22).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
response: Response, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "read_generated_tests_api_v1_test_management_cases__case_id__generated_tests_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
              "$ref": "#/components/schemas/FileRead"
            },
            "title": "Response Read Generated Tests Api V1 Test Management Cases  Case Id  Generated Tests Get",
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

## GET `/api/v1/test-management/cases/{case_id}/generated-tests/job`

Generated Test Job



Source: [backend/app/routers/generated_test_files.py:82](../../../backend/app/routers/generated_test_files.py#L82).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
response: Response, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "generated_test_job_api_v1_test_management_cases__case_id__generated_tests_job_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
            "$ref": "#/components/schemas/Status"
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

## POST `/api/v1/test-management/cases/{case_id}/generated-tests/job`

Request Generated Test Job



Source: [backend/app/routers/generated_test_files.py:93](../../../backend/app/routers/generated_test_files.py#L93).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: jobs.Start, response: Response, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "request_generated_test_job_api_v1_test_management_cases__case_id__generated_tests_job_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/Start"
        }
      }
    },
    "required": true
  },
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/Status"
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

## GET `/api/v1/test-management/cases/{case_id}/generated-tests/{file_id}/delivery`

Preview Pytest Delivery



Source: [backend/app/routers/generated_test_files.py:33](../../../backend/app/routers/generated_test_files.py#L33).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
file_id: UUID, response: Response, revision: int=Query(ge=1), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD)), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "preview_pytest_delivery_api_v1_test_management_cases__case_id__generated_tests__file_id__delivery_get",
  "parameters": [
    {
      "in": "path",
      "name": "file_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "File Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "revision",
      "required": true,
      "schema": {
        "minimum": 1,
        "title": "Revision",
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
            "$ref": "#/components/schemas/Preview"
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

## POST `/api/v1/test-management/cases/{case_id}/generated-tests/{file_id}/delivery`

Authorize Pytest Delivery



Source: [backend/app/routers/generated_test_files.py:46](../../../backend/app/routers/generated_test_files.py#L46).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
file_id: UUID, payload: delivery.Approval, response: Response, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD)), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "authorize_pytest_delivery_api_v1_test_management_cases__case_id__generated_tests__file_id__delivery_post",
  "parameters": [
    {
      "in": "path",
      "name": "file_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "File Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/Approval"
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
            "$ref": "#/components/schemas/Preview"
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

## GET `/api/v1/test-management/cases/{case_id}/generated-tests/{file_id}/patch`

Download Generated Test Patch



Source: [backend/app/routers/generated_test_files.py:62](../../../backend/app/routers/generated_test_files.py#L62).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
file_id: UUID, revision: int=Query(ge=1), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "download_generated_test_patch_api_v1_test_management_cases__case_id__generated_tests__file_id__patch_get",
  "parameters": [
    {
      "in": "path",
      "name": "file_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "File Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "revision",
      "required": true,
      "schema": {
        "minimum": 1,
        "title": "Revision",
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

## POST `/api/v1/test-management/cases/{case_id}/generated-tests/{file_id}/review`

Review Generated Test



Source: [backend/app/routers/generated_test_files.py:105](../../../backend/app/routers/generated_test_files.py#L105).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
file_id: UUID, payload: files.Review, response: Response, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "review_generated_test_api_v1_test_management_cases__case_id__generated_tests__file_id__review_post",
  "parameters": [
    {
      "in": "path",
      "name": "file_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "File Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/Review"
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
            "$ref": "#/components/schemas/FileRead"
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

## GET `/api/v1/test-management/cases/{case_id}/history`

Get Test Case History



Source: [backend/app/routers/test_management_cases.py:625](../../../backend/app/routers/test_management_cases.py#L625).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _case=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_case_history_api_v1_test_management_cases__case_id__history_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
              "$ref": "#/components/schemas/TestCaseVersionResponse"
            },
            "title": "Response Get Test Case History Api V1 Test Management Cases  Case Id  History Get",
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

## GET `/api/v1/test-management/cases/{case_id}/history/export`

Export Test Case History

Every saved version of one case, oldest first: what changed, who saved it, the writer and the summary.

Open to every member of the case's project, like the History panel, and
not limited to its 100 newest versions. ``format`` is ``csv``, ``xlsx`` or ``json``.

Source: [backend/app/routers/test_management_data_exports.py:132](../../../backend/app/routers/test_management_data_exports.py#L132).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, format: str=Query('csv'), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_case_history_api_v1_test_management_cases__case_id__history_export_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "format",
      "required": false,
      "schema": {
        "default": "csv",
        "title": "Format",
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
await _send(db, table, fmt, action=download_audit.TEST_HISTORY_DOWNLOADED, project_id=case.project_id, actor=current_user, subject=f'case:{case.id}')
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## PUT `/api/v1/test-management/cases/{case_id}/history/{version}/label`

Label Test Case Version

Name a saved version, for example ``release 2.4`` (TM-3 V6). Set once: a different label is a 409.

Source: [backend/app/routers/test_management_cases.py:658](../../../backend/app/routers/test_management_cases.py#L658).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, version: int, payload: TestCaseVersionLabelRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _case=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "label_test_case_version_api_v1_test_management_cases__case_id__history__version__label_put",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "version",
      "required": true,
      "schema": {
        "title": "Version",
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
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/TestCaseVersionLabelRequest"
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
            "$ref": "#/components/schemas/TestCaseVersionLabelResponse"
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

## POST `/api/v1/test-management/cases/{case_id}/request-review`

Request Review



Source: [backend/app/routers/test_management_cases.py:673](../../../backend/app/routers/test_management_cases.py#L673).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access_for_review_target`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _case=Depends(require_case_access_for_review_target)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "request_review_api_v1_test_management_cases__case_id__request_review_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
            "$ref": "#/components/schemas/TestCaseReviewResponse"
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

## GET `/api/v1/test-management/cases/{case_id}/requirements`

List Case Requirements

The case's manual requirement links, oldest first.

Source: [backend/app/routers/test_management_library.py:297](../../../backend/app/routers/test_management_library.py#L297).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_case_requirements_api_v1_test_management_cases__case_id__requirements_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
            "$ref": "#/components/schemas/RequirementLinkListResponse"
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

## POST `/api/v1/test-management/cases/{case_id}/requirements`

Add Case Requirement

Link a requirement key to the case (TESTER+); records ``test_case.requirement_linked``.

Source: [backend/app/routers/test_management_library.py:310](../../../backend/app/routers/test_management_library.py#L310).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, payload: RequirementLinkCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "add_case_requirement_api_v1_test_management_cases__case_id__requirements_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/RequirementLinkCreate"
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
            "$ref": "#/components/schemas/RequirementLinkRead"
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

## DELETE `/api/v1/test-management/cases/{case_id}/requirements/{requirement_link_id}`

Remove Case Requirement

Unlink one of THIS case's requirement links (TESTER+); records ``test_case.requirement_unlinked``.

Source: [backend/app/routers/test_management_library.py:331](../../../backend/app/routers/test_management_library.py#L331).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, requirement_link_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "remove_case_requirement_api_v1_test_management_cases__case_id__requirements__requirement_link_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "requirement_link_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Requirement Link Id",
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
    "204": {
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

## POST `/api/v1/test-management/cases/{case_id}/restore`

Restore Test Case Version

Save an older version's content as a new version; status and owner are kept.

Answers the case unchanged (same version) when that version's content is
already the current one.

Source: [backend/app/routers/test_management_editing.py:79](../../../backend/app/routers/test_management_editing.py#L79).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, payload: TestCaseRestoreRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "restore_test_case_version_api_v1_test_management_cases__case_id__restore_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/TestCaseRestoreRequest"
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
            "$ref": "#/components/schemas/ManagedTestCaseResponse"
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

## POST `/api/v1/test-management/cases/{case_id}/review-action`

Review Action



Source: [backend/app/routers/test_management_cases.py:741](../../../backend/app/routers/test_management_cases.py#L741).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, payload: ReviewActionRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _case=Depends(require_case_access), request: Request=None
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "review_action_api_v1_test_management_cases__case_id__review_action_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/ReviewActionRequest"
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
            "$ref": "#/components/schemas/ManagedTestCaseResponse"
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

## GET `/api/v1/test-management/cases/{case_id}/reviews`

Get Reviews



Source: [backend/app/routers/test_management_cases.py:759](../../../backend/app/routers/test_management_cases.py#L759).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _case=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_reviews_api_v1_test_management_cases__case_id__reviews_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
              "$ref": "#/components/schemas/TestCaseReviewResponse"
            },
            "title": "Response Get Reviews Api V1 Test Management Cases  Case Id  Reviews Get",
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

## GET `/api/v1/test-management/cases/{case_id}/signatures`

List Test Case Signatures

The electronic signatures on the case's approvals and rejections, newest first.

Source: [backend/app/routers/test_management_signatures.py:60](../../../backend/app/routers/test_management_signatures.py#L60).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, limit: Limit=vocab.LIST_LIMIT, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), case: ManagedTestCase=Depends(require_case_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_case_signatures_api_v1_test_management_cases__case_id__signatures_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 50,
        "maximum": 200,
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
              "$ref": "#/components/schemas/TestSignatureResponse"
            },
            "title": "Response List Test Case Signatures Api V1 Test Management Cases  Case Id  Signatures Get",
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

## GET `/api/v1/test-management/cases/{case_id}/timeline`

Get Test Case Timeline

The case's timeline (TCL-05): newest first, keyset-paged by ``cursor``.

Source: [backend/app/routers/test_management_library.py:97](../../../backend/app/routers/test_management_library.py#L97).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, kinds: Optional[List[str]]=Query(None), cursor: Optional[str]=Query(None, max_length=512), limit: int=Query(TIMELINE_LIMIT_DEFAULT, ge=1, le=TIMELINE_LIMIT_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), case: ManagedTestCase=Depends(require_case_access)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=TIMELINE_KIND_INVALID)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_case_timeline_api_v1_test_management_cases__case_id__timeline_get",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "kinds",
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
        "title": "Kinds"
      }
    },
    {
      "in": "query",
      "name": "cursor",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 512,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Cursor"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 50,
        "maximum": 100,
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
            "$ref": "#/components/schemas/TestCaseTimelineResponse"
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

## POST `/api/v1/test-management/cases/{case_id}/transition`

Transition Test Case

Move the case along its lifecycle. In a project that requires electronic signatures an approval or a
rejection without a ``signature`` answers 403 with the code ``signature_required``.

Source: [backend/app/routers/test_management_cases.py:688](../../../backend/app/routers/test_management_cases.py#L688).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_case_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
case_id: uuid.UUID, payload: TestCaseTransitionRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _case: ManagedTestCase=Depends(require_case_access), request: Request=None
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "transition_test_case_api_v1_test_management_cases__case_id__transition_post",
  "parameters": [
    {
      "in": "path",
      "name": "case_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Case Id",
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
          "$ref": "#/components/schemas/TestCaseTransitionRequest"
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
            "$ref": "#/components/schemas/ManagedTestCaseResponse"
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

## GET `/api/v1/test-management/environments`

List Test Environments

The project's environments by name, each with how many runs name it.

Source: [backend/app/routers/test_management_environments.py:49](../../../backend/app/routers/test_management_environments.py#L49).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_environments_api_v1_test_management_environments_get",
  "parameters": [
    {
      "in": "query",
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
            "$ref": "#/components/schemas/TestEnvironmentListResponse"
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

## POST `/api/v1/test-management/environments`

Create Test Environment

Add an environment. 409 when the project has one with this name, whatever its capitals.

Source: [backend/app/routers/test_management_environments.py:61](../../../backend/app/routers/test_management_environments.py#L61).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestEnvironmentCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_SCHEDULE))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_test_environment_api_v1_test_management_environments_post",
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
          "$ref": "#/components/schemas/TestEnvironmentCreate"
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
            "$ref": "#/components/schemas/TestEnvironmentResponse"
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

## DELETE `/api/v1/test-management/environments/{environment_id}`

Delete Test Environment

Take an environment off the list. The runs that named it keep the name.

Source: [backend/app/routers/test_management_environments.py:92](../../../backend/app/routers/test_management_environments.py#L92).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_environment_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
environment_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_SCHEDULE)), environment: TestEnvironment=Depends(require_environment_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_test_environment_api_v1_test_management_environments__environment_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "environment_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Environment Id",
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
    "204": {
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

## PATCH `/api/v1/test-management/environments/{environment_id}`

Update Test Environment

Change the name or the type. Its runs, closed ones too, show the new name.

Source: [backend/app/routers/test_management_environments.py:77](../../../backend/app/routers/test_management_environments.py#L77).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_environment_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
environment_id: uuid.UUID, payload: TestEnvironmentUpdate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_SCHEDULE)), environment: TestEnvironment=Depends(require_environment_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_test_environment_api_v1_test_management_environments__environment_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "environment_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Environment Id",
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
          "$ref": "#/components/schemas/TestEnvironmentUpdate"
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
            "$ref": "#/components/schemas/TestEnvironmentResponse"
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

## GET `/api/v1/test-management/folders`

List Folders

Every folder of the project, a parent before what is in it, with its number of test cases.

The numbers are those of the case list: without deprecated and archived cases.

Source: [backend/app/routers/test_management_folders.py:43](../../../backend/app/routers/test_management_folders.py#L43).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=vocab.NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_folders_api_v1_test_management_folders_get",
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
            "$ref": "#/components/schemas/TestCaseFolderListResponse"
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

## POST `/api/v1/test-management/folders`

Create Folder

Add a folder at the top, or in another one: at most six levels deep. 409 when the name is taken there.

Source: [backend/app/routers/test_management_folders.py:60](../../../backend/app/routers/test_management_folders.py#L60).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseFolderCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_folder_api_v1_test_management_folders_post",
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
          "$ref": "#/components/schemas/TestCaseFolderCreate"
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
            "$ref": "#/components/schemas/TestCaseFolderResponse"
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

## POST `/api/v1/test-management/folders/set-up`

Set Up Folders

Make folders from the suites (``source: suite``) or feature areas (``feature_area``) the cases have.

Only cases that are in no folder are moved, and their suite and feature
area stay as they are. ``dry_run`` (the default) writes nothing and says
what would be done.

Source: [backend/app/routers/test_management_folders.py:74](../../../backend/app/routers/test_management_folders.py#L74).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseFolderSetUpRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=vocab.SETUP_SOURCE_INVALID)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "set_up_folders_api_v1_test_management_folders_set_up_post",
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
          "$ref": "#/components/schemas/TestCaseFolderSetUpRequest"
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
            "$ref": "#/components/schemas/TestCaseFolderSetUpResponse"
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

## DELETE `/api/v1/test-management/folders/{folder_id}`

Delete Folder

Delete a folder and those below it. Their test cases go to the folder above, or to no folder.

Source: [backend/app/routers/test_management_folders.py:112](../../../backend/app/routers/test_management_folders.py#L112).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_folder_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
folder: TestCaseFolder=Depends(require_folder_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_folder_api_v1_test_management_folders__folder_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "folder_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Folder Id",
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
            "$ref": "#/components/schemas/TestCaseFolderDeleteResponse"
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

## PATCH `/api/v1/test-management/folders/{folder_id}`

Update Folder

Rename a folder, or move it with everything in it (``parent_id`` null: to the top).

Source: [backend/app/routers/test_management_folders.py:98](../../../backend/app/routers/test_management_folders.py#L98).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_folder_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestCaseFolderUpdate, folder: TestCaseFolder=Depends(require_folder_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_folder_api_v1_test_management_folders__folder_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "folder_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Folder Id",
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
          "$ref": "#/components/schemas/TestCaseFolderUpdate"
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
            "$ref": "#/components/schemas/TestCaseFolderResponse"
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

## GET `/api/v1/test-management/health`

Get Library Health

Library health for ONE project (All Projects has none: 422 with the sentence).

Source: [backend/app/routers/test_management_library.py:78](../../../backend/app/routers/test_management_library.py#L78).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=HEALTH_NEEDS_PROJECT_SENTENCE)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_library_health_api_v1_test_management_health_get",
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
            "$ref": "#/components/schemas/LibraryHealthResponse"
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

## GET `/api/v1/test-management/my-executions`

List My Executions

The cases of open runs that are assigned to me, the longest assigned first.

Without ``project_id``, over every project I can open. With test plan runs
off, ``enabled`` is false and the list is empty.

Source: [backend/app/routers/test_management_plan_runs.py:302](../../../backend/app/routers/test_management_plan_runs.py#L302).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, to_do: bool=Query(True, description='Only the cases without a result'), page: int=Query(1, ge=1), size: int=Query(25, ge=1, le=vocab.PAGE_SIZE_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_my_executions_api_v1_test_management_my_executions_get",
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
      "description": "Only the cases without a result",
      "in": "query",
      "name": "to_do",
      "required": false,
      "schema": {
        "default": true,
        "description": "Only the cases without a result",
        "title": "To Do",
        "type": "boolean"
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
        "default": 25,
        "maximum": 200,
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
            "$ref": "#/components/schemas/MyExecutionListResponse"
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

## DELETE `/api/v1/test-management/plan-runs/{plan_run_id}`

Delete Test Plan Run

Delete a run nothing was recorded in, for example one started by mistake. 409 when it has results.

Source: [backend/app/routers/test_management_plan_runs.py:136](../../../backend/app/routers/test_management_plan_runs.py#L136).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_WRITE)), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_test_plan_run_api_v1_test_management_plan_runs__plan_run_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
    "204": {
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}`

Get Test Plan Run

One run with its counts, and how many cases its plan gained since.

Source: [backend/app/routers/test_management_plan_runs.py:109](../../../backend/app/routers/test_management_plan_runs.py#L109).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_plan_run_api_v1_test_management_plan_runs__plan_run_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
            "$ref": "#/components/schemas/TestPlanRunDetailResponse"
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

## PATCH `/api/v1/test-management/plan-runs/{plan_run_id}`

Update Test Plan Run

Change the name, release, build or environment of an open run. 409 when it is closed.

Source: [backend/app/routers/test_management_plan_runs.py:120](../../../backend/app/routers/test_management_plan_runs.py#L120).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, payload: TestPlanRunUpdate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_WRITE)), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_test_plan_run_api_v1_test_management_plan_runs__plan_run_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
          "$ref": "#/components/schemas/TestPlanRunUpdate"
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
            "$ref": "#/components/schemas/TestPlanRunDetailResponse"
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

## POST `/api/v1/test-management/plan-runs/{plan_run_id}/add-new-cases`

Add New Cases To Test Plan Run

Add the cases the plan gained since the run was started, not run yet.

Source: [backend/app/routers/test_management_plan_runs.py:187](../../../backend/app/routers/test_management_plan_runs.py#L187).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_WRITE)), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "add_new_cases_to_test_plan_run_api_v1_test_management_plan_runs__plan_run_id__add_new_cases_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
            "$ref": "#/components/schemas/TestPlanRunCasesAdded"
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

## POST `/api/v1/test-management/plan-runs/{plan_run_id}/assign`

Assign Test Plan Run Cases

Assign cases of an open run to a person, or to nobody: chosen ones, one suite, or all of them.

The person gets one notification in the app. 409 when the run is closed;
422 when the person is not an active member who may record results.

Source: [backend/app/routers/test_management_plan_runs.py:281](../../../backend/app/routers/test_management_plan_runs.py#L281).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, payload: TestPlanRunAssign, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_SCHEDULE)), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "assign_test_plan_run_cases_api_v1_test_management_plan_runs__plan_run_id__assign_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
          "$ref": "#/components/schemas/TestPlanRunAssign"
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
            "$ref": "#/components/schemas/TestPlanRunAssigned"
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/assign-options`

Get Test Plan Run Assign Options

Who the run's cases can be assigned to, and its suites with how many cases each has.

Source: [backend/app/routers/test_management_plan_runs.py:270](../../../backend/app/routers/test_management_plan_runs.py#L270).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_SCHEDULE)), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_plan_run_assign_options_api_v1_test_management_plan_runs__plan_run_id__assign_options_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
            "$ref": "#/components/schemas/TestPlanRunAssignOptions"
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

## POST `/api/v1/test-management/plan-runs/{plan_run_id}/close`

Close Test Plan Run

Close the run: it takes no more results and no edits.

409 when results were recorded after ``expected_digest`` was read; 403
``signature_required`` when the project requires a ``signature`` and none
was sent.

Source: [backend/app/routers/test_management_plan_runs.py:148](../../../backend/app/routers/test_management_plan_runs.py#L148).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, payload: Optional[TestPlanRunClose]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_WRITE)), run: TestPlanRun=Depends(require_plan_run_access), request: Request=None
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "close_test_plan_run_api_v1_test_management_plan_runs__plan_run_id__close_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
          "anyOf": [
            {
              "$ref": "#/components/schemas/TestPlanRunClose"
            },
            {
              "type": "null"
            }
          ],
          "title": "Payload"
        }
      }
    }
  },
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/TestPlanRunDetailResponse"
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

## DELETE `/api/v1/test-management/plan-runs/{plan_run_id}/files/{file_id}`

Remove Test Plan Run File

Remove a file from an open run: whoever attached it, or a QA engineer or above.

Source: [backend/app/routers/test_management_run_results.py:107](../../../backend/app/routers/test_management_run_results.py#L107).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, file_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "remove_test_plan_run_file_api_v1_test_management_plan_runs__plan_run_id__files__file_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "file_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "File Id",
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
    "204": {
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/files/{file_id}`

Download Test Plan Run File

One attached file. 502 when the stored file cannot be read.

Source: [backend/app/routers/test_management_run_results.py:81](../../../backend/app/routers/test_management_run_results.py#L81).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, file_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "download_test_plan_run_file_api_v1_test_management_plan_runs__plan_run_id__files__file_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "file_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "File Id",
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/items`

List Test Plan Run Items

The run's cases in plan order, each with its newest result.

Source: [backend/app/routers/test_management_plan_runs.py:200](../../../backend/app/routers/test_management_plan_runs.py#L200).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, item_status: Optional[str]=Query(None, alias='status', max_length=30), search: Optional[str]=Query(None, max_length=200), assigned_to: Optional[str]=Query(None, max_length=36, description='"me", "none" or a user id'), page: int=Query(1, ge=1), size: int=Query(50, ge=1, le=vocab.PAGE_SIZE_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_plan_run_items_api_v1_test_management_plan_runs__plan_run_id__items_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "status",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 30,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Status"
      }
    },
    {
      "in": "query",
      "name": "search",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 200,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Search"
      }
    },
    {
      "description": "\"me\", \"none\" or a user id",
      "in": "query",
      "name": "assigned_to",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 36,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "description": "\"me\", \"none\" or a user id",
        "title": "Assigned To"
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
        "default": 50,
        "maximum": 200,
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
            "$ref": "#/components/schemas/TestPlanRunItemListResponse"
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/items/{run_item_id}`

Get Test Plan Run Item

One case of the run: its steps at the run's version, and every result recorded for it.

Source: [backend/app/routers/test_management_plan_runs.py:219](../../../backend/app/routers/test_management_plan_runs.py#L219).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, run_item_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_plan_run_item_api_v1_test_management_plan_runs__plan_run_id__items__run_item_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "run_item_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Item Id",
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
            "$ref": "#/components/schemas/TestPlanRunItemDetailResponse"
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

## POST `/api/v1/test-management/plan-runs/{plan_run_id}/items/{run_item_id}/results`

Record Test Plan Run Result

Record a result, for the case as a whole or step by step. Earlier results are kept.

Without ``status`` it follows from the steps. A failed step makes the
result failed; another status then needs ``notes`` (422). 409 when the run
is closed. 403 when the case is assigned to somebody else and the caller
is below QA engineer.

Source: [backend/app/routers/test_management_plan_runs.py:231](../../../backend/app/routers/test_management_plan_runs.py#L231).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, run_item_id: uuid.UUID, payload: TestPlanRunResultCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_EXECUTE)), run: TestPlanRun=Depends(require_plan_run_access), mcp_approval_id: Annotated[Optional[uuid.UUID], Header(alias=EXECUTION_HEADER)]=None
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "record_test_plan_run_result_api_v1_test_management_plan_runs__plan_run_id__items__run_item_id__results_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "run_item_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Run Item Id",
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
          "$ref": "#/components/schemas/TestPlanRunResultCreate"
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
            "$ref": "#/components/schemas/TestPlanRunItemDetailResponse"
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

## POST `/api/v1/test-management/plan-runs/{plan_run_id}/reopen`

Reopen Test Plan Run

Open a closed run again, with a reason. The audit trail keeps the reason.

Source: [backend/app/routers/test_management_plan_runs.py:173](../../../backend/app/routers/test_management_plan_runs.py#L173).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, payload: TestPlanRunReopen, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_SCHEDULE)), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "reopen_test_plan_run_api_v1_test_management_plan_runs__plan_run_id__reopen_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
          "$ref": "#/components/schemas/TestPlanRunReopen"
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
            "$ref": "#/components/schemas/TestPlanRunDetailResponse"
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/report`

Get Test Plan Run Report

Progress and results of a run: by suite, person and environment, over time, and what failed or is blocked.

Source: [backend/app/routers/test_management_plan_runs.py:325](../../../backend/app/routers/test_management_plan_runs.py#L325).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_plan_run_report_api_v1_test_management_plan_runs__plan_run_id__report_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
            "$ref": "#/components/schemas/TestPlanRunReportResponse"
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/results/{result_id}/defect-draft`

Draft Test Plan Run Defect

What the defect form starts with: the case, its steps with their outcomes, the notes and the files.

Source: [backend/app/routers/test_management_run_results.py:127](../../../backend/app/routers/test_management_run_results.py#L127).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, result_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "draft_test_plan_run_defect_api_v1_test_management_plan_runs__plan_run_id__results__result_id__defect_draft_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "result_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Result Id",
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
            "$ref": "#/components/schemas/TestPlanRunDefectDraft"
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

## POST `/api/v1/test-management/plan-runs/{plan_run_id}/results/{result_id}/defects`

Create Test Plan Run Defect

Raise a defect from a failed result.

A P0 or P1 defect, one for Jira, and every defect of a person without ``defect.create`` waits for a QA lead
(Inbox, Approvals). The Jira issue is filed on approval.

Source: [backend/app/routers/test_management_run_results.py:162](../../../backend/app/routers/test_management_run_results.py#L162).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, result_id: uuid.UUID, payload: TestPlanRunDefectCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_test_plan_run_defect_api_v1_test_management_plan_runs__plan_run_id__results__result_id__defects_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "result_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Result Id",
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
          "$ref": "#/components/schemas/TestPlanRunDefectCreate"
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
            "$ref": "#/components/schemas/TestPlanRunDefectResponse"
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

## POST `/api/v1/test-management/plan-runs/{plan_run_id}/results/{result_id}/defects/link`

Link Test Plan Run Defect

Link an open defect of the project to a failed result.

Source: [backend/app/routers/test_management_run_results.py:186](../../../backend/app/routers/test_management_run_results.py#L186).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, result_id: uuid.UUID, payload: TestPlanRunDefectLink, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "link_test_plan_run_defect_api_v1_test_management_plan_runs__plan_run_id__results__result_id__defects_link_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "result_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Result Id",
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
          "$ref": "#/components/schemas/TestPlanRunDefectLink"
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
            "$ref": "#/components/schemas/TestPlanRunDefectResponse"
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

## DELETE `/api/v1/test-management/plan-runs/{plan_run_id}/results/{result_id}/defects/{defect_id}`

Unlink Test Plan Run Defect

Take a defect off the result: whoever linked it, or a QA engineer or above. The defect stays.

Source: [backend/app/routers/test_management_run_results.py:205](../../../backend/app/routers/test_management_run_results.py#L205).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, result_id: uuid.UUID, defect_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "unlink_test_plan_run_defect_api_v1_test_management_plan_runs__plan_run_id__results__result_id__defects__defect_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "result_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Result Id",
        "type": "string"
      }
    },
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
  "responses": {
    "204": {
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

## POST `/api/v1/test-management/plan-runs/{plan_run_id}/results/{result_id}/files`

Attach Test Plan Run File

Attach one file to a result: an image, a video, a PDF, a ZIP or a text file.

409 for a closed run or a full result, 413 over the size limit, 422 for another type or when the malware
scanner found something, 502 / 503 when the storage or the scanner does not answer.

Source: [backend/app/routers/test_management_run_results.py:48](../../../backend/app/routers/test_management_run_results.py#L48).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, result_id: uuid.UUID, file: UploadFile=File(...), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "attach_test_plan_run_file_api_v1_test_management_plan_runs__plan_run_id__results__result_id__files_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "result_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Result Id",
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
      "multipart/form-data": {
        "schema": {
          "$ref": "#/components/schemas/Body_attach_test_plan_run_file_api_v1_test_management_plan_runs__plan_run_id__results__result_id__files_post"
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
            "$ref": "#/components/schemas/TestPlanRunFileResponse"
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/results/{result_id}/linkable-defects`

List Linkable Test Plan Run Defects

Open defects that can be linked to the result, by title or Jira key: this test case's first.

Source: [backend/app/routers/test_management_run_results.py:142](../../../backend/app/routers/test_management_run_results.py#L142).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, result_id: uuid.UUID, search: Optional[str]=Query(None, max_length=200), db: AsyncSession=Depends(get_db), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_linkable_test_plan_run_defects_api_v1_test_management_plan_runs__plan_run_id__results__result_id__linkable_defects_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "result_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Result Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "search",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 200,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Search"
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
            "$ref": "#/components/schemas/TestPlanRunLinkableDefects"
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/sign-off`

Get Test Plan Run Sign Off

What closing the run now would sign. Send ``content_digest`` back as ``expected_digest`` to close it:
results recorded in between answer 409.

Source: [backend/app/routers/test_management_signatures.py:109](../../../backend/app/routers/test_management_signatures.py#L109).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_test_plan_run_sign_off_api_v1_test_management_plan_runs__plan_run_id__sign_off_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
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
            "$ref": "#/components/schemas/TestPlanRunSignOffResponse"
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

## GET `/api/v1/test-management/plan-runs/{plan_run_id}/signatures`

List Test Plan Run Signatures

The electronic signatures the run was closed with, newest first: one for each time it was closed.

Source: [backend/app/routers/test_management_signatures.py:97](../../../backend/app/routers/test_management_signatures.py#L97).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_run_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_run_id: uuid.UUID, limit: Limit=vocab.LIST_LIMIT, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), run: TestPlanRun=Depends(require_plan_run_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_plan_run_signatures_api_v1_test_management_plan_runs__plan_run_id__signatures_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Run Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 50,
        "maximum": 200,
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
              "$ref": "#/components/schemas/TestSignatureResponse"
            },
            "title": "Response List Test Plan Run Signatures Api V1 Test Management Plan Runs  Plan Run Id  Signatures Get",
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

## GET `/api/v1/test-management/plans`

List Plans



Source: [backend/app/routers/test_management_plans.py:114](../../../backend/app/routers/test_management_plans.py#L114).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, status: str | None=None, page: int=Query(1, ge=1), size: int=Query(20, ge=1, le=100), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail='status must be one of: ' + ', '.join(TestPlanUpdate.PLAN_STATUSES))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_plans_api_v1_test_management_plans_get",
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
      "name": "status",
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
        "title": "Status"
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
        "default": 20,
        "maximum": 100,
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
            "$ref": "#/components/schemas/TestPlanListResponse"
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

## POST `/api/v1/test-management/plans`

Create Plan



Source: [backend/app/routers/test_management_plans.py:146](../../../backend/app/routers/test_management_plans.py#L146).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: TestPlanCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_plan_api_v1_test_management_plans_post",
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
          "$ref": "#/components/schemas/TestPlanCreate"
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
            "$ref": "#/components/schemas/TestPlanResponse"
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

## POST `/api/v1/test-management/plans/ai-create`

Ai Create Plan



Source: [backend/app/routers/test_management_plans.py:376](../../../backend/app/routers/test_management_plans.py#L376).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: AIOptimizePlanRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail=NO_APPROVED_CASES)
HTTPException(status_code=status.HTTP_409_CONFLICT, detail=no_model)
HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=AI_PLAN_NO_ANSWER)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_create_plan_api_v1_test_management_plans_ai_create_post",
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
          "$ref": "#/components/schemas/AIOptimizePlanRequest"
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
            "$ref": "#/components/schemas/TestPlanResponse"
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

## POST `/api/v1/test-management/plans/ai-create/async`

Ai Create Plan Async



Source: [backend/app/routers/test_management_plans.py:442](../../../backend/app/routers/test_management_plans.py#L442).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: AIOptimizePlanRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail=NO_APPROVED_CASES)
HTTPException(status_code=status.HTTP_409_CONFLICT, detail=no_model)
HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail='AI task queue unavailable. Check that the Celery worker and Redis are running.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_create_plan_async_api_v1_test_management_plans_ai_create_async_post",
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
          "$ref": "#/components/schemas/AIOptimizePlanRequest"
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
            "$ref": "#/components/schemas/AITaskEnqueueResponse"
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

## DELETE `/api/v1/test-management/plans/{plan_id}`

Delete Plan

Delete a plan that has no recorded result, with its runs and its history. For a QA lead.

409 for a plan with a result, in any of its runs: set its status to ``archived`` instead.

Source: [backend/app/routers/test_management_plans.py:202](../../../backend/app/routers/test_management_plans.py#L202).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_plan_api_v1_test_management_plans__plan_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
    "204": {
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

## GET `/api/v1/test-management/plans/{plan_id}`

Get Plan



Source: [backend/app/routers/test_management_plans.py:177](../../../backend/app/routers/test_management_plans.py#L177).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_plan_api_v1_test_management_plans__plan_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
            "$ref": "#/components/schemas/TestPlanResponse"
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

## PATCH `/api/v1/test-management/plans/{plan_id}`

Update Plan



Source: [backend/app/routers/test_management_plans.py:187](../../../backend/app/routers/test_management_plans.py#L187).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, payload: TestPlanUpdate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_plan_api_v1_test_management_plans__plan_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
          "$ref": "#/components/schemas/TestPlanUpdate"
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
            "$ref": "#/components/schemas/TestPlanResponse"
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

## POST `/api/v1/test-management/plans/{plan_id}/clone`

Clone Plan

A new draft plan with this plan's cases, their order and priorities, and the versions they are pinned to.

Its dates, the person it is assigned to and its results are not copied.

Source: [backend/app/routers/test_management_plans.py:159](../../../backend/app/routers/test_management_plans.py#L159).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, payload: Optional[TestPlanCloneRequest]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "clone_plan_api_v1_test_management_plans__plan_id__clone_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
          "anyOf": [
            {
              "$ref": "#/components/schemas/TestPlanCloneRequest"
            },
            {
              "type": "null"
            }
          ],
          "title": "Payload"
        }
      }
    }
  },
  "responses": {
    "201": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/TestPlanResponse"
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

## GET `/api/v1/test-management/plans/{plan_id}/export/csv`

Export Test Plan Results Csv

A plan's results as CSV: the same rows and columns as ``/export/xlsx``.

Source: [backend/app/routers/test_management_data_exports.py:193](../../../backend/app/routers/test_management_data_exports.py#L193).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, run_id: Optional[uuid.UUID]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), plan: TestPlan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_plan_results_csv_api_v1_test_management_plans__plan_id__export_csv_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "run_id",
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
        "title": "Run Id"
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
await _plan_results(db, plan, current_user, 'csv', run_id)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/plans/{plan_id}/export/pdf`

Export Test Plan Pdf

Export a test plan to a PDF document.

Source: [backend/app/routers/test_management_exports.py:541](../../../backend/app/routers/test_management_exports.py#L541).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Test plan not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_plan_pdf_api_v1_test_management_plans__plan_id__export_pdf_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
StreamingResponse(buf, media_type='application/pdf', headers={'Content-Disposition': f'attachment; filename=test-plan-{plan_id}.pdf'})
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/plans/{plan_id}/export/word`

Export Test Plan Word

Export a test plan to a Word (.docx) document.

Source: [backend/app/routers/test_management_exports.py:446](../../../backend/app/routers/test_management_exports.py#L446).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Test plan not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_plan_word_api_v1_test_management_plans__plan_id__export_word_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
StreamingResponse(buf, media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', headers={'Content-Disposition': f'attachment; filename=test-plan-{plan_id}.docx'})
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/plans/{plan_id}/export/xlsx`

Export Test Plan Results Xlsx

A plan's results as a workbook: one row per item with the case, the version its result ran
against, the result, the tester, the date, the notes and the duration. With ``run_id``, one run's.

Source: [backend/app/routers/test_management_data_exports.py:180](../../../backend/app/routers/test_management_data_exports.py#L180).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, run_id: Optional[uuid.UUID]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), plan: TestPlan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_plan_results_xlsx_api_v1_test_management_plans__plan_id__export_xlsx_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "run_id",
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
        "title": "Run Id"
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
await _plan_results(db, plan, current_user, 'xlsx', run_id)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/plans/{plan_id}/history`

Get Plan History

The plan's newest versions, newest first (``limit``, at most 100), each with what it changed.

Source: [backend/app/routers/test_management_plans.py:289](../../../backend/app/routers/test_management_plans.py#L289).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), plan=Depends(require_plan_access), limit: int=Query(plan_history_vocab.HISTORY_LIMIT, ge=1, le=plan_history_vocab.HISTORY_LIMIT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_plan_history_api_v1_test_management_plans__plan_id__history_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 100,
        "maximum": 100,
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
              "$ref": "#/components/schemas/TestPlanVersionResponse"
            },
            "title": "Response Get Plan History Api V1 Test Management Plans  Plan Id  History Get",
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

## GET `/api/v1/test-management/plans/{plan_id}/history/{version}`

Get Plan Version

One plan version with its whole item list.

Source: [backend/app/routers/test_management_plans.py:301](../../../backend/app/routers/test_management_plans.py#L301).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, version: int, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_plan_version_api_v1_test_management_plans__plan_id__history__version__get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "version",
      "required": true,
      "schema": {
        "title": "Version",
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
            "$ref": "#/components/schemas/TestPlanVersionDetailResponse"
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

## GET `/api/v1/test-management/plans/{plan_id}/items`

List Plan Items



Source: [backend/app/routers/test_management_plans.py:217](../../../backend/app/routers/test_management_plans.py#L217).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_plan_items_api_v1_test_management_plans__plan_id__items_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
              "$ref": "#/components/schemas/TestPlanItemResponse"
            },
            "title": "Response List Plan Items Api V1 Test Management Plans  Plan Id  Items Get",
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

## POST `/api/v1/test-management/plans/{plan_id}/items`

Add Plan Item



Source: [backend/app/routers/test_management_plans.py:247](../../../backend/app/routers/test_management_plans.py#L247).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, payload: TestPlanItemCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "add_plan_item_api_v1_test_management_plans__plan_id__items_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
          "$ref": "#/components/schemas/TestPlanItemCreate"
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
            "$ref": "#/components/schemas/TestPlanItemResponse"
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

## POST `/api/v1/test-management/plans/{plan_id}/items/bulk`

Add Plan Items

Add up to 500 cases to a plan as one plan version (linking a suite sends one request).

Source: [backend/app/routers/test_management_plans.py:261](../../../backend/app/routers/test_management_plans.py#L261).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, payload: TestPlanItemsBulkCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "add_plan_items_api_v1_test_management_plans__plan_id__items_bulk_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
          "$ref": "#/components/schemas/TestPlanItemsBulkCreate"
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
            "$ref": "#/components/schemas/TestPlanItemsBulkResponse"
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

## POST `/api/v1/test-management/plans/{plan_id}/items/pin-latest`

Pin Plan Items

Pin the named items (or every item) to their case's current version (TM-3 V4).

Source: [backend/app/routers/test_management_plans.py:275](../../../backend/app/routers/test_management_plans.py#L275).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, payload: TestPlanPinLatestRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "pin_plan_items_api_v1_test_management_plans__plan_id__items_pin_latest_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
          "$ref": "#/components/schemas/TestPlanPinLatestRequest"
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
            "$ref": "#/components/schemas/TestPlanPinLatestResponse"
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

## DELETE `/api/v1/test-management/plans/{plan_id}/items/{item_id}`

Remove Plan Item



Source: [backend/app/routers/test_management_plans.py:331](../../../backend/app/routers/test_management_plans.py#L331).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, item_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "remove_plan_item_api_v1_test_management_plans__plan_id__items__item_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "item_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Item Id",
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
    "204": {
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

## PATCH `/api/v1/test-management/plans/{plan_id}/items/{item_id}/execute`

Record Execution

Record a result on a plan. It goes to the plan's newest run too.

Deprecated: record it in a run with
``POST /plan-runs/{plan_run_id}/items/{run_item_id}/results``, where every
earlier result is kept. This route answers as before until the release
that takes the results off the plan items.

Source: [backend/app/routers/test_management_plans.py:345](../../../backend/app/routers/test_management_plans.py#L345).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, item_id: uuid.UUID, payload: ExecuteTestPlanItemRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "deprecated": true,
  "operationId": "record_execution_api_v1_test_management_plans__plan_id__items__item_id__execute_patch",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "item_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Item Id",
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
          "$ref": "#/components/schemas/ExecuteTestPlanItemRequest"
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
            "$ref": "#/components/schemas/TestPlanItemResponse"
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

## POST `/api/v1/test-management/plans/{plan_id}/restore`

Restore Plan

Bring the plan back to an older version, saved as a new version (TM-3 V1).

Source: [backend/app/routers/test_management_plans.py:313](../../../backend/app/routers/test_management_plans.py#L313).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, payload: TestPlanRestoreRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), _plan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "restore_plan_api_v1_test_management_plans__plan_id__restore_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
          "$ref": "#/components/schemas/TestPlanRestoreRequest"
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
            "$ref": "#/components/schemas/TestPlanRestoreResponse"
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

## GET `/api/v1/test-management/plans/{plan_id}/runs`

List Test Plan Runs

The plan's runs, newest first, each with its counts. The newest is the one the plan shows.

Source: [backend/app/routers/test_management_plan_runs.py:66](../../../backend/app/routers/test_management_plan_runs.py#L66).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, page: int=Query(1, ge=1), size: int=Query(20, ge=1, le=vocab.PAGE_SIZE_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), plan: TestPlan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_plan_runs_api_v1_test_management_plans__plan_id__runs_get",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
        "type": "string"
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
        "default": 20,
        "maximum": 200,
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
            "$ref": "#/components/schemas/TestPlanRunListResponse"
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

## POST `/api/v1/test-management/plans/{plan_id}/runs`

Start Test Plan Run

Start a run with every case of the plan, each at its pinned version (else its current one).

The plan then shows this run: its items are not run and its counters start
again. What the runs before it hold does not change. Results recorded
before runs existed are put into a run named "Imported results" first.

With ``environment_ids`` one run is started for each environment. The plan
shows the last of them, which is the one answered; ``started`` has all.

Source: [backend/app/routers/test_management_plan_runs.py:80](../../../backend/app/routers/test_management_plan_runs.py#L80).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_plan_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
plan_id: uuid.UUID, payload: TestPlanRunCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.TESTPLAN_WRITE)), plan: TestPlan=Depends(require_plan_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "start_test_plan_run_api_v1_test_management_plans__plan_id__runs_post",
  "parameters": [
    {
      "in": "path",
      "name": "plan_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Plan Id",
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
          "$ref": "#/components/schemas/TestPlanRunCreate"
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
            "$ref": "#/components/schemas/TestPlanRunStartedResponse"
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

## GET `/api/v1/test-management/requirements`

List Requirements

The project's requirement records by key, retired ones too unless ``status`` says otherwise.

A key that only an AI generation or a knowledge source names has no record,
so it is in the matrix and not here. ``linked_cases`` counts every link, a
retired test case's too: a requirement with one cannot be deleted.

Source: [backend/app/routers/test_management_requirements.py:165](../../../backend/app/routers/test_management_requirements.py#L165).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), status: Optional[str]=Query(None, max_length=20), q: Optional[str]=Query(None, max_length=200), page: int=Query(1, ge=1), size: int=Query(25, ge=1, le=vocab.PAGE_SIZE_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_requirements_api_v1_test_management_requirements_get",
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
      "name": "status",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 20,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Status"
      }
    },
    {
      "in": "query",
      "name": "q",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 200,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Q"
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
        "default": 25,
        "maximum": 100,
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
            "$ref": "#/components/schemas/RequirementListResponse"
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

## POST `/api/v1/test-management/requirements`

Create Requirement

Add a requirement. 409 when the project has one with this key, whatever its capitals.

Source: [backend/app/routers/test_management_requirements.py:188](../../../backend/app/routers/test_management_requirements.py#L188).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: RequirementCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.REQUIREMENT_WRITE))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_requirement_api_v1_test_management_requirements_post",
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
          "$ref": "#/components/schemas/RequirementCreate"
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
            "$ref": "#/components/schemas/RequirementRead"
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

## DELETE `/api/v1/test-management/requirements/{requirement_id}`

Delete Requirement

Delete a requirement that no test case links; 409 otherwise.

Source: [backend/app/routers/test_management_requirements.py:230](../../../backend/app/routers/test_management_requirements.py#L230).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_requirement_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
requirement_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.REQUIREMENT_WRITE)), requirement: Requirement=Depends(require_requirement_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_requirement_api_v1_test_management_requirements__requirement_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "requirement_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Requirement Id",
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
    "204": {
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

## GET `/api/v1/test-management/requirements/{requirement_id}`

Get Requirement

One requirement, with its description.

Source: [backend/app/routers/test_management_requirements.py:201](../../../backend/app/routers/test_management_requirements.py#L201).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_requirement_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
requirement_id: uuid.UUID, db: AsyncSession=Depends(get_db), requirement: Requirement=Depends(require_requirement_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_requirement_api_v1_test_management_requirements__requirement_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "requirement_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Requirement Id",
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
            "$ref": "#/components/schemas/RequirementRead"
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

## PATCH `/api/v1/test-management/requirements/{requirement_id}`

Update Requirement

Change the title, description or link, or retire (``status`` ``retired``) and restore it.

A retired requirement keeps its links and counts nowhere.

Source: [backend/app/routers/test_management_requirements.py:212](../../../backend/app/routers/test_management_requirements.py#L212).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_requirement_access`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
requirement_id: uuid.UUID, payload: RequirementUpdate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.REQUIREMENT_WRITE)), requirement: Requirement=Depends(require_requirement_access)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_requirement_api_v1_test_management_requirements__requirement_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "requirement_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Requirement Id",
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
          "$ref": "#/components/schemas/RequirementUpdate"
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
            "$ref": "#/components/schemas/RequirementRead"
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

## GET `/api/v1/test-management/shared-steps`

List Shared Steps

The project's shared steps by name, with how many test cases have them and how many an older version.

Source: [backend/app/routers/test_management_shared_steps.py:46](../../../backend/app/routers/test_management_shared_steps.py#L46).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_shared_steps_api_v1_test_management_shared_steps_get",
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
            "$ref": "#/components/schemas/SharedStepsListResponse"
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

## POST `/api/v1/test-management/shared-steps`

Create Shared Steps

Add shared steps, at version 1. At most 500 per project, with at most 50 steps each.

Source: [backend/app/routers/test_management_shared_steps.py:58](../../../backend/app/routers/test_management_shared_steps.py#L58).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: SharedStepsCreate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "create_shared_steps_api_v1_test_management_shared_steps_post",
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
          "$ref": "#/components/schemas/SharedStepsCreate"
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
            "$ref": "#/components/schemas/SharedStepsDetailResponse"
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

## DELETE `/api/v1/test-management/shared-steps/{block_id}`

Delete Shared Steps

Take shared steps off the list. The test cases that have them keep the steps.

Source: [backend/app/routers/test_management_shared_steps.py:116](../../../backend/app/routers/test_management_shared_steps.py#L116).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `require_shared_steps_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
block: SharedStepBlock=Depends(require_shared_steps_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "delete_shared_steps_api_v1_test_management_shared_steps__block_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "block_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Block Id",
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
            "$ref": "#/components/schemas/SharedStepsDeleteResponse"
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

## GET `/api/v1/test-management/shared-steps/{block_id}`

Get Shared Steps

The steps as they are now, and the test cases that have them.

Source: [backend/app/routers/test_management_shared_steps.py:76](../../../backend/app/routers/test_management_shared_steps.py#L76).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_shared_steps_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
block: SharedStepBlock=Depends(require_shared_steps_access), db: AsyncSession=Depends(get_db), _user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_shared_steps_api_v1_test_management_shared_steps__block_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "block_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Block Id",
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
            "$ref": "#/components/schemas/SharedStepsDetailResponse"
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

## PATCH `/api/v1/test-management/shared-steps/{block_id}`

Update Shared Steps

Change shared steps. Other steps are a new version, which no test case has until it is updated.

409 when ``expected_version`` is not the current version.

Source: [backend/app/routers/test_management_shared_steps.py:98](../../../backend/app/routers/test_management_shared_steps.py#L98).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `require_shared_steps_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: SharedStepsUpdate, block: SharedStepBlock=Depends(require_shared_steps_access), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_shared_steps_api_v1_test_management_shared_steps__block_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "block_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Block Id",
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
          "$ref": "#/components/schemas/SharedStepsUpdate"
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
            "$ref": "#/components/schemas/SharedStepsDetailResponse"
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

## GET `/api/v1/test-management/shared-steps/{block_id}/versions`

List Shared Steps Versions

The versions of the steps, the newest first.

Source: [backend/app/routers/test_management_shared_steps.py:86](../../../backend/app/routers/test_management_shared_steps.py#L86).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_shared_steps_access`.

Declared Python handler arguments (includes exact role/guard options):

```python
limit: int=Query(200, ge=1, le=200), block: SharedStepBlock=Depends(require_shared_steps_access), db: AsyncSession=Depends(get_db), _user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_shared_steps_versions_api_v1_test_management_shared_steps__block_id__versions_get",
  "parameters": [
    {
      "in": "path",
      "name": "block_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Block Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 200,
        "maximum": 200,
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
              "$ref": "#/components/schemas/SharedStepsVersionResponse"
            },
            "title": "Response List Shared Steps Versions Api V1 Test Management Shared Steps  Block Id  Versions Get",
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

## GET `/api/v1/test-management/strategies`

List Strategies



Source: [backend/app/routers/test_management_strategies.py:68](../../../backend/app/routers/test_management_strategies.py#L68).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=None, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_strategies_api_v1_test_management_strategies_get",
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
              "$ref": "#/components/schemas/TestStrategyResponse"
            },
            "title": "Response List Strategies Api V1 Test Management Strategies Get",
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

## POST `/api/v1/test-management/strategies/ai-generate`

Ai Generate Strategy



Source: [backend/app/routers/test_management_strategies.py:94](../../../backend/app/routers/test_management_strategies.py#L94).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: AIGenerateStrategyRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_generate_strategy_api_v1_test_management_strategies_ai_generate_post",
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
          "$ref": "#/components/schemas/AIGenerateStrategyRequest"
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
            "$ref": "#/components/schemas/TestStrategyResponse"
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

## POST `/api/v1/test-management/strategies/ai-generate/async`

Ai Generate Strategy Async



Source: [backend/app/routers/test_management_strategies.py:111](../../../backend/app/routers/test_management_strategies.py#L111).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: AIGenerateStrategyRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "ai_generate_strategy_async_api_v1_test_management_strategies_ai_generate_async_post",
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
          "$ref": "#/components/schemas/AIGenerateStrategyRequest"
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
            "$ref": "#/components/schemas/AITaskEnqueueResponse"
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

## GET `/api/v1/test-management/strategies/{strategy_id}`

Get Strategy



Source: [backend/app/routers/test_management_strategies.py:124](../../../backend/app/routers/test_management_strategies.py#L124).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
strategy_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_strategy_api_v1_test_management_strategies__strategy_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "strategy_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Strategy Id",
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
            "$ref": "#/components/schemas/TestStrategyResponse"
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

## PUT `/api/v1/test-management/strategies/{strategy_id}`

Update Strategy

Edit the strategy. In a project that requires electronic signatures, setting the status to ``approved``
without a ``signature`` answers 403 with the code ``signature_required``.

Source: [backend/app/routers/test_management_strategies.py:177](../../../backend/app/routers/test_management_strategies.py#L177).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
strategy_id: uuid.UUID, payload: TestStrategyUpdate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER)), request: Request=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=STRATEGY_STATUS_CHANGE_REFUSED)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "update_strategy_api_v1_test_management_strategies__strategy_id__put",
  "parameters": [
    {
      "in": "path",
      "name": "strategy_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Strategy Id",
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
          "$ref": "#/components/schemas/TestStrategyUpdate"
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
            "$ref": "#/components/schemas/TestStrategyResponse"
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

## GET `/api/v1/test-management/strategies/{strategy_id}/export/pdf`

Export Test Strategy Pdf

Export a test strategy to a PDF document.

Source: [backend/app/routers/test_management_exports.py:783](../../../backend/app/routers/test_management_exports.py#L783).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
strategy_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Test strategy not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_strategy_pdf_api_v1_test_management_strategies__strategy_id__export_pdf_get",
  "parameters": [
    {
      "in": "path",
      "name": "strategy_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Strategy Id",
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
StreamingResponse(buf, media_type='application/pdf', headers={'Content-Disposition': f'attachment; filename=test-strategy-{strategy_id}.pdf'})
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/strategies/{strategy_id}/export/word`

Export Test Strategy Word

Export a test strategy to a Word (.docx) document.

Source: [backend/app/routers/test_management_exports.py:666](../../../backend/app/routers/test_management_exports.py#L666).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
strategy_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Test strategy not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_test_strategy_word_api_v1_test_management_strategies__strategy_id__export_word_get",
  "parameters": [
    {
      "in": "path",
      "name": "strategy_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Strategy Id",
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
StreamingResponse(buf, media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', headers={'Content-Disposition': f'attachment; filename=test-strategy-{strategy_id}.docx'})
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/strategies/{strategy_id}/history`

Get Strategy History

The strategy's newest versions, newest first (``limit``, at most 100): each whole document, who saved it
and what it changed. A version whose ``change_type`` is ``approved`` is an approval.

Source: [backend/app/routers/test_management_strategies.py:140](../../../backend/app/routers/test_management_strategies.py#L140).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
strategy_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), limit: int=Query(strategy_history_vocab.HISTORY_LIMIT, ge=1, le=strategy_history_vocab.HISTORY_LIMIT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_strategy_history_api_v1_test_management_strategies__strategy_id__history_get",
  "parameters": [
    {
      "in": "path",
      "name": "strategy_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Strategy Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 100,
        "maximum": 100,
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
              "$ref": "#/components/schemas/TestStrategyVersionResponse"
            },
            "title": "Response Get Strategy History Api V1 Test Management Strategies  Strategy Id  History Get",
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

## POST `/api/v1/test-management/strategies/{strategy_id}/restore`

Restore Strategy

Bring the strategy's text back to an older version, saved as a new version (TM-3 V2).

The status, the label and the approval record stay as they are.

Source: [backend/app/routers/test_management_strategies.py:154](../../../backend/app/routers/test_management_strategies.py#L154).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
strategy_id: uuid.UUID, payload: TestStrategyRestoreRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.TESTER))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "restore_strategy_api_v1_test_management_strategies__strategy_id__restore_post",
  "parameters": [
    {
      "in": "path",
      "name": "strategy_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Strategy Id",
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
          "$ref": "#/components/schemas/TestStrategyRestoreRequest"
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
            "$ref": "#/components/schemas/TestStrategyRestoreResponse"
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

## GET `/api/v1/test-management/strategies/{strategy_id}/signatures`

List Test Strategy Signatures

The electronic signatures on the strategy's approvals, newest first.

Source: [backend/app/routers/test_management_signatures.py:72](../../../backend/app/routers/test_management_signatures.py#L72).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
strategy_id: uuid.UUID, limit: Limit=vocab.LIST_LIMIT, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_strategy_signatures_api_v1_test_management_strategies__strategy_id__signatures_get",
  "parameters": [
    {
      "in": "path",
      "name": "strategy_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Strategy Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 50,
        "maximum": 200,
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
              "$ref": "#/components/schemas/TestSignatureResponse"
            },
            "title": "Response List Test Strategy Signatures Api V1 Test Management Strategies  Strategy Id  Signatures Get",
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

## GET `/api/v1/test-management/suite-owners`

List Suite Owners

Resolve owners for a project's suites.

With ``suite_name`` set, returns a single-item list (or an empty list
when neither an explicit owner nor a project manager is configured —
callers should not rely on a 404 for the empty case so the UI can show
a neutral "Unassigned" badge).

Source: [backend/app/routers/test_management_suite_reviews.py:66](../../../backend/app/routers/test_management_suite_reviews.py#L66).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID=Query(...), suite_name: Optional[str]=Query(None, description='If set, returns the single suite owner.'), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_suite_owners_api_v1_test_management_suite_owners_get",
  "parameters": [
    {
      "in": "query",
      "name": "project_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Project Id",
        "type": "string"
      }
    },
    {
      "description": "If set, returns the single suite owner.",
      "in": "query",
      "name": "suite_name",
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
        "description": "If set, returns the single suite owner.",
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
            "items": {
              "$ref": "#/components/schemas/SuiteOwnerResponse"
            },
            "title": "Response List Suite Owners Api V1 Test Management Suite Owners Get",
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

## PUT `/api/v1/test-management/suite-owners/{suite_name}`

Set Suite Owner

Assign or clear (``owner_user_id=null``) the suite's explicit owner.

Source: [backend/app/routers/test_management_suite_reviews.py:133](../../../backend/app/routers/test_management_suite_reviews.py#L133).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
suite_name: str, payload: SuiteOwnerUpdate, project_id: uuid.UUID=Query(...), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "set_suite_owner_api_v1_test_management_suite_owners__suite_name__put",
  "parameters": [
    {
      "in": "path",
      "name": "suite_name",
      "required": true,
      "schema": {
        "title": "Suite Name",
        "type": "string"
      }
    },
    {
      "in": "query",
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
          "$ref": "#/components/schemas/SuiteOwnerUpdate"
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
            "$ref": "#/components/schemas/SuiteOwnerResponse"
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

## GET `/api/v1/test-management/suite-reviews`

List Suite Reviews



Source: [backend/app/routers/test_management_suite_reviews.py:202](../../../backend/app/routers/test_management_suite_reviews.py#L202).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: uuid.UUID=Query(...), suite_name: Optional[str]=Query(None), state: Optional[str]=Query(None, pattern='^(pending|confirmed|acknowledged|review_later)$'), test_run_id: Optional[uuid.UUID]=Query(None), reviewer_user_id: Optional[uuid.UUID]=Query(None), limit: int=Query(200, ge=1, le=500), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_suite_reviews_api_v1_test_management_suite_reviews_get",
  "parameters": [
    {
      "in": "query",
      "name": "project_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Project Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "suite_name",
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
        "title": "Suite Name"
      }
    },
    {
      "in": "query",
      "name": "state",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "pattern": "^(pending|confirmed|acknowledged|review_later)$",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "State"
      }
    },
    {
      "in": "query",
      "name": "test_run_id",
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
        "title": "Test Run Id"
      }
    },
    {
      "in": "query",
      "name": "reviewer_user_id",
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
        "title": "Reviewer User Id"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 200,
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
          "schema": {
            "items": {
              "$ref": "#/components/schemas/SuiteReviewResponse"
            },
            "title": "Response List Suite Reviews Api V1 Test Management Suite Reviews Get",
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

## GET `/api/v1/test-management/suite-reviews/by-run/{test_run_id}`

List Reviews For Run

All suite reviews for a single run (used by the run-detail page).

Source: [backend/app/routers/test_management_suite_reviews.py:229](../../../backend/app/routers/test_management_suite_reviews.py#L229).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
test_run_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Test run not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_reviews_for_run_api_v1_test_management_suite_reviews_by_run__test_run_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "test_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Test Run Id",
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
              "$ref": "#/components/schemas/SuiteReviewResponse"
            },
            "title": "Response List Reviews For Run Api V1 Test Management Suite Reviews By Run  Test Run Id  Get",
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

## PUT `/api/v1/test-management/suite-reviews/by-run/{test_run_id}/{suite_name}`

Upsert Review For Run Suite

Set the review state for (run, suite). Creates the row on first call.

Non-gating: the AI pipeline already wrote ``AIAnalysis`` rows for this
run independently. This call records the human verdict on top.

Source: [backend/app/routers/test_management_suite_reviews.py:250](../../../backend/app/routers/test_management_suite_reviews.py#L250).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
test_run_id: uuid.UUID, suite_name: str, payload: SuiteReviewUpdate, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail='Test run not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "upsert_review_for_run_suite_api_v1_test_management_suite_reviews_by_run__test_run_id___suite_name__put",
  "parameters": [
    {
      "in": "path",
      "name": "test_run_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Test Run Id",
        "type": "string"
      }
    },
    {
      "in": "path",
      "name": "suite_name",
      "required": true,
      "schema": {
        "title": "Suite Name",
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
          "$ref": "#/components/schemas/SuiteReviewUpdate"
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
            "$ref": "#/components/schemas/SuiteReviewResponse"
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

## GET `/api/v1/test-management/suites`

List Test Suites In Scope

Return test suites grouped by suite_name, combining automation test_cases
(from ingested runs) and manually authored managed_test_cases.

``release_id`` / ``suite_name`` repeat (OR within each). A release keeps
the suites and counts of runs in those releases (manual cases, which never
ran in a release, are then left out); a suite name keeps those suites
(trimmed, case-insensitive). The body stays a JSON list, so a bounded
summary of the analytics envelope (ids and counts, no names, <= 2 KB;
``analytics_meta.header_summary``) travels in the ``X-Analytics-Meta``
header (VIZ-204).

Source: [backend/app/routers/test_management_exports.py:912](../../../backend/app/routers/test_management_exports.py#L912).

Dependency chain: `OAuth2PasswordBearer`, `analytics_scope.<locals>.dependency`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
response: Response, scope: AnalyticsScope=Depends(analytics_scope(_SUITES_SCOPE)), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_test_suites_in_scope_api_v1_test_management_suites_get",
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
rows
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/suites/{suite_name}/cases`

Get Suite Test Cases

Paginated test cases for a suite, merging automation runs +
managed cases. Returns ``{items, total, page, pages, size}``.

Suite-match semantics: per-row ``tc.suite_name`` OR run-level
``tr.primary_suite_name`` — both contribute, so a SDK that stamps
the Java class as the per-row name but ``testlookup.suite`` at the
run level still surfaces the case under the run-level suite.

Source: [backend/app/routers/test_management_exports.py:1417](../../../backend/app/routers/test_management_exports.py#L1417).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
suite_name: str, project_id: Optional[uuid.UUID]=Query(None), page: int=Query(1, ge=1), size: int=Query(25, ge=1, le=500), limit: Optional[int]=Query(None, ge=1, le=500), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_suite_test_cases_api_v1_test_management_suites__suite_name__cases_get",
  "parameters": [
    {
      "in": "path",
      "name": "suite_name",
      "required": true,
      "schema": {
        "title": "Suite Name",
        "type": "string"
      }
    },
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
        "default": 25,
        "maximum": 500,
        "minimum": 1,
        "title": "Size",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maximum": 500,
            "minimum": 1,
            "type": "integer"
          },
          {
            "type": "null"
          }
        ],
        "title": "Limit"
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
empty_page
{'items': result[:size], 'total': total, 'page': page, 'pages': pages, 'size': size}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/suites/{suite_name}/changes`

Get Suite Changes

Return suite membership change events, optionally filtered by run.

Source: [backend/app/routers/test_management_exports.py:1677](../../../backend/app/routers/test_management_exports.py#L1677).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
suite_name: str, run_id: Optional[uuid.UUID]=Query(None), project_id: Optional[uuid.UUID]=Query(None), limit: int=Query(50, ge=1, le=200), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_suite_changes_api_v1_test_management_suites__suite_name__changes_get",
  "parameters": [
    {
      "in": "path",
      "name": "suite_name",
      "required": true,
      "schema": {
        "title": "Suite Name",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "run_id",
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
        "title": "Run Id"
      }
    },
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
      "name": "limit",
      "required": false,
      "schema": {
        "default": 50,
        "maximum": 200,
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
[]
[{'id': str(e.id), 'suite_name': e.suite_name, 'test_fingerprint': e.test_fingerprint, 'test_name': e.test_name, 'event_type': e.event_type, 'run_id': str(e.run_id) if e.run_id else None, 'old_values': e.old_values, 'new_values': e.new_values, 'details': e.details, 'created_at': e.created_at.isoformat() if e.created_at else None} for e in rows]
await suite_cutover.canonical_changes(db, suite_name=suite_name, project_id=project_id, run_id=run_id, limit=limit)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/suites/{suite_name}/deleted`

Get Suite Deleted

Return deleted/needs_review members from the <suite>-deleted bucket.

Source: [backend/app/routers/test_management_exports.py:1728](../../../backend/app/routers/test_management_exports.py#L1728).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
suite_name: str, project_id: Optional[uuid.UUID]=Query(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_suite_deleted_api_v1_test_management_suites__suite_name__deleted_get",
  "parameters": [
    {
      "in": "path",
      "name": "suite_name",
      "required": true,
      "schema": {
        "title": "Suite Name",
        "type": "string"
      }
    },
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
[]
[{'id': str(m.id), 'original_suite': suite_name, 'test_fingerprint': m.test_fingerprint, 'test_name': m.test_name, 'class_name': m.class_name, 'status': m.status, 'review_tag': m.review_tag, 'deleted_at_run_id': str(m.deleted_at_run_id) if m.deleted_at_run_id else None, 'last_seen_run_id': str(m.last_seen_run_id) if m.last_seen_run_id else None, 'created_at': m.created_at.isoformat() if m.created_at else None} for m in rows]
await suite_cutover.canonical_deleted(db, suite_name=suite_name, project_id=project_id)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/suites/{suite_name}/membership`

Get Suite Membership

Return current suite membership records from the traceability model.

Source: [backend/app/routers/test_management_exports.py:1623](../../../backend/app/routers/test_management_exports.py#L1623).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
suite_name: str, project_id: Optional[uuid.UUID]=Query(None), status: Optional[str]=Query(None, pattern='^(active|deleted|needs_review)$'), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_suite_membership_api_v1_test_management_suites__suite_name__membership_get",
  "parameters": [
    {
      "in": "path",
      "name": "suite_name",
      "required": true,
      "schema": {
        "title": "Suite Name",
        "type": "string"
      }
    },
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
      "name": "status",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "pattern": "^(active|deleted|needs_review)$",
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Status"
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
[]
[{'id': str(m.id), 'suite_name': m.suite_name, 'test_fingerprint': m.test_fingerprint, 'test_name': m.test_name, 'class_name': m.class_name, 'source': m.source, 'status': m.status, 'review_tag': m.review_tag, 'last_seen_run_id': str(m.last_seen_run_id) if m.last_seen_run_id else None, 'first_seen_run_id': str(m.first_seen_run_id) if m.first_seen_run_id else None, 'managed_test_case_id': str(m.managed_test_case_id) if m.managed_test_case_id else None, 'created_at': m.created_at.isoformat() if m.created_at else None} for m in rows]
await suite_cutover.canonical_membership(db, suite_name=suite_name, project_id=project_id, status=status)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/suites/{suite_name}/trend`

Get Suite Trend In Scope

Per-day trend points for one suite over the time window.

``release_id`` repeats (OR) and keeps the runs of those releases. The
suite is the path segment; a ``suite_name`` query parameter cannot widen
or narrow it and is reported in ``meta.ignored_filters``.

Source: [backend/app/routers/test_management_exports.py:1324](../../../backend/app/routers/test_management_exports.py#L1324).

Dependency chain: `OAuth2PasswordBearer`, `analytics_scope.<locals>.dependency`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
suite_name: str, request: Request, scope: AnalyticsScope=Depends(analytics_scope(_SUITE_TREND_SCOPE)), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_suite_trend_in_scope_api_v1_test_management_suites__suite_name__trend_get",
  "parameters": [
    {
      "in": "path",
      "name": "suite_name",
      "required": true,
      "schema": {
        "title": "Suite Name",
        "type": "string"
      }
    },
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
      "description": "Window in days, 1-365.",
      "in": "query",
      "name": "days",
      "required": false,
      "schema": {
        "default": 30,
        "description": "Window in days, 1-365.",
        "title": "Days",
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
{**body, 'meta': meta}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/traceability/export`

Export Traceability

The project's requirements and the cases linked to each: key, title, state, case, link type, last result.

Needs requirement traceability on for the project (404 otherwise, like the
Traceability tab's reads). ``format`` is ``csv``, ``xlsx`` or ``json``.
With ``release_id`` only results of that release's closed runs count; with
``baseline_id`` the links are those of the baseline's frozen cases, and only
results of the frozen versions count. Without test plan runs the result
columns are empty.

Source: [backend/app/routers/test_management_data_exports.py:208](../../../backend/app/routers/test_management_data_exports.py#L208).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), format: str=Query('csv'), release_id: Optional[uuid.UUID]=Query(None), baseline_id: Optional[uuid.UUID]=Query(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=404, detail=TRACEABILITY_OFF)
HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "export_traceability_api_v1_test_management_traceability_export_get",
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
      "name": "format",
      "required": false,
      "schema": {
        "default": "csv",
        "title": "Format",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "release_id",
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
        "title": "Release Id"
      }
    },
    {
      "in": "query",
      "name": "baseline_id",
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
        "title": "Baseline Id"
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
await _send(db, table, fmt, action=download_audit.TRACEABILITY_DOWNLOADED, project_id=project_id, actor=current_user)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/test-management/traceability/gaps`

Get Traceability Gaps

The project's uncovered requirements, paged, and the cases linking none.

Source: [backend/app/routers/test_management_library.py:348](../../../backend/app/routers/test_management_library.py#L348).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), page: int=Query(1, ge=1), size: int=Query(25, ge=1, le=100), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_traceability_gaps_api_v1_test_management_traceability_gaps_get",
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
        "default": 25,
        "maximum": 100,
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
            "$ref": "#/components/schemas/TraceabilityGapsResponse"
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

## GET `/api/v1/test-management/traceability/look-up`

Get Requirement Lookup

Where the project's requirement keys are looked up, how the last look-up went, and what can be chosen.

Source: [backend/app/routers/test_management_requirements.py:99](../../../backend/app/routers/test_management_requirements.py#L99).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_requirement_lookup_api_v1_test_management_traceability_look_up_get",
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
            "$ref": "#/components/schemas/RequirementLookupSettings"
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

## POST `/api/v1/test-management/traceability/look-up`

Look Up Requirements Now

Look the project's keys up again now, also those that were looked up today.

Source: [backend/app/routers/test_management_requirements.py:139](../../../backend/app/routers/test_management_requirements.py#L139).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: RequirementLookupRequest, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.REQUIREMENT_WRITE))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=409, detail=reason)
HTTPException(status_code=409, detail=vocab.LOOKUP_OFF)
HTTPException(status_code=503, detail='The task queue is unavailable, so nothing was looked up. Try again later.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "look_up_requirements_now_api_v1_test_management_traceability_look_up_post",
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
          "$ref": "#/components/schemas/RequirementLookupRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "202": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/RequirementLookupQueued"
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

## PUT `/api/v1/test-management/traceability/look-up`

Set Requirement Lookup

Choose Jira, GitHub or GitLab, or null for nowhere. A tracker that is not connected answers 409 with why.

The first look-up is queued at once. After that the keys are looked up
every hour, each one at most once a day.

Source: [backend/app/routers/test_management_requirements.py:113](../../../backend/app/routers/test_management_requirements.py#L113).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: RequirementLookupChoice, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.REQUIREMENT_WRITE))
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=409, detail=reason)
HTTPException(status_code=422, detail=vocab.TRACKER_INVALID)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "set_requirement_lookup_api_v1_test_management_traceability_look_up_put",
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
          "$ref": "#/components/schemas/RequirementLookupChoice"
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
            "$ref": "#/components/schemas/RequirementLookupSettings"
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

## GET `/api/v1/test-management/traceability/matrix`

Get Requirement Matrix

The project's requirements with the test cases that link each one and what came of them.

``coverage`` says what the links alone say (``verified``,
``partly_verified``, ``related_only``, ``no_link``); ``result`` what closed
test plan runs say (``verified``, ``partly_verified``, ``failed``,
``blocked``, ``not_run``, ``not_covered``). ``release_id`` counts only the
runs of that release. ``baseline_id`` takes the links as they were frozen
and only results recorded against the frozen versions. ``key`` gives the one
requirement with that key, whatever its capitals. The totals in
``summary`` are those of every requirement, whatever the filters.

Source: [backend/app/routers/test_management_requirements.py:62](../../../backend/app/routers/test_management_requirements.py#L62).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: Optional[uuid.UUID]=Query(None), release_id: Optional[uuid.UUID]=Query(None), baseline_id: Optional[uuid.UUID]=Query(None), key: Optional[str]=Query(None, max_length=200), q: Optional[str]=Query(None, max_length=200), coverage: Optional[str]=Query(None, max_length=20), result: Optional[str]=Query(None, max_length=20), page: int=Query(1, ge=1), size: int=Query(25, ge=1, le=vocab.PAGE_SIZE_MAX), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "get_requirement_matrix_api_v1_test_management_traceability_matrix_get",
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
      "name": "release_id",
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
        "title": "Release Id"
      }
    },
    {
      "in": "query",
      "name": "baseline_id",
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
        "title": "Baseline Id"
      }
    },
    {
      "in": "query",
      "name": "key",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 200,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Key"
      }
    },
    {
      "in": "query",
      "name": "q",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 200,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Q"
      }
    },
    {
      "in": "query",
      "name": "coverage",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 20,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Coverage"
      }
    },
    {
      "in": "query",
      "name": "result",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 20,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Result"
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
        "default": 25,
        "maximum": 100,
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
            "$ref": "#/components/schemas/RequirementMatrixResponse"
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
