"""Agent 执行轨迹追踪与 DeepSeek V4 峰谷动态计费（供 Web SSE 实时展示与持久化）。"""

from datetime import datetime, timedelta, timezone
import time

_CST_TZ = timezone(timedelta(hours=8))

# V4 峰谷人民币单价（元 / 百万 tokens）：(未命中输入, 缓存命中输入, 输出)
MODEL_PEAK_PRICING_CNY: dict[str, tuple[float, float, float]] = {
    "deepseek-flash": (2.00, 0.04, 8.00),
    "deepseek-v4-pro": (9.00, 0.30, 27.00),
}
MODEL_OFF_PEAK_PRICING_CNY: dict[str, tuple[float, float, float]] = {
    "deepseek-flash": (1.00, 0.02, 4.00),
    "deepseek-v4-pro": (4.50, 0.15, 13.50),
}
LEGACY_PRICING_CNY: dict[str, tuple[float, float, float]] = {
    "deepseek-chat": (2.00, 0.20, 3.00),
    "deepseek-reasoner": (2.00, 0.20, 3.00),
}


def is_deepseek_peak_hour(now_dt: datetime | None = None) -> bool:
    """北京时间周一至周五 09:00-12:00、14:00-18:00 为高峰，其余时间半价。"""
    dt = now_dt if now_dt is not None else datetime.now(timezone.utc)
    dt_cst = dt.replace(tzinfo=_CST_TZ) if dt.tzinfo is None else dt.astimezone(_CST_TZ)
    if dt_cst.weekday() >= 5:
        return False
    return (9 <= dt_cst.hour < 12) or (14 <= dt_cst.hour < 18)


def extract_usage_dict(usage_obj) -> tuple[int, int, int]:
    """提取 (prompt_tokens, completion_tokens, cached_tokens)，兼容 DeepSeek 与 OpenAI。"""
    if usage_obj is None:
        return 0, 0, 0
    prompt = max(0, int(getattr(usage_obj, "prompt_tokens", 0) or 0))
    completion = max(0, int(getattr(usage_obj, "completion_tokens", 0) or 0))
    cached = getattr(usage_obj, "prompt_cache_hit_tokens", None)
    if cached is None:
        details = getattr(usage_obj, "prompt_tokens_details", None)
        if details is not None:
            cached = getattr(details, "cached_tokens", 0)
    cached_int = max(0, min(prompt, int(cached or 0)))
    return prompt, completion, cached_int


def estimate_cost_cny(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
    *,
    is_peak: bool | None = None,
) -> float:
    """按模型当前峰谷单价估算本次调用花费（元）。"""
    if model in MODEL_PEAK_PRICING_CNY:
        peak = is_deepseek_peak_hour() if is_peak is None else is_peak
        uncached_p, cached_p, output_p = (
            MODEL_PEAK_PRICING_CNY[model] if peak else MODEL_OFF_PEAK_PRICING_CNY[model]
        )
    else:
        uncached_p, cached_p, output_p = LEGACY_PRICING_CNY.get(model, (2.00, 0.04, 8.00))

    uncached = max(0, prompt_tokens - cached_tokens)
    return (uncached * uncached_p + cached_tokens * cached_p + completion_tokens * output_p) / 1_000_000.0


class TurnTracer:
    """单轮对话的轻量级执行轨迹聚合器（可直接序列化推送给前端 TracePanel）。"""

    def __init__(self, *, model: str, mode: str = "fast") -> None:
        self.model = model
        self.mode = mode
        self.pricing_period = "peak" if is_deepseek_peak_hour() else "off_peak"
        self._start = time.perf_counter()
        self.prompt_tokens = 0
        self.cached_tokens = 0
        self.completion_tokens = 0
        self.cost_cny = 0.0
        self.steps: list[dict] = []

    def add_llm_round(
        self,
        *,
        round_idx: int,
        latency_ms: float,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int,
        tool_names: list[str],
    ) -> None:
        cost = estimate_cost_cny(
            self.model,
            prompt_tokens,
            completion_tokens,
            cached_tokens,
            is_peak=(self.pricing_period == "peak"),
        )
        self.prompt_tokens += prompt_tokens
        self.cached_tokens += cached_tokens
        self.completion_tokens += completion_tokens
        self.cost_cny += cost
        self.steps.append(
            {
                "kind": "llm",
                "round": round_idx,
                "model": self.model,
                "latency_ms": round(latency_ms, 1),
                "prompt_tokens": prompt_tokens,
                "cached_tokens": cached_tokens,
                "completion_tokens": completion_tokens,
                "cost_cny": round(cost, 6),
                "tools": tool_names,
            }
        )

    def add_tool_step(
        self,
        *,
        round_idx: int,
        name: str,
        detail: str,
        latency_ms: float,
        status: str,
        approval: str | None = None,
        hits: int = 0,
    ) -> None:
        self.steps.append(
            {
                "kind": "tool",
                "round": round_idx,
                "name": name,
                "detail": detail[:120],
                "latency_ms": round(latency_ms, 1),
                "status": status,
                "approval": approval,
                "hits": hits,
            }
        )

    def snapshot(self) -> dict:
        total_ms = round((time.perf_counter() - self._start) * 1000.0, 1)
        cache_rate = (
            round(self.cached_tokens / self.prompt_tokens, 4)
            if self.prompt_tokens > 0
            else 0.0
        )
        tool_steps = [s for s in self.steps if s["kind"] == "tool"]
        return {
            "model": self.model,
            "mode": self.mode,
            "pricing_period": self.pricing_period,
            "total_latency_ms": total_ms,
            "prompt_tokens": self.prompt_tokens,
            "cached_tokens": self.cached_tokens,
            "completion_tokens": self.completion_tokens,
            "cache_hit_rate": cache_rate,
            "cost_cny": round(self.cost_cny, 6),
            "tool_count": len(tool_steps),
            "steps": list(self.steps),
        }
