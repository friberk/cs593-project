//! Engine supervision: find, attach to, spawn, watch and stop the local Python engine.
//! The decisions live in `supervisor` as a plain state machine over small ports (spawner, health
//! checker, clock, discovery reader); the other modules are those ports' real adapters.

pub mod discovery;
#[cfg(test)]
mod fakes;
pub mod health;
pub mod paths;
pub mod spawn;
pub mod state;
pub mod supervisor;
pub mod uv;

use std::path::Path;
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender, TryRecvError};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use discovery::{DiscoveryReader, FileDiscovery};
use health::{HealthChecker, UreqHealthChecker};
use paths::Profile;
use spawn::{EngineCommand, ProcessSpawner, Spawner};
use state::{EngineStatus, SharedStatus};
use supervisor::{Clock, Supervisor, SupervisorConfig, SystemClock};
use uv::{SystemEnv, SystemFs, UvNotFound};

/// How often the supervisor thread ticks.
pub const TICK_EVERY: Duration = Duration::from_millis(500);

/// `MAGE_ENGINE_ATTACH_ONLY=1`: never spawn, only attach (the dev task runs its own engine).
pub fn attach_only_from(value: Option<&str>) -> bool {
    value == Some("1")
}

type RealSupervisor = Supervisor<ProcessSpawner, UreqHealthChecker, SystemClock, FileDiscovery>;

/// The supervisor over the real adapters, for this checkout's engine under `base` (`~/.mage`).
pub fn real_supervisor(base: &Path, attach_only: bool) -> RealSupervisor {
    let root = paths::repo_root();
    let profile = paths::profile();
    let command = uv::resolve(&SystemEnv::default(), &SystemFs)
        .map(|uv| EngineCommand::new(uv, &root, profile));
    supervisor_for(base, &root, profile, attach_only, command)
}

/// The real adapters for the `profile` engine of the checkout at `root`, spawning `command`.
fn supervisor_for(
    base: &Path,
    root: &Path,
    profile: Profile,
    attach_only: bool,
    command: Result<EngineCommand, UvNotFound>,
) -> RealSupervisor {
    let data_dir = paths::data_dir(base, profile, root);
    let config = SupervisorConfig {
        attach_only,
        ..SupervisorConfig::new(
            root.to_string_lossy().into_owned(),
            data_dir.clone(),
            command,
        )
    };
    Supervisor::new(
        config,
        ProcessSpawner::new(paths::console_log(&data_dir)),
        UreqHealthChecker::new(),
        SystemClock,
        FileDiscovery::new(paths::discovery_file(base, profile, root)),
    )
}

/// The supervisor's thread. Dropping it disconnects the stop channel, which the thread takes as a
/// stop: it shuts the supervisor down, without anyone waiting for it.
pub struct Supervision {
    stop: Sender<()>,
    thread: JoinHandle<()>,
}

impl Supervision {
    /// Builds the supervisor on a new thread (finding uv may run a login shell) and ticks it every
    /// `every`. Each change goes into `shared` first, then to `announce`.
    pub fn start<B, S, H, C, D>(
        build: B,
        every: Duration,
        shared: SharedStatus,
        announce: impl Fn(&EngineStatus) + Send + 'static,
    ) -> Self
    where
        B: FnOnce() -> Supervisor<S, H, C, D> + Send + 'static,
        S: Spawner,
        H: HealthChecker,
        C: Clock,
        D: DiscoveryReader,
    {
        let (stop, stopped) = mpsc::channel();
        let thread = thread::spawn(move || supervise(build, every, &stopped, &shared, announce));
        Self { stop, thread }
    }

    /// Stops supervising, stops a spawned engine, and waits for both.
    pub fn shutdown(self) {
        // The thread may already be gone (it panicked); then there is nothing left to stop.
        let _ = self.stop.send(());
        if self.thread.join().is_err() {
            eprintln!("mage-desktop: the engine supervisor panicked");
        }
    }
}

/// The supervisor thread's body: build, then tick every `every` until a stop arrives or the
/// channel disconnects, then shut down.
fn supervise<B, S, H, C, D>(
    build: B,
    every: Duration,
    stopped: &Receiver<()>,
    shared: &SharedStatus,
    announce: impl Fn(&EngineStatus),
) where
    B: FnOnce() -> Supervisor<S, H, C, D>,
    S: Spawner,
    H: HealthChecker,
    C: Clock,
    D: DiscoveryReader,
{
    let mut supervisor = build();
    // A quit during a slow build must not spawn an engine on its way out.
    if !matches!(stopped.try_recv(), Err(TryRecvError::Empty)) {
        return;
    }
    loop {
        if let Some(status) = supervisor.tick() {
            shared.set(status.clone());
            announce(&status);
        }
        match stopped.recv_timeout(every) {
            Err(RecvTimeoutError::Timeout) => {}
            Ok(()) | Err(RecvTimeoutError::Disconnected) => break,
        }
    }
    supervisor.shutdown();
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::fakes::{
        FakeClock, FakeDiscovery, FakeHealth, FakeSpawner, ROOT, data_dir, ours,
    };
    use crate::engine::paths::Profile;
    use crate::engine::spawn::EngineCommand;
    use crate::engine::state::{EngineState, EngineStatus, SharedStatus};
    use crate::engine::supervisor::{Supervisor, SupervisorConfig};
    use crate::engine::uv::UvNotFound;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::path::{Path, PathBuf};
    use std::sync::mpsc;
    use std::time::{Duration, Instant};

    const DEADLINE: Duration = Duration::from_secs(5);

    #[test]
    fn attach_only_is_set_by_exactly_one() {
        assert!(attach_only_from(Some("1")));
        for value in [None, Some(""), Some("0"), Some("true"), Some("yes")] {
            assert!(!attach_only_from(value), "{value:?}");
        }
    }

    type FakeSupervisor = Supervisor<FakeSpawner, FakeHealth, FakeClock, FakeDiscovery>;

    /// A builder for a supervisor over clones of the given fakes.
    fn fake_build(
        spawner: &FakeSpawner,
        health: &FakeHealth,
        discovery: &FakeDiscovery,
    ) -> impl FnOnce() -> FakeSupervisor + Send + 'static {
        let (spawner, health, discovery) = (spawner.clone(), health.clone(), discovery.clone());
        move || {
            let command = EngineCommand::new(PathBuf::from("/uv"), Path::new(ROOT), Profile::Dev);
            let config = SupervisorConfig::new(ROOT.to_string(), data_dir(), Ok(command));
            Supervisor::new(config, spawner, health, FakeClock::new(), discovery)
        }
    }

    #[test]
    fn a_stop_that_arrives_while_building_never_spawns() {
        // Building can take seconds (the uv lookup may run a login shell); a quit meanwhile wins.
        let spawner = FakeSpawner::new(FakeClock::new());
        let build = fake_build(&spawner, &FakeHealth::default(), &FakeDiscovery::default());
        let (stop, stopped) = mpsc::channel();
        stop.send(()).unwrap();
        supervise(
            build,
            Duration::from_millis(10),
            &stopped,
            &SharedStatus::default(),
            |_| {},
        );
        assert_eq!(spawner.count(), 0);
    }

    #[test]
    fn supervision_publishes_each_change_then_stops_the_engine_on_shutdown() {
        let spawner = FakeSpawner::new(FakeClock::new());
        let health = FakeHealth::default();
        let discovery = FakeDiscovery::default();
        let build = fake_build(&spawner, &health, &discovery);
        let shared = SharedStatus::default();
        let (announced, changes) = mpsc::channel();
        let supervision = Supervision::start(
            build,
            Duration::from_millis(10),
            shared.clone(),
            move |status: &EngineStatus| announced.send(status.clone()).unwrap(),
        );

        // Only once it has spawned does the engine come up; earlier, it would just be attached.
        let deadline = Instant::now() + DEADLINE;
        while spawner.count() == 0 {
            assert!(Instant::now() < deadline, "the supervisor never spawned");
            std::thread::sleep(Duration::from_millis(5));
        }
        let engine = ours(51000);
        discovery.set(Some(engine.clone()));
        health.serve(&engine);
        let change = changes.recv_timeout(DEADLINE).unwrap();
        assert_eq!(change, EngineStatus::running(&engine));
        assert_eq!(shared.snapshot(), change, "shared before it is announced");

        supervision.shutdown();
        assert_eq!(spawner.count(), 1);
        assert_eq!(spawner.last().stops().len(), 1);
        assert!(changes.try_recv().is_err(), "nothing after shutdown");
    }

    /// Answers every request with a healthy JSON body until the test ends.
    fn serve_healthy() -> u16 {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for stream in listener.incoming() {
                let Ok(mut stream) = stream else { return };
                let mut buf = [0u8; 4096];
                let _ = stream.read(&mut buf);
                let _ = stream.write_all(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\
                      Content-Length: 15\r\nConnection: close\r\n\r\n{\"status\":\"ok\"}",
                );
            }
        });
        port
    }

    #[test]
    fn the_real_adapters_attach_to_the_engine_in_the_discovery_file() {
        let mage_home = tempfile::tempdir().unwrap();
        let root = paths::repo_root();
        let file = paths::discovery_file(mage_home.path(), Profile::Dev, &root);
        assert_eq!(
            file,
            mage_home
                .path()
                .join("dev")
                .join(paths::checkout_key(&root))
                .join("engine.json")
        );
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        let port = serve_healthy();
        let engine = serde_json::json!({
            "url": format!("http://127.0.0.1:{port}"), "port": port, "pid": 1,
            "token": "t", "version": "0.1.0", "started_at": "2026-10-28T09:00:00Z",
            "repo_root": root.to_str().unwrap(), "profile": "dev"
        });
        std::fs::write(&file, engine.to_string()).unwrap();

        // No uv lookup (it may run the login shell), and without a command nothing can spawn.
        let mut supervisor = supervisor_for(
            mage_home.path(),
            &root,
            Profile::Dev,
            false,
            Err(UvNotFound),
        );
        let status = supervisor.tick().expect("a change");
        assert_eq!(status.state, EngineState::Running);
        assert_eq!(status.url, Some(format!("http://127.0.0.1:{port}")));
        assert_eq!(status.token.as_deref(), Some("t"));
    }
}
