"""What the shipped build must carry.

A downloaded install is not the source tree. v0.6.0 shipped without
`skills/builtin`, so the sidebar — the whole "CO POTRAFI" list in every
screenshot in docs/gui — came up empty: "Nic nie zainstalowano". The build
config is the only place that decides this, so the build config is what the
test reads.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = REPO / "packaging" / "ultron.spec"


def test_the_build_ships_the_builtin_skills():
    """The 35 bundled skills travel with the binary, or the app installs empty."""
    text = SPEC.read_text(encoding="utf-8")
    block = re.search(r"datas = \[(.*?)\]", text, re.S)
    assert block, "ultron.spec no longer defines datas"
    shipped = block.group(1)
    assert "builtin" in shipped and "skills" in shipped, (
        "the frozen build does not ship skills/builtin — the sidebar will be "
        "empty for every download"
    )


def test_the_cli_lists_the_bundled_skills_too(monkeypatch, capsys, tmp_path):
    """`ultron skills` must show what the agent can actually call.

    It listed only user skills, so a fresh install showed nothing while the
    agent had 35 abilities. The release smoke test greps this output for a
    bundled skill name — a build that forgot them must fail there.
    """
    from ultron import cli

    empty = tmp_path / "no-user-skills"
    empty.mkdir()
    monkeypatch.setattr(cli, "user_skills_dir", lambda: empty)

    assert cli.cmd_skills(_Args(action="list")) == 0

    out = capsys.readouterr().out
    assert "daily_briefing" in out, "bundled skills missing from the skills listing"


class _Args:
    def __init__(self, action, name=None):
        self.action = action
        self.name = name
