use super::*;

#[gpui::test]
fn branch_filter_keeps_list_canvas_and_oid_in_sync(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    diverge(p);
    let original = git(p, &["rev-parse", "HEAD"]);
    let (app, window) = cx.add_window_view(|_, _| {
        let mut app = GitMasterApp::new();
        select(&mut app, p, DetailTab::GitLog);
        app
    });
    window.simulate_accessibility_activation();
    for branch in ["feature", "main"] {
        app.update(window, |a, cx| a.toggle_log_branch(branch.into(), cx));
        let dump = tree(window).to_string();
        assert!(dump.contains("Feature-only history"));
        assert_eq!(dump.contains("Main-only history"), branch == "feature");
        app.read_with(window, |a, _| {
            assert_eq!(a.status_message.as_deref(), Some("Git Log updated"))
        });
    }
    app.update(window, |a, cx| {
        a.set_log_view_mode(crate::ui::commit_canvas::LogViewMode::Canvas);
        cx.notify();
    });
    let dump = tree(window);
    let oid = git(p, &["rev-parse", "feature"]);
    let card = dump["nodes"]
        .as_object()
        .unwrap()
        .values()
        .find(|n| {
            n["aria"]["label"]
                .as_str()
                .is_some_and(|l| l.contains("Feature-only history") && l.contains(&oid[..7]))
        })
        .unwrap();
    assert_eq!(card["aria"]["role"], "Button");
    for action in ["Click", "Focus"] {
        assert!(
            card["aria"]["on_action"]
                .as_array()
                .unwrap()
                .iter()
                .any(|a| a == action)
        );
    }
    assert!(!dump.to_string().contains("Main-only history"));
    app.update(window, |a, cx| {
        a.open_commit_details(p.into(), oid.trim().into(), cx)
    });
    assert!(tree(window).to_string().contains(oid.trim()));
    assert_eq!(git(p, &["rev-parse", "HEAD"]), original);
    assert_eq!(git(p, &["branch", "--show-current"]).trim(), "main");
}

#[gpui::test]
fn checkout_failure_preserves_filter_then_retry_loads_history(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    diverge(p);
    let app = view(cx, p, DetailTab::GitLog);
    let path = p.join("tracked.txt");
    fs::write(&path, "unsaved main work\n").unwrap();
    for retry in [false, true] {
        app.update(cx, |a, cx| {
            a.blocked_action = None;
            a.run_log_action(LogAction::Checkout("feature".into()), cx);
        });
        cx.run_until_parked();
        app.read_with(cx, |a, _| {
            assert_eq!(a.blocked_action.is_some(), !retry);
            assert_eq!(
                a.log_entries
                    .iter()
                    .any(|e| e.message.contains("Feature-only history")),
                retry
            );
            assert_eq!(a.log_visible_branches.contains("feature"), retry);
            assert!(!a.busy);
            assert!(a.status_message.as_ref().unwrap().contains(if retry {
                "Branch operation complete"
            } else {
                "failed"
            }));
        });
        assert_eq!(
            git(p, &["branch", "--show-current"]).trim(),
            if retry { "feature" } else { "main" }
        );
        if !retry {
            assert_eq!(fs::read_to_string(&path).unwrap(), "unsaved main work\n");
            git(p, &["stash", "push"]);
        }
    }
    assert_eq!(
        git(p, &["show", "stash@{0}:tracked.txt"]),
        "unsaved main work\n"
    );
}

#[gpui::test]
fn old_mutation_does_not_reinstate_filter_after_navigation(cx: &mut TestAppContext) {
    for returning in [false, true] {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("first");
        let other = dir.path().join("second");
        for path in [&p, &other] {
            repo(path, true);
            diverge(path);
        }
        git(&other, &["checkout", "feature"]);
        git(&p, &["branch", "finished"]);
        let remote = dir.path().join("remote.git");
        if returning {
            git(dir.path(), &["init", "--bare", "-b", "main", "remote.git"]);
            git(&p, &["remote", "add", "origin", remote.to_str().unwrap()]);
        }
        let app = view(cx, &p, DetailTab::GitLog);
        app.update(cx, |a, cx| {
            a.log_visible_branches.insert("feature".into());
            a.run_log_action(
                if returning {
                    LogAction::Push {
                        remote: "origin".into(),
                    }
                } else {
                    LogAction::Delete("finished".into())
                },
                cx,
            );
            assert!(a.busy);
            select(a, &other, DetailTab::GitLog);
            if returning {
                select(a, &p, DetailTab::GitLog);
            }
            a.log_visible_branches
                .insert(if returning { "main" } else { "feature" }.into());
            a.reload_log_for_visible_branches(cx);
        });
        cx.run_until_parked();
        app.read_with(cx, |a, _| {
            assert!(!a.busy && !a.loading_detail);
            assert_eq!(
                a.selected_path().as_ref(),
                Some(if returning { &p } else { &other })
            );
            assert_eq!(
                a.log_entries
                    .iter()
                    .any(|e| e.message.contains("Main-only history")),
                returning
            );
            assert_eq!(
                a.log_entries
                    .iter()
                    .any(|e| e.message.contains("Feature-only history")),
                !returning
            );
        });
        if returning {
            assert_eq!(
                git(&remote, &["rev-parse", "main"]),
                git(&p, &["rev-parse", "HEAD"])
            );
        } else {
            assert!(git(&p, &["branch", "--list", "finished"]).is_empty());
        }
        assert_eq!(git(&other, &["branch", "--show-current"]).trim(), "feature");
    }
}

#[gpui::test]
fn confirmation_keys_protect_branch(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    let (app, window) = prompt_window(cx, p, DetailTab::GitLog);
    for (confirm, key) in [
        (false, "escape"),
        (false, "enter"),
        (false, "space"),
        (true, "enter"),
        (true, "space"),
    ] {
        git(p, &["branch", "-f", "feature", "main"]);
        let before = window.update(|w, cx| {
            app.update(cx, |a, cx| {
                a.confirm_delete_branch("feature".into(), w, cx);
                a.status_revision
            })
        });
        answer(window, confirm, key);
        app.read_with(window, |a, _| {
            assert!(!a.busy && a.status_revision > before);
            assert_eq!(
                a.status_message.as_deref(),
                Some(if confirm {
                    "Branch operation complete"
                } else {
                    "Branch deletion cancelled"
                })
            );
        });
        assert_eq!(git(p, &["branch", "--list", "feature"]).is_empty(), confirm);
        assert_eq!(git(p, &["branch", "--show-current"]).trim(), "main");
    }
}

#[gpui::test]
fn scan_selection_and_history_details(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let alpha = root.join("alpha");
    let beta = root.join("beta");
    let gamma = root.join("gamma");
    for p in [&gamma, &beta, &alpha] {
        repo(p, true);
    }
    for message in ["Add feature A", "Fix bug B"] {
        git(&alpha, &["commit", "--allow-empty", "-m", message]);
    }
    let oid = git(&alpha, &["rev-parse", "HEAD"]);
    fs::write(beta.join("dirty.txt"), "local").unwrap();
    git(&gamma, &["checkout", "-b", "dev"]);
    let (app, window) = cx.add_window_view(|_, _| {
        let mut app = GitMasterApp::new();
        app.begin_scan(root.into());
        app.apply_scan(root, git_ops::scan_repos(root));
        app
    });
    window.simulate_accessibility_activation();
    let dump = tree(window).to_string();
    for label in ["alpha", "beta", "gamma", "有更改", "· dev ·"] {
        assert!(dump.contains(label), "{label}");
    }
    app.update(window, |a, cx| {
        assert_eq!(
            a.repos.iter().map(|r| r.name.as_str()).collect::<Vec<_>>(),
            ["alpha", "beta", "gamma"]
        );
        select(a, &alpha, DetailTab::GitLog);
        assert_eq!(a.detail.as_ref().unwrap().current_branch, "main");
        a.reload_log_for_visible_branches(cx);
    });
    let list = tree(window).to_string();
    for message in ["Base commit", "Add feature A", "Fix bug B"] {
        assert!(list.contains(message));
    }
    app.update(window, |a, cx| {
        a.open_commit_details(alpha.clone(), oid.trim().to_owned(), cx)
    });
    let details = tree(window).to_string();
    assert!(details.contains(oid.trim()) && details.contains("Fix bug B"));
    app.update(window, |a, cx| {
        a.close_commit_details();
        assert!(a.selected_commit.is_none());
        a.set_log_view_mode(crate::ui::commit_canvas::LogViewMode::Canvas);
        cx.notify();
    });
    let canvas = tree(window);
    assert!(canvas.to_string().contains("Fix bug B"));
    assert!(
        canvas["nodes"]
            .as_object()
            .unwrap()
            .values()
            .filter(|n| n["aria"]["label"]
                .as_str()
                .is_some_and(|s| s.contains("父提交")))
            .count()
            >= 3
    );
    for p in [&beta, &alpha] {
        app.update(window, |a, cx| {
            select(a, p, DetailTab::GitChange);
            a.refresh_visible_worktree(cx);
        });
        let dump = tree(window).to_string();
        assert_eq!(dump.contains("dirty.txt"), p == &beta);
        assert_eq!(dump.contains("工作区干净"), p == &alpha);
    }
}

#[gpui::test]
fn branch_delete_blocked_then_merged(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    diverge(p);
    let (app, window) = prompt_window(cx, p, DetailTab::GitLog);
    app.update(window, |a, cx| a.toggle_log_branch("feature".into(), cx));
    assert!(tree(window).to_string().contains("Feature-only history"));
    let delete = |window: &mut VisualTestContext| {
        window.update(|w, cx| {
            app.update(cx, |a, cx| a.confirm_delete_branch("feature".into(), w, cx))
        });
        window.run_until_parked();
    };
    fs::write(p.join("tracked.txt"), "unsaved main work\n").unwrap();
    delete(window);
    app.read_with(window, |a, _| {
        assert!(a.blocked_action.is_some() && !a.busy);
        assert!(
            a.status_message
                .as_ref()
                .unwrap()
                .contains("Branch deletion blocked")
        );
    });
    assert!(!window.update(|w, _| w.has_active_prompt()));
    assert_eq!(
        fs::read_to_string(p.join("tracked.txt")).unwrap(),
        "unsaved main work\n"
    );
    assert!(!git(p, &["branch", "--list", "feature"]).is_empty());
    press(window, "escape");
    assert!(tree(window).to_string().contains("Feature-only history"));
    app.update(window, |a, cx| {
        a.set_log_view_mode(crate::ui::commit_canvas::LogViewMode::Canvas);
        cx.notify();
    });
    assert!(tree(window).to_string().contains("Feature-only history"));
    git(p, &["stash", "push"]);
    git(p, &["merge", "--no-edit", "feature"]);
    delete(window);
    answer(window, true, "enter");
    assert!(git(p, &["branch", "--list", "feature"]).is_empty());
    app.read_with(window, |a, _| {
        assert_eq!(
            a.status_message.as_deref(),
            Some("Branch operation complete")
        )
    });
}

#[gpui::test]
fn checkout_both_branches_then_delete(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    git(p, &["branch", "feature"]);
    let (app, window) = prompt_window(cx, p, DetailTab::GitLog);
    for branch in ["feature", "main"] {
        app.update(window, |a, cx| {
            a.run_log_action(LogAction::Checkout(branch.into()), cx)
        });
        let frame = tree(window);
        assert!(frame.to_string().contains(&format!("· {branch} ·")));
        assert_eq!(git(p, &["branch", "--show-current"]).trim(), branch);
    }
    window.update(|w, cx| app.update(cx, |a, cx| a.confirm_delete_branch("feature".into(), w, cx)));
    answer(window, true, "enter");
    assert!(git(p, &["branch", "--list", "feature"]).is_empty());
}
