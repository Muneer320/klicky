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

fn tray_state() -> (State, Controller) {
    let mut state = state();
    let controller = Controller {
        shared: state.shared.clone(),
    };
    let (tx, rx) = bounded(CONTROL_CAPACITY);
    *state.shared.commands.lock().unwrap() = Some(tx);
    state.commands = rx;
    (state, controller)
}

#[test]
fn stale_worker_cannot_enqueue_snooze_after_unlock() {
    use crate::quiet::control::Command as Quiet;
    let (state, controller) = tray_state();
    let old = controller.desktop_epoch();
    let (release, wait) = bounded(1);
    let worker = controller.clone();
    let delayed = std::thread::spawn(move || {
        wait.recv().unwrap();
        worker.tray_quiet(
            Command::Quiet {
                command: Quiet::Snooze { minutes: 60 },
            },
            deadline(),
            old,
        )
    });
    controller.set_desktop_active(false);
    assert!(controller
        .tray_quiet(
            Command::Pause { paused: true },
            deadline(),
            controller.desktop_epoch()
        )
        .is_err());
    controller.set_desktop_active(true);
    release.send(()).unwrap();
    assert!(delayed.join().unwrap().is_err());
    assert!(state.commands.is_empty());
}

#[test]
fn stale_cancel_at_dispatch_cannot_clear_new_snooze() {
    use crate::quiet::control::Command as Quiet;
    let (mut state, controller) = tray_state();
    let submit = |command| {
        controller
            .tray_quiet(
                Command::Quiet { command },
                deadline(),
                controller.desktop_epoch(),
            )
            .unwrap()
    };
    let old = submit(Quiet::CancelSnooze {});
    let stale = state.commands.try_recv().unwrap();
    controller.set_desktop_active(false);
    controller.set_desktop_active(true);
    let fresh = submit(Quiet::Snooze { minutes: 5 });
    state.command(state.commands.try_recv().unwrap());
    assert!(matches!(fresh.try_recv(), Ok(Outcome::Quiet { .. })));
    state.command(stale);
    assert!(matches!(
        old.try_recv(),
        Ok(Outcome::Failure {
            code: ErrorCode::Unavailable,
            ..
        })
    ));
    assert!(state.quiet.reasons().snoozed);
}

#[test]
fn tray_rejects_delayed_workers_and_queued_mutations_after_reactivation() {
    let (mut state, controller) = tray_state();
    let old = controller.desktop_epoch();
    let pause = Command::Pause { paused: true };
    let reply = controller
        .tray_quiet(pause.clone(), deadline(), old)
        .unwrap();
    let queued = state.commands.try_recv().unwrap();
    controller.set_desktop_active(false);
    controller.set_desktop_active(true);
    let fresh = controller.desktop_epoch();
    assert_ne!(old, fresh);
    assert!(controller.tray_quiet(pause, deadline(), old).is_err());
    assert!(state.commands.is_empty());
    let newer = controller
        .tray_quiet(Command::Pause { paused: false }, deadline(), fresh)
        .unwrap();
    state.command(state.commands.try_recv().unwrap());
    assert!(matches!(newer.try_recv(), Ok(Outcome::Quiet { .. })));
    state.command(queued);
    assert!(matches!(
        reply.try_recv(),
        Ok(Outcome::Failure {
            code: ErrorCode::Unavailable,
            ..
        })
    ));
    assert!(!state.quiet.reasons().manual_paused);
}

#[test]
fn tray_pause_returns_typed_reasons_without_a_followup_read() {
    use crate::quiet::control;
    let (mut state, controller) = tray_state();
    state
        .apply_quiet(&control::Command::Snooze { minutes: 5 })
        .unwrap();
    state.quiet.set_microphone_quiet(true);
    for paused in [true, true, false, false] {
        let reply = controller
            .tray_quiet(
                Command::Pause { paused },
                deadline(),
                controller.desktop_epoch(),
            )
            .unwrap();
        state.command(state.commands.try_recv().unwrap());
        let Outcome::Quiet { quiet } = reply.try_recv().unwrap() else {
            panic!("expected quiet status")
        };
        quiet.validate().unwrap();
        assert_eq!(quiet.reasons.manual_paused, paused);
        assert!(quiet.reasons.snoozed && quiet.reasons.microphone);
        assert!(state.commands.is_empty());
    }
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
