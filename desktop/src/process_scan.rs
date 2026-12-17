//! 原生 Windows 微信进程内存扫描（替代后端 Frida 脚本）。
//!
//! 以只读方式枚举微信进程的可读私有内存，查找 `mp.weixin.qq.com` 链接并提取
//! `uin` / `key` / `pass_ticket`。不会修改目标进程，也不写入任何凭据到磁盘。

use crate::credentials::{extract_from_blob, Credentials};
use std::{collections::HashSet, ffi::c_void, ptr, time::{Duration, Instant}};
use windows_sys::Win32::{
    Foundation::{CloseHandle, LUID, HANDLE, INVALID_HANDLE_VALUE},
    Security::{
        AdjustTokenPrivileges, LookupPrivilegeValueW, LUID_AND_ATTRIBUTES, SE_PRIVILEGE_ENABLED,
        TOKEN_ADJUST_PRIVILEGES, TOKEN_PRIVILEGES, TOKEN_QUERY,
    },
    System::{
        Diagnostics::{
            Debug::ReadProcessMemory,
            ToolHelp::{
                CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W,
                TH32CS_SNAPPROCESS,
            },
        },
        Memory::{
            VirtualQueryEx, MEMORY_BASIC_INFORMATION, MEM_COMMIT, MEM_PRIVATE,
            PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY, PAGE_GUARD,
            PAGE_NOACCESS, PAGE_READONLY, PAGE_READWRITE, PAGE_WRITECOPY,
        },
        Threading::{
            GetCurrentProcess, OpenProcess, OpenProcessToken, PROCESS_QUERY_INFORMATION,
            PROCESS_VM_READ,
        },
    },
};

const WECHAT_PROCESS_NAMES: [&str; 3] = ["weixin.exe", "wechat.exe", "wechatappex.exe"];
const MAX_RANGE_BYTES: usize = 64 * 1024 * 1024;
const MAX_TOTAL_BYTES: usize = 384 * 1024 * 1024;
const BLOCK_BYTES: usize = 4 * 1024 * 1024;
const WINDOW_BEFORE: usize = 256;
const WINDOW_AFTER: usize = 1600;
const PROCESS_TIMEOUT: Duration = Duration::from_secs(15);
const TOTAL_TIMEOUT: Duration = Duration::from_secs(25);
const MAX_PROCESSES: usize = 3;

const ASCII_PATTERN: &[u8] = b"mp.weixin.qq.com";
const UTF16_PATTERN: [u8; 32] = [
    b'm', 0, b'p', 0, b'.', 0, b'w', 0, b'e', 0, b'i', 0, b'x', 0, b'i', 0, b'n', 0, b'.', 0,
    b'q', 0, b'q', 0, b'.', 0, b'c', 0, b'o', 0, b'm', 0,
];

#[derive(Default)]
pub struct ProcessScan {
    pub candidates: Vec<Credentials>,
    pub processes: Vec<String>,
    pub errors: Vec<String>,
    pub scanned_bytes: u64,
}

struct Handle(HANDLE);
impl Drop for Handle {
    fn drop(&mut self) {
        if !self.0.is_null() && self.0 != INVALID_HANDLE_VALUE {
            unsafe {
                CloseHandle(self.0);
            }
        }
    }
}

fn enable_debug_privilege() {
    unsafe {
        let mut token: HANDLE = ptr::null_mut();
        if OpenProcessToken(
            GetCurrentProcess(),
            TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
            &mut token,
        ) == 0
        {
            return;
        }
        let _guard = Handle(token);
        let mut luid = LUID {
            LowPart: 0,
            HighPart: 0,
        };
        let name: Vec<u16> = "SeDebugPrivilege\0".encode_utf16().collect();
        if LookupPrivilegeValueW(ptr::null(), name.as_ptr(), &mut luid) == 0 {
            return;
        }
        let mut privileges = TOKEN_PRIVILEGES::default();
        privileges.PrivilegeCount = 1;
        privileges.Privileges[0] = LUID_AND_ATTRIBUTES {
            Luid: luid,
            Attributes: SE_PRIVILEGE_ENABLED,
        };
        AdjustTokenPrivileges(
            token,
            0,
            &privileges,
            0,
            ptr::null_mut(),
            ptr::null_mut(),
        );
    }
}

fn enumerate_wechat_processes() -> Vec<(String, u32)> {
    let snapshot = unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) };
    if snapshot.is_null() || snapshot == INVALID_HANDLE_VALUE {
        return Vec::new();
    }
    let _guard = Handle(snapshot);
    let mut entry = PROCESSENTRY32W {
        dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32,
        ..Default::default()
    };
    let mut result = Vec::new();
    let mut ok = unsafe { Process32FirstW(snapshot, &mut entry) };
    while ok != 0 {
        let end = entry
            .szExeFile
            .iter()
            .position(|&c| c == 0)
            .unwrap_or(entry.szExeFile.len());
        let name = String::from_utf16_lossy(&entry.szExeFile[..end]);
        if WECHAT_PROCESS_NAMES.contains(&name.to_lowercase().as_str()) {
            result.push((name, entry.th32ProcessID));
        }
        ok = unsafe { Process32NextW(snapshot, &mut entry) };
    }
    // 与后端一致：优先扫描 WeChatAppEx（体积小、扫描快），再扫主进程。
    result.sort_by_key(|(name, _)| if name.to_lowercase().contains("appex") { 0 } else { 1 });
    result
}

fn readable(protect: u32) -> bool {
    if protect & PAGE_GUARD != 0 || protect & PAGE_NOACCESS != 0 {
        return false;
    }
    matches!(
        protect & 0xff,
        PAGE_READONLY
            | PAGE_READWRITE
            | PAGE_WRITECOPY
            | PAGE_EXECUTE_READ
            | PAGE_EXECUTE_READWRITE
            | PAGE_EXECUTE_WRITECOPY
    )
}

fn find_all(buf: &[u8], pattern: &[u8]) -> Vec<usize> {
    let mut out = Vec::new();
    if pattern.is_empty() || buf.len() < pattern.len() {
        return out;
    }
    let last = buf.len() - pattern.len();
    let mut i = 0;
    while i <= last {
        if buf[i] == pattern[0] && &buf[i..i + pattern.len()] == pattern {
            out.push(i);
            i += pattern.len();
        } else {
            i += 1;
        }
    }
    out
}

fn scan_process(
    name: &str,
    pid: u32,
    seen: &mut HashSet<(String, String)>,
    deadline: Instant,
) -> Result<(Vec<Credentials>, u64), String> {
    let handle = unsafe { OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, 0, pid) };
    if handle.is_null() {
        return Err("无法打开进程，请以管理员身份运行本应用后重试".to_owned());
    }
    let _guard = Handle(handle);
    let deadline = deadline.min(Instant::now() + PROCESS_TIMEOUT);
    let mut found = Vec::new();
    let mut scanned = 0u64;
    let mut address: usize = 0;

    loop {
        if Instant::now() >= deadline || scanned as usize >= MAX_TOTAL_BYTES {
            break;
        }
        let mut info = MEMORY_BASIC_INFORMATION::default();
        let written = unsafe {
            VirtualQueryEx(
                handle,
                address as *const c_void,
                &mut info,
                std::mem::size_of::<MEMORY_BASIC_INFORMATION>(),
            )
        };
        if written == 0 {
            break;
        }
        let base = info.BaseAddress as usize;
        let size = info.RegionSize;
        if size == 0 {
            break;
        }
        let Some(next) = base.checked_add(size).filter(|next| *next > base) else {
            break;
        };
        if info.State == MEM_COMMIT
            && info.Type == MEM_PRIVATE
            && size <= MAX_RANGE_BYTES
            && readable(info.Protect)
        {
            let region_end = next;
            let mut cursor = base;
            while cursor < region_end
                && Instant::now() < deadline
                && (scanned as usize) < MAX_TOTAL_BYTES
            {
                let read_start = if cursor - base >= WINDOW_BEFORE {
                    cursor - WINDOW_BEFORE
                } else {
                    base
                };
                let block_end = cursor.saturating_add(BLOCK_BYTES).min(region_end);
                let read_end = block_end.saturating_add(WINDOW_AFTER).min(region_end);
                let read_size = read_end.saturating_sub(read_start);
                if read_size == 0 {
                    break;
                }
                let mut buf = vec![0u8; read_size];
                let mut got = 0usize;
                let ok = unsafe {
                    ReadProcessMemory(
                        handle,
                        read_start as *const c_void,
                        buf.as_mut_ptr().cast(),
                        read_size,
                        &mut got,
                    )
                };
                if ok != 0 && got > 0 {
                    scanned += got as u64;
                    let slice = &buf[..got.min(read_size)];
                    for pattern in [ASCII_PATTERN, UTF16_PATTERN.as_slice()] {
                        for pos in find_all(slice, pattern) {
                            let global = read_start + pos;
                            if global < cursor || global >= block_end {
                                continue;
                            }
                            let start = pos.saturating_sub(WINDOW_BEFORE);
                            let end = (pos + WINDOW_AFTER).min(slice.len());
                            if start >= end {
                                continue;
                            }
                            let source = format!("process:{name}({pid})");
                            for cred in extract_from_blob(&slice[start..end], &source) {
                                if seen.insert((cred.uin.clone(), cred.key.clone())) {
                                    found.push(cred);
                                }
                            }
                        }
                    }
                }
                cursor = block_end.max(cursor.saturating_add(1));
            }
        }
        address = next;
    }
    Ok((found, scanned))
}

/// 扫描微信进程内存，返回凭据候选。只读访问，失败时通过日志回调说明原因。
pub fn scan_process_memory(log: &mut dyn FnMut(&str, &str)) -> ProcessScan {
    let mut report = ProcessScan::default();
    enable_debug_privilege();
    let processes = enumerate_wechat_processes();
    if processes.is_empty() {
        log(
            "INFO",
            "未找到微信进程（Weixin.exe / WeChat.exe / WeChatAppEx.exe）",
        );
        return report;
    }
    let overall = Instant::now() + TOTAL_TIMEOUT;
    let mut seen = HashSet::new();
    for (name, pid) in processes.iter().take(MAX_PROCESSES) {
        if Instant::now() >= overall {
            break;
        }
        report.processes.push(format!("{name}({pid})"));
        log("INFO", &format!("扫描微信进程内存：{name}（PID {pid}）"));
        match scan_process(name, *pid, &mut seen, overall) {
            Ok((found, scanned)) => {
                report.scanned_bytes += scanned;
                if found.is_empty() {
                    log(
                        "INFO",
                        &format!("内存扫描 {name}({pid})：未发现公众号凭据"),
                    );
                } else {
                    log(
                        "INFO",
                        &format!("内存扫描 {name}({pid})：发现 {} 个凭据候选", found.len()),
                    );
                    report.candidates.extend(found);
                    break;
                }
            }
            Err(message) => {
                log(
                    "WARNING",
                    &format!("附加微信进程 {name}({pid}) 失败：{message}"),
                );
                report.errors.push(format!("{name}({pid}): {message}"));
            }
        }
    }
    report
}
