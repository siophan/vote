"""like-based flowers: rule versions, likes, check-ins, streaks, invitations

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-01 12:00:00

"""
import json
from datetime import UTC, datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.services.flower_rules import DEFAULT_RULES


revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'flower_rule_versions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rules', sa.JSON(), nullable=False),
        sa.Column('note', sa.String(length=200), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['created_by'], ['admin_accounts.id'],
                                name=op.f('fk_flower_rule_versions_created_by_admin_accounts')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_flower_rule_versions')),
    )
    rule_table = sa.table(
        'flower_rule_versions',
        sa.column('rules', sa.JSON()), sa.column('note', sa.String()),
        sa.column('created_by', sa.Integer()), sa.column('created_at', sa.DateTime(timezone=True)),
    )
    op.bulk_insert(rule_table, [{
        'rules': json.loads(DEFAULT_RULES.model_dump_json()), 'note': '初始默认规则',
        'created_by': None, 'created_at': datetime.now(UTC),
    }])

    # users
    op.add_column('users', sa.Column('flower_debt', sa.Integer(), server_default='0', nullable=False))
    op.add_column('users', sa.Column('frozen', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('users', sa.Column('frozen_reason', sa.String(length=200), nullable=True))
    op.create_check_constraint(op.f('ck_users_flower_debt_non_negative'), 'users', 'flower_debt >= 0')

    # events
    op.alter_column('events', 'flower_count', new_column_name='like_count')
    op.add_column('events', sa.Column('voting_ends_at', sa.DateTime(timezone=True), nullable=True))

    # submissions
    op.add_column('submissions', sa.Column('upload_day', sa.Date(), nullable=True))
    op.execute("UPDATE submissions SET upload_day = (created_at AT TIME ZONE 'Asia/Shanghai')::date")
    op.alter_column('submissions', 'upload_day', nullable=False)
    op.add_column('submissions', sa.Column('like_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('submissions', sa.Column('interaction_flowers', sa.Integer(), server_default='0', nullable=False))
    op.add_column('submissions', sa.Column('upload_rewarded', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('submissions', sa.Column('risk_flag', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('submissions', sa.Column('last_like_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(op.f('ck_submissions_interaction_flowers_cap'), 'submissions',
                               'interaction_flowers <= 1000')
    op.create_index('ix_submissions_event_status_like_count', 'submissions',
                    ['event_id', 'status', sa.text('like_count DESC')])
    op.create_index('ix_submissions_user_upload_day', 'submissions', ['user_id', 'upload_day'])

    # ledger
    op.add_column('flower_ledger', sa.Column('idem_key', sa.String(length=100), nullable=True))
    op.add_column('flower_ledger', sa.Column('rule_version_id', sa.Integer(), nullable=True))
    op.create_unique_constraint(op.f('uq_flower_ledger_idem_key'), 'flower_ledger', ['idem_key'])
    op.create_foreign_key(op.f('fk_flower_ledger_rule_version_id_flower_rule_versions'), 'flower_ledger',
                          'flower_rule_versions', ['rule_version_id'], ['id'])

    op.create_table(
        'likes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('submission_id', sa.Integer(), nullable=False),
        sa.Column('author_id', sa.Integer(), nullable=False),
        sa.Column('event_id', sa.Integer(), nullable=False),
        sa.Column('sharer_id', sa.Integer(), nullable=True),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('invalid_reason', sa.String(length=200), nullable=True),
        sa.Column('generation', sa.Integer(), server_default='1', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('invalidated_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_likes_user_id_users')),
        sa.ForeignKeyConstraint(['submission_id'], ['submissions.id'], name=op.f('fk_likes_submission_id_submissions')),
        sa.ForeignKeyConstraint(['author_id'], ['users.id'], name=op.f('fk_likes_author_id_users')),
        sa.ForeignKeyConstraint(['event_id'], ['events.id'], name=op.f('fk_likes_event_id_events')),
        sa.ForeignKeyConstraint(['sharer_id'], ['users.id'], name=op.f('fk_likes_sharer_id_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_likes')),
        sa.UniqueConstraint('user_id', 'submission_id', name='uq_likes_user_submission'),
    )
    op.create_index('ix_likes_submission_id_created_at', 'likes', ['submission_id', 'created_at'])
    op.create_index('ix_likes_user_id_day', 'likes', ['user_id', 'day'])
    op.create_index(op.f('ix_likes_sharer_id'), 'likes', ['sharer_id'])

    op.create_table(
        'daily_checkins',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_daily_checkins_user_id_users')),
        sa.PrimaryKeyConstraint('user_id', 'day', name=op.f('pk_daily_checkins')),
    )

    op.create_table(
        'creation_days',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('submission_id', sa.Integer(), nullable=False),
        sa.Column('streak_pos', sa.Integer(), nullable=False),
        sa.Column('awarded', sa.Integer(), server_default='0', nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_creation_days_user_id_users')),
        sa.ForeignKeyConstraint(['submission_id'], ['submissions.id'],
                                name=op.f('fk_creation_days_submission_id_submissions')),
        sa.PrimaryKeyConstraint('user_id', 'day', name=op.f('pk_creation_days')),
    )

    op.create_table(
        'invitations',
        sa.Column('invitee_id', sa.Integer(), nullable=False),
        sa.Column('inviter_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('first_submission_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('rewarded_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['invitee_id'], ['users.id'], name=op.f('fk_invitations_invitee_id_users')),
        sa.ForeignKeyConstraint(['inviter_id'], ['users.id'], name=op.f('fk_invitations_inviter_id_users')),
        sa.ForeignKeyConstraint(['first_submission_id'], ['submissions.id'],
                                name=op.f('fk_invitations_first_submission_id_submissions')),
        sa.PrimaryKeyConstraint('invitee_id', name=op.f('pk_invitations')),
    )
    op.create_index(op.f('ix_invitations_inviter_id'), 'invitations', ['inviter_id'])


def downgrade() -> None:
    op.drop_index(op.f('ix_invitations_inviter_id'), table_name='invitations')
    op.drop_table('invitations')
    op.drop_table('creation_days')
    op.drop_table('daily_checkins')
    op.drop_index(op.f('ix_likes_sharer_id'), table_name='likes')
    op.drop_index('ix_likes_user_id_day', table_name='likes')
    op.drop_index('ix_likes_submission_id_created_at', table_name='likes')
    op.drop_table('likes')

    op.drop_constraint(op.f('fk_flower_ledger_rule_version_id_flower_rule_versions'), 'flower_ledger', type_='foreignkey')
    op.drop_constraint(op.f('uq_flower_ledger_idem_key'), 'flower_ledger', type_='unique')
    op.drop_column('flower_ledger', 'rule_version_id')
    op.drop_column('flower_ledger', 'idem_key')

    op.drop_index('ix_submissions_user_upload_day', table_name='submissions')
    op.drop_index('ix_submissions_event_status_like_count', table_name='submissions')
    op.drop_constraint(op.f('ck_submissions_interaction_flowers_cap'), 'submissions', type_='check')
    for col in ('last_like_at', 'risk_flag', 'upload_rewarded', 'interaction_flowers', 'like_count', 'upload_day'):
        op.drop_column('submissions', col)

    op.drop_column('events', 'voting_ends_at')
    op.alter_column('events', 'like_count', new_column_name='flower_count')

    op.drop_constraint(op.f('ck_users_flower_debt_non_negative'), 'users', type_='check')
    op.drop_column('users', 'frozen_reason')
    op.drop_column('users', 'frozen')
    op.drop_column('users', 'flower_debt')

    op.drop_table('flower_rule_versions')
