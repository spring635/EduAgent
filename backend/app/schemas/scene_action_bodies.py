"""Stage 10 Action payload 判别联合（`action.v1` 各 action_type 的参数结构）。

设计依据：docs/designs/stage10-scene-action-web-player-schema-v1.md §3.2/§3.3。
每种 action_type 定义独立 payload 模型：`action_type` 判别字段 + 必需字段与长度明确；
未知字段一律拒绝（extra="forbid"）。`TypedSceneAction.payload` 使用本模块的判别联合
（Annotated[ActionPayloadUnion, Field(discriminator="action_type")]），可生成 OpenAPI union components。

安全边界：所有 payload 仅承载文本/结构数据，不含可执行脚本；whiteboard 只允许预设图元；
branch 目标必须是同课程 scene_id/block_id（跨课程跳转在服务层校验）。
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# 受限字符串
Text1_2000 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
]
Text1_500 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
]
Text1_200 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
]
Text1_120 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
]
OptionalText1_2000 = Annotated[
    str | None,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
]
OptionalText1_200 = Annotated[
    str | None,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
]

# 稳定 ID（复用 block/scene 命名规则）
StableId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    ),
]


class _PayloadBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SpeechPayload(_PayloadBase):
    """speech：讲解文本（可空）；知识性内容必须来自绑定 Block。"""

    action_type: Literal["speech"] = "speech"
    text: OptionalText1_2000 = None


class HighlightPayload(_PayloadBase):
    """highlight：高亮 Block body 内元素（steps[i]、concept 等）。"""

    action_type: Literal["highlight"] = "highlight"
    highlight_key: Text1_200 = Field(
        ...,
        description="body 内元素标识，如 steps.0.text / key_terms.0",
    )


class StepPayload(_PayloadBase):
    """step：分步推进（绑定 steps 类 Block）。"""

    action_type: Literal["step"] = "step"
    step_no: int = Field(ge=1)
    total_steps: int = Field(ge=1)


class AskPayload(_PayloadBase):
    """ask：提问（可带选项）；问题文本必须来自绑定 Block。"""

    action_type: Literal["ask"] = "ask"
    question: Text1_500
    options: list[Text1_200] = Field(default_factory=list, max_length=8)


class CheckPayload(_PayloadBase):
    """check：检查入口（如某概念是否掌握），展示检查结果。"""

    action_type: Literal["check"] = "check"
    check_target: Text1_200 = Field(
        ...,
        description="检查目标标识（如 block 内概念 key），不新增事实",
    )


class BranchOption(BaseModel):
    """branch 选项：目标必须是同课程 scene_id 或 block_id（服务层校验）。"""

    model_config = ConfigDict(extra="forbid")

    label: Text1_200
    target_kind: Literal["scene", "block"]
    target_id: StableId


class BranchPayload(_PayloadBase):
    """branch：用户显式选择的分支。"""

    action_type: Literal["branch"] = "branch"
    branches: list[BranchOption] = Field(..., min_length=2, max_length=6)


class WhiteboardShape(BaseModel):
    """whiteboard 预设图元：仅允许有限几何/文本，禁止任意脚本。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["rect", "circle", "text", "arrow"]
    label: OptionalText1_200 = None
    # 位置与尺寸（0..100 百分比坐标，防止任意大小）
    x: float = Field(ge=0, le=100)
    y: float = Field(ge=0, le=100)
    width: float | None = Field(default=None, ge=0, le=100)
    height: float | None = Field(default=None, ge=0, le=100)


class WhiteboardPayload(_PayloadBase):
    """whiteboard：预设图元列表（≤8），不执行任意脚本。"""

    action_type: Literal["whiteboard"] = "whiteboard"
    shapes: list[WhiteboardShape] = Field(..., min_length=1, max_length=8)


class WidgetPayload(_PayloadBase):
    """widget：互动模板参数（首期 3 个 RAG 模板，见设计文档 §5）。"""

    action_type: Literal["widget"] = "widget"
    widget_type: Literal["concept_demo", "retrieval_flow_sort", "citation_check"]
    # 模板参数（结构化，模板执行器校验；服务层限制长度）
    widget_payload: dict[str, object] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 判别联合（OpenAPI oneOf components；未知 action_type 在联合之外 → 拒绝）
# ---------------------------------------------------------------------------

ActionPayloadUnion = Annotated[
    Union[
        SpeechPayload,
        HighlightPayload,
        StepPayload,
        AskPayload,
        CheckPayload,
        BranchPayload,
        WhiteboardPayload,
        WidgetPayload,
    ],
    Field(discriminator="action_type"),
]
