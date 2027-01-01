"""TM-1 I5: the rich text of another tool's export as the plain text a test case holds.

1. The markup is read for what it says: lines, lists, table rows, links, characters.
2. What is not HTML stays as it was written, and so do the lines of a text whose markup makes none.
3. A picture is left out and said; what is no text of the field is dropped.
"""
from __future__ import annotations

import pytest

from app.services import test_case_import_html as html

# ── 1 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("written", "text"), [
    ("step 1 <br/><br/>", "step 1"),                                              # as Zephyr Scale ends a step
    ("one<br>two<br/>three<BR />four", "one\ntwo\nthree\nfour"),
    ("<p>First.</p><p>Second &amp; third.</p>", "First.\nSecond & third."),
    ("<p>A <strong>bold</strong> and <em>slanted</em> <span style='color:red'>word</span></p>", "A bold and slanted word"),
    ("<ul><li>Chrome</li><li>Firefox</li></ul>", "- Chrome\n- Firefox"),
    ("<ol><li>Sign in</li><li>Open <b>Orders</b></li></ol><p>Done</p>", "1. Sign in\n2. Open Orders\nDone"),
    ("<ol><li>Outer<ul><li>Inner</li></ul></li><li>Next</li></ol>", "1. Outer\n- Inner\n2. Next"),
    ("<table><tr><th>User</th><th>Role</th></tr><tr><td>dana</td><td>admin</td></tr></table>", "User | Role\ndana | admin"),
    ('See <a href="https://shop.example.invalid/help">the help page</a>.', "See the help page (https://shop.example.invalid/help)."),
    ('<a href="https://shop.example.invalid/">https://shop.example.invalid/</a><br/>', "https://shop.example.invalid/"),
    ('<a href="https://shop.example.invalid/x"></a> is the address<br/>', "https://shop.example.invalid/x is the address"),
    ('<a href="#top">Back to top</a><br/>', "Back to top"),
    ("a&nbsp;&lt;b&gt;&nbsp;c &#8364; &quot;q&quot;<br/>", 'a <b> c € "q"'),
    ("<p>one</p>\n\n\n<p>two</p>\n", "one\ntwo"),
    ("<p>spread\n   over\tlines</p>", "spread over lines"),                       # in HTML a line break is a space
    ("<div>one</div><div><br></div><div><br></div><div>two</div>", "one\n\ntwo"),  # never more than one empty line
    ("<pre>if x:\n    go()</pre>", "if x:\ngo()"),
    ("<h2>Setup</h2><blockquote>quoted</blockquote>", "Setup\nquoted"),
])
def test_the_markup_is_read_for_what_it_says(written, text):
    assert html.text_of(written) == (text, False)


# ── 2 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("written", [
    "", "Open the basket", "  two\n  lines ", "x < 5 and y > 3", "Rock & roll", "a <- b", "5 <= 6 < 7",
    "Line one\r\nLine two",
])
def test_a_text_with_no_markup_is_given_back_as_it_is(written):
    assert html.text_of(written) == (written, False)


@pytest.mark.parametrize(("written", "text"), [
    ("Enter <username> and <password><br/>", "Enter <username> and <password>"),   # not HTML: somebody's words
    ("Send <Order id=\"7\"/> to the queue<br/>", 'Send <Order id="7"/> to the queue'),
    ("<p>The tag </customer> closes it</p>", "The tag </customer> closes it"),
    # Markup that makes no line: the lines are the ones it was written with.
    ("Given a <b>paid</b> order\nWhen it is refunded\nThen the customer is told", "Given a paid order\nWhen it is refunded\nThen the customer is told"),
    ("AT&amp;T\nsecond line", "AT&T\nsecond line"),
    ("R&D plan\nsecond line", "R&D plan\nsecond line"),
    ("a &lt; b\r\nc", "a < b\nc"),
])
def test_what_is_not_html_stays_as_it_was_written(written, text):
    assert html.text_of(written) == (text, False)


def test_a_text_too_long_to_be_a_cell_is_not_read_at_all():
    long = "<p>x</p>" * (html.MAX_CHARS // 8 + 1)
    assert len(long) > html.MAX_CHARS and html.text_of(long) == (long, False)
    assert html.text_of(long[:html.MAX_CHARS])[0].count("\n") == html.MAX_CHARS // 8 - 1


# ── 3 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("written", "text"), [
    ('step 1 <br/><br/><img src="https://files.example.invalid/e/1" class="fr-fil fr-dib">', "step 1"),
    ('<p>Before <img src="a.png"/> after</p>', "Before after"),
    ("<p>The chart:</p><svg><text>42 %</text></svg><p>is green</p>", "The chart:\nis green"),
    ('<video src="a.mp4">Your browser cannot play it</video>seen<br/>', "seen"),
    ('<img src="only.png">', ""),
])
def test_a_picture_is_left_out_and_said(written, text):
    assert html.text_of(written) == (text, True)


@pytest.mark.parametrize(("written", "text"), [
    ("<p>shown</p><script>alert('x')</script><style>p { color: red }</style>", "shown"),
    ("<!-- a note of the editor -->kept<br/>", "kept"),
    ("<p>a</p><title>not the field's</title>", "a"),
])
def test_what_is_no_text_of_the_field_is_dropped(written, text):
    assert html.text_of(written) == (text, False)


@pytest.mark.parametrize("written", ["<p>never closed", "<ul><li>one<li>two", "text</p></div>", "<b><i>crossed</b></i><br>", "<br", "a <"])
def test_markup_that_is_not_well_formed_is_still_read(written):
    text, pictures = html.text_of(written)
    assert not pictures and isinstance(text, str)
    assert [word for word in ("never closed", "one", "two", "text", "crossed") if word in written] == [
        word for word in ("never closed", "one", "two", "text", "crossed") if word in text]
