"""Setup must never write through an operator-managed AGENTS.md symlink."""

from skcapstone import codex_setup


def _shared(tmp_path):
    shared = tmp_path / "AGENTS.md"
    shared.write_text("# Shared node instructions\n")
    return shared


def test_codex_setup_leaves_symlinked_agents_md_alone(tmp_path):
    shared = _shared(tmp_path)
    codex = tmp_path / ".codex"
    codex.mkdir()
    (codex / "AGENTS.md").symlink_to(shared)

    actions = codex_setup.ensure_codex_setup(home=codex, agent_name="jarvis")

    assert shared.read_text() == "# Shared node instructions\n"
    assert (codex / "AGENTS.md").is_symlink()
    assert not any("AGENTS.md" in a for a in actions)
    ok, detail = codex_setup.check_codex_setup(home=codex)
    assert ok, detail


def test_pi_setup_leaves_symlinked_agents_md_alone(tmp_path):
    shared = _shared(tmp_path)
    pi = tmp_path / ".pi" / "agent"
    pi.mkdir(parents=True)
    (pi / "AGENTS.md").symlink_to(shared)

    codex_setup.ensure_pi_setup(home=pi, agent_name="jarvis")

    assert shared.read_text() == "# Shared node instructions\n"


def test_codex_setup_still_writes_a_regular_file(tmp_path):
    codex = tmp_path / ".codex"

    codex_setup.ensure_codex_setup(home=codex, agent_name="jarvis")

    text = (codex / "AGENTS.md").read_text()
    assert codex_setup.START_MARKER in text
