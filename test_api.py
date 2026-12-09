"""Tests for reading items from a web API.

These start real HTTP servers on this computer, so they exercise the same
network code the tool uses, without touching the internet.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from inventory_report import (
    API_TOKEN_ENV,
    Item,
    fetch_items,
    item_from_record,
    items_from_json,
    load_items,
    main,
    parse_whole_number,
)
from serve_sample import make_server

WIDGET = Item("A-1", "Widget", on_hand=3, sold_last_30_days=30)
WIDGET_JSON = {"sku": "A-1", "name": "Widget", "on_hand": 3, "sold_last_30_days": 30}


def run_in_background(server):
    # A short poll interval makes shutdown() return quickly after each test.
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def sample_api():
    """The demo server from serve_sample.py, serving one item."""
    server = make_server([WIDGET], port=0)
    yield run_in_background(server)
    server.shutdown()
    server.server_close()


@pytest.fixture
def scripted_api():
    """A server whose replies the test sets: path -> (status, headers, body).

    It also records the headers of every request it receives.
    """
    replies = {}
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(dict(self.headers))
            status, headers, body = replies[self.path]
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = run_in_background(server)

    def reply(path, body, status=200, headers=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        replies[path] = (status, headers or {}, body)
        return base + path

    reply.seen = seen
    yield reply
    server.shutdown()
    server.server_close()


def test_fetch_reads_items_from_the_demo_server(sample_api):
    assert fetch_items(f"{sample_api}/items") == [WIDGET]


def test_fetch_accepts_an_object_with_an_items_list(scripted_api):
    url = scripted_api("/wrapped", {"items": [WIDGET_JSON], "page": 1})
    assert fetch_items(url) == [WIDGET]


def test_fetch_sends_the_token_as_a_bearer_header(scripted_api):
    url = scripted_api("/items", [WIDGET_JSON])
    fetch_items(url, token="s3cret")
    assert scripted_api.seen[-1]["Authorization"] == "Bearer s3cret"


def test_fetch_sends_no_authorization_header_without_a_token(scripted_api):
    url = scripted_api("/items", [WIDGET_JSON])
    fetch_items(url)
    assert "Authorization" not in scripted_api.seen[-1]


def test_fetch_reports_an_http_error(sample_api):
    with pytest.raises(ValueError, match="404"):
        fetch_items(f"{sample_api}/nope")


def test_fetch_reports_a_response_that_is_not_json(scripted_api):
    url = scripted_api("/html", b"<html>Sign in</html>")
    with pytest.raises(ValueError, match="did not return JSON"):
        fetch_items(url)


def test_fetch_reports_json_that_is_not_a_list_of_items(scripted_api):
    url = scripted_api("/object", {"error": "nope"})
    with pytest.raises(ValueError, match="list of items"):
        fetch_items(url)


def test_fetch_names_the_bad_item(scripted_api):
    bad = dict(WIDGET_JSON, on_hand="lots")
    url = scripted_api("/items", [WIDGET_JSON, bad])
    with pytest.raises(ValueError, match="item 2: on_hand must be a whole number"):
        fetch_items(url)


def test_fetch_does_not_follow_a_redirect_or_pass_the_token_on(scripted_api):
    target = scripted_api("/elsewhere", [WIDGET_JSON])
    url = scripted_api("/moved", b"", status=302, headers={"Location": target})
    with pytest.raises(ValueError, match="302"):
        fetch_items(url, token="s3cret")
    assert len(scripted_api.seen) == 1


def test_fetch_reports_a_server_that_is_not_running():
    closed = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = closed.server_address[1]
    closed.server_close()
    with pytest.raises(ValueError, match="could not read"):
        fetch_items(f"http://127.0.0.1:{port}/items")


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "items.json", "http://"])
def test_fetch_only_accepts_http_and_https_addresses(url):
    with pytest.raises(ValueError, match="not an http or https address"):
        fetch_items(url)


def test_fetch_will_not_send_a_token_over_plain_http_to_another_computer():
    # Refused before any connection is made, so this never touches the network.
    with pytest.raises(ValueError, match="plain http"):
        fetch_items("http://example.com/items", token="s3cret")


@pytest.mark.parametrize("value, expected", [(12, 12), ("12", 12), (" 12 ", 12), (12.0, 12), (0, 0)])
def test_whole_numbers_are_accepted(value, expected):
    assert parse_whole_number(value, "on_hand") == expected


@pytest.mark.parametrize("value", [3.7, "3.7", "lots", "", True, False, None, [1], float("inf")])
def test_anything_else_is_not_a_whole_number(value):
    with pytest.raises(ValueError, match="on_hand must be a whole number"):
        parse_whole_number(value, "on_hand")


def test_record_names_every_missing_field():
    with pytest.raises(ValueError, match="missing on_hand, sold_last_30_days"):
        item_from_record({"sku": "A-1", "name": "Widget", "on_hand": None})


def test_json_item_that_is_not_an_object_is_an_error():
    with pytest.raises(ValueError, match="item 1: expected an object"):
        items_from_json(["A-1"], "the API")


def test_short_csv_row_names_the_missing_field(tmp_path):
    path = tmp_path / "inventory.csv"
    path.write_text("sku,name,on_hand,sold_last_30_days\nA-1,Widget,5\n", encoding="utf-8")
    with pytest.raises(ValueError, match="row 2: missing sold_last_30_days"):
        load_items(path)


def test_main_url_prints_the_report(sample_api, capsys):
    assert main(["--url", f"{sample_api}/items"]) == 0
    assert "A-1" in capsys.readouterr().out


def test_main_reads_the_token_from_the_environment(scripted_api, monkeypatch, capsys):
    monkeypatch.setenv(API_TOKEN_ENV, "from-env")
    assert main(["--url", scripted_api("/items", [WIDGET_JSON])]) == 0
    assert scripted_api.seen[-1]["Authorization"] == "Bearer from-env"
    assert "from-env" not in "".join(capsys.readouterr())


def test_main_url_failure_is_reported_as_an_error(sample_api, capsys):
    assert main(["--url", f"{sample_api}/nope"]) == 1
    assert "error:" in capsys.readouterr().err


def test_main_refuses_a_file_and_a_url_together(tmp_path, capsys):
    assert main([str(tmp_path / "inventory.csv"), "--url", "http://127.0.0.1/items"]) == 2
    assert "not both" in capsys.readouterr().err


def test_main_url_can_still_save_a_csv(sample_api, tmp_path):
    out = tmp_path / "report.csv"
    assert main(["--url", f"{sample_api}/items", "--csv", str(out)]) == 0
    assert "A-1,Widget,3,30,low,3.0,27" in out.read_text(encoding="utf-8")
