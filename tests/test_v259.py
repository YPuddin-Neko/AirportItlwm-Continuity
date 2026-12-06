# SPDX-License-Identifier: GPL-2.0-or-later
import unittest

import test_awdl_preview112 as p112
import test_regressions as support
from test_offline import definition


class V259AWDLAndWCLTests(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v259_light_rx_ack_bypasses_txba_setup_and_retire(self):
        main_body = r"""
int main() {
    const uint8_t peerAddr[] = {2, 0, 0, 0, 0, 9};

    auto setupPeerWindow = [&](AirportItlwmAWDLInterface &i) {
        dataPeer(i, peerAddr);
        i.device.awdlRadio.listener = true;
        i.device.loop.gated = true;
        i.nextActionUS = i.nextMIFUS = clockUS + 10000000ULL;
        i.tick();
        assert(i.device.awdlTxWindowOpen());
    };

    // 1. Both drainPendingData() and tick() allow small (< 512 B) unicast frames through
    //    during Asking, Enabling, and Retiring when heavy RX was recently active and TX is light.
    for (int useTick : {0, 1}) {
        for (auto phase : {TXBlockAckQueue::Asking, TXBlockAckQueue::Enabling, TXBlockAckQueue::Retiring}) {
            for (uint64_t rxAgeUS : {50000ULL, 1500000ULL}) {
                clockUS = 10000000;
                AirportItlwmAWDLInterface i;
                setupPeerWindow(i);
                auto &tx = i.device.awdlRadio.blockAckTX;
                tx.configured = true;
                tx.phase = phase;
                tx.queue = 3;
                tx.window = 64;
                tx.cookie = 41;
                tx.epoch = i.device.dmaEpoch;
                tx.attempts = 0;
                tx.nextAskUS = clockUS;
                tx.managementToken = 0;
                tx.lastHeavyDataUS = 0;
                copyAddress(tx.peer, peerAddr);
                i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - rxAgeUS;

                i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 132, 0xaa));
                if (useTick) i.tick();
                else i.drainPendingData();
                assert(i.device.data == 1 && i.pendingCount == 0);

                // Heavy (>= 512 B) frames remain held for TXBA whenever ADDBA is active
                // (Enabling/Retiring always; Asking when deferReceiveProbe is inactive).
                i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 1200, 0xbb));
                if (useTick) i.tick();
                else i.drainPendingData();
                const bool expectHeavyHeld =
                    phase != TXBlockAckQueue::Asking || rxAgeUS >= 300000ULL;
                if (expectHeavyHeld) {
                    assert(i.device.data == 1 && i.pendingCount == 1);
                } else {
                    assert(i.device.data == 2 && i.pendingCount == 0);
                }

                i.drain();
            }
        }
    }

    // 2. Active heavy TX disables the light-RX bypass during Enabling/Retiring/Asking.
    for (auto phase : {TXBlockAckQueue::Asking, TXBlockAckQueue::Enabling, TXBlockAckQueue::Retiring}) {
        clockUS = 10000000;
        AirportItlwmAWDLInterface i;
        setupPeerWindow(i);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = phase;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 42;
        tx.epoch = i.device.dmaEpoch;
        tx.attempts = 0;
        tx.nextAskUS = clockUS;
        tx.lastHeavyDataUS = clockUS - 50000ULL;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;

        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 132, 0xcc));
        i.drainPendingData();
        assert(i.device.data == 0 && i.pendingCount == 1);
        i.drain();
    }

    // 3. Stale (> 5 s) or absent heavy RX keeps small frames held during Enabling/Retiring.
    for (uint64_t rxTimestamp : {0ULL, 10000000ULL - 5000001ULL}) {
        clockUS = 10000000;
        AirportItlwmAWDLInterface i;
        setupPeerWindow(i);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Retiring;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 43;
        tx.epoch = i.device.dmaEpoch;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = rxTimestamp;

        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 132, 0xdd));
        i.tick();
        assert(i.device.data == 0 && i.pendingCount == 1);
        i.drain();
    }

    // 4. Agreed phase with Station 4 paused and queued BA traffic still holds regular frames.
    {
        clockUS = 10000000;
        AirportItlwmAWDLInterface i;
        setupPeerWindow(i);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = true;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 44;
        tx.epoch = i.device.dmaEpoch;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        i.device.com.txq[3].queued = 1;

        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 132, 0xee));
        i.drainPendingData();
        assert(i.device.data == 0 && i.pendingCount == 1);

        // Once Station 4 unpauses on the data channel, the queued ACK submits through TXBA.
        tx.paused = false;
        tx.windowEndUS = i.device.awdlRadio.dwell.windowEndUS;
        i.drainPendingData();
        assert(i.device.data == 1 && i.pendingCount == 0);
        i.device.com.txq[3].queued = 0;
        i.drain();
    }

    assert(!allocations);
    return 0;
}
"""
        self.compile_run(p112._tick_harness(main_body))

    def test_v259_v2_get_country_code_world_normalizes_to_zz(self):
        fn = definition("AirportItlwm/AirportItlwmV2.cpp", "AirportItlwm::getCOUNTRY_CODE")
        src = (
            r"""
#include <cassert>
#include <cstdint>
#include <cstring>

using IOReturn = int;
enum { kIOReturnSuccess = 0, kIOReturnError = 1 };
enum { APPLE80211_VERSION = 1 };

struct OSObject {};
struct apple80211_country_code_data {
    uint32_t version;
    uint8_t cc[3];
};

static char gBootArgCC[3] = {};
static bool PE_parse_boot_argn(const char *name, void *buf, int len) {
    assert(strcmp(name, "itlwm_cc") == 0 && len == 3);
    if (!gBootArgCC[0]) return false;
    memcpy(buf, gBootArgCC, 3);
    return true;
}

struct DriverInfo {
    const char *fwCC = nullptr;
    const char *getFirmwareCountryCode() { return fwCC; }
};
struct HalService {
    DriverInfo info;
    DriverInfo *getDriverInfo() { return &info; }
};
struct AirportItlwm {
    HalService hal;
    HalService *fHalService = &hal;
    char geo_location_cc[3] = {};
    IOReturn getCOUNTRY_CODE(OSObject *object, struct apple80211_country_code_data *cd);
};

"""
            + fn
            + r"""

static void check(AirportItlwm &drv, const char *fw, const char *geo, const char *boot, const char *expected) {
    drv.hal.info.fwCC = fw;
    memset(drv.geo_location_cc, 0, sizeof(drv.geo_location_cc));
    if (geo) strncpy(drv.geo_location_cc, geo, sizeof(drv.geo_location_cc));
    memset(gBootArgCC, 0, sizeof(gBootArgCC));
    if (boot) strncpy(gBootArgCC, boot, sizeof(gBootArgCC));
    apple80211_country_code_data cd = {};
    assert(drv.getCOUNTRY_CODE(nullptr, &cd) == kIOReturnSuccess);
    assert(cd.version == APPLE80211_VERSION);
    assert(strncmp(reinterpret_cast<const char *>(cd.cc), expected, 2) == 0);
}

int main() {
    AirportItlwm drv;
    // Unset and world firmware codes normalize to "ZZ" until a regional country is available.
    check(drv, "00", nullptr, nullptr, "ZZ");
    check(drv, "X0", nullptr, nullptr, "ZZ");
    check(drv, "ZZ", nullptr, nullptr, "ZZ");
    check(drv, "",   nullptr, nullptr, "ZZ");
    check(drv, nullptr, nullptr, nullptr, "ZZ");

    // Geo-location country overrides world firmware codes.
    check(drv, "00", "CN", nullptr, "CN");
    check(drv, "X0", "US", nullptr, "US");
    check(drv, "ZZ", "JP", nullptr, "JP");

    // Confirmed firmware country takes precedence over geo-location.
    check(drv, "CN", "US", nullptr, "CN");

    // Boot-arg override takes top priority.
    check(drv, "CN", "US", "JP", "JP");
    check(drv, "00", nullptr, "DE", "DE");

    assert(drv.getCOUNTRY_CODE(nullptr, nullptr) == kIOReturnError);
    return 0;
}
"""
        )
        self.compile_run(src)


if __name__ == "__main__":
    unittest.main()
