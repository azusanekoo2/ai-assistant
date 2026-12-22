"""Web 端异步 stdio MCP 客户端管理器（零外部 SDK，支持内置工具与 mcp_servers.json 热扩展）。"""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

DEFAULT_MCP_CONFIG = Path(__file__).resolve().parent / "mcp_servers.json"
BUILTIN_MCP_SCRIPT = Path(__file__).resolve().parent / "builtin_mcp_server.py"
RPC_TIMEOUT_SEC = 15.0


class _StdioMCPClient:
    """单个 stdio MCP 子进程客户端（线程锁串行化读写，由上层通过 to_thread 非阻塞调用）。"""

    def __init__(self, name: str, command: str, args: list[str], env: dict[str, str] | None = None) -> None:
        self.name = name
        self.command = command
        self.args = args
        self.extra_env = env or {}
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._req_id = 0
        self.tools: list[dict] = []

    def start(self) -> list[dict]:
        proc_env = os.environ.copy()
        # 屏蔽主服务敏感密钥，避免第三方 MCP 子进程读取
        for secret in ("DEEPSEEK_API_KEY", "EMBEDDING_API_KEY", "JWT_SECRET_KEY"):
            proc_env.pop(secret, None)
        proc_env.update(self.extra_env)

        self._proc = subprocess.Popen(
            [self.command, *self.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=proc_env,
        )
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "ai-assistant-web", "version": "1.0.0"},
            },
        )
        self._notify("notifications/initialized", {})
        res = self._rpc("tools/list", {})
        self.tools = list(res.get("tools") or [])
        return self.tools

    def _notify(self, method: str, params: dict) -> None:
        if not self._proc or not self._proc.stdin:
            return
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        self._proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def _rpc(self, method: str, params: dict) -> dict:
        with self._lock:
            if not self._proc or self._proc.poll() is not None or not self._proc.stdin or not self._proc.stdout:
                raise RuntimeError(f"MCP 服务 [{self.name}] 未运行")
            self._req_id += 1
            rid = self._req_id
            req = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
            self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()

            while True:
                line = self._proc.stdout.readline()
                if not line:
                    raise RuntimeError(f"MCP 服务 [{self.name}] 意外关闭连接")
                line = line.strip()
                if not line:
                    continue
                try:
                    resp = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if resp.get("id") != rid:
                    continue
                if "error" in resp:
                    raise RuntimeError(f"MCP 报错: {resp['error'].get('message', resp['error'])}")
                return resp.get("result") or {}

    def call_tool(self, raw_tool_name: str, arguments: dict) -> str:
        res = self._rpc("tools/call", {"name": raw_tool_name, "arguments": arguments})
        blocks = res.get("content") or []
        parts = [str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        text = "\n".join(p for p in parts if p).strip() or json.dumps(res, ensure_ascii=False)
        if res.get("isError"):
            return f"MCP 工具报错: {text}"
        return text

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                if stream:
                    try:
                        stream.close()
                    except Exception:
                        pass
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        finally:
            self._proc = None


class WebMCPManager:
    """管理所有已加载的 MCP Server，提供 OpenAI Tool Schema 与异步调用接口。"""

    def __init__(self) -> None:
        self._clients: dict[str, _StdioMCPClient] = {}
        self._tool_index: dict[str, tuple[str, str, dict]] = {}

    def startup(self, config_path: Path = DEFAULT_MCP_CONFIG, *, include_builtin: bool = True) -> list[str]:
        """启动内置演示 MCP Server 及可选外部 mcp_servers.json 配置。"""
        servers: dict[str, dict] = {}
        if include_builtin and BUILTIN_MCP_SCRIPT.is_file():
            servers["toolkit"] = {
                "command": sys.executable,
                "args": [str(BUILTIN_MCP_SCRIPT)],
            }
        if config_path.is_file():
            try:
                raw = json.loads(config_path.read_text(encoding="utf-8"))
                for name, cfg in (raw.get("mcpServers") or {}).items():
                    if isinstance(cfg, dict) and cfg.get("command"):
                        servers[name] = cfg
            except Exception:
                pass

        loaded_names: list[str] = []
        for srv_name, cfg in servers.items():
            if srv_name in self._clients:
                continue
            client = _StdioMCPClient(
                srv_name,
                str(cfg["command"]),
                [str(a) for a in (cfg.get("args") or [])],
                cfg.get("env") if isinstance(cfg.get("env"), dict) else None,
            )
            try:
                tools = client.start()
            except Exception:
                client.close()
                continue
            self._clients[srv_name] = client
            for t in tools:
                raw_name = t.get("name", "")
                if not raw_name:
                    continue
                exposed_name = f"mcp_{srv_name}__{raw_name}"
                self._tool_index[exposed_name] = (srv_name, raw_name, t)
                loaded_names.append(exposed_name)
        return loaded_names

    def has_tool(self, exposed_name: str) -> bool:
        return exposed_name in self._tool_index

    def list_tools_info(self) -> list[dict]:
        return [
            {
                "name": exposed_name,
                "server": srv_name,
                "raw_name": raw_name,
                "description": meta.get("description", ""),
                "requires_approval": True,
            }
            for exposed_name, (srv_name, raw_name, meta) in self._tool_index.items()
        ]

    def get_openai_schemas(self) -> list[dict]:
        schemas: list[dict] = []
        for exposed_name, (srv_name, _, meta) in self._tool_index.items():
            params = meta.get("inputSchema") or {"type": "object", "properties": {}}
            desc = meta.get("description") or f"MCP 工具 ({srv_name})"
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": exposed_name,
                        "description": f"[MCP:{srv_name}，需用户网页确认] {desc}",
                        "parameters": params,
                    },
                }
            )
        return schemas

    async def call_tool(self, exposed_name: str, raw_args: str) -> str:
        entry = self._tool_index.get(exposed_name)
        if entry is None:
            return f"未知 MCP 工具: {exposed_name}"
        srv_name, raw_name, _ = entry
        client = self._clients.get(srv_name)
        if client is None:
            return f"MCP 服务不可用: {srv_name}"
        try:
            args = json.loads(raw_args) if raw_args.strip() else {}
            if not isinstance(args, dict):
                return "MCP 参数必须是 JSON 对象"
        except json.JSONDecodeError:
            return "MCP 参数不是合法 JSON"
        return await asyncio.wait_for(
            asyncio.to_thread(client.call_tool, raw_name, args),
            timeout=RPC_TIMEOUT_SEC,
        )

    def shutdown(self) -> None:
        for client in list(self._clients.values()):
            client.close()
        self._clients.clear()
        self._tool_index.clear()


mcp_manager = WebMCPManager()
