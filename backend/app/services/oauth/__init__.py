"""OAuth sign-in for assistants that connect to the MCP server.

The API is the authorization server: it identifies the client
(:mod:`~app.services.oauth.clients`), checks what the client asks for
(:mod:`~app.services.oauth.authorization`), and issues, refreshes, checks and
ends connections (:mod:`~app.services.oauth.connections`). The MCP server
proves itself with :mod:`~app.services.oauth.proof`.

Nothing here commits: the routes own the transaction. Off unless
``MCP_OAUTH_ENABLED``. The design and the threats it answers are in
``docs/architecture/mcp-oauth-design.md``.
"""
