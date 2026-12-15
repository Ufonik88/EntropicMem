"""
test_vault.py — Tests for vault.py, index.py, and retrieval.py.

Uses temporary directories — NEVER touches the live vault.
"""

import os
import random
import sys
import tempfile
from pathlib import Path

import pytest

# Ensure the scripts dir is importable
_SCRIPT_DIR = Path(__file__).resolve().parent.parent / "plugins" / "entropicmem" / "scripts"
sys.path.insert(0, str(_SCRIPT_DIR))

from em_internal.index import VaultIndex
from em_internal.vault import (
    DEFAULT_DOMAINS,
    PROTECTED_PREFIXES,
    Note,
    Vault,
    resolve_vault_path,
)

# ── fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture
def temp_vault():
    """Create a fresh temp vault with 10 test notes across 3 domains."""
    with tempfile.TemporaryDirectory() as td:
        vault_path = Path(td) / "vault"
        index_path = Path(td) / "index.db"
        vault = Vault(vault_path)
        vault.root.mkdir(parents=True, exist_ok=True)

        # Seed the vault files
        for fname in ["AGENTS.md", "SCHEMA.md", "index.md", "log.md"]:
            (vault.root / fname).write_text(f"# {fname}\n\nSeed file.", encoding="utf-8")

        # Create domain dirs
        for domain in DEFAULT_DOMAINS:
            (vault.root / domain).mkdir(exist_ok=True)

        # Create 10 test notes
        notes_data = [
            ("Infrastructure", "Hermes Agent Architecture",
             "Hermes Agent runs agent loop. Uses [[VaultKnox Policy Engine]] and [[Mnemosyne BEAM Memory]].",
             ["infrastructure", "hermes"]),
            ("Infrastructure", "VaultKnox Policy Engine",
             "VaultKnox evaluates security policies. Connected to [[Hermes Agent Architecture]].",
             ["infrastructure", "vaultknox", "security"]),
            ("Infrastructure", "Mnemosyne BEAM Memory",
             "Mnemosyne uses BEAM architecture. Works with [[Hermes Agent Architecture]].",
             ["infrastructure", "mnemosyne", "memory"]),
            ("Infrastructure", "EntropicMem Design",
             "EntropicMem is a durable knowledge layer. Built on [[Mnemosyne BEAM Memory]] and [[Obsidian Vault Pattern]].",
             ["infrastructure", "entropicmem"]),
            ("Infrastructure", "Obsidian Vault Pattern",
             "Vault uses wikilinks and domain folders. See [[EntropicMem Design]] for agent adaptation.",
             ["infrastructure", "vault"]),
            ("Acme Corp", "Alarm Hub 2.4GHz Migration",
             "Migration from RF to Mesh. Requires [[Acme SDK Integration]] and [[Alarm Hub Firmware Update]].",
             ["alarm-systems", "migration"]),
            ("Acme Corp", "Acme SDK Integration",
             "Acme SDK provides REST API. Used in [[Alarm Hub 2.4GHz Migration]]. Works with [[VaultKnox Policy Engine]].",
             ["alarm-systems", "sdk"]),
            ("Acme Corp", "Alarm Hub Firmware Update",
             "Firmware v6.0 enables Mesh. See [[Alarm Hub 2.4GHz Migration]].",
             ["alarm-systems", "firmware"]),
            ("Finance", "Document Architecture",
             "Budget uses bank transaction exports. Documented in [[Obsidian Vault Pattern]].",
             ["finance", "budget"]),
            ("Finance", "Event Budget 2026",
             "Event tracked via [[Document Architecture]]. Key items: venue, catering.",
             ["finance", "event"]),
        ]

        for domain, title, body, tags in notes_data:
            vault.write_note(domain, title, body, tags=tags, domain=domain)

        yield vault, index_path


@pytest.fixture
def temp_vault_indexed(temp_vault):
    """Build index with edges for the temp vault."""
    vault, index_path = temp_vault
    index = VaultIndex(index_path)
    index.rebuild(vault)
    # rebuild() already handles edges via _rebuild_edges
    yield vault, index
    index.close()


# ── vault tests ─────────────────────────────────────────────────────────────

class TestVault:
    def test_resolve_path_default(self, monkeypatch):
        """resolve_vault_path should find ~/Documents/Obsidian Vault if AGENTS.md exists."""
        monkeypatch.delenv("ENTROPICMEM_VAULT_PATH", raising=False)
        monkeypatch.delenv("OBSIDIAN_VAULT_PATH", raising=False)
        path = resolve_vault_path()
        # Should exist (our dev machine has the vault)
        assert "Obsidian Vault" in str(path) or "entropicmem" in str(path)

    def test_resolve_path_explicit(self, monkeypatch, tmp_path):
        """Explicit env var should win."""
        # Compare resolved paths, not raw strings: resolve_vault_path() calls
        # Path.resolve(), which follows symlinks, so "/tmp/x" comes back as
        # "/private/tmp/x" on macOS. Asserting the raw string only passed
        # because CI ran on Linux.
        vault = tmp_path / "test-vault"
        other = tmp_path / "other"
        monkeypatch.setenv("ENTROPICMEM_VAULT_PATH", str(vault))
        monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(other))
        path = resolve_vault_path()
        assert path == vault.resolve()
        assert path != other.resolve()

    def test_write_and_read_note(self, temp_vault):
        vault, _ = temp_vault
        path = vault.write_note(
            "Infrastructure", "Test Note",
            "This is a test body with [[Some Link]].",
            tags=["test", "infrastructure"],
            domain="Infrastructure",
        )
        assert path.suffix == ".md"
        note = vault.read_note(path)
        assert note.title == "Test Note"
        assert "test body" in note.body
        assert note.tags == ["test", "infrastructure"]
        assert note.domain == "Infrastructure"
        assert note.agent is True
        assert note.entropic_id
        assert len(note.entropic_id) == 16

    def test_sanitize(self, temp_vault):
        """Naming convention v2.2.0+: human-readable, case-preserving, whitelist."""
        vault, _ = temp_vault
        assert vault.sanitize("Hello World!") == "Hello World"
        assert vault.sanitize("  Spaces  Test  ") == "Spaces Test"
        # @, %, $ are outside the whitelist → stripped; # is kept
        assert vault.sanitize("Special@Chars#$%") == "Special Chars#"
        assert vault.sanitize("a/b\\c:d*e?f\"g<h>i|j") == "a b c d e f g h i j"
        assert vault.sanitize("") == "untitled"
        # emoji stripped
        assert vault.sanitize("🚀 Launch 🎉 Party") == "Launch Party"
        # all characters stripped → documented fallback
        assert vault.sanitize("@@@") == "untitled"
        assert vault.sanitize("🚀🎉😀") == "untitled"
        assert vault.sanitize("   ") == "untitled"

    def test_sanitize_truncates_on_word_boundary(self, temp_vault):
        vault, _ = temp_vault
        long = "This is a deliberately very long title that keeps going and going " \
               "well past ninety characters to prove truncation works"
        result = vault.sanitize(long)
        assert len(result) <= 90
        assert result.startswith("This is a deliberately very long title")

    def test_make_title_first_sentence(self, temp_vault):
        vault, _ = temp_vault
        assert vault.make_title("Budget sprint 2026-08-05 complete. More detail here.") \
            == "Budget sprint 2026-08-05 complete."
        # 'Fact - ' prefix stripped (old convention)
        assert vault.make_title("Fact - report july earnings submitted. Awaiting deposit.") \
            == "report july earnings submitted."
        # markdown stripped
        assert vault.make_title("**Bold** `code` title. Body continues.") \
            == "Bold code title."
        # emoji stripped
        assert vault.make_title("🚀 Rocket launch scheduled. Details inside.") \
            == "Rocket launch scheduled."

    def test_make_title_never_returns_bare_period(self, temp_vault):
        """Content that is entirely stripped must yield '' — never '.'."""
        vault, _ = temp_vault
        assert vault.make_title("") == ""
        assert vault.make_title("***") == ""
        assert vault.make_title("Fact - ") == ""
        assert vault.make_title("🚀🎉") == ""
        assert vault.make_title("...") == ""
        assert vault.make_title("_~`#") == ""

    def test_write_note_collision_safe(self, temp_vault):
        """Two notes with the same title must not overwrite each other."""
        vault, _ = temp_vault
        p1 = vault.write_note("Knowledge", "Same Title", "First body", tags=[], domain="Knowledge")
        p2 = vault.write_note("Knowledge", "Same Title", "Second body", tags=[], domain="Knowledge")
        assert p1 != p2
        assert (vault.root / p1).exists()
        assert (vault.root / p2).exists()
        assert vault.read_note(p1).body == "First body"
        assert vault.read_note(p2).body == "Second body"

    def test_protected_prefixes(self, temp_vault):
        vault, _ = temp_vault
        for prefix in PROTECTED_PREFIXES:
            assert vault._is_protected(Path(prefix + "test.md")) is True
        assert vault._is_protected(Path("Infrastructure/test.md")) is False

    def test_write_protected_raises(self, temp_vault):
        vault, _ = temp_vault
        with pytest.raises(ValueError, match="write-protected"):
            vault.write_note("_archive", "Test", "body")

    def test_list_notes(self, temp_vault):
        vault, _ = temp_vault
        notes = vault.list_notes()
        assert len(notes) >= 10
        # Should include infrastructure notes (preserving original case)
        infra = [n for n in notes if str(n).lower().startswith("infrastructure/")]
        assert len(infra) >= 5

    def test_linkify(self, temp_vault):
        vault, _ = temp_vault
        # Known titles: "Hermes Agent Architecture" exists
        text = "Hermes Agent Architecture is the core."
        result = vault.linkify(text)
        assert "[[Hermes Agent Architecture]]" in result

    def test_extract_wikilinks(self, temp_vault):
        vault, _ = temp_vault
        text = "See [[Note One]] and [[Note Two]] for details. Also [[Note One]] again."
        links = vault.extract_wikilinks(text)
        assert len(links) == 3  # includes duplicate
        assert "Note One" in links
        assert "Note Two" in links

    def test_frontmatter_roundtrip(self, temp_vault):
        vault, _ = temp_vault
        path = vault.write_note(
            "Knowledge", "Frontmatter Test",
            "Body text here.",
            tags=["test"],
            domain="Knowledge",
            note_type="literature",
            source="url",
            source_url="https://example.com",
        )
        note = vault.read_note(path)
        assert note.note_type == "literature"
        assert note.source == "url"
        assert note.source_url == "https://example.com"

    def test_delete_note(self, temp_vault):
        vault, _ = temp_vault
        path = vault.write_note("Knowledge", "To Delete", "Body", domain="Knowledge")
        assert (vault.root / path).exists()
        vault.delete_note(path)
        assert not (vault.root / path).exists()

    def test_note_to_markdown(self, temp_vault):
        vault, _ = temp_vault
        note = Note(
            path=Path("Infrastructure/test.md"),
            title="Test Title",
            body="Test body content.",
            tags=["tag1"],
            domain="Infrastructure",
            note_type="permanent",
            source="agent",
        )
        md = note.to_markdown()
        assert md.startswith("---")
        assert "title: Test Title" in md  # EM-602: plain text stays plain
        assert "entropic_id:" in md
        assert md.endswith("Test body content.\n")

    def test_is_safe_mode(self, temp_vault):
        vault, _ = temp_vault
        # AGENTS.md was seeded
        assert vault.is_safe_mode() is True


class TestPathContainment:
    """resolve_path is the single containment choke point (fix 7).

    Absolute inputs and dot-dot traversal must be rejected with ValueError;
    containment is resolve() + Path.relative_to (a startswith prefix check
    accepts the sibling directory ``vault-evil/`` next to ``vault/``).
    """

    def _outside_file(self, vault):
        evil = vault.root.parent / "vault-evil" / "evil.md"
        evil.parent.mkdir(parents=True, exist_ok=True)
        evil.write_text("secret outside the vault", encoding="utf-8")
        return evil

    def test_resolve_path_rejects_absolute(self, temp_vault):
        vault, _ = temp_vault
        with pytest.raises(ValueError):
            vault.resolve_path("/etc/passwd")
        with pytest.raises(ValueError):
            vault.resolve_path(str(vault.root.parent / "outside.md"))

    def test_resolve_path_rejects_sibling_dir_prefix_trick(self, temp_vault):
        vault, _ = temp_vault
        self._outside_file(vault)
        # str-startswith would say '/x/vault-evil/evil.md'.startswith('/x/vault')
        with pytest.raises(ValueError):
            vault.resolve_path("../vault-evil/evil.md")

    def test_resolve_path_rejects_dot_dot_traversal(self, temp_vault):
        vault, _ = temp_vault
        for bad in ("../outside.md", "Knowledge/../../outside.md", "..", "../"):
            with pytest.raises(ValueError):
                vault.resolve_path(bad)

    def test_folder_arguments_reject_escape(self, temp_vault):
        vault, _ = temp_vault
        evil = self._outside_file(vault)
        with pytest.raises(ValueError):
            vault.list_notes(folder="../vault-evil")
        with pytest.raises(ValueError):
            vault.search_notes("secret", folder="../vault-evil")
        with pytest.raises(ValueError):
            vault.list_notes(folder=str(evil.parent))

    def test_resolve_path_allows_vault_relative_forms(self, temp_vault):
        vault, _ = temp_vault
        p1 = vault.resolve_path("Knowledge/Index.md")
        p2 = vault.resolve_path(Path("Knowledge/Index.md"))
        p3 = vault.resolve_path("vault://Knowledge/Index.md")
        assert p1 == p2 == p3
        assert vault._contains(p1)

    @pytest.mark.parametrize("bad", ["../vault-evil/evil.md", "/etc/passwd"])
    def test_read_note_and_mutators_are_contained(self, temp_vault, bad):
        vault, _ = temp_vault
        evil = self._outside_file(vault)
        with pytest.raises(ValueError):
            vault.read_note(Path(bad))
        with pytest.raises(ValueError):
            vault.append_note(Path(bad), "appended")
        with pytest.raises(ValueError):
            vault.patch_note(Path(bad), "a", "b")
        with pytest.raises(ValueError):
            vault.delete_note(Path(bad))
        assert evil.read_text(encoding="utf-8") == "secret outside the vault"


class TestPathContainmentFuzz:
    """Generated inputs: resolve_path either refuses or stays inside the vault.

    The contract is total: for ANY string, the result is a ``ValueError`` or a
    path that is inside the vault root after resolution. The generator mixes
    absolute forms, dot-dot chains, both separators, unicode, null bytes and a
    sibling directory whose name shares the vault's prefix -- the shape a plain
    ``startswith`` check wrongly accepts. The seed is fixed, so a failure is
    reproducible.
    """

    _COMPONENTS = [
        "..", ".", "Knowledge", "Index.md", "sub", "vault://", "/", os.sep,
        "\\", "\x00", "🚀", " ", "-evil", "...", "//",
    ]

    def _assert_contained_or_refused(self, vault, relative):
        try:
            resolved = vault.resolve_path(relative)
        except ValueError:
            return False
        assert resolved.is_absolute(), (
            f"{relative!r} returned a relative path: {resolved}"
        )
        assert resolved == resolved.resolve(), (
            f"{relative!r} returned an unresolved path: {resolved}"
        )
        assert vault._contains(resolved), (
            f"{relative!r} resolved outside the vault: {resolved}"
        )
        assert resolved.is_relative_to(vault.root), (
            f"{relative!r} resolved outside the vault: {resolved}"
        )
        assert resolved.resolve().is_relative_to(vault.root), (
            f"{relative!r} resolves outside the vault: {resolved.resolve()}"
        )
        return True

    def test_generated_paths_never_escape_the_vault(self, temp_vault):
        vault, _ = temp_vault
        rng = random.Random(20261211)
        corpus = [
            "../" + vault.root.name + "-evil/evil.md",
            "vault://../" + vault.root.name + "-evil/evil.md",
            str(vault.root.parent / "outside.md"),
            "/etc/passwd",
            "../outside.md",
            "Knowledge/../../outside.md",
            "vault:///etc/passwd",
        ]
        corpus.extend(
            "".join(rng.choice(self._COMPONENTS) for _ in range(rng.randint(0, 6)))
            for _ in range(300)
        )
        outcomes = [self._assert_contained_or_refused(vault, relative)
                    for relative in corpus]
        assert any(outcomes), "the generated corpus must include accepted paths"
        assert not all(outcomes), "the generated corpus must include refused paths"

    def test_absolute_inputs_are_always_refused(self, temp_vault):
        vault, _ = temp_vault
        raws = [
            "/etc/passwd",
            "//etc/passwd",
            os.sep + "outside.md",
            vault.root.as_posix() + "/Index.md",
            "vault://" + vault.root.as_posix() + "/Index.md",
        ]
        for raw in raws:
            with pytest.raises(ValueError):
                vault.resolve_path(raw)
        with pytest.raises(ValueError):
            vault.resolve_path(vault.root / "Index.md")

    def test_a_symlink_inside_the_vault_cannot_escape_it(self, temp_vault):
        vault, _ = temp_vault
        target = vault.root.parent / "outside-target"
        target.mkdir(exist_ok=True)
        (target / "evil.md").write_text("secret outside the vault", encoding="utf-8")
        link = vault.root / "escape-link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks are unavailable on this platform")
        with pytest.raises(ValueError):
            vault.resolve_path("escape-link/evil.md")


# ── index tests ─────────────────────────────────────────────────────────────

class TestIndex:
    def test_rebuild_counts(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        stats = index.get_stats()
        assert stats["note_count"] >= 10
        assert "Infrastructure" in stats["domains"]
        assert stats["domains"]["Infrastructure"] >= 5

    def test_fts_search(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        hits = index.search_fts("Hermes", top_k=5)
        assert len(hits) > 0
        titles = [h.title for h in hits]
        assert "Hermes Agent Architecture" in titles

    def test_fts_domain_filter(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        hits = index.search_fts("Alarm Hub", domain="Acme Corp", top_k=5)
        assert len(hits) >= 2
        for h in hits:
            assert h.domain == "Acme Corp"

    def test_fts_edge_case_empty(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        hits = index.search_fts("nonexistentphrase12345", top_k=5)
        assert len(hits) == 0

    def test_graph_edges_exist(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        edges = index.get_graph_edges()
        assert len(edges) > 0  # at least some wikilinks detected

    def test_get_note(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        # Find the Hermes note's note_id
        hits = index.search_fts("Hermes Agent Architecture", top_k=1)
        assert len(hits) == 1
        note = index.get_note(hits[0].note_id)
        assert note is not None
        assert note["title"] == "Hermes Agent Architecture"
        assert note["domain"] == "Infrastructure"

    def test_delete_note_from_index(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        hits = index.search_fts("Event Budget", top_k=1)
        assert len(hits) == 1
        note_id = hits[0].note_id
        index.delete_note(note_id)
        assert index.get_note(note_id) is None
        # Re-query: the deleted note must be gone from results (unrelated notes
        # may still match the query under token-OR semantics).
        hits2 = index.search_fts("Event Budget", top_k=10)
        assert all(h.note_id != note_id for h in hits2)

    def test_graph_nodes(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        nodes = index.get_graph_nodes(max_nodes=100)
        assert len(nodes) >= 10
        for node in nodes:
            assert "note_id" in node
            assert "title" in node
            assert "importance" in node

    def test_graph_nodes_domain_filter(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        nodes = index.get_graph_nodes(domain="Finance", max_nodes=10)
        assert len(nodes) >= 1
        for node in nodes:
            assert node["domain"] == "Finance"


# ── retrieval tests ─────────────────────────────────────────────────────────

class TestRetrieval:
    @pytest.fixture(autouse=True)
    def setup_import(self):
        """Ensure retrieval module is importable."""
        if _SCRIPT_DIR not in sys.path:
            sys.path.insert(0, str(_SCRIPT_DIR))

    def test_retrieve_composed(self, temp_vault_indexed):
        from em_internal.retrieval import retrieve_composed
        vault, index = temp_vault_indexed
        result = retrieve_composed("Hermes", vault, index, top_k=5)
        assert result.query == "Hermes"
        assert len(result.hits) > 0
        assert result.stats["fts_hits"] > 0
        assert "Hermes Agent Architecture" in [h.title for h in result.hits]

    def test_retrieve_composed_domain(self, temp_vault_indexed):
        from em_internal.retrieval import retrieve_composed
        vault, index = temp_vault_indexed
        result = retrieve_composed("Alarm Hub", vault, index, top_k=5, domain="Acme Corp")
        assert len(result.hits) >= 2
        for h in result.hits:
            assert h.domain == "Acme Corp"

    def test_retrieve_composed_no_results(self, temp_vault_indexed):
        from em_internal.retrieval import retrieve_composed
        vault, index = temp_vault_indexed
        result = retrieve_composed("xyzzy_nonexistent", vault, index, top_k=5)
        assert len(result.hits) == 0

    def test_retrieve_composed_snippets(self, temp_vault_indexed):
        from em_internal.retrieval import retrieve_composed
        vault, index = temp_vault_indexed
        result = retrieve_composed("VaultKnox", vault, index, top_k=3)
        assert result.query == "VaultKnox"
        # snippets are generated from metadata body_preview
        assert isinstance(result.snippets, list)

    def test_retrieve_composed_to_text(self, temp_vault_indexed):
        from em_internal.retrieval import retrieve_composed
        vault, index = temp_vault_indexed
        result = retrieve_composed("Budget", vault, index, top_k=3)
        text = result.to_text()
        assert "Budget" in text
        assert "Results:" in text


# ── CLI tests (basic smoke) ─────────────────────────────────────────────────

class TestCLI:
    def test_cli_init_dry_run(self):
        """CLI init --dry-run should not create any files."""
        import subprocess
        result = subprocess.run(
            [sys.executable, str(_SCRIPT_DIR / "entropicmem.py"),
             "init", "--vault", "/tmp/test-dryrun-vault",
             "--index-db", "/tmp/test-dryrun-index.db",
             "--dry-run"],
            capture_output=True, text=True,
        )
        assert result.returncode == 0
        assert "dry-run" in result.stdout.lower()
        assert not Path("/tmp/test-dryrun-vault").exists()

    def test_cli_version(self):
        import subprocess
        result = subprocess.run(
            [sys.executable, str(_SCRIPT_DIR / "entropicmem.py"), "--version"],
            capture_output=True, text=True,
        )
        assert result.returncode == 0
        assert "entropicmem" in result.stdout

    def test_cli_lint_fresh_vault(self, temp_vault_indexed):
        vault, index = temp_vault_indexed
        index.close()
        import subprocess
        result = subprocess.run(
            [sys.executable, str(_SCRIPT_DIR / "entropicmem.py"), "lint"],
            capture_output=True, text=True,
            env={**os.environ,
                 "ENTROPICMEM_VAULT_PATH": str(vault.root),
                 "ENTROPICMEM_INDEX_DB": str(index.db_path)},
        )
        # Fresh vault with no ops — should have 0 issues
        assert result.returncode == 0 or "0 issues" in result.stdout
