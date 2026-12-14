//! Starting and stopping the engine process.

use std::ffi::OsString;
use std::fmt;
use std::fs::{DirBuilder, File, OpenOptions};
use std::io;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use crate::engine::paths::Profile;

pub trait Spawner {
    fn spawn(&self, command: &EngineCommand) -> Result<Box<dyn EngineProcess>, SpawnError>;
}

/// Why an engine could not be started. Its message is the reason the UI shows.
#[derive(Debug)]
pub enum SpawnError {
    /// The console log (or its folder) could not be opened, so nothing was started.
    ConsoleLog { path: PathBuf, source: io::Error },
    /// The program itself could not be started.
    Start { program: PathBuf, source: io::Error },
}

impl fmt::Display for SpawnError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            SpawnError::ConsoleLog { path, source } => {
                write!(
                    f,
                    "Could not open the engine log {}: {source}.",
                    path.display()
                )
            }
            SpawnError::Start { program, source } => write!(
                f,
                "Could not start the engine with {}: {source}.",
                program.display()
            ),
        }
    }
}

impl std::error::Error for SpawnError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            SpawnError::ConsoleLog { source, .. } | SpawnError::Start { source, .. } => {
                Some(source)
            }
        }
    }
}

/// A running engine the shell started. `Send`, so the supervisor can live on its own thread.
pub trait EngineProcess: Send {
    fn pid(&self) -> u32;
    /// The exit code once it has exited; a signal `n` reads as `128 + n`.
    fn try_wait(&mut self) -> io::Result<Option<i32>>;
    /// The last non-empty line of its console log, trimmed: what a failed start said last.
    fn last_output_line(&self) -> Option<String>;
    /// Stops it and waits for it, escalating after `grace`.
    fn stop(&mut self, grace: Duration) -> io::Result<()>;
}

/// How to start the engine: `uv run --project <root> mage daemon --profile <p> --parent-watchdog`,
/// one element per argument and never a shell string, so a root with spaces or `%` stays intact.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EngineCommand {
    pub program: PathBuf,
    pub args: Vec<OsString>,
    pub env: Vec<(OsString, OsString)>,
    pub cwd: PathBuf,
}

impl EngineCommand {
    pub fn new(uv: PathBuf, repo_root: &Path, profile: Profile) -> Self {
        let args = vec![
            OsString::from("run"),
            OsString::from("--project"),
            repo_root.as_os_str().to_owned(),
            OsString::from("mage"),
            OsString::from("daemon"),
            OsString::from("--profile"),
            OsString::from(profile.as_str()),
            OsString::from("--parent-watchdog"),
        ];
        Self {
            program: uv,
            args,
            env: vec![(OsString::from("PYTHONUNBUFFERED"), OsString::from("1"))],
            cwd: repo_root.to_path_buf(),
        }
    }
}

/// Spawns the real engine in its own process group, with stdout and stderr in the console log.
pub struct ProcessSpawner {
    console_log: PathBuf,
}

impl ProcessSpawner {
    pub fn new(console_log: PathBuf) -> Self {
        Self { console_log }
    }

    /// Truncated per spawn, so the log holds only the current engine's output.
    fn open_console_log(&self) -> io::Result<File> {
        if let Some(logs) = self.console_log.parent() {
            // The engine's data folder is private; create it that way if the shell gets there first.
            DirBuilder::new().recursive(true).mode(0o700).create(logs)?;
        }
        OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(&self.console_log)
    }
}

impl Spawner for ProcessSpawner {
    fn spawn(&self, command: &EngineCommand) -> Result<Box<dyn EngineProcess>, SpawnError> {
        let console_log_error = |source| SpawnError::ConsoleLog {
            path: self.console_log.clone(),
            source,
        };
        let log = self.open_console_log().map_err(console_log_error)?;
        let stdout = log.try_clone().map_err(console_log_error)?;
        let mut engine = Command::new(&command.program);
        for key in ambient_mage_variables_to_drop() {
            engine.env_remove(key);
        }
        let mut child = engine
            .args(&command.args)
            .envs(command.env.iter().map(|(key, value)| (key, value)))
            .current_dir(&command.cwd)
            // Held for the child's whole life: EOF is the engine's signal to stop, including when
            // this process dies without running any cleanup.
            .stdin(Stdio::piped())
            .stdout(stdout)
            .stderr(log)
            // `uv run` does not exec: Python is uv's child, so the whole group gets the signals.
            .process_group(0)
            .spawn()
            .map_err(|source| SpawnError::Start {
                program: command.program.clone(),
                source,
            })?;
        let stdin = child.stdin.take();
        Ok(Box::new(ChildProcess {
            child,
            stdin,
            console_log: self.console_log.clone(),
        }))
    }
}

/// The `MAGE_*` settings the engine may take from the shell's environment: the dev server port,
/// the log level, and the folder the add-repository dialog opens in. Any other one, such as
/// `MAGE_DATA_DIR`, `MAGE_PORT`, `MAGE_ENGINE_TOKEN` or `MAGE_WEB_DIST`, would move the engine away
/// from the data folder, port, token or UI this shell expects, so it never reaches the engine.
const INHERITED_MAGE_VARIABLES: [&str; 3] =
    ["MAGE_WEB_PORT", "MAGE_LOG_LEVEL", "MAGE_BROWSE_START"];

fn ambient_mage_variables_to_drop() -> Vec<OsString> {
    std::env::vars_os()
        .map(|(key, _)| key)
        .filter(|key| {
            key.as_encoded_bytes().starts_with(b"MAGE_")
                && !INHERITED_MAGE_VARIABLES.iter().any(|kept| key == kept)
        })
        .collect()
}

const POLL: Duration = Duration::from_millis(20);

struct ChildProcess {
    child: Child,
    stdin: Option<ChildStdin>,
    console_log: PathBuf,
}

impl ChildProcess {
    /// Waits up to `grace` for the child to exit; `true` if it did.
    fn exited_within(&mut self, grace: Duration) -> io::Result<bool> {
        let deadline = Instant::now() + grace;
        loop {
            if self.child.try_wait()?.is_some() {
                return Ok(true);
            }
            if Instant::now() >= deadline {
                return Ok(false);
            }
            thread::sleep(POLL);
        }
    }

    fn signal_group(&self, signal: libc::c_int) {
        let Ok(group) = libc::pid_t::try_from(self.child.id()) else {
            return;
        };
        // SAFETY: killpg only sends a signal. `process_group(0)` made the child's pid its group
        // id, and the child is not reaped yet, so that id cannot have been reused.
        unsafe { libc::killpg(group, signal) };
    }
}

impl EngineProcess for ChildProcess {
    fn pid(&self) -> u32 {
        self.child.id()
    }

    fn try_wait(&mut self) -> io::Result<Option<i32>> {
        Ok(self.child.try_wait()?.map(|status| {
            status
                .code()
                .unwrap_or_else(|| 128 + status.signal().unwrap_or(0))
        }))
    }

    /// The log is truncated per spawn, so its lines are this engine's alone.
    fn last_output_line(&self) -> Option<String> {
        let log = std::fs::read(&self.console_log).ok()?;
        String::from_utf8_lossy(&log)
            .lines()
            .map(str::trim)
            .rfind(|line| !line.is_empty())
            .map(str::to_string)
    }

    /// EOF on stdin, then SIGTERM to the group, then SIGKILL to the group, `grace` apart.
    fn stop(&mut self, grace: Duration) -> io::Result<()> {
        drop(self.stdin.take());
        if self.exited_within(grace)? {
            return Ok(());
        }
        self.signal_group(libc::SIGTERM);
        if self.exited_within(grace)? {
            return Ok(());
        }
        self.signal_group(libc::SIGKILL);
        self.child.wait().map(drop)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::paths::Profile;
    use std::ffi::OsString;
    use std::path::{Path, PathBuf};

    #[test]
    fn engine_command_passes_a_repo_root_with_spaces_as_one_argument() {
        let root = Path::new("/Users/alice/My Projects/mage toolkit %x");
        let command = EngineCommand::new(PathBuf::from("/opt/uv dir/uv"), root, Profile::Dev);
        assert_eq!(command.program, PathBuf::from("/opt/uv dir/uv"));
        let expected: Vec<OsString> = [
            "run",
            "--project",
            "/Users/alice/My Projects/mage toolkit %x",
            "mage",
            "daemon",
            "--profile",
            "dev",
            "--parent-watchdog",
        ]
        .into_iter()
        .map(OsString::from)
        .collect();
        assert_eq!(command.args, expected);
        assert_eq!(command.cwd, root);
        assert_eq!(
            command.env,
            vec![(OsString::from("PYTHONUNBUFFERED"), OsString::from("1"))]
        );
    }

    #[test]
    fn engine_command_names_the_e2e_profile() {
        let command = EngineCommand::new(PathBuf::from("uv"), Path::new("/r"), Profile::E2e);
        assert_eq!(command.args[6], "e2e");
    }

    #[cfg(unix)]
    mod process {
        use super::super::*;
        use crate::engine::fakes::run_ignored_test;
        use std::os::unix::fs::PermissionsExt;
        use std::time::Instant;

        const DEADLINE: Duration = Duration::from_secs(5);

        struct Rig {
            dir: tempfile::TempDir,
        }

        impl Rig {
            fn new() -> Self {
                Self {
                    dir: tempfile::tempdir().unwrap(),
                }
            }

            fn data_dir(&self) -> PathBuf {
                self.dir
                    .path()
                    .join("Application Support %x")
                    .join("89b7eac0")
            }

            fn console_log(&self) -> PathBuf {
                self.data_dir().join("logs").join("engine-console.log")
            }

            fn spawner(&self) -> ProcessSpawner {
                ProcessSpawner::new(self.console_log())
            }

            fn sh(&self, script: &str) -> EngineCommand {
                EngineCommand {
                    program: PathBuf::from("/bin/sh"),
                    args: vec!["-c".into(), script.into()],
                    env: vec![("PYTHONUNBUFFERED".into(), "1".into())],
                    cwd: self.dir.path().to_path_buf(),
                }
            }

            fn log(&self) -> String {
                std::fs::read_to_string(self.console_log()).unwrap_or_default()
            }

            /// Waits until the console log has `lines` lines, and returns them.
            fn log_lines(&self, lines: usize) -> Vec<String> {
                let deadline = Instant::now() + DEADLINE;
                loop {
                    let log = self.log();
                    if log.lines().count() >= lines {
                        return log.lines().map(str::to_string).collect();
                    }
                    assert!(Instant::now() < deadline, "the log stayed at {log:?}");
                    std::thread::sleep(Duration::from_millis(10));
                }
            }
        }

        fn alive(pid: u32) -> bool {
            let pid = libc::pid_t::try_from(pid).unwrap();
            // SAFETY: signal 0 only checks that the process exists.
            unsafe { libc::kill(pid, 0) == 0 }
        }

        fn wait_until_gone(pid: u32) -> bool {
            let deadline = Instant::now() + DEADLINE;
            while alive(pid) {
                if Instant::now() >= deadline {
                    return false;
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            true
        }

        fn exit_code(process: &mut dyn EngineProcess) -> i32 {
            let deadline = Instant::now() + DEADLINE;
            loop {
                if let Some(code) = process.try_wait().unwrap() {
                    return code;
                }
                assert!(Instant::now() < deadline, "the process never exited");
                std::thread::sleep(Duration::from_millis(10));
            }
        }

        #[test]
        fn stop_kills_the_whole_process_group() {
            let rig = Rig::new();
            let mut process = rig
                .spawner()
                .spawn(&rig.sh("sleep 600 & echo $!; wait"))
                .unwrap();
            let sleeper: u32 = rig.log_lines(1)[0].parse().unwrap();
            let shell = process.pid();
            assert!(alive(sleeper) && alive(shell));

            process.stop(Duration::from_millis(200)).unwrap();
            let shell_gone = wait_until_gone(shell);
            let sleeper_gone = wait_until_gone(sleeper);
            if !sleeper_gone {
                // Never leak a ten-minute process from a failing test.
                let pid = libc::pid_t::try_from(sleeper).unwrap();
                // SAFETY: plain kill of the pid this test started and recorded.
                unsafe { libc::kill(pid, libc::SIGKILL) };
            }
            assert!(shell_gone, "the shell survived");
            assert!(sleeper_gone, "its child survived");
        }

        #[test]
        fn dropping_stdin_gives_the_child_eof() {
            let rig = Rig::new();
            let mut process = rig.spawner().spawn(&rig.sh("read x; exit 7")).unwrap();
            let started = Instant::now();
            process.stop(DEADLINE).unwrap();
            assert!(started.elapsed() < DEADLINE, "it waited for a signal");
            assert_eq!(process.try_wait().unwrap(), Some(7));
        }

        #[test]
        fn stop_escalates_to_sigkill_when_sigterm_is_ignored() {
            let rig = Rig::new();
            let mut process = rig
                .spawner()
                .spawn(&rig.sh("trap '' TERM; echo ready; while :; do sleep 1; done"))
                .unwrap();
            rig.log_lines(1);
            process.stop(Duration::from_millis(200)).unwrap();
            assert_eq!(process.try_wait().unwrap(), Some(128 + libc::SIGKILL));
        }

        #[test]
        fn a_signal_reads_as_128_plus_its_number() {
            let rig = Rig::new();
            let mut process = rig.spawner().spawn(&rig.sh("kill -TERM $$")).unwrap();
            assert_eq!(exit_code(process.as_mut()), 128 + libc::SIGTERM);
        }

        #[test]
        fn the_child_runs_in_its_folder_with_its_environment() {
            let rig = Rig::new();
            let mut process = rig
                .spawner()
                .spawn(&rig.sh("echo \"$PYTHONUNBUFFERED\" > marker"))
                .unwrap();
            assert_eq!(exit_code(process.as_mut()), 0);
            let marker = std::fs::read_to_string(rig.dir.path().join("marker")).unwrap();
            assert_eq!(marker, "1\n");
        }

        #[test]
        fn the_console_log_takes_stdout_and_stderr_and_restarts_per_spawn() {
            let rig = Rig::new();
            let spawner = rig.spawner();
            let mut first = spawner.spawn(&rig.sh("echo first; echo oops >&2")).unwrap();
            assert_eq!(exit_code(first.as_mut()), 0);
            assert_eq!(rig.log(), "first\noops\n");

            let mut second = spawner.spawn(&rig.sh("echo second")).unwrap();
            assert_eq!(exit_code(second.as_mut()), 0);
            assert_eq!(rig.log(), "second\n");
        }

        #[test]
        fn the_last_output_line_is_the_last_non_empty_console_line_trimmed() {
            let rig = Rig::new();
            let mut process = rig
                .spawner()
                .spawn(&rig.sh(
                    "echo booting; echo '  boom: no such column  ' >&2; echo; echo '   '; exit 1",
                ))
                .unwrap();
            assert_eq!(exit_code(process.as_mut()), 1);
            assert_eq!(
                process.last_output_line().as_deref(),
                Some("boom: no such column")
            );
        }

        #[test]
        fn a_silent_engine_has_no_last_output_line() {
            let rig = Rig::new();
            let mut process = rig.spawner().spawn(&rig.sh("echo; exit 1")).unwrap();
            assert_eq!(exit_code(process.as_mut()), 1);
            assert_eq!(process.last_output_line(), None);
        }

        #[test]
        fn the_data_and_log_folders_are_private() {
            let rig = Rig::new();
            let mut process = rig.spawner().spawn(&rig.sh("true")).unwrap();
            assert_eq!(exit_code(process.as_mut()), 0);
            let mode = |path: &Path| std::fs::metadata(path).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode(&rig.data_dir()), 0o700);
            assert_eq!(mode(&rig.data_dir().join("logs")), 0o700);
            assert_eq!(mode(&rig.console_log()), 0o600);
        }

        #[test]
        fn a_missing_program_is_a_spawn_error() {
            let rig = Rig::new();
            let mut command = rig.sh("true");
            command.program = rig.dir.path().join("no such uv");
            let Err(error) = rig.spawner().spawn(&command) else {
                panic!("a missing program spawned");
            };
            assert!(matches!(error, SpawnError::Start { .. }), "{error:?}");
            let shown = error.to_string();
            assert!(
                shown.starts_with("Could not start the engine with "),
                "{shown}"
            );
            assert!(shown.contains("no such uv"), "{shown}");
        }

        #[test]
        fn an_unopenable_console_log_is_reported_as_such() {
            let rig = Rig::new();
            // A file where the logs folder should be.
            std::fs::create_dir_all(rig.data_dir()).unwrap();
            std::fs::write(rig.data_dir().join("logs"), "").unwrap();
            let Err(error) = rig.spawner().spawn(&rig.sh("true")) else {
                panic!("it spawned without a log");
            };
            assert!(matches!(error, SpawnError::ConsoleLog { .. }), "{error:?}");
            let shown = error.to_string();
            let expected = format!(
                "Could not open the engine log {}: ",
                rig.console_log().display()
            );
            assert!(shown.starts_with(&expected), "{shown}");
        }

        /// What an ambient environment might carry: the first four would point the engine at
        /// another data folder, port, token or UI, `MAGE_BROWSE_ROOTS` is a retired setting the
        /// engine no longer reads, and the three kept are harmless preferences.
        const AMBIENT_MAGE: [(&str, &str); 8] = [
            ("MAGE_DATA_DIR", "/somewhere/else"),
            ("MAGE_ENGINE_TOKEN", "a-leaked-token"),
            ("MAGE_PORT", "4242"),
            ("MAGE_WEB_DIST", "/another/ui"),
            ("MAGE_WEB_PORT", "5199"),
            ("MAGE_LOG_LEVEL", "debug"),
            ("MAGE_BROWSE_ROOTS", "/srv/work"),
            ("MAGE_BROWSE_START", "/srv/start"),
        ];

        #[test]
        fn the_engine_inherits_only_mage_web_port_mage_log_level_and_mage_browse_start() {
            // Re-run this test binary with the variables set, rather than mutating the shared
            // environment.
            run_ignored_test(
                "engine::spawn::tests::process::spawn_with_ambient_mage_variables",
                |child| {
                    child.envs(AMBIENT_MAGE);
                },
            );
        }

        #[test]
        #[ignore = "run by the_engine_inherits_only_mage_web_port_mage_log_level_and_mage_browse_start"]
        fn spawn_with_ambient_mage_variables() {
            for (key, value) in AMBIENT_MAGE {
                assert_eq!(std::env::var(key).as_deref(), Ok(value));
            }
            let rig = Rig::new();
            let mut process = rig
                .spawner()
                .spawn(&rig.sh("env | grep '^MAGE_' | sort"))
                .unwrap();
            assert_eq!(exit_code(process.as_mut()), 0);
            assert_eq!(
                rig.log(),
                "MAGE_BROWSE_START=/srv/start\nMAGE_LOG_LEVEL=debug\nMAGE_WEB_PORT=5199\n"
            );
        }
    }
}
