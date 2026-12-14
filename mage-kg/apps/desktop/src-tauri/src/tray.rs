//! The menu-bar tray item, described as data (`spec`) and built from it (`build`).

use tauri::image::Image;
use tauri::menu::{IsMenuItem, Menu, MenuItem};
use tauri::tray::{TrayIcon, TrayIconBuilder};
use tauri::{AppHandle, Runtime, include_image};

use crate::lifecycle::{QUIT_ID, SHOW_ID};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrayItem {
    pub id: &'static str,
    pub label: &'static str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TraySpec {
    pub items: Vec<TrayItem>,
    /// A black-on-transparent image that macOS tints for light and dark menu bars.
    pub icon_as_template: bool,
}

pub fn spec() -> TraySpec {
    TraySpec {
        items: vec![
            TrayItem {
                id: SHOW_ID,
                label: "Show MAGE",
            },
            TrayItem {
                id: QUIT_ID,
                label: "Quit MAGE",
            },
        ],
        icon_as_template: true,
    }
}

pub fn build<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<TrayIcon<R>> {
    let spec = spec();
    let items = spec
        .items
        .iter()
        .map(|item| MenuItem::with_id(app, item.id, item.label, true, None::<&str>))
        .collect::<tauri::Result<Vec<_>>>()?;
    let refs: Vec<&dyn IsMenuItem<R>> = items
        .iter()
        .map(|item| item as &dyn IsMenuItem<R>)
        .collect();
    let icon: Image<'static> = include_image!("icons/tray.png");
    TrayIconBuilder::new()
        .icon(icon)
        .icon_as_template(spec.icon_as_template)
        .menu(&Menu::with_items(app, &refs)?)
        .build(app)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lifecycle::{QUIT_ID, SHOW_ID};

    #[test]
    fn tray_offers_show_and_quit() {
        let spec = spec();
        let items: Vec<_> = spec
            .items
            .iter()
            .map(|item| (item.id, item.label))
            .collect();
        assert_eq!(items, [(SHOW_ID, "Show MAGE"), (QUIT_ID, "Quit MAGE")]);
    }

    #[test]
    fn tray_icon_is_a_template_image() {
        assert!(spec().icon_as_template);
    }
}
