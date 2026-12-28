"""Test per scripts/referenced_urls.py — probe centralizzato URL referenziati."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts.referenced_urls import (
    LocalConfig,
    build_change_log,
    compare_validators,
    load_workspace_configs,
    parse_topic_index,
    probe_kind,
    probe_targets,
    probe_url_validators,
    resolve_targets,
    run_watch,
)


def _probe(
    *,
    status: int | None = 200,
    etag: str | None = "v1",
    last_modified: str | None = None,
    content_length: int | None = 100,
    error: str | None = None,
    error_kind: str | None = None,
) -> dict[str, Any]:
    return {
        "status_code": status,
        "method": "head",
        "etag": etag,
        "last_modified": last_modified,
        "content_length": content_length,
        "content_type": "text/csv",
        "final_url": "https://example.test/file.csv",
        "error": error,
        "error_kind": error_kind,
    }


def _cfg(repo: str, slug: str, text: str) -> LocalConfig:
    return LocalConfig(repo=repo, slug=slug, path=f"{repo}/datasets/{slug}/dataset.yml", text=text)


YML_OK = """
dataset:
  name: demo
  source_id: demo_src
  years: [2024, 2025]
raw:
  sources:
    - name: file
      type: http_file
      args:
        url: "https://example.test/files/{year}.csv"
        filename: "input.csv"
"""


class TestParseTopicIndex:
    @pytest.mark.pure_unit
    def test_canonical_dict_of_lists(self):
        data = {
            "datasets": {
                "Fonte A": [
                    {"slug": "a1", "source_id": "a", "registry_source": "repo-a"},
                    {"slug": "a2", "source_id": "a", "registry_source": "repo-a"},
                ],
                "Fonte B": [{"slug": "b1", "source_id": "b", "registry_source": "repo-b"}],
            }
        }
        entries = parse_topic_index(data)
        assert entries == [
            {"slug": "a1", "source_id": "a", "repo": "repo-a"},
            {"slug": "a2", "source_id": "a", "repo": "repo-a"},
            {"slug": "b1", "source_id": "b", "repo": "repo-b"},
        ]

    @pytest.mark.pure_unit
    def test_dedup_and_skip_missing_slug(self):
        data = {
            "datasets": [
                {"slug": "x", "source_id": "s", "registry_source": "r"},
                {"slug": "x", "source_id": "s", "registry_source": "r"},
                {"source_id": "no-slug", "registry_source": "r"},
            ]
        }
        assert parse_topic_index(data) == [{"slug": "x", "source_id": "s", "repo": "r"}]

    @pytest.mark.pure_unit
    def test_invalid_shape(self):
        assert parse_topic_index({"datasets": "nope"}) == []


class TestResolveTargets:
    @pytest.mark.pure_unit
    def test_resolves_year_and_dedups_url(self):
        text = """
dataset:
  name: demo
  years: [2024, 2025]
raw:
  sources:
    - name: f
      type: http_file
      args: {url: "https://example.test/files/{year}.csv"}
"""
        text2 = """
dataset:
  name: other
  years: [2023]
raw:
  sources:
    - name: f
      type: http_file
      args: {url: "https://example.test/files/2025.csv"}
"""
        entries = [
            {"slug": "demo", "source_id": "src", "repo": "repo-a"},
            {"slug": "other", "source_id": "src2", "repo": "repo-b"},
        ]
        configs = [_cfg("repo-a", "demo", text), _cfg("repo-b", "other", text2)]
        out = resolve_targets(entries, configs)
        assert list(out["targets"]) == ["https://example.test/files/2025.csv"]
        target = out["targets"]["https://example.test/files/2025.csv"]
        assert target["template"] == "https://example.test/files/{year}.csv"
        assert target["year"] == 2025
        assert [d["slug"] for d in target["datasets"]] == ["demo", "other"]
        assert out["stats"]["config_found"] == 2
        assert out["stats"]["datasets_with_url_refs"] == 2

    @pytest.mark.pure_unit
    def test_config_missing_and_non_url(self):
        text = """
dataset:
  name: sdmx_ds
  years: [2025]
raw:
  sources:
    - name: flow
      type: sdmx
      args: {agency: ESTAT, flow: DEMO}
"""
        entries = [
            {"slug": "sdmx_ds", "source_id": "s", "repo": "repo"},
            {"slug": "missing", "source_id": "s", "repo": "repo"},
        ]
        out = resolve_targets(entries, [_cfg("repo", "sdmx_ds", text)])
        assert out["targets"] == {}
        assert out["stats"]["config_missing"] == 1
        assert out["stats"]["no_url_refs"] == 1

    @pytest.mark.pure_unit
    def test_unresolved_template_without_year(self):
        text = """
dataset:
  name: demo
raw:
  sources:
    - name: f
      type: http_file
      args: {url: "https://example.test/{year}.csv"}
"""
        out = resolve_targets(
            [{"slug": "demo", "source_id": "s", "repo": "repo"}],
            [_cfg("repo", "demo", text)],
        )
        assert out["targets"] == {}
        assert out["unresolved"][0]["reason"] == "no_year_for_placeholder"

    @pytest.mark.pure_unit
    def test_url_suffix_by_year_appended_for_latest_year(self):
        text = """
dataset:
  name: demo
  years: [2023, 2024]
raw:
  sources:
    - name: f
      type: http_file
      args:
        url: "https://example.test/base/"
        url_suffix_by_year:
          2023: "file_2023.csv"
          2024: "file_2024.csv"
"""
        out = resolve_targets(
            [{"slug": "demo", "source_id": "s", "repo": "repo"}],
            [_cfg("repo", "demo", text)],
        )
        assert list(out["targets"]) == ["https://example.test/base/file_2024.csv"]
        target = out["targets"]["https://example.test/base/file_2024.csv"]
        assert target["template"] == "https://example.test/base/"
        assert target["year"] == 2024

    @pytest.mark.pure_unit
    def test_url_suffix_without_year_is_unresolved(self):
        text = """
dataset:
  name: demo
raw:
  sources:
    - name: f
      type: http_file
      args:
        url: "https://example.test/base/"
        url_suffix_by_year:
          2024: "file_2024.csv"
"""
        out = resolve_targets(
            [{"slug": "demo", "source_id": "s", "repo": "repo"}],
            [_cfg("repo", "demo", text)],
        )
        assert out["targets"] == {}
        assert out["unresolved"][0]["reason"] == "no_year_for_url_suffix"

    @pytest.mark.pure_unit
    def test_two_sources_same_base_url_different_suffix_maps_keep_both(self):
        text = """
dataset:
  name: demo
  years: [2025]
raw:
  sources:
    - name: a
      type: http_file
      args:
        url: "https://example.test/base/"
        url_suffix_by_year:
          2025: "a_2025.csv"
    - name: b
      type: http_file
      args:
        url: "https://example.test/base/"
        url_suffix_by_year:
          2025: "b_2025.csv"
"""
        out = resolve_targets(
            [{"slug": "demo", "source_id": "s", "repo": "repo"}],
            [_cfg("repo", "demo", text)],
        )
        assert sorted(out["targets"]) == [
            "https://example.test/base/a_2025.csv",
            "https://example.test/base/b_2025.csv",
        ]
        for target in out["targets"].values():
            assert [d["slug"] for d in target["datasets"]] == ["demo"]
        assert out["stats"]["datasets_with_url_refs"] == 1

    @pytest.mark.pure_unit
    def test_url_suffix_missing_year_key_is_unresolved(self):
        text = """
dataset:
  name: demo
  years: [2025]
raw:
  sources:
    - name: f
      type: http_file
      args:
        url: "https://example.test/base/"
        url_suffix_by_year:
          2024: "file_2024.csv"
"""
        out = resolve_targets(
            [{"slug": "demo", "source_id": "s", "repo": "repo"}],
            [_cfg("repo", "demo", text)],
        )
        assert out["targets"] == {}
        assert out["unresolved"][0]["reason"] == "no_suffix_for_year:2025"

    @pytest.mark.pure_unit
    def test_unresolved_unknown_placeholder(self):
        text = """
dataset:
  name: demo
  years: [2025]
raw:
  sources:
    - name: f
      type: http_file
      args: {url: "https://example.test/{anno}.csv"}
"""
        out = resolve_targets(
            [{"slug": "demo", "source_id": "s", "repo": "repo"}],
            [_cfg("repo", "demo", text)],
        )
        assert out["targets"] == {}
        assert "unresolved_placeholder" in out["unresolved"][0]["reason"]


class TestLoadWorkspaceConfigs:
    @pytest.mark.pure_unit
    def test_scans_dataset_yml_with_repo_name(self, tmp_path: Path):
        repo = tmp_path / "repo-a"
        (repo / ".git").mkdir(parents=True)
        ds = repo / "datasets" / "demo"
        ds.mkdir(parents=True)
        (ds / "dataset.yml").write_text(YML_OK, encoding="utf-8")
        ignored = tmp_path / "node_modules" / "weird"
        ignored.mkdir(parents=True)
        (ignored / "dataset.yml").write_text(YML_OK, encoding="utf-8")

        configs = load_workspace_configs(tmp_path)
        assert [(c.repo, c.slug, c.path) for c in configs] == [
            ("repo-a", "demo", "repo-a/datasets/demo/dataset.yml")
        ]


class TestValidatorComparison:
    @pytest.mark.pure_unit
    def test_etag_wins(self):
        assert compare_validators(_probe(etag="a"), _probe(etag="a")) == "same"
        assert compare_validators(_probe(etag="a"), _probe(etag="b")) == "different"

    @pytest.mark.pure_unit
    def test_last_modified_with_length(self):
        a = _probe(etag=None, last_modified="Mon, 01 Dec 2025 00:00:00 GMT", content_length=10)
        b = _probe(etag=None, last_modified="Mon, 01 Dec 2025 00:00:00 GMT", content_length=10)
        c = _probe(etag=None, last_modified="Mon, 01 Dec 2025 00:00:00 GMT", content_length=11)
        d = _probe(etag=None, last_modified="Tue, 02 Dec 2025 00:00:00 GMT", content_length=10)
        assert compare_validators(a, b) == "same"
        assert compare_validators(a, c) == "different"
        assert compare_validators(a, d) == "different"

    @pytest.mark.pure_unit
    def test_no_common_validator_is_unknown(self):
        assert compare_validators(_probe(etag=None), _probe(etag=None)) == "unknown"
        assert (
            compare_validators(
                _probe(etag=None, last_modified="x"), _probe(etag=None, last_modified=None)
            )
            == "unknown"
        )
        assert compare_validators(None, _probe()) == "unknown"


class TestProbeKind:
    @pytest.mark.pure_unit
    def test_states(self):
        assert probe_kind(_probe()) == "ok_validated"
        assert probe_kind(_probe(etag=None, last_modified=None)) == "ok_no_validators"
        assert probe_kind(_probe(status=404)) == "missing"
        assert probe_kind(_probe(status=410)) == "missing"
        assert probe_kind(_probe(status=503)) == "http_error"
        assert probe_kind(_probe(status=None, error="boom", error_kind="timeout")) == "unreachable"
        assert probe_kind(None) == "unreachable"


class TestProbeErrors:
    @pytest.mark.pure_unit
    def test_wraps_probe_url_headers(self, monkeypatch: pytest.MonkeyPatch):
        import scripts.referenced_urls as ru

        calls: dict[str, Any] = {}

        def fake_probe(url: str, **kwargs: Any) -> dict[str, Any]:
            calls.update({"url": url, **kwargs})
            return {
                "requested_url": url,
                "final_url": url,
                "status_code": 206,
                "content_type": "text/csv",
                "content_disposition": "attachment",
                "content_length": 999,
                "etag": '"abc"',
                "last_modified": None,
                "method": "get_range",
            }

        monkeypatch.setattr(ru, "probe_url_headers", fake_probe)
        info = probe_url_validators("https://example.test/file.csv", timeout=7)
        assert calls["url"] == "https://example.test/file.csv"
        assert calls["timeout"] == 7
        assert info["method"] == "get_range"
        assert info["status_code"] == 206
        assert info["etag"] == '"abc"'
        assert info["content_length"] == 999
        assert info["error"] is None
        assert info["error_kind"] is None

    @pytest.mark.pure_unit
    def test_preserves_error_cause_as_error_kind(self, monkeypatch: pytest.MonkeyPatch):
        from requests.exceptions import Timeout

        import scripts.referenced_urls as ru

        def fake_probe(url: str, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError(f"HEAD failed for {url}") from Timeout("slow")

        monkeypatch.setattr(ru, "probe_url_headers", fake_probe)
        info = probe_url_validators("https://example.test/file.csv")
        assert info["status_code"] is None
        assert info["error_kind"] == "timeout"
        assert info["error"].startswith("RuntimeError: HEAD failed")


class TestChangeLog:
    @pytest.mark.pure_unit
    def test_all_states(self):
        ds = [{"slug": "demo", "source_id": "s", "repo": "repo"}]

        def entry(probe: dict[str, Any]) -> dict[str, Any]:
            return {"datasets": ds, "template": None, "year": None, "probe": probe}

        previous = {
            "generated_at": "2026-12-14T00:00:00+00:00",
            "urls": {
                "https://u/changed": entry(_probe(etag="v1")),
                "https://u/unchanged": entry(_probe(etag="v1")),
                "https://u/unknown": entry(_probe(etag=None)),
                "https://u/removed": entry(_probe(etag="v1")),
                "https://u/missing": entry(_probe(etag="v1")),
                "https://u/error": entry(_probe(etag="v1")),
                "https://u/http": entry(_probe(etag="v1")),
            },
        }
        current = {
            "generated_at": "2026-12-21T00:00:00+00:00",
            "urls": {
                "https://u/changed": entry(_probe(etag="v2")),
                "https://u/unchanged": entry(_probe(etag="v1")),
                "https://u/unknown": entry(_probe(etag=None)),
                "https://u/new": entry(_probe(etag="v1")),
                "https://u/missing": entry(_probe(status=404)),
                "https://u/error": entry(_probe(status=None, error="boom", error_kind="timeout")),
                "https://u/http": entry(_probe(status=503)),
            },
        }
        log = build_change_log(previous, current)
        states = {u.rsplit("/", 1)[-1]: e["state"] for u, e in log["urls"].items()}
        assert states == {
            "changed": "changed",
            "unchanged": "unchanged",
            "unknown": "unknown",
            "new": "new",
            "removed": "removed",
            "missing": "missing",
            "error": "unreachable",
            "http": "http_error",
        }
        categories = {u.rsplit("/", 1)[-1]: e["category"] for u, e in log["urls"].items()}
        assert categories == {
            "changed": "change",
            "unchanged": "stable",
            "unknown": "unobserved",
            "new": "config",
            "removed": "config",
            "missing": "health",
            "error": "unobserved",
            "http": "health",
        }
        assert log["baseline"] is False
        assert log["counts"]["changed"] == 1
        assert log["counts"]["unchanged"] == 1
        assert log["counts_by_category"] == {
            "change": 1,
            "stable": 1,
            "config": 2,
            "health": 2,
            "unobserved": 2,
        }
        assert log["urls"]["https://u/error"]["current"]["error_kind"] == "timeout"
        assert log["by_dataset"]["demo"]["states"]["changed"] == 1

    @pytest.mark.pure_unit
    def test_baseline_when_no_previous(self):
        ds = [{"slug": "demo", "source_id": "s", "repo": "repo"}]
        current = {
            "generated_at": "2026-12-21T00:00:00+00:00",
            "urls": {
                "https://u/a": {
                    "datasets": ds,
                    "template": None,
                    "year": None,
                    "probe": _probe(),
                }
            },
        }
        log = build_change_log(None, current)
        assert log["baseline"] is True
        assert log["counts"] == {"new": 1}
        assert log["counts_by_category"] == {"config": 1}
        assert log["urls"]["https://u/a"]["state"] == "new"


class TestProbeTargets:
    @pytest.mark.pure_unit
    def test_normalises_and_captures_errors(self):
        targets = {
            "https://u/ok": {"url": "https://u/ok"},
            "https://u/fail": {"url": "https://u/fail"},
        }

        def fake(url: str) -> dict[str, Any]:
            if url.endswith("fail"):
                raise RuntimeError("HEAD failed")
            return _probe(etag="abc")

        probes = probe_targets(targets, probe_fn=fake, workers=2)
        assert probes["https://u/ok"]["etag"] == "abc"
        assert probes["https://u/fail"]["error"] == "RuntimeError: HEAD failed"
        assert probes["https://u/fail"]["status_code"] is None
        assert probes["https://u/fail"]["error_kind"] == "other"


class TestRunWatch:
    @pytest.mark.pure_unit
    def test_end_to_end_with_previous(self, tmp_path: Path):
        configs = [_cfg("repo-a", "demo", YML_OK)]
        topic_index = {
            "datasets": {
                "Demo": [
                    {
                        "slug": "demo",
                        "source_id": "demo_src",
                        "registry_source": "repo-a",
                    }
                ]
            }
        }
        out_dir = tmp_path / "out"
        probe_state = {"etag": "v1"}

        def fake_probe(url: str) -> dict[str, Any]:
            return _probe(etag=probe_state["etag"])

        snap1, log1 = run_watch(
            topic_index=topic_index,
            configs=configs,
            out_dir=out_dir,
            probe_fn=fake_probe,
            workers=1,
        )
        assert log1["baseline"] is True
        assert len(snap1["urls"]) == 1
        assert (out_dir / "latest.json").exists()
        assert (out_dir / "change_log.json").exists()

        probe_state["etag"] = "v2"
        snap2, log2 = run_watch(
            topic_index=topic_index,
            configs=configs,
            out_dir=out_dir,
            probe_fn=fake_probe,
            workers=1,
        )
        assert log2["baseline"] is False
        assert log2["counts"] == {"changed": 1}
        assert snap2["urls"]["https://example.test/files/2025.csv"]["probe"]["etag"] == "v2"
        saved = json.loads((out_dir / "change_log.json").read_text(encoding="utf-8"))
        assert saved["counts"] == {"changed": 1}
