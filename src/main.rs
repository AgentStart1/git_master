mod app_state;
mod batch_ops;
mod commit_details;
mod desktop_actions;
mod diff_model;
mod diff_preview;
mod git_ops;
mod history_host;
mod log_viewer;
mod markdown;
mod models;
mod operation_log;
mod preferences;
mod preview_state;
mod repo_actions;
mod ui;
mod worktree;

use app_state::GitMasterApp;
use gpui::*;
use std::{cell::Cell, process::ExitCode, rc::Rc};

fn main() -> ExitCode {
    let workspace = std::env::args_os().nth(1).map(std::path::PathBuf::from);
    if let Some(path) = &workspace {
        if !path.is_dir() {
            eprintln!("Expected a workspace directory: {}", path.display());
            return ExitCode::FAILURE;
        }
    }
    // Git CLI and libgit2 have different config discovery. When both global
    // and system config are disabled, keep libgit2 inside the same empty home.
    if std::env::var("GIT_CONFIG_NOSYSTEM").as_deref() == Ok("1")
        && let Some(config) = std::env::var_os("GIT_CONFIG_GLOBAL").map(std::path::PathBuf::from)
        && config.file_name() == Some(std::ffi::OsStr::new(".gitconfig"))
        && config.is_absolute()
        && let Some(home) = config.parent()
    {
        for level in [
            git2::ConfigLevel::System,
            git2::ConfigLevel::Global,
            git2::ConfigLevel::XDG,
            git2::ConfigLevel::ProgramData,
        ] {
            // SAFETY: no GUI or worker threads have started yet.
            unsafe { git2::opts::set_search_path(level, home) }
                .expect("Cannot configure Git search path");
        }
    }
    if let Err(error) = operation_log::append("Application started") {
        eprintln!("Cannot initialize operation log: {error}");
    }
    ui::theme::set_mode(preferences::load(&preferences::path()));
    let recent_workspaces = preferences::recent_workspaces();
    let exit_code = Rc::new(Cell::new(ExitCode::SUCCESS));
    let startup_status = exit_code.clone();
    gpui_platform::application()
        .with_assets(ui::icons::Icons)
        .run(move |cx| {
            let mut app = GitMasterApp::new();
            app.recent_workspaces = recent_workspaces;
            let opening = open_main_window(app, cx);
            cx.spawn(async move |cx| {
                match opening.await {
                    Ok(window) => {
                        // The window may already have been closed before this task resumed.
                        let _ = window.update(cx, |app, _, cx| {
                            app.start_workspace_polling(cx);
                            if let Some(path) = workspace {
                                app.start_scan(path, cx);
                            }
                        });
                    }
                    Err(error) => {
                        // Some native event loops terminate the process on quit.
                        eprintln!("Cannot open the main window: {error:#}");
                        startup_status.set(ExitCode::FAILURE);
                        cx.update(|cx| cx.quit());
                    }
                }
            })
            .detach();
        });
    exit_code.get()
}

fn open_main_window(
    app: GitMasterApp,
    cx: &mut App,
) -> Task<anyhow::Result<WindowHandle<GitMasterApp>>> {
    ui::text_input::init(cx);
    // GPUI draws the first frame before the opening task completes.
    cx.set_prompt_builder(move |level, message, detail, answers, handle, window, cx| {
        ui::confirmation::build(level, message, detail, answers, handle, window, cx)
    });
    cx.open_window(
        ui::window_options("Git Master", size(px(1440.0), px(960.0)), cx),
        move |_, cx| cx.new(|_| app),
    )
}

#[cfg(test)]
mod tests {
    use super::{GitMasterApp, open_main_window};
    use gpui::{Empty, PromptButton, PromptLevel, TestAppContext};

    #[gpui::test]
    async fn custom_prompt_is_registered_before_the_main_window_opens(cx: &mut TestAppContext) {
        cx.skip_drawing();
        let existing = cx.add_window(|_, _| Empty);
        let opening = cx.update(|cx| open_main_window(GitMasterApp::new(), cx));
        assert_eq!(cx.windows().len(), 1);
        existing
            .update(cx, |_, window, cx| {
                let _answer = window.prompt(
                    PromptLevel::Critical,
                    "Confirm",
                    None,
                    &[PromptButton::cancel("Cancel"), PromptButton::ok("OK")],
                    cx,
                );
                assert!(window.has_active_prompt());
                assert!(window.focused(cx).is_some());
            })
            .unwrap();
        let main = opening.await.unwrap();
        assert_ne!(main.window_id(), existing.window_id());
        assert_eq!(cx.windows().len(), 2);
    }
}
