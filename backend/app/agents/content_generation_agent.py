import asyncio
import json
import logging
import re
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError

from app.core.config import get_settings
from app.schemas.content_generation import ChapterContentRequest
from app.schemas.content_generation import ChapterContentResult
from app.services.llm_service import build_json_prompt, chat, safe_json_loads


logger = logging.getLogger(__name__)

LLMChat = Callable[..., Awaitable[str | None]]

MAX_LLM_RESPONSE_CHARS = 6000
MAX_LLM_BLOCK_CHARS = 240

REQUIRED_CHAPTER_CONTENT_FIELDS = (
    "course_title",
    "module_title",
    "chapter_title",
    "learning_objectives",
    "content_blocks",
    "key_terms",
    "practice_tasks",
    "chapter_summary",
    "next_step_suggestion",
)

THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)

CONTENT_GENERATION_SYSTEM_PROMPT = build_json_prompt(
    """你是“智学工坊”的课程内容生成 Agent。
你只生成一个章节的教学内容。
请根据课程大纲、章节目标和用户画像生成简洁、清晰、适合在线课程展示的章节内容。
请只输出合法 JSON。
不要输出 markdown。
不要输出解释文字。
内容不要过长。
每个 content block 控制在 100 到 200 字以内。
必须包含 learning_objectives、content_blocks、key_terms、practice_tasks、chapter_summary、next_step_suggestion。
如果信息不足，请生成通用入门内容，不要编造用户没有提供的经历。

JSON 必须包含以下字段：
{
  "course_title": "",
  "module_title": "",
  "chapter_title": "",
  "learning_objectives": [],
  "content_blocks": [
    {
      "block_type": "explanation",
      "title": "",
      "content": ""
    },
    {
      "block_type": "example",
      "title": "",
      "content": ""
    }
  ],
  "key_terms": [
    {
      "term": "",
      "definition": ""
    }
  ],
  "practice_tasks": [
    {
      "task_title": "",
      "task_description": "",
      "difficulty": "easy"
    }
  ],
  "chapter_summary": "",
  "next_step_suggestion": "",
  "source": "llm"
}

约束：
- 一次只生成一个章节，不要生成整门课程全部正文。
- learning_objectives 输出 2 到 4 条。
- content_blocks 输出 2 到 4 个，至少包含 explanation 和 example。
- key_terms 输出 0 到 6 个。
- practice_tasks 输出 1 到 3 个，difficulty 只能是 easy、medium 或 hard。
- 不要生成长篇课程讲义，不要生成多章节内容。
- 不要声称已经检索外部知识库。
- 信息不足时也要返回完整结构。"""
)


class ContentGenerationError(Exception):
    """Raised when generated chapter content cannot be trusted."""


class ContentGenerationAgent:
    def __init__(self, *, llm_chat: LLMChat | None = None) -> None:
        self.llm_chat = llm_chat or chat

    def generate(
        self,
        payload: ChapterContentRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = ChapterContentRequest.model_validate(payload)
        return _run_async_from_sync(self.generate_async(request))

    async def generate_async(
        self,
        payload: ChapterContentRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = ChapterContentRequest.model_validate(payload)
        try:
            return await self._generate_with_llm(request)
        except (ContentGenerationError, ValidationError) as exc:
            logger.warning(
                "Content generation LLM agent failed; falling back to template",
                extra={
                    "agent_name": "content_generation_agent",
                    "error_type": exc.__class__.__name__,
                    "error_message": str(exc),
                },
            )
        except Exception as exc:
            logger.exception(
                "Unexpected content generation LLM agent failure; falling back to template",
                extra={
                    "agent_name": "content_generation_agent",
                    "error_type": exc.__class__.__name__,
                    "error_message": str(exc),
                },
            )

        fallback = generate_chapter_content_by_template(request)
        logger.info(
            "Content generation agent completed",
            extra={
                "agent_name": "content_generation_agent",
                "input": request.model_dump(),
                "source": fallback.get("source"),
                "output": fallback,
                "error_message": "",
            },
        )
        return fallback

    async def _generate_with_llm(self, request: ChapterContentRequest) -> dict[str, Any]:
        settings = get_settings()
        # 本地 8B 模型长文本能力有限，按章节生成可降低输出过长、JSON 损坏、内容重复、响应慢和接口不稳定风险。
        prompt_context = _build_prompt_context(request)
        response_text = await self.llm_chat(
            messages=[
                {"role": "system", "content": CONTENT_GENERATION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "请根据以下课程规划上下文生成一个目标章节的内容，并只返回 JSON："
                        f"{json.dumps(prompt_context, ensure_ascii=False)}"
                    ),
                },
            ],
            max_tokens=min(settings.llm_max_tokens, 1200),
            temperature=settings.llm_temperature,
            response_format="json_object",
        )
        if response_text is None:
            raise ContentGenerationError("content generation LLM service returned no content")

        parsed = parse_content_generation_response(response_text, request=request)
        logger.info(
            "Content generation agent completed",
            extra={
                "agent_name": "content_generation_agent",
                "input": request.model_dump(),
                "source": parsed.get("source"),
                "output": parsed,
                "error_message": "",
            },
        )
        return parsed


def parse_content_generation_response(
    response_text: str | None,
    *,
    request: ChapterContentRequest | dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not response_text or not response_text.strip():
        raise ContentGenerationError("content generation output is empty")
    if len(response_text) > MAX_LLM_RESPONSE_CHARS:
        raise ContentGenerationError("content generation output is too long")

    cleaned_text = strip_think_blocks(response_text)
    parsed = safe_json_loads(cleaned_text)
    if not isinstance(parsed, dict):
        raise ContentGenerationError("content generation output is not a JSON object")

    normalized_request = (
        ChapterContentRequest.model_validate(request) if request is not None else None
    )
    return _normalize_chapter_content(
        parsed,
        request=normalized_request,
        source="llm",
    )


def generate_chapter_content_by_template(
    payload: ChapterContentRequest | dict[str, Any],
) -> dict[str, Any]:
    request = ChapterContentRequest.model_validate(payload)
    context = _resolve_titles(request)
    result = {
        "course_title": context["course_title"],
        "module_title": context["module_title"],
        "chapter_title": context["chapter_title"],
        "learning_objectives": [
            "理解本章核心概念",
            "掌握本章基础操作",
            "完成一个简单练习",
        ],
        "content_blocks": [
            {
                "block_type": "explanation",
                "title": "本章概念说明",
                "content": "本章将围绕当前主题介绍基础概念、常见应用场景和学习方法。",
            },
            {
                "block_type": "example",
                "title": "基础示例",
                "content": "可以通过一个简单案例理解本章知识点的使用方式。",
            },
        ],
        "key_terms": [],
        "practice_tasks": [
            {
                "task_title": "完成本章基础练习",
                "task_description": "根据本章内容完成一个简单练习，并记录遇到的问题。",
                "difficulty": "easy",
            }
        ],
        "chapter_summary": "本章完成了基础知识学习。",
        "next_step_suggestion": "建议继续学习下一章节内容。",
        "source": "fallback",
    }
    return ChapterContentResult.model_validate(result).model_dump()


def strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks).strip()


def _normalize_chapter_content(
    parsed: dict[str, Any],
    *,
    request: ChapterContentRequest | None,
    source: str,
) -> dict[str, Any]:
    missing_fields = [
        field for field in REQUIRED_CHAPTER_CONTENT_FIELDS if field not in parsed
    ]
    if missing_fields:
        raise ContentGenerationError(
            f"content generation output missing fields: {', '.join(missing_fields)}"
        )

    model_titles = {
        field: _require_content_text(parsed[field], field=field, max_length=255)
        for field in ("course_title", "module_title", "chapter_title")
    }
    context = _resolve_titles(request) if request is not None else {}
    course_title = context.get("course_title") or model_titles["course_title"]
    module_title = context.get("module_title") or model_titles["module_title"]
    chapter_title = context.get("chapter_title") or model_titles["chapter_title"]
    result = {
        "course_title": _require_content_text(
            course_title, field="course_title", max_length=255
        ),
        "module_title": _require_content_text(
            module_title, field="module_title", max_length=255
        ),
        "chapter_title": _require_content_text(
            chapter_title, field="chapter_title", max_length=255
        ),
        "learning_objectives": _normalize_objectives(parsed["learning_objectives"]),
        "content_blocks": _normalize_content_blocks(parsed["content_blocks"]),
        "key_terms": _normalize_key_terms(parsed["key_terms"]),
        "practice_tasks": _normalize_practice_tasks(parsed["practice_tasks"]),
        "chapter_summary": _require_content_text(
            parsed["chapter_summary"], field="chapter_summary", max_length=240
        ),
        "next_step_suggestion": _require_content_text(
            parsed["next_step_suggestion"],
            field="next_step_suggestion",
            max_length=180,
        ),
        "source": source,
    }
    return ChapterContentResult.model_validate(result).model_dump()


def _normalize_objectives(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise ContentGenerationError("learning_objectives must be a list")
    result = [
        _require_content_text(item, field="learning_objectives", max_length=120)
        for item in value
    ]
    if not 2 <= len(result) <= 4:
        raise ContentGenerationError("learning_objectives must contain 2 to 4 items")
    return result[:4]


def _normalize_content_blocks(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ContentGenerationError("content_blocks must be a list")
    if not 2 <= len(value) <= 4:
        raise ContentGenerationError("content_blocks must contain 2 to 4 items")

    blocks: list[dict[str, Any]] = []
    for raw_block in value:
        if not isinstance(raw_block, dict):
            raise ContentGenerationError("content block must be an object")

        block_type = _require_content_text(
            raw_block.get("block_type"), field="block_type", max_length=20
        )
        if block_type not in {"explanation", "example"}:
            raise ContentGenerationError("content block type is invalid")

        content = _require_content_text(
            raw_block.get("content"),
            field="content block content",
            max_length=MAX_LLM_BLOCK_CHARS,
        )

        blocks.append(
            {
                "block_type": block_type,
                "title": _require_content_text(
                    raw_block.get("title"),
                    field="content block title",
                    max_length=80,
                ),
                "content": content,
            }
        )

    block_types = {block["block_type"] for block in blocks}
    if len(blocks) < 2 or not {"explanation", "example"} <= block_types:
        raise ContentGenerationError(
            "content_blocks must include explanation and example blocks"
        )
    return blocks


def _normalize_key_terms(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ContentGenerationError("key_terms must be a list")
    if len(value) > 8:
        raise ContentGenerationError("key_terms cannot contain more than 8 items")

    terms: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_term in value:
        if not isinstance(raw_term, dict):
            raise ContentGenerationError("key term must be an object")
        term = _require_content_text(
            raw_term.get("term"), field="term", max_length=80
        )
        definition = _require_content_text(
            raw_term.get("definition"), field="definition", max_length=180
        )
        if term in seen:
            raise ContentGenerationError("key terms must be unique")
        terms.append({"term": term, "definition": definition})
        seen.add(term)
    return terms


def _normalize_practice_tasks(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ContentGenerationError("practice_tasks must be a list")
    if not 1 <= len(value) <= 4:
        raise ContentGenerationError("practice_tasks must contain 1 to 4 items")

    tasks: list[dict[str, Any]] = []
    for raw_task in value:
        if not isinstance(raw_task, dict):
            raise ContentGenerationError("practice task must be an object")
        difficulty = _require_content_text(
            raw_task.get("difficulty"),
            field="practice difficulty",
            max_length=20,
        )
        if difficulty not in {"easy", "medium", "hard"}:
            raise ContentGenerationError("practice difficulty is invalid")
        tasks.append(
            {
                "task_title": _require_content_text(
                    raw_task.get("task_title"),
                    field="practice task title",
                    max_length=100,
                ),
                "task_description": _require_content_text(
                    raw_task.get("task_description"),
                    field="practice task description",
                    max_length=240,
                ),
                "difficulty": difficulty,
            }
        )

    if not tasks:
        raise ContentGenerationError("practice_tasks must contain at least one item")
    return tasks


def _require_content_text(value: Any, *, field: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise ContentGenerationError(f"{field} must be a string")
    text = strip_think_blocks(value).strip()
    if not text:
        raise ContentGenerationError(f"{field} cannot be empty")
    if len(text) > max_length:
        raise ContentGenerationError(f"{field} is too long")
    return text


def _build_prompt_context(request: ChapterContentRequest) -> dict[str, Any]:
    context = _resolve_titles(request)
    return {
        "course_plan": {
            "course_title": context["course_title"],
            "course_goal": _normalize_text(request.course_plan.course_goal) or "",
            "modules": _compact_modules(request.course_plan.modules),
        },
        "target_chapter": {
            "module_index": request.target_chapter.module_index,
            "chapter_index": request.target_chapter.chapter_index,
            "module_title": context["module_title"],
            "chapter_title": context["chapter_title"],
            "chapter_goal": context["chapter_goal"],
            "key_points": context["key_points"],
            "estimated_minutes": context["estimated_minutes"],
        },
        "profile_diagnosis_result": (
            request.profile_diagnosis_result.model_dump()
            if request.profile_diagnosis_result is not None
            else {}
        ),
    }


def _compact_modules(modules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compacted: list[dict[str, Any]] = []
    for module in modules[:5]:
        chapters = module.get("chapters") if isinstance(module, dict) else None
        compacted.append(
            {
                "module_index": module.get("module_index"),
                "module_title": module.get("module_title"),
                "module_goal": module.get("module_goal"),
                "chapters": [
                    {
                        "chapter_index": chapter.get("chapter_index"),
                        "chapter_title": chapter.get("chapter_title"),
                        "chapter_goal": chapter.get("chapter_goal"),
                        "key_points": chapter.get("key_points", []),
                        "estimated_minutes": chapter.get("estimated_minutes"),
                    }
                    for chapter in (chapters if isinstance(chapters, list) else [])[:4]
                    if isinstance(chapter, dict)
                ],
            }
        )
    return compacted


def _resolve_titles(request: ChapterContentRequest) -> dict[str, Any]:
    module = _find_target_module(request)
    chapter = _find_target_chapter(request, module)
    key_points = _dedupe(
        _normalize_list(request.target_chapter.key_points)
        + _normalize_list(chapter.get("key_points") if chapter else None)
    )
    return {
        "course_title": _first_text(
            request.course_plan.course_title,
            "个性化学习课程",
        ),
        "module_title": _first_text(
            request.target_chapter.module_title,
            module.get("module_title") if module else None,
            "课程模块",
        ),
        "chapter_title": _first_text(
            request.target_chapter.chapter_title,
            chapter.get("chapter_title") if chapter else None,
            "本章内容",
        ),
        "chapter_goal": _first_text(
            request.target_chapter.chapter_goal,
            chapter.get("chapter_goal") if chapter else None,
            "理解本章核心概念并完成基础练习",
        ),
        "key_points": key_points,
        "estimated_minutes": (
            request.target_chapter.estimated_minutes
            or _normalize_int(chapter.get("estimated_minutes") if chapter else None)
            or 30
        ),
    }


def _find_target_module(request: ChapterContentRequest) -> dict[str, Any]:
    modules = request.course_plan.modules
    target_index = request.target_chapter.module_index
    if target_index is not None:
        for module in modules:
            if _normalize_int(module.get("module_index")) == target_index:
                return module
    return modules[0] if modules else {}


def _find_target_chapter(
    request: ChapterContentRequest,
    module: dict[str, Any],
) -> dict[str, Any]:
    module_chapters = module.get("chapters") if isinstance(module, dict) else None
    chapters = module_chapters if isinstance(module_chapters, list) else []
    target_index = request.target_chapter.chapter_index
    if target_index is not None:
        for chapter in chapters:
            if isinstance(chapter, dict) and _normalize_int(chapter.get("chapter_index")) == target_index:
                return chapter

    title = _normalize_text(request.target_chapter.chapter_title)
    if title:
        for chapter in chapters:
            if isinstance(chapter, dict) and _normalize_text(chapter.get("chapter_title")) == title:
                return chapter

    return chapters[0] if chapters and isinstance(chapters[0], dict) else {}


def _run_async_from_sync(coro: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: dict[str, Any] | None = None
    error: BaseException | None = None

    def runner() -> None:
        nonlocal result, error
        try:
            result = asyncio.run(coro)
        except BaseException as exc:
            error = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()

    if error is not None:
        raise error
    if result is None:
        raise ContentGenerationError("content generation async runner returned no result")
    return result


def _first_text(*values: Any) -> str:
    for value in values:
        text = _normalize_text(value)
        if text:
            return text
    return ""


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = strip_think_blocks(value).strip()
        return stripped or None
    return str(value).strip() or None


def _limit_text(value: Any, max_length: int) -> str | None:
    text = _normalize_text(value)
    if text is None:
        return None
    return text[:max_length]


def _normalize_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [
            normalized
            for item in value
            if (normalized := _normalize_text(item)) is not None
        ]
    if isinstance(value, tuple | set):
        return [
            normalized
            for item in value
            if (normalized := _normalize_text(item)) is not None
        ]
    normalized = _normalize_text(value)
    return [] if normalized is None else [normalized]


def _normalize_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result
