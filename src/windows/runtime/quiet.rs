//! Quiet arbitration stays on the existing coordinator; no second timer owner.
use super::State;
use crate::quiet::{clock, control};
use anyhow::Result;
use std::time::Duration;

impl State {
    pub(super) fn fence_quiet(&mut self) -> Result<()> {
        // Clear voices even if input invalidation fails.
        if let Some(output) = &self.output {
            output.discard_voices();
        }
        if let Some(input) = &self.input {
            input.discard_pending()?;
        }
        self.dirty = true;
        self.sync_capture();
        Ok(())
    }

    pub(super) fn refresh_quiet(&mut self) -> Result<()> {
        if self.quiet.reasons().snoozed {
            self.expire_quiet_at(clock::now()?)?;
        }
        Ok(())
    }

    fn expire_quiet_at(&mut self, now: Duration) -> Result<()> {
        if self.quiet.expire_snooze(now) {
            self.fence_quiet()?;
        }
        Ok(())
    }

    pub(super) fn apply_quiet(&mut self, command: &control::Command) -> Result<control::Status> {
        self.apply_quiet_at(command, clock::now()?)
    }

    fn apply_quiet_at(
        &mut self,
        command: &control::Command,
        now: Duration,
    ) -> Result<control::Status> {
        command.validate()?;
        self.expire_quiet_at(now)?;
        self.quiet.apply(command, now)?;
        if !matches!(command, control::Command::Status {}) {
            if let Err(error) = self.fence_quiet() {
                self.fault = Some(format!("{error:#}"));
                return Err(error);
            }
        }
        Ok(self.quiet.status(now))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::windows::control::PendingCommand;
    use crate::windows::protocol::{Command, EngineState, Outcome};
    use crate::windows::runtime::{Options, Shared};
    use ::windows::Win32::System::Threading::CreateEventW;
    use crossbeam_channel::bounded;
    use std::os::windows::io::{FromRawHandle, OwnedHandle};
    use std::sync::{
        atomic::{AtomicBool, AtomicU64},
        Arc, Mutex,
    };
    use std::time::Instant;

    // No engine spawn, pipe binding, global input, audio stream or config write.
    fn state() -> State {
        let (wake, wakes) = bounded(1);
        let event = unsafe { CreateEventW(None, true, false, None).unwrap() };
        let shared = Arc::new(Shared {
            view: Mutex::new(super::super::View {
                snapshot: crate::windows::protocol::Snapshot {
                    state: EngineState::Starting,
                    sound_pack: "eg-oreo".into(),
                    volume: 0.8,
                },
                audio: crate::audio::AudioStatus {
                    schema_version: 1,
                    requested: None,
                    active: None,
                    availability: crate::audio::Availability::Initializing,
                    manual_paused: false,
                    can_select: true,
                    can_enumerate: true,
                    can_retry: true,
                },
                paused: false,
                busy: false,
                last_error: None,
                finished: false,
                already_running: false,
                diagnostics: None,
            }),
            commands: Mutex::new(None),
            changed: unsafe { OwnedHandle::from_raw_handle(event.0) },
            stop: AtomicBool::new(false),
            desktop_active: AtomicBool::new(true),
            desktop_epoch: AtomicU64::new(0),
            wake,
        });
        let mut state = State::new(
            crate::windows::Paths::discover().unwrap(),
            Options::default(),
            shared,
            wakes,
        );
        state.input_ready = true;
        state.pack = Some(crate::SoundPack {
            samples: Default::default(),
            channels: 1,
            sample_rate: 44100,
        });
        state
    }

    #[test]
    fn coordinator_pause_resume_and_expiry_preserve_independent_reasons() {
        let mut state = state();
        state
            .apply_quiet_at(&control::Command::Snooze { minutes: 1 }, Duration::ZERO)
            .unwrap();
        assert_eq!(state.engine_state(), EngineState::Paused);
        assert!(!state.audio_status().manual_paused);
        let (pending, reply) = PendingCommand::local(
            Command::Pause { paused: true },
            Instant::now() + Duration::from_secs(1),
        )
        .unwrap();
        state.command(pending);
        assert!(matches!(reply.recv().unwrap(), Outcome::Success { .. }));
        state.expire_quiet_at(Duration::from_secs(60)).unwrap();
        assert!(state.quiet.reasons().manual_paused);
        assert_eq!(state.engine_state(), EngineState::Paused);
        state.quiet.set_microphone_quiet(true);
        let (pending, reply) = PendingCommand::local(
            Command::Pause { paused: false },
            Instant::now() + Duration::from_secs(1),
        )
        .unwrap();
        state.command(pending);
        assert!(matches!(reply.recv().unwrap(), Outcome::Success { .. }));
        assert_eq!(state.engine_state(), EngineState::Paused);
        assert!(!state.audio_status().manual_paused);
        state.quiet.set_microphone_quiet(false);
        assert_eq!(state.engine_state(), EngineState::WaitingForAudio);
        state.begin_stop();
        state
            .apply_quiet_at(&control::Command::CancelSnooze {}, Duration::from_secs(61))
            .unwrap();
        assert_eq!(state.engine_state(), EngineState::Stopping);
    }

    #[test]
    fn installer_preparation_carries_only_manual_pause() {
        let mut state = state();
        state
            .apply_quiet_at(&control::Command::Snooze { minutes: 1 }, Duration::ZERO)
            .unwrap();
        let (pending, reply) = PendingCommand::local(
            Command::PrepareUpdate {},
            Instant::now() + Duration::from_secs(1),
        )
        .unwrap();
        state.command(pending);
        assert!(matches!(
            reply.recv().unwrap(),
            Outcome::UpdatePrepared {
                state: crate::windows::protocol::UpdateState {
                    restart: true,
                    paused: false
                }
            }
        ));
        assert_eq!(state.engine_state(), EngineState::Stopping);
    }
}
