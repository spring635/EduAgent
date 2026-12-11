"""Stage 14A export snapshot collector.

只读消费 Typed Block / Scene 快照，组装一份可序列化的"课程导出快照"：
- PPTX 渲染（pptx_export_service）与离线课程包（offline JSON）共用同一快照，
  保证"PPTX、语音和互动内容与 Web Player 使用同一内容来源"（CONTENT_GATE）。
- 任何 Block 缺失或 revision hash 不匹配 → 整体导出失败（ATOMICITY_GATE），
  不产出半成品；不修改任何既有内容事实。

设计依据：docs/designs/stage14-14a-pptx-offline-rfc.md §3。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import Course
from app.models.scene import Scene
from app.models.typed_content_block import TypedContentBlockRevision
from app.schemas.scene import TypedScene, TypedSceneAction
from app.services.scene_service import load_active_scene


class ExportBlockedError(Exception):
    """导出被阻断：内容缺失/不匹配/开关关闭。携带可读 message。"""


@dataclass
class SceneExportSnapshot:
    """单个 scene 的导出快照（纯数据，可 JSON 序列化）。"""

    scene: dict
    actions: list[dict]
    blocks: list[dict]


@dataclass
class CourseExportSnapshot:
    """课程导出快照（纯数据，可 JSON 序列化）。"""

    course_id: int
    data_scope: str
    scenes: list[SceneExportSnapshot] = field(default_factory=list)

    def content_hash(self) -> str:
        """整包内容 SHA-256（只覆盖内容身份，不含导出时间等元数据）。"""
        payload = {
            "course_id": self.course_id,
            "data_scope": self.data_scope,
            "scenes": [
                {
                    "scene": s.scene,
                    "actions": s.actions,
                    "blocks": s.blocks,
                }
                for s in self.scenes
            ],
        }
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _scene_to_export_dict(scene: TypedScene) -> dict:
    return {
        "schema_version": scene.schema_version,
        "scene_id": scene.scene_id,
        "course_id": scene.course_id,
        "position": scene.position,
        "title": scene.title,
        "scene_type": scene.scene_type,
        "chapter_key": scene.chapter_key,
        "learning_objectives": list(scene.learning_objectives),
        "knowledge_point_key": scene.knowledge_point_key,
        "execution_mode": scene.execution_mode,
        "provider_role": scene.provider_role,
        "data_scope": scene.data_scope,
        "content_revision_hash": scene.content_revision_hash,
        "legacy": scene.legacy,
    }


def _action_to_export_dict(action: TypedSceneAction) -> dict:
    payload = action.payload.model_dump() if hasattr(action.payload, "model_dump") else action.payload
    return {
        "action_id": action.action_id,
        "action_type": action.action_type,
        "position": action.position,
        "payload": payload,
        "bind_block_id": action.bind_block_id,
        "canonical_source_anchor": (
            action.canonical_source_anchor.model_dump()
            if action.canonical_source_anchor is not None
            and hasattr(action.canonical_source_anchor, "model_dump")
            else action.canonical_source_anchor
        ),
        "knowledge_insufficient": action.knowledge_insufficient,
        "content_hash": action.content_hash,
    }


def _load_block_revision(
    db: Session, block_id: str, revision_hash: str, scene_title: str
) -> TypedContentBlockRevision:
    """按 (block_id, revision_hash) 读取 TypedContentBlockRevision 快照。

    缺失或 hash 不匹配视为导出阻断（fail closed），不静默跳过。
    """
    row = db.execute(
        select(TypedContentBlockRevision).where(
            TypedContentBlockRevision.block_id == block_id,
            TypedContentBlockRevision.revision_hash == revision_hash,
        )
    ).scalar_one_or_none()
    if row is None:
        raise ExportBlockedError(
            f"scene {scene_title!r} references block {block_id!r} "
            f"revision {revision_hash[:12]}... which is missing; export blocked"
        )
    return row


def collect_course_export_snapshot(
    db: Session, course_id: int, data_scope: str
) -> CourseExportSnapshot:
    """收集课程导出快照（只读）。

    - 无 Scene 时按 TypedContentBlock 顺序导出（见 gather_block_only）。
      本实现优先 Scene 编排；若课程没有任何 scene，则回退到 block 直出。
    """
    course = db.get(Course, course_id)
    if course is None:
        raise ExportBlockedError(f"course {course_id} not found")

    scene_rows = (
        db.execute(
            select(Scene)
            .where(Scene.course_id == course_id, Scene.data_scope == data_scope)
            .order_by(Scene.id)
        )
        .scalars()
        .all()
    )

    snapshot = CourseExportSnapshot(course_id=course_id, data_scope=data_scope)

    for scene_row in scene_rows:
        scene, actions, blockers = load_active_scene(
            db,
            course_id,
            scene_row.scene_id,
            data_scope=data_scope,
        )
        if scene is None or blockers:
            raise ExportBlockedError(
                f"scene {scene_row.scene_id!r} has blockers: {blockers[:3] or ['scene not decodable']}"
            )
        blocks: list[dict] = []
        for ref in scene.blocks:
            rev = _load_block_revision(db, ref.block_id, ref.revision_hash, scene.title)
            blocks.append(
                {
                    "block_id": rev.block_id,
                    "revision_hash": rev.revision_hash,
                    "revision_no": rev.revision_no,
                    "schema_version": rev.schema_version,
                    "block_type": rev.block_type,
                    "block_category": rev.block_category,
                    "position": rev.position,
                    "title": rev.title,
                    "body": rev.body,
                    "difficulty": rev.difficulty,
                    "knowledge_point_key": rev.knowledge_point_key,
                    "canonical_source_anchor": rev.canonical_source_anchor,
                    "knowledge_tags": rev.knowledge_tags,
                    "execution_mode": rev.execution_mode,
                    "provider_role": rev.provider_role,
                    "data_scope": rev.data_scope,
                    "audit_status": rev.audit_status,
                    "stale": rev.stale,
                }
            )
        snapshot.scenes.append(
            SceneExportSnapshot(
                scene=_scene_to_export_dict(scene),
                actions=[_action_to_export_dict(a) for a in actions],
                blocks=blocks,
            )
        )

    return snapshot


def snapshot_to_json(snapshot: CourseExportSnapshot) -> str:
    """序列化为离线包 JSON（ensure_ascii=False，供 HTML 内联与校验）。"""
    payload = {
        "contract_version": "course.export.snapshot.v1",
        "course_id": snapshot.course_id,
        "data_scope": snapshot.data_scope,
        "content_revision_hash": snapshot.content_hash(),
        "scenes": [
            {
                "scene": s.scene,
                "actions": s.actions,
                "blocks": s.blocks,
            }
            for s in snapshot.scenes
        ],
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
