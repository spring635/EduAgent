from __future__ import annotations

from typing import Any


SEED_FAMILY = "eduagent-rag-profiles"
SEED_VERSION = "phase4-rag-v3"
KNOWLEDGE_SOURCE = "rag_knowledge_base_demo.md"


RAG_DEMO_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "seed_key": "beginner",
        "profile_name": "零基础学生",
        "domain": "RAG knowledge-base Q&A",
        "learning_goal": "理解检索增强生成，并独立运行最小知识库问答 Demo",
        "background": "仅具备基础计算机操作经验，没有编程或大模型应用经验",
        "weak_points": ["Python 基础", "检索与生成的边界", "引用来源理解"],
        "learning_preference": {
            "style": "visual_step_by_step",
            "pace": "slow_with_checkpoints",
            "content_types": ["diagram", "guided_practice", "short_quiz"],
        },
        "recommended_difficulty": "beginner",
        "personalized_outline": [
            "用问答例子理解 RAG",
            "按步骤完成文档检索",
            "组装上下文并生成带来源回答",
            "处理空检索并完成最小验收",
        ],
        "resource_difficulty": "术语少、每步有截图式说明和检查点",
        "practice_task": {
            "title": "运行最小 RAG 问答",
            "deliverable": "输入一个问题，返回回答、引用和空检索提示",
        },
        "assessment_method": "概念短测 + 跟随步骤完成可运行 Demo",
        "learning_path_advice": "先建立检索与生成的概念边界，再逐步运行最小闭环",
        "reference_selectors": [
            {
                "source_path": KNOWLEDGE_SOURCE,
                "heading_path": ["RAG 知识库问答 Demo 基础", "RAG 基础边界"],
                "occurrence_index": 1,
            },
            {
                "source_path": KNOWLEDGE_SOURCE,
                "heading_path": ["RAG 知识库问答 Demo 基础", "FastAPI 问答接口验收"],
                "occurrence_index": 1,
            },
        ],
    },
    {
        "seed_key": "backend_developer",
        "profile_name": "Python/后端开发者",
        "domain": "RAG knowledge-base Q&A",
        "learning_goal": "实现可测试、可观测并能处理失败的 RAG 问答 API",
        "background": "熟悉 Python、FastAPI、HTTP API 和关系数据库",
        "weak_points": ["检索质量评估", "上下文预算", "引用可追溯性"],
        "learning_preference": {
            "style": "code_first",
            "pace": "compact_iterations",
            "content_types": ["architecture", "code_lab", "failure_tests"],
        },
        "recommended_difficulty": "intermediate",
        "personalized_outline": [
            "定义检索与生成接口契约",
            "实现 Markdown 切分与 Top-K 检索",
            "控制上下文并输出结构化引用",
            "测试超时、空检索和错误恢复",
        ],
        "resource_difficulty": "省略 Python 入门，侧重接口契约、调试与测试",
        "practice_task": {
            "title": "实现带引用的 FastAPI RAG 端点",
            "deliverable": "通过成功、空检索和超时三类 API 测试",
        },
        "assessment_method": "代码审查 + API 契约测试 + 故障注入",
        "learning_path_advice": "从接口契约进入实现，随后用检索指标和失败测试收敛质量",
        "reference_selectors": [
            {
                "source_path": KNOWLEDGE_SOURCE,
                "heading_path": ["RAG 知识库问答 Demo 基础", "Markdown 文档切分"],
                "occurrence_index": 1,
            },
            {
                "source_path": KNOWLEDGE_SOURCE,
                "heading_path": ["RAG 知识库问答 Demo 基础", "FastAPI 问答接口验收"],
                "occurrence_index": 1,
            },
        ],
    },
    {
        "seed_key": "knowledge_operator",
        "profile_name": "企业知识运营人员",
        "domain": "RAG knowledge-base Q&A",
        "learning_goal": "建立可维护、可验收的企业知识库问答内容运营流程",
        "background": "熟悉企业文档、内容治理和业务问答，但不承担后端开发",
        "weak_points": ["切分粒度判断", "知识缺口管理", "回答忠实度验收"],
        "learning_preference": {
            "style": "scenario_and_checklist",
            "pace": "workflow_oriented",
            "content_types": ["case_study", "governance_template", "rubric"],
        },
        "recommended_difficulty": "business_applied",
        "personalized_outline": [
            "界定业务问题与可信知识范围",
            "按标题治理文档和知识标签",
            "制定引用、空检索和知识缺口规则",
            "用业务问题集验收并安排更新节奏",
        ],
        "resource_difficulty": "弱化代码细节，强化内容治理、验收量表和运营流程",
        "practice_task": {
            "title": "设计企业 FAQ 的 RAG 验收清单",
            "deliverable": "提交问题集、引用检查、知识缺口和更新责任人清单",
        },
        "assessment_method": "业务问题集抽检 + 引用忠实度量表 + 知识缺口复盘",
        "learning_path_advice": "先定义可信范围和责任边界，再治理文档并持续抽检回答",
        "reference_selectors": [
            {
                "source_path": KNOWLEDGE_SOURCE,
                "heading_path": ["RAG 知识库问答 Demo 基础", "Prompt 组装与引用"],
                "occurrence_index": 1,
            },
            {
                "source_path": KNOWLEDGE_SOURCE,
                "heading_path": ["RAG 知识库问答 Demo 基础", "Embedding 与向量检索"],
                "occurrence_index": 1,
            },
        ],
    },
)
