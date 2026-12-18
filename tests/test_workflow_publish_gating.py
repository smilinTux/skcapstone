"""Guard rails for CI/publish workflow gating.

Release-workflow invariants, parsed from the GitHub Actions workflow files.

publish.yml uses OIDC Trusted Publishing and reuses the honest Python test
workflow before creating a tag or publishing an artifact. The invariants are:

* publish.yml: a `build` job runs `twine check` (artifact integrity gate),
  and `pypi-publish` depends on `build` and publishes via OIDC (the `pypi`
  environment with `id-token: write`, no PyPI token).
* publish.yml: calls pytest.yml and both tag and build wait for it.
* publish.yml: the npm job keeps the tag -> package.json version sync.
* ci.yml: no `|| true` masking on any test or lint step; the masked test
  job is retired in favor of pytest.yml as the honest required check.
* pytest.yml: exists and runs pytest without any `|| true` masking.
"""

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def _load(name: str) -> dict:
    path = WORKFLOWS / name
    assert path.exists(), f"missing workflow: {path}"
    return yaml.safe_load(path.read_text())


@pytest.fixture(scope="module")
def publish() -> dict:
    return _load("publish.yml")


@pytest.fixture(scope="module")
def ci() -> dict:
    return _load("ci.yml")


class TestPublishGating:
    """publish.yml: OIDC publishing gated on tests and artifact integrity."""

    def test_build_job_runs_twine_check(self, publish):
        assert "build" in publish["jobs"], "publish.yml must have a build job"
        runs = "\n".join(s.get("run", "") or "" for s in publish["jobs"]["build"].get("steps", []))
        assert "twine check" in runs, (
            "build job must run `twine check` as the artifact-integrity gate"
        )

    def test_pypi_publish_gated_on_build(self, publish):
        job = publish["jobs"]["pypi-publish"]
        needs = job.get("needs")
        needs = [needs] if isinstance(needs, str) else (needs or [])
        assert "build" in needs, "pypi-publish must depend on the build job"

    def test_pypi_publish_uses_oidc_no_token(self, publish):
        job = publish["jobs"]["pypi-publish"]
        assert job.get("environment") == "pypi", "pypi-publish must use the `pypi` environment"
        perms = job.get("permissions") or {}
        assert perms.get("id-token") == "write", "pypi-publish must request id-token: write (OIDC)"
        steps_blob = yaml.safe_dump(job.get("steps", []))
        assert "TWINE_PASSWORD" not in steps_blob and "PYPI_TOKEN" not in steps_blob, (
            "Trusted Publishing must not use a PyPI token"
        )
        uses = " ".join(s.get("uses", "") or "" for s in job.get("steps", []))
        assert "pypa/gh-action-pypi-publish" in uses, (
            "pypi-publish must publish via pypa/gh-action-pypi-publish (OIDC)"
        )

    def test_release_waits_for_python_311_and_312(self, publish):
        tests = publish["jobs"]["tests"]
        assert tests["uses"] == "./.github/workflows/pytest.yml"
        for name in ("tag", "build"):
            needs = publish["jobs"][name].get("needs")
            needs = [needs] if isinstance(needs, str) else (needs or [])
            assert "tests" in needs, f"{name} must wait for the Python 3.12 suite"

        build_condition = publish["jobs"]["build"].get("if", "")
        assert "needs.tests.result == 'success'" in build_condition

    def test_pytest_workflow_is_reusable_and_covers_supported_pythons(self):
        workflow = _load("pytest.yml")
        # PyYAML 1.1 parses the unquoted Actions key `on` as boolean true.
        assert "workflow_call" in workflow[True]
        versions = workflow["jobs"]["unit"]["strategy"]["matrix"]["python-version"]
        assert versions == "${{ fromJSON(needs.classify.outputs.matrix) }}"
        matrix_step = next(
            step for step in workflow["jobs"]["classify"]["steps"] if step.get("id") == "matrix"
        )
        # 3.11 was dropped on 2026-11-10 (requires-python >=3.12).
        assert '["3.12"]' in matrix_step["run"]
        assert '"3.11"' not in matrix_step["run"]
        # The push matrix was deliberately narrowed to match the PR matrix on
        # 2026-09-21. 3.10 cannot install at all (the `all` extra needs
        # skwhisper, which floors at 3.11) and 3.13/3.14 die on pgpy's import
        # of imghdr, removed from the stdlib in 3.13. Re-adding any of them
        # here without first fixing that dependency floor makes main
        # permanently unpublishable, which is exactly what happened: every
        # publish run failed while each PR stayed green.
        assert '["3.10","3.11","3.12","3.13","3.14"]' not in matrix_step["run"]

    def test_npm_version_sync_preserved(self, publish):
        """publish-npm came back (2026-12-17) as the thin JS bridge to the CLI.

        It was retired in #101 because it ran on main pushes and fed
        'refs/heads/main' to npm version. It must keep the tag -> package.json
        version sync, which package.json's 0.0.0 placeholder relies on.
        """
        steps = publish["jobs"]["publish-npm"]["steps"]
        runs = "\n".join(s.get("run", "") or "" for s in steps)
        assert "GITHUB_REF#refs/tags/v" in runs, (
            "publish-npm must keep the tag -> package.json version sync"
        )
        assert "needs.tag.outputs.version" in str(steps), (
            "a tag-job release must publish its own version"
        )

    def test_npm_publish_only_after_pypi_and_only_for_a_release(self, publish):
        job = publish["jobs"]["publish-npm"]
        needs = job["needs"] if isinstance(job["needs"], list) else [job["needs"]]
        assert "pypi-publish" in needs, (
            "the bridge must never be ahead of the PyPI release it calls"
        )
        cond = " ".join(str(job["if"]).split())
        assert "needs.pypi-publish.result == 'success'" in cond
        assert (
            "startsWith(github.ref, 'refs/tags/')" in cond
            and "needs.tag.outputs.tagged == 'true'" in cond
        ), "publish-npm must not run for a plain main push (the #101 failure)"


class TestCiHonesty:
    def test_no_or_true_masking_anywhere(self, ci):
        for job_name, job in ci["jobs"].items():
            for step in job.get("steps", []):
                run = step.get("run") or ""
                assert "|| true" not in run, (
                    f"ci.yml job '{job_name}' step masked with '|| true': "
                    f"{step.get('name', run[:60])}"
                )

    def test_masked_test_job_retired(self, ci):
        # The old masked test job is retired; pytest.yml is the honest
        # required check. ci.yml keeps only lint (advisory) and build.
        assert "test" not in ci["jobs"], (
            "ci.yml masked test job should be retired in favor of pytest.yml"
        )

    def test_pytest_yml_is_honest_required_check(self):
        wf = _load("pytest.yml")
        job = wf["jobs"]["unit"]
        assert not job.get("continue-on-error")
        for step in job.get("steps", []):
            assert "|| true" not in (step.get("run") or "")
            if step.get("continue-on-error"):
                # Optional upload bootstrap errors must not mask any test.
                assert step["name"] == "Upload coverage"
                assert step["uses"].startswith("codecov/codecov-action@")
                assert step["with"]["fail_ci_if_error"] is False
                assert "run" not in step

    @pytest.mark.parametrize(
        "mutation", ["job", "pytest", "shell", "coverage-policy", "coverage-action"]
    )
    def test_optional_upload_exception_rejects_masked_tests(self, monkeypatch, mutation):
        workflow = _load("pytest.yml")
        job = workflow["jobs"]["unit"]
        coverage = next(s for s in job["steps"] if s.get("name") == "Upload coverage")
        if mutation == "job":
            job["continue-on-error"] = True
        elif mutation == "pytest":
            step = next(
                s for s in job["steps"] if s.get("name") == "Run complete deterministic unit suite"
            )
            step["continue-on-error"] = True
        elif mutation == "shell":
            coverage["run"] = "python -m pytest tests/"
        elif mutation == "coverage-policy":
            coverage["with"]["fail_ci_if_error"] = True
        else:
            coverage["uses"] = "example/test-action@" + "a" * 40
        monkeypatch.setattr(f"{__name__}._load", lambda _: workflow)
        with pytest.raises(AssertionError):
            self.test_pytest_yml_is_honest_required_check()
