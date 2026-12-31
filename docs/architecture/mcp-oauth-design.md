# OAuth sign-in for the MCP server: design

[Documentation home](../README.md) · [Assistant connectors](assistant-connectors.md) · [MCP server](../../mcp/README.md) · [Threat model](../../THREAT_MODEL.md)

**Status: built on 2026-12-25, off by default.** The owner approved the design as recommended, and this page now describes what the code does. The switch is `MCP_OAUTH_ENABLED` on the API and `TESTLOOKUP_MCP_OAUTH` on the MCP server. How to turn it on is in the [set-up guide](../../user-guide/assistant-connectors.md#sign-in-with-oauth).

**No connection from ChatGPT or Claude has been made.** What was checked, and with what, is under [How this was checked](#how-this-was-checked).

## Summary

- **What it adds.** A person connects an assistant to TestLookup by signing in to TestLookup in their browser and approving the connection, instead of pasting a key. This is what ChatGPT on the web, both vendors' public directories and per-person sign-in on hosted Claude connectors need.
- **Two parts.** The TestLookup API becomes an OAuth 2.1 authorization server (authorization code with PKCE, nothing else). The MCP server becomes a protected resource that points clients at it.
- **A token is a scoped, project-bound, expiring key issued by consent.** It maps to one TestLookup user, one project and a subset of `project:read`, `project:write` and `ai`. The API enforces it with the code that already enforces API-key scopes and project binding. It can never hold `project:admin`.
- **It works only through the MCP server it was issued for.** The API refuses it on a direct call, and another MCP server refuses it.
- **Checked on every request, no cache.** Revoking a connection, deactivating the account or switching the feature off stops the next request.
- **Off by default, and closed when first switched on.** No client can register itself. The operator names which assistant vendors may connect and which redirect addresses may receive a sign-in.
- **The two existing credentials are untouched.** With OAuth off, the MCP server behaves exactly as it did before.

## Decisions for the owner

All eight were approved as recommended. The last column is what was turned down, and what it would have cost.

| # | Decision | Chosen | Alternative, and what it costs |
|---|---|---|---|
| D1 | How a client is identified | Client-ID metadata documents from hosts the operator lists, plus clients an administrator registers by hand. **No dynamic client registration** | Add dynamic registration behind its own switch. It is an unauthenticated write endpoint, it creates one client row per connection, the names clients give themselves cannot be checked, and the MCP specification deprecated it in the 2026-07-28 revision. Both vendors document the chosen route |
| D2 | How the MCP server uses the token toward the API | Forward the same opaque token together with a proof that the request comes from the MCP server (a shared secret, used as an HMAC key). The API accepts the token only with that proof | Exchange the token for a second, short-lived token for the API. Closer to the letter of the MCP specification's rule against passing tokens on, but it adds a third credential type to the API's authorization code. See [Why the token is forwarded](#why-the-token-is-forwarded) |
| D3 | Scopes offered | `project:read` only until the operator adds `project:write` or `ai`. `project:admin` is never offered | Offer all three from the start. More tools work at once; a new connection can then write |
| D4 | Lifetimes | Access token 30 minutes, refresh token 30 days and replaced on every use, the whole connection ends after 90 days and the person signs in again | Longer or unlimited connections. Fewer sign-ins; a forgotten connection lives longer |
| D5 | Extra check at consent | An account that has MFA enters a fresh authenticator or recovery code to approve, as it does for an MCP write approval | The signed-in session alone. One step fewer; a script running in the page could then approve a connection silently |
| D6 | Redirects to the person's own machine (Claude Code, Codex, MCP Inspector) | Off until the operator turns them on. Those tools can already sign in with a key | On by default. Any program on the person's machine can then start a sign-in under a familiar name |
| D7 | Screens in the first version | The consent page, and a "Connected assistants" list where a person ends their own connections. Administrators list and end anyone's connections, and register, disable and enable clients, through the API. (Their screen followed on 2026-12-29: **Admin → Security & access → Connected assistants**.) | Administrator screens in the first version too. More to build and review before anything ships |
| D8 | The issuer address | The web app's public address (`PUBLIC_BASE_URL`), with no path. The web server and the Kubernetes ingress route one new path, `/.well-known/oauth-authorization-server`, to the API | An issuer under `/api/v1/oauth`. No routing change, but clients look for the metadata at the root first and the web server would answer that with the app's HTML page |

## What was read

The vendors' requirements change. These are the pages read on **2026-12-24**; none of them shows a "last updated" date.

| Source | Read | What the design takes from it |
|---|---|---|
| MCP specification, authorization, revisions [2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) and [2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization), with the 2026-07-28 pages on discovery, client registration and security | In full | Protected-resource metadata is required. The server must check that a token was issued for it. PKCE with S256. Clients send `resource` on the authorization and token requests. Refresh tokens of public clients must rotate. Client-ID metadata documents are the recommended way to identify a client; dynamic registration is deprecated from 2026-07-28. The authorization response should carry `iss` |
| OpenAI: [Apps SDK authentication](https://developers.openai.com/apps-sdk/build/auth), [MCP server](https://developers.openai.com/apps-sdk/build/mcp-server), [developer mode](https://developers.openai.com/api/docs/guides/developer-mode), [submission](https://developers.openai.com/plugins/deploy/submission), [IP addresses](https://developers.openai.com/api/docs/guides/ip-addresses) | The short pages in full; the long ones partly word for word and partly as a summary | ChatGPT offers OAuth, no authentication, or both; there is no field for a fixed key. Its redirect is `https://chatgpt.com/connector_platform_oauth_redirect` when the authorization server returns `iss` and says so in its metadata, and a per-connection address otherwise. It supports client-ID metadata documents, dynamic registration and pre-registered clients, and prefers the first. It sends `resource` and S256. A public submission cannot use a key or a fixed header |
| ChatGPT's client document, `https://chatgpt.com/oauth/client.json` | Fetched | Redirect `https://chatgpt.com/connector_platform_oauth_redirect`. Authentication methods `none` and `private_key_jwt`; it prefers the second and uses what both sides support |
| Anthropic: [connector authentication](https://claude.com/docs/connectors/building/authentication), [building](https://claude.com/docs/connectors/building), [submission](https://claude.com/docs/connectors/building/submission), [review criteria](https://claude.com/docs/connectors/building/review-criteria), [adding a custom connector](https://claude.com/docs/connectors/custom/add-unlisted) | In full | Claude's hosted callback is `https://claude.ai/api/mcp/auth_callback`. It chooses a client-ID metadata document only when the authorization server's metadata says it supports them and lists `none` as an authentication method; otherwise it registers dynamically, or uses a client ID the person enters. A 401 with `WWW-Authenticate: Bearer resource_metadata=…` is required. It refreshes up to five minutes before expiry, expects `invalid_grant` for a dead refresh token, and expects rotation. Discovery and token calls must answer within 10 seconds, a refresh within 30 |
| Claude Code's client document, `https://claude.ai/oauth/claude-code-client-metadata` | Fetched | Redirects `http://localhost/callback` and `http://127.0.0.1/callback` on any port; authentication method `none` |
| [Claude Code MCP page](https://code.claude.com/docs/en/mcp) | As a summary only; the page is too long to read word for word here | Callback on `localhost`, port random or fixed with `--callback-port` |

Not read: the two Anthropic support articles on custom connectors (the addresses tried returned 404), the client-ID metadata document draft itself, and OpenAI's pages on review and submission errors. A search result quoted a support article as saying Claude's callback may move to `https://claude.com/api/mcp/auth_callback`; the page could not be opened, so that address is not treated as confirmed.

The design was written before anything was tried against ChatGPT or Claude. Both connected on 2026-12-30. See [How this was checked](#how-this-was-checked).

## How it fits together

```text
 Assistant's servers (ChatGPT, Claude)              The person's browser
        │                                                    │
        │ 1  POST /mcp, no token                             │
        │    ← 401, WWW-Authenticate: resource_metadata=…    │
        │ 2  GET /.well-known/oauth-protected-resource/mcp   │
        ▼                                                    │
 ┌──────────────── MCP server (protected resource) ───────┐  │
 │  names the authorization server; checks every token    │  │
 └───────────────┬────────────────────────────────────────┘  │
        │        │ 8  introspect, then REST, each with the   │
        │        │    token and the MCP server's proof       │
        │        ▼                                           │
 ┌──────┴──────── TestLookup API (authorization server) ──┐  │
 │ 3  GET /.well-known/oauth-authorization-server         │  │
 │ 7  POST /api/v1/oauth/token   (code + PKCE verifier)   │  │
 │    grants · tokens · scopes · project binding · audit  │◄─┤ 5  the consent page asks the API
 └────────────────────────────────────────────────────────┘  │    what to show, then records the answer
                                                             │
 4  the assistant sends the browser to  /oauth/authorize ────┤ (web app page; the person signs in:
 6  the browser returns to the assistant's redirect address ◄┘  password, MFA or SSO, as usual)
    with  code, state, iss
```

Steps 1 to 3 are discovery and need no person. Steps 4 to 6 happen once per connection, in the person's browser. Step 7 happens once, then again at each refresh. Step 8 is every tool call.

## The authorization server

It lives in the TestLookup API because the API already owns people, sessions, MFA, SSO, projects, roles and the audit log. A separate identity service would have to copy all of that.

### Issuer and metadata

The issuer is the web app's public address, `settings.public_base_url`, for example `https://testlookup.example.com`. It is compared as an exact string everywhere it appears: in the metadata, in the MCP server's `authorization_servers`, and in the `iss` parameter. With OAuth on it must be `https`, except on a loopback address for development; anything else is a start-up refusal, as it already is for a deployment that sets `REQUIRE_HTTPS_PUBLIC_URLS`.

`GET /.well-known/oauth-authorization-server` (RFC 8414) answers:

```json
{
  "issuer": "https://testlookup.example.com",
  "authorization_endpoint": "https://testlookup.example.com/oauth/authorize",
  "token_endpoint": "https://testlookup.example.com/api/v1/oauth/token",
  "revocation_endpoint": "https://testlookup.example.com/api/v1/oauth/revoke",
  "response_types_supported": ["code"],
  "grant_types_supported": ["authorization_code", "refresh_token"],
  "code_challenge_methods_supported": ["S256"],
  "token_endpoint_auth_methods_supported": ["none"],
  "scopes_supported": ["project:read"],
  "client_id_metadata_document_supported": true,
  "authorization_response_iss_parameter_supported": true
}
```

`scopes_supported` lists what the operator allows. `client_id_metadata_document_supported` is `true` only when the operator has listed at least one client host. There is no `registration_endpoint`. TestLookup is not an OpenID provider: there is no ID token, no user-info endpoint and no `/.well-known/openid-configuration`.

### Endpoints

| Endpoint | Served by | Called by | What it accepts |
|---|---|---|---|
| `GET /.well-known/oauth-authorization-server` | API, routed by the web server | The client | Nothing; public |
| `GET /oauth/authorize` | Web app page | The person's browser | The person's TestLookup sign-in |
| `POST /api/v1/oauth/authorize/review` | API | The consent page | A signed-in browser session only |
| `POST /api/v1/oauth/authorize/decision` | API | The consent page | A signed-in browser session only, plus a fresh MFA code where the account has MFA |
| `POST /api/v1/oauth/token` | API | The client | An authorization code with its PKCE verifier, or a refresh token |
| `POST /api/v1/oauth/revoke` (RFC 7009) | API | The client | The token being revoked |
| `POST /api/v1/oauth/introspect` | API | The MCP server only | A token with the MCP server's proof. Not listed in the metadata |
| `GET /api/v1/oauth/grants`, `DELETE /api/v1/oauth/grants/{id}` | API | The person (own connections); an administrator (anyone's) | A signed-in browser session only |
| `GET /api/v1/oauth/connections` (everybody's, by page, with a search) | API | An administrator | A signed-in browser session only |
| `GET`, `POST /api/v1/oauth/clients`; `DELETE /api/v1/oauth/clients/{id}` (disable); `POST …/{id}/enable` | API | An administrator | A signed-in browser session only |

With OAuth off every one of these answers 404, the way `POST /api/v1/auth/demo-login` does when demo mode is off. They also answer 404 on a demo deployment.

The metadata, token, revocation and introspection routes are on a public router, listed with the others in the [threat model](../../THREAT_MODEL.md#public-entry-points).

### How clients are identified

Every client is a public client: it holds no secret, and PKCE protects the exchange. Two kinds are accepted.

**1. A client-ID metadata document.** The `client_id` is an HTTPS address that serves a JSON description of the client. ChatGPT's is `https://chatgpt.com/oauth/client.json`. The identity is the address: only the owner of `chatgpt.com` can publish that document, so the consent page can say "ChatGPT (chatgpt.com)" and mean it.

- The operator lists the hosts whose documents are accepted, in `MCP_OAUTH_CLIENT_ID_HOSTS`. The list is empty by default. A `client_id` on any other host is refused and nothing is fetched.
- The address must be `https`, with a path, and with no query, fragment, user name or `..` segment.
- The fetch goes through the existing public-only transport ([url_safety.py](../../backend/app/services/url_safety.py)), which resolves the name, refuses private, loopback and link-local addresses and connects to the address it checked. It follows no redirect, waits 5 seconds and reads at most 64 KiB ([`bounded_request`](../../backend/app/core/http_client.py)).
- The document must be JSON, its `client_id` must equal the address exactly, it must name `redirect_uris` and a `client_name`, and it must allow the `none` authentication method and the `authorization_code` grant.
- The checked document is stored and reused for as long as its HTTP cache headers say, between 5 minutes and 24 hours. A refresh of a token never waits on a fetch.
- A fetch happens only when a signed-in person opens the consent page. An anonymous caller cannot make the API fetch anything.
- Taking a host off the list stops its clients on the next request, connections that already exist included.

**2. A registered client.** An administrator creates it with a name and its redirect addresses and gets back a client ID to type into the assistant ("Your own OAuth client" in Claude, static credentials in ChatGPT). This is the route when the API cannot reach the vendor's host, and for a client that publishes no metadata document.

An administrator can disable a client of either kind. That ends its connections, and fetching its document again does not bring it back. Enabling it lets people connect again; the ended connections stay ended.

Dynamic client registration is left out. The reasons are in decision D1.

### Redirect addresses

A redirect address is where the sign-in result is sent, so it decides who can receive a code. Two conditions must both hold:

1. It is one of the addresses the client itself declares (in its metadata document, or at registration), compared as an exact string.
2. It is on the operator's list, `MCP_OAUTH_REDIRECT_URIS`, compared as an exact string. The list is empty by default.

The values to put on the list, as read on 2026-12-24:

| Product | Client host | Redirect address |
|---|---|---|
| ChatGPT | `chatgpt.com` | `https://chatgpt.com/connector_platform_oauth_redirect` (the fixed address ChatGPT uses with an authorization server that returns `iss`, which this one does) |
| Claude on the web, desktop and mobile | `claude.ai` | `https://claude.ai/api/mcp/auth_callback` |
| Claude Code | `claude.ai` | A loopback address; see below |
| Codex, MCP Inspector | Not checked | Expected to be a loopback address too; their client documents were not read |

These are the vendor's to change. When the vendor's own connection screen shows another address, use that one.

**Loopback redirects** (`http://localhost/…`, `http://127.0.0.1/…`, `http://[::1]/…`) are accepted only with `MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS=true`. The port is ignored when comparing, as RFC 8252 says, because these tools listen on a random port; the path must match. The consent page shows a warning for them: any program on the machine could have started the sign-in.

No other `http` address is accepted, and no wildcard.

### The authorization request and the consent page

The authorization endpoint is a page of the web app, not an API route. The web app keeps its session in the browser's storage and sends it as an `Authorization` header; there is no session cookie. That has a useful consequence: another site cannot make the browser approve anything, because a request from another site carries no credential.

1. The assistant sends the browser to `/oauth/authorize?response_type=code&client_id=…&redirect_uri=…&state=…&code_challenge=…&code_challenge_method=S256&resource=…&scope=…`.
2. If the person is not signed in, they sign in the usual way (password, MFA, SSO) and come back to the same request. The request is kept in the browser's session storage across an SSO round trip.
3. The page sends the request to `POST /api/v1/oauth/authorize/review`. The API checks it and answers with what to show.
4. The person chooses and approves, or refuses. The page sends that to `POST /api/v1/oauth/authorize/decision`.
5. The API answers with the address to send the browser to: the redirect address with `code`, `state` and `iss`, or with `error=access_denied`, `state` and `iss`.

The checks, in order. A failure in the first group is shown on the page and nothing is sent anywhere, because the redirect address is not yet trusted:

- OAuth is on, and the caller is a signed-in browser session. An API key, an OAuth token, a demo session, an AI agent identity and a session that must first change its password are all refused. Any role may connect an assistant, a viewer included, because the connection never does more than the person may.
- The client is known: a registered client that is active, or a metadata document from a listed host that passes its checks.
- `redirect_uri` is present and passes both conditions above.

A failure in the second group is returned to the redirect address as an OAuth error with `state` and `iss`:

- `response_type` is `code`.
- `code_challenge` is present and `code_challenge_method` is `S256`. A missing challenge or `plain` is `invalid_request`.
- `resource` names an MCP server in `MCP_OAUTH_RESOURCES`. If it is missing and exactly one is configured, that one is used; if several are configured it is `invalid_target`.
- `scope`: the names the operator allows are kept, anything else is dropped. A request with no scope gets `project:read`.

**What the consent page shows**

| Shown | Why |
|---|---|
| The client's name, and the host its identity comes from (`chatgpt.com`), or "registered by an administrator" | Who is asking |
| The host of the redirect address | Where the result goes. The specification requires it |
| The MCP server the connection is for | What the token will work on |
| The account that is signed in | So a person on a shared machine sees whose data this is |
| A project picker with the person's projects; exactly one is chosen | One connection, one project |
| The permissions: "Read this project's data" always; "Triage and write below the QA-lead role" and "Ask questions and start AI runs" only if the operator allows them and the client asked, and not ticked until the person ticks them | The person can grant less than was asked |
| What leaves the network: test names, error messages, stack traces, failure analysis, and people's names where a tool returns an owner, all sent to the assistant's provider | The same statement as [Data that leaves your network](assistant-connectors.md#data-that-leaves-your-network) |
| How long it lasts and where to end it (**Admin → Account → Profile → Connected assistants**) | So the person knows it is not permanent and not hidden |
| "Continue only if you started this yourself from *client name*" | A link sent by someone else can start a sign-in that ends in their assistant |
| A warning, for a loopback redirect | See above |
| A field for a fresh authenticator or recovery code, when the account has MFA | Decision D5. Wrong codes count towards the account's lock-out, as they do at sign-in |

Approving stores an authorization code and returns the redirect. The code is random, is stored as a hash, lasts 60 seconds, works once, and is tied to the client, the redirect address, the PKCE challenge, the MCP server, the person, the project and the permissions.

### The token endpoint

`POST /api/v1/oauth/token`, form-encoded, answered with `Cache-Control: no-store`.

**`grant_type=authorization_code`.** The code exists, has not expired and has not been used. `client_id` and `redirect_uri` equal the stored ones. `code_verifier` hashes to the stored challenge. `resource`, if sent, equals the stored one. The code is marked used in the same statement that checks it, so two requests cannot both win. A code presented a second time revokes the connection its first use created.

**`grant_type=refresh_token`.** The token exists, has not expired and has not been replaced; its connection is active and belongs to this `client_id`; the person is active and still a member of the project. It is replaced: the answer carries a new access token and a new refresh token, and the old refresh token stops working in the same transaction. Presenting a refresh token that was already replaced revokes the whole connection and records it; this is the rule the web app's own sessions follow. `scope` may ask for less than the connection has, never more. `resource` cannot change.

The answer is `{"access_token", "token_type": "Bearer", "expires_in", "refresh_token", "scope"}`. Errors use the RFC 6749 names (`invalid_grant`, `invalid_client`, `invalid_request`, `unsupported_grant_type`) and `invalid_target` from RFC 8707.

The endpoint is rate-limited per address (300 requests a minute) with the limiter the sign-in routes use. It is not limited per client: every user of ChatGPT is one client, and one of them could then lock out the rest. A hosted assistant's servers share a few addresses, which is why the limit is higher than at sign-in.

## The MCP server as a protected resource

The pinned MCP SDK (2.4.0) contains most of this side. TestLookup adds its configuration in `build_auth_settings` and a third branch in the token verifier ([token_verifier.py](../../mcp/token_verifier.py)).

### Metadata and the challenge

With `TESTLOOKUP_MCP_OAUTH=true` the server needs its own public address, `TESTLOOKUP_MCP_RESOURCE_URL` (for example `https://mcp.example.com/mcp`), the issuer, `TESTLOOKUP_MCP_OAUTH_ISSUER`, and the shared secret, `TESTLOOKUP_MCP_RESOURCE_SECRET`.

`GET /.well-known/oauth-protected-resource/mcp` (RFC 9728) answers:

```json
{
  "resource": "https://mcp.example.com/mcp",
  "authorization_servers": ["https://testlookup.example.com"],
  "scopes_supported": ["project:read", "project:write", "ai"],
  "bearer_methods_supported": ["header"]
}
```

The same document is served at `/.well-known/oauth-protected-resource` when the server runs with `--transport http`, as the container image does, because ChatGPT's documentation names the root address and Claude tries both.

A request with no token, or with one that is refused, gets:

```text
HTTP/1.1 401 Unauthorized
WWW-Authenticate: Bearer resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp", scope="project:read project:write ai"
```

A refused token adds `error="invalid_token"`. `scopes_supported` here is the whole vocabulary the MCP server understands; which of them a connection can actually get is the authorization server's decision. `offline_access` is not listed, as the 2026-07-28 revision asks; a refresh token is issued with every connection.

There is no step-up. A tool that needs a permission the connection lacks returns the API's refusal as a tool error that names the missing scope. To widen a connection the person ends it and connects again.

### A token for the MCP server is not accepted elsewhere

Every token is issued for exactly one MCP server, the `resource` of its authorization request (RFC 8707), and that address is stored with it.

| Where the token is presented | Result | What refuses it |
|---|---|---|
| The MCP server it was issued for | Accepted | |
| Another MCP server of the same deployment (a second address in `MCP_OAUTH_RESOURCES`) | Refused, 401 | That server compares the token's resource with its own address (`validate_token_resource` in the SDK). The API also compares the resource the server claims with the token's |
| The REST API, directly | Refused, 401 | The request carries no proof from an MCP server |
| The web app, the live-view WebSocket, streaming ingest, SCIM | Refused | Those take a session token or an API key by their own dependencies; none of them reads an OAuth token |

**The proof.** The MCP server and the API share a secret (`TESTLOOKUP_MCP_RESOURCE_SECRET` and `MCP_OAUTH_RESOURCE_SECRET`, at least 32 characters, refused at start-up when shorter). With every request that carries an OAuth token the MCP server sends:

```text
Authorization: Bearer <token>
X-MCP-Resource: https://mcp.example.com/mcp
X-MCP-Resource-Proof: v1,t=<unix time>,mac=<HMAC-SHA256(secret, "v1\n" + t + "\n" + resource + "\n" + mark)>

mark = HMAC-SHA256(token, "testlookup-mcp-resource-proof"), as lower-case hex
```

The API accepts the token only if the time is within five minutes, the MAC is right (compared in constant time), the resource is configured, and the resource equals the one the token was issued for. The secret never travels. A captured proof is good for one token and five minutes. The secret alone opens nothing: without a valid token of a real person there is nothing to prove. `MCP_OAUTH_RESOURCE_SECRET_PREVIOUS` lets it be rotated without a gap, as `JWT_SECRET_KEY_PREVIOUS` does for sessions.

### The per-request check stays

For each MCP request the verifier calls `POST /api/v1/oauth/introspect` with the token and the proof. Nothing is cached. The answer says whether the token is active, whose it is, which connection, client, project, scopes and resource it has, and when it expires. The SDK then compares the resource with the server's own address. Each REST call a tool makes sends the token and the proof again, and the API checks the token again. So a revoked connection, a deactivated account and a switched-off feature all stop the next request, which is the property the two existing credentials have today.

### Why the token is forwarded

The MCP specification says an MCP server must not pass the token it received to an upstream API. The rule exists because an upstream API that is a different party cannot tell that the token was meant for someone else, and controls in front of it get skipped. Here the API is the issuer of the token: it knows which MCP server the token was issued for and accepts it only from that server. Forwarding keeps one token to revoke and one place that decides. The alternative (decision D2) is an exchange for a second token on every request; it satisfies the sentence more literally and adds a third credential type to [deps.py](../../backend/app/core/deps.py), which is the code the whole API's authorization rests on.

## What a token is

### One user, one project, a scope set

A connection (a *grant* in the tables) records: the person, the project, the scopes, the client, the MCP server, when it was approved and from which address, when it ends, when it was last used, and whether and why it was revoked.

When the API accepts an OAuth token it binds the request exactly as it binds an API key today:

| What the API binds for an API key | For an OAuth token |
|---|---|
| The owning user, loaded fresh, and refused if inactive | The person who approved |
| `_bind_api_key_project(user, key.project_id)` | The connection's project. Never empty: a connection is always bound to one project |
| `ApiKeyGrant(scopes=…)` | The connection's scopes. Never empty: an empty list means a legacy full-access key, so issuing and accepting both refuse it |
| Credential kind `api_key` | The same kind, so every rule written for "not an interactive session" already applies: it cannot decide an MCP write approval, approve a consent, or use the routes reserved for a signed-in person |
| The audit stamp: kind `api_key` and the key's id | Kind `oauth_grant` and the connection's id, so the audit log can answer "everything this connection did" |

What follows from that:

- **No wider than the person.** The person's role and project membership are read on every request. Remove them from the project and the connection stops.
- **No wider than the scopes.** A read-only connection cannot write. Writes at QA-lead level and above, and every route reserved for an instance role at that level, need `project:admin`, which a connection never has. So an administrator's connection reads what the administrator may read in that one project and writes only below the QA-lead level.
- **One project.** A request that names another project is refused by `_enforce_api_key_project_binding`.
- **No wider than the operator allows now.** Taking a scope off `MCP_OAUTH_SCOPES` takes it from existing connections on the next request.

One refusal is added on purpose: a request made with an OAuth token cannot create, list or revoke API keys, and cannot reach the OAuth consent and connection routes. Otherwise a connection could turn itself into a key that outlives it. No MCP tool calls those routes; the refusal is there in case one ever does. With `IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION` on, the routes that setting reserves for a person refuse an OAuth token as they refuse a key.

### Format and storage

Access tokens, refresh tokens and codes are 256 random bits, URL-safe, with the prefixes `tlat_`, `tlrt_` and `tlac_`. Only a SHA-256 hash is stored, as with API keys. The prefix lets the MCP server pick the right check, and lets the log redactor and the secret scanner recognise a leaked value. They are opaque on purpose: an opaque token must be looked up, so it cannot outlive its row, and the session token's comment in [security.py](../../backend/app/core/security.py) explains why adding an audience to the existing signed tokens would break a rolling upgrade.

### Lifetimes, refresh and rotation

| Item | Default | Setting |
|---|---|---|
| Authorization code | 60 seconds, one use | Fixed |
| Access token | 30 minutes | `MCP_OAUTH_ACCESS_TOKEN_MINUTES` |
| Refresh token | 30 days from its last use; replaced on every use | `MCP_OAUTH_REFRESH_TOKEN_DAYS` |
| The connection | 90 days from approval, then the person approves again | `MCP_OAUTH_GRANT_MAX_DAYS` |

A client that sends the same refresh token twice loses the connection. That is deliberate (a copied token cannot keep a second branch alive) and has a cost: a client that retries a refresh after losing the answer must be connected again. If real clients trip on it, a short grace period is the known remedy and is left out until it is needed.

Expired tokens and codes are deleted by the hourly sweep that already removes expired session records ([expired_credential_cleanup.py](../../backend/app/services/expired_credential_cleanup.py)).

### Revocation

All of these take effect on the next request:

| Who | How | Effect |
|---|---|---|
| The person | **Admin → Account → Profile → Connected assistants**, "Disconnect"; `DELETE /api/v1/oauth/grants/{id}` | That connection |
| An administrator | **Admin → Security & access → Connected assistants**, "Disconnect" and "Disable"; `DELETE /api/v1/oauth/grants/{id}`; the "end every session" action for an account; disabling a client | That connection; every connection of the account; every connection of the client |
| The client | `POST /api/v1/oauth/revoke` with either token | The whole connection |
| The system | A refresh token or code presented twice; a password change or reset; the account deactivated or erased; the person removed from the project; signing out everywhere with the API keys included | The connection or connections concerned |
| The operator | `MCP_OAUTH_ENABLED=false` | Every OAuth token is refused and every OAuth route answers 404 |

Signing out of one browser, or signing out everywhere without the keys, leaves connections alone: like an API key, a connection is not a browser session. Membership is also read on every request, so a person who lost it in a way that told nothing else is refused all the same.

### What the audit log records

In the identity audit table, with the person, the client, the project, the scopes, the MCP server and the address the request came from. The browser that approved is kept on the connection itself.

- a connection approved, and a connection refused by the person;
- a connection revoked, with who or what revoked it and why;
- a refresh token or a code presented twice;
- a client registered, disabled or enabled by an administrator.

Every audit row written while serving a request made with an OAuth token carries the connection's id, through the stamping that already records which API key made a request ([credential_context.py](../../backend/app/core/credential_context.py)).

Not written as audit rows: each token issued or refreshed (the connection keeps the time it was last used), and each refused token (counted in `auth_failures_total` by reason and logged without the token). A stranger can cause unlimited refusals, and the audit table should not be theirs to fill.

## Coexistence and settings

| Credential | Recognised by | Sent to the API as | Switch |
|---|---|---|---|
| Access token (a person's sign-in) | Anything that is not one of the two below | `Authorization: Bearer` | Always on |
| API key `qai_…` | Its prefix | `X-API-Key` | `TESTLOOKUP_MCP_API_KEY_AUTH`, off by default |
| OAuth token `tlat_…` | Its prefix | `Authorization: Bearer` with the proof headers | `TESTLOOKUP_MCP_OAUTH`, off by default |

With `TESTLOOKUP_MCP_OAUTH` off, a `tlat_` value is treated as an access token and refused, no protected-resource metadata is served, and the 401 is the one the server gave before this existed. A test pins that.

With it on, the other two credentials keep working on the same endpoint: a Claude connector that sends a key in a header, a Codex entry with a bearer token and a ChatGPT connection over OAuth can use one server. The SDK's resource check then applies to every credential, so the verifier reports the server's own address for the two first-party credentials, which are valid at this server by definition.

The stdio transport is unchanged. OAuth is a network sign-in.

**Settings.** All off or empty by default.

| Where | Setting | Default | Meaning |
|---|---|---|---|
| API | `MCP_OAUTH_ENABLED` | `false` | The feature. Off: every route 404, every token refused |
| API | `MCP_OAUTH_RESOURCES` | empty | The MCP server addresses tokens may be issued for |
| API | `MCP_OAUTH_RESOURCE_SECRET` | empty | The proof secret shared with the MCP server; at least 32 characters, and not the value of another secret |
| API | `MCP_OAUTH_RESOURCE_SECRET_PREVIOUS` | empty | The proof secret before a rotation; accepted while it is set |
| API | `MCP_OAUTH_CLIENT_ID_HOSTS` | empty | Hosts whose client metadata documents are accepted |
| API | `MCP_OAUTH_REDIRECT_URIS` | empty | Redirect addresses that may receive a sign-in |
| API | `MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS` | `false` | Accept redirects to the person's own machine |
| API | `MCP_OAUTH_SCOPES` | `project:read` | Scopes a connection may get; `project:write` and `ai` can be added |
| API | `MCP_OAUTH_ACCESS_TOKEN_MINUTES`, `MCP_OAUTH_REFRESH_TOKEN_DAYS`, `MCP_OAUTH_GRANT_MAX_DAYS` | 30, 30, 90 | Lifetimes |
| MCP server | `TESTLOOKUP_MCP_OAUTH` | `false` | Accept OAuth tokens and publish the metadata |
| MCP server | `TESTLOOKUP_MCP_RESOURCE_URL` | empty | This server's public `/mcp` address |
| MCP server | `TESTLOOKUP_MCP_OAUTH_ISSUER` | empty | The issuer, exactly as the API states it |
| MCP server | `TESTLOOKUP_MCP_RESOURCE_SECRET` | empty | The same proof secret |

Turned on with a setting missing, a secret too short, or an address that is neither `https` nor loopback, the API or the MCP server refuses to start and names the setting. A half-configured sign-in should not run. The API also refuses the combination with `DEMO_MODE`.

Docker Compose fills the four MCP server settings from the API's (`MCP_OAUTH_ENABLED`, `PUBLIC_BASE_URL`, `MCP_OAUTH_RESOURCES`, `MCP_OAUTH_RESOURCE_SECRET`), so they are written once. The Kubernetes manifests route the metadata path and leave the switches to the operator.

**What the operator must publish.** A hosted connector that sends a key needs only the MCP server on the internet. With OAuth the assistant's servers also call the issuer's metadata, token and revocation routes, and the person's browser opens the consent page. So the web address must be reachable from the vendor for those three paths, and by the person for the page.

## Threats and controls

The boundary, the entry points and the credential are in the tables of [THREAT_MODEL.md](../../THREAT_MODEL.md). These are the threats specific to the sign-in.

| # | Threat | Control | What remains |
|---|---|---|---|
| 1 | An authorization code is intercepted on its way back | PKCE with S256 is required and `plain` is refused; the code lasts 60 seconds, works once and is tied to the client, redirect address and MCP server; a second use revokes the connection | |
| 2 | A hostile client talks a person into connecting it | No client can register itself. A client is a document on a host the operator listed, or one an administrator created. The consent page shows the client's host and the redirect host | A person can still approve a real assistant they did not mean to |
| 3 | The sign-in is used to send a browser somewhere else (open redirect) | A redirect happens only to an address that is both declared by the client and on the operator's list, compared exactly. Errors found before that are shown on the page | |
| 4 | A client is tricked into sending a code to the wrong server (mix-up) | The response carries `iss`, the metadata says so, and there is one issuer | |
| 5 | A token leaks: from a log, or from the vendor | It is opaque, stored hashed, lasts 30 minutes, and is redacted by its prefix. It works only at one MCP server and never directly on the API. Revocation is immediate | Until it expires or is revoked it can call that MCP server's tools |
| 6 | A token for the MCP server is used somewhere else | The resource is stored with the token and compared by the MCP server and by the API; the API requires the MCP server's proof | |
| 7 | A token does more than its person may | Role and membership are read on every request; scopes and the one project are enforced by the API-key code; `project:admin` and the empty scope list can never be granted; a token cannot create keys or approve anything | |
| 8 | A consent is forged: by another site, by framing the page, or by a script running in the page | The session travels in a header, never a cookie, so another site's request carries no credential. The page cannot be framed (`frame-ancestors 'none'`, already set). An account with MFA must enter a fresh code | An account without MFA is protected by its session alone, as it is when it creates an API key today |
| 9 | An attacker starts a sign-in in their own assistant and sends the link to a victim, who approves, and the attacker's assistant gets the victim's project | The consent page says to continue only if the person started it, and shows the account and project being shared. The real defence is the client tying `state` to the browser that started the sign-in, which is the vendor's code | Depends on the client |
| 10 | The API is made to fetch an internal address (SSRF) through a client ID | Only listed hosts, `https` only, the public-only transport that connects to the address it checked, no redirects, 5 seconds, 64 KiB, and only for a signed-in person | |
| 11 | The public routes are flooded | No route creates rows for an anonymous caller. The token and revocation routes are rate-limited per address. Expired rows are swept hourly | |
| 12 | The proof secret leaks | It opens nothing without a valid token. Each proof covers one token for five minutes. It can be rotated without a gap | A compromised MCP server sees the tokens that pass through it, as it sees keys and session tokens today |
| 13 | A refresh token is copied from the client | Replaced on every use; a second use revokes the connection; the connection ends after 90 days; the person and the administrator can end it | Until the real client next refreshes, the copy works |
| 14 | A refresh is used to get more | `scope` can only shrink at refresh; the resource and the project cannot change | |
| 15 | Text in a test report steers the assistant into a write | Unchanged: marking of untrusted text, write approvals, read-only mode. New: a connection is read-only unless the operator and the person both chose otherwise | |
| 16 | The feature is switched on half-configured | Start-up refuses a missing or short secret, a missing resource or issuer, and a public address that is not `https` | |
| 17 | The account changes: deactivated, removed from the project, password reset, sessions ended by an administrator | Each stops the connection on the next request | |
| 18 | A demo deployment hands out connections | A demo session cannot approve a consent | |

## How it fits each product

| Product | What it needs | In this design |
|---|---|---|
| ChatGPT on the web, custom MCP server | OAuth; discovery through the 401 or the well-known address; S256; `resource`; a client it can use without a secret; its fixed redirect, which needs `iss` | All present. Operator lists host `chatgpt.com` and the redirect address |
| ChatGPT public directory | The above; no key or fixed header; tool hints (already in place); a reviewer account that signs in without MFA approval; a file on the MCP host proving the domain | OAuth part present. The reviewer account and the domain file are steps of a submission, not of this change |
| Claude custom connector | A 401 with `resource_metadata`; `resource` equal to the connector's address; client metadata documents advertised with `none`, or a client ID the person enters; rotation; `invalid_grant` on a dead refresh token; answers within 10 seconds | All present. Operator lists host `claude.ai` and the callback address |
| Claude connector directory | OAuth for a service with accounts; tool titles and hints (in place); tool names of at most 64 characters (enforced) | OAuth part present |
| Claude Code, and by expectation Codex and MCP Inspector | A loopback redirect on any port | Present behind `MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS`. They also keep working with a key or a session token |

A directory listing of a self-hosted product raises questions this change does not answer: each customer has their own address, and a listing needs a server a reviewer can reach.

## Not in this version

| Left out | Why | Follow-up |
|---|---|---|
| Dynamic client registration | Decision D1 | Behind its own switch if a client appears that offers nothing else |
| Client authentication with a signed assertion (`private_key_jwt`) | ChatGPT prefers it and falls back to `none`. It would make a copied refresh token useless without OpenAI's key | The most useful next step for ChatGPT. Needs a key-set fetch from the listed host and single-use assertion ids |
| Step-up, and per-tool scope hints for ChatGPT (`securitySchemes`, `mcp/www_authenticate`) | A connection asks for everything the operator allows at the start | If people often connect read-only and then need a write |
| Publishing the three OAuth paths through the MCP server's own host, so the web address need not face the vendor | More moving parts in the MCP server | If operators ask to keep the web app private |
| Checking ChatGPT's client certificate | Belongs at the reverse proxy | Documented as an option for the proxy |
| OpenID Connect (ID tokens, user info) | Nothing here needs it | None planned |

## Where it is

| Part | Where |
|---|---|
| Tables `oauth_clients`, `oauth_authorization_codes`, `oauth_grants`, `oauth_tokens` | [Migration 0288](../../backend/migrations/versions/0288_oauth_connections.py), [models](../../backend/app/models/postgres.py), the [data dictionary](../reference/data-dictionary.md#oauth_grants) |
| Settings and start-up checks | [oauth_settings.py](../../backend/app/core/oauth_settings.py), [config.py](../../backend/app/core/config.py) |
| Clients and the document fetch, the checks of a request, codes, tokens, rotation, revocation, the proof | [services/oauth](../../backend/app/services/oauth) |
| Routes | [routers/oauth.py](../../backend/app/routers/oauth.py) |
| Accepting the token, and the routes closed to it | [deps.py](../../backend/app/core/deps.py) |
| What ends connections | [auth.py](../../backend/app/routers/auth.py), [user_lockout.py](../../backend/app/services/user_lockout.py), [subject_erasure_service.py](../../backend/app/services/subject_erasure_service.py) |
| The hourly sweep | [expired_credential_cleanup.py](../../backend/app/services/expired_credential_cleanup.py) |
| The consent page | [OAuthAuthorizePage.tsx](../../frontend/src/pages/OAuthAuthorizePage.tsx) at `/oauth/authorize` |
| The Connected assistants list | [ConnectedAssistantsCard.tsx](../../frontend/src/components/account/ConnectedAssistantsCard.tsx) on the profile page |
| The administrator's screen | [AssistantsPage.tsx](../../frontend/src/pages/settings/AssistantsPage.tsx) at `/settings/assistants` |
| The metadata path | [nginx.conf.template](../../frontend/nginx.conf.template) and the [Kubernetes ingress](../../k8s/base/ingress.yaml) |
| MCP server | [config.py](../../mcp/config.py), [token_verifier.py](../../mcp/token_verifier.py), [client.py](../../mcp/client.py), [server.py](../../mcp/server.py) |
| Redaction and scanning | [redaction_service.py](../../backend/app/services/redaction_service.py), [errorReporting.ts](../../frontend/src/utils/errorReporting.ts), `.gitleaks.toml` |

## How this was checked

Each rule has a test that fails when the rule is taken out. That was checked by taking out about a hundred of them, one at a time, in a copy of the code.

| What | How |
|---|---|
| The whole sign-in | [An end-to-end test](../../backend/tests/integration/test_mcp_oauth_sign_in_end_to_end.py). The MCP SDK's own OAuth client is given only the `/mcp` address of a running MCP server. It discovers the sign-in, sends the authorization request with PKCE, exchanges the code and calls a tool. The same test shows a token for another MCP server, an expired token and an ended connection each refused. Two things are stood in for: the browser (the test sends the consent page's two requests itself) and the web site that publishes the client's document |
| The consent, the token endpoint, the connection and what ends it | [Consent](../../backend/tests/routers/test_oauth_consent_routes.py) and [token and connection](../../backend/tests/routers/test_oauth_token_and_connection_routes.py) route tests, on the real application |
| Two requests with one code or one refresh token at the same moment | [Tests on PostgreSQL](../../backend/tests/integration/test_oauth_connection_races_postgres.py) |
| Every place that ends sessions decides about connections too | [A test](../../backend/tests/regression/test_every_session_cutoff_decides_about_connected_assistants.py) that fails when a new one is added without a decision |
| The MCP server: metadata, the 401, the proof, refusals, the two older credentials | [mcp/tests/test_mcp_oauth_resource.py](../../mcp/tests/test_mcp_oauth_resource.py) |
| The pages | Component tests, and once by hand in a browser on 2026-12-25: the SDK client asked, a person signed in, chose one of two projects and allowed it, the tool call returned that project only, and after Disconnect the client had to ask again |
| ChatGPT and Claude themselves | On 2026-12-30, from both websites, against a full stack with demo data behind two temporary public HTTPS addresses. Both took the client metadata document route (`https://chatgpt.com/oauth/client.json` and `https://claude.ai/oauth/mcp-oauth-client-metadata`), so neither needed a registered client or dynamic registration (decision D1). A person approved one project for reading, and each product then called read tools |

**Not checked:**

- **What ChatGPT and Claude do later in a connection.** Neither was watched renewing a token, after a disconnect, or asking for a write. A script with their client documents did the first two and had a write refused, through the same public addresses.
- **How each client behaves when a refresh answer is lost.** See [Lifetimes, refresh and rotation](#lifetimes-refresh-and-rotation).
- **A Kubernetes deployment behind a public host name.** The ingress rules are tested as configuration, not on a live cluster. The 2026-12-30 check used containers on one computer behind a tunnel.
