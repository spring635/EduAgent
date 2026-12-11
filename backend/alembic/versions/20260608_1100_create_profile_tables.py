"""create profile tables

Revision ID: 20260608_1100
Revises: 20260608_1009
Create Date: 2026-06-08 11:00:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260608_1100"
down_revision: str | Sequence[str] | None = "20260608_1009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "learner_profile",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("education_level", sa.String(length=64), nullable=True),
        sa.Column("major", sa.String(length=128), nullable=True),
        sa.Column("grade", sa.String(length=64), nullable=True),
        sa.Column("skill_tags", sa.JSON(), nullable=True),
        sa.Column("project_experience", sa.String(length=255), nullable=True),
        sa.Column("learning_goal", sa.Text(), nullable=True),
        sa.Column("target_level", sa.String(length=64), nullable=True),
        sa.Column("learning_preference", sa.JSON(), nullable=True),
        sa.Column("weekly_time", sa.String(length=64), nullable=True),
        sa.Column("current_level", sa.String(length=64), nullable=True),
        sa.Column("ability_scores", sa.JSON(), nullable=True),
        sa.Column("weak_points", sa.JSON(), nullable=True),
        sa.Column("strong_points", sa.JSON(), nullable=True),
        sa.Column("recommended_difficulty", sa.String(length=64), nullable=True),
        sa.Column(
            "profile_source",
            sa.String(length=64),
            server_default="questionnaire",
            nullable=False,
        ),
        sa.Column("last_diagnosis_at", sa.DateTime(timezone=True), nullable=True),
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
        op.f("ix_learner_profile_user_id"),
        "learner_profile",
        ["user_id"],
        unique=True,
    )

    op.create_table(
        "questionnaire_answer",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("questionnaire_version", sa.String(length=32), nullable=False),
        sa.Column("answers", sa.JSON(), nullable=False),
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
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_questionnaire_answer_user_id"),
        "questionnaire_answer",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "profile_update_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=False),
        sa.Column("before_snapshot", sa.JSON(), nullable=True),
        sa.Column("after_snapshot", sa.JSON(), nullable=False),
        sa.Column("update_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["profile_id"], ["learner_profile.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_profile_update_log_profile_id"),
        "profile_update_log",
        ["profile_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_profile_update_log_user_id"),
        "profile_update_log",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_profile_update_log_user_id"),
        table_name="profile_update_log",
    )
    op.drop_index(
        op.f("ix_profile_update_log_profile_id"),
        table_name="profile_update_log",
    )
    op.drop_table("profile_update_log")
    op.drop_index(
        op.f("ix_questionnaire_answer_user_id"),
        table_name="questionnaire_answer",
    )
    op.drop_table("questionnaire_answer")
    op.drop_index(op.f("ix_learner_profile_user_id"), table_name="learner_profile")
    op.drop_table("learner_profile")
