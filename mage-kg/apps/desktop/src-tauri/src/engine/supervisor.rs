//! The supervision state machine. Plain Rust over four ports (spawner, health checker, clock and
//! discovery reader), so every decision is tested with fakes; Tauri only drives `tick`.
//!
//! - **Attach** to a healthy engine whose discovery names this checkout; never spawn then.
//! - Otherwise **spawn** one and report `starting` until its discovery file exists *and* it answers
//!   a health check, within `first_run_timeout`.
//! - **Restart** a spawned engine that crashes after it was ready, after 0.5, 1, 2, 4 and 8 s; the
//!   next crash is final. Running for `stable_after` forgives earlier crashes. An engine that exits
//!   before it was ever ready (a broken database, say) would fail the same way again, so that is
//!   final at once, quoting the last line of its console log. Exit 3 means another engine holds
//!   the folder's lock: attach to it, or fail. Exit 2 (a usage error, from the engine or from uv)
//!   is final at once.
//! - An attached engine that misses `attached_missed_checks` checks in a row is looked for afresh.
//! - **Attach-only** mode never spawns: it waits for an engine, and reports `failed` after
//!   `first_run_timeout` while still watching for one.
//! - **Failed** never spawns again, but still attaches to a live engine that turns up.
//! - `shutdown` stops only an engine this supervisor spawned.

use std::mem;
use std::path::PathBuf;
use std::time::{Duration, Instant};

use crate::engine::discovery::{Discovery, DiscoveryReader};
use crate::engine::health::{Health, HealthChecker};
use crate::engine::paths;
use crate::engine::spawn::{EngineCommand, EngineProcess, Spawner};
use crate::engine::state::EngineStatus;
use crate::engine::uv::UvNotFound;

/// How much of an engine's last console line a failure reason quotes.
const LAST_LINE_MAX_CHARS: usize = 200;

pub trait Clock {
    fn now(&self) -> Instant;
}

pub struct SystemClock;

impl Clock for SystemClock {
    fn now(&self) -> Instant {
        Instant::now()
    }
}

pub struct SupervisorConfig {
    /// Never spawn; only attach (`MAGE_ENGINE_ATTACH_ONLY=1`).
    pub attach_only: bool,
    /// The canonical checkout, compared with a discovery's `repo_root`.
    pub repo_root: String,
    /// The engine's data folder, named in failure reasons.
    pub data_dir: PathBuf,
    /// How to spawn the engine, or why it cannot be spawned.
    pub command: Result<EngineCommand, UvNotFound>,
    pub first_run_timeout: Duration,
    pub backoff_initial: Duration,
    pub backoff_max: Duration,
    pub max_consecutive_failures: u32,
    pub stable_after: Duration,
    pub attached_missed_checks: u32,
    pub stop_grace: Duration,
}

impl SupervisorConfig {
    pub fn new(
        repo_root: String,
        data_dir: PathBuf,
        command: Result<EngineCommand, UvNotFound>,
    ) -> Self {
        Self {
            attach_only: false,
            repo_root,
            data_dir,
            command,
            first_run_timeout: Duration::from_secs(120),
            backoff_initial: Duration::from_millis(500),
            backoff_max: Duration::from_secs(8),
            max_consecutive_failures: 5,
            stable_after: Duration::from_secs(60),
            attached_missed_checks: 3,
            // The engine stops in under 4.5 s: uvicorn's 1 s graceful shutdown, DBOS's 2 s wait for
            // running jobs, and overhead.
            stop_grace: Duration::from_secs(5),
        }
    }

    fn console_log(&self) -> String {
        paths::console_log(&self.data_dir).display().to_string()
    }
}

enum Phase {
    /// Look for a live engine, then attach, wait or spawn.
    Looking,
    /// Attach-only: no engine yet.
    Waiting {
        since: Instant,
    },
    Attached {
        engine: Discovery,
        missed: u32,
    },
    Spawned {
        process: Box<dyn EngineProcess>,
        spawned_at: Instant,
        /// The engine and when it first answered.
        ready: Option<(Discovery, Instant)>,
    },
    Backoff {
        until: Instant,
    },
    Failed(String),
    Stopped,
}

pub struct Supervisor<S, H, C, D> {
    config: SupervisorConfig,
    spawner: S,
    checker: H,
    clock: C,
    discovery: D,
    phase: Phase,
    /// Consecutive exits of spawned engines.
    failures: u32,
    status: EngineStatus,
}

impl<S, H, C, D> Supervisor<S, H, C, D>
where
    S: Spawner,
    H: HealthChecker,
    C: Clock,
    D: DiscoveryReader,
{
    pub fn new(config: SupervisorConfig, spawner: S, checker: H, clock: C, discovery: D) -> Self {
        Self {
            config,
            spawner,
            checker,
            clock,
            discovery,
            phase: Phase::Looking,
            failures: 0,
            status: EngineStatus::starting(),
        }
    }

    /// Advances supervision by one step. Returns the new status when it changed.
    pub fn tick(&mut self) -> Option<EngineStatus> {
        if matches!(self.phase, Phase::Stopped) {
            return None;
        }
        let phase = mem::replace(&mut self.phase, Phase::Stopped);
        self.phase = self.step(phase);
        let status = self.current_status();
        (status != self.status).then(|| {
            self.status = status.clone();
            status
        })
    }

    /// Stops the engine if this supervisor spawned it; an attached engine is left running.
    pub fn shutdown(&mut self) {
        if let Phase::Spawned { mut process, .. } = mem::replace(&mut self.phase, Phase::Stopped) {
            self.stop(process.as_mut());
        }
    }

    fn step(&mut self, phase: Phase) -> Phase {
        let now = self.clock.now();
        match phase {
            Phase::Looking => self.attach_or_start(),
            Phase::Waiting { since } => match self.live_engine() {
                Some(engine) => self.attach(engine),
                None => Phase::Waiting { since },
            },
            Phase::Attached { engine, missed } => {
                if self.checker.check(&engine.url, &engine.token) == Health::Running {
                    Phase::Attached { engine, missed: 0 }
                } else if missed + 1 >= self.config.attached_missed_checks {
                    self.attach_or_start()
                } else {
                    Phase::Attached {
                        engine,
                        missed: missed + 1,
                    }
                }
            }
            Phase::Spawned {
                process,
                spawned_at,
                ready,
            } => self.watch(process, spawned_at, ready),
            Phase::Backoff { until } if now >= until => self.spawn(),
            // Never spawn again from here, but take an engine that turns up (a lock holder that
            // was still booting, or one started by hand).
            Phase::Failed(reason) => match self.live_engine() {
                Some(engine) => self.attach(engine),
                None => Phase::Failed(reason),
            },
            phase @ (Phase::Backoff { .. } | Phase::Stopped) => phase,
        }
    }

    fn current_status(&self) -> EngineStatus {
        match &self.phase {
            Phase::Attached { engine, .. }
            | Phase::Spawned {
                ready: Some((engine, _)),
                ..
            } => EngineStatus::running(engine),
            Phase::Waiting { since }
                if self.clock.now() - *since >= self.config.first_run_timeout =>
            {
                EngineStatus::failed(
                    "No engine is running for this checkout, and MAGE_ENGINE_ATTACH_ONLY=1 \
                     never starts one. Start it with `mage daemon`, or check the engine's \
                     terminal."
                        .to_string(),
                )
            }
            Phase::Failed(reason) => EngineStatus::failed(reason.clone()),
            Phase::Stopped => self.status.clone(),
            Phase::Looking
            | Phase::Waiting { .. }
            | Phase::Spawned { .. }
            | Phase::Backoff { .. } => EngineStatus::starting(),
        }
    }

    /// A healthy engine whose discovery names this checkout.
    fn live_engine(&self) -> Option<Discovery> {
        self.discovery.read().filter(|engine| {
            engine.repo_root.as_deref() == Some(self.config.repo_root.as_str())
                && self.checker.check(&engine.url, &engine.token) == Health::Running
        })
    }

    fn attach(&mut self, engine: Discovery) -> Phase {
        self.failures = 0;
        Phase::Attached { engine, missed: 0 }
    }

    fn attach_or_start(&mut self) -> Phase {
        match self.live_engine() {
            Some(engine) => self.attach(engine),
            None if self.config.attach_only => Phase::Waiting {
                since: self.clock.now(),
            },
            None => self.spawn(),
        }
    }

    fn spawn(&mut self) -> Phase {
        let command = match &self.config.command {
            Ok(command) => command,
            Err(not_found) => return Phase::Failed(not_found.to_string()),
        };
        match self.spawner.spawn(command) {
            Ok(process) => {
                eprintln!("mage-desktop: started the engine (pid {})", process.pid());
                Phase::Spawned {
                    process,
                    spawned_at: self.clock.now(),
                    ready: None,
                }
            }
            Err(error) => Phase::Failed(error.to_string()),
        }
    }

    fn watch(
        &mut self,
        mut process: Box<dyn EngineProcess>,
        spawned_at: Instant,
        ready: Option<(Discovery, Instant)>,
    ) -> Phase {
        let now = self.clock.now();
        match process.try_wait() {
            Ok(None) => {
                let ready = ready.or_else(|| self.live_engine().map(|engine| (engine, now)));
                if ready.is_none() && now - spawned_at >= self.config.first_run_timeout {
                    self.stop(process.as_mut());
                    return Phase::Failed(format!(
                        "The engine did not start within {} s. See {}.",
                        self.config.first_run_timeout.as_secs(),
                        self.config.console_log()
                    ));
                }
                Phase::Spawned {
                    process,
                    spawned_at,
                    ready,
                }
            }
            Ok(Some(3)) => match self.live_engine() {
                Some(engine) => self.attach(engine),
                None => Phase::Failed(format!(
                    "Another engine holds the lock {} but is not answering. Stop it, then \
                     reopen MAGE.",
                    paths::lock_file(&self.config.data_dir).display()
                )),
            },
            Ok(Some(2)) => Phase::Failed(format!(
                "The engine exited with code 2 (a usage error, or uv failing before the engine \
                 started). See {}.",
                self.config.console_log()
            )),
            Ok(Some(code)) => match ready {
                Some((_, since)) => self.exited(code, since),
                None => Phase::Failed(self.exited_before_ready(code, process.as_ref())),
            },
            Err(e) => {
                self.stop(process.as_mut());
                Phase::Failed(format!("Lost track of the engine process: {e}."))
            }
        }
    }

    /// Why an engine that never got ready is not restarted: it would fail the same way again.
    fn exited_before_ready(&self, code: i32, process: &dyn EngineProcess) -> String {
        eprintln!("mage-desktop: the engine exited with code {code} before it was ready");
        let said = process.last_output_line().map_or_else(String::new, |line| {
            let mut kept: String = line.chars().take(LAST_LINE_MAX_CHARS).collect();
            if line.chars().count() > LAST_LINE_MAX_CHARS {
                kept.push('…');
            }
            format!(": {kept}")
        });
        format!(
            "The engine exited with code {code} before it was ready{said}. See {}.",
            self.config.console_log()
        )
    }

    /// A crash of an engine that was running since `running_since`: restart it after a backoff.
    fn exited(&mut self, code: i32, running_since: Instant) -> Phase {
        let now = self.clock.now();
        eprintln!("mage-desktop: the engine exited with code {code}");
        if now - running_since >= self.config.stable_after {
            self.failures = 0;
        }
        self.failures += 1;
        if self.failures > self.config.max_consecutive_failures {
            return Phase::Failed(format!(
                "The engine stopped {} times in a row (last exit code {code}). See {}.",
                self.failures,
                self.config.console_log()
            ));
        }
        let doublings = (self.failures - 1).min(16);
        let delay = (self.config.backoff_initial * (1 << doublings)).min(self.config.backoff_max);
        Phase::Backoff { until: now + delay }
    }

    fn stop(&self, process: &mut dyn EngineProcess) {
        if let Err(e) = process.stop(self.config.stop_grace) {
            eprintln!("mage-desktop: failed to stop the engine: {e}");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::fakes::{
        FakeClock, FakeDiscovery, FakeHealth, FakeSpawner, ROOT, data_dir, engine_from, ours,
    };
    use crate::engine::paths::Profile;
    use crate::engine::spawn::{EngineCommand, SpawnError};
    use crate::engine::state::{EngineState, EngineStatus};
    use crate::engine::uv::UvNotFound;
    use std::io;
    use std::path::{Path, PathBuf};
    use std::time::Duration;

    const STEP: Duration = Duration::from_millis(100);

    fn command() -> EngineCommand {
        EngineCommand::new(PathBuf::from("/uv"), Path::new(ROOT), Profile::Dev)
    }

    fn config() -> SupervisorConfig {
        SupervisorConfig::new(ROOT.to_string(), data_dir(), Ok(command()))
    }

    fn console_log() -> String {
        data_dir()
            .join("logs/engine-console.log")
            .display()
            .to_string()
    }

    struct Rig {
        clock: FakeClock,
        spawner: FakeSpawner,
        health: FakeHealth,
        discovery: FakeDiscovery,
        supervisor: Supervisor<FakeSpawner, FakeHealth, FakeClock, FakeDiscovery>,
        /// The status as the UI would know it: the start value, then each reported change.
        last: EngineStatus,
    }

    impl Rig {
        fn with(config: SupervisorConfig) -> Self {
            let clock = FakeClock::new();
            let spawner = FakeSpawner::new(clock.clone());
            let health = FakeHealth::default();
            let discovery = FakeDiscovery::default();
            let supervisor = Supervisor::new(
                config,
                spawner.clone(),
                health.clone(),
                clock.clone(),
                discovery.clone(),
            );
            Self {
                clock,
                spawner,
                health,
                discovery,
                supervisor,
                last: EngineStatus::starting(),
            }
        }

        fn new() -> Self {
            Self::with(config())
        }

        fn attach_only() -> Self {
            Self::with(SupervisorConfig {
                attach_only: true,
                ..config()
            })
        }

        fn tick(&mut self) -> Option<EngineStatus> {
            let change = self.supervisor.tick();
            if let Some(status) = &change {
                assert_ne!(*status, self.last, "a reported change must be a change");
                self.last = status.clone();
            }
            change
        }

        fn status(&self) -> EngineStatus {
            self.last.clone()
        }

        /// The engine writes its discovery file and answers health checks.
        fn engine_up(&self, engine: &crate::engine::discovery::Discovery) {
            self.discovery.set(Some(engine.clone()));
            self.health.serve(engine);
        }

        /// The engine stops answering and its discovery file is gone.
        fn engine_gone(&self, engine: &crate::engine::discovery::Discovery) {
            self.discovery.set(None);
            self.health.stop_serving(engine);
        }

        fn wait(&mut self, total: Duration) {
            let mut waited = Duration::ZERO;
            while waited < total {
                self.clock.advance(STEP);
                waited += STEP;
                self.tick();
            }
        }

        /// The current engine answers (if it did not yet), then crashes with `code`; measures how
        /// long the restart takes. Only an engine that was ready is restarted.
        fn restart_delay_after_crash(&mut self, code: i32) -> Duration {
            let spawns = self.spawner.count();
            let engine = ours(51000);
            self.engine_up(&engine);
            self.tick();
            assert_eq!(self.status(), EngineStatus::running(&engine));
            self.engine_gone(&engine);
            self.spawner.last().exit(code);
            self.tick();
            let crashed_at = self.clock.now();
            assert_eq!(self.status().state, EngineState::Starting);
            for _ in 0..200 {
                self.clock.advance(STEP);
                self.tick();
                if self.spawner.count() > spawns {
                    return self.spawner.last_spawned_at() - crashed_at;
                }
            }
            panic!("the engine was never restarted");
        }
    }

    fn secs(s: f64) -> Duration {
        Duration::from_secs_f64(s)
    }

    #[test]
    fn attaches_to_a_healthy_engine_from_its_own_checkout_and_never_spawns() {
        let mut rig = Rig::new();
        let engine = ours(51000);
        rig.engine_up(&engine);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&engine)));
        rig.wait(secs(10.0));
        assert_eq!(rig.status(), EngineStatus::running(&engine));
        assert_eq!(rig.spawner.count(), 0);
    }

    #[test]
    fn ignores_an_engine_from_another_checkout() {
        for repo_root in [Some("/Users/alice/other checkout"), None] {
            let mut rig = Rig::new();
            rig.engine_up(&engine_from(repo_root, 51000));
            rig.tick();
            assert_eq!(rig.spawner.count(), 1, "with {repo_root:?}");
            assert_eq!(rig.status(), EngineStatus::starting());
        }
    }

    #[test]
    fn treats_a_dead_or_unhealthy_discovery_as_stale_and_spawns() {
        let mut rig = Rig::new();
        // A crash left the file behind; nothing answers on its port.
        rig.discovery.set(Some(ours(51000)));
        rig.tick();
        assert_eq!(rig.spawner.count(), 1);
        assert_eq!(rig.status(), EngineStatus::starting());
    }

    #[test]
    fn spawns_the_configured_command() {
        let mut rig = Rig::new();
        rig.tick();
        assert_eq!(rig.spawner.last_command(), command());
    }

    #[test]
    fn is_starting_until_discovery_and_health_then_running() {
        let mut rig = Rig::new();
        assert_eq!(rig.tick(), None, "the status starts as starting");
        assert_eq!(rig.spawner.count(), 1);
        rig.wait(secs(5.0));
        assert_eq!(rig.status(), EngineStatus::starting());

        // The file appears before the server is ready.
        let engine = ours(51000);
        rig.discovery.set(Some(engine.clone()));
        assert_eq!(rig.tick(), None);
        rig.health.serve(&engine);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&engine)));
        assert_eq!(rig.tick(), None, "only changes are reported");
        assert_eq!(rig.spawner.count(), 1);
    }

    #[test]
    fn fails_after_the_first_run_timeout() {
        let mut rig = Rig::new();
        rig.tick();
        rig.clock.advance(secs(119.9));
        assert_eq!(rig.tick(), None);
        rig.clock.advance(secs(0.1));
        let status = rig.tick().expect("a change");
        assert_eq!(status.state, EngineState::Failed);
        let reason = status.reason.unwrap();
        assert!(reason.contains("120 s"), "{reason}");
        assert!(reason.contains(&console_log()), "{reason}");
        assert_eq!(
            rig.spawner.last().stops().len(),
            1,
            "the slow engine is stopped"
        );
        rig.wait(secs(30.0));
        assert_eq!(rig.spawner.count(), 1, "a failure is final");
    }

    #[test]
    fn attaches_when_the_spawned_engine_exits_3() {
        let mut rig = Rig::new();
        rig.tick();
        // Another engine took the folder's lock first.
        let other = ours(52000);
        rig.engine_up(&other);
        rig.spawner.last().exit(3);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&other)));
        rig.wait(secs(10.0));
        assert_eq!(rig.spawner.count(), 1);
    }

    #[test]
    fn exit_3_without_a_live_engine_fails_naming_the_lock() {
        let mut rig = Rig::new();
        rig.tick();
        rig.spawner.last().exit(3);
        let status = rig.tick().expect("a change");
        assert_eq!(status.state, EngineState::Failed);
        let lock = data_dir().join("engine.lock").display().to_string();
        assert!(status.reason.unwrap().contains(&lock));
        rig.wait(secs(30.0));
        assert_eq!(rig.spawner.count(), 1, "no loop");
    }

    #[test]
    fn after_exit_3_it_attaches_once_the_lock_holder_answers() {
        // The engine holding the lock was still booting when ours gave up.
        let mut rig = Rig::new();
        rig.tick();
        rig.spawner.last().exit(3);
        assert_eq!(rig.tick().unwrap().state, EngineState::Failed);
        rig.wait(secs(5.0));

        let holder = ours(52000);
        rig.engine_up(&holder);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&holder)));
        assert_eq!(rig.spawner.count(), 1);
    }

    #[test]
    fn after_the_first_run_timeout_it_attaches_when_an_engine_appears() {
        let mut rig = Rig::new();
        rig.tick();
        rig.wait(secs(120.0));
        assert_eq!(rig.status().state, EngineState::Failed);

        let engine = ours(51000);
        rig.engine_up(&engine);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&engine)));
        assert_eq!(rig.spawner.count(), 1);
    }

    #[test]
    fn degraded_health_is_running_and_never_restarts() {
        // The health checker reports a degraded (503) engine as `Running`; see `health`.
        let mut rig = Rig::new();
        rig.tick();
        let engine = ours(51000);
        rig.engine_up(&engine);
        rig.tick();
        rig.wait(secs(600.0));
        assert_eq!(rig.status(), EngineStatus::running(&engine));
        assert_eq!(rig.spawner.count(), 1);
    }

    #[test]
    fn restarts_an_engine_that_crashes_after_it_was_ready_with_backoff() {
        let mut rig = Rig::new();
        rig.tick();
        let delays: Vec<Duration> = (0..5).map(|_| rig.restart_delay_after_crash(1)).collect();
        assert_eq!(
            delays,
            [secs(0.5), secs(1.0), secs(2.0), secs(4.0), secs(8.0)]
        );

        let engine = ours(51000);
        rig.engine_up(&engine);
        rig.tick();
        rig.engine_gone(&engine);
        rig.spawner.last().exit(1);
        let status = rig.tick().expect("a change");
        assert_eq!(status.state, EngineState::Failed);
        let reason = status.reason.unwrap();
        assert!(reason.contains("stopped 6 times in a row"), "{reason}");
        assert!(reason.contains(&console_log()), "{reason}");
        rig.wait(secs(60.0));
        assert_eq!(rig.spawner.count(), 6, "no restart after failing");
    }

    #[test]
    fn an_exit_before_ready_fails_at_once_with_the_last_log_line() {
        // A broken database (a failed migration, say) fails every start the same way; restarting
        // would only loop, taking a backup each time.
        let mut rig = Rig::new();
        rig.tick();
        rig.spawner
            .last()
            .last_output_line("sqlite3.OperationalError: no such column: repos.slug");
        rig.spawner.last().exit(1);
        let status = rig.tick().expect("a change");
        assert_eq!(status.state, EngineState::Failed);
        assert_eq!(
            status.reason.unwrap(),
            format!(
                "The engine exited with code 1 before it was ready: \
                 sqlite3.OperationalError: no such column: repos.slug. See {}.",
                console_log()
            )
        );
        rig.wait(secs(60.0));
        assert_eq!(rig.spawner.count(), 1, "no restart");
    }

    #[test]
    fn an_exit_before_ready_without_output_names_the_log() {
        let mut rig = Rig::new();
        rig.tick();
        rig.spawner.last().exit(137);
        let reason = rig.tick().expect("a change").reason.unwrap();
        assert_eq!(
            reason,
            format!(
                "The engine exited with code 137 before it was ready. See {}.",
                console_log()
            )
        );
    }

    #[test]
    fn a_long_last_log_line_is_capped_at_200_characters() {
        let mut rig = Rig::new();
        rig.tick();
        let line = "é".repeat(150) + &"x".repeat(150);
        rig.spawner.last().last_output_line(&line);
        rig.spawner.last().exit(1);
        let reason = rig.tick().expect("a change").reason.unwrap();
        let kept: String = line.chars().take(200).collect();
        assert!(reason.contains(&format!(": {kept}…. See ")), "{reason}");
    }

    #[test]
    fn a_restart_that_exits_before_ready_fails_at_once() {
        let mut rig = Rig::new();
        rig.tick();
        rig.restart_delay_after_crash(1);
        rig.spawner.last().exit(1);
        let reason = rig.tick().expect("a change").reason.unwrap();
        assert!(reason.contains("before it was ready"), "{reason}");
        rig.wait(secs(60.0));
        assert_eq!(rig.spawner.count(), 2);
    }

    #[test]
    fn after_an_exit_before_ready_it_attaches_when_an_engine_appears() {
        let mut rig = Rig::new();
        rig.tick();
        rig.spawner.last().exit(1);
        assert_eq!(rig.tick().unwrap().state, EngineState::Failed);

        let engine = ours(52000);
        rig.engine_up(&engine);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&engine)));
        assert_eq!(rig.spawner.count(), 1);
    }

    #[test]
    fn a_crash_while_running_goes_back_to_starting() {
        let mut rig = Rig::new();
        rig.tick();
        let engine = ours(51000);
        rig.engine_up(&engine);
        rig.tick();
        rig.engine_gone(&engine);
        rig.spawner.last().exit(-9);
        assert_eq!(rig.tick(), Some(EngineStatus::starting()));
    }

    #[test]
    fn stable_running_resets_the_failure_count() {
        let mut rig = Rig::new();
        rig.tick();
        for _ in 0..3 {
            rig.restart_delay_after_crash(1);
        }
        let engine = ours(51000);
        rig.engine_up(&engine);
        rig.tick();
        rig.wait(secs(60.0));
        assert_eq!(rig.restart_delay_after_crash(1), secs(0.5));
    }

    #[test]
    fn a_short_run_keeps_the_failure_count() {
        let mut rig = Rig::new();
        rig.tick();
        for _ in 0..3 {
            rig.restart_delay_after_crash(1);
        }
        let engine = ours(51000);
        rig.engine_up(&engine);
        rig.tick();
        rig.wait(secs(59.0));
        assert_eq!(rig.restart_delay_after_crash(1), secs(4.0));
    }

    #[test]
    fn a_usage_error_fails_at_once() {
        let mut rig = Rig::new();
        rig.tick();
        rig.spawner.last().exit(2);
        let status = rig.tick().expect("a change");
        assert_eq!(status.state, EngineState::Failed);
        let reason = status.reason.unwrap();
        // uv exits 2 for its own errors too, so the reason must not blame the engine alone.
        assert!(
            reason.contains(
                "exited with code 2 (a usage error, or uv failing before the engine started)"
            ),
            "{reason}"
        );
        assert!(reason.contains(&console_log()), "{reason}");
        rig.wait(secs(30.0));
        assert_eq!(rig.spawner.count(), 1);
    }

    #[test]
    fn a_missing_uv_fails_with_its_message() {
        let mut rig = Rig::with(SupervisorConfig::new(
            ROOT.to_string(),
            data_dir(),
            Err(UvNotFound),
        ));
        let status = rig.tick().expect("a change");
        assert_eq!(status, EngineStatus::failed(UvNotFound.to_string()));
    }

    #[test]
    fn a_missing_uv_still_attaches() {
        let mut rig = Rig::with(SupervisorConfig::new(
            ROOT.to_string(),
            data_dir(),
            Err(UvNotFound),
        ));
        let engine = ours(51000);
        rig.engine_up(&engine);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&engine)));
    }

    #[test]
    fn a_spawn_error_fails_naming_the_program() {
        let mut rig = Rig::new();
        rig.spawner.refuse_with(|command| SpawnError::Start {
            program: command.program.clone(),
            source: io::ErrorKind::NotFound.into(),
        });
        let status = rig.tick().expect("a change");
        assert_eq!(status.state, EngineState::Failed);
        let reason = status.reason.unwrap();
        assert!(
            reason.starts_with("Could not start the engine with /uv: "),
            "{reason}"
        );
    }

    #[test]
    fn a_console_log_error_fails_naming_the_log() {
        let mut rig = Rig::new();
        rig.spawner.refuse_with(|_| SpawnError::ConsoleLog {
            path: data_dir().join("logs/engine-console.log"),
            source: io::ErrorKind::PermissionDenied.into(),
        });
        let reason = rig.tick().expect("a change").reason.unwrap();
        let expected = format!("Could not open the engine log {}: ", console_log());
        assert!(reason.starts_with(&expected), "{reason}");
    }

    #[test]
    fn attach_only_never_spawns_and_reattaches_when_discovery_returns() {
        let mut rig = Rig::attach_only();
        assert_eq!(rig.tick(), None);
        rig.wait(secs(5.0));
        assert_eq!(rig.status(), EngineStatus::starting());

        let first = ours(51000);
        rig.engine_up(&first);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&first)));

        // The engine restarts with a new port and token (a reload or a manual restart).
        rig.engine_gone(&first);
        rig.wait(secs(2.0));
        assert_eq!(rig.status(), EngineStatus::starting());
        let second = ours(52000);
        rig.engine_up(&second);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&second)));
        assert_eq!(rig.spawner.count(), 0);
    }

    #[test]
    fn attach_only_reports_failed_while_no_engine_appears() {
        let mut rig = Rig::attach_only();
        rig.tick();
        rig.wait(secs(120.0));
        let status = rig.status();
        assert_eq!(status.state, EngineState::Failed);
        let reason = status.reason.unwrap();
        assert!(reason.contains("MAGE_ENGINE_ATTACH_ONLY"), "{reason}");
        // `mise run dev` runs the engine in a terminal; a failed start shows there.
        assert!(
            reason.ends_with("Start it with `mage daemon`, or check the engine's terminal."),
            "{reason}"
        );

        let engine = ours(51000);
        rig.engine_up(&engine);
        assert_eq!(rig.tick(), Some(EngineStatus::running(&engine)));
        assert_eq!(rig.spawner.count(), 0);
    }

    #[test]
    fn an_attached_engine_survives_two_missed_checks() {
        let mut rig = Rig::new();
        let engine = ours(51000);
        rig.engine_up(&engine);
        rig.tick();
        rig.health.stop_serving(&engine);
        rig.tick();
        rig.tick();
        rig.health.serve(&engine);
        rig.tick();
        rig.health.stop_serving(&engine);
        rig.tick();
        rig.tick();
        assert_eq!(rig.status(), EngineStatus::running(&engine));
        assert_eq!(rig.spawner.count(), 0);
    }

    #[test]
    fn an_attached_engine_that_disappears_is_replaced_by_a_spawned_one() {
        let mut rig = Rig::new();
        let engine = ours(51000);
        rig.engine_up(&engine);
        rig.tick();
        rig.engine_gone(&engine);
        rig.tick();
        rig.tick();
        assert_eq!(rig.spawner.count(), 0);
        assert_eq!(rig.tick(), Some(EngineStatus::starting()));
        assert_eq!(rig.spawner.count(), 1);
    }

    #[test]
    fn shutdown_stops_a_spawned_engine_but_never_an_attached_one() {
        let mut spawned = Rig::new();
        spawned.tick();
        spawned.engine_up(&ours(51000));
        spawned.tick();
        spawned.supervisor.shutdown();
        assert_eq!(spawned.spawner.last().stops().len(), 1);

        // Attached after its own spawn exited 3: the engine that runs is someone else's.
        let mut attached = Rig::new();
        attached.tick();
        attached.engine_up(&ours(52000));
        attached.spawner.last().exit(3);
        attached.tick();
        attached.supervisor.shutdown();
        assert!(attached.spawner.last().stops().is_empty());
    }

    #[test]
    fn shutdown_gives_the_engine_five_seconds_to_stop() {
        // The engine's own stop: uvicorn's 1 s graceful shutdown, DBOS's 2 s wait for running
        // jobs, and overhead (`test_stopping_with_an_open_event_stream_takes_under_4_5_s`).
        let mut rig = Rig::new();
        rig.tick();
        rig.engine_up(&ours(53000));
        rig.tick();
        rig.supervisor.shutdown();
        assert_eq!(rig.spawner.last().stops(), vec![Duration::from_secs(5)]);
    }

    #[test]
    fn nothing_happens_after_shutdown() {
        let mut rig = Rig::new();
        rig.tick();
        rig.supervisor.shutdown();
        rig.wait(secs(30.0));
        assert_eq!(rig.spawner.count(), 1);
        assert_eq!(rig.spawner.last().stops().len(), 1);
    }
}
