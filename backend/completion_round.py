"""校验一轮流式回复的结束标志和完整工具参数。未确认结束的输出只供回看。"""

import json
import time

from trace_util import extract_usage_dict


_MESSAGES = {
    "length": "回答达到模型长度上限，内容可能不完整。可以缩小问题范围后重试。",
    "content_filter": "模型服务提前结束了这条回复，请检查提问内容。",
    "insufficient_system_resource": "模型服务暂时无法完成回复，请稍后重试。",
    "interrupted": "未收到完整的结束标记，回复可能不完整，请稍后重试。",
    "invalid_tool": "工具请求无效或不完整，本轮工具未执行。请重新提问。",
    "empty": "模型没有返回正文，请稍后重试。",
}


class IncompleteReply(Exception):
    """只向用户和历史记录提供已知原因，不透传供应商字段。"""

    def __init__(self, reason):
        self.code = reason if isinstance(reason, str) and reason in _MESSAGES else "interrupted"
        super().__init__(_MESSAGES[self.code])


class CompletionRound:
    """只保存本轮工具和推理片段，展示用正文由调用方按帧推送。"""

    def __init__(self):
        self.started = time.perf_counter()
        self.usage = (0, 0, 0)
        self.content = []
        self.reasoning = []
        self._calls = {}
        self._finish = None
        self._conflict = False
        self._refused = False

    def accept(self, chunk):
        if getattr(chunk, "usage", None) is not None:
            # OpenAI 兼容接口返回本轮累计值。尾帧可能重复，不能重复扣算。
            self.usage = extract_usage_dict(chunk.usage)
        if not chunk.choices:
            return
        choice = chunk.choices[0]
        delta = getattr(choice, "delta", None)
        reason = getattr(choice, "finish_reason", None)
        if self._finish is not None:
            # 结束后仍出现工具或正文时，不可将追加的片段作为可执行命令。
            if (reason and reason != self._finish) or getattr(delta, "content", None) or getattr(delta, "tool_calls", None):
                self._conflict = True
            return
        if reason:
            self._finish = reason
        if delta is None:
            return
        if getattr(delta, "refusal", None):
            self._refused = True
        if getattr(delta, "reasoning_content", None):
            self.reasoning.append(delta.reasoning_content)
        for tool in getattr(delta, "tool_calls", None) or []:
            if type(tool.index) is not int or tool.index < 0:
                raise IncompleteReply("invalid_tool")
            entry = self._calls.setdefault(
                tool.index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
            )
            if tool.id:
                if entry["id"] and tool.id != entry["id"]:
                    raise IncompleteReply("invalid_tool")
                entry["id"] = tool.id
            if tool.function:
                for field in ("name", "arguments"):
                    entry["function"][field] += getattr(tool.function, field, None) or ""
        text = getattr(delta, "content", None)
        if text:
            self.content.append(text)
            return text

    def record(self, tracer, number, calls):
        prompt, completion, cached = self.usage
        tracer.add_llm_round(
            round_idx=number, latency_ms=(time.perf_counter() - self.started) * 1000.0,
            prompt_tokens=prompt, completion_tokens=completion, cached_tokens=cached,
            tool_names=[tc["function"]["name"] for tc, _ in calls],
        )

    def validated_calls(self, tools):
        """在第一次审批或工具调用之前，检查本轮全部分片及结束原因。"""
        if self._refused:
            raise IncompleteReply("content_filter")
        if self._conflict:
            raise IncompleteReply("interrupted")
        if self._finish not in ("stop", "tool_calls"):
            raise IncompleteReply(self._finish)
        if self._finish == "stop" and not self._calls:
            if not any(text.strip() for text in self.content):
                raise IncompleteReply("empty")
            return []
        if not tools or self._finish != "tool_calls" or not self._calls:
            raise IncompleteReply("invalid_tool")

        allowed = {t["function"]["name"] for t in tools}
        seen = set()
        validated = []
        for position, i in enumerate(sorted(self._calls)):
            call = self._calls[i]
            fn = call["function"]
            if i != position or not call["id"] or call["id"] in seen or fn["name"] not in allowed:
                raise IncompleteReply("invalid_tool")
            seen.add(call["id"])
            try:
                arguments = json.loads(fn["arguments"])
            except (ValueError, RecursionError):
                raise IncompleteReply("invalid_tool") from None
            if not isinstance(arguments, dict):
                raise IncompleteReply("invalid_tool")
            validated.append((call, arguments))
        return validated
