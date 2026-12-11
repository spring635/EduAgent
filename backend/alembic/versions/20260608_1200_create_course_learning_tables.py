"""create course learning tables

Revision ID: 20260608_1200
Revises: 20260608_1100
Create Date: 2026-06-08 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260608_1200"
down_revision: str | Sequence[str] | None = "20260608_1100"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "course",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("generation_task_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("domain", sa.String(length=128), nullable=False),
        sa.Column("topic", sa.String(length=128), nullable=True),
        sa.Column("difficulty", sa.String(length=64), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("target_level", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=64), server_default="draft", nullable=False),
        sa.Column("review_status", sa.String(length=64), nullable=True),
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
    op.create_index(op.f("ix_course_domain"), "course", ["domain"], unique=False)
    op.create_index(
        op.f("ix_course_generation_task_id"),
        "course",
        ["generation_task_id"],
        unique=False,
    )
    op.create_index(op.f("ix_course_status"), "course", ["status"], unique=False)
    op.create_index(op.f("ix_course_user_id"), "course", ["user_id"], unique=False)

    op.create_table(
        "course_slide",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("slide_no", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("content_md", sa.Text(), nullable=True),
        sa.Column("content_html", sa.Text(), nullable=True),
        sa.Column("layout_type", sa.String(length=64), nullable=True),
        sa.Column("used_chunk_ids", sa.JSON(), nullable=True),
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
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("course_id", "slide_no"),
    )
    op.create_index(
        op.f("ix_course_slide_course_id"),
        "course_slide",
        ["course_id"],
        unique=False,
    )

    op.create_table(
        "practice_guide",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("objective", sa.Text(), nullable=True),
        sa.Column("prerequisites", sa.JSON(), nullable=True),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("example_code", sa.Text(), nullable=True),
        sa.Column("acceptance_criteria", sa.JSON(), nullable=True),
        sa.Column("common_errors", sa.JSON(), nullable=True),
        sa.Column("troubleshooting", sa.JSON(), nullable=True),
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
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_practice_guide_course_id"),
        "practice_guide",
        ["course_id"],
        unique=False,
    )

    op.create_table(
        "course_test_item",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("question_type", sa.String(length=64), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("knowledge_tags", sa.JSON(), nullable=True),
        sa.Column("difficulty", sa.String(length=64), nullable=True),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_course_test_item_course_id"),
        "course_test_item",
        ["course_id"],
        unique=False,
    )

    op.create_table(
        "learning_path",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("path_nodes", sa.JSON(), nullable=False),
        sa.Column("current_node", sa.String(length=128), nullable=True),
        sa.Column("next_recommendation", sa.Text(), nullable=True),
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
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_learning_path_course_id"),
        "learning_path",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_learning_path_user_id"),
        "learning_path",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "user_course",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=64), server_default="saved", nullable=False),
        sa.Column("progress", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("current_slide_no", sa.Integer(), nullable=True),
        sa.Column("last_study_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "course_id"),
    )
    op.create_index(
        op.f("ix_user_course_course_id"),
        "user_course",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_course_status"),
        "user_course",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_course_user_id"),
        "user_course",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "learning_record",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("learning_time_seconds", sa.Integer(), nullable=True),
        sa.Column(
            "completion_status",
            sa.String(length=64),
            server_default="not_started",
            nullable=False,
        ),
        sa.Column("progress", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("current_slide_no", sa.Integer(), nullable=True),
        sa.Column("test_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("weak_points", sa.JSON(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_learning_record_completion_status"),
        "learning_record",
        ["completion_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_learning_record_course_id"),
        "learning_record",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_learning_record_user_id"),
        "learning_record",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "test_submission",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("answers", sa.JSON(), nullable=False),
        sa.Column("score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("correct_rate", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("wrong_items", sa.JSON(), nullable=True),
        sa.Column("weak_points", sa.JSON(), nullable=True),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_test_submission_course_id"),
        "test_submission",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_test_submission_user_id"),
        "test_submission",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "practice_submission",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("practice_guide_id", sa.Integer(), nullable=False),
        sa.Column(
            "completion_status",
            sa.String(length=64),
            server_default="not_started",
            nullable=False,
        ),
        sa.Column("submission_text", sa.Text(), nullable=True),
        sa.Column("attachment_url", sa.String(length=500), nullable=True),
        sa.Column("detected_errors", sa.JSON(), nullable=True),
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
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.ForeignKeyConstraint(["practice_guide_id"], ["practice_guide.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_practice_submission_completion_status"),
        "practice_submission",
        ["completion_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_practice_submission_course_id"),
        "practice_submission",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_practice_submission_practice_guide_id"),
        "practice_submission",
        ["practice_guide_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_practice_submission_user_id"),
        "practice_submission",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "user_feedback",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=True),
        sa.Column("difficulty_feedback", sa.String(length=64), nullable=True),
        sa.Column("content_rating", sa.Integer(), nullable=True),
        sa.Column("usefulness_rating", sa.Integer(), nullable=True),
        sa.Column("feedback_text", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_user_feedback_course_id"),
        "user_feedback",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_feedback_user_id"),
        "user_feedback",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_user_feedback_user_id"), table_name="user_feedback")
    op.drop_index(op.f("ix_user_feedback_course_id"), table_name="user_feedback")
    op.drop_table("user_feedback")

    op.drop_index(
        op.f("ix_practice_submission_user_id"),
        table_name="practice_submission",
    )
    op.drop_index(
        op.f("ix_practice_submission_practice_guide_id"),
        table_name="practice_submission",
    )
    op.drop_index(
        op.f("ix_practice_submission_course_id"),
        table_name="practice_submission",
    )
    op.drop_index(
        op.f("ix_practice_submission_completion_status"),
        table_name="practice_submission",
    )
    op.drop_table("practice_submission")

    op.drop_index(op.f("ix_test_submission_user_id"), table_name="test_submission")
    op.drop_index(op.f("ix_test_submission_course_id"), table_name="test_submission")
    op.drop_table("test_submission")

    op.drop_index(
        op.f("ix_learning_record_user_id"),
        table_name="learning_record",
    )
    op.drop_index(
        op.f("ix_learning_record_course_id"),
        table_name="learning_record",
    )
    op.drop_index(
        op.f("ix_learning_record_completion_status"),
        table_name="learning_record",
    )
    op.drop_table("learning_record")

    op.drop_index(op.f("ix_user_course_user_id"), table_name="user_course")
    op.drop_index(op.f("ix_user_course_status"), table_name="user_course")
    op.drop_index(op.f("ix_user_course_course_id"), table_name="user_course")
    op.drop_table("user_course")

    op.drop_index(op.f("ix_learning_path_user_id"), table_name="learning_path")
    op.drop_index(op.f("ix_learning_path_course_id"), table_name="learning_path")
    op.drop_table("learning_path")

    op.drop_index(
        op.f("ix_course_test_item_course_id"),
        table_name="course_test_item",
    )
    op.drop_table("course_test_item")

    op.drop_index(op.f("ix_practice_guide_course_id"), table_name="practice_guide")
    op.drop_table("practice_guide")

    op.drop_index(op.f("ix_course_slide_course_id"), table_name="course_slide")
    op.drop_table("course_slide")

    op.drop_index(op.f("ix_course_user_id"), table_name="course")
    op.drop_index(op.f("ix_course_status"), table_name="course")
    op.drop_index(op.f("ix_course_generation_task_id"), table_name="course")
    op.drop_index(op.f("ix_course_domain"), table_name="course")
    op.drop_table("course")
