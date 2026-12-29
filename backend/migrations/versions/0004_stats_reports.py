"""와이낫: 주간·월간 리포트의 한마디를 저장한다."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_TABLE = """
CREATE TABLE stats_reports (
  id uuid NOT NULL,
  pet_id uuid NOT NULL,
  period varchar(10) NOT NULL,
  start_date date NOT NULL,
  facts_key varchar(64),
  line varchar(200),
  created_at timestamptz DEFAULT now() NOT NULL,
  CONSTRAINT pk_stats_reports PRIMARY KEY (id),
  CONSTRAINT uq_stats_reports_period UNIQUE (pet_id, period, start_date),
  CONSTRAINT ck_stats_reports_period CHECK (period IN ('week', 'month')),
  CONSTRAINT fk_stats_reports_pet_id FOREIGN KEY (pet_id) REFERENCES pets (id) ON DELETE CASCADE
)
"""


def upgrade() -> None:
    op.execute(_TABLE)


def downgrade() -> None:
    op.execute("DROP TABLE stats_reports")
