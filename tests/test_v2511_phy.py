"""HAL regressions for QuZ-68 LISTENER RF-awake invariant during AWDL
and 25 ms non-LLW AWDL RX reorder timeout.
"""
import unittest

import test_awdl_preview116_infra as p116
import test_awdl_preview91 as p91
import test_regressions as support
from test_offline import definition


class V2511PhyRegressions(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v2511_1_listener_keeps_device_awake_without_mac0_pm_during_heavy_awdl(self):
        extra_radio = r"""
int main() {
    ItlIwx d;
    d.com.sc_enabled_capa[IWX_UCODE_TLV_CAPA_DYNAMIC_QUOTA / 8] |=
        1U << (IWX_UCODE_TLV_CAPA_DYNAMIC_QUOTA % 8);
    for (unsigned ch : {149U, 153U, 157U, 161U}) {
        d.com.sc_ic.ic_channels[ch].ic_freq = uint16_t(5000 + ch * 5);
        d.com.sc_ic.ic_channels[ch].ic_flags = IEEE80211_CHAN_5GHZ | IEEE80211_CHAN_VHT80;
        d.com.sc_ic.ic_chan_active[ch / 8] |= uint8_t(1U << (ch % 8));
    }
    assert(d.startAWDLRadio(self) == 0);
    assert(d.awdlRadio.listener && d.awdlRadio.awake && d.awdlRadio.ready);
    assert(!d.commands.empty() && d.commands[0] == "awake");

    // Heavy cross-channel AWDL RX on Ch 149 (infra on Ch 48) must keep device awake
    // (flags=0) and must never toggle device power save or MAC 0 PM.
    d.commands.clear();
    d.awdlRadio.lastHeavyRXPayloadUS = clockUS;
    AirportAWDL::RadioState::GrantPolicy policy = {};
    policy.widthMHz = 80;
    assert(d.serviceAWDLChannel(149, clockUS + 200000, policy) == 0);
    assert(d.awdlRadio.awake && d.awdlRadio.dwell.running);
    for (const auto &cmd : d.commands)
        assert(cmd != "power-restore" && cmd != "awake");

    // Stop restores device power once via iwx_power_update_device.
    d.commands.clear();
    assert(d.stopAWDLRadio() == 0);
    assert(!d.awdlRadio.awake);
    bool restored = false;
    for (const auto &cmd : d.commands)
        if (cmd == "power-restore") restored = true;
    assert(restored);
    return 0;
}
"""
        self.compile_run(p91._build_radio_harness(extra_radio))

    def test_v2511_2_awdl_reorder_timeout_25ms_and_llw_8ms_preserved(self):
        extra = p116.INFRA_HELPERS + r"""
int main() {
    ItlIwx d;
    auto r0 = request(d, 0, 0, 300);
    auto r7 = request(d, 0, 7, 400);
    const unsigned b0 = start(d, r0);
    const unsigned b7 = start(d, r7);
    const uint64_t t0 = nowUS;

    auto awdlPkt = packet(d, r0, 301, 0xaa);
    auto llwPkt = packet(d, r7, 401, 0xbb);
    receive(d, awdlPkt.get(), b0, 301, 300);
    receive(d, llwPkt.get(), b7, 401, 400);
    assert(d.com.sc_rxba_data[b0].reorder_buf.reorder_timer->deadline == t0 + 25000ULL);
    assert(d.com.sc_rxba_data[b7].reorder_buf.reorder_timer->deadline == t0 + 8000ULL);

    fireReorderTimer(d.com.sc_rxba_data[b7].reorder_buf);
    fireReorderTimer(d.com.sc_rxba_data[b0].reorder_buf);
    assert((d.delivered == std::vector<uint16_t>{0xbb, 0xaa}));
    assert(awdlPkt->frees == 1 && llwPkt->frees == 1);
    assert(!d.clearAWDLBlockAck());
    return 0;
}
"""
        self.compile_run(p116._build_infra_ba_harness(extra))

    def test_v2511_3_source_invariants_no_mac0_pm_during_awdl_and_25ms_reorder(self):
        iwx_cpp = (support.ROOT / "itlwm/hal_iwx/ItlIwx.cpp").read_text()
        iwx_hpp = (support.ROOT / "itlwm/hal_iwx/ItlIwx.hpp").read_text()
        awdl_cpp = (support.ROOT / "itlwm/hal_iwx/ItlIwxAWDL.cpp").read_text()
        start_fn = definition("itlwm/hal_iwx/ItlIwxAWDL.cpp", "ItlIwx::startAWDLRadio")

        self.assertIn("IWX_POWER_TABLE_CMD", start_fn)
        self.assertNotIn("IWX_MAC_PM_POWER_TABLE", awdl_cpp)
        self.assertNotIn("IWX_POWER_FLAGS_POWER_MANAGEMENT_ENA_MSK", awdl_cpp)
        self.assertNotIn("updateAWDLInfraPowerSave", awdl_cpp)
        self.assertNotIn("AIRPORT_HAVE_AWDL_INFRA_PS", iwx_hpp)
        self.assertNotIn("AIRPORT_HAVE_AWDL_INFRA_PS", iwx_cpp)
        self.assertNotIn("40000ULL", iwx_cpp)


if __name__ == "__main__":
    unittest.main()
