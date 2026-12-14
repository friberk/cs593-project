//! Window and app lifecycle decisions, kept pure so they are unit-testable without a running app.
//! `lib.rs` maps Tauri's events onto these types and carries out the returned actions.

/// Id of the "Show MAGE" tray item.
pub const SHOW_ID: &str = "show";
/// Id of the custom Quit item, shared by the app menu and the tray.
pub const QUIT_ID: &str = "quit";

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WindowEventKind {
    CloseRequested,
    Other,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WindowAction {
    /// Keep the window (and the engine) alive: hide it and persist its size and position.
    HideAndSaveState,
    None,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RunEventKind {
    /// The Dock icon was clicked (macOS).
    Reopen {
        has_visible_windows: bool,
    },
    ExitRequested {
        code: Option<i32>,
    },
    /// The app is exiting. A signal or a crash skips this; the engine's stdin watchdog covers
    /// those.
    Exit,
    Other,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RunAction {
    ShowMain,
    AllowExit,
    /// Stop the engine if the shell spawned it.
    StopEngine,
    None,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuAction {
    ShowMain,
    Quit,
}

pub fn on_window_event(event: &WindowEventKind) -> WindowAction {
    match event {
        WindowEventKind::CloseRequested => WindowAction::HideAndSaveState,
        WindowEventKind::Other => WindowAction::None,
    }
}

pub fn on_run_event(event: &RunEventKind) -> RunAction {
    match event {
        RunEventKind::Reopen {
            has_visible_windows: false,
        } => RunAction::ShowMain,
        // Quit goes through `app.exit(0)` from the menu or tray. Never veto an exit.
        RunEventKind::ExitRequested { .. } => RunAction::AllowExit,
        RunEventKind::Exit => RunAction::StopEngine,
        RunEventKind::Reopen { .. } | RunEventKind::Other => RunAction::None,
    }
}

pub fn on_menu_item(id: &str) -> Option<MenuAction> {
    match id {
        SHOW_ID => Some(MenuAction::ShowMain),
        QUIT_ID => Some(MenuAction::Quit),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn close_requested_hides_instead_of_quitting() {
        assert_eq!(
            on_window_event(&WindowEventKind::CloseRequested),
            WindowAction::HideAndSaveState
        );
    }

    #[test]
    fn reopen_without_visible_windows_shows_main() {
        let event = RunEventKind::Reopen {
            has_visible_windows: false,
        };
        assert_eq!(on_run_event(&event), RunAction::ShowMain);
    }

    #[test]
    fn menu_items_route_show_and_quit() {
        assert_eq!(on_menu_item("show"), Some(MenuAction::ShowMain));
        assert_eq!(on_menu_item("quit"), Some(MenuAction::Quit));
        assert_eq!(on_menu_item("hide"), None);
    }

    #[test]
    fn exit_stops_the_engine() {
        assert_eq!(on_run_event(&RunEventKind::Exit), RunAction::StopEngine);
    }

    #[test]
    fn exit_requests_are_never_prevented() {
        for code in [None, Some(0), Some(1), Some(-1)] {
            assert_eq!(
                on_run_event(&RunEventKind::ExitRequested { code }),
                RunAction::AllowExit,
                "code {code:?}"
            );
        }
    }
}
