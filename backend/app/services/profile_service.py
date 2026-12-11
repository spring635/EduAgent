from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.profile import (
    LearnerProfile,
    ProfileUpdateLog,
    QuestionnaireAnswer,
)
from app.services.rag_demo_seed_service import public_learning_preference


QUESTIONNAIRE_CONFIG: dict[str, Any] = {
    "version": "v1.0",
    "questions": [
        {
            "key": "education_level",
            "title": "你的学历阶段是？",
            "type": "single",
            "required": True,
            "options": ["专科", "本科", "研究生", "其他"],
        },
        {
            "key": "major",
            "title": "你的专业方向是？",
            "type": "text",
            "required": False,
            "options": [],
        },
        {
            "key": "grade",
            "title": "你当前处于哪个年级或学习阶段？",
            "type": "single",
            "required": False,
            "options": ["大一", "大二", "大三", "大四", "研究生", "在职学习", "其他"],
        },
        {
            "key": "skill_tags",
            "title": "你已掌握哪些技能？",
            "type": "multiple",
            "required": True,
            "options": ["Python", "JavaScript", "HTML/CSS", "数据库", "AI工具使用"],
        },
        {
            "key": "project_experience",
            "title": "你的项目经验情况是？",
            "type": "single",
            "required": False,
            "options": ["暂无项目经验", "有简单项目经验", "有完整项目经验", "有企业项目经验"],
        },
        {
            "key": "learning_goal",
            "title": "你当前最想达成的学习目标是什么？",
            "type": "text",
            "required": True,
            "options": [],
        },
        {
            "key": "target_level",
            "title": "你的目标能力水平是？",
            "type": "single",
            "required": True,
            "options": ["了解概念", "能独立完成练习", "能完成可运行Demo", "能完成项目交付"],
        },
        {
            "key": "learning_preference",
            "title": "你偏好的学习方式是？",
            "type": "multiple",
            "required": False,
            "options": ["图文", "视频", "实操", "测试题", "项目案例"],
        },
        {
            "key": "weekly_time",
            "title": "你每周可投入多少学习时间？",
            "type": "single",
            "required": True,
            "options": ["少于3小时", "3-5小时", "5-10小时", "10小时以上"],
        },
    ],
}


def get_questionnaire_config() -> dict[str, Any]:
    return deepcopy(QUESTIONNAIRE_CONFIG)


def submit_questionnaire(
    db: Session,
    *,
    user_id: int,
    questionnaire_version: str,
    answers: dict[str, Any],
) -> dict[str, Any]:
    db.add(
        QuestionnaireAnswer(
            user_id=user_id,
            questionnaire_version=questionnaire_version,
            answers=answers,
        )
    )

    profile = db.scalar(
        select(LearnerProfile).where(LearnerProfile.user_id == user_id)
    )
    before_snapshot = _profile_snapshot(profile) if profile is not None else None

    generated_profile = _build_profile_data(answers)
    if profile is None:
        profile = LearnerProfile(user_id=user_id)
        db.add(profile)

    _apply_profile_data(profile, generated_profile)

    if before_snapshot is not None:
        db.add(
            ProfileUpdateLog(
                user_id=user_id,
                profile_id=profile.id,
                before_snapshot=before_snapshot,
                after_snapshot=_profile_snapshot(profile),
                update_reason="questionnaire_resubmitted",
            )
        )

    db.commit()
    db.refresh(profile)

    return {
        "profile_id": profile.id,
        "current_level": profile.current_level,
        "weak_points": profile.weak_points or [],
        "recommended_difficulty": profile.recommended_difficulty,
    }


def get_my_profile(db: Session, *, user_id: int) -> dict[str, Any]:
    profile = db.scalar(
        select(LearnerProfile).where(LearnerProfile.user_id == user_id)
    )
    if profile is None:
        raise AppException(
            code=404,
            message="profile not found, please complete questionnaire first",
        )

    return _profile_response(profile)


def get_profile_update_logs(
    db: Session,
    *,
    user_id: int,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    total = db.scalar(
        select(func.count())
        .select_from(ProfileUpdateLog)
        .where(ProfileUpdateLog.user_id == user_id)
    )
    logs = db.scalars(
        select(ProfileUpdateLog)
        .where(ProfileUpdateLog.user_id == user_id)
        .order_by(ProfileUpdateLog.created_at.desc(), ProfileUpdateLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return {
        "items": [_profile_update_log_response(log) for log in logs],
        "page": page,
        "page_size": page_size,
        "total": total or 0,
    }


def _build_profile_data(answers: dict[str, Any]) -> dict[str, Any]:
    skill_tags = _normalize_list(answers.get("skill_tags"))
    project_experience = _normalize_text(answers.get("project_experience"))
    learning_goal = _normalize_text(answers.get("learning_goal"))
    target_level = _normalize_text(answers.get("target_level"))
    weak_points = _infer_weak_points(learning_goal, skill_tags)

    return {
        "education_level": _normalize_text(answers.get("education_level")),
        "major": _normalize_text(answers.get("major")),
        "grade": _normalize_text(answers.get("grade")),
        "skill_tags": skill_tags,
        "project_experience": project_experience,
        "learning_goal": learning_goal,
        "target_level": target_level,
        "learning_preference": _normalize_list(answers.get("learning_preference")),
        "weekly_time": _normalize_text(answers.get("weekly_time")),
        "current_level": _infer_current_level(skill_tags, project_experience),
        "ability_scores": _infer_ability_scores(skill_tags, weak_points),
        "weak_points": weak_points,
        "strong_points": skill_tags,
        "recommended_difficulty": _infer_recommended_difficulty(target_level),
        "profile_source": "questionnaire",
        "last_diagnosis_at": datetime.now(timezone.utc),
    }


def _apply_profile_data(profile: LearnerProfile, data: dict[str, Any]) -> None:
    for field, value in data.items():
        setattr(profile, field, value)


def _infer_current_level(skill_tags: list[str], project_experience: str | None) -> str:
    skill_count = len(skill_tags)
    experience = project_experience or ""

    if skill_count >= 4 and ("完整项目" in experience or "企业项目" in experience):
        return "进阶基础"
    if skill_count >= 3 or "简单项目" in experience:
        return "中等基础"
    if skill_count >= 1:
        return "入门基础"
    return "零基础"


def _infer_weak_points(learning_goal: str | None, skill_tags: list[str]) -> list[str]:
    goal = learning_goal or ""
    normalized_skills = {skill.lower() for skill in skill_tags}

    if "rag" in goal.lower() or "检索" in goal or "向量" in goal:
        candidates = ["RAG理解", "向量数据库", "项目部署"]
    elif "大模型" in goal or "ai" in goal.lower():
        candidates = ["大模型基础", "Prompt设计", "项目部署"]
    elif "前端" in goal or "vue" in goal.lower():
        candidates = ["Vue基础", "组件设计", "接口联调"]
    elif "python" in goal.lower():
        candidates = ["Python基础", "工程实践"]
    else:
        candidates = ["目标拆解", "项目实践"]

    weak_points = [
        point
        for point in candidates
        if not any(skill in point.lower() for skill in normalized_skills)
    ]
    return weak_points or ["项目实践"]


def _infer_ability_scores(
    skill_tags: list[str],
    weak_points: list[str],
) -> dict[str, int]:
    scores: dict[str, int] = {skill: 75 for skill in skill_tags}
    scores.update({weak_point: 35 for weak_point in weak_points})
    return scores


def _infer_recommended_difficulty(target_level: str | None) -> str:
    target = target_level or ""

    if "交付" in target or "项目" in target:
        return "中级到进阶"
    if "Demo" in target or "练习" in target or "独立" in target:
        return "入门到中级"
    if "了解" in target or "概念" in target:
        return "入门"
    return "入门到中级"


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _normalize_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [
            normalized
            for item in value
            if (normalized := _normalize_text(item)) is not None
        ]
    normalized = _normalize_text(value)
    return [] if normalized is None else [normalized]


def _profile_snapshot(profile: LearnerProfile | None) -> dict[str, Any] | None:
    if profile is None:
        return None

    return {
        "id": profile.id,
        "user_id": profile.user_id,
        "education_level": profile.education_level,
        "major": profile.major,
        "grade": profile.grade,
        "skill_tags": profile.skill_tags,
        "project_experience": profile.project_experience,
        "learning_goal": profile.learning_goal,
        "target_level": profile.target_level,
        "learning_preference": profile.learning_preference,
        "weekly_time": profile.weekly_time,
        "current_level": profile.current_level,
        "ability_scores": profile.ability_scores,
        "weak_points": profile.weak_points,
        "strong_points": profile.strong_points,
        "recommended_difficulty": profile.recommended_difficulty,
        "profile_source": profile.profile_source,
        "last_diagnosis_at": (
            profile.last_diagnosis_at.isoformat()
            if profile.last_diagnosis_at is not None
            else None
        ),
    }


def _profile_response(profile: LearnerProfile) -> dict[str, Any]:
    return {
        "profile_id": profile.id,
        "education_level": profile.education_level or "",
        "major": profile.major or "",
        "grade": profile.grade or "",
        "skill_tags": profile.skill_tags or [],
        "project_experience": profile.project_experience or "",
        "learning_goal": profile.learning_goal or "",
        "target_level": profile.target_level or "",
        "learning_preference": public_learning_preference(
            profile.learning_preference or []
        ),
        "weekly_time": profile.weekly_time or "",
        "current_level": profile.current_level or "",
        "ability_scores": profile.ability_scores or {},
        "weak_points": profile.weak_points or [],
        "strong_points": profile.strong_points or [],
        "recommended_difficulty": profile.recommended_difficulty or "",
        "profile_source": profile.profile_source,
        "last_diagnosis_at": _datetime_to_iso(profile.last_diagnosis_at),
        "updated_at": _datetime_to_iso(profile.updated_at),
    }


def _profile_update_log_response(log: ProfileUpdateLog) -> dict[str, Any]:
    update_type = log.update_reason or "profile_updated"
    return {
        "id": log.id,
        "profile_id": log.profile_id,
        "update_type": update_type,
        "summary": _profile_update_summary(update_type),
        "created_at": _datetime_to_iso(log.created_at),
    }


def _profile_update_summary(update_type: str) -> str:
    if update_type == "questionnaire_resubmitted":
        return "Profile updated from questionnaire answers"
    return "Profile updated"


def _datetime_to_iso(value: datetime | None) -> str:
    return "" if value is None else value.isoformat()
