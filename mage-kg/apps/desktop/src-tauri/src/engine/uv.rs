//! Finding the `uv` executable. A Finder launch inherits almost no `PATH`, and on some machines uv
//! exists only behind mise, so the lookup goes well beyond `PATH`.

use std::fmt;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

/// The process environment, as far as the lookup needs it.
pub trait Env {
    fn var(&self, key: &str) -> Option<String>;
    /// Runs `<shell> -lc <script>` and returns its stdout, or `None` if it could not run in time.
    fn login_shell(&self, shell: &str, script: &str) -> Option<String>;
}

pub trait Fs {
    fn is_executable(&self, path: &Path) -> bool;
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UvNotFound;

impl fmt::Display for UvNotFound {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(
            "uv was not found. Install uv, or set MAGE_UV to the full path of the uv executable.",
        )
    }
}

impl std::error::Error for UvNotFound {}

/// Finds uv, in this order:
/// 1. `MAGE_UV`, taken as given;
/// 2. an executable `uv` on the inherited `PATH`;
/// 3. `~/.local/bin/uv`, `~/.cargo/bin/uv`, `/opt/homebrew/bin/uv`, `/usr/local/bin/uv`;
/// 4. the mise shim, `${MISE_DATA_DIR:-${XDG_DATA_HOME:-~/.local/share}/mise}/shims/uv`;
/// 5. `$SHELL -lc 'command -v uv'`. Never `-i`: an interactive shell prints aliases and escapes.
pub fn resolve(env: &dyn Env, fs: &dyn Fs) -> Result<PathBuf, UvNotFound> {
    let var = |key: &str| env.var(key).filter(|value| !value.is_empty());
    if let Some(chosen) = var("MAGE_UV") {
        return Ok(PathBuf::from(chosen));
    }
    let home = var("HOME").map(PathBuf::from);

    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Some(path) = var("PATH") {
        candidates.extend(std::env::split_paths(&path).map(|dir| dir.join("uv")));
    }
    if let Some(home) = &home {
        candidates.push(home.join(".local/bin/uv"));
        candidates.push(home.join(".cargo/bin/uv"));
    }
    candidates.push(PathBuf::from("/opt/homebrew/bin/uv"));
    candidates.push(PathBuf::from("/usr/local/bin/uv"));
    let mise_data = var("MISE_DATA_DIR").map(PathBuf::from).or_else(|| {
        var("XDG_DATA_HOME")
            .map(PathBuf::from)
            .or_else(|| home.as_ref().map(|home| home.join(".local/share")))
            .map(|data| data.join("mise"))
    });
    if let Some(mise_data) = mise_data {
        candidates.push(mise_data.join("shims/uv"));
    }
    if let Some(found) = candidates.into_iter().find(|path| fs.is_executable(path)) {
        return Ok(found);
    }

    var("SHELL")
        .and_then(|shell| env.login_shell(&shell, "command -v uv"))
        .and_then(|output| {
            let last = output
                .lines()
                .map(str::trim)
                .rfind(|line| !line.is_empty())?;
            let path = PathBuf::from(last);
            (path.is_absolute() && fs.is_executable(&path)).then_some(path)
        })
        .ok_or(UvNotFound)
}

/// The real process environment.
pub struct SystemEnv {
    pub login_shell_timeout: Duration,
}

impl Default for SystemEnv {
    fn default() -> Self {
        Self {
            login_shell_timeout: Duration::from_secs(5),
        }
    }
}

impl Env for SystemEnv {
    fn var(&self, key: &str) -> Option<String> {
        std::env::var(key).ok()
    }

    fn login_shell(&self, shell: &str, script: &str) -> Option<String> {
        let mut child = Command::new(shell)
            .args(["-lc", script])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        let mut stdout = child.stdout.take()?;
        // Read on a helper thread: a profile that hangs, or leaves a process holding stdout, must
        // not stall the supervisor past the deadline.
        let (sender, receiver) = mpsc::channel();
        thread::spawn(move || {
            let mut text = String::new();
            let _ = stdout.read_to_string(&mut text);
            let _ = sender.send(text);
        });
        let output = receiver.recv_timeout(self.login_shell_timeout).ok();
        if output.is_none() {
            let _ = child.kill();
        }
        let _ = child.wait();
        output
    }
}

/// The real file system.
pub struct SystemFs;

impl Fs for SystemFs {
    fn is_executable(&self, path: &Path) -> bool {
        use std::os::unix::fs::PermissionsExt;
        std::fs::metadata(path)
            .is_ok_and(|meta| meta.is_file() && meta.permissions().mode() & 0o111 != 0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::collections::{HashMap, HashSet};
    use std::path::PathBuf;
    use std::time::Duration;

    #[derive(Default)]
    struct FakeEnv {
        vars: HashMap<&'static str, &'static str>,
        shell_output: Option<&'static str>,
        shell_calls: RefCell<Vec<(String, String)>>,
    }

    impl FakeEnv {
        fn with(vars: &[(&'static str, &'static str)]) -> Self {
            Self {
                vars: vars.iter().copied().collect(),
                ..Self::default()
            }
        }
    }

    impl Env for FakeEnv {
        fn var(&self, key: &str) -> Option<String> {
            self.vars.get(key).map(|v| v.to_string())
        }

        fn login_shell(&self, shell: &str, script: &str) -> Option<String> {
            self.shell_calls
                .borrow_mut()
                .push((shell.to_string(), script.to_string()));
            self.shell_output.map(str::to_string)
        }
    }

    struct FakeFs(HashSet<PathBuf>);

    impl FakeFs {
        fn with(paths: &[&str]) -> Self {
            Self(paths.iter().map(PathBuf::from).collect())
        }
    }

    impl Fs for FakeFs {
        fn is_executable(&self, path: &Path) -> bool {
            self.0.contains(path)
        }
    }

    const EVERYWHERE: &[&str] = &[
        "/env/path/uv",
        "/h/.local/bin/uv",
        "/h/.cargo/bin/uv",
        "/opt/homebrew/bin/uv",
        "/usr/local/bin/uv",
        "/h/.local/share/mise/shims/uv",
    ];

    #[test]
    fn uv_prefers_mage_uv() {
        let env = FakeEnv::with(&[
            ("MAGE_UV", "/chosen/uv"),
            ("HOME", "/h"),
            ("PATH", "/env/path"),
        ]);
        let found = resolve(&env, &FakeFs::with(EVERYWHERE));
        assert_eq!(found, Ok(PathBuf::from("/chosen/uv")));
    }

    #[test]
    fn uv_ignores_an_empty_mage_uv() {
        let env = FakeEnv::with(&[("MAGE_UV", ""), ("HOME", "/h")]);
        let found = resolve(&env, &FakeFs::with(&["/h/.local/bin/uv"]));
        assert_eq!(found, Ok(PathBuf::from("/h/.local/bin/uv")));
    }

    #[test]
    fn uv_uses_the_inherited_path() {
        let env = FakeEnv::with(&[("HOME", "/h"), ("PATH", "/nothing/here:/env/path")]);
        let found = resolve(&env, &FakeFs::with(EVERYWHERE));
        assert_eq!(found, Ok(PathBuf::from("/env/path/uv")));
    }

    #[test]
    fn uv_tries_known_paths_in_order() {
        let env = FakeEnv::with(&[("HOME", "/h"), ("PATH", "/usr/bin:/bin")]);
        let cases: &[(&[&str], &str)] = &[
            (&EVERYWHERE[1..], "/h/.local/bin/uv"),
            (&EVERYWHERE[2..], "/h/.cargo/bin/uv"),
            (&EVERYWHERE[3..], "/opt/homebrew/bin/uv"),
            (&EVERYWHERE[4..], "/usr/local/bin/uv"),
        ];
        for (present, expected) in cases {
            let found = resolve(&env, &FakeFs::with(present));
            assert_eq!(found, Ok(PathBuf::from(expected)), "with {present:?}");
        }
    }

    #[test]
    fn uv_falls_back_to_the_mise_shim() {
        let cases: &[(&[(&str, &str)], &str)] = &[
            (&[("HOME", "/h")], "/h/.local/share/mise/shims/uv"),
            (
                &[("HOME", "/h"), ("XDG_DATA_HOME", "/xdg")],
                "/xdg/mise/shims/uv",
            ),
            (
                &[
                    ("HOME", "/h"),
                    ("XDG_DATA_HOME", "/xdg"),
                    ("MISE_DATA_DIR", "/mise data"),
                ],
                "/mise data/shims/uv",
            ),
        ];
        for (vars, expected) in cases {
            let env = FakeEnv::with(vars);
            let found = resolve(&env, &FakeFs::with(&[expected]));
            assert_eq!(found, Ok(PathBuf::from(expected)), "with {vars:?}");
        }
    }

    #[test]
    fn uv_falls_back_to_the_login_shell() {
        let env = FakeEnv {
            shell_output: Some("Last login: today\n/somewhere/uv\n"),
            ..FakeEnv::with(&[("HOME", "/h"), ("SHELL", "/bin/zsh")])
        };
        let found = resolve(&env, &FakeFs::with(&["/somewhere/uv"]));
        assert_eq!(found, Ok(PathBuf::from("/somewhere/uv")));
        assert_eq!(
            env.shell_calls.borrow().as_slice(),
            [("/bin/zsh".to_string(), "command -v uv".to_string())]
        );
    }

    #[test]
    fn uv_rejects_a_login_shell_answer_that_is_not_an_executable_path() {
        for output in ["alias uv='noglob uv'\n", "/not/executable/uv\n", ""] {
            let env = FakeEnv {
                shell_output: Some(output),
                ..FakeEnv::with(&[("HOME", "/h"), ("SHELL", "/bin/zsh")])
            };
            assert!(resolve(&env, &FakeFs::with(&[])).is_err(), "{output:?}");
        }
    }

    #[test]
    fn uv_not_found_names_mage_uv() {
        let env = FakeEnv::with(&[("HOME", "/h")]);
        let error = resolve(&env, &FakeFs::with(&[])).unwrap_err();
        assert!(error.to_string().contains("MAGE_UV"), "{error}");
    }

    #[test]
    fn the_system_fs_needs_an_executable_file() {
        use std::os::unix::fs::PermissionsExt;
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("uv");
        std::fs::write(&file, "#!/bin/sh\n").unwrap();
        assert!(!SystemFs.is_executable(&file));
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o755)).unwrap();
        assert!(SystemFs.is_executable(&file));
        assert!(!SystemFs.is_executable(dir.path()), "a folder is not uv");
    }

    #[test]
    fn the_system_env_runs_a_login_shell() {
        let env = SystemEnv::default();
        let output = env.login_shell("/bin/sh", "echo found-it").unwrap();
        assert!(output.contains("found-it"), "{output:?}");
    }

    #[test]
    fn the_system_env_gives_up_on_a_slow_login_shell() {
        let env = SystemEnv {
            login_shell_timeout: Duration::from_millis(200),
        };
        assert_eq!(env.login_shell("/bin/sh", "sleep 5; echo late"), None);
    }
}
