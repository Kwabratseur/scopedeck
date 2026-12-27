# SPDX-License-Identifier: GPL-3.0-or-later
"""Sequences and recordings come from other people, so nothing in them may become HTML."""

import time
from html.parser import HTMLParser

from scopedeck import report, runner, sequence

EVIL = "</text></svg><img src=x onerror=alert(1)>"


class Tags(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.seen = set()
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.seen.add(tag)
        self.seen.update(name for name, _ in attrs if name.startswith("on"))


def test_text_from_a_sequence_never_becomes_html(bench):
    scope, driver = bench
    text = f"""
schema: 1
id: evil
name: '{EVIL}'
about: '{EVIL}'
params: {{p: {{label: '{EVIL}', default: '{EVIL}', choices: ['{EVIL}', b], unit: '{EVIL}'}}}}
inputs: {{x: {{label: '{EVIL}', quantity: voltage, range: 5}}}}
record: {{span: 0.1, points: 12000}}
steps: [{{id: one, do: '{EVIL}'}}]
signals: {{y: {{op: scale, of: x, factor: 1, unit: '{EVIL}'}}, z: {{op: absolute, of: y, label: '{EVIL}'}}}}
measure: {{m: {{op: rms, of: y, label: '{EVIL}'}}}}
verdict: [{{status: warn, say: '{EVIL}'}}]
plots: [{{title: '{EVIL}', show: [y, z], lines: [{{at: 1, label: '{EVIL}'}}]}}]
"""
    run = runner.Run(driver, sequence.parse(text), None, None, scope.play).start()
    while run.active:
        run.proceed()
        time.sleep(0.02)
    assert run.phase == "done", run.error
    run.captures["one"].meta["model"] = EVIL
    page = report.build(run)
    assert page.count("&lt;img src=x") >= 10  # it is all there, as text
    assert not Tags(page).seen & {"img", "script", "onerror"}
    assert "default-src 'none'" in page
