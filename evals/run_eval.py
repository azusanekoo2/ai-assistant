"""个人 AI 知识助手自动化评测流水线（AI Evals）。

评测内容：
1. 检索消融实验（Retrieval Ablation）：对比 纯关键词 / 纯向量 / 混合检索 RRF 的 Hit@4、Top-1 命中率与 MRR@4
2. Agent 工具路由评测（Tool Routing）：评估多工具环境下 RAG / 联网搜索 / 直接回复 的选择准确率
3. 端到端回答质量评测（LLM-as-a-Judge）：以温度 0 的大模型裁判评估答案正确率与防幻觉忠实度

运行方式：
    cd backend && source venv/Scripts/activate
    python ../evals/run_eval.py
"""

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import numpy as np
from dotenv import load_dotenv
from openai import AsyncOpenAI

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"
HANDBOOK_PATH = PROJECT_ROOT / "docs" / "sample-rag-handbook.md"
REPORT_PATH = PROJECT_ROOT / "docs" / "eval-report.md"
RESULTS_JSON_PATH = Path(__file__).resolve().parent / "results_latest.json"

sys.path.insert(0, str(BACKEND_DIR))
load_dotenv(dotenv_path=BACKEND_DIR / ".env")

import db
import main as app_main
import rag

TOP_K = 4
CONCURRENCY = 4


# ==================== 1. 三种检索策略（消融实验对比） ====================


def rank_keyword_only(query: str, all_chunks: list[dict], top_k: int = TOP_K) -> list[dict]:
    """基线 1：仅使用中文 2-gram + 英文词面关键词覆盖率排序。"""
    q_tokens = rag._tokenize_for_keyword(query)
    if not q_tokens:
        return []
    scored = []
    for chunk in all_chunks:
        c_tokens = rag._tokenize_for_keyword(chunk["content"])
        kw_score = len(q_tokens & c_tokens) / len(q_tokens)
        if kw_score > 0:
            scored.append(
                {
                    "doc_id": chunk["doc_id"],
                    "filename": chunk["filename"],
                    "chunk_index": chunk["chunk_index"],
                    "content": chunk["content"],
                    "score": kw_score,
                }
            )
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]


def rank_vector_only(
    query_vector: list[float],
    all_chunks: list[dict],
    top_k: int = TOP_K,
) -> list[dict]:
    """基线 2：仅使用 Gemini 向量余弦相似度排序（与生产过滤阈值一致 >= 0.25）。"""
    q_vec = np.asarray(query_vector, dtype=np.float32)
    q_norm = float(np.linalg.norm(q_vec))
    scored = []
    for chunk in all_chunks:
        c_vec = np.frombuffer(chunk["embedding"], dtype=np.float32)
        c_norm = float(np.linalg.norm(c_vec))
        if q_norm > 0 and c_norm > 0 and c_vec.shape == q_vec.shape:
            vec_score = float(np.dot(q_vec, c_vec) / (q_norm * c_norm))
        else:
            vec_score = 0.0
        if vec_score >= 0.25:
            scored.append(
                {
                    "doc_id": chunk["doc_id"],
                    "filename": chunk["filename"],
                    "chunk_index": chunk["chunk_index"],
                    "content": chunk["content"],
                    "score": vec_score,
                }
            )
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]


def score_retrieval_case(hits: list[dict], expected_evidence: list[str]) -> dict:
    """计算单题的 Hit@4（完整覆盖证据）、Top-1 命中与 MRR@4。"""
    if not expected_evidence:
        return {"hit_at_4": 1.0, "top1_hit": 1.0, "mrr": 1.0}

    combined = "\n".join(h["content"] for h in hits).lower()
    hit_at_4 = 1.0 if all(ev.lower() in combined for ev in expected_evidence) else 0.0

    top1_text = hits[0]["content"].lower() if hits else ""
    top1_hit = 1.0 if all(ev.lower() in top1_text for ev in expected_evidence) else 0.0

    # MRR@4：首个同时包含所有关键证据的切片名次倒数；若证据跨块，则取首个命中核心锚点证据的名次倒数
    mrr = 0.0
    for idx, hit in enumerate(hits, start=1):
        txt = hit["content"].lower()
        if all(ev.lower() in txt for ev in expected_evidence):
            mrr = 1.0 / idx
            break
    if mrr == 0.0 and hit_at_4 == 1.0:
        anchor = expected_evidence[0].lower()
        for idx, hit in enumerate(hits, start=1):
            if anchor in hit["content"].lower():
                mrr = 1.0 / idx
                break

    return {"hit_at_4": hit_at_4, "top1_hit": top1_hit, "mrr": mrr}


async def run_retrieval_ablation(
    cases: list[dict],
    all_chunks: list[dict],
) -> dict:
    """对所有带证据标注的检索题批量向量化，并在同一向量集上公平跑 3 种检索策略。"""
    retrieval_cases = [
        c for c in cases if c["category"] in ("exact", "semantic") and c.get("expected_evidence")
    ]
    queries = [c["question"] for c in retrieval_cases]
    query_vectors, embedding_model = await rag.embed_texts(queries)

    strategies = ("keyword_only", "vector_only", "hybrid_rrf")
    summary: dict[str, dict] = {
        name: {"all": [], "exact": [], "semantic": []} for name in strategies
    }
    per_case: list[dict] = []

    for case, q_vec in zip(retrieval_cases, query_vectors):
        ev = case["expected_evidence"]
        cat = case["category"]

        hits_map = {
            "keyword_only": rank_keyword_only(case["question"], all_chunks, top_k=TOP_K),
            "vector_only": rank_vector_only(q_vec, all_chunks, top_k=TOP_K),
            "hybrid_rrf": rag.rank_chunks_hybrid(
                query=case["question"],
                query_vector=q_vec,
                all_chunks=all_chunks,
                top_k=TOP_K,
            ),
        }

        row = {"id": case["id"], "category": cat, "question": case["question"]}
        for name in strategies:
            sc = score_retrieval_case(hits_map[name], ev)
            summary[name]["all"].append(sc)
            summary[name][cat].append(sc)
            row[name] = sc
        per_case.append(row)

    def _agg(items: list[dict]) -> dict:
        if not items:
            return {"hit_at_4": 0.0, "top1_hit": 0.0, "mrr": 0.0, "count": 0}
        n = len(items)
        return {
            "count": n,
            "hit_at_4": round(sum(x["hit_at_4"] for x in items) / n, 4),
            "top1_hit": round(sum(x["top1_hit"] for x in items) / n, 4),
            "mrr": round(sum(x["mrr"] for x in items) / n, 4),
        }

    aggregated = {
        name: {bucket: _agg(vals) for bucket, vals in buckets.items()}
        for name, buckets in summary.items()
    }
    return {
        "embedding_model": embedding_model,
        "chunk_count": len(all_chunks),
        "metrics": aggregated,
        "per_case": per_case,
    }


# ==================== 2. 端到端 Agent 路由 + LLM-as-a-Judge 评测 ====================


def _classify_tools(called_names: list[str]) -> str:
    """将模型实际调用的工具序列映射为路由大类：none / rag / web_search。"""
    if not called_names:
        return "none"
    if any(name in ("search_documents", "list_documents") for name in called_names):
        return "rag"
    if any(name in ("web_search", "fetch_webpage") for name in called_names):
        return "web_search"
    return called_names[0]


async def execute_e2e_case(
    client: AsyncOpenAI,
    model: str,
    user_id: str,
    db_path: Path,
    case: dict,
) -> dict:
    """运行与生产 main.py 一致的多工具循环，记录工具路由、检索上下文、最终回答与 Token。"""
    active_tools = app_main.RAG_TOOLS + app_main.WEB_TOOLS
    messages: list[dict] = [
        {"role": "system", "content": app_main.RAG_SYSTEM_PROMPT},
        {"role": "user", "content": case["question"]},
    ]

    called_tools: list[str] = []
    retrieved_context_parts: list[str] = []
    total_prompt = 0
    total_completion = 0
    final_answer = ""

    # 针对纯路由测试的 web_search 题，只测第一轮工具选择即可，避免外部网页波动干扰路由评测
    max_rounds = 1 if case["expected_tool"] == "web_search" else app_main.MAX_TOOL_ROUNDS

    for round_idx in range(max_rounds):
        use_tools = round_idx < app_main.MAX_TOOL_ROUNDS - 1
        kwargs: dict = {
            "model": model,
            "messages": messages,
            "temperature": 0.0,
        }
        if use_tools:
            kwargs["tools"] = active_tools
            kwargs["tool_choice"] = "auto"

        resp = await client.chat.completions.create(**kwargs)
        if resp.usage:
            total_prompt += int(resp.usage.prompt_tokens or 0)
            total_completion += int(resp.usage.completion_tokens or 0)

        msg = resp.choices[0].message
        tool_calls = msg.tool_calls or []
        if not tool_calls:
            final_answer = (msg.content or "").strip()
            break

        messages.append(
            {
                "role": "assistant",
                "content": msg.content,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in tool_calls
                ],
            }
        )

        for tc in tool_calls:
            fn_name = tc.function.name
            raw_args = tc.function.arguments or "{}"
            called_tools.append(fn_name)

            if case["expected_tool"] == "web_search":
                # 路由测试题验证到已选择 web_search 即可结束
                continue

            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError:
                args = {}

            if fn_name == "list_documents":
                docs = db.list_documents(user_id=user_id, db_path=db_path)
                result_text = "知识库中的文档列表：\n" + "\n".join(
                    f"- {d['filename']}（共 {d['chunk_count']} 个片段）" for d in docs
                )
            elif fn_name == "search_documents":
                query = str(args.get("query", "")).strip()
                top_k = max(1, min(6, int(args.get("top_k", 4)))) if isinstance(args.get("top_k", 4), int) else 4
                hits = await rag.hybrid_search(
                    user_id=user_id,
                    query=query,
                    top_k=top_k,
                    db_path=db_path,
                )
                if not hits:
                    result_text = f"在知识库中未检索到与“{query}”高度相关的片段。"
                else:
                    blocks = [
                        f"[{i}] {h['filename']} #片段{h['chunk_index']}\n{h['content']}"
                        for i, h in enumerate(hits, start=1)
                    ]
                    result_text = "\n\n---\n\n".join(blocks)
                    retrieved_context_parts.append(result_text)
            else:
                result_text = f"测试环境跳过外部工具 {fn_name} 的实际网络请求。"

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result_text,
                }
            )

    actual_route = _classify_tools(called_tools)
    route_correct = actual_route == case["expected_tool"]

    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "expected_tool": case["expected_tool"],
        "actual_tool": actual_route,
        "called_tools": called_tools,
        "route_correct": route_correct,
        "answer": final_answer,
        "retrieved_context": "\n\n".join(retrieved_context_parts)[:3000],
        "tokens": total_prompt + total_completion,
    }


JUDGE_SYSTEM_PROMPT = (
    "你是一名极其严格的 AI 评测阅卷裁判。请根据给定的【问题】、【标准参考答案】、【检索到的原文】与【模型实际回答】，"
    "输出严格 JSON（不得包含任何多余文字），格式如下：\n"
    '{"correct": 0或1, "faithful": 0或1, "reason": "不超过35字的简明中文评语"}\n'
    "评分标准：\n"
    "1. correct=1：模型回答准确涵盖了参考答案的核心事实/数字；若是防幻觉陷阱题（参考答案说明未提及或不开放），模型诚实说明查无内容或明确否认即可得 1，凡编造不存在的信息一律得 0。\n"
    "2. faithful=1：模型回答完全忠实于检索到的原文（或诚实表示未查到），没有任何捏造的数字、名称或政策；凡出现原文未支撑的编造细节得 0。"
)


async def judge_answer(
    client: AsyncOpenAI,
    model: str,
    case: dict,
    e2e_result: dict,
) -> dict:
    """使用温度 0 的 DeepSeek 作为 LLM-as-a-Judge 裁判。"""
    prompt = (
        f"【题型】{case['category']}\n"
        f"【问题】{case['question']}\n"
        f"【标准参考答案】{case['reference_answer']}\n"
        f"【检索到的原文】{e2e_result['retrieved_context'] or '（未检索到相关原文）'}\n"
        f"【模型实际回答】{e2e_result['answer'] or '（空回答）'}"
    )
    resp = await client.chat.completions.create(
        model=model,
        temperature=0.0,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    )
    raw = (resp.choices[0].message.content or "{}").strip()
    try:
        parsed = json.loads(raw)
        return {
            "correct": 1 if int(parsed.get("correct", 0)) == 1 else 0,
            "faithful": 1 if int(parsed.get("faithful", 0)) == 1 else 0,
            "reason": str(parsed.get("reason", "")).strip(),
        }
    except Exception:
        return {"correct": 0, "faithful": 0, "reason": f"裁判 JSON 解析失败：{raw[:60]}"}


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


# ==================== 主入口 ====================


async def main_async() -> int:
    start_ts = time.perf_counter()

    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip()
    llm_model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()
    if not api_key or "请替换" in api_key:
        raise RuntimeError("请先在 backend/.env 中配置有效的 DEEPSEEK_API_KEY")
    if not rag.is_embedding_configured():
        raise RuntimeError("请先在 backend/.env 中配置有效的 EMBEDDING_API_KEY")

    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    handbook_bytes = HANDBOOK_PATH.read_bytes()

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_db = Path(tmpdir) / "eval.db"
        db.init_db(db_path=tmp_db)
        eval_user = db.create_user("eval_runner", "not-used-hash", db_path=tmp_db)
        user_id = eval_user["id"]

        print(f"[1/3] 正在切块并向量化测试文档：{HANDBOOK_PATH.name} ...")
        doc = await rag.ingest_document(
            user_id=user_id,
            filename=HANDBOOK_PATH.name,
            raw_bytes=handbook_bytes,
            db_path=tmp_db,
        )
        all_chunks = db.get_all_chunks(user_id=user_id, db_path=tmp_db)
        print(f"      已入库 {doc['chunk_count']} 个切片（向量模型：{doc['embedding_model']}）")

        print("[2/3] 正在执行 3 策略 RAG 检索消融实验（纯关键词 / 纯向量 / 混合 RRF）...")
        retrieval_report = await run_retrieval_ablation(cases, all_chunks)
        for strat, buckets in retrieval_report["metrics"].items():
            ov = buckets["all"]
            print(
                f"      - {strat:12s}: Hit@4={pct(ov['hit_at_4'])}, "
                f"Top-1={pct(ov['top1_hit'])}, MRR@4={ov['mrr']:.3f}"
            )

        print(f"[3/3] 正在并发执行 {len(cases)} 题端到端工具路由与 LLM-as-a-Judge 阅卷...")
        sem = asyncio.Semaphore(CONCURRENCY)

        async def _eval_one(case: dict) -> dict:
            async with sem:
                e2e = await execute_e2e_case(client, llm_model, user_id, tmp_db, case)
                if case["category"] in ("exact", "semantic", "hallucination"):
                    e2e["judge"] = await judge_answer(client, llm_model, case, e2e)
                return e2e

        e2e_results = await asyncio.gather(*(_eval_one(c) for c in cases))

    elapsed = time.perf_counter() - start_ts

    # 落盘 JSON 原始结果与 Markdown 实验报告
    RESULTS_JSON_PATH.write_text(
        json.dumps(
            {
                "llm_model": llm_model,
                "elapsed_sec": round(elapsed, 2),
                "retrieval": retrieval_report,
                "e2e": e2e_results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    report_md = generate_markdown_report(retrieval_report, e2e_results, llm_model, elapsed)
    REPORT_PATH.write_text(report_md, encoding="utf-8")

    print(f"\n[DONE] 评测完成（总耗时 {elapsed:.1f}s）！")
    print(f"       实验报告已生成：{REPORT_PATH}")
    print(f"       原始明细已保存：{RESULTS_JSON_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async()))
