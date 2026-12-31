"""Settings every test in this folder starts from.

The server offers the ``core`` toolset unless ``TESTLOOKUP_MCP_TOOLSETS`` says
otherwise. Most tests here are about one tool or about the whole catalogue
(every tool's annotations, parameters, routes, result marking), so the server
they import is started with every toolset. The default itself is tested where
it matters: ``test_mcp_toolsets.py`` starts a server with the setting unset,
and ``test_claude_desktop_extension.py`` starts the packaged extension with
only the variables its manifest sets.

When the configured address answers with a web page, the server looks for the
API that page belongs to (``find_api.py``), which sends requests of its own.
Tests that hand the client a made-up answer must not set that off against
whatever listens on this machine, so the search is off here.
``test_mcp_web_address.py`` turns it on, against web servers and APIs it starts.

Set before anything imports ``config``: its settings are read once, at import.
"""

import os

os.environ.setdefault("TESTLOOKUP_MCP_TOOLSETS", "all")
os.environ.setdefault("TESTLOOKUP_MCP_FIND_API_ADDRESS", "false")
