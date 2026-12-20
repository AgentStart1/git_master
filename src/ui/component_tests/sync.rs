use super::*;

#[gpui::test]
fn divergent_sync_preserves_both_histories(cx: &mut TestAppContext) {
    for pull in [false, true] {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path();
        let remote = p.join("remote.git");
        let local = p.join("local");
        let seed = p.join("seed");
        git(p, &["init", "--bare", "-b", "main", "remote.git"]);
        repo(&local, true);
        git(
            &local,
            &["remote", "add", "origin", remote.to_str().unwrap()],
        );
        git(&local, &["push", "-u", "origin", "main"]);
        repo(&seed, false);
        git(
            &seed,
            &["remote", "add", "origin", remote.to_str().unwrap()],
        );
        git(&seed, &["pull", "origin", "main"]);
        for (path, file, body) in [
            (&seed, "remote.txt", "remote version\n"),
            (&local, "local.txt", "local version\n"),
        ] {
            fs::write(path.join(if pull { "tracked.txt" } else { file }), body).unwrap();
            git(path, &["add", "."]);
            git(path, &["commit", "-m", file]);
        }
        git(&seed, &["push", "origin", "main"]);
        let head = git(&local, &["rev-parse", "HEAD"]);
        let upstream = git(&remote, &["rev-parse", "main"]);
        let work = local.join(if pull { "untracked.txt" } else { "tracked.txt" });
        fs::write(&work, "precious edits\n").unwrap();
        let app = view(cx, &local, DetailTab::GitLog);
        let remote_name = "origin".to_string();
        app.update(cx, |a, cx| {
            a.run_log_action(
                if pull {
                    LogAction::Pull {
                        remote: remote_name,
                    }
                } else {
                    LogAction::Push {
                        remote: remote_name,
                    }
                },
                cx,
            )
        });
        cx.run_until_parked();
        app.read_with(cx, |a, _| {
            assert!(!a.busy && a.status_message.as_ref().unwrap().contains("failed"));
            assert!(a.blocked_action.is_some());
        });
        assert_eq!(git(&remote, &["rev-parse", "main"]), upstream);
        assert_eq!(fs::read_to_string(work).unwrap(), "precious edits\n");
        if pull {
            assert_eq!(
                git(&local, &["diff", "--name-only", "--diff-filter=U"]).trim(),
                "tracked.txt"
            );
            assert_eq!(
                git(&local, &["show", &format!("{}:tracked.txt", head.trim())]),
                "local version\n"
            );
            git(&local, &["rebase", "--abort"]);
        }
        assert_eq!(git(&local, &["rev-parse", "HEAD"]), head);
    }
}

#[test]
fn batch_switch_resolves_defaults_and_continues_after_failure() {
    use crate::batch_ops::{BatchAction, BatchHost};
    for target in ["main", "master", "trunk", "blocked"] {
        let dir = tempfile::tempdir().unwrap();
        let first = dir.path().join("first");
        let second = dir.path().join("second");
        for p in [&first, &second] {
            repo(p, true);
            git(p, &["checkout", "-b", "feature"]);
        }
        fs::write(second.join("untracked.txt"), "keep local\n").unwrap();
        match target {
            "blocked" => {
                fs::write(first.join("tracked.txt"), "feature committed\n").unwrap();
                git(&first, &["commit", "-am", "feature"]);
                fs::write(first.join("tracked.txt"), "dirty work\n").unwrap();
            }
            "master" => {
                git(&first, &["branch", "-m", "main", "master"]);
            }
            "trunk" => {
                git(&first, &["branch", "-D", "main"]);
                git(
                    &first,
                    &["remote", "add", "origin", second.to_str().unwrap()],
                );
                git(
                    &first,
                    &["fetch", "origin", "main:refs/remotes/origin/trunk"],
                );
                git(
                    &first,
                    &[
                        "symbolic-ref",
                        "refs/remotes/origin/HEAD",
                        "refs/remotes/origin/trunk",
                    ],
                );
            }
            _ => {}
        }
        let head = git(&first, &["rev-parse", "HEAD"]);
        let result =
            BatchHost::new(vec![first.clone(), second.clone()], BatchAction::SwitchMain).run();
        assert_eq!(
            result.failed,
            usize::from(target == "blocked"),
            "{}",
            result.message()
        );
        assert_eq!(result.succeeded, 2 - result.failed);
        assert_eq!(git(&second, &["branch", "--show-current"]).trim(), "main");
        assert_eq!(
            fs::read_to_string(second.join("untracked.txt")).unwrap(),
            "keep local\n"
        );
        let branch = git(&first, &["branch", "--show-current"]);
        if target == "blocked" {
            assert_eq!(branch.trim(), "feature");
            assert_eq!(git(&first, &["rev-parse", "HEAD"]), head);
            assert_eq!(
                fs::read_to_string(first.join("tracked.txt")).unwrap(),
                "dirty work\n"
            );
        } else {
            assert_eq!(branch.trim(), target);
            assert!(git(&first, &["status", "--porcelain"]).is_empty());
        }
    }
}

#[test]
fn batch_fetch_retries_only_failed_remote() {
    use crate::batch_ops::{BatchAction, BatchHost};
    let dir = tempfile::tempdir().unwrap();
    let first = dir.path().join("first");
    let second = dir.path().join("second");
    let source = dir.path().join("source");
    repo(&source, true);
    let missing = dir.path().join("missing");
    for p in [&first, &second] {
        repo(p, true);
        git(p, &["remote", "add", "origin", source.to_str().unwrap()]);
    }
    git(
        &first,
        &["remote", "add", "a-broken", missing.to_str().unwrap()],
    );
    git(&source, &["commit", "--allow-empty", "-m", "batch advance"]);
    fs::write(first.join("local.txt"), "keep me").unwrap();
    let result = BatchHost::new(vec![first.clone(), second.clone()], BatchAction::Fetch).run();
    assert_eq!((result.succeeded, result.failed), (2, 1));
    for p in [&first, &second] {
        assert_eq!(
            git(p, &["rev-parse", "origin/main"]),
            git(&source, &["rev-parse", "HEAD"])
        );
        git(p, &["remote", "set-url", "origin", "./must-not-fetch.git"]);
    }
    assert_eq!(
        fs::read_to_string(first.join("local.txt")).unwrap(),
        "keep me"
    );
    repo(&missing, true);
    let retry = BatchHost::retry(BatchAction::Fetch, result.items).run();
    assert_eq!((retry.succeeded, retry.failed), (1, 0));
    assert_eq!(retry.items[0].remote.as_deref(), Some("a-broken"));
    assert!(git(&first, &["remote", "get-url", "origin"]).contains("must-not-fetch"));
}

#[gpui::test]
fn failed_fetch_and_missing_reset_leave_head_intact(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path().join("local");
    let remote = dir.path().join("remote");
    repo(&p, true);
    git(&p, &["remote", "add", "origin", remote.to_str().unwrap()]);
    git(&p, &["checkout", "-b", "local-only"]);
    git(&p, &["commit", "--allow-empty", "-m", "local only"]);
    let head = git(&p, &["rev-parse", "HEAD"]);
    let app = view(cx, &p, DetailTab::GitLog);
    for retry in [false, true] {
        if retry {
            repo(&remote, true);
        }
        app.update(cx, |a, cx| {
            a.blocked_action = None;
            a.do_fetch_selected_remote("origin".into(), cx);
        });
        cx.run_until_parked();
        app.read_with(cx, |a, _| {
            assert!(!a.busy);
            assert!(a.status_message.as_ref().unwrap().contains(if retry {
                "Fetch complete"
            } else {
                "failed"
            }));
        });
        assert_eq!(git(&p, &["rev-parse", "HEAD"]), head);
    }
    assert!(git_ops::reset_to_remote_branch(&p, "origin", "local-only").is_err());
    assert_eq!(git(&p, &["rev-parse", "HEAD"]), head);
    assert_eq!(git(&p, &["branch", "--show-current"]).trim(), "local-only");
}

#[gpui::test]
fn reset_preview_cancel_then_confirm(cx: &mut TestAppContext) {
    for mode in ["dirty", "clean", "missing"] {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("local");
        let source = dir.path().join("source");
        repo(&source, true);
        repo(&p, false);
        git(&p, &["remote", "add", "origin", source.to_str().unwrap()]);
        git(&p, &["pull", "origin", "main"]);
        if mode == "missing" {
            git(&p, &["checkout", "-b", "local-only"]);
        }
        fs::write(p.join("outgoing.txt"), "outgoing").unwrap();
        git(&p, &["add", "."]);
        git(&p, &["commit", "-m", "outgoing"]);
        let head = git(&p, &["rev-parse", "HEAD"]);
        if mode == "dirty" {
            fs::write(p.join("tracked.txt"), "dirty").unwrap();
        }
        let (app, window) = prompt_window(cx, &p, DetailTab::GitLog);
        for confirm in [false, true] {
            window.update(|w, cx| {
                app.update(cx, |a, cx| {
                    a.confirm_reset_selected_to_remote("origin".into(), w, cx)
                })
            });
            window.run_until_parked();
            assert_eq!(git(&p, &["rev-parse", "HEAD"]), head);
            answer(window, confirm, "enter");
            let reset = confirm && mode == "clean";
            assert_eq!(p.join("outgoing.txt").exists(), !reset);
            assert_eq!(
                git(&p, &["rev-parse", "HEAD"]),
                if reset {
                    git(&source, &["rev-parse", "HEAD"])
                } else {
                    head.clone()
                }
            );
            if reset {
                assert!(git(&p, &["status", "--porcelain"]).is_empty());
            }
            if mode == "dirty" {
                assert_eq!(fs::read_to_string(p.join("tracked.txt")).unwrap(), "dirty");
            }
            if confirm && !reset {
                app.read_with(window, |a, _| {
                    assert!(a.status_message.as_ref().unwrap().contains("failed"))
                });
            }
        }
        window.update(|w, _| w.remove_window());
    }
}

#[gpui::test]
fn batch_cancel_then_switch(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    git(p, &["checkout", "-b", "feature"]);
    let (app, window) = prompt_window(cx, p, DetailTab::GitLog);
    for confirm in [false, true] {
        window.update(|w, cx| app.update(cx, |a, cx| a.confirm_batch_switch(w, cx)));
        answer(window, confirm, "enter");
        assert_eq!(
            git(p, &["branch", "--show-current"]).trim(),
            if confirm { "main" } else { "feature" }
        );
        app.read_with(window, |a, _| {
            assert!(
                !a.busy
                    && a.status_message.as_ref().unwrap().contains(if confirm {
                        "1 succeeded, 0 failed"
                    } else {
                        "已取消"
                    })
            )
        });
    }
}

#[gpui::test]
fn fetch_pull_push_through_selected_repository(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let p = root.join("local");
    let source = root.join("source");
    let remote = root.join("remote.git");
    git(root, &["init", "--bare", "-b", "main", "remote.git"]);
    repo(&source, true);
    repo(&p, false);
    for path in [&source, &p] {
        git(path, &["remote", "add", "origin", remote.to_str().unwrap()]);
    }
    git(&source, &["push", "origin", "main"]);
    git(&p, &["pull", "origin", "main"]);
    let original = git(&p, &["rev-parse", "HEAD"]);
    fs::write(source.join("remote.txt"), "remote advance\n").unwrap();
    git(&source, &["add", "."]);
    git(&source, &["commit", "-m", "advance"]);
    git(&source, &["push", "origin", "main"]);
    let incoming = git(&source, &["rev-parse", "HEAD"]);
    fs::write(p.join("tracked.txt"), "preserve unstaged local edit\n").unwrap();
    let (app, window) = prompt_window(cx, &p, DetailTab::GitLog);
    app.update(window, |a, cx| {
        a.do_fetch_selected_remote("origin".into(), cx)
    });
    assert!(tree(window).to_string().contains("↓1"));
    app.read_with(window, |a, _| {
        assert!(
            a.status_message
                .as_ref()
                .unwrap()
                .contains("Fetch complete")
        )
    });
    assert_eq!(git(&p, &["rev-parse", "origin/main"]), incoming);
    assert_eq!(git(&p, &["rev-parse", "HEAD"]), original);
    for push in [false, true] {
        if push {
            git(&p, &["commit", "-am", "local outgoing"]);
            app.update(window, |a, _| select(a, &p, DetailTab::GitLog));
        }
        app.update(window, |a, cx| {
            a.run_log_action(
                if push {
                    LogAction::Push {
                        remote: "origin".into(),
                    }
                } else {
                    LogAction::Pull {
                        remote: "origin".into(),
                    }
                },
                cx,
            )
        });
        let frame = tree(window);
        app.read_with(window, |a, _| {
            assert!(!a.busy && a.status_message.as_deref() == Some("Branch operation complete"))
        });
        if push {
            assert_eq!(
                git(&remote, &["rev-parse", "main"]),
                git(&p, &["rev-parse", "HEAD"])
            );
            assert!(frame.to_string().contains("↑0 ↓0"));
        } else {
            assert_eq!(git(&p, &["rev-parse", "HEAD"]), incoming);
            assert_eq!(
                fs::read_to_string(p.join("tracked.txt")).unwrap(),
                "preserve unstaged local edit\n"
            );
            assert_eq!(
                fs::read_to_string(p.join("remote.txt")).unwrap(),
                "remote advance\n"
            );
        }
    }
}
