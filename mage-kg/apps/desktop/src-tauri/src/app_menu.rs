//! The macOS application menu, described as data (`spec`) and built from it (`build`).
//!
//! Only Quit is custom: it must go through the lifecycle seam instead of the stock exit.

use tauri::menu::{IsMenuItem, Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::{AppHandle, Runtime};

use crate::lifecycle::QUIT_ID;

/// A stock platform item.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Predefined {
    About,
    Separator,
    Hide,
    HideOthers,
    ShowAll,
    Undo,
    Redo,
    Cut,
    Copy,
    Paste,
    SelectAll,
    Minimize,
    Zoom,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MenuEntry {
    Predefined(Predefined),
    Custom {
        id: &'static str,
        label: &'static str,
        accelerator: &'static str,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MenuSection {
    pub title: &'static str,
    pub entries: Vec<MenuEntry>,
}

pub fn spec() -> Vec<MenuSection> {
    use MenuEntry::Predefined as P;
    use Predefined::*;
    vec![
        MenuSection {
            title: "MAGE",
            entries: vec![
                P(About),
                P(Separator),
                P(Hide),
                P(HideOthers),
                P(ShowAll),
                P(Separator),
                MenuEntry::Custom {
                    id: QUIT_ID,
                    label: "Quit MAGE",
                    accelerator: "CmdOrCtrl+Q",
                },
            ],
        },
        MenuSection {
            title: "Edit",
            entries: vec![P(Undo), P(Redo), P(Cut), P(Copy), P(Paste), P(SelectAll)],
        },
        MenuSection {
            title: "Window",
            entries: vec![P(Minimize), P(Zoom)],
        },
    ]
}

pub fn build<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<Menu<R>> {
    let sections = spec()
        .into_iter()
        .map(|section| {
            let entries = section
                .entries
                .iter()
                .map(|entry| build_entry(app, entry))
                .collect::<tauri::Result<Vec<_>>>()?;
            let refs: Vec<&dyn IsMenuItem<R>> = entries.iter().map(|entry| &**entry).collect();
            Submenu::with_items(app, section.title, true, &refs)
        })
        .collect::<tauri::Result<Vec<_>>>()?;
    let refs: Vec<&dyn IsMenuItem<R>> = sections
        .iter()
        .map(|section| section as &dyn IsMenuItem<R>)
        .collect();
    Menu::with_items(app, &refs)
}

fn build_entry<R: Runtime>(
    app: &AppHandle<R>,
    entry: &MenuEntry,
) -> tauri::Result<Box<dyn IsMenuItem<R>>> {
    Ok(match entry {
        MenuEntry::Custom {
            id,
            label,
            accelerator,
        } => Box::new(MenuItem::with_id(
            app,
            *id,
            *label,
            true,
            Some(*accelerator),
        )?),
        MenuEntry::Predefined(predefined) => match predefined {
            Predefined::About => Box::new(PredefinedMenuItem::about(app, None, None)?),
            Predefined::Separator => Box::new(PredefinedMenuItem::separator(app)?),
            Predefined::Hide => Box::new(PredefinedMenuItem::hide(app, None)?),
            Predefined::HideOthers => Box::new(PredefinedMenuItem::hide_others(app, None)?),
            Predefined::ShowAll => Box::new(PredefinedMenuItem::show_all(app, None)?),
            Predefined::Undo => Box::new(PredefinedMenuItem::undo(app, None)?),
            Predefined::Redo => Box::new(PredefinedMenuItem::redo(app, None)?),
            Predefined::Cut => Box::new(PredefinedMenuItem::cut(app, None)?),
            Predefined::Copy => Box::new(PredefinedMenuItem::copy(app, None)?),
            Predefined::Paste => Box::new(PredefinedMenuItem::paste(app, None)?),
            Predefined::SelectAll => Box::new(PredefinedMenuItem::select_all(app, None)?),
            Predefined::Minimize => Box::new(PredefinedMenuItem::minimize(app, None)?),
            Predefined::Zoom => Box::new(PredefinedMenuItem::maximize(app, None)?),
        },
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lifecycle::QUIT_ID;

    fn section(title: &str) -> MenuSection {
        spec()
            .into_iter()
            .find(|section| section.title == title)
            .unwrap_or_else(|| panic!("no {title} section"))
    }

    #[test]
    fn app_menu_has_custom_quit_with_cmd_q() {
        let mage = section("MAGE");
        assert_eq!(
            mage.entries.last(),
            Some(&MenuEntry::Custom {
                id: QUIT_ID,
                label: "Quit MAGE",
                accelerator: "CmdOrCtrl+Q",
            })
        );
    }

    #[test]
    fn app_menu_keeps_hide_and_about_in_the_app_section() {
        use Predefined::*;
        let entries: Vec<_> = section("MAGE")
            .entries
            .into_iter()
            .filter_map(|entry| match entry {
                MenuEntry::Predefined(predefined) => Some(predefined),
                MenuEntry::Custom { .. } => None,
            })
            .collect();
        assert_eq!(
            entries,
            [About, Separator, Hide, HideOthers, ShowAll, Separator]
        );
    }

    #[test]
    fn app_menu_rebuilds_edit_and_window() {
        use Predefined::*;
        let titles: Vec<_> = spec().iter().map(|section| section.title).collect();
        assert_eq!(titles, ["MAGE", "Edit", "Window"]);

        let predefined = |title| -> Vec<Predefined> {
            section(title)
                .entries
                .into_iter()
                .map(|entry| match entry {
                    MenuEntry::Predefined(predefined) => predefined,
                    MenuEntry::Custom { .. } => panic!("unexpected custom item in {title}"),
                })
                .collect()
        };
        assert_eq!(
            predefined("Edit"),
            [Undo, Redo, Cut, Copy, Paste, SelectAll]
        );
        assert_eq!(predefined("Window"), [Minimize, Zoom]);
    }
}
