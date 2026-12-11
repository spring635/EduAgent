from typing import Any

from app.models.course import Course
from app.models.generation import GenerationTask


PREVIEW_VARIANT = "preview"
PERSONAL_VARIANT = "personal"
FORMAL_VARIANT = "formal"
PREVIEW_GENERATION_MODE = "project_fast"
FORMAL_GENERATION_MODE = "full"
PREVIEW_REVIEW_STATUSES = {"preview_ready", "preview_warning", "preview_failed"}


def normalized_generation_options(
    options: dict[str, Any] | None,
    *,
    default_mode: str = PREVIEW_GENERATION_MODE,
) -> dict[str, Any]:
    normalized = dict(options or {})
    mode = _normalized_mode(normalized.get("generation_mode"), default=default_mode)
    variant = _normalized_variant(normalized.get("course_variant"), mode=mode)
    normalized["generation_mode"] = mode
    normalized["course_variant"] = variant
    if variant == PREVIEW_VARIANT:
        normalized.setdefault("is_preview", True)
    else:
        normalized["is_preview"] = False
    return normalized


def metadata_from_course(
    course: Course,
    task: GenerationTask | None,
) -> dict[str, Any]:
    options = task.generation_options if task is not None and isinstance(task.generation_options, dict) else {}
    has_explicit_metadata = "generation_mode" in options or "course_variant" in options
    if has_explicit_metadata:
        mode = _normalized_mode(options.get("generation_mode"), default=PREVIEW_GENERATION_MODE)
        variant = _normalized_variant(options.get("course_variant"), mode=mode)
    elif str(course.review_status or "") in PREVIEW_REVIEW_STATUSES:
        mode = PREVIEW_GENERATION_MODE
        variant = PREVIEW_VARIANT
    else:
        mode = FORMAL_GENERATION_MODE
        variant = FORMAL_VARIANT

    is_preview = variant == PREVIEW_VARIANT
    return {
        "generation_mode": mode,
        "course_variant": variant,
        "is_preview": is_preview,
        "source_preview_course_id": _positive_int(options.get("source_preview_course_id")),
        "formal_course_id": _positive_int(options.get("formal_course_id")),
        "formal_generation_task_id": _positive_int(options.get("formal_generation_task_id")),
        "can_generate_full": is_preview and _positive_int(options.get("formal_course_id")) is None,
    }


def metadata_from_task(task: GenerationTask) -> dict[str, Any]:
    options = normalized_generation_options(task.generation_options)
    variant = str(options["course_variant"])
    return {
        "generation_mode": str(options["generation_mode"]),
        "course_variant": variant,
        "is_preview": variant == PREVIEW_VARIANT,
        "source_preview_course_id": _positive_int(options.get("source_preview_course_id")),
        "formal_course_id": _positive_int(options.get("formal_course_id")),
        "formal_generation_task_id": _positive_int(options.get("formal_generation_task_id")),
        "can_generate_full": variant == PREVIEW_VARIANT
        and _positive_int(options.get("formal_course_id")) is None,
    }


def is_preview_metadata(metadata: dict[str, Any]) -> bool:
    return metadata.get("course_variant") == PREVIEW_VARIANT or bool(metadata.get("is_preview"))


def is_preview_review_status(status: str | None) -> bool:
    return str(status or "").strip().lower() in PREVIEW_REVIEW_STATUSES


def _normalized_mode(value: Any, *, default: str) -> str:
    mode = str(value or "").strip().lower()
    if mode in {"full", "project_fast", "fast"}:
        return mode
    if mode in {"project", "practice", "hands_on"}:
        return PREVIEW_GENERATION_MODE
    return default


def _normalized_variant(value: Any, *, mode: str) -> str:
    variant = str(value or "").strip().lower()
    if variant in {PREVIEW_VARIANT, "draft"}:
        return PREVIEW_VARIANT
    if variant in {PERSONAL_VARIANT, "learning"}:
        return PERSONAL_VARIANT
    if variant in {FORMAL_VARIANT, "published"}:
        return FORMAL_VARIANT
    return FORMAL_VARIANT if mode == FORMAL_GENERATION_MODE else PREVIEW_VARIANT


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None
