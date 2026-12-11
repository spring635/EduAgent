import inspect

import pytest
from pydantic import ValidationError

import app.schemas.personalized_rag as personalized_rag_schema
from app.schemas.personalized_rag import (
    PERSONALIZED_RAG_CONTRACT_VERSION,
    PERSONALIZED_RAG_QUALITY_GATE_VERSION,
    PersonalizedRagBase,
    RagAssessment,
    RagAssessmentItem,
    RagAssessmentItemStorage,
    RagHandout,
    RagHandoutChapter,
    RagLearningReport,
    RagLearningPath,
    RagLearningPathNode,
    RagPracticeGuide,
    RagPracticeStep,
    RagQualityGateResult,
    RagResourcePackage,
    RagResourceSources,
    RagTestSubmissionAnswersStorage,
    RagWeakPointsStorage,
    RagWrongItemsStorage,
)


def _chapter(*, chapter_id: str = "retrieval-basics") -> RagHandoutChapter:
    return RagHandoutChapter(
        chapter_id=chapter_id,
        title="检索如何找到候选内容",
        learning_objectives=["区分检索和答案生成", "解释检索结果为何需要验证"],
        knowledge_tags=["retrieval"],
        explanation=(
            "检索负责从已经准备好的内容中找出与问题更相关的候选片段，"
            "答案生成再根据这些候选内容组织回答。学习者需要分别观察检索输入、"
            "候选结果和最终答案，不能因为回答流畅就认定检索正确。"
        ),
        worked_example=(
            "例如用户询问报销时限，先检查候选内容是否包含有效制度条款，"
            "再让生成步骤用候选内容回答，并人工核对两者是否一致。"
        ),
        common_misunderstandings=[
            "把关键词命中当成答案正确",
            "只看最终回答而不检查候选内容",
        ],
        checkpoint="给出一个检索正确但生成错误的例子，并说明应检查哪一步。",
    )


def _practice() -> RagPracticeGuide:
    return RagPracticeGuide(
        learner_segment="beginner",
        resource_source="rule_fallback",
        title="观察最小 RAG 流程",
        objective="完成一次可复核的文档加载、检索和答案生成练习。",
        prerequisites=["能够运行项目提供的本地示例", "准备一份不含敏感信息的短文档"],
        steps=[
            RagPracticeStep(
                step_id="prepare-document",
                title="准备文档",
                instruction="选择一份短文档并记录其中一条可以人工核对的事实。",
                expected_observation="形成文档文件和一条人工核对事实。",
            ),
            RagPracticeStep(
                step_id="run-retrieval",
                title="执行检索",
                instruction="输入与事实相关的问题并保存返回的候选内容。",
                expected_observation="候选内容包含与问题相关的原文信息。",
            ),
            RagPracticeStep(
                step_id="verify-answer",
                title="核对回答",
                instruction="比较候选内容、生成答案和原文，记录不一致之处。",
                expected_observation="得到一份包含三方对照的核对记录。",
            ),
        ],
        expected_deliverables=["文档文件", "候选内容截图或文本", "三方核对记录"],
        validation_criteria=["三个步骤均有可检查结果", "答案结论可由练习文档人工核对"],
        common_errors=[
            {
                "symptom": "候选内容与问题无关",
                "likely_cause": "问题表述过于宽泛或文档没有成功加载",
            },
            {
                "symptom": "只保存最终答案而没有保存候选内容",
                "likely_cause": "执行时跳过了检索结果观察步骤",
            },
        ],
        troubleshooting=[
            {
                "check": "检查加载记录中是否出现目标文档",
                "action": "若未出现，修正文档位置并重新加载后再检索",
                "expected_result": "候选内容中出现练习文档里的相关信息",
            },
            {
                "check": "比较候选内容与最终答案中的关键事实",
                "action": "若冲突，检查提示词是否要求仅基于候选内容回答",
                "expected_result": "答案与候选内容以及原文保持一致",
            },
        ],
        knowledge_tags=["document_loading", "retrieval", "answer_generation"],
    )


def _assessment_item(
    *,
    item_id: str,
    dimension: str,
    tag: str,
) -> RagAssessmentItem:
    return RagAssessmentItem(
        learner_segment="beginner",
        resource_source="rule_fallback",
        item_id=item_id,
        question_type="short_answer",
        prompt=f"请说明 {tag} 在本题场景中应如何检查。",
        reference_answer="回答应指出可观察输入、输出以及人工核对标准。",
        explanation="该题检查学习者是否能把概念转化为可验证操作。",
        assessment_dimension=dimension,
        knowledge_tags=[tag],
        difficulty="foundational",
        expected_capability="能够用可观察结果说明判断依据",
        score=10,
    )


def _assessment() -> RagAssessment:
    items = [
        _assessment_item(
            item_id="concept",
            dimension="concept_understanding",
            tag="rag_overview",
        ),
        _assessment_item(
            item_id="implementation",
            dimension="implementation_configuration",
            tag="document_loading",
        ),
        _assessment_item(
            item_id="troubleshooting",
            dimension="troubleshooting",
            tag="retrieval",
        ),
        _assessment_item(
            item_id="evaluation",
            dimension="effect_evaluation",
            tag="effect_evaluation",
        ),
    ]
    return RagAssessment(
        learner_segment="beginner",
        resource_source="rule_fallback",
        title="零基础 RAG 分阶段评估",
        items=items,
    )


def _path() -> RagLearningPath:
    return RagLearningPath(
        learner_segment="beginner",
        resource_source="rule_fallback",
        current_node_id="understand-flow",
        next_recommendation="先完成流程观察，再进入效果核对。",
        nodes=[
            RagLearningPathNode(
                node_id="understand-flow",
                title="理解流程",
                goal="用自己的话解释 RAG 的输入、检索和生成。",
                knowledge_tags=["rag_overview", "retrieval"],
                required_deliverable="一张手绘流程图",
                completion_criteria="图中包含文档、检索候选和生成答案。",
                recommended_minutes=30,
                next_node_id="run-demo",
            ),
            RagLearningPathNode(
                node_id="run-demo",
                title="跑通示例",
                goal="按步骤完成最小练习并保存结果。",
                knowledge_tags=["document_loading", "answer_generation"],
                required_deliverable="最小示例运行记录",
                completion_criteria="记录包含输入、候选内容和最终答案。",
                recommended_minutes=60,
                next_node_id="evaluate-result",
            ),
            RagLearningPathNode(
                node_id="evaluate-result",
                title="核对效果",
                goal="根据原文检查检索和回答是否可信。",
                knowledge_tags=["effect_evaluation"],
                required_deliverable="人工核对清单",
                completion_criteria="至少记录一个通过项和一个待改进项。",
                recommended_minutes=45,
            ),
        ],
    )


def _package() -> RagResourcePackage:
    handout = RagHandout(
        learner_segment="beginner",
        resource_source="rule_fallback",
        title="零基础 RAG 学习讲义",
        summary="通过直观例子理解 RAG 各步骤以及人工核对方法。",
        learning_objectives=["说出 RAG 的主要步骤", "完成一次可复核的最小练习"],
        chapters=[
            _chapter(chapter_id="overview"),
            _chapter(chapter_id="loading"),
            _chapter(chapter_id="generation"),
            _chapter(chapter_id="evaluation"),
        ],
    )
    return RagResourcePackage(
        handout=handout,
        practice_guides=[_practice()],
        assessment=_assessment(),
        learning_path=_path(),
        sources=RagResourceSources(
            handout="rule_fallback",
            practice="rule_fallback",
            assessment="rule_fallback",
            learning_path="rule_fallback",
        ),
    )


def test_contract_uses_one_strict_versioned_base_schema():
    package = _package()
    contract_models = [
        value
        for name, value in vars(personalized_rag_schema).items()
        if inspect.isclass(value)
        and value.__module__ == personalized_rag_schema.__name__
        and (name.startswith("Rag") or name.startswith("PersonalizedRag"))
    ]

    assert package.contract_version == PERSONALIZED_RAG_CONTRACT_VERSION
    assert all(
        issubclass(model, PersonalizedRagBase) for model in contract_models
    )
    assert all(
        model.model_config.get("extra") == "forbid" for model in contract_models
    )

    handout_payload = package.handout.model_dump()
    handout_payload["metadata"] = {"free": True}
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RagHandout.model_validate(handout_payload)

    with pytest.raises(ValidationError, match="extra_forbidden"):
        RagPracticeStep(
            step_id="unexpected-metadata",
            title="不允许 metadata",
            instruction="任意 metadata 不能成为资源契约的扩展入口。",
            expected_observation="Schema 应拒绝额外字段。",
            metadata={"anything": "goes"},
        )


def test_practice_guide_requires_at_least_three_executable_steps():
    payload = _practice().model_dump()
    payload["steps"] = payload["steps"][:2]

    with pytest.raises(ValidationError):
        RagPracticeGuide.model_validate(payload)


def test_resource_string_list_items_are_bounded():
    payload = _practice().model_dump()
    payload["prerequisites"] = ["x" * 5000]

    with pytest.raises(ValidationError):
        RagPracticeGuide.model_validate(payload)


def test_assessment_requires_all_four_dimensions_and_item_traceability():
    assessment = _assessment()

    assert {item.assessment_dimension for item in assessment.items} == {
        "concept_understanding",
        "implementation_configuration",
        "troubleshooting",
        "effect_evaluation",
    }
    assert all(
        item.knowledge_tags
        and item.difficulty
        and item.learner_segment == assessment.learner_segment
        and item.expected_capability
        for item in assessment.items
    )

    payload = assessment.model_dump()
    payload["items"][-1]["assessment_dimension"] = "concept_understanding"
    with pytest.raises(ValidationError, match="assessment dimensions"):
        RagAssessment.model_validate(payload)


def test_knowledge_tags_are_bounded_structure_not_phase6_evidence():
    payload = _chapter().model_dump()
    payload["chunk_id"] = "forbidden-phase6-field"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RagHandoutChapter.model_validate(payload)

    payload = _chapter().model_dump()
    payload["knowledge_tags"] = ["invented_unbounded_tag"]
    with pytest.raises(ValidationError):
        RagHandoutChapter.model_validate(payload)


def test_resource_package_preserves_source_and_measurable_course_tags():
    package = _package()

    assert package.sources.practice == "rule_fallback"
    assert "document_loading" in package.course_structure_tags()
    assert "effect_evaluation" in package.course_structure_tags()


def test_resource_package_rejects_nested_source_mismatch():
    payload = _package().model_dump()
    payload["practice_guides"][0]["resource_source"] = "seed"

    with pytest.raises(ValidationError, match="resource source"):
        RagResourcePackage.model_validate(payload)


def test_learning_path_rejects_unknown_next_node():
    payload = _path().model_dump()
    payload["nodes"][0]["next_node_id"] = "missing-node"

    with pytest.raises(ValidationError, match="next_node_id"):
        RagLearningPath.model_validate(payload)


def test_storage_dto_keeps_contract_version_source_and_mock_state():
    stored = RagAssessmentItemStorage(
        learner_segment="backend_developer",
        resource_source="mock",
        assessment_title="适配器契约评估",
        item_id="adapter-contract-test",
        assessment_dimension="implementation_configuration",
        knowledge_tags=["prompt_assembly"],
        difficulty="advanced",
        expected_capability="能够验证结构化输出适配器的错误处理",
    )

    assert stored.contract_version == PERSONALIZED_RAG_CONTRACT_VERSION
    assert stored.resource_source == "mock"


def test_quality_gate_is_versioned_and_has_no_unfounded_percentage_score():
    gate = RagQualityGateResult(
        quality_gate_version=PERSONALIZED_RAG_QUALITY_GATE_VERSION,
        status="rejected",
        can_start=False,
        error_codes=["missing_assessment_dimension"],
        warning_codes=[],
        missing_tags=[],
        missing_dimensions=["effect_evaluation"],
        message="评估没有覆盖效果评估维度。",
    )

    assert "score" not in gate.model_dump()
    assert "percentage" not in gate.model_dump()


def test_learning_report_requires_direct_evidence_for_difficulty_and_weak_points():
    report = RagLearningReport(
        learner_segment="beginner",
        resource_source="rule_fallback",
        data_sufficiency="sufficient",
        measurement_status="measured",
        weak_points=[],
        difficulty_fit={
            "status": "matched",
            "evidence": ["测试提交 1 的得分为 75 分。"],
        },
        course_tag_coverage={
            "covered_tags": ["retrieval"],
            "unobserved_tags": [],
        },
        learning_content_coverage={
            "covered_tags": ["retrieval"],
            "unobserved_tags": [],
        },
        next_actions=["继续完成下一项可验证的检索练习。"],
        supporting_data={
            "studied_courses": 1,
            "completed_nodes": 1,
            "answered_items": 1,
            "test_submissions": 1,
            "practice_submissions": 0,
            "feedback_count": 0,
        },
        unmeasured_items=[],
    )

    payload = report.model_dump(mode="json")
    payload["difficulty_fit"] = {"status": "matched", "evidence": []}
    with pytest.raises(ValidationError, match="difficulty evidence"):
        RagLearningReport.model_validate(payload)

    payload = report.model_dump(mode="json")
    payload["weak_points"] = [
        {
            "knowledge_tag": "retrieval",
            "evidence_source": "learning_record",
            "evidence_count": 1,
            "finding": "学习记录声称检索是薄弱点。",
            "next_action": "重新完成一次检索练习。",
        }
    ]
    with pytest.raises(ValidationError):
        RagLearningReport.model_validate(payload)


def test_learning_storage_rejects_duplicate_answer_wrong_item_and_weak_point_ids():
    with pytest.raises(ValidationError, match="answer item_id values must be unique"):
        RagTestSubmissionAnswersStorage(
            items=[
                {"item_id": 7, "answer": "A"},
                {"item_id": 7, "answer": "B"},
            ]
        )

    wrong_item = {
        "item_id": 7,
        "question": "哪个步骤负责从知识库中找到候选内容？",
        "answer": "答案生成",
        "correct_answer": "检索",
        "knowledge_tags": ["retrieval"],
    }
    with pytest.raises(ValidationError, match="wrong item_id values must be unique"):
        RagWrongItemsStorage(items=[wrong_item, wrong_item])

    with pytest.raises(ValidationError, match="weak point tags must be unique"):
        RagWeakPointsStorage(knowledge_tags=["retrieval", "retrieval"])
