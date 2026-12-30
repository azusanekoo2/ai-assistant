"""OpenAI 兼容流的分片合并、结束标志和逐轮完整性。"""

from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from completion_round import CompletionRound, IncompleteReply


OFFERED = [{"type": "function", "function": {"name": "lookup"}}]


def call(index=0, name="lookup", args="{}", identifier="one"):
    return NS(index=index, id=identifier, function=NS(name=name, arguments=args))


def frame(content=None, tools=None, finish=None):
    delta = NS(content=content, tool_calls=tools)
    return NS(choices=[NS(delta=delta, finish_reason=finish)])


class RoundTests(unittest.TestCase):
    def test_parallel_fragmented_calls_and_empty_stop_delta(self):
        current = CompletionRound()
        current.accept(frame(tools=[call(1, "look", '{"name":', "two"), call(0, "look", '{"id":')]))
        current.accept(frame(tools=[call(0, "up", "8}", None), call(1, "up", '"甲"}', None)]))
        current.accept(frame(finish="tool_calls"))
        calls = current.validated_calls(OFFERED)
        self.assertEqual([c["id"] for c, _ in calls], ["one", "two"])
        self.assertEqual([obj for _, obj in calls], [{"id": 8}, {"name": "甲"}])

        current = CompletionRound()
        self.assertEqual(current.accept(frame("已完成。")), "已完成。")
        current.accept(NS(choices=[NS(delta=None, finish_reason="stop")]))
        current.accept(NS(choices=[]))
        self.assertEqual(current.validated_calls(None), [])

    def test_provider_interruptions_are_public_only_as_known_reasons(self):
        for value, expected in (("length", "length"), ("content_filter", "content_filter"),
                                ("insufficient_system_resource", "insufficient_system_resource"),
                                ("private-provider-failure", "interrupted"), (None, "interrupted")):
            with self.subTest(reason=value):
                current = CompletionRound()
                current.accept(frame("回答", finish=value))
                with self.assertRaises(IncompleteReply) as error:
                    current.validated_calls(None)
                self.assertEqual(error.exception.code, expected)
                self.assertNotIn("private", str(error.exception))

    def test_malformed_calls_mismatched_markers_and_empty_output(self):
        for frames in [
            [frame("  ", finish="stop")],
            [frame(finish="tool_calls")],
            [frame("开始", [call()], finish="stop")],
            [frame("已结束", finish="stop"), frame("额外片段")],
            [frame("已结束", finish="stop"), frame(finish="length")],
            [frame(tools=[call(0), call(1)], finish="tool_calls")],
            [frame(tools=[call(args="[]")], finish="tool_calls")],
            [frame(tools=[call(args="null")], finish="tool_calls")],
            [frame(tools=[call(2)], finish="tool_calls")],
            [frame(tools=[call(name="")], finish="tool_calls")],
            [frame(tools=[call(identifier="")], finish="tool_calls")],
            [frame(tools=[call()]), frame(tools=[call(identifier="other")], finish="tool_calls")],
        ]:
            with self.subTest(frames=frames), self.assertRaises(IncompleteReply):
                current = CompletionRound()
                for chunk in frames:
                    current.accept(chunk)
                current.validated_calls(OFFERED)
