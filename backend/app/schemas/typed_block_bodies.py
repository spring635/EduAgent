"""Stage 9 Typed Block 结构化 body Schema（per-block_type，extra=forbid）。

冻结依据：docs/designs/stage9-typed-block-content-contract-schema-v1.md（FROZEN v1 最终稿）。
每种 block_type 定义独立 body 模型：`block_type` 判别字段 + 必需字段、长度、数组数量与类型明确；
未知字段一律拒绝（extra="forbid"）。`TypedContentBlock.body` 使用本模块的判别联合
（Annotated[BodyUnion, Field(discriminator="block_type")]），可生成 OpenAPI union components。
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

# 受限字符串（长度约束统一在此声明）
Text1_2000 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
]
Text1_1000 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
]
Text1_500 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
]
Text1_120 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
]
Text1_60 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=60),
]
OptionalText1_1000 = Annotated[
    str | None,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
]


class _BodyBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParagraphBody(_BodyBase):
    """paragraph：单段正文。"""

    block_type: Literal["paragraph"] = "paragraph"
    text: Text1_2000


class ConceptBody(_BodyBase):
    """concept：概念正文 + 可选关键术语。"""

    block_type: Literal["concept"] = "concept"
    text: Text1_2000
    key_terms: list[Text1_60] = Field(default_factory=list, max_length=8)


class ExampleBody(_BodyBase):
    """example：示例正文 + 可选标题。"""

    block_type: Literal["example"] = "example"
    text: Text1_2000
    title: Text1_120 | None = None


class StepsBody(_BodyBase):
    """steps：有序步骤列表（1..20 项，每项 1..500）。"""

    block_type: Literal["steps"] = "steps"
    steps: list[Text1_500] = Field(min_length=1, max_length=20)


class CodeBody(_BodyBase):
    """code：代码块（语言 + 代码 + 可选解释）。"""

    block_type: Literal["code"] = "code"
    language: Text1_60
    code: Annotated[
        str,
        StringConstraints(min_length=1, max_length=8000),
    ]
    explanation: Text1_1000 | None = None


class SummaryBody(_BodyBase):
    """summary：总结。"""

    block_type: Literal["summary"] = "summary"
    text: Text1_2000


class QuizBody(_BodyBase):
    """quiz：测评题（选项 2..8，answer_index 指向选项下标且必须落在 options 范围内）。

    保留题目、选项、答案下标与解析语义；legacy 投影亦使用本结构（标 legacy 不可发布）。
    answer_index 允许 None：正式 quiz 块必须有确定答案；legacy 投影无法证明答案时
    置 None 仅作展示语义（禁止伪装答案）。
    """

    block_type: Literal["quiz"] = "quiz"
    question: Text1_1000
    options: list[Text1_500] = Field(min_length=2, max_length=8)
    answer_index: int | None = Field(default=None, ge=0, le=7)
    explanation: Text1_1000 | None = None

    @model_validator(mode="after")
    def validate_answer_index(self) -> "QuizBody":
        if self.answer_index is not None and self.answer_index >= len(self.options):
            raise ValueError(
                f"answer_index={self.answer_index} out of range for {len(self.options)} options"
            )
        return self


class DiagramBody(_BodyBase):
    """diagram：图表（可选表现；不承载新事实）。"""

    block_type: Literal["diagram"] = "diagram"
    description: OptionalText1_1000 = None
    caption: Text1_120 | None = None


class ConceptMapBody(_BodyBase):
    """concept_map：概念图（可选表现；节点/边均为展示标签）。"""

    block_type: Literal["concept_map"] = "concept_map"
    description: OptionalText1_1000 = None
    nodes: list[Text1_120] = Field(default_factory=list, max_length=30)
    edges: list[Text1_500] = Field(default_factory=list, max_length=50)


class KnowledgeGapBody(_BodyBase):
    """knowledge_gap：知识不足限制说明/缺口块（不得发布为正式内容）。"""

    block_type: Literal["knowledge_gap"] = "knowledge_gap"
    note: Text1_1000
    missing_goals: list[Text1_120] = Field(default_factory=list, max_length=10)


# block_type -> body 模型映射（合同校验时按类型验证）
BLOCK_BODY_MODELS: dict[str, type[BaseModel]] = {
    "paragraph": ParagraphBody,
    "concept": ConceptBody,
    "example": ExampleBody,
    "steps": StepsBody,
    "code": CodeBody,
    "summary": SummaryBody,
    "quiz": QuizBody,
    "diagram": DiagramBody,
    "concept_map": ConceptMapBody,
    "knowledge_gap": KnowledgeGapBody,
}

# 判别联合：block_type 作 discriminator，可生成 OpenAPI oneOf components
BodyUnion = Annotated[
    Union[
        ParagraphBody,
        ConceptBody,
        ExampleBody,
        StepsBody,
        CodeBody,
        SummaryBody,
        QuizBody,
        DiagramBody,
        ConceptMapBody,
        KnowledgeGapBody,
    ],
    Field(discriminator="block_type"),
]
