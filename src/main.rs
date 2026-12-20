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
#[cfg(feature = "test-rpc")]
mod test_rpc;
mod ui;
mod worktree;

use app_state::GitMasterApp;
use gpui::*;
use std::{cell::Cell, process::ExitCode, rc::Rc};

fn main() -> ExitCode {
    #[cfg(feature = "test-rpc")]
    if let Some(directory) = std::env::var_os("GIT_MASTER_TEST_CONFIG_DIR") {
        for level in [
            git2::ConfigLevel::System,
            git2::ConfigLevel::Global,
            git2::ConfigLevel::XDG,
            git2::ConfigLevel::ProgramData,
        ] {
            // libgit2 does not honor Git CLI's GIT_CONFIG_GLOBAL override.
            // Configure its process-wide paths before starting any UI or worker threads.
            unsafe { git2::opts::set_search_path(level, std::path::Path::new(&directory)) }
                .expect("Cannot isolate test Git configuration");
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
                            #[cfg(feature = "test-rpc")]
                            start_test_runtime(app, cx);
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
    #[cfg(feature = "test-rpc")]
    let instrumentation = ui::confirmation::Instrumentation {
        bounds: app.bounds_registry.clone(),
        state: app.test_prompt.clone(),
    };
    #[cfg(not(feature = "test-rpc"))]
    let instrumentation = ui::confirmation::Instrumentation::default();
    cx.set_prompt_builder(move |level, message, detail, answers, handle, window, cx| {
        ui::confirmation::build(
            level,
            message,
            detail,
            answers,
            handle,
            window,
            cx,
            instrumentation.clone(),
        )
    });
    cx.open_window(
        ui::window_options("Git Master", size(px(1440.0), px(960.0)), cx),
        move |_, cx| cx.new(|_| app),
    )
}

#[cfg(feature = "test-rpc")]
fn start_test_runtime(app: &mut GitMasterApp, cx: &mut Context<GitMasterApp>) {
    let commands = app.command_queue.clone();
    test_rpc::server::start(
        app.tree_provider.clone(),
        app.logs_tree_provider.clone(),
        commands.clone(),
    );
    if let Ok(dir) = std::env::var("GIT_MASTER_OPEN_DIR") {
        app.start_scan(dir.into(), cx);
    }
    cx.spawn(async move |entity, cx| {
        while entity.upgrade().is_some() {
            cx.background_executor()
                .timer(std::time::Duration::from_millis(100))
                .await;
            let queue = commands.clone();
            let pending = cx
                .background_executor()
                .spawn(async move {
                    queue
                        .lock()
                        .ok()
                        .map(|mut commands| commands.drain(..).collect::<Vec<_>>())
                        .unwrap_or_default()
                })
                .await;
            for command in pending {
                let Ok(request) = entity.update(cx, |this, cx| {
                    let refresh_worktree = matches!(&command, test_rpc::server::TestCommand::SetTab(tab) if tab == "change" || tab == "stash");
                    let request = this.prepare_test_command(command);
                    if refresh_worktree {
                        this.run_worktree(worktree::Action::Refresh, cx);
                    }
                    cx.notify();
                    request
                }) else {
                    return;
                };
                if let Some(request) = request {
                    let result = cx
                        .background_executor()
                        .spawn(async move { request.load() })
                        .await;
                    if entity
                        .update(cx, |this, cx| {
                            this.apply_test_detail(result);
                            cx.notify();
                        })
                        .is_err()
                    {
                        return;
                    }
                }
            }
        }
    })
    .detach();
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
