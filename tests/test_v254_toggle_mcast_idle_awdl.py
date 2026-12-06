# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit and integration tests for v2.5.4 toggle, multicast, and idle AWDL fixes:

1. FIX-254-1 (WCL & V2):
   - joinChannelHint decodes 20/40/80/160 MHz Broadcom/Apple chanspecs to exact primary
     20 MHz channels and rejects 6 GHz / malformed specs.
   - AirportItlwm::setHardwareAddress allows in-place MAC updates during
     IFF_UP && !IFF_RUNNING && !ic_wcl_mac_reconfig && ic_state <= IEEE80211_S_SCAN,
     while returning kIOReturnBusy during active ic_wcl_mac_reconfig.
   - startWCLJoin defers cleanly during IFF_UP && !IFF_RUNNING (without ic_wcl_mac_reconfig)
     and resumes automatically on handleWCLAvailability(true).
   - handleWCLLink(false) fails joinPending && assocNotified immediately (no 10.4s hang).
   - AirportItlwm::setLinkStatus defers BSD kIONetworkLinkActive while joinAwaitingLink is set
     (still invoking handleWCLLink(true) so FirstBeacon completes ConnectComplete), clears
     deferred state cleanly on early drop without ever bouncing BSD UP, and flushes BSD UP
     immediately after setWCL_LINK_STATE_UPDATE(up) commits AP address + infra link state
     (with a 5-beacon safety fallback).
   - finishWCLJoin(0) clears ic_wcl_join_requested and ic_wcl_join_channel on success as well.
2. FIX-254-2 & HAL FIX-254-1:
   - ItlIwx::setMulticastList serializes off-gate callers, rejects invalid count/addr,
     zero-initializes iwx_mcast_filter_cmd with M_NOWAIT | M_ZERO (no heap garbage), and
     sends filter_own=1, port_id=0, count=0, pass_all=1.
   - ItlIwx::iwx_preserve_regulatory + iwx_init_regulatory preserve confirmed non-world MCC
     across firmware reset without overwriting a non-world BIOS country.
   - ItlIwx::iwx_mcc_update promotes world domain -> confirmed country while in IEEE80211_S_RUN,
     while ignoring non-world -> non-world Wi-Fi updates while associated.
3. FIX-254-3 (AWDL idle associated unbind):
   - Extends watchdog-safe Binding 1 idle unbind (3.0s grace, 450 ms / <=24 ms 5 GHz social
     probe, <700 ms max AVAILABILITY_WINDOW_START gap << 1,025 ms watchdog, <1 ms rebind)
     to all idle associated en1 states across Infra Priority and Low Power schedules, while
     never unbinding on active non-idle AirDrop sequences.
4. Freestanding x86_64 kext ABI check:
   - Zero __cxa_guard_acquire / __cxa_guard_release / __cxa_atexit symbols in WCL.hpp and
     RadioState.hpp under -mkernel -fapple-kext.
"""
import pathlib
import subprocess
import tempfile
import unittest

import test_awdl_preview112 as p112
import test_regressions as support

ROOT = pathlib.Path(__file__).resolve().parents[1]


def definition(path, signature):
    text = (ROOT / path).read_text()
    start = text.index(signature)
    line_start = text.rfind("\n", 0, start) + 1
    body = text.index("{", start)
    depth = 0
    for i in range(body, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[line_start:i + 1]
    raise AssertionError(f"unterminated {signature} in {path}")


def _awdl_tick_harness(main_body):
    return (
        p112._tick_harness(
            main_body,
            extra_defs=("continuityMediaActive",),
        )
        .replace(
            "void tick();",
            "void tick();\n    bool continuityMediaActive() const;",
        )
        .replace(
            "Radio() {awdlRadio.widthMHz=20;}",
            "bool rxBA=false;\n    bool awdlHasRXBA() const {return rxBA;}\n    Radio() {awdlRadio.widthMHz=20;}",
        )
    )


class V254ToggleMcastIdleAwdlTests(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v254_fix1_wcl_v2_toggle_deferred_join_early_drop_and_link_flush(self):
        v2_defs = "\n\n".join(
            [
                definition("AirportItlwm/AirportItlwmV2.cpp", "AirportItlwm::\nmirrorLinkStatusProperty"),
                definition("AirportItlwm/AirportItlwmV2.cpp", "AirportItlwm::\nclearDeferredLinkStatus"),
                definition("AirportItlwm/AirportItlwmV2.cpp", "AirportItlwm::\nflushDeferredLinkStatus"),
                definition("AirportItlwm/AirportItlwmV2.cpp", "AirportItlwm::\nsetLinkStatus"),
                definition("AirportItlwm/AirportItlwmV2.cpp", "AirportItlwm::\nsetLinkStateGated"),
                definition("AirportItlwm/AirportItlwmV2.cpp", "AirportItlwm::setHardwareAddress"),
            ]
        )
        wcl_defs = "\n\n".join(
            [
                definition("AirportItlwm/WCL/WCL.cpp", "AirportItlwmSkywalkInterface::startWCLJoin"),
                definition("AirportItlwm/WCL/WCL.cpp", "AirportItlwmSkywalkInterface::resumeWCLJoin"),
                definition("AirportItlwm/WCL/WCL.cpp", "AirportItlwmSkywalkInterface::finishWCLJoin"),
                definition("AirportItlwm/WCL/WCL.cpp", "AirportItlwmSkywalkInterface::leaveWCLNetwork"),
                definition("AirportItlwm/WCL/WCL.cpp", "AirportItlwmSkywalkInterface::handleWCLLink"),
                definition("AirportItlwm/WCL/WCL.cpp", "AirportItlwmSkywalkInterface::handleWCLAvailability"),
                definition("AirportItlwm/WCL/WCL.cpp", "AirportItlwmSkywalkInterface::handleWCLEvent"),
                definition("AirportItlwm/WCL/WCL.cpp", "AirportItlwmSkywalkInterface::setWCL_LINK_STATE_UPDATE"),
            ]
        )
        src = (
            r"""
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#define AIRPORT_WCL 1
#define __PRIVATE_SPI__ 1
#define __MAC_15_2 150200
#define __IO80211_TARGET __MAC_15_2
#define kIOMACAddress "IOMACAddress"
#define kIOLinkStatus "IOLinkStatus"

#include "AirportItlwm/WCL/WCL.hpp"

using IOReturn = int;
using UInt32 = uint32_t;
using UInt64 = uint64_t;
using UInt8 = uint8_t;
using errno_t = int;
using ifnet_t = void *;
using OSObject = void;
using OSData = void;
struct IONetworkMedium {};
struct ether_addr { uint8_t octet[6]; };
struct apple80211_wcl_update_link_state { uint8_t bytes[16]; };
struct apple80211_rssi_data { int32_t aggregate_rssi; };

enum {
    kIOReturnSuccess = 0,
    kIOReturnError = -1,
    kIOReturnBadArgument = -2,
    kIOReturnBusy = -3,
    kIOReturnNotReady = -4,
    kIOReturnUnsupported = -5,
    kIOReturnAborted = -6,
    kIOReturnOffline = -7,
    kIOReturnNoMemory = -8,
    IFF_UP = 1,
    IFF_RUNNING = 2,
    kIONetworkLinkValid = 1,
    kIONetworkLinkActive = 2,
    kIONetworkLinkNoNetworkChange = 4,
    kIO80211NetworkLinkDown = 0,
    kIO80211NetworkLinkUp = 1,
    IEEE80211_S_INIT = 0,
    IEEE80211_S_SCAN = 1,
    IEEE80211_S_AUTH = 2,
    IEEE80211_S_ASSOC = 3,
    IEEE80211_S_RUN = 4,
    IEEE80211_F_BGSCAN = 1,
    IEEE80211_F_ASCAN = 2,
    IEEE80211_F_AUTO_JOIN = 4,
    IEEE80211_F_PSK = 8,
    IEEE80211_F_DESBSSID = 16,
    IEEE80211_CHAN_MAX = 255,
    IEEE80211_PMK_LEN = 32,
    IEEE80211_ELEMID_RSN = 48,
    IEEE80211_WPA_PROTO_WPA1 = 1,
    IEEE80211_WPA_PROTO_WPA2 = 2,
    IEEE80211_WPA_AKM_PSK = 1,
    IEEE80211_WPA_AKM_8021X = 2,
    IEEE80211_WPA_AKM_SHA256_PSK = 4,
    IEEE80211_WPA_AKM_SHA256_8021X = 8,
    IEEE80211_AKM_8021X = 1,
    IEEE80211_AKM_SHA256_8021X = 2,
    IEEE80211_WPA_CIPHER_TKIP = 1,
    IEEE80211_WPA_CIPHER_CCMP = 2,
    IEEE80211_NWKEY_WEP = 1,
    IEEE80211_REASON_AUTH_LEAVE = 3,
    IEEE80211_FC0_SUBTYPE_BEACON = 0x80,
    APPLE80211_AUTHTYPE_WPA = 1 << 0,
    APPLE80211_AUTHTYPE_WPA_PSK = 1 << 1,
    APPLE80211_AUTHTYPE_WPA2 = 1 << 2,
    APPLE80211_AUTHTYPE_WPA2_PSK = 1 << 3,
    APPLE80211_AUTHTYPE_SHA256_PSK = 1 << 10,
    APPLE80211_AUTHTYPE_SHA256_8021X = 1 << 11,
    APPLE80211_AUTHTYPE_WPA3_SAE = 1 << 12,
    APPLE80211_AUTHTYPE_WPA3_FT_SAE = 1 << 13,
    IEEE80211_EVT_COUNTRY_CODE_UPDATE = 1,
    IEEE80211_EVT_DRIVER_RESET_BEGIN = 2,
    IEEE80211_EVT_DRIVER_READY = 3,
    IEEE80211_EVT_DRIVER_STOPPED = 4,
    IEEE80211_EVT_BEACON = 5,
    IEEE80211_EVT_SCAN_DONE = 6,
    IEEE80211_EVT_STA_ASSOC_DONE = 7,
    IEEE80211_EVT_STA_DEAUTH = 8
};
using IO80211LinkState = uint32_t;

#define IEEE80211_ADDR_COPY(d, s) memcpy((d), (s), 6)
#define IEEE80211_ADDR_EQ(a, b) (memcmp((a), (b), 6) == 0)
#define isset(arr, i) (((arr)[(i) / 8] & (1U << ((i) % 8))) != 0)
#define explicit_bzero(p, n) memset((p), 0, (n))
#define OSDynamicCast(cls, ptr) static_cast<cls *>(ptr)

static std::vector<std::string> gTimeline;
static uint64_t gBaudrate = 0;

struct _ifnet {
    int if_flags = 0;
    int if_snd = 0;
    uint8_t enaddr[6] = {};
};
struct ieee80211_channel { int ic_flags = 0; };
struct ieee80211_node {
    uint8_t ni_bssid[6] = {};
    uint32_t ni_txrate_kbps = 866700;
};
struct ieee80211_beacon_event {
    ieee80211_node *node = nullptr;
    const uint8_t *ies = nullptr;
    size_t length = 0;
    const uint8_t *frame = nullptr;
    size_t frame_length = 0;
    int isprobe = 0;
};
struct ieee80211_wpaparams {
    int i_enabled = 0, i_protos = 0, i_akms = 0, i_ciphers = 0, i_groupcipher = 0;
};
struct ieee80211_nwkey {
    int i_wepon = 0, i_defkid = 0;
    struct { size_t i_keylen; uint8_t *i_keydat; } i_key[4];
};
struct ieee80211com {
    struct { _ifnet ac_if; uint8_t ac_enaddr[6] = {}; } ic_ac;
    _ifnet &ic_if = ic_ac.ac_if;
    int ic_state = IEEE80211_S_INIT;
    uint32_t ic_flags = 0;
    uint8_t ic_myaddr[6] = {};
    uint8_t ic_des_essid[32] = {};
    size_t ic_des_esslen = 0;
    uint8_t ic_des_bssid[6] = {};
    uint8_t ic_psk[32] = {};
    ieee80211_channel ic_channels[256] = {};
    uint8_t ic_chan_active[32] = {};
    ieee80211_node *ic_bss = nullptr;
    int ic_mgtq = 0;
    uint16_t ic_assoc_status = 0;
    uintptr_t ic_deauth_reason = 0;
    bool ic_wcl_mac_reconfig = false;
    bool ic_wcl_join_requested = false;
    bool ic_wcl_scan_requested = false;
    bool ic_wcl_enterprise = false;
    unsigned ic_wcl_join_channel = 0;
    unsigned ic_wcl_scan_ssid_length = 0;
    unsigned ic_wcl_scan_ssid_count = 0;
    int (*ic_newstate)(ieee80211com *, int, int) = nullptr;
};

static int gNewStateCalls = 0;
static int gLastNewState = -1;
static int mockNewState(ieee80211com *ic, int nstate, int) {
    ++gNewStateCalls;
    gLastNewState = nstate;
    ic->ic_state = nstate;
    return 0;
}
static void ieee80211_new_state(ieee80211com *ic, int nstate, int arg) {
    if (ic->ic_newstate) ic->ic_newstate(ic, nstate, arg);
}
static void ieee80211_disable_rsn(ieee80211com *) {}
static void ieee80211_disable_wep(ieee80211com *) {}
static int ieee80211_ioctl_setwpaparms(ieee80211com *, ieee80211_wpaparams *) { return 0; }
static int ieee80211_ioctl_setnwkeys(ieee80211com *, ieee80211_nwkey *) { return 0; }
static void *ieee80211_pmksa_add(ieee80211com *, int, const uint8_t *, const uint8_t *, uint32_t) {
    static int dummy;
    return &dummy;
}
static void if_setlladdr(_ifnet *ifp, const uint8_t *addr) { memcpy(ifp->enaddr, addr, 6); }
static void ifq_flush(int *) {}
static void mq_purge(int *) {}
static void ifnet_set_baudrate(ifnet_t, uint64_t rate) { gBaudrate = rate; }

struct BSDIfnet { uint8_t lladdr[6] = {}; };
static errno_t ifnet_set_lladdr(ifnet_t ifp, const void *addr, size_t len) {
    memcpy(static_cast<BSDIfnet *>(ifp)->lladdr, addr, len);
    return 0;
}

struct TimerStub {
    unsigned timeoutMS = 0;
    unsigned cancels = 0;
    void setTimeoutMS(unsigned ms) { timeoutMS = ms; }
    void cancelTimeout() { ++cancels; timeoutMS = 0; }
};

struct WorkQueueStub {
    bool inGate() const { return true; }
};

struct CommandGateStub {
    void *owner = nullptr;
    IOReturn runAction(IOReturn (*fn)(OSObject *, void *, void *, void *, void *),
                       void *a0 = nullptr, void *a1 = nullptr,
                       void *a2 = nullptr, void *a3 = nullptr) {
        return fn(owner, a0, a1, a2, a3);
    }
};
static CommandGateStub gStaticGate;
static CommandGateStub *_fCommandGate = &gStaticGate;

struct BSDInterfaceStub {
    BSDIfnet net;
    uint8_t propMac[6] = {};
    unsigned long long linkStatusVal = 0;
    unsigned startOut = 0, stopOut = 0, flushOut = 0;
    unsigned linkUpCalls = 0, linkDownCalls = 0;
    ifnet_t getIfnet() { return &net; }
    bool setProperty(const char *key, const void *val, size_t len) {
        if (strcmp(key, kIOMACAddress) == 0 && len == 6) memcpy(propMac, val, 6);
        return true;
    }
    bool setProperty(const char *key, unsigned long long val, unsigned int) {
        if (strcmp(key, kIOLinkStatus) == 0) linkStatusVal = val;
        return true;
    }
    void startOutputThread() { ++startOut; }
    void stopOutputThread() { ++stopOut; }
    void flushOutputQueue() { ++flushOut; }
    void setLinkState(IO80211LinkState st) {
        if (st == kIO80211NetworkLinkUp) {
            ++linkUpCalls;
            gTimeline.push_back("bsdLinkUp");
        } else {
            ++linkDownCalls;
            gTimeline.push_back("bsdLinkDown");
        }
    }
};

struct HalStub {
    ieee80211com ic;
    ieee80211_node bss;
    unsigned enableCalls = 0, disableCalls = 0;
    HalStub() {
        ic.ic_bss = &bss;
        ic.ic_newstate = mockNewState;
        for (unsigned ch : {1U, 6U, 36U, 40U, 44U, 48U, 149U, 153U}) {
            ic.ic_channels[ch].ic_flags = 1;
            ic.ic_chan_active[ch / 8] |= uint8_t(1U << (ch % 8));
        }
    }
    ieee80211com *get80211Controller() { return &ic; }
    void enable(void *) { ++enableCalls; }
    void disable(void *) { ++disableCalls; }
};

struct PostedMsg {
    uint32_t type = 0;
    std::vector<uint8_t> payload;
};

struct AirportItlwm;
struct AirportItlwmSkywalkInterface {
    HalStub *fHalService = nullptr;
    AirportItlwm *instance = nullptr;
    TimerStub joinTimerObj, scanSourceObj;
    TimerStub *joinTimer = &joinTimerObj;
    TimerStub *scanSource = &scanSourceObj;
    AirportWCL::JoinRequest deferredJoin = {};
    uint8_t joinBSSID[6] = {};
    uint8_t wclBeaconInfo[0x810] = {};
    uint32_t current_authtype_lower = 0, current_authtype_upper = 0;
    uint32_t wclAssociatedBeacons = 0, wclLqmBeacons = 0, wclLqmReportedBeacons = 0;
    uint32_t wclCountryGeneration = 0;
    bool wclStopping = false, wclBssValid = false, wclLinkIndicated = false;
    bool joinPending = false, joinDeferred = false;
    bool scanPending = false, scanDeferred = false, scanCompleted = false, scanSkipCompletion = false;
    bool assocNotified = false, firstBeaconNotified = false, portAuthorized = false;
    bool wclRoamLock = false, wclRealTimeMode = false, disassocIsVoluntary = false;
    unsigned long long linkStatusVal = 0;
    unsigned syncBwCalls = 0, apAddrCalls = 0, infraLinkUpCalls = 0, infraLinkDownCalls = 0;
    uint8_t currentAp[6] = {};

    bool setProperty(const char *key, unsigned long long val, unsigned int) {
        if (strcmp(key, kIOLinkStatus) == 0) linkStatusVal = val;
        return true;
    }
    void clearWCLPMKSA() {}
    void finishWCLScan(IOReturn) { scanPending = scanDeferred = false; }
    void resumeWCLScan() {}
    void deferWCLCountryUpdate() {}
    void updateWCLLinkQuality(bool = false) {}
    void syncInfraDataBandwidths() { ++syncBwCalls; }
    IOReturn getRSSI(apple80211_rssi_data *r) { r->aggregate_rssi = -52; return kIOReturnSuccess; }
    void publishWCLBeacon(ieee80211_node *, const uint8_t *, size_t, bool = false) {
        wclBssValid = true;
    }
    void setCurrentApAddress(ether_addr *ap) {
        ++apAddrCalls;
        if (ap) {
            memcpy(currentAp, ap->octet, 6);
            gTimeline.push_back("apAddressSet");
        } else {
            memset(currentAp, 0, 6);
        }
    }
    void setLinkState(IO80211LinkState st, uint32_t, bool, uint32_t) {
        if (st == kIO80211NetworkLinkUp) {
            ++infraLinkUpCalls;
            gTimeline.push_back("infraLinkUp");
        } else {
            ++infraLinkDownCalls;
            gTimeline.push_back("infraLinkDown");
        }
    }
    static IOReturn wclCommand(OSObject *, void *, void *, void *, void *) { return kIOReturnSuccess; }

    IOReturn startWCLJoin(AirportWCL::JoinRequest &join);
    void resumeWCLJoin();
    void finishWCLJoin(uint16_t status, uint16_t reason, IOReturn driverStatus);
    IOReturn leaveWCLNetwork();
    void handleWCLLink(bool up);
    void handleWCLAvailability(bool ready);
    void handleWCLEvent(int code, void *data);
    IOReturn setWCL_LINK_STATE_UPDATE(apple80211_wcl_update_link_state *data);
};

struct IO80211ControllerBase {
    IONetworkMedium med;
    UInt32 superStatus = 0;
    UInt64 superSpeed = 0;
    unsigned superCalls = 0;
    const IONetworkMedium *getCurrentMedium() const { return &med; }
    bool setLinkStatus(UInt32 status, const IONetworkMedium * = nullptr,
                       UInt64 speed = 0, OSData * = nullptr) {
        superStatus = status;
        superSpeed = speed;
        ++superCalls;
        return true;
    }
};

#define super IO80211ControllerBase
struct AirportItlwm : IO80211ControllerBase {
    HalStub hal;
    HalStub *fHalService = &hal;
    BSDInterfaceStub bsd;
    BSDInterfaceStub *bsdInterface = &bsd;
    AirportItlwmSkywalkInterface netIf;
    AirportItlwmSkywalkInterface *fNetIf = &netIf;
    CommandGateStub gate;
    WorkQueueStub wq;
    UInt32 currentStatus = kIONetworkLinkValid;
    bool wclLinkStatusDeferred = false;
    UInt32 wclDeferredLinkStatus = 0;
    UInt64 wclDeferredLinkSpeed = 0;
    std::vector<PostedMsg> messages;

    AirportItlwm() {
        gate.owner = this;
        netIf.fHalService = &hal;
        netIf.instance = this;
    }
    CommandGateStub *getCommandGate() { return &gate; }
    const WorkQueueStub *getWorkQueue() const { return &wq; }
    void postMessage(void *, uint32_t type, const void *data, size_t len, bool) {
        PostedMsg m;
        m.type = type;
        if (data && len) {
            m.payload.resize(len);
            memcpy(m.payload.data(), data, len);
        }
        messages.push_back(m);
    }

    void mirrorLinkStatusProperty(UInt32 status);
    void clearDeferredLinkStatus();
    void flushDeferredLinkStatus();
    bool setLinkStatus(UInt32 status, const IONetworkMedium *activeMedium = 0,
                       UInt64 speed = 0, OSData *data = 0);
    static IOReturn setLinkStateGated(OSObject *target, void *arg0, void *arg1,
                                      void *arg2, void *arg3);
    IOReturn setHardwareAddress(const void *addrP, UInt32 addrBytes);
};

"""
            + v2_defs
            + "\n\n"
            + wcl_defs
            + r"""

static AirportWCL::JoinRequest makePersonalJoin(const uint8_t bssid[6], uint16_t chanspec) {
    AirportWCL::JoinRequest j = {};
    j.lowerAuth = 1;
    j.ssidLength = 8;
    memcpy(j.ssid, "HomeWiFi", 8);
    memcpy(j.bssid, bssid, 6);
    j.upperAuth = APPLE80211_AUTHTYPE_WPA2_PSK;
    j.keyLength = 32;
    j.keyCipher = 6;
    memset(j.key, 0x42, 32);
    j.channelSpec = chanspec;
    return j;
}

int main() {
    // 1. joinChannelHint 20/40/80/160 MHz + 6 GHz / malformed rejection:
    assert(AirportWCL::joinChannelHint(0x1006) == 6);
    assert(AirportWCL::joinChannelHint(0x1803) == 1);
    assert(AirportWCL::joinChannelHint(0x1903) == 5);
    assert(AirportWCL::joinChannelHint(0xd030) == 48);
    assert(AirportWCL::joinChannelHint(0xd826) == 36);
    assert(AirportWCL::joinChannelHint(0xd926) == 40);
    assert(AirportWCL::joinChannelHint(0xe02a) == 36);
    assert(AirportWCL::joinChannelHint(0xe32a) == 48);
    assert(AirportWCL::joinChannelHint(0xe19b) == 153);
    assert(AirportWCL::joinChannelHint(0xe832) == 36);
    assert(AirportWCL::joinChannelHint(0xeb32) == 48);
    assert(AirportWCL::joinChannelHint(0xef72) == 128);
    for (uint16_t bad : {uint16_t(0), uint16_t(0x5001), uint16_t(0x602a),
                         uint16_t(0xd001), uint16_t(0xe42a), uint16_t(0xe024),
                         uint16_t(0xe82a)}) {
        assert(AirportWCL::joinChannelHint(bad) == 0);
    }

    AirportItlwm drv;
    const uint8_t initMac[6] = {0x02, 0x10, 0x20, 0x30, 0x40, 0x50};
    const uint8_t scanMac[6] = {0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee};
    const uint8_t busyMac[6] = {0x02, 0x99, 0x88, 0x77, 0x66, 0x55};
    const uint8_t apBssid[6] = {0xaa, 0xbb, 0xcc, 0x11, 0x22, 0x33};
    memcpy(drv.hal.ic.ic_myaddr, initMac, 6);
    memcpy(drv.hal.bss.ni_bssid, apBssid, 6);

    // 2. setHardwareAddress during IFF_UP && !IFF_RUNNING (toggle bringup, !ic_wcl_mac_reconfig):
    drv.hal.ic.ic_if.if_flags = IFF_UP;
    drv.hal.ic.ic_state = IEEE80211_S_INIT;
    drv.hal.ic.ic_wcl_mac_reconfig = false;
    assert(drv.setHardwareAddress(scanMac, 6) == kIOReturnSuccess);
    assert(memcmp(drv.hal.ic.ic_myaddr, scanMac, 6) == 0);
    assert(memcmp(drv.hal.ic.ic_ac.ac_if.enaddr, scanMac, 6) == 0);
    assert(memcmp(drv.bsd.net.lladdr, scanMac, 6) == 0);
    assert(drv.hal.enableCalls == 0 && drv.hal.disableCalls == 0);

    // During active ic_wcl_mac_reconfig, still returns kIOReturnBusy:
    drv.hal.ic.ic_wcl_mac_reconfig = true;
    assert(drv.setHardwareAddress(busyMac, 6) == kIOReturnBusy);
    drv.hal.ic.ic_wcl_mac_reconfig = false;

    // 3. startWCLJoin during IFF_UP && !IFF_RUNNING (without ic_wcl_mac_reconfig) defers cleanly
    //    and auto-resumes when handleWCLAvailability(true) arrives:
    auto req = makePersonalJoin(apBssid, 0xe32a); // 80 MHz center 42 sb 3 -> primary ch 48
    assert(drv.netIf.startWCLJoin(req) == kIOReturnSuccess);
    assert(drv.netIf.joinDeferred && drv.netIf.joinPending);
    assert(gNewStateCalls == 0);

    drv.hal.ic.ic_if.if_flags = IFF_UP | IFF_RUNNING;
    drv.netIf.handleWCLAvailability(true);
    assert(!drv.netIf.joinDeferred && drv.netIf.joinPending);
    assert(drv.hal.ic.ic_wcl_join_requested && drv.hal.ic.ic_wcl_join_channel == 48);
    assert(AirportWCL::isJoinAwaitingLink(&drv.netIf));
    assert(gNewStateCalls == 1 && gLastNewState == IEEE80211_S_SCAN);

    // 4. Early post-assoc link drop BEFORE FirstBeacon:
    //    - setLinkStatus(Valid|Active) is deferred (BSD NEVER bounces UP)
    //    - setLinkStatus(Valid) clears deferred state and fails joinPending IMMEDIATELY
    drv.messages.clear();
    gTimeline.clear();
    drv.hal.ic.ic_assoc_status = 0;
    drv.netIf.handleWCLEvent(IEEE80211_EVT_STA_ASSOC_DONE, nullptr);
    assert(drv.netIf.assocNotified && !drv.netIf.firstBeaconNotified);

    assert(drv.setLinkStatus(kIONetworkLinkValid | kIONetworkLinkActive));
    assert(drv.wclLinkStatusDeferred);
    assert(drv.bsd.linkUpCalls == 0 && drv.superCalls == 0);
    assert(drv.netIf.portAuthorized);

    // Early AP drop 13 ms later (before FirstBeacon, wclLinkIndicated == false):
    drv.hal.ic.ic_deauth_reason = 7;
    assert(drv.setLinkStatus(kIONetworkLinkValid));
    assert(!drv.wclLinkStatusDeferred);
    assert(!drv.netIf.joinPending && !drv.netIf.portAuthorized);
    assert(!AirportWCL::isJoinAwaitingLink(&drv.netIf));
    assert(!drv.hal.ic.ic_wcl_join_requested && drv.hal.ic.ic_wcl_join_channel == 0);
    assert(drv.bsd.linkUpCalls == 0);
    bool sawFailConnect = false;
    for (const auto &m : drv.messages) {
        if (m.type == AirportWCL::ConnectComplete && m.payload.size() == sizeof(AirportWCL::ConnectionEvent)) {
            AirportWCL::ConnectionEvent ev = {};
            memcpy(&ev, m.payload.data(), sizeof(ev));
            assert(ev.status == 1 && ev.reason == 7 && ev.peers[0].driverStatus == kIOReturnOffline);
            sawFailConnect = true;
        }
    }
    assert(sawFailConnect);

    // 5. Successful join: deferred BSD link-up flushes ONLY after setWCL_LINK_STATE_UPDATE(up)
    //    commits AP address + infra link state, and finishWCLJoin(0) clears ic_wcl_join_channel!
    drv.messages.clear();
    gTimeline.clear();
    drv.bsd.linkUpCalls = drv.bsd.linkDownCalls = drv.bsd.startOut = 0;
    drv.superCalls = 0;
    drv.currentStatus = kIONetworkLinkValid;
    drv.hal.ic.ic_state = IEEE80211_S_INIT;

    auto req2 = makePersonalJoin(apBssid, 0xe32a);
    assert(drv.netIf.startWCLJoin(req2) == kIOReturnSuccess);
    assert(drv.hal.ic.ic_wcl_join_channel == 48 && AirportWCL::isJoinAwaitingLink(&drv.netIf));
    drv.netIf.handleWCLEvent(IEEE80211_EVT_STA_ASSOC_DONE, nullptr);
    assert(drv.setLinkStatus(kIONetworkLinkValid | kIONetworkLinkActive));
    assert(drv.wclLinkStatusDeferred && drv.bsd.linkUpCalls == 0 && drv.netIf.portAuthorized);

    uint8_t beaconFrame[64] = {};
    beaconFrame[0] = IEEE80211_FC0_SUBTYPE_BEACON;
    ieee80211_beacon_event bev = {};
    bev.node = &drv.hal.bss;
    bev.frame = beaconFrame;
    bev.frame_length = sizeof(beaconFrame);
    drv.netIf.handleWCLEvent(IEEE80211_EVT_BEACON, &bev);
    assert(drv.netIf.firstBeaconNotified && !drv.netIf.joinPending);
    assert(!drv.hal.ic.ic_wcl_join_requested && drv.hal.ic.ic_wcl_join_channel == 0);
    // BSD still deferred until setWCL_LINK_STATE_UPDATE(up):
    assert(drv.wclLinkStatusDeferred && drv.bsd.linkUpCalls == 0);

    apple80211_wcl_update_link_state ls = {};
    memcpy(ls.bytes, apBssid, 6);
    ls.bytes[6] = 1; // link up
    ls.bytes[7] = 1; // update link state
    ls.bytes[8] = 1; // set AP address
    assert(drv.netIf.setWCL_LINK_STATE_UPDATE(&ls) == kIOReturnSuccess);
    assert(!drv.wclLinkStatusDeferred && !AirportWCL::isJoinAwaitingLink(&drv.netIf));
    assert(drv.bsd.linkUpCalls == 1 && drv.bsd.startOut == 1);
    assert(drv.currentStatus == (kIONetworkLinkValid | kIONetworkLinkActive));
    assert(drv.bsd.linkStatusVal == 3 && drv.netIf.linkStatusVal == 3);
    // Exact commit order: apAddressSet -> infraLinkUp -> bsdLinkUp!
    assert(gTimeline.size() >= 3);
    assert(gTimeline[0] == "apAddressSet" && gTimeline[1] == "infraLinkUp" && gTimeline[2] == "bsdLinkUp");

    // 6. Beacon safety fallback (if setWCL_LINK_STATE_UPDATE never arrives, 5th beacon flushes):
    drv.bsd.linkUpCalls = 0;
    drv.currentStatus = kIONetworkLinkValid;
    drv.hal.ic.ic_state = IEEE80211_S_INIT;
    auto req3 = makePersonalJoin(apBssid, 0xd030);
    assert(drv.netIf.startWCLJoin(req3) == kIOReturnSuccess);
    drv.netIf.handleWCLEvent(IEEE80211_EVT_STA_ASSOC_DONE, nullptr);
    assert(drv.setLinkStatus(kIONetworkLinkValid | kIONetworkLinkActive));
    for (unsigned b = 1; b <= 4; ++b) {
        drv.netIf.handleWCLEvent(IEEE80211_EVT_BEACON, &bev);
        assert(drv.bsd.linkUpCalls == 0 && drv.wclLinkStatusDeferred);
    }
    drv.netIf.handleWCLEvent(IEEE80211_EVT_BEACON, &bev);
    assert(drv.bsd.linkUpCalls == 1 && !drv.wclLinkStatusDeferred);
    return 0;
}
"""
        )
        self.compile_run(src)

    def test_v254_fix2_multicast_mzero_gate_and_lar_toggle_preservation(self):
        mcast_fn = definition("itlwm/hal_iwx/ItlIwx.cpp", "ItlIwx::\nsetMulticastList")
        mcc_update_fn = definition("itlwm/hal_iwx/ItlIwx.cpp", "ItlIwx::\niwx_mcc_update")
        preserve_fn = definition("itlwm/hal_iwx/ItlIwx.cpp", "ItlIwx::\niwx_preserve_regulatory")
        init_reg_fn = definition("itlwm/hal_iwx/ItlIwx.cpp", "ItlIwx::\niwx_init_regulatory")
        src = (
            r"""
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using IOReturn = int;
using OSObject = void;
struct IOEthernetAddress { uint8_t bytes[6]; };

enum {
    kIOReturnSuccess = 0,
    kIOReturnError = -1,
    kIOReturnBadArgument = -2,
    kIOReturnNoMemory = -3,
    M_NOWAIT = 1,
    M_ZERO = 2,
    IEEE80211_S_INIT = 0,
    IEEE80211_S_RUN = 4,
    IWX_FLAG_SHUTDOWN = 1,
    IWX_FLAG_HW_ERR = 2,
    IWX_MCAST_FILTER_CMD = 0xd0,
    IWX_CMD_ASYNC = 1,
    IWX_MCC_SOURCE_WIFI = 1,
    IWX_MCC_SOURCE_BIOS = 4,
    IWX_MCC_SOURCE_MCC_API = 7
};

#define roundup(x, y) ((((x) + ((y) - 1)) / (y)) * (y))
#define IEEE80211_ADDR_COPY(d, s) memcpy((d), (s), 6)
#define XYLog(...) ((void)0)
#define DEVNAME(sc) "iwx0"
#define le16toh(x) (x)
static const char *ether_sprintf(const uint8_t *) { return "aa:bb:cc:dd:ee:ff"; }

static unsigned gMallocCalls = 0;
static int gLastMallocFlags = 0;
static void *mockMalloc(size_t sz, int, int flags) {
    ++gMallocCalls;
    gLastMallocFlags = flags;
    void *p = std::malloc(sz);
    if (p) {
        // Poison with 0xA5 unless caller requests M_ZERO!
        memset(p, (flags & M_ZERO) ? 0 : 0xa5, sz);
    }
    return p;
}
#define malloc(sz, type, flags) mockMalloc((sz), (type), (flags))

struct __attribute__((packed)) iwx_mcast_filter_cmd {
    uint8_t filter_own;
    uint8_t port_id;
    uint8_t count;
    uint8_t pass_all;
    uint8_t bssid[6];
    uint8_t reserved[2];
};
static_assert(sizeof(iwx_mcast_filter_cmd) == 12, "mcast cmd wire size");

struct iwx_mcc_chub_notif {
    uint16_t mcc;
    uint8_t source_id;
    uint8_t reserved;
};

struct ieee80211_node { uint8_t ni_bssid[6] = {}; };
struct ieee80211com {
    int ic_state = IEEE80211_S_INIT;
    ieee80211_node *ic_bss = nullptr;
};
struct iwx_nvm_data { bool lar_enabled = true; };
struct iwx_softc {
    ieee80211com sc_ic;
    iwx_nvm_data sc_nvm;
    unsigned sc_flags = 0;
    int mcc_task = 0;
};

struct IOWorkLoop {
    bool inGateFlag = true;
    bool inGate() const { return inGateFlag; }
};
struct IOCommandGate {
    IOWorkLoop *wl = nullptr;
    unsigned runActionCalls = 0;
    IOReturn runAction(IOReturn (*fn)(OSObject *, void *, void *, void *, void *),
                       void *a0, void *a1) {
        ++runActionCalls;
        const bool prev = wl->inGateFlag;
        wl->inGateFlag = true;
        IOReturn r = fn(nullptr, a0, a1, nullptr, nullptr);
        wl->inGateFlag = prev;
        return r;
    }
};

struct RegState {
    bool valid = false, pending = false, running = false;
    uint16_t mappedMCC = 0, requestedMCC = 0;
    uint8_t mappedSource = 0, requestedSource = 0;
    unsigned notifications = 0, serial = 0;
    void reset() {
        valid = pending = running = false;
        mappedMCC = requestedMCC = 0;
        mappedSource = requestedSource = 0;
    }
};

struct MccCall {
    std::string alpha2;
    uint8_t source;
};

static void *systq = nullptr;

struct ItlIwx {
    iwx_softc com;
    IOWorkLoop wl;
    IOCommandGate gate;
    RegState regulatory;
    uint16_t preservedRegulatoryMCC = 0;
    uint8_t preservedRegulatorySource = 0;

    unsigned hcmdCalls = 0;
    uint32_t lastHcmdId = 0, lastHcmdFlags = 0;
    std::vector<uint8_t> lastHcmdPayload;
    int hcmdReturn = 0;

    unsigned mccTaskQueued = 0;
    std::vector<MccCall> mccCalls;
    uint16_t nextZzMappedMCC = 0x3030;
    uint8_t nextZzMappedSource = IWX_MCC_SOURCE_BIOS;
    int restoreReturn = 0;

    ItlIwx() { gate.wl = &wl; }
    IOWorkLoop *getMainWorkLoop() { return &wl; }
    IOCommandGate *getMainCommandGate() { return &gate; }

    int iwx_send_cmd_pdu(iwx_softc *, uint32_t id, uint32_t flags, uint16_t len, const void *data) {
        ++hcmdCalls;
        lastHcmdId = id;
        lastHcmdFlags = flags;
        lastHcmdPayload.assign(static_cast<const uint8_t *>(data),
                               static_cast<const uint8_t *>(data) + len);
        return hcmdReturn;
    }
    void iwx_add_task(iwx_softc *, void *, int *) { ++mccTaskQueued; }
    int iwx_send_update_mcc_cmd(iwx_softc *, const char *alpha2, uint8_t source = 0) {
        mccCalls.push_back({alpha2, source});
        if (strcmp(alpha2, "ZZ") == 0) {
            regulatory.valid = true;
            regulatory.mappedMCC = nextZzMappedMCC;
            regulatory.mappedSource = nextZzMappedSource;
            return 0;
        }
        if (restoreReturn == 0) {
            regulatory.valid = true;
            regulatory.mappedMCC = uint16_t((uint16_t(uint8_t(alpha2[0])) << 8) | uint8_t(alpha2[1]));
            regulatory.mappedSource = source;
        }
        return restoreReturn;
    }

    IOReturn setMulticastList(IOEthernetAddress *addr, int count);
    void iwx_mcc_update(struct iwx_softc *sc, struct iwx_mcc_chub_notif *notif);
    void iwx_preserve_regulatory();
    int iwx_init_regulatory(struct iwx_softc *sc);
};

"""
            + mcast_fn
            + "\n\n"
            + mcc_update_fn
            + "\n\n"
            + preserve_fn
            + "\n\n"
            + init_reg_fn
            + r"""

int main() {
    ItlIwx dev;
    ieee80211_node bss;
    const uint8_t bssid[6] = {0x10, 0x22, 0x33, 0x44, 0x55, 0x66};
    memcpy(bss.ni_bssid, bssid, 6);
    dev.com.sc_ic.ic_bss = &bss;
    dev.com.sc_ic.ic_state = IEEE80211_S_RUN;

    // 1. setMulticastList argument validation + shutdown/not-RUN guard:
    assert(dev.setMulticastList(nullptr, -1) == kIOReturnBadArgument);
    assert(dev.setMulticastList(nullptr, 2) == kIOReturnBadArgument);
    dev.com.sc_ic.ic_state = IEEE80211_S_INIT;
    assert(dev.setMulticastList(nullptr, 0) == kIOReturnSuccess && dev.hcmdCalls == 0);
    dev.com.sc_ic.ic_state = IEEE80211_S_RUN;
    dev.com.sc_flags = IWX_FLAG_SHUTDOWN;
    assert(dev.setMulticastList(nullptr, 0) == kIOReturnSuccess && dev.hcmdCalls == 0);
    dev.com.sc_flags = 0;

    // 2. Off-gate dispatch serializes via CommandGate; M_ZERO clears reserved bytes!
    IOEthernetAddress mlist[2] = {{{0x01, 0x00, 0x5e, 0x00, 0x00, 0xfb}},
                                  {{0x33, 0x33, 0x00, 0x00, 0x00, 0xfb}}};
    dev.wl.inGateFlag = false;
    assert(dev.setMulticastList(mlist, 2) == kIOReturnSuccess);
    assert(dev.gate.runActionCalls == 1 && dev.hcmdCalls == 1);
    assert((gLastMallocFlags & (M_NOWAIT | M_ZERO)) == (M_NOWAIT | M_ZERO));
    assert(dev.lastHcmdId == IWX_MCAST_FILTER_CMD && dev.lastHcmdFlags == IWX_CMD_ASYNC);
    assert(dev.lastHcmdPayload.size() == 12);
    iwx_mcast_filter_cmd sent = {};
    memcpy(&sent, dev.lastHcmdPayload.data(), sizeof(sent));
    assert(sent.filter_own == 1 && sent.port_id == 0 && sent.count == 0 && sent.pass_all == 1);
    assert(memcmp(sent.bssid, bssid, 6) == 0);
    assert(sent.reserved[0] == 0 && sent.reserved[1] == 0);

    // In-gate call does not re-enter CommandGate:
    dev.wl.inGateFlag = true;
    assert(dev.setMulticastList(mlist, 0) == kIOReturnSuccess);
    assert(dev.gate.runActionCalls == 1 && dev.hcmdCalls == 2);

    // 3. LAR country preservation across toggle (iwx_preserve_regulatory + iwx_init_regulatory):
    dev.regulatory.valid = true;
    dev.regulatory.mappedMCC = 0x434e; // "CN"
    dev.regulatory.mappedSource = IWX_MCC_SOURCE_WIFI;
    dev.iwx_preserve_regulatory();
    assert(dev.preservedRegulatoryMCC == 0x434e && dev.preservedRegulatorySource == IWX_MCC_SOURCE_WIFI);

    // World '00' must NOT overwrite preserved 'CN':
    dev.regulatory.mappedMCC = 0x3030;
    dev.iwx_preserve_regulatory();
    assert(dev.preservedRegulatoryMCC == 0x434e);

    // Reset + reboot into world '00' -> restores preserved 'CN'!
    dev.regulatory.reset();
    dev.mccCalls.clear();
    dev.nextZzMappedMCC = 0x3030;
    dev.restoreReturn = 0;
    assert(dev.iwx_init_regulatory(&dev.com) == 0);
    assert(dev.mccCalls.size() == 2 && dev.mccCalls[0].alpha2 == "ZZ" && dev.mccCalls[1].alpha2 == "CN");
    assert(dev.regulatory.mappedMCC == 0x434e);

    // Reboot into BIOS non-world 'US' -> does NOT overwrite BIOS country!
    dev.regulatory.reset();
    dev.mccCalls.clear();
    dev.nextZzMappedMCC = 0x5553; // "US"
    assert(dev.iwx_init_regulatory(&dev.com) == 0);
    assert(dev.mccCalls.size() == 1 && dev.mccCalls[0].alpha2 == "ZZ");
    assert(dev.regulatory.mappedMCC == 0x5553);

    // Non-ENXIO restore error is non-fatal; ENXIO aborts init:
    dev.regulatory.reset();
    dev.nextZzMappedMCC = 0x3030;
    dev.restoreReturn = EIO;
    assert(dev.iwx_init_regulatory(&dev.com) == 0);
    dev.restoreReturn = ENXIO;
    assert(dev.iwx_init_regulatory(&dev.com) == ENXIO);

    // 4. iwx_mcc_update in S_RUN: promotes '00' -> 'CN', ignores 'CN' -> 'US' & '00' -> '00':
    dev.com.sc_ic.ic_state = IEEE80211_S_RUN;
    dev.regulatory.reset();
    dev.regulatory.valid = true;
    dev.regulatory.mappedMCC = 0x3030;
    dev.mccTaskQueued = 0;
    iwx_mcc_chub_notif notif = {0x3030, IWX_MCC_SOURCE_WIFI, 0};
    dev.iwx_mcc_update(&dev.com, &notif);
    assert(dev.mccTaskQueued == 0);

    notif.mcc = 0x434e; // 'CN'
    dev.iwx_mcc_update(&dev.com, &notif);
    assert(dev.mccTaskQueued == 1 && dev.regulatory.requestedMCC == 0x434e);

    dev.regulatory.pending = false;
    dev.regulatory.mappedMCC = 0x434e;
    notif.mcc = 0x5553; // 'US' while already 'CN' in S_RUN -> ignored!
    dev.iwx_mcc_update(&dev.com, &notif);
    assert(dev.mccTaskQueued == 1);
    return 0;
}
"""
        )
        self.compile_run(src)

    def test_v254_fix3_idle_associated_awdl_unbind_all_schedules_watchdog_and_rebind(self):
        tick_src = _awdl_tick_harness(
            r"""
static void runIdleAssocRealtimeSchedule(const uint16_t sched[16], bool expectCh6Zero,
                                         double minUnbindFrac, bool testRebind) {
    clockUS = 20000000ULL;
    AirportItlwmAWDLInterface i;
    i.device.awdlRadio.listener = true;
    i.device.awdlRadio.binding = true;
    i.device.com.ns_nstate = IEEE80211_S_RUN;
    i.device.awdlRadio.infraChannel = 48;
    // Associated idle unbind is strictly gated to active infraRealtimeActive (e.g. AirPlay 2)!
    i.device.awdlRadio.infraRealtimeActive = true;
    i.device.awdlRadio.infraRealtimeHoldUntilUS = clockUS + 60000000ULL;

    for (unsigned s = 0; s < 16; ++s) {
        i.sync.channels[s] = sched[s];
        i.sync.channelClasses[s] = 0;
    }
    i.sequenceConfigured = true;

    unsigned graceUnbinds = 0;
    i.device.onService = [&]() {
        if (i.device.lastPolicy.unbindIdle) {
            i.device.awdlRadio.binding = false;
            i.device.awdlRadio.idleUnbound = true;
        } else {
            i.device.awdlRadio.binding = true;
            i.device.awdlRadio.idleUnbound = false;
        }
    };
    i.tick();
    assert(i.running);

    // 1. First 1.2s (< 1.5s infraRealtime grace): MUST remain bound with 0 unbinds!
    const uint64_t graceCheckEndUS = clockUS + 1200000ULL;
    while (clockUS < graceCheckEndUS) {
        const uint64_t stepUS = i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
        clockUS += stepUS;
        i.tick();
        if (i.device.lastPolicy.unbindIdle) ++graceUnbinds;
    }
    assert(graceUnbinds == 0);

    // Advance past 1.5s grace into 12s steady-state measurement:
    const uint64_t steadyStartUS = clockUS + 800000ULL;
    const uint64_t steadyEndUS = steadyStartUS + 12000000ULL;
    uint64_t steadyUnbindUS = 0, steadyBoundUS = 0;
    unsigned ch6Probes = 0, ch149Probes = 0;
    bool wasBound = i.device.awdlRadio.binding;
    uint64_t probeStartUS = 0, maxProbeDurUS = 0;
    uint64_t lastAwStartUS = clockUS, maxAwGapUS = 0;
    unsigned steadyAwStarts = 0;

    while (clockUS < steadyEndUS) {
        const uint64_t stepUS = i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
        const uint64_t prevUS = clockUS;
        clockUS += stepUS;
        const size_t msgBefore = i.controller.messages.size();
        i.tick();
        const bool isBound = !i.device.lastPolicy.unbindIdle;
        if (clockUS >= steadyStartUS) {
            const uint64_t dt = clockUS - prevUS;
            if (isBound) steadyBoundUS += dt;
            else steadyUnbindUS += dt;
            if (!wasBound && isBound) {
                probeStartUS = clockUS;
                if (i.device.awdlRadio.channel == 6) ++ch6Probes;
                else if (i.device.awdlRadio.channel == 149) ++ch149Probes;
            } else if (wasBound && !isBound && probeStartUS) {
                const uint64_t dur = clockUS - probeStartUS;
                if (dur > maxProbeDurUS) maxProbeDurUS = dur;
                probeStartUS = 0;
            }
            for (size_t m = msgBefore; m < i.controller.messages.size(); ++m) {
                if (i.controller.messages[m].type == 41) {
                    const uint64_t gap = clockUS - lastAwStartUS;
                    if (gap > maxAwGapUS) maxAwGapUS = gap;
                    lastAwStartUS = clockUS;
                    ++steadyAwStarts;
                }
            }
        } else {
            for (size_t m = msgBefore; m < i.controller.messages.size(); ++m) {
                if (i.controller.messages[m].type == 41) lastAwStartUS = clockUS;
            }
        }
        wasBound = isBound;
    }

    const double unbindFrac = double(steadyUnbindUS) / double(steadyUnbindUS + steadyBoundUS);
    assert(unbindFrac >= minUnbindFrac);
    assert(ch149Probes >= 8);
    if (expectCh6Zero) assert(ch6Probes == 0);
    else assert(ch6Probes >= 4);
    assert(maxProbeDurUS > 0 && maxProbeDurUS <= 25000ULL);
    assert(steadyAwStarts >= 16);
    assert(maxAwGapUS < 700000ULL); // << 1,025 ms monitorAWEvents watchdog

    if (testRebind) {
        // Ensure we are currently unbound, then trigger OOB -> instant <1 ms rebind!
        while (!i.device.lastPolicy.unbindIdle) {
            clockUS += i.scheduler.delayUS ? uint64_t(i.scheduler.delayUS) : 5000ULL;
            i.tick();
        }
        assert(i.device.awdlRadio.idleUnbound);
        auto payload = umiPayload();
        auto oob = broadcastRequest(payload, 0xffffffff, 0);
        assert(i.configureBroadcast(oob, false) == kIOReturnSuccess);
        clockUS += 500ULL;
        i.tick();
        assert(!i.device.lastPolicy.unbindIdle && i.device.awdlRadio.binding && !i.device.awdlRadio.idleUnbound);
    }
    i.drain();
}

static void assertNormalAssocStays100PercentBound(const uint16_t sched[16]) {
    clockUS = 20000000ULL;
    AirportItlwmAWDLInterface i;
    i.device.awdlRadio.listener = true;
    i.device.awdlRadio.binding = true;
    i.device.com.ns_nstate = IEEE80211_S_RUN;
    i.device.awdlRadio.infraChannel = 48;
    // Ordinary associated Wi-Fi (!infraRealtimeActive): Binding 1 MUST stay 100% bound!
    assert(!i.device.awdlRadio.infraRealtimeActive);
    for (unsigned s = 0; s < 16; ++s) {
        i.sync.channels[s] = sched[s];
        i.sync.channelClasses[s] = 0;
    }
    i.sequenceConfigured = true;
    unsigned unbinds = 0;
    i.device.onService = [&]() {
        if (i.device.lastPolicy.unbindIdle) ++unbinds;
    };
    i.tick();
    assert(i.running);
    for (unsigned step = 0; step < 160; ++step) {
        clockUS += 65536ULL;
        i.tick();
    }
    assert(unbinds == 0);
    assert((i.device.awdlRadio.idleBlockMask & RadioState::IdleBlockInfraNormal) != 0);
    i.drain();
}

int main() {
    // 1. Live Infra Priority schedule (dual 5 GHz 149):
    //    - Normal associated (!infraRealtimeActive): 100% bound (0 unbinds, AirDrop discovery intact)!
    //    - Active infraRealtimeActive (AirPlay 2): >=93% unbound, 0 Ch 6 probes, <700ms AW gap!
    const uint16_t infraPrio[16] = {48, 48, 149, 0, 0, 0, 0, 48, 6, 48, 149, 48, 0, 0, 0, 48};
    assertNormalAssocStays100PercentBound(infraPrio);
    runIdleAssocRealtimeSchedule(infraPrio, true, 0.93, true);

    // 2. Live Low Power dual-5G schedule:
    const uint16_t lowPowerDual5G[16] = {48, 0, 149, 0, 0, 0, 0, 0, 6, 0, 149, 0, 0, 0, 0, 0};
    assertNormalAssocStays100PercentBound(lowPowerDual5G);
    runIdleAssocRealtimeSchedule(lowPowerDual5G, true, 0.93, false);

    // 3. Live Low Power single-5G schedule:
    const uint16_t lowPowerSingle5G[16] = {48, 0, 149, 0, 0, 0, 0, 0, 6, 0, 0, 0, 0, 0, 0, 0};
    assertNormalAssocStays100PercentBound(lowPowerSingle5G);
    runIdleAssocRealtimeSchedule(lowPowerSingle5G, false, 0.90, false);

    // 4. Active AirDrop discovery sequence (0 infra/zero slots): MUST stay 100% bound even during infraRealtimeActive!
    {
        clockUS = 20000000ULL;
        AirportItlwmAWDLInterface i;
        i.device.awdlRadio.listener = true;
        i.device.awdlRadio.binding = true;
        i.device.com.ns_nstate = IEEE80211_S_RUN;
        i.device.awdlRadio.infraChannel = 48;
        i.device.awdlRadio.infraRealtimeActive = true;
        i.device.awdlRadio.infraRealtimeHoldUntilUS = clockUS + 60000000ULL;
        const uint16_t activeAirDrop[16] = {44, 44, 149, 149, 6, 6, 44, 44,
                                            149, 149, 6, 6, 44, 44, 149, 149};
        for (unsigned s = 0; s < 16; ++s) {
            i.sync.channels[s] = activeAirDrop[s];
            i.sync.channelClasses[s] = 0;
        }
        i.sequenceConfigured = true;
        unsigned unbinds = 0;
        i.device.onService = [&]() {
            if (i.device.lastPolicy.unbindIdle) ++unbinds;
        };
        i.tick();
        for (unsigned step = 0; step < 96; ++step) {
            clockUS += 65536ULL;
            i.tick();
        }
        assert(unbinds == 0);
        i.drain();
    }
    assert(!allocations);
    return 0;
}
"""
        )
        self.compile_run(tick_src)

    def test_v254_freestanding_kext_abi_zero_cxa_guard_symbols(self):
        probe_src = r"""
#include "AirportItlwm/WCL/WCL.hpp"
#include "AirportItlwm/AWDL/RadioState.hpp"

struct MockInst {
    int flushed = 0, cleared = 0;
    void flushDeferredLinkStatus() { ++flushed; }
    void clearDeferredLinkStatus() { ++cleared; }
};

extern "C" unsigned probeV254WclAndRadio(const void *owner, uint16_t spec, uint64_t nowUS) {
    unsigned ch = AirportWCL::joinChannelHint(spec);
    AirportWCL::setJoinAwaitingLink(owner, true);
    bool awaiting = AirportWCL::isJoinAwaitingLink(owner);
    MockInst inst;
    AirportWCL::flushDeferredLinkStatus(&inst);
    AirportWCL::clearDeferredLinkStatus(&inst);
    AirportWCL::resetSplitScanBurst(owner, true);

    AirportAWDL::RadioState st = {};
    st.infraAssociated = true;
    AirportAWDL::RadioState::GrantPolicy pol = {};
    uint16_t svc = 149;
    bool unb = st.evaluateIdleUnbind(nowUS, 149, true, pol, svc);
    st.clearInfraRealtime();
    return ch + unsigned(awaiting) + unsigned(inst.flushed) + unsigned(inst.cleared) + unsigned(unb);
}
"""
        with tempfile.TemporaryDirectory(prefix="v254-kext-abi-") as td:
            src_path = pathlib.Path(td) / "probe.cpp"
            obj_path = pathlib.Path(td) / "probe.o"
            src_path.write_text(probe_src)
            subprocess.run(
                [
                    "xcrun",
                    "clang++",
                    "-target",
                    "x86_64-apple-macos15.0",
                    "-std=c++17",
                    "-mkernel",
                    "-fapple-kext",
                    "-fno-exceptions",
                    "-fno-rtti",
                    "-ffreestanding",
                    "-O2",
                    "-I",
                    str(ROOT),
                    "-c",
                    str(src_path),
                    "-o",
                    str(obj_path),
                ],
                check=True,
            )
            nm_out = subprocess.check_output(["xcrun", "nm", "-u", str(obj_path)], text=True)
            for forbidden in ("__cxa_guard_acquire", "__cxa_guard_release", "__cxa_atexit"):
                self.assertNotIn(forbidden, nm_out)


if __name__ == "__main__":
    unittest.main()
