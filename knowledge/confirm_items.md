exclude

How MatiX's prompt treats text marked [CONFIRM] (unverified). Code reads this item; it is never sent to the model.
The first word is the setting (default exclude, decided 2026-12-06):
exclude: [CONFIRM: ...] notes are left out and the rest of the line is kept (renderer v4, 2026-12-09); a line with a
bare [CONFIRM] or a marked table row is left out whole.
mark: they are sent with the marker, and the guardrails tell MatiX to say it will check and to offer a colleague.
