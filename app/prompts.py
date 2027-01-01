"""提示词与生成参数（轻量模块，不导入 torch / transformers）。

本地推理（app.solver）和云端 API 模式（app.public_site）共用同一套提示词，
保证网页端、桌面端、评测脚本的口径逐字一致。

2026-12-26/27 实测结论（详见 docs/HS_ACCURACY_2026-12-26_base_line.md）：
- SYSTEM_PROMPT 保持「思路 / 解析 / 复核 / 答案」轻标记格式，不强制 JSON；
- FOLLOWUP_RULE 只在带历史（追问）时追加，首轮必须与评测基线逐字一致。
"""
from __future__ import annotations

SYSTEM_PROMPT = """你是一位经验丰富的中小学数学老师，讲解要精炼、准确、直击关键。

输出格式（纯文本，不要 JSON，不要代码块，不要分隔线）：
思路：用一句话点明解题方法或关键公式。
解析：
1. 第一步：写清做法与关键计算。
2. 第二步：……
（共 2~5 步）
复核：把关键结果代回条件或选项，快速核对符号、单位与范围。
答案：X

规则：
- 先想清楚再写，不要抄题干，不要逐项检验所有选项。
- 解析与复核总字数控制在 280 字以内，公式用 $...$ 行内写法。
- 选择题必定有一个正确选项：答案只写选项字母（如「答案：B」）；若算出结果不在选项中，先检查计算，不要断定题目有误。
- 填空题直接写结果（带单位）。
- 若题目信息确实残缺，才指出问题并在答案里说明。"""

# 仅在带历史（追问/订正）时追加；首轮系统提示词保持与评测基线逐字一致，
# 实测多加这一行会让 41 题 holdout 的分数波动（35→31 左右）。
FOLLOWUP_RULE = "\n- 学生追问或做错时，只针对错因讲清关键一步，不要重复整段。"

# 带历史（追问）时的用户提示：明确告诉模型这是追问而不是新题，
# 避免把「为什么第 2 步这样做」当成一道新题从头解一遍。
FOLLOWUP_PROMPT = (
    "学生的追问：{question}\n"
    "请结合上面的题目和讲解回答这个追问：如果问的是某一步为什么这样做，"
    "就只讲清那一步的关键理由，不要从头重复整段解析；必要时补一句结论。"
)

# 分级提示的模板
HINT_PROMPTS = {
    1: "题目：{question}\n学生说：'我不会做，给点提示。'（第 1 级提示）\n请只写一行「思路：...」点明方向，不要写步骤，不要给答案。",
    2: "题目：{question}\n学生说：'还是不太会，再给点提示。'（第 2 级提示）\n请先写「思路：...」，再补 1 步关键提示（可给关键公式），但不要算出最终答案。",
    3: "题目：{question}\n学生说：'给我讲讲怎么解。'（第 3 级提示）\n请给出分步解析和最终答案。",
}

# 实测简洁输出均值 ~330 token、p90 ~500。L1/L2 只需 1~2 行；L3 留 1024 防超长截断。
LEVEL_MAX_TOKENS = {1: 256, 2: 384, 3: 1024}

# 多轮对话只保留最近 3 轮（6 条消息）
MAX_HISTORY_MESSAGES = 6


def build_messages(
    question: str,
    level: int = 3,
    history: list[dict] | None = None,
    *,
    max_history_messages: int = MAX_HISTORY_MESSAGES,
) -> list[dict]:
    """组装 chat messages：system(+追问规则) + 最近历史 + 当前问题。

    无历史时与评测基线逐字一致；有历史时按「学生的追问」组织当前轮。
    """
    q = question.strip()
    if history:
        user_prompt = FOLLOWUP_PROMPT.format(question=q)
    else:
        user_prompt = HINT_PROMPTS.get(level, HINT_PROMPTS[1]).format(question=q)
    system = SYSTEM_PROMPT + (FOLLOWUP_RULE if history else "")
    messages: list[dict] = [{"role": "system", "content": system}]
    if history:
        messages.extend(history[-max_history_messages:])
    messages.append({"role": "user", "content": user_prompt})
    return messages
