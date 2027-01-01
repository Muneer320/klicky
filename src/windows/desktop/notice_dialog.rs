//! Modeless native Win32 disclosure dialog using standard controls only.
use std::cell::RefCell;

use ::windows::core::{w, PCWSTR};
use ::windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, RECT, WPARAM};
use ::windows::Win32::Graphics::Gdi::{
    CreateFontIndirectW, DeleteObject, GetDC, GetDeviceCaps, GetMonitorInfoW, GetStockObject,
    GetSysColor, GetSysColorBrush, MonitorFromWindow, ReleaseDC, SetBkMode, SetTextColor,
    UpdateWindow, COLOR_BTNFACE, COLOR_WINDOWTEXT, DEFAULT_GUI_FONT, FW_SEMIBOLD, HBRUSH, HDC,
    HFONT, HGDIOBJ, LOGFONTW, LOGPIXELSY, MONITORINFO, MONITOR_DEFAULTTONEAREST, TRANSPARENT,
};
use ::windows::Win32::System::LibraryLoader::GetModuleHandleW;
use ::windows::Win32::UI::Input::KeyboardAndMouse::{EnableWindow, SetFocus};
use ::windows::Win32::UI::Shell::{
    ShellExecuteExW, SEE_MASK_FLAG_NO_UI, SEE_MASK_NOASYNC, SHELLEXECUTEINFOW,
};
use ::windows::Win32::UI::WindowsAndMessaging::*;
use anyhow::Result;

use super::{wide, Controller};
use crate::windows::notice::{PRIVACY_POLICY_URL, SECURITY_POLICY_URL};

const CLASS_NAME: PCWSTR = w!("Klicky.InputNotice.v1");
const ID_SECURITY_POLICY: i32 = 1001;
const ID_PRIVACY_POLICY: i32 = 1002;
const ID_ENABLE: i32 = 1003;
const ID_CANCEL: i32 = IDCANCEL.0;

// winuser.h control style flags omitted from enabled windows-rs features.
const SS_LEFT_STYLE: u32 = 0x0000_0000;
const SS_NOPREFIX_STYLE: u32 = 0x0000_0080;
const ES_MULTILINE_STYLE: u32 = 0x0004;
const ES_AUTOVSCROLL_STYLE: u32 = 0x0040;
const ES_READONLY_STYLE: u32 = 0x0800;
const EM_SETSEL_MSG: u32 = 0x00B1;
const EM_SETMARGINS_MSG: u32 = 0x00D3;
const EC_LEFT_RIGHT_MARGIN: usize = 0x0003;
const WM_DPICHANGED_MSG: u32 = 0x02E0;

pub(super) const NOTICE_HEADING: &str = "Global keyboard input notice";
pub(super) const NOTICE_BODY: &str = concat!(
    "Windows gives classic desktop apps default access to passive Raw Input ",
    "without showing an OS permission prompt. Klicky displays this one-time ",
    "notice before enabling global keyboard listening for sound playback.\r\n\r\n",
    "How Klicky uses keyboard input:\r\n",
    "- Uses passive Raw Input to detect physical key-down events solely for ",
    "sound playback, inside your interactive user session (no administrator ",
    "elevation, no kernel driver, and it does not block or change your typing).\r\n",
    "- Global key-down events are inherently sensitive, including while typing ",
    "passwords or other sensitive text. Klicky discards key events immediately ",
    "after selecting a sound.\r\n",
    "- Before acknowledgement, Raw Input is not registered at all. After ",
    "acknowledgement, Raw Input stays registered while Klicky runs, and ",
    "playback is gated off (events are discarded and no sound plays) while ",
    "your desktop is locked, disconnected, suspended, or paused.\r\n\r\n",
    "Privacy and network behavior:\r\n",
    "- Normal playback stores no typed text, logs no key names, does not access ",
    "the microphone, and makes no network requests.\r\n",
    "- Update checks run only when you request them and contact GitHub over HTTPS ",
    "without sending keyboard events or settings. GitHub receives your IP address ",
    "and a Klicky update-check user agent.\r\n",
    "- Microsoft Store packages are signed through Store delivery; standalone ",
    "Windows EXE/ZIP downloads are unsigned."
);

struct OwnedFont(HFONT);
impl Drop for OwnedFont {
    fn drop(&mut self) {
        if !self.0.is_invalid() {
            unsafe {
                let _ = DeleteObject(HGDIOBJ(self.0 .0));
            }
        }
    }
}

struct OwnedHwnd(HWND);
impl OwnedHwnd {
    fn release(mut self) -> HWND {
        let hwnd = self.0;
        self.0 = HWND::default();
        hwnd
    }
}
impl Drop for OwnedHwnd {
    fn drop(&mut self) {
        if !self.0.is_invalid() && unsafe { IsWindow(Some(self.0)) }.as_bool() {
            unsafe {
                SetWindowLongPtrW(self.0, GWLP_USERDATA, 0);
                let _ = DestroyWindow(self.0);
            }
        }
    }
}

struct DialogState {
    controller: Controller,
    heading_hwnd: HWND,
    body_hwnd: HWND,
    status_hwnd: HWND,
    security_hwnd: HWND,
    privacy_hwnd: HWND,
    enable_hwnd: HWND,
    cancel_hwnd: HWND,
    stay_paused: bool,
    saving: bool,
    cancelling: bool,
    error: Option<String>,
    dpi: i32,
    body_font: Option<OwnedFont>,
    heading_font: Option<OwnedFont>,
    closed: bool,
}

pub(super) struct NoticeDialog {
    hwnd: HWND,
    state: Box<RefCell<DialogState>>,
}

impl NoticeDialog {
    pub fn show(
        controller: Controller,
        stay_paused: bool,
        saving: bool,
        error: Option<String>,
    ) -> Result<Self> {
        let instance = HINSTANCE(unsafe { GetModuleHandleW(None)? }.0);
        let class = WNDCLASSW {
            lpfnWndProc: Some(notice_proc),
            hInstance: instance,
            hCursor: unsafe { LoadCursorW(None, IDC_ARROW)? },
            hbrBackground: unsafe { GetSysColorBrush(COLOR_BTNFACE) },
            lpszClassName: CLASS_NAME,
            ..Default::default()
        };
        if unsafe { RegisterClassW(&class) } == 0 {
            let err = ::windows::core::Error::from_thread();
            if err.code() != ::windows::Win32::Foundation::ERROR_CLASS_ALREADY_EXISTS.to_hresult() {
                return Err(err.into());
            }
        }

        let dpi = primary_dpi();
        let style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_CLIPCHILDREN;
        let title = wide("Klicky - Global Keyboard Input Notice");
        // Wrap parent HWND and fonts in RAII guards immediately so any child-control
        // failure cleans up every allocated window and GDI handle.
        let hwnd_guard = OwnedHwnd(unsafe {
            CreateWindowExW(
                WINDOW_EX_STYLE::default(),
                CLASS_NAME,
                PCWSTR(title.as_ptr()),
                style,
                CW_USEDEFAULT,
                CW_USEDEFAULT,
                scale(640, dpi),
                scale(540, dpi),
                None,
                None,
                Some(instance),
                None,
            )?
        });
        let hwnd = hwnd_guard.0;

        let (heading_font, body_font) = create_fonts(dpi);
        let gui_font = unsafe { GetStockObject(DEFAULT_GUI_FONT) };
        let use_body = body_font.as_ref().map_or(gui_font, |f| HGDIOBJ(f.0 .0));
        let use_heading = heading_font.as_ref().map_or(use_body, |f| HGDIOBJ(f.0 .0));

        let heading_hwnd = create_child(
            hwnd,
            instance,
            w!("STATIC"),
            NOTICE_HEADING,
            WS_CHILD | WS_VISIBLE | WINDOW_STYLE(SS_LEFT_STYLE | SS_NOPREFIX_STYLE),
            0,
            use_heading,
        )?;
        let edit_flags = WS_CHILD
            | WS_VISIBLE
            | WS_TABSTOP
            | WS_VSCROLL
            | WS_BORDER
            | WINDOW_STYLE(ES_MULTILINE_STYLE | ES_AUTOVSCROLL_STYLE | ES_READONLY_STYLE);
        let body_hwnd = create_child(
            hwnd,
            instance,
            w!("EDIT"),
            NOTICE_BODY,
            edit_flags,
            0,
            use_body,
        )?;
        clear_selection(body_hwnd);

        let initial_status = status_text(stay_paused, saving, false, error.as_deref());
        let status_flags = WS_CHILD
            | WS_VISIBLE
            | WS_TABSTOP
            | WS_VSCROLL
            | WINDOW_STYLE(ES_MULTILINE_STYLE | ES_AUTOVSCROLL_STYLE | ES_READONLY_STYLE);
        let status_hwnd = create_child(
            hwnd,
            instance,
            w!("EDIT"),
            &initial_status,
            status_flags,
            0,
            use_body,
        )?;
        clear_selection(status_hwnd);

        let security_hwnd = create_child(
            hwnd,
            instance,
            w!("BUTTON"),
            "Open &Security Policy",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | WINDOW_STYLE(BS_PUSHBUTTON as u32),
            ID_SECURITY_POLICY,
            use_body,
        )?;
        let privacy_hwnd = create_child(
            hwnd,
            instance,
            w!("BUTTON"),
            "Open &Privacy Policy",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | WINDOW_STYLE(BS_PUSHBUTTON as u32),
            ID_PRIVACY_POLICY,
            use_body,
        )?;
        let enable_hwnd = create_child(
            hwnd,
            instance,
            w!("BUTTON"),
            enable_button_label(stay_paused),
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | WINDOW_STYLE(BS_PUSHBUTTON as u32),
            ID_ENABLE,
            use_body,
        )?;
        let cancel_hwnd = create_child(
            hwnd,
            instance,
            w!("BUTTON"),
            "&Quit without enabling",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | WINDOW_STYLE(BS_DEFPUSHBUTTON as u32),
            ID_CANCEL,
            use_body,
        )?;
        if saving {
            unsafe {
                let _ = EnableWindow(enable_hwnd, false);
            }
        }

        let state = Box::new(RefCell::new(DialogState {
            controller,
            heading_hwnd,
            body_hwnd,
            status_hwnd,
            security_hwnd,
            privacy_hwnd,
            enable_hwnd,
            cancel_hwnd,
            stay_paused,
            saving,
            cancelling: false,
            error,
            dpi,
            body_font,
            heading_font,
            closed: false,
        }));

        {
            let guard = state.borrow();
            let (win_w, win_h, x, y) = compute_window_rect(hwnd, style, dpi, None);
            unsafe {
                let _ = SetWindowPos(
                    hwnd,
                    None,
                    x,
                    y,
                    win_w,
                    win_h,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
            }
            layout_controls(hwnd, &guard, dpi);
        }

        unsafe {
            SetWindowLongPtrW(
                hwnd,
                GWLP_USERDATA,
                (&*state as *const RefCell<DialogState>) as isize,
            );
            let _ = ShowWindow(hwnd, SW_SHOWNORMAL);
            let _ = UpdateWindow(hwnd);
            let _ = SetForegroundWindow(hwnd);
            // Safe default focus prevents accidental keypresses from enabling capture.
            let _ = SetFocus(Some(cancel_hwnd));
        }

        Ok(Self {
            hwnd: hwnd_guard.release(),
            state,
        })
    }

    pub fn hwnd(&self) -> HWND {
        self.hwnd
    }

    pub fn is_closed(&self) -> bool {
        self.state.borrow().closed
    }

    pub fn bring_to_front(&self) {
        unsafe {
            if IsWindow(Some(self.hwnd)).as_bool() {
                let _ = ShowWindow(self.hwnd, SW_RESTORE);
                let _ = SetForegroundWindow(self.hwnd);
            }
        }
    }

    pub fn update(&self, stay_paused: bool, saving: bool, error: Option<String>) {
        let mut state = self.state.borrow_mut();
        if state.stay_paused == stay_paused && state.saving == saving && state.error == error {
            return;
        }
        let pause_changed = state.stay_paused != stay_paused;
        state.stay_paused = stay_paused;
        state.saving = saving;
        state.error = error;
        if pause_changed {
            let label = wide(enable_button_label(stay_paused));
            unsafe {
                let _ = SetWindowTextW(state.enable_hwnd, PCWSTR(label.as_ptr()));
            }
        }
        let text = wide(&status_text(
            state.stay_paused,
            state.saving,
            state.cancelling,
            state.error.as_deref(),
        ));
        unsafe {
            let _ = SetWindowTextW(state.status_hwnd, PCWSTR(text.as_ptr()));
            clear_selection(state.status_hwnd);
            let _ = EnableWindow(state.enable_hwnd, !state.saving && !state.cancelling);
            if !state.saving && state.error.is_some() {
                let _ = SetFocus(Some(state.cancel_hwnd));
            }
        }
    }
}

impl Drop for NoticeDialog {
    fn drop(&mut self) {
        unsafe {
            if IsWindow(Some(self.hwnd)).as_bool() {
                SetWindowLongPtrW(self.hwnd, GWLP_USERDATA, 0);
                let _ = DestroyWindow(self.hwnd);
            }
        }
    }
}

fn enable_button_label(stay_paused: bool) -> &'static str {
    if stay_paused {
        "&Acknowledge (stay paused)"
    } else {
        "&Enable keyboard sounds"
    }
}

fn status_text(stay_paused: bool, saving: bool, cancelling: bool, error: Option<&str>) -> String {
    if cancelling {
        return "Cancelling and shutting down...".to_owned();
    }
    if saving {
        return "Saving acknowledgement...".to_owned();
    }
    if let Some(error) = error {
        return format!("Could not proceed: {error}");
    }
    if stay_paused {
        return "Klicky started paused or in the background. Acknowledging saves your consent and keeps playback paused until you choose Resume."
            .to_owned();
    }
    "Raw Input remains unregistered until you enable keyboard sounds.".to_owned()
}

fn open_policy(url: &str) -> Result<()> {
    let url = wide(url);
    let mut launch = SHELLEXECUTEINFOW {
        cbSize: size_of::<SHELLEXECUTEINFOW>() as u32,
        fMask: SEE_MASK_FLAG_NO_UI | SEE_MASK_NOASYNC,
        lpVerb: w!("open"),
        lpFile: PCWSTR(url.as_ptr()),
        nShow: SW_SHOWNORMAL.0,
        ..Default::default()
    };
    unsafe { ShellExecuteExW(&mut launch) }?;
    Ok(())
}

fn should_close_on_cancel(saving: bool) -> bool {
    !saving
}

fn request_cancel(state: &RefCell<DialogState>) {
    let mut guard = state.borrow_mut();
    if guard.saving {
        guard.cancelling = true;
        let text = wide(&status_text(guard.stay_paused, true, true, None));
        unsafe {
            let _ = SetWindowTextW(guard.status_hwnd, PCWSTR(text.as_ptr()));
            clear_selection(guard.status_hwnd);
            let _ = EnableWindow(guard.enable_hwnd, false);
        }
    }
    if should_close_on_cancel(guard.saving) {
        guard.closed = true;
    }
    guard.controller.request_stop();
}

unsafe extern "system" fn notice_proc(
    hwnd: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    let pointer = GetWindowLongPtrW(hwnd, GWLP_USERDATA);
    if pointer == 0 {
        return DefWindowProcW(hwnd, message, wparam, lparam);
    }
    let state = &*(pointer as *const RefCell<DialogState>);
    match message {
        WM_CTLCOLORSTATIC => {
            let hdc = HDC(wparam.0 as *mut _);
            SetBkMode(hdc, TRANSPARENT);
            SetTextColor(hdc, COLORREF(GetSysColor(COLOR_WINDOWTEXT)));
            let brush: HBRUSH = GetSysColorBrush(COLOR_BTNFACE);
            return LRESULT(brush.0 as isize);
        }
        WM_DPICHANGED_MSG => {
            let new_dpi = (wparam.0 & 0xffff) as i32;
            let suggested = *(lparam.0 as *const RECT);
            let style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_CLIPCHILDREN;
            let mut guard = state.borrow_mut();
            if new_dpi > 0 && new_dpi != guard.dpi {
                guard.dpi = new_dpi;
                let (heading_font, body_font) = create_fonts(new_dpi);
                let gui_font = GetStockObject(DEFAULT_GUI_FONT);
                let use_body = body_font.as_ref().map_or(gui_font, |f| HGDIOBJ(f.0 .0));
                let use_heading = heading_font.as_ref().map_or(use_body, |f| HGDIOBJ(f.0 .0));
                apply_font(guard.heading_hwnd, use_heading);
                for control in [
                    guard.body_hwnd,
                    guard.status_hwnd,
                    guard.security_hwnd,
                    guard.privacy_hwnd,
                    guard.enable_hwnd,
                    guard.cancel_hwnd,
                ] {
                    apply_font(control, use_body);
                }
                guard.heading_font = heading_font;
                guard.body_font = body_font;
                let (win_w, win_h, x, y) =
                    compute_window_rect(hwnd, style, new_dpi, Some(suggested));
                let _ = SetWindowPos(
                    hwnd,
                    None,
                    x,
                    y,
                    win_w,
                    win_h,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
                layout_controls(hwnd, &guard, new_dpi);
            }
            return LRESULT(0);
        }
        WM_CLOSE => {
            request_cancel(state);
            return LRESULT(0);
        }
        WM_COMMAND => {
            let id = (wparam.0 & 0xffff) as i32;
            let notify = ((wparam.0 >> 16) & 0xffff) as u32;
            if notify == BN_CLICKED {
                match id {
                    ID_SECURITY_POLICY => {
                        if let Err(error) = open_policy(SECURITY_POLICY_URL) {
                            set_local_status(
                                state,
                                &format!("Could not open Security Policy: {error}"),
                            );
                        }
                        return LRESULT(0);
                    }
                    ID_PRIVACY_POLICY => {
                        if let Err(error) = open_policy(PRIVACY_POLICY_URL) {
                            set_local_status(
                                state,
                                &format!("Could not open Privacy Policy: {error}"),
                            );
                        }
                        return LRESULT(0);
                    }
                    ID_ENABLE => {
                        let mut guard = state.borrow_mut();
                        if !guard.saving && !guard.cancelling {
                            guard.saving = true;
                            guard.error = None;
                            let text = wide("Saving acknowledgement...");
                            let _ = SetWindowTextW(guard.status_hwnd, PCWSTR(text.as_ptr()));
                            clear_selection(guard.status_hwnd);
                            let _ = EnableWindow(guard.enable_hwnd, false);
                            guard.controller.request_notice_acknowledge();
                        }
                        return LRESULT(0);
                    }
                    ID_CANCEL => {
                        request_cancel(state);
                        return LRESULT(0);
                    }
                    _ => (),
                }
            }
        }
        WM_DESTROY => {
            state.borrow_mut().closed = true;
            return LRESULT(0);
        }
        _ => (),
    }
    DefWindowProcW(hwnd, message, wparam, lparam)
}

fn apply_font(hwnd: HWND, font: HGDIOBJ) {
    unsafe {
        SendMessageW(
            hwnd,
            WM_SETFONT,
            Some(WPARAM(font.0 as usize)),
            Some(LPARAM(1)),
        );
    }
}

fn clear_selection(hwnd: HWND) {
    unsafe {
        SendMessageW(hwnd, EM_SETSEL_MSG, Some(WPARAM(0)), Some(LPARAM(0)));
    }
}

fn set_local_status(state: &RefCell<DialogState>, message: &str) {
    let guard = state.borrow();
    let text = wide(message);
    unsafe {
        let _ = SetWindowTextW(guard.status_hwnd, PCWSTR(text.as_ptr()));
        clear_selection(guard.status_hwnd);
    }
}

fn create_child(
    parent: HWND,
    instance: HINSTANCE,
    class: PCWSTR,
    text: &str,
    style: WINDOW_STYLE,
    id: i32,
    font: HGDIOBJ,
) -> Result<HWND> {
    let text = wide(text);
    let child = unsafe {
        CreateWindowExW(
            WINDOW_EX_STYLE::default(),
            class,
            PCWSTR(text.as_ptr()),
            style,
            0,
            0,
            10,
            10,
            Some(parent),
            Some(HMENU(id as isize as *mut _)),
            Some(instance),
            None,
        )?
    };
    apply_font(child, font);
    Ok(child)
}

fn compute_window_rect(
    hwnd: HWND,
    style: WINDOW_STYLE,
    dpi: i32,
    suggested: Option<RECT>,
) -> (i32, i32, i32, i32) {
    let work = monitor_work_area(hwnd);
    let work_w = (work.right - work.left - scale(24, dpi)).max(scale(360, dpi));
    let work_h = (work.bottom - work.top - scale(24, dpi)).max(scale(320, dpi));
    let desired_client_w = scale(660, dpi);
    let desired_client_h = scale(570, dpi);
    let mut frame = RECT {
        left: 0,
        top: 0,
        right: desired_client_w,
        bottom: desired_client_h,
    };
    let (win_w, win_h) =
        if unsafe { AdjustWindowRectEx(&mut frame, style, false, WINDOW_EX_STYLE::default()) }
            .is_ok()
        {
            (
                (frame.right - frame.left).min(work_w),
                (frame.bottom - frame.top).min(work_h),
            )
        } else {
            (desired_client_w.min(work_w), desired_client_h.min(work_h))
        };
    let (x, y) = if let Some(s) = suggested {
        (
            s.left.clamp(work.left, (work.right - win_w).max(work.left)),
            s.top.clamp(work.top, (work.bottom - win_h).max(work.top)),
        )
    } else {
        (
            work.left + ((work.right - work.left - win_w) / 2).max(0),
            work.top + ((work.bottom - work.top - win_h) / 2).max(0),
        )
    };
    (win_w, win_h, x, y)
}

fn layout_controls(hwnd: HWND, state: &DialogState, dpi: i32) {
    let mut client = RECT::default();
    if unsafe { GetClientRect(hwnd, &mut client) }.is_err() {
        return;
    }
    let width = client.right - client.left;
    let height = client.bottom - client.top;
    let margin = scale(18, dpi);
    let gap = scale(10, dpi);
    let content_w = (width - margin * 2).max(scale(200, dpi));
    let heading_h = scale(28, dpi);
    let status_h = scale(62, dpi).min((height / 5).max(scale(44, dpi)));
    let link_h = scale(30, dpi);
    let action_h = scale(34, dpi);
    let fixed_h =
        margin + heading_h + gap + gap + status_h + gap + link_h + gap + action_h + margin;
    let body_h = (height - fixed_h).max(scale(80, dpi));
    let hpad = (scale(6, dpi) as usize) & 0xffff;
    let margins = hpad | (hpad << 16);
    unsafe {
        SendMessageW(
            state.body_hwnd,
            EM_SETMARGINS_MSG,
            Some(WPARAM(EC_LEFT_RIGHT_MARGIN)),
            Some(LPARAM(margins as isize)),
        );
    }

    let heading_y = margin;
    let body_y = heading_y + heading_h + gap;
    let status_y = body_y + body_h + gap;
    let link_y = status_y + status_h + gap;
    let action_y = link_y + link_h + gap;

    let link_w = scale(180, dpi).min((content_w - gap) / 2);
    let enable_w = scale(220, dpi).min((content_w - gap) * 54 / 100);
    let cancel_w = scale(190, dpi).min(content_w - gap - enable_w);
    let cancel_x = width - margin - cancel_w;
    let enable_x = cancel_x - gap - enable_w;

    for (control, x, y, w, h) in [
        (state.heading_hwnd, margin, heading_y, content_w, heading_h),
        (state.body_hwnd, margin, body_y, content_w, body_h),
        (state.status_hwnd, margin, status_y, content_w, status_h),
        (state.security_hwnd, margin, link_y, link_w, link_h),
        (
            state.privacy_hwnd,
            margin + link_w + gap,
            link_y,
            link_w,
            link_h,
        ),
        (state.enable_hwnd, enable_x, action_y, enable_w, action_h),
        (state.cancel_hwnd, cancel_x, action_y, cancel_w, action_h),
    ] {
        unsafe {
            let _ = SetWindowPos(control, None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE);
        }
    }
}

fn monitor_work_area(hwnd: HWND) -> RECT {
    unsafe {
        let monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
        if !monitor.is_invalid() {
            let mut info = MONITORINFO {
                cbSize: size_of::<MONITORINFO>() as u32,
                ..Default::default()
            };
            if GetMonitorInfoW(monitor, &mut info).as_bool() {
                return info.rcWork;
            }
        }
    }
    let mut work = RECT::default();
    if unsafe {
        SystemParametersInfoW(
            SPI_GETWORKAREA,
            0,
            Some((&mut work as *mut RECT).cast()),
            SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0),
        )
    }
    .is_ok()
    {
        return work;
    }
    RECT {
        left: 0,
        top: 0,
        right: 1280,
        bottom: 720,
    }
}

fn primary_dpi() -> i32 {
    unsafe {
        let dc = GetDC(None);
        if dc.is_invalid() {
            return 96;
        }
        let dpi = GetDeviceCaps(Some(dc), LOGPIXELSY);
        let _ = ReleaseDC(None, dc);
        if dpi > 0 {
            dpi
        } else {
            96
        }
    }
}

fn scale(px: i32, dpi: i32) -> i32 {
    (px * dpi + 48) / 96
}

fn create_fonts(dpi: i32) -> (Option<OwnedFont>, Option<OwnedFont>) {
    let mut metrics = NONCLIENTMETRICSW {
        cbSize: size_of::<NONCLIENTMETRICSW>() as u32,
        ..Default::default()
    };
    let ok = unsafe {
        SystemParametersInfoW(
            SPI_GETNONCLIENTMETRICS,
            metrics.cbSize,
            Some((&mut metrics as *mut NONCLIENTMETRICSW).cast()),
            SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0),
        )
    }
    .is_ok();
    if !ok {
        return (None, None);
    }
    let mut body = metrics.lfMessageFont;
    let min_height = -scale(12, dpi);
    if body.lfHeight > min_height && body.lfHeight < 0 {
        body.lfHeight = min_height;
    }
    let mut heading: LOGFONTW = body;
    heading.lfWeight = FW_SEMIBOLD.0 as i32;
    heading.lfHeight = if body.lfHeight < 0 {
        body.lfHeight * 5 / 4
    } else {
        scale(18, dpi)
    };
    unsafe {
        let heading_font = CreateFontIndirectW(&heading);
        let body_font = CreateFontIndirectW(&body);
        (
            (!heading_font.is_invalid()).then_some(OwnedFont(heading_font)),
            (!body_font.is_invalid()).then_some(OwnedFont(body_font)),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn privacy_wording_matches_security_model_and_has_no_false_claims() {
        let text = NOTICE_BODY.to_lowercase();
        assert!(text.contains("raw input"));
        assert!(text.contains("without showing an os permission prompt"));
        assert!(text.contains("solely for sound playback"));
        assert!(text.contains("passwords"));
        assert!(text.contains("before acknowledgement, raw input is not registered"));
        assert!(text.contains("playback is gated off"));
        assert!(text.contains("no typed text"));
        assert!(text.contains("no key names"));
        assert!(text.contains("microphone"));
        assert!(text.contains("no network requests"));
        assert!(text.contains("unsigned"));
        assert!(text.contains("github"));
        assert!(SECURITY_POLICY_URL.starts_with("https://"));
        assert!(PRIVACY_POLICY_URL.starts_with("https://"));
    }

    #[test]
    fn status_text_explains_paused_launch_saving_cancelling_and_errors() {
        assert!(status_text(true, false, false, None).contains("keeps playback paused"));
        assert!(status_text(false, false, false, None).contains("unregistered"));
        assert!(status_text(true, true, false, None).contains("Saving"));
        assert!(status_text(true, true, true, None).contains("Cancelling"));
        assert!(status_text(false, false, true, Some("late error")).contains("Cancelling"));
        assert!(status_text(false, false, false, Some("disk full")).contains("disk full"));
        assert!(!should_close_on_cancel(true));
        assert!(should_close_on_cancel(false));
    }
}
