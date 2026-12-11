from __future__ import annotations

from copy import deepcopy
import json

import pytest

from app.agents.course_planning_contract import (
    RAG_CHAPTER_ID_TEMPLATE,
    RAG_MODULE_ID_TEMPLATE,
    RAG_PLANNING_CONTRACT_VERSION,
    RAG_PLANNING_STRUCTURE_CONTRACT_BLOCK_MAX_UTF8_BYTES,
    RAG_PLANNING_STRUCTURE_MAX_CANONICAL_UTF8_BYTES,
    minimal_valid_rag_node,
    minimal_valid_rag_structure,
    rag_node_contract_bundle,
    rag_node_contract_projection,
    rag_node_envelope_issues,
    rag_node_provider_contract_issues,
    rag_structure_contract_bundle,
    rag_structure_contract_projection,
    rag_structure_envelope_issues,
    rag_structure_provider_contract_issues,
    render_planning_contract_block,
    validate_contract_projection,
)
from app.schemas.course_planning import (
    RagCoursePlanningChapter,
    RagCoursePlanningResponse,
)


SEGMENTS = ("beginner", "backend_developer", "knowledge_operator")


def _object(projection, name):
    return next(item for item in projection["objects"] if item["name"] == name)


def _fields(projection, name):
    return {item["name"]: item for item in _object(projection, name)["fields"]}


def _complete_json_value_lines(rendered: str) -> list[str]:
    keys: list[str] = []
    for line in rendered.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, (dict, list)):
            keys.append(key)
    return keys


def test_structure_contract_projection_matches_strict_pydantic_schema():
    projection = rag_structure_contract_projection()

    validate_contract_projection(
        projection,
        schema=RagCoursePlanningResponse.model_json_schema(),
    )
    assert projection["version"] == RAG_PLANNING_CONTRACT_VERSION
    assert {item["name"] for item in projection["objects"]} == {
        "TOP",
        "MODULE",
        "CHAPTER",
    }
    assert all(item["extra"] == "forbid" for item in projection["objects"])

    top = _fields(projection, "TOP")
    assert set(top) == {
        "course_title",
        "course_goal",
        "course_summary",
        "target_audience",
        "difficulty",
        "prerequisites",
        "modules",
        "estimated_total_hours",
        "difficulty_progression",
        "learning_path_summary",
        "confidence",
        "learner_segment",
        "source",
        "fallback_used",
    }
    assert top["prerequisites"]["schema"] == {
        "type": "array",
        "items": {"type": "string"},
    }
    assert top["modules"]["schema"]["minItems"] == 4
    assert top["modules"]["schema"]["maxItems"] == 4
    assert top["learner_segment"]["schema"]["enum"] == list(SEGMENTS)
    assert "enum" not in top["difficulty"]["schema"]

    module = _fields(projection, "MODULE")
    assert set(module) == {
        "module_index",
        "module_id",
        "module_title",
        "module_goal",
        "chapters",
    }
    assert module["chapters"]["schema"]["minItems"] == 2
    assert module["chapters"]["schema"]["maxItems"] == 2

    chapter = _fields(projection, "CHAPTER")
    assert chapter["estimated_minutes"]["schema"]["minimum"] == 1
    assert chapter["slide_requirements"]["schema"]["maxItems"] == 0
    assert chapter["knowledge_tags"]["schema"]["minItems"] == 1
    assert chapter["knowledge_tags"]["schema"]["maxItems"] == 8
    assert len(chapter["knowledge_tags"]["schema"]["items"]["enum"]) == 12
    assert all(field["provider_output_required"] is True for field in chapter.values())


def test_contract_parity_fails_closed_when_a_schema_field_is_missing():
    projection = deepcopy(rag_structure_contract_projection())
    top = _object(projection, "TOP")
    top["fields"] = [
        item for item in top["fields"] if item["name"] != "prerequisites"
    ]

    with pytest.raises(ValueError, match="drifted from schema: TOP"):
        validate_contract_projection(
            projection,
            schema=RagCoursePlanningResponse.model_json_schema(),
        )


def test_structure_provider_contract_requires_every_projected_field_before_defaults():
    candidate = minimal_valid_rag_structure("backend_developer")
    projection = rag_structure_contract_projection()

    for field_name in _fields(projection, "TOP"):
        invalid = deepcopy(candidate)
        invalid.pop(field_name)
        assert ((field_name,), "missing") in {
            (issue.field_path, issue.error_type)
            for issue in rag_structure_provider_contract_issues(
                invalid,
                learner_segment="backend_developer",
            )
        }

    for field_name in _fields(projection, "MODULE"):
        invalid = deepcopy(candidate)
        invalid["modules"][0].pop(field_name)
        assert (("modules", 0, field_name), "missing") in {
            (issue.field_path, issue.error_type)
            for issue in rag_structure_provider_contract_issues(
                invalid,
                learner_segment="backend_developer",
            )
        }

    for field_name in _fields(projection, "CHAPTER"):
        invalid = deepcopy(candidate)
        invalid["modules"][0]["chapters"][0].pop(field_name)
        assert (("modules", 0, "chapters", 0, field_name), "missing") in {
            (issue.field_path, issue.error_type)
            for issue in rag_structure_provider_contract_issues(
                invalid,
                learner_segment="backend_developer",
            )
        }


def test_structure_provider_contract_freezes_identity_segment_and_source_claims():
    candidate = minimal_valid_rag_structure("backend_developer")
    candidate["source"] = "fallback"
    candidate["fallback_used"] = True
    candidate["modules"][0]["module_index"] = 2
    candidate["modules"][0]["module_id"] = "arbitrary-module"
    candidate["modules"][0]["chapters"][0]["chapter_index"] = 2
    candidate["modules"][0]["chapters"][0]["chapter_id"] = "arbitrary-chapter"
    candidate["modules"][0]["chapters"][0]["learner_segment"] = "beginner"

    issues = {
        (issue.field_path, issue.error_type)
        for issue in rag_structure_provider_contract_issues(
            candidate,
            learner_segment="backend_developer",
        )
    }

    assert (("source",), "value_mismatch") in issues
    assert (("fallback_used",), "value_mismatch") in issues
    assert (("modules", 0, "module_index"), "value_mismatch") in issues
    assert (("modules", 0, "module_id"), "value_mismatch") in issues
    assert (
        ("modules", 0, "chapters", 0, "chapter_index"),
        "value_mismatch",
    ) in issues
    assert (
        ("modules", 0, "chapters", 0, "chapter_id"),
        "value_mismatch",
    ) in issues
    assert (
        ("modules", 0, "chapters", 0, "learner_segment"),
        "value_mismatch",
    ) in issues


def test_synthetic_live_repair_failure_matrix_is_stable():
    """Mirror only the safe 9+2 diagnostic shape, never Provider response text."""
    candidate = minimal_valid_rag_structure("backend_developer")
    candidate["learner_segment"] = "beginner"
    for module in candidate["modules"]:
        for chapter in module["chapters"]:
            chapter["learner_segment"] = "beginner"
    candidate["modules"][0]["chapters"][0]["lecture_note_requirements"] = [
        "x" * 13
    ]
    candidate["modules"][2]["chapters"][0]["key_points"] = ["x" * 13]

    issues = (
        *rag_structure_provider_contract_issues(
            candidate,
            learner_segment="backend_developer",
        ),
        *rag_structure_envelope_issues(candidate),
    )
    safe_matrix = {(issue.field_path, issue.error_type) for issue in issues}

    assert len(issues) == len(safe_matrix) == 11
    assert sum(error_type == "value_mismatch" for _, error_type in safe_matrix) == 9
    assert sum(error_type == "item_string_too_long" for _, error_type in safe_matrix) == 2
    assert (("learner_segment",), "value_mismatch") in safe_matrix
    assert (
        ("modules", 3, "chapters", 1, "learner_segment"),
        "value_mismatch",
    ) in safe_matrix
    assert (
        ("modules", 0, "chapters", 0, "lecture_note_requirements", 0),
        "item_string_too_long",
    ) in safe_matrix
    assert (
        ("modules", 2, "chapters", 0, "key_points", 0),
        "item_string_too_long",
    ) in safe_matrix


def test_node_provider_contract_requires_all_fields_and_current_identity():
    candidate = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    for field_name in _fields(rag_node_contract_projection(), "CHAPTER"):
        invalid = deepcopy(candidate)
        invalid.pop(field_name)
        assert ((field_name,), "missing") in {
            (issue.field_path, issue.error_type)
            for issue in rag_node_provider_contract_issues(
                invalid,
                learner_segment="backend_developer",
                expected_chapter_id=candidate["chapter_id"],
                chapter_index=1,
            )
        }

    drifted = {
        **candidate,
        "chapter_index": 2,
        "chapter_id": "different-node",
        "learner_segment": "beginner",
    }
    assert {
        (issue.field_path, issue.error_type)
        for issue in rag_node_provider_contract_issues(
            drifted,
            learner_segment="backend_developer",
            expected_chapter_id=candidate["chapter_id"],
            chapter_index=1,
        )
    } == {
        (("chapter_index",), "value_mismatch"),
        (("chapter_id",), "value_mismatch"),
        (("learner_segment",), "value_mismatch"),
    }


@pytest.mark.parametrize("learner_segment", SEGMENTS)
def test_minimal_complete_structure_example_strictly_validates(learner_segment):
    example = minimal_valid_rag_structure(learner_segment)
    projection = rag_structure_contract_projection()
    top_keys = set(_fields(projection, "TOP"))
    module_keys = set(_fields(projection, "MODULE"))
    chapter_keys = set(_fields(projection, "CHAPTER"))

    validated = RagCoursePlanningResponse.model_validate(example)
    assert set(example) == top_keys
    assert all(set(module) == module_keys for module in example["modules"])
    assert all(
        set(chapter) == chapter_keys
        for module in example["modules"]
        for chapter in module["chapters"]
    )
    assert len(validated.modules) == 4
    assert all(len(module.chapters) == 2 for module in validated.modules)
    assert all(
        chapter.slide_requirements == []
        for module in validated.modules
        for chapter in module.chapters
    )
    assert [module.module_id for module in validated.modules] == [
        RAG_MODULE_ID_TEMPLATE.format(module_index=index) for index in range(1, 5)
    ]
    assert {
        chapter.chapter_id
        for module in validated.modules
        for chapter in module.chapters
    } == {
        RAG_CHAPTER_ID_TEMPLATE.format(
            module_index=module_index,
            chapter_index=chapter_index,
        )
        for module_index in range(1, 5)
        for chapter_index in range(1, 3)
    }


@pytest.mark.parametrize("learner_segment", SEGMENTS)
def test_structure_and_node_bundles_share_version_and_strict_examples(
    learner_segment,
):
    structure = rag_structure_contract_bundle(learner_segment)
    node = rag_node_contract_bundle(
        learner_segment,
        module_index=2,
        chapter_index=1,
    )

    assert structure.version == node.version == RAG_PLANNING_CONTRACT_VERSION
    assert structure.version == "phase4.rag.planning.contract.v3"
    assert structure.contract_sha256 == rag_structure_contract_bundle(
        learner_segment
    ).contract_sha256
    assert len(structure.contract_sha256) == 64
    assert "Every listed property must be emitted" in structure.compact_spec
    assert "modules:array<MODULE>[minItems=4,maxItems=4]" in structure.compact_spec
    assert "slide_requirements:array<string>[maxItems=0]" in node.compact_spec
    assert structure.minimal_example.startswith("{")
    assert node.minimal_example.startswith("{")
    RagCoursePlanningChapter.model_validate(
        minimal_valid_rag_node(
            learner_segment,
            module_index=2,
            chapter_index=1,
        )
    )


@pytest.mark.parametrize("learner_segment", SEGMENTS)
def test_contract_v3_pins_canonical_identity_literals_and_copy_paths(
    learner_segment,
):
    structure = rag_structure_contract_bundle(learner_segment)
    node = rag_node_contract_bundle(
        learner_segment,
        module_index=2,
        chapter_index=1,
    )

    assert structure.identity_literals == {
        "fallback_used": False,
        "learner_segment": learner_segment,
        "source": "llm",
    }
    assert structure.identity_copy_paths == {
        "fallback_used": ["TOP.fallback_used"],
        "learner_segment": [
            "TOP.learner_segment",
            "MODULE[*].CHAPTER[*].learner_segment",
        ],
        "source": ["TOP.source"],
    }
    assert node.identity_literals == {
        "chapter_id": "rag-chapter-2-1",
        "chapter_index": 1,
        "learner_segment": learner_segment,
        "slide_requirements": [],
    }

    rendered = render_planning_contract_block(structure)
    expected_learner_rule = (
        f'learner_segment="{learner_segment}"->TOP.learner_segment,'
        "MODULE[*].CHAPTER[*].learner_segment"
    )
    assert "IDENTITY_RULES=" in rendered
    assert expected_learner_rule in rendered
    assert "source=\"llm\"->TOP.source" in rendered
    assert "fallback_used=false->TOP.fallback_used" in rendered
    assert "IDENTITY_LITERALS=" not in rendered
    assert "IDENTITY_COPY_PATHS=" not in rendered


def test_contract_v3_sha_changes_with_requested_learner_identity():
    hashes = {
        rag_structure_contract_bundle(segment).contract_sha256
        for segment in SEGMENTS
    }

    assert len(hashes) == len(SEGMENTS)


@pytest.mark.parametrize("learner_segment", SEGMENTS)
def test_contract_v3_keeps_safe_actions_internal_and_out_of_provider_core(
    learner_segment,
):
    structure = rag_structure_contract_bundle(learner_segment)
    rendered = render_planning_contract_block(structure)

    assert {
        "extra_forbidden",
        "item_string_too_long",
        "missing",
        "string_too_long",
        "structure_output_too_large",
        "too_few_items",
        "too_many_items",
        "truncation",
        "value_mismatch",
    } == set(structure.correction_actions)
    assert "IDENTITY_RULES" in structure.correction_actions["value_mismatch"]
    assert "copy-exact" in structure.correction_actions["value_mismatch"]
    assert "LIMITS" in structure.correction_actions["item_string_too_long"]
    assert max(len(value) for value in structure.correction_actions.values()) <= 120
    assert "CORRECTION_ACTIONS=" not in rendered
    assert _complete_json_value_lines(rendered) == ["MINIMAL_VALID_EXAMPLE"]


def test_node_contract_v3_uses_node_specific_size_correction_action():
    node = rag_node_contract_bundle(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )

    assert "node_output_too_large" in node.correction_actions
    assert "structure_output_too_large" not in node.correction_actions


@pytest.mark.parametrize("learner_segment", SEGMENTS)
def test_structure_contract_freezes_compact_length_envelope(learner_segment):
    bundle = rag_structure_contract_bundle(learner_segment)
    rendered = render_planning_contract_block(bundle)
    example = json.loads(bundle.minimal_example)

    assert RAG_PLANNING_STRUCTURE_MAX_CANONICAL_UTF8_BYTES == 5000
    assert len(bundle.minimal_example.encode("utf-8")) <= 5000
    assert len(rendered.encode("utf-8")) <= (
        RAG_PLANNING_STRUCTURE_CONTRACT_BLOCK_MAX_UTF8_BYTES
    )
    assert RAG_PLANNING_STRUCTURE_CONTRACT_BLOCK_MAX_UTF8_BYTES == 8625
    assert "LIMITS=canonical_utf8<=5000" in rendered
    assert "TOP.str<=course_title:24" in rendered
    assert "CHAPTER.list=key_points:1..1:item<=12" in rendered
    assert "compact course skeleton" in rendered
    assert "STRUCTURE_ENVELOPE=" not in rendered
    assert _complete_json_value_lines(rendered) == ["MINIMAL_VALID_EXAMPLE"]
    assert bundle.contract_sha256_material["structure_envelope"] == {
        "max_canonical_utf8_bytes": 5000,
        "top": {
            "string_max_characters": {
                "course_title": 24,
                "course_goal": 48,
                "course_summary": 64,
                "target_audience": 24,
                "difficulty": 16,
                "difficulty_progression": 32,
                "learning_path_summary": 48,
            },
            "list_limits": {
                "prerequisites": {
                    "minimum": 0,
                    "maximum": 2,
                    "item_max_characters": 16,
                }
            },
        },
        "module": {
            "string_max_characters": {
                "module_title": 16,
                "module_goal": 32,
            },
            "list_limits": {},
        },
        "chapter": {
            "string_max_characters": {
                "chapter_title": 24,
                "chapter_goal": 24,
                "difficulty": 16,
                "expected_deliverable": 16,
            },
            "list_limits": {
                "key_points": {
                    "minimum": 1,
                    "maximum": 1,
                    "item_max_characters": 12,
                },
                "lecture_note_requirements": {
                    "minimum": 1,
                    "maximum": 1,
                    "item_max_characters": 12,
                },
                "slide_requirements": {"minimum": 0, "maximum": 0},
                "hands_on_requirements": {
                    "minimum": 1,
                    "maximum": 1,
                    "item_max_characters": 12,
                },
                "tiered_practice_requirements": {
                    "minimum": 1,
                    "maximum": 1,
                    "item_max_characters": 12,
                },
                "quiz_requirements": {
                    "minimum": 1,
                    "maximum": 1,
                    "item_max_characters": 12,
                },
                "acceptance_criteria": {
                    "minimum": 1,
                    "maximum": 1,
                    "item_max_characters": 12,
                },
                "knowledge_tags": {"minimum": 1, "maximum": 2},
            },
        },
    }
    assert rag_structure_envelope_issues(example) == ()
    RagCoursePlanningResponse.model_validate(example)


@pytest.mark.parametrize(
    ("mutate", "expected_path", "expected_type"),
    [
        (
            lambda value: value.__setitem__("course_title", "x" * 25),
            ("course_title",),
            "string_too_long",
        ),
        (
            lambda value: value["modules"][0].__setitem__("module_title", "x" * 17),
            ("modules", 0, "module_title"),
            "string_too_long",
        ),
        (
            lambda value: value["modules"][0]["chapters"][0].__setitem__(
                "key_points", ["a", "b"]
            ),
            ("modules", 0, "chapters", 0, "key_points"),
            "too_many_items",
        ),
        (
            lambda value: value["modules"][0]["chapters"][0].__setitem__(
                "acceptance_criteria", []
            ),
            ("modules", 0, "chapters", 0, "acceptance_criteria"),
            "too_few_items",
        ),
        (
            lambda value: value.__setitem__("course_summary", "x" * 5001),
            (),
            "structure_output_too_large",
        ),
    ],
)
def test_structure_envelope_reports_safe_precise_issues_without_mutation(
    mutate,
    expected_path,
    expected_type,
):
    structure = minimal_valid_rag_structure("backend_developer")
    mutate(structure)
    original = deepcopy(structure)

    issues = rag_structure_envelope_issues(structure)

    assert (expected_path, expected_type) in {
        (issue.field_path, issue.error_type) for issue in issues
    }
    assert structure == original


def test_node_projection_matches_strict_chapter_schema():
    projection = rag_node_contract_projection()

    validate_contract_projection(
        projection,
        schema=RagCoursePlanningChapter.model_json_schema(),
    )
    assert [item["name"] for item in projection["objects"]] == ["CHAPTER"]


@pytest.mark.parametrize("learner_segment", SEGMENTS)
def test_node_contract_freezes_compact_length_envelope(learner_segment):
    bundle = rag_node_contract_bundle(
        learner_segment,
        module_index=4,
        chapter_index=2,
    )
    rendered = render_planning_contract_block(bundle)

    assert len(bundle.minimal_example.encode("utf-8")) <= 1900
    assert "LIMITS=canonical_utf8<=1900" in rendered
    assert "CHAPTER.str<=chapter_title:24" in rendered
    assert "CHAPTER.list=key_points:1..4:item<=16" in rendered
    assert "current-node JSON object" in rendered
    assert "course outline" in rendered
    assert "NODE_ENVELOPE=" not in rendered
    assert _complete_json_value_lines(rendered) == ["MINIMAL_VALID_EXAMPLE"]
    assert bundle.contract_sha256_material["node_envelope"] == {
        "max_canonical_utf8_bytes": 1900,
        "string_max_characters": {
            "chapter_title": 24,
            "chapter_goal": 48,
            "difficulty": 12,
            "expected_deliverable": 32,
        },
        "list_limits": {
            "key_points": {
                "minimum": 1,
                "maximum": 4,
                "item_max_characters": 16,
            },
            "lecture_note_requirements": {
                "minimum": 1,
                "maximum": 2,
                "item_max_characters": 20,
            },
            "slide_requirements": {"minimum": 0, "maximum": 0},
            "hands_on_requirements": {
                "minimum": 1,
                "maximum": 2,
                "item_max_characters": 20,
            },
            "tiered_practice_requirements": {
                "minimum": 1,
                "maximum": 3,
                "item_max_characters": 24,
            },
            "quiz_requirements": {
                "minimum": 1,
                "maximum": 2,
                "item_max_characters": 20,
            },
            "acceptance_criteria": {
                "minimum": 1,
                "maximum": 2,
                "item_max_characters": 20,
            },
            "knowledge_tags": {"minimum": 1, "maximum": 8},
        },
        "recommended_list_maximum": {"knowledge_tags": 4},
    }


def test_node_contract_minimal_example_preserves_supplied_chapter_identity():
    bundle = rag_node_contract_bundle(
        "backend_developer",
        module_index=1,
        chapter_index=1,
        chapter_id="catalog-chapter-id",
    )

    example = RagCoursePlanningChapter.model_validate_json(bundle.minimal_example)
    assert example.chapter_id == "catalog-chapter-id"
    assert "chapter_id:preserve supplied chapter_id" in bundle.compact_spec


@pytest.mark.parametrize(
    ("field", "value", "expected_path", "expected_type"),
    [
        ("chapter_title", "x" * 25, ("chapter_title",), "string_too_long"),
        ("key_points", ["a", "b", "c", "d", "e"], ("key_points",), "too_many_items"),
        ("key_points", ["x" * 17], ("key_points", 0), "item_string_too_long"),
        ("acceptance_criteria", [], ("acceptance_criteria",), "too_few_items"),
    ],
)
def test_node_envelope_reports_safe_precise_issues_without_mutation(
    field,
    value,
    expected_path,
    expected_type,
):
    node = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    node[field] = value
    original = deepcopy(node)

    issues = rag_node_envelope_issues(node)

    assert (expected_path, expected_type) in {
        (issue.field_path, issue.error_type) for issue in issues
    }
    assert node == original
