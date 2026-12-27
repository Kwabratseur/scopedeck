# SPDX-License-Identifier: GPL-3.0-or-later
import re
from pathlib import Path

from scopedeck import dsp, sequence

TEXT = (Path(__file__).parent.parent / "docs" / "writing-sequences.md").read_text(encoding="utf-8")


def test_example_in_the_documentation_works():
    assert sequence.parse(re.search(r"```yaml\n(.*?)```", TEXT, re.S).group(1))["id"] == "relay-coil"


def test_every_block_is_documented():
    missing = [op for op in [*dsp.SIGNAL_OPS, *dsp.MEASURE_OPS] if f"`{op}`" not in TEXT]
    assert missing == []
