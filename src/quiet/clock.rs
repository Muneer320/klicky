//! Suspend-inclusive monotonic readings. Never persist these boot-relative values.
#[cfg(not(target_os = "windows"))]
use anyhow::ensure;
use anyhow::Result;
use std::time::Duration;

#[cfg(target_os = "windows")]
pub(crate) fn now() -> Result<Duration> {
    // Unlike timeout waits, native GetTickCount64 includes sleep/hibernation.
    Ok(Duration::from_millis(unsafe {
        ::windows::Win32::System::SystemInformation::GetTickCount64()
    }))
}

#[cfg(target_os = "linux")]
pub(crate) fn now() -> Result<Duration> {
    let mut time: libc::timespec = unsafe { std::mem::zeroed() };
    if unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut time) } != 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    ensure!(
        (0..1_000_000_000).contains(&time.tv_nsec),
        "invalid boottime reading"
    );
    Ok(Duration::new(
        u64::try_from(time.tv_sec)?,
        time.tv_nsec as u32,
    ))
}

#[cfg(target_os = "macos")]
pub(crate) fn now() -> Result<Duration> {
    let mut scale = libc::mach_timebase_info_data_t { numer: 0, denom: 0 };
    ensure!(
        unsafe { libc::mach_timebase_info(&mut scale) } == 0 && scale.denom != 0,
        "continuous clock timebase is unavailable"
    );
    let ticks = unsafe { libc::mach_continuous_time() };
    let nanos = u128::from(ticks) * u128::from(scale.numer) / u128::from(scale.denom);
    Ok(Duration::new(
        u64::try_from(nanos / 1_000_000_000)?,
        (nanos % 1_000_000_000) as u32,
    ))
}

#[cfg(test)]
mod tests {
    #[test]
    fn native_readings_are_monotonic() {
        let first = super::now().unwrap();
        let second = super::now().unwrap();
        assert!(second >= first);
    }
}
