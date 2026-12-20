#!/usr/bin/env python3
"""Minimal MCP server exposing Smart Medicine core REST API as tools.

Runs over stdio using JSON-RPC 2.0 (MCP). Configure via environment:
  SMARTMED_BASE_URL  (default http://127.0.0.1:8000)
  SMARTMED_TOKEN     (DRF token for an authenticated user)
"""
import json
import os
import sys
import urllib.request
import urllib.error

BASE = os.getenv("SMARTMED_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
TOKEN = os.getenv("SMARTMED_TOKEN", "")


def _api(path, method="GET", body=None):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if TOKEN:
        headers["Authorization"] = "Token " + TOKEN
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode()
            try:
                return json.loads(raw) if raw else {}
            except Exception:
                return {"raw": raw}
    except urllib.error.HTTPError as e:
        return {"error": e.code, "detail": e.read().decode()[:500]}
    except Exception as e:
        return {"error": str(e)}


TOOLS = [
    {
        "name": "smartmed_health",
        "description": "Check Smart Medicine core health.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "smartmed_dashboard",
        "description": "Get the real-time dashboard summary.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "smartmed_list_alerts",
        "description": "List alerts (optionally filter by status).",
        "inputSchema": {
            "type": "object",
            "properties": {"status": {"type": "string"}},
        },
    },
    {
        "name": "smartmed_run_alerts",
        "description": "Run the alert automation scan.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "smartmed_list_batches",
        "description": "List batches.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def call_tool(name, args):
    args = args or {}
    if name == "smartmed_health":
        return _api("/api/health/")
    if name == "smartmed_dashboard":
        return _api("/api/dashboard/")
    if name == "smartmed_list_alerts":
        status = args.get("status")
        path = "/api/alerts/"
        if status:
            path += "?status=" + status
        return _api(path)
    if name == "smartmed_run_alerts":
        return _api("/api/alerts/run/", method="POST", body={})
    if name == "smartmed_list_batches":
        return _api("/api/batches/")
    return {"error": "unknown tool"}


def handle(msg):
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "smartmed-mcp", "version": "1.0.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        result = call_tool(name, args)
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {"content": [{"type": "text", "text": json.dumps(result)}]},
        }
    if method == "notifications/initialized":
        return None
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
