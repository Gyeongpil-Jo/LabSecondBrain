"""clip-bridge.mjs with the real node binary (docs 03 7.3, 1.4).

The bridge is a parser only: it reads the fetched page bytes on stdin, gets
the final page URL and Content-Type as ``=``-style arguments, and writes one
JSON object and a newline to stdout. A missing ``node`` or ``node_modules`` is
a test failure, not a skip.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from backend.core.proc import ToolResult, run_tool

NODE_TOOLS_DIR = Path(__file__).resolve().parents[1] / "node_tools"
BRIDGE = NODE_TOOLS_DIR / "clip-bridge.mjs"
REQUIRED_PACKAGES = ("defuddle", "linkedom")
MINIMUM_NODE_MAJOR = 24
BRIDGE_TIMEOUT_S = 20.0
MAX_BYTES = 5_242_880
EXIT_OK = 0
EXIT_BAD_INPUT = 2
EXIT_TOO_LARGE = 7
EXIT_NO_CONTENT = 9
SUCCESS_KEYS = {
    "ok",
    "url",
    "title",
    "author",
    "published",
    "description",
    "site",
    "domain",
    "language",
    "wordCount",
    "contentMarkdown",
    "metaTags",
}
STRING_KEYS = SUCCESS_KEYS - {"ok", "wordCount", "metaTags"}
SCRIPT_MARKER = "LSB_SCRIPT_EXECUTED"
NETWORK_MARKER = "LSB_NETWORK_ATTEMPT"
BLOCKED_REQUEST_NOTICE = "clip-bridge: blocked network request"
ARTICLE_URL = "https://journal.example.org/articles/paper.html"
UTF8_HTML = "text/html; charset=utf-8"
JS_SHELL_HTML = (
    b'<html><body><div id="root"></div><script src="/app.js"></script></body></html>'
)

ARTICLE_HTML = f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <title>Josephson Junction Critical Current in Graphene</title>
  <meta name="author" content="Minsu Kim">
  <meta name="description" content="Critical current of graphene junctions.">
  <meta property="og:site_name" content="Example Journal">
  <meta name="citation_doi" content="10.1234/example.5678">
  <meta property="article:published_time" content="2024-03-15T00:00:00Z">
  <script>
    process.stderr.write("{SCRIPT_MARKER}");
    console.log("{SCRIPT_MARKER}");
    globalThis.fetch("https://evil.example.net/{SCRIPT_MARKER}");
  </script>
</head>
<body>
<nav><a href="/">Home</a> <a href="/about">About</a></nav>
<article>
  <h1>Josephson Junction Critical Current in Graphene</h1>
  <p>We measured the critical current of ballistic graphene Josephson junctions
  encapsulated in hexagonal boron nitride across several devices and gate
  voltages, and compared the product with the superconducting gap of the leads.
  The fabrication follows <a href="/methods/fabrication">the methods page</a>
  and the supplement in <a href="supplement.html#s2">section S2</a>.</p>
  <h2>Measurement setup</h2>
  <p>그래핀 조셉슨 접합의 임계 전류를 10 mK에서 측정했다. 게이트 전압에 따라
  임계 전류가 단조 증가하며 초전도 갭과의 관계를 확인했다.</p>
  <p>The product of critical current and normal resistance is
  <math><semantics><mrow><mi>I</mi></mrow>
  <annotation encoding="application/x-tex">I_c R_n = \\pi \\Delta / 2e</annotation>
  </semantics></math> in the short junction limit.</p>
  <h2>Analysis code</h2>
  <pre><code class="language-python">def critical_current(v):
    return 2 * v</code></pre>
  <h2>Results</h2>
  <table>
    <thead><tr><th>Device</th><th>Ic (nA)</th></tr></thead>
    <tbody><tr><td>JJ-01</td><td>120</td></tr><tr><td>JJ-02</td><td>95</td></tr></tbody>
  </table>
  <p>Figure 2 shows the Fraunhofer pattern of device JJ-01 at base temperature,
  recorded while sweeping the perpendicular magnetic field slowly.</p>
  <img src="img/fig2.png" alt="Fraunhofer pattern">
</article>
<footer>Copyright Example Journal</footer>
</body>
</html>
"""

# defuddle has site extractors that call third-party endpoints for X status
# URLs when async extraction is enabled; the bridge must not.
X_STATUS_URL = "https://x.com/someuser/status/1234567890"
X_STATUS_HTML = f"""<!doctype html>
<html><head><title>A post</title>
<link rel="canonical" href="{X_STATUS_URL}"></head>
<body><article><p>Short post about graphene superconductivity measured
yesterday in the dilution refrigerator.</p></article></body></html>
"""

NETWORK_PROBE_JS = f"""
import net from "node:net";
const report = (what) => process.stderr.write("{NETWORK_MARKER} " + what + "\\n");
globalThis.fetch = async (input) => {{
  report("fetch " + String(input));
  throw new Error("network disabled by test probe");
}};
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {{
  report("socket");
  return connect.apply(this, args);
}};
"""


def node_binary() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.fail("node is not on PATH; the clip bridge needs Node 24 or later")
    return node


def run_bridge(
    stdin: bytes,
    *,
    base_url: str | None = ARTICLE_URL,
    content_type: str | None = UTF8_HTML,
    max_bytes: int | str = MAX_BYTES,
    extra_args: Sequence[str] = (),
    node_args: Sequence[str] = (),
) -> ToolResult:
    argv = [node_binary(), *node_args, str(BRIDGE)]
    if base_url is not None:
        argv.append(f"--base-url={base_url}")
    if content_type is not None:
        argv.append(f"--content-type={content_type}")
    argv.append(f"--max-bytes={max_bytes}")
    argv.extend(extra_args)
    return run_tool(argv, stdin=stdin, timeout_s=BRIDGE_TIMEOUT_S)


def output_of(result: ToolResult) -> dict[str, Any]:
    """The single JSON object the bridge must print, followed by one newline."""
    text = result.stdout.decode("utf-8")
    assert text.endswith("\n"), text[-200:]
    assert text.count("\n") == 1, "stdout must hold exactly one line"
    document = json.loads(text)
    assert isinstance(document, dict)
    return document


def assert_failure(result: ToolResult, code: str, exit_code: int) -> None:
    document = output_of(result)
    assert result.returncode == exit_code, result.stderr.decode("utf-8", "replace")
    assert document["ok"] is False
    assert document["error"]["code"] == code
    assert isinstance(document["error"]["message"], str)


def parse_article() -> tuple[ToolResult, dict[str, Any]]:
    result = run_bridge(ARTICLE_HTML.encode("utf-8"))
    return result, output_of(result)


# --- environment -----------------------------------------------------------------


def test_bridge_runtime_is_node_24_with_pinned_packages_installed() -> None:
    version = run_tool([node_binary(), "--version"], timeout_s=BRIDGE_TIMEOUT_S)
    major = int(re.match(r"v(\d+)\.", version.stdout.decode()).group(1))

    assert major >= MINIMUM_NODE_MAJOR
    assert BRIDGE.is_file()
    for package in REQUIRED_PACKAGES:
        manifest = NODE_TOOLS_DIR / "node_modules" / package / "package.json"
        assert manifest.is_file(), f"{package} is missing: run npm ci in node_tools"


# --- successful parse ------------------------------------------------------------


def test_bridge_article_returns_documented_fields_only() -> None:
    result, document = parse_article()

    assert result.returncode == EXIT_OK
    assert set(document) == SUCCESS_KEYS
    assert document["ok"] is True
    assert document["url"] == ARTICLE_URL
    assert document["title"] == "Josephson Junction Critical Current in Graphene"
    assert document["author"] == "Minsu Kim"
    assert document["description"] == "Critical current of graphene junctions."
    assert document["site"] == "Example Journal"
    assert document["domain"] == "journal.example.org"
    assert document["published"].startswith("2024-03-15")
    assert all(isinstance(document[key], str) for key in STRING_KEYS)
    assert isinstance(document["wordCount"], int) and document["wordCount"] > 0


def test_bridge_meta_tags_are_flat_string_triples() -> None:
    _, document = parse_article()

    tags = document["metaTags"]
    assert {
        "name": "citation_doi",
        "property": "",
        "content": "10.1234/example.5678",
    } in tags
    assert all(set(tag) == {"name", "property", "content"} for tag in tags)
    assert all(isinstance(value, str) for tag in tags for value in tag.values())


def test_bridge_article_markdown_keeps_structure_code_table_and_math() -> None:
    _, document = parse_article()

    markdown = document["contentMarkdown"]
    assert re.search(r"^## Measurement setup$", markdown, re.MULTILINE)
    assert "```python\ndef critical_current(v):\n    return 2 * v\n```" in markdown
    assert re.search(r"^\| Device \| Ic \(nA\) \|$", markdown, re.MULTILINE)
    assert re.search(r"^\| JJ-01 \| 120 \|$", markdown, re.MULTILINE)
    assert "$I_c R_n = \\pi \\Delta / 2e$" in markdown


def test_bridge_article_keeps_korean_text_unchanged() -> None:
    _, document = parse_article()

    assert "그래핀 조셉슨 접합의 임계 전류를 10 mK에서 측정했다." in document[
        "contentMarkdown"
    ].replace("\n", " ")


def test_bridge_resolves_relative_links_and_images_against_base_url() -> None:
    _, document = parse_article()

    markdown = document["contentMarkdown"]
    assert "(https://journal.example.org/methods/fabrication)" in markdown
    assert "(https://journal.example.org/articles/supplement.html#s2)" in markdown
    assert (
        "![Fraunhofer pattern](https://journal.example.org/articles/img/fig2.png)"
        in (markdown)
    )


def test_bridge_drops_navigation_and_footer() -> None:
    _, document = parse_article()

    assert "Copyright Example Journal" not in document["contentMarkdown"]


def test_bridge_script_tag_does_not_run() -> None:
    result, document = parse_article()

    assert SCRIPT_MARKER not in result.stderr.decode("utf-8", "replace")
    assert SCRIPT_MARKER not in document["contentMarkdown"]
    assert result.stdout.decode("utf-8").count(SCRIPT_MARKER) == 0


def test_bridge_missing_metadata_is_empty_string() -> None:
    html = (
        "<html><body><article><p>Plain notes about a cooldown of the fridge "
        "with no metadata at all in the page head.</p></article></body></html>"
    )

    document = output_of(run_bridge(html.encode("utf-8")))

    assert document["ok"] is True
    assert document["author"] == ""
    assert document["published"] == ""
    assert document["description"] == ""
    assert document["metaTags"] == []


def test_bridge_image_only_page_is_content() -> None:
    html = '<html><body><article><img src="/plot.png" alt=""></article></body></html>'

    result = run_bridge(html.encode("utf-8"))

    assert result.returncode == EXIT_OK
    assert output_of(result)["ok"] is True


def test_bridge_makes_no_network_request(tmp_path: Path) -> None:
    probe = tmp_path / "network_probe.mjs"
    probe.write_text(NETWORK_PROBE_JS, encoding="utf-8")
    probe_args = [f"--import={probe.as_uri()}"]
    control = run_tool(
        [
            node_binary(),
            *probe_args,
            "-e",
            "fetch('https://example.org').catch(() => {})",
        ],
        timeout_s=BRIDGE_TIMEOUT_S,
    )

    result = run_bridge(
        X_STATUS_HTML.encode("utf-8"), base_url=X_STATUS_URL, node_args=probe_args
    )

    stderr = result.stderr.decode("utf-8", "replace")
    assert NETWORK_MARKER in control.stderr.decode("utf-8")
    assert result.returncode == EXIT_OK
    assert output_of(result)["ok"] is True
    assert NETWORK_MARKER not in stderr
    # The bridge's own refusing fetch was not even attempted (useAsync: false).
    assert BLOCKED_REQUEST_NOTICE not in stderr


@pytest.mark.parametrize("declared_in", ["meta", "content_type"])
def test_bridge_decodes_euc_kr(declared_in: str) -> None:
    meta = '<meta charset="euc-kr">' if declared_in == "meta" else ""
    html = (
        f"<html><head>{meta}<title>한글 제목</title></head><body><article>"
        "<p>측정 결과를 정리한 문서입니다. 임계 전류가 게이트 전압에 따라 "
        "증가했습니다.</p></article></body></html>"
    )
    content_type = "text/html" if declared_in == "meta" else "text/html; charset=EUC-KR"

    document = output_of(run_bridge(html.encode("euc-kr"), content_type=content_type))

    assert document["title"] == "한글 제목"
    assert "임계 전류가 게이트 전압에 따라" in document["contentMarkdown"]


# --- failures ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"   \n\t  ",
        b"<html><body></body></html>",
        JS_SHELL_HTML,
    ],
)
def test_bridge_empty_input_reports_no_content(body: bytes) -> None:
    assert_failure(run_bridge(body), "no_content", EXIT_NO_CONTENT)


def test_bridge_oversized_input_reports_too_large() -> None:
    body = b"<p>" + b"a" * MAX_BYTES + b"</p>"

    assert_failure(run_bridge(body), "too_large", EXIT_TOO_LARGE)


def test_bridge_input_at_limit_is_accepted() -> None:
    body = ARTICLE_HTML.encode("utf-8")

    result = run_bridge(body, max_bytes=len(body))

    assert result.returncode == EXIT_OK
    assert_failure(run_bridge(body, max_bytes=len(body) - 1), "too_large", 7)


@pytest.mark.parametrize(
    "body",
    [
        b'{"html": "<p>broken',
        b'{"url": "https://example.org", "html": ',
        bytes(range(256)) * 4,
    ],
)
def test_bridge_malformed_input_reports_no_content(body: bytes) -> None:
    """stdin is page bytes, not JSON: broken JSON or binary noise is no page."""
    assert_failure(run_bridge(body), "no_content", EXIT_NO_CONTENT)


@pytest.mark.parametrize(
    ("base_url", "max_bytes", "extra_args"),
    [
        (None, MAX_BYTES, []),
        ("", MAX_BYTES, []),
        ("file:///etc/passwd", MAX_BYTES, []),
        ("javascript:alert(1)", MAX_BYTES, []),
        ("not a url", MAX_BYTES, []),
        (ARTICLE_URL, "abc", []),
        (ARTICLE_URL, "0", []),
        (ARTICLE_URL, MAX_BYTES, ["--url=https://example.org"]),
        (ARTICLE_URL, MAX_BYTES, ["/etc/hosts"]),
    ],
)
def test_bridge_invalid_arguments_report_bad_input(
    base_url: str | None, max_bytes: int | str, extra_args: list[str]
) -> None:
    result = run_bridge(
        ARTICLE_HTML.encode("utf-8"),
        base_url=base_url,
        max_bytes=max_bytes,
        extra_args=extra_args,
    )

    assert_failure(result, "bad_input", EXIT_BAD_INPUT)


def test_bridge_unknown_charset_falls_back_to_utf8() -> None:
    body = ARTICLE_HTML.encode("utf-8")

    result = run_bridge(body, content_type="text/html; charset=x-no-such-charset")

    assert result.returncode == EXIT_OK
    assert "그래핀" in output_of(result)["contentMarkdown"]
