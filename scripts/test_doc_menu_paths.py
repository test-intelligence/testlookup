"""Tests for scripts/check_doc_menu_paths.py: good and bad menu paths, the tracked docs and the product text."""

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


def product_problems(source: str, suffix: str = ".tsx") -> list[str]:
    return [f.problem for f in checker.scan_product_text(source, MENU, suffix) if f.problem]


def product_paths(source: str, suffix: str = ".tsx") -> list[tuple[int, str]]:
    return [(f.line, f.written) for f in checker.scan_product_text(source, MENU, suffix)]


class ProductTextTests(unittest.TestCase):
    """Issue 991: what the product itself says names a page as the screen does."""

    def test_a_python_message_with_a_settings_path_fails(self):
        source = 'DETAIL = "Deep investigation is disabled in Settings › AI. Ask an administrator."\n'
        found = product_problems(source, ".py")
        self.assertEqual(len(found), 1, found)
        self.assertIn("starts at Settings", found[0])

    def test_a_python_message_with_the_path_on_screen_passes(self):
        source = 'DETAIL = "Create a key under Admin → Account → My API keys."\n'
        self.assertEqual(product_paths(source, ".py"), [(1, "Admin → Account → My API keys")])
        self.assertEqual(product_problems(source, ".py"), [])

    def test_a_path_split_over_two_literals_or_two_lines_is_one_path(self):
        joined = 'raise ValueError(\n    "Set it in Settings "\n    "> Project data."\n)\n'
        self.assertEqual(product_paths(joined, ".py"), [(2, "Settings > Project data")])
        docstring = 'def f():\n    """The relay saved in Settings ›\n    Project data must be enabled."""\n'
        self.assertEqual(product_paths(docstring, ".py"), [(2, "Settings › Project data")])
        f_string = 'def f(x):\n    return f"agent {x} is disabled (Settings › Projects)"\n'
        self.assertEqual(product_paths(f_string, ".py"), [(2, "Settings › Projects")])

    def test_a_python_comment_is_not_product_text(self):
        source = "x = 1  # the Settings > AI value in force\n# Settings › Projects\n"
        self.assertEqual(product_paths(source, ".py"), [])

    def test_a_python_source_that_cannot_be_tokenised_is_still_read(self):
        source = 'MESSAGE = "Enable it in Settings > Projects."\nbroken = """never closed\n'
        self.assertIn((1, "Settings > Projects"), product_paths(source, ".py"))

    def test_jsx_text_and_a_string_literal_fail(self):
        self.assertEqual(len(product_problems("<p>configure in Settings → Project data</p>\n")), 1)
        self.assertEqual(len(product_problems("export const OFF = 'An admin can turn them on in Settings › Projects.'\n", ".ts")), 1)

    def test_jsx_text_right_after_a_tag_fails(self):
        # The `>` that closes a tag is not a separator of an earlier chain.
        for source in (
            '<Link to="/settings/ai"><Settings className="h-3 w-3" />Settings &gt; Projects</Link>\n',
            "Add one under <strong>Settings → Projects</strong> and try again.\n",
            '          className="underline">Settings › Projects\n',
        ):
            with self.subTest(source=source):
                found = product_problems(source)
                self.assertEqual(len(found), 1, found)
                self.assertIn("starts at Settings", found[0])

    def test_jsx_text_that_wraps_is_one_path(self):
        source = "<p>\n  An administrator creates one under Admin → Project →\n  Streaming API keys, with the project selected.\n</p>\n"
        self.assertEqual(product_paths(source), [(2, "Admin → Project → Streaming API keys")])
        stale = "<p>\n  the flag in Settings ›\n  Projects is off\n</p>\n"
        self.assertEqual(product_paths(stale), [(2, "Settings › Projects")])

    def test_typescript_comments_are_not_product_text(self):
        source = (
            "/** Settings › Project › Expected runs (the page). */\n"
            "// Settings > Projects\n"
            "const url = 'https://example.com/a' // Settings › Projects\n"
            "{/* Settings → Projects */}\n"
        )
        self.assertEqual(product_paths(source), [])

    def test_a_double_slash_inside_a_string_does_not_hide_the_rest_of_the_line(self):
        source = "const hint = 'See https://example.com, then Settings › Projects'\n"
        self.assertEqual(product_paths(source, ".ts"), [(1, "Settings › Projects")])

    def test_code_is_not_a_sentence(self):
        source = (
            "import { Bot, Search, Settings, Sparkles } from 'lucide-react'\n"
            "const [value, setValue] = useState<Settings>(initial)\n"
            "if (config.Settings > limit) return null\n"
            "const icons = [Package, Settings, Shield]\n"
            '<Settings className="h-3 w-3" />\n'
        )
        self.assertEqual(product_paths(source), [])

    def test_the_menu_named_with_no_page_fails(self):
        for sentence in (
            "a QA lead can set one in Settings",
            "should run through the Settings UI",
            "without opening the Settings UI",
            "Open Settings to change it",
        ):
            with self.subTest(sentence=sentence):
                found = product_problems(f"export const TEXT = `{sentence}`\n", ".ts")
                self.assertEqual(len(found), 1, found)
                self.assertIn("names Settings", found[0])
                self.assertIn("no page", found[0])

    def test_the_settings_class_and_another_products_settings_are_left_alone(self):
        self.assertEqual(product_paths('"""Thresholds are read from ``Settings`` (the environment)."""\n', ".py"), [])
        self.assertEqual(product_paths("<p>Open Settings, Developer in Claude Desktop and read the log.</p>\n"), [])
        self.assertEqual(product_paths("<p>Notification settings are in your profile.</p>\n"), [])

    def test_the_docs_keep_their_own_rules(self):
        # "in Settings" alone is refused in product text only; the docs half is unchanged.
        self.assertEqual(paths("The value is kept in Settings for the session."), [])

    def test_an_entry_filled_in_when_the_code_runs_is_not_compared(self):
        self.assertEqual(product_problems("<p>Connect a repository in Admin → Project → {providerLabel(host)} and enable it.</p>\n"), [])
        self.assertEqual(len(product_problems("<p>Connect a repository in Settings → {providerLabel(host)}.</p>\n")), 1)

    def test_a_wrong_item_under_admin_fails_in_product_text_too(self):
        found = product_problems("export const TEXT = 'Turn it on under Admin → Project → Webhooks.'\n", ".ts")
        self.assertEqual(len(found), 1, found)
        self.assertIn('"Webhooks", which is not an item of Project', found[0])

    def test_html_entities_and_escapes_are_read_as_the_reader_sees_them(self):
        source = 'HTML = "Manage your subscriptions in Admin &rarr; Security &amp; access &rarr; Audit dashboard."\n'
        self.assertEqual(product_paths(source, ".py"), [(1, "Admin → Security & access → Audit dashboard")])
        self.assertEqual(product_problems(source, ".py"), [])
        self.assertEqual(len(product_problems('title="enabled via Settings &gt; Projects."\n')), 1)
        self.assertEqual(len(product_problems("const T = 'Settings \\u203a Projects'\n", ".ts")), 1)


class ProductFileTests(unittest.TestCase):
    def test_tests_and_the_guide_are_not_product_text(self):
        for name in (
            "frontend/src/pages/RunsPage.test.tsx",
            "frontend/src/test/fixedWords.test.ts",
            "frontend/src/content/guide/administration.md",
            "frontend/src/content/guide/index.ts",
            "backend/app/tests/test_x.py",
            "cli/tests/test_auth_error_messages.py",
            "mcp/tests/conftest.py",
            "client/go/reporter_test.go",
            "client/java/src/test/java/io/testlookup/ReporterTest.java",
            "cli/README.md",
        ):
            self.assertFalse(checker.is_product_text(name), name)

    def test_the_sources_of_every_interface_are_product_text(self):
        for name in (
            "frontend/src/pages/RunsPage.tsx",
            "frontend/src/hooks/useAIConfig.ts",
            "backend/app/routers/reports.py",
            "backend/app/services/jira_client.py",
            "cli/testlookup_cli/errors.py",
            "mcp/backend_errors.py",
            "client/testlookup_reporter.py",
            "client/js/src/testlookup-reporter.ts",
            "client/java/src/main/java/io/testlookup/TestLookupReporter.java",
        ):
            self.assertTrue(checker.is_product_text(name), name)

    def test_the_tracked_product_files_cover_every_interface(self):
        names = {p.relative_to(checker.ROOT).as_posix() for p in checker.tracked_product_files()}
        for name in (
            "frontend/src/hooks/useAIConfig.ts",
            "backend/app/services/deep_investigation_gate.py",
            "cli/testlookup_cli/errors.py",
            "mcp/backend_errors.py",
            "client/testlookup_reporter.py",
        ):
            self.assertIn(name, names)
        self.assertFalse([n for n in names if ".test." in n or "/tests/" in n or n.startswith("frontend/src/content/guide/")])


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
        code, output = self.run_main("--docs")
        self.assertEqual(code, 0, output)
        self.assertNotIn("product text", output)

    def test_the_product_text_passes(self):
        """The acceptance check of issue 991: no product sentence names a menu path that is not on screen."""
        code, output = self.run_main("--product")
        self.assertEqual(code, 0, output)
        self.assertIn("of product text", output)

    def test_with_no_argument_the_docs_and_the_product_text_are_both_checked(self):
        code, output = self.run_main()
        self.assertEqual(code, 0, output)
        self.assertRegex(output, r"\(\d+ of documentation, \d+ of product text\)")

    def test_a_stale_sentence_in_a_product_file_fails_and_names_file_and_line(self):
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "Card.tsx"
            page.write_text("// a card\n<p>no budget set — configure in Settings → Billing</p>\n", encoding="utf-8")
            message = Path(folder) / "gate.py"
            message.write_text('MESSAGE = "Deep investigation is disabled in Settings › AI."\n', encoding="utf-8")
            code, output = self.run_main(str(page), str(message))
        self.assertEqual(code, 1)
        self.assertIn("Card.tsx:2:", output)
        self.assertIn("gate.py:1:", output)
        self.assertIn("2 of 2 menu paths", output)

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
