# Oauth API

[Documentation home](../../README.md) · [Regeneration](../../maintainers/maintenance.md)

Generated from tracked source by `scripts/generate_reference.py`. Do not edit by hand. What the checks cover is recorded in [verification](../../maintainers/verification.md).

## GET `/.well-known/oauth-authorization-server`

Authorization Server Metadata

Where an MCP client signs a person in (RFC 8414).

Source: [backend/app/routers/oauth.py:84](../../../backend/app/routers/oauth.py#L84).

Dependency chain: `_oauth_is_on`.

Declared Python handler arguments (includes exact role/guard options):

```python

```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "authorization_server_metadata__well_known_oauth_authorization_server_get",
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "additionalProperties": true,
            "title": "Response Authorization Server Metadata  Well Known Oauth Authorization Server Get",
            "type": "object"
          }
        }
      },
      "description": "Successful Response"
    }
  }
}
```

## POST `/api/v1/oauth/authorize/decision`

Decide Authorization

Record the person's answer and say where to send the browser.

Source: [backend/app/routers/oauth.py:389](../../../backend/app/routers/oauth.py#L389).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_person`.

Declared Python handler arguments (includes exact role/guard options):

```python
body: ConsentDecisionIn, db: AsyncSession=Depends(get_db), current_user: User=Depends(signed_in_person)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "decide_authorization_api_v1_oauth_authorize_decision_post",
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
          "$ref": "#/components/schemas/ConsentDecisionIn"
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
            "$ref": "#/components/schemas/ConsentDecisionOut"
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

## POST `/api/v1/oauth/authorize/review`

Review Authorization

Check an assistant's sign-in request and say what the person is being asked.

Source: [backend/app/routers/oauth.py:316](../../../backend/app/routers/oauth.py#L316).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_person`.

Declared Python handler arguments (includes exact role/guard options):

```python
body: ReviewIn, db: AsyncSession=Depends(get_db), current_user: User=Depends(signed_in_person)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "review_authorization_api_v1_oauth_authorize_review_post",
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
          "$ref": "#/components/schemas/ReviewIn"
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
            "$ref": "#/components/schemas/ReviewOut"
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

## GET `/api/v1/oauth/clients`

List Clients

The assistants that have asked to sign someone in, and the ones registered by hand. Requires ADMIN.

Source: [backend/app/routers/oauth.py:590](../../../backend/app/routers/oauth.py#L590).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_administrator`.

Declared Python handler arguments (includes exact role/guard options):

```python
db: AsyncSession=Depends(get_db), _admin: User=Depends(signed_in_administrator)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_clients_api_v1_oauth_clients_get",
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
            "$ref": "#/components/schemas/ClientsOut"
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

## POST `/api/v1/oauth/clients`

Register Client

Register an assistant by hand and get the client ID to type into it. Requires ADMIN.

There is no client secret. Its redirect addresses must also be on the
operator's list (``MCP_OAUTH_REDIRECT_URIS``) before a sign-in can use them.

Source: [backend/app/routers/oauth.py:600](../../../backend/app/routers/oauth.py#L600).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_administrator`.

Declared Python handler arguments (includes exact role/guard options):

```python
body: ClientIn, db: AsyncSession=Depends(get_db), admin: User=Depends(signed_in_administrator)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "register_client_api_v1_oauth_clients_post",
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
          "$ref": "#/components/schemas/ClientIn"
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
            "$ref": "#/components/schemas/ClientOut"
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

## DELETE `/api/v1/oauth/clients/{client_pk}`

Disable Client

Stop an assistant from signing anyone in, and end every connection made through it. Requires ADMIN.

Source: [backend/app/routers/oauth.py:616](../../../backend/app/routers/oauth.py#L616).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_administrator`.

Declared Python handler arguments (includes exact role/guard options):

```python
client_pk: uuid.UUID, db: AsyncSession=Depends(get_db), admin: User=Depends(signed_in_administrator)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "disable_client_api_v1_oauth_clients__client_pk__delete",
  "parameters": [
    {
      "in": "path",
      "name": "client_pk",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Client Pk",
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

## POST `/api/v1/oauth/clients/{client_pk}/enable`

Enable Client

Allow a disabled assistant again. The connections that ended stay ended. Requires ADMIN.

Source: [backend/app/routers/oauth.py:629](../../../backend/app/routers/oauth.py#L629).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_administrator`.

Declared Python handler arguments (includes exact role/guard options):

```python
client_pk: uuid.UUID, db: AsyncSession=Depends(get_db), admin: User=Depends(signed_in_administrator)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "enable_client_api_v1_oauth_clients__client_pk__enable_post",
  "parameters": [
    {
      "in": "path",
      "name": "client_pk",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Client Pk",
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
            "$ref": "#/components/schemas/ClientOut"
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

## GET `/api/v1/oauth/connect-details`

Connect Details

What a person needs to connect their own assistant: the address to paste, and what a connection gets.

The addresses are the operator's ``MCP_OAUTH_RESOURCES``, the same list a token is checked against, so the
page never shows an address a sign-in would be refused for. Like every route here it is a 404 while signing
in from an assistant is off. Any signed-in person may read it; an API key or an assistant's token may not.

Source: [backend/app/routers/oauth.py:473](../../../backend/app/routers/oauth.py#L473).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_person`.

Declared Python handler arguments (includes exact role/guard options):

```python
_current_user: User=Depends(signed_in_person)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "connect_details_api_v1_oauth_connect_details_get",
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
            "$ref": "#/components/schemas/ConnectDetailsOut"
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

## GET `/api/v1/oauth/connections`

List Everyones Connections

Every assistant connected as anybody, latest first. ``DELETE /grants/{id}`` ends one. Requires ADMIN.

Source: [backend/app/routers/oauth.py:490](../../../backend/app/routers/oauth.py#L490).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_administrator`.

Declared Python handler arguments (includes exact role/guard options):

```python
q: Optional[str]=Query(None, max_length=100, description="Case-insensitive part of the person's, the project's or the assistant's name"), page: int=Query(1, ge=1), page_size: int=Query(50, ge=1, le=200), db: AsyncSession=Depends(get_db), _admin: User=Depends(signed_in_administrator)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_everyones_connections_api_v1_oauth_connections_get",
  "parameters": [
    {
      "description": "Case-insensitive part of the person's, the project's or the assistant's name",
      "in": "query",
      "name": "q",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "maxLength": 100,
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "description": "Case-insensitive part of the person's, the project's or the assistant's name",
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
      "name": "page_size",
      "required": false,
      "schema": {
        "default": 50,
        "maximum": 200,
        "minimum": 1,
        "title": "Page Size",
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
            "$ref": "#/components/schemas/EveryonesConnectionsOut"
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

## GET `/api/v1/oauth/grants`

List Connections

The assistants connected as you; for an administrator, as anyone.

Source: [backend/app/routers/oauth.py:449](../../../backend/app/routers/oauth.py#L449).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_person`.

Declared Python handler arguments (includes exact role/guard options):

```python
user_id: Optional[uuid.UUID]=Query(None, description='Whose connections; only an administrator may name someone else'), db: AsyncSession=Depends(get_db), current_user: User=Depends(signed_in_person)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='You can list only your own connections')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "list_connections_api_v1_oauth_grants_get",
  "parameters": [
    {
      "description": "Whose connections; only an administrator may name someone else",
      "in": "query",
      "name": "user_id",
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
        "description": "Whose connections; only an administrator may name someone else",
        "title": "User Id"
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
            "$ref": "#/components/schemas/ConnectionsOut"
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

## DELETE `/api/v1/oauth/grants/{grant_id}`

End Connection

Disconnect an assistant. Its next request is refused.

Source: [backend/app/routers/oauth.py:505](../../../backend/app/routers/oauth.py#L505).

Dependency chain: `OAuth2PasswordBearer`, `_oauth_is_on`, `get_current_active_user`, `get_current_user_or_api_key`, `get_db`, `require_role.<locals>._check`, `signed_in_person`.

Declared Python handler arguments (includes exact role/guard options):

```python
grant_id: uuid.UUID, db: AsyncSession=Depends(get_db), current_user: User=Depends(signed_in_person)
```

Direct handler error branches (dependency/service errors can add others):

```python
HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Connection not found')
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "end_connection_api_v1_oauth_grants__grant_id__delete",
  "parameters": [
    {
      "in": "path",
      "name": "grant_id",
      "required": true,
      "schema": {
        "format": "uuid",
        "title": "Grant Id",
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

## POST `/api/v1/oauth/introspect`

Introspect Token

What an access token is worth right now (RFC 7662). For the MCP server, which proves itself in the headers.

Source: [backend/app/routers/oauth.py:179](../../../backend/app/routers/oauth.py#L179).

Dependency chain: `_oauth_is_on`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
token: Optional[str]=Form(None), x_mcp_resource: Optional[str]=Header(None, alias=RESOURCE_HEADER), x_mcp_resource_proof: Optional[str]=Header(None, alias=PROOF_HEADER), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "oauth_introspect",
  "parameters": [
    {
      "in": "header",
      "name": "X-MCP-Resource",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Mcp-Resource"
      }
    },
    {
      "in": "header",
      "name": "X-MCP-Resource-Proof",
      "required": false,
      "schema": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "null"
          }
        ],
        "title": "X-Mcp-Resource-Proof"
      }
    }
  ],
  "requestBody": {
    "content": {
      "application/x-www-form-urlencoded": {
        "schema": {
          "$ref": "#/components/schemas/Body_oauth_introspect"
        }
      }
    }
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
  }
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
JSONResponse(content={'active': False}, headers=_NO_STORE)
JSONResponse(headers=_NO_STORE, content={'active': True, 'token_type': 'Bearer', 'iss': oauth_settings.issuer(settings), 'aud': found.grant.resource, 'sub': str(found.user.id), 'username': found.user.username, 'role': str(getattr(found.user.role, 'value', found.user.role)), 'client_id': found.client.client_id, 'client_name': found.client.name, 'scope': ' '.join(found.scopes), 'iat': int(found.issued_at.timestamp()), 'exp': int(found.expires_at.timestamp()), 'connection_id': str(found.grant.id), 'project_id': str(found.grant.project_id)})
_oauth_error(OAuthError('invalid_client', 'This is not a configured MCP server, or its shared secret or clock is wrong', status_code=401))
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/oauth/revoke`

Revoke Token

The client disconnects (RFC 7009). Either token ends the whole connection.

Source: [backend/app/routers/oauth.py:163](../../../backend/app/routers/oauth.py#L163).

Dependency chain: `_oauth_is_on`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
token: Optional[str]=Form(None), client_id: Optional[str]=Form(None), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "oauth_revoke",
  "requestBody": {
    "content": {
      "application/x-www-form-urlencoded": {
        "schema": {
          "$ref": "#/components/schemas/Body_oauth_revoke"
        }
      }
    }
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
  }
}
```

Handler return expressions (source excerpts, not an inferred wire schema):

```python
JSONResponse(content={}, headers=_NO_STORE)
_oauth_error(exc)
```

Contract limit: at least one response has an unstructured schema. Read the linked handler/serializer for emitted fields; the empty schema is not a promise of an empty JSON object.

## POST `/api/v1/oauth/token`

Issue Tokens

Exchange an authorization code, or a refresh token, for a new pair of tokens.

Source: [backend/app/routers/oauth.py:124](../../../backend/app/routers/oauth.py#L124).

Dependency chain: `_oauth_is_on`, `get_db`.

Declared Python handler arguments (includes exact role/guard options):

```python
grant_type: Optional[str]=Form(None), code: Optional[str]=Form(None), redirect_uri: Optional[str]=Form(None), client_id: Optional[str]=Form(None), code_verifier: Optional[str]=Form(None), refresh_token: Optional[str]=Form(None), scope: Optional[str]=Form(None), resource: Optional[str]=Form(None), db: AsyncSession=Depends(get_db)
```

### Declared wire contract

References such as `#/components/schemas/...` resolve in [schemas](../schemas.md) or [OpenAPI JSON](../openapi.json).

```json
{
  "operationId": "oauth_token",
  "requestBody": {
    "content": {
      "application/x-www-form-urlencoded": {
        "schema": {
          "$ref": "#/components/schemas/Body_oauth_token"
        }
      }
    }
  },
  "responses": {
    "200": {
      "content": {
        "application/json": {
          "schema": {
            "$ref": "#/components/schemas/OAuthTokenOut"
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
  }
}
```
