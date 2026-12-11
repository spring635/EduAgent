from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping, Sequence, cast

from app.schemas.course_planning import (
    RagCoursePlanningChapter,
    RagCoursePlanningResponse,
)
from app.schemas.personalized_rag import LearnerSegment


RAG_PLANNING_CONTRACT_VERSION = "phase4.rag.planning.contract.v3"
RAG_MODULE_ID_TEMPLATE = "rag-module-{module_index}"
RAG_CHAPTER_ID_TEMPLATE = "rag-chapter-{module_index}-{chapter_index}"
RAG_PLANNING_STRUCTURE_MAX_CANONICAL_UTF8_BYTES = 5000
RAG_PLANNING_NODE_MAX_CANONICAL_UTF8_BYTES = 1900
RAG_PLANNING_STRUCTURE_CONTRACT_BLOCK_MAX_UTF8_BYTES = 8625

_STRUCTURE_SCHEMA_NAME = "TOP"
_MODULE_SCHEMA_NAME = "MODULE"
_CHAPTER_SCHEMA_NAME = "CHAPTER"


@dataclass(frozen=True)
class PlanningContractBundle:
    version: str
    response_kind: str
    compact_spec: str
    minimal_example: str
    identity_literals: dict[str, Any]
    identity_copy_paths: dict[str, list[str]]
    correction_actions: dict[str, str]
    contract_sha256_material: dict[str, Any]

    @property
    def contract_sha256(self) -> str:
        return hashlib.sha256(
            _canonical_json(self.contract_sha256_material).encode("utf-8")
        ).hexdigest()


@dataclass(frozen=True)
class PlanningContractIssue:
    field_path: tuple[str | int, ...]
    error_type: str


def rag_structure_contract_bundle(
    learner_segment: LearnerSegment,
) -> PlanningContractBundle:
    projection = rag_structure_contract_projection()
    example = minimal_valid_rag_structure(learner_segment)
    identity_literals = _structure_identity_literals(learner_segment)
    identity_copy_paths = _structure_identity_copy_paths()
    correction_actions = _correction_actions(response_kind="structure")
    return PlanningContractBundle(
        version=RAG_PLANNING_CONTRACT_VERSION,
        response_kind="structure",
        compact_spec=_render_contract_projection(projection),
        minimal_example=_canonical_json(example),
        identity_literals=identity_literals,
        identity_copy_paths=identity_copy_paths,
        correction_actions=correction_actions,
        contract_sha256_material={
            "version": RAG_PLANNING_CONTRACT_VERSION,
            "response_kind": "structure",
            "projection": projection,
            "id_policy": _id_policy(),
            "identity_literals": identity_literals,
            "identity_copy_paths": identity_copy_paths,
            "correction_actions": correction_actions,
            "structure_envelope": _structure_envelope(),
            "minimal_example": example,
        },
    )


def rag_node_contract_bundle(
    learner_segment: LearnerSegment,
    *,
    module_index: int,
    chapter_index: int,
    chapter_id: str | None = None,
) -> PlanningContractBundle:
    projection = rag_node_contract_projection()
    example = minimal_valid_rag_node(
        learner_segment,
        module_index=module_index,
        chapter_index=chapter_index,
    )
    if chapter_id is not None:
        example = RagCoursePlanningChapter.model_validate(
            {**example, "chapter_id": chapter_id}
        ).model_dump(mode="json")
    identity_literals = _node_identity_literals(example)
    identity_copy_paths = _node_identity_copy_paths()
    correction_actions = _correction_actions(response_kind="node")
    return PlanningContractBundle(
        version=RAG_PLANNING_CONTRACT_VERSION,
        response_kind="node",
        compact_spec=_render_contract_projection(projection),
        minimal_example=_canonical_json(example),
        identity_literals=identity_literals,
        identity_copy_paths=identity_copy_paths,
        correction_actions=correction_actions,
        contract_sha256_material={
            "version": RAG_PLANNING_CONTRACT_VERSION,
            "response_kind": "node",
            "projection": projection,
            "id_policy": _node_id_policy(),
            "identity_literals": identity_literals,
            "identity_copy_paths": identity_copy_paths,
            "correction_actions": correction_actions,
            "node_envelope": _node_envelope(),
            "minimal_example": example,
        },
    )


def render_planning_contract_block(bundle: PlanningContractBundle) -> str:
    if bundle.response_kind == "structure":
        authoring_rules = (
            "OUTPUT exactly one complete compact course skeleton JSON object only; no "
            "prose, Markdown, code fence, prefix, or suffix. Emit every compact-contract "
            "property and no unlisted property. Use exactly four MODULE values and exactly "
            "two CHAPTER values per MODULE. Start from MINIMAL_VALID_EXAMPLE, preserve "
            "IDENTITY_RULES byte-for-byte, customize only short teaching text, and keep "
            "every slide_requirements=[]. Later node requests author richer content. Do not "
            "emit chunk_id, citations, evidence, grounding, knowledge_insufficient, metadata, "
            "or PPT fields."
        )
    elif bundle.response_kind == "node":
        authoring_rules = (
            "OUTPUT exactly one complete current-node JSON object only; no prose, Markdown, "
            "code fence, prefix, suffix, course outline, module object, or unrelated node. "
            "Emit every compact-contract property and no unlisted property. Start from "
            "MINIMAL_VALID_EXAMPLE, preserve IDENTITY_RULES byte-for-byte, and keep "
            "slide_requirements=[]. Do not emit source, fallback_used, chunk_id, citations, "
            "evidence, grounding, metadata, or PPT fields."
        )
    else:  # pragma: no cover - construction invariant
        raise ValueError("unsupported planning contract response kind")
    lines = [
        f"CONTRACT_VERSION={bundle.version}",
        f"CONTRACT_SHA256={bundle.contract_sha256}",
        f"RESPONSE_KIND={bundle.response_kind}",
        bundle.compact_spec,
        "IDENTITY_RULES=" + _render_identity_rules(bundle),
    ]
    if bundle.response_kind == "structure":
        lines.append("LIMITS=" + _render_envelope_limits(_structure_envelope()))
    elif bundle.response_kind == "node":
        lines.append(
            "LIMITS="
            + _render_envelope_limits(
                _node_envelope(),
                direct_scope="CHAPTER",
            )
        )
    lines.extend(
        [
            "AUTHORING_RULES=" + authoring_rules,
            "MINIMAL_VALID_EXAMPLE=" + bundle.minimal_example,
        ]
    )
    rendered = "\n".join(lines)
    if (
        bundle.response_kind == "structure"
        and len(rendered.encode("utf-8"))
        > RAG_PLANNING_STRUCTURE_CONTRACT_BLOCK_MAX_UTF8_BYTES
    ):
        raise ValueError("planning structure contract block exceeds frozen size")
    return rendered


def _render_identity_rules(bundle: PlanningContractBundle) -> str:
    rules: list[str] = []
    for field_name in sorted(bundle.identity_literals):
        copy_paths = bundle.identity_copy_paths.get(field_name)
        if not copy_paths:
            raise ValueError("planning identity copy path is missing")
        rules.append(
            f"{field_name}={_canonical_json(bundle.identity_literals[field_name])}"
            f"->{','.join(copy_paths)}"
        )
    raw_policy = bundle.contract_sha256_material.get("id_policy")
    if not isinstance(raw_policy, Mapping):
        raise ValueError("planning identity policy is missing")
    policy = ",".join(f"{key}={value}" for key, value in raw_policy.items())
    return "copy-exact;" + ";".join(rules) + ";ID_POLICY=" + policy


def _render_envelope_limits(
    envelope: Mapping[str, Any],
    *,
    direct_scope: str | None = None,
) -> str:
    maximum_bytes = envelope.get("max_canonical_utf8_bytes")
    if type(maximum_bytes) is not int:
        raise ValueError("planning envelope byte limit is invalid")
    rendered = [f"canonical_utf8<={maximum_bytes}"]
    if direct_scope is not None:
        rendered.extend(_render_scope_limits(direct_scope, envelope))
    else:
        for scope_name in ("top", "module", "chapter"):
            raw_scope = envelope.get(scope_name)
            if not isinstance(raw_scope, Mapping):
                raise ValueError("planning envelope scope is invalid")
            rendered.extend(_render_scope_limits(scope_name.upper(), raw_scope))
    recommended = envelope.get("recommended_list_maximum")
    if isinstance(recommended, Mapping) and recommended:
        rendered.append(
            "recommended_list_max="
            + ",".join(f"{key}:{value}" for key, value in recommended.items())
        )
    return ";".join(rendered)


def _render_scope_limits(scope_name: str, scope: Mapping[str, Any]) -> list[str]:
    rendered: list[str] = []
    string_limits = scope.get("string_max_characters")
    if isinstance(string_limits, Mapping) and string_limits:
        rendered.append(
            f"{scope_name}.str<="
            + ",".join(f"{key}:{value}" for key, value in string_limits.items())
        )
    list_limits = scope.get("list_limits")
    if isinstance(list_limits, Mapping) and list_limits:
        values: list[str] = []
        for field_name, raw_limit in list_limits.items():
            if not isinstance(raw_limit, Mapping):
                raise ValueError("planning list limit is invalid")
            item = (
                f"{field_name}:{raw_limit.get('minimum', 0)}"
                f"..{raw_limit.get('maximum', 0)}"
            )
            if "item_max_characters" in raw_limit:
                item += f":item<={raw_limit['item_max_characters']}"
            values.append(item)
        rendered.append(f"{scope_name}.list=" + ",".join(values))
    return rendered


def rag_structure_contract_projection() -> dict[str, Any]:
    schema = RagCoursePlanningResponse.model_json_schema(mode="validation")
    definitions = _schema_definitions(schema)
    module_schema = definitions["RagCoursePlanningModule"]
    chapter_schema = definitions["RagCoursePlanningChapter"]
    return {
        "version": RAG_PLANNING_CONTRACT_VERSION,
        "objects": [
            _object_projection(_STRUCTURE_SCHEMA_NAME, schema),
            _object_projection(_MODULE_SCHEMA_NAME, module_schema),
            _object_projection(_CHAPTER_SCHEMA_NAME, chapter_schema),
        ],
        "id_policy": _id_policy(),
    }


def rag_node_contract_projection() -> dict[str, Any]:
    schema = RagCoursePlanningChapter.model_json_schema(mode="validation")
    return {
        "version": RAG_PLANNING_CONTRACT_VERSION,
        "objects": [_object_projection(_CHAPTER_SCHEMA_NAME, schema)],
        "id_policy": _node_id_policy(),
    }


def rag_structure_provider_contract_issues(
    value: Any,
    *,
    learner_segment: LearnerSegment,
) -> tuple[PlanningContractIssue, ...]:
    """Validate fields that the Provider must emit before model defaults apply."""
    if not isinstance(value, Mapping):
        return ()
    projection = rag_structure_contract_projection()
    issues: list[PlanningContractIssue] = []
    issues.extend(
        _missing_provider_field_issues(
            value,
            field_names=_provider_output_field_names(projection, _STRUCTURE_SCHEMA_NAME),
            path=(),
        )
    )
    _append_value_mismatch(
        issues,
        value,
        field_name="learner_segment",
        expected=learner_segment,
        path=(),
    )
    _append_value_mismatch(
        issues,
        value,
        field_name="source",
        expected="llm",
        path=(),
    )
    if "fallback_used" in value and value["fallback_used"] is not False:
        issues.append(
            PlanningContractIssue(
                field_path=("fallback_used",),
                error_type="value_mismatch",
            )
        )

    modules = value.get("modules")
    if not isinstance(modules, Sequence) or isinstance(modules, (str, bytes)):
        return tuple(issues)
    module_fields = _provider_output_field_names(projection, _MODULE_SCHEMA_NAME)
    chapter_fields = _provider_output_field_names(projection, _CHAPTER_SCHEMA_NAME)
    for module_offset, module in enumerate(modules):
        if not isinstance(module, Mapping):
            continue
        module_path = ("modules", module_offset)
        issues.extend(
            _missing_provider_field_issues(
                module,
                field_names=module_fields,
                path=module_path,
            )
        )
        module_index = module_offset + 1
        _append_value_mismatch(
            issues,
            module,
            field_name="module_index",
            expected=module_index,
            path=module_path,
            exact_integer=True,
        )
        _append_value_mismatch(
            issues,
            module,
            field_name="module_id",
            expected=RAG_MODULE_ID_TEMPLATE.format(module_index=module_index),
            path=module_path,
        )
        chapters = module.get("chapters")
        if not isinstance(chapters, Sequence) or isinstance(chapters, (str, bytes)):
            continue
        for chapter_offset, chapter in enumerate(chapters):
            if not isinstance(chapter, Mapping):
                continue
            chapter_path = (*module_path, "chapters", chapter_offset)
            issues.extend(
                _missing_provider_field_issues(
                    chapter,
                    field_names=chapter_fields,
                    path=chapter_path,
                )
            )
            chapter_index = chapter_offset + 1
            _append_value_mismatch(
                issues,
                chapter,
                field_name="chapter_index",
                expected=chapter_index,
                path=chapter_path,
                exact_integer=True,
            )
            _append_value_mismatch(
                issues,
                chapter,
                field_name="chapter_id",
                expected=RAG_CHAPTER_ID_TEMPLATE.format(
                    module_index=module_index,
                    chapter_index=chapter_index,
                ),
                path=chapter_path,
            )
            _append_value_mismatch(
                issues,
                chapter,
                field_name="learner_segment",
                expected=learner_segment,
                path=chapter_path,
            )
    return tuple(issues)


def rag_node_provider_contract_issues(
    value: Any,
    *,
    learner_segment: LearnerSegment,
    expected_chapter_id: str,
    chapter_index: int,
) -> tuple[PlanningContractIssue, ...]:
    """Validate an authored node before defaults can hide Provider omissions."""
    if not isinstance(value, Mapping):
        return ()
    projection = rag_node_contract_projection()
    issues = list(
        _missing_provider_field_issues(
            value,
            field_names=_provider_output_field_names(
                projection,
                _CHAPTER_SCHEMA_NAME,
            ),
            path=(),
        )
    )
    _append_value_mismatch(
        issues,
        value,
        field_name="chapter_index",
        expected=chapter_index,
        path=(),
        exact_integer=True,
    )
    _append_value_mismatch(
        issues,
        value,
        field_name="chapter_id",
        expected=expected_chapter_id,
        path=(),
    )
    _append_value_mismatch(
        issues,
        value,
        field_name="learner_segment",
        expected=learner_segment,
        path=(),
    )
    return tuple(issues)


def rag_node_envelope_issues(
    node: Mapping[str, Any],
) -> tuple[PlanningContractIssue, ...]:
    envelope = _node_envelope()
    issues = list(_object_envelope_issues(node, envelope=envelope, path=()))
    if len(_canonical_json(node).encode("utf-8")) > cast(
        int,
        envelope["max_canonical_utf8_bytes"],
    ):
        issues.append(
            PlanningContractIssue(
                field_path=(),
                error_type="node_output_too_large",
            )
        )
    return tuple(issues)


def rag_structure_envelope_issues(
    structure: Mapping[str, Any],
) -> tuple[PlanningContractIssue, ...]:
    envelope = _structure_envelope()
    issues = list(
        _object_envelope_issues(
            structure,
            envelope=cast(Mapping[str, Any], envelope["top"]),
            path=(),
        )
    )
    modules = structure.get("modules")
    if isinstance(modules, Sequence) and not isinstance(modules, (str, bytes)):
        for module_index, module in enumerate(modules):
            if not isinstance(module, Mapping):
                continue
            module_path = ("modules", module_index)
            issues.extend(
                _object_envelope_issues(
                    module,
                    envelope=cast(Mapping[str, Any], envelope["module"]),
                    path=module_path,
                )
            )
            chapters = module.get("chapters")
            if not isinstance(chapters, Sequence) or isinstance(chapters, (str, bytes)):
                continue
            for chapter_index, chapter in enumerate(chapters):
                if not isinstance(chapter, Mapping):
                    continue
                issues.extend(
                    _object_envelope_issues(
                        chapter,
                        envelope=cast(Mapping[str, Any], envelope["chapter"]),
                        path=(*module_path, "chapters", chapter_index),
                    )
                )
    if len(_canonical_json(structure).encode("utf-8")) > cast(
        int,
        envelope["max_canonical_utf8_bytes"],
    ):
        issues.append(
            PlanningContractIssue(
                field_path=(),
                error_type="structure_output_too_large",
            )
        )
    return tuple(issues)


def validate_contract_projection(
    projection: Mapping[str, Any],
    *,
    schema: Mapping[str, Any],
) -> None:
    objects = projection.get("objects")
    if not isinstance(objects, Sequence) or isinstance(objects, (str, bytes)):
        raise ValueError("planning contract objects are missing")
    projected = {
        str(item.get("name")): item
        for item in objects
        if isinstance(item, Mapping) and item.get("name")
    }
    definitions = _schema_definitions(schema)
    if set(projected) == {_CHAPTER_SCHEMA_NAME} and not definitions:
        expected = {_CHAPTER_SCHEMA_NAME: schema}
    else:
        expected = {
            _STRUCTURE_SCHEMA_NAME: schema,
            _MODULE_SCHEMA_NAME: definitions.get("RagCoursePlanningModule"),
            _CHAPTER_SCHEMA_NAME: definitions.get("RagCoursePlanningChapter"),
        }
    expected = {key: value for key, value in expected.items() if isinstance(value, Mapping)}
    if set(projected) != set(expected):
        raise ValueError("planning contract object set drifted from schema")
    for name, object_schema in expected.items():
        expected_projection = _object_projection(name, object_schema)
        if projected[name] != expected_projection:
            raise ValueError(f"planning contract object drifted from schema: {name}")


def minimal_valid_rag_structure(
    learner_segment: LearnerSegment,
) -> dict[str, Any]:
    difficulty = _difficulty_for_segment(learner_segment)
    modules: list[dict[str, Any]] = []
    for module_index in range(1, 5):
        chapters = [
            _minimal_chapter(
                learner_segment,
                module_index=module_index,
                chapter_index=chapter_index,
                difficulty=difficulty,
            )
            for chapter_index in range(1, 3)
        ]
        modules.append(
            {
                "module_index": module_index,
                "module_id": RAG_MODULE_ID_TEMPLATE.format(module_index=module_index),
                "module_title": f"Module {module_index}",
                "module_goal": "Deliver outcome",
                "chapters": chapters,
            }
        )
    candidate = {
        "course_title": "RAG build",
        "course_goal": "Build a grounded RAG service",
        "course_summary": "Plan retrieval, generation, citation, and evaluation.",
        "target_audience": learner_segment,
        "difficulty": difficulty,
        "prerequisites": ["Python"],
        "modules": modules,
        "estimated_total_hours": 6.0,
        "difficulty_progression": "Concept to delivery",
        "learning_path_summary": "Complete four delivery modules",
        "confidence": 0.8,
        "learner_segment": learner_segment,
        "source": "llm",
        "fallback_used": False,
    }
    return RagCoursePlanningResponse.model_validate(candidate).model_dump(mode="json")


def minimal_valid_rag_node(
    learner_segment: LearnerSegment,
    *,
    module_index: int,
    chapter_index: int,
) -> dict[str, Any]:
    candidate = _minimal_chapter(
        learner_segment,
        module_index=module_index,
        chapter_index=chapter_index,
        difficulty=_difficulty_for_segment(learner_segment),
    )
    return RagCoursePlanningChapter.model_validate(candidate).model_dump(mode="json")


def _minimal_chapter(
    learner_segment: LearnerSegment,
    *,
    module_index: int,
    chapter_index: int,
    difficulty: str,
) -> dict[str, Any]:
    chapter_id = RAG_CHAPTER_ID_TEMPLATE.format(
        module_index=module_index,
        chapter_index=chapter_index,
    )
    return {
        "chapter_index": chapter_index,
        "chapter_id": chapter_id,
        "chapter_title": f"C{module_index}{chapter_index}",
        "chapter_goal": "Plan outcome",
        "key_points": ["RAG"],
        "estimated_minutes": 30,
        "difficulty": difficulty,
        "lecture_note_requirements": ["Explain"],
        "slide_requirements": [],
        "hands_on_requirements": ["Build"],
        "tiered_practice_requirements": ["Practice"],
        "quiz_requirements": ["Check"],
        "expected_deliverable": "Artifact",
        "acceptance_criteria": ["Artifact"],
        "learner_segment": learner_segment,
        "knowledge_tags": ["rag_overview"],
    }


def _object_projection(name: str, schema: Mapping[str, Any]) -> dict[str, Any]:
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        raise ValueError(f"planning schema object has no properties: {name}")
    required = {
        str(item)
        for item in cast(Sequence[Any], schema.get("required") or ())
    }
    fields: list[dict[str, Any]] = []
    for field_name, raw_field_schema in properties.items():
        if not isinstance(raw_field_schema, Mapping):
            raise ValueError(f"planning schema field is invalid: {field_name}")
        fields.append(
            {
                "name": str(field_name),
                "schema_required": str(field_name) in required,
                "provider_output_required": True,
                "schema": _field_projection(raw_field_schema),
            }
        )
    return {
        "name": name,
        "extra": "forbid" if schema.get("additionalProperties") is False else "allow",
        "fields": fields,
    }


def _provider_output_field_names(
    projection: Mapping[str, Any],
    object_name: str,
) -> tuple[str, ...]:
    objects = projection.get("objects")
    if not isinstance(objects, Sequence) or isinstance(objects, (str, bytes)):
        raise ValueError("planning contract objects are invalid")
    for item in objects:
        if not isinstance(item, Mapping) or item.get("name") != object_name:
            continue
        fields = item.get("fields")
        if not isinstance(fields, Sequence) or isinstance(fields, (str, bytes)):
            raise ValueError("planning contract fields are invalid")
        return tuple(
            str(field["name"])
            for field in fields
            if isinstance(field, Mapping)
            and field.get("provider_output_required") is True
        )
    raise ValueError(f"planning contract object is missing: {object_name}")


def _missing_provider_field_issues(
    value: Mapping[str, Any],
    *,
    field_names: Sequence[str],
    path: tuple[str | int, ...],
) -> tuple[PlanningContractIssue, ...]:
    return tuple(
        PlanningContractIssue(
            field_path=(*path, field_name),
            error_type="missing",
        )
        for field_name in field_names
        if field_name not in value
    )


def _append_value_mismatch(
    issues: list[PlanningContractIssue],
    value: Mapping[str, Any],
    *,
    field_name: str,
    expected: Any,
    path: tuple[str | int, ...],
    exact_integer: bool = False,
) -> None:
    if field_name not in value:
        return
    actual = value[field_name]
    mismatch = (
        type(actual) is not int or actual != expected
        if exact_integer
        else actual != expected
    )
    if mismatch:
        issues.append(
            PlanningContractIssue(
                field_path=(*path, field_name),
                error_type="value_mismatch",
            )
        )


def _object_envelope_issues(
    value: Mapping[str, Any],
    *,
    envelope: Mapping[str, Any],
    path: tuple[str | int, ...],
) -> tuple[PlanningContractIssue, ...]:
    issues: list[PlanningContractIssue] = []
    string_limits = cast(
        Mapping[str, int],
        envelope.get("string_max_characters") or {},
    )
    for field_name, maximum in string_limits.items():
        field_value = value.get(field_name)
        if isinstance(field_value, str) and len(field_value) > maximum:
            issues.append(
                PlanningContractIssue(
                    field_path=(*path, field_name),
                    error_type="string_too_long",
                )
            )
    list_limits = cast(
        Mapping[str, Mapping[str, int]],
        envelope.get("list_limits") or {},
    )
    for field_name, limits in list_limits.items():
        field_value = value.get(field_name)
        if not isinstance(field_value, list):
            continue
        if len(field_value) < limits["minimum"]:
            issues.append(
                PlanningContractIssue(
                    field_path=(*path, field_name),
                    error_type="too_few_items",
                )
            )
        if len(field_value) > limits["maximum"]:
            issues.append(
                PlanningContractIssue(
                    field_path=(*path, field_name),
                    error_type="too_many_items",
                )
            )
        item_maximum = limits.get("item_max_characters")
        if item_maximum is not None:
            for index, item in enumerate(field_value):
                if isinstance(item, str) and len(item) > item_maximum:
                    issues.append(
                        PlanningContractIssue(
                            field_path=(*path, field_name, index),
                            error_type="item_string_too_long",
                        )
                    )
    return tuple(issues)


def _field_projection(schema: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in (
        "$ref",
        "type",
        "enum",
        "minimum",
        "maximum",
        "minItems",
        "maxItems",
        "default",
    ):
        if key in schema:
            result[key] = deepcopy(schema[key])
    items = schema.get("items")
    if isinstance(items, Mapping):
        result["items"] = _field_projection(items)
    any_of = schema.get("anyOf")
    if isinstance(any_of, Sequence) and not isinstance(any_of, (str, bytes)):
        result["anyOf"] = [
            _field_projection(item)
            for item in any_of
            if isinstance(item, Mapping)
        ]
    return result


def _render_contract_projection(projection: Mapping[str, Any]) -> str:
    objects = projection.get("objects")
    if not isinstance(objects, Sequence) or isinstance(objects, (str, bytes)):
        raise ValueError("planning contract projection is invalid")
    lines = [
        f"contract_version={RAG_PLANNING_CONTRACT_VERSION}",
        "Every listed property must be emitted. Do not emit unlisted properties.",
    ]
    for item in objects:
        if not isinstance(item, Mapping):
            continue
        fields = item.get("fields")
        if not isinstance(fields, Sequence) or isinstance(fields, (str, bytes)):
            raise ValueError("planning contract fields are invalid")
        rendered_fields = []
        for field in fields:
            if not isinstance(field, Mapping):
                continue
            rendered_fields.append(
                f"{field['name']}:{_render_field_schema(cast(Mapping[str, Any], field['schema']))}"
            )
        lines.append(
            f"{item['name']}(extra={item['extra']})={{" + ";".join(rendered_fields) + "}"
        )
    id_policy = projection.get("id_policy")
    if isinstance(id_policy, Mapping):
        rendered_policy = ";".join(
            f"{key}:{value}" for key, value in id_policy.items()
        )
        lines.append("ID_POLICY={" + rendered_policy + "}")
    return "\n".join(lines)


def _render_field_schema(schema: Mapping[str, Any]) -> str:
    if "$ref" in schema:
        value_type = str(schema["$ref"]).split("/")[-1]
        known_reference = {
            "RagCoursePlanningModule": _MODULE_SCHEMA_NAME,
            "RagCoursePlanningChapter": _CHAPTER_SCHEMA_NAME,
        }.get(value_type)
        if known_reference is None:
            raise ValueError(f"unsupported planning schema reference: {value_type}")
        value_type = known_reference
    elif "anyOf" in schema:
        value_type = "|".join(
            _render_field_schema(item)
            for item in cast(Sequence[Mapping[str, Any]], schema["anyOf"])
        )
    else:
        value_type = str(schema.get("type") or "value")
    items = schema.get("items")
    if value_type == "array" and isinstance(items, Mapping):
        value_type = f"array<{_render_field_schema(items)}>"
    constraints = []
    if "enum" in schema:
        constraints.append("enum=" + "|".join(str(item) for item in schema["enum"]))
    for key, label in (
        ("minimum", "min"),
        ("maximum", "max"),
        ("minItems", "minItems"),
        ("maxItems", "maxItems"),
    ):
        if key in schema:
            constraints.append(f"{label}={schema[key]}")
    if "default" in schema:
        constraints.append("default=" + _canonical_json(schema["default"]))
    if not constraints:
        return value_type
    return value_type + "[" + ",".join(constraints) + "]"


def _schema_definitions(schema: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    raw = schema.get("$defs")
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): value
        for key, value in raw.items()
        if isinstance(value, Mapping)
    }


def _difficulty_for_segment(learner_segment: LearnerSegment) -> str:
    return {
        "beginner": "foundational",
        "backend_developer": "intermediate",
        "knowledge_operator": "intermediate",
    }[learner_segment]


def _id_policy() -> dict[str, str]:
    return {
        "module_id": RAG_MODULE_ID_TEMPLATE,
        "chapter_id": RAG_CHAPTER_ID_TEMPLATE,
    }


def _node_id_policy() -> dict[str, str]:
    return {"chapter_id": "preserve supplied chapter_id"}


def _structure_identity_literals(
    learner_segment: LearnerSegment,
) -> dict[str, Any]:
    return {
        "fallback_used": False,
        "learner_segment": learner_segment,
        "source": "llm",
    }


def _structure_identity_copy_paths() -> dict[str, list[str]]:
    return {
        "fallback_used": ["TOP.fallback_used"],
        "learner_segment": [
            "TOP.learner_segment",
            "MODULE[*].CHAPTER[*].learner_segment",
        ],
        "source": ["TOP.source"],
    }


def _node_identity_literals(node: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "chapter_id": node["chapter_id"],
        "chapter_index": node["chapter_index"],
        "learner_segment": node["learner_segment"],
        "slide_requirements": [],
    }


def _node_identity_copy_paths() -> dict[str, list[str]]:
    return {
        "chapter_id": ["CHAPTER.chapter_id"],
        "chapter_index": ["CHAPTER.chapter_index"],
        "learner_segment": ["CHAPTER.learner_segment"],
        "slide_requirements": ["CHAPTER.slide_requirements"],
    }


def _correction_actions(*, response_kind: str) -> dict[str, str]:
    size_error = {
        "structure": "structure_output_too_large",
        "node": "node_output_too_large",
    }.get(response_kind)
    if size_error is None:
        raise ValueError("unsupported planning contract response kind")
    return {
        "extra_forbidden": "Omit the unlisted property.",
        "item_string_too_long": "Shorten the listed item to its LIMITS maximum.",
        "missing": "Emit the listed property with its compact-contract type.",
        size_error: "Regenerate the complete object from MINIMAL_VALID_EXAMPLE within LIMITS.",
        "string_too_long": "Shorten the listed string to its LIMITS maximum.",
        "too_few_items": "Emit the LIMITS minimum number of compact items.",
        "too_many_items": "Keep only the LIMITS maximum number of compact items.",
        "truncation": (
            "Discard the fragment; return one shorter complete object from "
            "MINIMAL_VALID_EXAMPLE."
        ),
        "value_mismatch": (
            "copy-exact from IDENTITY_RULES and apply ID_POLICY; never translate or infer."
        ),
    }


def _node_envelope() -> dict[str, Any]:
    return {
        "max_canonical_utf8_bytes": RAG_PLANNING_NODE_MAX_CANONICAL_UTF8_BYTES,
        "string_max_characters": {
            "chapter_title": 24,
            "chapter_goal": 48,
            "difficulty": 12,
            "expected_deliverable": 32,
        },
        "list_limits": {
            "key_points": {"minimum": 1, "maximum": 4, "item_max_characters": 16},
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


def _structure_envelope() -> dict[str, Any]:
    return {
        "max_canonical_utf8_bytes": RAG_PLANNING_STRUCTURE_MAX_CANONICAL_UTF8_BYTES,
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


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
