"""A-012 ① 배포 스크립트 수용 기준 — 가짜 dart·gcloud로 돌려 무엇을 부르는지 본다(실제 배포는 하지 않는다)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _bash() -> str:
    # Windows의 System32\bash.exe는 WSL이다 — Git Bash를 git 옆에서 찾는다.
    if os.name == "nt":
        git = shutil.which("git")
        for parent in Path(git).resolve().parents if git else []:
            if (parent / "bin" / "bash.exe").is_file():
                return str(parent / "bin" / "bash.exe")
        pytest.fail("Git Bash를 찾지 못했다")
    return shutil.which("bash") or pytest.fail("bash가 없다")


@pytest.fixture
def run(tmp_path):
    for d in ("scripts", "assets/data", "assets/form6", "stub"):
        (tmp_path / d).mkdir(parents=True)
    shutil.copy(ROOT / "scripts/deploy_mcp.sh", tmp_path / "scripts")
    shutil.copytree(ROOT / "agent_skills/manuals", tmp_path / "agent_skills/manuals")
    (tmp_path / "assets/data/findchem_data.json").write_text("{}")
    (tmp_path / "assets/form6/form6_constants.json").write_text("{}")
    stubs = {
        # dart compile exe ... -o <파일>
        "dart": 'echo "dart $*" >> calls.txt\nfor a; do last="$a"; done\n: > "$last"\n',
        "gcloud": 'echo "gcloud $*" >> calls.txt\necho https://stub\n',
    }
    for name, body in stubs.items():
        (tmp_path / "stub" / name).write_text("#!/usr/bin/env bash\n" + body, newline="\n")
        (tmp_path / "stub" / name).chmod(0o755)

    def _run(*args):
        r = subprocess.run(
            [_bash(), "-c", 'export PATH="$PWD/stub:$PATH"; exec bash scripts/deploy_mcp.sh "$@"', "_", *args],
            cwd=tmp_path, capture_output=True, encoding="utf-8", timeout=60,
        )
        calls = tmp_path / "calls.txt"
        return r, calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    _run.dir = tmp_path
    return _run


def _services(calls):
    out = []
    for c in calls:
        w = c.split()
        if w[0] == "gcloud":
            assert w[1] == "run"
            out.append(w[w.index("deploy" if "deploy" in w else "describe") + 1])
    return out


def test_stage_only_매뉴얼이_모두_들어가고_배포하지_않는다(run):
    r, calls = run("--stage-only")
    assert r.returncode == 0, r.stderr
    src = {p.name: p.read_bytes() for p in (ROOT / "agent_skills/manuals").iterdir()}
    assert src
    assert {p.name: p.read_bytes() for p in (run.dir / "build/mcp/manuals").iterdir()} == src
    docker = (run.dir / "build/mcp/Dockerfile").read_text(encoding="utf-8")
    assert "COPY manuals /app/manuals" in docker and "ENV MANUALS_DIR=/app/manuals" in docker
    assert not [c for c in calls if c.startswith("gcloud")]


def test_시험용_옵션은_시험용_서비스만_부른다(run):
    r, calls = run("--test")
    assert r.returncode == 0, r.stderr
    assert _services(calls) == ["findchem-mcp-test"] * 2
    assert (run.dir / "build/mcp/manuals").is_dir()


def test_옵션_없으면_운영_서비스(run):
    r, calls = run()
    assert r.returncode == 0, r.stderr
    assert _services(calls) == ["findchem-mcp"] * 2


def test_운영에는_매뉴얼이_들어가지_않는다(run):
    r, _ = run()
    assert r.returncode == 0, r.stderr
    docker = (run.dir / "build/mcp/Dockerfile").read_text(encoding="utf-8")
    assert not (run.dir / "build/mcp/manuals").exists()
    assert 'ENV MANUALS_DIR=""\n' in docker and "COPY manuals" not in docker
    assert docker.rstrip().endswith('CMD ["/app/server"]')


@pytest.mark.parametrize("args", [("--tset",), ("test",), ("",), ("--test", "--stage-only")])
def test_모르는_옵션은_아무것도_하지_않고_끝낸다(run, args):
    r, calls = run(*args)
    assert r.returncode == 2
    assert "배포하지 않았다" in r.stderr
    assert calls == []
    assert not (run.dir / "build").exists()
