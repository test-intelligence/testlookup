"""Tests for scripts/check_doc_menu_paths.py: good and bad menu paths, and the tracked docs."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_doc_menu_paths as checker  # noqa: E402

NAV = """
export const NAV_ITEMS: readonly NavItem[] = [
  { id: 'home', label: 'Home', icon: A, to: '/overview', owns: ['/overview'] },
  {
    id: 'runs',
    label: 'Runs',
    tabs: [
      { to: '/runs', label: 'History' },
      { to: '/live', label: 'Live' },
    ],
  },
]

export const ADMIN_ITEM: NavItem = {
  id: 'admin',
  label: 'Admin',
  to: '/settings',
}
"""

SETTINGS = """
export const SETTINGS_GROUPS: readonly SettingsGroup[] = [
  {
    id: 'account',
    label: 'Account',
    items: [
      { id: 'my-api-keys', label: 'My API keys', description: 'Keys you own', to: '/a', requires: 'engineer' },
    ],
  },
  {
    id: 'project',
    label: 'Project',
    items: [
      { id: 'projects', label: 'Projects', description: "A project's own", to: '/b', requires: 'management' },
      { id: 'api-keys', label: 'Streaming API keys', description: 'CI keys', to: '/c', requires: 'management' },
      { id: 'project-data', label: 'Project data', description: 'Export', to: '/d', requires: 'management' },
    ],
  },
  {
    id: 'security',
    label: 'Security & access',
    items: [
      { id: 'audit', label: 'Audit dashboard', description: 'Who changed what', to: '/e', requires: 'management' },
    ],
  },
]
"""

MENU = checker.load_menu(NAV, SETTINGS)


def problems(text: str, **kwargs) -> list[str]:
    return [f.problem for f in checker.scan_text(text, MENU, **kwargs) if f.problem]


def paths(text: str) -> list[str]:
    return [f.written for f in checker.scan_text(text, MENU)]


class LoadMenuTests(unittest.TestCase):
    def test_reads_sidebar_items_and_not_their_tabs(self):
        self.assertEqual(MENU.sidebar, ("Home", "Runs"))
        self.assertEqual(MENU.admin, "Admin")

    def test_reads_groups_with_their_items(self):
        self.assertEqual(list(MENU.groups), ["Account", "Project", "Security & access"])
        self.assertEqual(MENU.groups["Project"], ("Projects", "Streaming API keys", "Project data"))

    def test_the_real_navigation_files_are_readable(self):
        menu = checker.load_menu()
        self.assertEqual(menu.admin, "Admin")
        self.assertIn("My API keys", menu.groups["Account"])
        self.assertIn("Streaming API keys", menu.groups["Project"])
        self.assertIn("Test cases", menu.sidebar)

    def test_a_file_without_the_groups_is_refused(self):
        with self.assertRaises(ValueError):
            checker.load_menu(NAV, "export const OTHER = []")
        with self.assertRaises(ValueError):
            checker.load_menu("export const OTHER = []", SETTINGS)


class LabelPatternTests(unittest.TestCase):
    """The label pattern reads a quoted string one way only (CodeQL py/redos on pull request 1003)."""

    def test_an_escaped_quote_and_the_other_quote_stay_in_the_label(self):
        source = "label: 'Bob\\'s \"view\"', other: 1, label: \"a 'b' \\\\\""
        self.assertEqual([label for _, label in checker._labels(source)], ["Bob's \"view\"", "a 'b' \\\\"])

    def test_many_backslashes_and_no_closing_quote_are_read_in_linear_time(self):
        # `\\.` and `.` both matched a backslash, so each pair doubled the ways to
        # read the string: 40 pairs took minutes. Steps are counted, not seconds.
        import re

        hostile = "id: 'x', label: '" + "\\a" * 4000
        for pattern in (checker._LABEL, checker._ID_THEN_LABEL):
            self.assertIsNone(re.compile(pattern).search(hostile + "\n"))
        self.assertEqual(checker._labels(hostile), [])
        # One alternative per character: a backslash can only start an escape.
        for pattern in (checker._LABEL, checker._ID_THEN_LABEL):
            self.assertIn(r"(?:\\.|(?!\1)[^\\\n])*", pattern)


class GoodPathTests(unittest.TestCase):
    def test_admin_group_item(self):
        self.assertEqual(problems("Create it under **Admin → Account → My API keys**."), [])

    def test_a_tab_or_button_after_the_item_is_not_checked(self):
        self.assertEqual(problems("**Admin → Project → Streaming API keys → Generate streaming key**"), [])

    def test_a_group_alone_is_on_screen(self):
        self.assertEqual(problems("The pages under **Admin → Project** need a QA lead."), [])

    def test_a_label_with_an_ampersand(self):
        self.assertEqual(problems("See **Admin → Security & access → Audit dashboard** (`/settings/audit`)."), [])

    def test_a_comment_in_a_fenced_block_is_read_and_passes(self):
        text = "```bash\nexport KEY=qai_x   # Admin → Account → My API keys\n```\n"
        self.assertEqual(paths(text), ["Admin → Account → My API keys"])
        self.assertEqual(problems(text), [])

    def test_the_admin_role_in_a_list_of_roles_is_not_a_path(self):
        self.assertEqual(paths("**QA Lead**, **Admin**. Each rank includes the ones below."), [])
        self.assertEqual(paths("You do not see **Admin**, **Runs** or **Home**."), [])

    def test_another_products_settings_are_left_alone(self):
        self.assertEqual(paths("In Claude Desktop, **Settings › Developer › Edit Config**."), [])
        self.assertEqual(paths("GitHub: Settings › General › Features."), [])

    def test_a_word_inside_a_longer_chain_is_not_a_root(self):
        self.assertEqual(paths("raise **Security → Settings → Challenge Passage** to a few hours"), [])
        self.assertEqual(paths("**Admin → Project → Projects → Pipeline Settings → Timeout**"), ["Admin → Project → Projects → Pipeline Settings → Timeout"])

    def test_a_quoted_message_in_a_code_span_is_not_checked(self):
        self.assertEqual(paths("The API answers `Deep investigation is disabled in Settings › AI.`"), [])


class BadPathTests(unittest.TestCase):
    def assert_one(self, text: str, *expected: str, **kwargs) -> None:
        found = problems(text, **kwargs)
        self.assertEqual(len(found), 1, found)
        for part in expected:
            self.assertIn(part, found[0])

    def test_settings_is_not_a_menu(self):
        self.assert_one(
            "Create a key under **Settings → Streaming API keys**.",
            "starts at Settings",
            "**Admin → Project → Streaming API keys**",
        )

    def test_the_other_separators(self):
        for sep in ("›", ">", "->", "»"):
            with self.subTest(sep=sep):
                self.assert_one(f"Settings {sep} Account {sep} My API keys", "**Admin → Account → My API keys**")

    def test_a_name_that_is_on_no_screen(self):
        self.assert_one("under **Settings → API Keys**", "starts at Settings")
        self.assert_one("under **Admin → API Keys**", '"API Keys", which is not a group under Admin')

    def test_an_item_that_is_not_in_the_group(self):
        self.assert_one("**Admin → Project → Webhooks**", '"Webhooks", which is not an item of Project')

    def test_an_item_in_the_wrong_group(self):
        self.assert_one(
            "**Admin → Account → Streaming API keys**",
            "wrong group",
            "**Admin → Project → Streaming API keys**",
        )

    def test_the_group_left_out(self):
        self.assert_one("**Admin → Project data**", "leaves out the group", "**Admin → Project → Project data**")

    def test_the_labels_are_compared_as_written(self):
        self.assert_one("**Admin → Project → Streaming API Keys**", "not an item of Project")

    def test_bold_words_joined_by_commas_or_then(self):
        for text in (
            "Open **Admin**, **Audit dashboard**.",
            "Open **Admin**, then **Audit dashboard**.",
            "Open **Admin** then **Audit dashboard**.",
            "Open **Admin** in the sidebar, then **Audit dashboard**.",
            "Open **Settings**, **Audit dashboard**.",
            "under **Settings, Security & access, Audit dashboard**",
        ):
            with self.subTest(text=text):
                self.assert_one(text, "another form", "**Admin → Security & access → Audit dashboard**")

    def test_plain_words_joined_by_a_comma(self):
        self.assert_one("Change it in Settings, Project data, not here.", "another form", "**Admin → Project → Project data**")

    def test_emphasis_between_the_entries(self):
        self.assert_one("**Settings** → **Project** → **Projects**", "starts at Settings")

    def test_a_link_text(self):
        self.assert_one("[Settings › Projects](/docs/administration#projects)", "**Admin → Project → Projects**")

    def test_a_properties_comment(self):
        self.assert_one(
            "# generated from Settings > API Keys > Generate streaming key.\n",
            "starts at Settings",
            markdown=False,
        )

    def test_the_line_is_reported(self):
        findings = checker.scan_text("fine\n\n**Settings → Projects**\n", MENU)
        self.assertEqual([(f.line, f.written) for f in findings], [(3, "Settings → Projects")])


class CommandTests(unittest.TestCase):
    def run_main(self, *argv: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = checker.main(list(argv))
        return code, output.getvalue()

    def test_a_bad_file_fails_and_names_file_and_line(self):
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "page.md"
            page.write_text("# Keys\n\nUnder **Settings → API Keys**.\n", encoding="utf-8")
            code, output = self.run_main(str(page))
        self.assertEqual(code, 1)
        self.assertIn("page.md:3:", output)
        self.assertIn("1 of 1 menu paths", output)

    def test_a_good_file_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "page.md"
            page.write_text("Under **Admin → Account → My API keys**.\n", encoding="utf-8")
            code, output = self.run_main(str(page))
        self.assertEqual(code, 0)
        self.assertIn("all on screen", output)

    def test_the_tracked_docs_pass(self):
        code, output = self.run_main()
        self.assertEqual(code, 0, output)

    def test_the_tracked_docs_include_every_place_a_reader_meets_a_path(self):
        names = {p.relative_to(checker.ROOT).as_posix() for p in checker.tracked_docs()}
        for name in (
            "README.md",
            "GETTING_STARTED.md",
            "cli/README.md",
            "mcp/README.md",
            "client/README.md",
            "user-guide/administration.md",
            "frontend/src/content/guide/administration.md",
            "client/examples/python/testlookup.properties",
        ):
            self.assertIn(name, names)
        self.assertFalse([n for n in names if n.startswith("docs/reference/")])


if __name__ == "__main__":
    unittest.main()
