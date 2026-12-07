"""HAL regressions for idle-en1 MAC 0 power save during heavy AWDL
and 25 ms non-LLW AWDL RX reorder timeout.
"""
import unittest

import test_awdl_preview116_infra as p116
import test_regressions as support
from test_offline import definition


def _build_infra_ps_harness(main_body):
    awdl_cpp = "itlwm/hal_iwx/ItlIwxAWDL.cpp"
    iwx_cpp = "itlwm/hal_iwx/ItlIwx.cpp"
    routines = [
        definition(awdl_cpp, "ItlIwx::noteInfraDataActivity"),
        definition(awdl_cpp, "ItlIwx::infraTrafficBusy"),
        definition(awdl_cpp, "ItlIwx::updateAWDLInfraPowerSave"),
        definition(iwx_cpp, "ItlIwx::iwx_power_build_cmd"),
        definition(iwx_cpp, "ItlIwx::iwx_power_mac_update_mode"),
    ]
    return (
        """
#define AIRPORT_WCL 1
#define AIRPORT_HAVE_AWDL_INFRA_PS 1
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>
#include <sys/time.h>

#define htole16(x) uint16_t(x)
#define htole32(x) uint32_t(x)
#define le16toh(x) uint16_t(x)
#define le32toh(x) uint32_t(x)
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define roundup(x, y) ((((x) + ((y) - 1)) / (y)) * (y))

#define IWX_POWER_TABLE_CMD 0x77
#define IWX_MAC_PM_POWER_TABLE 0xa9
#define IWX_DEVICE_POWER_FLAGS_POWER_SAVE_ENA_MSK (1 << 0)
#define IWX_POWER_FLAGS_POWER_SAVE_ENA_MSK (1 << 0)
#define IWX_POWER_FLAGS_POWER_MANAGEMENT_ENA_MSK (1 << 1)
#define IWX_POWER_KEEP_ALIVE_PERIOD_SEC 25
#define IWX_FLAG_BINDING_ACTIVE (1 << 2)
#define IWX_FLAG_MAC_ACTIVE (1 << 3)
#define IWX_FW_CMD_ID_AND_COLOR(id, color) (((color) << 8) | (id))
#define IEEE80211_M_STA 1
#define IEEE80211_M_MONITOR 2
#define IEEE80211_S_RUN 4
#define IEEE80211_S_SCAN 1
#define IEEE80211_CHAN_MAX 255

struct iwx_device_power_cmd {
    uint16_t flags;
    uint16_t reserved;
};

struct iwx_mac_power_cmd {
    uint32_t id_and_color;
    uint16_t flags;
    uint16_t keep_alive_seconds;
    uint32_t rx_data_timeout;
    uint32_t tx_data_timeout;
    uint32_t rx_data_timeout_uapsd;
    uint32_t tx_data_timeout_uapsd;
    uint8_t lprx_rssi_threshold;
    uint8_t skip_dtim_periods;
    uint16_t snooze_interval;
    uint16_t snooze_window;
    uint8_t snooze_step;
    uint8_t qndp_tid;
    uint8_t uapsd_ac_flags;
    uint8_t uapsd_max_sp;
    uint8_t heavy_tx_thld_packets;
    uint8_t heavy_rx_thld_packets;
    uint8_t heavy_tx_thld_percentage;
    uint8_t heavy_rx_thld_percentage;
    uint8_t limited_ps_threshold;
    uint8_t reserved;
};

struct ieee80211_channel { uint16_t ic_freq; uint32_t ic_flags; };
struct ieee80211_node { uint16_t ni_intval; uint8_t ni_dtimperiod; };
struct iwx_phy_ctxt { ieee80211_channel *channel; };
struct iwx_node {
    ieee80211_node in_ni;
    iwx_phy_ctxt *in_phyctxt;
    uint16_t in_id;
    uint16_t in_color;
};

struct ieee80211com {
    int ic_opmode;
    int ic_state;
    ieee80211_node *ic_bss;
    ieee80211_channel ic_channels[IEEE80211_CHAN_MAX + 1];
};

struct iwx_softc {
    ieee80211com sc_ic;
    int ns_nstate;
    uint32_t sc_flags;
};

static uint64_t gNowUS = 10000000ULL;
static uint64_t awdlRadioNow() { return gNowUS; }

#include "AirportItlwm/AWDL/RadioState.hpp"

struct WorkLoop {
    bool gated = true;
    bool inGate() const { return gated; }
};

struct RecordedCmd {
    unsigned id;
    uint16_t devFlags;
    iwx_mac_power_cmd macCmd;
};

struct ItlIwx {
    iwx_softc com = {};
    iwx_node bss = {};
    iwx_phy_ctxt infraPhy = {};
    WorkLoop loop = {};
    uint64_t dmaEpoch = 1;
    AirportAWDL::RadioState awdlRadio = {};
    struct {
        bool active;
        uint64_t transitions;
        uint64_t errors;
        uint64_t disabledEpoch;
        uint64_t lastHeavyAWDLUS;
        uint64_t sameChannelSinceUS;
        uint64_t windowStartUS;
        uint32_t windowPackets;
        uint32_t windowBytes;
        uint64_t busyUntilUS;
    } awdlInfraPS = {};

    std::vector<RecordedCmd> cmds;
    std::vector<int> beaconAbortCalls;
    int nextDevPowerError = 0;
    int nextMacPowerError = 0;
    bool resetDuringMacPower = false;

    ItlIwx() {
        bss.in_ni.ni_intval = 100;
        bss.in_ni.ni_dtimperiod = 2;
        bss.in_id = 0;
        bss.in_color = 3;
        infraPhy.channel = &com.sc_ic.ic_channels[48];
        bss.in_phyctxt = &infraPhy;
        com.sc_ic.ic_opmode = IEEE80211_M_STA;
        com.sc_ic.ic_state = IEEE80211_S_RUN;
        com.ns_nstate = IEEE80211_S_RUN;
        com.sc_flags = IWX_FLAG_BINDING_ACTIVE | IWX_FLAG_MAC_ACTIVE;
        com.sc_ic.ic_bss = &bss.in_ni;
        awdlRadio.listener = true;
        awdlRadio.ready = true;
        awdlRadio.binding = true;
        awdlRadio.awake = true;
        awdlRadio.channel = 149;
    }

    WorkLoop *getMainWorkLoop() { return &loop; }

    int iwx_power_update_device(iwx_softc *) {
        iwx_device_power_cmd cmd = {};
        cmd.flags = IWX_DEVICE_POWER_FLAGS_POWER_SAVE_ENA_MSK;
        cmds.push_back({IWX_POWER_TABLE_CMD, cmd.flags, {}});
        int err = nextDevPowerError;
        nextDevPowerError = 0;
        return err;
    }

    int iwx_update_beacon_abort(iwx_softc *, iwx_node *, int enable) {
        beaconAbortCalls.push_back(enable);
        return 0;
    }

    int iwx_send_cmd_pdu(iwx_softc *, unsigned id, unsigned, size_t size, const void *data) {
        if (id == IWX_POWER_TABLE_CMD) {
            assert(size == sizeof(iwx_device_power_cmd));
            auto *c = static_cast<const iwx_device_power_cmd *>(data);
            cmds.push_back({id, c->flags, {}});
            return 0;
        }
        assert(id == IWX_MAC_PM_POWER_TABLE && size == sizeof(iwx_mac_power_cmd));
        iwx_mac_power_cmd mc = {};
        memcpy(&mc, data, sizeof(mc));
        cmds.push_back({id, 0, mc});
        if (resetDuringMacPower) {
            resetDuringMacPower = false;
            ++dmaEpoch;
            return ENXIO;
        }
        int err = nextMacPowerError;
        nextMacPowerError = 0;
        return err;
    }

    void iwx_power_build_cmd(struct iwx_softc *, struct iwx_node *, struct iwx_mac_power_cmd *);
    int iwx_power_mac_update_mode(struct iwx_softc *, struct iwx_node *);
    void noteInfraDataActivity(size_t bytes, uint64_t nowUS);
    bool infraTrafficBusy(uint64_t nowUS) const;
    int updateAWDLInfraPowerSave(bool forceDisable = false, bool skipDevicePower = false);
};
"""
        + "\n".join(routines)
        + "\n"
        + main_body
    )


class V2511PhyRegressions(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v2511_1_idle_infra_mac0_ps_enter_exit_and_hysteresis(self):
        main_body = r"""
int main() {
    ItlIwx d;

    // 1. Without heavy AWDL traffic, MAC 0 stays in CAM with zero HCMDs.
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(!d.awdlInfraPS.active && d.awdlInfraPS.transitions == 0 && d.cmds.empty());

    // 2. Light background en1 unicast traffic (5 pkts, 1 KB) does NOT block PS.
    for (int i = 0; i < 5; ++i) d.noteInfraDataActivity(200, gNowUS);
    assert(!d.infraTrafficBusy(gNowUS));

    // 3. Heavy AWDL RX on Ch 149 (en1 on Ch 48) enters MAC 0 PS cleanly.
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active && d.awdlInfraPS.transitions == 1 && d.awdlInfraPS.errors == 0);
    assert(d.cmds.size() == 2);
    assert(d.cmds[0].id == IWX_POWER_TABLE_CMD &&
           d.cmds[0].devFlags == IWX_DEVICE_POWER_FLAGS_POWER_SAVE_ENA_MSK);
    assert(d.cmds[1].id == IWX_MAC_PM_POWER_TABLE);
    assert(d.cmds[1].macCmd.id_and_color == IWX_FW_CMD_ID_AND_COLOR(0, 3));
    assert(d.cmds[1].macCmd.flags ==
           (IWX_POWER_FLAGS_POWER_SAVE_ENA_MSK | IWX_POWER_FLAGS_POWER_MANAGEMENT_ENA_MSK));
    assert(d.cmds[1].macCmd.keep_alive_seconds == 25);
    assert(d.cmds[1].macCmd.rx_data_timeout == 20000U);
    assert(d.cmds[1].macCmd.tx_data_timeout == 20000U);
    assert(d.cmds[1].macCmd.skip_dtim_periods == 0 && d.cmds[1].macCmd.snooze_interval == 0 &&
           d.cmds[1].macCmd.uapsd_ac_flags == 0);

    // 4. Repeated ticks in same state issue zero redundant HCMDs.
    d.cmds.clear();
    gNowUS += 50000ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active && d.cmds.empty());

    // 5. Brief 131 ms Ch 48 infra slot inside Ch 149 AirDrop schedule does NOT bounce PS.
    d.awdlRadio.channel = 48;
    gNowUS += 131000ULL;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active && d.cmds.empty());
    d.awdlRadio.channel = 149;
    gNowUS += 50000ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active && d.cmds.empty());

    // 6. Sustained same-channel (>= 1 s on Ch 48) restores CAM + awake.
    d.awdlRadio.channel = 48;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active);
    gNowUS += 1000000ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(!d.awdlInfraPS.active && d.awdlInfraPS.transitions == 2);
    assert(d.cmds.size() == 2);
    assert(d.cmds[0].id == IWX_MAC_PM_POWER_TABLE &&
           d.cmds[0].macCmd.flags == IWX_POWER_FLAGS_POWER_SAVE_ENA_MSK &&
           d.cmds[0].macCmd.rx_data_timeout == 0 && d.cmds[0].macCmd.tx_data_timeout == 0);
    assert(d.cmds[1].id == IWX_POWER_TABLE_CMD && d.cmds[1].devFlags == 0);

    // Same-channel never enters PS from CAM.
    d.cmds.clear();
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(!d.awdlInfraPS.active && d.cmds.empty());

    // 7. Return to Ch 149 -> re-enters PS; en1 bulk burst immediately restores CAM for 2 s.
    d.awdlRadio.channel = 149;
    gNowUS += 50000ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active);
    d.cmds.clear();

    for (int i = 0; i < 12; ++i) d.noteInfraDataActivity(1500, gNowUS);
    assert(d.infraTrafficBusy(gNowUS));
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(!d.awdlInfraPS.active && d.cmds.size() == 2);
    assert(d.cmds[0].id == IWX_MAC_PM_POWER_TABLE &&
           d.cmds[0].macCmd.flags == IWX_POWER_FLAGS_POWER_SAVE_ENA_MSK);
    assert(d.cmds[1].id == IWX_POWER_TABLE_CMD && d.cmds[1].devFlags == 0);

    // Still held in CAM before 2 s expires.
    d.cmds.clear();
    gNowUS += 1999999ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(!d.awdlInfraPS.active && d.cmds.empty());

    // After 2 s hold-off expires, re-enters PS.
    gNowUS += 1ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active && d.cmds.size() == 2);

    // 8. infraRealtimeActive immediately restores CAM.
    d.cmds.clear();
    d.awdlRadio.infraRealtimeActive = true;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(!d.awdlInfraPS.active && d.cmds.size() == 2);
    d.awdlRadio.infraRealtimeActive = false;

    // 9. Heavy AWDL idle hysteresis: stays in PS < 2 s, restores CAM at >= 2 s.
    gNowUS += 10000ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active);
    d.cmds.clear();
    gNowUS += 1500000ULL;
    assert(!d.awdlRadio.heavyReceiveActive(gNowUS));
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active && d.cmds.empty());
    gNowUS += 500000ULL;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(!d.awdlInfraPS.active && d.cmds.size() == 2);

    // 10. stopAWDLRadio path (forceDisable=true, skipDevicePower=true) restores MAC 0 CAM only.
    gNowUS += 10000ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(d.awdlInfraPS.active);
    d.cmds.clear();
    assert(d.updateAWDLInfraPowerSave(true, true) == 0);
    assert(!d.awdlInfraPS.active && d.cmds.size() == 1);
    assert(d.cmds[0].id == IWX_MAC_PM_POWER_TABLE &&
           d.cmds[0].macCmd.flags == IWX_POWER_FLAGS_POWER_SAVE_ENA_MSK);

    // 11. Firmware error on IWX_MAC_PM_POWER_TABLE does not fault AWDL, rolls back awake, and latches disabledEpoch.
    d.cmds.clear();
    d.nextMacPowerError = EIO;
    gNowUS += 10000ULL;
    d.awdlRadio.lastHeavyRXPayloadUS = gNowUS;
    assert(d.updateAWDLInfraPowerSave() == EIO);
    assert(!d.awdlInfraPS.active && !d.awdlRadio.fault);
    assert(d.awdlInfraPS.errors == 1 && d.awdlInfraPS.disabledEpoch == d.dmaEpoch);
    assert(d.cmds.size() == 3);
    assert(d.cmds[0].id == IWX_POWER_TABLE_CMD &&
           d.cmds[0].devFlags == IWX_DEVICE_POWER_FLAGS_POWER_SAVE_ENA_MSK);
    assert(d.cmds[1].id == IWX_MAC_PM_POWER_TABLE);
    assert(d.cmds[2].id == IWX_POWER_TABLE_CMD && d.cmds[2].devFlags == 0);

    // Subsequent ticks in same epoch do not retry.
    d.cmds.clear();
    assert(d.updateAWDLInfraPowerSave() == 0 && d.cmds.empty());

    // After a new DMA epoch, PS works again and en1 leaving RUN clears active without HCMD.
    ++d.dmaEpoch;
    assert(d.updateAWDLInfraPowerSave() == 0 && d.awdlInfraPS.active);
    d.cmds.clear();
    d.com.sc_ic.ic_state = IEEE80211_S_SCAN;
    assert(d.updateAWDLInfraPowerSave() == 0);
    assert(!d.awdlInfraPS.active && d.cmds.empty());

    return 0;
}
"""
        self.compile_run(_build_infra_ps_harness(main_body))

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

    def test_v2511_3_source_wiring_invariants(self):
        iwx_cpp = (support.ROOT / "itlwm/hal_iwx/ItlIwx.cpp").read_text()
        awdl_cpp = (support.ROOT / "itlwm/hal_iwx/ItlIwxAWDL.cpp").read_text()

        self.assertIn('number("InfraPowerSaveActive"', iwx_cpp)
        self.assertIn('number("InfraPowerSaveTransitions"', iwx_cpp)
        self.assertIn('number("InfraPowerSaveErrors"', iwx_cpp)
        self.assertIn("noteInfraDataActivity(", iwx_cpp)
        self.assertIn("if (awdlInfraPS.active)", iwx_cpp)
        self.assertIn("updateAWDLInfraPowerSave(true, true)", awdl_cpp)
        self.assertIn("updateAWDLInfraPowerSave(false)", awdl_cpp)
        self.assertNotIn("40000ULL", iwx_cpp)


if __name__ == "__main__":
    unittest.main()
