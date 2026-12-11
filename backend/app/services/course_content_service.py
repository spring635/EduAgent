from typing import Any

from app.agents.course_content_agent import CourseContentAgent
from app.schemas.course_content import CourseContentRequest


def generate_chapter_content(
    payload: CourseContentRequest | dict[str, Any],
) -> dict[str, Any]:
    request = CourseContentRequest.model_validate(payload)
    return CourseContentAgent().generate(request)
