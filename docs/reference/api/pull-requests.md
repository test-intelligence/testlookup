# Pull Requests API

[Documentation home](../../README.md) · [Regeneration](../../maintainers/maintenance.md)

Generated from tracked source by `scripts/generate_reference.py`. Do not edit by hand. What the checks cover is recorded in [verification](../../maintainers/verification.md).

## GET `/api/v1/projects/{project_id}/change-requests`

List Pull Requests

Filter this project's tracked requests by number, title, author, repository or state.

Source: [backend/app/routers/change_requests.py:192](../../../backend/app/routers/change_requests.py#L192).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: UUID, state: PrState | None=None, authorship: pr_authorship.Label | None=None, snapshot_state: SnapshotState | None=None, q: str=Query('', max_length=150), offset: int=Query(0, ge=0, le=1000000), limit: int=Query(25, ge=1, le=100), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _: User=Depends(require_project_access())
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(422, 'Invalid search text.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_pull_requests_api_v1_projects__project_id__change_requests_get",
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
      "in": "query",
      "name": "state",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "enum": [
              "open",
              "draft",
              "merged",
              "closed"
            ],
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
      "name": "authorship",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "enum": [
              "agent",
              "person",
              "unknown"
            ],
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Authorship"
      }
    },
    {
      "in": "query",
      "name": "snapshot_state",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "enum": [
              "received",
              "fetching",
              "ready",
              "generating",
              "drafted",
              "no_tests",
              "skipped",
              "failed",
              "superseded"
            ],
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Snapshot State"
      }
    },
    {
      "in": "query",
      "name": "q",
      "required": false,
      "schema": {
        "default": "",
        "maxLength": 150,
        "title": "Q",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "offset",
      "required": false,
      "schema": {
        "default": 0,
        "maximum": 1000000,
        "minimum": 0,
        "title": "Offset",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "limit",
      "required": false,
      "schema": {
        "default": 25,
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
            "$ref": "#/components/schemas/PullRequestPage"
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

## GET `/api/v1/projects/{project_id}/change-requests/measures`

Pull Request Measures

Summarize decisions, pending PRs and metered cost for a rolling number of days.

Source: [backend/app/routers/change_requests.py:174](../../../backend/app/routers/change_requests.py#L174).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: UUID, days: int=Query(30, ge=1, le=365), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD)), _: User=Depends(require_project_access())
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(403, 'Project QA lead access is required.')
HTTPException(404, 'Project not found.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "pull_request_measures_api_v1_projects__project_id__change_requests_measures_get",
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
      "in": "query",
      "name": "days",
      "required": false,
      "schema": {
        "default": 30,
        "maximum": 365,
        "minimum": 1,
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
          "schema": {
            "$ref": "#/components/schemas/Measures"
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

## POST `/api/v1/projects/{project_id}/change-requests/upload`

Upload Change

Report a CI snapshot using this project's write key, without contacting a host.

Source: [backend/app/routers/build_changes.py:64](../../../backend/app/routers/build_changes.py#L64).

Dependency chain: `OAuth2PasswordBearer`, `get_api_key_context`, `get_current_user_or_api_key`, `get_db`, `require_project_ingest_key`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: UUID, request: Request, user: User=Depends(require_project_ingest_key), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(403, 'Pull request drafts are disabled for this project.')
HTTPException(404, 'Active project not found.')
HTTPException(409, 'This build conflicts with a previously reported snapshot.')
HTTPException(422, 'Invalid build change report.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "upload_change_api_v1_projects__project_id__change_requests_upload_post",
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
          "additionalProperties": false,
          "properties": {
            "base_branch": {
              "maxLength": 255,
              "minLength": 1,
              "title": "Base Branch",
              "type": "string"
            },
            "base_sha": {
              "pattern": "^(?:[a-f0-9]{40}|[a-f0-9]{64})$",
              "title": "Base Sha",
              "type": "string"
            },
            "files": {
              "items": {
                "additionalProperties": false,
                "properties": {
                  "content": {
                    "anyOf": [
                      {
                        "type": "string"
                      },
                      {
                        "type": "null"
                      }
                    ],
                    "title": "Content"
                  },
                  "omitted": {
                    "anyOf": [
                      {
                        "enum": [
                          "excluded",
                          "binary",
                          "limit",
                          "unavailable",
                          "generated",
                          "lockfile"
                        ],
                        "type": "string"
                      },
                      {
                        "type": "null"
                      }
                    ],
                    "title": "Omitted"
                  },
                  "patch": {
                    "anyOf": [
                      {
                        "type": "string"
                      },
                      {
                        "type": "null"
                      }
                    ],
                    "title": "Patch"
                  },
                  "path": {
                    "maxLength": 1024,
                    "minLength": 1,
                    "title": "Path",
                    "type": "string"
                  }
                },
                "required": [
                  "path"
                ],
                "title": "BuildFile",
                "type": "object"
              },
              "maxItems": 3000,
              "title": "Files",
              "type": "array"
            },
            "head_sha": {
              "pattern": "^(?:[a-f0-9]{40}|[a-f0-9]{64})$",
              "title": "Head Sha",
              "type": "string"
            },
            "number": {
              "exclusiveMaximum": 9223372036854775808,
              "exclusiveMinimum": 0,
              "title": "Number",
              "type": "integer"
            },
            "repository": {
              "maxLength": 300,
              "minLength": 1,
              "pattern": "^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)+$",
              "title": "Repository",
              "type": "string"
            },
            "title": {
              "maxLength": 512,
              "minLength": 1,
              "title": "Title",
              "type": "string"
            },
            "unlisted_files": {
              "default": 0,
              "maximum": 2147483647,
              "minimum": 0,
              "title": "Unlisted Files",
              "type": "integer"
            }
          },
          "required": [
            "repository",
            "number",
            "base_sha",
            "head_sha",
            "base_branch",
            "title",
            "files"
          ],
          "title": "BuildReport",
          "type": "object"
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
            "$ref": "#/components/schemas/Receipt"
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

## GET `/api/v1/projects/{project_id}/change-requests/{change_request_id}`

Pull Request Detail

Read snapshot history and runs that specify this repository and PR number.

Source: [backend/app/routers/change_requests.py:449](../../../backend/app/routers/change_requests.py#L449).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: UUID, change_request_id: UUID, snapshot_offset: int=Query(0, ge=0, le=1000000), run_offset: int=Query(0, ge=0, le=1000000), limit: int=Query(20, ge=1, le=100), db: AsyncSession=Depends(get_db), current_user: User=Depends(get_current_active_user), _: User=Depends(require_project_access())
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(403, 'Use the drafting status endpoint for project agents.')
HTTPException(404, 'Pull request not found.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "pull_request_detail_api_v1_projects__project_id__change_requests__change_request_id__get",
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
      "in": "path",
      "name": "change_request_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Change Request Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "snapshot_offset",
      "required": false,
      "schema": {
        "default": 0,
        "maximum": 1000000,
        "minimum": 0,
        "title": "Snapshot Offset",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "run_offset",
      "required": false,
      "schema": {
        "default": 0,
        "maximum": 1000000,
        "minimum": 0,
        "title": "Run Offset",
        "type": "integer"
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
            "$ref": "#/components/schemas/PullRequestDetail"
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

## POST `/api/v1/projects/{project_id}/change-requests/{change_request_id}/authorship`

Correct Authorship

Correct an advisory label for this PR, including subsequent revisions.

Source: [backend/app/routers/change_requests.py:387](../../../backend/app/routers/change_requests.py#L387).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: UUID, change_request_id: UUID, payload: pr_authorship.Correction, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_ENGINEER)), _: User=Depends(require_project_access())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "correct_authorship_api_v1_projects__project_id__change_requests__change_request_id__authorship_post",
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
      "in": "path",
      "name": "change_request_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Change Request Id",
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
          "$ref": "#/components/schemas/Correction"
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

## POST `/api/v1/projects/{project_id}/change-requests/{change_request_id}/generate`

Generate Again

Queue exactly the attempt reviewed by this project member.

Source: [backend/app/routers/change_requests.py:401](../../../backend/app/routers/change_requests.py#L401).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: UUID, change_request_id: UUID, payload: GenerateRequest, approval_id: UUID | None=Header(None, alias=EXECUTION_HEADER), db: AsyncSession=Depends(get_db), current_user: User=Depends(require_permission(Permission.PR_DRAFT_REQUEST)), _: User=Depends(require_project_access())
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(403, 'Only a reviewer or a registered project agent can request drafts.')
HTTPException(404, 'Pull request not found.')
HTTPException(409, conflict)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "generate_again_api_v1_projects__project_id__change_requests__change_request_id__generate_post",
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
      "in": "path",
      "name": "change_request_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Change Request Id",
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
          "$ref": "#/components/schemas/GenerateRequest"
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
            "$ref": "#/components/schemas/SnapshotRead"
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

## GET `/api/v1/projects/{project_id}/change-requests/{change_request_id}/status`

Draft Status

Read drafting progress for the current head, including undecided draft counts.

Source: [backend/app/routers/change_requests.py:253](../../../backend/app/routers/change_requests.py#L253).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: UUID, change_request_id: UUID, db: AsyncSession=Depends(get_db), _member: User=Depends(require_project_access())
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(404, 'Pull request not found.')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "draft_status_api_v1_projects__project_id__change_requests__change_request_id__status_get",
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
      "in": "path",
      "name": "change_request_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Change Request Id",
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
            "$ref": "#/components/schemas/DraftStatus"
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

## PUT `/api/v1/projects/{project_id}/pr-draft-cases/{case_id}/visibility`

Change Case Visibility

Set whether an accepted pull request case is hidden from project agents.

Source: [backend/app/routers/change_requests.py:373](../../../backend/app/routers/change_requests.py#L373).

Dependency chain: `OAuth2PasswordBearer`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_project_access.<locals>._check`, `require_role.<locals>._check`.

Declared Python handler arguments (includes exact role/guard options):

```python
project_id: UUID, case_id: UUID, payload: hidden_pr_cases.Visibility, db: AsyncSession=Depends(get_db), current_user: User=Depends(require_role(UserRole.QA_LEAD)), _: User=Depends(require_project_access())
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "change_case_visibility_api_v1_projects__project_id__pr_draft_cases__case_id__visibility_put",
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
          "$ref": "#/components/schemas/Visibility"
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
