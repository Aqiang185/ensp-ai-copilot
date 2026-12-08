import pytest

from app.core.mock_vrp import MockHuaweiSwitch, MockVrpTelnetServer
from app.core.vrp_session import VrpTelnetSession
from app.schemas import DeviceInfo


@pytest.mark.asyncio
async def test_vrp_session_full_vlan_config_and_safe_save():
    sw = MockHuaweiSwitch("Huawei")
    srv = MockVrpTelnetServer("127.0.0.1", 0, sw)
    port = await srv.start()

    dev = DeviceInfo(id="lsw1", name="LSW1", model="S3700", host="127.0.0.1", port=port)
    sess = VrpTelnetSession(dev)

    try:
        await sess.connect()
        assert sess.connected is True
        assert sess.current_view == "<Huawei>"

        # Configure VLANs and interfaces
        cmds = [
            "system-view",
            "vlan batch 10 20",
            "interface Ethernet0/0/1",
            "port link-type access",
            "port default vlan 10",
            "quit",
            "interface Ethernet0/0/2",
            "port link-type access",
            "port default vlan 10",
            "quit",
            "interface Ethernet0/0/3",
            "port link-type access",
            "port default vlan 20",
            "quit",
            "interface Ethernet0/0/5",
            "port link-type trunk",
            "port trunk allow-pass vlan all",
            "quit",
            "return",
        ]
        for c in cmds:
            res = await sess.execute_command(c)
            assert not res.has_error, f"Command {c} failed: {res.raw_output}"

        # Verify safe save handles [Y/N] cleanly without Invalid file name error
        save_res = await sess.save_configuration()
        assert not save_res.has_error
        assert "Save the configuration successfully" in save_res.raw_output
        assert "Invalid file name" not in save_res.raw_output
        assert "vlan batch 10 20" in sw.saved_config

        # Verify subsequent display command works right after save
        vlan_res = await sess.execute_command("display vlan")
        assert not vlan_res.has_error
        assert "Eth0/0/1(U)" in vlan_res.raw_output
        assert "TG:Eth0/0/5(U)" in vlan_res.raw_output

        # Verify error detection on invalid VLAN assignment
        await sess.execute_command("system-view")
        await sess.execute_command("interface Ethernet0/0/4")
        await sess.execute_command("port link-type access")
        err_res = await sess.execute_command("port default vlan 99")
        assert err_res.has_error is True
        assert "does not exist" in (err_res.error_message or "")
    finally:
        await sess.disconnect()
        await srv.stop()


@pytest.mark.asyncio
async def test_vrp_session_handles_pagination_more():
    sw = MockHuaweiSwitch("Huawei")
    srv = MockVrpTelnetServer("127.0.0.1", 0, sw)
    port = await srv.start()
    dev = DeviceInfo(id="lsw_page", name="LSW_PAGE", model="S3700", host="127.0.0.1", port=port)
    sess = VrpTelnetSession(dev)
    try:
        await sess.connect()
        # Force pagination back on in simulator to verify defensive '---- More ----' handling
        sw.screen_length_zero = False
        cfg = await sess.get_current_configuration()
        assert "interface Ethernet0/0/22" in cfg
        assert "user-interface vty 0 4" in cfg
        assert "More" not in cfg
    finally:
        await sess.disconnect()
        await srv.stop()


def test_vrp_prompt_excludes_ar_version_banner_and_matches_yn():
    from app.core.vrp_session import CONFIRM_YN_RE, extract_active_prompt, is_sys_prompt, is_vrp_prompt

    # Huawei AR2240 config starts with [V200R003C00]\n — must NOT be mistaken for a prompt
    assert is_sys_prompt("[V200R003C00]") is False
    assert is_vrp_prompt("[V200R003C00]") is False
    assert extract_active_prompt("display current-configuration\n[V200R003C00]\n") == ""
    assert extract_active_prompt("display current-configuration\n[V200R003C00]") == ""
    assert extract_active_prompt("return\n<Huawei>") == "<Huawei>"
    assert extract_active_prompt("return\n<根桥>") == "<根桥>"
    assert extract_active_prompt("[Huawei-GigabitEthernet0/0/0]") == "[Huawei-GigabitEthernet0/0/0]"

    # Real Huawei save prompts (S5700/S3700 + AR2240)
    from app.core.vrp_session import FILENAME_PROMPT_RE
    assert CONFIRM_YN_RE.search("Are you sure to continue? (y/n)[n]:") is not None
    assert CONFIRM_YN_RE.search("Are you sure to continue?[Y/N]") is not None
    assert FILENAME_PROMPT_RE.search("Info: Please input the file name ( *.cfg, *.zip ) [vrpcfg.zip]:") is not None


def test_snapshot_sanitizes_windows_illegal_colon():
    from app.core.safety import get_snapshot, list_snapshots, save_config_snapshot

    meta = save_config_snapshot("dev-x", "LSW6(S3700:2002)", "#\nsysname Huawei\nreturn", label="test")
    assert ":" not in meta.id
    loaded = get_snapshot(meta.id)
    assert loaded is not None
    assert loaded.device_name == "LSW6(S3700:2002)"
    listed = list_snapshots("LSW6(S3700:2002)")
    assert any(s.id == meta.id for s in listed)


@pytest.mark.asyncio
async def test_vrp_sleepy_console_auto_wakeup_and_reconnect():
    import asyncio

    conn_count = 0
    freeze_first_conn = False

    async def sleepy_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        nonlocal conn_count
        conn_count += 1
        my_id = conn_count
        cr_seen = 0
        try:
            while True:
                data = await reader.read(1024)
                if not data:
                    break
                if my_id == 1 and freeze_first_conn:
                    # Simulate a frozen/half-open eNSP serial socket that swallows bytes silently
                    continue
                text = data.decode("utf-8", errors="ignore")
                if "\r" in text or "\n" in text:
                    cr_seen += 1
                    if my_id == 1 and cr_seen == 1:
                        # First CR wakes sleepy console to "Please Press ENTER."
                        writer.write(b"\r\nUser interface con0 is available\r\n\r\nPlease Press ENTER.")
                    elif "display clock" in text:
                        writer.write(b"\r\n2026-12-08 09:45:00\r\n<SleepySW>")
                    else:
                        writer.write(b"\r\n<SleepySW>")
                    await writer.drain()
        except Exception:
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    srv = await asyncio.start_server(sleepy_handler, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    dev = DeviceInfo(id="sleepy-1", name="SleepySW", model="S5700", host="127.0.0.1", port=port)
    sess = VrpTelnetSession(dev)
    try:
        # 1. Connect handles "Please Press ENTER." automatically without hanging
        await sess.connect(timeout=6.0)
        assert sess.connected is True
        assert sess.current_view == "<SleepySW>"

        # 2. Simulate long idle (>20s) + frozen socket on conn #1 -> execute_command auto-reconnects!
        freeze_first_conn = True
        sess._last_rx_ts -= 30.0
        res = await sess.execute_command("display clock", timeout=8.0, expect_user_view=True)
        assert conn_count >= 2
        assert "2026-12-08" in res.raw_output
        assert sess.current_view == "<SleepySW>"
    finally:
        await sess.disconnect()
        srv.close()
        await srv.wait_closed()
