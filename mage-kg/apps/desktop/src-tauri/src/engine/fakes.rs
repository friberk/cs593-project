//! In-memory fakes for the supervisor's ports. Each is a cheap handle onto shared state, so a test
//! keeps one clone to steer and inspect while the supervisor owns another.

use std::collections::HashMap;
use std::io;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::engine::discovery::{Discovery, DiscoveryReader};
use crate::engine::health::{Health, HealthChecker};
use crate::engine::spawn::{EngineCommand, EngineProcess, SpawnError, Spawner};
use crate::engine::supervisor::Clock;

pub const ROOT: &str = "/Users/alice/My Projects/mage toolkit";
pub const DATA_DIR: &str = "/Users/alice/.mage/dev/89b7eac0";

/// A discovery file for an engine on `port`, from `repo_root`, with token `token-<port>`.
pub fn engine_from(repo_root: Option<&str>, port: u16) -> Discovery {
    serde_json::from_value(serde_json::json!({
        "url": format!("http://127.0.0.1:{port}"),
        "port": port,
        "pid": 7000 + u32::from(port % 1000),
        "token": format!("token-{port}"),
        "version": "0.1.0",
        "started_at": "2026-10-28T09:00:00Z",
        "repo_root": repo_root,
        "profile": "dev",
    }))
    .unwrap()
}

/// An engine from this checkout.
pub fn ours(port: u16) -> Discovery {
    engine_from(Some(ROOT), port)
}

#[derive(Clone)]
pub struct FakeClock(Arc<Mutex<Instant>>);

impl FakeClock {
    pub fn new() -> Self {
        Self(Arc::new(Mutex::new(Instant::now())))
    }

    pub fn advance(&self, by: Duration) {
        *self.0.lock().unwrap() += by;
    }
}

impl Clock for FakeClock {
    fn now(&self) -> Instant {
        *self.0.lock().unwrap()
    }
}

#[derive(Clone, Default)]
pub struct FakeDiscovery(Arc<Mutex<Option<Discovery>>>);

impl FakeDiscovery {
    pub fn set(&self, engine: Option<Discovery>) {
        *self.0.lock().unwrap() = engine;
    }
}

impl DiscoveryReader for FakeDiscovery {
    fn read(&self) -> Option<Discovery> {
        self.0.lock().unwrap().clone()
    }
}

/// Answers `Running` only for a served engine's exact url and token, like the real engine's auth.
#[derive(Clone, Default)]
pub struct FakeHealth(Arc<Mutex<HashMap<(String, String), Health>>>);

impl FakeHealth {
    pub fn serve(&self, engine: &Discovery) {
        self.0
            .lock()
            .unwrap()
            .insert((engine.url.clone(), engine.token.clone()), Health::Running);
    }

    pub fn stop_serving(&self, engine: &Discovery) {
        self.0
            .lock()
            .unwrap()
            .remove(&(engine.url.clone(), engine.token.clone()));
    }
}

impl HealthChecker for FakeHealth {
    fn check(&self, url: &str, token: &str) -> Health {
        self.0
            .lock()
            .unwrap()
            .get(&(url.to_string(), token.to_string()))
            .copied()
            .unwrap_or(Health::Unreachable)
    }
}

/// One spawned engine: the test decides when it exits, and sees whether it was stopped.
#[derive(Clone, Default)]
pub struct FakeChild(Arc<Mutex<ChildState>>);

#[derive(Default)]
struct ChildState {
    exit: Option<i32>,
    stops: Vec<Duration>,
    last_output_line: Option<String>,
}

impl FakeChild {
    pub fn exit(&self, code: i32) {
        self.0.lock().unwrap().exit = Some(code);
    }

    /// The last non-empty line the engine wrote to its console log.
    pub fn last_output_line(&self, line: &str) {
        self.0.lock().unwrap().last_output_line = Some(line.to_string());
    }

    pub fn stops(&self) -> Vec<Duration> {
        self.0.lock().unwrap().stops.clone()
    }
}

struct FakeProcess {
    pid: u32,
    child: FakeChild,
}

impl EngineProcess for FakeProcess {
    fn pid(&self) -> u32 {
        self.pid
    }

    fn try_wait(&mut self) -> io::Result<Option<i32>> {
        Ok(self.child.0.lock().unwrap().exit)
    }

    fn last_output_line(&self) -> Option<String> {
        self.child.0.lock().unwrap().last_output_line.clone()
    }

    fn stop(&mut self, grace: Duration) -> io::Result<()> {
        let mut state = self.child.0.lock().unwrap();
        state.stops.push(grace);
        state.exit.get_or_insert(0);
        Ok(())
    }
}

#[derive(Clone)]
pub struct FakeSpawner {
    clock: FakeClock,
    state: Arc<Mutex<SpawnerState>>,
}

#[derive(Default)]
struct SpawnerState {
    spawns: Vec<(Instant, EngineCommand, FakeChild)>,
    refuse_with: Option<fn(&EngineCommand) -> SpawnError>,
}

impl FakeSpawner {
    pub fn new(clock: FakeClock) -> Self {
        Self {
            clock,
            state: Arc::default(),
        }
    }

    /// Every later spawn fails with the error `refusal` makes for its command.
    pub fn refuse_with(&self, refusal: fn(&EngineCommand) -> SpawnError) {
        self.state.lock().unwrap().refuse_with = Some(refusal);
    }

    pub fn count(&self) -> usize {
        self.state.lock().unwrap().spawns.len()
    }

    pub fn last(&self) -> FakeChild {
        self.state
            .lock()
            .unwrap()
            .spawns
            .last()
            .expect("a spawn")
            .2
            .clone()
    }

    pub fn last_spawned_at(&self) -> Instant {
        self.state.lock().unwrap().spawns.last().expect("a spawn").0
    }

    pub fn last_command(&self) -> EngineCommand {
        self.state
            .lock()
            .unwrap()
            .spawns
            .last()
            .expect("a spawn")
            .1
            .clone()
    }
}

impl Spawner for FakeSpawner {
    fn spawn(&self, command: &EngineCommand) -> Result<Box<dyn EngineProcess>, SpawnError> {
        let mut state = self.state.lock().unwrap();
        if let Some(refusal) = state.refuse_with {
            return Err(refusal(command));
        }
        let child = FakeChild::default();
        let pid = 9000 + u32::try_from(state.spawns.len()).unwrap();
        state
            .spawns
            .push((self.clock.now(), command.clone(), child.clone()));
        Ok(Box::new(FakeProcess { pid, child }))
    }
}

pub fn data_dir() -> PathBuf {
    PathBuf::from(DATA_DIR)
}

/// Runs the `#[ignore]`d test `name` of this test binary in a child process that `configure`
/// sets up (its environment, which a test must not change under parallel tests), and asserts that
/// exactly that one test ran and passed: a renamed target would match nothing and pass vacuously.
pub fn run_ignored_test(name: &str, configure: impl FnOnce(&mut std::process::Command)) {
    let mut child = std::process::Command::new(std::env::current_exe().unwrap());
    child.args(["--exact", name, "--ignored", "--quiet"]);
    configure(&mut child);
    let output = child.output().unwrap();
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(output.status.success(), "{output:?}");
    assert!(stdout.contains("test result: ok. 1 passed"), "{stdout}");
}
