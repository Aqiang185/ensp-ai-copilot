from pathlib import Path

from app.config import SAMPLES_DIR
from app.core.topo_parser import parse_ensp_topo


def test_parse_enterprise_vlan_topo():
    xml = (SAMPLES_DIR / "enterprise_vlan.topo").read_text(encoding="utf-8")
    topo = parse_ensp_topo(xml, "enterprise_vlan.topo")

    assert topo.topo_name == "企业二层VLAN隔离实验"
    assert len(topo.devices) == 7
    assert len(topo.links) == 6

    cli_devs = [d for d in topo.devices if d.cli_capable]
    non_cli = [d for d in topo.devices if not d.cli_capable]
    assert {d.name for d in cli_devs} == {"LSW1", "LSW2"}
    assert len(non_cli) == 5

    by_name = {d.name: d for d in topo.devices}
    assert by_name["LSW1"].port == 2002
    assert by_name["LSW2"].port == 2003
    assert any("一楼" in a for a in by_name["LSW1"].annotations)
    assert any("二楼" in a for a in by_name["LSW2"].annotations)
    assert any("VLAN 10" in a for a in by_name["PC1"].annotations)
    assert any("VLAN 40" in a for a in by_name["PC5"].annotations)

    # Check uplink between LSW1 and LSW2
    uplinks = [
        l
        for l in topo.links
        if {l.src_device, l.dst_device} == {"LSW1", "LSW2"}
    ]
    assert len(uplinks) == 1
    assert uplinks[0].src_interface == "Ethernet0/0/5"
    assert uplinks[0].dst_interface == "Ethernet0/0/5"
