use super::*;
use crate::windows::control::CONTROL_CAPACITY;
use crate::windows::transactions::{Completion, Phase, PlaybackChange, Prepared, Target};

// No engine thread, desktop registration, endpoint, audio or configuration access.
pub(super) fn state() -> State {
    let (controller, wakes) = Controller::new(false).unwrap();
    controller.set_desktop_active(true);
    let mut state = State::new(
        Paths::isolated(Default::default()),
        Options::default(),
        controller.shared,
        wakes,
    );
    state.apply_desktop();
    state.notice_checked = true;
    state.notice_acknowledged = true;
    state.input_ready = true;
    state.pack = Some(SoundPack {
        samples: Default::default(),
        channels: 1,
        sample_rate: 44100,
    });
    state
}

fn deadline() -> Instant {
    Instant::now() + Duration::from_secs(60)
}

#[test]
fn reserved_stop_preempts_full_command_and_wake_queues() {
    let mut state = state();
    let controller = Controller {
        shared: state.shared.clone(),
    };
    let (tx, rx) = bounded(CONTROL_CAPACITY);
    *state.shared.commands.lock().unwrap() = Some(tx);
    state.commands = rx;
    for _ in 0..CONTROL_CAPACITY {
        controller.command(Command::Status {}, deadline()).unwrap();
    }
    assert!(controller.command(Command::Stop {}, deadline()).is_err());
    assert!(state.wakes.is_full());
    controller.request_stop();
    assert!(state.shared.stop.load(Ordering::Acquire));
    state.dispatch().unwrap();
    assert_eq!(state.commands.len(), CONTROL_CAPACITY);
    assert_eq!(
        controller.take_view().unwrap().snapshot.state,
        EngineState::Stopping
    );
}

#[test]
fn desktop_transitions_do_not_clear_manual_pause() {
    let mut state = state();
    let controller = Controller {
        shared: state.shared.clone(),
    };
    let epoch = state.desktop_epoch;
    controller.set_desktop_active(false);
    state.apply_desktop();
    assert_eq!(state.engine_state(), EngineState::Paused);
    assert!(!state.audio_status().manual_paused);
    let (pending, reply) =
        PendingCommand::local(Command::Pause { paused: true }, deadline()).unwrap();
    state.command(pending);
    assert!(matches!(reply.try_recv(), Ok(Outcome::Success { .. })));
    controller.set_desktop_active(true);
    state.apply_desktop();
    assert_eq!(state.desktop_epoch, epoch + 2);
    assert_eq!(state.engine_state(), EngineState::Paused);
    assert!(state.audio_status().manual_paused);
}

#[test]
fn generation_and_age_fences_reject_obsolete_presses() {
    let mut state = state();
    let now = Instant::now();
    let press = Press {
        key: crate::KeyEvent {
            key_name: "A",
            timestamp: now,
        },
        epoch: 5,
        observed_at: now,
    };
    assert!(!state.accept_press(&press, 6, now));
    assert!(state.accept_press(&press, 5, now + input::MAX_KEY_AGE));
    assert!(!state.accept_press(
        &press,
        5,
        now + input::MAX_KEY_AGE + Duration::from_millis(1)
    ));
    assert_eq!(
        (state.diagnostics.obsolete_epoch, state.diagnostics.stale),
        (1, 1)
    );
}

fn pending_volume(state: &mut State, deadline: Instant) -> Receiver<Outcome> {
    let (pending, reply) =
        PendingCommand::local(Command::Volume { level: 0.25 }, deadline).unwrap();
    state.active = Some(Active {
        ticket: Ticket::new(),
        deadline,
        pending: Some(pending),
    });
    reply
}

#[test]
fn mute_invalidates_active_and_queued_voices_before_unmute() {
    let mut state = state();
    let (audio, output, mut mixer) = audio::test_mixer();
    state.audio = Some(audio);
    state.output = Some(output);
    let samples = Arc::new(vec![8192; 4096]);
    let play = |state: &State| {
        state
            .output
            .as_ref()
            .unwrap()
            .play(&samples, 1, 44100, state.config.volume)
    };
    let volume = |state: &mut State, level| {
        let (pending, reply) =
            PendingCommand::local(Command::Volume { level }, deadline()).unwrap();
        state.active = Some(Active {
            ticket: Ticket::new(),
            deadline: pending.deadline,
            pending: Some(pending),
        });
        state.complete(Completion::Ready(Prepared::Playback(
            PlaybackChange::Volume(Config {
                volume: level,
                ..Config::default()
            }),
        )));
        assert!(matches!(reply.try_recv(), Ok(Outcome::Success { .. })));
    };

    state.config.volume = 0.5;
    state.sync_capture();
    assert!(play(&state));
    let first = mixer.next().unwrap();
    assert!(first > 0.0);
    assert!(play(&state));
    volume(&mut state, 0.0);
    assert_eq!(state.engine_state(), EngineState::Ready);
    assert!(!play(&state));
    volume(&mut state, 0.5);
    // No mixer tick between mute and unmute. The queued voice must never
    // start and the active one must stop at its next generation check.
    assert!(mixer.by_ref().take(128).all(|sample| sample <= first));
    assert_eq!(mixer.next(), None);
    assert!(play(&state));
    assert_eq!(mixer.next(), Some(first));

    state.quiet.set_manual_paused(true);
    state.sync_capture();
    volume(&mut state, 0.0);
    volume(&mut state, 0.5);
    assert_eq!(state.engine_state(), EngineState::Paused);
    assert!(!play(&state));
}

fn saved_volume() -> Completion {
    Completion::Ready(Prepared::Playback(PlaybackChange::Volume(Config {
        volume: 0.25,
        ..Config::default()
    })))
}

#[test]
fn expired_request_reports_unknown_once_and_fences_late_save() {
    let mut state = state();
    let old = state.config.volume;
    let reply = pending_volume(&mut state, Instant::now());
    state.poll_components();
    assert!(
        matches!(reply.try_recv(),Ok(Outcome::Failure { code: ErrorCode::Timeout,message }) if message.contains("unknown"))
    );
    assert!(state.active.as_ref().unwrap().ticket.is_cancelled());
    state.complete(saved_volume());
    assert_eq!(state.config.volume, old);
    assert!(state.active.is_none());
    assert!(matches!(reply.try_recv(), Err(TryRecvError::Disconnected)));
}

#[test]
fn stop_cancels_pending_activation() {
    let mut state = state();
    let old = state.config.volume;
    let reply = pending_volume(&mut state, deadline());
    state.begin_stop();
    assert!(state.active.as_ref().unwrap().ticket.is_cancelled());
    state.complete(saved_volume());
    assert!(matches!(
        reply.try_recv(),
        Ok(Outcome::Failure {
            code: ErrorCode::Timeout,
            ..
        })
    ));
    assert_eq!(state.config.volume, old);
    assert_eq!(state.engine_state(), EngineState::Stopping);
}

#[test]
fn preparation_and_save_errors_preserve_active_pack() {
    for (phase, expected) in [
        (Phase::Preparing, ErrorCode::InvalidPack),
        (Phase::Persisting, ErrorCode::PersistenceFailure),
    ] {
        let mut state = state();
        let old = state.config.sound_pack.clone();
        let (pending, reply) = PendingCommand::local(
            Command::Switch {
                pack: "other".into(),
            },
            deadline(),
        )
        .unwrap();
        state.active = Some(Active {
            ticket: Ticket::new(),
            deadline: pending.deadline,
            pending: Some(pending),
        });
        state.complete(Completion::Failed {
            target: Target::Settings,
            phase,
            error: anyhow::anyhow!("fixture failure"),
        });
        assert!(matches!(reply.try_recv(),Ok(Outcome::Failure{code,..}) if code == expected));
        assert_eq!(state.config.sound_pack, old);
        assert!(state.pack.is_some());
        assert!(state.startup_error.is_none());
    }
}

#[test]
fn saved_change_without_audio_owner_reports_activation_failure() {
    let mut state = state();
    let reply = pending_volume(&mut state, deadline());
    state.complete(saved_volume());
    assert!(
        matches!(reply.try_recv(),Ok(Outcome::Failure{code:ErrorCode::Unavailable,message}) if message.contains("saved"))
    );
    assert_eq!(state.config.volume, 0.25);
    assert_eq!(state.engine_state(), EngineState::Failed);
}

#[test]
fn shutdown_waits_for_outstanding_receipt() {
    let mut state = state();
    state.begin_stop();
    let (delivery, receipt) = bounded(1);
    state.receipts.push(receipt);
    assert!(!state.stop_tick().unwrap());
    delivery.try_send(()).unwrap();
    assert!(state.stop_tick().unwrap());
}

fn complete_with_active(state: &mut State, completion: Completion) {
    state.active = Some(Active {
        ticket: Ticket::new(),
        deadline: deadline(),
        pending: None,
    });
    state.complete(completion);
}

fn wait_completion(worker: &mut Worker) -> Completion {
    let limit = Instant::now() + Duration::from_secs(5);
    loop {
        if let Some(completion) = worker.finish() {
            return completion;
        }
        assert!(Instant::now() < limit, "worker completion timed out");
        std::thread::sleep(Duration::from_millis(10));
    }
}

fn unacknowledged_state(paused: bool, status: crate::windows::notice::Status) -> State {
    let (controller, wakes) = Controller::new(paused).unwrap();
    controller.set_desktop_active(true);
    let mut state = State::new(
        Paths::isolated(Default::default()),
        Options {
            paused,
            ..Options::default()
        },
        controller.shared,
        wakes,
    );
    state.apply_desktop();
    complete_with_active(
        &mut state,
        Completion::Ready(Prepared::NoticeRequired {
            config: None,
            config_error: None,
            status,
        }),
    );
    state
}

#[test]
fn unacknowledged_state_keeps_input_absent_and_watchdog_silent() {
    let (controller, wakes) = Controller::new(false).unwrap();
    controller.set_desktop_active(true);
    let mut state = State::new(
        Paths::isolated(Default::default()),
        Options::default(),
        controller.shared,
        wakes,
    );
    state.apply_desktop();
    assert_eq!(state.engine_state(), EngineState::Starting);
    assert!(state.input.is_none());
    complete_with_active(
        &mut state,
        Completion::Ready(Prepared::NoticeRequired {
            config: Some(Config {
                sound_pack: "cherrymx-blue-pbt".into(),
                volume: 0.42,
                ..Config::default()
            }),
            config_error: None,
            status: crate::windows::notice::Status::Missing,
        }),
    );
    assert!(state.notice_checked);
    assert!(!state.notice_acknowledged);
    assert!(state.notice_required);
    assert!(!state.config_loaded);
    assert_eq!(state.config.sound_pack, "cherrymx-blue-pbt");
    assert_eq!(state.engine_state(), EngineState::Paused);
    assert_eq!(
        state.audio_status().availability,
        crate::audio::Availability::Inactive
    );
    assert!(!state.audio_status().can_select);
    assert!(!state.audio_status().can_enumerate);
    assert!(!state.audio_status().can_retry);
    // Simulate time past the 5 s input_ready watchdog while waiting for notice.
    state.started = Instant::now() - Duration::from_secs(10);
    state.poll_components();
    assert!(state.fault.is_none());
    assert!(state.input.is_none());
    let (diag_cmd, diag_reply) =
        PendingCommand::local(Command::Diagnostics {}, deadline()).unwrap();
    state.command(diag_cmd);
    assert!(matches!(
        diag_reply.try_recv(),
        Ok(Outcome::Diagnostics { counters, .. }) if counters.input.is_none()
    ));
}

#[test]
fn unacknowledged_ipc_retry_and_quiet_paths_fail_closed() {
    let mut state = unacknowledged_state(true, crate::windows::notice::Status::Missing);
    for command in [
        Command::Pause { paused: false },
        Command::Quiet {
            command: crate::quiet::control::Command::TogglePause {},
        },
        Command::RetryAudio {},
        Command::Switch {
            pack: "eg-oreo".into(),
        },
        Command::Volume { level: 0.5 },
        Command::Audio {
            command: crate::audio::AudioCommand::Outputs,
        },
        Command::Audio {
            command: crate::audio::AudioCommand::FollowDefault,
        },
    ] {
        let (pending, reply) = PendingCommand::local(command.clone(), deadline()).unwrap();
        state.command(pending);
        assert!(
            matches!(
                reply.try_recv(),
                Ok(Outcome::Failure {
                    code: ErrorCode::Unavailable,
                    ..
                })
            ),
            "command {command:?} should fail closed while unacknowledged"
        );
    }
    assert!(state.quiet.reasons().manual_paused);
    assert!(state.input.is_none());
    assert!(state.retry().is_err());

    // Read-only Status, Audio Status, Quiet Status, Snooze, and CancelSnooze must reply with success.
    let (status_cmd, status_reply) = PendingCommand::local(Command::Status {}, deadline()).unwrap();
    state.command(status_cmd);
    assert!(matches!(
        status_reply.try_recv(),
        Ok(Outcome::Success { .. })
    ));
    let (audio_status_cmd, audio_status_reply) = PendingCommand::local(
        Command::Audio {
            command: crate::audio::AudioCommand::Status,
        },
        deadline(),
    )
    .unwrap();
    state.command(audio_status_cmd);
    assert!(matches!(
        audio_status_reply.try_recv(),
        Ok(Outcome::Audio { audio })
            if audio.availability == crate::audio::Availability::Inactive
    ));
    for command in [
        Command::Quiet {
            command: crate::quiet::control::Command::Status {},
        },
        Command::Quiet {
            command: crate::quiet::control::Command::Snooze { minutes: 5 },
        },
        Command::Quiet {
            command: crate::quiet::control::Command::CancelSnooze {},
        },
    ] {
        let (pending, reply) = PendingCommand::local(command, deadline()).unwrap();
        state.command(pending);
        assert!(matches!(reply.try_recv(), Ok(Outcome::Quiet { .. })));
    }
    // Pausing when unpaused is still allowed.
    let mut unpaused = unacknowledged_state(false, crate::windows::notice::Status::Missing);
    let (toggle, reply) = PendingCommand::local(
        Command::Quiet {
            command: crate::quiet::control::Command::TogglePause {},
        },
        deadline(),
    )
    .unwrap();
    unpaused.command(toggle);
    assert!(matches!(reply.try_recv(), Ok(Outcome::Quiet { .. })));
    assert!(unpaused.quiet.reasons().manual_paused);
    // Clean Stop works while unacknowledged.
    let (stop, stop_reply) = PendingCommand::local(Command::Stop {}, deadline()).unwrap();
    state.command(stop);
    assert!(matches!(stop_reply.try_recv(), Ok(Outcome::Success { .. })));
    assert_eq!(state.engine_state(), EngineState::Stopping);
}

#[test]
fn failed_or_cancelled_notice_save_stays_unacknowledged_and_surfaces_error() {
    let mut state = unacknowledged_state(false, crate::windows::notice::Status::Missing);
    state.active = Some(Active {
        ticket: Ticket::new(),
        deadline: deadline(),
        pending: None,
    });
    state.notice_saving = true;
    state.complete(Completion::Failed {
        target: Target::Notice,
        phase: Phase::Persisting,
        error: anyhow::anyhow!("disk full"),
    });
    assert!(!state.notice_acknowledged);
    assert!(state.notice_required);
    assert!(!state.notice_saving);
    assert!(state.input.is_none());
    assert!(state.notice_error.as_deref().unwrap().contains("disk full"));

    state.active = Some(Active {
        ticket: Ticket::new(),
        deadline: deadline(),
        pending: None,
    });
    state.notice_saving = true;
    state.complete(Completion::Cancelled(Target::Notice));
    assert!(!state.notice_acknowledged);
    assert!(state.notice_required);
    assert!(!state.notice_saving);
    assert!(state.input.is_none());
}

#[test]
fn invalid_marker_sets_notice_error_and_corrupt_config_fails_closed() {
    let mut state = unacknowledged_state(
        false,
        crate::windows::notice::Status::Invalid("corrupt marker".into()),
    );
    assert_eq!(state.notice_error.as_deref(), Some("corrupt marker"));
    assert!(state.input.is_none());
    complete_with_active(
        &mut state,
        Completion::Ready(Prepared::NoticeRequired {
            config: None,
            config_error: Some("bad config.toml".into()),
            status: crate::windows::notice::Status::Missing,
        }),
    );
    assert_eq!(state.startup_error.as_deref(), Some("bad config.toml"));
    assert_eq!(state.engine_state(), EngineState::Failed);
    assert!(state.input.is_none());
}

#[test]
fn bootstrap_unacknowledged_does_not_create_files_and_ack_preserves_config() {
    let root = crate::windows::TestRoot::new();
    let fresh = root.0.join("fresh");
    let paths = Paths::isolated(fresh.clone());
    let mut worker = Worker::spawn(paths.clone()).unwrap();
    worker.submit(Change::Bootstrap, deadline()).unwrap();
    let completion = wait_completion(&mut worker);
    assert!(matches!(
        completion,
        Completion::Ready(Prepared::NoticeRequired {
            config: Some(_),
            config_error: None,
            status: crate::windows::notice::Status::Missing,
        })
    ));
    assert!(!fresh.exists());

    // Simulate an existing v0.9.0 profile without input-notice.json.
    std::fs::create_dir_all(&fresh).unwrap();
    let config_bytes = b"sound_pack = 'eg-oreo'\nvolume = 0.65\n";
    std::fs::write(paths.config_path(), config_bytes).unwrap();
    worker.submit(Change::Bootstrap, deadline()).unwrap();
    let completion = wait_completion(&mut worker);
    assert!(matches!(
        completion,
        Completion::Ready(Prepared::NoticeRequired {
            config: Some(cfg),
            config_error: None,
            status: crate::windows::notice::Status::Missing,
        }) if (cfg.volume - 0.65).abs() < f32::EPSILON
    ));
    assert_eq!(std::fs::read(paths.config_path()).unwrap(), config_bytes);
    assert!(!crate::windows::notice::marker_path(&paths).exists());

    worker
        .submit(Change::AcknowledgeNotice, deadline())
        .unwrap();
    let ack = wait_completion(&mut worker);
    assert!(matches!(
        ack,
        Completion::Ready(Prepared::NoticeAcknowledged)
    ));
    assert_eq!(
        crate::windows::notice::load(&paths),
        crate::windows::notice::Status::Acknowledged
    );
    assert_eq!(std::fs::read(paths.config_path()).unwrap(), config_bytes);
    worker.shutdown(deadline()).unwrap();
}

#[test]
fn prepare_update_works_while_unacknowledged() {
    let mut state = unacknowledged_state(true, crate::windows::notice::Status::Missing);
    let (pending, reply) = PendingCommand::local(Command::PrepareUpdate {}, deadline()).unwrap();
    state.command(pending);
    assert!(matches!(
        reply.try_recv(),
        Ok(Outcome::UpdatePrepared {
            state: crate::windows::protocol::UpdateState {
                restart: true,
                paused: true,
            }
        })
    ));
    assert_eq!(state.engine_state(), EngineState::Stopping);
    assert!(state.input.is_none());
}

fn install_test_pack(paths: &Paths, name: &str) {
    let source = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("sounds")
        .join("cherrymx-blue-pbt");
    let dest = paths.user_sounds_dir().join(name);
    std::fs::create_dir_all(&dest).unwrap();
    for file in ["config.json", "sound.ogg"] {
        std::fs::copy(source.join(file), dest.join(file)).unwrap();
    }
}

#[test]
fn valid_marker_with_bootstrap_or_output_failure_preserves_recovery() {
    // 1. Valid marker + corrupt pack -> BootstrapFailed -> repair pack -> RetryAudio re-bootstraps.
    let root = crate::windows::TestRoot::new();
    let paths = Paths::isolated(root.0.join("bootstrap-recovery"));
    std::fs::create_dir_all(paths.data_dir()).unwrap();
    crate::windows::notice::acknowledge(&paths).unwrap();
    let corrupt_dir = paths.user_sounds_dir().join("cherrymx-blue-pbt");
    std::fs::create_dir_all(&corrupt_dir).unwrap();
    std::fs::write(corrupt_dir.join("config.json"), b"{").unwrap();
    std::fs::write(
        paths.config_path(),
        b"sound_pack = 'cherrymx-blue-pbt'\nvolume = 0.5\n",
    )
    .unwrap();

    let (controller, wakes) = Controller::new(false).unwrap();
    controller.set_desktop_active(true);
    let mut state = State::new(paths.clone(), Options::default(), controller.shared, wakes);
    state.apply_desktop();
    let (audio, _output, _mixer) = audio::test_mixer();
    state.audio = Some(audio);
    let mut worker = Worker::spawn(paths.clone()).unwrap();
    worker.submit(Change::Bootstrap, deadline()).unwrap();
    let bootstrap_fail = wait_completion(&mut worker);
    assert!(matches!(
        bootstrap_fail,
        Completion::Ready(Prepared::BootstrapFailed { .. })
    ));
    state.packs = Some(worker);
    complete_with_active(&mut state, bootstrap_fail);
    assert!(state.notice_checked);
    assert!(state.notice_acknowledged);
    assert!(!state.notice_required);
    assert!(state.startup_error.is_some());
    assert_eq!(state.engine_state(), EngineState::Failed);
    assert!(state.input.is_none());

    // Repair the pack and recover via RetryAudio with no input owner yet.
    install_test_pack(&paths, "cherrymx-blue-pbt");
    let (retry_pending, retry_reply) =
        PendingCommand::local(Command::RetryAudio {}, deadline()).unwrap();
    state.command(retry_pending);
    assert!(matches!(
        retry_reply.try_recv(),
        Ok(Outcome::Success { .. })
    ));
    assert!(state.recovering);
    assert!(state.startup_error.is_none());
    assert!(state.active.is_some());
    let recovered = wait_completion(state.packs.as_mut().unwrap());
    match recovered {
        Completion::Ready(Prepared::Playback(PlaybackChange::Pack { config, .. })) => {
            assert_eq!(config.sound_pack, "cherrymx-blue-pbt");
        }
        Completion::Ready(Prepared::BootstrapFailed { error }) => {
            panic!("RetryAudio re-bootstrap failed: {error}");
        }
        Completion::Failed { error, .. } => {
            panic!("RetryAudio worker failed: {error:#}");
        }
        Completion::Cancelled(_) => panic!("RetryAudio re-bootstrap was cancelled"),
        Completion::Ready(_) => panic!("unexpected Prepared variant from RetryAudio"),
    }
    state.packs.take().unwrap().shutdown(deadline()).unwrap();

    // 2. Valid marker + invalid persisted audio_output -> FollowDefault saves default,
    //    calls retry() with no input owner, replies Ok(Outcome::Audio), and re-bootstraps.
    let output_paths = Paths::isolated(root.0.join("output-recovery"));
    std::fs::create_dir_all(output_paths.data_dir()).unwrap();
    crate::windows::notice::acknowledge(&output_paths).unwrap();
    install_test_pack(&output_paths, "cherrymx-blue-pbt");
    std::fs::write(
        output_paths.config_path(),
        b"sound_pack = 'cherrymx-blue-pbt'\nvolume = 0.5\n",
    )
    .unwrap();

    let (controller, wakes) = Controller::new(false).unwrap();
    controller.set_desktop_active(true);
    let mut bad_output = State::new(
        output_paths.clone(),
        Options::default(),
        controller.shared,
        wakes,
    );
    bad_output.apply_desktop();
    let (audio, _output, _mixer) = audio::test_mixer();
    bad_output.audio = Some(audio);
    bad_output.packs = Some(Worker::spawn(output_paths).unwrap());
    let (pending, reply) = PendingCommand::local(Command::Status {}, deadline()).unwrap();
    bad_output.active = Some(Active {
        ticket: Ticket::new(),
        deadline: deadline(),
        pending: Some(pending),
    });
    bad_output.complete(Completion::Ready(Prepared::Playback(
        PlaybackChange::Pack {
            config: Config {
                audio_output: crate::audio::OutputPreference::Device {
                    backend: crate::audio::Backend::PulseAudio,
                    id: "wrong-backend".into(),
                },
                ..Config::default()
            },
            pack: SoundPack {
                samples: Default::default(),
                channels: 1,
                sample_rate: 44100,
            },
        },
    )));
    assert!(bad_output.notice_checked);
    assert!(bad_output.notice_acknowledged);
    assert!(!bad_output.notice_required);
    assert!(bad_output.input.is_none());
    assert!(bad_output.pack.is_none());
    assert!(matches!(
        reply.try_recv(),
        Ok(Outcome::Failure {
            code: ErrorCode::Unavailable,
            ..
        })
    ));

    let (follow_pending, follow_reply) = PendingCommand::local(
        Command::Audio {
            command: crate::audio::AudioCommand::FollowDefault,
        },
        deadline(),
    )
    .unwrap();
    bad_output.command(follow_pending);
    let output_saved = wait_completion(bad_output.packs.as_mut().unwrap());
    assert!(matches!(
        output_saved,
        Completion::Ready(Prepared::Playback(PlaybackChange::Output(_)))
    ));
    bad_output.complete(output_saved);
    assert!(matches!(follow_reply.try_recv(), Ok(Outcome::Audio { .. })));
    assert_eq!(
        bad_output.config.audio_output,
        crate::audio::OutputPreference::default()
    );
    assert!(bad_output.active.is_some());
    let rebootstrapped = wait_completion(bad_output.packs.as_mut().unwrap());
    assert!(matches!(
        rebootstrapped,
        Completion::Ready(Prepared::Playback(PlaybackChange::Pack { config, .. }))
            if config.sound_pack == "cherrymx-blue-pbt"
    ));
    bad_output
        .packs
        .take()
        .unwrap()
        .shutdown(deadline())
        .unwrap();

    // 3. Safety guards stay intact: unacknowledged, permanent fault, and stopping fail closed.
    let mut unacked = unacknowledged_state(false, crate::windows::notice::Status::Missing);
    assert!(unacked
        .retry()
        .unwrap_err()
        .to_string()
        .contains("acknowledge"));

    let mut faulted = self::state();
    faulted.input_ready = false;
    faulted.fault = Some("raw input failed".into());
    assert!(faulted
        .retry()
        .unwrap_err()
        .to_string()
        .contains("keyboard input is unavailable"));

    let mut stopping = self::state();
    stopping.input_ready = false;
    stopping.begin_stop();
    assert!(stopping
        .retry()
        .unwrap_err()
        .to_string()
        .contains("keyboard input is unavailable"));
}

#[test]
fn cancelled_or_timed_out_notice_save_reconciles_durable_marker_honestly() {
    // 1. Timeout without durable marker surfaces an error and stays unacknowledged.
    let mut state = unacknowledged_state(false, crate::windows::notice::Status::Missing);
    state.notice_saving = true;
    complete_with_active(
        &mut state,
        Completion::Ready(Prepared::NoticeSaveCancelled { durable: false }),
    );
    assert!(!state.notice_saving);
    assert!(!state.notice_acknowledged);
    assert!(state.notice_required);
    assert!(state.notice_error.as_deref().unwrap().contains("timed out"));

    // 2. Shutdown racing with a durable write reports failure instead of clean unacked exit.
    let mut stopping = unacknowledged_state(false, crate::windows::notice::Status::Missing);
    stopping.notice_saving = true;
    stopping.begin_stop();
    complete_with_active(
        &mut stopping,
        Completion::Ready(Prepared::NoticeSaveCancelled { durable: true }),
    );
    assert!(stopping.notice_acknowledged);
    assert!(stopping.input.is_none());
    assert!(stopping
        .failure
        .as_deref()
        .unwrap()
        .contains("completed on disk"));

    // 3. Clean cancel before commit leaves no failure and no Input.
    let mut clean_stop = unacknowledged_state(false, crate::windows::notice::Status::Missing);
    clean_stop.notice_saving = true;
    clean_stop.begin_stop();
    complete_with_active(
        &mut clean_stop,
        Completion::Ready(Prepared::NoticeSaveCancelled { durable: false }),
    );
    assert!(!clean_stop.notice_acknowledged);
    assert!(clean_stop.input.is_none());
    assert!(clean_stop.failure.is_none());

    // 4. Worker Cancelled(Target::Notice) during shutdown stays unacknowledged with no failure.
    let mut cancelled_stop = unacknowledged_state(false, crate::windows::notice::Status::Missing);
    cancelled_stop.notice_saving = true;
    cancelled_stop.begin_stop();
    complete_with_active(&mut cancelled_stop, Completion::Cancelled(Target::Notice));
    assert!(!cancelled_stop.notice_saving);
    assert!(!cancelled_stop.notice_acknowledged);
    assert!(cancelled_stop.notice_required);
    assert!(cancelled_stop.input.is_none());
    assert!(cancelled_stop.failure.is_none());

    // 5. Late durable NoticeAcknowledged arriving during shutdown reports failure and skips Input.
    let mut late_durable_stop =
        unacknowledged_state(false, crate::windows::notice::Status::Missing);
    late_durable_stop.notice_saving = true;
    late_durable_stop.begin_stop();
    complete_with_active(
        &mut late_durable_stop,
        Completion::Ready(Prepared::NoticeAcknowledged),
    );
    assert!(!late_durable_stop.notice_saving);
    assert!(late_durable_stop.notice_acknowledged);
    assert!(!late_durable_stop.notice_required);
    assert!(late_durable_stop.input.is_none());
    assert!(late_durable_stop
        .failure
        .as_deref()
        .unwrap()
        .contains("completed on disk"));
}

#[test]
fn background_and_locked_unacknowledged_launches_preserve_manual_pause() {
    for (background, desktop_active) in [(true, true), (false, false)] {
        let (controller, wakes) = Controller::new(false).unwrap();
        controller.set_desktop_active(desktop_active);
        let mut state = State::new(
            Paths::isolated(Default::default()),
            Options {
                background,
                ..Options::default()
            },
            controller.shared,
            wakes,
        );
        state.apply_desktop();
        complete_with_active(
            &mut state,
            Completion::Ready(Prepared::NoticeRequired {
                config: None,
                config_error: None,
                status: crate::windows::notice::Status::Missing,
            }),
        );
        assert!(
            state.quiet.reasons().manual_paused,
            "background={background} desktop_active={desktop_active} must set manual Pause"
        );
        assert!(state.input.is_none());
    }
}
