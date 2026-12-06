exclude

How Eva's prompt treats text marked [CONFIRM] (unverified). Code reads this item; it is never sent to the model.
The first word is the setting (default exclude, decided 2026-12-06):
exclude: lines that contain [CONFIRM] are left out of the prompt.
mark: they are sent with the marker, and the guardrails tell Eva to say she will check and to offer a colleague.
