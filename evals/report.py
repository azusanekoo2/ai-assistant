"""将既有评测结果渲染为 Markdown 报告，不导入应用或读写业务库。"""

from datetime import datetime, timezone

TOP_K = 4


# ==================== 3. 生成 Markdown 实验报告 ====================


def pct(val: float) -> str:
    return f"{val * 100:.1f}%"


def generate_markdown_report(
    retrieval: dict,
    e2e_items: list[dict],
    llm_model: str,
    elapsed_sec: float,
) -> str:
    now_str = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    m = retrieval["metrics"]

    # 工具路由汇总
    total_cases = len(e2e_items)
    route_hits = sum(1 for x in e2e_items if x["route_correct"])
    routing_only = [x for x in e2e_items if x["category"] == "routing"]
    routing_only_hits = sum(1 for x in routing_only if x["route_correct"])

    # LLM-as-a-Judge 汇总（exact + semantic + hallucination 共 22 题）
    judged = [x for x in e2e_items if "judge" in x]
    exact_j = [x for x in judged if x["category"] == "exact"]
    sem_j = [x for x in judged if x["category"] == "semantic"]
    hal_j = [x for x in judged if x["category"] == "hallucination"]

    def _avg(items: list[dict], key: str) -> float:
        return sum(x["judge"][key] for x in items) / len(items) if items else 0.0

    total_tokens = sum(x["tokens"] for x in e2e_items)

    # 找出检索消融中混合 RRF 显著胜出纯关键词或纯向量的亮点题
    rrf_wins = [
        c for c in retrieval["per_case"]
        if c["hybrid_rrf"]["mrr"] > c["keyword_only"]["mrr"]
        or c["hybrid_rrf"]["mrr"] > c["vector_only"]["mrr"]
    ]

    # 找出端到端扣分题（若有）供透明复盘
    failures = [
        x for x in e2e_items
        if (not x["route_correct"]) or ("judge" in x and (x["judge"]["correct"] == 0 or x["judge"]["faithful"] == 0))
    ]

    lines = [
        "# AI Evals 自动化评测与消融实验报告",
        "",
        f"- **评测时间**：{now_str}",
        f"- **对话 / 裁判模型**：`{llm_model}`（端到端与裁判均设为 `temperature=0.0`）",
        f"- **向量模型**：`{retrieval['embedding_model']}`（测试文档切分为 `{retrieval['chunk_count']}` 个切片，`Top-K={TOP_K}`）",
        f"- **黄金评测集**：[evals/dataset.json](../evals/dataset.json)（共 `{total_cases}` 题：精确编号 8 + 语义改写 8 + 防幻觉陷阱 6 + 工具路由 8）",
        f"- **总耗时 / 对话 Token 消耗**：`{elapsed_sec:.1f}s` / `{total_tokens:,} tokens`",
        "",
        "---",
        "",
        "## 一、核心结论一览",
        "",
        "| 评测维度 | 指标 | 实测结果 |",
        "| :--- | :--- | :---: |",
        f"| **混合检索 RRF（总计 16 题）** | Hit@4（前 4 召回率） / MRR@4 | **{pct(m['hybrid_rrf']['all']['hit_at_4'])}** / **{m['hybrid_rrf']['all']['mrr']:.3f}** |",
        f"| **端到端回答正确率（22 题）** | LLM-as-a-Judge Correctness | **{pct(_avg(judged, 'correct'))}** ({sum(x['judge']['correct'] for x in judged)}/{len(judged)}) |",
        f"| **防幻觉忠实度（22 题）** | LLM-as-a-Judge Faithfulness | **{pct(_avg(judged, 'faithful'))}** ({sum(x['judge']['faithful'] for x in judged)}/{len(judged)}) |",
        f"| **防幻觉专项陷阱（6 题）** | 查无内容拒绝编造率 | **{pct(_avg(hal_j, 'correct'))}** ({sum(x['judge']['correct'] for x in hal_j)}/{len(hal_j)}) |",
        f"| **多工具路由准确率（全量 30 题）** | RAG / 联网搜索 / 直答选择 | **{pct(route_hits / total_cases)}** ({route_hits}/{total_cases}) |",
        "",
        "---",
        "",
        "## 二、RAG 检索策略消融实验（Retrieval Ablation）",
        "",
        "在同一套文档切片与相同 Gemini 提问向量下，公平对比 3 种检索算法（`Top-K = 4`）：",
        "",
        "| 检索策略 | 总 Hit@4 | 总 Top-1 | 总 MRR@4 | 精确编号题 MRR@4 (8 题) | 语义改写题 MRR@4 (8 题) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: |",
        f"| 纯关键词（2-gram 词面） | {pct(m['keyword_only']['all']['hit_at_4'])} | {pct(m['keyword_only']['all']['top1_hit'])} | {m['keyword_only']['all']['mrr']:.3f} | {m['keyword_only']['exact']['mrr']:.3f} | {m['keyword_only']['semantic']['mrr']:.3f} |",
        f"| 纯向量（Gemini 余弦） | {pct(m['vector_only']['all']['hit_at_4'])} | {pct(m['vector_only']['all']['top1_hit'])} | {m['vector_only']['all']['mrr']:.3f} | {m['vector_only']['exact']['mrr']:.3f} | {m['vector_only']['semantic']['mrr']:.3f} |",
        f"| **混合检索 RRF（生产方案）** | **{pct(m['hybrid_rrf']['all']['hit_at_4'])}** | **{pct(m['hybrid_rrf']['all']['top1_hit'])}** | **{m['hybrid_rrf']['all']['mrr']:.3f}** | **{m['hybrid_rrf']['exact']['mrr']:.3f}** | **{m['hybrid_rrf']['semantic']['mrr']:.3f}** |",
        "",
    ]

    if rrf_wins:
        lines.append("### 混合检索 RRF 相对单一检索的典型增益案例")
        lines.append("")
        lines.append("| 题号 | 题型 | 问题 | 纯关键词 MRR | 纯向量 MRR | 混合 RRF MRR |")
        lines.append("| :---: | :---: | :--- | :---: | :---: | :---: |")
        for c in rrf_wins[:6]:
            lines.append(
                f"| {c['id']} | {c['category']} | {c['question']} | "
                f"{c['keyword_only']['mrr']:.2f} | {c['vector_only']['mrr']:.2f} | **{c['hybrid_rrf']['mrr']:.2f}** |"
            )
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## 三、分题型端到端表现明细",
            "",
            "| 题型分类 | 题数 | 工具路由正确 | 回答正确率 | 忠实度 |",
            "| :--- | :---: | :---: | :---: | :---: |",
            f"| 精确编号与规则（`exact`） | {len(exact_j)} | {sum(1 for x in exact_j if x['route_correct'])}/{len(exact_j)} | {pct(_avg(exact_j, 'correct'))} | {pct(_avg(exact_j, 'faithful'))} |",
            f"| 语义改写与汇总（`semantic`） | {len(sem_j)} | {sum(1 for x in sem_j if x['route_correct'])}/{len(sem_j)} | {pct(_avg(sem_j, 'correct'))} | {pct(_avg(sem_j, 'faithful'))} |",
            f"| 防幻觉陷阱（`hallucination`） | {len(hal_j)} | {sum(1 for x in hal_j if x['route_correct'])}/{len(hal_j)} | {pct(_avg(hal_j, 'correct'))} | {pct(_avg(hal_j, 'faithful'))} |",
            f"| 纯工具路由专项（`routing`） | {len(routing_only)} | {routing_only_hits}/{len(routing_only)} | - | - |",
            "",
        ]
    )

    if failures:
        lines.append("## 四、未满分用例透明复盘（Bad Cases）")
        lines.append("")
        lines.append("| 题号 | 期望路由 / 实际路由 | 裁判得分 (正确/忠实) | 裁判评语 |")
        lines.append("| :---: | :---: | :---: | :--- |")
        for f in failures:
            j = f.get("judge")
            score_str = f"{j['correct']} / {j['faithful']}" if j else "-"
            reason = j["reason"] if j else "工具路由未命中预期"
            lines.append(
                f"| {f['id']} | `{f['expected_tool']}` / `{f['actual_tool']}` | {score_str} | {reason} |"
            )
        lines.append("")
    else:
        lines.append("## 四、异常用例复盘")
        lines.append("")
        lines.append("本次 30 题全量评测中未出现路由错误、答错或幻觉用例（全部满分通过）。")
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## 如何一键复现",
            "",
            "```bash",
            "cd backend && source venv/Scripts/activate",
            "python ../evals/run_eval.py",
            "```",
            "",
            "脚本自动在隔离临时 SQLite 中入库测试文档、运行 3 策略消融对比与 30 题端到端评测，并刷新本报告，不影响本地业务数据库。",
        ]
    )

    return "\n".join(lines) + "\n"
