"""Test per scripts/source_cli.py — comandi singola-fonte."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.source_cli import main


class TestResolveSource:
    @pytest.mark.pure_unit
    def test_pyproject_local(self, tmp_path: Path, monkeypatch, capsys):
        (tmp_path / "pyproject.toml").write_text(
            """
[tool.observatory]
source_id = "demo"
protocol = "ckan"
base_url = "https://ex.it/api/3/action/package_list"
user_agent = "Browser/1.0"
""",
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)

        # Monkeypatch probe_url: niente rete nel test pure_unit
        from scripts.engine.probe import ProbeResult

        calls: list[tuple[str, str | None]] = []

        def fake_probe(url: str, user_agent: str | None = None, probe=None):
            calls.append((url, user_agent))
            return ProbeResult(status="GREEN", http_code="200")

        monkeypatch.setattr("scripts.engine.probe.probe_url", fake_probe)
        rc = main(["probe", "demo"])
        out = capsys.readouterr().out
        assert rc == 0
        assert "demo" in out
        assert "GREEN" in out
        assert calls == [("https://ex.it/api/3/action/package_list", "Browser/1.0")]

    @pytest.mark.pure_unit
    def test_not_found(self, tmp_path: Path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        rc = main(["probe", "fonte-inesistente"])
        assert rc == 2
        assert "non trovata" in capsys.readouterr().err


class TestStatus:
    @pytest.mark.pure_unit
    def test_status_runs(self, monkeypatch, capsys):
        # Radar centrale potrebbe non esistere nel test — comunque non deve crashare
        monkeypatch.chdir(Path.cwd())
        rc = main(["status"])
        assert rc == 0


class TestInventory:
    @pytest.mark.pure_unit
    def test_inventory_output(self, tmp_path: Path, monkeypatch, capsys):
        (tmp_path / "pyproject.toml").write_text(
            """
[tool.observatory]
source_id = "demo"
protocol = "ckan"
base_url = "https://ex.it/api/3/action/package_list"
""",
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)

        # Mock dispatch: niente rete
        from scripts.collectors.base import CollectorResult

        fake_rows = [
            {"format": "CSV", "title": "Dataset A", "item_name": "a"},
            {"format": "XLSX", "title": "Dataset B", "item_name": "b"},
            {"format": "CSV", "title": "Dataset C", "item_name": "c"},
        ]
        monkeypatch.setattr(
            "scripts.collectors.dispatch",
            lambda sid, cfg, ts: CollectorResult(rows=fake_rows),
        )
        rc = main(["inventory", "demo", "--limit", "2"])
        out = capsys.readouterr().out
        assert rc == 0
        assert "items:  3" in out
        assert "CSV" in out
        assert "Dataset A" in out
        assert "primi 2 item" in out


class TestReport:
    @pytest.mark.pure_unit
    def test_report_local_catalog(self, tmp_path: Path, monkeypatch, capsys):
        reg = tmp_path / "registry"
        reg.mkdir()
        (reg / "catalog.json").write_text(
            json.dumps({"source_id": "demo", "health": {"radar_status": "GREEN"}}),
            encoding="utf-8",
        )
        monkeypatch.chdir(tmp_path)
        rc = main(["report", "demo", "--repo-root", str(tmp_path)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "GREEN" in out

    @pytest.mark.pure_unit
    def test_report_not_found(self, tmp_path: Path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        rc = main(["report", "fonte-inesistente"])
        assert rc == 2
        assert "Nessun report" in capsys.readouterr().err


class TestRun:
    @pytest.mark.pure_unit
    def test_run_output(self, monkeypatch, capsys):
        monkeypatch.setattr(
            "scripts.source_run.run_source",
            lambda sid, **kw: {
                "source_id": sid,
                "outcome": "ok",
                "verdict": "STABLE",
                "rows_total": 10,
                "rows_active": 10,
                "rows_stale": 0,
                "validated": True,
                "validated_groups": 5,
                "last_success_at": "2026-12-03T10:00:00+00:00",
                "error": None,
            },
        )
        rc = main(["run", "demo"])
        out = capsys.readouterr().out
        assert rc == 0
        assert "demo: ok" in out
        assert "gruppi 5" in out

    @pytest.mark.pure_unit
    def test_run_unknown_source(self, monkeypatch, capsys):
        def boom(*args, **kwargs):
            raise ValueError("source_id 'nope' non presente nel registry")

        monkeypatch.setattr("scripts.source_run.run_source", boom)
        rc = main(["run", "nope"])
        assert rc == 2
        assert "non presente nel registry" in capsys.readouterr().err


class TestArtifactCommands:
    """I comandi artifact leggono inventory, validated e report via so-source."""

    @pytest.mark.contract
    def test_search_json(self, monkeypatch, capsys):
        from scripts import inventory_query

        def fake(**kwargs):
            return {
                "filters": {"query": kwargs["query"]},
                "results": [{"source_id": "a", "title": "T"}],
                "returned": 1,
                "has_more": False,
            }

        monkeypatch.setattr(inventory_query, "inventory_search", fake)
        rc = main(["search", "pensioni", "--json"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["returned"] == 1

    @pytest.mark.contract
    def test_find_url_json(self, monkeypatch, capsys):
        from scripts import find_url

        monkeypatch.setattr(
            find_url,
            "find_by_url",
            lambda url: {"query_url": url, "validated_groups": [], "catalog_inventory": []},
        )
        rc = main(["find-url", "https://example.test", "--json"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["query_url"] == "https://example.test"

    @pytest.mark.contract
    def test_check_include_diff_json(self, monkeypatch, capsys):
        from scripts import source_check_query

        monkeypatch.setattr(
            source_check_query,
            "inventory_status",
            lambda source_id=None: {
                "sources": [{"source_id": source_id, "status": "ok"}],
                "captured_at": "2026-12-05",
            },
        )
        monkeypatch.setattr(
            source_check_query,
            "inventory_diff",
            lambda source_id: {"source_id": source_id, "inventory_total": 3},
        )
        rc = main(["check", "--source-id", "aci", "--include-diff", "--json"])
        assert rc == 0
        data = json.loads(capsys.readouterr().out)
        assert data["diff"]["inventory_total"] == 3
