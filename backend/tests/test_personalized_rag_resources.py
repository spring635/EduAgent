import re
from collections import Counter
from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas.assessment import RagAssessmentAgentResponse
from app.schemas.personalized_rag import (
    COMMON_RAG_TAGS,
    RagAssessmentItem,
    REQUIRED_ASSESSMENT_DIMENSIONS,
)
from app.services.personalized_rag_resource_service import (
    build_rag_package_from_agent_outputs,
    build_curated_rag_package,
    build_rule_rag_package,
    is_rag_topic,
    resolve_rag_learner_segment,
)
from app.services.personalized_rag_quality_service import (
    evaluate_personalized_rag_quality,
)
from app.agents.assessment_agent import generate_assessment_by_rules
from app.agents.course_content_agent import generate_course_content_by_rules
from app.agents.course_planning_agent import plan_course_by_rules


SEGMENTS = ("beginner", "backend_developer", "knowledge_operator")

EXPECTED_ASSESSMENT_MATRIX = {
    "beginner": {
        "b-concept": (
            "concept_understanding",
            ("先检索", "再生成", "便签盒"),
            ["rag_overview", "retrieval", "answer_generation"],
            "foundational",
            "能够用直观语言解释先检索后生成",
        ),
        "b-config": (
            "implementation_configuration",
            ("文档加载", "可观察结果"),
            ["document_loading", "text_chunking"],
            "foundational",
            "能够按分步清单配置最小资料集",
        ),
        "b-trouble": (
            "troubleshooting",
            ("候选内容为空", "先后顺序"),
            ["document_loading", "retrieval"],
            "foundational",
            "能够定位空结果最早出现的步骤",
        ),
        "b-evaluate": (
            "effect_evaluation",
            ("判断检索", "真正回答", "可观察依据"),
            ["retrieval", "effect_evaluation"],
            "foundational",
            "能够依据观察记录判断检索相关性",
        ),
        "b-concept-chunk": (
            "concept_understanding",
            ("超长便签", "检索和核对"),
            ["text_chunking", "retrieval"],
            "foundational",
            "能够用便签类比说明分块过长的影响",
        ),
        "b-config-questions": (
            "implementation_configuration",
            ("四个测试问题", "操作顺序"),
            ["document_loading", "prompt_assembly", "source_attribution_display"],
            "foundational",
            "能够为四问验收配置分步操作顺序",
        ),
        "b-trouble-conflict": (
            "troubleshooting",
            ("答案与原资料冲突", "顺序"),
            ["retrieval", "prompt_assembly", "answer_generation"],
            "foundational",
            "能够按证据链排查答案与资料冲突",
        ),
        "b-evaluate-grounding": (
            "effect_evaluation",
            ("最终答案", "资料中不存在"),
            ["answer_generation", "source_attribution_display", "effect_evaluation"],
            "foundational",
            "能够完成不含虚构结论的四问验收",
        ),
    },
    "backend_developer": {
        "d-concept": (
            "concept_understanding",
            ("Retriever", "Generator", "接口边界"),
            ["retrieval", "prompt_assembly", "answer_generation"],
            "intermediate",
            "能够定义可测试的检索与生成接口边界",
        ),
        "d-config": (
            "implementation_configuration",
            ("loader", "DTO", "失败语义"),
            ["document_loading", "service_deployment"],
            "intermediate",
            "能够定义可跟踪的 loader 输出 DTO",
        ),
        "d-trouble": (
            "troubleshooting",
            ("Retriever", "空候选", "/ask"),
            ["retrieval", "answer_generation"],
            "advanced",
            "能够用空检索故障注入排查错误回答",
        ),
        "d-evaluate": (
            "effect_evaluation",
            ("Retriever", "测试集", "候选相关性"),
            ["retrieval", "effect_evaluation"],
            "intermediate",
            "能够构建带预期候选的检索回归测试集",
        ),
        "d-concept-chunk": (
            "concept_understanding",
            ("chunk_size", "overlap", "上下文预算"),
            ["text_chunking", "retrieval", "prompt_assembly"],
            "intermediate",
            "能够用回归样本比较两组分块配置",
        ),
        "d-config-budget": (
            "implementation_configuration",
            ("Top-K", "上下文预算", "可观测"),
            ["retrieval", "prompt_assembly", "service_deployment"],
            "advanced",
            "能够配置可调试的 Top-K 与上下文预算",
        ),
        "d-trouble-timeout": (
            "troubleshooting",
            ("request_id", "embedding", "Generator"),
            ["vector_embedding", "retrieval", "answer_generation", "service_deployment"],
            "advanced",
            "能够使用 request_id 日志隔离超时边界",
        ),
        "d-evaluate-tradeoff": (
            "effect_evaluation",
            ("召回", "忠实性", "延迟"),
            ["retrieval", "answer_generation", "effect_evaluation", "service_deployment"],
            "advanced",
            "能够用回归数据权衡召回、忠实性与延迟",
        ),
    },
    "knowledge_operator": {
        "o-concept": (
            "concept_understanding",
            ("谁应对文档", "运营人员"),
            ["document_loading", "knowledge_operations"],
            "intermediate",
            "能够界定文档责任人与运营复验责任",
        ),
        "o-config": (
            "implementation_configuration",
            ("制度文档", "业务分块规则", "抽检"),
            ["text_chunking", "knowledge_operations"],
            "intermediate",
            "能够为制度文档配置可抽检的业务分块规则",
        ),
        "o-trouble": (
            "troubleshooting",
            ("普通用户", "敏感文档", "复验"),
            ["retrieval", "permission_boundaries", "knowledge_operations"],
            "advanced",
            "能够组织敏感文档召回的权限排查与复验",
        ),
        "o-evaluate": (
            "effect_evaluation",
            ("真实业务", "抽检", "可复核"),
            ["retrieval", "source_attribution_display", "effect_evaluation"],
            "intermediate",
            "能够组织可复核的业务问题抽检",
        ),
        "o-concept-stale": (
            "concept_understanding",
            ("过期制度", "污染", "最终回答"),
            ["document_loading", "retrieval", "answer_generation"],
            "intermediate",
            "能够解释过期文档污染回答的责任链",
        ),
        "o-config-questions": (
            "implementation_configuration",
            ("制度知识库", "业务测试问题集", "责任字段"),
            ["prompt_assembly", "effect_evaluation", "permission_boundaries"],
            "intermediate",
            "能够配置含预期与责任人的业务问题集",
        ),
        "o-trouble-source": (
            "troubleshooting",
            ("来源展示为空", "升级", "复验"),
            ["retrieval", "source_attribution_display", "knowledge_operations"],
            "intermediate",
            "能够升级来源展示缺失并组织复验",
        ),
        "o-evaluate-updates": (
            "effect_evaluation",
            ("持续文档更新", "验收", "旧版"),
            ["document_loading", "source_attribution_display", "effect_evaluation", "knowledge_operations"],
            "intermediate",
            "能够制定带责任与复验条件的持续更新验收",
        ),
    },
}

EXPECTED_PATH_MATRIX = {
    "beginner": [
        ("b-map", "建立便签流程图"),
        ("b-observe", "准备小资料集"),
        ("b-check", "跟随步骤跑通"),
        ("b-finish", "观察并排错"),
        ("b-acceptance", "完成四问验收"),
    ],
    "backend_developer": [
        ("d-contract", "接口与领域边界"),
        ("d-retrieval", "检索管线实现"),
        ("d-generation", "生成接口与结构校验"),
        ("d-observe", "日志与效果回归"),
        ("d-deploy", "部署与交接"),
    ],
    "knowledge_operator": [
        ("o-boundary", "业务范围与权限边界"),
        ("o-admission", "文档准入与版本治理"),
        ("o-acceptance", "业务问题集验收"),
        ("o-remediation", "问题分派与复验"),
        ("o-review", "运营复盘"),
    ],
}


@pytest.mark.parametrize("segment", SEGMENTS)
def test_agent_outputs_build_a_strict_personalized_rag_package(segment):
    catalog = build_rule_rag_package(segment)
    planning = plan_course_by_rules(
        {
            "raw_learning_goal": "学习 RAG 并完成适合我的实践",
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG 个性化学习",
                "target_depth": "完成实践并能够评估结果",
            },
            "profile_diagnosis_result": {},
            "learner_segment": segment,
        }
    )
    contents = []
    for module in planning["modules"]:
        for chapter in module["chapters"]:
            contents.append(
                generate_course_content_by_rules(
                    {
                        "course_title": planning["course_title"],
                        "module_title": module["module_title"],
                        "chapter_title": chapter["chapter_title"],
                        "chapter_goal": chapter["chapter_goal"],
                        "key_points": chapter["key_points"],
                        "knowledge_tags": chapter["knowledge_tags"],
                        "difficulty": chapter["difficulty"],
                        "expected_deliverable": chapter["expected_deliverable"],
                        "acceptance_criteria": chapter["acceptance_criteria"],
                        "learner_segment": segment,
                    }
                )
            )
    assessment = generate_assessment_by_rules(
        {
            "course_title": catalog.handout.title,
            "chapter_title": catalog.handout.chapters[-1].title,
            "chapter_content": catalog.handout.summary,
            "chapter_goal": catalog.handout.chapters[-1].learning_objectives[0],
            "difficulty": "intermediate",
            "key_points": list(catalog.course_structure_tags())[:10],
            "learner_segment": segment,
        }
    )

    package = build_rag_package_from_agent_outputs(
        learner_segment=segment,
        planning_output=planning,
        chapter_content_outputs=contents,
        assessment_output=assessment,
        resource_sources={
            "handout": "rule_fallback",
            "practice": "rule_fallback",
            "assessment": "rule_fallback",
            "learning_path": "rule_fallback",
        },
    )

    assert package.handout.learner_segment == segment
    assert len(package.handout.chapters) == 8
    assert len(package.practice_guides[0].steps) >= 3
    assert {
        item.assessment_dimension for item in package.assessment.items
    } == REQUIRED_ASSESSMENT_DIMENSIONS
    assert evaluate_personalized_rag_quality(package).status == "approved"

    with pytest.raises(ValueError, match="resource source"):
        build_rag_package_from_agent_outputs(
            learner_segment=segment,
            planning_output=planning,
            chapter_content_outputs=contents,
            assessment_output=assessment,
            resource_sources={
                "handout": "real_llm",
                "practice": "real_llm",
                "assessment": "real_llm",
                "learning_path": "real_llm",
            },
        )

    llm_planning = deepcopy(planning)
    llm_contents = deepcopy(contents)
    llm_assessment = deepcopy(assessment)
    for output in [llm_planning, *llm_contents, llm_assessment]:
        output["source"] = "llm"
        output["fallback_used"] = False
    mock_package = build_rag_package_from_agent_outputs(
        learner_segment=segment,
        planning_output=llm_planning,
        chapter_content_outputs=llm_contents,
        assessment_output=llm_assessment,
        resource_sources={
            "handout": "mock",
            "practice": "mock",
            "assessment": "mock",
            "learning_path": "mock",
        },
    )
    assert mock_package.sources.handout == "mock"
    with pytest.raises(ValueError, match="provenance"):
        build_rag_package_from_agent_outputs(
            learner_segment=segment,
            planning_output=llm_planning,
            chapter_content_outputs=llm_contents,
            assessment_output=llm_assessment,
            resource_sources={
                "handout": "real_llm",
                "practice": "real_llm",
                "assessment": "real_llm",
                "learning_path": "real_llm",
            },
        )
    provenance_only_package = build_rag_package_from_agent_outputs(
        learner_segment=segment,
        planning_output=llm_planning,
        chapter_content_outputs=llm_contents,
        assessment_output=llm_assessment,
        resource_sources={
            "handout": "real_llm",
            "practice": "real_llm",
            "assessment": "real_llm",
            "learning_path": "real_llm",
        },
        generation_source={
            "content_source": "real_llm",
            "execution_mode": "live",
            "current_stage": "completed",
            "output_complete": True,
            "source_breakdown": {
                stage_code: {
                    "stage_code": stage_code,
                    "source": "llm",
                    "execution_mode": "live",
                    "provider": "provenance-fixture",
                    "model": "provenance-fixture-model",
                    "attempt_count": 1,
                    "final_attempt_count": 1,
                    "output_complete": True,
                    "contributes_to_result": True,
                }
                for stage_code in ("planning", "content_generation", "assessment")
            },
        },
    )
    assert provenance_only_package.sources.handout == "real_llm"


def test_agent_outputs_filter_blank_practice_step_pairs_before_package_contract():
    segment = "backend_developer"
    catalog = build_rule_rag_package(segment)
    planning = plan_course_by_rules(
        {
            "raw_learning_goal": "学习 RAG 并完成适合我的实践",
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG 个性化学习",
                "target_depth": "完成实践并能够评估结果",
            },
            "profile_diagnosis_result": {},
            "learner_segment": segment,
        }
    )
    contents = [
        generate_course_content_by_rules(
            {
                "course_title": planning["course_title"],
                "module_title": module["module_title"],
                "chapter_title": chapter["chapter_title"],
                "chapter_goal": chapter["chapter_goal"],
                "key_points": chapter["key_points"],
                "knowledge_tags": chapter["knowledge_tags"],
                "difficulty": chapter["difficulty"],
                "expected_deliverable": chapter["expected_deliverable"],
                "acceptance_criteria": chapter["acceptance_criteria"],
                "learner_segment": segment,
            }
        )
        for module in planning["modules"]
        for chapter in module["chapters"]
    ]
    assessment = generate_assessment_by_rules(
        {
            "course_title": catalog.handout.title,
            "chapter_title": catalog.handout.chapters[-1].title,
            "chapter_content": catalog.handout.summary,
            "chapter_goal": catalog.handout.chapters[-1].learning_objectives[0],
            "difficulty": "intermediate",
            "key_points": list(catalog.course_structure_tags())[:10],
            "learner_segment": segment,
        }
    )
    practice_task = assessment["practice_tasks"][0]
    original_step_count = len(practice_task["steps"])
    practice_task["steps"] = ["   ", "短", *practice_task["steps"]]
    practice_task["expected_observations"] = [
        "",
        "观察结果足够长",
        *practice_task["expected_observations"],
    ]

    package = build_rag_package_from_agent_outputs(
        learner_segment=segment,
        planning_output=planning,
        chapter_content_outputs=contents,
        assessment_output=assessment,
        resource_sources={
            "handout": "rule_fallback",
            "practice": "rule_fallback",
            "assessment": "rule_fallback",
            "learning_path": "rule_fallback",
        },
    )

    assert len(package.practice_guides[0].steps) == original_step_count
    assert all(step.instruction.strip() for step in package.practice_guides[0].steps)
    assert all(
        step.expected_observation.strip()
        for step in package.practice_guides[0].steps
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    (("steps", "短步骤"), ("expected_observations", "短观察")),
)
def test_run48_practice_schema_rejects_text_filtered_by_package(
    field_name: str,
    invalid_value: str,
):
    _, _, assessment = _run46_package_inputs()
    assessment["practice_tasks"][0][field_name][0] = invalid_value

    with pytest.raises(ValidationError) as exc_info:
        RagAssessmentAgentResponse.model_validate(assessment)

    assert any(
        error["loc"] == ("practice_tasks", 0, field_name, 0)
        and error["type"] == "string_too_short"
        for error in exc_info.value.errors(include_input=False)
    )


def test_agent_outputs_normalize_unsafe_assessment_item_ids_before_package_contract():
    segment = "backend_developer"
    catalog = build_rule_rag_package(segment)
    planning = plan_course_by_rules(
        {
            "raw_learning_goal": "学习 RAG 并完成适合我的实践",
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG 个性化学习",
                "target_depth": "完成实践并能够评估结果",
            },
            "profile_diagnosis_result": {},
            "learner_segment": segment,
        }
    )
    contents = [
        generate_course_content_by_rules(
            {
                "course_title": planning["course_title"],
                "module_title": module["module_title"],
                "chapter_title": chapter["chapter_title"],
                "chapter_goal": chapter["chapter_goal"],
                "key_points": chapter["key_points"],
                "knowledge_tags": chapter["knowledge_tags"],
                "difficulty": chapter["difficulty"],
                "expected_deliverable": chapter["expected_deliverable"],
                "acceptance_criteria": chapter["acceptance_criteria"],
                "learner_segment": segment,
            }
        )
        for module in planning["modules"]
        for chapter in module["chapters"]
    ]
    assessment = generate_assessment_by_rules(
        {
            "course_title": catalog.handout.title,
            "chapter_title": catalog.handout.chapters[-1].title,
            "chapter_content": catalog.handout.summary,
            "chapter_goal": catalog.handout.chapters[-1].learning_objectives[0],
            "difficulty": "intermediate",
            "key_points": list(catalog.course_structure_tags())[:10],
            "learner_segment": segment,
        }
    )
    assessment["quiz_questions"][0]["question_id"] = "题目 一"
    assessment["short_answer_questions"][0]["question_id"] = "题目 一"

    package = build_rag_package_from_agent_outputs(
        learner_segment=segment,
        planning_output=planning,
        chapter_content_outputs=contents,
        assessment_output=assessment,
        resource_sources={
            "handout": "rule_fallback",
            "practice": "rule_fallback",
            "assessment": "rule_fallback",
            "learning_path": "rule_fallback",
        },
    )

    item_ids = [item.item_id for item in package.assessment.items]
    assert len(item_ids) == len(set(item_ids))
    assert all(re.fullmatch(r"[a-z0-9][a-z0-9-]*", item_id) for item_id in item_ids)
    assert item_ids[0].startswith("assessment-")
    assert item_ids[-1].startswith("assessment-")


def _run46_package_inputs(
    segment: str = "backend_developer",
) -> tuple[dict, list[dict], dict]:
    catalog = build_rule_rag_package(segment)
    planning = plan_course_by_rules(
        {
            "raw_learning_goal": "学习 RAG 并完成适合我的实践",
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG 个性化学习",
                "target_depth": "完成实践并能够评估结果",
            },
            "profile_diagnosis_result": {},
            "learner_segment": segment,
        }
    )
    contents = [
        generate_course_content_by_rules(
            {
                "course_title": planning["course_title"],
                "module_title": module["module_title"],
                "chapter_title": chapter["chapter_title"],
                "chapter_goal": chapter["chapter_goal"],
                "key_points": chapter["key_points"],
                "knowledge_tags": chapter["knowledge_tags"],
                "difficulty": chapter["difficulty"],
                "expected_deliverable": chapter["expected_deliverable"],
                "acceptance_criteria": chapter["acceptance_criteria"],
                "learner_segment": segment,
            }
        )
        for module in planning["modules"]
        for chapter in module["chapters"]
    ]
    assessment = generate_assessment_by_rules(
        {
            "course_title": catalog.handout.title,
            "chapter_title": catalog.handout.chapters[-1].title,
            "chapter_content": catalog.handout.summary,
            "chapter_goal": catalog.handout.chapters[-1].learning_objectives[0],
            "difficulty": "intermediate",
            "key_points": list(catalog.course_structure_tags())[:10],
            "learner_segment": segment,
        }
    )
    return planning, contents, assessment


def _build_run46_package(
    planning: dict,
    contents: list[dict],
    assessment: dict,
    *,
    observations: list[dict] | None = None,
):
    return build_rag_package_from_agent_outputs(
        learner_segment="backend_developer",
        planning_output=planning,
        chapter_content_outputs=contents,
        assessment_output=assessment,
        resource_sources={
            "handout": "rule_fallback",
            "practice": "rule_fallback",
            "assessment": "rule_fallback",
            "learning_path": "rule_fallback",
        },
        assessment_reference_observations=observations,
    )


def _short_answer_and_companion(assessment: dict) -> tuple[dict, dict]:
    item = assessment["short_answer_questions"][0]
    companion = next(
        answer
        for answer in assessment["reference_answers"]
        if answer["item_id"] == item["question_id"]
    )
    return item, companion


def test_run47_reference_observation_records_legal_direct_answer_without_text():
    planning, contents, assessment = _run46_package_inputs()
    item, _ = _short_answer_and_companion(assessment)
    item["reference_answer"] = "legal direct reference answer"
    observations: list[dict] = []

    _build_run46_package(planning, contents, assessment, observations=observations)

    observation = observations[-1]
    assert observation["selected_source_field"] == "reference_answer"
    assert observation["adapter_action"] == "direct_reference_answer"
    assert observation["package_included"] is True
    assert observation["validation_error_type"] == ""


def test_run47_reference_observation_records_invalid_direct_and_companion():
    planning, contents, assessment = _run46_package_inputs()
    item, companion = _short_answer_and_companion(assessment)
    item["reference_answer"] = "x"
    companion["answer"] = "y"
    observations: list[dict] = []

    with pytest.raises(ValidationError):
        _build_run46_package(planning, contents, assessment, observations=observations)

    observation = observations[-1]
    assert observation["selected_source_field"] == "reference_answers[].answer"
    assert observation["adapter_action"] == "companion_reference_answer"
    assert observation["direct_validation_reason"] == "string_too_short"
    assert observation["companion_validation_reason"] == "string_too_short"
    assert observation["package_included"] is False
    assert observation["validation_field_path"] == "reference_answer"
    assert observation["validation_actual_type"] == "null"


@pytest.mark.parametrize(
    "invalid_answer",
    (["FullLive-Package-Only!"], {"answer": "FullLive-Package-Only!"}, None),
)
def test_run47_reference_observation_fails_closed_on_nonstring_answer_shapes(
    invalid_answer: object,
):
    planning, contents, assessment = _run46_package_inputs()
    item, _ = _short_answer_and_companion(assessment)
    item["reference_answer"] = invalid_answer
    assessment["reference_answers"] = []
    observations: list[dict] = []

    with pytest.raises(ValidationError):
        _build_run46_package(planning, contents, assessment, observations=observations)

    observation = observations[-1]
    assert observation["selected_source_field"] == "reference_answer"
    assert observation["selected_source_value_type"] in {"list", "object", "null"}
    if isinstance(invalid_answer, list):
        assert observation["selected_list_count"] == 1
    elif isinstance(invalid_answer, dict):
        assert observation["selected_dict_key_count"] == 1
    else:
        assert observation["selected_raw_type"] == "null"
    assert observation["validation_field_path"] == "reference_answer"
    assert "FullLive-Package-Only!" not in repr(observation)


def test_run47_reference_observation_keeps_existing_companion_precedence():
    planning, contents, assessment = _run46_package_inputs()
    item, companion = _short_answer_and_companion(assessment)
    item["reference_answer"] = "x"
    companion["answer"] = "valid companion reference answer"
    observations: list[dict] = []

    _build_run46_package(planning, contents, assessment, observations=observations)

    observation = observations[-1]
    assert observation["selected_source_field"] == "reference_answers[].answer"
    assert observation["adapter_action"] == "companion_reference_answer"
    assert observation["package_included"] is True


def test_run47_reference_observation_records_missing_supported_source():
    planning, contents, assessment = _run46_package_inputs()
    item, _ = _short_answer_and_companion(assessment)
    item.pop("reference_answer", None)
    assessment["reference_answers"] = []
    observations: list[dict] = []

    with pytest.raises(ValidationError):
        _build_run46_package(planning, contents, assessment, observations=observations)

    observation = observations[-1]
    assert observation["selected_source_field"] == "reference_answer"
    assert observation["direct_source_value_type"] == "missing"
    assert observation["validation_error_type"] == "string_type"


@pytest.mark.parametrize("companion_problem", ("duplicate", "wrong_type"))
def test_run46_package_keeps_existing_legal_reference_answer(
    companion_problem: str,
):
    planning, contents, assessment = _run46_package_inputs()
    item, companion = _short_answer_and_companion(assessment)
    item["reference_answer"] = "原始合法参考答案。"
    companion["answer"] = "也不应覆盖原始合法答案。"
    if companion_problem == "duplicate":
        assessment["reference_answers"].append(deepcopy(companion))
    else:
        companion["item_type"] = "quiz"
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    package = _build_run46_package(planning, contents, assessment)

    packaged = next(
        value
        for value in package.assessment.items
        if value.assessment_dimension == item["assessment_dimension"]
    )
    assert packaged.reference_answer == "原始合法参考答案。"


def test_run46_package_bridges_short_answer_from_unique_validated_companion():
    planning, contents, assessment = _run46_package_inputs()
    item, companion = _short_answer_and_companion(assessment)
    item["reference_answer"] = "短"
    companion["answer"] = "配套模型答案说明检索后再生成。"
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    package = _build_run46_package(planning, contents, assessment)

    packaged = next(
        value
        for value in package.assessment.items
        if value.assessment_dimension == item["assessment_dimension"]
    )
    assert packaged.reference_answer == "配套模型答案说明检索后再生成。"


@pytest.mark.parametrize("companion_problem", ("duplicate", "wrong_type"))
def test_run46_package_fails_closed_on_ambiguous_or_wrong_type_companion(
    companion_problem: str,
):
    planning, contents, assessment = _run46_package_inputs()
    item, companion = _short_answer_and_companion(assessment)
    item["reference_answer"] = "短"
    companion["answer"] = "唯一配套模型答案。"
    if companion_problem == "duplicate":
        assessment["reference_answers"].append(deepcopy(companion))
    else:
        companion["item_type"] = "quiz"
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    with pytest.raises(ValidationError) as exc_info:
        _build_run46_package(planning, contents, assessment)
    assert any(
        error["loc"][-1] == "reference_answer"
        for error in exc_info.value.errors(include_input=False)
    )


@pytest.mark.parametrize(
    "answer_form",
    ("label", "text", "combined", "lowercase_label", "spaced_label"),
)
def test_run46_package_preserves_choice_answer_semantics(answer_form: str):
    planning, contents, assessment = _run46_package_inputs()
    item = assessment["quiz_questions"][0]
    correct_option = next(
        option for option in item["options"] if option["label"] == item["answer"]
    )
    if answer_form == "text":
        item["answer"] = correct_option["text"]
    elif answer_form == "combined":
        item["answer"] = (
            f"{correct_option['label']}. {correct_option['text']}"
        )
    elif answer_form == "lowercase_label":
        item["answer"] = correct_option["label"].lower()
    elif answer_form == "spaced_label":
        item["answer"] = f" {correct_option['label']} "
    else:
        item["answer"] = correct_option["label"]
    companion = next(
        value
        for value in assessment["reference_answers"]
        if value["item_id"] == item["question_id"]
    )
    companion["answer"] = "与正确选项冲突但长度合法的配套答案。"
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    package = _build_run46_package(planning, contents, assessment)

    packaged = next(
        value
        for value in package.assessment.items
        if value.assessment_dimension == item["assessment_dimension"]
    )
    assert packaged.reference_answer == correct_option["text"]


def test_run46_package_canonicalizes_short_choice_text_without_companion_answer():
    planning, contents, assessment = _run46_package_inputs()
    item = assessment["quiz_questions"][0]
    correct_option = next(
        option for option in item["options"] if option["label"] == item["answer"]
    )
    correct_option["text"] = "先检索"
    companion = next(
        value
        for value in assessment["reference_answers"]
        if value["item_id"] == item["question_id"]
    )
    companion["answer"] = "与正确选项冲突但长度合法的配套答案。"
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    package = _build_run46_package(planning, contents, assessment)

    packaged = next(
        value
        for value in package.assessment.items
        if value.assessment_dimension == item["assessment_dimension"]
    )
    assert packaged.reference_answer == f"{correct_option['label']}. 先检索"


@pytest.mark.parametrize("companion_problem", ("valid", "wrong_type"))
def test_run46_package_rejects_placeholder_choice_text(
    companion_problem: str,
):
    planning, contents, assessment = _run46_package_inputs()
    item = assessment["quiz_questions"][0]
    correct_option = next(
        option for option in item["options"] if option["label"] == item["answer"]
    )
    correct_option["text"] = "暂无"
    companion = next(
        value
        for value in assessment["reference_answers"]
        if value["item_id"] == item["question_id"]
    )
    companion["answer"] = "长度合法但不能覆盖占位选项的配套答案。"
    if companion_problem == "wrong_type":
        companion["item_type"] = "short_answer"
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    with pytest.raises(ValidationError) as exc_info:
        _build_run46_package(planning, contents, assessment)
    assert any(
        error["loc"][-1] == "reference_answer"
        for error in exc_info.value.errors(include_input=False)
    )


@pytest.mark.parametrize("companion_problem", ("duplicate", "wrong_type"))
def test_run46_package_uses_choice_option_without_companion_dependency(
    companion_problem: str,
):
    planning, contents, assessment = _run46_package_inputs()
    item = assessment["quiz_questions"][0]
    companion = next(
        value
        for value in assessment["reference_answers"]
        if value["item_id"] == item["question_id"]
    )
    if companion_problem == "duplicate":
        assessment["reference_answers"].append(deepcopy(companion))
    else:
        companion["item_type"] = "short_answer"
    correct_option = next(
        option for option in item["options"] if option["label"] == item["answer"]
    )
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    package = _build_run46_package(planning, contents, assessment)

    packaged = next(
        value
        for value in package.assessment.items
        if value.assessment_dimension == item["assessment_dimension"]
    )
    assert packaged.reference_answer == correct_option["text"]


def test_run46_package_accepts_multilingual_answer_and_trims_whitespace():
    planning, contents, assessment = _run46_package_inputs()
    item, companion = _short_answer_and_companion(assessment)
    item["reference_answer"] = "短"
    companion["answer"] = "  Retrieve evidence before generation.  "
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    package = _build_run46_package(planning, contents, assessment)

    packaged = next(
        value
        for value in package.assessment.items
        if value.assessment_dimension == item["assessment_dimension"]
    )
    assert packaged.reference_answer == "Retrieve evidence before generation."


@pytest.mark.parametrize(
    ("bad_source", "bad_answer"),
    (
        ("placeholder", "参考答案"),
        ("composite_placeholder", "暂无；待补充"),
        ("slash_placeholder", "none / n/a"),
        ("newline_placeholder", "暂无\n待补充"),
        ("wrapped_placeholder", "暂无（待补充）"),
        ("unavailable_placeholder", "无可用答案 / not provided"),
        ("whitespace", "   "),
        ("question_copy", None),
    ),
)
def test_run46_package_fails_closed_without_supported_reference_answer_source(
    bad_source: str,
    bad_answer: str | None,
):
    planning, contents, assessment = _run46_package_inputs()
    item, companion = _short_answer_and_companion(assessment)
    if bad_source == "whitespace":
        item["reference_answer"] = "   "
        companion["answer"] = "   "
    else:
        item["reference_answer"] = "短"
        companion["answer"] = (
            item["question"] if bad_source == "question_copy" else bad_answer
        )
    assessment = RagAssessmentAgentResponse.model_validate(assessment).model_dump(
        mode="json"
    )

    with pytest.raises(ValidationError) as exc_info:
        _build_run46_package(planning, contents, assessment)
    assert any(
        error["loc"][-1] == "reference_answer"
        for error in exc_info.value.errors(include_input=False)
    )


def test_run46_strict_assessment_rejects_companion_with_wrong_item_id():
    _planning, _contents, assessment = _run46_package_inputs()
    _item, companion = _short_answer_and_companion(assessment)
    companion["item_id"] = "foreign-item"

    with pytest.raises(ValueError, match="reference_answers"):
        RagAssessmentAgentResponse.model_validate(assessment)


def test_run46_bridge_does_not_relax_frozen_reference_answer_schema():
    with pytest.raises(ValueError, match="reference_answer"):
        RagAssessmentItem.model_validate(
            {
                **build_rule_rag_package(
                    "backend_developer"
                ).assessment.items[0].model_dump(mode="json"),
                "reference_answer": "短",
            }
        )


def _normalized(value: str) -> str:
    return re.sub(r"\W+", "", value).casefold()


@pytest.fixture(scope="module")
def packages():
    return {
        segment: build_curated_rag_package(segment, resource_source="seed")
        for segment in SEGMENTS
    }


def test_three_persona_packages_meet_shared_and_completion_coverage(packages):
    assert all(
        len(package.handout.chapters) == 8 for package in packages.values()
    )
    assert all(
        len(package.practice_guides[0].steps) >= 5
        for package in packages.values()
    )
    assert all(
        {
            item.assessment_dimension for item in package.assessment.items
        }
        == REQUIRED_ASSESSMENT_DIMENSIONS
        for package in packages.values()
    )
    assert all(
        COMMON_RAG_TAGS <= package.course_structure_tags()
        for package in packages.values()
    )
    assert packages["backend_developer"].course_structure_tags() >= {
        "service_deployment"
    }
    assert packages["knowledge_operator"].course_structure_tags() >= {
        "knowledge_operations",
        "permission_boundaries",
    }
    assert all(
        package.handout.learning_objectives
        == list(
            dict.fromkeys(
                objective
                for chapter in package.handout.chapters
                for objective in chapter.learning_objectives
            )
        )
        for package in packages.values()
    )


@pytest.mark.parametrize("segment", SEGMENTS)
def test_catalog_assessment_matrix_has_exactly_two_items_per_dimension(
    packages,
    segment,
):
    assessment = packages[segment].assessment
    expected_items = EXPECTED_ASSESSMENT_MATRIX[segment]
    actual_items = {item.item_id: item for item in assessment.items}

    assert len(assessment.items) == 8
    assert set(actual_items) == set(expected_items)
    assert Counter(
        item.assessment_dimension for item in assessment.items
    ) == Counter(
        {dimension: 2 for dimension in REQUIRED_ASSESSMENT_DIMENSIONS}
    )
    assert sum(item.score for item in assessment.items) == 100
    for dimension in REQUIRED_ASSESSMENT_DIMENSIONS:
        assert sorted(
            item.score
            for item in assessment.items
            if item.assessment_dimension == dimension
        ) == [12, 13]

    for item_id, (
        expected_dimension,
        prompt_terms,
        expected_tags,
        expected_difficulty,
        expected_capability,
    ) in expected_items.items():
        item = actual_items[item_id]
        assert item.assessment_dimension == expected_dimension
        assert all(term in item.prompt for term in prompt_terms)
        assert item.knowledge_tags == expected_tags
        assert item.difficulty == expected_difficulty
        assert item.learner_segment == segment
        assert item.expected_capability == expected_capability


@pytest.mark.parametrize("segment", SEGMENTS)
def test_catalog_learning_path_has_exactly_five_persona_specific_nodes(
    packages,
    segment,
):
    path = packages[segment].learning_path

    assert len(path.nodes) == 5
    assert [
        (node.node_id, node.title) for node in path.nodes
    ] == EXPECTED_PATH_MATRIX[segment]
    assert path.nodes[-1].next_node_id is None

    if segment == "beginner":
        terminal = path.nodes[-1]
        assert terminal.node_id == "b-acceptance"
        assert terminal.title == "完成四问验收"
        assert "零基础收尾验收" in terminal.goal
        assert "四问验收表" in terminal.required_deliverable


def test_three_personas_have_structurally_different_learning_goals(packages):
    objectives = {
        tuple(package.handout.learning_objectives)
        for package in packages.values()
    }
    assert len(objectives) == 3
    assert "最小" in " ".join(packages["beginner"].handout.learning_objectives)
    assert "接口" in " ".join(
        packages["backend_developer"].handout.learning_objectives
    )
    assert "运营" in " ".join(
        packages["knowledge_operator"].handout.learning_objectives
    )


def test_three_personas_use_different_terminology_and_explanations(packages):
    explanations = {
        segment: " ".join(
            chapter.explanation for chapter in package.handout.chapters
        )
        for segment, package in packages.items()
    }

    assert "便签" in explanations["beginner"]
    assert "FastAPI" in explanations["backend_developer"]
    assert "文档准入" in explanations["knowledge_operator"]
    assert len({_normalized(value) for value in explanations.values()}) == 3


def test_three_personas_use_different_worked_examples(packages):
    examples = {
        tuple(chapter.worked_example for chapter in package.handout.chapters)
        for package in packages.values()
    }

    assert len(examples) == 3
    assert "校园" in " ".join(
        chapter.worked_example
        for chapter in packages["beginner"].handout.chapters
    )
    assert "/ask" in " ".join(
        chapter.worked_example
        for chapter in packages["backend_developer"].handout.chapters
    )
    assert "制度" in " ".join(
        chapter.worked_example
        for chapter in packages["knowledge_operator"].handout.chapters
    )


def test_three_personas_have_different_practice_deliverables_and_steps(packages):
    deliverables = {
        tuple(package.practice_guides[0].expected_deliverables)
        for package in packages.values()
    }
    step_sequences = {
        tuple(
            _normalized(step.title)
            for step in package.practice_guides[0].steps
        )
        for package in packages.values()
    }

    assert len(deliverables) == 3
    assert len(step_sequences) == 3
    assert "观察记录" in " ".join(
        packages["beginner"].practice_guides[0].expected_deliverables
    )
    assert "API" in " ".join(
        packages["backend_developer"].practice_guides[0].expected_deliverables
    )
    assert "验收" in " ".join(
        packages["knowledge_operator"].practice_guides[0].expected_deliverables
    )


def test_three_personas_have_different_assessment_prompts_and_capabilities(packages):
    prompt_sets = {
        segment: {
            _normalized(item.prompt) for item in package.assessment.items
        }
        for segment, package in packages.items()
    }
    capability_sets = {
        tuple(item.expected_capability for item in package.assessment.items)
        for package in packages.values()
    }

    assert not set.intersection(*prompt_sets.values())
    assert len(capability_sets) == 3
    assert any(
        "排查" in item.expected_capability
        for item in packages["backend_developer"].assessment.items
    )
    assert any(
        "验收" in item.expected_capability
        for item in packages["knowledge_operator"].assessment.items
    )


def test_three_personas_have_different_path_nodes_and_completion_artifacts(packages):
    path_titles = {
        tuple(_normalized(node.title) for node in package.learning_path.nodes)
        for package in packages.values()
    }
    path_deliverables = {
        tuple(node.required_deliverable for node in package.learning_path.nodes)
        for package in packages.values()
    }

    assert len(path_titles) == 3
    assert len(path_deliverables) == 3
    assert packages["beginner"].learning_path.nodes[-1].next_node_id is None
    assert packages["backend_developer"].learning_path.nodes[-1].title == "部署与交接"
    assert packages["knowledge_operator"].learning_path.nodes[-1].title == "运营复盘"


def test_rule_builder_uses_same_contract_and_honest_rule_source():
    package = build_rule_rag_package("backend_developer")

    assert package.handout.resource_source == "rule_fallback"
    assert package.sources.practice == "rule_fallback"
    assert all(
        item.resource_source == "rule_fallback"
        for item in package.assessment.items
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("RAG", True),
        ("检索增强生成", True),
        ("RAG knowledge-base Q&A", True),
        ("知识库问答服务", True),
        ("Python 基础", False),
        ("企业文档治理", False),
        (None, False),
    ],
)
def test_rag_topic_predicate_has_explicit_boundaries(value, expected):
    assert is_rag_topic(value) is expected


def test_rag_topic_predicate_checks_multiple_values_without_stringifying_objects():
    assert is_rag_topic("普通课程", "检索增强生成实践") is True
    assert is_rag_topic({"topic": "RAG"}) is False


def test_persona_resolution_precedence_is_deterministic_and_non_mutating():
    profile = SimpleNamespace(
        skill_tags=["Python", "FastAPI", "知识运营"],
        project_experience="负责后端 API 与文档治理",
        current_level="零基础",
        strong_points=["企业制度运营"],
    )
    original_tags = list(profile.skill_tags)

    assert (
        resolve_rag_learner_segment(profile, seed_key="knowledge_operator")
        == "knowledge_operator"
    )
    assert resolve_rag_learner_segment(profile) == "backend_developer"
    assert profile.skill_tags == original_tags


def test_persona_resolution_handles_operator_beginner_and_default():
    operator = {
        "skill_tags": ["知识库运营"],
        "project_experience": "负责制度文档准入、权限边界和内容验收",
        "current_level": "中级",
    }
    beginner = {
        "skill_tags": [],
        "project_experience": "暂无项目经验",
        "current_level": "零基础",
    }

    assert resolve_rag_learner_segment(operator) == "knowledge_operator"
    assert resolve_rag_learner_segment(beginner) == "beginner"
    assert resolve_rag_learner_segment(None) == "beginner"
    assert resolve_rag_learner_segment(None, seed_key="not-a-segment") == "beginner"
