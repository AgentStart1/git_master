"""Local Git setups shared by the native desktop scenarios."""
from driver import commit_all, git, make_repo


def remote_fixture(isolated_git):
    remote = isolated_git / "remote.git"
    remote.mkdir()
    git(remote, "init", "--bare", "--initial-branch=main")
    seed = make_repo(isolated_git / "seed")
    git(seed, "remote", "add", "origin", str(remote))
    git(seed, "push", "-u", "origin", "main")
    root = isolated_git / "workspace"
    root.mkdir()
    git(root, "clone", str(remote), "project")
    repo = root / "project"
    git(repo, "config", "user.name", "E2E Tests")
    git(repo, "config", "user.email", "e2e@example.invalid")
    git(repo, "config", "core.autocrlf", "false")
    return root, repo, remote, seed


def branching_repo(isolated_git):
    root = isolated_git / "workspace"
    repo = make_repo(root / "project")
    git(repo, "checkout", "-b", "feature")
    (repo / "tracked.txt").write_text("feature work\n", encoding="utf-8")
    commit_all(repo, "Unmerged feature history")
    git(repo, "checkout", "main")
    return root, repo
