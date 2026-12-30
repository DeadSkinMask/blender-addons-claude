// SPDX-License-Identifier: GPL-3.0-or-later
//! A ceiling on the engine's memory, so that no input or setting can exhaust the machine. The global allocator counts
//! the bytes in use; a watchdog thread ends the process with a clear message when they pass the limit, and the
//! allocator itself refuses anything far beyond it (in case one huge request arrives between two looks).

use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

static USED: AtomicUsize = AtomicUsize::new(0);
static LIMIT: AtomicUsize = AtomicUsize::new(usize::MAX);
static REFUSED: AtomicBool = AtomicBool::new(false);

pub struct Counting;

/// Counts `bytes` more. A request far beyond the limit is never granted: its thread waits here while the watchdog
/// reports and ends the process (which lifts the limit first, so it can write its message).
fn take(bytes: usize) {
    let before = USED.fetch_add(bytes, Ordering::Relaxed);
    loop {
        let limit = LIMIT.load(Ordering::Relaxed);
        if before.saturating_add(bytes) <= limit.saturating_add(limit / 8) {
            return;
        }
        REFUSED.store(true, Ordering::Relaxed);
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
}

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        take(layout.size());
        System.alloc(layout)
    }
    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        take(layout.size());
        System.alloc_zeroed(layout)
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        USED.fetch_sub(layout.size(), Ordering::Relaxed);
        System.dealloc(ptr, layout)
    }
    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        if new_size > layout.size() {
            take(new_size - layout.size());
        } else {
            USED.fetch_sub(layout.size() - new_size, Ordering::Relaxed);
        }
        System.realloc(ptr, layout, new_size)
    }
}

/// (physical memory, memory available now) in bytes, when the system says.
fn system_memory() -> Option<(u64, u64)> {
    #[cfg(windows)]
    {
        #[repr(C)]
        struct Status {
            length: u32,
            load: u32,
            total_phys: u64,
            avail_phys: u64,
            rest: [u64; 5],
        }
        extern "system" {
            fn GlobalMemoryStatusEx(status: *mut Status) -> i32;
        }
        let mut s = Status { length: std::mem::size_of::<Status>() as u32, load: 0, total_phys: 0, avail_phys: 0, rest: [0; 5] };
        (unsafe { GlobalMemoryStatusEx(&mut s) } != 0).then_some((s.total_phys, s.avail_phys))
    }
    #[cfg(not(windows))]
    {
        let text = std::fs::read_to_string("/proc/meminfo").ok()?;
        let kb = |key: &str| text.lines().find_map(|l| l.strip_prefix(key)?.split_whitespace().next()?.parse::<u64>().ok());
        Some((kb("MemTotal:")? * 1024, kb("MemAvailable:")? * 1024))
    }
}

/// The limit in bytes: what the user asked for (MB), else half the physical memory or 80% of what is free now,
/// whichever is less (at least 512 MB; 4 GB when the system does not say).
pub fn limit_bytes(asked_mb: usize) -> usize {
    if asked_mb > 0 {
        return asked_mb.saturating_mul(1 << 20);
    }
    let auto = match system_memory() {
        Some((total, available)) => (total / 2).min(available / 5 * 4).max(512 << 20),
        None => 4 << 30,
    };
    usize::try_from(auto).unwrap_or(usize::MAX)
}

/// Starts enforcing `bytes`; `on_exceeded(used, limit)` runs on the watchdog thread and must end the process.
pub fn enforce(bytes: usize, on_exceeded: impl FnOnce(usize, usize) + Send + 'static) {
    LIMIT.store(bytes, Ordering::Relaxed);
    let _ = std::thread::Builder::new().name("memory".into()).spawn(move || loop {
        let used = USED.load(Ordering::Relaxed);
        if used > bytes || REFUSED.load(Ordering::Relaxed) {
            LIMIT.store(usize::MAX, Ordering::Relaxed);
            on_exceeded(used, bytes);
            return;
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    });
}
