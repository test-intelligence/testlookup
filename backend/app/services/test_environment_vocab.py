"""A project's test environments: their types, limits and sentences (TM-5 X6). Pure: no session, no I/O."""
from __future__ import annotations

#: What an environment is, in the order the screens list them. The check constraint of 0288 has the same words.
TYPES: tuple[str, ...] = ("development", "test", "staging", "production", "browser", "device", "other")
NAME_MAX = 100
#: The most environments one project keeps.
MAX_PER_PROJECT = 200
#: The most runs one start opens: one per environment.
MAX_PER_START = 10

NOT_FOUND = "Environment not found"
NOT_IN_PROJECT = "That environment is not in this project."
NAME_NEEDED = "Give the environment a name."
NAME_TAKEN = "This project already has an environment named \"{name}\"."
TOO_MANY = "A project keeps at most 200 environments. Delete one you no longer use."
TOO_MANY_RUNS = "{count} test cases on {environments} environments: start at most 20,000 at a time."
