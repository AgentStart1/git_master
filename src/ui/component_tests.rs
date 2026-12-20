//! Exercise the real task executor, Git hosts and rendered components without a desktop.
use super::log_actions::LogAction;
use crate::{
    app_state::{DetailTab, GitMasterApp},
    git_ops,
    worktree::Action,
};
use gpui::{AppContext, Entity, TestAppContext, VisualTestContext};
use std::{fs, path::Path, process::Command};

fn git(path: &Path, args: &[&str]) -> String {
    let out = Command::new("git")
        .env("GIT_ALLOW_PROTOCOL", "file")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env(
            "GIT_CONFIG_GLOBAL",
            if cfg!(windows) { "NUL" } else { "/dev/null" },
        )
        .current_dir(path)
        .args(args)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).unwrap().replace("\r\n", "\n")
}

fn repo(path: &Path, commit: bool) {
    fs::create_dir_all(path).unwrap();
    git(path, &["init", "-b", "main"]);
    for (key, value) in [
        ("user.name", "Component Tests"),
        ("user.email", "tests@example.invalid"),
        ("core.autocrlf", "false"),
        ("commit.gpgSign", "false"),
    ] {
        git(path, &["config", key, value]);
    }
    if commit {
        fs::write(path.join("tracked.txt"), "base\n").unwrap();
        git(path, &["add", "."]);
        git(path, &["commit", "-m", "Base commit"]);
    }
}

fn select(app: &mut GitMasterApp, path: &Path, tab: DetailTab) {
    let info = git_ops::build_repo_info(path).unwrap();
    let index = app
        .repos
        .iter()
        .position(|r| r.path == info.path)
        .unwrap_or_else(|| {
            app.repos.push(info);
            app.repos.len() - 1
        });
    app.begin_select(index);
    let request = app.begin_detail_request(path.to_owned());
    app.apply_detail(request, git_ops::get_repo_detail(path), None, vec![], None);
    app.set_tab(tab);
}

fn view(cx: &mut TestAppContext, path: &Path, tab: DetailTab) -> Entity<GitMasterApp> {
    cx.new(|_| {
        let mut app = GitMasterApp::new();
        select(&mut app, path, tab);
        app
    })
}

fn run(app: &Entity<GitMasterApp>, cx: &mut TestAppContext, action: Action, success: bool) {
    let before = app.update(cx, |app, cx| {
        let before = app.status_revision;
        app.run_worktree(action, cx);
        assert!(app.worktree_loading);
        before
    });
    cx.run_until_parked();
    app.read_with(cx, |app, _| {
        assert!(!app.busy && !app.worktree_loading);
        assert!(app.status_revision > before);
        let status = app.status_message.as_deref().unwrap();
        assert_eq!(status.contains("failed"), !success, "{status}");
        assert_eq!(app.blocked_action.is_some(), !success);
    });
}

fn tree(cx: &mut VisualTestContext) -> serde_json::Value {
    cx.run_until_parked();
    serde_json::from_str(&cx.update(|w, _| w.debug_a11y_tree_json().unwrap())).unwrap()
}

fn save(p: &Path, label: &str) -> git2::Oid {
    fs::write(p.join("tracked.txt"), format!("{label}\n")).unwrap();
    git(p, &["stash", "push", "-m", label]);
    git(p, &["rev-parse", "refs/stash"]).trim().parse().unwrap()
}

fn diverge(p: &Path) {
    git(p, &["checkout", "-b", "feature"]);
    fs::write(p.join("tracked.txt"), "feature\n").unwrap();
    git(p, &["commit", "-am", "Feature-only history"]);
    git(p, &["checkout", "main"]);
    git(p, &["commit", "--allow-empty", "-m", "Main-only history"]);
}

fn click(cx: &mut VisualTestContext, id: &'static str) -> serde_json::Value {
    let position = cx
        .debug_bounds(id)
        .unwrap_or_else(|| panic!("missing {id}"))
        .center();
    cx.simulate_click(position, Default::default());
    tree(cx)
}

fn prompt_window<'a>(
    cx: &'a mut TestAppContext,
    p: &Path,
    tab: DetailTab,
) -> (Entity<GitMasterApp>, &'a mut VisualTestContext) {
    cx.update(|a| a.set_prompt_builder(super::confirmation::build));
    let (app, window) = cx.add_window_view(|_, _| {
        let mut app = GitMasterApp::new();
        select(&mut app, p, tab);
        app
    });
    window.simulate_accessibility_activation();
    (app, window)
}

fn press(window: &mut VisualTestContext, key: &'static str) {
    window.simulate_keystrokes(key);
    window.simulate_event(gpui::KeyUpEvent {
        keystroke: gpui::Keystroke::parse(key).unwrap(),
    });
    window.run_until_parked();
}

fn answer(window: &mut VisualTestContext, confirm: bool, key: &'static str) {
    let dump = tree(window);
    assert!(
        dump["nodes"]
            .as_object()
            .unwrap()
            .values()
            .any(|n| n["aria"]["role"] == "AlertDialog")
    );
    let focused = &dump["nodes"][dump["gpui_focus"].as_str().unwrap()]["aria"];
    assert_eq!(focused["label"], "取消");
    if confirm {
        press(window, "tab");
    }
    press(window, key);
    assert!(!tree(window).to_string().contains("AlertDialog"));
}

mod history;
mod sync;
mod worktree;

#[gpui::test]
fn empty_heading_reserves_count_and_exposes_full_path(cx: &mut TestAppContext) {
    let (app, window) = cx.add_window_view(|_, _| GitMasterApp::new());
    window.simulate_accessibility_activation();
    for prefix in ["a".to_owned(), "parent".repeat(45)] {
        let path = Path::new(&prefix).join("empty");
        app.update(window, |a, cx| {
            a.parent_dir = Some(path.clone());
            cx.notify();
        });
        let dump = tree(window);
        let nodes = dump["nodes"].as_object().unwrap();
        for (role, label) in [("Label", path.to_str().unwrap()), ("Heading", "0 个仓库")] {
            assert!(
                nodes.values().any(|n| {
                    let aria = &n["aria"];
                    aria["role"] == role
                        && aria["label"] == label
                        && (role != "Label" || aria["value"] == label)
                }),
                "{label}"
            );
        }
        let name = window.debug_bounds("empty-path").unwrap();
        let count = window.debug_bounds("empty-count").unwrap();
        let width = window.update(|w, _| w.viewport_size().width);
        assert!(name.origin.x >= gpui::px(0.) && name.size.width > gpui::px(0.));
        assert!(
            name.right() <= count.origin.x && count.right() <= width,
            "{name:?} {count:?} {width:?}"
        );
    }
}
