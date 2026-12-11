"""add DB CheckConstraints for review_log truth-label columns

Revision ID: 20260805_1400
Revises: 20260805_1300
Create Date: 2026-08-05

阶段 11A 遗留修复（docs/reports/stage11-multi-agent-dispute-offline-acceptance.md）：
- review_log.execution_mode / provider_role 两列此前仅有服务层默认值
  （human_authored + none），无 DB CheckConstraint；本迁移补上枚举约束，
  与 models/review.py 的 __table_args__ 对齐（EXECUTION_MODES / PROVIDER_ROLES）。
- SQLite 对已有表加 CheckConstraint 需 recreate 表；batch recreate 会被引用
  review_log 的其它触发器（scope_guard / immutability）干扰，因此 upgrade/downgrade
  前后显式 drop 全部 review 相关触发器并在结束时重建，保证约束与触发器同时成立。
- 旧行默认值 human_authored + none 均在枚举内，无需回填。
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260805_1400"
down_revision: str | Sequence[str] | None = "20260805_1300"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXECUTION_MODE_CHECK = (
    "execution_mode IN ('real_provider', 'offline_rule', 'seed', 'mock', "
    "'fallback', 'human_authored')"
)
PROVIDER_ROLE_CHECK = (
    "provider_role IN ('generation', 'embedding', 'reranker', 'parser', "
    "'media', 'none')"
)

_SCOPE_GUARD_TRIGGERS = (
    "trg_review_schedule_snapshot_scope_guard",
    "trg_review_projection_run_scope_guard",
    "trg_review_log_scope_guard",
    "trg_review_session_scope_guard",
    "trg_review_card_scope_guard",
)
_IMMUTABILITY_TABLES = (
    "review_schedule_snapshot",
    "review_projection_run",
    "review_log",
    "review_parameter_set",
)


def _drop_sqlite_scope_integrity_triggers() -> None:
    for trigger_name in _SCOPE_GUARD_TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")


def _drop_sqlite_immutability_triggers() -> None:
    for table_name in _IMMUTABILITY_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_delete")
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_update")


def _create_sqlite_immutability_triggers() -> None:
    for table_name in _IMMUTABILITY_TABLES:
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_no_update
            BEFORE UPDATE ON {table_name}
            BEGIN
              SELECT RAISE(ABORT, '{table_name} rows are immutable');
            END
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_no_delete
            BEFORE DELETE ON {table_name}
            BEGIN
              SELECT RAISE(ABORT, '{table_name} rows are immutable');
            END
            """
        )


def _create_sqlite_scope_integrity_triggers() -> None:
    statements = {
        "trg_review_card_scope_guard": """
            CREATE TRIGGER trg_review_card_scope_guard
            BEFORE INSERT ON review_card
            WHEN NOT EXISTS (
              SELECT 1
              FROM user_course membership
              JOIN question_knowledge_point_mapping mapping
                ON mapping.id = NEW.source_question_mapping_id
              JOIN course_test_item item ON item.id = NEW.source_course_test_item_id
              JOIN knowledge_point point ON point.id = NEW.knowledge_point_id
              WHERE membership.user_id = NEW.user_id
                AND membership.course_id = NEW.course_id
                AND mapping.course_id = NEW.course_id
                AND mapping.course_test_item_id = item.id
                AND mapping.knowledge_point_id = point.id
                AND mapping.data_scope = NEW.data_scope
                AND point.data_scope = NEW.data_scope
            )
            BEGIN
              SELECT RAISE(ABORT, 'review card scope mismatch');
            END
        """,
        "trg_review_session_scope_guard": """
            CREATE TRIGGER trg_review_session_scope_guard
            BEFORE INSERT ON review_session
            WHEN NOT EXISTS (
              SELECT 1
              FROM review_card card
              WHERE card.id = NEW.review_card_id
                AND card.user_id = NEW.user_id
                AND card.course_id = NEW.course_id
                AND card.data_scope = NEW.data_scope
                AND card.source_question_mapping_id = NEW.source_question_mapping_id
                AND card.source_course_test_item_id = NEW.source_course_test_item_id
            )
            BEGIN
              SELECT RAISE(ABORT, 'review session scope mismatch');
            END
        """,
        "trg_review_log_scope_guard": """
            CREATE TRIGGER trg_review_log_scope_guard
            BEFORE INSERT ON review_log
            WHEN NOT EXISTS (
              SELECT 1
              FROM review_card card
              WHERE card.id = NEW.review_card_id
                AND card.user_id = NEW.user_id
                AND card.course_id = NEW.course_id
                AND card.knowledge_point_id = NEW.knowledge_point_id
                AND card.data_scope = NEW.data_scope
                AND card.parameter_set_id = NEW.parameter_set_id
                AND card.source_question_mapping_id = NEW.source_question_mapping_id
            )
            OR (
              NEW.review_session_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM review_session session
                WHERE session.id = NEW.review_session_id
                  AND session.review_card_id = NEW.review_card_id
                  AND session.user_id = NEW.user_id
                  AND session.course_id = NEW.course_id
                  AND session.data_scope = NEW.data_scope
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'review log scope mismatch');
            END
        """,
        "trg_review_projection_run_scope_guard": """
            CREATE TRIGGER trg_review_projection_run_scope_guard
            BEFORE INSERT ON review_projection_run
            WHEN NOT EXISTS (
              SELECT 1 FROM user_course membership
              WHERE membership.user_id = NEW.user_id
                AND membership.course_id = NEW.course_id
            )
            BEGIN
              SELECT RAISE(ABORT, 'review projection scope mismatch');
            END
        """,
        "trg_review_schedule_snapshot_scope_guard": """
            CREATE TRIGGER trg_review_schedule_snapshot_scope_guard
            BEFORE INSERT ON review_schedule_snapshot
            WHEN NOT EXISTS (
              SELECT 1
              FROM review_projection_run run
              JOIN review_card card ON card.id = NEW.review_card_id
              WHERE run.id = NEW.projection_run_id
                AND run.user_id = NEW.user_id
                AND run.course_id = NEW.course_id
                AND run.data_scope = NEW.data_scope
                AND run.parameter_set_id = NEW.parameter_set_id
                AND card.user_id = NEW.user_id
                AND card.course_id = NEW.course_id
                AND card.knowledge_point_id = NEW.knowledge_point_id
                AND card.data_scope = NEW.data_scope
                AND card.parameter_set_id = NEW.parameter_set_id
            )
            OR (
              NEW.last_review_log_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM review_log log
                WHERE log.id = NEW.last_review_log_id
                  AND log.review_card_id = NEW.review_card_id
                  AND log.user_id = NEW.user_id
                  AND log.course_id = NEW.course_id
                  AND log.data_scope = NEW.data_scope
              )
            )
            BEGIN
              SELECT RAISE(ABORT, 'review snapshot scope mismatch');
            END
        """,
    }
    for statement in statements.values():
        op.execute(statement)


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        _drop_sqlite_scope_integrity_triggers()
        _drop_sqlite_immutability_triggers()
        with op.batch_alter_table("review_log", recreate="always") as batch_op:
            batch_op.create_check_constraint(
                "ck_review_log_execution_mode",
                EXECUTION_MODE_CHECK,
            )
            batch_op.create_check_constraint(
                "ck_review_log_provider_role",
                PROVIDER_ROLE_CHECK,
            )
        _create_sqlite_scope_integrity_triggers()
        _create_sqlite_immutability_triggers()
    else:
        op.create_check_constraint(
            "ck_review_log_execution_mode",
            "review_log",
            EXECUTION_MODE_CHECK,
        )
        op.create_check_constraint(
            "ck_review_log_provider_role",
            "review_log",
            PROVIDER_ROLE_CHECK,
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    if is_sqlite:
        _drop_sqlite_scope_integrity_triggers()
        _drop_sqlite_immutability_triggers()
        with op.batch_alter_table("review_log", recreate="always") as batch_op:
            batch_op.drop_constraint("ck_review_log_execution_mode", type_="check")
            batch_op.drop_constraint("ck_review_log_provider_role", type_="check")
        _create_sqlite_scope_integrity_triggers()
        _create_sqlite_immutability_triggers()
    else:
        op.drop_constraint(
            "ck_review_log_execution_mode", "review_log", type_="check"
        )
        op.drop_constraint(
            "ck_review_log_provider_role", "review_log", type_="check"
        )
