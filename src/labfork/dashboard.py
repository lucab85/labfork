"""A read-only page of the journal, on this computer only. It shows what was recorded; it never asks the machines."""

from __future__ import annotations

import time
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .store.journal import Journal

STYLE = """
:root{color-scheme:light dark;font:15px/1.5 system-ui,sans-serif}
body{max-width:70rem;margin:2rem auto;padding:0 1rem}
h1{font-size:1.4rem;margin:0} h2{font-size:1rem;margin:2rem 0 .5rem} p{opacity:.7;margin:.2rem 0}
.scroll{overflow-x:auto} table{border-collapse:collapse;width:100%} td,th{text-align:left;padding:.4rem .8rem .4rem 0;vertical-align:top;
border-bottom:1px solid color-mix(in srgb,currentColor 15%,transparent)} th{font-weight:600;font-size:.85rem;opacity:.7}
td{font-variant-numeric:tabular-nums} .bad{font-weight:600;color:light-dark(#a3261b,#ff9b8f)} .good{color:light-dark(#1b6b3a,#7ddb9c)}
"""
GOOD, BAD = {"ready", "done"}, {"failed", "interrupted"}


def table(heads: list[str], rows: list[list[Any]]) -> str:
    if not rows:
        return "<p>None.</p>"

    def cell(value: Any) -> str:
        text = str(value)
        kind = "good" if text in GOOD else "bad" if text in BAD else ""
        return f'<td class="{kind}">{escape(text)}</td>'

    head = "".join(f'<th scope="col">{escape(h)}</th>' for h in heads)
    return ('<div class="scroll"><table><thead><tr>' + head + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(map(cell, row)) + "</tr>" for row in rows) + "</tbody></table></div>")


def page(journal: Journal, now: float) -> str:
    labs = [[lab.id, lab.state, lab.template, lab.generation, ", ".join(f"{n} {r.address}" for n, r in lab.nodes.items()),
             f"{(lab.ends_at - now) / 86400:.1f} days, saved" if lab.saved else f"{(lab.expires_at - now) / 60:.0f} min",
             lab.error[:200]] for lab in journal.labs()]
    templates = [[t.id, t.state, t.architecture, t.versions.get("k3s", ""), len(t.points), t.expected[:12], t.error[:200]]
                 for t in journal.templates()]
    operations = [[o.created_at[:19].replace("T", " "), o.kind, o.target, o.phase,
                   ", ".join(f"{k.replace('_', ' ')} {v:.1f}s" for k, v in o.timings.items()), o.error[:200]]
                  for o in reversed(journal.operations(30))]
    return (f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<meta http-equiv="refresh" content="5"><title>LabFork</title><style>{STYLE}</style><body>'
            "<h1>LabFork</h1><p>What the journal recorded. For the machines' health now: <code>labfork lab status NAME</code>.</p>"
            "<h2>Labs</h2>" + table(["Lab", "State", "Template", "Generation", "Nodes", "Expires in", "Error"], labs)
            + "<h2>Templates</h2>" + table(["Template", "State", "Architecture", "K3s", "Points", "Baseline", "Error"], templates)
            + "<h2>Last operations</h2>" + table(["Started (UTC)", "Operation", "Target", "Phase", "Milestones", "Error"], operations))


def server(state: Path, port: int) -> ThreadingHTTPServer:
    journal = Journal(state)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            # another site's page must not read this one through a name that points here
            if (self.headers.get("Host") or "").rpartition(":")[0] not in ("127.0.0.1", "localhost"):
                return self.send_error(403)
            if self.path != "/":
                return self.send_error(404)
            body = page(journal, time.time()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: Any) -> None: ...

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(state: Path, port: int) -> None:
    with server(state, port) as running:
        print(f"http://127.0.0.1:{running.server_port}  (Ctrl-C ends it)")
        running.serve_forever()
