pub mod commit_canvas;
pub mod commit_details;
pub mod detail_panel;
mod detail_refresh;
pub mod repo_list;
pub mod theme;
pub mod top_bar;

pub mod log_actions;
pub mod log_list;
pub mod log_view;

pub mod canvas_interaction;

pub mod worktree;

pub mod diff_view;

mod log_geometry;
pub mod log_viewer;
pub(crate) mod semantics;

mod history_loading;

pub(crate) mod branch_filter;
pub mod text_input;
pub(crate) mod workspace_controls;

mod remote_controls;

pub mod icons;

mod overview;

pub(crate) mod worktree_views;

mod batch_results;

mod canvas_layout;
mod canvas_paint;
pub(crate) mod canvas_routes;
pub(crate) mod confirmation;

pub(crate) mod blocked_action;

pub(crate) mod state_views;

pub(crate) mod tooltip;

mod canvas_details;

mod button_style;
mod canvas_controls;

pub(crate) mod focus_visibility;

mod markdown;
pub(crate) mod popup;

pub(crate) fn window_options(
    title: &'static str,
    size: gpui::Size<gpui::Pixels>,
    cx: &gpui::App,
) -> gpui::WindowOptions {
    gpui::WindowOptions {
        window_bounds: Some(gpui::WindowBounds::Windowed(gpui::Bounds::centered(
            None, size, cx,
        ))),
        titlebar: Some(gpui::TitlebarOptions {
            title: Some(title.into()),
            appears_transparent: cfg!(windows),
            ..Default::default()
        }),
        focus: true,
        show: true,
        ..Default::default()
    }
}

#[cfg(test)]
mod component_tests;
