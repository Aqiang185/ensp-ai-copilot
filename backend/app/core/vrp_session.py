from __future__ import annotations

import asyncio
import re
import socket
import time
from collections import deque

from app.schemas import CommandResult, DeviceInfo

# Telnet RFC 854 constants
IAC = 255
DONT = 254
DO = 253
WONT = 252
WILL = 251
SB = 250
NOP = 241
SE = 240
OPT_ECHO = 1
OPT_SGA = 3

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\x1b[()][AB012]")
# Huawei AR/USG config version banner such as [V200R003C00] — NEVER a CLI prompt!
VRP_VERSION_BANNER_RE = re.compile(r"^\[V\d+R\d+[A-Za-z0-9]*\]$")
USER_VIEW_RE = re.compile(r"^<[A-Za-z0-9_\u4e00-\u9fff.\-]+>$")
SYS_VIEW_RE = re.compile(r"^\[[A-Za-z0-9_\u4e00-\u9fff.\-/~]+\]$")
CONFIRM_YN_RE = re.compile(
    r"(\[Y/N\]|\(y/n\)|\[y/n\]|\[Y/N/C\]|\(y/n\)\[n\]|Are you sure to continue\?.*|Continue\?.*)\s*:?\s*$",
    re.IGNORECASE,
)
FILENAME_PROMPT_RE = re.compile(
    r"(Please input the file name|Save configuration to|to save the configuration).*?[:\]]\s*$",
    re.IGNORECASE,
)
MORE_PROMPT_RE = re.compile(r"-{2,}\s*More\s*-{2,}", re.IGNORECASE)
PRESS_ENTER_RE = re.compile(r"(Please Press ENTER|Press any key)", re.IGNORECASE)
AUTH_USER_RE = re.compile(r"(Username|Login)\s*:\s*$", re.IGNORECASE)
AUTH_PASS_RE = re.compile(r"(Password|Enter old password)\s*:\s*$", re.IGNORECASE)
AUTH_NEW_PASS_RE = re.compile(r"(Enter new password|Confirm new password)\s*:\s*$", re.IGNORECASE)
AUTH_CHANGE_PASS_YN_RE = re.compile(
    r"(password needs to be changed|Change now\?|modify the password).*?(\[Y/N\]|\(y/n\))",
    re.IGNORECASE,
)

VRP_ERROR_PATTERNS = [
    re.compile(r"^\s*Error:\s*(.+)$", re.MULTILINE | re.IGNORECASE),
    re.compile(r"^\s*\^\s*$", re.MULTILINE),
    re.compile(r"Unrecognized command found", re.IGNORECASE),
    re.compile(r"Incomplete command found", re.IGNORECASE),
    re.compile(r"Too many parameters found", re.IGNORECASE),
    re.compile(r"Wrong parameter found", re.IGNORECASE),
    re.compile(r"Ambiguous command found", re.IGNORECASE),
]


def strip_ansi(text: str) -> str:
    # Remove ANSI escape sequences, NUL bytes, and backspace erase sequences (used around ---- More ----)
    s = ANSI_RE.sub("", text).replace("\x00", "").replace("\r", "")
    # Clean backspace-space-backspace erasure artifacts from VRP pagination
    while "\x08" in s:
        prev = s
        s = re.sub(r"[^\n\x08]\x08", "", s)
        s = s.replace("\x08", "")
        if s == prev:
            break
    return s


def is_user_prompt(line: str) -> bool:
    return bool(USER_VIEW_RE.match(line.strip()))


def is_sys_prompt(line: str) -> bool:
    s = line.strip()
    if VRP_VERSION_BANNER_RE.match(s):
        return False
    return bool(SYS_VIEW_RE.match(s))


def is_vrp_prompt(line: str) -> bool:
    return is_user_prompt(line) or is_sys_prompt(line)


def detect_vrp_error(clean_output: str) -> tuple[bool, str | None]:
    for pat in VRP_ERROR_PATTERNS:
        m = pat.search(clean_output)
        if m:
            lines = [ln.strip() for ln in clean_output.splitlines() if ln.strip()]
            err_lines = [
                ln
                for ln in lines
                if any(
                    kw in ln.lower()
                    for kw in (
                        "error:",
                        "unrecognized",
                        "incomplete",
                        "wrong parameter",
                        "too many parameters",
                        "ambiguous",
                        "invalid",
                    )
                )
            ]
            msg = " | ".join(err_lines[:3]) if err_lines else m.group(0).strip()
            return True, msg
    return False, None


def extract_active_prompt(clean_text: str) -> str:
    """
    Extract an active VRP prompt ONLY when it sits at the true cursor end
    (i.e. NOT followed by a newline — prevents matching [V200R003C00]\\n mid-stream).
    """
    if not clean_text or clean_text.endswith("\n"):
        return ""
    last_line = clean_text.split("\n")[-1].strip()
    if is_vrp_prompt(last_line):
        return last_line
    return ""


class VrpTelnetSession:
    """Async RFC-854 Telnet session with Huawei VRP CLI state machine."""

    def __init__(self, device: DeviceInfo) -> None:
        self.device = device
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._keepalive_task: asyncio.Task[None] | None = None
        self._exec_lock = asyncio.Lock()
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._history: deque[str] = deque(maxlen=500)
        self._wait_buffer: str = ""
        self._data_event = asyncio.Event()
        self._connected = False
        self._busy_by_ai = False
        self._current_view = ""
        self._pagination_disabled = False
        self._last_rx_ts: float = 0.0
        self._last_tx_ts: float = 0.0

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def busy_by_ai(self) -> bool:
        return self._busy_by_ai

    @property
    def current_view(self) -> str:
        return self._current_view

    def get_history(self) -> str:
        return "".join(self._history)

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    def _broadcast(self, text: str) -> None:
        if not text:
            return
        self._history.append(text)
        self._wait_buffer += text
        self._data_event.set()
        for q in list(self._subscribers):
            try:
                q.put_nowait(text)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(text)
                except Exception:
                    pass

    def _parse_telnet_bytes(self, data: bytes) -> tuple[bytes, bytes]:
        """Strip RFC 854 IAC commands and build negotiation replies."""
        out = bytearray()
        reply = bytearray()
        i = 0
        n = len(data)
        while i < n:
            b = data[i]
            if b == IAC:
                if i + 1 >= n:
                    break
                cmd = data[i + 1]
                if cmd == IAC:
                    out.append(IAC)
                    i += 2
                elif cmd in (DO, DONT, WILL, WONT):
                    if i + 2 >= n:
                        break
                    opt = data[i + 2]
                    if cmd == DO:
                        if opt in (OPT_SGA,):
                            reply.extend([IAC, WILL, opt])
                        else:
                            reply.extend([IAC, WONT, opt])
                    elif cmd == WILL:
                        if opt in (OPT_ECHO, OPT_SGA):
                            reply.extend([IAC, DO, opt])
                        else:
                            reply.extend([IAC, DONT, opt])
                    i += 3
                elif cmd == SB:
                    j = i + 2
                    while j + 1 < n and not (data[j] == IAC and data[j + 1] == SE):
                        j += 1
                    i = j + 2 if j + 1 < n else n
                else:
                    i += 2
            else:
                out.append(b)
                i += 1
        return bytes(out), bytes(reply)

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while self._connected:
                raw = await self._reader.read(4096)
                if not raw:
                    break
                payload, reply = self._parse_telnet_bytes(raw)
                if reply and self._writer and not self._writer.is_closing():
                    self._writer.write(reply)
                    await self._writer.drain()
                if payload:
                    self._last_rx_ts = time.monotonic()
                    text = payload.decode("utf-8", errors="replace")
                    self._broadcast(text)
                    prompt = extract_active_prompt(strip_ansi(self._wait_buffer[-512:]))
                    if prompt:
                        self._current_view = prompt
                        self.device.current_view = prompt
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self.device.last_error = str(exc)
        finally:
            self._connected = False
            self.device.connected = False
            self._data_event.set()

    async def _keepalive_loop(self) -> None:
        """Send periodic RFC-854 Telnet NOP bytes while idle to prevent eNSP console sleep/half-open sockets."""
        try:
            while self._connected:
                await asyncio.sleep(30.0)
                if not self._connected or not self._writer or self._writer.is_closing():
                    break
                if self._busy_by_ai or self._exec_lock.locked():
                    continue
                idle_s = time.monotonic() - max(self._last_rx_ts, self._last_tx_ts)
                if idle_s >= 40.0:
                    try:
                        # RFC-854 Telnet NOP keeps TCP & eNSP console bridge alive without printing anything
                        self._writer.write(bytes([IAC, NOP]))
                        await self._writer.drain()
                        self._last_tx_ts = time.monotonic()
                    except Exception:
                        # Socket died silently; mark disconnected so next operation auto-reconnects
                        self._connected = False
                        self.device.connected = False
                        break
        except asyncio.CancelledError:
            pass

    async def _connect_socket_and_wake(self, timeout: float = 10.0) -> bool:
        """Open TCP socket, start reader & keepalive, and wake the Huawei VRP Console (lock-free helper)."""
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.device.host, self.device.port),
                timeout=timeout,
            )
            sock = self._writer.get_extra_info("socket")
            if sock is not None:
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                except Exception:
                    pass
        except Exception as exc:
            self.device.connected = False
            self.device.last_error = f"连接失败 ({self.device.host}:{self.device.port}): {exc}"
            raise ConnectionError(self.device.last_error) from exc

        now = time.monotonic()
        self._connected = True
        self.device.connected = True
        self.device.last_error = None
        self._wait_buffer = ""
        self._current_view = ""
        self.device.current_view = ""
        self._pagination_disabled = False
        self._last_rx_ts = now
        self._last_tx_ts = now
        self._read_task = asyncio.create_task(self._read_loop())
        self._keepalive_task = asyncio.create_task(self._keepalive_loop())

        # Brief settle pause prevents eNSP's local Telnet bridge from swallowing the very first CR
        await asyncio.sleep(0.12)
        await self._write_raw("\r")
        got_prompt = await self._wait_for_initial_prompt(timeout=min(timeout, 8.0))
        if not got_prompt and self._connected:
            # Force-break any stuck partial input or stale ---- More ---- page and retry wakeup
            await self._write_raw("\x03\r")
            got_prompt = await self._wait_for_initial_prompt(timeout=3.0)
        return got_prompt

    async def connect(self, timeout: float = 10.0) -> None:
        if self._connected:
            return
        async with self._exec_lock:
            if self._connected:
                return
            await self._connect_socket_and_wake(timeout=timeout)
            await self._disable_pagination_locked()

    async def disconnect(self) -> None:
        self._connected = False
        self.device.connected = False
        self._busy_by_ai = False
        self.device.busy_by_ai = False
        for task_attr in ("_keepalive_task", "_read_task"):
            task = getattr(self, task_attr, None)
            if task:
                task.cancel()
                try:
                    await task
                except Exception:
                    pass
                setattr(self, task_attr, None)
        if self._writer:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
            self._writer = None
        self._reader = None

    async def _write_raw(self, text: str) -> None:
        if not self._connected or not self._writer or self._writer.is_closing():
            raise ConnectionError(f"设备 {self.device.name} 未连接")
        self._writer.write(text.encode("utf-8"))
        await self._writer.drain()
        self._last_tx_ts = time.monotonic()

    async def wakeup(self, force_reconnect: bool = False) -> bool:
        """Actively wake a sleepy eNSP console or transparently reconnect if the socket is frozen."""
        async with self._exec_lock:
            return await self._ensure_awake_locked(force_probe=True, force_reconnect=force_reconnect)

    async def _ensure_awake_locked(self, force_probe: bool = False, force_reconnect: bool = False) -> bool:
        """Must be called while holding self._exec_lock. Never re-acquires self._exec_lock."""
        if force_reconnect or not self._connected or not self._writer or self._writer.is_closing():
            await self.disconnect()
            await self._connect_socket_and_wake(timeout=10.0)
            await self._disable_pagination_locked()
            return bool(self._current_view)

        idle_rx = time.monotonic() - self._last_rx_ts
        needs_probe = force_probe or (not self._current_view) or (idle_rx >= 20.0)
        if not needs_probe:
            return True

        # Probe sleepy console with a single CR and check if we get a live prompt
        self._wait_buffer = ""
        self._data_event.clear()
        try:
            await self._write_raw("\r")
        except Exception:
            await self.disconnect()
            await self._connect_socket_and_wake(timeout=10.0)
            await self._disable_pagination_locked()
            return bool(self._current_view)

        got = await self._wait_for_initial_prompt(timeout=2.2)
        if got:
            return True

        # Second stage: try exiting stale ---- More ---- or Ctrl+C interrupt
        clean = strip_ansi(self._wait_buffer)
        if MORE_PROMPT_RE.search(clean[-120:]):
            await self._write_raw("q\r")
        else:
            await self._write_raw("\x03\r")
        got = await self._wait_for_initial_prompt(timeout=2.0)
        if got:
            return True

        # Final stage: eNSP serial socket is half-open/frozen -> transparent reconnect!
        await self.disconnect()
        await self._connect_socket_and_wake(timeout=10.0)
        await self._disable_pagination_locked()
        return bool(self._current_view)

    async def send_user_input(self, data: str) -> None:
        """Send manual keystrokes from xterm.js when AI is not holding the session."""
        if self._busy_by_ai:
            return
        await self._write_raw(data)

    async def _drain_stale(self, quiet_ms: float = 0.04) -> None:
        """Briefly drain any late-arriving bytes before starting a fresh command."""
        self._data_event.clear()
        try:
            await asyncio.wait_for(self._data_event.wait(), timeout=quiet_ms)
            await asyncio.sleep(0.02)
        except asyncio.TimeoutError:
            pass
        self._wait_buffer = ""
        self._data_event.clear()

    async def _wait_for_initial_prompt(self, timeout: float = 8.0) -> bool:
        """
        Wait for initial VRP prompt, transparently handling:
          - Standard S3700/S5700/AR2240 Console wakeup (<Huawei>) & Please Press ENTER
          - Stale ---- More ---- pagination left over from prior sessions
          - Huawei USG6000V firewall login (admin / Admin@123) and first-login password change prompt
        """
        start = time.monotonic()
        deadline = start + timeout
        sent_enter = 0
        auth_scan_pos = 0
        default_user = self.device.username or "admin"
        default_pass = self.device.password or "Admin@123"
        new_pass = self.device.password or "Admin@1234"
        login_attempts = 0

        while time.monotonic() < deadline and self._connected:
            clean = strip_ansi(self._wait_buffer)
            prompt = extract_active_prompt(clean)
            if prompt:
                self._current_view = prompt
                self.device.current_view = prompt
                return True

            if MORE_PROMPT_RE.search(clean[-120:]):
                self._wait_buffer = MORE_PROMPT_RE.sub("", self._wait_buffer)
                await self._write_raw("q\r")
                self._data_event.clear()
                await asyncio.sleep(0.12)
                continue

            unscanned = clean[auth_scan_pos:]
            tail_lines = [ln.strip() for ln in unscanned.splitlines() if ln.strip()]
            last_line = tail_lines[-1] if tail_lines else ""

            if AUTH_USER_RE.search(last_line) and login_attempts < 4:
                login_attempts += 1
                auth_scan_pos = len(clean)
                await self._write_raw(default_user + "\r")
                self._data_event.clear()
                await asyncio.sleep(0.2)
                continue

            if AUTH_NEW_PASS_RE.search(last_line) and login_attempts < 8:
                login_attempts += 1
                auth_scan_pos = len(clean)
                await self._write_raw(new_pass + "\r")
                self._data_event.clear()
                await asyncio.sleep(0.2)
                continue

            if AUTH_PASS_RE.search(last_line) and login_attempts < 6:
                login_attempts += 1
                auth_scan_pos = len(clean)
                # Try Admin@123 first, fallback to Admin@1234 on retry
                pw = default_pass if login_attempts <= 2 else new_pass
                await self._write_raw(pw + "\r")
                self._data_event.clear()
                await asyncio.sleep(0.25)
                continue

            if any(AUTH_CHANGE_PASS_YN_RE.search(ln) for ln in tail_lines) and login_attempts < 8:
                login_attempts += 1
                auth_scan_pos = len(clean)
                # Prefer skipping forced change ('n') if allowed, else device prompts Enter old password
                await self._write_raw("n\r")
                self._data_event.clear()
                await asyncio.sleep(0.25)
                continue

            if PRESS_ENTER_RE.search(unscanned):
                auth_scan_pos = len(clean)
                await self._write_raw("\r")
                self._data_event.clear()
                await asyncio.sleep(0.15)
                continue

            elapsed = time.monotonic() - start
            if sent_enter < 5 and elapsed > 0.75 * (sent_enter + 1):
                await self._write_raw("\x03\r" if sent_enter == 2 else "\r")
                sent_enter += 1
            self._data_event.clear()
            try:
                await asyncio.wait_for(self._data_event.wait(), timeout=0.3)
            except asyncio.TimeoutError:
                pass
        return False

    async def _disable_pagination_locked(self) -> None:
        if self._pagination_disabled or not self._connected:
            return
        try:
            # Suppress async syslog banners on console so they don't interleave with CLI prompts
            if self._current_view.startswith("<"):
                await self._execute_command_locked(
                    "undo terminal monitor", timeout=3.0, by_ai=False, expect_user_view=True, _skip_wakeup=True
                )
            res = await self._execute_command_locked(
                "screen-length 0 temporary", timeout=4.0, by_ai=False, _skip_wakeup=True
            )
            if not res.has_error:
                self._pagination_disabled = True
                return
            if self._current_view.startswith("<"):
                await self._execute_command_locked("system-view", timeout=4.0, by_ai=False, _skip_wakeup=True)
                await self._execute_command_locked("user-interface console 0", timeout=4.0, by_ai=False, _skip_wakeup=True)
                await self._execute_command_locked("screen-length 0", timeout=4.0, by_ai=False, _skip_wakeup=True)
                await self._execute_command_locked("return", timeout=4.0, by_ai=False, _skip_wakeup=True)
                self._pagination_disabled = True
        except Exception:
            pass

    async def execute_command(
        self,
        command: str,
        timeout: float = 15.0,
        auto_confirm: bool = False,
        by_ai: bool = True,
        expect_user_view: bool = False,
        cancel_event: asyncio.Event | None = None,
        _skip_wakeup: bool = False,
    ) -> CommandResult:
        """Execute a single CLI command and wait for the next VRP prompt."""
        async with self._exec_lock:
            return await self._execute_command_locked(
                command=command,
                timeout=timeout,
                auto_confirm=auto_confirm,
                by_ai=by_ai,
                expect_user_view=expect_user_view,
                cancel_event=cancel_event,
                _skip_wakeup=_skip_wakeup,
            )

    async def _execute_command_locked(
        self,
        command: str,
        timeout: float = 15.0,
        auto_confirm: bool = False,
        by_ai: bool = True,
        expect_user_view: bool = False,
        cancel_event: asyncio.Event | None = None,
        _skip_wakeup: bool = False,
    ) -> CommandResult:
        if True:
            if not self._connected:
                raise ConnectionError(f"设备 {self.device.name} 未连接")

            if by_ai:
                self._busy_by_ai = True
                self.device.busy_by_ai = True

            t0 = time.monotonic()
            cmd_clean = command.strip()
            try:
                # Auto-wake sleepy or idle eNSP console (and reconnect transparently if frozen)
                if not _skip_wakeup:
                    await self._ensure_awake_locked(force_probe=False, force_reconnect=False)

                await self._drain_stale()
                # Send single CR ('\r') — Huawei eNSP Console treats '\r\n' as two Enters!
                await self._write_raw(cmd_clean + "\r")

                deadline = time.monotonic() + timeout
                yn_handled = 0
                fn_handled = 0
                more_count = 0
                enter_wake_count = 0
                prompt_scan_pos = 0
                re_sent_after_wake = False

                while time.monotonic() < deadline and self._connected:
                    if cancel_event and cancel_event.is_set():
                        raise asyncio.CancelledError("用户停止执行")

                    clean = strip_ansi(self._wait_buffer)

                    # 0. Handle unexpected Console sleep prompt (Please Press ENTER) mid-command
                    if PRESS_ENTER_RE.search(clean[prompt_scan_pos:]) and enter_wake_count < 3:
                        enter_wake_count += 1
                        prompt_scan_pos = len(clean)
                        await self._write_raw("\r")
                        self._data_event.clear()
                        await asyncio.sleep(0.25)
                        if not re_sent_after_wake and cmd_clean:
                            re_sent_after_wake = True
                            await self._write_raw(cmd_clean + "\r")
                        continue

                    # 1. Handle pagination ---- More ----
                    if MORE_PROMPT_RE.search(clean[-120:]):
                        more_count += 1
                        if more_count < 250:
                            self._wait_buffer = MORE_PROMPT_RE.sub("", self._wait_buffer)
                            await self._write_raw(" ")
                            self._data_event.clear()
                            await asyncio.sleep(0.05)
                            continue

                    tail_lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
                    unscanned = clean[prompt_scan_pos:]
                    unscanned_lines = [
                        ln.strip()
                        for ln in unscanned.splitlines()
                        if ln.strip() and "%%" not in ln
                    ]

                    # 2. Handle interactive [Y/N] / (y/n)[n]: or filename prompt
                    # Search all newly arrived non-syslog lines so async Huawei syslog
                    # (e.g. %%01CFM/4/SAVE) never masks the filename prompt!
                    matched_yn = any(CONFIRM_YN_RE.search(ln) for ln in unscanned_lines)
                    matched_fn = any(FILENAME_PROMPT_RE.search(ln) for ln in unscanned_lines)

                    if matched_yn and yn_handled < 3:
                        if auto_confirm:
                            yn_handled += 1
                            prompt_scan_pos = len(clean)
                            await self._write_raw("y\r")
                            self._data_event.clear()
                            await asyncio.sleep(0.15)
                            continue
                        break

                    if matched_fn and fn_handled < 3:
                        if auto_confirm:
                            fn_handled += 1
                            prompt_scan_pos = len(clean)
                            await self._write_raw("\r")
                            self._data_event.clear()
                            await asyncio.sleep(0.15)
                            continue
                        break

                    # 3. Check true active VRP prompt at cursor end (not mid-stream banner!)
                    active_prompt = extract_active_prompt(clean)
                    if active_prompt:
                        if expect_user_view and not is_user_prompt(active_prompt):
                            pass
                        else:
                            # Ensure we received either command echo or multiple lines (avoid stale stray prompt)
                            cmd_token = cmd_clean.split()[0].lower() if cmd_clean else ""
                            has_echo_or_body = (
                                len(tail_lines) >= 2
                                or (cmd_token and cmd_token in clean.lower())
                                or (time.monotonic() - t0 > 0.4)
                            )
                            if has_echo_or_body:
                                self._current_view = active_prompt
                                self.device.current_view = active_prompt
                                break

                    self._data_event.clear()
                    try:
                        await asyncio.wait_for(self._data_event.wait(), timeout=0.2)
                    except asyncio.TimeoutError:
                        pass

                clean_out = strip_ansi(self._wait_buffer)
                has_err, err_msg = detect_vrp_error(clean_out)
                elapsed = int((time.monotonic() - t0) * 1000)

                return CommandResult(
                    device=self.device.name,
                    command=command,
                    raw_output=clean_out,
                    view_after=self._current_view,
                    has_error=has_err,
                    error_message=err_msg,
                    duration_ms=elapsed,
                )
            finally:
                if by_ai:
                    self._busy_by_ai = False
                    self.device.busy_by_ai = False

    async def ensure_user_view(self, by_ai: bool = True) -> None:
        if self._current_view.startswith("["):
            await self.execute_command("return", timeout=6.0, by_ai=by_ai, expect_user_view=True)

    async def get_current_configuration(self, by_ai: bool = True) -> str:
        await self.ensure_user_view(by_ai=by_ai)
        res = await self.execute_command(
            "display current-configuration",
            timeout=25.0,
            by_ai=by_ai,
            expect_user_view=True,
        )
        lines = res.raw_output.splitlines()
        if lines and "display current-configuration" in lines[0]:
            lines = lines[1:]
        while lines and is_vrp_prompt(lines[-1].strip()):
            lines = lines[:-1]
        return "\n".join(lines).strip()

    async def save_configuration(
        self,
        by_ai: bool = True,
        cancel_event: asyncio.Event | None = None,
    ) -> CommandResult:
        await self.ensure_user_view(by_ai=by_ai)
        return await self.execute_command(
            "save",
            timeout=25.0,
            auto_confirm=True,
            by_ai=by_ai,
            expect_user_view=True,
            cancel_event=cancel_event,
        )
