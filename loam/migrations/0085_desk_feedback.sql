-- The Desk's feedback and its conversations (ADR 0040): what an editor reads beside a beat's candidates.

-- Feedback stored beside a beat's pages, never in them (a published page never changes): an example's verdict from the
-- interview (`verdict`), "I'd have wanted this" on a left-out row (`wanted`, undone by `undone_at`), a brief changed by
-- talking it over (`brief`) and a check-in's answers (`check_in`). Its value is JSON, kept short by loam.desk.add_event.
CREATE TABLE desk_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    beat_id INTEGER NOT NULL REFERENCES desk_beat (id),
    kind TEXT NOT NULL CHECK (kind IN ('verdict', 'wanted', 'brief', 'check_in')),
    document_id TEXT,
    story_id INTEGER REFERENCES desk_story (id),
    value_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    undone_at TEXT
);
CREATE INDEX desk_event_beat ON desk_event (beat_id, kind, id);

-- A beat's own Desk conversations (its interview, "Talk it over", its check-ins): the only chats an editor reads, and
-- only through desk_inputs. NULL: any other chat, which no agent reads.
ALTER TABLE conversation ADD COLUMN desk_beat_id INTEGER REFERENCES desk_beat (id);
CREATE INDEX conversation_desk_beat ON conversation (desk_beat_id) WHERE desk_beat_id IS NOT NULL;
