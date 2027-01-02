//! One bounded quiet request at a time. Only the coordinator owns expiry.
use super::*;
use crate::quiet::control::{Command as Quiet, Status};

pub(super) struct Request {
    reply: Receiver<Result<Status>>,
    deadline: Instant,
    opening: bool,
    reopen: bool,
}

fn execute(
    controller: Controller,
    command: Command,
    deadline: Instant,
    epoch: u64,
) -> Result<Status> {
    let outcome = controller
        .tray_quiet(command, deadline, epoch)?
        .recv_deadline(deadline)
        .map_err(|_| anyhow::anyhow!("Confirmation lost or timed out; outcome unknown"))?;
    if let Outcome::Failure { message, .. } = outcome {
        bail!("{message}")
    }
    let Outcome::Quiet { quiet } = outcome else {
        bail!("Unsupported quiet response")
    };
    quiet.validate()?;
    Ok(quiet)
}

fn status() -> Command {
    Command::Quiet {
        command: Quiet::Status {},
    }
}

pub(super) fn open(hwnd: HWND) -> Result<()> {
    {
        let mut state = state_ref(hwnd).borrow_mut();
        if state.menu_open || !state.session.active() {
            return Ok(());
        }
        if let Some(request) = &mut state.quiet {
            request.reopen = !request.opening;
            return Ok(());
        }
    }
    if let Err(e) = start(hwnd, status()) {
        state_ref(hwnd).borrow_mut().quiet_error = Some(e.to_string());
        show_menu(hwnd, None)?;
    }
    Ok(())
}

pub(super) fn start(hwnd: HWND, command: Command) -> Result<()> {
    let mut state = state_ref(hwnd).borrow_mut();
    anyhow::ensure!(state.quiet.is_none(), "Quiet command pending");
    let opening = matches!(
        command,
        Command::Quiet {
            command: Quiet::Status {}
        }
    );
    anyhow::ensure!(state.session.active(), "Desktop inactive");
    let controller = state.controller.clone();
    let epoch = controller.desktop_epoch();
    let (tx, reply) = bounded(1);
    let deadline = Instant::now() + Duration::from_secs(if opening { 1 } else { 3 });
    std::thread::Builder::new()
        .name("tray-quiet".into())
        .spawn(move || {
            let _ = tx.send(execute(controller, command, deadline, epoch));
        })?;
    state.quiet = Some(Request {
        reply,
        deadline,
        opening,
        reopen: false,
    });
    drop(state);
    supervise(hwnd);
    Ok(())
}

fn receive(request: &Request, now: Instant) -> Option<Result<Status>> {
    match request.reply.try_recv() {
        Ok(result) => Some(result),
        Err(crossbeam_channel::TryRecvError::Empty) if now < request.deadline => None,
        Err(crossbeam_channel::TryRecvError::Empty) => Some(Err(anyhow::anyhow!(
            "Confirmation timed out; outcome unknown"
        ))),
        Err(_) => Some(Err(anyhow::anyhow!("Worker disconnected; outcome unknown"))),
    }
}

// This historical notice is independent of the next fresh status read.
pub(super) fn interrupt(request: &mut Option<Request>) -> Option<String> {
    let pending = request.take()?;
    if pending.opening {
        return None;
    }
    // An interrupted receipt cannot establish whether the mutation took effect.
    // A subsequent status read describes current state, not that operation.
    Some("Session changed. Previous quiet command outcome unknown. Check klicky quiet status before retrying.".into())
}

fn confirmed_status(result: Result<Status>, warning: &mut Option<String>) -> Option<Status> {
    match result {
        Ok(quiet) => {
            *warning = None;
            Some(quiet)
        }
        Err(e) => {
            *warning = Some(format!(
                "Quiet: {e}. Check klicky quiet status before retrying."
            ));
            None
        }
    }
}

pub(super) fn poll(hwnd: HWND) -> Result<()> {
    let mut state = state_ref(hwnd).borrow_mut();
    if !state.session.active() {
        interrupt_quiet(&mut state);
        return Ok(());
    }
    let Some(request) = &state.quiet else {
        return Ok(());
    };
    let Some(result) = receive(request, Instant::now()) else {
        return Ok(());
    };
    let Request {
        opening, reopen, ..
    } = state.quiet.take().unwrap();
    if state.view.finished {
        return Ok(());
    }
    let confirmed = confirmed_status(result, &mut state.quiet_error);
    let feedback = if !opening {
        confirmed
            .as_ref()
            .map(summary)
            .or_else(|| state.quiet_error.clone())
    } else {
        None
    };
    drop(state);
    if let Some(text) = feedback {
        let mut data = icon_data(hwnd);
        data.uFlags = NIF_INFO;
        data.dwInfoFlags = NIIF_INFO | NIIF_NOSOUND;
        copy_utf16("Klicky quiet controls", &mut data.szInfoTitle);
        copy_utf16(&text, &mut data.szInfo);
        unsafe {
            let _ = Shell_NotifyIconW(NIM_MODIFY, &data);
        }
    }
    if opening {
        show_menu(hwnd, confirmed)?
    } else if reopen {
        open(hwnd)?
    }
    Ok(())
}

pub(super) fn summary(status: &Status) -> String {
    let mut reasons = Vec::new();
    if status.reasons.manual_paused {
        reasons.push("manual Pause".to_owned());
    }
    if let Some(ms) = status.snooze_remaining_ms {
        reasons.push(if ms <= 60000 {
            format!("Snooze ({} sec left)", ms.div_ceil(1000))
        } else {
            format!("Snooze ({} min left)", ms.div_ceil(60000))
        });
    }
    if status.reasons.microphone {
        reasons.push("microphone".to_owned());
    }
    if reasons.is_empty() {
        "No quiet reasons".into()
    } else {
        format!("Quiet: {}", reasons.join(", "))
    }
}

fn duration(text: &str) -> Option<u64> {
    if text.len() > 4 || !text.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let minutes = text.parse().ok()?;
    Quiet::Snooze { minutes }.validate().ok()?;
    Some(minutes)
}

// Resource IDs in packaging/windows/application.rc.in. Zero always means cancel.
unsafe extern "system" fn dialog(hwnd: HWND, msg: u32, wp: WPARAM, _: LPARAM) -> isize {
    unsafe {
        match msg {
            WM_INITDIALOG => {
                if let Ok(owner) = GetParent(hwnd) {
                    state_ref(owner).borrow_mut().prompt = Some(hwnd);
                }
            }
            WM_COMMAND if wp.0 & 0xffff == IDOK.0 as usize => {
                let mut buf = [0; 6];
                let len = GetDlgItemTextW(hwnd, 202, &mut buf) as usize;
                if let Some(minutes) = duration(&String::from_utf16_lossy(&buf[..len])) {
                    let _ = EndDialog(hwnd, minutes as isize);
                } else {
                    let _ = SetDlgItemTextW(hwnd, 203, w!("Enter whole minutes from 1 to 1440."));
                }
            }
            WM_CLOSE => {
                let _ = EndDialog(hwnd, 0);
            }
            WM_COMMAND if wp.0 & 0xffff == IDCANCEL.0 as usize => {
                let _ = EndDialog(hwnd, 0);
            }
            _ => return 0,
        }
    }
    1
}

pub(super) fn custom(hwnd: HWND) -> Result<()> {
    let instance = unsafe { GetModuleHandleW(None)? };
    // Keep the same remote Stop supervision during the dialog's nested loop.
    anyhow::ensure!(
        unsafe { SetTimer(Some(hwnd), MENU_TIMER, 100, None) } != 0,
        "Cannot supervise Snooze dialog"
    );
    let epoch = state_ref(hwnd).borrow().controller.desktop_epoch();
    state_ref(hwnd).borrow_mut().menu_open = true;
    let value = unsafe {
        DialogBoxParamW(
            Some(instance.into()),
            PCWSTR(201 as *const u16),
            Some(hwnd),
            Some(dialog),
            LPARAM(0),
        )
    };
    unsafe {
        let _ = KillTimer(Some(hwnd), MENU_TIMER);
    }
    state_ref(hwnd).borrow_mut().prompt = None;
    state_ref(hwnd).borrow_mut().menu_open = false;
    anyhow::ensure!(value >= 0, "Cannot open custom Snooze dialog");
    if value > 0 && epoch == state_ref(hwnd).borrow().controller.desktop_epoch() {
        start(
            hwnd,
            Command::Quiet {
                command: Quiet::Snooze {
                    minutes: value as u64,
                },
            },
        )?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn refresh_clears_warning_without_losing_session_feedback() {
        let (_tx, reply) = bounded(1);
        let mut request = Some(Request {
            reply,
            deadline: Instant::now() + Duration::from_secs(1),
            opening: false,
            reopen: true,
        });
        let notice = interrupt(&mut request).unwrap();
        assert!(request.is_none());
        let mut warning = None;
        assert!(confirmed_status(Err(anyhow::anyhow!("timeout")), &mut warning).is_none());
        assert!(warning.is_some());
        let status = crate::quiet::QuietState::default().status(Duration::ZERO);
        assert_eq!(
            confirmed_status(Ok(status.clone()), &mut warning),
            Some(status)
        );
        assert!(warning.is_none());
        assert!(notice.contains("outcome unknown"));
    }

    #[test]
    fn session_loss_never_infers_mutation_from_unpolled_reply() {
        for opening in [false, true] {
            let (tx, reply) = bounded(1);
            tx.send(Ok(
                crate::quiet::QuietState::default().status(Duration::ZERO)
            ))
            .unwrap();
            let mut request = Some(Request {
                reply,
                deadline: Instant::now(),
                opening,
                reopen: true,
            });
            let feedback = interrupt(&mut request);
            assert!(request.is_none());
            if opening {
                assert!(feedback.is_none())
            } else {
                assert!(feedback.unwrap().contains("outcome unknown"))
            }
        }
    }

    #[test]
    fn interrupted_mutation_reports_unknown_once_even_after_disconnect() {
        for disconnected in [false, true] {
            let (tx, reply) = bounded(1);
            if disconnected {
                drop(tx);
            }
            let mut pending = Some(Request {
                reply,
                deadline: Instant::now() + Duration::from_secs(1),
                opening: false,
                reopen: true,
            });
            let notice = interrupt(&mut pending).unwrap();
            assert!(notice.contains("outcome unknown"));
            assert!(notice.contains("Check klicky quiet status before retrying"));
            for claim in ["applied", "cancelled", "confirmed"] {
                assert!(!notice.contains(claim));
            }
            assert!(interrupt(&mut pending).is_none());
        }
    }

    #[test]
    fn custom_minutes_reject_partial_overlong_and_out_of_range_input() {
        for input in ["", "0", "1441", "14400", "-5", "1.5", "5a", " 5"] {
            assert_eq!(duration(input), None);
        }
        assert_eq!(duration("1"), Some(1));
        assert_eq!(duration("1440"), Some(1440));
    }

    fn snooze_summary(remaining_ms: u64) -> String {
        let mut quiet = crate::quiet::QuietState::default();
        quiet
            .apply(&Quiet::Snooze { minutes: 5 }, Duration::ZERO)
            .unwrap();
        summary(&quiet.status(Duration::from_millis(300_000 - remaining_ms)))
    }

    #[test]
    fn summary_uses_seconds_at_exactly_one_minute() {
        assert_eq!(snooze_summary(60_000), "Quiet: Snooze (60 sec left)");
    }

    #[test]
    fn summary_rounds_up_to_minutes_just_above_one_minute() {
        assert_eq!(snooze_summary(60_001), "Quiet: Snooze (2 min left)");
    }

    #[test]
    fn replacement_resume_and_cancel_preserve_other_reasons() {
        let mut quiet = crate::quiet::QuietState::new(true);
        for minutes in [60, 5] {
            quiet
                .apply(&Quiet::Snooze { minutes }, Duration::ZERO)
                .unwrap();
        }
        quiet.set_manual_paused(false);
        let mut status = quiet.status(Duration::from_millis(240001));
        status.reasons.microphone = true;
        assert_eq!(summary(&status), "Quiet: Snooze (60 sec left), microphone");
        quiet.set_manual_paused(true);
        quiet
            .apply(&Quiet::CancelSnooze {}, Duration::from_secs(241))
            .unwrap();
        assert_eq!(
            summary(&quiet.status(Duration::from_secs(241))),
            "Quiet: manual Pause"
        );
    }
    #[test]
    fn queued_confirmation_wins_over_late_poll_but_empty_and_disconnect_are_unknown() {
        let now = Instant::now();
        let (tx, reply) = bounded(1);
        let request = Request {
            reply,
            deadline: now + Duration::from_secs(1),
            opening: false,
            reopen: false,
        };
        assert!(receive(&request, now).is_none());
        tx.send(Ok(
            crate::quiet::QuietState::default().status(Duration::ZERO)
        ))
        .unwrap();
        assert!(receive(&request, request.deadline + Duration::from_secs(1))
            .unwrap()
            .is_ok());
        assert!(receive(&request, request.deadline)
            .unwrap()
            .unwrap_err()
            .to_string()
            .contains("unknown"));
        drop(tx);

        assert!(receive(&request, now)
            .unwrap()
            .unwrap_err()
            .to_string()
            .contains("unknown"));
    }
}
