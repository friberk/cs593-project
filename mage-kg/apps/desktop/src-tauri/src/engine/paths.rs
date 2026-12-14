//! Where the engine for this checkout lives: the checkout key, the repo root, the profile, and the
//! data folder layout shared with the Python engine.

use std::path::{Path, PathBuf};

use sha2::{Digest, Sha256};

/// The first 8 hex characters of the SHA-256 of the canonical repo-root path, as UTF-8.
pub fn checkout_key(root: &Path) -> String {
    let digest = Sha256::digest(root.to_string_lossy().as_bytes());
    digest[..4].iter().map(|b| format!("{b:02x}")).collect()
}

/// The checkout this shell was built from, canonicalised (symlinks resolved). The engine runs from
/// it, and an engine is ours only when its discovery names this root.
pub fn repo_root() -> PathBuf {
    canonical_or_reported(
        PathBuf::from(concat!(env!("CARGO_MANIFEST_DIR"), "/../../..")),
        |message| eprintln!("mage-desktop: {message}"),
    )
}

/// `path` canonicalised; if that fails, `path` as given, with the failure passed to `report`. No
/// engine will then match this root, so the failure must not go unseen.
fn canonical_or_reported(path: PathBuf, mut report: impl FnMut(String)) -> PathBuf {
    match path.canonicalize() {
        Ok(canonical) => canonical,
        Err(e) => {
            report(format!(
                "could not resolve the checkout {}: {e}",
                path.display()
            ));
            path
        }
    }
}

/// The engine profile this shell starts and attaches to.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Profile {
    Dev,
    E2e,
}

impl Profile {
    pub fn as_str(self) -> &'static str {
        match self {
            Profile::Dev => "dev",
            Profile::E2e => "e2e",
        }
    }
}

/// `e2e` for a shell built with `MAGE_PROFILE=e2e`, otherwise `dev`.
pub fn profile() -> Profile {
    profile_from(option_env!("MAGE_PROFILE"))
}

fn profile_from(built_with: Option<&str>) -> Profile {
    match built_with {
        Some("e2e") => Profile::E2e,
        _ => Profile::Dev,
    }
}

/// The engine's data folder: `<base>/<profile>/<checkout key>`, where `base` is `~/.mage`.
pub fn data_dir(base: &Path, profile: Profile, root: &Path) -> PathBuf {
    base.join(profile.as_str()).join(checkout_key(root))
}

/// `<base>/<profile>/<checkout key>/engine.json`.
pub fn discovery_file(base: &Path, profile: Profile, root: &Path) -> PathBuf {
    data_dir(base, profile, root).join("engine.json")
}

/// Where a spawned engine's stdout and stderr go.
pub fn console_log(data_dir: &Path) -> PathBuf {
    data_dir.join("logs").join("engine-console.log")
}

/// The engine's single-instance lock.
pub fn lock_file(data_dir: &Path) -> PathBuf {
    data_dir.join("engine.lock")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    #[test]
    fn checkout_key_matches_the_shared_vectors() {
        assert_eq!(
            checkout_key(Path::new("/Users/alice/mage-toolkit")),
            "7459d49f"
        );
        assert_eq!(
            checkout_key(Path::new("/Users/alice/My Projects/mage toolkit")),
            "89b7eac0"
        );
    }

    #[test]
    fn the_data_dir_is_keyed_by_profile_and_checkout() {
        let root = Path::new("/Users/alice/mage-toolkit");
        let base = Path::new("/Users/alice/.mage");
        let dev = base.join("dev").join("7459d49f");
        assert_eq!(data_dir(base, Profile::Dev, root), dev);
        assert_eq!(
            discovery_file(base, Profile::Dev, root),
            dev.join("engine.json")
        );
        assert_eq!(
            data_dir(base, Profile::E2e, root),
            base.join("e2e").join("7459d49f")
        );
    }

    #[test]
    fn the_console_log_and_lock_live_in_the_data_dir() {
        let dir = Path::new("/data dir");
        assert_eq!(
            console_log(dir),
            Path::new("/data dir/logs/engine-console.log")
        );
        assert_eq!(lock_file(dir), Path::new("/data dir/engine.lock"));
    }

    #[test]
    fn repo_root_is_the_canonical_checkout() {
        let root = repo_root();
        assert!(root.is_absolute());
        assert_eq!(root, root.canonicalize().unwrap());
        assert!(root.join("mise.toml").is_file(), "{root:?} is the checkout");
    }

    #[test]
    fn a_root_that_cannot_be_canonicalised_is_reported_and_kept() {
        let missing = PathBuf::from("/no/such/checkout/apps/desktop/../../..");
        let mut reports = Vec::new();
        let root = canonical_or_reported(missing.clone(), |message| reports.push(message));
        assert_eq!(root, missing);
        assert_eq!(reports.len(), 1, "{reports:?}");
        assert!(
            reports[0].contains("/no/such/checkout/apps/desktop/../../.."),
            "{reports:?}"
        );
    }

    #[test]
    fn a_canonical_root_is_not_reported() {
        let dir = tempfile::tempdir().unwrap();
        let mut reports = Vec::new();
        let root = canonical_or_reported(dir.path().join("."), |message| reports.push(message));
        assert_eq!(root, dir.path().canonicalize().unwrap());
        assert!(reports.is_empty(), "{reports:?}");
    }

    #[test]
    fn profile_is_e2e_only_when_built_for_e2e() {
        assert_eq!(profile_from(Some("e2e")), Profile::E2e);
        assert_eq!(profile_from(Some("dev")), Profile::Dev);
        assert_eq!(profile_from(Some("prod")), Profile::Dev);
        assert_eq!(profile_from(None), Profile::Dev);
        assert_eq!(Profile::Dev.as_str(), "dev");
        assert_eq!(Profile::E2e.as_str(), "e2e");
    }
}
