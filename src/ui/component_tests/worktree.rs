use super::*;

#[gpui::test]
fn stage_and_unstage_inputs(cx: &mut TestAppContext) {
    for kind in ["modified", "new", "deleted", "literal", "unborn"] {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path();
        repo(p, kind != "unborn");
        let file = match kind {
            "literal" => "file[1].txt",
            "new" | "unborn" => "new.txt",
            _ => "tracked.txt",
        };
        let path = p.join(file);
        if kind == "deleted" {
            fs::remove_file(&path).unwrap()
        } else {
            fs::write(&path, "local edit 中文\n").unwrap()
        }
        if kind == "literal" {
            fs::write(p.join("file1.txt"), "sentinel").unwrap();
        }
        let (app, window) = cx.add_window_view(|_, cx| {
            let mut app = GitMasterApp::new();
            select(&mut app, p, DetailTab::GitChange);
            app.run_worktree(Action::Refresh, cx);
            app
        });
        window.simulate_accessibility_activation();
        let index = app.read_with(window, |app, _| {
            app.worktree
                .as_ref()
                .unwrap()
                .1
                .as_ref()
                .unwrap()
                .changes
                .iter()
                .position(|x| x.path == Path::new(file))
                .unwrap()
        });
        for staged in [true, false] {
            if !staged && kind == "modified" {
                fs::write(&path, "newest unstaged edit\n").unwrap();
            }
            let expected = fs::read(&path).ok();
            let id = match (staged, index) {
                (true, 0) => "change-stage-0",
                (false, 0) => "change-unstage-0",
                (true, 1) => "change-stage-1",
                (false, 1) => "change-unstage-1",
                _ => unreachable!(),
            };
            let bounds = window
                .debug_bounds(id)
                .unwrap_or_else(|| panic!("missing {kind} {id}"));
            window.simulate_click(bounds.center(), Default::default());
            let dump = tree(window);
            let label = if staged {
                "取消暂存".to_owned()
            } else {
                format!("未暂存 {file}")
            };
            assert!(
                dump["nodes"]
                    .as_object()
                    .unwrap()
                    .values()
                    .any(|n| n["aria"]["label"] == label),
                "{kind}: {label}"
            );
            assert_eq!(fs::read(&path).ok(), expected);
            assert_eq!(
                git(p, &["diff", "--cached", "--name-only"]).trim(),
                if staged { file } else { "" }
            );
            app.read_with(window, |a, _| {
                assert!(!a.busy && !a.worktree_loading);
                assert_eq!(a.status_message.as_deref(), Some("Git operation complete"));
            });
        }
        assert!(tree(window).to_string().contains("有更改"));
        window.update(|w, _| w.remove_window());
    }
}

#[gpui::test]
fn worktree_progress_replaces_previous_result(cx: &mut TestAppContext) {
    for (kind, expected) in [
        ("stage", "Staging tracked.txt…"),
        ("unstage", "Unstaging tracked.txt…"),
        ("save", "Saving stash…"),
        ("apply", "Applying stash…"),
        ("pop", "Popping stash…"),
        ("drop", "Deleting stash…"),
    ] {
        for failed in [false, true] {
            let dir = tempfile::tempdir().unwrap();
            let p = dir.path();
            repo(p, true);
            let path = p.join("tracked.txt");
            let data = "pending operation content\n";
            fs::write(&path, data).unwrap();
            let action = match kind {
                "stage" => Action::Stage("tracked.txt".into()),
                "unstage" => {
                    git(p, &["add", "."]);
                    Action::Unstage("tracked.txt".into())
                }
                "save" => Action::SaveStash,
                _ => {
                    git(p, &["stash", "push", "-m", "Progress candidate"]);
                    let id = git(p, &["rev-parse", "refs/stash"]).trim().parse().unwrap();
                    match kind {
                        "apply" => Action::Apply(id),
                        "pop" => Action::Pop(id),
                        _ => Action::Drop(id),
                    }
                }
            };
            let file = matches!(kind, "stage" | "unstage");
            let app = view(
                cx,
                p,
                if file {
                    DetailTab::GitChange
                } else {
                    DetailTab::GitStash
                },
            );
            run(&app, cx, Action::Refresh, true);
            if failed {
                let extra = p.join("error-only.txt");
                fs::write(&extra, "temporary dirty content\n").unwrap();
                let before = git(p, &["status", "--porcelain"]);
                let lock = p.join(".git/index.lock");
                if file {
                    fs::write(&lock, "owned").unwrap();
                } else {
                    git(p, &["config", "user.name", ""]);
                }
                run(
                    &app,
                    cx,
                    if file {
                        action.clone()
                    } else {
                        Action::SaveStash
                    },
                    false,
                );
                assert_eq!(git(p, &["status", "--porcelain"]), before);
                if file {
                    assert_eq!(fs::read_to_string(&lock).unwrap(), "owned");
                    assert_eq!(fs::read_to_string(&path).unwrap(), data);
                    if kind == "stage" {
                        assert_eq!(git(p, &["diff", "--cached", "--name-only"]), "");
                    }
                    fs::remove_file(lock).unwrap();
                } else {
                    git(p, &["config", "user.name", "Component Tests"]);
                }
                fs::remove_file(extra).unwrap();
            }
            let pending = app.update(cx, |app, cx| {
                app.blocked_action = None;
                app.status_expanded = true;
                let old = app.status_revision;
                assert!(app.status_message.as_ref().unwrap().contains(if failed {
                    "failed"
                } else {
                    "refreshed"
                }));
                app.run_worktree(action, cx);
                assert!(app.busy && !app.status_expanded && app.status_revision > old);
                assert_eq!(app.task_status_summary().as_deref(), Some(expected));
                app.status_revision
            });
            cx.run_until_parked();
            app.read_with(cx, |a, _| {
                assert!(!a.busy && !a.status_expanded && a.status_revision > pending);
                assert_eq!(a.status_message.as_deref(), Some("Git operation complete"));
            });
            match kind {
                "stage" => assert_eq!(git(p, &["show", ":tracked.txt"]), data),
                "unstage" => {
                    assert_eq!(git(p, &["diff", "--cached", "--name-only"]), "");
                    assert_eq!(fs::read_to_string(path).unwrap(), data);
                }
                "save" => {
                    assert!(git(p, &["status", "--porcelain"]).is_empty());
                    assert!(!git(p, &["stash", "list"]).is_empty());
                }
                _ => {
                    assert_eq!(
                        fs::read_to_string(path).unwrap(),
                        if kind == "drop" { "base\n" } else { data }
                    );
                    assert_eq!(!git(p, &["stash", "list"]).is_empty(), kind == "apply");
                }
            }
        }
    }
}

#[gpui::test]
fn stash_actions_resolve_the_displayed_oid(cx: &mut TestAppContext) {
    for kind in ["apply", "pop", "drop", "removed"] {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path();
        repo(p, true);
        let older = save(p, "older saved work");
        let removed = kind == "removed";
        if !removed {
            save(p, "newer saved work");
        }
        let app = view(cx, p, DetailTab::GitStash);
        run(&app, cx, Action::ShowStash(older), true);
        let selected = app.read_with(cx, |a, _| {
            let snap = a.worktree_preview.snapshot().unwrap();
            assert!(snap.diff.contains("older saved work"));
            snap.stashes.iter().find(|s| s.oid == older).unwrap().oid
        });
        git(p, &["stash", "drop", "stash@{0}"]);
        let replacement = removed.then(|| save(p, "replacement"));
        run(
            &app,
            cx,
            match kind {
                "apply" => Action::Apply(selected),
                "drop" => Action::Drop(selected),
                _ => Action::Pop(selected),
            },
            !removed,
        );
        let retained = if kind == "apply" {
            Some(older)
        } else {
            replacement
        };
        assert_eq!(
            git(p, &["stash", "list", "--format=%H"]).trim(),
            retained.map(|id| id.to_string()).unwrap_or_default()
        );
        assert_eq!(
            fs::read_to_string(p.join("tracked.txt")).unwrap(),
            if matches!(kind, "apply" | "pop") {
                "older saved work\n"
            } else {
                "base\n"
            }
        );
    }
}

#[gpui::test]
fn repeated_restore_errors_preserve_work_and_retry(cx: &mut TestAppContext) {
    for pop in [false, true] {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path();
        repo(p, true);
        let oid = save(p, "stash work");
        let action = if pop {
            Action::Pop(oid)
        } else {
            Action::Apply(oid)
        };
        let app = view(cx, p, DetailTab::GitStash);
        let path = p.join("tracked.txt");
        fs::write(&path, "local conflict\n").unwrap();
        let mut errors = vec![];
        for _ in 0..2 {
            run(&app, cx, action.clone(), false);
            errors.push(app.update(cx, |a, _| {
                a.blocked_action.take().unwrap();
                a.status_message.clone().unwrap()
            }));
            assert_eq!(git(p, &["rev-parse", "refs/stash"]).trim(), oid.to_string());
            assert_eq!(fs::read_to_string(&path).unwrap(), "local conflict\n");
        }
        assert_eq!(errors[0], errors[1]);
        git(p, &["restore", "tracked.txt"]);
        run(&app, cx, action, true);
        assert_eq!(fs::read_to_string(path).unwrap(), "stash work\n");
        assert_eq!(
            git(p, &["stash", "list", "--format=%H"]).trim(),
            if pop { String::new() } else { oid.to_string() }
        );
        assert_eq!(
            app.read_with(cx, |a, _| a.status_message.clone())
                .as_deref(),
            Some("Git operation complete")
        );
    }
}

#[gpui::test]
fn failed_save_preserves_both_versions(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    // Override any host identity without mutating the process environment.
    git(p, &["config", "user.name", ""]);
    git(p, &["config", "user.email", ""]);
    git(p, &["config", "user.useConfigOnly", "true"]);
    let path = p.join("tracked.txt");
    fs::write(&path, "staged work\n").unwrap();
    git(p, &["add", "."]);
    fs::write(&path, "working work\n").unwrap();
    let before = git(p, &["status", "--porcelain"]);
    let app = view(cx, p, DetailTab::GitStash);
    run(&app, cx, Action::SaveStash, false);
    assert_eq!(git(p, &["status", "--porcelain"]), before);
    assert_eq!(git(p, &["show", ":tracked.txt"]), "staged work\n");
    assert_eq!(fs::read_to_string(path).unwrap(), "working work\n");
    assert!(git(p, &["stash", "list"]).is_empty());
}

#[gpui::test]
fn stash_sections_and_restore(cx: &mut TestAppContext) {
    for pop in [false, true] {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path();
        repo(p, true);
        let path = p.join("tracked.txt");
        fs::write(&path, "staged stash version\n").unwrap();
        git(p, &["add", "."]);
        fs::write(&path, "working stash version\n").unwrap();
        fs::write(p.join("new.txt"), "saved untracked content\n").unwrap();
        let (app, window) = cx.add_window_view(|_, cx| {
            let mut app = GitMasterApp::new();
            select(&mut app, p, DetailTab::GitStash);
            app.run_worktree(Action::Refresh, cx);
            app
        });
        window.simulate_accessibility_activation();
        click(window, "stash-save");
        assert!(git(p, &["status", "--porcelain"]).is_empty());
        let oid = git(p, &["rev-parse", "refs/stash"]).trim().parse().unwrap();
        run(&app, window, Action::ShowStash(oid), true);
        for (selector, label, content) in [
            (
                "stash-section-Staged changes",
                "已暂存",
                "staged stash version",
            ),
            (
                "stash-section-Working tree changes",
                "工作区",
                "working stash version",
            ),
            (
                "stash-section-Untracked files",
                "未跟踪",
                "saved untracked content",
            ),
        ] {
            let dump = click(window, selector);
            let nodes = dump["nodes"].as_object().unwrap();
            assert!(nodes.values().any(|n| n["aria"]["role"] == "Tab"
                && n["aria"]["label"] == label
                && n["aria"]["selected"] == true));
            assert!(dump.to_string().contains(content), "{label}");
        }
        run(
            &app,
            window,
            if pop {
                Action::Pop(oid)
            } else {
                Action::Apply(oid)
            },
            true,
        );
        assert_eq!(fs::read_to_string(path).unwrap(), "working stash version\n");
        assert_eq!(
            fs::read_to_string(p.join("new.txt")).unwrap(),
            "saved untracked content\n"
        );
        assert_eq!(git(p, &["stash", "list"]).is_empty(), pop);
        assert!(tree(window).to_string().contains("有更改"));
        window.update(|w, _| w.remove_window());
    }
}

#[gpui::test]
fn diff_inputs_keep_partitions_separate(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    let path = p.join("tracked.txt");
    fs::write(&path, "staged source\n").unwrap();
    git(p, &["add", "."]);
    fs::write(&path, "working source\n").unwrap();
    let (app, window) = cx.add_window_view(|_, cx| {
        let mut app = GitMasterApp::new();
        select(&mut app, p, DetailTab::GitChange);
        app.run_worktree(Action::Refresh, cx);
        app
    });
    window.simulate_accessibility_activation();
    for (selector, working) in [("change-diff-0", true), ("change-diff-staged-0", false)] {
        let dump = click(window, selector);
        let labels = dump["nodes"]
            .as_object()
            .unwrap()
            .values()
            .filter_map(|n| n["aria"]["label"].as_str())
            .collect::<Vec<_>>();
        assert_eq!(labels.contains(&"Working tree"), working);
        assert_eq!(labels.contains(&"Staged"), !working);
        assert_eq!(labels.iter().any(|l| l.contains("working source")), working);
        assert!(labels.iter().any(|l| l.contains("staged source")));
        app.read_with(window, |a, _| {
            let preview = a.worktree_preview.snapshot().unwrap();
            let rows = &preview.sections[if working { "Working tree" } else { "Staged" }];
            assert!(
                rows.iter()
                    .any(|r| r.new_line == Some(1) && !r.highlights.is_empty())
            );
            assert!(
                rows.iter()
                    .any(|r| r.old_line == Some(1) && r.new_line.is_none())
            );
        });
    }
    assert_eq!(git(p, &["show", ":tracked.txt"]), "staged source\n");
    assert_eq!(fs::read_to_string(path).unwrap(), "working source\n");
}

#[gpui::test]
fn special_file_preview_and_unstage(cx: &mut TestAppContext) {
    for name in ["renamed.txt", "binary.dat", "中文 file.txt"] {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path();
        repo(p, true);
        let path = p.join(name);
        match name {
            "renamed.txt" => {
                git(p, &["mv", "tracked.txt", name]);
            }
            "binary.dat" => fs::write(&path, b"\x00\x01binary\xff\x00").unwrap(),
            _ => fs::write(&path, "中文\told → new\n").unwrap(),
        }
        let before = fs::read(&path).unwrap();
        let app = view(cx, p, DetailTab::GitChange);
        run(&app, cx, Action::Diff(name.into()), true);
        app.read_with(cx, |a, _| {
            let diff = &a.worktree_preview.snapshot().unwrap().diff;
            assert!(match name {
                "renamed.txt" => diff.contains("Staged"),
                "binary.dat" => diff.to_lowercase().contains("binary"),
                _ => diff.contains("中文") && diff.contains('→'),
            });
        });
        if name != "renamed.txt" {
            run(&app, cx, Action::Stage(name.into()), true);
        }
        app.read_with(cx, |a, _| {
            assert!(
                a.worktree
                    .as_ref()
                    .unwrap()
                    .1
                    .as_ref()
                    .unwrap()
                    .changes
                    .iter()
                    .any(|c| c.staged && c.path == Path::new(name))
            )
        });
        run(&app, cx, Action::Unstage(name.into()), true);
        assert!(git(p, &["diff", "--cached", "--name-only"]).is_empty());
        assert_eq!(fs::read(path).unwrap(), before);
    }
}

#[gpui::test]
fn stash_drop_cancel_then_confirm(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    let oid = save(p, "delete candidate");
    fs::write(p.join("tracked.txt"), "keep local work\n").unwrap();
    let (app, window) = prompt_window(cx, p, DetailTab::GitStash);
    run(&app, window, Action::ShowStash(oid), true);
    for confirm in [false, true] {
        let before = app.read_with(window, |a, _| a.status_revision);
        click(window, "stash-drop");
        assert_eq!(git(p, &["rev-parse", "refs/stash"]).trim(), oid.to_string());
        answer(window, confirm, "enter");
        app.read_with(window, |a, _| {
            assert!(a.status_revision > before && !a.busy);
            assert_eq!(
                a.status_message.as_deref(),
                Some(if confirm {
                    "Git operation complete"
                } else {
                    "Stash deletion cancelled"
                })
            );
        });
        assert_eq!(git(p, &["stash", "list"]).is_empty(), confirm);
        assert_eq!(
            fs::read_to_string(p.join("tracked.txt")).unwrap(),
            "keep local work\n"
        );
    }
}

#[gpui::test]
fn external_refresh_and_untracked_stash(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    repo(p, true);
    let (app, window) = prompt_window(cx, p, DetailTab::GitChange);
    run(&app, window, Action::Refresh, true);
    assert!(tree(window).to_string().contains("工作区干净"));
    fs::write(p.join("external.txt"), "external edit\n").unwrap();
    let dump = click(window, "worktree-refresh").to_string();
    assert!(dump.contains("external.txt") && dump.contains("有更改"));
    app.update(window, |a, cx| {
        a.set_tab(DetailTab::Info);
        cx.notify();
    });
    assert!(tree(window).to_string().contains("新增 1"));
    app.update(window, |a, cx| {
        a.set_tab(DetailTab::GitStash);
        cx.notify();
    });
    assert!(tree(window).to_string().contains("没有暂存记录"));
    click(window, "stash-save");
    let oid = git(p, &["rev-parse", "refs/stash"]).trim().parse().unwrap();
    run(&app, window, Action::ShowStash(oid), true);
    let dump = click(window, "stash-section-Untracked files");
    let labels = dump["nodes"]
        .as_object()
        .unwrap()
        .values()
        .filter_map(|n| n["aria"]["label"].as_str())
        .collect::<Vec<_>>();
    assert!(labels.iter().any(|l| l.contains("external edit")));
    assert!(labels.contains(&"Untracked files"));
    assert!(!labels.contains(&"Staged changes") && !labels.contains(&"Working tree changes"));
}

#[gpui::test]
fn submodule_stash_uses_selected_path(cx: &mut TestAppContext) {
    let dir = tempfile::tempdir().unwrap();
    let source = dir.path().join("source");
    let parent = dir.path().join("parent");
    repo(&source, true);
    repo(&parent, true);
    git(
        &parent,
        &[
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "add",
            source.to_str().unwrap(),
            "module",
        ],
    );
    git(&parent, &["commit", "-am", "Add module"]);
    let module = parent.join("module");
    git(&module, &["config", "user.name", "Test"]);
    git(&module, &["config", "user.email", "test@example.invalid"]);
    git(&module, &["config", "core.autocrlf", "false"]);
    fs::write(parent.join("tracked.txt"), "keep parent dirty\n").unwrap();
    fs::write(module.join("tracked.txt"), "save module work\n").unwrap();
    let app = view(cx, &parent, DetailTab::GitLog);
    app.update(cx, |a, cx| {
        a.begin_select_submodule(0, 0, "module".into());
        a.set_tab(DetailTab::GitStash);
        a.reload_current_detail(cx);
    });
    cx.run_until_parked();
    assert_eq!(app.read_with(cx, |a, _| a.selected_path()).unwrap(), module);
    run(&app, cx, Action::SaveStash, true);
    let oid = git(&module, &["rev-parse", "refs/stash"])
        .trim()
        .parse()
        .unwrap();
    for action in [Action::ShowStash(oid), Action::Pop(oid)] {
        assert!(git(&parent, &["stash", "list"]).is_empty());
        assert_eq!(
            fs::read_to_string(parent.join("tracked.txt")).unwrap(),
            "keep parent dirty\n"
        );
        run(&app, cx, action.clone(), true);
        if matches!(action, Action::ShowStash(_)) {
            app.read_with(cx, |a, _| {
                assert!(
                    a.worktree_preview
                        .snapshot()
                        .unwrap()
                        .diff
                        .contains("save module work")
                )
            });
        }
    }
    assert!(
        git(&module, &["stash", "list"]).is_empty() && git(&parent, &["stash", "list"]).is_empty()
    );
    assert_eq!(
        fs::read_to_string(module.join("tracked.txt")).unwrap(),
        "save module work\n"
    );
    assert_eq!(
        fs::read_to_string(parent.join("tracked.txt")).unwrap(),
        "keep parent dirty\n"
    );
}

#[gpui::test]
fn pending_reads_follow_reindexed_paths(cx: &mut TestAppContext) {
    for detail in [true, false] {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let p = root.join("z-target");
        repo(&p, true);
        fs::write(p.join("pending.txt"), "pending target data\n").unwrap();
        let app = view(
            cx,
            &p,
            if detail {
                DetailTab::Info
            } else {
                DetailTab::GitChange
            },
        );
        app.update(cx, |a, cx| {
            a.parent_dir = Some(root.into());
            if detail {
                a.reload_current_detail(cx);
            } else {
                a.run_worktree(Action::Diff("pending.txt".into()), cx);
            }
            assert!(a.loading_detail || a.worktree_loading);
            repo(&root.join("a-new"), true);
            a.apply_scan(root, git_ops::scan_repos(root));
            assert_eq!(a.repos[0].name, "a-new");
        });
        cx.run_until_parked();
        app.read_with(cx, |a, _| {
            assert!(!a.loading_detail && !a.worktree_loading);
            assert_eq!(a.selected_path().unwrap(), p);
            if !detail {
                assert!(
                    a.worktree_preview
                        .snapshot()
                        .unwrap()
                        .diff
                        .contains("pending target data")
                );
            }
        });
        git(&p, &["checkout", "-b", "external-branch"]);
        app.update(cx, |a, cx| {
            a.apply_scan(root, git_ops::scan_repos(root));
            a.reload_current_detail(cx);
        });
        cx.run_until_parked();
        app.read_with(cx, |a, _| {
            assert_eq!(a.repos[1].current_branch, "external-branch");
            assert_eq!(a.detail.as_ref().unwrap().current_branch, "external-branch");
        });
    }
}
