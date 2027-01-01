# Scim 2 0 API

[Documentation home](../../README.md) · [Regeneration](../../maintainers/maintenance.md)

Generated from tracked source by `scripts/generate_reference.py`. Do not edit by hand. What the checks cover is recorded in [verification](../../maintainers/verification.md).

## GET `/api/v1/scim/v2/Groups`

Scim List Groups

SCIM 2.0: list groups (W20 ADM-09); ``filter=displayName eq "<name>"`` only.

Source: [backend/app/routers/scim.py:987](../../../backend/app/routers/scim.py#L987).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db), filter: str | None=None, startIndex: int=Query(1, ge=1), count: int=Query(100, ge=0, le=500)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail={'detail': 'Only displayName eq "<name>" is supported', 'scimType': 'invalidFilter'})
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_list_groups_api_v1_scim_v2_Groups_get",
  "parameters": [
    {
      "in": "query",
      "name": "filter",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Filter"
      }
    },
    {
      "in": "query",
      "name": "startIndex",
      "required": false,
      "schema": {
        "default": 1,
        "minimum": 1,
        "title": "Startindex",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "count",
      "required": false,
      "schema": {
        "default": 100,
        "maximum": 500,
        "minimum": 0,
        "title": "Count",
        "type": "integer"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
{'schemas': ['urn:ietf:params:scim:api:messages:2.0:ListResponse'], 'totalResults': len(groups), 'startIndex': startIndex, 'itemsPerPage': len(resources), 'Resources': resources}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/scim/v2/Groups`

Scim Create Group

SCIM 2.0: create a group; its members' project memberships follow the group's mappings.

Source: [backend/app/routers/scim.py:1027](../../../backend/app/routers/scim.py#L1027).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail={'detail': 'displayName is required', 'scimType': 'invalidValue'})
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_create_group_api_v1_scim_v2_Groups_post",
  "responses": {
    "201": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
    }
  },
  "security": [
    {
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_group_resource(group, await _group_members(db, group.id, scim_token.sso_config_id), _base(request))
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## DELETE `/api/v1/scim/v2/Groups/{group_id}`

Scim Delete Group

SCIM 2.0: delete a group; memberships it alone granted are removed.

Source: [backend/app/routers/scim.py:1135](../../../backend/app/routers/scim.py#L1135).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
group_id: uuid.UUID, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_delete_group_api_v1_scim_v2_Groups__group_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "group_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Group Id",
        "type": "string"
      }
    }
  ],
  "responses": {
    "204": {
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

## GET `/api/v1/scim/v2/Groups/{group_id}`

Scim Get Group

SCIM 2.0: one group with its members.

Source: [backend/app/routers/scim.py:1015](../../../backend/app/routers/scim.py#L1015).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
group_id: uuid.UUID, request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_get_group_api_v1_scim_v2_Groups__group_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "group_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Group Id",
        "type": "string"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_group_resource(group, await _group_members(db, group.id, scim_token.sso_config_id), _base(request))
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## PATCH `/api/v1/scim/v2/Groups/{group_id}`

Scim Patch Group

SCIM 2.0 PatchOp on ``members`` (add / remove / replace, and ``members[value eq "<id>"]``) and ``displayName``.

Source: [backend/app/routers/scim.py:1079](../../../backend/app/routers/scim.py#L1079).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
group_id: uuid.UUID, request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail={'detail': 'Invalid member value', 'scimType': 'invalidValue'})
HTTPException(status_code=400, detail={'detail': 'Operations are required', 'scimType': 'invalidSyntax'})
HTTPException(status_code=400, detail={'detail': 'displayName is required', 'scimType': 'invalidValue'})
HTTPException(status_code=400, detail={'detail': f'Unsupported op {kind!r}', 'scimType': 'invalidSyntax'})
HTTPException(status_code=400, detail={'detail': f'Unsupported patch path {path!r}', 'scimType': 'invalidPath'})
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_patch_group_api_v1_scim_v2_Groups__group_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "group_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Group Id",
        "type": "string"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_group_resource(group, await _group_members(db, group.id, scim_token.sso_config_id), _base(request))
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## PUT `/api/v1/scim/v2/Groups/{group_id}`

Scim Replace Group

SCIM 2.0: replace a group's name and members.

Source: [backend/app/routers/scim.py:1055](../../../backend/app/routers/scim.py#L1055).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
group_id: uuid.UUID, request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail={'detail': 'displayName is required', 'scimType': 'invalidValue'})
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_replace_group_api_v1_scim_v2_Groups__group_id__put",
  "parameters": [
    {
      "in": "path",
      "name": "group_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Group Id",
        "type": "string"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_group_resource(group, await _group_members(db, group.id, scim_token.sso_config_id), _base(request))
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/scim/v2/ResourceTypes`

Scim Resource Types

SCIM 2.0: List provisionable resource types.

Source: [backend/app/routers/scim.py:357](../../../backend/app/routers/scim.py#L357).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
request: Request, _scim_token: SCIMToken=Depends(verify_scim_bearer)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_resource_types_api_v1_scim_v2_ResourceTypes_get",
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
    }
  },
  "security": [
    {
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
discovery_list([user_resource_type(_scim_base_url(request)), group_resource_type(_scim_base_url(request))])
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/scim/v2/ResourceTypes/{resource_type}`

Scim Resource Type

SCIM 2.0: Retrieve one provisionable resource type.

Source: [backend/app/routers/scim.py:366](../../../backend/app/routers/scim.py#L366).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
resource_type: str, request: Request, _scim_token: SCIMToken=Depends(verify_scim_bearer)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Resource type not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_resource_type_api_v1_scim_v2_ResourceTypes__resource_type__get",
  "parameters": [
    {
      "in": "path",
      "name": "resource_type",
      "required": true,
      "schema": {
        "title": "Resource Type",
        "type": "string"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
group_resource_type(_scim_base_url(request))
user_resource_type(_scim_base_url(request))
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/scim/v2/Schemas`

Scim Schemas

SCIM 2.0: List supported resource schemas.

Source: [backend/app/routers/scim.py:380](../../../backend/app/routers/scim.py#L380).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
request: Request, _scim_token: SCIMToken=Depends(verify_scim_bearer)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_schemas_api_v1_scim_v2_Schemas_get",
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
    }
  },
  "security": [
    {
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
discovery_list([user_schema(_scim_base_url(request)), group_schema(_scim_base_url(request))])
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/scim/v2/Schemas/{schema_uri}`

Scim Schema

SCIM 2.0: Retrieve one supported resource schema.

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_schema_api_v1_scim_v2_Schemas__schema_uri__get",
  "parameters": [
    {
      "in": "path",
      "name": "schema_uri",
      "required": true,
      "schema": {
        "title": "Schema Uri",
        "type": "string"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/scim/v2/ServiceProviderConfig`

Scim Service Provider Config

SCIM 2.0: Discover implemented protocol capabilities.

Source: [backend/app/routers/scim.py:348](../../../backend/app/routers/scim.py#L348).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
request: Request, _scim_token: SCIMToken=Depends(verify_scim_bearer)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_service_provider_config_api_v1_scim_v2_ServiceProviderConfig_get",
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
    }
  },
  "security": [
    {
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
service_provider_configuration(_scim_base_url(request))
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## GET `/api/v1/scim/v2/Users`

Scim List

SCIM 2.0: List users.

Source: [backend/app/routers/scim.py:403](../../../backend/app/routers/scim.py#L403).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
request: Request, startIndex: int=Query(1, description='1-based start index (values below 1 become 1)'), count: int=Query(100, description="Requested page size (coerced to the provider's 200-item cap)"), filter: str | None=None, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db), attributes: str | None=None, excludedAttributes: str | None=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={'detail': str(exc), 'scimType': 'invalidFilter'})
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_list_api_v1_scim_v2_Users_get",
  "parameters": [
    {
      "description": "1-based start index (values below 1 become 1)",
      "in": "query",
      "name": "startIndex",
      "required": false,
      "schema": {
        "default": 1,
        "description": "1-based start index (values below 1 become 1)",
        "title": "Startindex",
        "type": "integer"
      }
    },
    {
      "description": "Requested page size (coerced to the provider's 200-item cap)",
      "in": "query",
      "name": "count",
      "required": false,
      "schema": {
        "default": 100,
        "description": "Requested page size (coerced to the provider's 200-item cap)",
        "title": "Count",
        "type": "integer"
      }
    },
    {
      "in": "query",
      "name": "filter",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Filter"
      }
    },
    {
      "in": "query",
      "name": "attributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Attributes"
      }
    },
    {
      "in": "query",
      "name": "excludedAttributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Excludedattributes"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
SCIMListResponse(totalResults=total, startIndex=start_index, itemsPerPage=len(users), Resources=resources)
{'schemas': ['urn:ietf:params:scim:api:messages:2.0:ListResponse'], 'totalResults': total, 'startIndex': start_index, 'itemsPerPage': len(users), 'Resources': resources}
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/scim/v2/Users`

Scim Create

SCIM 2.0: Create a user.

Source: [backend/app/routers/scim.py:485](../../../backend/app/routers/scim.py#L485).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
payload: SCIMUserRequest, request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db), attributes: str | None=None, excludedAttributes: str | None=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail='groups contain conflicting or invalid values')
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='At least one email is required')
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='emails must contain valid values and at most one primary')
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='externalId is required for an IdP-bound SCIM token')
HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_create_api_v1_scim_v2_Users_post",
  "parameters": [
    {
      "in": "query",
      "name": "attributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Attributes"
      }
    },
    {
      "in": "query",
      "name": "excludedAttributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Excludedattributes"
      }
    }
  ],
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/SCIMUserRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "201": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_scim_projected_user(user_to_scim_resource(user, base_url, identities.get(user.id)), projection)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## DELETE `/api/v1/scim/v2/Users/{user_id}`

Scim Delete

SCIM 2.0: Delete a user — deactivate (soft-delete) by default, or erase the person's data when the
operator setting ``scim_delete_action`` is ``erase`` (W38).

Deactivate (the default): the account is switched off and kept; a later ``GET`` still answers it with
``active: false``. Erase: the W31 erasure with the identity provider as the requester — the account is locked
out at once (sessions, tokens and keys) in this request's one commit, the person's data is pseudonymised by the
worker afterwards, and a pending erasure request of theirs is accepted. A retry while that erasure runs, or a
``DELETE`` of an erased account, changes nothing. When the erasure is refused (a service account, an export
still running) the account is deactivated instead and the refusal is recorded as a failed identity event.
Each of those cases answers 204 with no body.

The last active administrator is never deactivated or erased over SCIM: the request is refused with 409 and
the account stays active. A token that is not bound to an identity provider reaches only accounts that SCIM
created or that have a federated link; any other id answers 404.

Source: [backend/app/routers/scim.py:818](../../../backend/app/routers/scim.py#L818).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
user_id: uuid.UUID, request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_delete_api_v1_scim_v2_Users__user_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "user_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "User Id",
        "type": "string"
      }
    }
  ],
  "responses": {
    "204": {
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

## GET `/api/v1/scim/v2/Users/{user_id}`

Scim Get

SCIM 2.0: Get a single user.

Source: [backend/app/routers/scim.py:460](../../../backend/app/routers/scim.py#L460).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
user_id: uuid.UUID, request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db), attributes: str | None=None, excludedAttributes: str | None=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='User not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_get_api_v1_scim_v2_Users__user_id__get",
  "parameters": [
    {
      "in": "path",
      "name": "user_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "User Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "attributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Attributes"
      }
    },
    {
      "in": "query",
      "name": "excludedAttributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Excludedattributes"
      }
    }
  ],
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_scim_projected_user(user_to_scim_resource(user, base_url, identities.get(user.id)), projection)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## PATCH `/api/v1/scim/v2/Users/{user_id}`

Scim Patch

SCIM 2.0: Patch (partial update) a user.

Source: [backend/app/routers/scim.py:628](../../../backend/app/routers/scim.py#L628).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
user_id: uuid.UUID, payload: SCIMPatchRequestPayload, request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db), attributes: str | None=None, excludedAttributes: str | None=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail='At least one PATCH operation is required')
HTTPException(status_code=400, detail='active must be a boolean')
HTTPException(status_code=400, detail='emails must contain a valid value')
HTTPException(status_code=400, detail='groups must be an array')
HTTPException(status_code=400, detail=f'Unsupported PATCH operation: {op.op}')
HTTPException(status_code=400, detail=f'Unsupported PATCH path: {op.path}')
HTTPException(status_code=400, detail=str(exc))
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='externalId updates require an IdP-bound SCIM token')
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_patch_api_v1_scim_v2_Users__user_id__patch",
  "parameters": [
    {
      "in": "path",
      "name": "user_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "User Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "attributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Attributes"
      }
    },
    {
      "in": "query",
      "name": "excludedAttributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Excludedattributes"
      }
    }
  ],
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/SCIMPatchRequestPayload"
        }
      }
    },
    "required": true
  },
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_scim_projected_user(user_to_scim_resource(user, base_url, identities.get(user.id)), projection)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## PUT `/api/v1/scim/v2/Users/{user_id}`

Scim Replace

SCIM 2.0: Replace (full update) a user.

Source: [backend/app/routers/scim.py:552](../../../backend/app/routers/scim.py#L552).

Dependency chain: `HTTPBearer`, `get_db`, `verify_scim_bearer`.

Declared Python handler arguments (includes exact role/guard options):

```python
user_id: uuid.UUID, payload: SCIMUserRequest, request: Request, scim_token: SCIMToken=Depends(verify_scim_bearer), db: AsyncSession=Depends(get_db), attributes: str | None=None, excludedAttributes: str | None=None
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=400, detail='groups contain conflicting or invalid values')
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='At least one email is required')
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='emails must contain valid values and at most one primary')
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='externalId is required for an IdP-bound SCIM token')
HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "scim_replace_api_v1_scim_v2_Users__user_id__put",
  "parameters": [
    {
      "in": "path",
      "name": "user_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "User Id",
        "type": "string"
      }
    },
    {
      "in": "query",
      "name": "attributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Attributes"
      }
    },
    {
      "in": "query",
      "name": "excludedAttributes",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "Excludedattributes"
      }
    }
  ],
  "requestBody": {
    "content": {
      "application/json": {
        "schema": {
          "$ref": "#/components/schemas/SCIMUserRequest"
        }
      }
    },
    "required": true
  },
  "responses": {
    "200": {
      "content": {
        "application/scim+json": {
          "schema": {}
        }
      },
      "description": "Successful Response"
    },
    "401": {
      "content": {
        "application/scim+json": {
          "schema": {
            "$ref": "#/components/schemas/SCIMErrorResponse"
          }
        }
      },
      "description": "Missing or invalid SCIM bearer token",
      "headers": {
        "WWW-Authenticate": {
          "schema": {
            "const": "Bearer",
            "type": "string"
          }
        }
      }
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
      "SCIMBearer": []
    }
  ]
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
_scim_projected_user(user_to_scim_resource(user, base_url, identities.get(user.id)), projection)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.
