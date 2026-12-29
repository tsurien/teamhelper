"""WBS 2.10 반영: 경고 이력과 몸무게의 원문 추적을 없앤다.

- guidance_events: 위험한 음식을 먹었다고 할 때마다 전체를 경고하므로 이력이 필요 없다(NFR-024).
- weight_measurements.source_message_id, raw_text: 조회에 쓰지 않는다.
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# 되돌릴 때만 쓰는 0001의 정의
_GUIDANCE_EVENTS = """
CREATE TABLE guidance_events (
  id uuid NOT NULL,
  user_id uuid NOT NULL,
  pet_id uuid NOT NULL,
  event_type varchar(20) NOT NULL,
  evidence_status varchar(10) NOT NULL,
  message_id uuid,
  knowledge_document_id uuid,
  dedupe_key varchar(200),
  created_at timestamptz DEFAULT now() NOT NULL,
  CONSTRAINT pk_guidance_events PRIMARY KEY (id),
  CONSTRAINT uq_guidance_events_dedupe UNIQUE (pet_id, dedupe_key),
  CONSTRAINT ck_guidance_events_evidence CHECK (evidence_status IN ('found', 'not_found', 'error')),
  CONSTRAINT ck_guidance_events_type CHECK (event_type IN ('food_warning', 'food_answer', 'disease_answer', 'life_stage_card')),
  CONSTRAINT ck_guidance_events_dedupe CHECK (event_type NOT IN ('food_warning', 'life_stage_card') OR dedupe_key IS NOT NULL)
);
ALTER TABLE guidance_events ADD CONSTRAINT fk_guidance_events_pet_id FOREIGN KEY (pet_id, user_id) REFERENCES pets (id, user_id) ON DELETE CASCADE;
ALTER TABLE guidance_events ADD CONSTRAINT fk_guidance_events_message_id FOREIGN KEY (message_id) REFERENCES messages (id) ON DELETE SET NULL;
ALTER TABLE guidance_events ADD CONSTRAINT fk_guidance_events_knowledge_document_id FOREIGN KEY (knowledge_document_id) REFERENCES knowledge.knowledge_documents (id) ON DELETE SET NULL;
CREATE INDEX ix_guidance_events_message_id ON guidance_events (message_id);
CREATE INDEX ix_guidance_events_knowledge_document_id ON guidance_events (knowledge_document_id);
"""


def upgrade() -> None:
    op.execute("DROP TABLE guidance_events")
    op.execute("ALTER TABLE weight_measurements DROP COLUMN source_message_id, DROP COLUMN raw_text")


def downgrade() -> None:
    """0002의 모양으로 되돌린다. 지운 값은 되살리지 않는다."""
    op.execute(
        "ALTER TABLE weight_measurements ADD COLUMN raw_text varchar(200),"
        " ADD COLUMN source_message_id uuid,"
        " ADD CONSTRAINT fk_weight_measurements_source_message_id"
        " FOREIGN KEY (source_message_id) REFERENCES messages (id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX ix_weight_measurements_source_message_id"
        " ON weight_measurements (source_message_id)"
    )
    op.execute(_GUIDANCE_EVENTS)
