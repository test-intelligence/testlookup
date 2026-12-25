.PHONY: install start http sse

install: ## Install MCP server Python dependencies
	pip install -r requirements.txt

start: ## Start MCP server (stdio mode)
	python server.py --transport stdio

http: ## Start MCP server (Streamable HTTP at /mcp, plus SSE at /sse, on port 8002)
	python server.py --transport http --port 8002

sse: ## Start MCP server (SSE only, on port 8002)
	python server.py --transport sse --port 8002
