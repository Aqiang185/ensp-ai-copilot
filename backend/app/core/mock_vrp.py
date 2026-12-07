from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field


@dataclass
class InterfaceState:
    name: str
    link_type: str | None = None  # access | trunk | hybrid
    default_vlan: int = 1
    trunk_vlans: set[int] = field(default_factory=lambda: {1})
    trunk_all: bool = False
    description: str = ""
    shutdown: bool = False
    up: bool = True


class MockHuaweiSwitch:
    """In-memory Huawei VRP S3700 switch state & Telnet CLI simulator."""

    def __init__(self, initial_sysname: str = "Huawei", active_ports: list[str] | None = None) -> None:
        self.sysname = initial_sysname
        self.vlans: set[int] = {1}
        self.interfaces: dict[str, InterfaceState] = {}
        active_set = set(active_ports or ["Ethernet0/0/1", "Ethernet0/0/2", "Ethernet0/0/3", "Ethernet0/0/5"])
        for idx in range(1, 23):
            name = f"Ethernet0/0/{idx}"
            self.interfaces[name] = InterfaceState(name=name, up=(name in active_set))
        for idx in range(1, 3):
            name = f"GigabitEthernet0/0/{idx}"
            self.interfaces[name] = InterfaceState(name=name, up=False)
        self.saved_config: str = ""
        self.screen_length_zero: bool = False

    def render_current_config(self) -> str:
        lines = [
            "#",
            f"sysname {self.sysname}",
            "#",
        ]
        extra_vlans = sorted(v for v in self.vlans if v != 1)
        if extra_vlans:
            lines.append("vlan batch " + " ".join(str(v) for v in extra_vlans))
            lines.append("#")
        lines.extend([
            "aaa",
            " local-user admin password simple admin",
            " local-user admin service-type http",
            "#",
            "interface Vlanif1",
            "#",
            "interface MEth0/0/1",
            "#",
        ])
        for name, iface in self.interfaces.items():
            lines.append(f"interface {name}")
            if iface.description:
                lines.append(f" description {iface.description}")
            if iface.link_type:
                lines.append(f" port link-type {iface.link_type}")
            if iface.link_type == "access" and iface.default_vlan != 1:
                lines.append(f" port default vlan {iface.default_vlan}")
            if iface.link_type == "trunk":
                if iface.trunk_all:
                    lines.append(" port trunk allow-pass vlan 2 to 4094")
                else:
                    vlans_str = " ".join(str(v) for v in sorted(iface.trunk_vlans))
                    lines.append(f" port trunk allow-pass vlan {vlans_str}")
            if iface.shutdown:
                lines.append(" shutdown")
            lines.append("#")
        lines.extend([
            "user-interface con 0",
            " screen-length 0" if self.screen_length_zero else " authentication-mode none",
            "user-interface vty 0 4",
            "#",
            "return",
        ])
        return "\r\n".join(lines)

    def render_display_vlan(self) -> str:
        lines = [
            f"The total number of vlans is : {len(self.vlans)}",
            "--------------------------------------------------------------------------------",
            "U: Up;         D: Down;         TG: Tagged;         UT: Untagged;",
            "VID  Type    Ports",
            "--------------------------------------------------------------------------------",
        ]
        for vid in sorted(self.vlans):
            ut_ports: list[str] = []
            tg_ports: list[str] = []
            for iface in self.interfaces.values():
                short = iface.name.replace("Ethernet", "Eth").replace("GigabitEthernet", "GE")
                state = "(U)" if iface.up and not iface.shutdown else "(D)"
                if iface.link_type == "access":
                    if iface.default_vlan == vid:
                        ut_ports.append(f"{short}{state}")
                elif iface.link_type == "trunk":
                    if vid == 1:
                        ut_ports.append(f"{short}{state}")
                    elif iface.trunk_all or vid in iface.trunk_vlans:
                        tg_ports.append(f"{short}{state}")
                else:
                    if vid == 1:
                        ut_ports.append(f"{short}{state}")
            ut_str = "  ".join(ut_ports[:6])
            lines.append(f"{vid:<4} common  UT:{ut_str}" if ut_str else f"{vid:<4} common")
            if tg_ports:
                lines.append(f"             TG:{'  '.join(tg_ports)}")
        lines.append("--------------------------------------------------------------------------------")
        return "\r\n".join(lines)

    def render_interface_brief(self) -> str:
        lines = [
            "Interface                   PHY   Protocol InUti OutUti   inErrors  outErrors",
        ]
        for iface in self.interfaces.values():
            phy = "down" if iface.shutdown else ("up" if iface.up else "down")
            lines.append(f"{iface.name:<27} {phy:<5} {phy:<8} 0%    0%       0         0")
        return "\r\n".join(lines)


class MockVrpTelnetServer:
    """Asyncio TCP/Telnet server simulating one Huawei VRP switch."""

    def __init__(self, host: str, port: int, switch: MockHuaweiSwitch) -> None:
        self.host = host
        self.port = port
        self.switch = switch
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        sock = self._server.sockets[0]
        self.port = sock.getsockname()[1]
        return self.port

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        view = "user"  # user | sys | iface | ui_con
        cur_iface: str | None = None
        awaiting_save_yn = False
        pagination_chunks: list[str] = []

        def prompt() -> str:
            if view == "user":
                return f"<{self.switch.sysname}>"
            if view == "sys":
                return f"[{self.switch.sysname}]"
            if view == "iface" and cur_iface:
                return f"[{self.switch.sysname}-{cur_iface}]"
            if view == "ui_con":
                return f"[{self.switch.sysname}-ui-console0]"
            return f"<{self.switch.sysname}>"

        async def send(text: str) -> None:
            writer.write(text.encode("utf-8"))
            await writer.drain()

        # Send standard Telnet negotiation header (WILL ECHO, WILL SGA)
        writer.write(bytes([255, 251, 1, 255, 251, 3]))
        await writer.drain()

        buf = ""
        try:
            while True:
                data = await reader.read(1024)
                if not data:
                    break
                # Strip client IAC responses
                cleaned = bytearray()
                i = 0
                while i < len(data):
                    if data[i] == 255:
                        i += 3
                    else:
                        cleaned.append(data[i])
                        i += 1
                chunk = cleaned.decode("utf-8", errors="ignore")

                # Handle pagination space keypress immediately
                if pagination_chunks and " " in chunk:
                    next_page = pagination_chunks.pop(0)
                    if pagination_chunks:
                        await send("\r\n" + next_page + "\r\n  ---- More ----")
                    else:
                        await send("\r\n" + next_page + "\r\n" + prompt())
                    continue

                buf += chunk
                while "\n" in buf or "\r" in buf:
                    m = re.search(r"\r\n|\r|\n", buf)
                    if not m:
                        break
                    line = buf[: m.start()].strip()
                    buf = buf[m.end() :]

                    # Echo line
                    await send(line + "\r\n")

                    if awaiting_save_yn:
                        awaiting_save_yn = False
                        if line.lower() in ("y", "yes"):
                            self.switch.saved_config = self.switch.render_current_config()
                            await send(
                                "Save the configuration successfully.\r\n" + prompt()
                            )
                        elif line.lower() in ("n", "no"):
                            await send("Configuration save cancelled.\r\n" + prompt())
                        else:
                            await send(
                                "Error: Invalid file name or Invalid extension ( *.cfg, *.zip ).\r\n"
                                + prompt()
                            )
                        continue

                    if not line:
                        await send(prompt())
                        continue

                    low = line.lower()

                    if low in ("screen-length 0 temporary", "screen-length 0"):
                        self.switch.screen_length_zero = True
                        await send("Info: The configuration takes effect on the current user terminal interface.\r\n" + prompt())
                        continue

                    if low in ("undo terminal monitor", "terminal monitor"):
                        await send("Info: Current terminal monitor is off.\r\n" + prompt())
                        continue

                    if low in ("return", "\x1a"):
                        view = "user"
                        cur_iface = None
                        await send(prompt())
                        continue

                    if low in ("quit", "q"):
                        if view in ("iface", "ui_con"):
                            view = "sys"
                            cur_iface = None
                        elif view == "sys":
                            view = "user"
                        await send(prompt())
                        continue

                    if low in ("system-view", "sys") and view == "user":
                        view = "sys"
                        await send("Enter system view, return user view with Ctrl+Z.\r\n" + prompt())
                        continue

                    if low == "save" and view == "user":
                        awaiting_save_yn = True
                        await send(
                            "The current configuration will be written to the device.\r\n"
                            "Are you sure to continue? [Y/N]:"
                        )
                        continue

                    if low.startswith("display current-configuration") or low == "dis cu":
                        cfg = self.switch.render_current_config()
                        if not self.switch.screen_length_zero:
                            all_lines = cfg.splitlines()
                            page_size = 18
                            pages = [
                                "\r\n".join(all_lines[j : j + page_size])
                                for j in range(0, len(all_lines), page_size)
                            ]
                            if len(pages) > 1:
                                pagination_chunks = pages[1:]
                                await send(pages[0] + "\r\n  ---- More ----")
                                continue
                        await send(cfg + "\r\n" + prompt())
                        continue

                    if low.startswith("display vlan") or low == "dis vlan":
                        await send(self.switch.render_display_vlan() + "\r\n" + prompt())
                        continue

                    if low.startswith("display interface brief") or low.startswith("dis int brief"):
                        await send(self.switch.render_interface_brief() + "\r\n" + prompt())
                        continue

                    if low.startswith("display mac-address"):
                        await send("MAC Address      VLAN/VSI   Learned-From   Type\r\n" + prompt())
                        continue

                    if low.startswith("ping "):
                        target = line.split()[-1]
                        await send(
                            f"  PING {target}: 56 data bytes, press CTRL_C to break\r\n"
                            f"    Reply from {target}: bytes=56 Sequence=1 ttl=255 time=2 ms\r\n"
                            f"    Reply from {target}: bytes=56 Sequence=2 ttl=255 time=1 ms\r\n"
                            f"  --- {target} ping statistics ---\r\n"
                            f"    2 packet(s) transmitted, 2 packet(s) received, 0.00% packet loss\r\n"
                            + prompt()
                        )
                        continue

                    if view == "sys":
                        if low.startswith("sysname "):
                            self.switch.sysname = line.split(None, 1)[1].strip()
                            await send(prompt())
                            continue
                        if low.startswith("vlan batch "):
                            tokens = line.split()[2:]
                            parsed_ok = True
                            i_tok = 0
                            while i_tok < len(tokens):
                                if i_tok + 2 < len(tokens) and tokens[i_tok + 1].lower() == "to":
                                    try:
                                        a, b = int(tokens[i_tok]), int(tokens[i_tok + 2])
                                        for v in range(a, b + 1):
                                            self.switch.vlans.add(v)
                                        i_tok += 3
                                        continue
                                    except ValueError:
                                        parsed_ok = False
                                        break
                                try:
                                    self.switch.vlans.add(int(tokens[i_tok]))
                                except ValueError:
                                    parsed_ok = False
                                    break
                                i_tok += 1
                            if parsed_ok:
                                await send(
                                    "Info: This operation may take a few seconds. Please wait for a moment...done.\r\n"
                                    + prompt()
                                )
                            else:
                                await send("Error: Wrong parameter found at '^' position.\r\n" + prompt())
                            continue
                        if low.startswith("undo vlan batch "):
                            for tok in line.split()[3:]:
                                if tok.isdigit():
                                    self.switch.vlans.discard(int(tok))
                            await send(
                                "Info: This operation may take a few seconds. Please wait for a moment...done.\r\n"
                                + prompt()
                            )
                            continue
                        if re.match(r"^vlan\s+\d+$", low):
                            vid = int(low.split()[1])
                            self.switch.vlans.add(vid)
                            await send(prompt())
                            continue
                        if low.startswith("user-interface con"):
                            view = "ui_con"
                            await send(prompt())
                            continue
                        if low.startswith("interface ") or low.startswith("int "):
                            raw_if = line.split(None, 1)[1].strip()
                            # Normalize abbreviations like Eth0/0/1 or e0/0/1
                            norm_if = re.sub(r"^(eth|e)(?=\d)", "Ethernet", raw_if, flags=re.IGNORECASE)
                            norm_if = re.sub(r"^(ge|g)(?=\d)", "GigabitEthernet", norm_if, flags=re.IGNORECASE)
                            matched = None
                            for k in self.switch.interfaces:
                                if k.lower() == norm_if.lower():
                                    matched = k
                                    break
                            if matched:
                                view = "iface"
                                cur_iface = matched
                                await send(prompt())
                            else:
                                await send("Error: Wrong parameter found at '^' position.\r\n" + prompt())
                            continue

                    if view == "iface" and cur_iface:
                        iface = self.switch.interfaces[cur_iface]
                        if low in ("port link-type access", "port link-type trunk", "port link-type hybrid"):
                            iface.link_type = low.split()[-1]
                            await send(prompt())
                            continue
                        if re.match(r"^port default vlan\s+\d+$", low):
                            if iface.link_type != "access":
                                await send("Error: Please configure the link-type as access first.\r\n" + prompt())
                                continue
                            vid = int(low.split()[-1])
                            if vid not in self.switch.vlans:
                                await send(f"Error: The VLAN {vid} does not exist.\r\n" + prompt())
                                continue
                            iface.default_vlan = vid
                            await send(prompt())
                            continue
                        if low.startswith("port trunk allow-pass vlan "):
                            if iface.link_type != "trunk":
                                await send("Error: Please configure the link-type as trunk first.\r\n" + prompt())
                                continue
                            rest = low.replace("port trunk allow-pass vlan ", "").strip()
                            if rest == "all":
                                iface.trunk_all = True
                            else:
                                for tok in rest.split():
                                    if tok.isdigit():
                                        iface.trunk_vlans.add(int(tok))
                            await send(prompt())
                            continue
                        if low.startswith("description "):
                            iface.description = line.split(None, 1)[1].strip()
                            await send(prompt())
                            continue
                        if low == "shutdown":
                            iface.shutdown = True
                            await send(prompt())
                            continue
                        if low == "undo shutdown":
                            iface.shutdown = False
                            await send(prompt())
                            continue

                    await send("Error: Unrecognized command found at '^' position.\r\n" + prompt())
        except Exception:
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass


class MockLabManager:
    """Starts/stops a local Mock eNSP lab (LSW1 + LSW2) for instant zero-dependency testing."""

    def __init__(self) -> None:
        self.servers: dict[str, MockVrpTelnetServer] = {}

    @property
    def running(self) -> bool:
        return bool(self.servers)

    async def start_enterprise_vlan_lab(self) -> dict[str, int]:
        await self.stop()
        sw1 = MockHuaweiSwitch("Huawei", active_ports=["Ethernet0/0/1", "Ethernet0/0/2", "Ethernet0/0/3", "Ethernet0/0/5"])
        sw2 = MockHuaweiSwitch("Huawei", active_ports=["Ethernet0/0/1", "Ethernet0/0/2", "Ethernet0/0/5"])

        ports: dict[str, int] = {}
        for name, desired_port, sw in [("LSW1", 2002, sw1), ("LSW2", 2003, sw2)]:
            try:
                srv = MockVrpTelnetServer("127.0.0.1", desired_port, sw)
                actual_port = await srv.start()
            except OSError:
                srv = MockVrpTelnetServer("127.0.0.1", 0, sw)
                actual_port = await srv.start()
            self.servers[name] = srv
            ports[name] = actual_port
        return ports

    async def stop(self) -> None:
        for srv in list(self.servers.values()):
            await srv.stop()
        self.servers.clear()


mock_lab_manager = MockLabManager()
