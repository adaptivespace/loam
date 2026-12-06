-- The beats' tab order: yours, by dragging a tab, or Alt+← / Alt+→ on it (PUT /ui/api/desk/beats/order, which
-- writes every live beat's, 0 first). NULL until you first order them: those come after the ordered ones, in the order
-- they were made, so a new beat (NULL) goes last, and the Desk before any ordering reads as it did.
ALTER TABLE desk_beat ADD COLUMN position INTEGER;
