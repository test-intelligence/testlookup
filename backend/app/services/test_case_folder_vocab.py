"""Test case folders: their flag, limits, sentences and the rules for a name and a path (TM-6 L1). Pure."""
from __future__ import annotations

import unicodedata
from typing import Iterable, Optional

from app.core.test_library_vocab import NO_FOLDER as NO_FOLDER

FLAG = "test_case_folders"

#: ``entity_type`` of a folder's rows in the audit trail.
ENTITY = "test_case_folder"

SEPARATOR = "/"
MAX_DEPTH = 6
NAME_MAX = 100
PATH_KEY_MAX = 700
#: The most folders one project has.
MAX_FOLDERS = 2_000

#: How a move out of every folder reads in the audit trail and the activity feed.
NO_FOLDER_LABEL = "no folder"
#: How a version reads whose folder is gone.
DELETED_FOLDER_LABEL = "Deleted folder"

#: What the first folders are made from (B6).
SUITE, FEATURE_AREA = "suite", "feature_area"
SETUP_SOURCES: tuple[str, ...] = (SUITE, FEATURE_AREA)
#: The most cases one set-up moves.
SETUP_MAX_CASES = 20_000

OFF = "Folders are off for this project."
NEEDS_PROJECT = "Choose a project: folders are per project."
NOT_FOUND = "Folder not found"
NOT_IN_PROJECT = "That folder is not in this project."
NAME_EMPTY = "Give the folder a name."
NAME_TOO_LONG = "A folder's name is at most 100 characters."
NAME_SLASH = "A folder's name cannot hold a slash (/)."
NAME_CONTROL = "A folder's name is one line of text."
PATH_TOO_LONG = "The folder's full path is too long: shorten a name in it."
TOO_DEEP = "Folders go at most 6 levels deep."
TAKEN = "There is already a folder named \"{name}\" here."
INTO_ITSELF = "A folder cannot be moved into itself or into a folder below it."
TOO_MANY = "A project has at most 2,000 folders."
FILTER_NEEDS_PROJECT = "Choose a project to filter by folder."
FILTER_INVALID = "folder must be a folder's id, or none."
SETUP_SOURCE_INVALID = "source must be suite or feature_area."
SETUP_TOO_MANY = "{count} test cases are in no folder: at most 20,000 can be moved at once. Create folders and move them in parts."


class FolderNameError(ValueError):
    """A name or path the rules refuse; its text is the sentence to show."""


def clean_name(value: str) -> str:
    """The name as it is kept: one line, single spaces, 1 to 100 characters, no slash."""
    name = " ".join(unicodedata.normalize("NFC", value).split())
    if not name:
        raise FolderNameError(NAME_EMPTY)
    if SEPARATOR in name:
        raise FolderNameError(NAME_SLASH)
    if not name.isprintable():
        raise FolderNameError(NAME_CONTROL)
    if len(name) > NAME_MAX:
        raise FolderNameError(NAME_TOO_LONG)
    return name


def key_of(path: str) -> str:
    """A path for comparisons: two that differ only in capitals are the same folder."""
    return path.lower()


def join(parent_path: Optional[str], name: str) -> str:
    return f"{parent_path}{SEPARATOR}{name}" if parent_path else name


def split_path(text: str) -> list[str]:
    """``Checkout / Payments`` as its names, each judged by :func:`clean_name`; an empty text is no folder.

    A slash at the start or the end, and two in a row, are forgiven.
    """
    names = [clean_name(part) for part in text.split(SEPARATOR) if part.strip()]
    if len(names) > MAX_DEPTH:
        raise FolderNameError(TOO_DEEP)
    if len(key_of_names(names)) > PATH_KEY_MAX:
        raise FolderNameError(PATH_TOO_LONG)
    return names


def key_of_names(names: Iterable[str]) -> str:
    return key_of(SEPARATOR.join(names))


def ancestors(names: Iterable[str]) -> list[str]:
    """The path of every level: ``["a", "b"]`` gives ``["a", "a/b"]``."""
    paths: list[str] = []
    for name in names:
        paths.append(join(paths[-1] if paths else None, name))
    return paths
