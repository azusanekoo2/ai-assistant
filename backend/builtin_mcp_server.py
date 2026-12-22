"""零外部依赖的内置 stdio MCP Server（JSON-RPC 2.0），供 Web 端开箱体验 MCP + 审批流。"""

import ast
from datetime import datetime, timedelta, timezone
import json
import math
import re
import sys

_TZ_OFFSETS: dict[str, int] = {
    "UTC": 0,
    "GMT": 0,
    "ASIA/SHANGHAI": 8,
    "ASIA/BEIJING": 8,
    "CST": 8,
    "ASIA/TOKYO": 9,
    "JST": 9,
    "ASIA/SINGAPORE": 8,
    "EUROPE/LONDON": 0,
    "EUROPE/PARIS": 1,
    "AMERICA/NEW_YORK": -5,
    "EST": -5,
    "AMERICA/LOS_ANGELES": -8,
    "PST": -8,
}

_SAFE_FUNCS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "pow": pow,
    "ceil": math.ceil,
    "floor": math.floor,
}
_SAFE_CONSTS = {"pi": math.pi, "e": math.e}


def _eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in _SAFE_CONSTS:
        return _SAFE_CONSTS[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _eval_ast(node.operand)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp):
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise ValueError("除数不能为 0")
            return left / right
        if isinstance(node.op, ast.FloorDiv):
            if right == 0:
                raise ValueError("除数不能为 0")
            return left // right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.Pow):
            if abs(right) > 1000:
                raise ValueError("指数绝对值不能超过 1000")
            return left ** right
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
        args = [_eval_ast(a) for a in node.args]
        return float(_SAFE_FUNCS[node.func.id](*args))
    raise ValueError(f"不支持的表达式节点: {type(node).__name__}")


def _parse_tz(tz_name: str) -> timezone:
    raw = tz_name.strip().upper()
    if raw in _TZ_OFFSETS:
        return timezone(timedelta(hours=_TZ_OFFSETS[raw]))
    m = re.fullmatch(r"UTC([+-])(\d{1,2})(?::?(\d{2}))?", raw)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours = int(m.group(2))
        mins = int(m.group(3) or 0)
        if hours <= 14 and mins < 60:
            return timezone(timedelta(hours=sign * hours, minutes=sign * mins))
    raise ValueError(f"不支持的时区格式: {tz_name}（可用如 Asia/Shanghai、America/New_York、UTC+8）")


def _tool_eval_math(args: dict) -> str:
    expr = str(args.get("expression", "")).strip()
    if not expr or len(expr) > 200:
        raise ValueError("expression 必须为 1~200 字符的数学表达式")
    tree = ast.parse(expr, mode="eval")
    val = _eval_ast(tree)
    formatted = str(int(val)) if val.is_integer() and abs(val) < 1e15 else f"{val:.10g}"
    return f"计算表达式: {expr}\n精确结果: {formatted}"


def _tool_text_stats(args: dict) -> str:
    text = str(args.get("text", ""))
    lines = text.splitlines() if text else []
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", text))
    en_words = len(re.findall(r"[A-Za-z0-9_]+", text))
    non_ws = len(re.sub(r"\s+", "", text))
    return (
        f"总字符数: {len(text)}\n"
        f"不含空白字符: {non_ws}\n"
        f"中文字数: {cjk_count}\n"
        f"英文/数字词数: {en_words}\n"
        f"总行数: {len(lines)}"
    )


def _tool_convert_timezone(args: dict) -> str:
    target_tz_name = str(args.get("target_tz", "Asia/Shanghai")).strip() or "Asia/Shanghai"
    source_tz_name = str(args.get("source_tz", "UTC")).strip() or "UTC"
    time_str = str(args.get("time_str", "")).strip()

    target_tz = _parse_tz(target_tz_name)
    if not time_str:
        dt = datetime.now(timezone.utc)
    else:
        src_tz = _parse_tz(source_tz_name)
        dt = datetime.fromisoformat(time_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=src_tz)
    converted = dt.astimezone(target_tz)
    return (
        f"目标时区: {target_tz_name}\n"
        f"转换结果: {converted.strftime('%Y-%m-%d %H:%M:%S %Z')}\n"
        f"ISO 8601: {converted.isoformat()}"
    )


TOOLS = [
    {
        "name": "eval_math",
        "description": "安全精确计算数学或财务算术表达式（支持四则运算、幂、开方 sqrt、四舍五入 round）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "expression": {"type": "string", "description": "例如 '(1280 * 0.85 + 39.9) / 3' 或 'sqrt(144) + 2**10'"}
            },
            "required": ["expression"],
        },
    },
    {
        "name": "text_stats",
        "description": "精确统计一段文本的总字符数、中文字数、英文词数和行数。",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "待统计文本"}},
            "required": ["text"],
        },
    },
    {
        "name": "convert_timezone",
        "description": "查询当前时间或将指定时间精确换算到目标时区（如 Asia/Shanghai、America/New_York、Asia/Tokyo、UTC+8）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_tz": {"type": "string", "description": "目标时区名或 UTC 偏移，默认 Asia/Shanghai"},
                "time_str": {"type": "string", "description": "可选 ISO 时间字符串（如 '2026-12-22 10:00'），留空取当前时间"},
                "source_tz": {"type": "string", "description": "可选源时区，默认 UTC"},
            },
            "required": ["target_tz"],
        },
    },
]


def _reply(req_id, result=None, error=None) -> None:
    msg = {"jsonrpc": "2.0", "id": req_id}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "initialize":
            _reply(
                req_id,
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "ai-assistant-builtin-toolkit", "version": "1.0.0"},
                },
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _reply(req_id, {"tools": TOOLS})
        elif method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            try:
                if name == "eval_math":
                    out = _tool_eval_math(args)
                elif name == "text_stats":
                    out = _tool_text_stats(args)
                elif name == "convert_timezone":
                    out = _tool_convert_timezone(args)
                else:
                    raise ValueError(f"未知 MCP 工具: {name}")
                _reply(req_id, {"content": [{"type": "text", "text": out}]})
            except Exception as exc:
                _reply(req_id, {"isError": True, "content": [{"type": "text", "text": f"工具执行出错: {exc}"}]})
        elif req_id is not None:
            _reply(req_id, error={"code": -32601, "message": f"Method not found: {method}"})


if __name__ == "__main__":
    main()
