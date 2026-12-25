import threading
from dataclasses import replace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from test_service import ready, w  # noqa: F401  (fixtures)

from labfork.dashboard import server


def test_the_page_shows_the_journal_escaped_and_only_to_this_computer(ready):  # noqa: F811
    lab = ready.s.lab_fork("a", "k3s-two-node")
    ready.s.journal.save_lab(replace(lab, error="<script>"))
    running = server(ready.folder, 0)
    threading.Thread(target=running.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{running.server_port}/"
    text = urlopen(url).read().decode()
    assert "k3s-two-node-v1" in text and "&lt;script&gt;" in text and "<script>" not in text
    with pytest.raises(HTTPError, match="403"):
        urlopen(Request(url, headers={"Host": "evil.example:1"}))
    with pytest.raises(HTTPError, match="501"):
        urlopen(Request(url, data=b"x"))
    running.shutdown()
    running.server_close()
