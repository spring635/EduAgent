"""create generation task tables

Revision ID: 20260609_0801
Revises: 20260608_1200
Create Date: 2026-06-09 08:01:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260609_0801"
down_revision: str | Sequence[str] | None = "20260608_1200"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "learning_goal",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("raw_input", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(length=128), nullable=True),
        sa.Column("topic", sa.String(length=128), nullable=True),
        sa.Column("target_depth", sa.String(length=128), nullable=True),
        sa.Column("intent_type", sa.String(length=64), nullable=True),
        sa.Column(
            "clarification_needed",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("clarification_questions", sa.JSON(), nullable=True),
        sa.Column("clarification_answers", sa.JSON(), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column(
            "confirmed",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_learning_goal_user_id"),
        "learning_goal",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "generation_task",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("learning_goal_id", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=64),
            server_default="created",
            nullable=False,
        ),
        sa.Column("current_stage", sa.String(length=64), nullable=True),
        sa.Column(
            "progress",
            sa.Numeric(precision=5, scale=2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("generation_options", sa.JSON(), nullable=False),
        sa.Column("result_course_id", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["learning_goal_id"], ["learning_goal.id"]),
        sa.ForeignKeyConstraint(["result_course_id"], ["course.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_generation_task_learning_goal_id"),
        "generation_task",
        ["learning_goal_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_generation_task_result_course_id"),
        "generation_task",
        ["result_course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_generation_task_status"),
        "generation_task",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_generation_task_user_id"),
        "generation_task",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "agent_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("agent_key", sa.String(length=64), nullable=False),
        sa.Column("agent_name", sa.String(length=128), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("input_data", sa.JSON(), nullable=True),
        sa.Column("output_data", sa.JSON(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["task_id"], ["generation_task.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_agent_log_agent_key"),
        "agent_log",
        ["agent_key"],
        unique=False,
    )
    op.create_index(
        op.f("ix_agent_log_status"),
        "agent_log",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_agent_log_task_id"),
        "agent_log",
        ["task_id"],
        unique=False,
    )

    op.create_table(
        "review_report",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column(
            "review_status",
            sa.String(length=64),
            server_default="passed",
            nullable=False,
        ),
        sa.Column(
            "risk_level",
            sa.String(length=64),
            server_default="low",
            nullable=False,
        ),
        sa.Column("hallucination_risk", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("knowledge_coverage", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("difficulty_match", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["generation_task.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_review_report_course_id"),
        "review_report",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_review_report_review_status"),
        "review_report",
        ["review_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_review_report_risk_level"),
        "review_report",
        ["risk_level"],
        unique=False,
    )
    op.create_index(
        op.f("ix_review_report_task_id"),
        "review_report",
        ["task_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_review_report_task_id"), table_name="review_report")
    op.drop_index(op.f("ix_review_report_risk_level"), table_name="review_report")
    op.drop_index(op.f("ix_review_report_review_status"), table_name="review_report")
    op.drop_index(op.f("ix_review_report_course_id"), table_name="review_report")
    op.drop_table("review_report")

    op.drop_index(op.f("ix_agent_log_task_id"), table_name="agent_log")
    op.drop_index(op.f("ix_agent_log_status"), table_name="agent_log")
    op.drop_index(op.f("ix_agent_log_agent_key"), table_name="agent_log")
    op.drop_table("agent_log")

    op.drop_index(op.f("ix_generation_task_user_id"), table_name="generation_task")
    op.drop_index(op.f("ix_generation_task_status"), table_name="generation_task")
    op.drop_index(
        op.f("ix_generation_task_result_course_id"),
        table_name="generation_task",
    )
    op.drop_index(
        op.f("ix_generation_task_learning_goal_id"),
        table_name="generation_task",
    )
    op.drop_table("generation_task")

    op.drop_index(op.f("ix_learning_goal_user_id"), table_name="learning_goal")
    op.drop_table("learning_goal")
