from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.schemas.courseware import (
    CoursewareDeck,
    CoursewareGenerationSource,
    CoursewareLayoutHint,
    CoursewareSlide,
    DifficultyMarker,
)
from app.schemas.courseware_evidence import (
    COURSEWARE_PROJECTION_CONTRACT_VERSION,
    CoursewareProjectionTrace,
    CoursewareSlideProjection,
)
from app.schemas.personalized_rag import (
    KnowledgeTag,
    LearnerSegment,
    RagHandoutChapter,
    RagPracticeGuide,
    RagResourcePackage,
    ResourceSource,
)
from app.services.canonical_hash_service import canonical_sha256


class CoursewareSourceInsufficientError(ValueError):
    """Raised when a required Phase 4 teaching source is unavailable."""


@dataclass(frozen=True)
class PersonaTeachingStrategy:
    profile_label: str
    promise: str
    scenario: str
    scenario_example: str
    specialist_title: str
    specialist_points: tuple[str, ...]
    closing_action: str
    default_difficulty: DifficultyMarker
    advanced_pages: frozenset[int]


@dataclass(frozen=True)
class CoursewareProjection:
    """Deck V1 plus its ephemeral, integrity-bound artifact-selection trace."""

    deck: CoursewareDeck
    trace: CoursewareProjectionTrace


@dataclass(frozen=True)
class _ProjectedSlide:
    slide: CoursewareSlide
    artifact_selectors: tuple[str, ...] = ()


PERSONA_STRATEGIES: dict[LearnerSegment, PersonaTeachingStrategy] = {
    "beginner": PersonaTeachingStrategy(
        profile_label="零基础学生",
        promise="看懂 RAG 六步流程，并跑通一次可以人工核对的最小 Demo",
        scenario="校园 FAQ 助手面对“图书馆几点关门”时，不能只凭语言模型记忆作答。",
        scenario_example="校园 FAQ：先查资料，再把候选原文交给模型，最后对照原文复核答案。",
        specialist_title="专项：五分钟讲清最小 RAG Demo",
        specialist_points=(
            "说清资料从哪里来",
            "展示候选文本如何进入提示词",
            "解释答案如何生成",
            "完成四问验收记录",
        ),
        closing_action="先完成便签式流程图，再运行最小 Demo，并保存三方核对记录。",
        default_difficulty="foundational",
        advanced_pages=frozenset(),
    ),
    "backend_developer": PersonaTeachingStrategy(
        profile_label="Python/后端开发者",
        promise="交付可调试、可测试、可部署的 FastAPI RAG /ask 服务",
        scenario="一个 /ask 请求必须经过 Loader、Retriever、Prompt Builder 和响应 Schema。",
        scenario_example="为超时、空检索和 Provider 失败定义稳定错误映射与日志字段。",
        specialist_title="专项：/ask 接口、可观测与部署边界",
        specialist_points=(
            "固定 /ask 请求响应契约",
            "记录检索与生成阶段日志",
            "注入失败并验证错误映射",
            "准备健康检查与回滚说明",
        ),
        closing_action="先冻结接口契约，再补失败注入、回归用例和部署运行手册。",
        default_difficulty="intermediate",
        advanced_pages=frozenset({7, 8, 9, 11, 13}),
    ),
    "knowledge_operator": PersonaTeachingStrategy(
        profile_label="企业知识运营人员",
        promise="建立可治理、可验收、能闭环的问题与知识运营流程",
        scenario="企业报销制度可能存在版本、有效期、权限和适用范围冲突。",
        scenario_example="先完成文档准入和权限台账，再用业务问题集抽检候选内容与回答。",
        specialist_title="专项：准入、权限与运营闭环",
        specialist_points=(
            "记录文档责任人与有效期",
            "划定可检索权限",
            "登记知识缺口和责任人",
            "按问题集复验并复盘",
        ),
        closing_action="先冻结业务范围和权限，再完成问题集验收与月度复盘纪要。",
        default_difficulty="intermediate",
        advanced_pages=frozenset({11, 13}),
    ),
}

_SOURCE_MAP: dict[ResourceSource, tuple[CoursewareGenerationSource, bool]] = {
    "real_llm": ("derived_from_course", False),
    "rule_fallback": ("rule_transform", False),
    "seed": ("seed", False),
    "mock": ("fallback", True),
}
_DIMENSION_LABELS = {
    "concept_understanding": "概念理解",
    "implementation_configuration": "配置实施",
    "troubleshooting": "排障定位",
    "effect_evaluation": "效果评估",
}


def build_courseware_deck(
    package: RagResourcePackage,
    course_difficulty: str | None,
) -> CoursewareDeck:
    return build_courseware_projection(
        package,
        course_difficulty=course_difficulty,
    ).deck


def build_courseware_projection(
    package: RagResourcePackage,
    course_difficulty: str | None,
) -> CoursewareProjection:
    """Build Deck V1 and record exact Phase4 selections in the same pass."""

    package = RagResourcePackage.model_validate(package.model_dump(mode="json"))
    segment = package.handout.learner_segment
    strategy = PERSONA_STRATEGIES[segment]
    upstream_source = _aggregate_resource_source(package)
    generation_source, fallback_used = _generation_source(upstream_source)
    practice = package.practice_guides[0]

    projected_slides = [
        _projected(_cover_slide(package, strategy, course_difficulty)),
        _projected(
            _objectives_slide(package, strategy, practice, course_difficulty),
            "practice_guide:01",
        ),
        _projected(
            _scenario_slide(package, strategy, course_difficulty),
            _learning_path_node_selector(package.learning_path.nodes[0].node_id),
        ),
        _projected(
            _process_slide(package, strategy, course_difficulty),
            *(
                _handout_chapter_selector(chapter.chapter_id)
                for chapter in package.handout.chapters[:4]
            ),
        ),
        _project_concept_slide(
            package,
            strategy,
            course_difficulty,
            5,
            "文档加载：把资料变成可检查输入",
            "说明 Loader 只负责接入、清洗和记录边界，不负责生成答案。",
            "document_loading",
        ),
        _project_concept_slide(
            package,
            strategy,
            course_difficulty,
            6,
            "文档分块：控制上下文颗粒度",
            "把长资料拆成可检索、可复核的小段，避免整篇讲义进入提示词。",
            "text_chunking",
        ),
        _project_concept_slide(
            package,
            strategy,
            course_difficulty,
            7,
            "嵌入表示：让文本可以被相似度检索",
            "把问题和资料片段映射到可比较的向量空间，服务后续召回。",
            "vector_embedding",
        ),
        _project_concept_slide(
            package,
            strategy,
            course_difficulty,
            8,
            "检索：先找候选，再组织回答",
            "用问题召回候选内容，并记录空结果、低相关和权限边界。",
            "retrieval",
        ),
        _project_generation_slide(package, strategy, course_difficulty),
        _projected(
            _reliability_slide(package, strategy, course_difficulty),
            *(
                _assessment_item_selector(item.item_id)
                for item in package.assessment.items
            ),
        ),
        _projected(
            _specialist_slide(package, strategy, course_difficulty),
            *(
                _learning_path_node_selector(node.node_id)
                for node in package.learning_path.nodes[:3]
            ),
        ),
        _projected(
            _practice_slide(package, strategy, practice, course_difficulty),
            "practice_guide:01",
        ),
        _projected(
            _troubleshooting_slide(
                package,
                strategy,
                practice,
                course_difficulty,
            ),
            "practice_guide:01",
        ),
        _projected(
            _summary_slide(package, strategy, course_difficulty),
            "learning_path:root",
            *(
                _assessment_item_selector(item.item_id)
                for item in package.assessment.items
            ),
            *(
                _learning_path_node_selector(node.node_id)
                for node in package.learning_path.nodes[-2:]
            ),
        ),
    ]
    slides = [item.slide for item in projected_slides]
    deck = CoursewareDeck(
        learner_profile_id=segment,
        title=_short_text(f"{strategy.profile_label} RAG 课堂课件", 200),
        generation_source=generation_source,
        upstream_resource_source=upstream_source,
        fallback_used=fallback_used,
        evidence_chain_status="not_enabled",
        slides=slides,
    )
    validated_deck = CoursewareDeck.model_validate(deck.model_dump(mode="json"))
    trace_payload = {
        "contract_version": COURSEWARE_PROJECTION_CONTRACT_VERSION,
        "phase4_package_sha256": canonical_sha256(package),
        "deck_sha256": canonical_sha256(validated_deck),
        "slides": [
            CoursewareSlideProjection(
                slide_id=item.slide.slide_id,
                artifact_selectors=item.artifact_selectors,
            ).model_dump(mode="json")
            for item in projected_slides
        ],
    }
    trace = CoursewareProjectionTrace.model_validate(
        {
            **trace_payload,
            "projection_sha256": canonical_sha256(trace_payload),
        }
    )
    return CoursewareProjection(deck=validated_deck, trace=trace)


def _projected(
    slide: CoursewareSlide,
    *artifact_selectors: str,
) -> _ProjectedSlide:
    return _ProjectedSlide(
        slide=slide,
        artifact_selectors=tuple(dict.fromkeys(artifact_selectors)),
    )


def _generation_source(source: ResourceSource) -> tuple[CoursewareGenerationSource, bool]:
    return _SOURCE_MAP[source]


def _aggregate_resource_source(package: RagResourcePackage) -> ResourceSource:
    sources = (
        package.sources.handout,
        package.sources.practice,
        package.sources.assessment,
        package.sources.learning_path,
    )
    for source in ("mock", "rule_fallback", "seed", "real_llm"):
        if source in sources:
            return source
    raise ValueError("unsupported courseware resource source")


def _cover_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
) -> CoursewareSlide:
    return _slide(
        strategy,
        course_difficulty,
        slide_no=1,
        slide_id="courseware-slide-01",
        title=f"{strategy.profile_label}的 RAG 课堂课件",
        subtitle=_short_text(package.handout.title, 180),
        teaching_objective="建立课堂预期，确认本课件由结构化 RAG 课程资源确定性转换而来。",
        key_points=[
            _short_text(strategy.promise, 180),
            "本课件用于课堂讲授，不直接展示长篇讲义正文",
            "引用字段保留为空，知识证据链将在后续阶段启用",
        ],
        example=_short_text(package.handout.summary, 220),
        speaker_notes="开场时说明学习画像、课堂目标和来源状态，提醒学生本阶段先学结构，不展示伪造引用。",
        layout_hint="cover",
        knowledge_tags=["rag_overview"],
        chapter_order=0,
        chapter_id="courseware-cover",
    )


def _objectives_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    practice: RagPracticeGuide,
    course_difficulty: str | None,
) -> CoursewareSlide:
    objectives = _points(
        [
            *package.handout.learning_objectives[:3],
            f"实践验收：{practice.objective}",
        ],
        fallback="说清 RAG 的输入、检索、生成和验收方式",
    )
    return _slide(
        strategy,
        course_difficulty,
        slide_no=2,
        slide_id="courseware-slide-02",
        title="课程目标与课堂验收",
        subtitle=f"面向{strategy.profile_label}的学习结果",
        teaching_objective="把学习目标改写成可检查的课堂产出，避免只罗列章节目录。",
        key_points=objectives,
        example=_short_text("课堂结束前用实践交付物、测评维度和下一步路径共同验收。", 220),
        speaker_notes="逐条把目标落到可观察动作上，强调学生需要产出流程图、配置记录或验收表，而不是背概念。",
        layout_hint="objectives",
        knowledge_tags=_tags(package.handout.learning_objectives and ["rag_overview"], practice.knowledge_tags),
        chapter_order=0,
        chapter_id="courseware-objectives",
    )


def _scenario_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
) -> CoursewareSlide:
    first_node = package.learning_path.nodes[0]
    return _slide(
        strategy,
        course_difficulty,
        slide_no=3,
        slide_id="courseware-slide-03",
        title=f"场景引入：{strategy.profile_label}为什么需要 RAG",
        subtitle=_short_text(first_node.title, 180),
        teaching_objective="用贴近画像的情境说明 RAG 的价值：先检索可用资料，再生成可核对回答。",
        key_points=[
            _short_text(strategy.scenario, 180),
            _short_text(f"课堂切入任务：{first_node.goal}", 180),
            "检查点：答案能否回到资料和流程中复核",
        ],
        example=_short_text(strategy.scenario_example, 220),
        speaker_notes="先让学生判断纯模型回答哪里不可靠，再引出检索增强生成的课堂主线。",
        layout_hint="scenario",
        knowledge_tags=_tags(["rag_overview", "retrieval"], first_node.knowledge_tags),
        chapter_order=0,
        chapter_id="courseware-scenario",
    )


def _process_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
) -> CoursewareSlide:
    chapter_titles = [chapter.title for chapter in package.handout.chapters[:4]]
    return _slide(
        strategy,
        course_difficulty,
        slide_no=4,
        slide_id="courseware-slide-04",
        title="RAG 全流程：从资料到可信回答",
        subtitle="加载 -> 分块 -> 嵌入 -> 检索 -> 提示 -> 生成 -> 复核",
        teaching_objective="建立全局流程图，为后续每个技术环节提供位置感。",
        key_points=_points(
            [
                "资料进入后先形成可检索的结构化片段",
                "问题先召回候选内容，再进入提示词",
                "回答生成后要通过测评或人工复核闭环",
                f"本课程资源覆盖：{' / '.join(chapter_titles)}",
            ],
            fallback="建立 RAG 全流程位置感",
        ),
        example="把一次问答拆成三张卡：资料卡、候选卡、回答卡。",
        speaker_notes="不要在这一页展开所有细节，只让学生记住每一步的输入、输出和下一步。",
        layout_hint="process",
        knowledge_tags=[
            "rag_overview",
            "document_loading",
            "text_chunking",
            "vector_embedding",
            "retrieval",
            "prompt_assembly",
            "answer_generation",
        ],
        # 本页讲的就是 rag_overview（全流程总览），必须挂到它所属的讲义章节上。
        # 之前写死 chapter_order=0，导致 _slide() 不写入 chapter-order 标记，
        # 前端目录里第 1 章直接消失，本页还被并进"课程导览"桶。
        chapter_order=_chapter_order_for_tag(package, "rag_overview")[0],
        chapter_id="courseware-process",
    )


def _project_concept_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
    slide_no: int,
    title: str,
    objective_text: str,
    tag: KnowledgeTag,
) -> _ProjectedSlide:
    chapter = _chapter_for_tag(package, tag)
    return _projected(
        _concept_slide(
            package,
            strategy,
            course_difficulty,
            slide_no,
            title,
            objective_text,
            tag,
            selected_chapter=chapter,
        ),
        _handout_chapter_selector(chapter.chapter_id),
    )


def _concept_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
    slide_no: int,
    title: str,
    objective_text: str,
    tag: KnowledgeTag,
    *,
    selected_chapter: RagHandoutChapter | None = None,
) -> CoursewareSlide:
    chapter = selected_chapter or _chapter_for_tag(package, tag)
    chapter_order, chapter_id = _chapter_order_for_tag(package, tag)
    return _slide(
        strategy,
        course_difficulty,
        slide_no=slide_no,
        slide_id=f"courseware-slide-{slide_no:02d}",
        title=title,
        subtitle=_short_text(chapter.title, 180),
        teaching_objective=_short_text(objective_text, 240),
        key_points=_points(
            [
                *chapter.learning_objectives[:2],
                f"结构位置：{chapter.title}",
                _check_action_for_tag(tag),
            ],
            fallback=objective_text,
        ),
        example=_short_text(f"课堂例子：围绕“{chapter.title}”说清输入、输出和检查动作。", 220),
        speaker_notes="用资源包中的章节目标做讲授线索，但不朗读或复制讲义正文。",
        layout_hint="concept",
        knowledge_tags=_tags([tag], chapter.knowledge_tags),
        chapter_order=chapter_order,
        chapter_id=chapter_id,
    )


def _project_generation_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
) -> _ProjectedSlide:
    prompt_chapter = _chapter_for_tag(package, "prompt_assembly")
    answer_chapter = _chapter_for_tag(package, "answer_generation")
    return _projected(
        _generation_slide(
            package,
            strategy,
            course_difficulty,
            prompt_chapter=prompt_chapter,
            answer_chapter=answer_chapter,
        ),
        _handout_chapter_selector(prompt_chapter.chapter_id),
        _handout_chapter_selector(answer_chapter.chapter_id),
    )


def _generation_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
    *,
    prompt_chapter: RagHandoutChapter | None = None,
    answer_chapter: RagHandoutChapter | None = None,
) -> CoursewareSlide:
    prompt_chapter = prompt_chapter or _chapter_for_tag(package, "prompt_assembly")
    answer_chapter = answer_chapter or _chapter_for_tag(package, "answer_generation")
    chapter_order, chapter_id = _chapter_order_for_tag(package, "prompt_assembly")
    return _slide(
        strategy,
        course_difficulty,
        slide_no=9,
        slide_id="courseware-slide-09",
        title="提示词与答案生成：把候选内容变成可用回答",
        subtitle="Prompt Builder 与 Generator 的分工",
        teaching_objective="说明提示词组装和答案生成的边界，避免把生成结果误当成来源证据。",
        key_points=_points(
            [
                prompt_chapter.learning_objectives[0],
                answer_chapter.learning_objectives[0],
                "提示词应包含任务、候选内容、输出格式和限制条件",
                "生成后仍要进入可信性检查",
            ],
            fallback="说明提示词组装和答案生成的职责边界",
        ),
        example="把候选片段放入“依据以下资料回答”的模板，再约束输出格式。",
        speaker_notes="强调模型负责组织语言，不负责凭空补来源；来源证据要等检索链路提供。",
        layout_hint="concept",
        knowledge_tags=_tags(
            ["prompt_assembly", "answer_generation"],
            prompt_chapter.knowledge_tags,
            answer_chapter.knowledge_tags,
        ),
        chapter_order=chapter_order,
        chapter_id=chapter_id,
    )


def _reliability_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
) -> CoursewareSlide:
    dimensions = _assessment_dimension_labels(package)
    return _slide(
        strategy,
        course_difficulty,
        slide_no=10,
        slide_id="courseware-slide-10",
        title="引用与可信性：本阶段只展示状态，不伪造证据",
        subtitle="evidence_chain_status = not_enabled，citations = []",
        teaching_objective="建立引用区域的真实边界：保留字段契约，但不提前制造 chunk/source。",
        key_points=[
            "结构化课件保留 citations 字段，但当前必须为空",
            "可信性先通过测评维度和人工复核讲清楚",
            _short_text(f"本课程评估维度：{'、'.join(dimensions)}", 180),
        ],
        example="当前阶段重点学习如何验证来源，证据链将在后续阶段启用。",
        speaker_notes="这里要明确阶段边界：阶段 6 才会接入完整 chunk/source 证据链。",
        layout_hint="comparison",
        knowledge_tags=["source_attribution_display", "effect_evaluation"],
        chapter_order=0,
        chapter_id="courseware-reliability",
    )


def _specialist_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
) -> CoursewareSlide:
    path_titles = [node.title for node in package.learning_path.nodes[:3]]
    return _slide(
        strategy,
        course_difficulty,
        slide_no=11,
        slide_id="courseware-slide-11",
        title=strategy.specialist_title,
        subtitle=f"{strategy.profile_label}专项课堂路径",
        teaching_objective="把通用 RAG 流程转成画像专项任务，证明课件不是只换封面。",
        key_points=_points(
            [*strategy.specialist_points, f"路径锚点：{' / '.join(path_titles)}"],
            fallback=strategy.promise,
        ),
        example=_short_text(strategy.scenario_example, 220),
        speaker_notes="这一页要把画像差异讲透：不同学习者关注的不是同一组术语和交付物。",
        layout_hint="scenario",
        knowledge_tags=_tags(["rag_overview"], package.learning_path.nodes[0].knowledge_tags),
        chapter_order=0,
        chapter_id="courseware-specialist",
    )


def _practice_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    practice: RagPracticeGuide,
    course_difficulty: str | None,
) -> CoursewareSlide:
    steps = [step.title for step in practice.steps[:4]]
    deliverables = practice.expected_deliverables[:2]
    return _slide(
        strategy,
        course_difficulty,
        slide_no=12,
        slide_id="courseware-slide-12",
        title=f"实践任务：{_short_text(practice.title, 80)}",
        subtitle=f"交付物：{len(practice.expected_deliverables)} 类，步骤：{len(practice.steps)} 步",
        teaching_objective="把课程内容转成课堂上可执行、可验收的实践任务。",
        key_points=_points(
            [
                *steps,
                *[f"交付物：{item}" for item in deliverables],
            ],
            fallback=practice.objective,
        ),
        example=_short_text(f"课堂演练：{practice.objective}", 220),
        speaker_notes=_short_text(
            f"{strategy.promise}。实践页只显示最多四个步骤标题和两个交付物，详细操作回到实践指南。",
            800,
        ),
        layout_hint="practice",
        knowledge_tags=practice.knowledge_tags,
        chapter_order=0,
        chapter_id="courseware-practice",
    )


def _troubleshooting_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    practice: RagPracticeGuide,
    course_difficulty: str | None,
) -> CoursewareSlide:
    error_points = [
        f"{item.symptom} -> {item.likely_cause}"
        for item in practice.common_errors[:4]
    ]
    actions = [
        f"{item.check}：{item.action}"
        for item in practice.troubleshooting[:4]
    ]
    return _slide(
        strategy,
        course_difficulty,
        slide_no=13,
        slide_id="courseware-slide-13",
        title="常见问题与排障：先定位阶段，再调整配置",
        subtitle=f"{strategy.profile_label}课堂排障清单",
        teaching_objective="让学习者能把错误现象定位到加载、分块、检索、生成或验收环节。",
        key_points=_points(error_points, fallback="用现象 -> 原因的方式定位问题"),
        example="先复现，再记录输入、候选内容、输出和检查动作。",
        speaker_notes=_short_text(
            "排障动作：" + "；".join(actions),
            800,
        ),
        layout_hint="troubleshooting",
        knowledge_tags=_tags(practice.knowledge_tags, ["retrieval", "effect_evaluation"]),
        chapter_order=0,
        chapter_id="courseware-troubleshooting",
    )


def _summary_slide(
    package: RagResourcePackage,
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
) -> CoursewareSlide:
    dimensions = _assessment_dimension_labels(package)
    next_steps = [node.title for node in package.learning_path.nodes[-2:]]
    return _slide(
        strategy,
        course_difficulty,
        slide_no=14,
        slide_id="courseware-slide-14",
        title=f"评估、总结与下一步：{strategy.profile_label}",
        subtitle="从课堂理解走向实践闭环",
        teaching_objective="用评估维度和学习路径收束课堂，给出下一步行动。",
        key_points=_points(
            [
                *[f"评估维度：{label}" for label in dimensions],
                f"学习路径：{' -> '.join(next_steps)}",
                package.learning_path.next_recommendation,
            ],
            fallback="用评估和下一步行动完成课堂收束",
        ),
        example=_short_text(strategy.closing_action, 220),
        speaker_notes=_short_text(
            f"{strategy.closing_action} 下一步建议：{package.learning_path.next_recommendation}",
            800,
        ),
        layout_hint="summary",
        knowledge_tags=["effect_evaluation", "rag_overview"],
        chapter_order=0,
        chapter_id="courseware-summary",
    )


def _slide(
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
    *,
    slide_no: int,
    slide_id: str,
    teaching_objective: str,
    title: str,
    subtitle: str,
    key_points: Sequence[str],
    example: str | None,
    speaker_notes: str,
    layout_hint: CoursewareLayoutHint,
    knowledge_tags: Sequence[KnowledgeTag],
    chapter_order: int | None = None,
    chapter_id: str | None = None,
) -> CoursewareSlide:
    # 关联章节标记：让前端 displaySlideGroups 能按章节分组，
    # 与 fallback 路径的 CourseSlide.used_chunk_ids 对齐。
    used_chunk_ids: list[str] = []
    if chapter_order is not None and chapter_order > 0:
        used_chunk_ids.append(f"chapter-order:{chapter_order}")
    if chapter_id:
        used_chunk_ids.append(f"handout.chapter:{chapter_id}")
    return CoursewareSlide(
        slide_id=slide_id,
        slide_no=slide_no,
        teaching_objective=_short_text(teaching_objective, 240),
        title=_short_text(title, 120),
        subtitle=_short_text(subtitle, 180),
        key_points=_points(key_points, fallback=teaching_objective),
        example=_short_text(example, 500) if example else None,
        speaker_notes=_short_text(speaker_notes, 800),
        layout_hint=layout_hint,
        knowledge_tags=_tags(knowledge_tags),
        citations=[],
        difficulty_marker=_difficulty_marker(strategy, course_difficulty, slide_no),
        used_chunk_ids=used_chunk_ids,
    )


def _difficulty_marker(
    strategy: PersonaTeachingStrategy,
    course_difficulty: str | None,
    slide_no: int,
) -> DifficultyMarker:
    if slide_no in strategy.advanced_pages:
        return "advanced"
    normalized = _normalize_difficulty(course_difficulty)
    return normalized or strategy.default_difficulty


def _normalize_difficulty(value: str | None) -> DifficultyMarker | None:
    if value in {"beginner", "foundational", "easy"}:
        return "foundational"
    if value in {"intermediate", "medium"}:
        return "intermediate"
    if value in {"advanced", "hard"}:
        return "advanced"
    return None


def _handout_chapter_selector(chapter_id: str) -> str:
    return f"handout.chapter:{chapter_id}"


def _learning_path_node_selector(node_id: str) -> str:
    return f"learning_path.node:{node_id}"


def _assessment_item_selector(item_id: str) -> str:
    return f"assessment.item:{item_id}"


def _chapter_for_tag(
    package: RagResourcePackage,
    tag: KnowledgeTag,
) -> RagHandoutChapter:
    for chapter in package.handout.chapters:
        if tag in chapter.knowledge_tags:
            return chapter
    raise CoursewareSourceInsufficientError(
        f"courseware source insufficient: missing knowledge tag {tag}"
    )


def _chapter_order_for_tag(
    package: RagResourcePackage,
    tag: KnowledgeTag,
) -> tuple[int, str]:
    """根据 knowledge_tag 找到所属章节，并返回 (order, chapter_id)。

    order 从 1 开始，按 package.handout.chapters 列表中的顺序计算。
    若找不到对应章节，回退到第 1 章（防御性兜底，避免 used_chunk_ids 缺失）。
    """
    chapters = package.handout.chapters
    for index, chapter in enumerate(chapters, start=1):
        if tag in chapter.knowledge_tags:
            return index, chapter.chapter_id
    if chapters:
        return 1, chapters[0].chapter_id
    return 1, "chapter-1-1"


def _check_action_for_tag(tag: KnowledgeTag) -> str:
    actions = {
        "document_loading": "检查动作：确认资料边界、格式和责任人",
        "text_chunking": "检查动作：比较 chunk_size、overlap 与可读性",
        "vector_embedding": "检查动作：确认问题和片段进入同一向量空间",
        "retrieval": "检查动作：观察 Top-K 候选是否覆盖真实问题",
    }
    return actions.get(tag, "检查动作：记录输入、输出和验收结果")


def _assessment_dimension_labels(package: RagResourcePackage) -> list[str]:
    labels: list[str] = []
    for item in package.assessment.items:
        label = _DIMENSION_LABELS[item.assessment_dimension]
        if label not in labels:
            labels.append(label)
    return labels


def _points(values: Iterable[object], *, fallback: str) -> list[str]:
    points: list[str] = []
    for value in values:
        text = _short_text(value, 180, fallback="")
        if text and text not in points:
            points.append(text)
        if len(points) == 5:
            break
    return points or [_short_text(fallback, 180)]


def _tags(*groups: object) -> list[KnowledgeTag]:
    tags: list[KnowledgeTag] = []
    for group in groups:
        if group is None:
            continue
        items = group if isinstance(group, Sequence) and not isinstance(group, str) else [group]
        for item in items:
            if isinstance(item, str) and item not in tags:
                tags.append(item)
            if len(tags) == 8:
                return tags
    return tags or ["rag_overview"]


def _short_text(value: object, limit: int, fallback: str = "待补充") -> str:
    text = " ".join(str(value or "").split())
    if not text:
        text = fallback
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."
